"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const root = path.join(__dirname, "..");
const read = (f) => fs.readFileSync(path.join(root, f), "utf8");
const cgJs = read("community-games.js");

function makeGame(overrides) {
  return Object.assign({
    sport: "nba",
    event_id: "401910210",
    away: { abbr: "MIN", name: "Minnesota Timberwolves", short: "Timberwolves", record: "20-11", rank: null },
    home: { abbr: "DEN", name: "Denver Nuggets", short: "Nuggets", record: "22-9", rank: null },
    start_utc: new Date(Date.now() + 3600000).toISOString(),
    status: "STATUS_SCHEDULED",
    result: null,
    proj: { margin_home: 2.3, total: 224.6, home_win_prob: 0.56 },
    movement: { spread_open: -5.5, spread_now: -6.5, total_open: 231.5, total_now: 229.5 },
    markets: [
      { market: "spread", side_labels: { a: "MIN", b: "DEN" }, consensus: { line: -6.5 }, model: { prob_a: 0.54, prob_b: 0.46 } },
      { market: "total", side_labels: { a: "over", b: "under" }, consensus: { line: 229.5 }, model: { prob_a: 0.43, prob_b: 0.57 } },
      { market: "moneyline", side_labels: { a: "MIN", b: "DEN" }, consensus: { fair_prob_a: 0.30, fair_prob_b: 0.70 }, model: { prob_a: 0.44, prob_b: 0.56 } }
    ],
    injury_report: {
      away: [{ player: "Anthony Edwards", team: "MIN", status: "Probable" }],
      home: [{ player: "Nikola Jokic", team: "DEN", status: "Active" }]
    }
  }, overrides);
}

function setup(opts = {}) {
  const on = {};
  const calls = [];
  const notes = [];
  const opened = { team: [], player: [], post: [], game: [] };
  const esc = (s) => String(s == null ? "" : s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  const state = {
    tab: "games",
    route: null,
    session: opts.signedIn === false ? null : { user: { id: "u-me" } },
    profile: opts.signedIn === false ? null : { user_id: "u-me", username: "Russ" },
    feed: opts.feed || [],
    followingSet: opts.followingSet || {},
    demoData: opts.demoData || null,
    client: {
      rpc: async (fn, args) => {
        calls.push(["client", fn, args]);
        if (opts.rpcError) return { error: { message: opts.rpcError } };
        return { data: opts.rpcData ? opts.rpcData[fn] : true };
      }
    }
  };
  const hostObj = {
    allGames: () => opts.games || [],
    liveScores: () => opts.liveScores || {},
    myPicks: () => opts.myPicks || [],
    sportLogo: (s) => '<img class="league-logo" alt="' + s + '">',
    sportLabel: (s) => String(s).toUpperCase(),
    mark: (s, a) => '<img class="comm-logo" alt="' + a + '">',
    openTeam: (s, a) => opened.team.push([s, a]),
    openPlayer: (s, t, n) => opened.player.push([s, t, n]),
    openGame: (id) => opened.game.push(id)
  };
  const ctx = {
    console, Intl, Date, Math, Object, Array, Number, String, Boolean, Promise, JSON, Error,
    setTimeout, clearTimeout,
    scrollTo() {},
    fetch: async (url, init) => {
      calls.push(["fetch", url, init && init.body]);
      if (opts.fetchFail) throw new Error("offline");
      return { ok: true, json: async () => (opts.fetchData || {}) };
    },
    document: {
      hidden: false,
      addEventListener(k, fn) { on[k] = fn; },
      getElementById: () => null
    }
  };
  ctx.window = ctx;
  ctx.RussdexCommunity = {
    SUPABASE_URL: "https://fvzbvcfklwkafnlwfqdz.supabase.co",
    openPost: (gid) => opened.post.push(gid),
    _kit: {
      state,
      esc,
      notify: (m) => notes.push(m),
      humanizeError: (m) => String(m || ""),
      host: () => hostObj,
      avatar: (p) => '<span class="av">' + esc(p.username || "") + "</span>",
      badgeIcon: () => "",
      canModerate: () => false,
      fmtRelTime: () => "2m ago",
      fmtLine: (m, s, l) => s + (l != null ? " " + l : ""),
      fmtPrice: (p) => (Number(p) > 0 ? "+" + p : String(p)),
      fmtUnits: (u) => (u >= 0 ? "+" : "") + u.toFixed(1) + "u",
      render() {}
    }
  };
  vm.runInNewContext(read("community.js").split("// End community ranking")[0] + "\n" + cgJs, ctx);
  const tap = (attrs) => {
    on.click({
      stopPropagation() {},
      target: {
        closest: (sel) => {
          if (sel === "[data-cg-team]" && attrs["data-cg-team"]) return { getAttribute: (k) => attrs[k] ?? null };
          if (sel === "[data-cg-player]" && attrs["data-cg-player"]) return { getAttribute: (k) => attrs[k] ?? null };
          if (sel === "[data-cg-act]" && attrs["data-cg-act"]) return { getAttribute: (k) => attrs[k] ?? null };
          return null;
        }
      }
    });
  };
  return { CG: ctx.RussdexCommunityGames, on, calls, notes, opened, tap, state };
}

test("Community games board groups Live / Upcoming / Final, renders date strip, sport logos, split bar, Russdex side and line movement", () => {
  const now = Date.now();
  const liveG = makeGame({ event_id: "1", sport: "nba", start_utc: new Date(now - 3600000).toISOString(), status: "STATUS_IN_PROGRESS" });
  const upG = makeGame({ event_id: "2", sport: "nfl", away: { abbr: "KC", name: "Kansas City Chiefs", short: "Chiefs", record: "14-2" }, home: { abbr: "BUF", name: "Buffalo Bills", short: "Bills", record: "13-3" }, start_utc: new Date(now + 7200000).toISOString() });
  const finG = makeGame({ event_id: "3", sport: "nhl", away: { abbr: "DET", name: "Detroit Red Wings", short: "Red Wings", record: "18-15" }, home: { abbr: "TOR", name: "Toronto Maple Leafs", short: "Maple Leafs", record: "22-11" }, start_utc: new Date(now - 14400000).toISOString(), result: { away_score: 2, home_score: 4, end_type: "REG" } });

  const s = setup({
    demoData: {
      boardGames: [liveG, upG, finG],
      liveScores: { "nba:1": { a: 88, h: 91, state: "in", text: "Q3 4:12" } },
      myGameIds: ["nfl:2"],
      splits: {
        "nba:1": { spread: { total: 5, sides: { MIN: 3, DEN: 2 } } },
        "nfl:2": { spread: { total: 2, sides: { KC: 1, BUF: 1 } } }
      }
    }
  });
  s.CG._state.date = "all";
  const html = s.CG.html();

  assert.match(html, /class="cg-dates"/);
  assert.match(html, /Today/);
  assert.match(html, /Yesterday/);
  assert.match(html, /Tomorrow/);
  assert.match(html, /class="cg-sports"/);
  assert.match(html, /class="league-logo"/);
  assert.match(html, /My games/);
  assert.match(html, /<section class="cg-group live"/);
  assert.match(html, /<section class="cg-group upcoming"/);
  assert.match(html, /<section class="cg-group final"/);
  assert.match(html, /Q3 4:12/);
  assert.match(html, /60%<\/b> MIN/);
  assert.match(html, /Not enough picks yet/);
  assert.match(html, /Russdex: <b>MIN<\/b>/);
  assert.match(html, /Line −5\.5 → −6\.5/);
  assert.match(html, /My pick/);
  assert.doesNotMatch(html, /(paper|bankroll|stake)/i);
});

test("Search, sport filter, and My games filter narrow the board accurately", () => {
  const g1 = makeGame({ event_id: "1", sport: "nba" });
  const g2 = makeGame({ event_id: "2", sport: "nfl", away: { abbr: "BAL", name: "Baltimore Ravens", short: "Ravens" }, home: { abbr: "PIT", name: "Pittsburgh Steelers", short: "Steelers" } });
  const s = setup({
    demoData: { boardGames: [g1, g2], myGameIds: ["nfl:2"] }
  });
  s.CG._state.date = "all";

  s.CG._state.query = "ravens";
  assert.match(s.CG.html(), /Ravens/);
  assert.doesNotMatch(s.CG.html(), /Timberwolves/);

  s.CG._state.query = "";
  s.tap({ "data-cg-act": "toggle-mine" });
  assert.match(s.CG.html(), /Ravens/);
  assert.doesNotMatch(s.CG.html(), /Timberwolves/);

  s.tap({ "data-cg-act": "reset-filters" });
  assert.match(s.CG.html(), /Timberwolves/);
  assert.match(s.CG.html(), /Ravens/);
});

test("Rich game view shows top pickers with records & hot-streak flames, tappable teams/players, chat, and Make a pick", () => {
  const g = makeGame({ event_id: "401910210", sport: "nba" });
  const s = setup({
    demoData: {
      boardGames: [g],
      splits: { "nba:401910210": { spread: { total: 6, sides: { MIN: 4, DEN: 2 } } } },
      leaderboard: {
        all: [
          { user_id: "u2", username: "SharpSam", wins: 18, losses: 9, net_units: 9.4 },
          { user_id: "u1", username: "CasualAl", wins: 6, losses: 8, net_units: -2.1 }
        ]
      },
      streaks: { u2: 5 },
      gameFeeds: {
        "nba:401910210": [
          { id: "p1", user_id: "u1", username: "CasualAl", market: "spread", side: "DEN", line: -6.5, price: -110, book: "FanDuel", units: 1, status: "pending", tails: 0, note: "Home court" },
          { id: "p2", user_id: "u2", username: "SharpSam", market: "spread", side: "MIN", line: 6.5, price: -108, book: "DraftKings", units: 1, status: "pending", tails: 4, note: "Line moved too far" }
        ]
      },
      gameChats: {
        "nba:401910210": {
          open: true,
          messages: [{ id: "m1", user_id: "u2", username: "SharpSam", body: "Wolves cover easy tonight", at: new Date().toISOString() }]
        }
      }
    }
  });

  s.CG.openGame("nba:401910210", false);
  const html = s.CG.html();

  assert.match(html, /Full Russdex analysis/);
  assert.match(html, /\+ Make a pick/);
  assert.match(html, /Line movement/);
  assert.match(html, /Anthony Edwards/);
  assert.match(html, /Nikola Jokic/);
  assert.match(html, /flair-flame hot/);
  assert.match(html, /#1 · 18-9 \(\+9\.4u\)/);
  // Top picker SharpSam should appear before CasualAl
  assert.ok(html.indexOf("SharpSam") < html.indexOf("CasualAl"));
  assert.match(html, /Wolves cover easy tonight/);
  assert.doesNotMatch(html, /(paper|bankroll|stake)/i);

  // Tapping team, player, and Make a pick wires cleanly to host
  s.tap({ "data-cg-team": "1", "data-s": "nba", "data-a": "MIN" });
  s.tap({ "data-cg-player": "1", "data-s": "nba", "data-t": "MIN", "data-n": "Anthony Edwards" });
  s.tap({ "data-cg-act": "make-pick", "data-gid": "nba:401910210" });
  assert.deepEqual(s.opened.team, [["nba", "MIN"]]);
  assert.deepEqual(s.opened.player, [["nba", "MIN", "Anthony Edwards"]]);
  assert.deepEqual(s.opened.post, ["nba:401910210"]);
});

test("community-games.js has no banned words and index.html cache version was bumped", () => {
  assert.doesNotMatch(cgJs, /(paper|bankroll|stake)/i);
  const indexHtml = read("index.html");
  assert.match(indexHtml, /app\.js\?v=r\d+/);
  assert.match(indexHtml, /styles\.css\?v=r\d+/);
});

test("picks vs units split renders on card and detail view, and falls back to picks-only when units missing", () => {
  // DEN has 4 of 6 picks (67%), MIN has 2 of 6 picks (33%),
  // but MIN has 6.5u of 12.5u (52%) vs DEN 6u of 12.5u (48%) -> Picks 67% / Units 48%
  const gWithUnits = makeGame({ event_id: "5001" });
  const gNoUnits = makeGame({ event_id: "5002", away: { abbr: "BOS", name: "Boston Celtics", short: "Celtics" }, home: { abbr: "NYK", name: "New York Knicks", short: "Knicks" } });
  const gTooFew = makeGame({ event_id: "5003", away: { abbr: "MIA", name: "Miami Heat", short: "Heat" }, home: { abbr: "ORL", name: "Orlando Magic", short: "Magic" } });

  const s = setup({
    demoData: {
      boardGames: [gWithUnits, gNoUnits, gTooFew],
      splits: {
        "nba:5001": { spread: { total: 6, sides: { DEN: 4, MIN: 2 } } },
        "nba:5002": { spread: { total: 5, sides: { BOS: 3, NYK: 2 } } },
        "nba:5003": { spread: { total: 2, sides: { MIA: 2 } } }
      },
      gameFeeds: {
        "nba:5001": [
          { id: "p1", user_id: "u1", username: "A1", market: "spread", side: "DEN", line: -6.5, price: -110, units: 1.5, status: "pending" },
          { id: "p2", user_id: "u2", username: "A2", market: "spread", side: "DEN", line: -6.5, price: -110, units: 1.5, status: "pending" },
          { id: "p3", user_id: "u3", username: "A3", market: "spread", side: "DEN", line: -6.5, price: -110, units: 1.5, status: "pending" },
          { id: "p4", user_id: "u4", username: "A4", market: "spread", side: "DEN", line: -6.5, price: -110, units: 1.5, status: "pending" },
          { id: "p5", user_id: "u5", username: "B1", market: "spread", side: "MIN", line: 6.5, price: -108, units: 3.5, status: "pending" },
          { id: "p6", user_id: "u6", username: "B2", market: "spread", side: "MIN", line: 6.5, price: -108, units: 3.0, status: "pending" }
        ]
      }
    }
  });

  const boardHtml = s.CG.html();
  assert.match(boardHtml, /Picks 67% \/ Units 48%/);
  assert.match(boardHtml, /33% \/ 52%/);
  // BOS/NYK has >=3 picks but no units data -> picks only, no Units label for BOS
  assert.match(boardHtml, /60%<\/b> BOS/);
  assert.doesNotMatch(boardHtml, /BOS<\/b> <small>Picks/);
  // MIA/ORL has <3 picks -> hidden
  assert.match(boardHtml, /Not enough picks yet/);

  s.CG.openGame("nba:5001", false);
  const detailHtml = s.CG.html();
  assert.match(detailHtml, /<em class="cg-split-kind">Picks<\/em> <b>67%<\/b> DEN/);
  assert.match(detailHtml, /<em class="cg-split-kind">Units<\/em> <b>48%<\/b> DEN <small>\(6u\)<\/small>/);
  assert.match(detailHtml, /\(6\.5u\) <\/small>MIN <b>52%<\/b>/);
  assert.doesNotMatch(detailHtml, /\b(paper|bankroll|stake)\b/i);
});

test("reverse line move tag shows only when >=60% crowd (min 3) and line moves opposite way", () => {
  // Home DEN has 70% of picks, but spread_open -6.5 -> spread_now -4.5 (delta +2.0, moved toward away MIN) => RLM!
  const gRlmSpread = makeGame({
    event_id: "6001",
    movement: { spread_open: -6.5, spread_now: -4.5, total_open: 229.5, total_now: 229.5 }
  });
  // Home DEN has 70% of picks, and spread_open -4.5 -> spread_now -6.5 (delta -2.0, moved WITH crowd toward DEN) => NOT RLM
  const gWithCrowd = makeGame({
    event_id: "6002",
    movement: { spread_open: -4.5, spread_now: -6.5, total_open: 229.5, total_now: 229.5 }
  });
  // Only 55% majority => NOT RLM
  const gCloseSplit = makeGame({
    event_id: "6003",
    movement: { spread_open: -6.5, spread_now: -4.5 }
  });
  // Total: 67% on Over, but total moved down 231.5 -> 228.5 => RLM on total!
  const gRlmTotal = makeGame({
    event_id: "6004",
    movement: { spread_open: -4.5, spread_now: -4.5, total_open: 231.5, total_now: 228.5 }
  });

  const s = setup({
    demoData: {
      boardGames: [gRlmSpread, gWithCrowd, gCloseSplit, gRlmTotal],
      splits: {
        "nba:6001": { spread: { total: 10, sides: { DEN: 7, MIN: 3 } } },
        "nba:6002": { spread: { total: 10, sides: { DEN: 7, MIN: 3 } } },
        "nba:6003": { spread: { total: 20, sides: { DEN: 11, MIN: 9 } } },
        "nba:6004": { total: { total: 6, sides: { over: 4, under: 2 } } }
      }
    }
  });

  const rlm1 = s.CG._helpers.reverseLineMoveInfo(gRlmSpread, "spread");
  assert.ok(rlm1);
  assert.equal(rlm1.label, "Line moving vs crowd");
  assert.equal(rlm1.movedToward, "MIN");

  assert.equal(s.CG._helpers.reverseLineMoveInfo(gWithCrowd, "spread"), null);
  assert.equal(s.CG._helpers.reverseLineMoveInfo(gCloseSplit, "spread"), null);

  const rlmTot = s.CG._helpers.reverseLineMoveInfo(gRlmTotal, "total");
  assert.ok(rlmTot);
  assert.equal(rlmTot.movedToward, "Under");

  const boardHtml = s.CG.html();
  const rlmMatches = boardHtml.match(/Line moving vs crowd/g) || [];
  assert.equal(rlmMatches.length, 2); // gRlmSpread + gRlmTotal

  s.CG.openGame("nba:6001", false);
  const detailHtml = s.CG.html();
  assert.match(detailHtml, /Line moving vs crowd/);
  assert.match(detailHtml, /70% of picks on DEN, line moved toward MIN/);
});

test("following picks appear on game card and detail view when signed in, and hide quietly when signed out", () => {
  const g = makeGame({ event_id: "7001" });
  const sharedDemo = {
    boardGames: [g],
    splits: { "nba:7001": { spread: { total: 4, sides: { MIN: 3, DEN: 1 } } } },
    gameFeeds: {
      "nba:7001": [
        { id: "fp1", user_id: "u-friend-1", username: "SharpSam", market: "spread", side: "MIN", line: 6.5, price: -108, units: 2, status: "pending", note: "Love the dog" },
        { id: "fp2", user_id: "u-friend-2", username: "HoopsKim", market: "total", side: "under", line: 229.5, price: -110, units: 1, status: "pending" },
        { id: "fp3", user_id: "u-stranger", username: "RandomJoe", market: "spread", side: "DEN", line: -6.5, price: -110, units: 1, status: "pending" }
      ]
    }
  };

  // Signed in following SharpSam & HoopsKim
  const sIn = setup({
    signedIn: true,
    followingSet: { "u-friend-1": true, "u-friend-2": true },
    demoData: sharedDemo
  });
  const cardIn = sIn.CG.html();
  assert.match(cardIn, /cg-fol-strip/);
  assert.match(cardIn, /2 following/);

  sIn.CG.openGame("nba:7001", false);
  const detailIn = sIn.CG.html();
  assert.match(detailIn, /People you follow/);
  assert.match(detailIn, /SharpSam/);
  assert.match(detailIn, /HoopsKim/);

  // Signed out -> hidden quietly
  const sOut = setup({
    signedIn: false,
    followingSet: { "u-friend-1": true },
    demoData: sharedDemo
  });
  assert.doesNotMatch(sOut.CG.html(), /cg-fol-strip/);
  sOut.CG.openGame("nba:7001", false);
  assert.doesNotMatch(sOut.CG.html(), /People you follow/);
});

test("Community game view shows market-specific Russdex projection on Spread, Total, and Moneyline tabs, and honest fallback when missing", () => {
  const g = makeGame({
    event_id: "8001",
    away: { abbr: "CLEM", name: "Clemson Tigers", short: "Clemson", record: "7-5" },
    home: { abbr: "SC", name: "South Carolina Gamecocks", short: "South Carolina", record: "9-3" },
    proj: { margin_home: 13.7, total: 49.2, home_win_prob: 0.88 },
    markets: [
      { market: "spread", side_labels: { a: "CLEM", b: "SC" }, consensus: { line: -14 }, model: { prob_a: 0.52, prob_b: 0.48 } },
      { market: "total", side_labels: { a: "over", b: "under" }, consensus: { line: 47.5 }, model: { line: 49.2, prob_a: 0.45, prob_b: 0.55 } },
      { market: "moneyline", side_labels: { a: "CLEM", b: "SC" }, consensus: { fair_prob_a: 0.15, fair_prob_b: 0.85 }, model: { prob_a: 0.12, prob_b: 0.88 } }
    ]
  });
  const s = setup({
    demoData: {
      boardGames: [g],
      splits: { "nba:8001": { spread: { total: 5, sides: { SC: 4, CLEM: 1 } } } }
    }
  });

  // Spread tab
  s.CG.openGame("nba:8001", false);
  const spreadHtml = s.CG.html();
  assert.match(spreadHtml, /<small>Russdex proj<\/small><b>SC by 13\.7<\/b>/);
  assert.match(spreadHtml, /<small>Books<\/small><b[^>]*>SC −14<\/b>/);
  assert.match(spreadHtml, /class="cg-differs"/);

  // Switch to Total tab: must show Total 49.2 and Over, NOT spread margin "SC by 13.7"
  s.tap({ "data-cg-act": "market", "data-gid": "nba:8001", "data-k": "total" });
  const totalHtml = s.CG.html();
  assert.match(totalHtml, /<small>Russdex side<\/small><b>Over<\/b>/);
  assert.match(totalHtml, /<small>Books<\/small><b[^>]*>O\/U 47\.5<\/b>/);
  assert.match(totalHtml, /<small>Russdex proj<\/small><b>Total 49\.2<\/b>/);
  assert.doesNotMatch(totalHtml, /SC by 13\.7/);

  // Switch to Moneyline tab: must show SC 88% (win prob), NOT spread margin "SC by 13.7"
  s.tap({ "data-cg-act": "market", "data-gid": "nba:8001", "data-k": "moneyline" });
  const mlHtml = s.CG.html();
  assert.match(mlHtml, /<small>Russdex side<\/small><b>SC<\/b>/);
  assert.match(mlHtml, /<small>Books<\/small><b[^>]*>SC 85%<\/b>/);
  assert.match(mlHtml, /<small>Russdex proj<\/small><b>SC 88%<\/b>/);
  assert.doesNotMatch(mlHtml, /SC by 13\.7/);

  // Missing market projection falls back honestly instead of showing spread
  const gPartial = makeGame({
    event_id: "8002",
    proj: { margin_home: 7.5 },
    markets: [
      { market: "spread", side_labels: { a: "DEN", b: "MIN" }, consensus: { line: -6.5 }, model: { prob_a: 0.45, prob_b: 0.55 } },
      { market: "total", side_labels: { a: "over", b: "under" }, consensus: { line: 228.5 }, model: {} },
      { market: "moneyline", side_labels: { a: "DEN", b: "MIN" }, consensus: { fair_prob_a: 0.60, fair_prob_b: 0.40 }, model: {} }
    ]
  });
  const s2 = setup({ demoData: { boardGames: [gPartial], splits: {} } });
  s2.CG.openGame("nba:8002", false);
  s2.tap({ "data-cg-act": "market", "data-gid": "nba:8002", "data-k": "total" });
  const missingTot = s2.CG.html();
  assert.match(missingTot, /No Russdex number for this market/);
  assert.doesNotMatch(missingTot, /MIN by 7\.5/);

  s2.tap({ "data-cg-act": "market", "data-gid": "nba:8002", "data-k": "moneyline" });
  const missingMl = s2.CG.html();
  assert.match(missingMl, /No Russdex number for this market/);
  assert.doesNotMatch(missingMl, /MIN by 7\.5/);
});
