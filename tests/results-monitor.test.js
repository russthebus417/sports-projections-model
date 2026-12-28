"use strict";
const test=require("node:test"),assert=require("node:assert/strict"),fs=require("node:fs"),vm=require("node:vm"),path=require("node:path");
const source=fs.readFileSync(path.join(__dirname,"../app.js"),"utf8"),errors=[];
const sandbox={document:{readyState:"loading",addEventListener(){}},console:{...console,error:(...a)=>errors.push(a)},Date,Intl,Math};
vm.runInNewContext(source.replace(/\}\)\(\);\s*$/, "globalThis.t={state,resultsMonitorBlock,renderResults,monitorMetricSummary,monitorSum,companionClick};})();"),sandbox);
const t=sandbox.t;
const a={n:10,days:3,model:4,books:5,mix:4.8,closer:6,books_closer:3,ties:1,model_hits:0,model_picks:0,books_hits:0,books_picks:0,model_bias:1,books_bias:-1};
const win={...a,model:20,books:25,mix:24,model_hits:7,model_picks:10,books_hits:5,books_picks:10};
const p={w:7,l:3,p:1,void:1,open:2,units:3,games:2,max_per_game:8,close_n:8,close_positive:5,close_sum:.1,moved_n:2,moved_positive:1};
function block(plays={}){return {games:12,paired_games:10,finished:10,pending:2,overdue:1,accuracy:{margin:a,total:a,win},plays};}
function reset(){
 errors.length=0;
 const report={version:1,generated_at:new Date().toISOString(),sources:{projections:new Date().toISOString(),forecasts:new Date().toISOString(),props:new Date().toISOString(),price_watch:new Date().toISOString(),timing:new Date().toISOString()},
   periods:{today:{from:"2026-12-28",to:"2026-12-28",sports:{}},
   yesterday:{from:"2026-12-27",to:"2026-12-27",sports:{nba:block({model_props:p})}},
   week:{from:"2026-12-22",to:"2026-12-28",sports:{nba:block({model_props:p,prop_price:p}),nhl:block({main_price:p,tracked_early:p})}},
   month:{from:"2026-11-29",to:"2026-12-28",sports:{}},
   all:{from:null,to:"2026-12-28",sports:{nba:block({model_props:p})},evidence:[{sport:"nba",market:"margin",version:"v1",n:10,days:3,model:4,books:5,mix:4.8,review_ready:false}]}},
   timing:[{sport:"nba",metric:"margin",model_version:"v1",window:"2-6h",actual:{n:3,errors:{market:5,model:4,blend15:4.7}},direction:{moved:2,toward_model:1}}],minimum_games:200,minimum_days:30};
 Object.assign(t.state,{resultSport:"all",resultPeriod:"week",resultMarket:"all",resultsTab:"russdex",open:{},myPicks:[],propResults:null,data:{meta:{},slate:[],recent:[],results_monitor:report}});
}
test("main monitor renders readable date ranges and retains detailed results without overlapping categories",()=>{
 reset();
 const html=t.renderResults(),i=html.indexOf('id="results-monitor"'),end=html.indexOf('id="monitor-validation"');
 assert.ok(i>0&&end>i);
 const overview=html.slice(i,end);
 for(const key of ["today","yesterday","week","month","all"])assert.match(overview,new RegExp('data-k="'+key+'"'));
 assert.match(overview,/Correct outcomes/);
 assert.match(overview,/14 of 20/);
 assert.match(overview,/20\.0% smaller/);
 assert.match(overview,/7–3–1 · \+27\.3%/);
 assert.match(overview,/11 graded plays across 2 games/);
 assert.match(overview,/5\/8 better closes/);
 assert.match(overview,/Tracked only/);
 assert.match(overview,/Records by type are not combined/);
 assert.match(html,/Still learning/);
 assert.match(html,/200 paired games/);
 assert.match(html,/Best time to forecast/);
 assert.match(html,/More details/);
 assert.doesNotMatch(html,/couldn't load|NaN|undefined/);
 assert.deepEqual(errors,[]);
});
test("time range and sport filters isolate only that cohort and persist open disclosures",()=>{
 reset();t.state.resultPeriod="yesterday";t.state.resultSport="nba";t.state.open["m:monitor-model_props"]=true;
 let html=t.resultsMonitorBlock("nba");
 assert.match(html,/data-k="yesterday" aria-pressed="true"/);
 assert.match(html,/7 of 10/);assert.match(html,/4\.0 points/);
 assert.match(html,/<details class="monitor-disclosure" open><summary data-act="more" data-id="monitor-model_props"/);
 assert.doesNotMatch(html,/Better game prices|Better player prices/);
 html=t.resultsMonitorBlock("nhl");
 assert.match(html,/No official recorded plays/);assert.doesNotMatch(html,/7–3–1/);
 t.state.resultPeriod="today";
 html=t.resultsMonitorBlock("all");
 assert.match(html,/No paired forecasts yet/);
 assert.match(html,/No official recorded plays/);
 assert.doesNotMatch(html,/NaN|undefined/);
});
test("old snapshots still render legacy Results and report behind rather than inventing stats",()=>{
 reset();t.state.data.results_monitor.sources.props="2000-01-01T00:00:00Z";
 assert.match(t.resultsMonitorBlock("all"),/1 source behind/);
 t.state.data.results_monitor.sources.projections="2000-01-01T00:00:00Z";
 assert.match(t.resultsMonitorBlock("all"),/Behind/);
 delete t.state.data.results_monitor;
 assert.equal(t.resultsMonitorBlock("all"),"");
 assert.match(t.renderResults(),/Official record/);
});
