"""Files for AI agents and scripts: llms.txt, llms-full.txt and a set of SKILL.md files for the static API.

Pure functions that return {published path: text}; build_site.py writes them into dist/. Nothing here reads
the data, apart from the few counts passed in, so every figure on these pages comes from the release itself.

The idea of publishing llms.txt and per-task skill files comes from World Monitor
(https://github.com/koala73/worldmonitor, AGPL-3.0). The text and the skills are written for this site's API.
"""
from __future__ import annotations

import json

SKILLS_VERSION = 1

# name, one-line description, path template, parameters [(name, where, notes)], what comes back
SKILLS = [
    ("get-data-as-of", "Get the data as it stood on a past date, using the dated releases.",
     "/v1/releases.json",
     [("date", "rule", "Fetch releases.json, take the newest release dated on or before your date, then read the same file "
                       "under /v1/releases/{release}/ instead of /v1/latest/. A date before the first release has no data. "
                       "Releases never change once published.")],
     "A list of releases, newest first. Tell the user which release you used and how many days before their date it was published."),
    ("list-countries", "List every country and territory with its ISO3 code and slug.",
     "/v1/latest/entities/country.json", [],
     "One entry per country. Use the ISO3 code to fetch a country profile."),
    ("get-country-profile", "Get one country's latest values, history, percentiles and rankings, each with source, year and licence.",
     "/v1/latest/entities/country/{ISO3}.json",
     [("ISO3", "path", "Three-letter code in capitals, for example IND. Codes come from list-countries.")],
     "Latest values keyed by indicator id (each with value, year and source licence), the full series, percentiles and ranking positions."),
    ("compare-countries", "Compare two or more countries on the same indicators.",
     "/v1/latest/entities/country/{ISO3}.json",
     [("ISO3", "path", "Fetch one file per country, then line the latest values up by indicator id. Compare only values from the same year, or say which years differ.")],
     "No separate compare endpoint: for a large comparison use get-matrix, which has every country and indicator in one file."),
    ("list-indicators", "List the indicator catalogue: ids, names, units, direction and source.",
     "/v1/latest/indicators.json", [],
     "One entry per indicator. Use an id with get-indicator."),
    ("get-indicator", "Get one indicator for all countries and all years.",
     "/v1/latest/indicators/{id}.json",
     [("id", "path", "Indicator id from list-indicators, for example life-expectancy.")],
     "Values for every country and year, each with its source and licence."),
    ("list-rankings", "List all rankings and their versions.",
     "/v1/latest/rankings.json", [],
     "One entry per ranking, with its versions. Use an id and a version with get-ranking."),
    ("get-ranking", "Get one ranking: its definition, weights and every country's result.",
     "/v1/latest/rankings/{id}/{version}.json",
     [("id", "path", "Ranking id from list-rankings, for example capability-index."),
      ("version", "path", "Version from list-rankings, for example 1.0.0. A version never changes once published.")],
     "The ranking's definition, weights and results."),
    ("get-matrix", "Get a compact country-by-indicator table for your own analysis.",
     "/v1/latest/matrix.json", [],
     "One file with every country and indicator. It is large: fetch it once and reuse it."),
    ("get-sources-and-licences", "Get every source, its licence and the attribution text to print.",
     "/v1/latest/sources.json", [],
     "Source records with licence, licence URL, attribution text and the date the licence was checked."),
    ("get-release-info", "Find out which data release you are reading and what files it has.",
     "/v1/latest/manifest.json", [],
     "The release date, file list, checksums and source retrieval dates. /v1/releases.json lists every release."),
    ("download-bulk-data", "Download whole tables as compressed CSV or Parquet.",
     "/v1/latest/bulk/{table}.{format}",
     [("table", "path", "Table name from the Downloads page."),
      ("format", "path", "csv.gz or parquet.")],
     "A single table. Every row carries its source and licence fields."),
]

RULES = (
    "- Every value has a source, a year and a licence in the response. Quote the year with the value, and name the source.\n"
    "- Data is licensed CC BY 4.0: credit \"Around the Globe\" and the original source named in the response.\n"
    "- A value from an earlier year is not today's value. Say which year it describes.\n"
    "- Rankings are computed from the data; do not rank countries by hand. Use get-ranking.\n"
    "- If a country or indicator has no value, say that it has no data. Do not estimate it.\n"
)


def _url(cfg: dict, path: str) -> str:
    return cfg["base_url"].rstrip("/") + path


def skill_md(cfg: dict, skill: tuple) -> str:
    name, desc, path, params, returns = skill
    rows = "\n".join(f"| `{p}` | {where} | {note} |" for p, where, note in params) or "| none | | |"
    return (
        f"---\nname: {name}\nversion: {SKILLS_VERSION}\ndescription: {desc}\n---\n\n"
        f"# {name}\n\n{desc}\n\n"
        f"## Endpoint\n\n```\nGET {_url(cfg, path)}\n```\n\n"
        "No API key is needed. Anonymous callers get 60 requests a minute per IP address; a free key raises that to 600 "
        f"(see {_url(cfg, '/data/api/')}).\n\n"
        f"## Parameters\n\n| Name | In | Notes |\n|---|---|---|\n{rows}\n\n"
        f"## What comes back\n\n{returns}\n\n"
        f"Field names and types are in the OpenAPI description: {cfg['repo_url'].rstrip('/')}/blob/main/docs/05-openapi.yaml\n\n"
        f"## Rules\n\n{RULES}"
    )


def skills_index(cfg: dict) -> dict:
    return {
        "version": SKILLS_VERSION,
        "site": cfg["name"],
        "skills": [{"name": s[0], "description": s[1], "url": _url(cfg, f"/skills/{s[0]}/SKILL.md")} for s in SKILLS],
    }


def llms_txt(cfg: dict, stats: dict, full: bool = False) -> str:
    base = cfg["base_url"].rstrip("/")
    lines = [
        f"# {cfg['name']}", "",
        f"> {cfg['tagline']} Free, open rankings and comparisons of {stats['countries']} countries and territories. "
        "Every number shows its source, year and licence.", "",
        f"Data release: {stats['release']} · {stats['indicators']} indicators · {stats['rankings']} rankings · "
        f"data licence {cfg['data_licence']} · code licence {cfg['code_licence']}", "",
        "## How to use the data", "",
        f"- [API overview]({base}/data/api/): static JSON files, no key needed",
        f"- [Latest release manifest]({base}/v1/latest/manifest.json): files, checksums, source retrieval dates",
        f"- [Sources and licences]({base}/v1/latest/sources.json): licence and attribution text for every source",
        f"- [Downloads]({base}/data/downloads/): whole tables as CSV and Parquet",
        f"- [Agent skills]({base}/.well-known/agent-skills/index.json): one SKILL.md per task",
        f"- [Notes for agents]({base}/agents.md): where to start and the rules for citing",
        f"- [MCP server]({base}/mcp-server.md): `POST {base}/mcp`, read-only tools over the same files",
        f"- [Methodology]({base}/methodology/): how every index is built", "",
        "## Rules for citing this site", "", RULES.rstrip(), "",
    ]
    if full:
        lines += ["## Skills", ""]
        for s in SKILLS:
            lines.append(f"- [{s[0]}]({base}/skills/{s[0]}/SKILL.md): {s[1]}")
        lines += ["", "## Endpoints", ""]
        for s in SKILLS:
            lines.append(f"- `GET {base}{s[2]}`")
        lines += ["", "An AI assistant endpoint is planned. Today the data is read-only static JSON, and a read-only MCP endpoint serves the same files.", ""]
    return "\n".join(lines)


def agents_md(cfg: dict, stats: dict) -> str:
    base = cfg["base_url"].rstrip("/")
    return (
        f"# Using {cfg['name']} from an AI agent or script\n\n"
        f"Data release {stats['release']}: {stats['countries']} countries and territories, {stats['indicators']} indicators, "
        f"{stats['rankings']} rankings. Data licence {cfg['data_licence']}.\n\n"
        "## Where to start\n\n"
        f"1. Read [{base}/llms.txt]({base}/llms.txt) for the site summary and links.\n"
        f"2. Pick a task from [the skills index]({base}/.well-known/agent-skills/index.json). Each skill is one short file: "
        "the endpoint, its parameters and what comes back.\n"
        f"3. Fetch static JSON from `{base}/v1/latest/...`. No key is needed. Anonymous callers get 60 requests a minute per IP "
        "address; a free key raises that to 600.\n"
        f"4. For many countries or indicators at once, fetch [`matrix.json`]({base}/v1/latest/matrix.json) once instead of many small files.\n\n"
        "## Rules\n\n" + RULES + "\n"
        "## What is not available\n\n"
        "- There is no live data and no question-answering endpoint: the files are rebuilt weekly from published sources.\n"
        f"- The MCP endpoint (`{base}/mcp`) has four read-only tools and no question-answering. See [{base}/mcp-server.md]({base}/mcp-server.md).\n"
    )


def mcp_server_md(cfg: dict) -> str:
    base = cfg["base_url"].rstrip("/")
    tools = "\n".join(f"- `{n}`: {d}" for n, d in [
        ("search_indicators", "find indicators by name or topic"),
        ("get_values", "latest or historical values for chosen countries and indicators, with source, year and licence"),
        ("rank", "the position of a country in a ranking"),
        ("compare", "two or more countries side by side"),
    ])
    return (
        f"# MCP server for {cfg['name']}\n\n"
        "**Status: available.** A small read-only server over the same static release files as the JSON API. "
        "It has no database and no model, and every answer is read from the files.\n\n"
        "## Connect\n\n"
        f"Point an MCP client that supports remote servers (Streamable HTTP) at `{base}/mcp`. No key is needed. "
        "Calls share the API rate limit: anonymous callers get 60 requests a minute per IP address, and a free key (sent as the `x-api-key` header) raises that to 600. "
        "Replies are plain JSON, with no streaming and no sessions.\n\n"
        "To try it from a shell:\n\n"
        "```\n"
        f"curl -s {base}/mcp -H 'content-type: application/json' \\\n"
        "  -d '{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"tools/list\"}'\n"
        "```\n\n"
        "## Run it locally\n\n"
        "The same tools run over stdio from a checkout of the repository, against a built folder or a base URL:\n\n"
        "```\n"
        f"python -m pipeline.mcp_server --data {base}/v1/latest\n"
        "```\n\n"
        "## Tools\n\n" + tools + "\n\n"
        "Every result carries the source, year and licence that the data files hold. A missing value is reported as missing and is never estimated. "
        "An unknown or ambiguous country is an error that suggests close names. A call can ask for up to 10 countries and 60 country-indicator pairs.\n\n"
        "## Without a server\n\n"
        f"The static API does the same job: see [the skills index]({base}/.well-known/agent-skills/index.json) "
        f"and [`llms.txt`]({base}/llms.txt).\n"
    )


def files(cfg: dict, stats: dict) -> dict[str, str]:
    """Everything to write into dist/, keyed by the path under dist/."""
    out = {
        "llms.txt": llms_txt(cfg, stats),
        "llms-full.txt": llms_txt(cfg, stats, full=True),
        ".well-known/agent-skills/index.json": json.dumps(skills_index(cfg), indent=2) + "\n",
        "agents.md": agents_md(cfg, stats),
        "mcp-server.md": mcp_server_md(cfg),
    }
    for s in SKILLS:
        out[f"skills/{s[0]}/SKILL.md"] = skill_md(cfg, s)
    return out
