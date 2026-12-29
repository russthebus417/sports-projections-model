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
    feed: [],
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
  vm.runInNewContext(cgJs, ctx);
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
  assert.match(indexHtml, /app\.js\?v=r1229143500/);
  assert.match(indexHtml, /styles\.css\?v=r1229143500/);
});
