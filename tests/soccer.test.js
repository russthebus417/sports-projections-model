const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");
// The sample games have real dates, so the clock stands still before they start.
const Date = require("./fixed-clock")("2026-12-28T17:00:00Z");

function loadApp() {
  const src = fs.readFileSync(path.join(__dirname, "..", "app.js"), "utf8");
  const errors = [];
  const sandbox = {
    document: { readyState: "loading", addEventListener() {} },
    console: { ...console, error: (...a) => errors.push(a) },
    Date, Intl, Math,
  };
  vm.runInNewContext(
    src.replace(
      /\}\)\(\)\;\s*$/,
      "globalThis.test={state,windyUnder,SPORTS,sportStyle,unitOf,matchupName,renderSlate,board,analyzer,renderStats,renderSoccerClub,rcData,rcStats,rcBins,rcWeightData,resultsDashboard,gradeGame,behindNews,howBlock,headsUp,matchupDiscrepancies,earlyCollege,earlyTotal,scoreHero,versusBlock,gameDetail,gameSetting,asideRecord,ledger,playLog,strengthRecord,newStarters,laterCard,slateUpcoming,soccerLeagueStrip};})();"
    ),
    sandbox
  );
  return { t: sandbox.test, errors };
}

function sampleSoccerMatch(completed = false, leagueCode = "EPL", id = "700101", draw = false) {
  const start = completed ? "2026-12-26T12:30:00Z" : "2026-12-29T19:30:00Z";
  const cap = completed ? "2026-12-26T10:00:00Z" : "2026-12-26T18:00:00Z";
  return {
    sport: "soccer",
    event_id: id,
    snapshot_captured_at: cap,
    start_utc: start,
    start_time_et: completed ? "Sat Dec 26 7:30 AM ET" : "Tue Dec 29 2:30 PM ET",
    status: completed ? "Final" : "Scheduled",
    total_probability_order: "over_under",
    model_weight: { spread: 0.15, total: 0.15, moneyline: 0.15 },
    away: {
      abbr: "MUN",
      name: "Manchester United",
      short_name: "Man Utd",
      logo: "https://a.espncdn.com/i/teamlogos/soccer/500/360.png",
      record: "8-4-6",
      rank: 7,
      points: 28,
      gp: 18,
      gf: 24,
      ga: 22,
      gd: 2,
      ppg: 1.56,
    },
    home: {
      abbr: "ARS",
      name: "Arsenal",
      short_name: "Arsenal",
      logo: "https://a.espncdn.com/i/teamlogos/soccer/500/359.png",
      record: "13-3-2",
      rank: 1,
      points: 42,
      gp: 18,
      gf: 38,
      ga: 14,
      gd: 24,
      ppg: 2.33,
    },
    soccer: {
      league: leagueCode === "EPL" ? "eng.1" : "esp.1",
      league_code: leagueCode,
      league_name: leagueCode === "EPL" ? "Premier League" : "La Liga",
      venue: "Emirates Stadium",
      broadcast: "NBC",
    },
    proj: {
      home_score: 1.82,
      away_score: 0.94,
      margin_home: 0.88,
      total: 2.76,
      home_win_prob: 0.562,
      draw_prob: 0.244,
      away_win_prob: 0.194,
    },
    result: completed
      ? draw
        ? { home_score: 1, away_score: 1, winner_side: "draw" }
        : { home_score: 2, away_score: 1, winner_side: "home" }
      : null,
    markets: [
      {
        market: "moneyline",
        three_way: true,
        side_labels: { a: "MUN", d: "DRAW", b: "ARS" },
        model: { line: null, prob_a: 0.194, prob_draw: 0.244, prob_b: 0.562, proj_value: 0.562 },
        consensus: { line: null, fair_prob_a: 0.22, fair_prob_draw: 0.26, fair_prob_b: 0.52, n_books: 2, books: ["DraftKings", "FanDuel"] },
        best: [
          { side: "MUN", book: "draftkings", book_display: "DraftKings", line: null, price: 320 },
          { side: "DRAW", book: "draftkings", book_display: "DraftKings", line: null, price: 265 },
          { side: "ARS", book: "fanduel", book_display: "FanDuel", line: null, price: -125 },
        ],
        books: [{ book: "DraftKings", a: { line: null, price: 320 }, d: { line: null, price: 265 }, b: { line: null, price: -125 }, stale: false }],
      },
      {
        market: "total",
        total_probability_order: "over_under",
        side_labels: { a: "over", b: "under" },
        model: { line: 2.76, prob_a: 0.54, prob_b: 0.46, proj_value: 2.76 },
        consensus: { line: 2.5, fair_prob_a: 0.52, fair_prob_b: 0.48, n_books: 2, books: ["DraftKings", "FanDuel"] },
        best: [
          { side: "over", book: "draftkings", book_display: "DraftKings", line: 2.5, price: -115 },
          { side: "under", book: "fanduel", book_display: "FanDuel", line: 2.5, price: -105 },
        ],
        books: [{ book: "DraftKings", a: { line: 2.5, price: -115 }, b: { line: 2.5, price: -105 }, stale: false }],
      },
      {
        market: "spread",
        side_labels: { a: "MUN", b: "ARS" },
        model: { line: -0.88, prob_a: 0.44, prob_b: 0.56, proj_value: 0.88 },
        consensus: { line: -0.5, fair_prob_a: 0.47, fair_prob_b: 0.53, n_books: 2, books: ["DraftKings", "FanDuel"] },
        best: [
          { side: "MUN", book: "draftkings", book_display: "DraftKings", line: 0.5, price: 100 },
          { side: "ARS", book: "fanduel", book_display: "FanDuel", line: -0.5, price: -120 },
        ],
        books: [{ book: "DraftKings", a: { line: 0.5, price: 100 }, b: { line: -0.5, price: -120 }, stale: false }],
      },
    ],
    drivers: ["Dixon-Coles xG model projects Man Utd 0.94 – Arsenal 1.82 (2.76 total goals)."],
  };
}

const { t, errors } = loadApp();

test("Soccer is registered with cool neutral badge color and goals unit", () => {
  assert.ok(t.SPORTS.includes("soccer"));
  const [label, color] = t.sportStyle("soccer");
  assert.equal(label, "SOCCER");
  assert.equal(color, "#335c81");
  assert.equal(t.unitOf("soccer"), "goals");
});

test("Soccer fixture card renders club crests, league pill, 3-way prob bar, and league filter", () => {
  const epl = sampleSoccerMatch(false, "EPL", "700101");
  const laliga = sampleSoccerMatch(false, "La Liga", "700102");
  t.state.data = { meta: { sports: ["soccer"] }, slate: [epl, laliga], recent: [] };
  t.state.sport = "soccer";
  t.state.soccerLeague = "all";

  t.state.slateDay = new Intl.DateTimeFormat("en-CA", { timeZone: "America/New_York", year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date(epl.start_utc));
  const slateHtml = t.renderSlate();
  t.state.slateDay = "";
  assert.ok(slateHtml.includes("All Leagues (2)"));
  assert.ok(slateHtml.includes("EPL (1)"));
  assert.ok(slateHtml.includes("La Liga (1)"));
  // The list now spells out Russdex vs the books (projected score, goals, 3-way result) instead of the Russdex-only probability bar.
  assert.ok(slateHtml.includes("<small>projected</small>"));
  assert.ok(slateHtml.includes('<span>Draw</span>'));
  assert.ok(slateHtml.includes("359.png"));
  assert.match(slateHtml, /<b class="gc-rx"><small>Draw<\/small>\d+%<\/b>/);
  assert.ok(slateHtml.includes('<span class="gc-k">Goals</span>'));
  assert.ok(!/\b(paper|bankroll|stake)\b/i.test(slateHtml));

  // Filter to EPL only
  t.state.soccerLeague = "EPL";
t.state.slateDay = new Intl.DateTimeFormat("en-CA", { timeZone: "America/New_York", year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date(epl.start_utc));
  const eplOnly = t.renderSlate();
  assert.ok(eplOnly.includes('data-game="soccer:700101"'));
  assert.ok(!eplOnly.includes('data-game="soccer:700102"'));
  t.state.soccerLeague = "all";
});

test("Soccer Deep Dive renders 3-way Model vs Books table and club form comparison", () => {
  const m = sampleSoccerMatch(false, "EPL", "700101");
  t.state.data = { meta: { sports: ["soccer"] }, slate: [m], recent: [] };
  const tab = (k) => { t.state.gameTab["soccer:700101"] = k; return t.gameDetail(m, false, false); }, html = tab("main") + tab("stats"); t.state.gameTab = {};
  assert.ok(html.includes("Win, draw or loss"));
  assert.ok(html.includes("Projected goals"));
  assert.ok(html.includes("Season so far"));
  assert.ok(html.includes("DraftKings"));
  assert.ok(html.includes("+265"));
  assert.ok(!/\b(paper|bankroll|stake)\b/i.test(html));
});

test("Soccer Club Profile page and Stats table render cleanly", () => {
  const m = sampleSoccerMatch(false, "EPL", "700101");
  t.state.data = { meta: { sports: ["soccer"] }, slate: [m], recent: [] };
  t.state.teams = {
    sports: {
      soccer: {
        teams: [
          { abbr: "ARS", name: "Arsenal", short: "Arsenal", logo: m.home.logo, league_code: "EPL", league_name: "Premier League", record: "13-3-2", rank: 1, gp: 18, w: 13, d: 3, l: 2, gf: 38, ga: 14, gd: 24, pts: 42, ppg: 2.33 },
        ],
      },
    },
  };
  t.state.teamFiles = {
    soccer: {
      data: {
        teams: {
          ARS: { ...m.home, league_code: "EPL", league_name: "Premier League", games: [["2026-12-20", "CHE", 1, 2, 0, "EPL"]] },
        },
      },
    },
  };
  t.state.teamSport = "soccer";

  const statsHtml = t.renderStats();
  assert.ok(statsHtml.includes("Soccer clubs"));
  assert.ok(statsHtml.includes("Arsenal"));
  assert.ok(statsHtml.includes("EPL"));

  const clubHtml = t.renderSoccerClub("ARS");
  assert.ok(clubHtml.includes("Premier League"));
  assert.ok(clubHtml.includes("#1 in table"));
  assert.ok(clubHtml.includes("Next fixture"));
  assert.ok(clubHtml.includes("Recent matches"));
  assert.ok(!/\b(paper|bankroll|stake)\b/i.test(clubHtml));
});

test("Soccer Results grades draws cleanly in win, total, and margin", () => {
  const drawMatch = sampleSoccerMatch(true, "EPL", "700199", true);
  t.state.data = { meta: { sports: ["soccer"] }, slate: [], recent: [drawMatch] };
  const d = t.rcData("soccer");
  const markets = d.rows.map((r) => r.m).sort();
  assert.deepEqual(Array.from(markets), ["margin", "total", "win"]);
  const winRow = d.rows.find((r) => r.m === "win");
  assert.equal(winRow.actual, 1);
  assert.ok(Math.abs(winRow.em - 50*(.562**2 + (.244-1)**2 + .194**2)) < 1e-9);
  assert.ok(Math.abs(winRow.eb - 50*(.52**2 + (.26-1)**2 + .22**2)) < 1e-9);
  const stats = t.rcStats([winRow]);
  assert.equal(stats.modelHits, 0); assert.equal(stats.marketHits, 0);
  assert.match(t.resultsDashboard("soccer"), /<b>Draw<\/b>/);
  assert.doesNotMatch(t.resultsDashboard("soccer"), /MUN won|ARS won/);
  const bins = t.rcBins([winRow], "model", 1);
  assert.equal(bins[1].y, 1);
  assert.ok(Math.abs(winRow.blend.reduce((a,b)=>a+b,0)-1)<1e-9);
  const totRow = d.rows.find((r) => r.m === "total");
  assert.equal(totRow.actual, 2);
  assert.equal(errors.length, 0);
});

test("soccer winner picks are three-way and draws count", () => {
  const { t } = loadApp(), g = { sport: "soccer", event_id: "1", home: { abbr: "HOM" }, away: { abbr: "AWY" }, proj: {}, result: { home_score: 1, away_score: 1 },
    markets: [{ market: "moneyline", model: { prob_a: .3, prob_draw: .25, prob_b: .45 }, consensus: { fair_prob_a: .5, fair_prob_draw: .25, fair_prob_b: .25 } }] };
  const win = () => t.gradeGame(g).rows.find((r) => r.k === "win");
  assert.match(win().said, /^HOM 45%/); assert.match(win().line, /^AWY 50%/); assert.equal(win().result, "Draw"); assert.equal(win().hit, false);
  g.result = { home_score: 2, away_score: 1 }; assert.equal(win().hit, true);
  g.markets[0].model = { prob_a: null, prob_draw: null, prob_b: null }; assert.equal(win().hit, null);
});

test("later soccer matches wait in their own tab, and a line that ran past our number is flagged", () => {
  const { t } = loadApp(), at = (h) => new Date(Date.now() + h * 36e5).toISOString(), m = (id, h) => ({ sport: "soccer", event_id: id, start_utc: at(h), home: { abbr: "H" }, away: { abbr: "A" }, markets: [] });
  t.state.data = { meta: {}, slate: [m("later", 72)] }; t.state.sport = "all"; t.state.scope = "all";
  assert.equal(t.slateUpcoming().length, 0); t.state.sport = "soccer"; assert.equal(t.slateUpcoming().length, 1);
  const nfl = (margin) => ({ sport: "nfl", proj: { margin_home: margin }, movement: { spread_open: 6.5 }, markets: [{ market: "spread", consensus: { line: -2.5 } }] });
  assert.match(t.headsUp(nfl(-3.4)), /may be missing something.*moved 9 points/); assert.equal(t.headsUp(nfl(1.5)), "");
  assert.equal(t.behindNews(nfl(-3.4)), true); assert.equal(t.behindNews(nfl(1.5)), false); assert.equal(t.behindNews(nfl(6)), false);
});

test("College games in bad weather say how much we took off, or that we couldn't", () => {
  const { t } = loadApp(), bowl = (weather, more) => Object.assign({ sport: "ncaaf", event_id: "b", start_utc: new Date(Date.now() + 36e5).toISOString(), away: { abbr: "AAA" }, home: { abbr: "BBB" }, markets: [], proj: {}, football_challenger: { weather: Object.assign({ status: "outdoor", roof: "open", wind_speed_10m: 5, wind_gusts_10m: 9, precipitation: 0, snowfall: 0 }, weather) } }, more);
  assert.match(t.headsUp(bowl({ wind_speed_10m: 22.6, wind_gusts_10m: 54.1, precipitation: 0.043 })), /Bad weather: 23 mph wind, gusts to 54, rain\..*doesn't count weather/);
  assert.match(t.headsUp(bowl({ wind_speed_10m: 22.6 }, { football_inputs: { baseline_weather_delta: -2.6 } })), /23 mph wind.*We took 2\.6 points off our total/);
  assert.match(t.headsUp(bowl({ snowfall: 0.3 })), /Bad weather: snow\./);
  assert.equal(t.headsUp(bowl({})), "");
  assert.equal(t.headsUp(bowl({ wind_speed_10m: 30 }, { sport: "nfl" })), "");      // the NFL total already counts it
  assert.equal(t.headsUp(bowl({ status: "indoor", wind_speed_10m: 30 })), "");
});

test("a switched quarterback says who, and how far our number moved", () => {
  const { t } = loadApp(), g = (d) => ({ sport: "nfl", home: { abbr: "ATL" }, away: { abbr: "TB" }, proj: { margin_home: -0.31 }, markets: [], drivers: [d] });
  t.state.data = { meta: {}, slate: [] };
  assert.equal(t.newStarters(g("ATL QB Daniel Jones expected to start, going by sportsbooks' player lines (-0.5 points)"))[0].text, "We switched to Daniel Jones at quarterback for ATL, because sportsbooks expect him to start. That moves our number 0.5 points toward TB, to TB by 0.3.");
  assert.equal(t.newStarters(g("NE QB Tommy DeVito (Questionable: -1.2pts)")).length, 0);
});

test("records that aren't plays are shown with the reason, and count in the full total", () => {
  const { t } = loadApp();
  t.state.data = { meta: {}, slate: [], price_watch: { aside: { by_kind: { "price:soccer": { w: 1, l: 3, p: 0, units: -1.6, open: 2, why: "untested" } }, latest: [{ sport: "soccer", kind: "price", why: "untested", matchup: "CHE @ COV", market: "total", side: "under", line: 2.5, price: 162, book: "Caesars", status: "L", start_utc: "2026-12-27T14:00:00Z" }] } } };
  t.state.propResults = { record: { w: 15, l: 15, p: 0, units: .35 }, held_record: { "nba:pts": { w: 2, l: 8, p: 0, units: -6 } } };
  const flat = t.asideRecord("all", { w: 10, l: 5, p: 0, units: 4 }).replace(/<[^>]+>/g, "|").replace(/\|+/g, "|");
  assert.match(flat, /top picks at game time\|.*?\|15-15\|\+1\.2%/); assert.match(flat, /NBA points\|Paused for losing to the closing price\|2-8\|-60\.0%/);
  assert.match(flat, /Soccer better prices\|Never tested, so not shown as plays, 2 waiting\|1-3\|-40\.0%/); assert.match(flat, /Plays plus everything tracked\|13-16\|/);
  const log = t.ledger("all"); assert.equal(log.length, 1); assert.match(t.playLog(log), /Not a play, untested/); assert.doesNotMatch(t.strengthRecord("all", log), /0-1/);
});

test("the breakdown adds up to our line, and never explains a different one", () => {
  const { t } = loadApp(), g = { sport: "nfl", home: { abbr: "ATL", record: "5-9" }, away: { abbr: "TB", record: "7-7" }, proj: { margin_home: -2.91 }, markets: [{ market: "spread", consensus: { line: 3.5 } }],
    how: { margin_home: -2.91, pieces: [["qb", -3.5], ["home", 1.9], ["team", -1.27], ["missing", 0.04], ["other", -0.08]], notes: { qb: { home: ["Daniel Jones"], away: ["Baker <b>Mayfield"] } } } };
  const flat = t.howBlock(g).replace(/<[^>]+>/g, "|").replace(/\|+/g, "|");
  const row = (name) => t.howBlock(g).split("<li ").filter((x) => x.includes("<b>" + name))[0], side = (name) => row(name).split('class="how-side">').map((x) => /\+[\d.]+/.exec(x.split("how-what")[0]));
  assert.match(row("Quarterbacks"), /to-away.*◀.*TB <\/span>\+3\.5.*Baker &lt;b&gt;Mayfield against Daniel Jones\./); assert.match(row("Home field"), /to-home.*ATL <\/span>\+1\.9<i[^>]*>▶/); assert.match(row("Results this season"), /TB are 7-7, ATL are 5-9\./);
  assert.ok(side("Quarterbacks")[1] && !side("Quarterbacks")[2]); assert.ok(!side("Home field")[1] && side("Home field")[2]);
  assert.match(flat, /Our number\|.*TB by 2\.9\|Sportsbooks\|.*TB by 3\.5/);
  g.proj.margin_home = -1; assert.equal(t.howBlock(g), "");
});

test("a game page has no test tables or model jargon", () => {
  const { t } = loadApp(), x = { variants: { a: { total: { baseline: 44, challenger: 43 } } }, metrics: { total: { weight_a: 0.5, values: { incumbent: 44, a_65: 43 } } } };
  const g = { sport: "nfl", id: "1", start_utc: "2099-01-01T18:00:00Z", home: { abbr: "ATL" }, away: { abbr: "TB" }, proj: { margin_home: -2.91, total: 44, away_score: 23.5, home_score: 20.5, home_win_prob: 0.41 }, markets: [{ market: "spread", consensus: { line: 3.5 } }], drivers: [], model_weight: { spread: 0, total: 0, moneyline: 0 },
    how: { margin_home: -2.91, pieces: [["qb", -2.91]], notes: {} }, weight_challenger: x, nba_challenger: x, ice_diamond_challenger: x, football_challenger: { ...x, weather: { status: "outdoor", venue: "A <Field>", temperature_2m: 81, wind_speed_10m: 7 } } };
  const html = t.gameDetail(g, false, false);
  assert.match(html, /Projected score/); assert.match(html, /How we got our number/); assert.match(html, /Kickoff weather at A &lt;Field&gt;: 81°F, 7 mph wind\./);
  assert.doesNotMatch(html, /[Cc]alibrated|15% blend|Challenger|Elo|Internal model|research/);
});

test("soccer shows how we got our number in goals", () => {
  const { t } = loadApp(), g = { sport: "soccer", home: { abbr: "MAN" }, away: { abbr: "NFO" }, proj: { margin_home: 0.53 }, markets: [{ market: "spread", consensus: { line: -0.5 } }], how: { margin_home: 0.53, pieces: [["home", 0.41], ["chances", 0.12]], notes: {} } };
  const deep = t.howBlock({ ...g, away: { abbr: "NFO", name: "Nottingham Forest", short_name: "Forest" }, how: { margin_home: 0.53, pieces: [["attack_away", 0.3], ["home", 0.23]], notes: { attack_away: { text: "Makes 1.62 expected goals a match, #8 of 20." } } } });
  assert.match(deep, /Forest attack<\/b><small>Makes 1\.62 expected goals a match, #8 of 20\./);
  const html = t.howBlock(g); assert.match(html, /how many goals/); assert.match(html, /Chances and goals/); assert.match(html, /MAN by 0\.53/); assert.match(html, /MAN by 0\.5</);
});

test("strength against weakness: ranks, plain verdicts, and nothing when we have none", () => {
  const { t } = loadApp(), g = { sport: "nfl", event_id: "1", home: { abbr: "MIA", name: "Dolphins" }, away: { abbr: "LAC", name: "Chargers" }, matchup: { of: 32, away: [["Passing", 3, 30], ["Running", 15, 16]], home: [["Passing", 28, 4]], more: [["Plays <b>a game", "60", null, "64", 2]], note: "Adjusted." } };
  const html = t.versusBlock(g); assert.match(html, /When Chargers have the ball.*#3<.*Good spot for LAC.*#30<.*Even.*When Dolphins have the ball.*Tough spot for MIA/); assert.match(html, /Ranks out of 32, 1 is best/); assert.match(html, /Plays &lt;b&gt;a game/); assert.equal(t.versusBlock({ ...g, matchup: null }), "");
});
test("no section shows up in two tabs of a game", () => {
  const { t } = loadApp(), q = { q05: -20, q25: -8, q50: 1, q75: 9, q95: 21 }, side = (l) => ({ line: l, price: -110 }), book = (n, l) => ({ book: n, a: side(-l), b: side(l) });
  const g = { sport: "nfl", event_id: "1", start_utc: "2099-01-01T18:00:00Z", home: { abbr: "ATL", name: "Falcons" }, away: { abbr: "TB", name: "Buccaneers" }, proj: { margin_home: -2.91, total: 44, away_score: 23.5, home_score: 20.5, home_win_prob: 0.41 }, uncertainty: { margin_home: q, total: { q05: 25, q25: 36, q50: 44, q75: 52, q95: 64 } }, drivers: [], injury_report: [{ team: "TB", player: "A B", status: "Out", position: "WR" }], movement: { spread_open: 1 }, matchup: { of: 32, away: [["Passing", 3, 30]], home: [["Passing", 28, 4]], more: [] },
    markets: [{ market: "spread", side_labels: { a: "TB", b: "ATL" }, model: {}, consensus: { line: 3.5 }, books: [book("X", 3.5), book("Y", 3)] }], how: { margin_home: -2.91, pieces: [["qb", -2.91]], notes: {} } };
  const heads = ["main", "stats", "books"].map((k) => { t.state.gameTab["nfl:1"] = k; return [...t.gameDetail(g, false, false).matchAll(/<h3[^>]*>(.*?)<\/h3>/g)].map((x) => x[1]); });
  assert.ok(heads.every((h) => h.length)); const all = heads.flat(); assert.equal(new Set(all).size, all.length, all.join(" | "));
});

test("every upcoming game says how far we are from the books", () => {
  const { t } = loadApp(), g = (line, win, markets) => ({ sport: "nba", event_id: "1", start_utc: "2099-01-01T18:00:00Z", data_quality_badge: "good", home: { abbr: "ORL", name: "Magic" }, away: { abbr: "MIL", name: "Bucks" }, proj: { margin_home: 9.5, total: 220, home_win_prob: 0.75 }, markets: markets || [{ market: "spread", consensus: { line }, model: {} }, { market: "total", consensus: { line: 219.5 }, model: {} }, { market: "moneyline", consensus: { fair_prob_b: win, fair_prob_a: 1 - win }, model: {} }] });
  t.state.data = { meta: {}, slate: [] };
  assert.match(t.matchupDiscrepancies(g(-8, 0.74), [], []), /Where Russdex differs.*Not by much here\. We&#39;re 1\.5 points on the spread, 0\.5 points on the total and 1% on who wins away/);
  assert.match(t.matchupDiscrepancies(g(0, 0, []), [], []), /No odds yet/); assert.match(t.scoreHero({ ...g(-8, 0.7), proj: { margin_home: 19.6, total: 223.6, away_score: 102, home_score: 121.6 } }, true), /hero-score wide/);
});
test("early college totals show as a test until they earn it", () => {
  const { t } = loadApp(), b = { kind: "early", sport: "ncaab", status: "open", matchup: "ULM @ <OU>", start_utc: "2099-01-02T18:00:00Z", side: "over", line: 144.5, price: -110, book: "FanDuel", ours: 150.2, open: 144.5 };
  t.state.data = { meta: {}, slate: [], price_watch: { aside: { latest: [b, { ...b, status: "W" }] }, kinds: {} } };
  const html = t.earlyCollege(); assert.match(html, /ULM at &lt;OU&gt;: Over 144\.5/); assert.match(html, /we have 150\.2, it opened at 144\.5/); assert.match(html, /0 of 100 checked/); assert.equal(html.split("<li>").length, 2);
  const q = (l) => ({ line: l, price: -110 }), g = { sport: "ncaab", event_id: "9", start_utc: "2099-01-02T18:00:00Z", data_quality_badge: "good", pricedAt: Date.now(), home: { abbr: "OU" }, away: { abbr: "ULM" }, movement: { total_open: 144.5 }, proj: { total: 150.2 }, markets: [{ market: "total", side_labels: { a: "over", b: "under" }, consensus: { line: 144.5 }, books: [{ book: "FanDuel", a: q(144.5), b: q(144.5) }] }] };
  t.state.data.meta.total_probability_order = "over_under"; assert.equal(t.earlyTotal(g), null); t.state.data.price_watch.kinds = { "early:ncaab": { status: "on", avg: 0.02, n: 120, days: 9 } }; assert.equal(t.earlyTotal(g).side, "over");
  const n = { ...g, sport: "nba" }; t.state.data.price_watch.kinds = {}; assert.equal(t.earlyTotal(n).side, "over"); t.state.data.price_watch.kinds = { "early:nba": { status: "retired" } }; assert.equal(t.earlyTotal(n), null);      // stopped Dec 31, 2026
});

test("an open page swaps itself for a newer version, once", async () => {
  const go = async (served, tried) => {
    let to = null; const store = { russdex_version: tried }, ctx = { document: { readyState: "loading", addEventListener() {}, querySelector: () => ({ getAttribute: () => "./app.js?v=old-1" }) }, console, Date, Intl, setTimeout, clearTimeout,
      fetch: async () => ({ ok: true, text: async () => '<script src="./app.js?v=' + served + '"></script>' }), sessionStorage: { getItem: (k) => store[k] || null, setItem: (k, v) => { store[k] = v; } }, location: { pathname: "/site/", hash: "#results", replace: (u) => { to = u; } } };
    vm.runInNewContext(fs.readFileSync(path.join(__dirname, "../app.js"), "utf8").replace(/\}\)\(\);\s*$/, "globalThis.test={newerApp};})();"), ctx); await ctx.test.newerApp(); return to;
  };
  assert.equal(await go("new-2"), "/site/?u=new-2#results"); assert.equal(await go("old-1"), null); assert.equal(await go("new-2", "new-2"), null);
});

test("every sport explains its winner and its total, one team at a time", () => {
  const { t } = loadApp(), side = (abbr, name) => ({ abbr, name, short_name: name }), base = { event_id: "1", home: side("ATL", "Falcons"), away: side("TB", "Buccaneers") };
  const nfl = { ...base, sport: "nfl", proj: { margin_home: -2.9, total: 43.4 }, markets: [{ market: "spread", consensus: { line: 3.5 } }, { market: "total", consensus: { line: 41 } }],
    how: { margin_home: -2.9, pieces: [["qb_home", -4.3], ["team_home", -2], ["team_away", 1.9], ["home", 1.6], ["hurtoff_away", 0.8], ["hurtdef_home", -0.5], ["qb_away", -0.4]], notes: { qb_home: { text: "Daniel Jones, 5.5 points a game worse than an average passer." } },
      total: { total: 43.4, start: 46, pieces: [["attack_home", -2.6], ["mystery", 9]] } } };
  const win = t.howBlock(nfl); assert.match(win, /Falcons quarterback/); assert.match(win, /Daniel Jones, 5\.5 points/); assert.match(win, /Buccaneers injuries on offense/); assert.match(win, /1 smaller factor</); assert.match(win, /Who wins by how much/); assert.doesNotMatch(win, /undefined|NaN/);
  t.state.howView["nfl:1"] = "total"; const tot = t.howBlock(nfl); assert.match(tot, /Average game<\/span><span><b>46\.0/); assert.match(tot, /Under<\/span>.*−2\.6/); assert.match(tot, /Our total<\/span><span><b>43\.4 points/); assert.doesNotMatch(tot, /mystery|Daniel Jones/);
  nfl.proj.total = 44; assert.doesNotMatch(t.howBlock(nfl), /Average game/);      // a total we aren't showing is never explained
  const ufc = { ...base, sport: "ufc", proj: { home_win_prob: 0.45, total: 1.66 }, markets: [], how: { kind: "win", margin_home: -5, pieces: [["striking", -4], ["reach", -1]], notes: {} } };
  const u = t.howBlock(ufc); assert.match(u, /We start at 50-50/); assert.match(u, /Strikes landed/); assert.match(u, /\+4\.0%/); assert.match(u, /55% to win/);
});

test("a windy NFL game close to kickoff gets one under", () => {
  const { t } = loadApp(), at = (h) => new Date(Date.now() + h * 36e5).toISOString(), q = (book, line, over, under) => ({ book, a: { line, price: over }, b: { line, price: under } });
  const g = (wind, hours, roof = "open") => ({ sport: "nfl", event_id: "9", start_utc: at(hours), pricedAt: Date.now(), home: { abbr: "BUF" }, away: { abbr: "NYJ" }, line_context: { weather: { indoor: false, roof, wind_speed_10m: wind } },
    markets: [{ market: "total", side_labels: { a: "over", b: "under" }, consensus: { line: 41 }, books: [q("A", 41, -110, -110), q("B", 41.5, -108, -112), q("C", 42, 100, -120)] }] });
  t.state.data = { price_watch: {}, slate: [], meta: {} }; const w = t.windyUnder(g(13, 3)); assert.equal(w.line, 41.5); assert.equal(w.book, "B");
  for (const x of [g(9, 3), g(13, 8), g(13, 3, "retractable"), g(13, -1)]) assert.equal(t.windyUnder(x), null);
  t.state.data.price_watch = { wind: { stopped: true } }; assert.equal(t.windyUnder(g(13, 3)), null);
});

test("three-way results count draw favorites and distinguish all outcomes, including missing prices", () => {
  const {t} = loadApp();
  const g = sampleSoccerMatch(true, "EPL", "700199", true);
  const ml = g.markets[0];
  ml.model = {prob_b:.3,prob_draw:.4,prob_a:.3};
  ml.consensus = {fair_prob_b:.3,fair_prob_draw:.25,fair_prob_a:.45};
  t.state.data = {meta:{},slate:[],recent:[g]};
  let row = () => t.rcData("soccer").rows.find(r=>r.m==="win");
  assert.equal(t.rcStats([row()]).modelHits, 1);
  assert.equal(t.rcStats([row()]).marketHits, 0);
  g.result.home_score=0; assert.equal(row().actual,2);
  assert.equal(t.rcStats([row()]).marketHits,1);
  g.result.home_score=2; assert.equal(row().actual,0);
  g.result.home_score=1;
  delete ml.consensus.fair_prob_draw;
  assert.equal(row(),undefined);
  assert.match(t.resultsDashboard("soccer"), /Draw/);
  assert.doesNotMatch(t.resultsDashboard("soccer"), /MUN won|ARS won|NaN/);
});

test("A game page says what's missing once, in plain words, with research below the forecast", () => {
  const src = require("fs").readFileSync(require("path").join(__dirname, "..", "app.js"), "utf8");
  const page = src.slice(src.indexOf('html = (g.ahead ? \'<p class="section-note">Early forecast, made'));
  const at = (x) => page.indexOf(x); assert.ok(at("projectionExplanation(g, true)") > 0 && at("pilotCard(g)") > at("projectionExplanation(g, true)") && at("marketResearch(g)") > at("notesBlock(g)"));
  assert.match(src, /gaps\.indexOf\("dq-note"\) >= 0 \? ""/);
});
