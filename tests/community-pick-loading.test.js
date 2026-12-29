"use strict";
const test = require("node:test"), assert = require("node:assert/strict"), fs = require("node:fs"), path = require("node:path"), vm = require("node:vm");
const src = fs.readFileSync(path.join(__dirname,"..","community.js"),"utf8").replace(
  '  var localHost = "";', '  global.__test = {cstate,init,openPostModal,openPostPicker};\n  var localHost = "";');
const flush = () => new Promise(resolve => setImmediate(resolve));
const never = () => new Promise(() => {});
function setup(ready=true) {
  const overlay={innerHTML:"",hidden:true,setAttribute(){}}, listeners={}, timers=new Map();
  let timer=0;
  const ctx={console, AbortController, setInterval(){},setTimeout(fn,ms){if(ms===0)return setTimeout(fn,0);timers.set(++timer,fn);return timer;},
    clearTimeout(id){timers.delete(id);},document:{activeElement:null,addEventListener(k,f){listeners[k]=f;},getElementById(id){return id==="commPostOverlay"?overlay:null},querySelector(){return null;}},
    RussdexCommunityHost:{gameInfo(id){return {game_id:id,sport:"ncaaf",away_name:"East Carolina",home_name:"South Carolina",start_utc:new Date(Date.now()+3*3600000).toISOString()};}}};
  ctx.window=ctx;vm.runInNewContext(src,ctx);const t=ctx.__test,s=t.cstate;
  if(ready){s.ready=true;s.session={user:{id:"one"}};s.profile={user_id:"one",username:"Tester"};}
  function tap(act){listeners.click({target:{closest:()=>({getAttribute:k=>k==="data-comm-act"?act:null})}});}
  function expire(){const fns=[...timers.values()];timers.clear();fns.forEach(fn=>fn());}
  return {ctx,t,s,overlay,tap,expire};
}
function quote(id,overrides={}) {
  return {game_id:id,market:"spread",side:"SC",line:-14,price:-110,book:"FanDuel",updated_at:new Date().toISOString(),is_stale:false,...overrides};
}
function builder(result) {
  const b={select(){return b;},eq(){return b;},gt(){return b;},gte(){return b;},limit(){return b;},order(){return b;},abortSignal(){return b;},
    then(a,c){return Promise.resolve(result).then(a,c);}};
  return b;
}

test("synced quote options appear without waiting on the unit capability RPC",async()=>{
  const {t,s,overlay,expire}=setup();
  s.client={from:()=>builder({data:[quote("ncaaf:1")]}),rpc:never};
  await t.openPostModal("ncaaf:1"); await flush();
  assert.match(overlay.innerHTML,/SC -14/);
  assert.match(overlay.innerHTML,/Checking unit options/);
  assert.doesNotMatch(overlay.innerHTML,/Loading synced lines/);
  expire();await flush();
  assert.match(overlay.innerHTML,/Unit options not verified/);
  assert.match(overlay.innerHTML,/Post pick/);
});

test("hung quote request ends with an actionable retry; fresh synced lines can then load",async()=>{
  const {t,s,overlay,tap,expire}=setup();
  let fail=true;
  s.client={from:()=>builder(fail?never():{data:[quote("ncaaf:1"),quote("ncaaf:1",{side:"ECU",line:14,is_stale:true})]}),rpc:async()=>({data:true})};
  const req=t.openPostModal("ncaaf:1");await flush();assert.match(overlay.innerHTML,/Loading synced lines/);
  expire();await req;
  assert.match(overlay.innerHTML,/taking too long/);
  assert.match(overlay.innerHTML,/Retry lines/);
  assert.doesNotMatch(overlay.innerHTML,/data-comm-act="submit-post"/);
  fail=false;tap("retry-post-lines");await flush();
  assert.match(overlay.innerHTML,/SC -14/);
  assert.doesNotMatch(overlay.innerHTML,/ECU \+14/);
});

test("a late quote response cannot overwrite a newer matchup",async()=>{
  const {t,s,overlay}=setup();
  let release,count=0;
  s.client={from:()=>builder(++count===1?new Promise(r=>{release=r;}):{data:[quote("ncaaf:2",{side:"NEW"})]}),rpc:async()=>({data:true})};
  const first=t.openPostModal("ncaaf:1");await flush();
  await t.openPostModal("ncaaf:2");
  release({data:[quote("ncaaf:1",{side:"OLD"})]});await first;
  assert.match(overlay.innerHTML,/NEW -14/);
  assert.doesNotMatch(overlay.innerHTML,/OLD -14/);
});

test("auth change event starts no Supabase reads until the auth lock's callback returns",async()=>{
  const {ctx,t}=setup(false);let callback,locked=false,reads=0;
  const session={user:{id:"one"}};
  const check=()=>{assert.equal(locked,false,"database read during the auth callback");reads++;};
  ctx.supabase={createClient:()=>({auth:{onAuthStateChange(cb){callback=cb;},async getSession(){return {data:{session}};}},
      from(table){check();return {select(){return this;},eq(){return table==="profiles"?this:Promise.resolve({data:[]});},maybeSingle(){return Promise.resolve({data:{user_id:"one",username:"Tester"}});}};},rpc:async()=>{check();return {data:false};}})};
  await t.init();const before=reads;
  locked=true;callback("TOKEN_REFRESHED",session);locked=false;
  assert.equal(reads,before);
  await new Promise(r=>setTimeout(r,10));assert.ok(reads>before);
});
