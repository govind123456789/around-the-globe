"""The MCP server reads the release files and never invents values (runs on a small fixture, no build needed)."""
import io
import json

import pytest

from pipeline import mcp_server as m

PROV = {"source": "worldbank", "source_licence": "CC BY 4.0", "source_url": "https://x", "retrieved_at": "2026-01-01T00:00:00Z"}


def _entity(eid, name, gdp=None, rank=None):
    latest = {"gdp": {"value": gdp, "year": 2022, "status": "measured", **PROV}} if gdp is not None else {}
    rankings = [{"ranking_id": "prosperity", "version": "1.0.0", "rank": rank, "is_tied": False, "of": 2,
                 "excluded_reason": None if rank else "too little data"}]
    return {"entity_id": eid, "type": "country", "name": name, "latest": latest, "series": {"gdp": [[2021, 1.0], [2022, gdp]]} if gdp else {},
            "rankings": rankings}


@pytest.fixture()
def store(tmp_path):
    def put(rel, obj):
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(obj), encoding="utf-8")
    refs = [{"entity_id": "IND", "type": "country", "slug": "india", "name": "India", "iso3": "IND"},
            {"entity_id": "NPL", "type": "country", "slug": "nepal", "name": "Nepal", "iso3": "NPL"}]
    put("entities/country.json", refs)
    put("entities/country/IND.json", _entity("IND", "India", 2500.0, 1))
    put("entities/country/NPL.json", _entity("NPL", "Nepal", None, None))
    put("indicators.json", [{"indicator_id": "gdp", "name": "GDP per person", "unit": "USD", "definition": "income per head",
                             "dimension": "economy", "direction": "higher_better", "source": "worldbank", "source_licence": "CC BY 4.0"}])
    put("rankings.json", [{"ranking_id": "prosperity", "name": "Prosperity"}])
    put("manifest.json", {"release": "2026-12-01"})
    return m.Store(str(tmp_path))


def text(res):
    return json.loads(res["content"][0]["text"])


def test_values_carry_source_year_and_licence(store):
    r = text(m.call_tool(store, "get_values", {"countries": ["india"], "indicators": ["gdp"]}))
    cell = r["results"][0]["values"]["gdp"]
    assert cell["value"] == 2500.0 and cell["year"] == 2022 and cell["source_licence"] == "CC BY 4.0"
    assert "CC BY 4.0" in r["cite"]


def test_missing_value_is_reported_not_estimated(store):
    cell = text(m.call_tool(store, "get_values", {"countries": ["NPL"], "indicators": ["gdp"]}))["results"][0]["values"]["gdp"]
    assert cell["value"] is None and "estimated" in cell["note"]


def test_history_returns_series(store):
    cell = text(m.call_tool(store, "get_values", {"countries": ["IND"], "indicators": ["gdp"], "history": True}))["results"][0]["values"]["gdp"]
    assert cell["series"] == [[2021, 1.0], [2022, 2500.0]]


def test_unknown_country_is_a_tool_error_with_hint(store):
    res = m.call_tool(store, "rank", {"country": "Indi"})
    assert res["isError"] and "India" in res["content"][0]["text"]


def test_rank_reports_exclusion_reason(store):
    r = text(m.call_tool(store, "rank", {"country": "Nepal"}))
    assert r["rankings"][0]["rank"] is None and r["rankings"][0]["excluded_reason"] == "too little data"
    assert text(m.call_tool(store, "rank", {"country": "India", "ranking": "Prosperity"}))["rankings"][0]["rank"] == 1


def test_compare_needs_two_and_groups_by_indicator(store):
    assert m.call_tool(store, "compare", {"countries": ["IND"], "indicators": ["gdp"]})["isError"]
    t = text(m.call_tool(store, "compare", {"countries": ["IND", "NPL"], "indicators": ["gdp"]}))
    assert set(t["by_indicator"]["gdp"]) == {"India", "Nepal"}


def test_search_and_bad_arguments(store):
    assert text(m.call_tool(store, "search_indicators", {"query": "gdp person"}))["matches"][0]["indicator_id"] == "gdp"
    assert m.call_tool(store, "search_indicators", {})["isError"]
    assert m.call_tool(store, "get_values", {"countries": [], "indicators": ["gdp"]})["isError"]


def test_protocol_roundtrip_over_stdio(store):
    lines = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
             {"jsonrpc": "2.0", "method": "notifications/initialized"},
             {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
             {"jsonrpc": "2.0", "id": 3, "method": "nope"}]
    out = io.StringIO()
    m.serve(store, io.StringIO("\n".join(json.dumps(x) for x in lines) + "\nnot json\n"), out)
    replies = [json.loads(x) for x in out.getvalue().splitlines()]
    assert [r["id"] for r in replies] == [1, 2, 3, None]  # the notification gets no reply
    assert {t["name"] for t in replies[1]["result"]["tools"]} == {"search_indicators", "get_values", "rank", "compare"}
    assert replies[2]["error"]["code"] == -32601 and replies[3]["error"]["code"] == -32700


def test_hosted_worker_lists_the_same_tools_as_the_local_server():
    """worker/mcp.js and pipeline/mcp_server.py must not drift apart."""
    import shutil
    import subprocess
    from pathlib import Path
    if not shutil.which("node"):
        pytest.skip("node is not installed")
    js = ("import { TOOLS } from './worker/mcp.js';"
          "console.log(JSON.stringify(Object.entries(TOOLS).map(([name, t]) => ({ name, description: t.description, inputSchema: t.inputSchema }))));")
    root = Path(__file__).resolve().parents[2]
    out = subprocess.run(["node", "--input-type=module", "-e", js], cwd=root, capture_output=True, text=True, check=True).stdout
    local = [{"name": n, "description": d, "inputSchema": s} for n, (_, d, s) in m.TOOLS.items()]
    assert json.loads(out) == local
    assert m.CITE in (root / "worker" / "mcp.js").read_text(encoding="utf-8")
