from datetime import date

import pytest

from pipeline import as_of

REL = ["2026-11-10", "2026-11-17", "2026-12-01"]
TODAY = date(2026, 12, 20)


def test_the_newest_release_on_or_before_the_date_is_used():
    assert as_of.resolve(REL, "2026-11-20", TODAY) == {
        "requested": "2026-11-20", "matched_release": "2026-11-17", "match_offset_days": 3, "path": "/v1/releases/2026-11-17/"}


def test_a_release_day_matches_itself_with_no_offset():
    assert as_of.resolve(REL, "2026-12-01", TODAY)["match_offset_days"] == 0


def test_after_the_last_release_the_last_one_still_applies():
    r = as_of.resolve(REL, "2026-12-20", TODAY)
    assert r["matched_release"] == "2026-12-01" and r["match_offset_days"] == 19


def test_timestamps_with_z_use_their_date():
    assert as_of.resolve(REL, "2026-11-17T23:59:59Z", TODAY)["matched_release"] == "2026-11-17"


def test_input_order_does_not_matter():
    assert as_of.resolve(list(reversed(REL)), "2026-11-12", TODAY)["matched_release"] == "2026-11-10"


@pytest.mark.parametrize("bad,msg", [("2026-11-01", "no release on or before"), ("2027-01-01", "future"),
                                     ("last week", "not a date"), ("2026-13-01", "not a date")])
def test_bad_dates_are_rejected_with_a_reason(bad, msg):
    with pytest.raises(ValueError, match=msg):
        as_of.resolve(REL, bad, TODAY)
