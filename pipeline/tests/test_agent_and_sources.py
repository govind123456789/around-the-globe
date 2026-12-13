"""Agent files, source reliability data and the miss/failure split in fetch."""
import json
import re
from pathlib import Path

import pytest
import yaml

from pipeline import agent_files, fetch

DATA = Path(__file__).resolve().parents[2] / "data"
CFG = {"name": "Around the Globe", "tagline": "Measure anything.", "base_url": "https://example.org/",
       "repo_url": "https://github.com/x/y", "data_licence": "CC BY 4.0", "code_licence": "AGPL-3.0"}
STATS = {"release": "2026-11-10", "countries": 217, "indicators": 181, "rankings": 52}


def test_llms_txt_states_the_release_and_links_to_the_api():
    t = agent_files.llms_txt(CFG, STATS)
    assert t.startswith("# Around the Globe")
    assert "217 countries" in t and "2026-11-10" in t and "https://example.org/v1/latest/manifest.json" in t
    assert "//v1" not in t.replace("https://", "")           # base_url's trailing slash is handled


def test_every_skill_has_a_file_a_unique_name_and_a_known_endpoint():
    names = [s[0] for s in agent_files.SKILLS]
    assert len(names) == len(set(names))
    out = agent_files.files(CFG, STATS)
    for n in names:
        md = out[f"skills/{n}/SKILL.md"]
        assert md.startswith(f"---\nname: {n}\n") and "GET https://example.org/v1/" in md
    index = json.loads(out[".well-known/agent-skills/index.json"])
    assert [s["name"] for s in index["skills"]] == names


def test_skill_endpoints_exist_in_the_openapi_description():
    spec = yaml.safe_load((Path(__file__).resolve().parents[2] / "docs" / "05-openapi.yaml").read_text(encoding="utf-8"))
    patterns = []
    for path in spec["paths"]:
        rx = re.escape(path.replace("{release}", "latest").replace("{type}", "country"))
        patterns.append(re.compile("^" + re.sub(r"\\\{[a-z_0-9]+\\\}", "[^/]+", rx) + "$"))
    for s in agent_files.SKILLS:
        concrete = re.sub(r"\{[A-Za-z0-9_]+\}", "X", s[2].removeprefix("/v1"))
        assert any(p.match(concrete) for p in patterns), s[2]


def test_every_source_has_a_reliability_entry_with_a_valid_basis():
    lic = {s["source_id"] for s in yaml.safe_load((DATA / "licences.yaml").read_text(encoding="utf-8"))["sources"]}
    rel = yaml.safe_load((DATA / "source_reliability.yaml").read_text(encoding="utf-8"))["sources"]
    assert lic == set(rel)
    for sid, r in rel.items():
        assert r["basis"] in {"statistical", "modelled", "survey", "machine", "curated", "community"}, sid
        assert isinstance(r["state_affiliated"], bool) and r["caveat"], sid


class FakeResponse:
    def __init__(self, status):
        self.status_code, self.content = status, b""


def test_404_is_a_miss_and_is_not_retried(monkeypatch):
    calls = []
    monkeypatch.setattr(fetch.session, "get", lambda *a, **k: calls.append(1) or FakeResponse(404))
    monkeypatch.setattr(fetch.time, "sleep", lambda s: None)
    with pytest.raises(fetch.SourceMiss):
        fetch._get("https://example.org/x")
    assert len(calls) == 1


def test_server_errors_are_a_failure_after_retries(monkeypatch):
    calls = []
    monkeypatch.setattr(fetch.session, "get", lambda *a, **k: calls.append(1) or FakeResponse(503))
    monkeypatch.setattr(fetch.time, "sleep", lambda s: None)
    with pytest.raises(fetch.SourceFailure):
        fetch._get("https://example.org/x", attempts=3)
    assert len(calls) == 3


def test_miss_and_failure_are_still_runtime_errors():
    assert issubclass(fetch.SourceMiss, RuntimeError) and issubclass(fetch.SourceFailure, RuntimeError)


def test_agents_and_mcp_pages_say_what_exists_and_what_does_not():
    out = agent_files.files(CFG, STATS)
    assert "https://example.org/llms.txt" in out["agents.md"] and "217 countries" in out["agents.md"]
    assert "/mcp" in out["mcp-server.md"] and "pipeline.mcp_server" in out["mcp-server.md"] and "not available" not in out["mcp-server.md"].lower()
    assert "/mcp" in out["agents.md"] and "no MCP server" not in out["agents.md"]
    assert "agents.md" in out["llms.txt"] and "mcp-server.md" in out["llms.txt"]
