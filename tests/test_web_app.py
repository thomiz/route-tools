import os
import sys
from dataclasses import replace
from datetime import datetime
from pathlib import Path
import threading
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import re

import gpxpy.gpx
import requests
from fastapi.testclient import TestClient
from test_transit import point, white_tiles
from test_web_strava import summary, token_response

from web import jobs, main, strava, wheel


def gpx_document(day):
    points = "".join(point(60 + i * 0.001, i * 60, 10, date=day) for i in range(11))
    return (f'<gpx version="1.1" creator="test"><trk><name>Trip</name>'
            f"<trkseg>{points}</trkseg></trk></gpx>").encode()


def list_page(items):
    response = Mock(status_code=200,
                    headers={"X-ReadRateLimit-Usage": "0,0", "X-ReadRateLimit-Limit": "100,1000"})
    response.json.return_value = items
    return response


def streams_response():
    response = Mock(status_code=200, headers={})
    response.json.return_value = {"latlng": {"data": [[60.0, 10.0], [60.01, 10.0]]},
                                  "time": {"data": [0, 600]},
                                  "altitude": {"data": [100.0, 110.0]}}
    return response


REPO = Path(__file__).resolve().parents[1]
GPX_DAY1 = gpx_document("2026-05-01")
GPX_DAY2 = gpx_document("2026-05-02")


class AppTestCase(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("STRAVA_CLIENT_ID", None)
        os.environ.pop("STRAVA_CLIENT_SECRET", None)
        main.reset_state()
        self.client = TestClient(main.app)

    def tiles(self):
        return patch.object(wheel.load_generator().requests, "get", return_value=white_tiles())


class ShellTests(AppTestCase):
    def test_health(self):
        self.assertEqual(self.client.get("/health").json(), {"status": "ok"})

    def test_page_has_layout_and_defaults(self):
        html = self.client.get("/").text
        for needle in ['id="side"', 'id="main"', 'id="toasts"', "Activity wheel", "Drop GPX files here",
                       "Your wheel appears here", 'name="output" value="png" checked',
                       'name="background" value="dark" checked', "Make wheel", "/static/htmx.min.js"]:
            self.assertIn(needle, html)

    def test_strava_not_set_up_message(self):
        html = self.client.get("/source/strava").text
        self.assertIn("Strava is not set up.", html)

    def test_strava_tab_with_credentials_shows_fetch_form(self):
        with patch.dict(os.environ, {"STRAVA_CLIENT_ID": "123", "STRAVA_CLIENT_SECRET": "s"}):
            main.reset_state()
            main.state.auth.tokens = strava.Tokens("token", "refresh", expires_at=2_000_000_000)
            html = TestClient(main.app).get("/source/strava").text
        self.assertIn("Include commutes", html)
        self.assertIn("Fetch rides", html)

    def test_strava_tab_without_connection_offers_connect(self):
        with patch.dict(os.environ, {"STRAVA_CLIENT_ID": "123", "STRAVA_CLIENT_SECRET": "s"}):
            main.reset_state()
            html = TestClient(main.app).get("/source/strava").text
        self.assertIn("Connect to Strava to fetch your rides.", html)
        self.assertIn("/strava/connect", html)
        self.assertIn("connect-with-strava-orange@2x.png", html)

    def test_page_has_favicon(self):
        self.assertIn('<link rel="icon" href="/static/favicon.svg" type="image/svg+xml">',
                      self.client.get("/").text)
        icon = self.client.get("/static/favicon.svg")
        self.assertEqual(icon.status_code, 200)
        self.assertIn("image/svg+xml", icon.headers["content-type"])

    def test_unknown_source_is_404(self):
        self.assertEqual(self.client.get("/source/ftp").status_code, 404)

    def test_strava_routes_are_404_without_setup(self):
        for url in ["/strava/connect", "/strava/callback", "/rides"]:
            self.assertEqual(self.client.get(url).status_code, 404, url)
        self.assertEqual(self.client.post("/strava/fetch", data={}).status_code, 404)


class GpxFlowTests(AppTestCase):
    def upload(self, *files):
        return self.client.post("/gpx", files=[("files", (name, data, "application/gpx+xml"))
                                               for name, data in files])

    def test_upload_lists_files_with_safe_names(self):
        html = self.upload(("Day 1.GPX", GPX_DAY1), ("Day 1.gpx", GPX_DAY2)).text
        self.assertIn("2 files", html)
        self.assertEqual(list(main.state.uploads), ["Day 1.gpx", "Day 1-2.gpx"])

    def test_non_gpx_upload_is_refused(self):
        html = self.upload(("notes.txt", b"hi")).text
        self.assertIn("Only .gpx files can be added: notes.txt", html)
        self.assertEqual(main.state.uploads, {})

    def test_generate_without_files_shows_inline_error(self):
        response = self.client.post("/generate", data={})
        self.assertEqual(response.headers["HX-Retarget"], "#side")
        self.assertIn("Add at least one GPX file.", response.text)

    def test_generate_png_end_to_end(self):
        self.upload(("a.gpx", GPX_DAY1), ("b.gpx", GPX_DAY2))
        with self.tiles():
            started = self.client.post("/generate", data={"output": "png"})
            self.assertIn('hx-get="/status"', started.text)
            self.assertIn('hx-swap-oob="true"', started.text)
            main.state.jobs.join()
        finished = self.client.get("/status").text
        self.assertIn("Wheel ready", finished)
        self.assertIn("Download PNG", finished)
        self.assertIn("Distance", finished)
        png = self.client.get("/result/activity_wheel.png?download=1")
        self.assertEqual(png.headers["content-type"], "image/png")
        self.assertIn('attachment; filename="activity_wheel.png"', png.headers["content-disposition"])

    def test_generate_html_serves_both_pages(self):
        self.upload(("a.gpx", GPX_DAY1))
        self.client.post("/generate", data={"output": "html"})
        main.state.jobs.join()
        self.client.get("/status")
        self.assertEqual(self.client.get("/result/activity_wheel_day.html").status_code, 200)
        self.assertEqual(self.client.get("/result/nope.html").status_code, 404)

    def test_broken_gpx_shows_banner_and_frees_job(self):
        self.upload(("broken.gpx", b"<gpx><trk>"))
        self.client.post("/generate", data={"output": "html"})
        main.state.jobs.join()
        html = self.client.get("/status").text
        self.assertIn("A GPX file could not be read", html)
        self.assertFalse(main.state.jobs.busy())

    def test_generate_while_busy_is_refused(self):
        self.upload(("a.gpx", GPX_DAY1))
        gate = threading.Event()
        main.state.jobs.start("fetch", "Fetching from Strava", lambda progress: gate.wait(5))
        response = self.client.post("/generate", data={})
        self.assertEqual(main.state.jobs.status.kind, "fetch")
        gate.set()
        main.state.jobs.join()
        self.assertEqual(response.status_code, 200)
        self.assertIn("Another job is running", response.text)
        self.assertIn('hx-get="/status"', response.text)

    def test_failed_map_download_keeps_view_and_offers_retry(self):
        self.upload(("a.gpx", GPX_DAY1))
        with patch.object(wheel.load_generator().requests, "get", side_effect=requests.ConnectionError()):
            self.client.post("/generate", data={"output": "png"})
            main.state.jobs.join()
        html = self.client.get("/status").text
        self.assertIn("Could not download the map", html)
        self.assertIn("Try again", html)
        self.assertIn("Your wheel appears here", html)
        self.assertNotIn("Could not download the map", self.client.get("/").text)

    def test_options_errors_are_shown_inline(self):
        self.upload(("a.gpx", GPX_DAY1))
        response = self.client.post("/generate", data={"map_scale": "50"})
        self.assertIn("Map scale must be between 100 and 400 %.", response.text)


class ReviewFixTests(AppTestCase):
    """Problems found in the review that the plan's tests did not catch."""

    def upload(self, *files):
        return self.client.post("/gpx", files=[("files", (name, data, "application/gpx+xml"))
                                               for name, data in files])

    def make_html_wheel(self, **fields):
        self.client.post("/generate", data={"output": "html", **fields})
        main.state.jobs.join()

    def test_upload_and_change_files_swap_inside_source_panel(self):
        swap = 'hx-target="#source-panel" hx-swap="innerHTML"'
        self.assertIn(swap, self.client.get("/").text)
        self.assertIn(swap, self.upload(("a.gpx", GPX_DAY1)).text)
        self.make_html_wheel()
        self.assertIn(swap, self.client.get("/status").text)
        self.assertIn("Change files", self.client.get("/").text)

    def test_page_shows_result_of_job_that_finished_unseen(self):
        self.upload(("a.gpx", GPX_DAY1))
        self.make_html_wheel()
        self.assertIn("Download wheel page", self.client.get("/").text)

    def test_next_job_does_not_drop_unseen_result(self):
        self.upload(("a.gpx", GPX_DAY1))
        self.make_html_wheel()
        self.make_html_wheel()
        self.client.get("/status")
        self.assertEqual(main.state.result_version, 2)

    def test_invalid_options_keep_what_was_typed(self):
        self.upload(("a.gpx", GPX_DAY1))
        html = self.client.post("/generate", data={"output": "html", "background": "white",
                                                   "transit_gap_min": "0"}).text
        self.assertIn('name="output" value="html" checked', html)
        self.assertIn('name="background" value="white" checked', html)
        self.assertIn('name="transit_gap_min" type="number" min="0" step="any" value="0"', html)
        self.assertIn("<details open>", html)
        self.assertIn("Pause must be more than 0 minutes.", html)

    def test_fractional_pause_is_kept(self):
        self.upload(("a.gpx", GPX_DAY1))
        self.make_html_wheel(transit_gap_min="2.5")
        self.client.get("/status")
        html = self.client.get("/").text
        self.assertIn('value="2.5"', html)
        self.assertIn("2.5 min, 1 km", html)

    def test_wheel_form_leaves_validation_to_the_app(self):
        form_tag = re.search(r'<form id="wheel-form"[^>]*>', self.client.get("/").text).group(0)
        self.assertIn("novalidate", form_tag)

    def test_failed_wheel_keeps_the_look_of_the_previous_result(self):
        self.upload(("a.gpx", GPX_DAY1))
        with self.tiles():
            self.client.post("/generate", data={"output": "png"})
            main.state.jobs.join()
        self.client.get("/status")
        with patch.object(wheel.load_generator().requests, "get", side_effect=requests.ConnectionError()):
            self.client.post("/generate", data={"output": "png", "background": "transparent"})
            main.state.jobs.join()
        html = self.client.get("/status").text
        self.assertIn("frame dark", html)
        self.assertIn("PNG image, dark,", html)

    def test_result_line_names_background_like_the_options(self):
        self.upload(("a.gpx", GPX_DAY1))
        self.make_html_wheel(background="transparent", transparent_theme="dark")
        self.assertIn("Interactive pages, transparent, for dark backgrounds", self.client.get("/status").text)

    def test_banner_copy_matches_plan(self):
        self.assertEqual(main.banner_for(wheel.NoTracksError())["text"],
                         "None of the rides had a usable GPS track. "
                         "Check that the files are GPX files with track points.")
        self.assertEqual(main.banner_for(gpxpy.gpx.GPXXMLSyntaxException("x", None))["text"],
                         "One of the files is not valid GPX. Remove it and try again.")
        self.assertEqual(main.banner_for(RuntimeError("x"))["text"],
                         "The wheel could not be made. The details are in the app's log.")

    def test_upload_error_is_gone_after_reload(self):
        self.upload(("notes.txt", b"hi"))
        self.assertNotIn("Only .gpx files can be added", self.client.get("/").text)

    def test_segmented_controls_highlight_the_checked_option(self):
        css = (REPO / "src/web/static/app.css").read_text()
        self.assertIn(".seg label:has(input:checked)", css)
        self.assertNotIn('<label class="on">', self.client.get("/").text)

    def test_clickable_elements_show_hand_cursor_and_hover_only_with_a_mouse(self):
        css = (REPO / "src/web/static/app.css").read_text()

        def selectors_with(declaration):
            rules = re.findall(r"([^{}]+)\{[^}]*" + re.escape(declaration), css)
            return {s.strip() for rule in rules for s in rule.split(",")}

        pointer = selectors_with("cursor:pointer")
        for selector in [".btn", ".tab", ".seg label", "label.li", ".check", ".toast .x", ".range", "summary"]:
            self.assertIn(selector, pointer)
        not_clickable = selectors_with("cursor:default")
        for selector in [".btn[disabled]", ".tab[disabled]", "label.li.off"]:
            self.assertIn(selector, not_clickable)

        start = css.index("@media (hover: hover) and (pointer: fine){")
        end = css.index("\n}", start)
        inside, outside = css[start:end], css[:start] + css[end:]
        for selector in [".btn:not([disabled]):hover", ".btn.primary:not([disabled]):hover",
                         ".tab:not(.on):not([disabled]):hover", "label.li:not(.off):hover",
                         ".seg label:not(:has(input:checked)):hover", ".drop:hover"]:
            self.assertIn(selector, inside)
        self.assertEqual(outside.count(":hover"), 1)  # only the existing toast countdown pause
        self.assertNotIn("strava", inside)

    def test_templates_have_no_inline_styles_except_progress_width(self):
        for path in (REPO / "src/web/templates").glob("*.html"):
            styles = re.findall(r'style="([^"]*)"', path.read_text())
            self.assertTrue(all(style.startswith("width:{{ (100") for style in styles), (path.name, styles))


class StravaFlowTests(AppTestCase):
    def setUp(self):
        super().setUp()
        os.environ["STRAVA_CLIENT_ID"] = "123"
        os.environ["STRAVA_CLIENT_SECRET"] = "secret"
        main.reset_state()
        self.session = Mock()
        main.state.auth.session = self.session
        main.state.client.session = self.session

    def connect(self):
        main.state.auth.tokens = strava.Tokens("token", "refresh", expires_at=2_000_000_000)

    def test_connect_redirects_to_strava_with_callback(self):
        response = self.client.get("/strava/connect", follow_redirects=False)
        self.assertEqual(response.status_code, 303)
        self.assertIn("redirect_uri=http%3A%2F%2Ftestserver%2Fstrava%2Fcallback",
                      response.headers["location"])

    def test_callback_connects_and_shows_toast(self):
        self.client.get("/strava/connect", follow_redirects=False)
        self.session.post.return_value = token_response()
        page = self.client.get(
            f"/strava/callback?code=abc&scope=read,activity:read_all&state={main.state.auth.state}").text
        self.assertIn("Connected to Strava", page)
        self.assertTrue(main.state.auth.connected)

    def test_denied_callback_shows_banner(self):
        page = self.client.get("/strava/callback?error=access_denied&state=x").text
        self.assertIn("Strava access was not given", page)

    def test_callback_without_activity_scope_shows_banner(self):
        self.client.get("/strava/connect", follow_redirects=False)
        self.session.post.return_value = token_response()
        page = self.client.get(f"/strava/callback?code=abc&scope=read&state={main.state.auth.state}").text
        self.assertIn("Strava access was not given", page)
        self.assertFalse(main.state.auth.connected)

    def test_fetch_validates_dates(self):
        self.connect()
        response = self.client.post("/strava/fetch", data={"from": "2026-07-06", "to": "2026-06-28"})
        self.assertIn("From date is after to date.", response.text)

    def test_fetch_without_connection_offers_connect(self):
        response = self.client.post("/strava/fetch", data={"from": "2026-06-28", "to": "2026-07-06"})
        self.assertIn("Not connected to Strava", response.text)
        self.assertIn("connect-with-strava-orange@2x.png", response.text)

    def test_fetch_lists_rides_then_generates_from_chosen(self):
        self.connect()
        self.session.get.side_effect = [list_page([summary(1, local="2026-06-30T09:00:00Z"),
                                                   summary(2, polyline="", sport_type="VirtualRide")]),
                                        streams_response()]
        self.client.post("/strava/fetch", data={"from": "2026-06-28", "to": "2026-07-06"})
        main.state.jobs.join()
        html = self.client.get("/status").text
        self.assertIn("Fetched 2 rides", html)
        self.assertIn('name="ride" value="1" form="wheel-form" checked', html)
        self.assertIn("No GPS track", html)
        self.assertIn("1 of 2 chosen · 52.3 km", html)
        self.assertIn("52.3 km", html)
        self.assertIn('data-day="1"', html)
        self.assertIn("Make wheel from 1 ride", self.client.get("/").text)
        self.client.post("/generate", data={"output": "html", "ride": ["1"]})
        main.state.jobs.join()
        finished = self.client.get("/status").text
        self.assertIn("Wheel ready", finished)
        self.assertIn("Change rides", finished)
        self.assertEqual(main.state.chosen, {1})
        self.assertIn('name="ride" value="1" form="wheel-form" checked', self.client.get("/rides").text)
        self.client.get("/source/gpx")
        self.assertEqual(main.state.view, "result")

    def test_gpx_tab_hides_ride_list(self):
        self.connect()
        main.state.fetch = strava.FetchResult(rides=[strava.ride_from_summary(summary(1))], streams={})
        main.state.view = "rides"
        html = self.client.get("/source/gpx").text
        self.assertIn('hx-swap-oob="innerHTML"', html)
        self.assertIn("Your wheel appears here", html)
        self.assertEqual(main.state.view, "empty")

    def test_generate_without_chosen_rides(self):
        self.connect()
        main.state.source = "strava"
        main.state.fetch = strava.FetchResult(rides=[], streams={})
        response = self.client.post("/generate", data={})
        self.assertIn("Choose at least one ride.", response.text)

    def test_rate_limit_banner_names_the_time(self):
        error = strava.RateLimitError("limit", retry_at=datetime(2026, 7, 6, 14, 15).astimezone(), needed=64)
        banner = main.banner_for(error)
        self.assertEqual(banner["title"], "Not enough Strava requests left for 64 rides")
        self.assertIn("Try again at 14:15", banner["text"])

    def test_lost_sign_in_updates_the_header(self):
        self.connect()
        self.session.get.return_value = Mock(status_code=401, headers={})
        self.client.post("/strava/fetch", data={"from": "2026-06-28", "to": "2026-07-06"})
        main.state.jobs.join()
        html = self.client.get("/status").text
        self.assertIn('<div id="conn" class="conn" hx-swap-oob="true">', html)
        self.assertIn("Strava not connected", html)

    def test_stop_fetching_keeps_the_earlier_rides(self):
        self.connect()
        earlier = strava.FetchResult(rides=[strava.ride_from_summary(summary(9))], streams={})
        main.state.fetch, main.state.view = earlier, "rides"
        gate = threading.Event()
        replies = iter([list_page([summary(1), summary(2)]), streams_response(), streams_response()])

        def get(*args, **kwargs):
            reply = next(replies)
            if "streams" in args[0]:
                gate.wait(5)
            return reply

        self.session.get.side_effect = get
        started = self.client.post("/strava/fetch", data={"from": "2026-06-28", "to": "2026-07-06"}).text
        self.assertIn('hx-post="/strava/fetch/stop"', started)
        self.assertIn("Stop fetching", started)
        stopping = self.client.post("/strava/fetch/stop").text
        self.assertIn("Stopping", stopping)
        self.assertNotIn("Stop fetching", stopping)
        gate.set()
        main.state.jobs.join()
        html = self.client.get("/status").text
        self.assertIn("Fetch stopped", html)
        self.assertNotIn("Fetched", html)
        self.assertIs(main.state.fetch, earlier)
        self.assertEqual(main.state.view, "rides")

    def test_options_while_busy_do_not_name_the_wheel(self):
        html = main.side_html(busy=True)
        self.assertIn("Available again when this is done.", html)
        self.assertNotIn("wheel is ready", html)

    def test_making_a_wheel_has_no_stop_button(self):
        html = main.render("_status.html", status=jobs.JobStatus(kind="wheel", stage="Making wheel"))
        self.assertNotIn("Stop fetching", html)

    def test_stop_without_a_fetch_running_just_shows_the_page(self):
        response = self.client.post("/strava/fetch/stop")
        self.assertEqual(response.status_code, 200)
        self.assertIn("Your wheel appears here", response.text)

    def fetched(self):
        self.connect()
        main.state.source = "strava"
        main.state.fetch = strava.FetchResult(rides=[strava.ride_from_summary(summary(1))], streams={})

    def test_clear_rides_shows_only_after_a_fetch(self):
        self.connect()
        main.state.source = "strava"
        self.assertNotIn("Clear rides", self.client.get("/").text)
        self.fetched()
        self.assertIn('hx-post="/strava/clear"', self.client.get("/").text)
        main.state.view = "result"
        self.assertIn("Clear rides", main.side_html())
        self.assertRegex(main.side_html(busy=True), r'hx-post="/strava/clear"[^>]* disabled')

    def test_clear_rides_resets_the_strava_part_only(self):
        self.fetched()
        main.state.chosen = {1}
        main.state.fetch_form = {"from_date": "2026-06-28", "to_date": "2026-07-06", "include_commutes": True}
        main.state.result, main.state.view = object(), "rides"
        main.state.uploads = {"a.gpx": GPX_DAY1}
        options = replace(wheel.DEFAULT_OPTIONS, background="white")
        main.state.options = options
        html = self.client.post("/strava/clear").text
        self.assertIn("Your wheel appears here", html)
        self.assertIn("Fetch rides", html)
        self.assertNotIn("Clear rides", html)
        self.assertIsNone(main.state.fetch)
        self.assertIsNone(main.state.chosen)
        self.assertIsNone(main.state.result)
        self.assertEqual(main.state.view, "empty")
        self.assertEqual(main.state.fetch_form, main.EMPTY_FETCH_FORM)
        self.assertEqual(main.state.uploads, {"a.gpx": GPX_DAY1})
        self.assertIs(main.state.options, options)
        self.assertTrue(main.state.auth.connected)

    def test_clear_rides_waits_for_a_running_job(self):
        self.fetched()
        gate = threading.Event()
        main.state.jobs.start("wheel", "Making wheel", lambda progress: gate.wait(5))
        html = self.client.post("/strava/clear").text
        gate.set()
        main.state.jobs.join()
        self.assertIn("Another job is running", html)
        self.assertIsNotNone(main.state.fetch)

    def test_connect_button_is_not_in_a_placeholder_box(self):
        html = self.client.get("/").text
        self.assertIn('<div id="conn" class="conn">', html)
        self.assertNotIn("strava-btn", html)

    def test_ride_values_that_are_not_numbers_are_ignored(self):
        self.connect()
        main.state.source = "strava"
        main.state.fetch = strava.FetchResult(rides=[], streams={})
        response = self.client.post("/generate", data={"ride": "x"})
        self.assertEqual(response.status_code, 200)
        self.assertIn("Choose at least one ride.", response.text)

    def test_fetch_without_connection_keeps_the_ride_list(self):
        main.state.fetch = strava.FetchResult(rides=[strava.ride_from_summary(summary(1))], streams={})
        main.state.view = "rides"
        html = self.client.post("/strava/fetch", data={"from": "2026-06-28", "to": "2026-07-06"}).text
        self.assertIn("Not connected to Strava", html)
        self.assertIn("Rides from Strava", html)

    def test_make_wheel_is_disabled_before_rides_are_fetched(self):
        self.connect()
        html = self.client.get("/source/strava").text
        self.assertIn('<button class="btn primary wide" type="submit" disabled>', html)

    def test_fetched_toast_is_singular_for_one_ride(self):
        self.connect()
        self.session.get.side_effect = [list_page([summary(1)]), streams_response()]
        self.client.post("/strava/fetch", data={"from": "2026-06-28", "to": "2026-07-06"})
        main.state.jobs.join()
        self.assertIn("Fetched 1 ride<", self.client.get("/status").text)


if __name__ == "__main__":
    unittest.main()
