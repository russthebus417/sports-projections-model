const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const ROOT = path.join(__dirname, "..");
const PickHit = require(path.join(ROOT, "pick-hit-chance.js"));

function sampleGame(overrides) {
  return Object.assign({
    sport: "ncaaf",
    event_id: "401874425",
    away: { abbr: "OKST", name: "Oklahoma State" },
    home: { abbr: "CLEM", name: "Clemson" },
    status: "STATUS_SCHEDULED",
    start_utc: "2026-12-30T00:00:00Z",
    proj: { margin_home: -6.06, total: 51.87, home_win_prob: 0.3523, away_win_prob: 0.6477 },
    uncertainty: {
      margin_home: { q25: -16.8, q50: -6.1, q75: 4.7 },
      total: { q25: 41.1, q50: 51.9, q75: 62.7 }
    },
    markets: [
      {
        market: "moneyline",
        side_labels: { a: "OKST", b: "CLEM" },
        model: { line: null, prob_a: 0.6477, prob_b: 0.3523 },
        consensus: { line: null, fair_prob_a: 0.3304, fair_prob_b: 0.6696 }
      },
      {
        market: "spread",
        side_labels: { a: "OKST", b: "CLEM" },
        model: { line: 6.06, prob_a: 0.7651, prob_b: 0.2349 },
        consensus: { line: -5.5, fair_prob_a: 0.5017, fair_prob_b: 0.4983 }
      },
      {
        market: "total",
        side_labels: { a: "over", b: "under" },
        model: { line: 51.87, prob_a: 0.5835, prob_b: 0.4165 },
        consensus: { line: 48.5, fair_prob_a: 0.4956, fair_prob_b: 0.5044 }
      }
    ]
  }, overrides || {});
}

test("final picks return Hit (100%), Miss (0%), Push, or Void", () => {
  const won = PickHit.computeHitChance({ status: "won", side: "OKST", rx_side: "OKST" });
  assert.equal(won.pct, 100);
  assert.equal(won.label, "Hit");
  assert.equal(won.tier, 5);
  assert.equal(won.disagrees, false);

  const lost = PickHit.computeHitChance({ status: "lost", side: "CLEM", rx_side: "OKST" });
  assert.equal(lost.pct, 0);
  assert.equal(lost.label, "Miss");
  assert.equal(lost.tier, 0);
  assert.equal(lost.disagrees, true);

  const push = PickHit.computeHitChance({ status: "push", side: "OKST" });
  assert.equal(push.pct, null);
  assert.equal(push.label, "Push");
});

test("pregame moneyline, spread, and total use exact Russdex probs when lines match and Russdex est. on alternate lines", () => {
  const g = sampleGame();

  const ml = PickHit.computeHitChance({
    game_id: "ncaaf:401874425", sport: "ncaaf", market: "moneyline", side: "OKST", line: null, price: 180, status: "pending"
  }, { game: g });
  assert.equal(ml.pct, 65);
  assert.equal(ml.source, "Russdex");
  assert.equal(ml.label, "65% to hit · Russdex");
  assert.equal(ml.tier, 4);

  // Away consensus line is +5.5 (opposite of home -5.5)
  const spExact = PickHit.computeHitChance({
    game_id: "ncaaf:401874425", sport: "ncaaf", market: "spread", side: "OKST", line: 5.5, price: -110, status: "pending"
  }, { game: g });
  assert.equal(spExact.pct, 77);
  assert.equal(spExact.source, "Russdex");
  assert.equal(spExact.tier, 5);

  // Shopped alternate line OKST -2.5 -> Russdex est.
  const spAlt = PickHit.computeHitChance({
    game_id: "ncaaf:401874425", sport: "ncaaf", market: "spread", side: "OKST", line: -2.5, price: -126, status: "pending"
  }, { game: g });
  assert.equal(spAlt.source, "Russdex est.");
  assert.ok(spAlt.pct > 50 && spAlt.pct < 75, "expected ~59%, got " + spAlt.pct);

  // Exact total 48.5 over -> 58% Russdex
  const totExact = PickHit.computeHitChance({
    game_id: "ncaaf:401874425", sport: "ncaaf", market: "total", side: "over", line: 48.5, price: -110, status: "pending"
  }, { game: g });
  assert.equal(totExact.pct, 58);
  assert.equal(totExact.source, "Russdex");
});

test("pregame falls back to Books fair no-vig probability when Russdex has no number", () => {
  const gNoModel = sampleGame({
    proj: null,
    markets: [
      {
        market: "moneyline",
        side_labels: { a: "OKST", b: "CLEM" },
        model: null,
        consensus: { line: null, fair_prob_a: 0.42, fair_prob_b: 0.58 }
      }
    ]
  });
  const ml = PickHit.computeHitChance({
    game_id: "ncaaf:401874425", sport: "ncaaf", market: "moneyline", side: "OKST", line: null, price: 135, status: "pending"
  }, { game: gNoModel });
  assert.equal(ml.pct, 42);
  assert.equal(ml.source, "Books");
  assert.equal(ml.label, "42% to hit · Books");
});

test("live moneyline uses ESPN live win probability; live spread and total update with score and clock", () => {
  const g = sampleGame({ status: "STATUS_IN_PROGRESS" });

  const mlLive = PickHit.computeHitChance({
    game_id: "ncaaf:401874425", sport: "ncaaf", market: "moneyline", side: "OKST", line: null, price: 180, status: "pending"
  }, {
    game: g,
    liveScore: { h: 10, a: 24, state: "in", final: false, text: "Halftime" },
    espnLive: { h: 10, a: 24, homeWinProb: 0.0885, drawProb: 0, state: "in", final: false, text: "Halftime" }
  });
  assert.equal(mlLive.state, "live");
  assert.equal(mlLive.source, "ESPN");
  assert.equal(mlLive.pct, 91);
  assert.equal(mlLive.label, "Live 91% · ESPN");

  // Live spread OKST -2.5 while OKST leads 24-10 at Halftime -> high chance to hit
  const spLive = PickHit.computeHitChance({
    game_id: "ncaaf:401874425", sport: "ncaaf", market: "spread", side: "OKST", line: -2.5, price: -126, status: "pending"
  }, {
    game: g,
    liveScore: { h: 10, a: 24, state: "in", final: false, text: "Halftime" }
  });
  assert.equal(spLive.state, "live");
  assert.equal(spLive.source, "Live est.");
  assert.ok(spLive.pct >= 80, "leading by 14 on -2.5 at halftime should be >=80%, got " + spLive.pct);

  // Clinched live total: current score 30-25 (55 pts) on Over 48.5 -> 100%, Under 48.5 -> 0%
  const overClinched = PickHit.computeHitChance({
    game_id: "ncaaf:401874425", sport: "ncaaf", market: "total", side: "over", line: 48.5, price: -110, status: "pending"
  }, {
    game: g,
    liveScore: { h: 25, a: 30, state: "in", final: false, text: "4:00 - 4th" }
  });
  assert.equal(overClinched.pct, 100);
  assert.equal(overClinched.clinched, true);

  const underBusted = PickHit.computeHitChance({
    game_id: "ncaaf:401874425", sport: "ncaaf", market: "total", side: "under", line: 48.5, price: -110, status: "pending"
  }, {
    game: g,
    liveScore: { h: 25, a: 30, state: "in", final: false, text: "4:00 - 4th" }
  });
  assert.equal(underBusted.pct, 0);
  assert.equal(underBusted.clinched, true);
});

test("parseRemainingFraction handles clocks across sports", () => {
  assert.equal(PickHit.parseRemainingFraction("ncaaf", { text: "Halftime" }), 0.5);
  assert.ok(Math.abs(PickHit.parseRemainingFraction("ncaaf", { period: 2, clock: "15:00", text: "15:00 - 2nd" }) - 0.75) < 0.01);
  assert.ok(Math.abs(PickHit.parseRemainingFraction("nba", { period: 4, clock: "6:00", text: "6:00 - 4th" }) - 0.125) < 0.01);
  assert.ok(Math.abs(PickHit.parseRemainingFraction("ncaab", { period: 2, clock: "10:00", text: "10:00 - 2nd" }) - 0.25) < 0.01);
  assert.ok(Math.abs(PickHit.parseRemainingFraction("soccer", { text: "60'" }) - (30 / 90)) < 0.02);
});

test("chanceColor and renderHitBar interpolate smoothly from red to amber to green, with Hit green, Miss red, Push neutral", () => {
  assert.match(PickHit.chanceColor(10, "pregame"), /^hsl\(0,/);
  assert.match(PickHit.chanceColor(15, "pregame"), /^hsl\(0,/);
  const midColor = PickHit.chanceColor(50, "pregame");
  const midHue = Number((midColor.match(/^hsl\((\d+),/) || [])[1]);
  assert.ok(midHue >= 45 && midHue <= 70, "50% should be amber/yellow hue, got " + midColor);
  assert.match(PickHit.chanceColor(85, "pregame"), /^hsl\(130,/);
  assert.match(PickHit.chanceColor(95, "live"), /^hsl\(130,/);
  assert.match(PickHit.chanceColor(100, "won"), /^hsl\(130,/);
  assert.match(PickHit.chanceColor(0, "lost"), /^hsl\(0,/);
  assert.equal(PickHit.chanceColor(null, "push"), null);

  const agreeHtml = PickHit.renderHitBar({
    prob: 0.68, pct: 68, tier: 4, state: "pregame", source: "Russdex", label: "68% to hit · Russdex", disagrees: false
  }, false);
  assert.match(agreeHtml, /width:68%;background:hsl\(/);
  assert.doesNotMatch(agreeHtml, /is-rx-disagree/);
  assert.doesNotMatch(agreeHtml, /Differs/);

  const disagreeHtml = PickHit.renderHitBar({
    prob: 0.25, pct: 25, tier: 2, state: "pregame", source: "Russdex", label: "25% to hit · Russdex", disagrees: true
  }, true);
  assert.match(disagreeHtml, /is-rx-disagree/);
  assert.match(disagreeHtml, /Differs/);

  const missHtml = PickHit.renderHitBar({
    prob: 0, pct: 0, tier: 0, state: "lost", source: "Final", label: "Miss", disagrees: false
  }, false);
  assert.match(missHtml, /width:100%;background:hsl\(0,/);

  const pushHtml = PickHit.renderHitBar({
    prob: null, pct: null, tier: 0, state: "push", source: "Final", label: "Push", disagrees: false
  }, false);
  assert.match(pushHtml, /is-push/);
  assert.doesNotMatch(pushHtml, /background:hsl/);
});

test("community likes: signed-out tap opens welcome popup, signed-in tap toggles optimistically and rolls back on error", async () => {
  const commSrc = fs.readFileSync(path.join(ROOT, "community.js"), "utf8");
  const cgSrc = fs.readFileSync(path.join(ROOT, "community-games.js"), "utf8");

  let welcomeOpened = 0;
  let rpcMode = "ok";
  let rpcCalls = [];
  const listeners = {};
  const rootEl = { innerHTML: "" };

  const sandbox = {
    console,
    Date,
    Math,
    JSON,
    Promise,
    setTimeout,
    clearTimeout,
    URL,
    localStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
    sessionStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
    location: { hostname: "localhost", href: "http://localhost/", pathname: "/", hash: "" },
    RussdexPickHit: PickHit,
    RussdexWelcome: { open: (opts) => { welcomeOpened += (opts && opts.force ? 1 : 0); return true; } },
    RussdexCommunityHost: {
      allGames: () => [sampleGame()],
      liveScores: () => ({}),
      mark: () => "",
      sportLogo: () => "",
      sportLabel: (s) => s.toUpperCase()
    },
    document: {
      readyState: "complete",
      getElementById: (id) => (id === "communityRoot" ? rootEl : null),
      querySelector: () => null,
      querySelectorAll: () => [],
      createElement: () => ({ setAttribute() {}, style: {} }),
      head: { appendChild() {} },
      body: { appendChild() {} },
      addEventListener: (ev, fn) => { (listeners[ev] = listeners[ev] || []).push(fn); }
    }
  };
  sandbox.window = sandbox;
  sandbox.globalThis = sandbox;
  vm.createContext(sandbox);
  vm.runInContext(commSrc, sandbox);
  vm.runInContext(cgSrc, sandbox);

  const pick = {
    id: "p-1",
    user_id: "u-2",
    username: "Chispas_Mom",
    game_id: "ncaaf:401874425",
    sport: "ncaaf",
    away_abbr: "OKST",
    home_abbr: "CLEM",
    start_utc: "2026-12-30T00:00:00Z",
    game_status: "scheduled",
    market: "moneyline",
    side: "OKST",
    line: null,
    price: 180,
    book: "BetMGM",
    status: "pending",
    units: 1,
    note: "",
    rx_side: "OKST",
    likes: 2,
    liked_by_me: false,
    created_at: "2026-12-29T18:00:00Z"
  };

  // Mount demo data while signed out
  sandbox.RussdexCommunity.setDemoData({ latest: [Object.assign({}, pick)], boardGames: [sampleGame()] });
  assert.match(rootEl.innerHTML, /data-comm-act="like-pick"/);
  assert.match(rootEl.innerHTML, /65% to hit · Russdex/);

  // Simulate signed-out tap on like button -> opens welcome popup
  const clickFn = (listeners.click || [])[0];
  assert.ok(clickFn, "click listener registered");
  const fakeBtn = {
    getAttribute: (k) => (k === "data-comm-act" ? "like-pick" : k === "data-pid" ? "p-1" : null),
    closest: (sel) => (sel === "[data-comm-act]" ? fakeBtn : null)
  };
  clickFn({ target: fakeBtn, preventDefault() {} });
  assert.equal(welcomeOpened, 1, "signed-out like tap opens welcome popup");

  // Now simulate signed-in user with mocked Supabase client
  const kitState = sandbox.RussdexCommunity._kit.state;
  kitState.demoData = null;
  kitState.session = { user: { id: "u-1" } };
  kitState.profile = { user_id: "u-1", username: "Russ_The_Bus" };
  kitState.feed = [Object.assign({}, pick)];
  sandbox.RussdexCommunityGames._state.gamePicks["ncaaf:401874425"] = {
    loading: false, loaded: true, error: "", items: [Object.assign({}, pick)]
  };
  kitState.client = {
    rpc: (fn, args) => {
      rpcCalls.push({ fn, args });
      if (rpcMode === "fail") return Promise.resolve({ error: { message: "Network failure" } });
      return Promise.resolve({ data: { pick_id: "p-1", liked: true, likes: 3 }, error: null });
    }
  };

  clickFn({ target: fakeBtn, preventDefault() {} });
  // Optimistic update happened synchronously across BOTH feed and game hub!
  assert.equal(kitState.feed[0].liked_by_me, true);
  assert.equal(kitState.feed[0].likes, 3);
  assert.equal(sandbox.RussdexCommunityGames._state.gamePicks["ncaaf:401874425"].items[0].likes, 3);
  await new Promise((r) => setTimeout(r, 10));
  assert.equal(rpcCalls.length, 1);
  assert.equal(rpcCalls[0].fn, "toggle_pick_like");
  assert.equal(kitState.feed[0].likes, 3);

  // Now fail on unlike -> should roll back to liked=true, likes=3
  rpcMode = "fail";
  clickFn({ target: fakeBtn, preventDefault() {} });
  assert.equal(kitState.feed[0].liked_by_me, false);
  assert.equal(kitState.feed[0].likes, 2);
  await new Promise((r) => setTimeout(r, 10));
  assert.equal(kitState.feed[0].liked_by_me, true, "rolled back liked_by_me");
  assert.equal(kitState.feed[0].likes, 3, "rolled back likes count");

  // rankPickItems uses likes as tiebreaker
  const ranked = sandbox.RussdexCommunityGames._helpers.rankPickItems([
    { id: "a", user_id: "u-a", likes: 1, tails: 0, created_at: "2026-12-29T20:00:00Z" },
    { id: "b", user_id: "u-b", likes: 5, tails: 0, created_at: "2026-12-29T19:00:00Z" }
  ]);
  assert.equal(ranked[0].id, "b");
});

test("migration SQL, cache version, and banned-word checks pass", () => {
  const mig = fs.readFileSync(path.join(ROOT, "supabase/migrations/20261229_7_pick_likes.sql"), "utf8");
  assert.match(mig, /create table if not exists public.pick_likes/i);
  assert.match(mig, /enable row level security/i);
  assert.match(mig, /create or replace function public.toggle_pick_like/i);
  assert.ok(mig.includes("revoke all on function public.toggle_pick_like(uuid) from public, anon"));
  assert.ok(mig.includes("grant execute on function public.toggle_pick_like(uuid) to authenticated"));
  assert.match(mig, /liked_by_me boolean/i);

  const phSrc = fs.readFileSync(path.join(ROOT, "pick-hit-chance.js"), "utf8");
  assert.doesNotMatch(phSrc, /\b(paper|bankroll|stake)\b/i);

  const idx = fs.readFileSync(path.join(ROOT, "index.html"), "utf8");
  const man = fs.readFileSync(path.join(ROOT, "manifest.json"), "utf8");
  assert.ok(idx.includes("pick-hit-chance.js?v=r1230020000"));
  assert.match(man, /v=r1230020000/);
});
