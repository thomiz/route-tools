"""Wheel options from the form, their English description, and safe GPX file names."""
import importlib.util
import re
import types
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import matplotlib

OUTPUTS = ("png", "html")
BACKGROUNDS = ("dark", "white", "transparent")
THEMES = ("light", "dark")
CHOOSE_ONE = "Choose one of the options."
MAP_SCALE_ERROR = "Map scale must be between 100 and 400 %."
PAUSE_ERROR = "Pause must be more than 0 minutes."
DISTANCE_ERROR = "Distance cannot be negative."


@dataclass(frozen=True)
class WheelOptions:
    output: str
    background: str
    transparent_theme: str | None
    map_scale: float
    transit_gap_min: float
    transit_min_km: float
    transit_between_files: bool


DEFAULT_OPTIONS = WheelOptions("png", "dark", None, 100.0, 10.0, 1.0, False)


def _field(form, name, default):
    value = form.get(name)
    return default if value in (None, "") else value


def _number(form, name, default):
    try:
        return float(_field(form, name, default))
    except (TypeError, ValueError):
        return None


def parse_options(form):
    errors = {}

    output = _field(form, "output", "png")
    if output not in OUTPUTS:
        errors["output"] = CHOOSE_ONE

    background = _field(form, "background", "dark")
    if background not in BACKGROUNDS:
        errors["background"] = CHOOSE_ONE

    transparent_theme = None
    if background == "transparent":
        transparent_theme = _field(form, "transparent_theme", "light")
        if transparent_theme not in THEMES:
            errors["transparent_theme"] = CHOOSE_ONE

    map_scale = DEFAULT_OPTIONS.map_scale
    if output != "html":
        map_scale = _number(form, "map_scale", map_scale)
        if map_scale is None or not 100 <= map_scale <= 400:
            errors["map_scale"] = MAP_SCALE_ERROR

    transit_gap_min = _number(form, "transit_gap_min", DEFAULT_OPTIONS.transit_gap_min)
    if transit_gap_min is None or not transit_gap_min > 0:
        errors["transit_gap_min"] = PAUSE_ERROR

    transit_min_km = _number(form, "transit_min_km", DEFAULT_OPTIONS.transit_min_km)
    if transit_min_km is None or not transit_min_km >= 0:
        errors["transit_min_km"] = DISTANCE_ERROR

    transit_between_files = form.get("transit_between_files") == "on"

    if errors:
        return None, errors
    return WheelOptions(output, background, transparent_theme, map_scale,
                        transit_gap_min, transit_min_km, transit_between_files), {}


def background_words(options):
    if options.background == "transparent":
        return f"Transparent, for {options.transparent_theme or 'light'} backgrounds"
    return "Dark" if options.background == "dark" else "White"


def describe_options(options):
    parts = ["PNG image" if options.output == "png" else "Interactive pages", background_words(options)]
    if options.output == "png":
        parts.append(f"Map scale {options.map_scale:g} %")
    transit = f"Train or ferry {options.transit_gap_min:g} min, {options.transit_min_km:g} km"
    if options.transit_between_files:
        transit += ", also between rides"
    parts.append(transit)
    return " · ".join(parts)


def is_gpx_name(filename):
    return bool(filename) and filename.lower().endswith(".gpx")


def safe_gpx_name(filename, taken):
    name = re.split(r"[/\\]", filename or "")[-1]
    if name.lower().endswith(".gpx"):
        name = name[:-4]
    name = re.sub(r"[^A-Za-z0-9._\- ]", "_", name)
    name = name.lstrip(". ")
    if not name:
        name = "ride"
    candidate = f"{name}.gpx"
    number = 2
    while candidate in taken:
        candidate = f"{name}-{number}.gpx"
        number += 1
    taken.add(candidate)
    return candidate


GENERATOR_PATH = Path(__file__).resolve().parents[1] / "generate-wheel.py"
PNG_NAME = "activity_wheel.png"
HTML_NAME = "activity_wheel.html"
DAY_NAME = "activity_wheel_day.html"
_generator = None


class NoTracksError(Exception):
    """Raised when the generator found no valid GPX tracks in the folder."""


@dataclass(frozen=True)
class Totals:
    distance_km: float
    elev_gain_m: float
    rides: int
    elapsed: str
    transit_km: float


@dataclass(frozen=True)
class WheelResult:
    kind: str
    files: dict[str, bytes]
    totals: Totals
    first_date: date | None
    last_date: date | None


def load_generator() -> types.ModuleType:
    global _generator
    if _generator is None:
        matplotlib.use("Agg")
        spec = importlib.util.spec_from_file_location("generate_wheel", GENERATOR_PATH)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _generator = module
    return _generator


def _transit_arguments(options):
    return {
        "transit_gap_s": options.transit_gap_min * 60,
        "transit_min_m": options.transit_min_km * 1000,
        "transit_between_files": options.transit_between_files,
    }


def _first_last_dates(activities):
    dates = []
    for activity in activities:
        try:
            dates.append(date.fromisoformat(activity["date"]))
        except (TypeError, ValueError):
            continue
    return (min(dates), max(dates)) if dates else (None, None)


def make_wheel(gpx_dir: Path, options: WheelOptions) -> WheelResult:
    generator = load_generator()
    transit = _transit_arguments(options)
    out = gpx_dir / "out"
    out.mkdir(parents=True, exist_ok=True)

    if options.output == "png":
        kind, names = "png", [PNG_NAME]
        generator.create_activity_wheel(
            str(gpx_dir), str(out / PNG_NAME), options.background, options.transparent_theme,
            map_scale=options.map_scale, **transit)
    else:
        kind, names = "html", [HTML_NAME, DAY_NAME]
        generator.create_interactive_wheel(
            str(gpx_dir), str(out / HTML_NAME), options.background, options.transparent_theme,
            **transit)

    if not all((out / name).exists() for name in names):
        raise NoTracksError("No valid GPX tracks found.")

    activities, _, _ = generator.parse_gpx_folder(str(gpx_dir), **transit)
    summary = generator.summarize(activities)
    totals = Totals(summary["distance_km"], summary["elev_gain_m"], len(activities),
                    summary["elapsed"], summary["transit_km"])
    first_date, last_date = _first_last_dates(activities)
    files = {name: (out / name).read_bytes() for name in names}
    return WheelResult(kind, files, totals, first_date, last_date)
