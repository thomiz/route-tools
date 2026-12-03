"""Strava sign-in and token handling. Tokens live in memory only, never on disk."""
import secrets
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Callable, Mapping
from urllib.parse import urlencode

import gpxpy
import gpxpy.gpx
import requests

AUTHORIZE_URL = "https://www.strava.com/oauth/authorize"
TOKEN_URL = "https://www.strava.com/oauth/token"
API_URL = "https://www.strava.com/api/v3"
SCOPE = "activity:read_all"


class StravaError(Exception):
    """Raised for anything the user should see as a Strava problem."""


class NotConnectedError(StravaError):
    pass


@dataclass
class Tokens:
    access_token: str
    refresh_token: str
    expires_at: int


class StravaAuth:
    def __init__(self, client_id, client_secret, session=requests):
        self.client_id = client_id
        self.client_secret = client_secret
        self.session = session
        self.state = None
        self.tokens = None

    @property
    def connected(self):
        return self.tokens is not None

    def authorize_url(self, redirect_uri):
        self.state = secrets.token_urlsafe(16)
        query = urlencode({
            "client_id": self.client_id,
            "response_type": "code",
            "redirect_uri": redirect_uri,
            "approval_prompt": "auto",
            "scope": SCOPE,
            "state": self.state,
        })
        return f"{AUTHORIZE_URL}?{query}"

    def complete(self, code, state):
        stored = self.state
        self.state = None
        if not stored or state != stored:
            raise StravaError("Strava sign-in could not be checked. Connect again.")
        try:
            response = self.session.post(TOKEN_URL, data={
                "client_id": self.client_id,
                "client_secret": self.client_secret,
                "code": code,
                "grant_type": "authorization_code",
            }, timeout=15)
        except requests.RequestException as exc:
            raise StravaError("Strava sign-in failed. Connect again.") from exc
        if response.status_code != 200:
            raise StravaError("Strava sign-in failed. Connect again.")
        self.tokens = self._tokens(response.json())

    def access_token(self, now=None):
        if self.tokens is None:
            raise NotConnectedError("Not connected to Strava.")
        now = time.time() if now is None else now
        if self.tokens.expires_at - 60 <= now:
            self._refresh()
        return self.tokens.access_token

    def disconnect(self):
        self.tokens = None

    def _refresh(self):
        try:
            response = self.session.post(TOKEN_URL, data={
                "client_id": self.client_id,
                "client_secret": self.client_secret,
                "refresh_token": self.tokens.refresh_token,
                "grant_type": "refresh_token",
            }, timeout=15)
        except requests.RequestException as exc:
            self.tokens = None
            raise NotConnectedError("Strava did not accept the renewed sign-in.") from exc
        if response.status_code != 200:
            self.tokens = None
            raise NotConnectedError("Strava did not accept the renewed sign-in.")
        self.tokens = self._tokens(response.json())

    @staticmethod
    def _tokens(payload):
        return Tokens(payload["access_token"], payload["refresh_token"], payload["expires_at"])


CYCLING_TYPES = frozenset({
    "Ride", "GravelRide", "MountainBikeRide", "EBikeRide",
    "EMountainBikeRide", "VirtualRide", "Velomobile", "Handcycle",
})
MAX_RIDES = 85
QUOTA_RESERVE = 10
PAGE_SIZE = 200
UNREACHABLE = "Strava could not be reached. Check the server's internet connection and try again."


class RateLimitError(StravaError):
    def __init__(self, message, retry_at, needed=None):
        super().__init__(message)
        self.retry_at = retry_at
        self.needed = needed


class TooManyRidesError(StravaError):
    def __init__(self, message, count):
        super().__init__(message)
        self.count = count


@dataclass(frozen=True)
class Ride:
    id: int
    name: str
    sport_type: str
    commute: bool
    start: datetime
    utc_offset: timedelta
    distance_m: float
    elevation_m: float
    has_gps: bool

    @property
    def local_date(self):
        return (self.start + self.utc_offset).date()


@dataclass(frozen=True)
class Quota:
    short_usage: int
    short_limit: int
    daily_usage: int
    daily_limit: int


def _parse_utc(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def ride_from_summary(item):
    start = _parse_utc(item["start_date"])
    local = datetime.fromisoformat(item["start_date_local"]).replace(tzinfo=None)
    return Ride(
        id=item["id"],
        name=item["name"],
        sport_type=item["sport_type"],
        commute=bool(item.get("commute")),
        start=start,
        utc_offset=local - start.replace(tzinfo=None),
        distance_m=float(item.get("distance") or 0.0),
        elevation_m=float(item.get("total_elevation_gain") or 0.0),
        has_gps=bool((item.get("map") or {}).get("summary_polyline")),
    )


def period_bounds(first, last):
    start = datetime.combine(first, datetime.min.time()).astimezone().timestamp()
    end = datetime.combine(last + timedelta(days=1), datetime.min.time()).astimezone().timestamp()
    return int(start), int(end)


def parse_quota(headers: Mapping[str, str]):
    usage = headers.get("X-ReadRateLimit-Usage")
    limit = headers.get("X-ReadRateLimit-Limit")
    if not usage or not limit:
        return None
    try:
        short_usage, daily_usage = (int(part) for part in usage.split(","))
        short_limit, daily_limit = (int(part) for part in limit.split(","))
    except (AttributeError, TypeError, ValueError):
        return None
    return Quota(short_usage, short_limit, daily_usage, daily_limit)


def next_quarter_hour(now):
    base = now.replace(second=0, microsecond=0)
    minute = (base.minute // 15 + 1) * 15
    if minute >= 60:
        return base.replace(minute=0) + timedelta(hours=1)
    return base.replace(minute=minute)


def next_utc_midnight(now):
    utc = now.astimezone(timezone.utc)
    midnight = datetime.combine(utc.date() + timedelta(days=1), datetime.min.time(), tzinfo=timezone.utc)
    return midnight.astimezone(now.tzinfo)


def check_quota(quota, needed, now):
    if quota is None:
        return
    if quota.daily_limit - quota.daily_usage - QUOTA_RESERVE < needed:
        retry = next_utc_midnight(now)
        raise RateLimitError(
            f"Strava's daily request limit is nearly used up. Try again after {retry:%H:%M}.",
            retry_at=retry, needed=needed)
    if quota.short_limit - quota.short_usage - QUOTA_RESERVE < needed:
        retry = next_quarter_hour(now)
        raise RateLimitError(
            f"Strava allows only a few more requests right now. Try again after {retry:%H:%M}.",
            retry_at=retry, needed=needed)


class StravaClient:
    def __init__(self, auth, session=requests):
        self.auth = auth
        self.session = session

    def _get(self, url, params):
        headers = {"Authorization": f"Bearer {self.auth.access_token()}"}
        try:
            response = self.session.get(url, params=params, headers=headers, timeout=30)
        except requests.RequestException as exc:
            raise StravaError(UNREACHABLE) from exc
        if response.status_code == 401:
            self.auth.disconnect()
            raise NotConnectedError("Strava did not accept the sign-in.")
        if response.status_code == 429:
            raise RateLimitError("Strava is rate limiting requests right now.",
                                 retry_at=next_quarter_hour(datetime.now().astimezone()))
        if response.status_code >= 400:
            raise StravaError(
                f"Strava answered with an error (HTTP {response.status_code}). Try again later.")
        return response

    def list_rides(self, first, last, include_commutes, before_page=lambda: None):
        """List the rides in the period, oldest first.

        Stops paging once more than `MAX_RIDES` rides with GPS are found, since such a
        fetch is refused anyway; `before_page` runs before each request.
        """
        after, before = period_bounds(first, last)
        rides = []
        quota = None
        page = 1
        while True:
            before_page()
            response = self._get(f"{API_URL}/athlete/activities", {
                "after": after, "before": before, "page": page, "per_page": PAGE_SIZE,
            })
            items = response.json()
            quota = parse_quota(response.headers)
            for item in items:
                if item.get("sport_type") not in CYCLING_TYPES:
                    continue
                if item.get("commute") and not include_commutes:
                    continue
                rides.append(ride_from_summary(item))
            if len(items) < PAGE_SIZE or sum(ride.has_gps for ride in rides) > MAX_RIDES:
                break
            page += 1
        rides.sort(key=lambda ride: ride.start)
        return rides, quota

    def fetch_streams(self, activity_id):
        response = self._get(f"{API_URL}/activities/{activity_id}/streams", {
            "keys": "latlng,altitude,time", "key_by_type": "true",
        })
        return response.json()


@dataclass
class FetchResult:
    rides: list[Ride]
    streams: dict[int, dict]


def fetch_rides(client, first, last, include_commutes, progress, now=lambda: datetime.now().astimezone()):
    progress(0, None, "Finding rides")
    rides, quota = client.list_rides(first, last, include_commutes,
                                     lambda: progress(0, None, "Finding rides"))
    usable = [ride for ride in rides if ride.has_gps]
    if len(usable) > MAX_RIDES:
        raise TooManyRidesError(
            f"More than {MAX_RIDES} rides found. At most {MAX_RIDES} can be fetched at a time. "
            "Choose a shorter period.", count=len(usable))
    check_quota(quota, len(usable), now())
    streams = {}
    for index, ride in enumerate(usable, start=1):
        progress(index, len(usable), ride.name)
        streams[ride.id] = client.fetch_streams(ride.id)
    return FetchResult(rides, streams)


def streams_to_gpx(ride, streams):
    """Write a ride's streams as GPX in the ride's own UTC offset.

    A missing stream counts as empty, and points stop where the position or time stream
    ends, so a ride with odd streams gives a short or empty track instead of an error.
    """
    gpx = gpxpy.gpx.GPX()
    track = gpxpy.gpx.GPXTrack(name=ride.name)
    gpx.tracks.append(track)
    segment = gpxpy.gpx.GPXTrackSegment()
    track.segments.append(segment)
    latlng = streams.get("latlng", {}).get("data", [])
    times = streams.get("time", {}).get("data", [])
    altitudes = streams.get("altitude", {}).get("data", [])
    start = ride.start.astimezone(timezone(ride.utc_offset))
    for index, ((latitude, longitude), seconds) in enumerate(zip(latlng, times)):
        point = gpxpy.gpx.GPXTrackPoint(
            latitude=latitude, longitude=longitude, time=start + timedelta(seconds=seconds))
        if index < len(altitudes):
            point.elevation = altitudes[index]
        segment.points.append(point)
    return gpx.to_xml()


def gpx_file_name(ride):
    return f"{ride.local_date.isoformat()}_{ride.id}.gpx"
