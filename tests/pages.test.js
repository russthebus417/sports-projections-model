"use strict";
const Date = require("./fixed-clock")("2026-12-25T17:00:00Z");
// Offline tests for game cards, results, sport tabs and price comparison. No dependencies.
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
const openGame = (x, id, tab) => { x.click({"data-act": "toggle", "data-id": id}); if (tab) x.click({"data-act": "game-tab", "data-id": id, "data-k": tab}); return x.html(); };
const view = v => ({"data-act": "view", "data-v": v});
const bet = o => Object.assign({id: "b1", key: "nfl:1", sport: "nfl", matchup: "GB @ CHI", start: null, market: "spread", side: "CHI", line: -2.5, price: -110, book: "X", stake: 11, kind: "paper", at: new Date().toISOString(), status: "open", close: null}, o);
const finished = (h, a) => game({start_utc: new Date(Date.now() - 4 * HOUR).toISOString(), result: {home_score: h, away_score: a}});

(async () => {
  // A model edge shows on its card, and never when the data behind it is incomplete.
  let a = await launch(snap([game()], [signal()])); const good = openGame(a, "nfl:1");
  assert.match(good, /<small>Official play<\/small><strong>CHI to win<\/strong><\/div><div class="md-price"><b>-140<\/b>/);
  assert(good.indexOf("md-official") < good.indexOf('class="forecast-overview"'));
  const poor = openGame(await launch(snap([game({data_quality_badge: "degraded", data_quality_reasons: ["league_injuries"]})], [signal({dq: "degraded"})])), "nfl:1");
  assert.doesNotMatch(poor, /Edge: |md-official/); assert.match(poor, /Less certain than usual\.<\/b> The injury report is missing\./);

  // Badges: team colors, readable text, player initials, and a safe fallback for unknown teams.
  const pl = await launch(snap([game({drivers: ["OUT: GB Sam O'Neil-Jones (-2.3pts)"], scenarios: [{player: "Al Bo", team: "CHI", status: "Questionable"}], away: {abbr: "ZZZ", name: "New Team"}})], []));
  openGame(pl, "nfl:1", "stats");
  assert.match(pl.html(), /background:#0B162A;border-color:#C83803;color:#fff">CHI</);
  assert.match(pl.html(), /background:#334766[^>]*>ZZZ</); assert.match(pl.html(), />AB<\/span>/); assert.doesNotMatch(pl.html(), /Sam O&#39;Neil-Jones<\/b><small>GB · Out/); // unrelated team must not appear in injury list

  // Uploaded images replace only the matching badge; other files are ignored.
  const im = await launch(snap([game({drivers: ["OUT: GB Sam O'Neil-Jones (-2.3pts)"]})], []), {}, "", ["images/NFL-GB.png", "images/nfl-sam-oneil-jones.jpg", "images/README.md", "images/nfl-chi.html"]);
  openGame(im, "nfl:1", "main");
  assert.match(im.html(), /src="\.\/images\/NFL-GB\.png"/); assert.match(im.html(), /face" src="\.\/images\/nfl-sam-oneil-jones\.jpg"/);
  assert.match(im.html(), /color:#fff">CHI</); assert.doesNotMatch(im.html(), /chi\.html/);

  // Book comparison marks the best price on each side.
  a.click({"data-act": "game-tab", "data-id": "nfl:1", "data-k": "books"});
  assert.match(a.html(), /class="best">−3\.5 -105/);
  assert.match(a.html(), /class="best">\+3\.5 -105/);

  // Changes since the last visit.
  const s1 = snap([game()], []); s1.meta.generated_at_et = new Date(Date.now() - 60000).toISOString();
  const v = await launch(s1); assert.doesNotMatch(v.html(), /Since you last looked/);
  v.click({"data-act": "save", "data-id": "nfl:1"});
  const moved = game(); moved.markets[1].consensus.line = -5; await v.push(snap([moved], [signal()]));
  assert.match(v.html(), /New pick\. GB @ CHI: CHI to win/); assert.match(v.html(), /CHI −3\.5 to −5/);

  // Price watch: one book out of line with two others at the same number, using no model data.
  const q3 = (p, line = -3.5, stale = false) => ({a: {line: -line, price: -p[0]}, b: {line, price: p[1]}, stale});
  const watch = (books, o = {}) => { const g = game(Object.assign({data_quality_badge: "degraded"}, o)); g.markets[1].books = books.map((b, i) => Object.assign({book: "Book" + i}, b)); return snap([g], []); };
  const fairBooks = [q3([110, -110]), q3([110, -110])];
  let w = await launch(watch([...fairBooks, q3([125, 105])]));
  assert.match(w.html(), /<strong>Bears<\/strong><span class="slip-pick">−3\.5 spread<.*Other books say 50%, odds need 49%.*<b>\+105<\/b><span>Book2<\/span><small>\+102 or better/);
  for (const bad of [[...fairBooks, q3([110, -110])], [fairBooks[0], q3([125, 105])], [...fairBooks, q3([125, 105], -2.5)], [...fairBooks, q3([125, 105], -3.5, true)], [...fairBooks, q3([140, 125])]])
    assert.doesNotMatch((await launch(watch(bad))).html(), /class="slip"/, JSON.stringify(bad));
  assert.doesNotMatch((await launch(watch([...fairBooks, q3([125, 105])], {start_utc: new Date(Date.now() - HOUR).toISOString()}))).html(), /class="slip"/);

  // Automatic record: shown on the Record tab, and honest about small samples.
  const st = {graded: 3, w: 2, l: 1, p: 0, units: .9, roi: .3, beat_close: 2, close_n: 3};
  const led = {started_at: new Date().toISOString(), open: 2, all: st, by_sport: {nfl: st}, latest: [{sport: "nfl", matchup: "GB @ CHI", market: "spread", side: "CHI", line: -3.5, price: 105, book: "Book2", status: "W", score: "<b>X"}]};
  const rec = await launch(snap([game()], [], {price_watch: led}), {}, "#perf");
  assert.match(rec.html(), /Better prices<\/td><td>2-1<\/td><td class="up">\+30\.0%/); assert.match(rec.html(), /3 official plays graded so far\. It takes several hundred/); assert.match(rec.html(), /&lt;b&gt;X/);
  assert.match((await launch(snap([game()], []), {}, "#perf")).html(), /Better prices<\/td><td>0-0/);

  // Calculator answers in plain words, and its stake respects the 1% limit.
  // Upcoming cards: best price per side, our number above the market's, and the opening line only if it moved.
  const upCard = async o => openGame(await launch(snap([game(o)], [])), "nfl:1");
  let uc = await upCard({movement: {spread_open: -2.5, spread_now: -3.5, total_open: 45.5, total_now: 45.5}});
  assert.match(uc, /<b>−3\.5<\/b><small>-105/); assert.match(uc, /Russdex<\/th><td>CHI −4<\/td><td>44<\/td><td>CHI 60%/);
  assert.match(uc, /Line now<\/th><td>CHI −3\.5<\/td><td>45\.5<\/td><td>CHI 58%/); assert.match(uc, /Opened<\/th><td>CHI −2\.5/);
  assert.doesNotMatch(await upCard({}), /Opened/);
  assert.match(await upCard({markets: []}), /Russdex<\/th><td>CHI −4/);

  // Finished cards: score, our score, what covered, and whether our side won. We had CHI by 4 and 44 against −3.5 and 45.5.
  const fin = async (h, a) => openGame(await launch(snap([finished(h, a)], [])), "nfl:1");
  let fc = await fin(27, 20);
  assert.match(fc, /27<\/td><td>24<\/td>/); assert.match(fc, /20<\/td><td>20<\/td>/);
  const row = (x, name) => x.match(new RegExp('<tr><th scope="row">' + name + "</th>.*?</tr>"))[0];
  assert.match(row(fc, "Spread"), /CHI −4<\/td><td>CHI −3\.5<\/td><td>CHI −3\.5<.*✓/); assert.match(row(fc, "Total"), /47 Over<.*✗/); assert.match(row(fc, "Winner"), /CHI<.*✓/);
  assert.match(fc, /<b>1-0<\/b> on spreads, <b>0-1<\/b> on totals and <b>1-0<\/b>/); assert.match(fc, /spread 3 \(line 4\), total 3 \(line 2\)/);
  fc = await fin(20, 24); assert.match(row(fc, "Spread"), /GB \+3\.5<.*✗/); assert.match(row(fc, "Total"), /44 Under<.*✓/); assert.match(row(fc, "Winner"), /GB<.*✗/);
  fc = await fin(21, 21); assert.match(row(fc, "Winner"), /Tie<\/td><td>—/);

  // The board shows line, our number, score and marks without opening anything.
  let bd = (await launch(snap([game()], []))).html();
  assert.match(bd, /<span class="gc-k">Spread<\/span><span class="gc-v gc-rx"><b>CHI −4<\/b><\/span><span class="gc-v gc-bk"><b>CHI −3\.5<\/b>/); assert.match(bd, /<span class="gc-k">Total<\/span><span class="gc-v gc-rx"><b>44<\/b><\/span><span class="gc-v gc-bk"><b>45\.5<\/b>/); assert.doesNotMatch(bd, /row-detail/);
  bd = (await launch(snap([finished(27, 20)], []))).html();
  assert.match(bd, /score second"><b>20<\/b><b>27<\/b>/); assert.equal(bd.match(/class="mark hit"/g).length, 2); assert.equal(bd.match(/class="mark miss"/g).length, 1);
  assert.match((await launch(snap([game()], []))).html(), /No tested plays right now/);

  // Early NBA totals: only while a book still has the opening number at a fair price.
  const nba = (o = {}) => { const p = Object.assign({ours: 228, open: 233.5, line: 233.5, price: -110}, o), q = (book, line, a, b) => ({book, a: {line, price: a}, b: {line, price: b}, stale: false});
    return game(Object.assign({sport: "nba", event_id: "9", data_quality_badge: "good", movement: {total_open: p.open}, proj: {margin_home: 1, total: p.ours, home_win_prob: .5}, markets: [{market: "total", side_labels: {a: "over", b: "under"}, model: {}, best: [], consensus: {line: p.line}, books: [q("X", p.line, -110, p.price), q("Y", p.line - 1, -110, -120)]}]}, p.g || {})); };
  const el = (await launch(snap([nba()], []))).html();
  assert.match(el, /class="slip".*<span class="slip-pick">Under 233\.5<\/span>.*We project 228\.0\. It opened at 233\.5\..*<b>-110<\/b><span>X<\/span><small>-115 or better/);
  assert.match((await launch(snap([nba({ours: 239})], []))).html(), /<span class="slip-pick">Over 232\.5<|<span class="slip-pick">Over 233\.5</);
  for (const bad of [{ours: 230}, {line: 233}, {line: 235}, {price: -118}, {g: {sport: "nhl"}}, {g: {data_quality_badge: "degraded"}}, {open: null}, {g: {start_utc: new Date(Date.now() - HOUR).toISOString()}}])
    assert.doesNotMatch((await launch(snap([nba(bad)], []))).html(), /class="slip"/, JSON.stringify(bad));

  // Worth knowing: facts inside a game and on Today, escaped, and never shown as plays.
  const ago = n => new Date(Date.now() - n * 24 * HOUR).toISOString().slice(0, 10), rows = (opp, n) => Array.from({length: n}, (_, i) => [ago(4 * (n - i) + 3), opp, 1, 110, 100, -4, 220.5, -150]);
  const start = new Date(Date.now() + 2 * HOUR).toISOString(), etDay = new Intl.DateTimeFormat("en-CA", {timeZone: "America/New_York", year: "numeric", month: "2-digit", day: "2-digit"}).format(new Date(start)), eve = new Date(Date.parse(etDay) - 864e5).toISOString().slice(0, 10);
  const nbaTeams = {season: 2027, players_through: ago(1), teams: {
    GB: {games: [...rows("NY", 13), [eve, "LAL", 0, 90, 101, 3, 220.5, 130]], players: []},
    CHI: {games: [...rows("NY", 12), [ago(4), "GB", 1, 120, 111, -4, 220.5, -150]], players: [{name: "Big <b>Man</b>", pos: "", gp: 25, last: ago(3), stats: {min: [33, [33, 33, 33]]}}, {name: "Bench Guy", pos: "", gp: 9, last: ago(3), stats: {min: [8, [8, 8, 8]]}}]}}};
  const sc = (player, out) => ({player, team: "CHI", status: "Questionable", plays: {proj_margin_home: 4}, out: {proj_margin_home: out}});
  const wk0 = nba({ours: 232, g: {start_utc: start, movement: {total_open: 233.5, spread_open: -1, spread_now: -4}, scenarios: [sc("Bench Guy", -4), sc("Big <b>Man</b>", 1)]}});
  const cfg = {"live-config.json": {automation_snapshot_url: "https://raw.githubusercontent.com/russthebus417/sports-projections-model/model-data/dashboard.json"}, "teams/nba.json": nbaTeams};
  const wa = await launch(snap([wk0], []), {}, "", [], cfg); await wa.wait();
  const wh = openGame(wa, "nba:9"); assert.match(wh, /<h3>Worth knowing<\/h3>/); assert.match(wh, /<b>Big line move<\/b><small>It opened at CHI −1 and is now CHI −4\./);
  assert.match(wh, /Watch (?:<span[^>]*>)?Big &lt;b&gt;Man.*CHI −4 if he plays and CHI −1 if he sits/); assert.doesNotMatch(wh, /Watch Bench Guy/); assert.match(wh, /Tired legs<\/b><small>The Packers played yesterday\. The Bears didn&#39;t\./);
  assert.match(wh, /The Bears won 120-111 on \w+ \d+ and covered\./); assert.doesNotMatch(wh, /class="slip"/);
  assert.doesNotMatch((await launch(snap([nba({ours: 232})], []), {}, "", [], {})).html(), /Around the games/);

  // Team pages: opened from the standings, with trends, splits, players and games.
  const wk = i => new Date(Date.UTC(2026, 9, 1 + 7 * i)).toISOString().slice(0, 10);
  const nfl = {season: 2026, players_through: "Week 12", teams: {CHI: {
    games: Array.from({length: 12}, (_, i) => i < 7 ? [wk(i), "GB", 1, 17, 20, -3, 44.5, -150] : [wk(i), "DET", 0, 34, 20, 3.5, 44.5, 160]),
    players: [{name: "Star <b>Wideout</b>", pos: "WR", gp: 12, last: "12", stats: {rec_yds: [50, [30, 30, 30, 30, 30, 30, 30, 90, 90, 90, 90, 60]]}}]}}};
  const tm = await launch(snap([game()], []), {}, "#stats", [], {"live-config.json": {automation_snapshot_url: "https://raw.githubusercontent.com/russthebus417/sports-projections-model/model-data/dashboard.json"}, "teams.json": {generated_at: "x", sports: {nfl: {teams: [{abbr: "CHI", name: "Chicago Bears", record: "5-7", win_pct: .417, home: "0-7", road: "5-0", last10: null, streak: "W5", scored: 24.1, allowed: 20}]}}}, "teams/nfl.json": nfl});
  await tm.wait(); tm.click({"data-act": "team-sport", "data-k": "nfl"}); assert.match(tm.html(), /data-act="team" data-k="nfl" data-id="CHI"/);
  tm.click({"data-act": "team", "data-k": "nfl", "data-id": "CHI"}); await tm.wait();
  const th = tm.html(); assert.match(th, /<h1>Chicago Bears<\/h1><p>5-7, won 5 straight\./); assert.match(th, /They beat the spread in 5 of their last 5, by 17\.5 points/);
  assert.match(th, /Season<\/td><td>5-7<\/td><td>5-7<\/td><td>5-7</); assert.match(th, /Road<\/td><td>5-0<\/td><td>5-0<\/td><td>5-0</); assert.match(th, /Underdog<\/td><td>5-0/);
  assert.match(th, /<h2>Next game<\/h2>.*data-game="nfl:1"/); assert.match(th, /Star &lt;b&gt;Wideout.*<b>50\.0<\/b><b>84\.0<\/b><span class="up">\+34\.0/); assert.match(th, /Heating up/); assert.match(th, /class="margins"/);
  assert.match(th, /at DET<\/td><td><b class="up">W<\/b> 34-20<\/td><td>\+3\.5 <b class="up"/);
  assert.doesNotMatch(th, /games so far\. More load/);
  tm.click({"data-act": "view", "data-v": "stats"}); assert.match(tm.html(), /<h1>Team stats/);
  const none = await launch(snap([game()], []), {}, "#team/nfl/CHI", [], {"live-config.json": {automation_snapshot_url: "https://raw.githubusercontent.com/russthebus417/sports-projections-model/model-data/dashboard.json"}}); await none.wait(); assert.match(none.html(), /couldn't load/);

  // Damaged data in one section never stops Results from opening.
  for (const bad of [{performance: {updated_at: "x"}}, {price_watch: {latest: [null], all: null}}]) {
    const x = await launch(snap([game()], [], bad)); x.click(view("results"));
    assert.match(x.html(), /<h1 class="rx-title"><img class="rx-mark"[^>]*><span class="rx-word">Russdex<\/span><\/h1>/); assert.match(x.html(), /How Russdex did on past seasons/);
  }

  // Yesterday's games stay available, with projections, below today's.
  const past = Object.assign(finished(27, 20), {event_id: "77", start_utc: new Date(Date.now() - 30 * HOUR).toISOString()});
  fc = (await launch(snap([game()], [], {recent: [past, Object.assign({}, past, {event_id: "78", proj: undefined})]}))).html();
  assert.match(fc, /Results from \w{3}, \w{3} \d{1,2} \(1\)<\/summary>.*<b>1-0<\/b> on spreads/); assert.match(fc, /data-game="nfl:77"/); assert.doesNotMatch(fc, /data-game="nfl:78"/);

  // Every sport keeps its tab. An idle one opens its next scheduled day instead of vanishing.
  const up = {upcoming: [{sport: "nhl", event_id: "5", matchup: "TB @ FLA", start_time_et: "Sat Dec 26 06:00 PM ET"}]};
  let tabs = await launch(snap([game()], [], up));
  for (const s of ["nfl", "nba", "nhl", "mlb"]) assert.ok(tabs.html().includes('data-sport="' + s + '"'), s);
  tabs.click({"data-act": "game-filter", "data-sport": "nhl", "data-scope": "all"});
  assert.match(tabs.html(), /<h1>Saturday, Dec 26<\/h1>/);
  assert.match(tabs.html(), /aria-label="Preview TB at FLA"/);
  // Choosing a sport on another page leaves Games alone.
  tabs = await launch(snap([game()], [], up)); tabs.click(view("results")); tabs.click({"data-act": "result-sport", "data-k": "nhl"});
  assert.match(tabs.html(), /No finished NHL games/); tabs.click(view("slate")); assert.match(tabs.html(), /data-game="nfl:1"/);

  // Results: records by sport, average miss, and each day's games. Every day starts folded, so the page opens on the record.
  const day = (id, days, h, w) => Object.assign(finished(h, w), {event_id: id, start_utc: new Date(Date.now() - days * 24 * HOUR).toISOString()});
  const res = await launch(snap([finished(27, 20)], [], {recent: [day("50", 1, 20, 24), day("51", 2, 27, 20)]}), {}, "#results");
  assert.match(res.html(), /NFL<\/b><\/td><td>2-1<\/td><td>1-2<\/td><td>2-1/);
  assert.match(res.html(), /Winning margin.*NFL<small>3 games, in points<\/small><\/th><td class="best">4\.7<\/td><td class="">4\.8/); assert.match(res.html(), /Only 3 games so far/);
  assert.ok(!res.html().includes('data-game="nfl:1"') && !res.html().includes('data-game="nfl:51"')); assert.match(res.html(), /<details class="more fold"><summary data-act="more" data-id="plays"/);
  const shut = res.html().match(/data-act="day" data-id="day[\d-]+" data-k="1"/g);
  res.click({"data-act": "day", "data-id": shut[shut.length - 1].match(/day[\d-]+/g).pop(), "data-k": "1"}); assert.ok(res.html().includes('data-game="nfl:51"'));
  assert.match((await launch(snap([game()], []), {}, "#perf")).html(), /<h1 class="rx-title"><img class="rx-mark"[^>]*><span class="rx-word">Russdex<\/span><\/h1>/);

  const metric = {n: 20, w: 12, l: 8, model_error: 3.2, market_error: 4.5};
  const lifetime = {games: 25, graded: 20, pending: 5, spread: metric, total: metric, winner: {...metric, model_error: .19, market_error: .22}};
  const perf = await launch(snap([game()], [], {performance: {updated_at: new Date().toISOString(), sports: {nfl: {first:lifetime,last:lifetime}}, clv: {all: {n: 10, positive: 6, mean: .02, moved_n: 3, moved_positive: 2}}}}), {}, "#results");
  assert.match(perf.html(), /How close our projections are.*NFL margin<\/td><td>20<\/td><td class="best">3\.2<\/td><td class="">4\.5</); assert.match(perf.html(), /When this was updated/);
  assert.doesNotMatch(perf.html(), /MAE|Brier|CLV|ledger|not_due/);
  perf.click({"data-act":"result-sport","data-k":"nhl"});
  assert.match(perf.html(), /Nothing graded yet/);

  // Mobile matchup analysis: friendly ranges, separate movement scales, no repeated chart labels.
  const mobile = await launch(snap([game({scenarios:[{player:"Injured Player",team:"CHI",status:"Day-To-Day",p_out:.5,plays:{proj_margin_home:5,proj_total:45,home_win_prob:.65},out:{proj_margin_home:-3,proj_total:43,home_win_prob:.4}}],
    uncertainty:{margin_home:{q05:-15,q25:-1,q50:9,q75:19,q95:33},total:{q05:183,q25:202,q50:215,q75:228,q95:247}},
    line_history:Array.from({length:12},(_,i)=>({t:new Date(Date.UTC(2026,11,26,6,24)+i*60000).toISOString().slice(0,16),spread:-3.5,total:i<6?215.5:216.5}))})],[]));
  mobile.click({"data-act":"toggle","data-id":"nfl:1"});
  mobile.click({"data-act":"game-tab","data-id":"nfl:1","data-k":"stats"});
  assert.match(mobile.html(),/How injuries affect the game/);
  assert.match(mobile.html(),/50% chance he misses the game/);
  assert.match(mobile.html(),/GB by 1 to CHI by 19/);
  assert.match(mobile.html(),/202 to 228/);
  mobile.click({"data-act":"game-tab","data-id":"nfl:1","data-k":"books"}); mobile.click({"data-act":"line-kind","data-id":"nfl:1","data-k":"total"});
  assert.match(mobile.html(),/Moved from 215\.5 to /); assert.equal((mobile.html().match(/class="intraday-plot"/g)||[]).length,1);
  mobile.click({"data-act":"game-tab","data-id":"nfl:1","data-k":"stats"});
  assert.doesNotMatch(mobile.html(),/Weighted Mix|stored P\(out\)/);
  mobile.click({"data-act":"sc-mode","data-id":"nfl:1","data-mode":"out"});
  assert.match(mobile.html(),/Projected score if he sits/);
  assert.match(mobile.html(),/GB by 3.0/);

  // Bet logging is gone everywhere. Stored bets are left alone, and a break already started still counts.
  const mine = JSON.stringify([bet({book: "<img src=x>"})]);
  for (const h of ["", "#bets", "#props", "#results", "#stats", "#calc", "#audit"]) {
    const x = await launch(snap([game()], [signal()]), {spm_bets_v1: mine}, h);
    assert.doesNotMatch(x.html(), /Log a bet|My bets|paper|bankroll|stake|<img\s+src=x/i, h); assert.equal(x.storage.spm_bets_v1, mine);
  }
  const pause = {spm_guard_v1: JSON.stringify({coolUntil: Date.now() + HOUR})};
  assert.match((await launch(snap([game()], []), pause)).html(), /on a break until/); assert.match((await launch(snap([game()], []), pause, "#results")).html(), /<h1 class="rx-title">/);

  // Upcoming games come before ones that have started or finished.
  const order = (await launch(snap([finished(24, 20), game({event_id: "9"})], []))).html();
  assert.ok(order.indexOf('data-game="nfl:9"') < order.indexOf('data-game="nfl:1"')); assert.ok(order.indexOf(">Games<") < order.indexOf(">Final<"));

  // Best lines: one box per game with both sides of every market, using this person's books.
  const q = (a, b, la, lb) => ({a: {line: la, price: a}, b: {line: lb, price: b}, stale: false}), two = game();
  two.markets[0].books = [{book: "DraftKings", ...q(150, -170, null, null)}, {book: "FanDuel", ...q(155, -165, null, null)}];
  two.markets[2].books = [{book: "DraftKings", ...q(-110, -110, 45, 45)}, {book: "FanDuel", ...q(-110, -110, 45, 45)}, {book: "BetMGM", ...q(-105, -115, 45.5, 45.5)}];
  const bl = await launch(snap([two, game({event_id: "2", away: {abbr: "KC", name: "Chiefs"}, home: {abbr: "LV", name: "Raiders"}})], [])); bl.click({"data-act": "pulse-view", "data-k": "lines"});
  const box = bl.html().match(/class="bl-card"[\s\S]*?<\/button>/g); assert.equal(box.length, 2);
  const flat = box[0].replace(/<[^>]+>/g, "|").replace(/\|+/g, "|"); assert.match(flat, /Packers\|\+3\.5\|-105\|BetMGM\|O 45\|-110\|DK, FD\|\+155\|FanDuel/); assert.match(flat, /Bears\|−3\.5\|-105\|FanDuel\|U 45\.5\|-115\|BetMGM\|-165\|FanDuel/);

  console.log("Page tests passed: cards, results, sport tabs, badges, line comparison, changes, price watch, breaks, no bet logging.");
})().catch(e => { console.error(e); process.exitCode = 1; });

