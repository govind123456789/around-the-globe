"""The risk-index method text must agree with the code (WM-15)."""
import re

import jinja2

from pipeline import geopolitics
from pipeline.config import CONTENT, ROOT

DOC = (CONTENT / "methodology" / "geopolitical-risk-index.md").read_text(encoding="utf-8")


def test_weights_sum_to_one_and_doc_names_the_top_weight():
    assert abs(sum(w for *_, w in geopolitics.RISK_WEIGHTS) - 1) < 1e-9
    top = max(geopolitics.RISK_WEIGHTS, key=lambda t: t[2])
    assert f"{round(100 * top[2])}%" in DOC and top[0] == "conflict"
    for _, _, w in geopolitics.RISK_WEIGHTS:
        assert f"{round(100 * w)}%" in DOC


def test_bands_text_and_doc_table_match_code():
    assert geopolitics.band_text() == "low under 25, elevated 25–40, high 40–55, very high 55+"
    row = next(l for l in DOC.splitlines() if l.startswith("| Bands"))
    assert "Under 25, 25–40, 40–55, 55+" in row


def test_doc_minimum_population_matches_code():
    src = (ROOT / "pipeline" / "geopolitics.py").read_text(encoding="utf-8")
    assert "pop < 100_000" in src and "100,000 people are left out" in DOC


def test_risk_template_parses_and_names_four_measures():
    text = (ROOT / "site" / "templates" / "geo_risk.html").read_text(encoding="utf-8")
    jinja2.Environment().parse(text)
    assert "four published measures" in text and "news tone" not in text
    assert len(geopolitics.RISK_WEIGHTS) == 4
