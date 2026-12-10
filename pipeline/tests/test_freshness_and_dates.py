"""Content-age report and the source's own update date."""
from types import SimpleNamespace

from pipeline import build_data, freshness

TC = {"freshness": {"default_lag": 2, "aging_after": 1, "old_after": 5},
      "sources": {"live": {"lag": 1}, "frozen": {"lag": 2}}}


def model(obs, indicators):
    return SimpleNamespace(obs=obs, indicators=indicators,
                           sources={"live": {"publisher": "Live Inc"}, "frozen": {"publisher": "Frozen Ltd"}})


def test_each_source_is_graded_on_its_newest_year():
    m = model(
        {("A", "x"): [(2023, 1.0, "measured"), (2024, 1.0, "measured")],      # live: newest 2024, age 2, lag 1 -> ok
         ("A", "y"): [(2016, 1.0, "measured")],                               # frozen: newest 2016, age 10, lag 2 -> stale
         ("A", "z"): [(2024, 1.0, "measured")]},
        {"x": {"source": "live"}, "y": {"source": "frozen"}, "z": {"source": "live"}})
    rows = {r["source_id"]: r for r in freshness.report(m, 2026, TC)}
    assert rows["live"]["status"] == "ok" and rows["live"]["indicators"] == 2
    assert rows["frozen"]["status"] == "stale" and rows["frozen"]["stale"] == 1


def test_a_source_is_late_between_the_two_limits():
    m = model({("A", "y"): [(2021, 1.0, "measured")]}, {"y": {"source": "frozen"}})     # age 5, lag 2: > 3, <= 7
    assert freshness.report(m, 2026, TC)[0]["status"] == "late"


def test_forecasts_do_not_count_as_fresh_data():
    m = model({("A", "y"): [(2016, 1.0, "measured"), (2100, 9.0, "forecast")]}, {"y": {"source": "frozen"}})
    assert freshness.report(m, 2026, TC)[0]["newest_year"] == 2016


def test_stale_sources_sort_first():
    m = model({("A", "x"): [(2025, 1.0, "measured")], ("A", "y"): [(2010, 1.0, "measured")]},
              {"x": {"source": "live"}, "y": {"source": "frozen"}})
    assert [r["source_id"] for r in freshness.report(m, 2026, TC)] == ["frozen", "live"]


def test_only_a_real_date_supplied_by_the_source_is_kept():
    assert build_data._iso_date("2026-03-04") == "2026-03-04"
    for bad in (None, "", "2026-13-40", "yesterday", 20260304):
        assert build_data._iso_date(bad) is None


def test_newest_update_date_per_source_and_none_when_not_supplied():
    rel = {"a@1": {"source_id": "a", "updated_on": "2026-01-01"}, "a@2": {"source_id": "a", "updated_on": "2026-02-01"},
           "b@1": {"source_id": "b", "updated_on": None}, "c@1": {"source_id": "c"}}
    assert build_data.source_updated_on(rel) == {"a": "2026-02-01"}
