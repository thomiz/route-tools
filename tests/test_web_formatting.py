import sys
from datetime import date
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from web import formatting


class FormattingTests(unittest.TestCase):
    def test_km(self):
        self.assertEqual(formatting.km(52.34), "52.3 km")
        self.assertEqual(formatting.km(1284.0), "1,284.0 km")

    def test_metres(self):
        self.assertEqual(formatting.metres(1140.4), "1,140 m")

    def test_ride_date_has_weekday_and_year(self):
        self.assertEqual(formatting.ride_date(date(2026, 6, 30)), "Tue 30 Jun 2026")
        self.assertEqual(formatting.ride_date(date(2026, 7, 6)), "Mon 6 Jul 2026")

    def test_date_range(self):
        self.assertEqual(formatting.date_range(date(2026, 6, 30), date(2026, 7, 6)),
                         "Tue 30 Jun to Mon 6 Jul 2026")
        self.assertEqual(formatting.date_range(date(2025, 12, 30), date(2026, 1, 2)),
                         "Tue 30 Dec 2025 to Fri 2 Jan 2026")
        self.assertEqual(formatting.date_range(date(2026, 7, 6), date(2026, 7, 6)), "Mon 6 Jul 2026")

    def test_file_size(self):
        self.assertEqual(formatting.file_size(1_900_000), "1.9 MB")
        self.assertEqual(formatting.file_size(820_400), "820 KB")
        self.assertEqual(formatting.file_size(300), "1 KB")


if __name__ == "__main__":
    unittest.main()
