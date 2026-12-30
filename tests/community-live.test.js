"use strict";
const test = require("node:test"), assert = require("node:assert/strict"), fs = require("node:fs"), path = require("node:path"), vm = require("node:vm");
const read = (...p) => fs.readFileSync(path.join(__dirname, "..", ...p), "utf8"), js = read("community.js"), sql = read("supabase", "migrations", "20261229_5_live_picks.sql");

test("A live pick shows the score, posts at the live line, and asks again when the game moves", async () => {
  const el = { innerHTML: "" }, box = { innerHTML: "", hidden: true }, uid = "00000000-0000-0000-0000-000000000001", calls = [], on = {}, ago = new Date(Date.now() - 36e5).toISOString(), soon = new Date(Date.now() + 36e5).toISOString();
  const line = { game_id: "nba:1", live: true, state: "in", detail: "2:50 - 1st", away_score: 38, home_score: 20, quotes: [{ market: "spread", side: "ORL", line: -9.5, price: -110, book: "DraftKings" }, { market: "spread", side: "CHA", line: 9.5, price: -110, book: "DraftKings" }] };
  const games = [{ game_id: "nba:1", sport: "nba", status: "live", away_abbr: "ORL", home_abbr: "CHA", away_name: "Orlando Magic", home_name: "Charlotte Hornets", start_utc: ago }, { game_id: "nba:2", sport: "nba", status: "scheduled", away_abbr: "SA", home_abbr: "MEM", away_name: "Spurs", home_name: "Grizzlies", start_utc: soon, quotes: [{ market: "spread", updated_at: new Date().toISOString() }] }];
  const table = (t) => { let playing = false; const o = { select: () => o, eq: () => o, neq: () => o, gt: () => o, gte: () => o, lte: () => o, in: () => { playing = true; return o; }, order: () => o, limit: () => o, maybeSingle: async () => ({ data: { user_id: uid, username: "Tester" } }), then: (a, b) => Promise.resolve({ data: t === "games" ? games.filter((g) => (Date.parse(g.start_utc) < Date.now()) === playing) : [] }).then(a, b) }; return o; };
  const feed = [{ id: "a", user_id: uid, username: "Tester", game_id: "nba:1", sport: "nba", away_abbr: "ORL", home_abbr: "CHA", start_utc: ago, game_status: "live", market: "spread", side: "ORL", line: -9.5, price: -110, book: "DraftKings", status: "pending", created_at: ago, units: 1, line_locked_at: ago, live: true, live_away_score: 38, live_home_score: 20, live_detail: "2:50 - 1st" }];
  let answer = { data: { id: "x" } }, queue = []; const ticks = [], wait = (ms) => new Promise((r) => setTimeout(r, ms));
  const client = { auth: { onAuthStateChange() {}, async getSession() { return { data: { session: { user: { id: uid } } } }; } }, from: table, async rpc(n, a) { calls.push([n, a]); return n === "get_community_feed" ? { data: feed } : n === "get_live_line" ? { data: JSON.parse(JSON.stringify(line)) } : n === "post_live_pick" ? queue.shift() || answer : { data: {} }; } };
  const ctx = { console, URLSearchParams, setInterval() {}, setTimeout: (f, ms) => (ms >= 5000 ? ticks.push(f) : setTimeout(f, ms)), clearTimeout, document: { hidden: false, addEventListener(k, f) { on[k] = f; }, getElementById: (id) => (id === "communityRoot" ? el : id === "commPostOverlay" ? box : null), querySelector: () => null, createElement: () => ({ setAttribute() {}, addEventListener() {} }), body: { appendChild() {} }, head: { appendChild() {} } } };
  ctx.window = ctx; ctx.supabase = { createClient: () => client }; vm.runInNewContext(js, ctx);
  const tick = () => new Promise((r) => setTimeout(r, 5)), tap = async (act, x) => { const at = Object.assign({ "data-comm-act": act }, x); on.click({ target: { closest: () => ({ getAttribute: (k) => at[k] ?? null }) }, preventDefault() {} }); await tick(); };
  await ctx.RussdexCommunity.mount(null); await tick();
  assert.match(el.innerHTML, /Live pick<\/span><span class="muted small">at ORL 38, CHA 20 · 2:50 - 1st/); assert.doesNotMatch(el.innerHTML, /line moved<|ask-del-pick/);
  await tap("find-game"); assert.ok(box.innerHTML.indexOf("Orlando Magic") < box.innerHTML.indexOf("Spurs"), "games being played come first"); assert.equal((box.innerHTML.match(/comm-live-tag/g) || []).length, 1);
  await tap("choose-post-game", { "data-gid": "nba:1" });
  assert.match(box.innerHTML, /ORL 38, CHA 20 · 2:50 - 1st/); assert.match(box.innerHTML, /Post live pick/); assert.doesNotMatch(box.innerHTML, /Edit line or odds/);
  await tap("submit-post"); const sent = calls.filter((c) => c[0] === "post_live_pick").pop()[1];
  assert.deepEqual([sent.p_side, sent.p_displayed_line, sent.p_displayed_price, sent.p_away_score, sent.p_home_score], ["ORL", -9.5, -110, 38, 20]); assert.match(box.innerHTML, /Posted live: ORL -9.5/); assert.equal(calls.filter((c) => c[0] === "post_pick").length, 0);
  // A basket goes in and the line moves a point: it posts at the newest line by itself, never the old one.
  const again = async () => { await tap("find-game"); await tap("choose-post-game", { "data-gid": "nba:1" }); }, posts = () => calls.filter((c) => c[0] === "post_live_pick"); let n;
  await again(); n = posts().length; queue = [{ error: { message: "SCORE_CHANGED: x" } }]; line.away_score = 40; line.quotes[0].line = -10.5; await tap("submit-post"); await wait(90);
  assert.equal(posts().length, n + 2); assert.deepEqual([posts().pop()[1].p_displayed_line, posts().pop()[1].p_away_score], [-10.5, 40]); assert.match(box.innerHTML, /Posted live: ORL -10\.5/); assert.match(box.innerHTML, /newest one/);
  await again(); n = posts().length; queue = [{ error: { message: "PRICE_CHANGED|-11.5|-115|DraftKings" } }]; await tap("submit-post"); await wait(20); assert.equal(posts().length, n + 2); assert.equal(posts().pop()[1].p_displayed_line, -11.5);
  // A big move asks first.
  await again(); n = posts().length; queue = [{ error: { message: "PRICE_CHANGED|-16.5|-110|DraftKings" } }]; await tap("submit-post"); await wait(20); assert.equal(posts().length, n + 1); assert.match(box.innerHTML, /moved a lot, to ORL -16\.5/); assert.match(box.innerHTML, /Post live pick/);
  // The open window follows the game by itself.
  await again(); line.away_score = 44; ticks.splice(0).forEach((f) => f()); await wait(20); assert.match(box.innerHTML, /ORL 44, CHA 20/);
  assert.doesNotMatch(box.innerHTML, /Edit line or odds/); line.flexible = true; await again(); assert.match(box.innerHTML, /Edit line or odds/);
  const type = (id, value) => on.input({ target: { id, value } }); await tap("own-line"); type("commOwnLine", "8.5"); type("commOwnPrice", "120"); await tap("submit-post"); const mine = posts().pop()[1];
  assert.deepEqual([mine.p_custom, mine.p_displayed_line, mine.p_displayed_price, mine.p_book], [true, -8.5, -120, "DraftKings"]); assert.match(box.innerHTML, /Posted live: ORL -8\.5/);
  line.quotes = []; await again(); assert.match(box.innerHTML, /paused live lines/);
  await tap("find-game"); await tap("choose-post-game", { "data-gid": "nba:2" }); assert.doesNotMatch(box.innerHTML, /Post live pick/);
});

test("Live picks are priced by the database, for signed-in people only", () => {
  assert.match(sql, /unique \(user_id, game_id, market, live\)/); assert.match(sql, /revoke all on private\.live_quotes from public, anon, authenticated/); assert.match(sql, /private\.live_quotes enable row level security/);
  assert.match(sql, /revoke all on function public\.get_live_line\(text\), public\.post_live_pick[^;]+from public, anon;/); assert.match(sql, /v_count >= 20/); assert.match(sql, /interval '3 seconds'/); assert.match(sql, /SCORE_CHANGED/); assert.match(sql, /and not p\.live/);
  const faster = read("supabase", "migrations", "20261229_6_live_picks_faster.sql");      // own live lines, and small moves post at the newest line
  assert.match(faster, /v_custom, true, v_live\.away_score/); assert.match(faster, /p_displayed_price <= -1000/); assert.match(faster, /from public, anon;/); assert.doesNotMatch(faster, /to anon|service_role/);
  assert.doesNotMatch(sql, /service_role|sb_secret_/);
});
