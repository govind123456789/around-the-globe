"""Is each source's data still moving? One row per source, from the newest observation of its indicators.

A source's own run date says nothing about its data: a feed can answer every week and still serve numbers that
stopped changing years ago. This looks at the years inside the data. The allowed age comes from data/trust.yaml:
the source's usual publication lag, plus `aging_after` (late) or `old_after` (stale), the same limits the
trust levels use, so the two always agree. Forecasts are left out: they look years ahead by design.

Idea borrowed from World Monitor's content-age contract (https://github.com/koala73/worldmonitor, AGPL-3.0).
"""
from __future__ import annotations

from . import trust


def newest_years(model) -> dict[str, int]:
    """Newest non-forecast observation year for each indicator."""
    out: dict[str, int] = {}
    for (_, ind), rows in model.obs.items():
        for year, _value, status in rows:
            if status != "forecast" and year > out.get(ind, 0):
                out[ind] = year
    return out


def _status(age: int, lag: int, tc: dict) -> str:
    if age > lag + tc["freshness"]["old_after"]:
        return "stale"
    if age > lag + tc["freshness"]["aging_after"]:
        return "late"
    return "ok"


def report(model, release_year: int, tc: dict | None = None) -> list[dict]:
    tc = tc or trust.cfg()
    newest = newest_years(model)
    by_source: dict[str, list[str]] = {}
    for ind_id, ind in model.indicators.items():
        if ind_id in newest:
            by_source.setdefault(ind["source"], []).append(ind_id)
    rows = []
    for sid, inds in by_source.items():
        lag = (tc["sources"].get(sid) or {}).get("lag", tc["freshness"]["default_lag"])
        ages = {i: release_year - newest[i] for i in inds}
        newest_year = max(newest[i] for i in inds)
        per = [_status(a, lag, tc) for a in ages.values()]
        rows.append({
            "source_id": sid, "publisher": model.sources.get(sid, {}).get("publisher", sid), "lag": lag,
            "newest_year": newest_year, "status": _status(release_year - newest_year, lag, tc),
            "indicators": len(inds), "late": per.count("late"), "stale": per.count("stale"),
        })
    order = {"stale": 0, "late": 1, "ok": 2}
    return sorted(rows, key=lambda r: (order[r["status"]], r["publisher"]))
