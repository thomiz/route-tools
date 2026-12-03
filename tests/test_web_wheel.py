import sys
import tempfile
from datetime import date
from pathlib import Path
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_transit import point, write_gpx, white_tiles
from web import wheel


class OptionsTests(unittest.TestCase):
    def test_defaults(self):
        options, errors = wheel.parse_options({})
        self.assertEqual(errors, {})
        self.assertEqual(options, wheel.DEFAULT_OPTIONS)

    def test_transparent_theme_only_with_transparent_background(self):
        options, _ = wheel.parse_options({"background": "white", "transparent_theme": "dark"})
        self.assertIsNone(options.transparent_theme)
        options, _ = wheel.parse_options({"background": "transparent", "transparent_theme": "dark"})
        self.assertEqual(options.transparent_theme, "dark")
        options, _ = wheel.parse_options({"background": "transparent"})
        self.assertEqual(options.transparent_theme, "light")

    def test_rejects_bad_values_with_messages(self):
        options, errors = wheel.parse_options(
            {"map_scale": "450", "transit_gap_min": "0", "transit_min_km": "-1", "output": "gif"})
        self.assertIsNone(options)
        self.assertEqual(errors, {
            "map_scale": "Map scale must be between 100 and 400 %.",
            "transit_gap_min": "Pause must be more than 0 minutes.",
            "transit_min_km": "Distance cannot be negative.",
            "output": "Choose one of the options.",
        })

    def test_map_scale_ignored_for_interactive_output(self):
        options, errors = wheel.parse_options({"output": "html", "map_scale": "999"})
        self.assertEqual(errors, {})
        self.assertEqual(options.map_scale, 100.0)

    def test_describe_options(self):
        self.assertEqual(wheel.describe_options(wheel.DEFAULT_OPTIONS),
                         "PNG image · Dark · Map scale 100 % · Train or ferry 10 min, 1 km")
        options, _ = wheel.parse_options({"output": "html", "background": "transparent",
                                          "transparent_theme": "dark", "transit_between_files": "on",
                                          "transit_gap_min": "15", "transit_min_km": "2.5"})
        self.assertEqual(wheel.describe_options(options),
                         "Interactive pages · Transparent, for dark backgrounds · "
                         "Train or ferry 15 min, 2.5 km, also between rides")


class GpxNameTests(unittest.TestCase):
    def test_is_gpx_name(self):
        self.assertTrue(wheel.is_gpx_name("Tur.GPX"))
        self.assertFalse(wheel.is_gpx_name("notes.txt"))
        self.assertFalse(wheel.is_gpx_name("ride.fit.gz"))

    def test_safe_gpx_name_lowercases_extension_and_strips_folders(self):
        taken = set()
        self.assertEqual(wheel.safe_gpx_name("Tur.GPX", taken), "Tur.gpx")
        self.assertEqual(wheel.safe_gpx_name("../evil.gpx", taken), "evil.gpx")
        self.assertEqual(wheel.safe_gpx_name("C:\\rides\\day 1.gpx", taken), "day 1.gpx")
        self.assertEqual(wheel.safe_gpx_name(".hidden.gpx", taken), "hidden.gpx")

    def test_safe_gpx_name_replaces_unsafe_characters(self):
        self.assertEqual(wheel.safe_gpx_name("Tobermory: 🌨.gpx", set()), "Tobermory_ _.gpx")

    def test_safe_gpx_name_numbers_duplicates(self):
        taken = set()
        names = [wheel.safe_gpx_name("day.gpx", taken) for _ in range(3)]
        self.assertEqual(names, ["day.gpx", "day-2.gpx", "day-3.gpx"])
        self.assertEqual(wheel.safe_gpx_name(".gpx", taken), "ride.gpx")

class MakeWheelTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name)
        write_gpx(self.folder / "a.gpx",
                  [[point(60 + i * 0.001, i * 60, 10 + i) for i in range(11)]])
        write_gpx(self.folder / "b.gpx",
                  [[point(60 + i * 0.001, i * 60, 10 + i, date="2026-05-02") for i in range(11)]])

    def tearDown(self):
        self.tmp.cleanup()

    @patch.object(wheel.load_generator().requests, "get", return_value=white_tiles())
    def test_png_result_has_file_totals_and_dates(self, _get):
        result = wheel.make_wheel(self.folder, wheel.DEFAULT_OPTIONS)
        self.assertEqual(result.kind, "png")
        self.assertEqual(list(result.files), ["activity_wheel.png"])
        self.assertTrue(result.files["activity_wheel.png"].startswith(b"\x89PNG"))
        self.assertEqual(result.totals.rides, 2)
        self.assertGreater(result.totals.distance_km, 0)
        self.assertEqual((result.first_date, result.last_date), (date(2026, 5, 1), date(2026, 5, 2)))

    def test_html_result_has_both_pages(self):
        options, _ = wheel.parse_options({"output": "html"})
        result = wheel.make_wheel(self.folder, options)
        self.assertEqual(sorted(result.files), ["activity_wheel.html", "activity_wheel_day.html"])
        self.assertIn(b"activity_wheel_day.html", result.files["activity_wheel.html"])

    def test_folder_without_tracks_raises(self):
        with tempfile.TemporaryDirectory() as empty:
            with self.assertRaises(wheel.NoTracksError):
                wheel.make_wheel(Path(empty), wheel.DEFAULT_OPTIONS)

    def test_generator_file_is_untouched_by_loading(self):
        self.assertIs(wheel.load_generator(), wheel.load_generator())


if __name__ == "__main__":
    unittest.main()
