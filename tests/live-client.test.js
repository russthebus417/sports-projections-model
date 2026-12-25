"use strict";
const assert = require("node:assert/strict");
const vm = require("node:vm");
const fs = require("node:fs");
const path = require("node:path");
const source = fs.readFileSync(path.join(__dirname,"../app.js"),"utf8");
const now = Date.now();
const settle = () => new Promise(resolve=>setImmediate(resolve));
const snapshot = (offset, id) => ({
  meta:{schema_version:"v2.4",dashboard_revision:"v2.5-wave2",generated_at_et:new Date(now+offset).toISOString(),date:"2026-12-25"},
  slate:[{sport:"nba",event_id:id,away:{abbr:"A"},home:{abbr:"B"},proj:{away_score:100,home_score:100},markets:[]}],
  consolidated_discrepancies:[]
});
(async () => {
  const app = {innerHTML:""}, updated = {}, refresh={}, notice={};
  const events={};
  let stream, staticRequests=0, interval;
  class FakeEventSource {
    constructor(url){this.url=url;this.listeners={};stream=this;}
    addEventListener(event, callback){this.listeners[event]=callback;}
    emit(data){this.listeners.snapshot({data:JSON.stringify(data)});}
  }
  const document={
    hidden:false, activeElement:null, readyState:"loading",
    querySelector:s=>({"#app":app,"#updated":updated,"#refreshBtn":refresh,"#snapshotNotice":notice})[s]||null,
    querySelectorAll:()=>[],addEventListener:(k,v)=>events[k]=v,getElementById:()=>null
  };
  const context={
    document,window:{scrollTo(){}},location:{hash:""},history:{replaceState(){}},localStorage:{getItem(){return null},setItem(){}},
    fetch:async url=>({ok:true,json:async()=>{
      if(url.includes("live-config"))return {base_url:"https://example.org"};
      if(url.includes("dashboard.json")){staticRequests++;return snapshot(-10000,"static");}
      if(url.includes("/api/snapshot"))return snapshot(-5000,"live");
      return {sports:{}};
    }}),
    EventSource:FakeEventSource,URL,Date,Intl,setInterval:fn=>{interval=fn;},setTimeout,clearTimeout,console
  };
  vm.runInNewContext(source,context);events.DOMContentLoaded();await settle();
  assert.equal(stream.url,"https://example.org/api/events");
  assert.match(app.innerHTML,/nba:static/);
  stream.onopen();
  stream.emit(snapshot(-5000,"live"));await settle();
  assert.match(app.innerHTML,/nba:live/);
  assert.match(updated.textContent,/Live feed/);
  // A connected push stream makes further periodic snapshot fetches unnecessary.
  const before=staticRequests;interval();await settle();assert.equal(staticRequests,before);
  // Reconnection does not replace live state with an older static snapshot.
  stream.onerror();interval();await settle();
  assert.match(app.innerHTML,/nba:live/);
  assert.match(updated.textContent,/Last live/);
  stream.onopen();document.activeElement={tagName:"INPUT"};
  stream.emit(snapshot(-3000,"fresh"));await settle();
  assert.match(app.innerHTML,/nba:live/);
  document.activeElement=null;events.focusout();await new Promise(r=>setTimeout(r,10));
  assert.match(app.innerHTML,/nba:fresh/);
  // Older push cannot replace the current slate.
  stream.emit(snapshot(-4000,"old"));await settle();
  assert.match(app.innerHTML,/nba:fresh/);
  console.log("Live client tests passed: immediate pushes, no connected polling, reconnect fallback, input preservation, and ordered updates.");
})().catch(e=>{console.error(e);process.exitCode=1;});
