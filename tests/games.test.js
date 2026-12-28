const test = require("node:test"), assert = require("node:assert/strict"), fs = require("node:fs"), path = require("node:path"), vm = require("node:vm");
const root = path.join(__dirname, ".."), read = (f) => fs.readFileSync(path.join(root, f), "utf8"), js = read("games.js"), sql = read("supabase/migrations/20261228_8_games.sql"), chat = read("supabase/migrations/20261228_9_chat.sql");

function setup(answers, me = true) {
  const on = {}, calls = [], notes = [], els = {}, root = { html: "" };
  const el = (id) => (els[id] = els[id] || { innerHTML: "", hidden: true, classList: { add() {} }, querySelector: () => null, scrollHeight: 0, scrollTop: 0, clientHeight: 0 });
  const ctx = { console, Intl, sessionStorage: { v: {}, setItem(k, v) { this.v[k] = v; }, removeItem(k) { delete this.v[k]; }, getItem(k) { return this.v[k] || null; } }, setInterval() {}, scrollTo() {}, navigator: {}, location: { href: "https://x.test/app/?a=1#games" },
    document: { hidden: false, activeElement: null, addEventListener(k, f) { on[k] = f; }, getElementById: (id) => (id === "gmMsgs" ? el(id) : els[id] || null) } };
  ctx.window = ctx;
  const esc = (s) => String(s == null ? "" : s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  const state = { tab: "games", session: me ? { user: { id: "me" } } : null, profile: me ? { username: "Me" } : null, client: { rpc: async (n, a) => { calls.push([n, a]); const r = answers[n]; return r && r.error ? r : { data: typeof r === "function" ? r(a) : r === undefined ? true : JSON.parse(JSON.stringify(r)) }; } } };
  ctx.RussdexCommunity = { _kit: { state, esc, notify: (m) => notes.push(m), humanizeError: (m) => String(m).replace(/^[A-Z_]+: /, ""), host: () => ({}), avatar: () => "", badgeIcon: () => "", overlay: el, canModerate: () => false, init: async () => {}, fmtRelTime: () => "now", fmtLine: (m, s) => s, fmtPrice: String, fmtUnits: (u) => u + "u", render() { root.html = ctx.RussdexGames.html(); } } };
  vm.runInNewContext(js, ctx);
  const tick = () => new Promise((r) => setTimeout(r, 5));
  return { G: ctx.RussdexGames, ctx, calls, notes, els, html: () => ctx.RussdexGames.html(), tick, tap: async (act, x) => { const at = Object.assign({ "data-game-act": act }, x); on.click({ target: { closest: () => ({ getAttribute: (k) => at[k] ?? null }) } }); await tick(); }, on };
}
const game = (o) => Object.assign({ id: "nhl:1", sport: "nhl", away: "DET", home: "BUF", start: new Date(Date.now() + 36e5).toISOString(), live: false, pa: 0.45, ph: 0.55, pts_a: 22, pts_h: 18, rx: "DET", status: "open", winner: null, open: true, streak: true, mine: null, crowd: null }, o);
const hub = (o) => Object.assign({ day: "2026-12-28", week: "2026-12-22", games: [game()], streak: { today: null, me: null, rx: { cur: 2, best: 4 }, rx_today: null, top: [] }, board: [{ rx: true, points: 0, w: 0, l: 0 }], players: 0, groups: [], rivals: [] }, o);

test("Pick'em shows both sides' points and Russdex, sends the pick, and puts it back when refused", async () => {
  const s = setup({ get_games: hub(), pick_game: { error: { message: "GAME_STARTED: Picks lock when a game starts." } } });
  await s.G.load(true);
  assert.match(s.html(), /22 pts/); assert.match(s.html(), /18 pts/); assert.match(s.html(), /Russdex: DET/); assert.match(s.html(), /1 game left to pick/);
  await s.tap("pick", { "data-id": "nhl:1", "data-side": "BUF" });
  assert.deepEqual({ ...s.calls.find((c) => c[0] === "pick_game")[1] }, { p_game_id: "nhl:1", p_side: "BUF" });
  assert.match(s.notes.join(), /Picks lock/); assert.doesNotMatch(s.html(), /class="on/);
});

test("Signed out people can look but are asked to sign in, and an invite survives the trip to Google", async () => {
  const s = setup({ get_games: hub(), peek_group: { id: null, name: "<b>Crew</b>", sport: "nfl", members: 3 } }, false);
  await s.G.load(true); await s.tap("pick", { "data-id": "nhl:1", "data-side": "BUF" });
  assert.equal(s.calls.some((c) => c[0] === "pick_game"), false); assert.match(s.notes.join(), /Sign in to play/);
  s.G.invite("k7mpq2xz"); await s.tick(); assert.equal(s.ctx.sessionStorage.getItem("russdex-join"), "K7MPQ2XZ"); assert.match(s.html(), /&lt;b&gt;Crew/);
  s.G.invite("bad!"); await s.tap("decline"); assert.equal(s.ctx.sessionStorage.getItem("russdex-join"), null);
});

test("Finished games, survivor pools and the comparison say what happened", async () => {
  const pool = [{ rx: false, user_id: "me", username: "Me", out: null, late: false, picks: [] }, { rx: true, user_id: null, out: "2026-12-15", late: false, picks: [{ week: "2026-12-15", side: "BUF", result: "lost", locked: true }] }];
  const s = setup({ get_games: hub({ games: [game({ status: "final", winner: "DET", mine: "DET", open: false }), game({ id: "nhl:2", status: "final", winner: "BUF", mine: "DET", open: false })] }), join_group: "g1",
    get_group: { id: "g1", name: "Crew", code: "K7MPQ2XZ", sport: "nhl", owner: "me", week: "2026-12-22", survivor: true, pool_start: "2026-12-15", board: [], last: [], all: [], pool, choices: [] },
    get_rivalry: { rx: true, same: { n: 2, me: 22, them: 40, differ: 1, differ_me: 0, differ_them: 1 }, weeks: [{ week: "2026-12-22", me: 22, them: 40 }], posted: null } });
  await s.G.load(true); assert.match(s.html(), /Right, \+22/); assert.match(s.html(), /Missed/);
  s.on.input({ target: { id: "gmCode", value: "k7mpq2xz" } }); await s.tap("join"); await s.tick();
  assert.match(s.html(), /K7MPQ2XZ/); assert.match(s.html(), /last one standing/);
  s.G.openRival("russdex"); await s.tick(); assert.match(s.els.gmOverlay.innerHTML, /You were right 0, Russdex 1/);
});

test("Chat text is always shown as text", async () => {
  const s = setup({ get_messages: { open: true, away: "DET", home: "BUF", line: { pa: 0.4, ph: 0.6, ma: 0.55, mh: 0.45 }, crowd: null, messages: [{ id: "1", user_id: "x", username: "Bob", body: "<img src=x onerror=alert(1)>", at: "2026-12-28T00:00:00Z" }] } });
  s.G.openChat("nhl:1"); await s.tick(); await s.tick();
  assert.match(s.els.gmChatOverlay.innerHTML, /Books: BUF 60%/); assert.match(s.els.gmChatOverlay.innerHTML, /Russdex: DET 55%/);
  assert.match(s.els.gmMsgs.innerHTML, /&lt;img/); assert.doesNotMatch(s.els.gmMsgs.innerHTML, /<img src=x/);
});

test("Game tables are closed to direct reading and writing, and the sync survives a games problem", () => {
  for (const t of ["contest_games", "contest_picks", "streak_picks", "rx_streak", "groups", "group_members", "survivor_picks"]) assert.match(sql, new RegExp("'" + t + "'"));
  assert.match(sql, /revoke all on private\.%I from public, anon, authenticated/); assert.match(chat, /revoke all on private\.game_messages from public, anon, authenticated/);
  assert.doesNotMatch(sql + chat, /grant (select|insert|update|delete|all)/i);
  assert.match(sql, /perform private\.update_contests\(\);\s*exception when others/);
  assert.doesNotMatch(js, /service_role|sb_secret_/);
});
