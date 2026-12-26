"use strict";
// Offline tests for picks, the bet log, settlement, line comparison and limits. No dependencies.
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

async function launch(data, storage = {}, hash = "", tree = []) {
  const app = {innerHTML: ""}, events = {};
  let current = clone(data);
  const document = {readyState: "loading", hidden: false, activeElement: null, querySelector: s => s === "#app" ? app : null,
    querySelectorAll: () => [], getElementById: () => null, addEventListener: (k, f) => { events[k] = f; }};
  vm.runInNewContext(source, {document, window: {scrollTo() {}}, location: {hash}, history: {replaceState() {}},
    localStorage: {getItem: k => storage[k] || null, setItem: (k, v) => { storage[k] = v; }},
    fetch: async url => ({ok: true, json: async () => url.includes("dashboard") ? clone(current) : {sports: {}}}),
    sessionStorage: {getItem: () => JSON.stringify(tree), setItem() {}}, setInterval() {}, setTimeout, clearTimeout, console, Date, Intl});
  events.DOMContentLoaded(); await settle(); await settle();
  const node = (a, value) => ({id: a.id || "", value, getAttribute: k => a[k] || null, classList: {contains: () => false}, closest() { return this; }});
  return {
    html: () => app.innerHTML, storage, bets: () => JSON.parse(storage.spm_bets_v1 || "[]"),
    click: a => events.click({target: node(a)}),
    type: (k, v) => events.input({target: node({"data-act": "form-text", "data-k": k}, v)}),
    pick: (k, v) => events.change({target: node({"data-act": "form-pick", "data-k": k}, v)}),
    async push(d) { current = clone(d); events.click({target: node({id: "refreshBtn"})}); await settle(); await settle(); }
  };
}
const view = v => ({"data-act": "view", "data-v": v});
const bet = o => Object.assign({id: "b1", key: "nfl:1", sport: "nfl", matchup: "GB @ CHI", start: null, market: "spread", side: "CHI", line: -2.5, price: -110, book: "X", stake: 11, kind: "paper", at: new Date().toISOString(), status: "open", close: null}, o);
const finished = (h, a) => game({start_utc: new Date(Date.now() - 4 * HOUR).toISOString(), result: {home_score: h, away_score: a}});

(async () => {
  // A clean signal is a pick, with a price floor at which cautious EV reaches zero.
  let a = await launch(snap([game()], [signal()]));
  assert.match(a.html(), /1 game with an edge/);
  assert.match(a.html(), /If the price is worse than -146, pass/);
  assert.match(a.html(), /\$6\.00/);

  // Each safety rule turns the same signal into a non-pick, even if the snapshot stakes it.
  for (const [s, g, why] of [
    [signal({dq: "degraded"}), game({data_quality_badge: "degraded", data_quality_reasons: ["league_injuries"]}), /incomplete data for this game \(the injury report is missing\)/],
    [signal({p_indep: .83}), game(), /25 points apart/],
    [signal({ev_cons: -.01}), game(), /uncertainty is counted/],
    [signal({stake_fraction: 0}), game(), /too small to stake/]
  ]) {
    const x = await launch(snap([g], [s]));
    assert.match(x.html(), /No edges right now/);
    x.click({"data-act": "signals-view"});
    assert.match(x.html(), why);
    assert.match(x.html(), /0\.00% \/ 5\.0% cap/);
  }
  const stale = snap([game()], [signal()]); stale.meta.generated_at_et = new Date(Date.now() - 2 * HOUR).toISOString();
  assert.match((await launch(stale)).html(), /No edges right now/);

  // Quarantined signals are explained, not hidden.
  const q = await launch(snap([game({suspects: [{market: "moneyline", side: "CHI", price: -140, book_display: "BetMGM", raw_model_prob: .9, model_prob: .7, market_prob: .58, conservative_ev: .1}]})], []));
  assert.match(q.html(), /1 idea the app ruled out/);

  // Two picks on one game are flagged as correlated.
  assert.match((await launch(snap([game()], [signal(), signal({market: "spread", line: -3.5})]))).html(), /Treat them as one bet/);

  // Badges: team colors, readable text, player initials, and a safe fallback for unknown teams.
  const pl = await launch(snap([game({drivers: ["OUT: GB Sam O'Neil-Jones (-2.3pts)"], scenarios: [{player: "Al Bo", team: "CHI", status: "Questionable"}], away: {abbr: "ZZZ", name: "New Team"}})], []));
  pl.click({"data-act": "toggle", "data-id": "nfl:1"});
  assert.match(pl.html(), /background:#0B162A;border-color:#C83803;color:#fff">CHI</);
  assert.match(pl.html(), /background:#334766[^>]*>ZZZ</); assert.match(pl.html(), />AB<\/span>/); assert.match(pl.html(), /Sam O&#39;Neil-Jones<\/b><small>GB · Out/);

  // Uploaded images replace only the matching badge; other files are ignored.
  const im = await launch(snap([game({drivers: ["OUT: GB Sam O'Neil-Jones (-2.3pts)"]})], []), {}, "", ["images/NFL-GB.png", "images/nfl-sam-oneil-jones.jpg", "images/README.md", "images/nfl-chi.html"]);
  im.click({"data-act": "toggle", "data-id": "nfl:1"});
  assert.match(im.html(), /src="\.\/images\/NFL-GB\.png"/); assert.match(im.html(), /face" src="\.\/images\/nfl-sam-oneil-jones\.jpg"/);
  assert.match(im.html(), /color:#fff">CHI</); assert.doesNotMatch(im.html(), /chi\.html/);

  // Book comparison marks the best price on each side.
  a.click({"data-act": "toggle", "data-id": "nfl:1"});
  assert.match(a.html(), /class="best">−3\.5 -105/);
  assert.match(a.html(), /class="best">\+3\.5 -105/);

  // Log from a pick; it prefills and saves.
  a.click({"data-act": "log-signal", "data-id": "nfl:1|moneyline|CHI"});
  assert.match(a.html(), /value="-140"/);
  a.type("price", "-50"); a.click({"data-act": "form-save"});
  assert.match(a.html(), /Enter American odds/); assert.equal(a.bets().length, 0);
  a.type("price", "-138"); a.click({"data-act": "form-save"});
  assert.equal(a.bets().length, 1); assert.equal(a.bets()[0].price, -138); assert.equal(a.bets()[0].kind, "paper");

  // Hand-entered spread: choosing a side fills that side's quote.
  a.click({"data-act": "form-open"}); a.pick("market", "spread"); a.pick("side", "CHI");
  assert.match(a.html(), /value="-3\.5"/); assert.match(a.html(), /value="-105"/);
  a.type("line", ""); a.click({"data-act": "form-save"}); assert.match(a.html(), /Enter the line you got/);
  a.click({"data-act": "form-cancel"});

  // Settlement for every market and side, including pushes.
  const cases = [
    [{market: "spread", side: "CHI", line: -2.5}, 24, 20, "W"], [{market: "spread", side: "CHI", line: -4}, 24, 20, "P"], [{market: "spread", side: "GB", line: 3.5}, 24, 20, "L"], [{market: "spread", side: "GB", line: 4.5}, 24, 20, "W"],
    [{market: "moneyline", side: "GB", line: null}, 24, 20, "L"], [{market: "moneyline", side: "GB", line: null}, 20, 20, "P"],
    [{market: "total", side: "over", line: 43.5}, 24, 20, "W"], [{market: "total", side: "under", line: 43.5}, 24, 20, "L"], [{market: "total", side: "under", line: 44}, 24, 20, "P"]
  ];
  for (const [b, h, w, want] of cases) {
    const x = await launch(snap([finished(h, w)], []), {spm_bets_v1: JSON.stringify([bet(b)])}, "#bets");
    assert.equal(x.bets()[0].status, want, JSON.stringify(b));
  }

  // Line comparison: better points beat the close; same line falls back to price.
  for (const [b, text] of [
    [{line: -2.5}, /up">\+1 pts/], [{line: -4.5}, /down">−1 pts/], [{side: "GB", line: 4.5}, /up">\+1 pts/],
    [{market: "total", side: "over", line: 44.5}, /up">\+1 pts/], [{market: "total", side: "under", line: 44.5}, /down">−1 pts/],
    [{line: -3.5, price: 110}, /up">\+5\.0%/], [{market: "moneyline", side: "GB", line: null, price: 151}, /up">\+5\.4%/]
  ]) {
    const x = await launch(snap([finished(24, 20)], []), {spm_bets_v1: JSON.stringify([bet(b)])}, "#bets");
    assert.match(x.html(), text, JSON.stringify(b));
  }

  // Yesterday's bets settle from the finished-games list, in either stored total order.
  const legacy = snap([game({event_id: "2"})], [], {recent: [finished(24, 20)]}); legacy.meta.total_probability_order = "under_over";
  let r = await launch(legacy, {spm_bets_v1: JSON.stringify([bet({market: "total", side: "under", line: 45.5, price: 100})])}, "#bets");
  assert.equal(r.bets()[0].status, "W"); assert.equal(r.bets()[0].close.p, .48);
  assert.match(r.html(), /\+\$11\.00/);

  // A manual result is never overwritten; delete takes two taps.
  r.click({"data-act": "bet-set", "data-id": "b1", "data-k": "V"}); await r.push(legacy);
  assert.equal(r.bets()[0].status, "V");
  r.click({"data-act": "bet-del", "data-id": "b1"}); assert.equal(r.bets().length, 1);
  r.click({"data-act": "bet-del", "data-id": "b1"}); assert.equal(r.bets().length, 0);

  // The daily limit counts real money only, then hides picks and blocks new bets.
  const lost = k => JSON.stringify([bet({kind: k, status: "L", stake: 60, settledAt: new Date().toISOString()})]), limit = JSON.stringify({dailyLimit: 50});
  assert.match((await launch(snap([game()], [signal()]), {spm_bets_v1: lost("paper"), spm_guard_v1: limit})).html(), /with an edge/);
  const l = await launch(snap([game()], [signal()]), {spm_bets_v1: lost("real"), spm_guard_v1: limit});
  assert.match(l.html(), /reached your \$50\.00 loss limit/); assert.doesNotMatch(l.html(), /with an edge/);
  l.click({"data-act": "form-open"}); assert.doesNotMatch(l.html(), /Save bet/); assert.match(l.html(), /data-act="limit" disabled/);

  // A break needs two taps, survives reload and hides picks.
  const c = await launch(snap([game()], [signal()]), {}, "#bets");
  c.click({"data-act": "cool", "data-k": "1"}); assert.equal(c.storage.spm_guard_v1, undefined);
  c.click({"data-act": "cool", "data-k": "1"});
  const c2 = await launch(snap([game()], [signal()]), c.storage);
  assert.match(c2.html(), /on a break until/); assert.match(c2.html(), /1-800-MY-RESET/);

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
  assert.match(w.html(), /CHI −3\.5 \+105<\/b><small>Book2 · \+2\.5% vs 2 other books/); assert.match(w.html(), /No edges right now/);
  w.click({"data-act": "log-price", "data-id": "nfl:1|spread|CHI"}); assert.match(w.html(), /value="\+105"/); assert.match(w.html(), /value="Book2"/);
  for (const bad of [[...fairBooks, q3([110, -110])], [fairBooks[0], q3([125, 105])], [...fairBooks, q3([125, 105], -2.5)], [...fairBooks, q3([125, 105], -3.5, true)], [...fairBooks, q3([140, 125])]])
    assert.doesNotMatch((await launch(watch(bad))).html(), /Prices to watch/, JSON.stringify(bad));
  assert.doesNotMatch((await launch(watch([...fairBooks, q3([125, 105])], {start_utc: new Date(Date.now() - HOUR).toISOString()}))).html(), /Prices to watch/);

  // Automatic record: shown on the Record tab, and honest about small samples.
  const st = {graded: 3, w: 2, l: 1, p: 0, units: .9, roi: .3, beat_close: 2, close_n: 3};
  const led = {started_at: new Date().toISOString(), open: 2, all: st, by_sport: {nfl: st}, latest: [{sport: "nfl", matchup: "GB @ CHI", market: "spread", side: "CHI", line: -3.5, price: 105, book: "<b>X", status: "W", score: "GB 20, CHI 27"}]};
  const rec = await launch(snap([game()], [], {price_watch: led}), {}, "#perf");
  assert.match(rec.html(), /2-1-0/); assert.match(rec.html(), /\+30\.0%/); assert.match(rec.html(), /Too few to judge/); assert.match(rec.html(), /&lt;b&gt;X/);
  assert.match((await launch(snap([game()], []), {}, "#perf")).html(), /starts with the next update/);

  // Calculator answers in plain words, and its stake respects the 1% limit.
  const cal = await launch(snap([game()], []), {}, "#calc");
  assert.match(cal.html(), /Worth it if your 55% is right\. You'd expect to make \$5\.00 per \$100/); assert.match(cal.html(), /Suggested stake<\/div><div class="v">\$10\.00/);

  // Upcoming cards: best price per side, our number above the market's, and the opening line only if it moved.
  const upCard = async o => (await launch(snap([game(o)], []))).html();
  let uc = await upCard({movement: {spread_open: -2.5, spread_now: -3.5, total_open: 45.5, total_now: 45.5}});
  assert.match(uc, /<b>−3\.5<\/b><small>-105/); assert.match(uc, /Our number<\/th><td>CHI −4<\/td><td>44<\/td><td>CHI 60%/);
  assert.match(uc, /Line now<\/th><td>CHI −3\.5<\/td><td>45\.5<\/td><td>CHI 58%/); assert.match(uc, /Opened<\/th><td>CHI −2\.5/);
  assert.doesNotMatch(await upCard({}), /Opened/);
  assert.match(await upCard({markets: []}), /Our number<\/th><td>CHI −4/);

  // Finished cards: score, our score, what covered, and whether our side won. We had CHI by 4 and 44 against −3.5 and 45.5.
  const fin = async (h, a) => (await launch(snap([finished(h, a)], []))).html();
  let fc = await fin(27, 20);
  assert.match(fc, /27<\/td><td>24<\/td>/); assert.match(fc, /20<\/td><td>20<\/td>/);
  const row = (x, name) => x.match(new RegExp('<tr><th scope="row">' + name + "</th>.*?</tr>"))[0];
  assert.match(row(fc, "Spread"), /CHI −4<\/td><td>CHI −3\.5<\/td><td>CHI −3\.5<.*✓/); assert.match(row(fc, "Total"), /47 Over<.*✗/); assert.match(row(fc, "Winner"), /CHI<.*✓/);
  assert.match(fc, /<b>1-0<\/b> on spreads, <b>0-1<\/b> on totals and <b>1-0<\/b>/); assert.match(fc, /spread 3 \(line 4\), total 3 \(line 2\)/);
  fc = await fin(20, 24); assert.match(row(fc, "Spread"), /GB \+3\.5<.*✗/); assert.match(row(fc, "Total"), /44 Under<.*✓/); assert.match(row(fc, "Winner"), /GB<.*✗/);
  fc = await fin(21, 21); assert.match(row(fc, "Winner"), /Tie<\/td><td>—/);

  // Yesterday's games stay available, with projections, below today's.
  const past = Object.assign(finished(27, 20), {event_id: "77", start_utc: new Date(Date.now() - 30 * HOUR).toISOString()});
  fc = (await launch(snap([game()], [], {recent: [past, Object.assign({}, past, {event_id: "78", proj: undefined})]}))).html();
  assert.match(fc, /Results from \w+day \(1\)/); assert.ok(fc.indexOf('data-game="nfl:1"') < fc.indexOf('data-game="nfl:77"')); assert.ok(!fc.includes('data-act="save" data-id="nfl:77"'));

  // Your own bets show on the game.
  fc = (await launch(snap([finished(27, 20)], []), {spm_bets_v1: JSON.stringify([bet({side: "GB", line: 3.5})])})).html();
  assert.match(fc, /Your paper bet: <b>GB \+3\.5 -110<\/b><\/span><b class="miss">Lost/);

  // Upcoming games come before ones that have started or finished.
  const order = (await launch(snap([finished(24, 20), game({event_id: "9"})], []))).html();
  assert.ok(order.indexOf('data-game="nfl:9"') < order.indexOf('data-game="nfl:1"')); assert.ok(order.indexOf(">Upcoming<") < order.indexOf(">Final<"));

  // Text from stored data is escaped.
  const evil = await launch(snap([game()], []), {spm_bets_v1: JSON.stringify([bet({book: "<img src=x onerror=1>"})])}, "#bets");
  assert.doesNotMatch(evil.html(), /<img/);
  console.log("Bet log tests passed: verdict rules, price floor, settlement, line comparison, limits, breaks, changes, escaping.");
})().catch(e => { console.error(e); process.exitCode = 1; });
