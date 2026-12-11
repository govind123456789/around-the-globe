"""Which data release applied on a given date ("as of").

The API is static files, so there is no server to ask "what did the data say on 1 December?". Releases are dated and
never change (`/v1/releases/<date>/...`), so the answer is: the newest release published on or before that date.
This is the reference rule that the `get-data-as-of` skill and docs/05-openapi.yaml describe; clients apply it to
`/v1/releases.json`.

Idea borrowed from World Monitor's `as_of` convention (https://github.com/koala73/worldmonitor, AGPL-3.0): say which
observation matched and how far it is from the date asked for, rather than silently returning something close.
"""
from __future__ import annotations

from datetime import date


def _day(value: str) -> date:
    """Accept YYYY-MM-DD or a UTC timestamp ending in Z; only the date part is used."""
    text = value.strip()
    if text.endswith("Z") and "T" in text:
        text = text.split("T", 1)[0]
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise ValueError(f"not a date: {value!r} (use YYYY-MM-DD)") from None


def resolve(releases: list[str], requested: str, today: date | None = None) -> dict:
    """The release in force on `requested`, with how many days earlier it was published.

    Raises ValueError for an invalid date, a date in the future, or a date before the first release.
    """
    day = _day(requested)
    if day > (today or date.today()):
        raise ValueError(f"{requested} is in the future")
    candidates = sorted(r for r in releases if _day(r) <= day)
    if not candidates:
        first = min(releases, key=_day) if releases else None
        raise ValueError(f"no release on or before {requested}" + (f" (the first release is {first})" if first else ""))
    matched = candidates[-1]
    return {"requested": day.isoformat(), "matched_release": matched,
            "match_offset_days": (day - _day(matched)).days, "path": f"/v1/releases/{matched}/"}
