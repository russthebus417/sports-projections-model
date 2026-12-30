const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const repo = path.resolve(__dirname, "..");
require(path.join(repo, "pick-hit-chance.js"));
require(path.join(repo, "parlays.js"));
const P = global.RussdexParlays;

function leg(o = {}) {
  return Object.assign({
    game_id:"nba:100", sport:"nba", away_abbr:"NO", home_abbr:"DET",
    away_name:"New Orleans Pelicans", home_name:"Detroit Pistons",
    market:"prop", player_name:"Jalen Green", player_team:"NOP",
    stat_key:"pts", side:"over", line:10.5, price:100, book:"FanDuel", russdex_prob:0.5
  }, o);
}
const game = (market, side, o = {}) => leg(Object.assign({
  market, side, player_name:"", player_team:"", stat_key:"",
  line:market === "moneyline" ? null : 220.5
},o));

test("same-game slip blocks duplicate, contradictory, and overlapping picks", () => {
  const pts=leg();
  const pairs=[
    [pts,leg()],
    [pts,leg({side:"under"})],
    [pts,leg({line:12.5})],
    [pts,leg({stat_key:"pra"})],
    [leg({stat_key:"reb"}),leg({stat_key:"pra"})],
    [leg({stat_key:"ast",side:"under"}),leg({stat_key:"pra"})],
    [game("moneyline","DET"),game("spread","DET",{line:-3.5})],
    [game("moneyline","DET"),game("spread","NO",{line:3.5})],
    [game("moneyline","DET"),game("moneyline","NO")],
    [game("total","over"),game("total","under")]
  ];
  for (const [a,b] of pairs) {
    P.clearSlip();
    assert.equal(P.addLeg(a).ok,true);
    assert.equal(P.addLeg(b).ok,false);
    assert.equal(P.getSlip().legs.length,1);
  }
  P.clearSlip();
  assert.equal(P.addLeg(pts).ok,true);
  assert.equal(P.addLeg(leg({stat_key:"fg3m"})).ok,true);
  assert.equal(P.hasSameGameLegs(P.getSlip().legs),true);
  P.clearSlip();
});

test("same-game prices and chances adjust for correlation without lengthening odds", () => {
  const pts=leg(), threes=leg({stat_key:"fg3m"});
  const positive=P.combineLegs([pts,threes],1);
  const negative=P.combineLegs([pts,leg({stat_key:"fg3m",side:"under"})],1);
  assert.equal(positive.estimated,true);
  assert.equal(positive.independentDecimal,4);
  assert.ok(positive.decimal<3);
  assert.ok(positive.russdexProb>.25 && positive.russdexProb<=.5);
  assert.equal(negative.decimal,3.88);
  assert.ok(negative.russdexProb<.25 && negative.russdexProb>0);

  const separate=P.combineLegs([pts,leg({game_id:"nba:101",stat_key:"fg3m"})],1);
  assert.equal(separate.decimal,4);
  assert.equal(separate.russdexProb,.25);
  assert.equal(separate.estimated,false);

  const own=P.combineLegs([pts,game("moneyline","NO")],1);
  const canonical=P.combineLegs([leg({player_team:"NO"}),game("moneyline","NO")],1);
  assert.equal(own.decimal,canonical.decimal);
  assert.ok(own.decimal<3.88);
  const opposing=P.combineLegs([pts,game("moneyline","DET")],1);
  assert.equal(opposing.decimal,3.88);
  assert.ok(opposing.russdexProb<.25);

  const qb=leg({game_id:"nfl:1",sport:"nfl",player_name:"Quarterback",player_team:"SF",stat_key:"pass_yds"});
  const wr=leg({game_id:"nfl:1",sport:"nfl",player_name:"Receiver",player_team:"SF",stat_key:"rec_yds"});
  assert.ok(P.combineLegs([qb,wr],1).decimal<3.8);

  const cases=[
    [pts,game("total","over")],
    [game("moneyline","DET"),game("total","over")],
    [pts,leg({player_name:"Zion Williamson",stat_key:"ast"})],
    [pts,leg({player_name:"Cade Cunningham",player_team:"DET"})],
    [leg({game_id:"nhl:1",sport:"nhl",player_name:"A",player_team:"BOS",stat_key:"sog"}),
     leg({game_id:"nhl:1",sport:"nhl",player_name:"B",player_team:"BOS",stat_key:"hast"})],
    [pts,threes,game("total","over"),leg({player_name:"Cade Cunningham",player_team:"DET"})]
  ];
  for(const c of cases){
    const r=P.combineLegs(c,1);
    assert.ok(r.decimal>1 && r.decimal<=Math.pow(2,c.length));
    assert.ok(r.russdexProb>0 && r.russdexProb<=.5);
  }
});

test("same-game chance bar uses the adjusted probability", () => {
  const a=leg(), b=leg({stat_key:"fg3m"}), under=leg({stat_key:"fg3m",side:"under"});
  const old=global.RussdexPickHit;
  global.RussdexPickHit=Object.assign({},old,{computeHitChance:()=>({prob:.5,pct:50,state:"pregame"})});
  try {
    const pos=P.computeParlayHitChance({legs:[a,b]});
    const neg=P.computeParlayHitChance({legs:[a,under]});
    const ind=P.computeParlayHitChance({legs:[a,Object.assign({},b,{game_id:"nba:101"})]});
    assert.equal(ind.pct,25);
    assert.ok(pos.pct>25 && pos.pct<=50);
    assert.ok(neg.pct<25);
    assert.match(pos.label,/Estimate/);
  } finally { global.RussdexPickHit=old; }
});

test("same-game names describe shared teams and opponents", () => {
  const six={game_id:"nba:2",player_team:"PHI",home_abbr:"PHI",away_abbr:"BOS",stat_key:"blk"};
  assert.equal(P.generateParlayName([leg(six),leg(Object.assign({},six,{player_name:"Other Player"}))]),"Philly Block Party");
  const det={player_team:"DET",stat_key:"ast"};
  assert.equal(P.generateParlayName([leg(det),leg(Object.assign({},det,{player_name:"Other Player"}))]),"Detroit Dime Store");
  const nfl={game_id:"nfl:1",sport:"nfl",player_team:"SEA",home_abbr:"SF",away_abbr:"SEA"};
  assert.equal(P.generateParlayName([
    leg(Object.assign({},nfl,{player_name:"A",stat_key:"rec_yds"})),
    leg(Object.assign({},nfl,{player_name:"B",stat_key:"rush_yds"}))
  ]),"Sam Francisco Beatdown");
});

test("frontend and server use the same same-game correlation coefficients", () => {
  const sql=fs.readFileSync(path.join(repo,"supabase/migrations/20261230_5_parlay_props_names.sql"),"utf8");
  const js=fs.readFileSync(path.join(repo,"parlays.js"),"utf8");
  const cfg=JSON.parse(sql.match(/function private\.sgp_defaults\(\)[\s\S]*?select '([\s\S]*?)'::jsonb/)[1]);
  const front=JSON.parse(js.match(/var SGP_CORRELATIONS = (\{[\s\S]*?\n  \});/)[1]);
  assert.deepEqual(front,cfg.correlations);
  assert.equal(cfg.hold,.03);
});
