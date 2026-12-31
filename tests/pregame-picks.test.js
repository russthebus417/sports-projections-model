"use strict";
const test = require("node:test"), assert = require("node:assert/strict");
const fs = require("node:fs"), path = require("node:path"), vm = require("node:vm");
const fixedClock = require("./fixed-clock");
const root = path.join(__dirname, "..");
const community = fs.readFileSync(path.join(root, "community.js"), "utf8").replace(
  '  var localHost = "";', '  global.__test = {cstate,openPostModal,openPostPicker,submitPostPick};\n  var localHost = "";');
const parlays = fs.readFileSync(path.join(root, "parlays.js"), "utf8").replace("function renderSlip() {", "function renderSlip() { return;");
const app = fs.readFileSync(path.join(root, "app.js"), "utf8");
const flush = async () => { for (let i=0;i<12;i++) await new Promise(r=>setImmediate(r)); };

function setup(instant="2026-12-31T17:01:00Z") {
  const Base=fixedClock(instant);
  let now=Base.now();
  class Clock extends Base {
    constructor(...args){ super(...(args.length ? args : [now])); }
    static now(){return now;}
  }
  const game={sport:"ncaaf",event_id:"401874429",start_utc:"2026-12-31T17:00:00Z",status:"STATUS_SCHEDULED",result:null,
    away:{abbr:"FLA",name:"Florida Gators"},home:{abbr:"NEB",name:"Nebraska Cornhuskers"}};
  const id="ncaaf:401874429";
  const env={game,id,remote:"pre",fail:false,calls:[],urls:[]};
  const overlay={innerHTML:"",hidden:true,setAttribute(){},querySelector(){return null;}};
  const timers=new Map();let timer=0;
  const ctx={console,AbortController,Date:Clock,Intl,URL,URLSearchParams,
    setInterval(){return 0;},
    setTimeout(fn,ms){timers.set(++timer,fn);return timer;},
    clearTimeout(i){timers.delete(i);},
    localStorage:{getItem(){return null;},setItem(){},removeItem(){}},
    document:{readyState:"loading",activeElement:null,addEventListener(){},querySelector(){return null;},querySelectorAll(){return [];},
      getElementById(k){return k==="commPostOverlay"?overlay:null;}},
    async fetch(url){
      env.urls.push(String(url));
      if(env.fail) throw new Error("offline");
      const status=env.remote==="pre"
        ? {period:0,type:{state:"pre",name:"STATUS_SCHEDULED",completed:false}}
        : env.remote==="post"
          ? {period:4,type:{state:"post",name:"STATUS_FINAL",completed:true}}
          : {period:1,type:{state:"in",name:"STATUS_IN_PROGRESS",completed:false}};
      const c={id:game.event_id,status,competitors:[{homeAway:"away",score:"0"},{homeAway:"home",score:"0"}]};
      if(String(url).includes("scoreboard")) return {ok:true,json:async()=>({events:[{id:"600062421",competitions:[c]}]})};
      return {ok:true,json:async()=>({header:{id:game.event_id,competitions:[c]}})};
    }
  };
  ctx.RussdexCommunityHost={
    gameInfo(){return {game_id:id,sport:game.sport,away_abbr:game.away.abbr,home_abbr:game.home.abbr,
      away_name:game.away.name,home_name:game.home.name,start_utc:game.start_utc,status:game.status};},
    allGames(){return [game];},liveScores(){return {};}
  };
  ctx.window=ctx;
  vm.createContext(ctx);
  vm.runInContext(parlays,ctx);
  vm.runInContext(community,ctx);
  const t=ctx.__test,s=t.cstate;
  s.ready=true;s.session={user:{id:"one"}};s.profile={user_id:"one",username:"Tester"};
  const quote={game_id:id,market:"moneyline",side:"FLA",line:null,price:-115,book:"Caesars",updated_at:new Clock(now).toISOString(),is_stale:false};
  s.client={
    from(table){
      let isPast=false;
      const b={select(){return b;},eq(){return b;},in(){return b;},neq(){return b;},
        gt(){return b;},gte(){return b;},lte(){isPast=true;return b;},
        limit(){return b;},order(){return b;},abortSignal(){return b;},
        then(a,c){
          let data=[quote];
          if(table==="games"){
            const row={...ctx.RussdexCommunityHost.gameInfo(),status:"live",raw_status:game.status,quotes:[quote]};
            data=isPast?[row]:[];
          }
          return Promise.resolve({data}).then(a,c);
        }};
      return b;
    },
    async rpc(name,args){
      env.calls.push({name,args});
      if(name==="community_decimal_units")return {data:true};
      if(name==="get_live_line")return {data:{state:env.remote,quotes:[]}};
      if(name==="post_pick")return {data:{...args,line:null,price:args.p_displayed_price,book:"Caesars"}};
      return {data:null};
    }
  };
  Object.assign(env,{ctx,t,s,overlay,P:ctx.RussdexPregame,
    advance(ms){now+=ms;},
    leg(){return {game_id:id,sport:game.sport,away_abbr:"FLA",home_abbr:"NEB",start_utc:game.start_utc,
      market:"moneyline",side:"FLA",line:null,price:-115,book:"Caesars"};}
  });
  return env;
}

test("future games accept normal picks and parlay legs",async()=>{
  const e=setup("2026-12-31T16:59:59Z");
  await e.t.openPostModal(e.id);await flush();
  assert.match(e.overlay.innerHTML,/id="commSubmitPick"/);
  assert.equal(e.s.postLive,null);
  await e.t.submitPostPick();await flush();
  assert.ok(e.s.postMessage);
  assert.equal(e.calls.filter(c=>c.name==="post_pick").length,1);
  assert.equal(e.ctx.RussdexParlays.addLeg(e.leg()).ok,true);
  assert.equal(e.urls.length,0);
});

test("a game still pregame at 12:01 PM ET offers and posts a regular pick",async()=>{
  const e=setup();
  await e.t.openPostModal(e.id);await flush();
  assert.equal(e.s.postLive,null);
  assert.match(e.overlay.innerHTML,/Post pick/);
  assert.doesNotMatch(e.overlay.innerHTML,/Post live pick|This game hasn't started yet/);
  assert.match(e.overlay.innerHTML,/Add to parlay/);
  e.t.submitPostPick();await flush();
  assert.equal(e.calls.filter(c=>c.name==="post_pick").length,1);
  assert.equal(e.calls.filter(c=>c.name==="post_live_pick").length,0);
  assert.equal(e.ctx.RussdexParlays.addLeg(e.leg()).ok,true);
});

test("picker labels a delayed game as pregame",async()=>{
  const e=setup();
  await e.t.openPostPicker();await flush();
  assert.match(e.overlay.innerHTML,/Florida Gators @ Nebraska Cornhuskers/);
  assert.doesNotMatch(e.overlay.innerHTML,/comm-live-tag/);
});

for(const remote of ["in","post"]){
 test("locks regular picks and parlays when ESPN reports "+remote,async()=>{
  const e=setup();e.remote=remote;
  await e.t.openPostModal(e.id);await flush();
  assert.equal(e.P.isOpen(e.game),false);
  assert.equal(e.ctx.RussdexParlays.addLeg(e.leg()).ok,false);
  e.t.submitPostPick();await flush();
  assert.equal(e.calls.filter(c=>c.name==="post_pick").length,0);
 });
}

test("published live, final, postponed and canceled statuses lock even before scheduled time",async()=>{
 for(const status of ["live","STATUS_IN_PROGRESS","STATUS_HALFTIME","STATUS_FINAL","STATUS_POSTPONED","STATUS_CANCELED"]){
  const e=setup("2026-12-31T16:59:00Z");e.game.status=status;
  assert.equal(e.P.isOpen(e.game),false,status);
  assert.equal(e.ctx.RussdexParlays.addLeg(e.leg()).ok,false,status);
  await e.t.openPostModal(e.id);await flush();
  e.t.submitPostPick();await flush();
  assert.equal(e.calls.filter(c=>c.name==="post_pick").length,0,status);
 }
});

test("submitting rechecks status and rejects a game that started while the composer was open",async()=>{
 const e=setup();
 await e.t.openPostModal(e.id);await flush();
 e.remote="in";
 e.t.submitPostPick();await flush();
 assert.equal(e.calls.filter(c=>c.name==="post_pick").length,0);
 assert.match(e.s.postError,/locked/);
 assert.equal(e.ctx.RussdexParlays.addLeg(e.leg()).ok,false);
 e.remote="pre";
 await e.P.check(e.game,true);
 assert.equal(e.P.isOpen(e.game),false,"a stale pregame response must not reopen a started game");
});

test("unknown, expired and unavailable game statuses stay locked after scheduled time",async()=>{
 const e=setup();
 assert.equal(e.P.isOpen(e.game),false);
 assert.equal(await e.P.check(e.game),true);
 e.advance(91000);
 assert.equal(e.P.isOpen(e.game),false);
 e.fail=true;
 assert.equal(await e.P.check(e.game,true),false);
 const old=setup("2026-01-01T00:00:00Z");
 old.game.start_utc="2025-12-31T14:00:00Z";
 assert.equal(await old.P.check(old.game,true),false);
});

test("UFC delayed fights use the matching fight on the scoreboard",async()=>{
 const e=setup();
 e.game.sport="ufc";
 assert.equal(await e.P.check(e.game,true),true);
 assert.match(e.urls[0],/mma\/ufc\/scoreboard/);
});

test("adding a community selection to a parlay keeps the game details",async()=>{
 const e=setup("2026-12-31T16:59:00Z");
 const srcStart=community.indexOf('else if (act === "add-to-parlay")');
 assert.ok(srcStart>=0);
 const block=community.slice(srcStart,community.indexOf('else if (act === "ask-del-pick")',srcStart));
 const g=e.ctx.RussdexCommunityHost.gameInfo();
 const q={market:"moneyline",side:"FLA",line:null,price:-115,book:"Caesars"};
 const ctx={act:"add-to-parlay",cstate:{postGameMeta:g,postGameId:e.id},host:()=>e.ctx.RussdexCommunityHost,
   chosenQuote:()=>q,global:e.ctx,composerPregameClosed:()=>false,renderPostModal(){},postSeq:0};
 vm.runInNewContext("if(false){} "+block,ctx);
 const leg=e.ctx.RussdexParlays.getSlip().legs[0];
 assert.equal(leg.sport,"ncaaf");
 assert.equal(leg.away_name,"Florida Gators");
 assert.equal(leg.home_name,"Nebraska Cornhuskers");
 assert.equal(leg.start_utc,g.start_utc);
});

test("app score feed records verified pregame status and migration keeps server-side checks",async()=>{
 const a=app.indexOf("  async function pullScores(){");
 const start=a>=0?a:app.indexOf("  async function pullScores()");
 const end=app.indexOf("  // Same fee removal",start);
 assert.ok(start>=0 && end>start);
 const e=setup();
 const c={id:e.game.event_id,status:{period:0,type:{state:"pre",name:"STATUS_SCHEDULED",completed:false}},
   competitors:[{homeAway:"home",score:"0"},{homeAway:"away",score:"0"}]};
 const ctx={window:e.ctx,Date:e.ctx.Date,state:{live:{scores:{}}},FEED:{ncaaf:["football/college-football","ncaaf"]},
   COLLEGE:{ncaaf:1},games:()=>[e.game],lateGames:()=>[],wanted:()=>true,soccerSlug:()=>null,
   isFinal:()=>false,etDate:()=>"20261231",feed:async()=>({events:[{id:e.game.event_id,competitions:[c]}]}),
   each:async(jobs,fn)=>{for(const k of Object.keys(jobs)) await fn(k.split("|"));}};
 vm.runInNewContext(app.slice(start,end)+"\nthis.pull=pullScores;",ctx);
 await ctx.pull();
 assert.equal(e.P.isOpen(e.game),true);
 assert.equal(Object.keys(ctx.state.live.scores).length,0);
 const sql=fs.readFileSync(path.join(root,"supabase/migrations/20261231_1_pregame_picks.sql"),"utf8");
 assert.match(sql,/create trigger guard_pregame_insert before insert on public\.picks/);
 assert.match(sql,/create trigger guard_pregame_insert before insert on public\.parlay_legs/);
 assert.match(sql,/private\.fetch_russdex_json/);
});
