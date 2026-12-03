"""Small pure helpers that format numbers and dates for the UI, in English."""
from datetime import date

WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun",
          "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def km(value: float) -> str:
    return f"{value:,.1f} km"


def metres(value: float) -> str:
    return f"{value:,.0f} m"


def ride_date(day: date) -> str:
    return f"{WEEKDAYS[day.weekday()]} {day.day} {MONTHS[day.month - 1]} {day.year}"


def date_range(first: date, last: date) -> str:
    if first == last:
        return ride_date(first)
    if first.year == last.year:
        return (f"{WEEKDAYS[first.weekday()]} {first.day} {MONTHS[first.month - 1]}"
                f" to {ride_date(last)}")
    return f"{ride_date(first)} to {ride_date(last)}"


def file_size(size: int) -> str:
    if size < 1_000_000:
        return f"{max(1, round(size / 1000)):,} KB"
    return f"{size / 1_000_000:,.1f} MB"
