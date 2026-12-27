"use strict";
const assert = require("node:assert/strict"), vm = require("node:vm"), fs = require("node:fs"), path = require("node:path");
let source = fs.readFileSync(path.join(__dirname, "../app.js"), "utf8");
const entry = '  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", boot);';
assert(source.includes(entry));
source = source.replace(entry, "  globalThis.qc = {normalizeDashboard, totalOrderKnown, state, pulseBlock, watchFlags};\n" + entry);
const context = {document: {readyState: "loading", addEventListener() {}}, console, Date, Intl};
vm.createContext(context);
vm.runInContext(source, context);
const {normalizeDashboard, totalOrderKnown, state, pulseBlock, watchFlags} = context.qc;
function game(sport, id, a, b, p, explicit) {
  return {sport, event_id: id, away: {abbr: a, name: a}, home: {abbr: b, name: b},
    start_utc: new Date(Date.now()+3600000).toISOString(), status: "STATUS_SCHEDULED",
    ...(explicit ? {total_probability_order: explicit} : {}),
    proj: {margin_home: 3, total: 57, home_score: 30, away_score: 27, home_win_prob: .6},
    markets: [{market: "total", side_labels: {a: "over", b: "under"}, model: {prob_a: p, prob_b: 1-p},
      consensus: {line: 48.5, fair_prob_a: p, fair_prob_b: 1-p}, market_informed: {prob_a: p, prob_b: 1-p}}]};
}
const pro = game("nba","1","A","B",.3), cfb = game("ncaaf","2","C","D",.7), cbb = game("ncaab","3","E","F",.7,"over_under");
const historical = game("ncaaf","4","G","H",.72);
const d = {meta: {total_probability_order: "under_over"}, slate: [pro, cfb, cbb], recent: [historical], consolidated_discrepancies: []};
state.data = normalizeDashboard(d);
for (const g of d.slate) {
  assert(Math.abs(g.markets[0].model.prob_a-.7)<1e-8, g.sport);
  assert(Math.abs(g.markets[0].consensus.fair_prob_a-.7)<1e-8, g.sport);
  assert(totalOrderKnown(g.markets[0]));
}
assert.equal(historical.markets[0].model.prob_a,.72);
normalizeDashboard(d);
assert.equal(pro.markets[0].model.prob_a,.7, "a second normalization must not reverse already normalized pro data");
const unknown = {meta: {}, slate: [game("nba","5","I","J",.5)], consolidated_discrepancies: []};
normalizeDashboard(unknown);
assert.equal(totalOrderKnown(unknown.slate[0].markets[0]), false);
const flag = (g,book) => ({sport:g.sport, matchup:g.away.abbr+" @ "+g.home.abbr, start_utc:g.start_utc, market:"total", side:"over", line:48.5, price:110, book,status:"open"});
d.price_watch = {all:{w:2,l:0},by_sport:{nba:{w:2,l:0}},latest:[flag(pro,"FanDuel"),flag(cfb,"Caesars")]};
state.sport = "ncaaf";
state.books = ["Caesars"];
const card = () => pulseBlock().split('<div class="pulse-card watch">')[1].split('<div class="pulse-card">')[0];
assert(card().includes("Caesars") && !card().includes("FanDuel"), "sport-scoped Price Watch");
assert.equal(watchFlags(pro).length,0,"unselected book cannot appear as an open flag");
state.books = ["FanDuel"];
assert(card().includes("No open Price Watch flags for this selection."));
state.sport = "nba";
assert(card().includes("FanDuel") && !card().includes("Caesars"));
console.log("Publication QC UI tests passed: mixed orders, historical and repeated normalization, unknown order, sport and book filtering.");
