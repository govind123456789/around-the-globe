"""Read-only MCP server over the static release files (backlog WM-14 / API-02).

Run it against a built release folder or the live site:

    python -m pipeline.mcp_server --data dist/v1/latest
    python -m pipeline.mcp_server --data https://example.org/v1/latest

It speaks MCP over stdio (newline-delimited JSON-RPC 2.0) and uses only the standard library. There is no database
and no model: every answer is read straight from the release files, so it carries the source, year and licence that
those files hold. Nothing is estimated, and a missing value is reported as missing.

Design idea borrowed from World Monitor (https://github.com/koala73/worldmonitor, AGPL-3.0): a thin tool layer over
the existing data, with citation fields in every result. No code was copied.
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.request
from pathlib import Path

PROTOCOL = "2025-03-26"
NAME = "around-the-globe"
CITE = "Cite the source, year and licence shown with each value. Data licence CC BY 4.0."


class Store:
    """Loads JSON files from a folder or a base URL, and caches them."""

    def __init__(self, where: str):
        self.where = where.rstrip("/")
        self.remote = self.where.startswith(("http://", "https://"))
        self._cache: dict[str, object] = {}

    def get(self, rel: str):
        if rel not in self._cache:
            if self.remote:
                req = urllib.request.Request(f"{self.where}/{rel}", headers={"User-Agent": "around-the-globe-mcp"})
                with urllib.request.urlopen(req, timeout=30) as r:  # noqa: S310 (read-only GET of a public file)
                    self._cache[rel] = json.load(r)
            else:
                self._cache[rel] = json.loads((Path(self.where) / rel).read_text(encoding="utf-8"))
        return self._cache[rel]


class ToolError(Exception):
    """A problem the caller can fix (unknown country, bad argument). Returned as a tool error, not a crash."""


def _norm(text: str) -> str:
    return " ".join(str(text).lower().replace("-", " ").replace("_", " ").split())


def resolve_country(store: Store, query: str) -> dict:
    """Match a country by ISO3, entity id, slug or name. Ambiguity is an error, never a guess."""
    q = _norm(query)
    countries = store.get("entities/country.json")
    for field in ("iso3", "entity_id", "slug", "name"):
        hits = [c for c in countries if c.get(field) and _norm(c[field]) == q]
        if len(hits) == 1:
            return hits[0]
        if len(hits) > 1:
            raise ToolError(f"{query!r} matches several countries: " + ", ".join(h["name"] for h in hits))
    near = [c["name"] for c in countries if q and q in _norm(c["name"])][:5]
    raise ToolError(f"no country matches {query!r}" + (f"; did you mean: {', '.join(near)}?" if near else ""))


def resolve_indicator(store: Store, query: str) -> dict:
    q = _norm(query)
    inds = store.get("indicators.json")
    hits = [i for i in inds if _norm(i["indicator_id"]) == q] or [i for i in inds if _norm(i["name"]) == q]
    if len(hits) == 1:
        return hits[0]
    near = [i["indicator_id"] for i in inds if q and (q in _norm(i["indicator_id"]) or q in _norm(i["name"]))][:5]
    raise ToolError(f"no indicator matches {query!r}" + (f"; try: {', '.join(near)}" if near else "; use search_indicators"))


def _value(v: dict | None) -> dict:
    if not v:
        return {"value": None, "note": "no value in this release; none is estimated"}
    keep = ("value", "year", "status", "source", "source_licence", "source_url", "retrieved_at")
    return {k: v[k] for k in keep if k in v}


def search_indicators(store: Store, query: str, limit: int = 10) -> dict:
    words = _norm(query).split()
    scored = []
    for i in store.get("indicators.json"):
        hay = _norm(" ".join(str(i.get(k, "")) for k in ("indicator_id", "name", "definition", "dimension")))
        n = sum(w in hay for w in words)
        if words and n == len(words):
            scored.append((-n, i["name"], i))
    scored.sort(key=lambda t: t[:2])
    keys = ("indicator_id", "name", "unit", "direction", "dimension", "source", "source_licence")
    return {"matches": [{k: i.get(k) for k in keys} for _, _, i in scored[: max(1, min(int(limit), 50))]], "cite": CITE}


def get_values(store: Store, countries: list[str], indicators: list[str], history: bool = False) -> dict:
    if not countries or not indicators:
        raise ToolError("give at least one country and one indicator")
    if len(countries) * len(indicators) > 60:
        raise ToolError("too many cells; ask for at most 60 country-indicator pairs")
    inds = [resolve_indicator(store, i) for i in indicators]
    out = []
    for c in countries:
        ref = resolve_country(store, c)
        entity = store.get(f"entities/{ref['type']}/{ref['entity_id']}.json")
        row = {"country": ref["name"], "entity_id": ref["entity_id"], "values": {}}
        for ind in inds:
            cell = _value(entity.get("latest", {}).get(ind["indicator_id"]))
            cell["indicator"] = ind["name"]
            cell["unit"] = ind.get("unit")
            if history:
                cell["series"] = entity.get("series", {}).get(ind["indicator_id"], [])
            row["values"][ind["indicator_id"]] = cell
        out.append(row)
    return {"release": store.get("manifest.json").get("release"), "results": out, "cite": CITE}


def rank(store: Store, country: str, ranking: str | None = None) -> dict:
    ref = resolve_country(store, country)
    entity = store.get(f"entities/{ref['type']}/{ref['entity_id']}.json")
    names = {r["ranking_id"]: r["name"] for r in store.get("rankings.json")}
    rows = entity.get("rankings", [])
    if ranking:
        q = _norm(ranking)
        rows = [r for r in rows if _norm(r["ranking_id"]) == q or _norm(names.get(r["ranking_id"], "")) == q]
        if not rows:
            raise ToolError(f"{ref['name']} has no ranking {ranking!r}; known: {', '.join(sorted(names))}")
    keys = ("ranking_id", "version", "rank", "is_tied", "of", "rank_low", "rank_high", "movement", "excluded_reason")
    return {"country": ref["name"], "rankings": [{"name": names.get(r["ranking_id"]), **{k: r.get(k) for k in keys}} for r in rows],
            "note": "rank_low and rank_high give the range when weights are varied; excluded_reason says why a country is unranked.",
            "cite": CITE}


def compare(store: Store, countries: list[str], indicators: list[str]) -> dict:
    if len(countries) < 2:
        raise ToolError("compare needs at least two countries")
    res = get_values(store, countries, indicators)
    table = {}
    for ind in res["results"][0]["values"]:
        table[ind] = {r["country"]: r["values"][ind] for r in res["results"]}
    return {"release": res["release"], "by_indicator": table,
            "note": "Values can come from different years; compare the year shown with each value.", "cite": CITE}


_STR = {"type": "string"}
_LIST = {"type": "array", "items": _STR}
TOOLS = {
    "search_indicators": (search_indicators, "Find indicators by name or topic. Returns ids to use with the other tools.",
                          {"type": "object", "properties": {"query": _STR, "limit": {"type": "integer"}}, "required": ["query"]}),
    "get_values": (get_values, "Latest (or historical) values for countries and indicators, with source, year and licence.",
                   {"type": "object", "properties": {"countries": _LIST, "indicators": _LIST, "history": {"type": "boolean"}},
                    "required": ["countries", "indicators"]}),
    "rank": (rank, "Where a country stands in one ranking or in all of them, with the rank range and any exclusion reason.",
             {"type": "object", "properties": {"country": _STR, "ranking": _STR}, "required": ["country"]}),
    "compare": (compare, "Two or more countries side by side on chosen indicators.",
                {"type": "object", "properties": {"countries": _LIST, "indicators": _LIST}, "required": ["countries", "indicators"]}),
}


def call_tool(store: Store, name: str, args: dict) -> dict:
    if name not in TOOLS:
        raise ToolError(f"unknown tool {name!r}")
    try:
        result = TOOLS[name][0](store, **(args or {}))
    except ToolError as e:
        return {"isError": True, "content": [{"type": "text", "text": str(e)}]}
    except TypeError as e:
        return {"isError": True, "content": [{"type": "text", "text": f"bad arguments: {e}"}]}
    except (OSError, ValueError) as e:  # missing file, bad JSON, network failure
        return {"isError": True, "content": [{"type": "text", "text": f"data not available: {e}"}]}
    return {"content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False)}], "structuredContent": result}


def handle(store: Store, msg: dict) -> dict | None:
    """One JSON-RPC message in, one response out (None for notifications)."""
    mid, method = msg.get("id"), msg.get("method")
    if mid is None:
        return None
    if method == "initialize":
        res = {"protocolVersion": PROTOCOL, "capabilities": {"tools": {}},
               "serverInfo": {"name": NAME, "version": "0.1.0"}, "instructions": CITE}
    elif method == "ping":
        res = {}
    elif method == "tools/list":
        res = {"tools": [{"name": n, "description": d, "inputSchema": s} for n, (_, d, s) in TOOLS.items()]}
    elif method == "tools/call":
        params = msg.get("params") or {}
        try:
            res = call_tool(store, params.get("name", ""), params.get("arguments") or {})
        except ToolError as e:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": str(e)}}
    else:
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"method not found: {method}"}}
    return {"jsonrpc": "2.0", "id": mid, "result": res}


def serve(store: Store, stdin=sys.stdin, stdout=sys.stdout) -> None:
    for line in stdin:
        if not line.strip():
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            out = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}
        else:
            out = handle(store, msg)
        if out is not None:
            stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
            stdout.flush()


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--data", default="dist/v1/latest", help="release folder or base URL (default: dist/v1/latest)")
    args = p.parse_args(argv)
    serve(Store(args.data))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
