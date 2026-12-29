"use strict";
const test=require("node:test"),assert=require("node:assert/strict"),fs=require("node:fs"),vm=require("node:vm"),path=require("node:path");
const s=fs.readFileSync(path.join(__dirname,"../app.js"),"utf8"),sandbox={document:{readyState:"loading",addEventListener(){}},console,Date,Intl,Math};
vm.runInNewContext(s.replace(/\}\)\(\);\s*$/, "globalThis.t={state,mdNewsReview};})();"),sandbox);
const t=sandbox.t;
function setup(){
 const now=new Date().toISOString();
 return {sport:"ncaaf",event_id:"1",home:{abbr:"VT"},away:{abbr:"ARMY"},
  news_review:{version:1,status:"reports_found",fresh:true,checked_at:now,markets:["total","moneyline"],
  reports:[{title:"Virginia Tech ready for wind, rain vs. Army",publisher:"Reporter",url:"https://news.google.com/rss/articles/1",published_at:now,scope:"matchup"},{title:"<script>bad</script>",url:"javascript:alert(1)",scope:"team"}],
  evidence:{availability:{reports:[{team:"VT",player:"Player One",status:"Out",source:"Two trackers"}],changes:{home_win_prob:{before:.497,current:.4822,delta:-.0148}}},
  weather:{status:"outdoor",venue:"Stadium",wind_speed_10m:22.5,wind_gusts_10m:53.2,temperature_2m:45.3,precipitation_probability:99,captured_at:now,test:{total:{baseline:52.23,challenger:49.4,delta:-2.83}}}}}};
}
test("shows research-adjusted number, weather and linked news separately from production",()=>{
 const g=setup(),h=t.mdNewsReview(g,{market:"total",line:43.5});
 assert.match(h,/Weather-adjusted test total: 49\.4/);
 assert.match(h,/52\.2 → 49\.4/);
 assert.match(h,/5\.9 points from the market line/);
 assert.match(h,/not yet used to change the live model/);
 assert.match(h,/23 mph wind/);assert.match(h,/Player One/);
 assert.match(h,/https:\/\/news.google.com/);
 assert.doesNotMatch(h,/javascript:alert|<script>/);
 assert.match(h,/Headlines are leads, not verified facts/);
});
test("already-priced availability shown; no report is not confirmation, stale or unavailable is explicit",()=>{
 const g=setup(),r={market:"moneyline"};
 assert.match(t.mdNewsReview(g,r),/Home win chance: 49\.7% → 48\.2%/);
 g.news_review.reports=[];g.news_review.status="no_relevant_reports";
 assert.match(t.mdNewsReview(g,r),/No matching headlines/);
 assert.match(t.mdNewsReview(g,r),/No news does not confirm/);
 g.news_review.checked_at="2000-01-01T00:00:00Z";
 assert.match(t.mdNewsReview(g,r),/News check out of date/);
 g.news_review.status="unavailable";assert.match(t.mdNewsReview(g,r),/Search unavailable/);
 assert.equal(t.mdNewsReview(g,{market:"spread"}),"");
 delete g.news_review;assert.equal(t.mdNewsReview(g,r),"");
});

test("a large move is not assumed to be news",()=>{
 const g=setup();g.news_review.version=3;g.news_review.movement={total:{opening:51.5,current:43.5,delta:-8}};
 g.news_review.status="no_relevant_reports";g.news_review.reports=[];
 const h=t.mdNewsReview(g,{market:"total",line:43.5});
 assert.match(h,/Large market move/);assert.match(h,/51\.5 → 43\.5/);assert.match(h,/cause has not been confirmed/);
 assert.match(h,/No news does not confirm/);
});

test("player history gives actual production but does not call prior passer the starter",()=>{
 const g=setup();g.news_review.evidence.availability.player_context={research_only:true,players:[{team:"D",player:"<b>Player</b>",coverage:"recorded_history",recorded_last5:2,team_games:5,last_recorded:"2026-11-28",recent:{tackles:8,sacks:1}}],quarterbacks:[{team:"D",confirmed_starter:false,candidates:[{name:"Backup",season_pass_attempts:44,season_pass_yards:299,season_pass_td:3,season_pass_int:2}]}]};
 const h=t.mdNewsReview(g,{market:"total",line:43.5});
 assert.match(h,/Player history/);assert.match(h,/2 of 5 recent team games/);assert.match(h,/8 tackles/);
 assert.match(h,/starter not confirmed/);assert.match(h,/44 season pass attempts/);
 assert.doesNotMatch(h,/<b>Player<\/b>/);
 assert.match(h,/not a confirmed missed game/);
});

test("book investigation distinguishes actual forecast gap from causal clues",()=>{
 const g=setup();g.news_review.version=4;
 g.news_review.investigation={total:{remaining_gap:6.0,before_gap:8.7,gap_units:"points",book_count:2,range:0,books:[{name:"DraftKings",value:43.5},{name:"<book>",value:43.5}],market_notes:["Books moved together."],timing_clues:["Report before move."]}};
 const h=t.mdNewsReview(g,{market:"total",line:43.5});
 assert.match(h,/Remaining model–market gap/);assert.match(h,/6\.0 points/);assert.match(h,/2 current books agree/);
 assert.match(h,/clues, not proof/);assert.match(h,/&lt;book&gt;/);assert.doesNotMatch(h,/<book>/);
});

test("unit and pace context displays known vs unknown and no untested points",()=>{
 const g=setup();g.news_review.version=5;
 g.news_review.evidence.availability.unit_exposure={units:[{team:"D",unit:"offensive_line",label:"Offensive line",out_count:2,recent_regulars_out:1,unknown_count:1}],players:[{team:"D",unit:"offensive_line",player:"Known",coverage:"prior_starts",starts:5,covered_games:5},{team:"D",unit:"offensive_line",player:"Unknown",coverage:"partial_history"}]};
 g.news_review.evidence.availability.pace_context={D:{prior_offensive_plays:60,recent_offensive_plays:70,prior_combined_plays:120,recent_combined_plays:140}};
 const h=t.mdNewsReview(g,{market:"total",line:43.5});
 assert.match(h,/Missing starters by position group/);assert.match(h,/5 of 5 recent games started/);assert.match(h,/Starting history incomplete/);
 assert.match(h,/60\.0 → 70\.0 offensive plays\/game/);assert.match(h,/not yet included in the forecast/);
});

test("live goalie and availability evidence is not a second adjustment",()=>{
 const g=setup();g.news_review.version=6;
 g.news_review.evidence.live_player_inputs={kind:"goalies",teams:{PHI:{name:"Backup",status:"confirmed",source:"Daily Faceoff",prior_name:"Usual",gsax60:-.3,opponent_raw_goals_delta:.51},BOS:{name:"<unknown>",status:"expected"}}};
 const h=t.mdNewsReview(g,{market:"total",line:43.5});
 assert.match(h,/Player inputs already used/);assert.match(h,/Reported confirmed starter — used in forecast/);assert.match(h,/Usual → Backup/);assert.match(h,/not additive changes/);assert.doesNotMatch(h,/<unknown>/);
 g.news_review.evidence.live_player_inputs={kind:"availability",teams:{PHI:{players:[{player:"Unmatched",source:"unmatched_lineup_history",component_points:null}],qb:{market_listing_lead:"New QB",reference_qb:"Old QB"}}}};
 const h2=t.mdNewsReview(g,{market:"total",line:43.5});
 assert.match(h2,/no starter switch based on this alone/);assert.match(h2,/No separate quantified effect/);assert.match(h2,/Player not matched to lineup history/);
});

test("NHL incomplete coverage and MLB verified batting-order research are explicit",()=>{
 const g=setup();g.sport="nhl";g.ice_diamond_inputs={skater_coverage:{home:{reported:1,rated:0,players:[{name:"Missing <skater>",coverage:"unmatched_or_ambiguous",position:"D",status:"Out"}]},away:{reported:0,rated:0}}};
 let h=t.mdNewsReview(g,{market:"total",line:43.5});
 assert.match(h,/Skater availability and usage/);assert.match(h,/0 of 1 reported skaters rated/);assert.match(h,/impact unknown/);assert.doesNotMatch(h,/<skater>/);
 g.sport="mlb";g.ice_diamond_inputs={batting_orders:{home:{status:"posted",rated:8,players:[{name:"Batter",ops:.805},{name:"Unknown",ops:null}]},away:{status:"not_posted"}}};
 h=t.mdNewsReview(g,{market:"total",line:8.5});
 assert.match(h,/Posted batting orders/);assert.match(h,/8\/9 hitters rated/);assert.match(h,/No reliable rating/);assert.match(h,/Order not posted/);
});
