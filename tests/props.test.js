"use strict";
const Date = require("./fixed-clock")("2026-12-25T17:00:00Z");
// Offline tests for the player props panel. No dependencies.
const assert = require("node:assert/strict");
const vm = require("node:vm"), fs = require("node:fs"), path = require("node:path");
const source = fs.readFileSync(path.join(__dirname, "../app.js"), "utf8");
const settle = () => new Promise(r => setImmediate(r));
const URL_ = "https://raw.githubusercontent.com/russthebus417/sports-projections-model/model-data/dashboard.json";
const at = h => new Date(Date.now() + h * 36e5).toISOString();
const game = (id, h) => ({sport: "nba", event_id: id, away: {abbr: "DEN", name: "Denver Nuggets"}, home: {abbr: "GS", name: "Golden State Warriors"}, data_quality_badge: "good", start_utc: at(h), proj: {}, markets: [], suspects: []});
const dash = {meta: {schema_version: "v2.4", total_probability_order: "over_under", generated_at_et: at(0)}, slate: [game("1", 3), game("2", -1)], consolidated_discrepancies: [], upcoming: []};
const books = [{book: "DraftKings", line: 27.5, over: -110, under: -110}, {book: "FanDuel", line: 27.5, over: 102, under: -125}, {book: "BetMGM", line: 26.5, over: -150, under: 120}, {book: "Caesars", line: 28.5, over: 110, under: -118}];
const player = (line, extra = {}) => ({team: "DEN", minutes: 35, sit: 0, stats: {pts: Object.assign({line, p_over: .49, n: 2, books, proj: 26.9, avg: 28.1}, extra)}});
const star = "Star <b>One</b>";
const props = (age = 0) => {
  const many = {"Star <b>One</b>": player(27.5)};
  many["Star <b>One</b>"].stats.reb = {line: 11.5, p_over: .5, n: 1, books: [{book: "Caesars", line: 11.5, over: -115, under: -105}]};
  for (let i = 0; i < 9; i++) many["Bench " + i] = player(10.5, {books: [{book: "DraftKings", line: 10.5, over: -110, under: -110}]});
  many["Bench 8"].sit = .5;
  return {generated_at: at(-age), games: {"nba:1": many, "nba:2": many}, missing: []};
};

async function launch(p, storage = {}, results = null, hash = "", teams = null) {
  const app = {innerHTML: ""}, events = {};
  const document = {readyState: "loading", hidden: false, activeElement: null, querySelector: s => s === "#app" ? app : null, querySelectorAll: () => [], getElementById: () => null, addEventListener: (k, f) => { events[k] = f; }};
  vm.runInNewContext(source, {document, window: {scrollTo() {}}, location: {hash}, history: {replaceState() {}}, localStorage: {getItem: k => storage[k] || null, setItem: (k, v) => { storage[k] = v; }},
    fetch: async url => url.includes("teams.json") ? (teams ? {ok: true, json: async () => teams} : {ok: false, status: 404}) : url.includes("prop_results.json") ? (results ? {ok: true, json: async () => results} : {ok: false, status: 404}) : url.includes("props.json") ? (p ? {ok: true, json: async () => p} : {ok: false, status: 404}) : {ok: true, json: async () => url.includes("live-config") ? {automation_snapshot_url: URL_} : JSON.parse(JSON.stringify(dash))},
    sessionStorage: {getItem: () => "[]", setItem() {}}, setInterval() {}, setTimeout, clearTimeout, console, Date, Intl});
  events.DOMContentLoaded(); for (let i = 0; i < 6; i++) await settle();
  return {html: () => app.innerHTML, bets: () => JSON.parse(storage.spm_bets_v1 || "[]"), pick: (k, v) => events.change({target: {value: v, getAttribute: a => ({"data-act": "form-pick", "data-k": k})[a] || null, classList: {contains: () => false}, closest() { return this; }}}), click: a => events.click({target: {getAttribute: k => a[k] || null, classList: {contains: () => false}, closest() { return this; }}})};
}

(async () => {
  let a = await launch(props()), id = "nba:1";
  const open = (x, g) => { x.click({"data-act": "toggle", "data-id": g}); x.click({"data-act": "game-tab", "data-id": g, "data-k": "players"}); };
  a.click({"data-act": "toggle", "data-id": "nba:2"}); assert.ok(!a.html().includes('data-k="players"'), "a started game does not offer props"); a.click({"data-act": "toggle", "data-id": "nba:2"});
  assert.ok(!a.html().includes('class="prop"'));
  open(a, id);
  let h = a.html();
  assert.equal(h.split('<details class="prop"').length - 1, 8);
  assert.ok(h.includes("Star &lt;b&gt;One") && !h.includes("<b>One</b>"), "names are escaped");
  assert.ok(/class="prop-parlay-btn"[^>]*>\+ Parlay<\/button>/.test(h), "book table offers a clear parlay button");
  const oddsOnly = h.replace(/<button[^>]*class="prop-parlay-btn"[^>]*>.*?<\/button>/g, "");
  assert.ok(oddsOnly.includes('<td>FanDuel</td><td class="best">27.5 +102</td>') && oddsOnly.includes('<td>Caesars</td><td>28.5 +110</td><td class="best">28.5 -118</td>'), "a better line wins only at a fair price");
  assert.ok(h.includes('<b>27.5</b><b class="us">26.9</b>'));
  a.click({"data-act": "props-all", "data-id": id});
  assert.equal(a.html().split('<details class="prop"').length - 1, 10); assert.ok(a.html().includes("May sit out"));
  a.click({"data-act": "prop-stat", "data-id": id, "data-k": "reb"});
  assert.equal(a.html().split('<details class="prop"').length - 1, 1); assert.ok(a.html().includes("Caesars"));
  a.click({"data-act": "toggle", "data-id": id}); assert.ok(!a.html().includes('class="prop"'));
  a = await launch(props(3)); open(a, id); assert.ok(a.html().includes("over 3 hours old"));
  a = await launch(null); assert.ok(a.html().includes("Nuggets") && !a.html().includes("Players</button>"), "missing props leave the page intact");

  // Recent games: counts against the line, the average and the chart.
  const P = props(); P.games["nba:1"][star].stats.pts.l10 = [20, 30, 28, 27, 40, 31, 10, 29, 33, 12];
  P.top = {"nba:1": [{player: star, team: "DEN", stat: "pts", side: "over", line: 27.5, price: 102, book: "FanDuel", proj: 31.2, gap: .08}]};
  const teams = {generated_at: "x", sports: {nba: {teams: [{abbr: "DEN", record: "20-10", win_pct: .667, home: "12-3", road: "8-7", last10: "7-3", streak: "W2", scored: 116.1, allowed: 114.9}, {abbr: "GS", record: "15-15", win_pct: .5, home: "9-6", road: "6-9", last10: "4-6", streak: "L2", scored: 118.2, allowed: 113.7}]}}};
  a = await launch(P, {}, null, "", teams);
  assert.match(a.html(), /<h1>Today's plays<\/h1>/); assert.match(a.html(), /<em>1 play<\/em>/);
  assert.match(a.html(), /<strong><span[^>]*data-act="player"[^>]*>Star &lt;b&gt;One&lt;\/b&gt;<\/span><\/strong><span class="slip-pick">Over 27\.5 points<\/span>.*We project 31\.2 against a line of 27\.5\..*<b>\+102<\/b><span>FanDuel<\/span><small>\+102 or better</);
  const slipId = {"data-act": "open", "data-id": "s:nba:1:" + star + ":pts"};
  a.click(slipId); assert.ok(a.html().includes("Over in 6 of his last 10.") && a.html().includes('class="l10"') && a.html().includes("isn&#39;t proven") && !a.html().includes("<b>One</b>"));
  // Strength colours: set by the tested groups, strongest play first, and always said in words too.
  const look = async t => { const Q = JSON.parse(JSON.stringify(P)); Q.top["nba:1"] = t.map(x => ({...P.top["nba:1"][0], ...x})); const h = (await launch(Q)).html(); return [...h.matchAll(/class="slip-stub s(\d)"><em>(\w+)</g)].map(m => m[1] + m[2]); };
  for (const [gap, want] of [[.16, "3Medium"], [.10, "3Medium"], [.04, "2Weak"]]) assert.deepEqual(await look([{market: .48, ours: .48 + gap + 1e-9}]), [want]);
  assert.deepEqual(await look([{market: .48, ours: .53}, {market: .48, ours: .70}]), ["3Medium", "2Weak"]);
  assert.match(a.html(), /Play strength, from muted green for the weakest to bright green for the strongest/); assert.match(a.html(), /<b>Medium\.<\/b> A normal-sized gap/);
  // My sportsbooks: plays use only the chosen books, and say what was left out.
  const slips = x => [...x.html().matchAll(/class="slip-stub s\d"><em>\w+<\/em><b>([^<]+)<\/b><span>([^<]+)</g)].map(m => m[1] + " " + m[2]);
  let mb = await launch(P); assert.deepEqual(slips(mb), ["+102 FanDuel"]); assert.match(mb.html(), /Showing prices from every sportsbook/);
  mb.click({"data-act": "open", "data-id": "books"}); mb.click({"data-act": "book", "data-k": "Caesars"}); assert.deepEqual(slips(mb), []); assert.match(mb.html(), /Your sportsbooks: <b>Caesars<\/b>.*1 more play is only at books you didn't pick/);
  mb.click({"data-act": "book", "data-k": "FanDuel"}); assert.deepEqual(slips(mb), ["+102 FanDuel"]); mb.click({"data-act": "book", "data-k": ""}); assert.match(mb.html(), /Showing prices from every sportsbook/);
  mb = await launch(P, {spm_books_v1: JSON.stringify(["Caesars", "<script>"])}); assert.match(mb.html(), /<b>Caesars<\/b>/); assert.doesNotMatch(mb.html(), /<script>/);
  // A play goes away when its prices are old, its floor isn't met, or the player's line is gone.
  const gone = async change => { const Q = JSON.parse(JSON.stringify(P)); change(Q); const x = await launch(Q); assert.match(x.html(), /No tested plays right now|too old to trust/); assert.doesNotMatch(x.html(), /class="slip"/); return x.html(); };
  assert.match(await gone(Q => { Q.generated_at = at(-2); }), /too old to trust/);
  await gone(Q => { Q.top["nba:1"][0].floor = 2.1; }); await gone(Q => { delete Q.games["nba:1"][star].stats.pts; });
  a.click({"data-act": "toggle", "data-id": id}); assert.ok(a.html().includes("<small>20-10</small>"));
  assert.equal(a.html().split('class="slip"').length - 1 + a.html().split('class="slip open"').length - 1, 2, "the play shows on the front page and inside its game"); assert.match(a.html(), /row-detail.*<h3>Play<\/h3><div class="slips"><article class="slip">/);
  a.click({"data-act": "game-tab", "data-id": id, "data-k": "stats"}); assert.ok(a.html().includes("DEN road · GS home"));
  a = await launch(P, {}, null, "#props", teams);
  assert.ok(a.html().includes("<h2>1 play</h2>") && a.html().includes("<span>6 of 10</span>") && a.html().includes("isn't proven") && !a.html().includes("<b>One</b>"));
  a.click({"data-act": "pv-sport", "data-k": "nhl"}); assert.ok(a.html().includes("No NHL player lines right now"));
  const N = {generated_at: at(0), missing: [], games: {"nhl:7": {Shooter: {team: "TBL", stats: {sog: {line: 2.5, p_over: .5, n: 1, proj: 1.8, l10: [1, 2, 3, 1, 2], books: [{book: "DraftKings", line: 2.5, over: -110, under: 105}]}}}}, "nfl:8": {Passer: {team: "KC", sit: .5, stats: {pass_yds: {line: 240.5, p_over: .5, n: 1, proj: 251.4, books: [{book: "DraftKings", line: 240.5, over: -110, under: -110}]}}}}},
    top: {"nhl:7": [{player: "Shooter", team: "TBL", stat: "sog", side: "under", line: 2.5, price: 105, book: "DraftKings", proj: 1.8, chance: .51, gap: .05}]}};
  const slateWas = dash.slate; dash.slate = [Object.assign(game("7", 3), {sport: "nhl"}), Object.assign(game("8", 3), {sport: "nfl"})];
  const recs = {kinds: {"nba:pts": {status: "learning", n: 60, days: 3, avg: .01, need: [100, 7]}, "nhl:sog": {status: "paused", n: 40, days: 7, avg: -.005, need: [100, 7]}}, games: {}, posted_record: {nba: {w: 1, l: 1, p: 0, units: 0, beat: 1, closed: 2}, nhl: {w: 2, l: 0, p: 0, units: 1.9, beat: 2, closed: 2}}};
  a = await launch(N, {}, recs, "#props"); a.click({"data-act": "pv-sport", "data-k": "nhl"});
  assert.match(a.html(), /<strong><span[^>]*data-act="player"[^>]*>Shooter<\/span><\/strong><span class="slip-pick">Under 2\.5 shots on goal<.*We say 51%, odds need 49%.*<small>\+100 or better/); assert.ok(a.html().includes("nearly always unders") && a.html().includes("Record so far: 2-0"));
  a.click({"data-act": "pv-sport", "data-k": "nfl"}); assert.ok(a.html().includes("No top props for the NFL") && a.html().includes('<b class="us">251.4</b>') && a.html().includes("May sit out"));
  a = await launch(N, {}, recs, "#results"); assert.match(a.html(), /<b>\+0\.4%<\/b><span>average value at the closing price, across 100 tracked plays used to judge each kind/); assert.match(a.html(), /NBA points<\/td><td>60<\/td><td class="">\+1\.0%<\/td><td>Too early.*NHL shots on goal<\/td><td>40<\/td><td class="down">-0\.5%<\/td><td><b class="down">Paused/); assert.match(a.html(), /NBA props<\/td><td>1-1<.*<td>1 of 2<.*NHL props<\/td><td>2-0<.*All plays<\/td><td>3-1<\/td><td class="up">\+47\.5%<\/td><td>3 of 4</); dash.slate = slateWas;
  // With no tested pick, the card lists the best-known lines instead.
  P.top = {}; a = await launch(P); a.click({"data-act": "toggle", "data-id": id}); a.click({"data-act": "game-tab", "data-id": id, "data-k": "players"}); assert.ok(a.html().includes('class="props"') && !a.html().includes('class="slip"'));
  // The team table sorts by the chosen column.
  a = await launch(P, {}, null, "#stats", teams); assert.ok(a.html().indexOf(">DEN<") < a.html().indexOf(">GS<"));
  a.click({"data-act": "team-sort", "data-k": "diff"}); assert.ok(a.html().indexOf(">GS<") < a.html().indexOf(">DEN<"));

  const res = {games: {"nba:2": {start: at(-3), players: {[star]: {team: "DEN", close: {pts: [27.5, .52]}}}, final: {[star]: {pts: 27, reb: 9}, Sat: "dnp"},
    top: [{player: star, stat: "pts", side: "under", line: 27.5, price: -110, proj: 25.4, status: "W", result: 27}, {player: "Sat", stat: "pts", side: "over", line: 9.5, price: 100, proj: 12, status: "V"}]}},
    posted_record: {nba: {w: 1, l: 0, p: 0, units: .9091, beat: 1, closed: 1}}};
  // Finished games list what each player did against our number and the line.
  const slate2 = dash.slate; dash.slate = [game("1", 3), Object.assign(game("2", -3), {result: {home_score: 100, away_score: 110}})];
  res.games["nba:2"].players[star].proj = {pts: 25.4}; res.games["nba:2"].players.Sat = {close: {pts: [9.5, .5]}};
  a = await launch(props(), {}, res); a.click({"data-act": "toggle", "data-id": "nba:2"}); assert.match(a.html(), /<h3>Our plays<\/h3>.*under 27\.5 points -110<.*He finished with 27.*class="hit">✓.*He didn&#39;t play.*Void/); a.click({"data-act": "game-tab", "data-id": "nba:2", "data-k": "players"});
  assert.ok(a.html().includes("<td>25.4</td><td>27.5</td><td>27 Under</td>") && a.html().includes("Didn't play")); dash.slate = slate2;
  a = await launch(props(), {}, res, "#results"); assert.ok(a.html().includes("1-0") && a.html().includes("+90.9%") && a.html().includes("It takes several hundred") && a.html().includes("Finished with 27") && a.html().includes("Didn't play".replace("'", "&#39;")));
  // Results lists every play at its first posted price, even one that is no longer shown, next to where it closed.
  const posted = {games: {[id]: {start: at(3), final: null, players: {}, top: [], clv_picks: {a: {player: "Gone <i>Early</i>", stat: "ast", side: "under", line: 1.5, price: 120, book: "BetRivers", entry: at(-3), close: {at: at(-1), line: 1.5, p: .45}}}}},
    posted: {"nba:7": {start: at(-30), plays: [{player: "Won It", stat: "pts", side: "over", line: 20.5, price: 105, book: "FanDuel", entry: at(-40), close: {at: at(-31), line: 21.5, p: .5}, status: "W", result: 24, beat: true}]}}, posted_record: {nba: {w: 1, l: 0, p: 0, units: 1.05, beat: 1, closed: 1}}};
  a = await launch(props(), {}, posted, "#results"); const log = a.html();
  assert.match(log, /Settled \(1\)<.*Waiting \(1\)</); assert.match(log, /Won It over 20\.5 points<\/b><small>Finished with 24\..*Posted<\/dt><dd>\+105 <small>FanDuel.*Closed<\/dt><dd>21\.5<.*Beat the close/); assert.doesNotMatch(log, /MAE|Brier|not_due/);
  a.click({"data-act": "log-tab", "data-k": "wait"}); assert.match(a.html(), /Gone &lt;i&gt;Early.*\+120 <small>BetRivers.*Fair now<\/dt><dd>\+122</);

  // Record by strength: props at their saved strength, better prices and early totals always Medium.
  posted.posted["nba:7"].plays[0].strength = 5; posted.posted["nba:7"].plays.push({player: "Lost It", stat: "reb", side: "under", line: 5.5, price: -110, status: "L", beat: false, strength: 1}, {player: "Sat Out", stat: "reb", side: "under", line: 5.5, price: -110, status: "V", strength: 5}); posted.games["nba:8"] = {start: at(3), players: {}, clv_picks: {b: {player: "Later", stat: "ast", side: "over", line: 2.5, price: 100, entry: at(-1), strength: 2}}};
  a = await launch(props(), {}, posted, "#results"); const st = a.html().match(/Record by strength[\s\S]*?<\/table>/)[0], cell = n => st.match(new RegExp(n + "<\\/span><\\/td>(.*?)<\\/tr>"))[1].replace(/<[^>]+>/g, "|").replace(/\|+/g, "|");
  assert.equal(cell("Strongest"), "|1-0|+105.0%|1 of 1|0|"); assert.equal(cell("Weakest"), "|0-1|-100.0%|0 of 1|0|"); assert.equal(cell("Weak"), "|0-0|–|–|1|"); assert.match(a.html(), /strength-dot s5" role="img" aria-label="Strongest"/);

  console.log("Player props tests passed: started games, best price, stats, escaping, old prices, missing file, top props, recent games, team stats, results.");
})().catch(e => { console.error(e); process.exit(1); });
