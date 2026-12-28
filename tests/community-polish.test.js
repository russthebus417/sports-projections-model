"use strict";
const test = require("node:test"), assert = require("node:assert/strict"), fs = require("node:fs"), path = require("node:path"), vm = require("node:vm");
const read = f => fs.readFileSync(path.join(__dirname,"..",f),"utf8");
const src = read("community.js").replace("  var localHost = \"\";", "  global.__test = {cstate,clubhouseHtml,loadClubhouse,feedView,renderCommunityRoot,renderPickCard,canDelete,badgeStats,badgesHtml,profileBadgeStrip,profileBadgePanel,renderProfile,careerHtml,profileTint,loadLeaderboard};\n  var localHost = \"\";");
function setup() {
  const root = {innerHTML:""}, on={}, calls=[], route=[];
  const ctx={console, setInterval(){}, document:{hidden:false,activeElement:null,addEventListener(k,f){on[k]=f;},getElementById:id=>id==="communityRoot"?root:null,querySelector:()=>null}, RussdexCommunityHost:{go(k){route.push(k);},colors:()=>["004C54","FFFFFF"]}};
  ctx.window=ctx;vm.runInNewContext(src,ctx);const t=ctx.__test,s=t.cstate;
  s.ready=true;s.session={user:{id:"one"}};s.profile={user_id:"one",username:"Me"};
  s.client={rpc:async(n,a)=>{calls.push([n,a]);return {data:null};}};
  return {ctx,t,s,root,on,calls,route};
}
const row=(p={})=>Object.assign({id:"1",user_id:"other",username:"Fan",sport:"nba",market:"moneyline",side:"BOS",price:100,book:"DraftKings",units:1,status:"pending",game_id:"nba:1",home_abbr:"BOS",away_abbr:"NYK",start_utc:new Date(Date.now()+3600000).toISOString(),created_at:"2026-12-28T14:00:00Z",tails:0,fades:0,source_kind:null},p);
test("Play today uses existing game data, safe loading fallbacks, and real navigation",async()=>{
  const {t,s,root,on,route}=setup();
  assert.match(t.clubhouseHtml(),/Community games/);assert.match(t.clubhouseHtml(),/<details class="comm-clubhouse">/);assert.doesNotMatch(t.clubhouseHtml(),/0\/0/);
  s.client.rpc=async(n)=>({data:n==="get_games"?{games:[{open:true,mine:"BUF"},{open:true,mine:null}],streak:{me:{cur:4},live:false},board:[{user_id:"one",points:42}],groups:[{}]}:[{id:"streak",value:4,goals:[3,5,10]}]});
  await t.loadClubhouse();t.renderCommunityRoot();assert.match(root.innerHTML,/1\/2/);assert.match(root.innerHTML,/42/);assert.match(root.innerHTML,/Closest badge tier/);assert.match(root.innerHTML,/4\/5/);
  on.click({target:{closest:()=>({getAttribute:k=>({"data-comm-act":"club-go","data-k":"games/streak"})[k]})}});assert.deepEqual(route,["games/streak"]);
  s.session={user:{id:"two"}};s.profile={user_id:"two",username:"Other"};assert.doesNotMatch(t.clubhouseHtml(),/42|4\/5/);
});
test("A retired clubhouse request cannot leak prior account progress", async()=>{
 const {t,s}=setup();let resolve;
 s.client.rpc=async n=>n==="get_games"?new Promise(r=>{resolve=r;}):{data:[]};
 const p=t.loadClubhouse();await Promise.resolve();await Promise.resolve();
 s.session={user:{id:"two"}};s.profile={user_id:"two",username:"Other"};resolve({data:{games:[],board:[{user_id:"one",points:999}],groups:[]}});
 await p;assert.doesNotMatch(t.clubhouseHtml(),/999/);
});
test("Feed filters and reactions sort preserve API order and show a loaded-results count",()=>{
 const {t,s,root,on}=setup();s.feed=[row(),row({id:"2",sport:"nhl",status:"won",tails:8}),row({id:"3",sport:"nhl",status:"lost",fades:4})];s.feedHasMore=true;
 on.change({target:{id:"commFeedSport",value:"nhl"}});on.change({target:{id:"commFeedOrder",value:"reactions"}});
 assert.deepEqual(Array.from(t.feedView(),r=>r.id),["2","3"]);assert.deepEqual(s.feed.map(r=>r.id),["1","2","3"]);assert.match(root.innerHTML,/Showing 2 of 3 loaded posts/);
 on.change({target:{id:"commFeedResult",value:"won"}});assert.match(root.innerHTML,/pick-won/);assert.doesNotMatch(root.innerHTML,/data-pick-id="3"/);assert.match(root.innerHTML,/Load 20 more/);
 assert.match(t.renderPickCard(row({username:"<script>",status:"lost"})),/pick-lost/);assert.doesNotMatch(t.renderPickCard(row({username:"<script>"})),/<script>/);
 assert.match(t.renderPickCard(row()),/Game chat/);
});
test("Badge totals and personal form are derived from the existing records",()=>{
 const {t}=setup(),b=[{id:"streak",value:4,goals:[3,5,10]},{id:"first",value:1,goals:[1]},{id:"unknown",value:10,goals:[1]}],stats=t.badgeStats(b);
 assert.equal(stats.earned,2);assert.equal(stats.tiers,2);assert.equal(stats.total,4);assert.equal(stats.next.goal,5);
 const html=t.badgesHtml({badge:"streak"},b,true);assert.match(html,/2\/2 earned/);assert.match(html,/4\/5/);assert.match(html,/bronze/);assert.match(html,/data-comm-act="wear-badge"/);
 const form=t.careerHtml({user:{username:"Me"},curve:[["won"],["push"],["won"],["lost"],["won"]]},true);
 assert.match(form,/3–1–1/);assert.match(form,/Best win run · last 5/);assert.match(form,/aria-label="Push"/);assert.match(form,/Open weekly recap/);
 assert.equal(t.profileTint([{sport:"nfl",abbr:"PHI"}]),' style="--comm-team:#004C54"');
});
test("A leaderboard response cannot overwrite a more recent period",async()=>{
 const {t,s}=setup();let a,b;
 s.client.rpc=async(_,args)=>new Promise(r=>{if(args.p_period==="week")a=r;else b=r;});
 let one=t.loadLeaderboard();await Promise.resolve();s.lbPeriod="all";let two=t.loadLeaderboard();await Promise.resolve();
 b({data:[{username:"All Time"}]});await two;a({data:[{username:"Weekly"}]});await one;assert.equal(s.leaderboard[0].username,"All Time");
});

test("Profile puts real earned badges beside the name at their actual tiers and keeps the collection collapsed",()=>{
 const {t,s,on,ctx}=setup();
 const badges=[{id:"founder",value:1,goals:[1]},{id:"first",value:1,goals:[1]},{id:"streak",value:5,goals:[3,5,10]},{id:"sports",value:3,goals:[2,4,6]},{id:"record",value:0,goals:[10,50,100]}];
 s.route="Russ_The_Bus";s.prof={data:{user:{user_id:"one",username:"Russ_The_Bus",followers:1,following:1,created_at:"2026-12-28T10:00:00Z",badge:"streak",bio:"My bio",favorite_teams:["nfl/PHI","nba/PHI","nhl/PHI","mlb/PHI"]},total:{w:0,l:0,p:0},curve:[],badges,pending:0}};
 ctx.RussdexCommunityHost.teams=()=>[{key:"nfl/PHI",sport:"nfl",abbr:"PHI",name:"Philadelphia Eagles"}];
 ctx.RussdexCommunityHost.mark=()=>'<span class="comm-logo"></span>';
 let html=t.renderProfile();
 assert.match(html,/<div class="comm-prof-name"><h1>Russ_The_Bus<\/h1><button[^>]+class="comm-profile-badges"/);
 const strip=t.profileBadgeStrip(s.prof.data.user,badges,true);
 assert.match(strip,/comm-badge-icon silver sm.*Hot hand/);
 assert.match(strip,/\+1/);assert.doesNotMatch(strip,/Track record/);
 assert.match(html,/id="commProfileBadgePanel" hidden/);
 assert.match(html,/data-comm-act="wear-badge"/);
 assert.match(html,/<details class="comm-profile-settings">/);
 assert.match(html,/data-comm-act="sign-out"/);
 assert.match(html,/title="Philadelphia Eagles" aria-label="Philadelphia Eagles".*<span>Eagles<\/span>/);
 assert.doesNotMatch(html,/class="comm-worn"/);
 const panel={hidden:true},button={getAttribute:k=>k==="data-comm-act"?"profile-badges":null,setAttribute(k,v){this[k]=v}};
 const orig=ctx.document.getElementById;ctx.document.getElementById=id=>id==="commProfileBadgePanel"?panel:orig(id);
 on.click({target:{closest:()=>button}});assert.equal(panel.hidden,false);assert.equal(button["aria-expanded"],"true");
 assert.match(t.renderProfile(),/id="commProfileBadgePanel">/);
 on.click({target:{closest:()=>button}});assert.equal(panel.hidden,true);
 assert.equal(t.profileBadgeStrip({},[{id:"first",value:0,goals:[1]}],false),"");
 assert.doesNotMatch(t.profileBadgeStrip({},[{id:"first",value:0,goals:[1]}],true),/comm-badge-icon/);
 s.prof.data.user.username="<script>";assert.doesNotMatch(t.renderProfile(),/<script>/);
});

test("Community tickets preserve picks and remove deletion after market movement",()=>{
 const {t,s,root}=setup();
 const open=row({user_id:"one",username:"Long_User_Name_12345",units:1.25,price:114});
 assert.equal(t.canDelete(open),true);
 let html=t.renderPickCard(open);
 assert.match(html,/comm-pick-ticket/);assert.match(html,/Long_User_Name_12345/);
 assert.match(html,/\+114/);assert.match(html,/1.25 units/);assert.match(html,/ask-del-pick/);
 const locked={...open,line_locked_at:"2026-12-28T15:00:00Z"};
 assert.equal(t.canDelete(locked),false);
 html=t.renderPickCard(locked);assert.match(html,/Locked · line moved/);assert.doesNotMatch(html,/ask-del-pick/);
 assert.match(t.renderPickCard({...locked,user_id:"other"}),/data-kind="tail"/);
 t.renderCommunityRoot();assert.doesNotMatch(root.innerHTML,/class="comm-live"/);
});
