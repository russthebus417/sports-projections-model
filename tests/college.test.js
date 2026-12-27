"use strict";
// College football and basketball: their own tabs, no plays, short names, ranked games first, live prices matched by id.
const assert = require("node:assert/strict");
const vm = require("node:vm"), fs = require("node:fs"), path = require("node:path");
const source = fs.readFileSync(path.join(__dirname, "../app.js"), "utf8");
const settle = () => new Promise(r => setImmediate(r));
const clone = x => JSON.parse(JSON.stringify(x));
const HOUR = 36e5;

function game(o = {}) {
  return Object.assign({
    sport: "nfl", event_id: "1", away: {abbr: "GB", name: "Packers"}, home: {abbr: "CHI", name: "Bears"},
    data_quality_badge: "good", start_utc: new Date(Date.now() + 3 * HOUR).toISOString(), start_time_et: "Today",
    proj: {away_score: 20, home_score: 24, margin_home: 4, total: 44, home_win_prob: .6}, suspects: [],
    markets: [
      {market: "moneyline", side_labels: {a: "GB", b: "CHI"}, model: {prob_a: .4, prob_b: .6}, consensus: {fair_prob_a: .42, fair_prob_b: .58}, best: [{side: "GB", price: 151, book_display: "DraftKings"}, {side: "CHI", price: -140, book_display: "BetMGM"}]},
      {market: "spread", side_labels: {a: "GB", b: "CHI"}, model: {line: -4, prob_a: .47, prob_b: .53}, consensus: {line: -3.5, fair_prob_a: .5, fair_prob_b: .5},
        best: [{side: "CHI", line: -3.5, price: -105, book_display: "FanDuel"}],
        books: [{book: "FanDuel", a: {line: 3.5, price: -115}, b: {line: -3.5, price: -105}, stale: false}, {book: "BetMGM", a: {line: 3.5, price: -105}, b: {line: -3.5, price: -115}, stale: false}]},
      {market: "total", side_labels: {a: "over", b: "under"}, model: {line: 44, prob_a: .4, prob_b: .6}, consensus: {line: 45.5, fair_prob_a: .48, fair_prob_b: .52}, best: []}
    ]
  }, o);
}
const signal = (o = {}) => Object.assign({sport: "nfl", event_id: "1", matchup: "GB @ CHI", market: "moneyline", side: "CHI", line: null, price: -140, book: "BetMGM",
  tier: "actionable", dq: "good", p_indep: .66, p_informed: .62, p_market: .58, ev: .06, ev_cons: .02, stake_fraction: .006}, o);
const snap = (slate, sigs, extra = {}) => Object.assign({meta: {schema_version: "v2.4", total_probability_order: "over_under", generated_at_et: new Date().toISOString(), date: "2026-12-25"},
  slate, consolidated_discrepancies: sigs, upcoming: []}, extra);

async function launch(data, storage = {}, hash = "", tree = [], files = {}) {
  const app = {innerHTML: ""}, events = {};
  let current = clone(data);
  const document = {readyState: "loading", hidden: false, activeElement: null, querySelector: s => s === "#app" ? app : null,
    querySelectorAll: () => [], getElementById: () => null, addEventListener: (k, f) => { events[k] = f; }};
  vm.runInNewContext(source, {document, window: {scrollTo() {}}, location: {hash}, history: {replaceState() {}},
    localStorage: {getItem: k => storage[k] || null, setItem: (k, v) => { storage[k] = v; }},
    fetch: async url => ({ok: true, json: async () => { const f = Object.keys(files).find(k => url.includes(k)); return f ? clone(files[f]) : url.includes("dashboard") ? clone(current) : {sports: {}}; }}),
    sessionStorage: {getItem: () => JSON.stringify(tree), setItem() {}}, setInterval() {}, setTimeout, clearTimeout, console, Date, Intl});
  events.DOMContentLoaded(); await settle(); await settle();
  const node = (a, value) => ({id: a.id || "", value, getAttribute: k => a[k] || null, classList: {contains: () => false}, closest() { return this; }});
  return {
    wait: async () => { for (let i = 0; i < 6; i++) await settle(); }, html: () => app.innerHTML, storage, bets: () => JSON.parse(storage.spm_bets_v1 || "[]"),
    click: a => events.click({target: node(a)}),
    type: (k, v) => events.input({target: node({"data-act": "form-text", "data-k": k}, v)}),
    pick: (k, v) => events.change({target: node({"data-act": "form-pick", "data-k": k}, v)}),
    async push(d) { current = clone(d); events.click({target: node({id: "refreshBtn"})}); await settle(); await settle(); }
  };
}

const TEAMS = n => ({away: {abbr: "TA&M", name: "Texas A&M Aggies", short: "Texas A&M", rank: n % 10 ? null : n / 10 + 1, colors: ["500000", "FFFFFF"]}, home: {abbr: "H" + n, name: "Home " + n + " Bears", short: "Home " + n, colors: ["112233"]}});
function college(sport, n, o = {}) {
  const t = TEAMS(n), g = game({sport, event_id: "c" + n, odds_id: 500 + n, ...t, movement: {total_open: 40, spread_open: -7}});
  g.markets.forEach(m => { if (m.market !== "total") m.side_labels = {a: t.away.abbr, b: t.home.abbr}; });
  const q = (a, b) => ({a: {line: null, price: a}, b: {line: null, price: b}, stale: false});
  g.markets[0].books = [{book: "DraftKings", ...q(200, -140)}, {book: "FanDuel", ...q(125, -140)}, {book: "BetMGM", ...q(126, -141)}];      // would be a price play in another sport
  return Object.assign(g, o);
}
(async () => {
  const slate = [game(), college("ncaaf", 1), ...Array.from({length: 40}, (_, i) => college("ncaab", i))];
  const row = (sport, place, abbr, short, rating) => ({abbr, short, name: short + " X", record: "9-1", win_pct: .9, scored: 80, allowed: 60, streak: "W3", home: "5-0", road: "4-1", last10: "9-1", rating, place, colors: ["500000"]});
  const files = {"live-config": {automation_snapshot_url: "https://raw.githubusercontent.com/russthebus417/sports-projections-model/model-data/dashboard.json"},
    "teams.json": {generated_at: "x", sports: {ncaab: {teams: Array.from({length: 60}, (_, i) => row("ncaab", i + 1, i ? "T" + String.fromCharCode(65 + i % 26) + String.fromCharCode(65 + Math.floor(i / 26)) : "TA&M", "School " + i, 60 - i))}}},
    "teams/ncaab.json": {season: 2027, teams: {"TA&M": {games: [["2026-12-01", "Duke", 2, 80, 70, null, null, null], ["2026-12-05", "Iowa", 0, 60, 70, 3.5, 140, null]], players: []}}},
    "ncaaf?bookIds": {games: [{id: 501, status: "scheduled", start_time: slate[1].start_utc, home_team_id: 1, away_team_id: 2, teams: [{id: 1, abbr: "ZZ"}, {id: 2, abbr: "YY"}],
      markets: Object.fromEntries([68, 69].map(b => [b, {event: {spread: [{side: "home", value: -9.5, odds: -110}, {side: "away", value: 9.5, odds: -110}]}}]))}]}};
  const a = await launch(snap(slate, []), {}, "", [], files); await a.wait();
  let h = a.html();
  assert(h.includes("40 college basketball games") && !h.includes("Home 7<") && h.includes("Home 1<"), "basketball gets its own tab; football is on the main list");
  assert(!/data-id="s:ncaa/.test(h), "no college plays");
  slate[1].injury_report = [{team: "H1", player: "Al Q", position: "QB", status: "Out", detail: "Knee injury", starting_qb: true}, {team: "TA&M", player: "Bo W", position: "WR", status: "In portal", detail: "Not confirmed"}];
  slate[1].availability_adjustment = {baseline:{away_score:20,home_score:27},adjusted:{away_score:20,home_score:24},players:[{team:"H1",player:"Al Q",status:"estimated",offense_loss:3,defense_loss:0,reason:"starter prior; replacement unknown"}],limitations:["replacement unknown"]};
  const o = await launch(snap(slate, []), {}, "", [], files); await o.wait(); o.click({"data-act": "toggle", "data-id": "ncaaf:c1"});
<<<<<<< HEAD
  assert(o.html().includes("Home 1 without Al Q") && o.html().includes("Our number allows for it") && o.html().includes("Player availability") && o.html().includes("1 listed out") && o.html().includes("In portal"));
=======
  assert(o.html().includes("Player availability adjustment") && o.html().includes("Our number takes off 3.0 points for it") && !o.html().includes("Our number doesn't adjust for it") && o.html().includes("Home 1 without Al Q") && o.html().includes("Player availability") && o.html().includes("1 listed out") && o.html().includes("In portal"));
>>>>>>> companion-upgrade
  a.click({"data-act": "game-filter", "data-sport": "ncaaf", "data-scope": "all"}); h = a.html();
  assert(h.includes("<h1>College football</h1>") && h.includes("H1 −9.5"), "live line is matched by the odds feed's id, whatever its abbreviations");
  a.click({"data-act": "game-filter", "data-sport": "ncaab", "data-scope": "all"}); await a.wait(); h = a.html();
  assert(h.includes("Games: top 25 teams") && h.includes("Show all 40 games") && h.includes('aria-label="Ranked 2"') && !h.includes("Home 7<"));
  a.click({"data-act": "open", "data-id": "longUpcomingGames"}); assert(a.html().includes("Home 7<"));
  a.click({"data-act": "toggle", "data-id": "ncaab:c0"}); h = a.html();
  assert(h.includes("Texas A&amp;M") && h.includes("Why our numbers differ") && !h.includes("Player availability") && h.includes("teamlogos/ncaa/500/245.png"));
  assert(/class="team-badge[^"]*"[^>]*>H0<\/span><\/span>/.test(h), "unknown college teams fall back to initials");
  a.click({"data-act": "view", "data-v": "stats"}); a.click({"data-act": "team-sport", "data-k": "ncaab"}); h = a.html();
  assert(h.includes("Show all 60 teams") && h.includes("+60.0") && !h.includes("School 30"), "standings open on the top 25 by rating");
  a.click({"data-act": "team-sort", "data-k": "scored"}); assert(/data-k="scored" aria-pressed="true"/.test(a.html()));
  a.click({"data-act": "team-sport", "data-k": "nba"}); a.click({"data-act": "team-sport", "data-k": "ncaab"});
  a.click({"data-act": "team", "data-k": "ncaab", "data-id": "TA&M"}); await a.wait(); h = a.html();
  assert(h.includes("above an average team, 1st of 60") && h.includes("vs. Duke") && h.includes("at Iowa") && !h.includes("Player trends"));
  a.click({"data-act": "view", "data-v": "results"}); a.click({"data-act": "result-sport", "data-k": "ncaab"}); h = a.html();
  assert(h.includes("We don't make college basketball plays yet") && h.includes("last 5 days"));
  const b = await launch(snap(slate, []), {}, "#team/ncaab/TA&M", [], files); await b.wait(); assert(b.html().includes("School 0 X"), "team links open");
  assert(!/undefined|NaN/.test(h + b.html()));
  console.log("College tests passed: own tabs, no plays, top 25 first, live lines by id, ratings table, team page, results.");
})().catch(e => { console.error(e); process.exit(1); });
