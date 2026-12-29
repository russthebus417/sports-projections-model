"use strict";
const Date = require("./fixed-clock")("2026-12-25T17:00:00Z");
// Offline tests for refreshing scores, odds and props straight from the public feeds.
const assert = require("node:assert/strict");
const vm = require("node:vm"), fs = require("node:fs"), path = require("node:path");
const source = fs.readFileSync(path.join(__dirname, "../app.js"), "utf8"), settle = () => new Promise(r => setImmediate(r));
const URL_ = "https://raw.githubusercontent.com/russthebus417/sports-projections-model/model-data/dashboard.json";
const at = h => new Date(Date.now() + h * 36e5).toISOString();
const market = (m, a, b, line, p) => ({market: m, side_labels: {a, b}, model: {prob_a: .4, prob_b: .6}, consensus: {line, fair_prob_a: p, fair_prob_b: 1 - p}, best: [], books: []});
const game = (id, h, o = {}) => Object.assign({sport: "nba", event_id: id, away: {abbr: "DEN", name: "Denver Nuggets"}, home: {abbr: "GS", name: "Golden State Warriors"}, data_quality_badge: "good", start_utc: at(h), movement: {},
  proj: {margin_home: 3, total: 220, home_win_prob: .6}, markets: [market("moneyline", "DEN", "GS", null, .45), market("spread", "DEN", "GS", -2.5, .5), market("total", "over", "under", 221.5, .5)]}, o);
const dash = slate => ({meta: {schema_version: "v2.4", total_probability_order: "over_under", generated_at_et: at(-0.2)}, slate, consolidated_discrepancies: [], upcoming: [], recent: []});
const two = (kind, line, a, b, extra = {}) => kind === "total" ? [{side: "over", value: line, odds: a, ...extra}, {side: "under", value: line, odds: b, ...extra}]
  : [{side: "away", value: -line, odds: a, ...extra}, {side: "home", value: line, odds: b, ...extra}];
const book = (ml, sp, tot, x) => ({event: {moneyline: two("moneyline", 0, ...ml, x), spread: [...two("spread", sp[0], sp[1], sp[2], x), ...two("spread", -9.5, 200, -250, {is_alt_market: true})], total: two("total", tot[0], tot[1], tot[2], x)}});
const odds = (h = 3, x = {}, status = "scheduled") => ({games: [{id: 1, status, start_time: at(h), away_team_id: 10, home_team_id: 20, teams: [{id: 10, abbr: "DEN"}, {id: 20, abbr: "GSW"}],
  markets: {68: book([120, -140], [-3.5, -110, -110], [223.5, -110, -110], x), 69: book([125, -145], [-3.5, -105, -115], [223.5, -108, -112], x), 75: book([118, -142], [-3, -115, -105], [224, -110, -110], x)}}]});
const props = () => ({generated_at: at(-0.2), missing: [], top: {"nba:1": [{player: "Star One", stat: "pts", side: "over", line: 25.5, price: -110, book: "FanDuel", proj: 28, gap: .1}]},
  games: {"nba:1": {"Star One": {team: "DEN", minutes: 35, sit: 0, stats: {pts: {line: 25.5, p_over: .5, n: 2, proj: 28, l10: [20, 30], books: [{book: "FanDuel", line: 25.5, over: -110, under: -110}]}}}, "Gone Guy": {team: "DEN", stats: {pts: {line: 9.5, p_over: .5, n: 1, books: [{book: "FanDuel", line: 9.5, over: -110, under: -110}]}}}}}});
const live = (line = 25.5) => ({games: [{id: 1, status: "scheduled", start_time: at(3), away_team: {id: 10, abbr: "DEN"}, home_team: {id: 20, abbr: "GSW"}}], players: [{id: 7, full_name: "Star One", team_id: 10}],
  markets: Object.fromEntries([[68, 104], [69, -115]].map(([b, o]) => [b, {event: {"core_bet_type_27_points": [{event_id: 1, player_id: 7, side: "over", value: line, odds: o}, {event_id: 1, player_id: 7, side: "under", value: line, odds: -120}]}}]))});
const score = (id, h, a, state, detail) => ({events: [{id, competitions: [{status: {type: {state, completed: state === "post", name: state === "post" ? "STATUS_FINAL" : "STATUS_IN_PROGRESS", shortDetail: detail}}, competitors: [{homeAway: "home", score: String(h)}, {homeAway: "away", score: String(a)}]}]}]});

async function launch(d, feeds, p = null, hash = "") {
  const app = {innerHTML: ""}, updated = {textContent: ""}, events = {}, calls = [];
  const ok = x => ({ok: true, json: async () => JSON.parse(JSON.stringify(x))}), no = {ok: false, status: 500};
  const document = {readyState: "loading", hidden: false, activeElement: null, querySelector: s => ({"#app": app, "#updated": updated})[s] || null, querySelectorAll: () => [], getElementById: () => null, addEventListener: (k, f) => { events[k] = f; }};
  vm.runInNewContext(source, {document, window: {scrollTo() {}}, location: {hash}, history: {replaceState() {}}, localStorage: {getItem: () => null, setItem() {}}, sessionStorage: {getItem: () => "[]", setItem() {}},
    fetch: async url => { calls.push(url);
      if (url.includes("espn.com")) return feeds.score ? ok(feeds.score) : no;
      if (url.includes("/markets?")) return feeds.props && url.includes("27_points") ? ok(feeds.props) : ok({games: [], players: [], markets: {}});
      if (url.includes("actionnetwork")) return feeds.odds ? ok(feeds.odds) : no;
      if (url.includes("live-config")) return ok({automation_snapshot_url: URL_});
      if (url.includes("dashboard.json")) return ok(d);
      return url.includes("/props.json") && p ? ok(p) : no; },
    setInterval() {}, setTimeout, clearTimeout, console, Date, Intl});
  const html = () => app.innerHTML;
  const wait = async () => { for (let i = 0; i < 40; i++) await settle(); };
  events.DOMContentLoaded(); await wait();
  return {html, open(id, tab) { const c = (act, o) => events.click({target: {getAttribute: k => Object.assign({"data-act": act, "data-id": id}, o)[k] || null, classList: {contains: () => false}, closest() { return this; }}}); c("toggle"); if (tab) c("game-tab", {"data-k": tab}); return html(); }, stamp: () => updated.textContent, calls, async refresh() { events.click({target: {id: "refreshBtn", getAttribute: () => null, closest() { return this; }}}); await wait(); }};
}
const row = (h, n) => h.match(new RegExp('<th scope="row">' + n + "</th>.*?</tr>"))[0];

(async () => {
  // Odds: best number then price per side, most common line, alternates ignored, team codes matched.
  let a = await launch(dash([game("1", 3)]), {odds: odds()}); a.open("nba:1");
  assert.match(a.html(), /\+3\.5<\/b><small>-105<.*?O 223\.5<\/b><small>-108<.*?\+125/); assert.match(a.html(), /−3<\/b><small>-105<.*?U 224<\/b><small>-110<.*?-140/);
  assert.match(row(a.html(), "Line now"), /GS −3\.5<\/td><td>223\.5/); assert.match(a.stamp(), /^Odds \d{1,2}:\d{2} · Russdex \d{1,2}:\d{2}$/);
  assert.match(a.html(), /<tr class="ours"><th scope="row">Russdex<\/th><td>GS −3<\/td><td>220/);
  // One book with its two prices the wrong way round (BetMGM, Dec 29: a 25.5-point favorite at +2800) never becomes the best price or moves the chance.
  const swap = odds(); swap.games[0].markets[75] = book([-6000, 2800], [-3, -115, -105], [224, -110, -110], {});
  a = await launch(dash([game("1", 3)]), {odds: swap}); a.open("nba:1"); assert.doesNotMatch(a.html(), /2800|6000/); assert.match(a.html(), /-140/); assert.match(row(a.html(), "Line now"), /GS 5\d%/);
  a = await launch(dash([game("1", 3)]), {odds: odds()}); a.open("nba:1");
  // Live or suspended prices, a started game and a wrong game never replace the last pregame prices.
  for (const bad of [odds(3, {is_live: true}), odds(3, {line_status: "suspended"}), odds(3, {}, "inprogress"), odds(40), {games: null}, null]) {
    const x = await launch(dash([game("1", 3)]), {odds: bad}); x.open("nba:1"); assert.match(row(x.html(), "Line now"), /GS −2\.5<\/td><td>221\.5/); assert.doesNotMatch(x.stamp(), /^Odds/);
  }
  assert.match((await launch(dash([game("1", 3)]), {})).html(), /Couldn't get the latest odds/);
  // Pulling again straight away is ignored, so tapping Refresh repeatedly can't hammer the feeds.
  const n = a.calls.filter(u => u.includes("actionnetwork")).length; await a.refresh(); assert.equal(a.calls.filter(u => u.includes("actionnetwork")).length, n);

  // Scores: live, then final. The final grades itself.
  a = await launch(dash([game("2", -1)]), {score: score("2", 60, 55, "in", "6:56 - 3rd")});
  assert.match(a.html(), /<h2>Live/); assert.match(a.html(), /<b>6:56 3rd<\/b>.*score second"><b>55<\/b><b>60</); a.open("nba:2"); assert.match(a.html(), /GS by 5/); assert.match(a.html(), />60<\/td>/);
  a = await launch(dash([game("2", -3)]), {score: score("2", 110, 104, "post", "Final/OT")});
  assert.match(a.html(), /<b>Final OT<\/b>/); assert.match(a.html(), /<b>1-0<\/b> on spreads/);
  a = await launch(dash([game("2", -3)]), {}); assert.match(a.html(), /<b>Started<\/b>/);
  // A late game from yesterday stays up while it is being played.
  const late = dash([game("1", 9)]); late.recent = [Object.assign(game("5", -2), {result: null})];
  a = await launch(late, {score: score("5", 66, 72, "in", "6:56 - 3rd")}); assert.match(a.html(), /data-game="nba:5"/); assert.match(a.open("nba:5"), /DEN by 6/);

  // Soccer: the real score from its own league's feed, never our projection under a "Score" heading.
  const cup = Object.assign(game("9", -1), {sport: "soccer", soccer: {league: "eng.1", league_code: "EPL"}, proj: {away_score: 2.1, home_score: 1.5}});
  a = await launch(dash([cup]), {score: score("9", 0, 1, "in", "HT")});
  assert.ok(a.calls.some(u => u.includes("/soccer/eng.1/scoreboard"))); assert.match(a.html(), /<b>HT<\/b>/); assert.match(a.html(), /cell score first"><b>1<\/b><b>0</);
  a = await launch(dash([cup]), {}); assert.match(a.html(), /cell score"><b>–<\/b><b>–</); assert.doesNotMatch(a.html(), /<b>2\.1–1\.5</);
  // A game has its own page, by link or by tapping through.
  a = await launch(dash([game("1", 3)]), {}, null, "#game/nba:1"); assert.match(a.html(), /class="game-page/); assert.match(a.html(), /data-act="nav-back"/); assert.doesNotMatch(a.html(), /class="row-main"/);
  a = await launch(dash([game("1", 3)]), {}, null, "#game/nba:77"); assert.match(a.html(), /Game not found/);

  // Props: fresh prices keep our projection and recent games. Players the books dropped disappear.
  a = await launch(dash([game("1", 3)]), {odds: odds(), props: live()}, props());
  assert.match(a.html(), /<strong><span[^>]*data-act="player"[^>]*>Star One<\/span><\/strong><span class="slip-pick">Over 25\.5 points/); assert.match(a.html(), /<b>\+104<\/b><span>DraftKings/);
  a = await launch(dash([game("1", 3)]), {props: live()}, props(), "#props"); assert.match(a.html(), /<b class="us">28\.0/); assert.doesNotMatch(a.html(), /Gone Guy/);
  a = await launch(dash([game("1", 3)]), {props: live(27.5)}, props()); assert.match(a.html(), /No tested plays right now/); assert.doesNotMatch(a.html(), /class="slip"/);
  console.log("Live feed tests passed: odds, bad prices, scores, finals, late games, props, moved lines, repeat taps.");
})().catch(e => { console.error(e); process.exit(1); });
