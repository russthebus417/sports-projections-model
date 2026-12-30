const test = require("node:test"), assert = require("node:assert/strict"), fs = require("node:fs"), path = require("node:path"), vm = require("node:vm");
const GID = "00000000-0000-0000-0000-000000000050";
const root = path.join(__dirname, ".."), read = (f) => fs.readFileSync(path.join(root, f), "utf8"), js = read("games.js"), sql = read("supabase/migrations/20261228_8_games.sql"), chat = read("supabase/migrations/20261228_9_chat.sql"), streakSql = read("supabase/migrations/20261228_9b_streak.sql");

function setup(answers, me = true) {
  const on = {}, calls = [], notes = [], els = {}, root = { html: "" };
  const el = (id) => (els[id] = els[id] || { innerHTML: "", hidden: true, classList: { add() {} }, querySelector: () => null, scrollHeight: 0, scrollTop: 0, clientHeight: 0 });
  const ctx = { console, Intl, sessionStorage: { v: {}, setItem(k, v) { this.v[k] = v; }, removeItem(k) { delete this.v[k]; }, getItem(k) { return this.v[k] || null; } }, setInterval() {}, scrollTo() {}, navigator: {}, location: { href: "https://x.test/app/?a=1#games" },
    document: { hidden: false, activeElement: null, addEventListener(k, f) { on[k] = f; }, getElementById: (id) => (id === "gmMsgs" ? el(id) : els[id] || null) } };
  ctx.window = ctx;
  const esc = (s) => String(s == null ? "" : s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  const state = { tab: "games", session: me ? { user: { id: "me" } } : null, profile: me ? { username: "Me" } : null, client: { rpc: async (n, a) => { calls.push([n, a]); const r = answers[n]; return r && r.error ? r : { data: typeof r === "function" ? r(a) : r === undefined ? true : JSON.parse(JSON.stringify(r)) }; } } };
  ctx.RussdexCommunity = { _kit: { state, esc, notify: (m) => notes.push(m), humanizeError: (m) => String(m).replace(/^[A-Z_]+: /, ""), host: () => ({}), avatar: () => "", badgeIcon: () => "", overlay: el, canModerate: () => false, init: async () => {}, fmtRelTime: () => "now", fmtLine: (m, s) => s, fmtPrice: String, fmtUnits: (u) => u + "u", render() { root.html = ctx.RussdexGames.html(); } } };
  vm.runInNewContext(read("community.js").split("// End community ranking")[0] + "\n" + js, ctx);
  const tick = () => new Promise((r) => setTimeout(r, 5));
  return { G: ctx.RussdexGames, ctx, calls, notes, els, html: () => ctx.RussdexGames.html(), tick, tap: async (act, x) => { const at = Object.assign({ "data-game-act": act }, x); on.click({ target: { closest: () => ({ getAttribute: (k) => at[k] ?? null }) } }); await tick(); }, on };
}
const game = (o) => Object.assign({ id: "nhl:1", sport: "nhl", away: "DET", home: "BUF", start: new Date(Date.now() + 36e5).toISOString(), live: false, pa: 0.45, ph: 0.55, pts_a: 22, pts_h: 18, rx: "DET", status: "open", winner: null, open: true, streak: true, mine: null, crowd: null }, o);
const hub = (o) => Object.assign({ day: "2026-12-28", week: "2026-12-22", games: [game()], streak: { me: null, rx: { cur: 2, best: 4, month: 4 }, open: 3, live: false }, board: [{ rx: true, points: 0, w: 0, l: 0 }], players: 0, groups: [], rivals: [] }, o);

test("Pick'em shows both sides' points and Russdex, sends the pick, and puts it back when refused", async () => {
  const s = setup({ get_games: hub(), pick_game: { error: { message: "GAME_STARTED: Picks lock when a game starts." } } });
  await s.G.load(true); assert.match(s.html(), /1 of 1 left to pick/); s.G.setPage("games/pickem");
  assert.match(s.html(), /<em>22<\/em> pts/); assert.match(s.html(), /<em>18<\/em> pts/); assert.equal((s.html().match(/gp-rx/g) || []).length, 1);
  await s.tap("pick", { "data-id": "nhl:1", "data-side": "BUF" });
  assert.deepEqual({ ...s.calls.find((c) => c[0] === "pick_game")[1] }, { p_game_id: "nhl:1", p_side: "BUF" });
  assert.match(s.notes.join(), /Picks lock/); assert.doesNotMatch(s.html(), /gp-half[^"]* on/);
});

test("Signed out people can look but are asked to sign in, and an invite survives the trip to Google", async () => {
  const s = setup({ get_games: hub(), peek_group: { id: null, name: "<b>Crew</b>", sport: "nfl", members: 3 } }, false);
  await s.G.load(true); s.G.setPage("games/pickem"); assert.match(s.html(), /google-signin/); await s.tap("pick", { "data-id": "nhl:1", "data-side": "BUF" }); s.G.setPage("games");
  assert.equal(s.calls.some((c) => c[0] === "pick_game"), false); assert.match(s.notes.join(), /Sign in to play/);
  s.G.invite("k7mpq2xz"); await s.tick(); assert.equal(s.ctx.sessionStorage.getItem("russdex-join"), "K7MPQ2XZ"); assert.match(s.html(), /&lt;b&gt;Crew/);
  s.G.invite("bad!"); await s.tap("decline"); assert.equal(s.ctx.sessionStorage.getItem("russdex-join"), null);
});

test("Finished games, survivor pools and the comparison say what happened", async () => {
  const pool = [{ rx: false, user_id: "me", username: "Me", out: null, late: false, picks: [] }, { rx: true, user_id: null, out: "2026-12-15", late: false, picks: [{ week: "2026-12-15", side: "BUF", result: "lost", locked: true }] }];
  const s = setup({ get_games: hub({ games: [game({ status: "final", winner: "DET", mine: "DET", open: false }), game({ id: "nhl:2", status: "final", winner: "BUF", mine: "DET", open: false })] }), join_group: GID,
    get_group: { id: GID, name: "Crew", code: "K7MPQ2XZ", sport: "nhl", owner: "me", week: "2026-12-22", survivor: true, pool_start: "2026-12-15", board: [], last: [], all: [], pool, choices: [] },
    get_rivalry: { rx: true, same: { n: 2, me: 22, them: 40, differ: 1, differ_me: 0, differ_them: 1 }, weeks: [{ week: "2026-12-22", me: 22, them: 40 }], posted: null } });
  await s.G.load(true); s.G.setPage("games/pickem"); assert.match(s.html(), /Right, \+22/); assert.match(s.html(), /Missed/);
  s.on.input({ target: { id: "gmCode", value: "k7mpq2xz" } }); await s.tap("join"); await s.tick(); await s.tick();
  assert.match(s.html(), /K7MPQ2XZ/); assert.match(s.html(), /last one standing/);
  s.G.openRival("russdex"); await s.tick(); assert.match(s.els.gmOverlay.innerHTML, /You were right 0, Russdex 1/);
});

test("Streak: one live pick at a time, wording for each kind of question, and a locked pick can't be swapped", async () => {
  const soon = new Date(Date.now() + 36e5).toISOString(), p = (o) => Object.assign({ id: 1, game: "nhl:1", sport: "nhl", away: "DET", home: "BUF", start: soon, live: false, market: "moneyline", line: null, pa: 0.48, pb: 0.52, rx: "b", status: "open", winner: null, open: true, mine: null, result: null, crowd: null }, o);
  const meRow = { cur: 3, best: 4, month: 3, w: 6, l: 2, last: ["lost", "won", "won", "won"], live: null };
  const data = { month: "December", me: meRow, rx: { cur: 1, best: 5, month: 5, w: 9, l: 7, last: [], live: null }, props: [p(), p({ id: 2, market: "spread", line: 1.5 }), p({ id: 3, market: "total", line: 6.5 })], boards: { month: [], cur: [], wins: [] } };
  const s = setup({ get_games: hub(), get_streak: () => JSON.parse(JSON.stringify(data)) });
  s.G.setPage("games/streak"); await s.G.load(true); const h = s.html();
  assert.match(h, /Who wins\?/); assert.match(h, /DET \+1\.5/); assert.match(h, /BUF -1\.5/); assert.match(h, /Over or under 6\.5 goals\?/); assert.match(h, />Hot</); assert.match(h, /You need 2 more to pass it/);
  await s.tap("streak", { "data-id": "3", "data-side": "b" }); assert.deepEqual({ ...s.calls.find((c) => c[0] === "pick_streak")[1] }, { p_prop: 3, p_side: "b" });
  data.me = Object.assign({}, meRow, { live: { prop: 1, side: "a" } }); data.props[0] = p({ open: false, live: true, mine: "a" });
  await s.G.load(true); await s.tick(); assert.match(s.html(), /Your pick is in play/); assert.doesNotMatch(s.html(), /data-game-act="streak"[^>]*aria-pressed="(true|false)">/);
  assert.match(streakSql, /create unique index if not exists idx_streak_entries_one_live[\s\S]{0,160}where result is null/);
});

test("Leaderboard: the community and Russdex share one table, switching asks again, and you're compared with everyone else", async () => {
  const row = (o) => Object.assign({ rx: false, user_id: "x", username: "Bob", avatar_version: null, badge: "", w: 5, l: 5, n: 90, pos: 1 }, o);
  const s = setup({ get_games: hub(), get_game_leaders: { game: "all", players: 2, rows: [row(), row({ rx: true, user_id: null, username: null, n: 70, pos: 2 }), row({ user_id: "me", username: "Me", n: 60, w: 6, l: 4, pos: 3 })], me: { w: 6, l: 4 }, others: { w: 5, l: 5, people: 1 }, rx: { w: 4, l: 6 } } });
  s.G.setPage("games/leaders"); await s.G.load(true); const h = s.html();
  assert.match(h, /Bob/); assert.match(h, /Russdex/); assert.match(h, /You're right 60% of the time\. Everyone else is at 50%/); assert.match(h, /from 1 person besides you/);
  await s.tap("lgame", { "data-k": "streak" }); await s.tap("lperiod", { "data-k": "all" }); assert.deepEqual({ ...s.calls.filter((c) => c[0] === "get_game_leaders").pop()[1] }, { p_game: "streak", p_period: "all" }); assert.match(s.html(), /longest run of wins ever/);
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

test("Polished Pick'em scorecards count settled wins, losses, pending and voids separately",async()=>{
  const s=setup({get_games:hub({games:[game({status:"final",winner:"DET",mine:"DET",open:false}),game({id:"nhl:2",status:"final",winner:"BUF",mine:"DET",open:false}),game({id:"nhl:3",status:"void",mine:"DET",open:false}),game({id:"nhl:4",mine:"BUF"})]})});
  s.G.setPage("games/pickem");await s.G.load(true);const h=s.html();assert.match(h,/Today’s scorecard/);assert.match(h,/Right \/ wrong<\/small><strong>1–1/);assert.match(h,/Points earned<\/small><strong>22/);assert.match(h,/Awaiting result<\/small><strong>1/);assert.match(h,/1 without a result/);assert.doesNotMatch(h,/Perfect board/);
});
test("Pick'em does not invent a rank when its board only contains top players and the current user",async()=>{
  const board=Array.from({length:10},(_,i)=>({user_id:"u"+i,username:"Fan"+i,points:100-i,w:5,l:1})).concat([{rx:true,points:20,w:2,l:1},{user_id:"me",username:"Me",points:1,w:1,l:1}]);
  const s=setup({get_games:hub({players:65,board})});
  s.G.setPage("games/pickem");await s.G.load(true);assert.doesNotMatch(s.html(),/of 65/);assert.match(s.html(),/class="me"><i>–<\/i>/);assert.match(s.html(),/Full standings/);
});
test("Games leaderboard and survivor summary use authoritative ranks and still-in counts",async()=>{
  const row=(o)=>Object.assign({rx:false,user_id:"x",username:"Bob",n:90,pos:1,w:5,l:2},o);
  const s=setup({get_games:hub(),get_game_leaders:{game:"all",players:55,rows:[row(),row({rx:true,user_id:null,n:70,pos:2}),row({user_id:"me",username:"Me",n:25,pos:55})],me:{w:3,l:2},others:{w:30,l:15,people:54},rx:{w:4,l:2}}});
  s.G.setPage("games/leaders");await s.G.load(true);assert.match(s.html(),/Your standing/);assert.match(s.html(),/Rank<\/small><strong>#55/);assert.match(s.html(),/Behind leader<\/small><strong>65/);
});
