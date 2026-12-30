"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs"), path = require("node:path"), vm = require("node:vm");
const Date = require("./fixed-clock")("2026-12-30T17:00:00Z");
const src = fs.readFileSync(path.join(__dirname, "../app.js"), "utf8");
const ctx = {
  window: {}, location: { hash: "" }, history: {}, localStorage: { getItem() { return null; } },
  document: { readyState: "loading", addEventListener() {}, querySelector() { return null; } },
  setTimeout, clearTimeout, setInterval() {}, Date, Intl, console
};
vm.runInNewContext(src.replace('  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", boot);',
  '  window.check = { state, dailyFive, injuryLine }; if (true) {}'),ctx);
const { state, dailyFive, injuryLine } = ctx.window.check;
const t = {rank:1,team:"AA",game:"nba:1",sport:"nba",home:"BB",away:"AA",start:"2026-12-31T01:00:00Z",
  player:"Test <name>",stat:"ast",side:"over",line:5.5,book:"FanDuel",price:110,limit:-110,
  entry:"2026-12-30T16:05:00Z",probability:.54,peers:.49,proj:6.5};
const r = {w:0,l:0,p:0,units:0,void:0,closed:0,cv:null,roi:null};
state.dailyFive = {since:t.entry, day:"2026-12-30",today:[t],recent:[t], records:{all:r,nba:r,nhl:r},calibration:{}};
assert.match(dailyFive("all",false),/Testing/);
assert.match(dailyFive("all",false),/Price unconfirmed/);
assert.match(dailyFive("all",false),/Test &lt;name&gt;/);
assert.doesNotMatch(dailyFive("nhl",false),/FanDuel/);
state.props = { generated_at:new Date().toISOString(),games:{"nba:1":{[t.player]:{stats:{ast:{books:[{book:"FanDuel",line:5.5,over:-115}]}}}}}};
assert.match(dailyFive("nba",false),/Below price limit/);
assert.match(dailyFive("nba",false),/\+110/);
state.dailyFive.day = "2026-12-29";
assert.equal(dailyFive("all",false),"");
assert.match(dailyFive("all",true),/Top 5 record/);
assert.match(injuryLine({sport:"ncaab",home:{abbr:"AA"},away:{abbr:"BB"},injury_report:[],
  conference_report:{label:"ACC · Initial",published:t.entry,checked:t.entry}}),/ACC · Initial/);
console.log("Daily Top 5 and conference report UI passed");
