const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const root = path.join(__dirname, "..");
const gdJs = fs.readFileSync(path.join(root, "community-gameday.js"), "utf8");
const appJs = fs.readFileSync(path.join(root, "app.js"), "utf8");
const indexHtml = fs.readFileSync(path.join(root, "index.html"), "utf8");
const manifestJson = fs.readFileSync(path.join(root, "manifest.json"), "utf8");
const css = fs.readFileSync(path.join(root, "styles.css"), "utf8");
const sql = fs.readFileSync(path.join(root, "supabase/migrations/20261229_3_gameday.sql"), "utf8");

function load(host, extra) {
  const store = {};
  const ctx = Object.assign({
    console,
    Date, Math, JSON, Intl, Number, String, Array, Object, Promise, setTimeout, clearTimeout, setInterval, clearInterval,
    location: { hostname: host, hash: "#slate" },
    localStorage: {
      get length() { return Object.keys(store).length; },
      key(i) { return Object.keys(store)[i]; },
      getItem(k) { return Object.prototype.hasOwnProperty.call(store, k) ? store[k] : null; },
      setItem(k, v) { store[k] = String(v); }
    },
    document: { readyState: "loading", hidden: false, addEventListener() {}, getElementById() { return null; }, querySelector() { return null; }, querySelectorAll() { return []; } },
    addEventListener() {},
    fetch: async () => ({ ok: false })
  }, extra || {});
  ctx.window = ctx;
  vm.runInNewContext(gdJs, ctx);
  return { ctx, store, api: ctx.RussdexGameday };
}

const chi = { sport: "nba", event_id: "1", away: { abbr: "CHI" }, home: { abbr: "ATL" }, start_utc: "2026-12-29T00:00:00Z",
  markets: [
    { market: "spread", side_labels: { a: "CHI", b: "ATL" }, model: { prob_a: 0.42, prob_b: 0.58 }, consensus: { line: -5.5 } },
    { market: "total", side_labels: { a: "over", b: "under" }, model: { prob_a: 0.45, prob_b: 0.55 }, consensus: { line: 232.5 } },
    { market: "moneyline", side_labels: { a: "CHI", b: "ATL" }, model: { prob_a: 0.4, prob_b: 0.6 }, consensus: { fair_prob_a: 0.35, fair_prob_b: 0.65 } }
  ] };

test("live pick status is judged against the locked line as if the game ended now", () => {
  const { api } = load("example.com");
  const f = api._pickState;
  assert.equal(f({ market: "spread", side: "CHI", line: 3.5 }, chi, { a: 61, h: 55 }), "winning");
  assert.equal(f({ market: "spread", side: "ATL", line: -3.5 }, chi, { a: 61, h: 55 }), "losing");
  assert.equal(f({ market: "spread", side: "ATL", line: 6 }, chi, { a: 61, h: 55 }), "pushing");
  assert.equal(f({ market: "total", side: "over", line: 231.5 }, chi, { a: 61, h: 55 }), "losing");
  assert.equal(f({ market: "total", side: "under", line: 231.5 }, chi, { a: 61, h: 55 }), "winning");
  assert.equal(f({ market: "total", side: "under", line: 116 }, chi, { a: 61, h: 55 }), "pushing");
  assert.equal(f({ market: "moneyline", side: "CHI", line: null }, chi, { a: 61, h: 55 }), "winning");
  assert.equal(f({ market: "moneyline", side: "ATL", line: null }, chi, { a: 34, h: 34 }), "pushing");
  const lee = { sport: "soccer", away: { abbr: "LEE" }, home: { abbr: "HUL" } };
  assert.equal(f({ market: "moneyline", side: "LEE", line: null }, lee, { a: 1, h: 1 }), "losing");
  assert.equal(f({ market: "moneyline", side: "DRAW", line: null }, lee, { a: 1, h: 1 }), "winning");
  assert.equal(f({ market: "prop", side: "over", line: 3.5 }, chi, { a: 61, h: 55 }), null);
});

test("the sweat strip lists only live picks, from community picks and My Picks, and hides otherwise", () => {
  const { api } = load("localhost");
  const S = api._state;
  api.setDemoData({
    signedIn: true,
    communityPicks: [
      { game_id: "nba:1", sport: "nba", market: "spread", side: "CHI", line: 3.5, status: "pending", away_abbr: "CHI", home_abbr: "ATL" },
      { game_id: "nba:2", sport: "nba", market: "moneyline", side: "BOS", line: null, status: "pending" },
      { game_id: "nba:3", sport: "nba", market: "moneyline", side: "BOS", line: null, status: "won" }
    ],
    myPicks: [{ id: "m1", gameId: "nba:1", sport: "nba", market: "total", side: "over", line: 231.5 }],
    scores: {
      "nba:1": { a: 61, h: 55, state: "in", text: "3rd 4:12" },
      "nba:2": { a: 0, h: 0, state: "pre", text: "7:00 PM" },
      "nba:3": { a: 100, h: 90, state: "in", text: "4th 1:00" }
    }
  });
  api._state.demo && (global.__x = S);
  const rows = api._liveRows();
  assert.equal(rows.length, 2);
  assert.equal(rows.map((r) => r.pick.source + ":" + r.state).join(","), "Community:winning,My Picks:losing");
});

test("community picks only count when signed in; My Picks count either way", () => {
  const { api, store } = load("example.com", {
    RussdexGamedayHost: {
      games: () => [chi],
      myPicks: () => [{ id: "m1", gameId: "nba:1", sport: "nba", market: "total", side: "over", line: 231.5 }]
    }
  });
  chi.now = { a: 61, h: 55, state: "in", text: "3rd 4:12" };
  api._state.scores["nba:1"] = { a: 61, h: 55, state: "in", text: "3rd 4:12" };
  api._state.communityPicks = [{ game_id: "nba:1", sport: "nba", market: "spread", side: "CHI", line: 3.5, status: "pending" }];
  assert.equal(api._liveRows().map((r) => r.pick.source).join(","), "My Picks");
  store["sb-fvzbvcfklwkafnlwfqdz-auth-token"] = JSON.stringify({ access_token: "x", user: { id: "u1" } });
  assert.equal(api._liveRows().map((r) => r.pick.source).join(","), "Community,My Picks");
  delete chi.now;
});

test("community lean row shows split, Russdex side and books line, and flags disagreement", () => {
  const { api } = load("localhost");
  api.setDemoData({ splits: { "nba:1": {
    spread: { total: 14, sides: { ATL: 9, CHI: 5 } },
    total: { total: 8, sides: { over: 6, under: 2 } },
    moneyline: { total: 2, sides: { ATL: 2 } }
  } } });
  const spread = api._leanHtml(chi);
  assert.match(spread, /ATL<\/small><b>64%/);
  assert.match(spread, /CHI<\/small><b>36%/);
  assert.match(spread, /Russdex<\/small><b>ATL/);
  assert.match(spread, /Books<\/small><b>ATL \u22125\.5/);
  assert.doesNotMatch(spread, /Differs/);
  api._state.market["nba:1"] = "total";
  const total = api._leanHtml(chi);
  assert.match(total, /Over<\/small><b>75%/);
  assert.match(total, /Russdex<\/small><b>Under/);
  assert.match(total, /O\/U 232\.5/);
  assert.match(total, /Differs/);
  api._state.market["nba:1"] = "moneyline";
  assert.match(api._leanHtml(chi), /Not enough picks yet/);
  api._state.market["nba:1"] = "spread";
  api.setDemoData({ splits: {} });
  assert.match(api._leanHtml(chi), /Not enough picks yet/);
});

test("example data hook exists only on a local development server", () => {
  for (const host of ["russthebus417.github.io", "example.com", "localhost.example.com", ""]) {
    assert.equal(load(host).api.setDemoData, undefined, host);
  }
  assert.equal(typeof load("127.0.0.1").api.setDemoData, "function");
});

test("live scores use the ESPN host that allows browser requests, and polling is gentle and conditional", () => {
  assert.match(gdJs, /https:\/\/site\.web\.api\.espn\.com\/apis\/site\/v2\/sports\//);
  assert.doesNotMatch(gdJs, /https:\/\/site\.api\.espn\.com/);
  assert.match(gdJs, /POLL_MS = 45000/);
  assert.match(gdJs, /!S\.demo && !global\.document\.hidden && candidates\(\)\.length > 0/);
  assert.doesNotMatch(gdJs, /Notification|notify\(|showToast/);
});

test("gameday script is loaded with the shared cache version and adds no navigation", () => {
  const versions = new Set([...(indexHtml + manifestJson).matchAll(/\?v=([a-z0-9-]+)/g)].map((m) => m[1]));
  assert.equal(versions.size, 1);
  assert.match(appJs, /"\.\/community-gameday\.js" \+ \(v \? v\[0\] : ""\)/);
  assert.doesNotMatch(indexHtml, /community-gameday/);
  assert.doesNotMatch(gdJs, /class="tab|data-view=/);
  assert.match(css, /\.gd-sweat/);
  assert.match(css, /\.gd-lean/);
});

test("no money wording or alert wording in the new page code", () => {
  const strings = gdJs.match(/"[^"\n]*"|'[^'\n]*'/g).join(" ");
  assert.doesNotMatch(gdJs.replace(/\/\*[\s\S]*?\*\//g, "").replace(/\/\/[^\n]*/g, ""), /\b(paper|bankroll|stake)\b/i);
  assert.ok(strings.length > 0);
});

test("split migration is additive, aggregate only, and excludes banned users", () => {
  assert.match(sql, /create or replace function public\.get_community_split\(p_game_ids text\[\]\)/);
  assert.match(sql, /security invoker/);
  assert.match(sql, /set search_path = ''/);
  assert.match(sql, /not pr\.is_banned/);
  assert.match(sql, /grant execute on function public\.get_community_split\(text\[\]\) to anon, authenticated/);
  assert.doesNotMatch(sql, /\b(drop|delete|update|alter table|truncate)\b/i);
  assert.doesNotMatch(sql, /user_id\s*(as|,|\))/i);
  assert.doesNotMatch(sql, /username/i);
});
