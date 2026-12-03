import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import unittest
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

import gpxpy

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from web import strava


def token_response(access="a1", refresh="r1", expires_at=2_000_000_000, status=200):
    response = Mock(status_code=status)
    response.json.return_value = {"access_token": access, "refresh_token": refresh, "expires_at": expires_at}
    return response


def summary(id, sport_type="Ride", commute=False, start="2026-06-30T07:00:00Z",
            local="2026-06-30T09:00:00Z", polyline="abc"):
    return {
        "id": id,
        "name": f"Ride {id}",
        "sport_type": sport_type,
        "commute": commute,
        "start_date": start,
        "start_date_local": local,
        "distance": 52300.0,
        "total_elevation_gain": 640.0,
        "map": {"summary_polyline": polyline},
    }


class AuthTests(unittest.TestCase):
    def setUp(self):
        self.session = Mock()
        self.auth = strava.StravaAuth("123", "secret", session=self.session)

    def test_authorize_url_has_scope_redirect_and_state(self):
        url = self.auth.authorize_url("http://myserver:8001/strava/callback")
        query = parse_qs(urlsplit(url).query)
        self.assertEqual(query["scope"], ["activity:read_all"])
        self.assertEqual(query["redirect_uri"], ["http://myserver:8001/strava/callback"])
        self.assertEqual(query["state"], [self.auth.state])

    def test_complete_rejects_wrong_state(self):
        self.auth.authorize_url("http://x/strava/callback")
        with self.assertRaises(strava.StravaError):
            self.auth.complete("code", "wrong")
        self.session.post.assert_not_called()
        self.assertFalse(self.auth.connected)

    def test_complete_stores_tokens(self):
        self.auth.authorize_url("http://x/strava/callback")
        self.session.post.return_value = token_response()
        self.auth.complete("code", self.auth.state)
        self.assertTrue(self.auth.connected)
        self.assertEqual(self.auth.access_token(now=1_000), "a1")

    def test_expired_token_is_refreshed_and_new_refresh_token_kept(self):
        self.auth.tokens = strava.Tokens("old", "r1", expires_at=1_000)
        self.session.post.return_value = token_response("a2", "r2", 9_000)
        self.assertEqual(self.auth.access_token(now=1_000), "a2")
        self.assertEqual(self.auth.tokens.refresh_token, "r2")
        self.assertEqual(self.session.post.call_args.kwargs["data"]["grant_type"], "refresh_token")

    def test_failed_refresh_disconnects(self):
        self.auth.tokens = strava.Tokens("old", "r1", expires_at=1_000)
        self.session.post.return_value = token_response(status=400)
        with self.assertRaises(strava.NotConnectedError):
            self.auth.access_token(now=1_000)
        self.assertFalse(self.auth.connected)

class RideTests(unittest.TestCase):
    def test_ride_from_summary_reads_offset_and_gps(self):
        ride = strava.ride_from_summary(summary(1, start="2026-06-30T22:30:00Z", local="2026-07-01T00:30:00Z"))
        self.assertEqual(ride.utc_offset, timedelta(hours=2))
        self.assertEqual(ride.local_date, date(2026, 7, 1))
        self.assertTrue(ride.has_gps)
        self.assertFalse(strava.ride_from_summary(summary(2, polyline="")).has_gps)


class ListRidesTests(unittest.TestCase):
    def setUp(self):
        self.session = Mock()
        self.auth = strava.StravaAuth("123", "secret", session=self.session)
        self.auth.tokens = strava.Tokens("token", "refresh", expires_at=2_000_000_000)
        self.client = strava.StravaClient(self.auth, session=self.session)

    def client_with_pages(self, pages):
        responses = []
        for page in pages:
            response = Mock(status_code=200, headers={})
            response.json.return_value = page
            responses.append(response)
        self.session.get.side_effect = responses
        return self.client

    def test_keeps_only_cycling_and_drops_commutes_by_default(self):
        page = [summary(1), summary(2, sport_type="Run"), summary(3, commute=True), summary(4, sport_type="GravelRide")]
        rides, _ = self.client_with_pages([page]).list_rides(date(2026, 6, 28), date(2026, 7, 6), False)
        self.assertEqual([r.id for r in rides], [1, 4])

    def test_includes_commutes_when_asked(self):
        rides, _ = self.client_with_pages([[summary(1), summary(3, commute=True)]]).list_rides(
            date(2026, 6, 28), date(2026, 7, 6), True)
        self.assertEqual([r.id for r in rides], [1, 3])

    def test_list_rides_fetches_next_page_when_page_is_full(self):
        full = [summary(i, polyline="") for i in range(200)]
        client = self.client_with_pages([full, [summary(500)]])
        rides, _ = client.list_rides(date(2026, 1, 1), date(2026, 12, 31), False)
        self.assertEqual(len(rides), 201)
        self.assertEqual(self.session.get.call_count, 2)

    def test_stops_listing_once_more_than_85_rides_are_found(self):
        full = [summary(i) for i in range(200)]
        client = self.client_with_pages([full, full, [summary(500)]])
        rides, _ = client.list_rides(date(2010, 1, 1), date(2026, 12, 31), False)
        self.assertEqual(len(rides), 200)
        self.assertEqual(self.session.get.call_count, 1)

    def test_list_rides_reports_each_page_so_a_fetch_can_stop(self):
        full = [summary(i, sport_type="Run") for i in range(200)]
        pages = []
        self.client_with_pages([full, [summary(500)]]).list_rides(
            date(2026, 1, 1), date(2026, 12, 31), False, before_page=lambda: pages.append(1))
        self.assertEqual(len(pages), 2)

    def test_401_disconnects(self):
        self.session.get.return_value = Mock(status_code=401, headers={})
        with self.assertRaises(strava.NotConnectedError):
            self.client.list_rides(date(2026, 6, 28), date(2026, 7, 6), False)
        self.assertFalse(self.auth.connected)


class QuotaTests(unittest.TestCase):
    NOW = datetime(2026, 7, 6, 14, 7, tzinfo=timezone(timedelta(hours=2)))

    def test_parse_quota(self):
        self.assertEqual(strava.parse_quota({"X-ReadRateLimit-Usage": "31,450", "X-ReadRateLimit-Limit": "100,1000"}),
                         strava.Quota(31, 100, 450, 1000))
        self.assertIsNone(strava.parse_quota({}))

    def test_enough_quota_passes(self):
        strava.check_quota(strava.Quota(0, 100, 0, 1000), 85, self.NOW)

    def test_reserve_is_kept_for_other_apps(self):
        with self.assertRaises(strava.RateLimitError) as caught:
            strava.check_quota(strava.Quota(6, 100, 0, 1000), 85, self.NOW)
        self.assertEqual(caught.exception.retry_at, self.NOW.replace(minute=15))
        self.assertEqual(caught.exception.needed, 85)

    def test_daily_limit_waits_for_utc_midnight(self):
        with self.assertRaises(strava.RateLimitError) as caught:
            strava.check_quota(strava.Quota(0, 100, 950, 1000), 50, self.NOW)
        self.assertEqual(caught.exception.retry_at, datetime(2026, 7, 7, 2, 0, tzinfo=self.NOW.tzinfo))

    def test_next_quarter_hour_on_the_mark(self):
        self.assertEqual(strava.next_quarter_hour(self.NOW.replace(minute=15, second=0)), self.NOW.replace(minute=30))

class StreamsToGpxTests(unittest.TestCase):
    def test_gpx_uses_local_date_after_midnight(self):
        ride = strava.ride_from_summary(summary(7, start="2026-06-30T22:30:00Z", local="2026-07-01T00:30:00Z"))
        streams = {"latlng": {"data": [[60.0, 10.0], [60.01, 10.0]]}, "time": {"data": [0, 600]},
                   "altitude": {"data": [100.0, 110.0]}}
        parsed = gpxpy.parse(strava.streams_to_gpx(ride, streams))
        self.assertEqual(parsed.tracks[0].name, ride.name)
        self.assertEqual(parsed.get_time_bounds().start_time.strftime("%Y-%m-%d"), "2026-07-01")
        self.assertEqual(parsed.get_duration(), 600)

    def test_missing_altitude_gives_points_without_elevation(self):
        ride = strava.ride_from_summary(summary(8))
        streams = {"latlng": {"data": [[60.0, 10.0]]}, "time": {"data": [0]}}
        point = gpxpy.parse(strava.streams_to_gpx(ride, streams)).tracks[0].segments[0].points[0]
        self.assertIsNone(point.elevation)

    def test_streams_without_latlng_give_a_track_without_points(self):
        ride = strava.ride_from_summary(summary(9))
        parsed = gpxpy.parse(strava.streams_to_gpx(ride, {"time": {"data": [0, 1]}}))
        self.assertEqual(parsed.get_points_no(), 0)

    def test_streams_of_unequal_length_stop_at_the_shortest(self):
        ride = strava.ride_from_summary(summary(10))
        streams = {"latlng": {"data": [[60.0, 10.0], [60.01, 10.0], [60.02, 10.0]]},
                   "time": {"data": [0, 600]}, "altitude": {"data": [100.0]}}
        points = gpxpy.parse(strava.streams_to_gpx(ride, streams)).tracks[0].segments[0].points
        self.assertEqual([(p.elevation, p.time.minute) for p in points], [(100.0, 0), (None, 10)])

    def test_gpx_file_name(self):
        ride = strava.ride_from_summary(summary(8))
        self.assertEqual(strava.gpx_file_name(ride), "2026-06-30_8.gpx")


class FetchRidesTests(unittest.TestCase):
    def test_fetches_streams_for_usable_rides_and_reports_progress(self):
        client = Mock()
        rides = [strava.ride_from_summary(summary(1)), strava.ride_from_summary(summary(2, polyline=""))]
        client.list_rides.return_value = (rides, strava.Quota(0, 100, 0, 1000))
        client.fetch_streams.return_value = {"latlng": {"data": []}, "time": {"data": []}}
        calls = []
        result = strava.fetch_rides(client, date(2026, 6, 28), date(2026, 7, 6), False,
                                    lambda *a: calls.append(a), now=lambda: QuotaTests.NOW)
        self.assertEqual(calls, [(0, None, "Finding rides"), (1, 1, rides[0].name)])
        self.assertEqual(list(result.streams), [1])
        self.assertEqual(len(result.rides), 2)

    def test_more_than_85_usable_rides_is_refused_before_streams(self):
        client = Mock()
        client.list_rides.return_value = ([strava.ride_from_summary(summary(i)) for i in range(86)], None)
        with self.assertRaises(strava.TooManyRidesError) as caught:
            strava.fetch_rides(client, date(2026, 1, 1), date(2026, 12, 31), False, lambda *a: None)
        self.assertEqual(caught.exception.count, 86)
        self.assertEqual(str(caught.exception), "More than 85 rides found. At most 85 can be fetched "
                                                "at a time. Choose a shorter period.")
        client.fetch_streams.assert_not_called()


if __name__ == "__main__":
    unittest.main()
