// Shared eligibility for regular community picks and manual parlay legs.
// The database independently verifies delayed games when a pick is posted.
(function (global) {
  "use strict";
  var PATHS = { nfl:"football/nfl", ncaaf:"football/college-football", nba:"basketball/nba", ncaab:"basketball/mens-college-basketball", nhl:"hockey/nhl", mlb:"baseball/mlb", soccer:"soccer/all", ufc:"mma/ufc" };
  var CACHE_MS = 90000, WINDOW_MS = 9 * 3600000;
  var cache = Object.create(null), pending = Object.create(null), failed = Object.create(null), listeners = [], timer = null;

  function info(g) {
    g = g || {};
    var id = String(g.game_id || ((g.sport || "") + ":" + (g.event_id || "")));
    var p = id.split(":");
    return { id:id, sport:String(g.sport || p[0] || "").toLowerCase(), event:String(g.event_id || p[1] || "") };
  }
  function closedStatus(s) {
    s = String(s || "").toLowerCase();
    return /progress|halftime|final|full_time|end_period|end_of_|canceled|cancelled|postponed|abandoned|suspended|status_end_/.test(s) ||
      ["live","ft"].indexOf(s) >= 0;
  }
  function hostGame(id) {
    var h = global.RussdexCommunityHost || {};
    try {
      var list = typeof h.allGames === "function" ? h.allGames() || [] : [];
      for (var i=0;i<list.length;i++) if (list[i] && (list[i].sport + ":" + list[i].event_id) === id) return list[i];
    } catch (e) {}
    return null;
  }
  function startOf(g, other) {
    var t = Date.parse((g && g.start_utc) || "");
    if (!isFinite(t) && other) t = Date.parse(other.start_utc || "");
    return t;
  }
  function closed(g) {
    if (!g) return false;
    var id = info(g).id, h = global.RussdexCommunityHost || {}, items = [g], other = hostGame(id);
    if (other && other !== g) items.push(other);
    if (cache[id] && cache[id].locked) return true;
    for (var i=0;i<items.length;i++) {
      var x=items[i];
      if (x.result && x.result.away_score != null && x.result.home_score != null) return true;
      if (x.now && (x.now.final || x.now.state === "in" || x.now.state === "post")) return true;
      var st = x.status || x.game_status || "";
      if (x.raw_status != null && String(st).toLowerCase() === "live") st = x.raw_status;
      if (closedStatus(st) || closedStatus(x.raw_status)) return true;
    }
    try {
      var ls = typeof h.liveScores === "function" ? (h.liveScores() || {})[id] : null;
      if (ls && (ls.final || ls.state === "in" || ls.state === "post")) return true;
    } catch (e) {}
    return false;
  }
  function notifyChange() {
    if (timer || typeof setTimeout !== "function") return;
    timer = setTimeout(function () {
      timer = null;
      listeners.forEach(function (fn) { try { fn(); } catch (e) {} });
    }, 0);
  }
  function record(id, state, silent) {
    id = String(id);
    var old = cache[id], before = old && old.state;
    if (old && old.locked) state = "started";
    cache[id] = { state:state, at:Date.now(), locked:state === "started" || !!(old && old.locked) };
    if (!silent && before !== state) notifyChange();
  }
  function get(url) {
    var f = global.fetch || (typeof fetch === "function" ? fetch : null);
    if (!f) return Promise.reject(new Error("Game status unavailable"));
    return new Promise(function (resolve, reject) {
      var done = false, controller = typeof AbortController === "function" ? new AbortController() : null;
      var t = setTimeout(function () {
        if (done) return;
        done = true;
        if (controller) controller.abort();
        reject(new Error("Game status timed out"));
      }, 5000);
      Promise.resolve().then(function () {
        return f.call(global, url, { credentials:"omit", signal:controller ? controller.signal : undefined });
      }).then(function (r) {
        if (!r || !r.ok) throw new Error("Game status unavailable");
        return r.json();
      }).then(function (d) {
        if (done) return;
        done=true; clearTimeout(t); resolve(d);
      }, function (e) {
        if (done) return;
        done=true; clearTimeout(t); reject(e);
      });
    });
  }
  function competitionState(c) {
    if (!c || !c.status || !c.status.type) return "unknown";
    var t=c.status.type;
    if (t.state === "in" || t.state === "post" || t.completed === true || closedStatus(t.name)) return "started";
    if (t.state !== "pre" || ["STATUS_SCHEDULED","STATUS_DELAYED"].indexOf(t.name) < 0) return "unknown";
    if (Number(c.status.period || 0) !== 0) return "started";
    if ((c.competitors || []).some(function (x) { return x.score != null && x.score !== "" && Number(x.score) !== 0; })) return "started";
    return "pre";
  }
  function check(g, force) {
    if (!g) return Promise.resolve(false);
    var a=info(g), other=hostGame(a.id), start=startOf(g,other);
    if (closed(g)) return Promise.resolve(false);
    if (isFinite(start) && start > Date.now()) return Promise.resolve(true);
    if (!isFinite(start) || Date.now()-start >= WINDOW_MS || !PATHS[a.sport] || !/^[0-9]+$/.test(a.event)) return Promise.resolve(false);
    var c=cache[a.id];
    if (!force && c && Date.now()-c.at < CACHE_MS) return Promise.resolve(c.state === "pre" && !closed(g));
    if (pending[a.id]) return pending[a.id];
    var base="https://site.web.api.espn.com/apis/site/v2/sports/"+PATHS[a.sport];
    var promise;
    if (a.sport === "ufc") {
      var utc=new Date(start).toISOString().slice(0,10).replace(/-/g,"");
      var parts={};
      new Intl.DateTimeFormat("en-US",{timeZone:"America/New_York",year:"numeric",month:"2-digit",day:"2-digit"}).formatToParts(new Date(start)).forEach(function(p){parts[p.type]=p.value;});
      var day=parts.year+parts.month+parts.day;
      var board=function(d) {
        return get(base+"/scoreboard?dates="+d).then(function(j) {
          var found=null;
          ((j && j.events)||[]).forEach(function(e) { (e.competitions||[]).forEach(function(c) { if(String(c.id)===a.event) found=c; }); });
          return found;
        });
      };
      promise=board(day).then(function(c){ return !c && utc!==day ? board(utc) : c; }).then(competitionState);
    } else {
      promise=get(base+"/summary?event="+encodeURIComponent(a.event)).then(function(j) {
        var h=j && j.header, c=h && h.competitions && h.competitions[0];
        if (!h || String(h.id)!==a.event || !c || (c.id != null && String(c.id)!==a.event)) return "unknown";
        return competitionState(c);
      });
    }
    pending[a.id]=promise.then(function(st) {
      delete failed[a.id];
      record(a.id,st);
      return st === "pre" && !closed(g);
    },function() {
      failed[a.id]=Date.now();
      record(a.id,"unknown");
      return false;
    }).then(function(ok) {
      delete pending[a.id];
      return ok;
    });
    return pending[a.id];
  }
  function delayed(g, background) {
    if (!g || closed(g)) return false;
    var id=info(g).id, start=startOf(g,hostGame(id)), now=Date.now();
    if (!isFinite(start) || start > now || now-start >= WINDOW_MS) return false;
    var c=cache[id];
    if (background !== false && (!c || now-c.at >= CACHE_MS) && !pending[id] &&
        (!failed[id] || now-failed[id] >= 20000) &&
        typeof global.document !== "undefined" && typeof global.fetch === "function") {
      // Avoid repeating a fetch synchronously from a render listener on failure.
      failed[id]=now;
      check(g,true);
    }
    return !!c && c.state === "pre" && now-c.at < CACHE_MS;
  }
  function isOpen(g) {
    if (!g || closed(g)) return false;
    var start=startOf(g,hostGame(info(g).id));
    return isFinite(start) && (start > Date.now() || delayed(g));
  }
  global.RussdexPregame={
    closed:closed, check:check, delayed:delayed, isOpen:isOpen, record:record,
    competitionState:competitionState,
    subscribe:function(fn){listeners.push(fn);}
  };
})(typeof window !== "undefined" ? window : globalThis);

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

  function normName(s) {
    s = String(s || "").toLowerCase();
    if (s.normalize) s = s.normalize("NFD").replace(/[\u0300-\u036f]/g, "");
    return s.replace(/[’']/g, "").replace(/\s+/g, " ").trim();
  }
  // Each line: key | neutral jokes | over or winning jokes | under jokes.
  function parseNameTable(text) {
    var out = Object.create(null);
    text.trim().split("\n").forEach(function (line) {
      line = line.trim();
      if (!line || line.charAt(0) === "#") return;
      var c = line.split("|");
      while (c.length < 4) c.push("");
      var cols = c.map(function (x) {
        return x.split(";").map(function (y) { return y.trim(); }).filter(Boolean);
      });
      cols[0].forEach(function (k) { out[normName(k)] = { any:cols[1], over:cols[2], under:cols[3] }; });
    });
    return out;
  }
  function nameTable(lines) { return parseNameTable(lines.join("\n")); }

  // Player | stat (* means any stat) | overs | unders.
  var PLAYER_NAME_PUNS = Object.create(null);
  [
    "Jeremiah Fears|ast|Fear the Dimes|Don't Fear the Dimes",
    "Jeremiah Fears|reb|Fear the Boards|Nothing to Fear on Glass",
    "Jeremiah Fears|pts|Face Your Fears|No Fears at All",
    "Jeremiah Fears|fg3m|Fearsome from Deep|",
    "Jeremiah Fears|pra|Fear the Fears|No Fears Tonight",
    "OG Anunoby|reb||Anno-No-Boards",
    "OG Anunoby|*|Hello There, Anunoby|Hello There, Anunoby",
    "LeBron James|pts|Long Live King LeBron|LeBron Loses His Crown",
    "LeBron James|*|The King James Version|The King James Version",
    "Stephen Curry;Steph Curry|fg3m|Curry Season Is Open|Curry's Kitchen Is Closed",
    "Stephen Curry;Steph Curry|pts|Chef Curry's Special|Chef Curry's Day Off",
    "Stephen Curry;Steph Curry|*|Curry on My Wayward Son|Curry on My Wayward Son",
    "Giannis Antetokounmpo|*|My Big Greek Giannis|My Big Greek Giannis",
    "Luka Doncic|*|Luka, I Am Your Father|Luka, I Am Your Father",
    "Nikola Jokic|ast|The Jokic of All Trades|",
    "Nikola Jokic|*|Why So Jokic?|Why So Jokic?",
    "Jayson Tatum|pts|Tatum Totally Cooks|Side Order of Tatum",
    "Jalen Brunson|*|Son of a Brunson|Son of a Brunson",
    "Anthony Edwards|pts|Ant-Man Gets Giant|",
    "Anthony Edwards|*|Ant-Man Edwards|Ant-Man Edwards",
    "Shai Gilgeous-Alexander|pts|Shai's the Limit|Shai Gets Shy",
    "Victor Wembanyama|reb|Wemby Reaches for Boards|",
    "Victor Wembanyama|*|Wemby, Phone Home|Wemby, Phone Home",
    "Jalen Green|fg3m|Jalen Gets the Green Light|Jalen Green's Red Light",
    "Jalen Green|pts|Green Eggs and Jalen|Jalen Green's Red Light",
    "Jalen Green|*|Jalen Green Lantern|Jalen Green Lantern",
    "Devin Booker|ast|Booker Writes the Plot|Booker's Blank Pages",
    "Devin Booker|pts|Booker's Latest Bestseller|Booker's Closed Chapter",
    "Devin Booker|*|Don't Judge a Booker|Don't Judge a Booker",
    "Trae Young|*|Forever Trae Young|Forever Trae Young",
    "Trae Young|pts|Forever Trae Young|Trae Young's Early Bedtime",
    "Zion Williamson|*|Welcome to Zion|Welcome to Zion",
    "Karl-Anthony Towns|pts|Towns Goes Downtown|Ghost Towns Tonight",
    "Karl-Anthony Towns|fg3m|Downtown Towns|Ghost Towns Tonight",
    "Cooper Flagg|*|Plant the Cooper Flagg|Cooper Raises White Flagg",
    "Derik Queen|pts|Long Live Derik Queen|Queen Derik Dethroned",
    "Marcus Smart|ast||Marcus Plays Dumb",
    "Marcus Smart|*|Get Smart, Marcus|Get Smart, Marcus",
    "Josh Hart|reb|Hart of the Glass|",
    "LaMelo Ball|ast|LaMelo on the Ball|",
    "LaMelo Ball|pts|LaMelo Drama|LaMelo Drops the Ball",
    "Tyrese Maxey|*|Mad Maxey|Mad Maxey",
    "Paul George|*|Curious Paul George|Curious Paul George",
    "Amen Thompson|*|Amen to That|Amen to That",
    "De'Aaron Fox|ast|Fantastic De'Aaron Fox|",
    "Jimmy Butler|*|The Butler Did It|Butler's Night Off",
    "Immanuel Quickley|ast|Quickley Sends the Mail|Quickley Takes His Time",
    "Immanuel Quickley|pts|Quickley, Make It Snappy|Quickley Takes His Time",
    "Miles Bridges|ast||Miles Burns His Bridges",
    "Reed Sheppard|*|Reed Sheppard's Pie|Reed Sheppard's Pie",
    "Bam Adebayo|pts|Bam Goes the Dynamite|",
    "Donovan Mitchell|*|Mitchell's Spida-Sense|Mitchell's Spida-Sense",
    "Josh Giddey|ast|Giddey Up, Josh|",
    "Ryan Dunn|pts||Ryan Dunn and Done",
    "Connor McDavid|hpts|McDavid Goes Super Size|McDavid's Kitchen Closed",
    "Connor McDavid|hast|McDavid's Happy Meal|",
    "Connor McDavid|*|I'm Lovin' McDavid|I'm Lovin' McDavid",
    "Auston Matthews|sog|Auston Powers Up|Auston Powers Down",
    "Auston Matthews|*|Auston Powers Plays Hockey|Auston Powers Plays Hockey",
    "Alex Ovechkin|*|The Great Ovechkin|The Great Ovechkin",
    "Sidney Crosby|*|Crosby, Stills Scoring|",
    "David Pastrnak|hpts;sog|Extra Pasta for Pastrnak|Pastrnak Cuts Carbs",
    "David Pastrnak|*|Pasta la Vista, Pastrnak|Pasta la Vista, Pastrnak",
    "William Nylander|*|Willy Wonka Nylander|Willy Wonka Nylander",
    "Artemi Panarin|hast|Panarin Shares the Bread|Panarin Goes Gluten-Free",
    "Artemi Panarin|hpts|Panarin Makes Dough|Panarin Goes Gluten-Free",
    "Brad Marchand|*|Marchand Madness|Marchand Madness",
    "Cale Makar|*|Meet the Makar|Meet the Makar",
    "Jack Eichel|*|The Eichel Tower|The Eichel Tower",
    "Adam Fox|*|Fantastic Adam Fox|Fantastic Adam Fox",
    "Morgan Geekie|*|Geekie Gets Geeky|Geekie Gets Geeky",
    "Aleksander Barkov|sog||Barkov Loses His Bark",
    "Quinton Byfield|*|Byfield of Dreams|Byfield of Dreams",
    "Kaapo Kakko|*|Cuckoo for Kakko|Cuckoo for Kakko",
    "Matthew Tkachuk;Brady Tkachuk|*|The Tkachuk Bunch|The Tkachuk Bunch",
    "Casey Mittelstadt|*|Casey at the Bat|Casey at the Bat",
    "Patrick Mahomes|pass_yds;pass_tds|Mahomes Sweet Mahomes|",
    "Patrick Mahomes|*|Mahomes Sweet Mahomes|",
    "Joe Burrow|*|Burrow Me a Minute|Burrow Goes Underground",
    "Jalen Hurts|*|Hurts So Good|Hurts So Good",
    "Derrick Henry|rush_yds|Long Live King Henry|King Henry's Empty Table",
    "Saquon Barkley|rush_yds|Barkley Off the Leash|Barkley on a Leash",
    "Tyreek Hill|*|King of Tyreek Hill|Tyreek Goes Downhill",
    "CeeDee Lamb|rec;rec_yds||The Silence of CeeDee Lamb",
    "Brock Purdy|*|Purdy in Pink|Purdy in Pink",
    "Cooper Kupp|rec;rec_yds|Kupp Half Full|Kupp Half Empty",
    "Baker Mayfield|pass_tds|Baker's Dozen Touchdowns|",
    "Davante Adams|*|The Davante Adams Family|The Davante Adams Family",
    "Rashee Rice|rec|Rice to the Occasion|",
    "Aaron Rodgers|*|Rodgers and Hammerstein|Rodgers and Hammerstein",
    "Tom Brady|*|The Brady Bunch|The Brady Bunch",
    "Aaron Judge|*|All Rise for Judge|Judge Dismisses the Case",
    "Mookie Betts|*|You Betts, Mookie|You Betts, Mookie",
    "Mike Trout|*||Trout Out of Water",
    "Ronald Acuna;Ronald Acuna Jr.|*|Hakuna Acuña|Hakuna Acuña",
    "Shohei Ohtani|*|Two Ohtanis for One|",
    "Pete Alonso|*|Polar Pete Alonso|Polar Pete Alonso",
    "Jazz Chisholm|*|All That Jazz Chisholm|All That Jazz Chisholm",
    "Lionel Messi|*|Don't Mess with Messi|Don't Mess with Messi",
    "Harry Kane|*|Citizen Harry Kane|Citizen Harry Kane",
    "Vinicius Junior|*|Vini, Vidi, Vici|Vini, Vidi, Vici",
    "De'Aaron Fox|ast|What Does the Fox Say?|",
    "OG Anunoby|reb|Hello There, Anunoby|Anno-No-Boards",
    "Nikola Jokic|pts|Why So Jokic?|"
  ].forEach(function (line) {
    var c = line.split("|");
    function split(x) { return x ? x.split(";") : []; }
    c[0].split(";").forEach(function (name) {
      var k = normName(name);
      (PLAYER_NAME_PUNS[k] || (PLAYER_NAME_PUNS[k] = [])).push({ stat:c[1], over:split(c[2]), under:split(c[3]), any:[] });
    });
  });

  var SURNAME_NAME_PUNS = nameTable([
    "Fox|What Does the Fox Say?||",
    "King||Long Live {n}|",
    "Knight|{n} in Shining Armor||",
    "Price|The {n} Is Right||",
    "Winter|{n} Is Coming||",
    "Moore||{n} Is More|{n} or Less",
    "Holmes|Elementary, My Dear {n}||",
    "Love|All You Need Is {n}||",
    "Bird|{n} Is the Word||",
    "Dunn|||{n} and Dusted",
    "Armstrong||{n}'s Giant Leap|",
    "Black|Back in {n}||",
    "Rice||{n} to the Occasion|",
    "Fisher||{n}'s Big Catch|{n} Catches Nothing",
    "Wells|||{n} Runs Dry",
    "Reed|||{n} Between the Lines",
    "Fields|{n} of Gold||",
    "Hall|Deck the {n}||",
    "Cook||Let {n} Cook|{n} Burned Dinner",
    "Baker||{n}'s Dozen|{n} Goes Half-Baked",
    "Chase||The {n} Is On|",
    "Wolf|Who's Afraid of {n}?||",
    "Ray||{n} of Sunshine|",
    "Long|||{n} Story Short",
    "Woods|Into the {n}||",
    "Taylor|{n}-Made Tonight||",
    "Adams|The {n} Family||",
    "Bell|Saved by the {n}||",
    "Hart||{n} of Gold|",
    "Young|Forever {n}||",
    "Smart|Get {n}||",
    "Green||{n} Light, {n}|Red Light for {n}",
    "Storm|Eye of the {n}||",
    "Snow|||Let It {n}",
    "Hill||King of the {n}|",
    "Powers|||{n} Run Out",
    "Swift||{n} and Furious|",
    "Rose|{n} by Any Other Name||",
    "Murray|{n} Christmas||",
    "Lamb|||Silence of the {n}",
    "Booker|Don't Judge a {n}||",
    "Queen||Long Live {n}|{n} Dethroned",
    "Turner|{n} and Hooch||",
    "Franklin|{n} Flies a Kite||",
    "Newton|{n} and the Apple||",
    "Parks|{n} and Recreation||",
    "Bishop|{n} Takes Rook||",
    "Potter|{n}'s Magic Wand||",
    "Parker||{n} Spins a Web|",
    "Hunter||{n} on the Hunt|",
    "Bridges|||Burning {n}",
    "Rivers||{n} Run Deep|"
  ]);

  var TEAM_NAME_PUNS = nameTable([
    "soccer:Liverpool|Liverpool Calling||",
    "Hawks|The Hawks and the Doves||",
    "Celtics||Luck of the Celtics|",
    "Nets||Nothing but Nets|Holes in the Nets",
    "Hornets||Stirring Up the Hornets|Hornets Lose Their Sting",
    "Bulls|Raging Bulls;Bulls in a China Shop||Bull Market Crash",
    "Nuggets||Golden Nuggets|Cold Nuggets Tonight",
    "Pistons||Pistons at Full Throttle|Pistons Run Out of Gas",
    "Warriors|Warriors, Come Out to Play||",
    "Rockets||Rockets to the Moon|Grounded Rockets",
    "Grizzlies||Beware the Grizzlies|",
    "Heat||Feel the Heat|Take the Heat Off",
    "Wolves|Cry Wolves||",
    "Knicks|In the Knicks of Time||",
    "Thunder|Here Comes Thunder;Thunder Rolls||Thunder Takes a Nap",
    "Magic|You Believe in Magic||Magic Trick Disappears",
    "Suns||Here Come the Suns|Suns Set Early",
    "Blazers||Blazers of Glory|Blazers Burn Out",
    "Kings||Long Live the Kings|Kings Lose Their Crowns",
    "Spurs|On the Spurs of the Moment||",
    "Raptors|Jurassic Raptors||",
    "Jazz|All That Jazz||Quiet Jazz Tonight",
    "Wizards||The Wonderful Wizards|Wizards Lose Their Wands",
    "Ducks|Duck, Duck, Ducks||Ducks Out of Water",
    "Bruins||Bruins on the Prowl|",
    "Sabres||Sabres Start Rattling|",
    "Flames||Flames Get Fired Up|Flames Burn Out",
    "Avs||Avs-olutely!|",
    "Avalanche||Avalanche Incoming|",
    "Stars||Stars Are Aligned|Stars Go Dim",
    "Wings||Wings Take Flight|Wings Get Clipped",
    "Oilers||Oilers Strike Oil|Oilers Run Dry",
    "Wild||Born Wild|Wild Gets Tamed",
    "Devils|Devils in Disguise||",
    "Isles|Treasure Isles||",
    "Flyers||Flyers Take Off|Flyers Get Grounded",
    "Sharks||Sharks in the Water|",
    "Kraken||Release the Kraken|Kraken Stays Underwater",
    "Bolts||Bolts from the Blue|",
    "Leafs||Leafs Turn a New Leaf|Falling Leafs",
    "Knights||Knights in Shining Armor|",
    "Caps|Hats Off to the Caps||",
    "Jets||Jets Take Flight|Jets Get Grounded",
    "Ravens|Quoth the Ravens||",
    "Bills|Bills Come Due||",
    "Bears||Bears Are Hungry|Bears Hibernate",
    "Cowboys|Cowboys Ride Again||",
    "Lions||The Lion's Share;The Lion's Share|",
    "Packers||Packers Pack a Punch|Packers Leave It Unpacked",
    "Chargers||Chargers Fully Charged|Chargers on Low Battery",
    "Vikings|Vikings Raid Again||",
    "Saints||When the Saints March In|",
    "Giants||Giants Take Giant Steps|Giants Shrink Tonight",
    "Eagles||Eagles Spread Their Wings|Eagles Get Grounded",
    "Red Sox||Put on the Red Sox|",
    "Cubs|||Cubs Go Into Hibernation",
    "Tigers||Eye of the Tigers|",
    "Royals||Long Live the Royals|",
    "Angels|Angels in the Outfield||",
    "Twins|Double Trouble Twins||",
    "Yankees|Yankees Doodle Dandy||",
    "Pirates|Pirates Hunt for Treasure||",
    "Rays|Rays of Sunshine||",
    "Astros||Astros Blast Off|",
    "soccer:Madrid|The Royal Madrid Court||",
    "soccer:Roma|All Roads Lead to Roma||",
    "soccer:Palace||Palace Invites Royalty|",
    "soccer:Forest|Into the Forest||Lost in the Forest",
    "soccer:Newcastle|Carrying Coals to Newcastle||",
    "soccer:Lyon|The Lyon King||",
    "soccer:Nice||Nice to See Nice|",
    "soccer:Monaco|Monaco Hits the Jackpot||",
    "soccer:Spurs|On the Spurs of the Moment||",
    "soccer:Venezia|Venezia Takes the Gondola||",
    "ncaab:Rice||Rice to the Occasion|",
    "soccer:Arsenal||Arsenal Brings the Cannon|",
    "Pacers||Pacers Set the Pace|",
    "Bucks||Bang for Your Bucks|",
    "Canes|Canes Blow Through Town||",
    "ncaab:Duke|Duke It Out||",
    "ncaaf:Duke|Duke It Out||",
    "ncaab:Oregon|Oregon Trail Returns||",
    "ncaaf:Oregon|Oregon Trail Returns||",
  ]);

  var NAME_BANNED = new RegExp("(^|[^a-z])(" + [
    "pa" + "per", "bank" + "roll", "bank" + "rolls", "sta" + "ke", "sta" + "kes",
    "shit", "fuck", "damn", "kill", "killer", "murder", "blood", "drunk",
    "asshole", "bastard", "bitch", "chink", "cock", "cunt", "dick", "fag", "faggot",
    "fucker", "fucking", "hitler", "kike", "motherfucker", "nazi", "nigga", "nigger",
    "pedo", "pedophile", "pussy", "rape", "rapist", "retard", "slut", "spic", "tranny",
    "wetback", "whore"
  ].join("|") + ")s?([^a-z]|$)", "i");

  function validParlayName(n) {
    return !!n && n.length <= 48 && !NAME_BANNED.test(n) && !/[+&]|https?:|www\./i.test(n) && n.trim().split(/\s+/).length <= 5;
  }

  function simpleParlayName(list) {
    var count = list.length;
    var nouns = { 1:"Single", 2:"Double", 3:"Triple", 4:"Four-Leg Mix", 5:"Five-Leg Mix", 6:"Six-Leg Mix", 7:"Seven-Leg Mix", 8:"Eight-Leg Mix" };
    var numbers = { 1:"One", 2:"Two", 3:"Three", 4:"Four", 5:"Five", 6:"Six", 7:"Seven", 8:"Eight" };
    var sports = list.map(function (l) { return String(l.sport || "").toLowerCase(); });
    var sameSport = sports.every(function (s) { return s === sports[0]; });
    var sportLabels = { nba:"NBA", nhl:"NHL", nfl:"NFL", mlb:"MLB", ncaaf:"College Football", ncaab:"College Basketball", soccer:"Soccer", ufc:"UFC" };
    var sport = sameSport ? (sportLabels[sports[0]] || "") : "";
    var allProps = list.every(function (l) { return l.market === "prop"; });
    var allTotals = list.every(function (l) { return l.market === "total"; });
    var allSpreads = list.every(function (l) { return l.market === "spread"; });
    var allWins = list.every(function (l) { return l.market === "moneyline" && l.side !== "DRAW"; });
    var group = count === 2 ? "Duo" : count === 3 ? "Trio" : "";
    var numbered = (numbers[count] || count) + "-Leg";
    if (sport && sport.length <= 6 && group) {
      if (allTotals) return sport + " Totals " + group;
      if (allSpreads) return sport + " Spreads " + group;
      if (allWins) return sport + " Winners " + group;
      if (allProps) return sport + " Props " + group;
    }
    if (allProps) return numbered + " Prop Mix";
    if (allTotals) return numbered + " Totals Mix";
    if (sport && group) return sport + " " + (count === 2 ? "Double" : "Triple");

    var start = list.map(function (l) { return Date.parse(l.start_utc || ""); }).filter(function (t) { return isFinite(t); }).sort(function (a, b) { return a - b; })[0];
    if (start !== undefined) {
      try {
        var parts = new Intl.DateTimeFormat("en-US", { timeZone:"America/New_York", weekday:"long", hour:"numeric", hourCycle:"h23" }).formatToParts(new Date(start));
        var day = "", hour = 19;
        parts.forEach(function (p) { if (p.type === "weekday") day = p.value; if (p.type === "hour") hour = Number(p.value); });
        var when = hour < 17 ? "Matinee" : "Night";
        if (day && count <= 3) return day + " " + when + " " + nouns[count];
        if (day) return day + " " + numbered + " Mix";
      } catch (e) {}
    }
    return count <= 3 ? "Game Night " + (nouns[count] || "Parlay") : numbered + " Parlay Mix";
  }

  var SGP_NAME_TEAMS = {
    "nba:ATL":["Atlanta", "Hawks", "Clipping the Hawks"], "nba:BOS":["Boston", "Celtics", "Unlucky Celtics"], "nba:BKN":["Brooklyn", "Nets", "Cutting Down the Nets"], "nba:CHA":["Charlotte", "Hornets", "Swatting the Hornets"],
    "nba:CHI":["Chicago", "Bulls", "Taming the Bulls"], "nba:CLE":["Cleveland", "Cavs", ""], "nba:DAL":["Dallas", "Mavs", ""], "nba:DEN":["Denver", "Nuggets", ""],
    "nba:DET":["Detroit", "Pistons", "Stalling the Pistons"], "nba:GS":["Golden State", "Warriors", ""], "nba:GSW":["Golden State", "Warriors", ""], "nba:HOU":["Houston", "Rockets", "Grounding the Rockets"],
    "nba:IND":["Indiana", "Pacers", ""], "nba:LAC":["Los Angeles", "Clippers", ""], "nba:LAL":["Los Angeles", "Lakers", ""], "nba:MEM":["Memphis", "Grizzlies", ""],
    "nba:MIA":["Miami", "Heat", "Putting Out the Heat"], "nba:MIL":["Milwaukee", "Bucks", ""], "nba:MIN":["Minnesota", "Wolves", ""], "nba:NO":["New Orleans", "Pels", ""],
    "nba:NOP":["New Orleans", "Pels", ""], "nba:NY":["New York", "Knicks", ""], "nba:NYK":["New York", "Knicks", ""], "nba:OKC":["Oklahoma City", "Thunder", "Silencing the Thunder"],
    "nba:ORL":["Orlando", "Magic", "Spoiling the Magic"], "nba:PHI":["Philly", "Sixers", ""], "nba:PHX":["Phoenix", "Suns", "Sunset for the Suns"], "nba:POR":["Portland", "Blazers", ""],
    "nba:SAC":["Sacramento", "Kings", "Dethrone the Kings"], "nba:SA":["San Antonio", "Spurs", ""], "nba:SAS":["San Antonio", "Spurs", ""], "nba:TOR":["Toronto", "Raptors", ""],
    "nba:UTA":["Utah", "Jazz", "Jazz on Mute"], "nba:UTAH":["Utah", "Jazz", "Jazz on Mute"], "nba:WSH":["Washington", "Wizards", "Breaking the Wizards' Spell"], "nba:WAS":["Washington", "Wizards", "Breaking the Wizards' Spell"],
    "nfl:ARI":["Arizona", "Cardinals", ""], "nfl:ATL":["Atlanta", "Falcons", ""], "nfl:BAL":["Baltimore", "Ravens", ""], "nfl:BUF":["Buffalo", "Bills", "Canceling the Bills"],
    "nfl:CAR":["Carolina", "Panthers", ""], "nfl:CHI":["Chicago", "Bears", ""], "nfl:CIN":["Cincinnati", "Bengals", ""], "nfl:CLE":["Cleveland", "Browns", ""],
    "nfl:DAL":["Dallas", "Cowboys", "Tipping the Cowboys"], "nfl:DEN":["Denver", "Broncos", ""], "nfl:DET":["Detroit", "Lions", "Taming the Lions"], "nfl:GB":["Green Bay", "Packers", "Unpacking the Packers"],
    "nfl:HOU":["Houston", "Texans", ""], "nfl:IND":["Indianapolis", "Colts", ""], "nfl:JAX":["Jacksonville", "Jags", ""], "nfl:JAC":["Jacksonville", "Jags", ""],
    "nfl:KC":["Kansas City", "Chiefs", ""], "nfl:LV":["Las Vegas", "Raiders", ""], "nfl:LAC":["Los Angeles", "Chargers", "Unplugging the Chargers"], "nfl:LAR":["Los Angeles", "Rams", ""],
    "nfl:LA":["Los Angeles", "Rams", ""], "nfl:MIA":["Miami", "Dolphins", ""], "nfl:MIN":["Minnesota", "Vikings", ""], "nfl:NE":["New England", "Pats", ""],
    "nfl:NO":["New Orleans", "Saints", ""], "nfl:NYG":["New York", "Giants", ""], "nfl:NYJ":["New York", "Jets", "Grounding the Jets"], "nfl:PHI":["Philly", "Eagles", "Clipping the Eagles"],
    "nfl:PIT":["Pittsburgh", "Steelers", ""], "nfl:SF":["San Francisco", "Niners", "Sam Francisco Beatdown"], "nfl:SEA":["Seattle", "Seahawks", ""], "nfl:TB":["Tampa Bay", "Buccaneers", ""],
    "nfl:TEN":["Tennessee", "Titans", ""], "nfl:WSH":["Washington", "Commanders", ""], "nfl:WAS":["Washington", "Commanders", ""], "nhl:ANA":["Anaheim", "Ducks", "Ducks Out of Water"],
    "nhl:BOS":["Boston", "Bruins", ""], "nhl:BUF":["Buffalo", "Sabres", ""], "nhl:CGY":["Calgary", "Flames", "Putting Out the Flames"], "nhl:CAR":["Carolina", "Canes", ""],
    "nhl:CHI":["Chicago", "Blackhawks", ""], "nhl:COL":["Colorado", "Avs", ""], "nhl:CBJ":["Columbus", "Jackets", ""], "nhl:DAL":["Dallas", "Stars", "Dimming the Stars"],
    "nhl:DET":["Detroit", "Red Wings", "Clipping the Wings"], "nhl:EDM":["Edmonton", "Oilers", ""], "nhl:FLA":["Florida", "Panthers", ""], "nhl:LA":["Los Angeles", "Kings", "Dethrone the Kings"],
    "nhl:LAK":["Los Angeles", "Kings", "Dethrone the Kings"], "nhl:MIN":["Minnesota", "Wild", "Taming the Wild"], "nhl:MTL":["Montreal", "Habs", ""], "nhl:NSH":["Nashville", "Preds", ""],
    "nhl:NJ":["New Jersey", "Devils", ""], "nhl:NJD":["New Jersey", "Devils", ""], "nhl:NYI":["Long Island", "Isles", ""], "nhl:NYR":["New York", "Rangers", ""],
    "nhl:OTT":["Ottawa", "Sens", ""], "nhl:PHI":["Philly", "Flyers", ""], "nhl:PIT":["Pittsburgh", "Pens", ""], "nhl:SJ":["San Jose", "Sharks", ""],
    "nhl:SJS":["San Jose", "Sharks", ""], "nhl:SEA":["Seattle", "Kraken", ""], "nhl:STL":["St. Louis", "Blues", ""], "nhl:TB":["Tampa Bay", "Bolts", ""],
    "nhl:TBL":["Tampa Bay", "Bolts", ""], "nhl:TOR":["Toronto", "Leafs", "Raking the Leafs"], "nhl:UTA":["Utah", "Mammoth", ""], "nhl:UTAH":["Utah", "Mammoth", ""],
    "nhl:VAN":["Vancouver", "Canucks", ""], "nhl:VGK":["Vegas", "Knights", ""], "nhl:WPG":["Winnipeg", "Jets", "Grounding the Jets"], "nhl:WSH":["Washington", "Caps", ""],
    "nhl:WAS":["Washington", "Caps", ""], "mlb:ARI":["Arizona", "Diamondbacks", ""], "mlb:ATL":["Atlanta", "Braves", ""], "mlb:BAL":["Baltimore", "Orioles", ""],
    "mlb:BOS":["Boston", "Red Sox", ""], "mlb:CHC":["Chicago", "Cubs", ""], "mlb:CHW":["Chicago", "White Sox", ""], "mlb:CWS":["Chicago", "White Sox", ""],
    "mlb:CIN":["Cincinnati", "Reds", ""], "mlb:CLE":["Cleveland", "Guardians", ""], "mlb:COL":["Colorado", "Rockies", ""], "mlb:DET":["Detroit", "Tigers", ""],
    "mlb:HOU":["Houston", "Astros", ""], "mlb:KC":["Kansas City", "Royals", ""], "mlb:LAA":["Anaheim", "Angels", ""], "mlb:LAD":["Los Angeles", "Dodgers", ""],
    "mlb:MIA":["Miami", "Marlins", ""], "mlb:MIL":["Milwaukee", "Brewers", ""], "mlb:MIN":["Minnesota", "Twins", ""], "mlb:NYM":["New York", "Mets", ""],
    "mlb:NYY":["New York", "Yankees", ""], "mlb:ATH":["Oakland", "Athletics", ""], "mlb:OAK":["Oakland", "Athletics", ""], "mlb:PHI":["Philly", "Phillies", ""],
    "mlb:PIT":["Pittsburgh", "Pirates", ""], "mlb:SD":["San Diego", "Padres", ""], "mlb:SF":["San Francisco", "Giants", ""], "mlb:SEA":["Seattle", "Mariners", ""],
    "mlb:STL":["St. Louis", "Cardinals", ""], "mlb:TB":["Tampa Bay", "Rays", ""], "mlb:TEX":["Texas", "Rangers", ""], "mlb:TOR":["Toronto", "Jays", ""],
    "mlb:WSH":["Washington", "Nationals", ""], "mlb:WAS":["Washington", "Nationals", ""]
  };
  function sgpThemedName(list) {
    var games = Object.create(null);
    list.forEach(function (l) {
      var k = String(l.game_id);
      (games[k] || (games[k] = [])).push(l);
    });
    var options = [];
    var statPhrases = {
      pts:["{c} Bucket Brigade","{c} Scoring Strike"],
      reb:["{c} Board Games",""],
      ast:["{c} Dime Store","{c} Short on Dimes"],
      fg3m:["{c} Three-Ring Circus",""],
      pra:["{c} Stat Party"],
      blk:["{c} Block Party",""],
      blocks:["{c} Block Party",""],
      stl:["{c} Steal City"],
      sog:["{c} Shot Factory","{c} Shots on Mute"],
      hpts:["{c} Hat Trick Factory"],
      hast:["{c} Dime Store","{c} Short on Dimes"],
      pass_yds:["{c} Air Show",""],
      pass_tds:["{c} Touchdown Dispatch"],
      rush_yds:["{c} Rush Hour","{c} Traffic Jam"],
      rec:["{c} Catch of the Day"],
      rec_yds:["{c} Yard Sale",""],
      hr:["{c} Home Run Derby"],
      hits:["{c} Hit Parade"]
    };
    function teamInfo(l, abbr) {
      var sp = String(l.sport || "").toLowerCase();
      var full = sgpTeamKey(abbr) === sgpTeamKey(l.home_abbr) ? (abbr && l.home_abbr ? l.home_name : "") : sgpTeamKey(abbr) === sgpTeamKey(l.away_abbr) ? (abbr && l.away_abbr ? l.away_name : "") : "";
      var entry = SGP_NAME_TEAMS[sp + ":" + String(abbr || "").toUpperCase()];
      var nick = entry ? entry[1] : teamNick(sp, abbr, full);
      return { city:entry ? entry[0] : nick, nick:nick, opponent:entry ? entry[2] : "" };
    }
    function distinct(arr) {
      var seen = Object.create(null);
      arr.forEach(function (l) { seen[normName(l.player_name || l.player)] = true; });
      return Object.keys(seen).length;
    }
    function offer(name, score) {
      if (validParlayName(name)) options.push({ name:name, score:score });
    }

    Object.keys(games).sort().forEach(function (gid) {
      var group = games[gid];
      if (group.length < 2) return;
      var props = group.filter(function (l) { return l.market === "prop" && (l.player_team || l.team) && (l.player_name || l.player); });
      var teams = Object.create(null), stats = Object.create(null);
      props.forEach(function (l) {
        var team = sgpTeamKey(l.player_team || l.team);
        (teams[team] || (teams[team] = [])).push(l);
        var k = [team, String(l.stat_key || l.stat || "").toLowerCase(), l.side].join("|");
        (stats[k] || (stats[k] = [])).push(l);
      });
      Object.keys(stats).sort().forEach(function (k) {
        var arr = stats[k], count = distinct(arr);
        if (count < 2) return;
        var parts = k.split("|"), info = teamInfo(arr[0], parts[0]);
        var phrases = Object.prototype.hasOwnProperty.call(statPhrases, parts[1]) ? statPhrases[parts[1]] : null;
        var phrase = phrases ? phrases[parts[2] === "under" ? 1 : 0] : "";
        if (parts[2] === "under") {
          if (validParlayName(phrase ? phrase.split("{c}").join(info.city) : "")) offer(phrase.split("{c}").join(info.city), 210 + count);
          else offer(info.nick + " Unders Stack", 170 + count);
        } else if (phrase) {
          var name = phrase.split("{c}").join(info.city);
          if (!validParlayName(name)) name = phrase.split("{c}").join(info.nick);
          offer(name, 210 + count);
        } else offer(info.nick + " Stack", 175 + count);
      });

      Object.keys(teams).sort().forEach(function (team) {
        var arr = teams[team];
        var overs = arr.filter(function (l) { return l.side === "over"; });
        var count = distinct(overs);
        var first = arr[0];
        var opponent = team === sgpTeamKey(first.home_abbr) ? first.away_abbr : team === sgpTeamKey(first.away_abbr) ? first.home_abbr : "";
        if (count >= 2 && opponent) {
          var opposingOvers = props.some(function (l) { return sgpTeamKey(l.player_team || l.team) !== team && l.side === "over"; });
          if (!opposingOvers) {
            var opp = teamInfo(first, opponent);
            var own = teamInfo(first, team);
            var hasAll = overs.length === arr.length;
            if (hasAll && opp.opponent) offer(opp.opponent, 200 + count);
            else if (hasAll) offer(own.nick + " Stack", 165 + count);
          }
        } else if (distinct(arr) >= 2) {
          offer(teamInfo(first, team).nick + " Stack", 150 + distinct(arr));
        }
      });
    });
    options.sort(function (a, b) { return b.score - a.score || (a.name < b.name ? -1 : a.name > b.name ? 1 : 0); });
    return options.map(function (o) { return o.name; });
  }


  // Build the name around the best single joke; use a plain name when none fits.
  function generateParlayName(legs, alternatives) {
    var raw = Array.isArray(legs) ? legs.filter(Boolean) : [];
    if (!raw.length) return "";
    function legKey(l) {
      return [l.game_id, l.market, l.side, l.stat_key || l.stat || "", l.player_name || l.player || ""].join("|");
    }
    var list = raw.slice().sort(function (a, b) {
      var ka = legKey(a), kb = legKey(b);
      return ka < kb ? -1 : ka > kb ? 1 : 0;
    });
    var h = hashStr(list.map(legKey).join(";"));
    var candidates = [], seen = Object.create(null);
    function add(name, score) {
      if (!validParlayName(name)) return;
      var penalty = name.length > 32 ? 4 : 0;
      var jitter = hashStr(h + ":" + name) % 5;
      var finalScore = score - penalty + jitter;
      if (!seen[name] || seen[name].score < finalScore) {
        var c = { name:name, score:finalScore };
        if (seen[name]) candidates[candidates.indexOf(seen[name])] = c;
        else candidates.push(c);
        seen[name] = c;
      }
    }
    function addTable(entry, direction, score, replace) {
      if (!entry) return;
      var specific = direction === "under" ? entry.under : direction === "draw" ? [] : entry.over;
      function addOne(name, s) {
        add(replace ? name.split("{n}").join(replace) : name, s);
      }
      (specific || []).forEach(function (n) { addOne(n, score + 4); });
      (entry.any || []).forEach(function (n) { addOne(n, score); });
    }
    function addTeam(sport, abbr, full, direction) {
      var sp = String(sport || "").toLowerCase();
      if (!abbr && !full) return;
      var nick = teamNick(sp, abbr, full);
      if (sp === "ufc") {
        addPlayer(full, "", direction);
        return;
      }
      var scoped = TEAM_NAME_PUNS[normName(sp + ":" + nick)];
      if (scoped) { addTable(scoped, direction, 90); return; }
      if (sp !== "soccer" && sp !== "ncaab" && sp !== "ncaaf") addTable(TEAM_NAME_PUNS[normName(nick)], direction, 90);
    }
    function addPlayer(full, stat, direction) {
      var key = normName(full);
      var stripped = key.replace(/\s+(jr\.?|sr\.?|ii|iii|iv)$/, "");
      var entries = PLAYER_NAME_PUNS[key] || PLAYER_NAME_PUNS[stripped] || [];
      entries.forEach(function (e) {
        if (e.stat !== "*" && e.stat.split(";").indexOf(stat) < 0) return;
        var arr = direction === "under" ? e.under : direction === "draw" ? e.over.filter(function (n) { return e.under.indexOf(n) >= 0; }) : e.over;
        arr.forEach(function (n) {
          var exact = e.stat !== "*" && !(e.over.indexOf(n) >= 0 && e.under.indexOf(n) >= 0);
          var featured = (n === "Don't Fear the Dimes" || n === "Anno-No-Boards");
          add(n, featured ? 140 : exact ? 115 : 96);
        });
      });
      if (!entries.length) {
        var last = playerLastName(full);
        addTable(SURNAME_NAME_PUNS[normName(last)], direction, 76, last);
      }
    }

    list.forEach(function (l) {
      var direction = l.side === "under" ? "under" : l.side === "DRAW" ? "draw" : "over";
      if (l.market === "prop" && (l.player_name || l.player)) {
        addPlayer(String(l.player_name || l.player), String(l.stat_key || l.stat || "").toLowerCase(), direction, l);
      } else if (l.market === "total" || l.side === "DRAW") {
        addTeam(l.sport, l.away_abbr, l.away_name, direction);
        addTeam(l.sport, l.home_abbr, l.home_name, direction);
        if (!l.away_abbr && !l.away_name && !l.home_abbr && !l.home_name) {
          var t = pickedTeamForLeg(l);
          addTeam(t.sport, t.abbr, t.full, direction);
        }
      } else {
        var picked = pickedTeamForLeg(l);
        addTeam(picked.sport, picked.abbr, picked.full, direction);
      }
    });

    var themed = sgpThemedName(list);
    themed.forEach(function (name, index) {
      var score = 200 - index;
      if (seen[name]) {
        seen[name].score = score;
      } else {
        var c = { name:name, score:score };
        seen[name] = c;
        candidates.push(c);
      }
    });
    candidates.sort(function (a, b) {
      return b.score - a.score || (a.name < b.name ? -1 : a.name > b.name ? 1 : 0);
    });
    var fallback = simpleParlayName(list);
    if (alternatives) return { candidates:candidates.map(function (c) { return c.name; }), fallback:fallback };
    return candidates.length ? candidates[0].name : fallback;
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

  // Free SGP estimate. Coefficients come from published historical data,
  // shrunk toward priors. See docs/sgp-correlation.md.
  var SGP_TEAM_ALIASES = {"GSW": "GS", "NOP": "NO", "NYK": "NY", "SAS": "SA", "UTA": "UTAH", "WAS": "WSH", "PHO": "PHX", "BRK": "BKN", "LAR": "LA", "LAK": "LA", "NJD": "NJ", "SJS": "SJ", "TBL": "TB", "MON": "MTL", "VEG": "VGK", "CLB": "CBJ", "JAC": "JAX", "CWS": "CHW", "OAK": "ATH", "AZ": "ARI", "KCR": "KC", "SDP": "SD", "SFG": "SF", "TBR": "TB"};
  function sgpTeamKey(v) {
    var t = String(v || "").trim().toUpperCase();
    return Object.prototype.hasOwnProperty.call(SGP_TEAM_ALIASES, t) ? SGP_TEAM_ALIASES[t] : t;
  }

  var SGP_CORRELATIONS = {
    "nba_same_pts_reb": 0.186,
    "nba_same_pts_ast": 0.111,
    "nba_same_pts_fg3m": 0.62,
    "nba_same_reb_ast": 0.141,
    "nba_same_reb_fg3m": 0.067,
    "nba_same_ast_fg3m": 0.061,
    "same_other": 0.299,
    "nba_teammates": 0.007,
    "nba_assist_score": 0.066,
    "nba_opponents": 0.008,
    "nfl_qb_receiver": 0.215,
    "nfl_teammates": 0.009,
    "nfl_opponents": 0.023,
    "nhl_same_player": 0.239,
    "nhl_teammates": 0.035,
    "nhl_opponents": 0.0,
    "other_teammates": 0.05,
    "other_opponents": 0.03,
    "prop_total": 0.152,
    "prop_total_secondary": 0.09,
    "prop_team": 0.172,
    "prop_opponent_team": -0.139,
    "result_total": 0.03
  };

  function sgpInverseNormal(p) {
    p = Math.max(0.000000001, Math.min(0.999999999, p));
    if (p < 0.02425 || p > 1 - 0.02425) {
      var q = Math.sqrt(-2 * Math.log(p < 0.5 ? p : 1 - p));
      var z = (((((-0.007784894002430293 * q - 0.3223964580411365) * q - 2.400758277161838) * q - 2.549732539343734) * q + 4.374664141464968) * q + 2.938163982698783) /
        ((((0.007784695709041462 * q + 0.3224671290700398) * q + 2.445134137142996) * q + 3.754408661907416) * q + 1);
      return p < 0.5 ? z : -z;
    }
    var c = p - 0.5, r = c * c;
    return (((((-39.69683028665376 * r + 220.9460984245205) * r - 275.9285104469687) * r + 138.3577518672690) * r - 30.66479806614716) * r + 2.506628277459239) * c /
      (((((-54.47609879822406 * r + 161.5858368580409) * r - 155.6989798598866) * r + 66.80131188771972) * r - 13.28068155288572) * r + 1);
  }

  function sgpPairRatio(p, q, rho) {
    if (!rho) return 1;
    p = Math.max(0.000001, Math.min(0.999999, p));
    q = Math.max(0.000001, Math.min(0.999999, q));
    var x = sgpInverseNormal(p), y = sgpInverseNormal(q);
    var n = 16, step = rho / n, sum = 0;
    for (var i = 0; i <= n; i++) {
      var t = i * step;
      var density = Math.exp(-(x * x - 2 * t * x * y + y * y) / (2 * (1 - t * t))) / (2 * Math.PI * Math.sqrt(1 - t * t));
      sum += density * (i === 0 || i === n ? 1 : i % 2 ? 4 : 2);
    }
    var joint = p * q + sum * step / 3;
    joint = Math.max(Math.max(0, p + q - 1), Math.min(Math.min(p, q), joint));
    return Math.max(0.000001, joint / (p * q));
  }

  function sgpCorrelation(a, b, table) {
    table = table || SGP_CORRELATIONS;
    if (String(a.game_id) !== String(b.game_id)) return 0;
    if (a.market !== "prop" && b.market === "prop") { var tmp = a; a = b; b = tmp; }
    var sp = String(a.sport || b.sport || String(a.game_id || "").split(":")[0]).toLowerCase();
    var key = "";
    function dir(l) { return String(l.side || "").toLowerCase() === "under" && (l.market === "prop" || l.market === "total") ? -1 : 1; }
    if (a.market === "prop" && b.market === "prop") {
      var sa = String(a.stat_key || a.stat || "").toLowerCase(), sb = String(b.stat_key || b.stat || "").toLowerCase();
      var pa = String(a.player_name || a.player || "").trim().toLowerCase(), pb = String(b.player_name || b.player || "").trim().toLowerCase();
      var ta = sgpTeamKey(a.player_team || a.team), tb = sgpTeamKey(b.player_team || b.team);
      if (pa === pb) {
        if (sp === "nba" && Object.prototype.hasOwnProperty.call(table, "nba_same_" + sa + "_" + sb)) key = "nba_same_" + sa + "_" + sb;
        else if (sp === "nba" && Object.prototype.hasOwnProperty.call(table, "nba_same_" + sb + "_" + sa)) key = "nba_same_" + sb + "_" + sa;
        else key = sp === "nhl" ? "nhl_same_player" : "same_other";
      } else if (!ta || !tb) return 0;
      else {
        var same = ta === tb;
        if (sp === "nba") {
          if (same && ((sa === "ast" && ["pts", "fg3m", "pra"].indexOf(sb) >= 0) || (sb === "ast" && ["pts", "fg3m", "pra"].indexOf(sa) >= 0))) key = "nba_assist_score";
          else key = same ? "nba_teammates" : "nba_opponents";
        } else if (sp === "nfl") {
          if (same && ((sa.indexOf("pass_") === 0 && ["rec", "rec_yds"].indexOf(sb) >= 0) || (sb.indexOf("pass_") === 0 && ["rec", "rec_yds"].indexOf(sa) >= 0))) key = "nfl_qb_receiver";
          else key = same ? "nfl_teammates" : "nfl_opponents";
        } else if (sp === "nhl") key = same ? "nhl_teammates" : "nhl_opponents";
        else key = same ? "other_teammates" : "other_opponents";
      }
    } else if (a.market === "prop") {
      var st = String(a.stat_key || a.stat || "").toLowerCase();
      var team = sgpTeamKey(a.player_team || a.team);
      if (b.market === "total") key = ["reb", "ast", "hast", "blk", "blocks", "stl"].indexOf(st) >= 0 ? "prop_total_secondary" : "prop_total";
      else if (b.side === "DRAW" || !team) return 0;
      else key = team === sgpTeamKey(b.side) ? "prop_team" : "prop_opponent_team";
    } else {
      if ((a.market === "total") !== (b.market === "total")) key = "result_total";
      else return 0;
    }
    return Math.max(-0.95, Math.min(0.95, Number(table[key] || 0) * dir(a) * dir(b)));
  }

  // Pairwise Gaussian-copula adjustment. In each game, pair exponents sum to
  // n-1 in total, limiting repeated counting when there are more than two legs.
  function sgpAdjustment(legs, probabilities, pricing) {
    var groups = Object.create(null), factor = 1, shared = false;
    legs.forEach(function (l, i) {
      var k = String(l.game_id);
      (groups[k] || (groups[k] = [])).push(i);
    });
    Object.keys(groups).forEach(function (k) {
      var g = groups[k], n = g.length, logs = 0;
      if (n < 2) return;
      shared = true;
      for (var i = 0; i < n; i++) for (var j = i + 1; j < n; j++) {
        var a = g[i], b = g[j], rho = sgpCorrelation(legs[a], legs[b]);
        var ratio = sgpPairRatio(probabilities[a], probabilities[b], rho);
        if (pricing) ratio = Math.max(1, ratio);
        logs += Math.log(ratio);
      }
      factor *= Math.exp(logs * 2 / n);
    });
    return { factor:factor, shared:shared };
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
    var plainDec = dec;
    if (hasSameGameLegs(list)) {
      var implied = list.map(function (l) { return 1 / americanToDecimal(l.price); });
      var priceFactor = sgpAdjustment(list, implied, true).factor;
      dec = Math.max(1.000001, Math.min(dec, dec / priceFactor * 0.97));
      if (hasAllProbs) {
        var probs = list.map(function (l) { return l.russdex_prob; });
        prob = Math.min(prob * sgpAdjustment(list, probs, false).factor, Math.min.apply(null, probs));
      }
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
      bookLabel: books.length === 1 ? books[0] : (books.length > 1 ? "Mixed" : ""),
      estimated: hasSameGameLegs(list),
      independentDecimal: Math.round(plainDec * 1e6) / 1e6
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
    if (hasSameGameLegs(legs)) return null;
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

  function buildBaseEvParlays(games, opts) {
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

  function buildEvParlays(games, opts) {
    var o = opts || {};
    var list = buildBaseEvParlays(games, o);
    if (!o.includeUntested || !list.length) return list;
    var rules = Object.assign({}, EV_RULES, o.rules || {});
    var visible = Math.min(rules.collapsedCount, rules.maxSuggestions);
    if (visible < 1 || list.slice(0, visible).some(function (c) { return c.untested; })) return list;
    var slot = visible - 1;
    var kept = list.slice(0, slot);
    function overlaps(a, b) {
      return a.legs.some(function (l) { return b.legs.some(function (m) { return l.game_id === m.game_id; }); });
    }
    var chosen = list.find(function (c) { return c.untested && !kept.some(function (k) { return overlaps(c, k); }); });
    if (!chosen) {
      var nowMs = isFinite(o.nowMs) ? o.nowMs : Date.now();
      var untested = priceWatchLegs(games, o).filter(function (l) { return l.untested && l.decimal >= rules.minLegDecimal; });
      var windows = o.strictWindow ? [rules.maxHoursAhead] : [rules.maxHoursAhead, 7 * 24];
      for (var w = 0; w < windows.length && !chosen; w++) {
        var hours = windows[w];
        var legs = untested.filter(function (l) {
          var start = Date.parse(l.start_utc);
          return start > nowMs && start <= nowMs + hours * 3600000 &&
            !kept.some(function (k) { return k.legs.some(function (m) { return m.game_id === l.game_id; }); });
        });
        chosen = combineEvLegs(legs, Object.assign({}, rules, { maxSuggestions:1 }))[0];
      }
    }
    if (!chosen) return list;
    var result = kept.concat([chosen]);
    list.slice(slot).forEach(function (c) {
      if (c.key === chosen.key || result.length >= rules.maxSuggestions) return;
      if (overlaps(c, chosen)) return;
      result.push(c);
    });
    return result;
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
    var remaining = [], chances = [];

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
      var legChance = Math.max(0.01, Math.min(0.99, legHit.pct / 100));
      combined *= legChance;
      remaining.push(l);
      chances.push(legChance);
      knownCount++;
    }

    if (hasSameGameLegs(remaining)) {
      combined *= sgpAdjustment(remaining, chances, false).factor;
      combined = Math.min(combined, Math.min.apply(null, chances));
    }

    if (!anyActive || !knownCount) return null;
    var pct = Math.max(1, Math.min(99, Math.round(combined * 100)));
    return {
      state: anyLive ? "live" : "pregame",
      pct: pct,
      label: pct + "% to hit · " + (anyLive ? "Live" : "Russdex") + (hasSameGameLegs(parlay.legs) ? " · Estimate" : "")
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

  function hasSameGameLegs(legs) {
    var seen = Object.create(null);
    return (legs || []).some(function (l) {
      if (!l || !l.game_id) return false;
      var k = String(l.game_id);
      if (seen[k]) return true;
      seen[k] = true;
      return false;
    });
  }

  function legConflict(a, b) {
    if (String(a.game_id) !== String(b.game_id)) return "";
    var duplicate = "This pick, or another line on the same pick, is already in your slip. Remove that leg first.";
    var opposite = "This pick conflicts with a leg already in your slip. Remove that leg first.";
    var sameSide = String(a.side) === String(b.side);
    if (a.market === "prop" || b.market === "prop") {
      if (a.market !== b.market) return "";
      if (normName(String(a.player_name || a.player || "").trim()) === normName(String(b.player_name || b.player || "").trim())) {
        var sa = String(a.stat_key || a.stat || "").toLowerCase(), sb = String(b.stat_key || b.stat || "").toLowerCase();
        if (sa === sb) return sameSide ? duplicate : opposite;
        if ((sa === "pra" && ["pts", "reb", "ast"].indexOf(sb) >= 0) || (sb === "pra" && ["pts", "reb", "ast"].indexOf(sa) >= 0)) {
          return "These picks overlap too much: points, rebounds, and assists are part of PRA. Remove one of them first.";
        }
      }
      return "";
    }
    if (a.market === b.market) return sameSide ? duplicate : opposite;
    var results = ["moneyline", "spread"];
    if (results.indexOf(a.market) >= 0 && results.indexOf(b.market) >= 0) {
      return sameSide ? "Choose either the moneyline or the spread for this team. Remove the existing leg first." : opposite;
    }
    return "";
  }

  function pregameLegClosed(leg) {
    var P = global.RussdexPregame;
    if (!P || !leg) return false;
    if (P.closed(leg)) return true;
    var g = findHostGame(String(leg.game_id));
    var start = Date.parse(leg.start_utc || (g && g.start_utc) || "");
    return isFinite(start) && start <= Date.now() && !P.delayed(leg);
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
    if (pregameLegClosed(clean)) {
      var closedReason = "This game has started or its pregame status could not be verified.";
      slipState.err = closedReason;
      slipState.notice = closedReason;
      renderSlip();
      return { ok: false, reason: closedReason };
    }

    slipState.err = "";
    var desc = (clean.market === "prop" && clean.player_name ? clean.player_name + " " : "") + fmtLegPick(clean);
    for (var ci = 0; ci < slipState.legs.length; ci++) {
      var conflict = legConflict(slipState.legs[ci], clean);
      if (conflict) {
        slipState.err = conflict;
        slipState.notice = conflict;
        renderSlip();
        return { ok: false, reason: conflict };
      }
    }
    {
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

  function removeLeg(gameId, index) {
    slipState.legs = slipState.legs.filter(function (l, i) {
      if (typeof index === "number") return i !== index;
      return l.game_id !== gameId;
    });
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

    var brandVersion = "";
    try {
      var doc = global.document;
      var tag = doc && doc.querySelector && doc.querySelector('script[src*="parlays.js?v="], script[src*="app.js?v="]');
      var src = tag && tag.getAttribute("src");
      var vm = src && /\?v=([a-z0-9_-]+)/i.exec(src);
      if (vm) brandVersion = "?v=" + vm[1];
    } catch (_) {}

    var powered = '<span class="ev-parlays-powered">' +
        '<span class="ev-powered-lbl">Powered by</span>' +
        '<img class="ev-powered-mark" src="./russdex-mark.png' + esc(brandVersion) + '" alt="" width="16" height="16">' +
        '<span class="ev-powered-word">Russdex</span>' +
      '</span>';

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
        '<div class="ev-parlays-empty muted small"><div class="ev-parlays-empty-brand">' + powered + '</div>' + emptyMsg + '</div>' +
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
          '<span class="ev-parlay-title-tags">' +
            (c.untested ? '<span class="ev-untested-badge" title="Includes a sport not yet proven in testing">Untested</span>' : '') +
            powered +
          '</span>' +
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
        '<span class="parlay-bar-text">Parlay slip' + (count >= 2 && combo ? ' · <strong>' + esc(fmtAmerican(combo.price)) + '</strong>' + (hasSameGameLegs(slipState.legs) ? ' est.' : '') : ' · Add 1 more leg') +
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
    var legsHtml = count ? slipState.legs.map(function (l, legIndex) {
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
        '<button type="button" class="parlay-leg-rm" data-parlay-act="remove-leg" data-game="' + esc(l.game_id) + '" data-leg-index="' + legIndex + '" aria-label="Remove leg">✕</button>' +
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
      if (allFair && hasSameGameLegs(slipState.legs)) {
        var fairProbs = slipState.legs.map(function (l) { return l.play_prob; });
        fair = Math.min(fair * sgpAdjustment(slipState.legs, fairProbs, false).factor, Math.min.apply(null, fairProbs));
      }
      var chanceLabel = '', chanceVal = null;
      if (allFair) { chanceLabel = 'Fair chance (other books)'; chanceVal = fair; }
      else if (combo.russdexProb != null) { chanceLabel = 'Russdex chance'; chanceVal = combo.russdexProb; }
      summaryHtml = '<div class="parlay-slip-summary">' +
        '<div class="parlay-slip-row"><span>' + (hasSameGameLegs(slipState.legs) ? 'Estimated SGP odds' : 'Combined odds') + '</span><strong>' + esc(fmtAmerican(combo.price)) + (hasSameGameLegs(slipState.legs) ? ' est.' : '') + '</strong></div>' +
        '<div class="parlay-slip-row"><span>' + (hasSameGameLegs(slipState.legs) ? 'Estimated payout (' : 'Payout (') + esc(combo.units) + 'u)</span><strong>+' + combo.profitUnits.toFixed(2) + 'u <span class="muted small">(' + combo.payoutUnits.toFixed(2) + 'u total)</span></strong></div>' +
        (chanceVal != null ? '<div class="parlay-slip-row"><span>' + chanceLabel + (hasSameGameLegs(slipState.legs) ? ' (estimate)' : '') + '</span><strong>' + Math.round(chanceVal * 100) + '%</strong></div>' : '') +
        (combo.impliedProb != null ? '<div class="parlay-slip-row"><span>' + (hasSameGameLegs(slipState.legs) ? 'Implied by the odds (estimate)' : 'Implied by the odds') + '</span><strong>' + Math.round(combo.impliedProb * 100) + '%</strong></div>' : '') +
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
      '<p class="muted small parlay-slip-rule">' + (hasSameGameLegs(slipState.legs) ? 'Estimated SGP odds adjusted for correlation. Books may price this differently.' : '2–8 legs · Same-game parlays allowed. Duplicate or opposing picks are blocked.') + '</p>' +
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
    if (slipState.busy) return;
    if (slipState.legs.some(pregameLegClosed)) {
      slipState.err = "A game in this parlay has started or its pregame status could not be verified. Remove that leg or retry.";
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
            if (parts.length > 5 && parts[5] !== '') {
              if (i !== Number(parts[5]) - 1) continue;
            } else if (hasSameGameLegs(slipState.legs)) continue;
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
      else if (act === "remove-leg") removeLeg(btn.getAttribute("data-game"), btn.hasAttribute("data-leg-index") ? Number(btn.getAttribute("data-leg-index")) : undefined);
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
    hasSameGameLegs: hasSameGameLegs,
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
