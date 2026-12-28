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
  assert.match(communityJs, /@supabase\/supabase-js@2\.49\.4/);
  assert.match(communityJs, /sb_publishable_/);
  assert.doesNotMatch(communityJs, /service_role/i);
  assert.doesNotMatch(communityJs, /sb_secret_/i);
  assert.doesNotMatch(communityJs, /\b(paper|bankroll|stake)\b/i);
  assert.doesNotMatch(communityJs, /window\.alert|window\.confirm/);
});

test("Results page has Community switch and matchup has Post to community + collapsed fold", () => {
  assert.match(appJs, /data-act="results-tab" data-k="community"/);
  assert.match(appJs, /data-act="comm-open-post"/);
  assert.match(appJs, /Post to community/);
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
  assert.equal(ok.replaced, "/sports-projections-model/?u=1#results");
  assert.equal(ok.state.view, "results");
  assert.equal(ok.state.resultsTab, "community");
  assert.equal(ok.loaded, 1);

  for (const [search, hash] of [["?error=access_denied&error_description=Denied", ""], ["", "#error=access_denied&error_description=Denied"]]) {
    const err = run(search, hash);
    assert.match(err.auth.error, /canceled or denied/);
    assert.equal(err.replaced, "/sports-projections-model/#results");
    assert.equal(err.loaded, 1);
  }
  const legacy = run("", "#access_token=secret&refresh_token=secret");
  assert.equal(legacy.auth.code, "");
  assert.ok(legacy.auth.error);
  assert.equal(legacy.replaced, "/sports-projections-model/#results");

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
  assert.match(ok.html, /@Tester/);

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
