// node --test worker/   The hosted MCP endpoint reads the release files and never invents values.
import test from "node:test";
import assert from "node:assert/strict";
import worker from "./index.js";

const PROV = { source: "worldbank", source_licence: "CC BY 4.0", source_url: "https://x", retrieved_at: "2026-01-01T00:00:00Z" };
const entity = (id, name, gdp, rank) => ({
  entity_id: id, type: "country", name,
  latest: gdp == null ? {} : { gdp: { value: gdp, year: 2022, status: "measured", ...PROV } },
  series: gdp == null ? {} : { gdp: [[2021, 1.0], [2022, gdp]] },
  rankings: [{ ranking_id: "prosperity", version: "1.0.0", rank, is_tied: false, of: 2, excluded_reason: rank ? null : "too little data" }],
});
const FILES = {
  "entities/country.json": [{ entity_id: "IND", type: "country", slug: "india", name: "India", iso3: "IND" },
                            { entity_id: "NPL", type: "country", slug: "nepal", name: "Nepal", iso3: "NPL" }],
  "entities/country/IND.json": entity("IND", "India", 2500, 1),
  "entities/country/NPL.json": entity("NPL", "Nepal", null, null),
  "indicators.json": [{ indicator_id: "gdp", name: "GDP per person", unit: "USD", definition: "income per head", dimension: "economy",
                        direction: "higher_better", source: "worldbank", source_licence: "CC BY 4.0" }],
  "rankings.json": [{ ranking_id: "prosperity", name: "Prosperity" }],
  "manifest.json": { release: "2026-12-01" },
};
const assets = { fetch: async req => {
  const rel = new URL(req.url).pathname.replace("/v1/latest/", "");
  return rel in FILES ? new Response(JSON.stringify(FILES[rel])) : new Response("no", { status: 404 });
} };
const ctx = { waitUntil: p => p };
const post = (body, env = { ASSETS: assets }) =>
  worker.fetch(new Request("https://x.test/mcp", { method: "POST", headers: { "content-type": "application/json", "cf-connecting-ip": "1.2.3.4" }, body: JSON.stringify(body) }), env, ctx);
const call = async (name, args) => (await (await post({ jsonrpc: "2.0", id: 1, method: "tools/call", params: { name, arguments: args } })).json()).result;
const payload = r => JSON.parse(r.content[0].text);

test("values carry source, year and licence; a missing value is not estimated", async () => {
  const r = payload(await call("get_values", { countries: ["india", "NPL"], indicators: ["gdp"] }));
  const [ind, npl] = r.results;
  assert.equal(ind.values.gdp.value, 2500); assert.equal(ind.values.gdp.year, 2022); assert.equal(ind.values.gdp.source_licence, "CC BY 4.0");
  assert.equal(npl.values.gdp.value, null); assert.match(npl.values.gdp.note, /estimated/);
  assert.match(r.cite, /CC BY 4.0/);
});

test("history, rank, compare and search", async () => {
  assert.deepEqual(payload(await call("get_values", { countries: ["IND"], indicators: ["gdp"], history: true })).results[0].values.gdp.series, [[2021, 1], [2022, 2500]]);
  const nepal = payload(await call("rank", { country: "Nepal" }));
  assert.equal(nepal.rankings[0].rank, null); assert.equal(nepal.rankings[0].excluded_reason, "too little data");
  assert.equal(payload(await call("rank", { country: "India", ranking: "Prosperity" })).rankings[0].rank, 1);
  assert.deepEqual(Object.keys(payload(await call("compare", { countries: ["IND", "NPL"], indicators: ["gdp"] })).by_indicator.gdp), ["India", "Nepal"]);
  assert.equal(payload(await call("search_indicators", { query: "gdp person" })).matches[0].indicator_id, "gdp");
});

test("caller mistakes are tool errors with hints, not crashes", async () => {
  const bad = await call("rank", { country: "Indi" });
  assert.equal(bad.isError, true); assert.match(bad.content[0].text, /India/);
  assert.equal((await call("compare", { countries: ["IND"], indicators: ["gdp"] })).isError, true);
  assert.equal((await call("get_values", { countries: [], indicators: ["gdp"] })).isError, true);
  assert.equal((await call("get_values", { countries: "india", indicators: ["gdp"] })).isError, true);
  assert.equal((await call("search_indicators", {})).isError, true);
  const many = Array.from({ length: 11 }, () => "IND");
  assert.equal((await call("get_values", { countries: many, indicators: ["gdp"] })).isError, true);
});

test("a missing data file is reported, not thrown", async () => {
  const env = { ASSETS: { fetch: async () => new Response("no", { status: 404 }) } };
  const r = await (await post({ jsonrpc: "2.0", id: 1, method: "tools/call", params: { name: "rank", arguments: { country: "IND" } } }, env)).json();
  assert.equal(r.result.isError, true); assert.match(r.result.content[0].text, /data not available/);
});

test("protocol: initialize, list, ping, unknown method, notification, batch, bad JSON", async () => {
  assert.equal((await (await post({ jsonrpc: "2.0", id: 1, method: "initialize", params: {} })).json()).result.serverInfo.name, "around-the-globe");
  const tools = (await (await post({ jsonrpc: "2.0", id: 2, method: "tools/list" })).json()).result.tools;
  assert.deepEqual(tools.map(t => t.name).sort(), ["compare", "get_values", "rank", "search_indicators"]);
  assert.equal((await (await post({ jsonrpc: "2.0", id: 3, method: "nope" })).json()).error.code, -32601);
  assert.equal((await post({ jsonrpc: "2.0", method: "notifications/initialized" })).status, 202);
  const batch = await (await post([{ jsonrpc: "2.0", id: 1, method: "ping" }, { jsonrpc: "2.0", id: 2, method: "ping" }])).json();
  assert.deepEqual(batch.map(b => b.id), [1, 2]);
  const bad = await worker.fetch(new Request("https://x.test/mcp", { method: "POST", body: "not json" }), { ASSETS: assets }, ctx);
  assert.equal(bad.status, 400); assert.equal((await bad.json()).error.code, -32700);
});

test("only POST is served, CORS preflight works, big bodies are refused", async () => {
  const get = await worker.fetch(new Request("https://x.test/mcp"), { ASSETS: assets }, ctx);
  assert.equal(get.status, 405); assert.equal(get.headers.get("allow"), "POST, OPTIONS");
  const opt = await worker.fetch(new Request("https://x.test/mcp", { method: "OPTIONS" }), { ASSETS: assets }, ctx);
  assert.equal(opt.status, 204); assert.equal(opt.headers.get("access-control-allow-origin"), "*");
  const big = await worker.fetch(new Request("https://x.test/mcp", { method: "POST", body: " ".repeat(70_000) }), { ASSETS: assets }, ctx);
  assert.equal(big.status, 413);
});

test("/mcp shares the API rate limit, and an unknown key is refused", async () => {
  const limiter = max => { const n = {}; return { limit: async ({ key }) => ({ success: (n[key] = (n[key] || 0) + 1) <= max }) }; };
  const env = { ASSETS: assets, RATE_ANON: limiter(1) };
  assert.equal((await post({ jsonrpc: "2.0", id: 1, method: "ping" }, env)).status, 200);
  const r = await post({ jsonrpc: "2.0", id: 1, method: "ping" }, env);
  assert.equal(r.status, 429); assert.equal(r.headers.get("retry-after"), "60");
  const keyed = await worker.fetch(new Request("https://x.test/mcp", { method: "POST", headers: { "x-api-key": "atg_nope" }, body: "{}" }),
    { ASSETS: assets, DB: { prepare: () => ({ bind: () => ({ first: async () => null }) }) } }, ctx);
  assert.equal(keyed.status, 401);
});
