"""Date helpers shared by all modules. Everything is counted in Europe/Kyiv."""

from datetime import date, datetime
from zoneinfo import ZoneInfo

KYIV = ZoneInfo("Europe/Kyiv")


def today_kyiv(now=None):
    """Current date in Kyiv. `now` is an aware datetime (handy for tests)."""
    now = now or datetime.now(KYIV)
    return now.astimezone(KYIV).date()


def key(d):
    return d.isoformat()


def parse_date(s):
    return date.fromisoformat(s)


def plural(n, one, few, many):
    """Ukrainian plural: plural(5, "слово", "слова", "слів") -> "5 слів"."""
    if n % 10 == 1 and n % 100 != 11:
        return f"{n} {one}"
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return f"{n} {few}"
    return f"{n} {many}"
