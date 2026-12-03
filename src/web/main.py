"""The web app: a small, single-user UI over the activity-wheel generator."""
import io
import os
import tempfile
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import gpxpy.gpx
import requests
from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from PIL import Image

from . import formatting
from .jobs import JobRunner
from .strava import (NotConnectedError, RateLimitError, StravaAuth, StravaClient,
                     StravaError, TooManyRidesError, fetch_rides, gpx_file_name,
                     streams_to_gpx)
from .wheel import (DAY_NAME, DEFAULT_OPTIONS, HTML_NAME, PNG_NAME, NoTracksError,
                    background_words, describe_options, is_gpx_name, load_generator,
                    make_wheel, parse_options, safe_gpx_name)

BASE_DIR = Path(__file__).resolve().parent

app = FastAPI(title="Activity wheel")
app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")

templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))
templates.env.filters["km"] = formatting.km
templates.env.filters["metres"] = formatting.metres
templates.env.filters["ride_date"] = formatting.ride_date
templates.env.filters["date_range"] = formatting.date_range
templates.env.filters["file_size"] = formatting.file_size
templates.env.globals["describe_options"] = describe_options
templates.env.globals["short_sport"] = lambda sport: sport.removesuffix("Ride") or sport
templates.env.globals["PNG_NAME"] = PNG_NAME
templates.env.globals["HTML_NAME"] = HTML_NAME
templates.env.globals["DAY_NAME"] = DAY_NAME

FRAME_CLASS = {"dark": "dark", "white": "white", "transparent": "checker"}
EMPTY_FETCH_FORM = {"from_date": "", "to_date": "", "include_commutes": False}
TEXT_FIELDS = ("output", "background", "transparent_theme", "map_scale",
               "transit_gap_min", "transit_min_km")


def option_values(options) -> dict:
    """The options as the strings the form fields show (`%g`, so 2.5 stays 2.5)."""
    return {
        "output": options.output,
        "background": options.background,
        "transparent_theme": options.transparent_theme or "light",
        "map_scale": f"{options.map_scale:g}",
        "transit_gap_min": f"{options.transit_gap_min:g}",
        "transit_min_km": f"{options.transit_min_km:g}",
        "transit_between_files": options.transit_between_files,
    }


templates.env.globals["option_values"] = option_values


@dataclass
class AppState:
    auth: object | None = None
    client: object | None = None
    source: str = "gpx"
    uploads: dict = field(default_factory=dict)
    upload_errors: dict = field(default_factory=dict)
    fetch: object | None = None
    fetch_form: dict = field(default_factory=lambda: dict(EMPTY_FETCH_FORM))
    options: object = DEFAULT_OPTIONS
    result: object | None = None
    result_options: object = DEFAULT_OPTIONS
    result_version: int = 0
    view: str = "empty"
    chosen: set | None = None
    jobs: JobRunner = field(default_factory=JobRunner)
    banner: dict | None = None
    toast: str | None = None


state = AppState()


def reset_state() -> None:
    """Rebuild the app state from the environment (tests call this in setUp)."""
    global state
    client_id = os.environ.get("STRAVA_CLIENT_ID", "")
    client_secret = os.environ.get("STRAVA_CLIENT_SECRET", "")
    auth = StravaAuth(client_id, client_secret) if client_id and client_secret else None
    state = AppState(auth=auth, client=StravaClient(auth) if auth is not None else None)


reset_state()


# --- rendering helpers -----------------------------------------------------

def render(name: str, **context) -> str:
    context.setdefault("state", state)
    return templates.get_template(name).render(**context)


def side_html(busy: bool | None = None, errors: dict | None = None, oob: bool = False,
              values: dict | None = None) -> str:
    return render("_side.html", busy=state.jobs.busy() if busy is None else busy,
                  errors=errors or {}, oob=oob, values=values)


def typed_values(form) -> dict:
    """What the user just submitted, over the stored options, so a rejected form keeps it."""
    values = option_values(state.options)
    values.update({name: form[name] for name in TEXT_FIELDS if name in form})
    values["transit_between_files"] = form.get("transit_between_files") == "on"
    return values


def toast_html(message: str) -> str:
    return '<div hx-swap-oob="beforeend:#toasts">' + render("_toast.html", toast=message) + "</div>"


def conn_html() -> str:
    return render("_conn.html", oob=True) if state.auth is not None else ""


def _result_context() -> dict:
    result = state.result
    options = state.result_options
    background = background_words(options).lower()
    if result.kind == "png":
        width, height = Image.open(io.BytesIO(result.files[PNG_NAME])).size
        summary = f"PNG image, {background}, {width:,} \N{MULTIPLICATION SIGN} {height:,} px"
    else:
        summary = f"Interactive pages, {background}"
    return {
        "result": result,
        "summary": summary,
        "frame": FRAME_CLASS[options.background],
        "distance": f"{result.totals.distance_km:,.1f}",
        "elevation": f"{result.totals.elev_gain_m:,.0f}",
        "transit": f"{result.totals.transit_km:,.1f}",
    }


def view_html() -> str:
    if state.view == "result" and state.result is not None:
        return render("_result.html", **_result_context())
    if state.view == "rides" and state.fetch is not None:
        return render("_rides.html")
    return render("_empty.html")


def main_html() -> str:
    """The inner HTML of `#main`: a running job, a pending banner, or the view."""
    if state.jobs.busy():
        return render("_status.html", status=state.jobs.status)
    banner, state.banner = state.banner, None
    parts = []
    if banner is not None:
        parts.append(render("_banner.html", banner=banner))
    parts.append(view_html())
    return "".join(parts)


def banner_for(error: BaseException, kind: str = "wheel") -> dict:
    if isinstance(error, NoTracksError):
        return {"title": "No rides to draw",
                "text": "None of the rides had a usable GPS track. "
                        "Check that the files are GPX files with track points.",
                "retry": None}
    if isinstance(error, RateLimitError):
        limit = ("Strava allows a limited number of requests per quarter hour and per day, "
                 "shared with other apps that use the same Strava API application.")
        if error.needed:
            return {"title": f"Not enough Strava requests left for {error.needed} rides",
                    "text": f"{limit} 10 are kept free for those apps. "
                            f"Try again at {error.retry_at:%H:%M}, or choose a shorter period.",
                    "retry": None}
        return {"title": "Strava's request limit is reached",
                "text": f"{limit} Try again at {error.retry_at:%H:%M}.", "retry": None}
    if isinstance(error, TooManyRidesError):
        return {"title": "Too many rides", "text": str(error), "retry": None}
    if isinstance(error, NotConnectedError):
        return {"title": "Not connected to Strava",
                "text": f"{error} Connect again to continue; your dates and options are kept.",
                "retry": None, "connect": True}
    if isinstance(error, StravaError):
        return {"title": "Strava could not be reached", "text": str(error), "retry": "fetch"}
    if isinstance(error, requests.RequestException):
        return {"title": "Could not download the map",
                "text": "OpenStreetMap did not answer, so the PNG could not be made. "
                        "Check the server's internet connection and try again.",
                "retry": kind}
    if isinstance(error, (gpxpy.gpx.GPXException, UnicodeDecodeError)):
        return {"title": "A GPX file could not be read",
                "text": "One of the files is not valid GPX. Remove it and try again.",
                "retry": None}
    if isinstance(error, (ValueError, load_generator().WheelSaveError)):
        return {"title": "The wheel could not be made", "text": str(error), "retry": None}
    return {"title": "Something went wrong",
            "text": "The wheel could not be made. The details are in the app's log.",
            "retry": None}


def _wheel_work(uploads: dict, rides: list, options):
    def work(progress):
        progress(0, None, "Preparing rides")
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            for name, data in uploads.items():
                (path / name).write_bytes(data)
            for ride, streams in rides:
                (path / gpx_file_name(ride)).write_text(streams_to_gpx(ride, streams), encoding="utf-8")
            progress(0, None, "Making wheel and downloading map tiles"
                     if options.output == "png" else "Making wheel")
            return make_wheel(path, options)
    return work


def _apply(job) -> None:
    if job.cancelled:
        return
    if job.error is not None:
        state.banner = banner_for(job.error, job.kind)
        return
    if job.kind == "wheel":
        state.result = job.result
        state.result_options = state.options
        state.result_version += 1
        state.view = "result"
    elif job.kind == "fetch":
        state.fetch = job.result
        state.chosen = None
        state.view = "rides"


def _day_swatches(rides, ticked) -> dict:
    """Give each ticked ride's day the next of the seven wheel colours (by first sight)."""
    by_date = {}
    swatches = {}
    for ride in rides:
        if not ride.has_gps or ride.id not in ticked:
            continue
        day = ride.local_date
        if day not in by_date:
            by_date[day] = len(by_date) % 7 + 1
        swatches[ride.id] = by_date[day]
    return swatches


templates.env.globals["day_swatches"] = _day_swatches


def _collect_finished():
    """Store the outcome of a job that finished since the last look, and return it.

    Every request that shows or starts something calls this first, so a result is kept
    even when no page was polling `/status` when the job ended.
    """
    finished = state.jobs.take_finished()
    if finished is not None:
        _apply(finished)
    return finished


def _busy_html() -> str:
    banner = {"title": "Another job is running",
              "text": "Wait until it is done, then try again.", "retry": None}
    return render("_banner.html", banner=banner) + render("_status.html", status=state.jobs.status)


def _start(kind: str, stage: str, work) -> HTMLResponse:
    if not state.jobs.start(kind, stage, work):
        return HTMLResponse(_busy_html())
    return HTMLResponse(render("_status.html", status=state.jobs.status)
                        + side_html(busy=True, oob=True))


def require_strava() -> None:
    if state.auth is None:
        raise HTTPException(status_code=404)


def _parse_day(text: str):
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


# --- routes ----------------------------------------------------------------

def _finished_toast(finished) -> str | None:
    if finished is None or finished.error is not None:
        return None
    if finished.cancelled:
        return "Fetch stopped"
    if finished.kind == "wheel":
        return "Wheel ready"
    count = len(finished.result.rides)
    return f"Fetched {count} ride{'' if count == 1 else 's'}"


@app.get("/", response_class=HTMLResponse)
def page(request: Request):
    toast = _finished_toast(_collect_finished())
    toast, state.toast = toast or state.toast, None
    state.upload_errors = {}
    return templates.TemplateResponse(request, "index.html", {
        "state": state,
        "busy": state.jobs.busy(),
        "main": main_html(),
        "toast": toast,
    })


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/source/{name}", response_class=HTMLResponse)
def source(request: Request, name: str):
    if name not in ("gpx", "strava"):
        raise HTTPException(status_code=404)
    state.source = name
    before = state.view
    if name == "gpx" and state.view == "rides":
        state.view = "result" if state.result is not None else "empty"
    elif name == "strava" and state.view == "empty" and state.fetch is not None:
        state.view = "rides"
    body = side_html()
    if state.view != before:
        body += f'<div id="main" hx-swap-oob="innerHTML">{view_html()}</div>'
    return HTMLResponse(body)


@app.post("/gpx", response_class=HTMLResponse)
def upload_gpx(files: list[UploadFile] = File(default=[])):
    if not files:
        return HTMLResponse(render("_source_gpx.html"))
    for upload in files:
        if not is_gpx_name(upload.filename):
            state.upload_errors = {"files": f"Only .gpx files can be added: {upload.filename}"}
            return HTMLResponse(render("_source_gpx.html"))
    taken = set()
    uploads = {}
    for upload in files:
        uploads[safe_gpx_name(upload.filename, taken)] = upload.file.read()
    state.uploads = uploads
    state.upload_errors = {}
    return HTMLResponse(render("_source_gpx.html"))


@app.post("/gpx/clear", response_class=HTMLResponse)
def clear_gpx():
    state.uploads = {}
    state.upload_errors = {}
    return HTMLResponse(render("_source_gpx.html"))


@app.get("/rides", response_class=HTMLResponse)
def rides(request: Request):
    if state.fetch is None:
        raise HTTPException(status_code=404)
    state.view = "rides"
    return HTMLResponse(render("_rides.html"))


@app.get("/strava/connect")
def strava_connect(request: Request):
    require_strava()
    return RedirectResponse(
        state.auth.authorize_url(str(request.url_for("strava_callback"))), status_code=303)


@app.get("/strava/callback")
def strava_callback(request: Request, code: str = "",
                    oauth_state: str = Query("", alias="state"),
                    scope: str = "", error: str = ""):
    require_strava()
    state.source = "strava"
    if error or "activity:read" not in scope:
        state.banner = {"title": "Strava access was not given",
                        "text": "No rides can be fetched until you connect and allow access "
                                "to your activities.",
                        "retry": None}
    else:
        try:
            state.auth.complete(code, oauth_state)
            state.toast = "Connected to Strava"
        except StravaError as exc:
            state.banner = {"title": "Could not connect to Strava",
                            "text": str(exc), "retry": None}
    return RedirectResponse("/", status_code=303)


@app.post("/strava/fetch", response_class=HTMLResponse)
def strava_fetch(request: Request, first: str = Form("", alias="from"),
                 last: str = Form("", alias="to"),
                 include_commutes: bool = Form(False)):
    require_strava()
    state.source = "strava"
    errors = {}
    first_day, last_day = _parse_day(first), _parse_day(last)
    if not first:
        errors["from"] = "Choose a from date."
    elif first_day is None:
        errors["from"] = "Choose a from date."
    if not last:
        errors["to"] = "Choose a to date."
    elif last_day is None:
        errors["to"] = "Choose a to date."
    if not errors and first_day > last_day:
        errors["dates"] = "From date is after to date."
    if errors:
        return HTMLResponse(side_html(errors=errors),
                            headers={"HX-Retarget": "#side", "HX-Reswap": "outerHTML"})
    state.fetch_form = {"from_date": first, "to_date": last, "include_commutes": include_commutes}
    _collect_finished()
    if not state.auth.connected:
        state.banner = banner_for(NotConnectedError("Not connected to Strava."))
        return HTMLResponse(main_html())
    if state.jobs.busy():
        return HTMLResponse(_busy_html())
    return _start("fetch", "Fetching from Strava",
                  lambda progress: fetch_rides(state.client, first_day, last_day,
                                               include_commutes, progress))


@app.post("/strava/fetch/stop", response_class=HTMLResponse)
def strava_fetch_stop(request: Request):
    state.jobs.cancel("fetch")
    return status(request)


@app.post("/strava/clear", response_class=HTMLResponse)
def strava_clear():
    """Forget the fetched rides, their choice, the dates and the wheel; keep sign-in, options and GPX files."""
    require_strava()
    _collect_finished()
    if state.jobs.busy():
        return HTMLResponse(_busy_html())
    state.fetch = None
    state.chosen = None
    state.fetch_form = dict(EMPTY_FETCH_FORM)
    state.result = None
    state.banner = None
    state.view = "empty"
    return HTMLResponse(main_html() + side_html(oob=True))


@app.post("/generate", response_class=HTMLResponse)
async def generate(request: Request):
    form = await request.form()
    _collect_finished()
    options, errors = parse_options(form)
    if options is None:
        return HTMLResponse(side_html(errors=errors, values=typed_values(form)),
                            headers={"HX-Retarget": "#side", "HX-Reswap": "outerHTML"})
    uploads, rides = dict(state.uploads), []
    if state.source == "strava":
        fetch = state.fetch
        ticked = {int(value) for value in form.getlist("ride") if value.isdigit()}
        usable = [ride for ride in (fetch.rides if fetch else []) if ride.has_gps]
        chosen = [ride for ride in usable if ride.id in ticked]
        if not chosen:
            return HTMLResponse(render("_rides.html", errors={"rides": "Choose at least one ride."}),
                                headers={"HX-Retarget": "#main", "HX-Reswap": "innerHTML"})
        state.chosen = {ride.id for ride in chosen}
        uploads = {}
        rides = [(ride, dict(fetch.streams[ride.id])) for ride in chosen]
    elif not uploads:
        return HTMLResponse(side_html(errors={"files": "Add at least one GPX file."},
                                      values=typed_values(form)),
                            headers={"HX-Retarget": "#side", "HX-Reswap": "outerHTML"})
    if state.jobs.busy():
        return HTMLResponse(_busy_html())
    state.options = options
    return _start("wheel", "Making wheel", _wheel_work(uploads, rides, options))


@app.get("/status", response_class=HTMLResponse)
def status(request: Request):
    finished = _collect_finished()
    if finished is None:
        return HTMLResponse(main_html())
    body = main_html() + side_html(oob=True)
    if finished.kind == "fetch":
        body += conn_html()
    toast = _finished_toast(finished)
    if toast:
        body += toast_html(toast)
    return HTMLResponse(body)


@app.get("/result/{name}")
def result_file(name: str, download: int = 0):
    if state.result is None or name not in state.result.files:
        raise HTTPException(status_code=404)
    headers = {"Content-Disposition": f'attachment; filename="{name}"'} if download else {}
    media_type = "image/png" if name.endswith(".png") else "text/html; charset=utf-8"
    return Response(state.result.files[name], media_type=media_type, headers=headers)
