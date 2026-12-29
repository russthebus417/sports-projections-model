const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const ROOT = path.resolve(__dirname, "..");
const indexHtml = fs.readFileSync(path.join(ROOT, "index.html"), "utf8");
const stylesCss = fs.readFileSync(path.join(ROOT, "styles.css"), "utf8");
const communityJs = fs.readFileSync(path.join(ROOT, "community.js"), "utf8");

test("index.html removes Refresh button and adds Log in button with bumped cache version", () => {
  assert.doesNotMatch(indexHtml, /id="refreshBtn"/);
  assert.match(indexHtml, /id="headerAuthBtn"[^>]*>Log in<\/button>/);
  assert.match(indexHtml, /app\.js\?v=r1229152500/);
  assert.match(indexHtml, /styles\.css\?v=r1229152500/);
});

test("pick composer renders visual team logo tiles, market tabs, Over/Under tiles, units pills, and always-visible note box without banned words", async () => {
  const on = {};
  const rootEl = { innerHTML: "" };
  const overlayEl = { innerHTML: "", hidden: true, setAttribute() {}, querySelector: () => null };
  const noteCountEl = { textContent: "" };
  const authEvents = [];
  const calls = [];
  const uid = "00000000-0000-0000-0000-000000000011";
  const future = new Date(Date.now() + 7200000).toISOString();
  const quotes = [
    { game_id: "nba:bos-nyk", market: "spread", side: "BOS", line: -4.5, price: -110, book: "DraftKings", updated_at: new Date().toISOString(), is_stale: false },
    { game_id: "nba:bos-nyk", market: "spread", side: "NYK", line: 4.5, price: -110, book: "DraftKings", updated_at: new Date().toISOString(), is_stale: false },
    { game_id: "nba:bos-nyk", market: "total", side: "over", line: 224.5, price: -110, book: "FanDuel", updated_at: new Date().toISOString(), is_stale: false },
    { game_id: "nba:bos-nyk", market: "total", side: "under", line: 224.5, price: -110, book: "FanDuel", updated_at: new Date().toISOString(), is_stale: false },
    { game_id: "nba:bos-nyk", market: "moneyline", side: "BOS", line: null, price: -185, book: "DraftKings", updated_at: new Date().toISOString(), is_stale: false },
    { game_id: "nba:bos-nyk", market: "moneyline", side: "NYK", line: null, price: 155, book: "DraftKings", updated_at: new Date().toISOString(), is_stale: false }
  ];
  const table = (name) => ({
    select() { return this; },
    eq() { return this; },
    in() { return this; },
    gte() { return this; },
    order() { return this; },
    limit() { return this; },
    async maybeSingle() {
      if (name === "profiles") return { data: { user_id: uid, username: "RussBoss", avatar_version: 2 } };
      return { data: null };
    },
    then(res) {
      if (name === "quotes" || name === "market_quotes") return res({ data: quotes });
      if (name === "follows") return res({ data: [] });
      return res({ data: [] });
    }
  });
  const client = {
    auth: {
      onAuthStateChange() {},
      async getSession() { return { data: { session: { user: { id: uid } } } }; },
      async signInWithOAuth(opts) { calls.push(["signInWithOAuth", opts]); return { data: {} }; }
    },
    from: table,
    async rpc(n, a) {
      calls.push([n, a]);
      if (n === "get_community_feed") return { data: [] };
      if (n === "community_decimal_units") return { data: true };
      return { data: {} };
    }
  };
  const ctx = {
    console,
    URLSearchParams,
    setInterval() {},
    setTimeout,
    location: { origin: "https://example.com", pathname: "/sports-projections-model/", hostname: "example.com" },
    RussdexCommunityHost: {
      authChanged(info) { authEvents.push(info); },
      mark(sport, abbr) { return '<img class="comm-logo" alt="" src="https://example.com/' + sport + '/' + abbr + '.png">'; },
      gameInfo(id) {
        if (id !== "nba:bos-nyk") return null;
        return {
          game_id: id, sport: "nba",
          away_name: "Boston Celtics", home_name: "New York Knicks",
          away_abbr: "BOS", home_abbr: "NYK",
          away_record: "24-8", home_record: "21-11",
          start_utc: future
        };
      }
    },
    document: {
      hidden: false,
      addEventListener(k, f) { on[k] = f; },
      getElementById(id) {
        if (id === "communityRoot") return rootEl;
        if (id === "commPostOverlay") return overlayEl;
        if (id === "commNoteLeft") return noteCountEl;
        return null;
      },
      querySelector: () => null,
      querySelectorAll: () => [],
      createElement: () => ({ setAttribute() {}, addEventListener() {} }),
      body: { appendChild() {} },
      head: { appendChild() {} }
    }
  };
  ctx.window = ctx;
  ctx.supabase = { createClient: () => client };
  vm.runInNewContext(communityJs, ctx);

  const tick = () => new Promise((r) => setTimeout(r, 10));
  const tap = async (act, attrs = {}) => {
    const map = Object.assign({ "data-comm-act": act }, attrs);
    on.click({ target: { closest: () => ({ getAttribute: (k) => map[k] ?? null }) }, preventDefault() {} });
    await tick();
  };

  await ctx.RussdexCommunity.mount(null);
  await tick();

  // Header auth callback received signed-in profile + avatar
  const lastAuth = authEvents[authEvents.length - 1];
  assert.ok(lastAuth && lastAuth.profile && lastAuth.profile.username === "RussBoss");
  assert.match(lastAuth.avatarHtml, /comm-avatar xs/);

  // Open pick composer
  ctx.RussdexCommunity.openPost("nba:bos-nyk");
  await tick();

  // Visual spread tiles with team logos, records, market tabs, units pills, always-visible note box
  assert.match(overlayEl.innerHTML, /comm-compose-matchup/);
  assert.match(overlayEl.innerHTML, /comm-market-tabs/);
  assert.match(overlayEl.innerHTML, /Boston Celtics/);
  assert.match(overlayEl.innerHTML, /24-8/);
  assert.match(overlayEl.innerHTML, /nba\/BOS\.png/);
  assert.match(overlayEl.innerHTML, /comm-pick-tile comm-quote-opt selected/);
  assert.match(overlayEl.innerHTML, /comm-unit-pill/);
  assert.match(overlayEl.innerHTML, /id="commNote"/);
  assert.doesNotMatch(overlayEl.innerHTML, /comm-note-fold/);
  assert.doesNotMatch(overlayEl.innerHTML, /\b(paper|bankroll|stake)\b/i);

  // Switch to Total tab and verify Over/Under tiles
  await tap("post-market", { "data-m": "total" });
  assert.match(overlayEl.innerHTML, /comm-total-tile/);
  assert.match(overlayEl.innerHTML, /OVER/);
  assert.match(overlayEl.innerHTML, /UNDER/);
  assert.match(overlayEl.innerHTML, /224\.5/);

  // Tap unit preset pill and type note
  await tap("pick-units", { "data-u": "2" });
  on.input({ target: { id: "commNote", value: "Pace up spot for Boston" } });
  assert.equal(noteCountEl.textContent, "23/280");

  // Submit pick and verify p_note and p_units
  await tap("submit-post");
  const sent = calls.filter((c) => c[0] === "post_pick").pop()[1];
  assert.equal(sent.p_units, 2);
  assert.equal(sent.p_note, "Pace up spot for Boston");

  // CSS sanity: violet selected state exists
  assert.match(stylesCss, /\.top-auth-btn\.signed-in/);
  assert.match(stylesCss, /\.comm-pick-tile\.selected/);
});
