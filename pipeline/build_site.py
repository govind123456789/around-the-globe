"""Stage 3: render the static website from the Model into dist/."""
from __future__ import annotations

import hashlib
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

import markdown
from jinja2 import Environment, FileSystemLoader, select_autoescape
from markupsafe import Markup

from . import agent_files, beyond, changes, freshness, numfmt, reconcile, defence, explain, geopolitics, summaries, trust, history, india, lab, live, markets, og, reports, standout, stories, svg
from .build_data import Model, source_updated_on
from .config import CONTENT, DIST, RAW, SITE, load_yaml, site_config

KIND_LABEL = {"official_reproduction": "Official", "original_composite": "Original index",
              "single_indicator": "Indicator ranking"}
EXCLUDED_LABEL = {
    "coverage_below_threshold": "Insufficient data", "ineligible_population": "Population under 500k",
    "not_in_hdr": "Not covered by UNDP", "no_recent_data": "No recent data",
}
SOURCE_SHORT = {"un-wpp": "UN WPP", "wb-wgi": "World Bank WGI", "wb-wdi": "World Bank", "undp-hdr": "UNDP HDR", "ti-cpi": "Transparency Intl",
                "oecd": "OECD", "gdelt": "GDELT", "ember": "Ember"}
NE_FIX = {"KOS": "XKX", "SDS": "SSD", "PSX": "PSE", "SAH": "ESH", "JEY": "CHI", "GGY": "CHI"}  # WB reports the Channel Islands as one


# the comparison page's Overview tab: 12 headline indicators
HEADLINE = ("gdp-per-capita-ppp", "gdp", "population", "life-expectancy", "hdi", "gdp-growth", "unemployment",
            "internet-users", "co2-per-capita", "expected-schooling", "inflation", "urban-share")

CSS_BUNDLE = ("fonts.css", "app.css", "atlas.css", "luxe.css")      # order matters: later files override


def minify_css(css: str) -> str:
    """Comments and whitespace out; safe for this site's hand-written CSS (no comment markers in strings)."""
    import re
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    css = re.sub(r"\s+", " ", css)
    css = re.sub(r"\s*([{};,>])\s*", r"\1", css)
    css = re.sub(r";}", "}", css)
    return css.strip()


def fmt(v, decimals: int = 2, unit: str = "") -> str:
    """Kept as the name the templates use; the rules live in numfmt."""
    return numfmt.value(v, decimals, unit)


def unit_short(unit: str) -> str:
    return {"current US$": "", "people": "", "applications": ""}.get(unit, unit)


class Site:
    def __init__(self, model: Model):
        self.m = model
        self.cfg = site_config()
        self.env = Environment(loader=FileSystemLoader(SITE / "templates"),
                               autoescape=select_autoescape(["html", "xml"]),
                               trim_blocks=True, lstrip_blocks=True)
        self.env.filters["fmt"] = fmt
        self.env.filters["unit_short"] = unit_short
        self.env.filters["compact"] = numfmt.scale
        self.env.filters["short"] = lambda v, unit="", d=None: numfmt.compact(v if isinstance(v, (int, float)) else None, unit if isinstance(unit, str) else "", d)
        self.env.filters["lc"] = lambda n: n if n[:2].isupper() else n[:1].lower() + n[1:]   # keeps GSDP, CO2 etc.
        self.env.filters["tojson_safe"] = lambda o: Markup(json.dumps(o, ensure_ascii=False).replace("<", "\\u003c"))
        self.env.globals.update(year_label=svg.year_label, SOURCE_SHORT=SOURCE_SHORT, site=self.cfg, release=model.release, KIND_LABEL=KIND_LABEL,
                                EXCLUDED_LABEL=EXCLUDED_LABEL, nav=self.nav(), nav2=self.secondary_nav(), nav_foot=self.footer_nav())
        self.pages: list[str] = []
        self.search: list[dict] = []
        countries = model.countries()
        self.by_id = {e["entity_id"]: e for e in model.entities.values()}
        self.env.globals["ename"] = lambda e: self.by_id[e]["name"]
        self.env.globals["eslug"] = lambda e: self.by_id[e]["slug"]
        # the 217 are World Bank economies: sovereign countries plus territories such as Hong Kong and Puerto Rico
        self.env.globals["n_places"] = sum(1 for e in model.entities.values() if e["type"] == "country")
        self.env.globals["places_label"] = "countries and territories"
        self.env.globals["CRUMB_NAMES"] = {"/countries/": "Countries", "/rankings/": "Rankings", "/compare/": "Compare",
                                           "/data/": "Data", "/data/indicators/": "Indicators", "/geopolitics/": "Geopolitics",
                                           "/markets/": "Markets", "/reports/": "Reports", "/explore/": "Explore", "/lab/": "Lab",
                                           "/methodology/": "Methodology", "/about/": "About", "/regions/": "Regions",
                                           "/topics/": "Topics", "/insights/": "Insights", "/cities/": "Cities",
                                           "/universities/": "Universities", "/india/": "Indian states",
                                           "/geopolitics/defence/": "Defence", "/geopolitics/crises/": "Crisis tracker",
                                           "/geopolitics/blocs/": "Blocs", "/geopolitics/relations/": "Relations"}
        # values from before this year count as very old (site.yaml: stale_after_years)
        self.old_before = int(model.release[:4]) - int(self.cfg.get("stale_after_years", 10))
        self.env.globals["old_before"] = self.old_before
        # trust level of any value: trust_of(source, year, status) -> {level, label, icon, reasons}; data/trust.yaml
        _ry = int(model.release[:4])
        self.env.globals["trust_of"] = lambda src, year, status="measured": trust.level(src, year, _ry, status)
        self.env.globals["trust_cfg"] = trust.cfg()
        # Source badges: each page registers the values it shows (pv), and one compact provenance table is
        # written at the end of the page (prov_json); prov.js builds the popover from it.
        self.src_codes = load_yaml("source_codes.yaml")["codes"]
        self.env.globals["SRC_CODE"] = self.src_codes
        self.env.globals["IND"] = model.indicators
        self._pv, self._pvl = {}, []

        def pv(ind_id, year, status="measured"):
            key = (ind_id, year, status or "measured")
            if key not in self._pv:
                ind = model.indicators[ind_id]
                t = trust.level(ind["source"], year, _ry, status or "measured")
                self._pv[key] = len(self._pvl)
                self._pvl.append([ind_id, year, {"estimate": "e", "forecast": "f"}.get(status or "", "m"), t["level"][0], t["age"][0]])
            return self._pv[key]
        self.env.globals["pv"] = pv
        self.env.globals["pv_level"] = lambda k: {"h": "high", "m": "medium", "l": "low"}[self._pvl[k][3]]

        def prov_json():
            if not self._pvl:
                return ""
            inds = sorted({v[0] for v in self._pvl})
            used = {model.indicators[i]["source"] for i in inds}
            tc = trust.cfg()
            note = lambda ind: (ind["definition"][:160] if ind.get("status") == "estimate" or ind["source"] == "factbook" else "")
            data = {
                "i": {i: [model.indicators[i]["name"], model.indicators[i].get("code") or "", model.indicators[i]["source"],
                          (model.indicators[i].get("_retrieved_at") or "")[:10], note(model.indicators[i])] for i in inds},
                "s": {s: [model.sources[s]["publisher"] if s in model.sources else s, model.sources.get(s, {}).get("url", ""),
                          model.sources.get(s, {}).get("licence", ""), model.sources.get(s, {}).get("licence_url", ""),
                          tc["source_types"][(tc["sources"].get(s) or tc["sources"]["site"])["type"]]["label"],
                          (tc["sources"].get(s) or {}).get("lag", tc["freshness"]["default_lag"]), self.src_codes.get(s, s)] for s in used},
                "v": self._pvl, "r": int(_ry)}
            self._pv, self._pvl = {}, []
            return Markup('<script type="application/json" id="prov-data">' + json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c") + "</script>")
        self.env.globals["prov_json"] = prov_json
        flags = {p.stem for p in (SITE / "static" / "flags").glob("*.svg")}

        def flag(iso3: str, eager: bool = False) -> Markup:
            iso2 = (self.by_id.get(iso3, {}).get("iso2") or "").lower()
            if iso2 not in flags:
                return Markup("")
            load = "" if eager else ' loading="lazy"'      # above-the-fold flags load straight away
            return Markup(f'<img class="flag" src="/static/flags/{iso2}.svg" width="20" height="15" alt=""{load}>')

        self.env.globals["flag"] = flag
        self.env.globals["live"] = self.live_context()
        digest = hashlib.sha256()
        for f in sorted((SITE / "static").rglob("*")):
            if f.is_file():
                digest.update(f.read_bytes())
        self.env.globals["asset_v"] = digest.hexdigest()[:10]    # cache-busting for /static assets
        self.env.filters["ename_ind"] = lambda i: model.indicators[i]["name"]
        self.env.filters["dl_entry"] = lambda name, base, rel: {
            "@type": "DataDownload", "contentUrl": f"{base}/v1/releases/{rel}/bulk/{name}",
            "encodingFormat": "text/csv" if name.endswith((".csv", ".csv.gz")) else "application/octet-stream"}
        self.geo_isos: list[str] = []
        self.env.globals["static_map"] = lambda values, lower_better=False, label="": Markup(
            svg.static_map(values, self.geo_isos, lower_better, label, self.env.globals.get("asset_v", "")))
        self.countries = countries
        self.dims = {d["id"]: d for d in model.dimensions}
        self.rk = model.rankings
        self.moves, self.rank_hist, self.prev_release = self.load_moves(model)
        self.recon_cfg = reconcile.cfg()
        _ids = [e for e, x in model.entities.items() if x["type"] == "country"]
        _alt = reconcile.load_alt(self.recon_cfg, set(_ids))
        self.recon = {ind: reconcile.table(model, ind, _alt, _ids, self.recon_cfg["threshold_pct"])
                      for ind in self.recon_cfg["indicators"] if ind in model.indicators}
        self.recon_by = {ind: {r["iso"]: r for r in rows} for ind, rows in self.recon.items()}
        self.env.globals["RECON"] = self.recon_by
        self.env.globals["RECON_CFG"] = self.recon_cfg

    # -- helpers ------------------------------------------------------------
    def live_context(self) -> dict | None:
        b = live.baseline(self.m)
        if not b:
            return None
        # A fixed moment, so the build is reproducible; JavaScript replaces these on load.
        y, mo, d = (int(x) for x in self.m.release.split("-"))
        ms = datetime(y, mo, d, 12, tzinfo=timezone.utc).timestamp() * 1000
        return {"base": b, "at": live.estimate(b, ms)}

    def column_cells(self, r: dict, row: dict) -> list[dict]:
        """Extra columns for wide ranking tables."""
        cells = []
        for col in r.get("columns", []):
            if col["id"] == "pop_2050":
                v = next((x[1] for x in self.m.projections.get(row["entity_id"], []) if x[0] == 2050), None)
                cells.append({"v": v, "text": fmt(v, 0) if v is not None else "—", "year": None, "stale": False})
                continue
            if col["id"] == "world_share":
                world = self.m.latest("WLD", r["indicator"], max_year=row.get("year")) if row.get("year") else None
                v = 100 * row["score"] / world[1] if world and row["score"] is not None else None
                cells.append({"v": v, "text": f"{v:.1f}%" if v is not None else "—", "year": None, "stale": False})
                continue
            ind = self.m.indicators[col["id"]]
            lt = self.m.latest(row["entity_id"], col["id"], min_year=2015)
            if not lt:
                cells.append({"v": None, "text": "—", "year": None, "stale": False})
                continue
            text = fmt(lt[1], ind.get("decimals", 2), ind["unit"]) + ("%" if ind["unit"].startswith("%") else "")
            cells.append({"v": lt[1], "text": text, "year": lt[0], "stale": lt[0] < 2019})
        return cells

    def projection_chart(self, eid: str, name: str) -> str | None:
        """UN population estimates and medium-variant projections, 1950-2100."""
        ser = self.m.projections.get(eid)
        if not ser:
            return None
        past = [(y, v) for y, v in ser if y <= 2023]
        future = [(y, v) for y, v in ser if y >= 2023]
        return svg.line_chart([{"label": "UN estimate", "points": past, "cls": "s1"},
                               {"label": "UN projection (medium)", "points": future, "cls": "s2"}],
                              "people", decimals=1, title=f"Population of {name}, 1950 to 2100")

    def country_answers(self, eid: str) -> list[dict]:
        """Question tabs: average how the country compares on each question's measures."""
        out = []
        for q in self.questions:
            items, pcts, missing = [], [], []
            for ind_id in q["indicators"]:
                ind = self.m.indicators[ind_id]
                lt = self.m.latest(eid, ind_id)
                p = self.pct.get((eid, ind_id))
                if not lt or p is None:
                    missing.append(ind["name"])
                    continue
                pcts.append(p)
                items.append({"ind": ind, "value": lt[1], "pct": p, "chip": self.chip(ind_id, lt[0], lt[2])})
            avg = round(sum(pcts) / len(pcts)) if len(pcts) >= 2 else None
            verdict = None if avg is None else q["high"] if avg >= 67 else q["low"] if avg < 33 else q["mid"]
            out.append({"q": q, "items": items, "missing": missing, "avg": avg, "verdict": verdict})
        return out

    @staticmethod
    def secondary_nav() -> list:
        # shown once, in the utility bar (desktop and mobile); everything in the main menu stays out of it
        return [("Data & API", "/data/"), ("Methodology", "/methodology/"), ("About", "/about/")]

    @staticmethod
    def footer_nav() -> list:
        # the slim footer: about and policy pages only (everything else is in the menus)
        return [("About", "/about/"), ("Methodology", "/methodology/"), ("Editorial policy", "/about/editorial-policy/"),
                ("Errata", "/about/errata/"), ("Licences", "/about/licences/"), ("Funding", "/about/funding/"),
                ("Privacy", "/about/privacy/")]

    def menus(self) -> list[dict]:
        """The site navigation, in one place: five top-level menus and Explore. Each menu is a list of
        groups [(heading, [(label, url, description)])] plus an "all" link."""
        comps = [(r["name"], f"/rankings/{rid}/", "Original index, weights published") for rid, r in self.rk.items()
                 if r["kind"] == "original_composite"]
        official = [(r["name"], f"/rankings/{rid}/", f"Official · {r.get('official_owner') or 'UNDP'}") for rid, r in self.rk.items()
                    if r["kind"] == "official_reproduction"][:3]
        popular = [(label, url, "") for label, url in self.env.globals["mega"]["popular"]][:8]
        return [
            {"id": "countries", "base": "/countries/", "label": "Countries", "groups": [("Countries", [
                ("All countries and territories", "/countries/", "217, by region"),
                ("The world at a glance", "/world/", "Global totals and trends"),
                ("Regions and income groups", "/regions/", "World Bank groupings"),
                ("Indian states", "/india/", "36 states and union territories")])], "all": ("All countries →", "/countries/")},
            {"id": "rankings", "base": "/rankings/", "label": "Rankings", "groups": [("Our indices", comps), ("Official indices", official),
                                                               ("Popular rankings", popular),
                                                               ("By topic", [("Rankings and indicators by theme", "/topics/", "")])],
             "all": ("All rankings →", "/rankings/")},
            {"id": "compare", "base": "/compare/", "label": "Compare", "groups": [("Compare", [
                ("Pick countries", "/compare/", "Two to five countries side by side"),
                ("Popular comparisons", "/compare/popular/", "Rivals, neighbours, G20"),
                ("China vs India", "/compare/china-vs-india/", ""), ("China vs United States", "/compare/china-vs-united-states/", ""),
                ("India vs Pakistan", "/compare/india-vs-pakistan/", "")])], "all": ("Popular comparisons →", "/compare/popular/")},
            {"id": "geopolitics", "base": "/geopolitics/", "label": "Geopolitics", "groups": [("Geopolitics", [
                ("Crisis tracker", "/geopolitics/crises/", "Wars and emergencies"),
                ("Risk index", "/geopolitics/risk/", "Transparent country risk score"),
                ("Blocs", "/geopolitics/blocs/", "NATO, EU, BRICS, SCO, G20"),
                ("Sanctions", "/geopolitics/sanctions/", "US sanctions by country"),
                ("Weekly briefing", "/geopolitics/briefing/", "What changed this week")]),
                ("More", [("Live news", "/geopolitics/news/", ""), ("Defence", "/geopolitics/defence/", ""),
                          ("Power index", "/geopolitics/power/", ""), ("UN alignment", "/geopolitics/un-votes/", "")])],
             "all": ("Geopolitics overview →", "/geopolitics/")},
            {"id": "data", "base": "/data/", "label": "Data & API", "groups": [("Data", [
                ("Indicators", "/data/indicators/", f"{len(self.m.indicators)} series"),
                ("Sources & licences", "/data/sources/", "Every source and its terms"),
                ("Downloads", "/data/downloads/", "Bulk CSV and Parquet"),
                ("Open API", "/data/api/", "JSON, CC BY 4.0"),
                ("Methodology", "/methodology/", "How every number is made"),
                ("Trust levels", "/methodology/trust/", "How old and how solid each value is")])], "all": ("Data overview →", "/data/")},
            {"id": "explore", "label": "Explore", "explore": True, "groups": [("Tools", [
                ("Markets", "/markets/", "Industries and market sizes"), ("Lab", "/lab/", "Correlations and findings"),
                ("Index Builder", "/index-builder/", "Your own weights"), ("Timeline map", "/explore/timeline/", "Since 1990"),
                ("Map explorer", "/explore/", "Any indicator on the map"), ("Daily quiz", "/quiz/", "Which country has more?"),
                ("Where would I fit?", "/lab/fit/", "Countries that match you")]),
                ("Places and stories", [("Cities", "/cities/", "524 cities"), ("Universities", "/universities/", "2,000 most cited"),
                                        ("Reports", "/reports/", "Global trend reports"), ("Insights", "/insights/", "Stories and releases")])],
             "all": None},
        ]

    @staticmethod
    def nav():
        # (label, url, submenu): the submenu is [(label, url, one-line description)]
        geo = {"groups": [
            ("Overview", [("Overview", "/geopolitics/", "Conflict, alignment, displacement and risk"),
                          ("Live news", "/geopolitics/news/", "Headlines from world media, live"),
                          ("Weekly briefing", "/geopolitics/briefing/", "What changed this week"),
                          ("Watchlist", "/geopolitics/watchlist/", "Follow countries, with RSS feeds")]),
            ("Conflict & risk", [("Crisis tracker", "/geopolitics/crises/", "Ukraine, Sudan, Gaza, Myanmar and more"),
                                 ("Conflicts", "/geopolitics/conflicts/", "Deaths in organised violence"),
                                 ("Risk index", "/geopolitics/risk/", "Transparent country risk score"),
                                 ("Displacement", "/geopolitics/displacement/", "Refugees and the displaced")]),
            ("Power & alignment", [("Power index", "/geopolitics/power/", "The most powerful countries"),
                                   ("Blocs", "/geopolitics/blocs/", "NATO, EU, BRICS, SCO, G20"),
                                   ("UN alignment", "/geopolitics/un-votes/", "Who votes with whom"),
                                   ("Relations", "/geopolitics/relations/", "Any two countries"),
                                   ("Sanctions", "/geopolitics/sanctions/", "US sanctions by country"),
                                   ("Defence", "/geopolitics/defence/", "Military spending, forces, profiles")])]}
        explore = [("Map explorer", "/explore/", "Any indicator on the world map"),
                   ("Timeline map", "/explore/timeline/", "Watch the world change since 1990"),
                   ("Where would I fit?", "/lab/fit/", "Countries that match what you value"),
                   ("Daily quiz", "/quiz/", "Which country has more?"),
                   ("Topics", "/topics/", "Indicators grouped by theme"),
                   ("Cities", "/cities/", "524 cities over one million people"),
                   ("Universities", "/universities/", "The 2,000 most-cited universities"),
                   ("Compare", "/compare/", "Any two countries side by side"),
                   ("Index Builder", "/index-builder/", "Weight indicators into your own ranking"),
                   ("Insights", "/insights/", "Stories and release notes")]
        return [("World", "/world/", None), ("Countries", "/countries/", None), ("Rankings", "/rankings/", None),
                ("Markets", "/markets/", "mega"), ("Geopolitics", "/geopolitics/", geo), ("Reports", "/reports/", None),
                ("Explore", "/explore/", explore), ("Lab", "/lab/", None)]

    def render(self, url: str, template: str, sitemap: bool = True, **ctx) -> None:
        ctx.setdefault("og_image", "/og/default.png")
        self._pv, self._pvl = {}, []
        html = self.env.get_template(template).render(url=url, **ctx)
        path = DIST / url.strip("/") / "index.html" if url.endswith("/") else DIST / url.lstrip("/")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(html, encoding="utf-8")
        if sitemap:
            self.pages.append(url)

    def ind(self, ind_id: str) -> dict:
        return self.m.indicators[ind_id]

    def src(self, ind_id: str) -> dict:
        return self.m.sources[self.ind(ind_id)["source"]]

    def chip(self, ind_id: str, year: int | None, status: str = "measured") -> dict:
        s = self.src(ind_id)
        short = SOURCE_SHORT.get(s["source_id"], s["publisher"])
        return {"src": short, "year": year, "status": status, "licence": s["licence"],
                "url": f"/data/sources/#{s['source_id']}", "ind": ind_id}

    def ranking_rows(self, r: dict) -> list[dict]:
        rows = []
        for row in r["results"]:
            e = self.by_id[row["entity_id"]]
            rows.append({**row, "name": e["name"], "slug": e["slug"], "iso3": e["entity_id"],
                         "region": e["region"], "income": e["income"], "cells": self.column_cells(r, row)})
        return rows

    def map_values(self, r: dict) -> dict:
        return {row["entity_id"]: row["score"] for row in r["results"] if row["score"] is not None}

    # -- pages --------------------------------------------------------------
    def build(self) -> None:
        # Pages are rebuilt from scratch so renamed URLs don't linger. v1/ and history/ are data outputs.
        for name in ("countries", "regions", "rankings", "compare", "topics", "data", "methodology",
                     "insights", "about", "explore", "world", "index-builder", "ask", "static", "og", "embed", "lab",
                     "universities", "cities", "markets", "reports", "geopolitics", "feeds", "quiz", "india", "skills"):
            if (DIST / name).exists():
                shutil.rmtree(DIST / name)
        shutil.copytree(SITE / "static", DIST / "static")
        css = "\n".join((SITE / "static" / "css" / n).read_text(encoding="utf-8") for n in CSS_BUNDLE)
        (DIST / "static" / "css" / "site.css").write_text(minify_css(css), encoding="utf-8")
        self.geo()
        og.card(DIST / "og" / "default.png", self.cfg["name"], "Open data on 217 countries", self.cfg["tagline"],
                ["Every number shows its source, year and method."])
        self.hist = history.assemble(self.m.entities)
        self.load_beyond()
        self.mk = markets.Markets(self.m, self.countries, self.rk, fmt)
        n_ind = len({i for h in self.mk.hubs for i in h["indicators"]})
        popular = [("gdp", "Largest economies"), ("consumer-markets", "Largest consumer markets"),
                   ("manufacturing-output", "Largest manufacturing nations"), ("stock-markets", "Largest stock markets"),
                   ("largest-exporters", "Largest exporters"), ("solar-power", "Most solar power capacity"),
                   ("clean-electricity", "Cleanest electricity"), ("internet-users", "Internet use by country"),
                   ("population", "Most populous countries"), ("human-development-index", "Human Development Index")]
        self.env.globals["mega"] = {
            "data": [("Markets", "/markets/", f"{len(self.mk.hubs)} industries, {n_ind} indicators"),
                     ("Rankings", "/rankings/", f"{len(self.rk)} rankings of 217 countries"),
                     ("Topics", "/topics/", "Indicators grouped by theme"),
                     ("Map explorer", "/explore/", "Any indicator on the world map"),
                     ("Reports", "/reports/", "Global trend reports and your own"),
                     ("The Lab", "/lab/", "Correlations, scatter plots and findings"),
                     ("Data & API", "/data/", "Bulk downloads, CSV and JSON")],
            "hubs": self.mk.hubs,
            "popular": [(label, f"/rankings/{rid}/") for rid, label in popular if rid in self.rk]}
        self.env.globals["menus"] = self.menus()
        self.explore()
        self.rankings()
        self.markets_pages()
        self.reports_pages()
        names = {geopolitics._norm(n): e["entity_id"] for e in self.countries for n in [e["name"], e.get("source_name") or "", *e.get("aliases", [])] if n}
        self.defence = defence.load({e["entity_id"] for e in self.countries}, names.get)
        print(f"  defence profiles (CIA World Factbook): {len(self.defence)} countries")
        self.geo = geopolitics.Geo(self.m, self.countries, self.by_id, self.mk.show, milex={i: p["milex"] for i, p in self.defence.items()})
        self.geopolitics_pages()
        self.so = standout.Standout(self.m, self.countries, self.by_id)
        self.standout_pages()
        self.quiz_page()
        self.india_pages()
        self.home()
        self.countries_pages()
        self.history_pages()
        self.world_page()
        self.regions()
        self.compare()
        self.topics()
        self.data_pages()
        self.methodology()
        self.builder()
        self.lab_pages()
        self.beyond_pages()
        self.insights()
        self.static_pages()
        self.render("/404.html", "404.html", sitemap=False)
        self.write_search()
        self.write_sitemap()
        self.write_agent_files()

    def geo(self) -> None:
        src = RAW / "ne" / "countries_ind_simplified.geojson"   # India point-of-view boundaries
        gj = json.loads(src.read_text(encoding="utf-8"))
        known = {c["entity_id"] for c in self.countries}

        def rnd(coords):
            if isinstance(coords[0], (int, float)):
                return [round(coords[0], 2), round(coords[1], 2)]
            return [rnd(c) for c in coords]

        feats = []
        for f in gj["features"]:
            if not f.get("geometry"):     # tiny islands removed by simplification
                continue
            p = f["properties"]
            code = p.get("ISO_A3_EH") if p.get("ISO_A3_EH") not in (None, "-99") else p.get("ADM0_A3")
            code = NE_FIX.get(code, code)
            feats.append({"type": "Feature", "properties": {"iso3": code, "name": p.get("NAME"),
                                                            "known": code in known},
                          "geometry": {"type": f["geometry"]["type"], "coordinates": rnd(f["geometry"]["coordinates"])}})
        out = DIST / "geo" / "countries.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps({"type": "FeatureCollection", "features": feats}, separators=(",", ":")))
        # A static SVG of the same shapes: drawn in the page before the interactive map loads, and kept
        # if it fails, so a map is never blank (and crawlers and no-JS readers see one too).
        globe = []
        for f in feats:
            g = f["geometry"]
            polys = [g["coordinates"]] if g["type"] == "Polygon" else g["coordinates"]
            for poly in polys:
                src = poly[0]                     # outer ring only; tiny shapes are skipped in the browser
                step = 4 if len(src) > 120 else 3 if len(src) > 40 else 2 if len(src) > 12 else 1
                flat = [round(c, 1) for p in src[::step] for c in p]
                globe.append([f["properties"]["iso3"], flat])
        (DIST / "geo" / "globe.json").write_text(json.dumps(globe, separators=(",", ":")), encoding="utf-8")
        d = svg.world_paths(feats)
        (DIST / "geo" / "world.svg").write_text(svg.world_sprite(d), encoding="utf-8")
        self.geo_isos = sorted(d)

    def featured(self) -> list[dict]:
        cards = []
        for rid in self.cfg["featured_rankings"]:
            r = self.rk[rid]
            rows = [x for x in self.ranking_rows(r) if x["rank"]][:5]
            cards.append({"r": r, "rows": rows})
        return cards

    def home(self) -> None:
        cap = self.rk["capability-index"]
        pairs = [(self.by_id[a], self.by_id[b]) for a, b in self.cfg["curated_pairs"][:6]]
        hero_maps = [{"id": rid, "label": self.rk[rid]["name"], "values": self.map_values(self.rk[rid]),
                      "lower": self.rk[rid].get("order") == "asc"}
                     for rid in ("capability-index", "gdp-per-capita-ppp", "life-expectancy", "human-development-index", "internet-users")
                     if rid in self.rk]
        self.render("/", "home.html", featured=self.featured(), map_values=self.map_values(cap), hero_maps=hero_maps,
                    map_label=cap["name"], pairs=pairs, countries=self.countries,
                    n_countries=len(self.countries), n_indicators=len(self.m.indicators),
                    n_rankings=len(self.rk), hdi_check=self.m.hdi_check,
                    markets=[h for h in self.mk.hubs if h["id"] != "economy"][:6], n_markets=len(self.mk.hubs),
                    week=self.this_week(), n_compare=len(self.compare_pairs()))

    QUIZ = [("life-expectancy", "Which country has the higher life expectancy?"), ("gdp-per-capita-ppp", "Which country is richer per person (GDP per capita, PPP)?"),
            ("population", "Which country has more people?"), ("internet-users", "Which country has a larger share of its people online?"),
            ("co2-per-capita", "Which country emits more CO₂ per person?"), ("fertility", "In which country do women have more children on average?"),
            ("urban-share", "Which country is more urban?"), ("median-age", "Which country has the older population (median age)?"),
            ("electricity-generation", "Which country generates more electricity?"), ("clean-electricity-share", "Which country gets more of its electricity from clean sources?"),
            ("exports-value", "Which country exports more?"), ("manufacturing-output", "Which country makes more (manufacturing output)?"),
            ("air-passengers", "Whose airlines carry more passengers?"), ("women-parliament", "Which parliament has the larger share of women?"),
            ("homicide-rate", "Which country has the higher murder rate?"), ("forest-area", "Which country is more forested?"),
            ("tertiary-enrolment", "Which country sends more young people to university?"), ("surface-area", "Which country is larger by area?"),
            ("solar-capacity", "Which country has more solar power capacity?"), ("market-cap", "Which country has the bigger stock market?"),
            ("armed-forces", "Which country has more people in its armed forces?"), ("military-spending-usd", "Which country spends more on its military?"), ("adult-obesity", "Which country has the higher adult obesity rate?")]

    def india_pages(self) -> None:
        """Indian states from data.gov.in; pages appear only once the build has fetched the tables."""
        from .build_data import slugify
        ind = india.India()
        if ind.unmatched:
            print(f"  india: unmatched state names: {sorted(ind.unmatched)[:12]}")
        if not ind.inds:
            print("  india: no data.gov.in tables yet (DATA_GOV_IN_KEY not set or fetch failed)")
            return
        for s in ind.states:
            s["slug"] = slugify(s["name"])
        rankings = [{"ind": i, "rows": ind.ranking(i)} for i in ind.inds]
        self.render("/india/", "india_index.html", states=ind.states, inds=ind.inds, rankings=rankings,
                    head=ind.inds[:10], latest=ind.latest)
        for r in rankings:
            self.render(f"/india/rankings/{r['ind']['id']}/", "india_ranking.html", ind=r["ind"], rows=r["rows"], inds=ind.inds,
                        national=ind.latest(r["ind"]["id"], "IN"))
            self.search.append({"t": f"{r['ind']['name']} by Indian state", "u": f"/india/rankings/{r['ind']['id']}/", "k": "India",
                                "s": r["ind"]["unit"], "o": ["india states", "state ranking", r["ind"]["name"] + " india"]})
        for s in ind.states:
            prof = ind.profile(s["id"])
            if not prof:
                continue
            scored = [p for p in prof if p["rank"] and p["ind"]["direction"] != "neutral"]
            strong = sorted(scored, key=lambda p: p["rank"] / p["of"])[:2]
            weak = [p for p in sorted(scored, key=lambda p: -p["rank"] / p["of"])[:2] if p["rank"] / p["of"] > 0.6]
            self.render(f"/india/{s['slug']}/", "india_state.html", st=s, prof=prof, states=ind.states,
                        strong=[p for p in strong if p["rank"] / p["of"] <= 0.34], weak=weak)
            self.search.append({"t": s["name"], "u": f"/india/{s['slug']}/", "k": "Indian state", "s": s["kind"].capitalize(),
                                "o": [s["id"], f"{s['name']} data", f"{s['name']} ranking"] + s.get("aliases", [])})
        self.search.append({"t": "Indian states", "u": "/india/", "k": "India", "s": "State data and rankings",
                            "o": ["india states", "state wise", "union territories"]})
        self.env.globals["india_states_ready"] = True

    def quiz_page(self) -> None:
        big = [e for e in self.countries if (self.m.latest(e["entity_id"], "population") or (0, 0, ""))[1] >= 5e6]
        inds, vals = [], {}
        for ind_id, q in self.QUIZ:
            if ind_id not in self.m.indicators:
                continue
            ind = self.m.indicators[ind_id]
            v = {e["entity_id"]: [lt[0], round(lt[1], 4)] for e in big if (lt := self.m.latest(e["entity_id"], ind_id, min_year=2018))}
            if len(v) >= 20:
                src = self.m.sources.get(ind["source"], {})
                inds.append({"id": ind_id, "q": q, "unit": ind["unit"], "d": ind.get("decimals", 1),
                             "src": f"{SOURCE_SHORT.get(ind['source'], src.get('publisher', ind['source']))}"})
                vals[ind_id] = v
        data = {"inds": inds, "v": vals, "c": {e["entity_id"]: {"n": e["name"], "f": (e.get("iso2") or "").lower()} for e in big}}
        (DIST / "quiz").mkdir(parents=True, exist_ok=True)
        (DIST / "quiz" / "data.json").write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        self.render("/quiz/", "quiz.html", n=len(inds))
        self.search.append({"t": "Daily world quiz", "u": "/quiz/", "k": "Quiz", "s": "Which country has more?", "o": ["quiz", "game", "trivia"]})

    def this_week(self) -> dict:
        g = getattr(self, "geo", None)
        crises = sorted(g.crises(), key=lambda c: -c["last12"])[:4] if g else []
        rp = getattr(self, "rp", None)
        report = next((r for r in rp.reports if r["id"] == "energy-transition"), rp.reports[0]) if rp and rp.reports else None
        return {"crises": crises, "alerts": (g.alerts if g else [])[:5], "report": report,
                "risers": (g.risers if g else [])[:3], "power": (g.power if g else [])[:5]}

    def geo_embeds(self, g, crises) -> None:
        """Small self-contained widgets that journalists and bloggers can put in an iframe."""
        tpl = self.env.get_template("embed_card.html")

        def write(path, **ctx):
            out = DIST / "embed" / path / "index.html"
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(tpl.render(**ctx), encoding="utf-8")
        fy = g.final_year or 2025
        for r in g.risk:
            e, c = r["e"], g.country(r["e"]["entity_id"]) or {}
            lines = [(f"Conflict deaths, {fy - 2}–{fy}", fmt(c.get("deaths3", 0), 0))]
            if c.get("disp"):
                lines.append((f"People displaced, {c['disp']['year']}", fmt(c["disp"]["abroad"] + c["disp"]["idps"], 0)))
            if c.get("power"):
                lines.append(("Power index rank", f"#{c['power']['rank']} of {c['n_power']}"))
            write(f"risk/{e['slug']}", title=f"{e['name']}: geopolitical risk", kicker="Geopolitical risk index",
                  big=f"{r['score']:.0f}", band=r["band"], big_label=f"#{r['rank']} of {len(g.risk)} · 0–100",
                  chart=svg.sparkline(r["hist"], w=300, h=60, label=f"{e['name']} risk since {r['hist'][0][0]}") if len(r["hist"]) > 1 else "",
                  lines=lines, link=f"/countries/{e['slug']}/", source="UCDP, World Bank WGI, UNHCR")
        for c in crises:
            write(f"crisis/{c['id']}", title=c["name"], kicker="Crisis tracker", big=fmt(c["last12"], 0), band=None,
                  big_label=f"deaths in the last 12 months (to {c['last_month']})", chart=geopolitics.month_bars(c["monthly"][-36:], w=560, h=160),
                  lines=[(f"Deaths since {c['since']}", fmt(c["total"], 0))], link=f"/geopolitics/crises/{c['id']}/",
                  source="UCDP (current year preliminary)")

    def standout_pages(self) -> None:
        so = self.so
        rows = sorted(((self.by_id[i], t) for i, t in so.twins.items()), key=lambda r: r[0]["name"])
        self.render("/lab/twins/", "lab_twins.html", rows=rows)
        self.render("/lab/targets/", "lab_targets.html", tables=so.target_tables())
        cov = sorted(((self.by_id[i], c) for i, c in so.coverage.items()), key=lambda r: r[1]["rank"])
        least = [r for r in cov if so.pop.get(r[0]["entity_id"], 0) >= 1e6][-12:][::-1]
        self.render("/lab/coverage/", "lab_coverage.html", rows=cov, least=least, total=cov[0][1]["total"] if cov else 0,
                    cov_map={e["entity_id"]: round(c["share"], 1) for e, c in cov})
        fit = so.fit_data(self.geo.risk_by)
        (DIST / "lab" / "fit").mkdir(parents=True, exist_ok=True)
        (DIST / "lab" / "fit" / "data.json").write_text(json.dumps(fit, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        self.render("/lab/fit/", "lab_fit.html")
        risk_hist = {r["e"]["entity_id"]: [[y, v] for y, v in r["hist"]] for r in self.geo.risk}
        timeline = so.timeline_files(DIST / "explore" / "timeline" / "data", risk_hist)
        self.render("/explore/timeline/", "explore_timeline.html", timeline=timeline)
        for url, t, s in (("/lab/twins/", "Time twins", "Which country's past matches each country today"),
                          ("/lab/targets/", "Years to target", "When each country reaches the goal at today's pace"),
                          ("/lab/coverage/", "How well do we know each country?", "Data coverage by country"),
                          ("/lab/fit/", "Where would I fit?", "Countries that match what you value"),
                          ("/explore/timeline/", "Timeline map", "Watch the world change since 1990")):
            self.search.append({"t": t, "u": url, "k": "Tool", "s": s})

    def geopolitics_pages(self) -> None:
        g = self.geo
        if g.unmatched:
            print(f"  geopolitics: unmatched UCDP names: {sorted(g.unmatched)[:12]}")
        ov, al, dp, br = g.overview(), g.alignment(), g.displacement(), g.briefing()
        srcs = {s: self.m.sources[s] for s in ("ucdp", "unvotes", "unhcr", "gdelt", "wb-wgi", "fas", "ofac", "factbook") if s in self.m.sources}
        forces = sorted(((e, *lt[:2]) for e in self.countries if (lt := self.m.latest(e["entity_id"], "armed-forces", min_year=2015))),
                        key=lambda x: -x[2]) if "armed-forces" in self.m.indicators else []
        srcs_all = {s: self.m.sources[s] for s in ("ucdp", "unvotes", "unhcr", "gdelt", "wb-wgi", "fas", "ofac", "factbook") if s in self.m.sources}
        crises = g.crises()
        sanction_rows = sorted(((self.by_id[i], v) for i, v in g.sanctions["by_country"].items() if i in self.by_id), key=lambda x: -x[1]["n"])
        common_extra = dict(crises=crises, power=g.power, power_weights=geopolitics.POWER_WEIGHTS, sanctions=g.sanctions,
                            sanction_rows=sanction_rows, sanctions_map={e["entity_id"]: v["n"] for e, v in sanction_rows}, alerts=g.alerts)
        def at(i, ind, y):
            # the indicator's value for year y, or the year before when y is not published yet
            if ind not in self.m.indicators:
                return None
            vals = {yy: v for yy, v, *_ in self.m.series(i, ind)}
            return vals.get(y) or vals.get(y - 1)
        dsum = defence.summary(self.defence, self.by_id, gdp=lambda i, y: at(i, "gdp", y), pop=lambda i, y: at(i, "population", y))
        common_extra["dsum"] = dsum
        common_extra["dprofiles"] = sorted((self.by_id[i] for i in self.defence if i in self.by_id), key=lambda e: e["name"])
        common = dict(**common_extra, blocs=g.blocs, as_of=g.blocs_as_of, treaties=g.treaties, nuclear=g.nuclear_rows(), nuclear_src=g.nuclear,
                      forces=forces, by_id=self.by_id,
                      tests=sorted(((self.by_id[i], t) for i, t in g.nuclear.get("tests", {}).items() if i in self.by_id), key=lambda x: -x[1]["n"]), risers=g.risers, fallers=g.fallers, risk_year=g.risk_year,
                      events=g.events, risk_from=geopolitics.RISK_FROM,
                      ov=ov, al=al, dp=dp, risk=g.risk, risk_map={r["e"]["entity_id"]: round(r["score"], 1) for r in g.risk}, weights=geopolitics.RISK_WEIGHTS, band_text=geopolitics.band_text(), risk_method=markdown.markdown((CONTENT / "methodology" / "geopolitical-risk-index.md").read_text(encoding="utf-8"), extensions=["tables"]), srcs=srcs, types=geopolitics.TYPES,
                      powers=geopolitics.POWER_NAMES, pairs=[(self.by_id[a], self.by_id[b]) for a, b in geopolitics.PAIRS
                                                             if a in self.by_id and b in self.by_id])
        og.card(DIST / "og" / "geopolitics.png", self.cfg["name"], "Geopolitics",
                "Conflict, alignment and risk", [f"{fmt(ov['total'], 0)} deaths in organised violence in {ov['final_year']} (UCDP)",
                                                  f"{ov['active']} active state-based conflicts",
                                                  f"Highest risk: {', '.join(r['e']['name'] for r in g.risk[:3])}"])
        pages = [("/geopolitics/", "geo_hub.html", "Geopolitics", "Conflict, UN alignment, displacement and risk"),
                 ("/geopolitics/news/", "geo_news.html", "Geopolitical news", "Live headlines from world media"),
                 ("/geopolitics/briefing/", "geo_briefing.html", "Weekly world briefing", "What changed this week"),
                 ("/geopolitics/conflicts/", "geo_conflicts.html", "Conflicts", "Deaths in organised violence"),
                 ("/geopolitics/risk/", "geo_risk.html", "Geopolitical risk index", "Country risk scores"),
                 ("/geopolitics/un-votes/", "geo_votes.html", "UN alignment", "Who votes with whom"),
                 ("/geopolitics/displacement/", "geo_displacement.html", "Displacement", "Refugees and the displaced"),
                 ("/geopolitics/relations/", "geo_relations.html", "Country relations", "Any two countries"),
                 ("/geopolitics/blocs/", "geo_blocs.html", "Alliances and blocs", "NATO, EU, BRICS, SCO, G20 compared"),
                 ("/geopolitics/defence/", "geo_defence.html", "Defence and military", "Military spending, armed forces, warheads, country profiles"),
                 ("/geopolitics/watchlist/", "geo_watchlist.html", "Watchlist", "Follow countries"),
                 ("/geopolitics/crises/", "geo_crises.html", "Crisis tracker", "Major wars and emergencies"),
                 ("/geopolitics/power/", "geo_power.html", "Power index", "Most powerful countries"),
                 ("/geopolitics/sanctions/", "geo_sanctions.html", "US sanctions by country", "OFAC SDN list")]
        for url, tpl, t, s in pages:
            self.render(url, tpl, og_image="/og/geopolitics.png", br=br, countries=self.countries, **common)
            self.search.append({"t": t, "u": url, "k": "Geopolitics", "s": s,
                                "o": ["geopolitics", "international relations", "war", "conflict", "news"]})
        for a, b in geopolitics.PAIRS:
            if a not in self.by_id or b not in self.by_id:
                continue
            ea, eb = self.by_id[a], self.by_id[b]
            self.render(f"/geopolitics/relations/{ea['slug']}-and-{eb['slug']}/", "geo_pair.html", og_image="/og/geopolitics.png",
                        a=ea, b=eb, p=g.pair(a, b), srcs=srcs, pairs=common["pairs"])
            self.search.append({"t": f"{ea['name']} and {eb['name']}", "u": f"/geopolitics/relations/{ea['slug']}-and-{eb['slug']}/",
                                "k": "Relations", "s": "UN votes, conflict, refugees and news",
                                "o": [f"{ea['name']} {eb['name']} relations", f"{ea['name']} vs {eb['name']}"]})
        for c in crises:
            self.render(f"/geopolitics/crises/{c['id']}/", "geo_crisis.html", og_image="/og/geopolitics.png", c=c, crises=crises, srcs=srcs)
            self.search.append({"t": c["name"], "u": f"/geopolitics/crises/{c['id']}/", "k": "Crisis", "s": "Deaths, events, displacement, news",
                                "o": [c["name"] + " deaths", c["name"] + " news", "war tracker"]})
        for b in g.blocs:
            rows = [{"e": e, "people": (self.m.latest(e["entity_id"], "population") or (0, None, ""))[1],
                     "gdp": (self.m.latest(e["entity_id"], "gdp", min_year=2015) or (0, None, ""))[1],
                     "risk": g.risk_by[e["entity_id"]]["score"] if e["entity_id"] in g.risk_by else None,
                     "status": b["status"].get(e["entity_id"])} for e in b["mem"]]
            rows.sort(key=lambda r: -(r["people"] or 0))
            self.render(f"/geopolitics/blocs/{b['id']}/", "geo_bloc.html", og_image="/og/geopolitics.png", b=b, rows=rows,
                        blocs=g.blocs, as_of=g.blocs_as_of, al=al, powers=geopolitics.POWER_NAMES, srcs=srcs_all)
            self.search.append({"t": b["full"], "u": f"/geopolitics/blocs/{b['id']}/", "k": "Bloc", "s": b["kind"],
                                "o": [b["name"], f"{b['name']} members", f"{b['name']} countries"]})
        spend_by = {r["e"]["entity_id"]: r for r in dsum["spend"]}
        dsrcs = {s: self.m.sources[s] for s in ("factbook", "wb-wdi", "fas", "ucdp") if s in self.m.sources}
        for iso, prof in self.defence.items():
            e = self.by_id[iso]
            forces = self.m.latest(iso, "armed-forces", min_year=2015) if "armed-forces" in self.m.indicators else None
            share = self.m.latest(iso, "armed-forces-share", min_year=2015) if "armed-forces-share" in self.m.indicators else None
            self.render(f"/geopolitics/defence/{e['slug']}/", "geo_defence_country.html", og_image="/og/geopolitics.png", c=e, d=prof,
                        spend=spend_by.get(iso), n_spend=len(dsum["spend"]), forces=forces, share=share,
                        nuclear=g.nuclear["states"].get(iso), nuclear_src=g.nuclear, tests=g.nuclear.get("tests", {}).get(iso),
                        usd_rank=next((k for k, r in enumerate(dsum["usd"], 1) if r["e"]["entity_id"] == iso), None), n_usd=len(dsum["usd"]), treaties=g.treaty_status(iso),
                        power=g.power_by.get(iso), n_power=len(g.power), blocs=g.bloc_of.get(iso, []),
                        deaths3=g.deaths(iso, range((g.final_year or 2025) - 2, (g.final_year or 2025) + 1)), fy=g.final_year or 2025,
                        srcs=dsrcs)
            self.search.append({"t": f"{e['name']} military and defence", "u": f"/geopolitics/defence/{e['slug']}/", "k": "Defence",
                                "s": "Forces, spending, equipment, service, space",
                                "o": [f"{e['name']} military", f"{e['name']} army", f"{e['name']} defence budget", f"{e['name']} weapons"]})
        self.geo_embeds(g, crises)
        g.write_files(DIST / "geopolitics" / "data")
        (DIST / "geopolitics" / "data" / "events.json").write_text(json.dumps(g.events, separators=(",", ":")), encoding="utf-8")
        self.feeds(g, br)

    def feeds(self, g, br) -> None:
        """RSS 2.0 feeds: the weekly briefing, the trend reports and one weekly digest per country."""
        from email.utils import format_datetime
        from xml.sax.saxutils import escape as x
        base = self.cfg["base_url"].rstrip("/")
        when = format_datetime(datetime.strptime(self.m.release, "%Y-%m-%d").replace(tzinfo=timezone.utc))

        def feed(path, title, link, desc, items):
            body = "".join(f"<item><title>{x(t)}</title><link>{x(base + u)}</link><guid isPermaLink=\"false\">{x(base + u)}#{self.m.release}</guid>"
                           f"<pubDate>{when}</pubDate><description>{x(d)}</description></item>" for t, u, d in items)
            out = DIST / "feeds" / path
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(f'<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel><title>{x(title)}</title>'
                           f"<link>{x(base + link)}</link><description>{x(desc)}</description><language>en</language>"
                           f"<lastBuildDate>{when}</lastBuildDate>{body}</channel></rss>", encoding="utf-8")

        lines = []
        if br.get("conflict"):
            c = br["conflict"]
            lines.append(f"{fmt(c['ytd'], 0)} deaths in organised violence in {c['year']} to {c['last']} (UCDP, preliminary), "
                         f"against {fmt(c['same'], 0)} in the same months of {br['final_year']}.")
        if br.get("attention"):
            lines.append("Rising in world news: " + ", ".join(a["e"]["name"] for a in br["attention"][:3]) + ".")
        feed("alerts.xml", f"{self.cfg['name']}: risk alerts", "/geopolitics/risk/",
             "Countries whose risk rose sharply or whose conflict deaths jumped, from verified data.",
             [(f"Alert: {a['e']['name']}", f"/countries/{a['e']['slug']}/", a["text"]) for a in g.alerts] or
             [("No alerts this week", "/geopolitics/risk/", "No country crossed the alert thresholds in this release.")])
        feed("briefing.xml", f"{self.cfg['name']}: weekly world briefing", "/geopolitics/briefing/",
             "What changed in world affairs this week, from verified data.",
             [(f"The world this week ({self.m.release})", "/geopolitics/briefing/", " ".join(lines) or "Weekly briefing.")])
        if getattr(self, "rp", None):
            feed("reports.xml", f"{self.cfg['name']}: global trend reports", "/reports/", "Global trend reports written from open data.",
                 [(r["title"], f"/reports/{r['id']}/", " ".join(r["findings"][:3])) for r in self.rp.reports])
        for e in self.countries:
            c = g.country(e["entity_id"]) or {}
            parts = [f"ALERT: {a['text']}" for a in g.alerts_by.get(e["entity_id"], [])]
            if c.get("risk"):
                r = c["risk"]
                parts.append(f"Geopolitical risk index {r['score']:.0f} ({r['band']}, #{r['rank']} of {c['n_risk']}).")
            if c.get("cand"):
                parts.append(f"{fmt(c['cand'], 0)} conflict deaths so far in {c['cand_year']} (UCDP, preliminary).")
            if c.get("align"):
                parts.append("UN votes with " + ", ".join(f"{geopolitics.POWER_NAMES[p]} {100 * v[1]:.0f}%" for p, v in c["align"].items()) + ".")
            feed(f"countries/{e['slug']}.xml", f"{e['name']}: weekly update", f"/countries/{e['slug']}/",
                 f"Weekly data update on {e['name']} from {self.cfg['name']}.",
                 [(f"{e['name']}: update for {self.m.release}", f"/countries/{e['slug']}/", " ".join(parts) or "New data release.")])

    def reports_pages(self) -> None:
        rp = reports.Reports(self.m, self.countries, self.by_id, self.mk.show)
        self.rp = rp
        for r in rp.reports:
            lines = [f for f in r["findings"][:3]]
            og.card(DIST / "og" / "reports" / f"{r['id']}.png", self.cfg["name"], "Global trend report", r["title"],
                    [x if len(x) < 70 else x[:67] + "…" for x in lines])
            others = [x for x in rp.reports if x["id"] != r["id"]]
            self.render(f"/reports/{r['id']}/", "report.html", og_image=f"/og/reports/{r['id']}.png", r=r, others=others,
                        src_names={s: self.m.sources[s] for s in sorted({self.m.indicators[i]["source"] for i in r["inds"]})
                                   if s in self.m.sources})
            self.search.append({"t": r["title"], "u": f"/reports/{r['id']}/", "k": "Report", "s": r["kicker"],
                                "o": ["report", "global trends", "analysis"]})
        regions = rp.region_reports()
        for r in regions:
            r["dek"] = (f"How the {r['n']} countries of {r['g']['name']} compare with the world, who leads the region "
                        f"and who has moved fastest, written from release {self.m.release}.")
            self.render(f"/reports/regions/{r['id']}/", "report.html", r=r, others=[x for x in regions if x["id"] != r["id"]],
                        base_url="/reports/regions/",
                        src_names={s: self.m.sources[s] for s in ("wb-wdi", "ember") if s in self.m.sources})
            self.search.append({"t": r["title"], "u": f"/reports/regions/{r['id']}/", "k": "Report", "s": "Regional report"})
        self.region_reports = regions
        rp.builder_files(self.mk.hubs, DIST / "reports" / "data")
        self.render("/reports/build/", "report_builder.html", countries=self.countries, hubs=self.mk.hubs)
        self.render("/reports/", "reports_index.html", reports=rp.reports, regions=self.region_reports)
        self.search.append({"t": "Reports", "u": "/reports/", "k": "Reports", "s": "Global trend reports",
                            "o": ["analysis", "custom report", "country report"]})
        self.search.append({"t": "Build a country report", "u": "/reports/build/", "k": "Reports",
                            "s": "Custom report for any country", "o": ["custom report", "country profile", "pdf"]})

    def markets_pages(self) -> None:
        hubs = self.mk.hubs
        for h in hubs:
            h["csv"] = f"/markets/{h['id']}/{h['id']}-latest.csv"
            self.mk.write_csv(h, DIST / "markets" / h["id"] / f"{h['id']}-latest.csv")
            lines = []
            if h["world_text"]:
                lines.append(f"{h['hl']['name']}, world: {h['world_text']} ({h['world'][0]})")
            for r in h["top"][:3]:
                lines.append(f"{r['rank']}. {r['e']['name']}  {r['text']}")
            og.card(DIST / "og" / "markets" / f"{h['id']}.png", self.cfg["name"], "Market data", h["name"], lines[:4])
            others = [x for x in hubs if x["id"] != h["id"]]
            self.render(f"/markets/{h['id']}/", "market.html", og_image=f"/og/markets/{h['id']}.png", h=h,
                        others=others, src_names={s: self.m.sources[s] for s in h["sources"] if s in self.m.sources})
            self.search.append({"t": h["name"], "u": f"/markets/{h['id']}/", "k": "Market", "s": h["kicker"],
                                "o": [h["hl"]["name"], "market size", "industry"]})
        self.render("/markets/", "markets_index.html", hubs=hubs,
                    n_ind=len({i for h in hubs for i in h["indicators"]}))
        self.search.append({"t": "Markets", "u": "/markets/", "k": "Markets", "s": "Industry data by country",
                            "o": ["industries", "market size", "statistics"]})

    def explore(self) -> None:
        inds = sorted(self.m.indicators.values(), key=lambda i: (i["dimension"], i["name"]))
        self.render("/explore/", "explore.html", indicators=inds, dims=self.dims)

    def rankings(self) -> None:
        groups = {}
        for r in self.rk.values():
            groups.setdefault(r["kind"], []).append(r)
        self.render("/rankings/", "rankings_index.html", groups=groups,
                    order=["official_reproduction", "original_composite", "single_indicator"])
        regions = sorted({c["region"] for c in self.countries})
        incomes = ["High income", "Upper middle income", "Lower middle income", "Low income"]
        for r in self.rk.values():
            rows = self.ranking_rows(r)
            pillars = r["definition"].get("pillars", [])
            ind_meta = self.ind(r["indicator"]) if r.get("indicator") else None
            if r["kind"] == "official_reproduction":
                chip = self.chip(r.get("indicator") or r["definition"].get("indicator", "hdi"), r["definition"]["year"])
            elif ind_meta:
                chip = self.chip(ind_meta["id"], None)
            else:
                chip = None
            self.ranking_extras(r, rows)
            why = self.why_data(r)
            if why:
                (DIST / "rankings" / r["ranking_id"]).mkdir(parents=True, exist_ok=True)
                (DIST / "rankings" / r["ranking_id"] / "why.json").write_text(json.dumps(why, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
            self.render(f"/rankings/{r['ranking_id']}/", "ranking.html", og_image=f"/og/rankings/{r['ranking_id']}.png", r=r, rows=rows, pillars=pillars,
                        ind=ind_meta, chip=chip, regions=regions, incomes=incomes,
                        map_values=self.map_values(r), hdi_check=self.m.hdi_check,
                        indicators=self.m.indicators, why=why, moves=self.moves.get(r["ranking_id"], {}), prev_release=self.prev_release)
            # the indicator's short id is an alias, so "gdp" finds the GDP ranking itself, not GDP per capita
            self.search.append({"t": r["name"], "u": f"/rankings/{r['ranking_id']}/", "k": "Ranking",
                                "s": KIND_LABEL[r["kind"]],
                                "o": [x.replace("-", " ") for x in {r.get("indicator") or "", r["ranking_id"]} if x]})

    def load_moves(self, model) -> tuple[dict, dict, str | None]:
        """Why it moved: rank changes since the previous release, each with its cause, and rank history
        across releases. Also written to the API as rank_changes.json and rank_history.json."""
        rels = DIST / "v1" / "releases"
        prev = changes.previous_release(rels, model.release, RAW / "prev_release")
        if not prev:
            return {}, {}, None
        cur = lambda ind, e: {y: v for y, v, _ in model.series(e, ind)}
        moves = changes.rank_changes(model.rankings, prev, cur, model.indicators,
                                     load_yaml("method_changes.yaml").get("changes") or [])
        hist_file = prev.path / "rank_history.json"
        if hist_file.exists():
            hist = json.loads(hist_file.read_text(encoding="utf-8"))
        else:                                   # rebuild from the releases on disk, oldest first
            hist = {}
            for d in sorted(p for p in rels.iterdir() if p.is_dir() and p.name < model.release) if rels.exists() else []:
                old = changes.Release(d)
                snap = {rid: r for rid in model.rankings if (r := old.ranking(rid))}
                hist = changes.append_history(hist, d.name, snap)
        hist = changes.append_history(hist, model.release, model.rankings)
        for out in (rels / model.release, DIST / "v1" / "latest"):
            if out.exists():
                (out / "rank_history.json").write_text(json.dumps(hist, separators=(",", ":")), encoding="utf-8")
                (out / "rank_changes.json").write_text(json.dumps({"release": model.release, "previous": prev.date,
                                                                  "changes": moves}, separators=(",", ":"), default=str), encoding="utf-8")
        n = sum(len(v) for v in moves.values())
        print(f"  rank changes since {prev.date}: {n} across {len(moves)} rankings")
        return moves, hist, prev.date

    HEAD_STATS = (("gdp", "gdp", "GDP"), ("gdp-per-capita-ppp", "gdp-per-capita-ppp", "GDP per person, PPP"),
                  ("population", "population", "Population"), ("life-expectancy", "life-expectancy", "Life expectancy"),
                  ("hdi", "human-development-index", "Human Development Index"), (None, "capability-index", "Capability Index"))

    def country_header(self, eid: str) -> dict:
        """Everything the top of a country page shows, computed from the data; empty parts are left out."""
        stats = []
        for ind_id, rid, label in self.HEAD_STATS:
            r = self.rk.get(rid)
            row = next((x for x in r["results"] if x["entity_id"] == eid), None) if r else None
            if ind_id:
                lt = self.m.latest(eid, ind_id)
                if not lt:
                    stats.append({"label": label, "value": None})
                    continue
                ind = self.m.indicators[ind_id]
                ser = [(y, v) for y, v, _ in self.m.series(eid, ind_id) if y > lt[0] - 10]
                stats.append({"label": label, "value": lt[1], "year": lt[0], "status": lt[2], "ind": ind,
                              "rank": (row["rank"], r["ranked_count"]) if row and row.get("rank") else None,
                              "spark": svg.sparkline(ser, w=96, h=24, label=f"{label}, last 10 years") if len(ser) > 2 else ""})
            elif r:
                stats.append({"label": label, "value": row["score"] if row else None, "index": True,
                              "rank": (row["rank"], r["ranked_count"]) if row and row.get("rank") else None, "spark": ""})
        # rank strip: one dot per ranking on a 1..N scale, grouped by theme
        dims = {d["id"]: d["name"] for d in self.m.dimensions}
        groups: dict[str, list] = {}
        for rid, r in self.rk.items():
            row = next((x for x in r["results"] if x["entity_id"] == eid), None)
            if not row or not row.get("rank") or r["ranked_count"] < 2:
                continue
            theme = next((dims.get(t, t.capitalize()) for t in r.get("topics", [])), "Other")
            unit = r.get("unit") or ""
            val = (f"{row['score']:.1f}" if r["kind"] == "original_composite" else fmt(row["score"], r.get("decimals", 1), unit)) if row.get("score") is not None else ""
            groups.setdefault(theme, []).append({"rid": rid, "name": r["name"], "rank": row["rank"], "of": r["ranked_count"],
                                                 "pos": (row["rank"] - 1) / (r["ranked_count"] - 1), "val": val})
        strip = sorted(groups.items(), key=lambda g: -len(g[1]))
        # peers: same region and income group, closest GDP per person (log distance); fall back to the region
        e = self.by_id[eid]
        mine = self.m.latest(eid, "gdp-per-capita-ppp")
        cand = [x for x in self.countries if x["entity_id"] != eid and x["region_id"] == e["region_id"] and x.get("income_id") == e.get("income_id")]
        if len(cand) < 5:
            cand = [x for x in self.countries if x["entity_id"] != eid and x["region_id"] == e["region_id"]]
        import math as _m
        def dist(x):
            lt = self.m.latest(x["entity_id"], "gdp-per-capita-ppp")
            return abs(_m.log(lt[1]) - _m.log(mine[1])) if (lt and mine and lt[1] > 0 and mine[1] > 0) else 99
        pages = {p["key"]: p["url"] for p in self.compare_pairs()}
        peers = []
        for x in sorted(cand, key=dist)[:5]:
            a, b = sorted((e, x), key=lambda y: y["slug"])
            url = pages.get((a["entity_id"], b["entity_id"])) or f"/compare/#c={eid},{x['entity_id']}"
            peers.append({"e": x, "url": url})
        return {"stats": stats, "strip": strip, "peers": peers, "popular": self.top_pairs(eid, 5),
                "people": self.m.latest(eid, "population")}

    def world_rank(self, ind_id: str, eid: str):
        """(rank, of) of a country's latest value among all countries with data; lower first if lower is better."""
        if not hasattr(self, "_wr"):
            self._wr = {}
        if ind_id not in self._wr:
            ind = self.m.indicators[ind_id]
            vals = [(e["entity_id"], lt[1]) for e in self.countries if (lt := self.m.latest(e["entity_id"], ind_id))]
            vals.sort(key=lambda x: x[1], reverse=ind["direction"] != "lower_better")
            self._wr[ind_id] = {e: (i + 1, len(vals)) for i, (e, _) in enumerate(vals)}
        return self._wr[ind_id].get(eid)

    def why_data(self, r: dict) -> dict:
        """Per-country explanations for a ranking page, read by why.js when a row's "Why" is opened."""
        out = {}
        if r["kind"] == "original_composite":
            for row in r["results"]:
                if row.get("rank") and row.get("drivers"):
                    out[row["entity_id"]] = {"s": explain.why_sentence(row, r["ranked_count"], self.m.indicators),
                                             "d": [[d["name"], round(d["points"], 1)] for d in explain.drivers(row, self.m.indicators, 10)]}
            self._add_moves(r, out)
            return out
        if r["kind"] != "single_indicator" or r.get("indicator") not in self.m.indicators:
            return out
        ind = self.m.indicators[r["indicator"]]
        ref = r["definition"].get("reference_year") or int(self.m.release[:4])
        ids = [row["entity_id"] for row in r["results"]]
        hist = explain.rank_history({e: [(y, v) for y, v, _ in self.m.series(e, ind["id"])] for e in ids},
                                    r.get("order", "desc"), list(range(ref - 10, ref + 1)))
        near = explain.neighbours(r["results"])
        for row in r["results"]:
            e = row["entity_id"]
            if not row.get("rank"):
                continue
            nb = near.get(e, {})
            side = lambda x: [self.by_id[x[0]]["name"], summaries.say(x[1], ind, fmt)] if x else None
            out[e] = {"v": summaries.say(row["score"], ind, fmt), "y": row.get("year"),
                      "above": side(nb.get("above")), "below": side(nb.get("below")), "h": hist.get(e, [])[-10:]}
        self._add_moves(r, out)
        return out

    def _add_moves(self, r: dict, out: dict) -> None:
        for e, ch in self.moves.get(r["ranking_id"], {}).items():
            if e in out:
                out[e]["m"] = f"Since the {ch['prev_release']} release: {ch['text']}"


    def ranking_extras(self, r: dict, rows: list[dict]) -> None:
        """Share card and embeddable top-10 chart for one ranking."""
        ranked = [x for x in rows if x["rank"]]
        dec = 1 if r["kind"] == "original_composite" else r["decimals"]
        text = lambda v: fmt(v, dec, r["unit"]) + ("%" if r["unit"].startswith("%") else "")
        og.card(DIST / "og" / "rankings" / f"{r['ranking_id']}.png", self.cfg["name"], KIND_LABEL[r["kind"]], r["name"],
                [f"{x['rank']}. {x['name']}  {text(x['score'])}" for x in ranked[:3]])
        top = ranked[:10]
        mx = max((abs(x["score"]) for x in top), default=1) or 1
        items = [{**x, "text": text(x["score"]), "bar": round(max(2, 100 * abs(x["score"]) / mx), 1)} for x in top]
        html = self.env.get_template("embed.html").render(r=r, rows=items)
        path = DIST / "embed" / "rankings" / r["ranking_id"] / "index.html"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(html, encoding="utf-8")

    def country_dims(self, e: dict) -> list[dict]:
        out = []
        for d in self.m.dimensions:
            items = []
            for ind in self.m.indicators.values():
                if ind["dimension"] != d["id"]:
                    continue
                ser = self.m.series(e["entity_id"], ind["id"])
                if not ser:
                    continue
                y, v, s = ser[-1]
                pts = [(yy, vv) for yy, vv, _ in ser if yy >= 2000]
                items.append({"ind": ind, "value": v, "year": y, "status": s,
                              "spark": svg.sparkline(pts, label=ind["name"]),
                              "chip": self.chip(ind["id"], y, s), "stale": y < 2019, "very_old": y < self.old_before,
                              "wr": self.world_rank(ind["id"], e["entity_id"]),
                              "pct": self.pct.get((e["entity_id"], ind["id"]))})
            if items:
                out.append({"dim": d, "items": items})
        return out

    def positions(self, eid: str) -> list[dict]:
        out = []
        for r in self.rk.values():
            row = next(x for x in r["results"] if x["entity_id"] == eid)
            out.append({"r": r, "row": row})
        out.sort(key=lambda p: (p["row"]["rank"] is None,
                                ["official_reproduction", "original_composite", "single_indicator"].index(p["r"]["kind"])))
        return out

    def countries_pages(self) -> None:
        from .build_data import percentiles
        self.pct = percentiles(self.m)
        self.questions = load_yaml("country_questions.yaml")["questions"]
        by_region = {}
        for c in self.countries:
            by_region.setdefault(c["region"], []).append(c)
        self.render("/countries/", "countries_index.html", by_region=dict(sorted(by_region.items())),
                    countries=self.countries)
        cap = self.rk["capability-index"]
        cap_rows = {r["entity_id"]: r for r in cap["results"]}
        area_ranking = self.rk.get("surface-area")
        area_rows = {r["entity_id"]: r for r in area_ranking["results"]} if area_ranking else {}
        for c in self.countries:
            eid = c["entity_id"]
            key = {k: self.m.latest(eid, k) for k in ("population", "gdp", "gdp-per-capita-ppp", "hdi", "life-expectancy")}
            peers = [self.by_id[p] for p in self.m.groups.get(c["region_id"], []) if p != eid]
            pillar_names = {p["id"]: p["name"] for p in cap["definition"]["pillars"]}
            cr = cap_rows.get(eid)
            pb = svg.pillar_bars([(pillar_names[k], v) for k, v in cr["pillar_scores"].items()]) if cr and cr["rank"] else ""
            composites = []
            for comp in (r for r in self.rk.values() if r["kind"] == "original_composite"):
                row = next(x for x in comp["results"] if x["entity_id"] == eid)
                names = {p["id"]: p["name"] for p in comp["definition"]["pillars"]}
                bars = svg.pillar_bars([(names[k], v) for k, v in row["pillar_scores"].items()]) if row["rank"] else ""
                composites.append({"r": comp, "row": row, "bars": bars,
                                   "why": explain.why_sentence(row, comp["ranked_count"], self.m.indicators),
                                   "dbars": explain.bars_html(explain.drivers(row, self.m.indicators, 8))})
            hdi_ser = [(y, v) for y, v, _ in self.m.series(eid, "hdi")]
            gdp_ser = [(y, v) for y, v, _ in self.m.series(eid, "gdp-per-capita-ppp")]
            charts = []
            if hdi_ser:
                charts.append(("Human Development Index", svg.line_chart(
                    [{"label": c["name"], "points": hdi_ser}], "index", decimals=2, title=f"HDI of {c['name']}"),
                    self.chip("hdi", hdi_ser[-1][0])))
            if gdp_ser:
                charts.append(("GDP per capita, PPP (current international $)", svg.line_chart(
                    [{"label": c["name"], "points": gdp_ser}], "$", decimals=0, title=f"GDP per capita of {c['name']}"),
                    self.chip("gdp-per-capita-ppp", gdp_ser[-1][0])))
            proj = self.projection_chart(eid, c["name"])
            if proj:
                charts.append(("Population to 2100 (UN)", proj, self.chip("median-age", 2100, "forecast")))
            pair_links = [(p["a"], p["b"]) for p in self.top_pairs(eid)]
            lines = []
            if key.get("population"):
                lines.append(f"Population {fmt(key['population'][1], 0)} ({key['population'][0]})")
            if key.get("gdp-per-capita-ppp"):
                lines.append(f"GDP per person, PPP {fmt(key['gdp-per-capita-ppp'][1], 0)}")
            if key.get("hdi"):
                lines.append(f"Human Development Index {key['hdi'][1]:.3f}")
            og.card(DIST / "og" / "countries" / f"{c['slug']}.png", self.cfg["name"], c["region"], c["name"], lines)
            self.render(f"/countries/{c['slug']}/", "country.html", og_image=f"/og/countries/{c['slug']}.png", c=c, key=key, dims=self.country_dims(c),
                        head=self.country_header(eid), countries=self.countries,
                        recon=[(self.m.indicators[i], self.recon_by[i][eid], svg.line_chart(
                            [{"label": "World Bank", "points": self.recon_by[i][eid]["series"][0], "cls": "s1"},
                             {"label": "UN (WPP 2024)", "points": self.recon_by[i][eid]["series"][1], "cls": "s2"}],
                            self.m.indicators[i]["unit"], decimals=self.m.indicators[i]["decimals"],
                            title=f"{self.m.indicators[i]['name']}: World Bank and UN"))
                               for i in self.recon_by if eid in self.recon_by[i]], alt_src=self.m.sources.get("un-wpp", {}),
                        positions=self.positions(eid), peers=peers, mk=self.mk.country_shares(eid), geo=self.geo.country(eid), dfc=self.defence.get(eid),
                        summary=summaries.country(c, self.rk, self.m.indicators, fmt),
                        rank_moves=[(self.rk[rid], ch[eid], self.rank_hist.get(rid, {}).get(eid, [])) for rid, ch in self.moves.items() if eid in ch],
                        prev_release=self.prev_release, so_twins=self.so.twins.get(eid),
                        so_targets=self.so.targets.get(eid, []), so_cov=self.so.coverage.get(eid),
                        geo_powers=geopolitics.POWER_NAMES, region=self.by_id[c["region_id"]],
                        income=self.by_id.get(c["income_id"]) if c["income_id"] else None,
                        cap=cap, cap_row=cr, pillar_bars=pb, composites=composites, charts=charts, pair_links=pair_links,
                        chips={k: self.chip(k, v[0], v[2]) for k, v in key.items() if v},
                        hist=self.hist[eid], chain=self.history_chain(eid), answers=self.country_answers(eid),
                        facts=self.m.facts.get(eid, {}), area=self.m.latest(eid, "surface-area"),
                        area_row=area_rows.get(eid), area_of=area_ranking["ranked_count"] if area_ranking else None)
            self.search.append({"t": c["name"], "u": f"/countries/{c['slug']}/", "k": "Country",
                                "s": c["region"], "a": c["entity_id"], "f": (c.get("iso2") or "").lower(),
                                "o": [x for x in [c["source_name"], *c.get("aliases", [])] if x != c["name"]]})

    @staticmethod
    def century(y: int) -> str:
        n = (y - 1) // 100 + 1 if y > 0 else (-y - 1) // 100 + 1
        suf = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
        return f"{n}{suf} century" + (" BCE" if y < 0 else "")

    def history_chain(self, eid: str) -> list[str]:
        """Main succession for the country-page teaser: largest non-umbrella holders, in order."""
        rows = [p for p in self.hist[eid]["polities"] if not p["umbrella"] and p["peak"] >= 0.3]
        rows.sort(key=lambda p: (p["last"], p["first"]))      # so the present-day state comes last
        return [p["name"] for p in rows]

    def history_pages(self) -> None:
        for c in self.countries:
            eid = c["entity_id"]
            h = self.hist[eid]
            strip = svg.succession(h["polities"], h["range"][0], h["range"][1], h["events"]) if h["polities"] else ""
            groups, cur = [], None
            for e in h["events"]:
                name = self.century(e["start"])
                if name != cur:
                    groups.append((name, []))
                    cur = name
                groups[-1][1].append(e)
            longrun = []
            lr = h["longrun"]
            if len(lr["gdppc"]) >= 2:
                longrun.append(("GDP per capita (2011 int. $)", svg.line_chart(
                    [{"label": c["name"], "points": [tuple(p) for p in lr["gdppc"]]}], "$", decimals=0,
                    title=f"GDP per capita of {c['name']} over the long run", connect=True, log=True)))
            if len(lr["pop"]) >= 2:
                longrun.append(("Population", svg.line_chart(
                    [{"label": c["name"], "points": [tuple(p) for p in lr["pop"]]}], "people", decimals=1,
                    title=f"Population of {c['name']} over the long run", connect=True, log=True)))
            self.render(f"/countries/{c['slug']}/history/", "history.html", og_image=f"/og/countries/{c['slug']}.png", c=c, h=h, strip=strip,
                        events_by_century=groups, longrun=longrun, by_id=self.by_id)
            self.search.append({"t": f"{c['name']}: history", "u": f"/countries/{c['slug']}/history/",
                                "k": "History", "s": "200 BCE to today"})

    def world_page(self) -> None:
        labels = [("population", "Population"), ("gdp", "GDP (current US$)"), ("gdp-per-capita-ppp", "GDP per person, PPP"),
                  ("life-expectancy", "Life expectancy"), ("hdi", "Human Development Index"), ("internet-users", "Internet users"),
                  ("co2-per-capita", "CO₂ per person"), ("fertility", "Fertility rate"), ("urban-share", "Urban population")]
        key = []
        for ind_id, label in labels:
            lt = self.m.latest("WLD", ind_id)
            if lt:
                key.append({"ind": self.m.indicators[ind_id], "label": label, "value": lt[1], "chip": self.chip(ind_id, lt[0], lt[2])})
        wpop, wgdp = self.m.latest("WLD", "population"), self.m.latest("WLD", "gdp")
        regions = []
        for gid, members in self.m.groups.items():
            g = self.by_id[gid]
            if g["group_kind"] != "region":
                continue
            pop = sum((self.m.latest(x, "population") or (0, 0))[1] for x in members)
            gdp = sum((self.m.latest(x, "gdp") or (0, 0))[1] for x in members)
            regions.append({"g": g, "n": len(members), "people": pop, "gdp": gdp, "pop_share": 100 * pop / wpop[1],
                            "gdp_share": 100 * gdp / wgdp[1]})
        regions.sort(key=lambda r: -r["people"])
        charts = []
        for ind_id, title in (("population", "World population"), ("gdp-per-capita-ppp", "GDP per person, PPP"),
                              ("life-expectancy", "Life expectancy"), ("co2-per-capita", "CO₂ per person")):
            ind = self.m.indicators[ind_id]
            pts = [(y, v) for y, v, _ in self.m.series("WLD", ind_id)]
            if pts:
                charts.append((title, svg.line_chart([{"label": "World", "points": pts}], ind["unit"],
                                                     decimals=ind.get("decimals", 1), title=title)))
        proj = self.projection_chart("WLD", "the world")
        if proj:
            charts.append(("World population to 2100 (UN)", proj))
        wlines = [f"{x['label']} {fmt(x['value'], x['ind'].get('decimals', 1), x['ind']['unit'])}" for x in key[:3]]
        og.card(DIST / "og" / "world.png", self.cfg["name"], "Global totals", "The world in numbers", wlines)
        self.render("/world/", "world.html", og_image="/og/world.png", key=key, regions=regions, charts=charts, dims=self.country_dims(self.by_id["WLD"]))
        self.search.append({"t": "World", "u": "/world/", "k": "World", "s": "Global totals and live estimates",
                            "o": ["global", "world population", "earth"]})
        if self.env.globals["live"]:
            self.render("/methodology/live-estimates/", "live_method.html", b=self.env.globals["live"]["base"])

    def regions(self) -> None:
        groups = sorted((self.by_id[g] | {"n": len(mem)} for g, mem in self.m.groups.items()), key=lambda g: (g["group_kind"], g["name"]))
        self.render("/regions/", "regions_index.html", groups=groups)
        for gid, members in self.m.groups.items():
            g = self.by_id[gid]
            rows = []
            for mid in sorted(members, key=lambda x: self.by_id[x]["name"]):
                e = self.by_id[mid]
                rows.append({"e": e, **{k: self.m.latest(mid, k) for k in
                                        ("population", "gdp-per-capita-ppp", "hdi", "life-expectancy")}})
            self.render(f"/regions/{g['slug']}/", "region.html", g=g, rows=rows,
                        map_values={r["e"]["entity_id"]: 1 for r in rows})
            self.search.append({"t": g["name"], "u": f"/regions/{g['slug']}/", "k": "Group",
                                "s": "Region" if g["group_kind"] == "region" else "Income group"})

    def compare_rows(self, ids: list[str]) -> list[dict]:
        out = []
        for d in self.m.dimensions:
            items = []
            for ind in self.m.indicators.values():
                if ind["dimension"] != d["id"]:
                    continue
                vals = [self.m.latest(e, ind["id"]) for e in ids]
                if not any(vals):
                    continue
                years = {v[0] for v in vals if v}
                old = [bool(v) and v[0] < self.old_before for v in vals]
                lead = gap = None
                if all(vals):
                    a, b = vals[0][1], vals[1][1]
                    top = max(abs(a), abs(b))
                    gap = abs(a - b) / top if top else 0.0
                    if a != b and ind["direction"] in ("higher_better", "lower_better"):
                        lead = 0 if (a > b) == (ind["direction"] == "higher_better") else 1
                items.append({"ind": ind, "vals": vals, "years_differ": len(years) > 1, "old": old,
                              "all_old": all(o for v, o in zip(vals, old) if v), "lead": lead, "gap": gap,
                              "head": ind["id"] in HEADLINE, "big": False,
                              "spark": svg.pair_spark_data([[(y, v) for y, v, _ in self.m.series(e, ind["id"])] for e in ids])})
            if items:
                out.append({"dim": d, "items": items})
        # "big differences": the top quarter of rows by relative gap
        gaps = sorted(it["gap"] for d in out for it in d["items"] if it["gap"] is not None)
        if gaps:
            cut = gaps[int(len(gaps) * 0.75)]
            for d in out:
                for it in d["items"]:
                    it["big"] = it["gap"] is not None and it["gap"] >= cut and it["gap"] > 0
        return out

    def compare_pairs(self) -> list[dict]:
        """Comparison pages to build, most important first: curated, rivals, India vs each G20 member,
        G20 pairs, then neighbours (both over a million people). Pairs are canonical: slugs in alphabetical order."""
        if getattr(self, "_pairs", None) is not None:
            return self._pairs
        import csv as _csv
        pop = {e["entity_id"]: (self.m.latest(e["entity_id"], "population") or (0, 0))[1] for e in self.countries}
        out, seen = [], set()

        def add(a, b, why):
            if a not in self.by_id or b not in self.by_id or a == b or a not in pop or b not in pop:
                return
            ea, eb = sorted((self.by_id[a], self.by_id[b]), key=lambda e: e["slug"])
            key = (ea["entity_id"], eb["entity_id"])
            if key in seen:
                next(p for p in out if p["key"] == key)["why"].add(why)
                return
            seen.add(key)
            out.append({"key": key, "a": ea, "b": eb, "why": {why}, "url": f"/compare/{ea['slug']}-vs-{eb['slug']}/"})
        for a, b in self.cfg["curated_pairs"]:
            add(a, b, "Popular")
        for a, b in geopolitics.PAIRS:
            add(a, b, "Rivals and partners")
        g20 = next((b["members"] for b in load_yaml("blocs.yaml")["blocs"] if b["id"] == "g20"), [])
        for m in g20:
            add("IND", m, "India and the G20")
        for i, a in enumerate(g20):
            for b in g20[i + 1:]:
                add(a, b, "G20")
        path = RAW / "wikidata" / "facts" / "neighbours.csv"
        if path.exists():
            with open(path, encoding="utf-8", newline="") as f:
                for row in _csv.DictReader(f):
                    a, b = row["iso3"], row["extra"]
                    if pop.get(a, 0) >= 1e6 and pop.get(b, 0) >= 1e6:
                        add(a, b, "Neighbours")
        self._pairs = out
        return out

    def top_pairs(self, eid: str, n: int = 5) -> list[dict]:
        """A country's most relevant comparisons: rivals first, then neighbours, then the rest."""
        order = {"Popular": 0, "Rivals and partners": 1, "Neighbours": 2, "India and the G20": 3, "G20": 4}
        mine = [p for p in self.compare_pairs() if eid in p["key"]]
        mine.sort(key=lambda p: min(order[w] for w in p["why"]))
        return mine[:n]

    def compare(self) -> None:
        self.render("/compare/", "compare.html", countries=self.countries)
        pairs = self.compare_pairs()
        groups = {}
        for p in pairs:
            for w in p["why"]:
                groups.setdefault(w, []).append(p)
        self.render("/compare/popular/", "compare_popular.html", groups=groups, n=len(pairs),
                    order=["Popular", "Rivals and partners", "India and the G20", "G20", "Neighbours"])
        self.search.append({"t": "Popular comparisons", "u": "/compare/popular/", "k": "Compare", "s": f"{len(pairs)} country pairs"})
        for p in pairs:
            ea, eb = p["a"], p["b"]
            ids = [ea["entity_id"], eb["entity_id"]]
            charts = []
            pos = [{p["r"]["ranking_id"]: p for p in self.positions(e)} for e in ids]
            self.render(f"/compare/{ea['slug']}-vs-{eb['slug']}/", "compare_pair.html", ents=[ea, eb],
                        rows=self.compare_rows(ids), charts=charts, pos=pos, rankings=self.rk, indicators=self.m.indicators,
                        summary=summaries.pair(ea, eb, self.rk, self.m.indicators, fmt),
                        related=[q for q in self.top_pairs(ea["entity_id"], 4) + self.top_pairs(eb["entity_id"], 4) if q["key"] != p["key"]][:6])
            self.search.append({"t": f"{ea['name']} vs {eb['name']}", "u": f"/compare/{ea['slug']}-vs-{eb['slug']}/",
                                "k": "Compare", "s": "Side-by-side"})

    def topics(self) -> None:
        cards = []
        for d in self.m.dimensions:
            inds = [i for i in self.m.indicators.values() if i["dimension"] == d["id"]]
            rks = [r for r in self.rk.values() if d["id"] in r.get("topics", [])]
            cards.append({"d": d, "inds": inds, "rks": rks})
            self.render(f"/topics/{d['id']}/", "topic.html", d=d, inds=inds, rks=rks)
            self.search.append({"t": d["name"], "u": f"/topics/{d['id']}/", "k": "Topic", "s": d["blurb"]})
        self.render("/topics/", "topics_index.html", cards=cards)

    def data_pages(self) -> None:
        inds = list(self.m.indicators.values())
        alt_src = self.m.sources.get("un-wpp", {})
        self.render("/data/reconciliation/", "reconciliation.html", recon=self.recon, alt_src=alt_src,
                    indicators=self.m.indicators)
        self.search.append({"t": "Why sources disagree", "u": "/data/reconciliation/", "k": "Data",
                            "s": "World Bank and UN figures side by side"})
        self.render("/data/", "data_index.html", n_obs=sum(len(v) for v in self.m.obs.values()))
        self.render("/data/indicators/", "indicators_index.html", dims=self.m.dimensions, inds=inds,
                    sources=self.m.sources)
        countries = [c["entity_id"] for c in self.countries]
        used_in = {}
        for r in self.rk.values():
            for p in r["definition"].get("pillars", []):
                for i in p["indicators"]:
                    used_in.setdefault(i["id"], []).append(r)
            if r.get("indicator"):
                used_in.setdefault(r["indicator"], []).append(r)
        for comp in ("life-expectancy-hdr", "expected-schooling", "mean-schooling", "gni-per-capita"):
            used_in.setdefault(comp, []).append(self.rk["human-development-index"])
        for ind in inds:
            latest = []
            for e in countries:
                lt = self.m.latest(e, ind["id"])
                if lt:
                    latest.append({"e": self.by_id[e], "year": lt[0], "value": lt[1], "status": lt[2]})
            rev = ind["direction"] != "lower_better"
            latest.sort(key=lambda x: x["value"], reverse=rev)
            big = sorted(countries, key=lambda e: -((self.m.latest(e, "population") or (0, 0))[1]))[:6]
            series = [{"label": self.by_id[e]["name"], "points": [(y, v) for y, v, _ in self.m.series(e, ind["id"])],
                       "cls": f"s{i+1}"} for i, e in enumerate(big)]
            chart = svg.line_chart(series, ind["unit"], decimals=ind["decimals"], title=ind["name"])
            cov = {}
            for e in countries:
                for y, _, _ in self.m.series(e, ind["id"]):
                    cov[y] = cov.get(y, 0) + 1
            latest_year = max(cov) if cov else None
            recent = sum(1 for x in latest if x["year"] >= 2019)
            wl = self.m.latest("WLD", ind["id"])
            self.render(f"/data/indicators/{ind['id']}/", "indicator.html", ind=ind, src=self.src(ind["id"]),
                        recon_rows=self.recon.get(ind["id"], [])[:10], alt_src=self.m.sources.get("un-wpp", {}),
                        summary=summaries.indicator(ind, latest, fmt, world=(wl[0], wl[1]) if wl else None),
                        latest=latest, chart=chart, cov=sorted(cov.items()), latest_year=latest_year,
                        n_countries=len(countries), recent=recent, used_in=used_in.get(ind["id"], []),
                        dim=self.dims[ind["dimension"]],
                        map_values={x["e"]["entity_id"]: x["value"] for x in latest},
                        lower_better=ind["direction"] == "lower_better")
            self.search.append({"t": ind["name"], "u": f"/data/indicators/{ind['id']}/", "k": "Indicator",
                                "s": self.dims[ind["dimension"]]["name"]})
        used = sorted(({i["source"] for i in inds} | {"natural-earth", "wikidata", "cliopatria", "maddison", "ucdp", "unvotes", "unhcr", "ofac", "fas", "factbook", "openalex", "ghsl"}) & set(self.m.sources))
        excluded = [s for s in self.m.sources.values() if s["source_id"] not in used]
        fresh = freshness.report(self.m, int(self.m.release[:4]))
        for f in fresh:
            if f["status"] != "ok":
                print(f"  {f['status'].upper()}: {f['publisher']} newest data {f['newest_year']} (usual lag {f['lag']} years)")
        self.render("/data/sources/", "sources.html", used=[self.m.sources[s] for s in used], excluded=excluded,
                    counts={s: sum(1 for i in inds if i["source"] == s) for s in used}, warnings=self.m.warnings,
                    reliability=load_yaml("source_reliability.yaml")["sources"],
                    updated=source_updated_on(self.m.source_releases), freshness=fresh)
        rel = DIST / "v1" / "releases" / self.m.release
        files = [{"name": p.name, "bytes": p.stat().st_size} for p in sorted((rel / "bulk").iterdir())]
        self.render("/data/downloads/", "downloads.html", files=files)
        self.render("/methodology/trust/", "trust_method.html", sources=self.m.sources)
        self.render("/data/api/", "api.html", sample_country=self.countries[0] if self.countries else None)

    def methodology(self) -> None:
        self.render("/methodology/", "methodology_index.html", rankings=self.rk)
        for r in self.rk.values():
            md_path = CONTENT / "methodology" / f"{r['ranking_id']}.md"
            body = markdown.markdown(md_path.read_text(encoding="utf-8"), extensions=["tables"]) if md_path.exists() else ""
            self.render(f"/methodology/{r['ranking_id']}/", "methodology.html", r=r, body=body,
                        indicators=self.m.indicators, hdi_check=self.m.hdi_check, by_id=self.by_id,
                        sources=self.m.sources)

    def builder(self) -> None:
        cap = self.rk["capability-index"]
        comps = [r for r in self.rk.values() if r["kind"] == "original_composite"]
        self.render("/index-builder/", "builder.html", cap=cap, dims=self.m.dimensions, composites=comps)

    def load_beyond(self) -> None:
        """Universities and cities, grouped by country for the country pages."""
        self.unis = beyond.load_universities(self.m)
        for u in self.unis:
            u["country_label"] = {"TW": "Taiwan"}.get(u.get("cc") or "", "") if not u["iso3"] else ""
        self.cities, unmatched = beyond.load_cities(self.m)
        if unmatched:
            print(f"  cities: no country match for {', '.join(unmatched)}")
        by_c: dict[str, dict] = {}
        for u in self.unis:
            if u["iso3"]:
                by_c.setdefault(u["iso3"], {"unis": [], "cities": []})["unis"].append(u)
        for c in self.cities:
            if c["iso3"]:
                by_c.setdefault(c["iso3"], {"unis": [], "cities": []})["cities"].append(c)
        self.env.globals["beyond"] = by_c
        self.env.globals["beyond_counts"] = {"unis": len(self.unis), "cities": len(self.cities)}

        from .build_data import slugify
        used = set()
        for c in self.cities:
            base = slugify(f"{c['name']}-{c['iso3'] or c['country']}")
            slug, k = base, 2
            while slug in used:
                slug, k = f"{base}-{k}", k + 1
            used.add(slug)
            c["slug"] = slug

    def beyond_pages(self) -> None:
        def countries_of(items):
            isos = {x["iso3"] for x in items if x["iso3"]}
            opts = sorted(((i, self.by_id[i]["name"]) for i in isos), key=lambda t: t[1])
            extra = sorted({x.get("country_label") or x.get("country") for x in items if not x["iso3"]} - {None, ""})
            return opts + [(n, n) for n in extra]

        for u in self.unis:
            u.setdefault("country_label", "")
        if self.unis:
            meta = json.loads((RAW / "openalex" / "institutions.json.meta.json").read_text(encoding="utf-8"))
            self.render("/universities/", "universities.html", unis=self.unis, countries=countries_of(self.unis),
                        by_id=self.by_id, retrieved=meta.get("retrieved_at", "")[:10])
            self.search.append({"t": "Universities by research citations", "u": "/universities/", "k": "List", "s": "OpenAlex"})
        if self.cities:
            self.render("/cities/", "cities.html", cities=self.cities, countries=countries_of(self.cities), by_id=self.by_id)
            self.search.append({"t": "The world's largest cities", "u": "/cities/", "k": "List", "s": "GHSL urban centres"})
            for c in self.cities:
                same = [x for x in self.cities if x["iso3"] == c["iso3"]][:8] if c["iso3"] else []
                i = c["rank"] - 1
                near = [x for x in self.cities[max(0, i - 3):i + 4] if x["id"] != c["id"]]
                chart = svg.line_chart([{"label": c["name"], "points": c["series"]}], "people", decimals=0,
                                       title=f"{c['name']} population") if len(c["series"]) > 1 else ""
                self.render(f"/cities/{c['slug']}/", "city.html", c=c, country=self.by_id.get(c["iso3"]), same=same, near=near,
                            chart=chart, n=len(self.cities))
                country = self.by_id[c["iso3"]]["name"] if c["iso3"] else c["country"]
                self.search.append({"t": c["name"], "u": f"/cities/{c['slug']}/", "k": "City",
                                    "s": f"{country} · {fmt(c['people'], 0)} people", "o": [x.strip() for x in c["also"].split(";") if x.strip()][:3]})
        out = DIST / "data"
        out.mkdir(parents=True, exist_ok=True)
        (out / "universities.json").write_text(json.dumps({"source": "OpenAlex, CC0", "results": self.unis}, ensure_ascii=False,
                                                          separators=(",", ":")), encoding="utf-8")
        (out / "cities.json").write_text(json.dumps({"source": "GHS Urban Centre Database R2024A v1.2, European Commission JRC, CC BY 4.0",
                                                     "results": self.cities}, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")

    BULK_ABOUT = {
        "observations": "Every value: one row per country (or group), indicator and year, with status, source and licence.",
        "entities": "Countries and groups: names, slugs, ISO codes, region, income group, capital.",
        "indicators": "Indicator definitions: name, unit, direction, topic, source and licence.",
        "ranking_results": "Every ranking's results: rank, ties, score, rank range and coverage.",
        "sources": "Sources and their licences.",
    }
    FIELD_ABOUT = {
        "entity_id": "ISO 3166 alpha-3 code (WLD = world, other groups have their own ids)", "indicator_id": "Indicator id (see the list below)",
        "year": "Year the value describes", "value": "The value, in the indicator's unit", "status": "measured, estimate or forecast",
        "source": "Source id", "source_licence": "Licence of this value", "source_url": "Where it was downloaded",
        "retrieved_at": "When it was downloaded (UTC)", "modified": "True if this site changed the value (e.g. unit conversion)",
        "type": "country or a group kind", "slug": "URL name on this site", "name": "Display name", "iso3": "ISO alpha-3",
        "region": "World Bank region", "income": "World Bank income group", "capital": "Capital city",
        "definition": "What it measures", "unit": "Unit", "direction": "higher_better, lower_better or neutral",
        "dimension": "Topic", "applies_to": "Entity types it applies to", "source_code": "The source's own series code",
        "display_only": "Shown for reference; not used in calculations", "decimals": "Decimals shown on the site",
        "transform": "log if composites use its logarithm", "ranking_id": "Ranking id", "version": "Methodology version",
        "rank": "Rank (1 = top)", "is_tied": "Shares its rank", "score": "Score or value", "rank_low": "Best rank in the sensitivity test",
        "rank_high": "Worst rank in the sensitivity test", "coverage": "Share of the ranking's indicators available",
        "excluded_reason": "Why a country is not ranked",
    }

    def lab_pages(self) -> None:
        import duckdb
        res = lab.Lab(self).build()
        f = res["findings"]
        inds = sorted(({"id": i["id"], "name": i["name"], "dimension": i["dimension"], "unit": i["unit"], "source": i["source"]}
                       for i in self.m.indicators.values()
                       if i["source"] != "gdelt" and not self.m.sources.get(i["source"], {}).get("no_modification")),
                      key=lambda i: i["name"].casefold())
        n_countries = len(self.countries)
        self.render("/lab/", "lab.html", f=f, n_inds=len(res["corr"]["ids"]), n_countries=n_countries)
        self.render("/lab/scatter/", "lab_scatter.html", inds=inds, dims=self.dims, n_countries=n_countries)
        self.render("/lab/correlations/", "lab_corr.html", inds=inds, dims=self.dims, method=res["corr"]["method"])
        self.render("/lab/findings/", "lab_findings.html", f=f)
        bulk = DIST / "v1" / "latest" / "bulk"
        files, schemas = [], []
        for name, about in self.BULK_ABOUT.items():
            for ext in ("parquet", "csv.gz"):
                p = bulk / f"{name}.{ext}"
                if p.exists():
                    kb = p.stat().st_size / 1024
                    files.append({"name": f"{name}.{ext}", "url": f"/v1/latest/bulk/{name}.{ext}", "about": about,
                                  "size": f"{kb / 1024:.1f} MB" if kb > 1024 else f"{kb:.0f} KB"})
            p = bulk / f"{name}.parquet"
            if p.exists():
                cols = duckdb.sql(f"DESCRIBE SELECT * FROM read_parquet('{p.as_posix()}')").fetchall()
                schemas.append({"name": name, "cols": [{"name": c[0], "type": c[1].lower(), "about": self.FIELD_ABOUT.get(c[0], "")}
                                                       for c in cols]})
        self.render("/lab/data/", "lab_data.html", files=files, schemas=schemas, inds=inds,
                    base=self.cfg["base_url"].rstrip("/"))
        for url, t, s in (("/lab/", "The Lab", "Explore the data yourself"), ("/lab/scatter/", "Scatter explorer", "Plot any two indicators"),
                          ("/lab/correlations/", "Correlation atlas", "How indicators move together"),
                          ("/lab/findings/", "Findings", "What stood out in this release"),
                          ("/lab/data/", "Use the data", "Python, R and SQL starters")):
            self.search.append({"t": t, "u": url, "k": "Lab", "s": s})

    def insights(self) -> None:
        rel = {
            "n_obs": sum(len(v) for v in self.m.obs.values()), "n_rejects": len(self.m.rejects),
            "rejects_by_rule": {}, "source_releases": sorted(self.m.source_releases.values(),
                                                             key=lambda r: r["source_release_id"]),
        }
        for rj in self.m.rejects:
            rel["rejects_by_rule"][rj["rule"]] = rel["rejects_by_rule"].get(rj["rule"], 0) + 1
        self.stories = stories.build(self)
        for s in self.stories:
            self.render(f"/insights/{s['slug']}/", "story.html", sitemap=s["status"] == "published", s=s)
            if s["status"] == "published":
                self.search.append({"t": s["title"], "u": f"/insights/{s['slug']}/", "k": "Story", "s": s["dek"][:60]})
        self.render("/insights/", "insights.html", stories=self.stories)
        self.render(f"/insights/releases/{self.m.release}/", "release_notes.html", rel=rel,
                    rankings=self.rk, hdi_check=self.m.hdi_check, warnings=self.m.warnings,
                    rejects=self.m.rejects[:50], by_id=self.by_id)

    def static_pages(self) -> None:
        pages = {"about": "About", "editorial-policy": "Editorial policy", "errata": "Errata",
                 "licences": "Licences & how to cite", "funding": "Funding", "privacy": "Privacy"}
        for slug, title in pages.items():
            md = (CONTENT / "pages" / f"{slug}.md").read_text(encoding="utf-8")
            md = md.replace("{{ site.name }}", self.cfg["name"]).replace("{{ site.contact_email }}", self.cfg["contact_email"]) \
                   .replace("{{ release }}", self.m.release)
            body = markdown.markdown(md, extensions=["tables"])
            url = "/about/" if slug == "about" else f"/about/{slug}/"
            self.render(url, "page.html", title=title, body=body, about_nav=pages)
        self.render("/ask/", "ask.html")

    def write_search(self) -> None:
        (DIST / "search-index.json").write_text(json.dumps(self.search, ensure_ascii=False, separators=(",", ":")),
                                                encoding="utf-8")

    def write_agent_files(self) -> None:
        stats = {"release": self.m.release, "countries": len(self.m.countries()),
                 "indicators": len(self.m.indicators), "rankings": len(self.m.rankings)}
        for rel, text in agent_files.files(self.cfg, stats).items():
            out = DIST / rel
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(text, encoding="utf-8")

    def write_sitemap(self) -> None:
        base = self.cfg["base_url"].rstrip("/")
        lastmod = self.m.release
        pages = sorted(set(self.pages))
        ns = 'xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"'

        def urlset(chunk):
            body = "".join(f"<url><loc>{base}{u}</loc><lastmod>{lastmod}</lastmod></url>" for u in chunk)
            return f'<?xml version="1.0" encoding="UTF-8"?><urlset {ns}>{body}</urlset>'
        limit = 50000                                       # the sitemap protocol's per-file maximum
        if len(pages) <= limit:
            (DIST / "sitemap.xml").write_text(urlset(pages), encoding="utf-8")
        else:
            parts = [pages[i:i + limit] for i in range(0, len(pages), limit)]
            for k, chunk in enumerate(parts, 1):
                (DIST / f"sitemap-{k}.xml").write_text(urlset(chunk), encoding="utf-8")
            idx = "".join(f"<sitemap><loc>{base}/sitemap-{k}.xml</loc><lastmod>{lastmod}</lastmod></sitemap>" for k in range(1, len(parts) + 1))
            (DIST / "sitemap.xml").write_text(f'<?xml version="1.0" encoding="UTF-8"?><sitemapindex {ns}>{idx}</sitemapindex>', encoding="utf-8")
        (DIST / "robots.txt").write_text(f"User-agent: *\nAllow: /\nDisallow: /index-builder/\n\nSitemap: {base}/sitemap.xml\n")
        repo = self.cfg.get("repo_url", "").rstrip("/")
        if repo.startswith("https://github.com/"):
            # Releases are archived on GitHub by the deploy workflow; send release links there so they never break.
            dl = f"{repo}/releases/download/data-:date"
            rev = "".join(f"/compare/{p['b']['slug']}-vs-{p['a']['slug']}/ {p['url']} 301\n" for p in self.compare_pairs())
            (DIST / "_redirects").write_text(rev + f"/v1/releases/:date/bulk/:file {dl}/:file 302\n"
                                             f"/v1/releases/:date/:file {dl}/:file 302\n")
        (DIST / "_headers").write_text(
            "/v1/releases/*\n  Access-Control-Allow-Origin: *\n  Cache-Control: public, max-age=31536000, immutable\n"
            "/v1/latest/*\n  Access-Control-Allow-Origin: *\n  Cache-Control: public, max-age=3600\n"
            "/static/*\n  Cache-Control: public, max-age=604800\n")


def build(model: Model) -> None:
    Site(model).build()
    n = sum(1 for p in DIST.rglob("*.html"))
    print(f"  {n} HTML pages written to dist/")
