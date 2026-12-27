"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const vm = require("node:vm");
const fs = require("node:fs");
const path = require("node:path");

const root = path.join(__dirname, "..");
const appSource = fs.readFileSync(path.join(root, "app.js"), "utf8");
const indexHtml = fs.readFileSync(path.join(root, "index.html"), "utf8");
const manifestJson = fs.readFileSync(path.join(root, "manifest.json"), "utf8");

function makeEnv() {
  const appEl = { innerHTML: "" };
  const updatedEl = { textContent: "" };
  const document = {
    readyState: "complete",
    hidden: false,
    activeElement: null,
    querySelector: (s) => ({ "#app": appEl, "#updated": updatedEl })[s] || null,
    querySelectorAll: () => [],
    getElementById: () => null,
    addEventListener() {},
  };
  const sandbox = {
    document,
    window: { scrollY: 0, pageYOffset: 0, scrollTo() {}, addEventListener() {} },
    location: { origin: "https://russthebus417.github.io", pathname: "/sports-projections-model/", hash: "#slate", replace() {} },
    history: { scrollRestoration: "auto", state: null, pushState() {}, replaceState() {}, back() {} },
    localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
    sessionStorage: { getItem: () => null, setItem() {}, removeItem() {} },
    console,
    setTimeout: () => 0,
    clearTimeout() {},
    setInterval: () => 0,
    clearInterval() {},
    Intl, Date, Math, JSON, Number, String, Array, Object, RegExp, Error, Promise, Map, Set,
    encodeURIComponent, decodeURIComponent, parseFloat, parseInt, isFinite, isNaN,
    fetch: async () => ({ ok: false, status: 404 }),
  };
  sandbox.globalThis = sandbox;
  const idx = appSource.lastIndexOf("})();");
  const hook = appSource.slice(0, idx) +
    "globalThis.__b3 = { state, renderSoccerClub, renderPlayer, plays, playCountFor }; })();";
  vm.runInNewContext(hook, sandbox);
  return sandbox.__b3;
}

test("Item 10: Soccer club page renders recent form, next fixture fallback, and MLS offseason message", () => {
  const b3 = makeEnv();
  b3.state.data = { meta: { generated_at_et: "2026-12-27T15:00:00Z", sports: ["soccer"] }, slate: [], recent: [] };
  b3.state.teams = {
    sports: {
      soccer: {
        teams: [
          { abbr: "ARS", name: "Arsenal", short: "Arsenal", league_code: "EPL", league_name: "English Premier League", record: "12-4-2", rank: 2, gp: 18, gf: 38, ga: 14, gd: 24, pts: 40, ppg: 2.22 },
          { abbr: "MIA", name: "Inter Miami CF", short: "Inter Miami", league_code: "MLS", league_name: "Major League Soccer", record: "20-6-8", rank: 1, gp: 34, gf: 70, ga: 45, gd: 25, pts: 66, ppg: 1.94 },
        ],
      },
    },
  };
  b3.state.teamFiles.soccer = {
    at: Date.now(),
    data: {
      teams: {
        ARS: {
          abbr: "ARS", name: "Arsenal", league_code: "EPL", league_name: "English Premier League",
          form: "WWDLW",
          next: { date: "2026-12-30T20:00:00Z", time_valid: true, home: 1, opp_abbr: "AVL", opp_name: "Aston Villa", league_code: "EPL", venue: "Emirates Stadium" },
          games: [
            ["2026-12-01", "CHE", 1, 2, 0, "EPL"],
            ["2026-12-06", "NEW", 0, 1, 1, "EPL"],
            ["2026-12-12", "TOT", 1, 3, 1, "EPL"],
            ["2026-12-17", "LIV", 0, 1, 2, "EPL"],
            ["2026-12-22", "MAN", 1, 3, 2, "EPL"],
          ],
        },
        MIA: {
          abbr: "MIA", name: "Inter Miami CF", league_code: "MLS", league_name: "Major League Soccer",
          form: "",
          next: null,
          games: [],
        },
      },
    },
  };

  const arsHtml = b3.renderSoccerClub("ARS");
  assert.match(arsHtml, /Recent form/);
  assert.match(arsHtml, /Last 5: 3W–1D–1L/);
  assert.match(arsHtml, /Next fixture/);
  assert.match(arsHtml, /vs Aston Villa/);
  assert.match(arsHtml, /Emirates Stadium/);
  assert.match(arsHtml, /Recent matches/);
  assert.doesNotMatch(arsHtml, /\b(paper|bankroll|stake)\b/i);

  const miaHtml = b3.renderSoccerClub("MIA");
  assert.match(miaHtml, /Next fixture/);
  assert.ok(miaHtml.includes("No fixture scheduled."));
});

test("Item 11: Player game log renders dates, opponents, and scores while keeping fallback for older files", () => {
  const b3 = makeEnv();
  b3.state.data = { meta: { generated_at_et: "2026-12-27T15:00:00Z", sports: ["nba"] }, slate: [], recent: [] };
  b3.state.teamFiles.nba = {
    at: Date.now(),
    data: {
      teams: {
        ATL: {
          games: [],
          players: [
            {
              name: "Jalen Johnson", pos: "F", gp: 25, last: "2026-12-12",
              stats: { pts: [20.5, [18, 24, 22]] },
              games: [
                ["2026-12-08", "BOS", 1, "ATL", 112, 108, "g1"],
                ["2026-12-10", "MIA", 0, "ATL", 99, 105, "g2"],
                ["2026-12-12", "POR", 0, "ATL", 121, 114, "g3"],
              ],
            },
            {
              name: "Legacy Player", pos: "G", gp: 10, last: "2026-12-10",
              stats: { pts: [15.0, [14, 16]] },
            },
          ],
        },
      },
    },
  };

  b3.state.player = { sport: "nba", team: "ATL", slug: "jalen-johnson", name: "Jalen Johnson" };
  const html = b3.renderPlayer();
  assert.ok(html.includes("<th>Date</th><th>Opponent</th><th>Result</th>"));
  assert.match(html, /Dec 12/);
  assert.match(html, /@ POR/);
  assert.match(html, /121–114/);
  assert.match(html, /vs BOS/);
  assert.doesNotMatch(html, /without dates or opponents/);
  assert.doesNotMatch(html, /\b(paper|bankroll|stake)\b/i);

  // Older file without games array keeps fallback
  b3.state.player = { sport: "nba", team: "ATL", slug: "legacy-player", name: "Legacy Player" };
  const legacyHtml = b3.renderPlayer();
  assert.ok(legacyHtml.includes("<th>Game</th>"));
  assert.match(legacyHtml, /Latest/);
  assert.match(legacyHtml, /1 game before/);
});

test("Item 15: Cache key bumped to site-ux-3, preconnect added, and plays() is memoized", () => {
  assert.ok(indexHtml.includes("styles.css?v=site-ux-3"));
  assert.ok(indexHtml.includes("app.js?v=site-ux-3"));
  assert.ok(indexHtml.includes('rel="preconnect" href="https://raw.githubusercontent.com"'));
  assert.ok(manifestJson.includes("icon-192.png?v=site-ux-3"));

  const b3 = makeEnv();
  b3.state.data = { meta: { generated_at_et: "2026-12-27T15:00:00Z", sports: ["nba"] }, slate: [], recent: [] };
  const first = b3.plays("all");
  const second = b3.plays("all");
  assert.equal(first, second, "plays('all') returns cached array for the same snapshot");
});
