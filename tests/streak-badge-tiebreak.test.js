const test = require("node:test"), assert = require("node:assert/strict"), fs = require("node:fs"), path = require("node:path"), vm = require("node:vm");
const GID = "00000000-0000-0000-0000-000000000050";
const root = path.join(__dirname, ".."), read = (f) => fs.readFileSync(path.join(root, f), "utf8"), js = read("games.js");

function setup(answers, me = true) {
  const on = {}, calls = [], notes = [], els = {}, root = { html: "" };
  const el = (id) => (els[id] = els[id] || { innerHTML: "", hidden: true, classList: { add() {} }, querySelector: () => null, scrollHeight: 0, scrollTop: 0, clientHeight: 0 });
  const ctx = { console, Intl, sessionStorage: { v: {}, setItem(k, v) { this.v[k] = v; }, removeItem(k) { delete this.v[k]; }, getItem(k) { return this.v[k] || null; } }, setInterval() {}, scrollTo() {}, navigator: {}, location: { href: "https://x.test/app/?a=1#games" },
    document: { hidden: false, activeElement: null, addEventListener(k, f) { on[k] = f; }, getElementById: (id) => (id === "gmMsgs" ? el(id) : els[id] || null) } };
  ctx.window = ctx;
  const esc = (s) => String(s == null ? "" : s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  const state = { tab: "games", session: me ? { user: { id: "me" } } : null, profile: me ? { username: "Me" } : null, client: { rpc: async (n, a) => { calls.push([n, a]); const r = answers[n]; return r && r.error ? r : { data: typeof r === "function" ? r(a) : r === undefined ? true : JSON.parse(JSON.stringify(r)) }; } } };
  ctx.RussdexCommunity = { _kit: { state, esc, notify: (m) => notes.push(m), humanizeError: (m) => String(m).replace(/^[A-Z_]+: /, ""), host: () => ({}), avatar: () => "", badgeIcon: () => "", overlay: el, canModerate: () => false, init: async () => {}, fmtRelTime: () => "now", fmtLine: (m, s) => s, fmtPrice: String, fmtUnits: (u) => u + "u", render() { root.html = ctx.RussdexGames.html(); } } };
  vm.runInNewContext(read("community.js").split("// End community ranking")[0] + "\n" + js, ctx);
  const tick = () => new Promise((r) => setTimeout(r, 5));
  return { G: ctx.RussdexGames, ctx, calls, notes, els, html: () => ctx.RussdexGames.html(), tick, tap: async (act, x) => { const at = Object.assign({ "data-game-act": act }, x); on.click({ target: { closest: () => ({ getAttribute: (k) => at[k] ?? null }) } }); await tick(); }, on };
}
const game = (o) => Object.assign({ id: "nhl:1", sport: "nhl", away: "DET", home: "BUF", start: new FixedDate(FixedDate.now() + 36e5).toISOString(), live: false, pa: 0.45, ph: 0.55, pts_a: 22, pts_h: 18, rx: "DET", status: "open", winner: null, open: true, streak: true, mine: null, crowd: null }, o);
const hub = (o) => Object.assign({ day: "2026-12-28", week: "2026-12-22", games: [game()], streak: { me: null, rx: { cur: 2, best: 4, month: 4 }, open: 3, live: false }, board: [{ rx: true, points: 0, w: 0, l: 0 }], players: 0, groups: [], rivals: [] }, o);


const FixedDate = require("./fixed-clock")("2026-12-30T16:00:00Z");
function ranking() {
  const ctx = {}; ctx.window = ctx;
  vm.runInNewContext(read("community.js").split("// End community ranking")[0], ctx);
  return ctx.RussdexRanking;
}
const entry = (id, n, w, l, extra={}) => ({user_id:id,username:id,rx:false,n,points:n,month:n,w,l,...extra});
const fixture = () => [
  entry("MoreWins",1,2,2),
  entry("Russdex",1,1,4,{rx:true,user_id:null}),
  entry("me",1,1,1,{username:"MyEqual"}),
  entry("Chispas_Mom",1,1,0,{p:10}),
  entry("HigherScore",3,0,3),
  entry("Equal",1,1,1,{pushes:4}),
  entry("mysecond",1,3,0)
];

test("Leaderboard order keeps the primary score, then uses win percentage and wins",()=>{
  const R=ranking(), input=fixture(), before=JSON.stringify(input);
  const result=R.rank(input,"n");
  assert.deepEqual(Array.from(result.rows,r=>r.username),["HigherScore","mysecond","Chispas_Mom","MoreWins","MyEqual","Equal","Russdex"]);
  assert.deepEqual(Array.from(result.ranks),[1,2,3,4,5,5,7]);
  assert.equal(JSON.stringify(input),before);
  assert.equal(R.note([{n:1}]),"");
});

function board(html) {
  return [...html.matchAll(/<ol class="gm-board">([\s\S]*?)<\/ol>/g)].map(m =>
    [...m[1].matchAll(/<li[^>]*><i>(\d+|–)[\s\S]*?<\/i>[\s\S]*?<b>([\s\S]*?)<\/b>/g)].map(x=>x[1]+" "+x[2]));
}

test("All three monthly streak boards use the same tiebreakers",async()=>{
  const rows=fixture().map(r=>({...r}));
  const data={month:"December",me:{cur:1,best:1,month:1,w:1,l:0,last:["won"],live:null},rx:{cur:1,best:1,month:1,w:1,l:4,last:[],live:null},props:[],boards:{month:rows,cur:rows,wins:rows}};
  const s=setup({get_games:hub(),get_streak:()=>data});
  s.G.setPage("games/streak");await s.G.load(true);
  for(const k of ["month","cur","wins"]){
    if(k!=="month")await s.tap("sboard",{"data-k":k});
    const h=s.html();
    assert.deepEqual(board(h)[0],["1 HigherScore","2 mysecond","3 Chispas_Mom","4 MoreWins","5 MyEqual","5 Equal","7 Russdex"]);
    assert.match(h,/Ties go to the higher win %/);
    assert.match(h,/You're ahead of Russdex in December on the win % or wins tiebreaker/);
  }
  data.me={cur:1,best:1,month:1,w:1,l:4,last:["won"],live:null};
  data.rx={cur:1,best:1,month:1,w:1,l:0,last:[],live:null};
  await s.G.load(true);
  assert.match(s.html(),/Russdex ranks ahead of you in December/);
  assert.match(s.html(),/You need 1 more win in a row to pass it/);
  data.me={cur:1,best:1,month:1,w:1,l:0,last:["won"],live:null};
  await s.G.load(true);
  assert.match(s.html(),/You're level with Russdex in December/);
});

test("Pick'em, group standings and last week's group leader share the tiebreaker",async()=>{
  const rows=[entry("a",40,2,2),entry("me",40,4,0,{username:"MyName"}),entry("b",40,4,0),entry("c",60,1,5)];
  const s=setup({
    get_games:hub({board:rows,players:4}),
    get_group:{id:GID,name:"Crew",code:"K7MPQ2XZ",sport:"all",owner:"me",week:"2026-12-29",board:rows,last:rows,all:rows,
      streaks:[entry("low",3,1,2),entry("high",3,3,0)],pool:null,choices:[]}
  });
  s.G.setPage("games/pickem");await s.G.load(true);
  assert.match(s.html(),/2nd of 4/);
  assert.deepEqual(board(s.html())[0],["1 c","2 MyName","2 b","4 a"]);
  s.G.setPage("games/g/"+GID);await s.G.load(true);
  const h=s.html();
  assert.match(h,/Last week’s leader/);
  assert.equal(board(h).length,2);
  assert.deepEqual(board(h)[0],["1 c","2 MyName","2 b","4 a"]);
  assert.deepEqual(board(h)[1],["1 high","2 low"]);
  const tied=rows.filter(r=>r.user_id!=="c");
  const s2=setup({get_games:hub(),get_group:{id:GID,name:"Crew",code:"K7MPQ2XZ",sport:"all",owner:"me",board:tied,last:tied,all:tied}});
  s2.G.setPage("games/g/"+GID);await s2.G.load(true);
  assert.match(s2.html(),/gp-last-champ[\s\S]*?MyName/);
  const old=setup({get_games:hub(),get_group:{id:GID,name:"Crew",code:"K7MPQ2XZ",sport:"all",owner:"me",board:[],last:[],all:[],
    streaks:[{user_id:"x",username:"Old",month:2},{user_id:"y",username:"Older",month:2}]}});
  old.G.setPage("games/g/"+GID);await old.G.load(true);
  assert.doesNotMatch(old.html(),/Ties go to the higher win %/);
});

test("Games leaderboard podium and personal rank use tiebreakers and retain ranks below the cutoff",async()=>{
  const rows=[
    entry("a",50,1,3,{pos:1}),
    entry("b",50,3,1,{pos:2}),
    entry("me",50,3,1,{pos:2,username:"MyName"}),
    entry("b2",10,0,2,{pos:4})
  ];
  const data={players:4,rows,me:{w:3,l:1},others:{w:4,l:6,people:3},rx:{w:0,l:0}};
  const s=setup({get_games:hub(),get_game_leaders:data});
  s.G.setPage("games/leaders");await s.G.load(true);
  const h=s.html();
  assert.match(h,/Rank<\/small><strong>#1<\/strong>/);
  assert.match(h,/points · Tied/);
  assert.match(h,/Ties go to the higher win %/);
  const originalRows=data.rows;
  data.rows=originalRows.map(r=>r.user_id==="me"?{...r,w:2,l:2}:r);
  await s.G.load(true);
  assert.match(s.html(),/Rank<\/small><strong>#2<\/strong>/);
  assert.match(s.html(),/points · Lower on win % or wins/);
  data.players=90;data.tiebreak=true;data.rows=[entry("a",90,5,1,{pos:1}),entry("me",10,1,1,{pos:80})];
  await s.G.load(true);
  assert.match(s.html(),/Rank<\/small><strong>#80<\/strong>/);
});


test("Posted picks and season ladder render shared ranks after tiebreaking",()=>{
  const R=ranking();
  const posted=[
    {user_id:"a",username:"A",net_units:-1,wins:5,losses:5,pushes:0},
    {user_id:"b",username:"B",net_units:-1,wins:8,losses:0,pushes:2},
    {user_id:"c",username:"C",net_units:0,wins:0,losses:10,pushes:0},
    {user_id:"d",username:"D",net_units:-1,wins:5,losses:5,pushes:3}
  ];
  const src=read("community.js");
  const start=src.indexOf("        var lbRanked =");
  const end=src.indexOf("global.RussdexRanking.note(cstate.leaderboard);",start);
  assert.ok(start>0 && end>start);
  const block=src.slice(start,end+"global.RussdexRanking.note(cstate.leaderboard);".length);
  const state={leaderboard:posted.slice(),session:{user:{id:"a"}},followingSet:{}};
  const ctx={global:{RussdexRanking:R},cstate:state,bodyHtml:"",esc:s=>String(s),pct:o=>o.w+"/"+o.l,fmtUnits:n=>n+"u",avatar:()=>"",crownMark:()=>""};
  vm.runInNewContext(block,ctx);
  const ranks=[...ctx.bodyHtml.matchAll(/<tr[^>]*><td>(\d+)<\/td>[\s\S]*?<b>([A-D])<\/b>/g)].map(m=>m[1]+" "+m[2]);
  assert.deepEqual(ranks,["1 C","2 B","3 A","3 D"]);
  assert.match(ctx.bodyHtml,/Your position<\/small><strong>#3/);
  assert.match(ctx.bodyHtml,/Ties go to the higher win %/);

  const ctx2={console,document:{addEventListener(){}},RussdexRanking:R};
  ctx2.window=ctx2;
  const cs=read("community-compete.js").replace("global.RussdexCompete = {","global.__ladder = function(k,d){kit=k;x.ladder=d;return ladderHtml();}; global.RussdexCompete = {");
  vm.runInNewContext(cs,ctx2);
  const ladder=posted.map((r,i)=>({...r,place:i+1,graded:10,zone:"stay"}));
  const h=ctx2.__ladder({state:{session:null},esc:s=>String(s),avatar:()=>"",fmtUnits:n=>n+"u"},{season:"2026-12-01",division:1,rows:ladder.concat([{user_id:"z",username:"Z",place:null,net_units:9,graded:1,wins:1,losses:0}])});
  assert.match(h,/<td>–<\/td>[\s\S]*?<b>Z<\/b>/);
  assert.ok(h.indexOf("<b>C</b>")<h.indexOf("<b>B</b>"));
  assert.ok(h.indexOf("<b>B</b>")<h.indexOf("<b>A</b>"));
  assert.match(h,/Ties go to the higher win %/);
});

test("Streak badges keep their existing colors and use a horizontal nonshrinking layout",()=>{
  const css=read("community-flair.css");
  const rule=css.match(/html body span\.flair-flame,[\s\S]*?\}/);
  assert.ok(rule);
  assert.match(rule[0],/display: inline-flex/);
  assert.match(rule[0],/flex-flow: row nowrap/);
  assert.match(rule[0],/align-items: center/);
  assert.match(rule[0],/flex: 0 0 auto/);
  assert.match(css,/color: #ffe2b0; background: linear-gradient\(135deg, rgba\(255,150,40,\.28\), rgba\(255,90,120,\.16\)\)/);
  assert.match(css,/\.comm-pick-top \.comm-user-btn > span > b:has\(> \.flair-flame\)[\s\S]*?flex-wrap: nowrap/);
});

test("Leaderboard migration ranks before server limits and preserves existing permissions",()=>{
  const m=read("supabase/migrations/20261230_1_leaderboard_tiebreak.sql");
  const names=[...m.matchAll(/CREATE OR REPLACE FUNCTION ([\w.]+)\(/g)].map(x=>x[1]).sort();
  assert.deepEqual(names,[
    "private.award_weekly_crown","private.board","private.close_season","private.season_standings","private.streak_board",
    "public.get_game_leaders","public.get_group","public.get_leaderboard","public.get_recap","public.get_season_ladder"
  ]);
  assert.doesNotMatch(m,/\b(grant|revoke|drop table|drop function|delete from|truncate)\b/i);
  assert.match(m,/'w', coalesce\(t\.wins_month, 0\), 'l', coalesce\(t\.losses_month, 0\)/);
  assert.match(m,/'losses', \(select count\(\*\)/);
});
