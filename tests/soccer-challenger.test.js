"use strict";
const test=require("node:test"),assert=require("node:assert/strict"),fs=require("node:fs"),vm=require("node:vm"),path=require("node:path");
const s=fs.readFileSync(path.join(__dirname,"../app.js"),"utf8"),sandbox={document:{readyState:"loading",addEventListener(){}},console,Date,Intl,Math};
vm.runInNewContext(s.replace(/\}\)\(\);\s*$/, "globalThis.t={state,soccerResearchCard,soccerChallengerResults,mdNewsReview};})();"),sandbox);
const t=sandbox.t;
test("availability test presents a drill-down, not a production change",()=>{
 const p={home_win_prob:.4,draw_prob:.3,away_win_prob:.3,home_score:1.3,away_score:1.1};
 const g={home:{abbr:"HUL"},away:{abbr:"LEE"},proj:p,soccer_research:{checked_at:new Date().toISOString(),availability:{status:"checked",players:[{side:"home",name:"<script>",status:"Injured",chance:0,season_minutes:700}]},variants:{ridge2:p},lineup:{status:"not_due"}}};
 const h=t.soccerResearchCard(g);
 assert.match(h,/<details/);assert.match(h,/0% next-round chance/);assert.match(h,/tests below don’t change our number/);assert.doesNotMatch(h,/<script>/);assert.match(h,/Team ratings/);
 g.soccer_research.checked_at="2000-01-01T00:00:00Z";assert.match(t.soccerResearchCard(g),/out of date/);
});
test("prospective results show pending rather than invented accuracy",()=>{
 t.state.data={soccer_challenger_results:{variants:{ridge2:{graded:0,pending:2,changed:2,probability_error:{baseline:null,test:null}}}}};
 assert.match(t.soccerChallengerResults("soccer"),/0 graded · 2 pending/);assert.match(t.soccerChallengerResults("all"),/Waiting for completed/);assert.equal(t.soccerChallengerResults("nba"),"");
});
test("both news schema versions render",()=>{
 const g={news_review:{version:2,markets:["total"],checked_at:new Date().toISOString(),fresh:true,status:"no_relevant_reports"}};
 assert.match(t.mdNewsReview(g,{market:"total"}),/No matching headlines/);
});
