/* Read-only MCP server over the static release files, for the Worker (backlog WM-14 / API-02).
   Streamable HTTP, JSON responses only: POST a JSON-RPC 2.0 message to /mcp and get one JSON reply.
   It mirrors pipeline/mcp_server.py (the local stdio version); a test keeps the tool lists identical.
   No database, no model: every answer is read from the same files as the open API, so it carries the
   source, year and licence those files hold. A missing value is reported as missing, never estimated. */

export const PROTOCOL = "2025-03-26";
export const NAME = "around-the-globe";
export const CITE = "Cite the source, year and licence shown with each value. Data licence CC BY 4.0.";
export const MAX_CELLS = 60;
export const MAX_COUNTRIES = 10; // each country is one file fetch; Workers allow a limited number of subrequests

export class ToolError extends Error {}

const norm = s => String(s).toLowerCase().replace(/[-_]/g, " ").split(/\s+/).filter(Boolean).join(" ");

/** `load(rel)` returns the parsed JSON of a file under /v1/latest/, e.g. "indicators.json". */
export function makeStore(load) {
  const cache = new Map();
  return { get: async rel => { if (!cache.has(rel)) cache.set(rel, load(rel)); return cache.get(rel); } };
}

export async function resolveCountry(store, query) {
  const q = norm(query);
  const countries = await store.get("entities/country.json");
  for (const field of ["iso3", "entity_id", "slug", "name"]) {
    const hits = countries.filter(c => c[field] && norm(c[field]) === q);
    if (hits.length === 1) return hits[0];
    if (hits.length > 1) throw new ToolError(`${JSON.stringify(query)} matches several countries: ${hits.map(h => h.name).join(", ")}`);
  }
  const near = q ? countries.filter(c => norm(c.name).includes(q)).slice(0, 5).map(c => c.name) : [];
  throw new ToolError(`no country matches ${JSON.stringify(query)}` + (near.length ? `; did you mean: ${near.join(", ")}?` : ""));
}

export async function resolveIndicator(store, query) {
  const q = norm(query);
  const inds = await store.get("indicators.json");
  let hits = inds.filter(i => norm(i.indicator_id) === q);
  if (!hits.length) hits = inds.filter(i => norm(i.name) === q);
  if (hits.length === 1) return hits[0];
  const near = q ? inds.filter(i => norm(i.indicator_id).includes(q) || norm(i.name).includes(q)).slice(0, 5).map(i => i.indicator_id) : [];
  throw new ToolError(`no indicator matches ${JSON.stringify(query)}` + (near.length ? `; try: ${near.join(", ")}` : "; use search_indicators"));
}

function cell(v) {
  if (!v) return { value: null, note: "no value in this release; none is estimated" };
  const out = {};
  for (const k of ["value", "year", "status", "source", "source_licence", "source_url", "retrieved_at"]) if (k in v) out[k] = v[k];
  return out;
}

const pick = (obj, keys) => Object.fromEntries(keys.map(k => [k, obj[k] ?? null]));
const list = (v, what) => { if (!Array.isArray(v)) throw new ToolError(`${what} must be a list`); return v; };

export async function searchIndicators(store, { query, limit = 10 } = {}) {
  if (typeof query !== "string") throw new ToolError("query must be text");
  const words = norm(query).split(" ").filter(Boolean);
  const scored = [];
  for (const i of await store.get("indicators.json")) {
    const hay = norm(["indicator_id", "name", "definition", "dimension"].map(k => i[k] ?? "").join(" "));
    if (words.length && words.every(w => hay.includes(w))) scored.push(i);
  }
  scored.sort((a, b) => String(a.name).localeCompare(String(b.name)));
  const n = Math.max(1, Math.min(Number(limit) || 10, 50));
  const keys = ["indicator_id", "name", "unit", "direction", "dimension", "source", "source_licence"];
  return { matches: scored.slice(0, n).map(i => pick(i, keys)), cite: CITE };
}

export async function getValues(store, { countries, indicators, history = false } = {}) {
  countries = list(countries ?? [], "countries"); indicators = list(indicators ?? [], "indicators");
  if (!countries.length || !indicators.length) throw new ToolError("give at least one country and one indicator");
  if (countries.length > MAX_COUNTRIES) throw new ToolError(`ask for at most ${MAX_COUNTRIES} countries`);
  if (countries.length * indicators.length > MAX_CELLS) throw new ToolError(`too many cells; ask for at most ${MAX_CELLS} country-indicator pairs`);
  const inds = [];
  for (const i of indicators) inds.push(await resolveIndicator(store, i));
  const results = [];
  for (const c of countries) {
    const ref = await resolveCountry(store, c);
    const entity = await store.get(`entities/${ref.type}/${ref.entity_id}.json`);
    const row = { country: ref.name, entity_id: ref.entity_id, values: {} };
    for (const ind of inds) {
      const v = cell((entity.latest || {})[ind.indicator_id]);
      v.indicator = ind.name; v.unit = ind.unit ?? null;
      if (history) v.series = (entity.series || {})[ind.indicator_id] || [];
      row.values[ind.indicator_id] = v;
    }
    results.push(row);
  }
  return { release: (await store.get("manifest.json")).release ?? null, results, cite: CITE };
}

export async function rank(store, { country, ranking } = {}) {
  const ref = await resolveCountry(store, country ?? "");
  const entity = await store.get(`entities/${ref.type}/${ref.entity_id}.json`);
  const names = Object.fromEntries((await store.get("rankings.json")).map(r => [r.ranking_id, r.name]));
  let rows = entity.rankings || [];
  if (ranking) {
    const q = norm(ranking);
    rows = rows.filter(r => norm(r.ranking_id) === q || norm(names[r.ranking_id] || "") === q);
    if (!rows.length) throw new ToolError(`${ref.name} has no ranking ${JSON.stringify(ranking)}; known: ${Object.keys(names).sort().join(", ")}`);
  }
  const keys = ["ranking_id", "version", "rank", "is_tied", "of", "rank_low", "rank_high", "movement", "excluded_reason"];
  return { country: ref.name, rankings: rows.map(r => ({ name: names[r.ranking_id] ?? null, ...pick(r, keys) })),
    note: "rank_low and rank_high give the range when weights are varied; excluded_reason says why a country is unranked.", cite: CITE };
}

export async function compare(store, { countries, indicators } = {}) {
  if (!Array.isArray(countries) || countries.length < 2) throw new ToolError("compare needs at least two countries");
  const res = await getValues(store, { countries, indicators });
  const by_indicator = {};
  for (const ind of Object.keys(res.results[0].values)) {
    by_indicator[ind] = Object.fromEntries(res.results.map(r => [r.country, r.values[ind]]));
  }
  return { release: res.release, by_indicator, note: "Values can come from different years; compare the year shown with each value.", cite: CITE };
}

const STR = { type: "string" };
const LIST = { type: "array", items: STR };
export const TOOLS = {
  search_indicators: { fn: searchIndicators, description: "Find indicators by name or topic. Returns ids to use with the other tools.",
    inputSchema: { type: "object", properties: { query: STR, limit: { type: "integer" } }, required: ["query"] } },
  get_values: { fn: getValues, description: "Latest (or historical) values for countries and indicators, with source, year and licence.",
    inputSchema: { type: "object", properties: { countries: LIST, indicators: LIST, history: { type: "boolean" } }, required: ["countries", "indicators"] } },
  rank: { fn: rank, description: "Where a country stands in one ranking or in all of them, with the rank range and any exclusion reason.",
    inputSchema: { type: "object", properties: { country: STR, ranking: STR }, required: ["country"] } },
  compare: { fn: compare, description: "Two or more countries side by side on chosen indicators.",
    inputSchema: { type: "object", properties: { countries: LIST, indicators: LIST }, required: ["countries", "indicators"] } },
};

export async function callTool(store, name, args) {
  if (!Object.hasOwn(TOOLS, name)) return { error: { code: -32602, message: `unknown tool ${JSON.stringify(name)}` } };
  const fail = text => ({ result: { isError: true, content: [{ type: "text", text }] } });
  try {
    const result = await TOOLS[name].fn(store, args && typeof args === "object" ? args : {});
    return { result: { content: [{ type: "text", text: JSON.stringify(result) }], structuredContent: result } };
  } catch (e) {
    if (e instanceof ToolError) return fail(e.message);
    return fail(`data not available: ${e && e.message ? e.message : e}`);
  }
}

/** One JSON-RPC message in, one response object out (null for notifications). */
export async function handleMessage(store, msg) {
  if (!msg || typeof msg !== "object" || Array.isArray(msg)) return { jsonrpc: "2.0", id: null, error: { code: -32600, message: "invalid request" } };
  const { id, method } = msg;
  if (id === undefined || id === null) return null;
  const reply = r => ({ jsonrpc: "2.0", id, ...r });
  if (method === "initialize") {
    return reply({ result: { protocolVersion: PROTOCOL, capabilities: { tools: {} }, serverInfo: { name: NAME, version: "0.1.0" }, instructions: CITE } });
  }
  if (method === "ping") return reply({ result: {} });
  if (method === "tools/list") {
    return reply({ result: { tools: Object.entries(TOOLS).map(([name, t]) => ({ name, description: t.description, inputSchema: t.inputSchema })) } });
  }
  if (method === "tools/call") {
    const p = msg.params || {};
    return reply(await callTool(store, p.name || "", p.arguments || {}));
  }
  return reply({ error: { code: -32601, message: `method not found: ${method}` } });
}
