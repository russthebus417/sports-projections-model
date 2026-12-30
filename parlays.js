// Parlay builder, persistent slip, combined hit-chance, and +EV parlay suggestions.
// Pure presentation helper over published dashboard data and Supabase RPCs (never modifies model/).
(function (global) {
  "use strict";

  var STORAGE_KEY = "dsc_parlay_slip_v1";
  var UNTESTED_KEY = "dsc_parlay_untested_v1";
  var MAX_LEGS = 8;
  var MIN_LEGS = 2;
  var MAX_PRICE_AGE = 90;
  var UNIT_PRESETS = [0.5, 1, 2, 3, 5];

  // +EV parlay suggestions are built ONLY from the site's tested "better price" plays
  // (price watch, pw_v2): one sportsbook paying more than the other books' no-vig,
  // sharpness-weighted fair price at the same line. The chance used is that peer-book
  // fair probability, never the raw Russdex model probability, which is not calibrated
  // (model_calibration is still "collecting") and produced +50-60% "EV" from model-vs-market
  // disagreement. Same thresholds as priceWatch() in app.js.
  var EV_RULES = {
    minLegEv: 0.01,        // WATCH.min: exact same line at the other books
    minLegEvInterp: 0.015, // WATCH.interpMin: peer line shifted by half a point
    maxLegEv: 0.05,        // WATCH.max: bigger gaps are treated as bad data
    maxLegDecimal: 3,      // WATCH.decimal
    minPeerBooks: 2,       // WATCH.books
    maxOverround: 1.09,    // WATCH.overround
    interpWeight: 0.65,    // WATCH.interpWeight
    maxPriceAge: 45,       // WATCH.age (minutes)
    minParlayEv: 0.02,
    maxParlayEv: 0.22,     // hard ceiling; anything above is treated as bad data
    minLegProb: 0.25,
    minLegDecimal: 1.4,    // -250: skip heavy favorites
    minParlayDecimal: 2,   // suggested parlays should pay plus money
    maxHoursAhead: 36,
    maxSuggestions: 6,
    collapsedCount: 2
  };
  var PW_SPORTS = { nfl: 1, nba: 1, nhl: 1, mlb: 1 };
  var UNTESTED_SPORTS = { ncaaf: 1, ncaab: 1, soccer: 1, ufc: 1 };
  var PROP_EV_RULES = { minEv: 0.02, maxEv: 0.06, topMinEv: 0.015, topMaxEv: 0.08, topShrink: 0.5, maxDecimal: 2.6, minPeerBooks: 3, maxOverround: 1.09 };
  var PW_BOOK_WEIGHTS = { pinnacle: 3.0, betonline: 2.0, betonlineag: 2.0, draftkings: 1.5, "draftkings (espn)": 1.5, espn_draftkings: 1.5, fanduel: 1.5, betmgm: 1.0, caesars: 1.0, williamhill_us: 1.0, betrivers: 1.0 };
  var PW_SPORT_SD = { nfl: [13.5, 13.5], nba: [14.5, 19.5], nhl: [2.4, 2.1], mlb: [3.1, 3.2] };
  var PW_NFL_KEY = { 1: 1.05, 2: 0.85, 3: 1.6, 4: 1.1, 5: 0.85, 6: 1.2, 7: 1.45, 8: 1.05, 9: 0.9, 10: 1.25, 12: 0.95, 13: 1.05, 14: 1.2, 17: 1.1 };

  var BOOK_DISPLAY = {
    fanduel: "FanDuel", draftkings: "DraftKings", betmgm: "BetMGM",
    caesars: "Caesars", williamhillus: "Caesars", betrivers: "BetRivers", espnbet: "ESPN BET",
    fanatics: "Fanatics", pinnacle: "Pinnacle", hardrockbet: "Hard Rock",
    bovada: "Bovada", lowvig: "LowVig", betonlineag: "BetOnline"
  };
  var SPORT_LABELS = {
    nba: "NBA", nfl: "NFL", nhl: "NHL", mlb: "MLB",
    ncaab: "NCAAB", ncaaf: "NCAAF", soccer: "Soccer", ufc: "UFC"
  };
  var PROP_STAT_SHORT = {
    pts: "Pts", reb: "Reb", ast: "Ast", fg3m: "3PM", pra: "PRA",
    pass_yds: "Pass Yds", pass_tds: "Pass TD", rush_yds: "Rush Yds",
    rec: "Rec", rec_yds: "Rec Yds", sog: "SOG", hpts: "Pts", hast: "Ast"
  };
  var TEAM_NICKS = {
    // Sport-scoped overrides where abbreviations collide across leagues
    "nhl:WSH": "Caps", "nhl:TOR": "Leafs", "nhl:LA": "Kings", "nhl:LAK": "Kings",
    "nhl:NYI": "Isles", "nhl:NYR": "Rangers", "nhl:NJ": "Devils", "nhl:NJD": "Devils",
    "nhl:TB": "Bolts", "nhl:TBL": "Bolts", "nhl:CAR": "Canes", "nhl:COL": "Avs",
    "nhl:MTL": "Habs", "nhl:NSH": "Preds", "nhl:OTT": "Sens", "nhl:PIT": "Pens",
    "nhl:VGK": "Knights", "nhl:CBJ": "Jackets",
    "nba:WSH": "Wizards", "nba:WAS": "Wizards", "nba:TOR": "Raptors", "nba:SAC": "Kings",
    "nba:LAL": "Lakers", "nba:LAC": "Clippers", "nba:CLE": "Cavs", "nba:DAL": "Mavs",
    "nba:MIN": "Wolves", "nba:NO": "Pels", "nba:NOP": "Pels", "nba:PHI": "Sixers",
    "nba:POR": "Blazers", "nba:GS": "Warriors", "nba:GSW": "Warriors",
    "nfl:BAL": "Ravens", "nfl:CIN": "Bengals", "nfl:GB": "Packers", "nfl:JAX": "Jags",
    "nfl:KC": "Chiefs", "nfl:LV": "Raiders", "nfl:NE": "Pats", "nfl:SF": "Niners"
  };

  function propStatLabel(k) {
    return PROP_STAT_SHORT[String(k || "").toLowerCase()] || String(k || "").toUpperCase();
  }

  function hashStr(str) {
    var h = 2166136261;
    for (var i = 0; i < str.length; i++) {
      h ^= str.charCodeAt(i);
      h = Math.imul(h, 16777619);
    }
    return h >>> 0;
  }

  function playerLastName(name) {
    var parts = String(name || "").trim().split(/\s+/).filter(Boolean);
    if (!parts.length) return "";
    var last = parts[parts.length - 1];
    if (/^(jr\.?|sr\.?|ii|iii|iv)$/i.test(last) && parts.length > 1) last = parts[parts.length - 2];
    return last;
  }

  function pickedTeamForLeg(l) {
    if (!l) return { sport: "", abbr: "", full: "" };
    if (l.market === "total") return { sport: l.sport || "", abbr: l.away_abbr || l.home_abbr || "", full: l.away_name || l.home_name || "" };
    if (l.side === l.home_abbr) return { sport: l.sport || "", abbr: l.home_abbr, full: l.home_name || "" };
    if (l.side === l.away_abbr) return { sport: l.sport || "", abbr: l.away_abbr, full: l.away_name || "" };
    return { sport: l.sport || "", abbr: l.side || l.home_abbr || "", full: l.home_name || l.away_name || "" };
  }

  var SHORT_CLUBS = {
    internazionale:"Inter", "inter milan":"Inter", "as roma":"Roma", "real madrid":"Madrid",
    "atlético madrid":"Atlético", "atletico madrid":"Atlético", "manchester united":"Man Utd",
    "manchester city":"Man City", "tottenham hotspur":"Spurs", "paris saint-germain":"PSG",
    "borussia dortmund":"Dortmund", "borussia mönchengladbach":"Gladbach", "bayern munich":"Bayern",
    "eintracht frankfurt":"Frankfurt", "brighton & hove albion":"Brighton", "aston villa":"Villa",
    "crystal palace":"Palace", "nottingham forest":"Forest", "stade rennais":"Rennes",
    "wolverhampton wanderers":"Wolves", "athletic club":"Bilbao", "real betis":"Betis",
    "real sociedad":"Sociedad", "aj auxerre":"Auxerre", "1. fc union berlin":"Union Berlin",
    "schalke 04":"Schalke", "sc paderborn 07":"Paderborn", "tsg hoffenheim":"Hoffenheim",
    "celta vigo":"Celta", "rayo vallecano":"Rayo", "racing santander":"Santander",
    "new england revolution":"Revolution", "vancouver whitecaps":"Whitecaps", "le havre ac":"Le Havre",
    "le mans":"Le Mans", "paris fc":"Paris FC", "internazionale milano":"Inter",
    "west ham united":"West Ham", "west ham":"West Ham", "bayer leverkusen":"Leverkusen",
    "juventus":"Juve", "athletic bilbao":"Bilbao", "real oviedo":"Oviedo"
  };
  var COLLEGE_SHORT = {
    "north carolina":"UNC", "northern illinois":"N. Illinois", "northern kentucky":"N. Kentucky",
    "george mason":"GMU", "penn state":"Penn St.", "notre dame":"Notre Dame",
    "holy cross":"Holy Cross", "seton hall":"Seton Hall", "new haven":"New Haven",
    "army black knights":"Army", "virginia tech":"Virginia Tech", "southern california":"USC"
  };

  function teamNick(sport, abbr, fullName) {
    var sp = String(sport || "").toLowerCase();
    var a = String(abbr || "").toUpperCase();
    if (sp && TEAM_NICKS[sp + ":" + a]) return TEAM_NICKS[sp + ":" + a];
    var full = String(fullName || "").trim();
    if (sp === "soccer" && SHORT_CLUBS[full.toLowerCase()]) return SHORT_CLUBS[full.toLowerCase()];
    if (sp === "ufc") return playerLastName(full) || a || "Fighter";
    var cleanFull = full
      .replace(/\b(AFC|FC|CF|SC|AC|AS|SS|SV|RB|TSG|VfB|VfL|1\.)\b/gi, "")
      .replace(/\s+/g, " ").trim();
    var parts = cleanFull.split(/\s+/).filter(Boolean);
    if (parts.length > 1) {
      if (sp === "soccer") {
        if (parts[0].length <= 2) return parts[0] + " " + parts[1];
        return parts[0];
      }
      if (sp === "ncaaf" || sp === "ncaab") {
        for (var ck in COLLEGE_SHORT) if (cleanFull.toLowerCase().indexOf(ck + " ") === 0 || cleanFull.toLowerCase() === ck) return COLLEGE_SHORT[ck];
        for (var ci = 1; ci < parts.length - 1; ci++) if (/^(state|tech|a&m)$/i.test(parts[ci])) return parts.slice(0, ci).join(" ") + " " + (parts[ci] === "State" ? "St." : parts[ci]);
        if (parts[0] === "The") return parts[1];
        if (/^(state|tech|a&m)$/i.test(parts[1] || "")) return parts[0] + " " + (parts[1] === "State" ? "St." : parts[1]);
        return parts[0];
      }
      if (parts[parts.length-1] === "76ers") return "Sixers";
      var two = parts.slice(-2).join(" "), shortTwo = {"Red Wings":"Wings","Red Sox":"Red Sox","White Sox":"White Sox","Blue Jays":"Jays","Trail Blazers":"Blazers","Maple Leafs":"Leafs"};
      return shortTwo[two] || parts[parts.length - 1];
    }
    if (parts.length === 1 && parts[0].length > 2) return parts[0];
    return a || "Squad";
  }

  var NAME_STATS = {
    pts: { over:["Bucket Brigade","Point Storm","Rain of Points","Rim Rockets"], under:["Bucket Drought","Low-Point Night","Scoring on Mute","Point Pause"] },
    reb: { over:["Glass Act","Board Walk","Off the Glass","Board Games"], under:["Hands Off Glass","Boarded Up","Box-Out Blues","Glass Half Empty"] },
    ast: { over:["Dime Delivery","Assist-ant Stars","Assist Express","Pass Parade"], under:["Return to Sender","Dime Shortage","No-Pass Zone","Mail on Hold"] },
    fg3m: { over:["Splash Zone","Threes Company","Deep End","Arc Angels"], under:["No Splash Zone","Dry Arc","Arc Blackout","Brick by Brick"] },
    sog: { over:["Puck Parade","Net Results","Snap Shots","Slapshot Party"], under:["Low Puck Energy","Quiet on the Ice","Pucks on Pause","Wide of the Net"] },
    pra: { over:["Stat Stuffers","Full Stat Sheet","Triple Threat"], under:["Stat Diet","Slim Stat Sheet","Stat Nap"] },
    pass_yds: { over:["Air Mail","Flight Club","Fly Balls"], under:["No-Fly Zone","Grounded Flights","Short Flights"] },
    pass_tds: { over:["Air Mail TDs","End Zone Express"], under:["Short Flights","Grounded Flights"] },
    rush_yds: { over:["Rush Hour","Ground Swell","Running Riot"], under:["Traffic Jam","No Rush","Stalled Drive"] },
    rec: { over:["Sticky Hands","Catch of the Day","Catching On"], under:["Drop Zone","Quiet Hands","Few Catches"] },
    rec_yds: { over:["Yard Sale","Deep Routes","Route Runners"], under:["Short Hops","Tight Coverage","Short Routes"] }
  };
  NAME_STATS.hast = NAME_STATS.ast;
  NAME_STATS.hpts = { over:["Point Storm","Ice Cream Scoop","Puck Points"], under:["Low-Point Night","Frozen Stats","Quiet on the Ice"] };

  var NAME_TOTALS = {
    nba: { over:["Hoop Fireworks","Fast-Break Frenzy","Uptempo Express"], under:["Slow Dance Floor","Snooze-Ball","Defense First"] },
    nhl: { over:["Lamp Lighters","Red Light Rush","Puck Parade"], under:["Ice Age","Zamboni Duty","Cold Shoulder"] },
    soccer: { over:["Goal Avalanche","Net Busters","Back of the Net"], under:["Park the Bus","Low-Block Party","Quiet Pitch"] },
    nfl: { over:["End Zone Express","Touchdown Traffic"], under:["Field Goal Folks","Gridiron Gridlock","Punt Club"] },
    mlb: { over:["Home Run Derby","Over the Fence"], under:["Pitchers' Nap","Strike Zone Blues"] }
  };
  var NAME_WINS = {
    nba:["Buzzer Beaters","Hardwood Heroes","Tip-Off Takers"],
    nhl:["Ice Breakers","Rink Runners","Puck Power"],
    soccer:["Final Whistle","Matchday Makers","Pitch Perfect"],
    nfl:["Gridiron Glory","Sunday Thrillers","First Down Dare"],
    mlb:["Home Stretch","Bases Loaded","Grand Slam Club"],
    ncaaf:["Campus Takeover","Top of the Class","Hall Pass"],
    ncaab:["Campus Takeover","Top of the Class","Hall Pass"],
    ufc:["Octagon Echo","Main Event","Fight Night Finish"]
  };
  var TEAM_PUNS = {
    Lakers:"Lake House Party", Bulls:"Bull Run", Thunder:"Thunder Rolls", Heat:"Heat Check",
    Magic:"Abracadabra", Nets:"All Net", Suns:"Sunny Side", Kings:"King Me", Caps:"Hats Off to Caps",
    Leafs:"New Leaf", Stars:"Star Struck", Bruins:"Bear Hug", Wild:"Into the Wild",
    Flames:"Flame On", Avalanche:"Snowball Effect", Ducks:"Lucky Ducks", Sabres:"Sabre Rattle",
    Knicks:"Nick of Time", Wolves:"Wolf Pack", Raptors:"Raptor Pack", Spurs:"Spur of Moment",
    Rockets:"Blast Off", Pacers:"Full Pace", Hornets:"Hornet Sting", Pistons:"Full Throttle",
    Wizards:"Wizard Wand", Jazz:"All That Jazz", Eagles:"Eagle Eye", Lions:"Lion's Share",
    Giants:"Giant Steps", Jets:"Jet Set", Inter:"Inter the Chat",
    Arsenal:"Gunners Up"
  };
  var SHORT_PROP_PUNS = {
    pts: { over:["Bucket {n}", "{n} Goes Boom", "Showtime {n}"], under:["{n} on Mute", "Cold {n}", "Low-Key {n}"] },
    reb: { over:["Board Boss {n}", "{n} Clears Glass", "{n} Grabs Boards"], under:["{n} Shuts Glass", "Board-Free {n}", "{n} Skips Boards"] },
    ast: { over:["Dime-Time {n}", "{n} Delivers Dimes", "Playmaker {n}"], under:["{n} Hoards Dimes", "No Dimes from {n}", "{n} Holds Passes"] },
    fg3m: { over:["Splash {n}", "{n} Makes Rain", "Deep-End {n}"], under:["Dry-Arc {n}", "{n} Lays Bricks", "No Threes {n}"] },
    pra: { over:["Stat Machine {n}", "{n} Fills the Sheet"], under:["Slim Stats {n}", "{n} Takes a Nap"] },
    sog: { over:["Sniper {n}", "{n} Fires Away"], under:["{n} Holds Fire", "{n} Skips Shots"] },
    hpts: { over:["{n} Breaks Ice", "Hot-Ice {n}"], under:["Frozen {n}", "{n} on Ice"] },
    hast: { over:["{n} Dishes Ice", "Puck Courier {n}"], under:["{n} Holds the Puck", "No Passes {n}"] },
    pass_yds: { over:["Air Mail {n}", "{n} Takes Flight"], under:["Grounded {n}", "{n} Stays Grounded"] },
    pass_tds: { over:["TD Tosser {n}", "{n} Airs It Out"], under:["{n} Short-Circuits", "Quiet Arm {n}"] },
    rush_yds: { over:["Rush-Hour {n}", "{n} Runs Wild"], under:["{n} Hits Traffic", "No-Rush {n}"] },
    rec: { over:["Sticky-Hands {n}", "{n} Catches On"], under:["Empty-Hands {n}", "{n} Drops Out"] },
    rec_yds: { over:["Deep-Route {n}", "{n} Gains Ground"], under:["{n} Runs Short", "Short-Hop {n}"] }
  };
  SHORT_PROP_PUNS.reb.under[0] = "{n} Leaves Glass";
  SHORT_PROP_PUNS.pts.over[0] = "Bucket-Getter {n}";

  // Deterministic DraftKings-style parlay name from the legs (same legs -> same name).
  function generateParlayName(legs) {
    var raw = Array.isArray(legs) ? legs : [];
    if (!raw.length) return "";
    function legKey(l) {
      return [l.game_id, l.market, l.side, l.stat_key || l.stat || "", l.player_name || l.player || ""].join("|");
    }
    var list = raw.slice().sort(function (a, b) {
      var ka = legKey(a), kb = legKey(b);
      return ka < kb ? -1 : ka > kb ? 1 : 0;
    });
    var h = hashStr(list.map(legKey).join(";"));
    function pick(arr, salt) { return arr[((h >>> (salt || 0)) + (salt || 0) * 7) % arr.length]; }
    function propName(l) { return playerLastName(l.player_name || l.player); }
    function team(l) {
      var t = l.side === "DRAW" ? { sport:l.sport, abbr:l.home_abbr, full:l.home_name } : pickedTeamForLeg(l);
      var n = teamNick(t.sport, t.abbr, t.full);
      return l.side === "DRAW" ? n + " Draw" : n;
    }
    function label(l) { return l.market === "prop" && (l.player_name || l.player) ? propName(l) : team(l); }
    function directional(l) { return l.side === "over" || l.side === "under"; }

    var props = list.filter(function (l) { return l.market === "prop" && (l.player_name || l.player); });
    var others = list.filter(function (l) { return l.market !== "prop"; });
    var unders = list.filter(function (l) { return l.side === "under"; }).length;
    var overs = list.filter(function (l) { return l.side === "over"; }).length;
    var phrases = [];

    function propPhrases(l) {
      var st = String(l.stat_key || l.stat || "").toLowerCase(), dir = l.side === "under" ? "under" : "over";
      var set = NAME_STATS[st];
      return set ? set[dir] : dir === "under" ? ["Under the Radar","Quiet Night","Low Ceiling"] : ["Top Shelf","High Notes","Above the Bar"];
    }
    function gamePhrases(l) {
      var sp = String(l.sport || "").toLowerCase(), family = sp === "ncaab" ? "nba" : sp === "ncaaf" ? "nfl" : sp;
      if (l.market === "total") {
        var dir = l.side === "under" ? "under" : "over", sets = NAME_TOTALS[family];
        return sets ? sets[dir] : dir === "under" ? ["Under the Radar","Quiet Scoreboard"] : ["Scoreboard Surge","High Notes"];
      }
      if (l.side === "DRAW") return ["Share the Points","Split the Difference","Even Steven"];
      if (l.market === "spread") {
        var ln = Number(l.line);
        return ln > 0 ? ["Underdog Bark","Barking Back","Top Dog Trouble"] : ["Cover Story","Spread the Word","Blanket Coverage"];
      }
      var wins = (NAME_WINS[sp] || ["Winning Ways","Double Take","Ticket to Win"]).slice();
      var pun = TEAM_PUNS[team(l)];
      // Team puns are upbeat, so only pair them with a winning side.
      if (pun) wins.push(pun);
      return wins;
    }
    function legPhrases(l) { return l.market === "prop" ? propPhrases(l) : gamePhrases(l); }

    if (unders === list.length) {
      phrases = list.reduce(function (acc, l) { return acc.concat(legPhrases(l)); }, []);
    } else if (overs === list.length) {
      phrases = list.reduce(function (acc, l) { return acc.concat(legPhrases(l)); }, []);
    } else if (unders && overs && unders + overs === list.length) {
      phrases = ["Highs & Lows","See-Saw Social","Up and Under","Split Personalities","Roller Coaster"];
    } else if (unders || overs) {
      // Mixed direction and side bets: use phrases from each directional leg, plus a neutral one.
      var mixed = props.length ? props : list.filter(directional);
      mixed.forEach(function (l) { phrases = phrases.concat(legPhrases(l)); });
      if (unders && overs) phrases = ["Highs & Lows","See-Saw Social","Up and Under"];
    } else if (list.some(function (l) { return l.market === "spread"; })) {
      list.forEach(function (l) { if (l.market === "spread") phrases = phrases.concat(gamePhrases(l)); });
      list.forEach(function (l) { var pun = TEAM_PUNS[team(l)]; if (pun) phrases.push(pun); });
    } else {
      list.forEach(function (l) { phrases = phrases.concat(gamePhrases(l)); });
    }

    // Deduplicate keeping order; deterministic.
    phrases = phrases.filter(function (x, i) { return phrases.indexOf(x) === i; });
    var first = props.length ? props[0] : list[0];
    var second = props.length && others.length ? others[0] : list.filter(function (l) { return l !== first; })[0];
    var a = label(first), b = second ? label(second) : "";
    if (h & 1 && !props.length && b) { var tmp = a; a = b; b = tmp; }
    var suffix = list.length > 2 ? " & Co." : "";
    var pair = b && b !== a ? a + " & " + b + suffix : a + suffix;
    var candidates = [];
    for (var i = 0; i < phrases.length; i++) {
      var ph = phrases[(h + i) % phrases.length];
      var style = ((h >>> 5) + i) % 4;
      if (style === 0) candidates.push(ph + ": " + pair);
      else if (style === 1) candidates.push(pair + " — " + ph);
      else if (style === 2 && b && b !== a) candidates.push(a + (/s$/i.test(a) ? "'" : "'s") + " " + ph + " + " + b + suffix);
      else candidates.push(ph + " with " + pair);
      candidates.push(pair + ": " + ph);
    }
    var banned = new RegExp("(^|[^a-z])(" + ["pa" + "per", "bank" + "roll", "bank" + "rolls", "sta" + "ke", "sta" + "kes", "shit", "fuck", "damn", "kill", "killer", "murder", "blood", "drunk"].join("|") + ")([^a-z]|$)", "i");
    var clean = candidates.filter(function (c) { return !banned.test(c); });
    // When the legs cover different stats or markets, give each featured leg its own wordplay.
    function signature(l) {
      if (l.market === "prop") return "prop:" + String(l.stat_key || l.stat || "") + ":" + l.side;
      if (l.market === "total") return "total:" + l.side;
      if (l.side === "DRAW") return "draw";
      if (l.market === "spread" && Number(l.line) > 0) return "dog";
      return "win";
    }
    function fragment(l) {
      var n = label(l), dir = l.side === "under" ? "under" : "over";
      if (l.market === "prop") {
        var st = String(l.stat_key || l.stat || "").toLowerCase();
        var opts = SHORT_PROP_PUNS[st];
        var short = opts ? pick(opts[dir], 2) : dir === "under" ? "Low-Key {n}" : "High-Flying {n}";
        return short.replace("{n}", function () { return n; });
      }
      if (l.market === "total") {
        var sp = String(l.sport || "").toLowerCase();
        var words = {
          nba:dir === "under" ? ["{n} Slo-Mo","Quiet Court {n}"] : ["{n} Hoop Frenzy","Fast-Break {n}"],
          nhl:dir === "under" ? ["{n} Ice Age","Frozen {n}"] : ["Lamp-Lit {n}","Red-Hot {n}"],
          soccer:dir === "under" ? ["Bus-Parking {n}","Quiet Pitch {n}"] : ["{n} Goal Fest","Net-Bursting {n}"],
          nfl:dir === "under" ? ["{n} Punt Fest","Gridlocked {n}"] : ["{n} Touchdown Rush"]
        };
        var fam = sp === "ncaab" ? "nba" : sp === "ncaaf" ? "nfl" : sp;
        var w = words[fam] || (dir === "under" ? ["Low-Scoring {n}"] : ["High-Scoring {n}"]);
        return pick(w, 3).replace("{n}", function () { return n; });
      }
      if (l.side === "DRAW") return n;
      if (l.market === "spread" && Number(l.line) > 0) return "Underdog " + n;
      var pun = TEAM_PUNS[n];
      if (pun && (h & 4)) return pun.indexOf(n) >= 0 ? pun : n + ": " + pun;
      return n + " " + (/s$/i.test(n) ? pick(["Rule","Rise","Roll On"], 4) : pick(["Rules","Rises","Rolls On"], 4));
    }
    if (second && list.some(function (l) { return signature(l) !== signature(list[0]); })) {
      var x = fragment(first), y = fragment(second);
      var joined = (h & 8) ? [y + " + " + x, x + " + " + y] : [x + " + " + y, y + " + " + x];
      var customized = [];
      joined.forEach(function (v) { customized.push(v + (list.length > 2 ? " & Co." : "")); customized.push(v); });
      for (var ci2 = 0; ci2 < 4; ci2 += 2) {
        if (customized[ci2].length <= 48 && !banned.test(customized[ci2])) return customized[ci2];
      }
      for (var ci3 = 0; ci3 < customized.length; ci3++) {
        if (customized[ci3].length <= 48 && !banned.test(customized[ci3])) return customized[ci3];
      }
      var mixedFallback = [a, b].join(" & ") + ": " + (unders ? "Two-Way Street" : pick(phrases, 1));
      if (mixedFallback.length <= 80 && !banned.test(mixedFallback)) return mixedFallback;
    }
    for (var j = 0; j < clean.length; j++) if (clean[j].length <= 48) return clean[j];
    for (var k = 0; k < clean.length; k++) if (clean[k].length <= 64) return clean[k];
    var fallback = pick(phrases, 3) + ": " + a;
    return banned.test(fallback) ? "Russdex Parlay" : fallback.slice(0, 80);
  }

  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return c === "&" ? "&amp;" : c === "<" ? "&lt;" : c === ">" ? "&gt;" : c === '"' ? "&quot;" : "&#39;";
    });
  }

  function num(v) { return typeof v === "number" && isFinite(v); }

  function americanToDecimal(price) {
    var p = Number(price);
    if (!isFinite(p) || Math.abs(p) < 100) return null;
    return p > 0 ? 1 + p / 100 : 1 + 100 / Math.abs(p);
  }

  function decimalToAmerican(dec) {
    var d = Number(dec);
    if (!isFinite(d) || d <= 1.00001) return null;
    return d >= 2
      ? Math.max(100, Math.round((d - 1) * 100))
      : Math.min(-100, Math.round(-100 / (d - 1)));
  }

  function fmtAmerican(p) {
    var n = Number(p);
    if (!isFinite(n)) return "—";
    return n > 0 ? "+" + Math.round(n) : String(Math.round(n));
  }

  function fmtLine(market, line) {
    if (market === "moneyline" || line == null || line === "") return "";
    var n = Number(line);
    if (!isFinite(n)) return "";
    if (market === "spread") return n > 0 ? "+" + n : String(n);
    return String(n);
  }

  function fmtLegPick(leg) {
    if (!leg) return "";
    if (leg.market === "prop") {
      var pdir = String(leg.side || "").toLowerCase() === "under" ? "Under" : "Over";
      var st = propStatLabel(leg.stat_key || leg.stat);
      return pdir + (leg.line != null ? " " + leg.line : "") + (st ? " " + st : "");
    }
    if (leg.market === "moneyline") return leg.side === "DRAW" ? "Draw" : (leg.side + " ML");
    if (leg.market === "total") {
      var dir = String(leg.side || "").toLowerCase() === "under" ? "Under" : "Over";
      return dir + (leg.line != null ? " " + leg.line : "");
    }
    if (leg.market === "spread") {
      var ln = Number(leg.line);
      var ltxt = isFinite(ln) ? (ln > 0 ? "+" + ln : String(ln)) : "";
      return leg.side + (ltxt ? " " + ltxt : "");
    }
    return String(leg.side || "");
  }

  function bookDisplay(book) {
    if (!book) return "";
    var k = String(book).toLowerCase().replace(/[^a-z0-9]/g, "");
    return BOOK_DISPLAY[k] || String(book);
  }

  function combineLegs(legs, units) {
    var list = Array.isArray(legs) ? legs : [];
    var u = Number(units);
    if (!isFinite(u) || u <= 0) u = 1;
    var dec = 1;
    var prob = 1;
    var hasAllProbs = list.length > 0;
    var books = [];
    for (var i = 0; i < list.length; i++) {
      var d = americanToDecimal(list[i].price);
      if (!d) return null;
      dec *= d;
      if (num(list[i].russdex_prob) && list[i].russdex_prob > 0 && list[i].russdex_prob < 1) {
        prob *= list[i].russdex_prob;
      } else {
        hasAllProbs = false;
      }
      var b = list[i].book ? bookDisplay(list[i].book) : "";
      if (b && books.indexOf(b) < 0) books.push(b);
    }
    var price = decimalToAmerican(dec);
    var impliedProb = dec > 1 ? 1 / dec : null;
    var russdexProb = hasAllProbs ? prob : null;
    var ev = russdexProb != null ? russdexProb * dec - 1 : null;
    var profitUnits = Math.round(u * (dec - 1) * 100) / 100;
    var payoutUnits = Math.round(u * dec * 100) / 100;
    return {
      decimal: Math.round(dec * 1e6) / 1e6,
      price: price,
      impliedProb: impliedProb,
      russdexProb: russdexProb,
      ev: ev,
      units: u,
      profitUnits: profitUnits,
      payoutUnits: payoutUnits,
      bookLabel: books.length === 1 ? books[0] : (books.length > 1 ? "Mixed" : "")
    };
  }

  // The server prices parlays from published files. Browser live overlays must not
  // change the prices used for suggested parlays.
  var publishedGames = typeof WeakMap === "function" ? new WeakMap() : null;
  var publishedPropData = typeof WeakMap === "function" ? new WeakMap() : null;
  function copyData(x) { return JSON.parse(JSON.stringify(x)); }
  function rememberPublishedGame(g) {
    if (!publishedGames || !g || publishedGames.has(g)) return;
    publishedGames.set(g, { markets: g.markets ? copyData(g.markets) : g.markets, pricedAt: g.pricedAt });
  }
  function publishedGame(g) {
    var saved = publishedGames && g && publishedGames.get(g);
    if (!saved) return g;
    var copy = Object.assign({}, g, { markets: saved.markets });
    if (saved.pricedAt === undefined) delete copy.pricedAt; else copy.pricedAt = saved.pricedAt;
    return copy;
  }
  function rememberPublishedProps(props) {
    if (publishedPropData && props && !publishedPropData.has(props)) {
      publishedPropData.set(props, copyData({ generated_at: props.generated_at, games: props.games || {}, top: props.top || {} }));
    }
  }
  function publishedProps(props) {
    return (publishedPropData && props && publishedPropData.get(props)) || props;
  }

  function usePublishedManualQuote(l) {
    var key = function (b) { return String(bookDisplay(b || "")).toLowerCase().replace(/[^a-z0-9]/g, ""); };
    var quote = null;
    if (l.market === "prop") {
      var h = global.RussdexCommunityHost || {};
      var current = null;
      try { current = typeof h.propData === "function" ? h.propData() : null; } catch (e) {}
      if (!current || !publishedPropData || !publishedPropData.has(current)) return false;
      var P = publishedProps(current);
      var row = P.games[l.game_id] && P.games[l.game_id][l.player_name];
      var st = row && row.stats && row.stats[l.stat_key];
      var matches = st && Array.isArray(st.books) ? st.books.filter(function (b) { return b && key(b.book) === key(l.book); }) : [];
      if (matches.length) {
        var same = matches.filter(function (b) { return Number(b.line) === Number(l.line); })[0];
        // Don't silently change a selected prop line; the server reports a moved line on posting.
        if (same) quote = { line: same.line, price: same[l.side] };
      }
    } else {
      var g = findHostGame(l.game_id), saved = g && publishedGames && publishedGames.get(g);
      if (!saved || !Array.isArray(saved.markets)) return false;
      saved.markets.forEach(function (m) {
        if (!m || m.market !== l.market || !m.side_labels) return;
        ["a", "b", "d"].forEach(function (k) {
          var side = m.side_labels[k];
          if (side == null) return;
          if (String(side).toLowerCase() !== String(l.side).toLowerCase()) return;
          (m.books || []).forEach(function (b) {
            if (!b || !b[k] || b[k].stale || b.stale || key(b.book) !== key(l.book)) return;
            var x = b[k];
            if (l.market === "moneyline" || Number(x.line) === Number(l.line)) quote = { line: x.line, price: x.price };
          });
        });
      });
    }
    if (!quote || !americanToDecimal(quote.price)) return false;
    var price = Math.round(Number(quote.price));
    if (price === Math.round(Number(l.price))) return false;
    l.price = price;
    return true;
  }

  // ---------- +EV Parlay Suggestions (from published dashboard.json games) ----------

  function pwBookWeight(name) { return PW_BOOK_WEIGHTS[String(name || "").trim().toLowerCase()] || 1.0; }
  function pwSynthetic(name) { var k = String(name || "").trim().toLowerCase(); return k === "consensus" || k === "market consensus" || k === "fair"; }
  function devigPower2Way(da, db) {
    var pa = 1 / da, pb = 1 / db, sum = pa + pb;
    if (sum <= 1 + 1e-12) return pa / sum;
    var lo = 0.01, hi = 100, i, k, s;
    for (i = 0; i < 64; i++) {
      k = 0.5 * (lo + hi);
      s = Math.pow(pa, k) + Math.pow(pb, k);
      if (Math.abs(s - 1) < 1e-10) break;
      if (s > 1) lo = k; else hi = k;
    }
    k = 0.5 * (lo + hi);
    return Math.pow(pa, k) / (Math.pow(pa, k) + Math.pow(pb, k));
  }
  function devigPower3Way(da, dd, db) {
    var pa = 1 / da, pd = 1 / dd, pb = 1 / db, sum = pa + pd + pb;
    if (sum <= 1 + 1e-12) return [pa / sum, pd / sum, pb / sum];
    var lo = 0.01, hi = 100, i, k, s;
    for (i = 0; i < 64; i++) {
      k = 0.5 * (lo + hi);
      s = Math.pow(pa, k) + Math.pow(pd, k) + Math.pow(pb, k);
      if (Math.abs(s - 1) < 1e-10) break;
      if (s > 1) lo = k; else hi = k;
    }
    k = 0.5 * (lo + hi);
    var qa = Math.pow(pa, k), qd = Math.pow(pd, k), qb = Math.pow(pb, k), qs = qa + qd + qb;
    return [qa / qs, qd / qs, qb / qs];
  }
  function weightedLogitMean(items) {
    var z = 0, w = 0;
    items.forEach(function (it) {
      var p = Math.min(1 - 1e-6, Math.max(1e-6, it.p));
      z += it.w * Math.log(p / (1 - p));
      w += it.w;
    });
    return 1 / (1 + Math.exp(-z / (w || 1)));
  }
  function pwDiscreteSideA(sport, market, mu, line) {
    var sds = PW_SPORT_SD[sport];
    if (!sds) return null;
    var sd = market === "spread" ? sds[0] : sds[1];
    var lo = market === "spread" ? -60 : 0, hi = market === "spread" ? 60 : Math.max(40, Math.round(mu + 5 * sd));
    var winA = 0, lossA = 0, x, w;
    for (x = lo; x <= hi; x++) {
      if (market === "spread" && sport === "nba" && x === 0) continue;
      w = Math.exp(-0.5 * Math.pow((x - mu) / sd, 2));
      if (sport === "nfl" && market === "spread") w *= (PW_NFL_KEY[Math.abs(x)] || 1);
      if (market === "spread") {
        var diff = x + line;
        if (diff < -1e-9) winA += w; else if (diff > 1e-9) lossA += w;
      } else {
        if (x > line + 1e-9) winA += w; else if (x < line - 1e-9) lossA += w;
      }
    }
    return winA + lossA > 0 ? winA / (winA + lossA) : 0.5;
  }
  function pwShiftProb(sport, market, lineFrom, pFrom, lineTo) {
    if ((market !== "spread" && market !== "total") || !PW_SPORT_SD[sport]) return null;
    if (Math.abs(lineTo - lineFrom) < 1e-9) return pFrom;
    if (Math.abs(lineTo - lineFrom) > 0.5 + 1e-9 || pFrom < 0.03 || pFrom > 0.97) return null;
    var bounds = { nfl: [-30, 30, 24, 72], nba: [-30, 30, 175, 275], nhl: [-3, 3, 3.5, 9.5], mlb: [-3.5, 3.5, 5, 14.5] }[sport];
    var lo = market === "spread" ? bounds[0] : bounds[2], hi = market === "spread" ? bounds[1] : bounds[3];
    var pLo = pwDiscreteSideA(sport, market, lo, lineFrom), pHi = pwDiscreteSideA(sport, market, hi, lineFrom);
    if (pFrom < Math.min(pLo, pHi) || pFrom > Math.max(pLo, pHi)) return null;
    for (var i = 0; i < 24; i++) {
      var mid = 0.5 * (lo + hi), pMid = pwDiscreteSideA(sport, market, mid, lineFrom);
      if ((market === "spread" && pMid > pFrom) || (market === "total" && pMid < pFrom)) lo = mid; else hi = mid;
    }
    var out = pwDiscreteSideA(sport, market, 0.5 * (lo + hi), lineTo);
    return out == null ? null : Math.min(0.99, Math.max(0.01, out));
  }

  function isGameCleanForEv(g, nowMs, includeUntested) {
    if (!g || !g.sport || !g.event_id) return false;
    var sp = String(g.sport).toLowerCase();
    if (!PW_SPORTS[sp] && !(includeUntested && UNTESTED_SPORTS[sp])) return false;
    var st = String(g.status || "").toUpperCase();
    if (st && st !== "STATUS_SCHEDULED" && st !== "SCHEDULED") return false;
    if (g.carried_snapshot) return false;
    var startMs = g.start_utc ? Date.parse(g.start_utc) : NaN;
    if (!isFinite(startMs) || startMs <= nowMs) return false;
    if (g.data_quality_badge && g.data_quality_badge !== "good") return false;
    if (Array.isArray(g.suspects) && g.suspects.length > 0) return false;
    if (Array.isArray(g.alerts) && g.alerts.some(function (a) {
      return a && (a.tier === "suspect" || a.tier_displayed === "suspect");
    })) return false;
    return true;
  }

  // Every better-price game play, kept per sportsbook (a parlay must be placeable at one book).
  function priceWatchLegs(games, opts) {
    var o = opts || {};
    var nowMs = isFinite(o.nowMs) ? o.nowMs : Date.now();
    var rules = Object.assign({}, EV_RULES, o.rules || {});
    var paused = o.pausedKinds || {};
    var includeUntested = !!o.includeUntested;
    var snapAge = num(o.snapshotAgeMin) ? o.snapshotAgeMin : null;
    var out = [];
    if (snapAge == null || snapAge > rules.maxPriceAge) return out;
    (Array.isArray(games) ? games : []).forEach(function (g) {
      if (!isGameCleanForEv(g, nowMs, includeUntested)) return;
      var sp = String(g.sport).toLowerCase();
      var isUntested = !PW_SPORTS[sp];
      if (!isUntested && paused["price:" + sp]) return;
      var gameAge = g.pricedAt ? (nowMs - g.pricedAt) / 6e4 : snapAge;
      if (gameAge > rules.maxPriceAge) return;
      var gameId = sp + ":" + g.event_id;
      (Array.isArray(g.markets) ? g.markets : []).forEach(function (m) {
        if (!m || ["moneyline", "spread", "total"].indexOf(m.market) < 0) return;
        var L = m.side_labels || {};
        var is3Way = !!(m.three_way || (m.market === "moneyline" && L.d));
        if (is3Way) {
          // Handle soccer 3-way moneylines with true 3-way power devig; skip rows missing draw.
          var rows3 = (m.books || []).map(function (q) {
            if (!q || pwSynthetic(q.book) || q.stale) return null;
            if (num(q.quote_age_min) && q.quote_age_min > rules.maxPriceAge) return null;
            var da = q.a && americanToDecimal(q.a.price);
            var dd = q.d && americanToDecimal(q.d.price);
            var db = q.b && americanToDecimal(q.b.price);
            if (!da || !dd || !db) return null;
            var sum = 1 / da + 1 / dd + 1 / db;
            if (sum < 1 || sum > 1.12) return null;
            return { q: q, p3: devigPower3Way(da, dd, db), w: pwBookWeight(q.book) };
          }).filter(Boolean);
          [["a", 0], ["d", 1], ["b", 2]].forEach(function (pair) {
            var k = pair[0], idx = pair[1];
            if (!L[k]) return;
            rows3.forEach(function (r) {
              var peers = [];
              rows3.forEach(function (x) { if (x !== r) peers.push({ p: x.p3[idx], w: x.w }); });
              if (peers.length < rules.minPeerBooks) return;
              var p = weightedLogitMean(peers);
              var x = r.q[k];
              if (!x || x.price == null) return;
              var d = americanToDecimal(x.price);
              if (!d || d > rules.maxLegDecimal) return;
              var ev = p * d - 1;
              if (ev < rules.minLegEv || ev > rules.maxLegEv || p < rules.minLegProb) return;
              out.push({
                game_id: gameId, sport: sp, untested: isUntested,
                away_abbr: (g.away && g.away.abbr) || "", home_abbr: (g.home && g.home.abbr) || "",
                away_name: (g.away && (g.away.name || g.away.abbr)) || "", home_name: (g.home && (g.home.name || g.home.abbr)) || "",
                start_utc: g.start_utc,
                market: "moneyline", side: String(L[k]),
                line: null, price: Math.round(Number(x.price)), decimal: d,
                book: bookDisplay(r.q.book), book_key: String(r.q.book || "").toLowerCase().replace(/[^a-z0-9]/g, ""),
                play_prob: p, implied_prob: 1 / d, leg_ev: ev, peers: peers.length, interp: 0,
                kind: "price"
              });
            });
          });
          return;
        }
        var rows = (m.books || []).map(function (q) {
          if (!q || pwSynthetic(q.book) || q.stale) return null;
          if (num(q.quote_age_min) && q.quote_age_min > rules.maxPriceAge) return null;
          var a = q.a && americanToDecimal(q.a.price), b = q.b && americanToDecimal(q.b.price);
          var sum = a && b ? 1 / a + 1 / b : 0;
          var line = m.market === "moneyline" ? 0 : (q.b ? q.b.line : null);
          if (sum < 1 || sum > rules.maxOverround || (m.market !== "moneyline" && !num(line))) return null;
          return { q: q, line: line, p: devigPower2Way(a, b), w: pwBookWeight(q.book) };
        }).filter(Boolean);
        ["a", "b"].forEach(function (k) {
          rows.forEach(function (r) {
            var peers = [], exact = 0, interp = 0;
            rows.forEach(function (x) {
              if (x === r) return;
              if (x.line === r.line) { peers.push({ p: x.p, w: x.w }); exact++; }
              else if (!isUntested && (m.market === "spread" || m.market === "total")) {
                var spProb = pwShiftProb(sp, m.market, x.line, x.p, r.line);
                if (spProb != null) { peers.push({ p: spProb, w: x.w * rules.interpWeight }); interp++; }
              }
            });
            if (peers.length < rules.minPeerBooks) return;
            var pa = weightedLogitMean(peers), p = k === "a" ? pa : 1 - pa;
            var x = r.q[k];
            if (!x || x.price == null) return;
            var d = americanToDecimal(x.price);
            if (!d || d > rules.maxLegDecimal) return;
            var line = m.market === "moneyline" ? null : x.line;
            if (m.market !== "moneyline" && !num(line)) return;
            var bestEntry = (m.best || []).filter(function (bst) { return bst && bst.side === L[k] && bookDisplay(bst.book_display || bst.book) === bookDisplay(r.q.book); })[0];
            if (bestEntry) {
              if (bestEntry.stale) return;
              if (m.market !== "moneyline" && num(bestEntry.line) && Math.abs(bestEntry.line - line) > 1e-9) return;
            }
            var ev = p * d - 1;
            var minEv = exact > 0 ? rules.minLegEv : rules.minLegEvInterp;
            if (ev < minEv || ev > rules.maxLegEv || p < rules.minLegProb) return;
            out.push({
              game_id: gameId, sport: sp, untested: isUntested,
              away_abbr: (g.away && g.away.abbr) || "", home_abbr: (g.home && g.home.abbr) || "",
              away_name: (g.away && (g.away.name || g.away.abbr)) || "", home_name: (g.home && (g.home.name || g.home.abbr)) || "",
              start_utc: g.start_utc,
              market: m.market, side: m.market === "total" ? String(L[k]).toLowerCase() : String(L[k]),
              line: line, price: Math.round(Number(x.price)), decimal: d,
              book: bookDisplay(r.q.book), book_key: String(r.q.book || "").toLowerCase().replace(/[^a-z0-9]/g, ""),
              play_prob: p, implied_prob: 1 / d, leg_ev: ev, peers: peers.length, interp: interp,
              kind: "price"
            });
          });
        });
      });
    });
    return out;
  }

  // Tested player prop legs from published props.json:
  // 1) Better-price prop plays (exact same peer-book devig rules as model/price_watch.py).
  // 2) Pipeline's tested prop plays (props.top[game_id]), verified against props.games books
  //    (so the server's private.prop_quotes has the exact book/line/price) and conservatively
  //    shrunk 50% toward the no-vig market probability to keep parlay EV believable.
  function propEvLegs(games, opts) {
    var o = opts || {};
    var P = o.props;
    if (!P || !P.games || typeof P.games !== "object") return [];
    var nowMs = isFinite(o.nowMs) ? o.nowMs : Date.now();
    var rules = Object.assign({}, EV_RULES, o.rules || {});
    var pr = Object.assign({}, PROP_EV_RULES, o.propRules || {});
    var paused = o.pausedKinds || {};
    var propsAge = num(o.propsAgeMin) ? o.propsAgeMin : (P.generated_at ? (nowMs - Date.parse(P.generated_at)) / 6e4 : null);
    if (propsAge == null || propsAge > rules.maxPriceAge) return [];

    var gameMap = Object.create(null);
    (Array.isArray(games) ? games : []).forEach(function (g) {
      if (isGameCleanForEv(g, nowMs, false)) gameMap[g.sport + ":" + g.event_id] = g;
    });

    var byKey = Object.create(null);
    function addPropLeg(leg) {
      var k = leg.game_id + "|" + leg.player_name + "|" + leg.stat_key + "|" + leg.side + "|" + leg.book_key;
      // Prefer peer-book better-price probability over shrunk model probability if both qualify
      if (!byKey[k] || (leg.kind === "prop_price" && byKey[k].kind !== "prop_price")) byKey[k] = leg;
    }

    // Source A: Prop price-watch (peer-book no-vig fair price on props.json)
    Object.keys(P.games).forEach(function (gid) {
      var g = gameMap[gid];
      if (!g || paused["prop_price:" + g.sport]) return;
      var players = P.games[gid] || {};
      Object.keys(players).forEach(function (pname) {
        var pdata = players[pname];
        if (!pdata || !pdata.stats || pdata.sit >= 0.95) return;
        Object.keys(pdata.stats).forEach(function (stat) {
          var m = pdata.stats[stat];
          if (!m || !Array.isArray(m.books)) return;
          var rows = m.books.map(function (b) {
            if (!b || pwSynthetic(b.book) || !num(b.line)) return null;
            var do_ = americanToDecimal(b.over), du_ = americanToDecimal(b.under);
            if (!do_ || !du_) return null;
            var sum = 1 / do_ + 1 / du_;
            if (sum < 1 || sum > pr.maxOverround) return null;
            return { b: b, line: Number(b.line), p_over: devigPower2Way(do_, du_), w: pwBookWeight(b.book) };
          }).filter(Boolean);
          rows.forEach(function (r) {
            var peers = [];
            rows.forEach(function (x) { if (x !== r && Math.abs(x.line - r.line) < 1e-9) peers.push({ p: x.p_over, w: x.w }); });
            if (peers.length < pr.minPeerBooks) return;
            var pOver = weightedLogitMean(peers);
            [["over", pOver], ["under", 1 - pOver]].forEach(function (pair) {
              var side = pair[0], p = pair[1];
              var price = r.b[side];
              var d = americanToDecimal(price);
              if (!d || d > pr.maxDecimal) return;
              var ev = p * d - 1;
              if (ev < pr.minEv || ev > pr.maxEv || p < rules.minLegProb) return;
              addPropLeg({
                game_id: gid, sport: g.sport, untested: false,
                away_abbr: (g.away && g.away.abbr) || "", home_abbr: (g.home && g.home.abbr) || "",
                away_name: (g.away && (g.away.name || g.away.abbr)) || "", home_name: (g.home && (g.home.name || g.home.abbr)) || "",
                start_utc: g.start_utc,
                market: "prop", side: side, line: r.line,
                player_name: pname, player_team: pdata.team || "", stat_key: stat,
                price: Math.round(Number(price)), decimal: d,
                book: bookDisplay(r.b.book), book_key: String(r.b.book || "").toLowerCase().replace(/[^a-z0-9]/g, ""),
                play_prob: p, implied_prob: 1 / d, leg_ev: ev,
                kind: "prop_price"
              });
            });
          });
        });
      });
    });

    // Source B: Pipeline's tested prop plays (props.top[game_id])
    var topMap = P.top || {};
    Object.keys(topMap).forEach(function (gid) {
      var g = gameMap[gid];
      if (!g) return;
      var players = P.games[gid] || {};
      (Array.isArray(topMap[gid]) ? topMap[gid] : []).forEach(function (t) {
        if (!t || !t.player || !t.stat || !t.side || !t.book || !num(t.line) || !num(t.price) || t.moved != null) return;
        if (paused[g.sport + ":" + t.stat]) return;
        var pdata = players[t.player];
        var stObj = pdata && pdata.stats && pdata.stats[t.stat];
        if (!stObj || !Array.isArray(stObj.books) || pdata.sit >= 0.95) return;
        var side = String(t.side).toLowerCase();
        if (side !== "over" && side !== "under") return;
        var bKey = String(t.book).toLowerCase().replace(/[^a-z0-9]/g, "");
        // Require exact match in props.games books so server private.prop_quotes can price it
        var matched = stObj.books.filter(function (b) {
          return b && String(b.book || "").toLowerCase().replace(/[^a-z0-9]/g, "") === bKey
            && Math.abs(Number(b.line) - Number(t.line)) < 1e-9
            && Math.round(Number(b[side])) === Math.round(Number(t.price));
        })[0];
        if (!matched) return;
        var d = americanToDecimal(t.price);
        if (!d || d > pr.maxDecimal) return;
        var mkt = num(t.market) && t.market > 0 && t.market < 1 ? t.market : (1 / d);
        var ours = num(t.ours) && t.ours > 0 && t.ours < 1 ? t.ours : null;
        if (!ours || ours <= mkt) return;
        // Conservative 50% shrink toward no-vig market probability
        var p = mkt + pr.topShrink * (ours - mkt);
        var ev = p * d - 1;
        if (ev < pr.topMinEv || ev > pr.topMaxEv || p < rules.minLegProb) return;
        addPropLeg({
          game_id: gid, sport: g.sport, untested: false,
          away_abbr: (g.away && g.away.abbr) || "", home_abbr: (g.home && g.home.abbr) || "",
          away_name: (g.away && (g.away.name || g.away.abbr)) || "", home_name: (g.home && (g.home.name || g.home.abbr)) || "",
          start_utc: g.start_utc,
          market: "prop", side: side, line: Number(t.line),
          player_name: t.player, player_team: t.team || pdata.team || "", stat_key: t.stat,
          price: Math.round(Number(t.price)), decimal: d,
          book: bookDisplay(matched.book), book_key: bKey,
          play_prob: p, implied_prob: 1 / d, leg_ev: ev,
          kind: "prop_top"
        });
      });
    });

    return Object.keys(byKey).map(function (k) { return byKey[k]; });
  }

  function scoreCombo(legs, rules) {
    var dec = 1, prob = 1, untested = false;
    for (var i = 0; i < legs.length; i++) {
      dec *= legs[i].decimal;
      prob *= legs[i].play_prob;
      if (legs[i].untested) untested = true;
    }
    var ev = prob * dec - 1;
    if (dec < rules.minParlayDecimal) return null;
    if (ev < rules.minParlayEv || ev > rules.maxParlayEv) return null;
    return {
      name: generateParlayName(legs),
      untested: untested,
      legs: legs.slice(), leg_count: legs.length, same_book: true, book: legs[0].book,
      combined_decimal: Math.round(dec * 1e6) / 1e6,
      combined_price: decimalToAmerican(dec),
      play_prob: prob, russdex_prob: prob,
      implied_prob: 1 / dec, ev: ev,
      key: legs.map(function (l) { return l.game_id + ":" + l.market + ":" + (l.player_name || "") + ":" + (l.stat_key || "") + ":" + l.side; }).sort().join("|")
    };
  }

  function buildEvParlays(games, opts) {
    var o = opts || {};
    var rules = Object.assign({}, EV_RULES, o.rules || {});
    var nowMs = isFinite(o.nowMs) ? o.nowMs : Date.now();
    var legs = priceWatchLegs(games, o).concat(propEvLegs(games, o)).filter(function (l) {
      var start = Date.parse(l.start_utc);
      return start > nowMs && start <= nowMs + rules.maxHoursAhead * 3600000 && l.decimal >= rules.minLegDecimal;
    });
    // If near-term legs cannot fill the collapsed view, add later games (up to a week)
    // and show their dates. Untested sports are often scheduled several days ahead.
    var near = combineEvLegs(legs, rules);
    if (near.length >= Math.min(rules.maxSuggestions, rules.collapsedCount) || o.strictWindow) return near;
    var all = priceWatchLegs(games, o).concat(propEvLegs(games, o)).filter(function (l) {
      var start = Date.parse(l.start_utc);
      return start > nowMs && start <= nowMs + 7 * 24 * 3600000 && l.decimal >= rules.minLegDecimal;
    });
    var later = combineEvLegs(all, rules), used = Object.create(null);
    near.forEach(function (c) { c.legs.forEach(function (l) { used[l.game_id] = 1; }); });
    later.forEach(function (c) {
      if (near.length >= rules.maxSuggestions) return;
      if (c.legs.some(function (l) { return used[l.game_id]; })) return;
      c.legs.forEach(function (l) { used[l.game_id] = 1; });
      near.push(c);
    });
    return near;
  }

  function combineEvLegs(legs, rules) {
    var byBook = Object.create(null);
    legs.forEach(function (l) {
      var bk = byBook[l.book_key] || (byBook[l.book_key] = Object.create(null));
      // One leg per game per book: prefer tested over untested, then lowest qualifying EV
      var cur = bk[l.game_id];
      if (!cur || (cur.untested && !l.untested) || (cur.untested === l.untested && l.leg_ev < cur.leg_ev)) bk[l.game_id] = l;
    });
    var combos = [];
    Object.keys(byBook).forEach(function (key) {
      var pool = Object.keys(byBook[key]).map(function (gid) { return byBook[key][gid]; })
        .sort(function (a, b) { return Date.parse(a.start_utc) - Date.parse(b.start_utc) || (a.game_id < b.game_id ? -1 : 1); });
      for (var i = 0; i < pool.length; i++) {
        for (var j = i + 1; j < pool.length; j++) {
          var c2 = scoreCombo([pool[i], pool[j]], rules);
          if (c2) combos.push(c2);
          for (var k = j + 1; k < pool.length; k++) {
            var c3 = scoreCombo([pool[i], pool[j], pool[k]], rules);
            if (c3) combos.push(c3);
          }
        }
      }
    });
    // Prefer tested combos first, then higher combined play chance, then earlier games.
    combos.sort(function (a, b) {
      return (a.untested ? 1 : 0) - (b.untested ? 1 : 0) || b.play_prob - a.play_prob || Date.parse(a.legs[0].start_utc) - Date.parse(b.legs[0].start_utc) || (a.key < b.key ? -1 : 1);
    });
    var picked = [], used = Object.create(null), books = Object.create(null);
    function overlap(c) { return c.legs.some(function (l) { return used[l.game_id]; }); }
    function take(c) { c.legs.forEach(function (l) { used[l.game_id] = true; }); books[c.book] = true; picked.push(c); }
    [true, false].forEach(function (newBookOnly) {
      [2, 3].forEach(function (n) {
        for (var i = 0; i < combos.length && picked.length < rules.maxSuggestions; i++) {
          var c = combos[i];
          if (c.leg_count !== n || overlap(c) || (newBookOnly && books[c.book])) continue;
          if (picked.some(function (p) { return p.key === c.key; })) continue;
          take(c);
        }
      });
    });
    return picked;
  }

  // ---------- Combined Hit-Chance for Posted Parlays ----------

  function propHitChance(l) {
    var h = global.RussdexCommunityHost || {};
    var P = null;
    try { P = typeof h.propData === "function" ? h.propData() : null; } catch (e) {}
    P = publishedProps(P);
    var row = P && P.games && P.games[l.game_id] && P.games[l.game_id][l.player_name];
    var st = row && row.stats && row.stats[l.stat_key || l.stat];
    var side = String(l.side || "").toLowerCase();
    if (st && Array.isArray(st.books)) {
      var fair = [];
      st.books.forEach(function (b) {
        if (!b || Math.abs(Number(b.line) - Number(l.line)) > 1e-9) return;
        var o = americanToDecimal(b.over), u = americanToDecimal(b.under);
        if (o && u) fair.push(devigPower2Way(o, u));
      });
      if (fair.length) {
        var over = fair.reduce(function (a, b) { return a + b; }, 0) / fair.length;
        return side === "under" ? 1 - over : over;
      }
    }
    var d = americanToDecimal(l.price);
    return d ? 1 / d : null;
  }

  function computeParlayHitChance(parlay, opts) {
    if (!parlay || !Array.isArray(parlay.legs) || !parlay.legs.length) return null;
    if (parlay.status === "won") return { state: "won", pct: 100, label: "Hit" };
    if (parlay.status === "lost") return { state: "lost", pct: 0, label: "Miss" };
    if (parlay.status === "push") return { state: "push", pct: null, label: "Push" };
    if (parlay.status === "void") return { state: "void", pct: null, label: "Void" };

    var hitHelper = global.RussdexPickHit;
    if (!hitHelper || typeof hitHelper.computeHitChance !== "function") return null;
    var o = opts || {};
    var getGame = typeof o.getGame === "function" ? o.getGame : function (gid) {
      var list = Array.isArray(o.games) ? o.games : [];
      for (var i = 0; i < list.length; i++) if ((list[i].sport + ":" + list[i].event_id) === gid) return list[i];
      return null;
    };
    var getLive = typeof o.getLiveScore === "function" ? o.getLiveScore : function (gid) {
      return o.liveScores ? o.liveScores[gid] || null : null;
    };

    var combined = 1;
    var anyLive = false;
    var anyActive = false;
    var knownCount = 0;

    for (var i = 0; i < parlay.legs.length; i++) {
      var l = parlay.legs[i];
      if (l.status === "lost") return { state: "lost", pct: 0, label: "Miss" };
      if (l.status === "won" || l.status === "push" || l.status === "void") continue;
      anyActive = true;
      var legHit = hitHelper.computeHitChance(l, { game: getGame(l.game_id), liveScore: getLive(l.game_id) });
      if (!legHit && l.market === "prop") {
        var pp = propHitChance(l);
        if (pp != null) legHit = { prob: pp, pct: Math.round(pp * 100), state: "pregame" };
      }
      if (!legHit || !num(legHit.pct)) return null;
      if (legHit.state === "live") anyLive = true;
      combined *= Math.max(0.01, Math.min(0.99, legHit.pct / 100));
      knownCount++;
    }

    if (!anyActive || !knownCount) return null;
    var pct = Math.max(1, Math.min(99, Math.round(combined * 100)));
    return {
      state: anyLive ? "live" : "pregame",
      pct: pct,
      label: pct + "% to hit · " + (anyLive ? "Live" : "Russdex")
    };
  }

  // ---------- Persistent Parlay Slip State & UI ----------

  var slipState = {
    legs: [],
    units: "1",
    note: "",
    open: false,
    busy: false,
    err: "",
    notice: "",
    lastEvList: [],
    evMore: false
  };

  function loadStoredSlip() {
    try {
      var raw = global.localStorage && global.localStorage.getItem(STORAGE_KEY);
      if (!raw) return;
      var parsed = JSON.parse(raw);
      if (parsed && Array.isArray(parsed.legs)) {
        slipState.legs = parsed.legs.slice(0, MAX_LEGS);
      }
      if (parsed && parsed.units != null) slipState.units = String(parsed.units);
      if (parsed && typeof parsed.note === "string") slipState.note = parsed.note.slice(0, 280);
    } catch (_) {}
  }

  function saveSlip() {
    try {
      if (!global.localStorage) return;
      global.localStorage.setItem(STORAGE_KEY, JSON.stringify({
        legs: slipState.legs,
        units: slipState.units,
        note: slipState.note
      }));
    } catch (_) {}
  }

  function findHostGame(gameId) {
    var h = global.RussdexCommunityHost || {};
    var list = [];
    try {
      if (typeof h.allGames === "function") list = h.allGames() || [];
      else if (global.RussdexGamedayHost && typeof global.RussdexGamedayHost.games === "function") list = global.RussdexGamedayHost.games() || [];
      else if (Array.isArray(h.games)) list = h.games;
    } catch (e) { list = []; }
    for (var i = 0; i < list.length; i++) {
      var g = list[i];
      if ((g.sport + ":" + g.event_id) === gameId) return g;
    }
    return null;
  }

  function sideProbForMarket(m, side) {
    var mod = m && m.model;
    var sl = m && m.side_labels;
    if (!mod || !sl) return null;
    if (side === sl.a) return num(mod.prob_a) ? mod.prob_a : null;
    if (side === sl.b) return num(mod.prob_b) ? mod.prob_b : null;
    if (sl.d && side === sl.d) return num(mod.prob_draw) ? mod.prob_draw : null;
    return null;
  }

  function resolveLegProb(leg) {
    if (num(leg.russdex_prob) && leg.russdex_prob > 0 && leg.russdex_prob < 1) return leg.russdex_prob;
    var g = findHostGame(leg.game_id);
    if (!g || !Array.isArray(g.markets)) return null;
    for (var i = 0; i < g.markets.length; i++) {
      var m = g.markets[i];
      if (m.market === leg.market) {
        var p = sideProbForMarket(m, leg.side);
        if (num(p)) return p;
      }
    }
    return null;
  }

  function addLeg(leg, opts) {
    if (!leg || !leg.game_id || !leg.market || !leg.side) return { ok: false, reason: "Invalid leg" };
    var o = opts || {};
    var clean = {
      game_id: String(leg.game_id),
      sport: String(leg.sport || "").toLowerCase(),
      away_abbr: String(leg.away_abbr || ""),
      home_abbr: String(leg.home_abbr || ""),
      away_name: String(leg.away_name || leg.away_abbr || ""),
      home_name: String(leg.home_name || leg.home_abbr || ""),
      away_logo: String(leg.away_logo || ""),
      home_logo: String(leg.home_logo || ""),
      start_utc: leg.start_utc || null,
      market: String(leg.market).toLowerCase(),
      side: (String(leg.market).toLowerCase() === "total" || String(leg.market).toLowerCase() === "prop") ? String(leg.side).toLowerCase() : String(leg.side),
      line: String(leg.market).toLowerCase() === "moneyline" ? null : (leg.line != null && leg.line !== "" ? Number(leg.line) : null),
      player_name: String(leg.player_name || leg.player || ""),
      player_team: String(leg.player_team || leg.team || ""),
      stat_key: String(leg.stat_key || leg.stat || "").toLowerCase(),
      price: Math.round(Number(leg.price)),
      book: bookDisplay(leg.book || ""),
      russdex_prob: resolveLegProb(leg),
      play_prob: num(leg.play_prob) && leg.play_prob > 0 && leg.play_prob < 1 ? leg.play_prob : null
    };
    if (!americanToDecimal(clean.price)) return { ok: false, reason: "No active price for this leg." };

    slipState.err = "";
    var existingIdx = -1;
    for (var i = 0; i < slipState.legs.length; i++) {
      if (slipState.legs[i].game_id === clean.game_id) { existingIdx = i; break; }
    }
    var desc = (clean.market === "prop" && clean.player_name ? clean.player_name + " " : "") + fmtLegPick(clean);
    if (existingIdx >= 0) {
      slipState.legs[existingIdx] = clean;
      slipState.notice = "Replaced with " + desc + " (one leg per game).";
    } else {
      if (slipState.legs.length >= MAX_LEGS) {
        slipState.err = "Parlays are capped at " + MAX_LEGS + " legs.";
        slipState.open = true;
        renderSlip();
        return { ok: false, reason: slipState.err };
      }
      slipState.legs.push(clean);
      slipState.notice = "Added " + desc + ".";
    }
    if (o.open) slipState.open = true;
    saveSlip();
    renderSlip();
    return { ok: true, count: slipState.legs.length };
  }

  function removeLeg(gameId) {
    slipState.legs = slipState.legs.filter(function (l) { return l.game_id !== gameId; });
    slipState.err = "";
    slipState.notice = "";
    if (!slipState.legs.length) slipState.open = false;
    saveSlip();
    renderSlip();
  }

  function loadLegs(legs, opts) {
    if (!Array.isArray(legs) || !legs.length) return;
    slipState.legs = [];
    slipState.err = "";
    slipState.notice = "";
    legs.slice(0, MAX_LEGS).forEach(function (l) { addLeg(l, { open: false }); });
    slipState.notice = "Loaded " + slipState.legs.length + "-leg +EV parlay into slip.";
    if (!opts || opts.open !== false) slipState.open = true;
    saveSlip();
    renderSlip();
  }

  function clearSlip() {
    slipState.legs = [];
    slipState.note = "";
    slipState.err = "";
    slipState.notice = "";
    slipState.open = false;
    saveSlip();
    renderSlip();
  }

  function openSlip() { slipState.open = true; slipState.err = ""; renderSlip(); }
  function closeSlip() { slipState.open = false; renderSlip(); }

  function getIncludeUntested() {
    try { return typeof localStorage !== "undefined" && localStorage.getItem(UNTESTED_KEY) === "1"; } catch (e) { return false; }
  }
  function setIncludeUntested(v) {
    try { if (typeof localStorage !== "undefined") localStorage.setItem(UNTESTED_KEY, v ? "1" : "0"); } catch (e) {}
  }

  function hostMarks() {
    var h = global.RussdexCommunityHost || {};
    var m = global.RussdexParlayMarks || globalThis.RussdexParlayMarks || {};
    return {
      mark: typeof h.mark === "function" ? h.mark : m.mark,
      sportMark: typeof h.sportMark === "function" ? h.sportMark : m.sportMark,
      playerMark: typeof h.playerMark === "function" ? h.playerMark : m.playerMark
    };
  }
  function hydrateParlayMedia() {
    var h = global.RussdexCommunityHost || {}, m = global.RussdexParlayMarks || globalThis.RussdexParlayMarks || {};
    var fn = typeof h.hydrate === "function" ? h.hydrate : m.hydrate;
    if (typeof fn === "function") { try { fn(); } catch (e) {} }
  }
  function playerChipHtml(sport, team, name) {
    hydrateParlayMedia();
    var h = hostMarks();
    var pic = typeof h.playerMark === "function" ? h.playerMark(sport, team, name) : "";
    return '<span class="tap-player parlay-player-chip" role="link" tabindex="0" data-act="player" data-k="' + esc(sport) + '" data-id="' + esc(team || "") + '" data-n="' + esc(name) + '" aria-label="Open ' + esc(name) + ' player page">' +
      pic + '<span class="parlay-player-name">' + esc(name) + '</span>' +
      (team ? '<span class="parlay-player-team muted">' + esc(team) + '</span>' : '') +
      '</span>';
  }
  function teamMarkHtml(sport, abbr, name) {
    var h = hostMarks();
    var mark = typeof h.mark === "function" ? h.mark(sport, abbr) : "";
    if (!mark) return "";
    return '<button type="button" class="parlay-logo-btn" data-act="team" data-sport="' + esc(sport) + '" data-team="' + esc(name || abbr) + '" tabindex="-1" aria-hidden="true">' + mark + "</button>";
  }
  function sportMarkHtml(sport) {
    var h = hostMarks();
    var logo = typeof h.sportMark === "function" ? h.sportMark(sport) : "";
    var label = SPORT_LABELS[sport] || String(sport || "").toUpperCase();
    return '<span class="parlay-sport-badge" title="' + esc(label) + '">' + (logo || esc(label)) + "</span>";
  }
  function teamLinkHtml(sport, abbr, name) {
    return '<button type="button" class="parlay-team-link" data-act="team" data-sport="' + esc(sport) + '" data-team="' + esc(name || abbr) + '">' + esc(abbr) + "</button>";
  }

  function renderEvSection(games, opts) {
    var o = Object.assign({}, opts || {});
    var includeUntested = typeof o.includeUntested === "boolean" ? o.includeUntested : getIncludeUntested();
    o.includeUntested = includeUntested;
    var list = buildEvParlays(games, o);
    slipState.lastEvList = list;
    slipState.lastEvArgs = { games: games, opts: opts || {} };

    var toggleBtn = '<button type="button" class="ev-untested-toggle' + (includeUntested ? " on" : "") + '" data-parlay-act="toggle-untested" aria-pressed="' + (includeUntested ? "true" : "false") + '">' +
      '<span class="ev-toggle-dot" aria-hidden="true"></span>Include untested sports' +
    '</button>';

    var header = '<div class="ev-parlays-head">' +
      '<div><h2 class="ev-parlays-title">+EV Parlays</h2>' +
      '<p class="muted small ev-parlays-sub">2–3 legs, one per game, at one sportsbook.</p></div>' +
      toggleBtn +
      '</div>';

    if (!list.length) {
      var untestedCount = 0;
      if (!includeUntested) {
        untestedCount = buildEvParlays(games, Object.assign({}, o, { includeUntested: true })).length;
      }
      var emptyMsg = untestedCount > 0
        ? 'No tested +EV parlays qualify right now. ' + untestedCount + ' untested college/soccer/UFC ' + (untestedCount === 1 ? 'parlay is' : 'parlays are') + ' available. ' +
          '<button type="button" class="text-link ev-show-untested-btn" data-parlay-act="enable-untested">Show untested</button>'
        : 'No +EV parlays qualify right now. Suggestions need at least two upcoming games with a tested prop play or better-price play at the same sportsbook.';
      return '<section class="ev-parlays-sec" aria-label="Suggested +EV parlays">' +
        header +
        '<div class="ev-parlays-empty muted small">' + emptyMsg + '</div>' +
        '</section>';
    }

    var cards = list.map(function (c, idx) {
      var evPct = "+" + (c.ev * 100).toFixed(1) + "% EV";
      var playPct = Math.round(c.play_prob * 100) + "%";
      var bkPct = Math.round(c.implied_prob * 100) + "%";
      var legsHtml = c.legs.map(function (l) {
        var leftHtml = l.market === "prop" && l.player_name
          ? sportMarkHtml(l.sport) + playerChipHtml(l.sport, l.player_team, l.player_name)
          : sportMarkHtml(l.sport) +
            teamMarkHtml(l.sport, l.away_abbr, l.away_name) +
            teamLinkHtml(l.sport, l.away_abbr, l.away_name) +
            '<span class="muted">@</span>' +
            teamMarkHtml(l.sport, l.home_abbr, l.home_name) +
            teamLinkHtml(l.sport, l.home_abbr, l.home_name);
        var legNow = isFinite(o.nowMs) ? o.nowMs : Date.now();
        var dateHtml = "";
        if (Date.parse(l.start_utc) - legNow > EV_RULES.maxHoursAhead * 3600000) {
          try { dateHtml = '<small class="ev-parlay-date muted">' + esc(new Date(l.start_utc).toLocaleDateString("en-US", { weekday:"short", month:"short", day:"numeric", timeZone:"America/New_York" })) + '</small>'; } catch (e) {}
        }
        return '<div class="ev-parlay-leg">' +
          '<div class="ev-parlay-leg-match">' + leftHtml + dateHtml + '</div>' +
          '<div class="ev-parlay-leg-pick">' +
            '<strong>' + esc(fmtLegPick(l)) + '</strong>' +
            '<span class="ev-parlay-leg-odds">' + esc(fmtAmerican(l.price)) + '</span>' +
          '</div>' +
        '</div>';
      }).join("");

      return '<article class="ev-parlay-card' + (idx >= EV_RULES.collapsedCount && !slipState.evMore ? " ev-extra" : "") + '">' +
        '<div class="ev-parlay-title-row">' +
          '<h3 class="ev-parlay-name">' + esc(c.name || generateParlayName(c.legs)) + '</h3>' +
          (c.untested ? '<span class="ev-untested-badge" title="Includes a sport not yet proven in testing">Untested</span>' : '') +
        '</div>' +
        '<div class="ev-parlay-top">' +
          '<span class="ev-parlay-meta">' + c.leg_count + '-leg · ' + esc(c.book) + '</span>' +
          '<div class="ev-parlay-badges">' +
            '<span class="ev-parlay-odds">' + esc(fmtAmerican(c.combined_price)) + '</span>' +
            '<span class="ev-parlay-ev">' + esc(evPct) + '</span>' +
          '</div>' +
        '</div>' +
        '<div class="ev-parlay-legs">' + legsHtml + '</div>' +
        '<div class="ev-parlay-foot">' +
          '<div class="ev-parlay-stats small" title="Fair chance: combined fair chance of the legs. Implied: the chance implied by the combined odds.">' +
            '<span>Fair chance <strong>' + playPct + '</strong></span>' +
            '<span>Implied <strong>' + bkPct + '</strong></span>' +
          '</div>' +
          '<button type="button" class="btn primary ev-parlay-load" data-parlay-act="load-ev" data-ev-idx="' + idx + '">Load into slip</button>' +
        '</div>' +
      '</article>';
    }).join("");

    var more = list.length > EV_RULES.collapsedCount
      ? '<button type="button" class="text-link small ev-parlays-more" data-parlay-act="toggle-ev-more">' + (slipState.evMore ? "Show fewer" : "See " + (list.length - EV_RULES.collapsedCount) + " more") + "</button>"
      : "";

    return '<section class="ev-parlays-sec" aria-label="Suggested +EV parlays">' +
      header +
      '<div class="ev-parlays-grid">' + cards + '</div>' + more +
    '</section>';
  }

  function ensureContainer(id, cls) {
    if (typeof document === "undefined") return null;
    var el = document.getElementById(id);
    if (!el) {
      el = document.createElement("div");
      el.id = id;
      if (cls) el.className = cls;
      document.body.appendChild(el);
    }
    return el;
  }

  function renderSlip() {
    if (typeof document === "undefined") return;
    var bar = ensureContainer("parlaySlipBar", "parlay-slip-bar");
    var sheet = ensureContainer("parlaySlipOverlay", "comm-overlay parlay-slip-overlay");
    if (!bar || !sheet) return;

    var count = slipState.legs.length;
    var combo = count ? combineLegs(slipState.legs, slipState.units) : null;

    if (count > 0 && !slipState.open) {
      bar.hidden = false;
      bar.innerHTML = '<button type="button" class="parlay-bar-btn" data-parlay-act="open-slip">' +
        '<span class="parlay-bar-count">' + count + '</span>' +
        '<span class="parlay-bar-text">Parlay slip' + (count >= 2 && combo ? ' · <strong>' + esc(fmtAmerican(combo.price)) + '</strong>' : ' · Add 1 more leg') +
          (slipState.notice ? '<small class="parlay-bar-note" role="status">' + esc(slipState.notice) + '</small>' : '') + '</span>' +
        '<span class="parlay-bar-open">Open</span>' +
      '</button>';
    } else {
      bar.hidden = true;
      bar.innerHTML = "";
    }

    if (!slipState.open) {
      sheet.hidden = true;
      sheet.innerHTML = "";
      return;
    }

    sheet.hidden = false;
    hydrateParlayMedia();
    var slipBooks = [];
    slipState.legs.forEach(function (l) { var b = l.book ? bookDisplay(l.book) : ""; if (b && slipBooks.indexOf(b) < 0) slipBooks.push(b); });
    var sameBook = slipBooks.length === 1 && slipState.legs.every(function (l) { return !!l.book; });
    var legsHtml = count ? slipState.legs.map(function (l) {
      return '<div class="parlay-slip-leg">' +
        '<div class="parlay-slip-leg-main">' +
          '<div class="parlay-slip-leg-match small muted">' +
            (l.market === "prop" && l.player_name
              ? sportMarkHtml(l.sport) + playerChipHtml(l.sport, l.player_team, l.player_name) + '<span class="parlay-slip-mu">(' + esc(l.away_abbr + "@" + l.home_abbr) + ')</span>'
              : sportMarkHtml(l.sport) +
                teamMarkHtml(l.sport, l.away_abbr, l.away_name) +
                teamLinkHtml(l.sport, l.away_abbr, l.away_name) +
                '<span>@</span>' +
                teamMarkHtml(l.sport, l.home_abbr, l.home_name) +
                teamLinkHtml(l.sport, l.home_abbr, l.home_name)) +
          '</div>' +
          '<div class="parlay-slip-leg-pick">' +
            '<strong>' + esc(fmtLegPick(l)) + '</strong>' +
            '<span class="parlay-slip-leg-price">' + esc(fmtAmerican(l.price)) + (l.book && !sameBook ? ' · ' + esc(l.book) : '') + '</span>' +
          '</div>' +
        '</div>' +
        '<button type="button" class="parlay-leg-rm" data-parlay-act="remove-leg" data-game="' + esc(l.game_id) + '" aria-label="Remove leg">✕</button>' +
      '</div>';
    }).join("") : '<p class="muted small">Your parlay slip is empty. Add 2–8 legs from Today, Games, or the pick screen.</p>';

    var unitBtns = UNIT_PRESETS.map(function (u) {
      var active = Number(slipState.units) === u;
      return '<button type="button" class="parlay-unit-btn' + (active ? " on" : "") + '" data-parlay-act="set-units" data-units="' + u + '">' + u + 'u</button>';
    }).join("");

    var canPost = count >= MIN_LEGS && count <= MAX_LEGS && !slipState.busy;
    var summaryHtml = "";
    if (count >= 2 && combo) {
      var fair = 1, allFair = slipState.legs.length > 0;
      slipState.legs.forEach(function (l) {
        if (num(l.play_prob) && l.play_prob > 0 && l.play_prob < 1) fair *= l.play_prob; else allFair = false;
      });
      var chanceLabel = '', chanceVal = null;
      if (allFair) { chanceLabel = 'Fair chance (other books)'; chanceVal = fair; }
      else if (combo.russdexProb != null) { chanceLabel = 'Russdex chance'; chanceVal = combo.russdexProb; }
      summaryHtml = '<div class="parlay-slip-summary">' +
        '<div class="parlay-slip-row"><span>Combined odds</span><strong>' + esc(fmtAmerican(combo.price)) + '</strong></div>' +
        '<div class="parlay-slip-row"><span>Payout (' + esc(combo.units) + 'u)</span><strong>+' + combo.profitUnits.toFixed(2) + 'u <span class="muted small">(' + combo.payoutUnits.toFixed(2) + 'u total)</span></strong></div>' +
        (chanceVal != null ? '<div class="parlay-slip-row"><span>' + chanceLabel + '</span><strong>' + Math.round(chanceVal * 100) + '%</strong></div>' : '') +
        (combo.impliedProb != null ? '<div class="parlay-slip-row"><span>Implied by the odds</span><strong>' + Math.round(combo.impliedProb * 100) + '%</strong></div>' : '') +
        (combo.bookLabel && combo.bookLabel !== 'Mixed' ? '<div class="parlay-slip-row"><span>Sportsbook</span><strong>' + esc(combo.bookLabel) + '</strong></div>' : '') +
      '</div>';
    }

    sheet.innerHTML = '<div class="comm-modal parlay-slip-modal">' +
      '<div class="comm-modal-head">' +
        '<h3>Parlay slip <span class="muted small">(' + count + '/' + MAX_LEGS + ')</span></h3>' +
        '<button type="button" class="comm-close-btn" data-parlay-act="close-slip" aria-label="Close">✕</button>' +
      '</div>' +
      '<div class="parlay-slip-body">' +
      (count >= 2 ? '<div class="parlay-slip-name">' + esc(generateParlayName(slipState.legs)) + '</div>' : '') +
      '<p class="muted small parlay-slip-rule">2–8 legs · One leg per game (combined odds assume independent legs).</p>' +
      (slipState.notice ? '<p class="small parlay-slip-notice">' + esc(slipState.notice) + '</p>' : '') +
      '<div class="parlay-slip-legs">' + legsHtml + '</div>' +
      summaryHtml +
      (count > 0 ? '<div class="parlay-slip-units">' +
        '<div class="parlay-slip-units-head"><span class="small muted">Units</span><input type="number" class="parlay-units-input" data-parlay-input="units" min="0.01" max="5" step="0.25" value="' + esc(slipState.units) + '" aria-label="Units"></div>' +
        '<div class="parlay-unit-presets">' + unitBtns + '</div>' +
      '</div>' +
      '<div class="parlay-slip-note-wrap">' +
        '<textarea class="parlay-note-input" data-parlay-input="note" maxlength="280" rows="2" placeholder="Optional note (280 chars max)…">' + esc(slipState.note) + '</textarea>' +
      '</div>' : '') +
      (slipState.err ? '<p class="small warn-text" role="status">' + esc(slipState.err) + '</p>' : '') +
      '</div>' +
      '<div class="comm-modal-actions parlay-slip-actions">' +
        '<button type="button" class="btn primary" data-parlay-act="post-parlay"' + (canPost ? '' : ' disabled') + '>' +
          (slipState.busy ? 'Posting…' : (count < 2 ? 'Add ' + (2 - count) + ' more leg' + (count === 0 ? 's' : '') : 'Post parlay')) +
        '</button>' +
        (count > 0 ? '<button type="button" class="btn" data-parlay-act="clear-slip">Clear</button>' : '') +
      '</div>' +
    '</div>';
  }

  function submitSlip() {
    var comm = global.RussdexCommunity;
    var isSignedIn = comm && typeof comm.isSignedIn === "function" ? comm.isSignedIn() : false;
    if (!isSignedIn) {
      if (global.RussdexWelcome && typeof global.RussdexWelcome.open === "function") {
        closeSlip();
        global.RussdexWelcome.open({ force: true });
        return;
      }
      slipState.err = "Sign in to post a parlay.";
      renderSlip();
      return;
    }
    if (!comm || typeof comm.postParlay !== "function") {
      slipState.err = "Community connection is not ready yet.";
      renderSlip();
      return;
    }
    var u = Number(slipState.units);
    if (!isFinite(u) || u < 0.01 || u > 5) {
      slipState.err = "Units must be between 0.01 and 5.";
      renderSlip();
      return;
    }
    slipState.busy = true;
    slipState.err = "";
    renderSlip();

    var payload = slipState.legs.map(function (l) {
      var item = {
        game_id: l.game_id,
        market: l.market,
        side: l.side,
        displayed_price: l.price,
        displayed_line: l.market === "moneyline" ? null : l.line,
        displayed_book: l.book || null
      };
      if (l.market === "prop") {
        item.player_name = l.player_name || "";
        item.stat_key = l.stat_key || "";
      }
      return item;
    });
    var parlayName = generateParlayName(slipState.legs);

    comm.postParlay(payload, Math.round(u * 100) / 100, slipState.note, parlayName).then(function (res) {
      slipState.busy = false;
      if (res && res.ok) {
        clearSlip();
        if (comm.openCommunityTab) comm.openCommunityTab("latest");
      } else {
        var msg = (res && res.error) || "Could not post parlay.";
        // Handle server PRICE_CHANGED|game_id|line|price|book by refreshing that leg
        if (msg.indexOf("BOOK_UNAVAILABLE|") === 0) {
          var bp = msg.split("|");
          var bl = slipState.legs.filter(function (l) { return l.game_id === bp[1]; })[0];
          slipState.err = (bl ? bl.away_abbr + " @ " + bl.home_abbr : "A leg") + ": " + bookDisplay(bp[2] || "that sportsbook") + " no longer has this price, so the parlay was not posted. Remove that leg or try again after the next refresh.";
        } else if (msg.indexOf("PRICE_CHANGED|") === 0) {
          var parts = msg.split("|");
          var gid = parts[1], newLine = parts[2], newPrice = Number(parts[3]), newBook = parts[4] || "";
          var diffs = [];
          for (var i = 0; i < slipState.legs.length; i++) {
            var lg = slipState.legs[i];
            if (lg.game_id !== gid) continue;
            var label = lg.away_abbr + " @ " + lg.home_abbr;
            if (isFinite(newPrice) && newPrice !== lg.price) diffs.push(label + ": " + fmtAmerican(lg.price) + " is now " + fmtAmerican(newPrice));
            if (newLine !== "" && isFinite(Number(newLine)) && lg.market !== "moneyline" && Number(newLine) !== Number(lg.line)) diffs.push(label + ": line " + lg.line + " is now " + Number(newLine));
            if (newBook && lg.book && bookDisplay(newBook) !== lg.book) {
              // Never swap in another sportsbook's price.
              diffs.push(label + ": " + lg.book + " no longer has this price. The leg was not changed.");
              continue;
            }
            if (isFinite(newPrice)) lg.price = newPrice;
            if (newLine !== "" && isFinite(Number(newLine)) && lg.market !== "moneyline") lg.line = Number(newLine);
          }
          saveSlip();
          slipState.err = (diffs.length ? diffs.join(". ") + ". " : "A leg price changed. ") + "Your slip now shows the price the site will post. Tap Post parlay to confirm.";
        } else {
          slipState.err = msg.replace(/^[A-Z_]+:\s*/, "");
        }
        renderSlip();
      }
    }).catch(function (err) {
      slipState.busy = false;
      slipState.err = (err && err.message) || "Could not post parlay.";
      renderSlip();
    });
  }

  function bindEvents() {
    if (typeof document === "undefined" || global.__russdexParlaysBound) return;
    global.__russdexParlaysBound = true;

    document.addEventListener("click", function (e) {
      var btn = e.target && e.target.closest ? e.target.closest("[data-parlay-act]") : null;
      if (!btn) {
        var ov = document.getElementById("parlaySlipOverlay");
        if (ov && !ov.hidden && e.target === ov) { closeSlip(); }
        return;
      }
      var act = btn.getAttribute("data-parlay-act");
      if (act === "open-slip") openSlip();
      else if (act === "close-slip") closeSlip();
      else if (act === "clear-slip") clearSlip();
      else if (act === "remove-leg") removeLeg(btn.getAttribute("data-game"));
      else if (act === "set-units") {
        slipState.units = btn.getAttribute("data-units") || "1";
        saveSlip();
        renderSlip();
      } else if (act === "post-parlay") {
        submitSlip();
      } else if (act === "toggle-untested" || act === "enable-untested") {
        var next = act === "enable-untested" ? true : !getIncludeUntested();
        setIncludeUntested(next);
        slipState.evMore = false;
        var secU = btn.closest(".ev-parlays-sec");
        if (secU && slipState.lastEvArgs) {
          var tmp = document.createElement("div");
          tmp.innerHTML = renderEvSection(slipState.lastEvArgs.games, Object.assign({}, slipState.lastEvArgs.opts, { includeUntested: next }));
          if (tmp.firstElementChild) { secU.replaceWith(tmp.firstElementChild); hydrateParlayMedia(); }
        }
      } else if (act === "toggle-ev-more") {
        slipState.evMore = !slipState.evMore;
        var sec = btn.closest(".ev-parlays-sec");
        if (sec) {
          sec.querySelectorAll(".ev-parlay-card").forEach(function (c, i) { c.classList.toggle("ev-extra", i >= EV_RULES.collapsedCount && !slipState.evMore); });
          btn.textContent = slipState.evMore ? "Show fewer" : "See " + Math.max(0, sec.querySelectorAll(".ev-parlay-card").length - EV_RULES.collapsedCount) + " more";
        }
      } else if (act === "load-ev") {
        var idx = Number(btn.getAttribute("data-ev-idx"));
        var item = slipState.lastEvList[idx];
        if (item && item.legs) loadLegs(item.legs, { open: true });
      } else if (act === "add-leg") {
        var legData = {
          game_id: btn.getAttribute("data-game-id"),
          sport: btn.getAttribute("data-sport"),
          away_abbr: btn.getAttribute("data-away"),
          home_abbr: btn.getAttribute("data-home"),
          away_name: btn.getAttribute("data-away-name") || btn.getAttribute("data-away"),
          home_name: btn.getAttribute("data-home-name") || btn.getAttribute("data-home"),
          away_logo: btn.getAttribute("data-away-logo") || "",
          home_logo: btn.getAttribute("data-home-logo") || "",
          start_utc: btn.getAttribute("data-start") || null,
          market: btn.getAttribute("data-pmarket") || btn.getAttribute("data-market"),
          side: btn.getAttribute("data-side"),
          line: btn.getAttribute("data-line") !== "" && btn.getAttribute("data-line") != null ? Number(btn.getAttribute("data-line")) : null,
          player_name: btn.getAttribute("data-player") || "",
          player_team: btn.getAttribute("data-team") || "",
          stat_key: btn.getAttribute("data-stat") || "",
          price: Number(btn.getAttribute("data-price")),
          book: btn.getAttribute("data-book") || ""
        };
        e.stopPropagation();
        e.preventDefault();
        var adjusted = usePublishedManualQuote(legData);
        var added = addLeg(legData, { open: false });
        if (adjusted && added.ok) {
          slipState.notice += " Using the site's posted price " + fmtAmerican(legData.price) + ".";
          renderSlip();
        }
      }
    });

    document.addEventListener("input", function (e) {
      var inp = e.target && e.target.getAttribute ? e.target.getAttribute("data-parlay-input") : null;
      if (!inp) return;
      if (inp === "units") {
        slipState.units = e.target.value;
        saveSlip();
        // Update summary numbers without destroying input focus
        var summaryEl = document.querySelector("#parlaySlipOverlay .parlay-slip-summary");
        var combo = slipState.legs.length >= 2 ? combineLegs(slipState.legs, slipState.units) : null;
        if (summaryEl && combo) {
          var rows = summaryEl.querySelectorAll(".parlay-slip-row strong");
          if (rows[1]) rows[1].innerHTML = "+" + combo.profitUnits.toFixed(2) + 'u <span class="muted small">(' + combo.payoutUnits.toFixed(2) + "u total)</span>";
        }
      } else if (inp === "note") {
        slipState.note = String(e.target.value || "").slice(0, 280);
        saveSlip();
      }
    });
  }

  loadStoredSlip();
  if (typeof document !== "undefined") {
    if (document.readyState === "loading") {
      document.addEventListener("DOMContentLoaded", function () { bindEvents(); renderSlip(); });
    } else {
      bindEvents();
      renderSlip();
    }
  }

  global.RussdexParlays = {
    EV_RULES: EV_RULES,
    americanToDecimal: americanToDecimal,
    decimalToAmerican: decimalToAmerican,
    fmtAmerican: fmtAmerican,
    fmtLegPick: fmtLegPick,
    combineLegs: combineLegs,
    rememberPublishedGame: rememberPublishedGame,
    publishedGame: publishedGame,
    rememberPublishedProps: rememberPublishedProps,
    publishedProps: publishedProps,
    buildEvParlays: buildEvParlays,
    propEvLegs: propEvLegs,
    generateParlayName: generateParlayName,
    propStatLabel: propStatLabel,
    getIncludeUntested: getIncludeUntested,
    setIncludeUntested: setIncludeUntested,
    renderEvSection: renderEvSection,
    computeParlayHitChance: computeParlayHitChance,
    addLeg: addLeg,
    removeLeg: removeLeg,
    loadLegs: loadLegs,
    clearSlip: clearSlip,
    openSlip: openSlip,
    closeSlip: closeSlip,
    renderSlip: renderSlip,
    getSlip: function () { return { legs: slipState.legs.slice(), units: slipState.units, note: slipState.note, open: slipState.open }; }
  };
})(typeof window !== "undefined" ? window : globalThis);
