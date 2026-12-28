const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const root = path.resolve(__dirname, "..");
const indexHtml = fs.readFileSync(path.join(root, "index.html"), "utf8");
const manifestJson = fs.readFileSync(path.join(root, "manifest.json"), "utf8");
const appJs = fs.readFileSync(path.join(root, "app.js"), "utf8");
const communityJs = fs.readFileSync(path.join(root, "community.js"), "utf8");
const migrationSql = fs.readFileSync(path.join(root, "supabase/migrations/20261228_community_picks.sql"), "utf8");

test("Community code is lazy-loaded and uses the site cache version", () => {
  const versions = new Set([...(indexHtml + manifestJson).matchAll(/\?v=([a-z0-9-]+)/g)].map((m) => m[1]));
  assert.equal(versions.size, 1);
  assert.doesNotMatch(indexHtml, /community\.js/);
  assert.doesNotMatch(indexHtml, /supabase-js/);
  assert.match(appJs, /"\.\/community\.js" \+ \(version \? "\?v="/);
});

test("community.js pins supabase-js version, uses publishable key only, and avoids forbidden words", () => {
  assert.match(communityJs, /vendor\/supabase-2\.49\.4\.js/);
  assert.match(communityJs, /sb_publishable_/);
  assert.doesNotMatch(communityJs, /service_role/i);
  assert.doesNotMatch(communityJs, /sb_secret_/i);
  assert.doesNotMatch(communityJs, /\b(paper|bankroll|stake)\b/i);
  assert.doesNotMatch(communityJs, /window\.alert|window\.confirm/);
});

test("Community has its own tab and matchup has Add pick + collapsed fold", () => {
  assert.match(indexHtml, /data-view="community"/);
  assert.doesNotMatch(appJs, /data-act="results-tab" data-k="community"/);
  assert.match(appJs, /data-act="comm-open-post"/);
  assert.match(appJs, /Add community pick/);
  assert.match(appJs, /<details class="comm-matchup-fold" data-comm-game="/);
  assert.doesNotMatch(appJs, /<details class="comm-matchup-fold" open/);
});

test("community.js formatting and error handling work for all markets including soccer draw", () => {
  const ctx = { window: {}, globalThis: {} };
  ctx.window = ctx;
  ctx.globalThis = ctx;
  vm.runInNewContext(communityJs, ctx);
  const C = ctx.RussdexCommunity;
  assert.ok(C, "RussdexCommunity exported");
  assert.equal(C._fmtLine("moneyline", "BOS", null), "BOS ML");
  assert.equal(C._fmtLine("moneyline", "DRAW", null), "Draw");
  assert.equal(C._fmtLine("spread", "BOS", -3.5), "BOS -3.5");
  assert.equal(C._fmtLine("spread", "NYK", 3.5), "NYK +3.5");
  assert.equal(C._fmtLine("total", "over", 220.5), "Over 220.5");
  assert.equal(C._fmtLine("total", "under", 2.5), "Under 2.5");
  assert.equal(C._fmtPrice(145), "+145");
  assert.equal(C._fmtPrice(-110), "-110");
  assert.equal(C._fmtUnits(2.4), "+2.40u");
  assert.equal(C._fmtUnits(-1), "-1.00u");
  assert.match(C._humanizeError("PRICE_CHANGED|-4.5|-115|DraftKings"), /Line moved to -4\.5 -115 \(DraftKings\)/);
  assert.match(C._humanizeError("GAME_STARTED: Picks lock once a game starts."), /Picks lock once a game starts/);
});

test("SQL migration enforces RLS, immutability, caps, and leaderboard threshold", () => {
  for (const tbl of ["public.profiles", "public.games", "public.quotes", "public.game_results", "public.picks", "public.follows", "public.reports"]) {
    assert.ok(migrationSql.includes("alter table " + tbl + " enable row level security"), "RLS enabled on " + tbl);
  }
  assert.match(migrationSql, /unique \(user_id, game_id, market\)/);
  assert.match(migrationSql, /v_today_count >= 20/);
  assert.match(migrationSql, /having count\(\*\) >= 10/);
  assert.match(migrationSql, /set search_path = ''/);
  assert.match(migrationSql, /cron\.schedule/);
});

function communityContext(hostname, extra = {}) {
  const root = { innerHTML: "" };
  const ctx = Object.assign({
    URLSearchParams, Promise, Date, console, setTimeout,
    location: { hostname, origin: "https://" + hostname, pathname: "/sports-projections-model/", search: "", hash: "#results" },
    document: {
      addEventListener() {},
      getElementById(id) { return id === "communityRoot" ? root : null; },
      querySelector() { return null; }
    }
  }, extra);
  ctx.window = ctx;
  ctx.globalThis = ctx;
  return { ctx, root };
}

test("demo data is only available on a local development server", () => {
  for (const host of ["russthebus417.github.io", "example.com", "localhost.example.com", ""]) {
    const { ctx } = communityContext(host);
    ctx.location.search = "?demo=1";
    ctx.location.hash = "#demo";
    vm.runInNewContext(communityJs, ctx);
    assert.equal(ctx.RussdexCommunity.setDemoData, undefined, host);
  }
  const { ctx } = communityContext("127.0.0.1");
  vm.runInNewContext(communityJs, ctx);
  assert.equal(typeof ctx.RussdexCommunity.setDemoData, "function");
});

test("app captures and clears PKCE and OAuth error returns before routing", () => {
  const start = appJs.indexOf("  // Capture Google sign-in returns");
  const end = appJs.indexOf("  if (document.readyState === \"loading\") document.addEventListener(\"DOMContentLoaded\", boot);");
  assert.ok(start >= 0 && end > start);
  const snippet = appJs.slice(start, end);
  function run(search, hash) {
    const state = { view: "slate", resultsTab: "russdex" };
    let replaced = null, loaded = 0;
    const window = { location: { pathname: "/sports-projections-model/", search, hash } };
    const ctx = {
      window, state, URLSearchParams,
      history: { state: null, replaceState(_s, _t, url) { replaced = url; } },
      ensureCommunityLoaded() { loaded++; return Promise.resolve(); }
    };
    vm.runInNewContext(snippet, ctx);
    return { state, replaced, loaded, auth: window.RussdexCommunityAuthReturn };
  }
  const ok = run("?code=abc123&u=1", "");
  assert.equal(ok.auth.code, "abc123");
  assert.equal(ok.replaced, "/sports-projections-model/?u=1#community");
  assert.equal(ok.state.view, "community");
  assert.equal(ok.loaded, 1);

  for (const [search, hash] of [["?error=access_denied&error_description=Denied", ""], ["", "#error=access_denied&error_description=Denied"]]) {
    const err = run(search, hash);
    assert.match(err.auth.error, /canceled or denied/);
    assert.equal(err.replaced, "/sports-projections-model/#community");
    assert.equal(err.loaded, 1);
  }
  const legacy = run("", "#access_token=secret&refresh_token=secret");
  assert.equal(legacy.auth.code, "");
  assert.ok(legacy.auth.error);
  assert.equal(legacy.replaced, "/sports-projections-model/#community");

  const normal = run("", "#game/nba:123");
  assert.equal(normal.auth, undefined);
  assert.equal(normal.replaced, null);
  assert.equal(normal.loaded, 0);
});

test("community exchanges a PKCE code once and shows sign-in errors inline", async () => {
  async function run(authReturn, failExchange = false) {
    let options = null, exchanges = 0, session = null;
    const client = {
      auth: {
        onAuthStateChange() {},
        async exchangeCodeForSession(code) {
          exchanges++;
          assert.equal(code, "abc123");
          if (failExchange) return { data: null, error: { message: "expired" } };
          session = { user: { id: "u1" } };
          return { data: { session }, error: null };
        },
        async getSession() { return { data: { session } }; }
      },
      from(table) {
        const result = table === "profiles"
          ? { data: { user_id: "u1", username: "Tester" } }
          : { data: [] };
        const chain = {
          select() { return chain; },
          eq() { return table === "profiles" ? chain : Promise.resolve(result); },
          maybeSingle() { return Promise.resolve(result); }
        };
        return chain;
      }
    };
    const { ctx, root } = communityContext("russthebus417.github.io", {
      RussdexCommunityAuthReturn: authReturn,
      supabase: { createClient(_u, _k, o) { options = o; return client; } }
    });
    vm.runInNewContext(communityJs, ctx);
    await Promise.all([ctx.RussdexCommunity.completeAuthReturn(), ctx.RussdexCommunity.completeAuthReturn()]);
    return { options, exchanges, html: root.innerHTML };
  }
  const ok = await run({ code: "abc123", error: "", done: false });
  assert.equal(ok.options.auth.flowType, "pkce");
  assert.equal(ok.options.auth.detectSessionInUrl, false);
  assert.equal(ok.exchanges, 1);
  assert.match(ok.html, /<b>Tester<\/b>/);

  const denied = await run({ code: "", error: "Google sign-in was canceled or denied. You can try again.", done: false });
  assert.equal(denied.exchanges, 0);
  assert.match(denied.html, /role="alert"[^>]*>Google sign-in was canceled/);

  const failed = await run({ code: "abc123", error: "", done: false }, true);
  assert.match(failed.html, /Google sign-in didn&#039;t|Google sign-in didn't/);
});

test("The sign-in library is the official file, served from this site", () => {
  const dir = require("node:path").join(__dirname, ".."), fs = require("node:fs"), js = fs.readFileSync(dir + "/community.js", "utf8");
  const file = /SUPABASE_SDK_URL = "\.\/(vendor\/[^"]+)"/.exec(js)[1], sri = /SUPABASE_SDK_SRI = "([^"]+)"/.exec(js)[1];
  require("node:assert/strict").equal("sha384-" + require("node:crypto").createHash("sha384").update(fs.readFileSync(dir + "/" + file)).digest("base64"), sri);
});

test("Profiles: pictures, stats and comparison draw safely, and one address opens each", async () => {
  const el = { innerHTML: "" }, uid = "00000000-0000-0000-0000-000000000001", answers = {
    get_profile: { data: { user: { user_id: uid, username: "Tester", bio: "<img src=x onerror=alert(1)>", favorite_team: "", avatar_version: 5, avatar_locked: false, created_at: "2026-12-01T00:00:00Z", followers: 1, following: 0 }, pending: 2,
      total: { w: 14, l: 10, p: 1, units: 3.2 }, books: { n: 24, w: 14, expected: 12.1, moved_n: 20, moved_for: 9, moved_against: 6 },
      russdex: { n: 25, you: { w: 14, l: 10, p: 1, units: 3.2 }, rx: { w: 12, l: 12, p: 1, units: -1.1 }, agree: 15, agree_w: 9, agree_l: 5, differ: 10, differ_you: 5, differ_rx: 3 },
      sports: [{ name: "nfl", w: 14, l: 10, p: 1, units: 3.2 }], markets: [{ name: "total", w: 14, l: 10, p: 1, units: 3.2 }], curve: [["won", 1, -1], ["lost", -1, 0.9], ["won", 0.9, 0.9], ["won", 0.9, null]] } }, get_community_feed: { data: [] } };
  const client = { auth: { onAuthStateChange() {}, async getSession() { return { data: { session: null } }; } }, async rpc(n) { return answers[n] || { data: null }; }, from() { return {}; } };
  const ctx = { console, URLSearchParams, setInterval() {}, document: { hidden: false, addEventListener() {}, getElementById: (id) => (id === "communityRoot" ? el : null), querySelector: () => null, createElement: () => ({}), head: { appendChild() {} } } };
  ctx.window = ctx; ctx.supabase = { createClient: () => client };
  vm.runInNewContext(communityJs, ctx);
  await ctx.RussdexCommunity.mount("Tester");
  assert.match(el.innerHTML, /avatars\/00000000-0000-0000-0000-000000000001\/avatar\.jpg\?v=5/);
  assert.doesNotMatch(el.innerHTML, /<img src=x/);
  assert.match(el.innerHTML, /Tester vs the books/); assert.match(el.innerHTML, /1\.9 more wins than the odds expected/);
  assert.match(el.innerHTML, /Tester vs Russdex/); assert.match(el.innerHTML, /14–10–1<\/td><td>12–12–1/);
  assert.match(el.innerHTML, /25 graded picks so far/); assert.doesNotMatch(el.innerHTML, /Edit profile/);
  answers.get_profile = { error: { code: "PGRST202", message: "x" } };
  await ctx.RussdexCommunity.mount("Tester"); assert.match(el.innerHTML, /aren't on yet/);
  assert.doesNotMatch(el.innerHTML, /data-comm-act="sign-out"/);   // someone else's page never offers it
  assert.match(communityJs, /p\.basic\) \{[\s\S]{0,700}sign-out[\s\S]{0,200}ask-delete/);
});

test("Units and deleting: size is asked, a pick can go only before its game, and the old database still works", async () => {
  const el = { innerHTML: "" }, box = { innerHTML: "", hidden: true }, uid = "00000000-0000-0000-0000-000000000001", calls = [], on = {}, soon = new Date(Date.now() + 36e5).toISOString(), past = new Date(Date.now() - 6e4).toISOString();
  const pick = (id, o) => Object.assign({ id, user_id: uid, username: "Tester", game_id: "nhl:1", sport: "nhl", away_abbr: "DET", home_abbr: "BUF", start_utc: soon, game_status: "scheduled", market: "moneyline", side: "DET", line: null, price: -200, book: "FanDuel", status: "pending", created_at: past, units: 2, source_kind: null }, o);
  let feed = [pick("a"), pick("b", { start_utc: past }), pick("c", { status: "won", net_units: 1 }), pick("d", { user_id: "00000000-0000-0000-0000-000000000002", username: "Other" })], oldDb = false;
  const quotes = [{ game_id: "nhl:1", market: "moneyline", side: "DET", line: null, price: -200, book: "FanDuel", is_stale: false, updated_at: new Date().toISOString() }, {game_id:"nhl:1",market:"moneyline",side:"BUF",line:null,price:170,book:"DraftKings",is_stale:false,updated_at:new Date().toISOString()}];
  const games = [{game_id:"nhl:1",sport:"nhl",away_name:"Detroit Red Wings",home_name:"Buffalo Sabres",start_utc:soon,quotes:[{market:"moneyline",updated_at:new Date().toISOString()}]}];
  const table = (t) => { const o = { select: () => o, eq: () => o, gt: () => o, gte: () => o, order: () => o, limit: () => o, maybeSingle: async () => ({ data: { user_id: uid, username: "Tester" } }), then: (a, b) => Promise.resolve({ data: t === "quotes" ? quotes : t === "games" ? games : [] }).then(a, b) }; return o; };
  const client = { auth: { onAuthStateChange() {}, async getSession() { return { data: { session: { user: { id: uid } } } }; } }, from: table, async rpc(n, a) {
    calls.push([n, a]);
    if (n === "get_community_feed") return { data: feed };
    if (n === "community_decimal_units") return {data: !oldDb};
    if (n === "post_derived_pick") { const src = feed.find(p=>p.id===a.p_source_pick_id); feed = [pick("derived", {source_username:src.username,source_kind:a.p_kind,side:a.p_side,units:a.p_units}),...feed]; return {data:{id:"derived"}}; }
    if (n === "delete_pick") { feed = feed.filter((p) => p.id !== a.p_pick_id); return { data: true }; }
    if (n === "post_pick" && oldDb && "p_units" in a) return { error: { code: "PGRST202", message: "x" } };
    return { data: {} };
  } };
  const ctx = { console, URLSearchParams, setInterval() {}, document: { hidden: false, addEventListener(k, f) { on[k] = f; }, getElementById: (id) => (id === "communityRoot" ? el : id === "commPostOverlay" ? box : null), querySelector: () => null, createElement: () => ({ setAttribute() {}, addEventListener() {} }), body: { appendChild() {} }, head: { appendChild() {} } } };
  ctx.window = ctx; ctx.supabase = { createClient: () => client };
  vm.runInNewContext(communityJs, ctx);
  const tick = () => new Promise((r) => setTimeout(r, 5)), tap = async (act, x) => { const at = Object.assign({ "data-comm-act": act }, x); on.click({ target: { closest: () => ({ getAttribute: (k) => at[k] ?? null }) }, preventDefault() {} }); await tick(); };
  await ctx.RussdexCommunity.mount(null); await tick();
  assert.match(el.innerHTML, /2 units/);
  assert.equal((el.innerHTML.match(/ask-del-pick/g) || []).length, 1, "only my own pick on a game that hasn't started");
  await tap("ask-del-pick", { "data-pid": "a" }); assert.match(el.innerHTML, /Delete this pick\?/); assert.equal(calls.filter((c) => c[0] === "delete_pick").length, 0);
  await tap("del-pick"); assert.equal(calls.filter((c) => c[0] === "delete_pick")[0][1].p_pick_id, "a"); assert.doesNotMatch(el.innerHTML, /data-pick-id="a"/);
  const type = async (id, value) => { on.input({ target: { id, value } }); await tick(); };
  await tap("find-game"); assert.match(box.innerHTML, /Search teams or fighters/); assert.match(box.innerHTML,/Detroit Red Wings/);
  await tap("choose-post-game", {"data-gid":"nhl:1"});
  assert.match(box.innerHTML,/inputmode="decimal"/); assert.match(box.innerHTML,/0.01–5 units/);
  assert.match(box.innerHTML, /Risk 1 unit to win 0\.50/);
  await type("commUnits","1.25"); await tap("submit-post"); assert.equal(calls.filter((c)=>c[0]==="post_pick").pop()[1].p_units,1.25); assert.match(box.innerHTML,/1.25 units/);
  ctx.RussdexCommunity.openPost("nhl:1"); await tick();
  await type("commUnits","0.25"); await tap("own-line"); await type("commOwnPrice","185"); await type("commNote","Goalie <b>out</b>"); await tap("submit-post");
  let sent=calls.filter(c=>c[0]==="post_pick").pop()[1]; assert.equal(sent.p_custom,true); assert.equal(sent.p_displayed_price,-185); assert.equal(sent.p_note,"Goalie <b>out</b>"); assert.equal(sent.p_book,"FanDuel"); assert.equal(sent.p_units,0.25);
  assert.doesNotMatch(box.innerHTML,/Goalie/);
  ctx.RussdexCommunity.openPost("nhl:1"); await tick();
  const count=()=>calls.filter(c=>c[0]==="post_pick").length;
  for (const invalid of ["", "0", "-1", "5.01", "1.234", "NaN", "1e0"]) { await type("commUnits",invalid);let n=count();await tap("submit-post");assert.equal(count(),n,invalid); }
  await type("commUnits","1");await tap("own-line");await type("commOwnPrice","abc");let n=count();await tap("submit-post");assert.equal(count(),n);assert.match(box.innerHTML,/Enter your odds/);await tap("own-off");
  feed = [pick("e", { note: "<script>x</script>", custom: true })]; await ctx.RussdexCommunity.mount(null); await tick(); assert.match(el.innerHTML, /&lt;script&gt;/); assert.match(el.innerHTML, /Own line/);
  oldDb = true;ctx.RussdexCommunity.openPost("nhl:1");await tick();
  await type("commUnits","1.25");n=count();await tap("submit-post");assert.equal(count(),n);assert.match(box.innerHTML,/half-unit increments/);
  await type("commUnits","2");await tap("submit-post");assert.match(box.innerHTML,/plain 1-unit pick/);
  await type("commUnits","1");await tap("submit-post");assert.equal("p_units" in calls.filter(c=>c[0]==="post_pick").pop()[1],false);assert.match(box.innerHTML,/for 1 unit/);
  oldDb = false; await tap("close-post");
  const other = { user_id: "00000000-0000-0000-0000-000000000002", username: "Other", tails: 2, fades: 1, my_reaction: null };
  feed = [pick("f", other), pick("g", { tails: 3, fades: 0 }), pick("h", Object.assign({}, other, { start_utc: past, my_reaction: "fade" }))];
  await ctx.RussdexCommunity.mount(null); await tick();
  assert.equal((el.innerHTML.match(/data-comm-act="react"/g) || []).length, 2, "buttons only on someone else's pick before its game");
  assert.match(el.innerHTML, /3 tailed, 0 faded/); assert.match(el.innerHTML, /2 tailed, 1 faded\. You faded it/);
  const before=calls.filter(c=>/^(post_derived_pick|react_to_pick|post_pick)$/.test(c[0])).length;
  await tap("react",{"data-pid":"f","data-kind":"tail"});
  assert.match(box.innerHTML,/Tailing @Other/);assert.match(box.innerHTML,/Original: DET ML/);assert.match(box.innerHTML,/moneyline\|DET/);assert.doesNotMatch(box.innerHTML,/moneyline\|BUF/);
  assert.equal(calls.filter(c=>/^(post_derived_pick|react_to_pick|post_pick)$/.test(c[0])).length,before);
  await tap("close-post");await tap("react",{"data-pid":"f","data-kind":"fade"});
  assert.match(box.innerHTML,/Fading @Other/);assert.match(box.innerHTML,/moneyline\|BUF/);assert.doesNotMatch(box.innerHTML,/moneyline\|DET/);
  await type("commUnits","0.75");await tap("submit-post");
  let derived=calls.filter(c=>c[0]==="post_derived_pick").pop()[1];assert.equal(derived.p_source_pick_id,"f");assert.equal(derived.p_kind,"fade");assert.equal(derived.p_side,"BUF");assert.equal(derived.p_units,0.75);assert.equal("p_game_id" in derived,false);assert.equal("p_market" in derived,false);
  assert.match(el.innerHTML,/Faded <button[^>]*>@Other/);assert.equal(calls.filter(c=>c[0]==="react_to_pick").length,0);

});

test("Teams, badges and follower lists: several teams save in order, only earned badges can be worn, lists open", async () => {
  const el = { innerHTML: "" }, boxes = {}, on = {}, calls = [], uid = "00000000-0000-0000-0000-000000000001", T = [["nfl", "DET", "Detroit Lions"], ["nhl", "BUF", "Buffalo Sabres"], ["nba", "BOS", "Boston Celtics"]].map(([s, a, n]) => ({ key: s + "/" + a, sport: s, abbr: a, name: n }));
  const user = { user_id: uid, username: "Tester", bio: "", favorite_team: "nfl/DET", favorite_teams: ["nfl/DET", "nhl/BUF"], badge: "", avatar_version: null, avatar_locked: false, created_at: "2026-12-01T00:00:00Z", followers: 1, following: 0 };
  const badges = [{ id: "founder", value: 1, goals: [1] }, { id: "streak", value: 6, goals: [3, 5, 10] }, { id: "underdog", value: 0, goals: [1, 5, 15] }, { id: "someday", value: 9, goals: [1] }];
  const zero = { w: 0, l: 0, p: 0, units: 0 }, prof = { user, pending: 1, badges, total: zero, books: {}, russdex: {}, sports: [], markets: [], curve: [] };
  const table = () => { const o = { select: () => o, eq: () => o, order: () => o, maybeSingle: async () => ({ data: user }), then: (a, b) => Promise.resolve({ data: [] }).then(a, b) }; return o; };
  const client = { auth: { onAuthStateChange() {}, async getSession() { return { data: { session: { user: { id: uid } } } }; } }, from: table, storage: { from: () => ({}) }, async rpc(n, a) {
    calls.push([n, a]);
    return { data: n === "get_profile" ? prof : n === "get_community_feed" ? [] : n === "get_my_tails" ? { basis: "posted_picks", tail: { w: 4, l: 2, open: 1 }, fade: { w: 1, l: 0, open: 0 } } : n === "get_follow_list" ? [{ user_id: "00000000-0000-0000-0000-000000000002", username: "Fan_1", avatar_version: null, badge: "", wins: 3, losses: 1 }] : {} };
  } };
  const ctx = { console, URLSearchParams, setInterval() {}, document: { hidden: false, addEventListener(k, f) { on[k] = f; }, getElementById: (id) => (id === "communityRoot" ? el : /Overlay$/.test(id) ? (boxes[id] = boxes[id] || { innerHTML: "", hidden: true }) : null), querySelector: () => null, createElement: () => ({ setAttribute() {}, addEventListener() {} }), body: { appendChild() {} }, head: { appendChild() {} } } };
  ctx.window = ctx; ctx.supabase = { createClient: () => client }; ctx.RussdexCommunityHost = { teams: () => T, toast() {} };
  vm.runInNewContext(communityJs, ctx);
  const tick = () => new Promise((r) => setTimeout(r, 5)), tap = async (act, x) => { const at = Object.assign({ "data-comm-act": act }, x); on.click({ target: { closest: () => ({ getAttribute: (k) => at[k] ?? null }) }, preventDefault() {} }); await tick(); };
  await ctx.RussdexCommunity.mount("Tester"); await tick();
  assert.match(el.innerHTML, /Detroit Lions/); assert.match(el.innerHTML, /Buffalo Sabres/); assert.match(el.innerHTML, /Hot hand<\/b><small>5 in a row/); assert.match(el.innerHTML, /comm-badge-icon silver/);
  assert.equal((el.innerHTML.match(/wear-badge/g) || []).length, 2, "locked and unknown badges can't be worn"); assert.match(el.innerHTML, /2 badges to go for/); assert.match(el.innerHTML, /6 of 10/);
  assert.match(el.innerHTML, /Tailed<\/th><td>4–2/);
  await tap("wear-badge", { "data-b": "streak" }); assert.equal(calls.pop()[1].p_badge, "streak"); assert.match(el.innerHTML, /class="on" data-comm-act="wear-badge" data-b="streak"/);
  await tap("people", { "data-k": "followers" }); assert.match(boxes.commPeopleOverlay.innerHTML, /Fan_1/); assert.match(boxes.commPeopleOverlay.innerHTML, /3–1/); await tap("close-people");
  await tap("edit-profile"); on.change({ target: { id: "commTeam", value: "nba/BOS" } }); await tap("main-team", { "data-k": "nhl/BUF" }); await tap("drop-team", { "data-k": "nfl/DET" }); await tap("save-edit"); await tick();
  assert.deepEqual([...calls.filter((c) => c[0] === "update_profile").pop()[1].p_favorite_teams], ["nhl/BUF", "nba/BOS"]);
});

test("Composer migration preserves validation and makes attribution atomic", () => {
  const sql = fs.readFileSync(path.join(root,"supabase/migrations/20261228_9d_pick_composer.sql"),"utf8");
  assert.match(sql,/check \(units between 0\.01 and 5 and units = trunc\(units, 2\)\)/);
  assert.match(sql,/p_units <> trunc\(p_units, 2\)/);
  assert.match(sql,/v_today_count >= 20/);
  assert.match(sql,/v_game\.start_utc <= now\(\)/);
  assert.match(sql,/create policy pick_attributions_read/);
  assert.match(sql,/foreign|references public\.picks\(id\) on delete cascade/i);
  assert.match(sql,/p_kind='tail' and p_side is distinct from v_source\.side/);
  assert.match(sql,/p_kind='fade' and p_side is not distinct from v_source\.side/);
  assert.match(sql,/v_post := public\.post_pick[\s\S]*insert into public\.pick_attributions/);
  assert.match(sql,/grant execute on function public\.post_derived_pick\([^)]*\) to authenticated/);
  assert.match(sql,/'basis', 'posted_picks'/);
  assert.doesNotMatch(communityJs,/\.rpc\("react_to_pick"/);
  // The existing post function body is intentionally unchanged except validation.
  const old=fs.readFileSync(path.join(root,"supabase/migrations/20261228_5_units_and_delete.sql"),"utf8");
  const prior=old.slice(old.indexOf("create or replace function public.post_pick("),old.indexOf("create or replace function private.finish_pick()")).trim();
  const current=sql.slice(sql.indexOf("create or replace function public.post_pick("),sql.indexOf("-- A derived pick")).trim();
  assert.equal(current,prior.replace("p_units < 0.5 or p_units > 5 or p_units * 2 <> trunc(p_units * 2)","p_units < 0.01 or p_units > 5 or p_units <> trunc(p_units, 2)").replace("Choose between 0.5 and 5 units.","Enter 0.01 to 5 units, with up to two decimal places."));
});
