// Parlay builder, persistent slip, combined hit-chance, and +EV parlay suggestions.
// Pure presentation helper over published dashboard data and Supabase RPCs (never modifies model/).
(function (global) {
  "use strict";

  var STORAGE_KEY = "dsc_parlay_slip_v1";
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
    maxSuggestions: 6,
    collapsedCount: 2
  };
  var PW_SPORTS = { nfl: 1, nba: 1, nhl: 1, mlb: 1 };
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
    if (leg.market === "total") {
      var side = String(leg.side || "").toLowerCase() === "under" ? "Under" : "Over";
      return side + (leg.line != null && leg.line !== "" ? " " + leg.line : "");
    }
    if (leg.market === "spread") {
      var ln = fmtLine("spread", leg.line);
      return (leg.side || "") + (ln ? " " + ln : "");
    }
    if (leg.side === "DRAW") return "Draw";
    return (leg.side || "") + " ML";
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

  function isGameCleanForEv(g, nowMs) {
    if (!g || !g.sport || !g.event_id) return false;
    if (!PW_SPORTS[g.sport]) return false;           // price watch covers NFL, NBA, NHL, MLB only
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

  // Every better-price play, kept per sportsbook (a parlay must be placeable at one book).
  function priceWatchLegs(games, opts) {
    var o = opts || {};
    var nowMs = isFinite(o.nowMs) ? o.nowMs : Date.now();
    var rules = Object.assign({}, EV_RULES, o.rules || {});
    var paused = o.pausedKinds || {};
    var snapAge = num(o.snapshotAgeMin) ? o.snapshotAgeMin : null;
    var out = [];
    if (snapAge == null || snapAge > rules.maxPriceAge) return out;   // never suggest on old prices
    (Array.isArray(games) ? games : []).forEach(function (g) {
      if (!isGameCleanForEv(g, nowMs)) return;
      if (paused["price:" + g.sport]) return;
      var gameAge = g.pricedAt ? (nowMs - g.pricedAt) / 6e4 : snapAge;
      if (gameAge > rules.maxPriceAge) return;
      var gameId = g.sport + ":" + g.event_id;
      (Array.isArray(g.markets) ? g.markets : []).forEach(function (m) {
        if (!m || m.three_way || ["moneyline", "spread", "total"].indexOf(m.market) < 0) return;
        var L = m.side_labels || {};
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
              else if (m.market === "spread" || m.market === "total") {
                var sp = pwShiftProb(g.sport, m.market, x.line, x.p, r.line);
                if (sp != null) { peers.push({ p: sp, w: x.w * rules.interpWeight }); interp++; }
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
            // If this book is listed in m.best[] for this side, its line must be the priced line.
            var bestEntry = (m.best || []).filter(function (bst) { return bst && bst.side === L[k] && bookDisplay(bst.book_display || bst.book) === bookDisplay(r.q.book); })[0];
            if (bestEntry) {
              if (bestEntry.stale) return;
              if (m.market !== "moneyline" && num(bestEntry.line) && Math.abs(bestEntry.line - line) > 1e-9) return;
            }
            var ev = p * d - 1;
            var minEv = exact > 0 ? rules.minLegEv : rules.minLegEvInterp;
            if (ev < minEv || ev > rules.maxLegEv || p < rules.minLegProb) return;
            out.push({
              game_id: gameId, sport: g.sport,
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

  function scoreCombo(legs, rules) {
    var dec = 1, prob = 1;
    for (var i = 0; i < legs.length; i++) { dec *= legs[i].decimal; prob *= legs[i].play_prob; }
    var ev = prob * dec - 1;
    if (ev < rules.minParlayEv || ev > rules.maxParlayEv) return null;
    return {
      legs: legs.slice(), leg_count: legs.length, same_book: true, book: legs[0].book,
      combined_decimal: Math.round(dec * 1e6) / 1e6,
      combined_price: decimalToAmerican(dec),
      play_prob: prob, russdex_prob: prob,
      implied_prob: 1 / dec, ev: ev,
      key: legs.map(function (l) { return l.game_id + ":" + l.market + ":" + l.side; }).sort().join("|")
    };
  }

  function buildEvParlays(games, opts) {
    var o = opts || {};
    var rules = Object.assign({}, EV_RULES, o.rules || {});
    var legs = priceWatchLegs(games, o);
    var byBook = Object.create(null);
    legs.forEach(function (l) {
      var bk = byBook[l.book_key] || (byBook[l.book_key] = Object.create(null));
      // one leg per game per book: keep the one closest to a typical play (lowest leg EV that still qualifies)
      if (!bk[l.game_id] || l.leg_ev < bk[l.game_id].leg_ev) bk[l.game_id] = l;
    });
    var combos = [];
    Object.keys(byBook).forEach(function (key) {
      // Order games by start time, not by edge size, so suggestions are not "the biggest disagreements".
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
    // Prefer higher combined play chance (more realistic parlays), then earlier games.
    combos.sort(function (a, b) {
      return b.play_prob - a.play_prob || Date.parse(a.legs[0].start_utc) - Date.parse(b.legs[0].start_utc) || (a.key < b.key ? -1 : 1);
    });
    var picked = [], used = Object.create(null), books = Object.create(null);
    function overlap(c) { return c.legs.some(function (l) { return used[l.game_id]; }); }
    function take(c) { c.legs.forEach(function (l) { used[l.game_id] = true; }); books[c.book] = true; picked.push(c); }
    // Pass 1: disjoint games, and spread across books when possible.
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
      side: String(leg.market).toLowerCase() === "total" ? String(leg.side).toLowerCase() : String(leg.side),
      line: String(leg.market).toLowerCase() === "moneyline" ? null : (leg.line != null && leg.line !== "" ? Number(leg.line) : null),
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
    if (existingIdx >= 0) {
      slipState.legs[existingIdx] = clean;
      slipState.notice = "Updated leg for " + clean.away_abbr + " @ " + clean.home_abbr + " (one leg per game).";
    } else {
      if (slipState.legs.length >= MAX_LEGS) {
        slipState.err = "Parlays are capped at " + MAX_LEGS + " legs.";
        slipState.open = true;
        renderSlip();
        return { ok: false, reason: slipState.err };
      }
      slipState.legs.push(clean);
      slipState.notice = "Added " + fmtLegPick(clean) + " to parlay slip.";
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

  function hostMarks() {
    var h = global.RussdexCommunityHost || {};
    var m = global.RussdexParlayMarks || globalThis.RussdexParlayMarks || {};
    return {
      mark: typeof h.mark === "function" ? h.mark : m.mark,
      sportMark: typeof h.sportMark === "function" ? h.sportMark : m.sportMark
    };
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
    var list = buildEvParlays(games, opts);
    slipState.lastEvList = list;
    var header = '<div class="ev-parlays-head">' +
      '<div><h2 class="ev-parlays-title">+EV Parlays</h2>' +
      '<p class="muted small ev-parlays-sub">2–3 legs, one per game, all at one sportsbook. Each leg is a better-price play: that book pays more than the other books\' fair price.</p></div>' +
      '</div>';

    if (!list.length) {
      return '<section class="ev-parlays-sec" aria-label="Suggested +EV parlays">' +
        header +
        '<div class="ev-parlays-empty muted small">No +EV parlays qualify right now. Suggestions need at least two upcoming NFL, NBA, NHL or MLB games with a better-price play at the same sportsbook.</div>' +
        '</section>';
    }

    var cards = list.map(function (c, idx) {
      var evPct = "+" + (c.ev * 100).toFixed(1) + "% EV";
      var playPct = Math.round(c.play_prob * 100) + "%";
      var bkPct = Math.round(c.implied_prob * 100) + "%";
      var legsHtml = c.legs.map(function (l) {
        return '<div class="ev-parlay-leg">' +
          '<div class="ev-parlay-leg-match">' +
            sportMarkHtml(l.sport) +
            teamMarkHtml(l.sport, l.away_abbr, l.away_name) +
            teamLinkHtml(l.sport, l.away_abbr, l.away_name) +
            '<span class="muted">@</span>' +
            teamMarkHtml(l.sport, l.home_abbr, l.home_name) +
            teamLinkHtml(l.sport, l.home_abbr, l.home_name) +
          '</div>' +
          '<div class="ev-parlay-leg-pick">' +
            '<strong>' + esc(fmtLegPick(l)) + '</strong>' +
            '<span class="ev-parlay-leg-odds">' + esc(fmtAmerican(l.price)) + '</span>' +
          '</div>' +
        '</div>';
      }).join("");

      return '<article class="ev-parlay-card' + (idx >= EV_RULES.collapsedCount && !slipState.evMore ? " ev-extra" : "") + '">' +
        '<div class="ev-parlay-top">' +
          '<span class="ev-parlay-meta">' + c.leg_count + '-leg · ' + esc(c.book) + '</span>' +
          '<div class="ev-parlay-badges">' +
            '<span class="ev-parlay-odds">' + esc(fmtAmerican(c.combined_price)) + '</span>' +
            '<span class="ev-parlay-ev">' + esc(evPct) + '</span>' +
          '</div>' +
        '</div>' +
        '<div class="ev-parlay-legs">' + legsHtml + '</div>' +
        '<div class="ev-parlay-foot">' +
          '<div class="ev-parlay-stats small" title="Fair chance: the other books\' fair chance, combined. Books: the chance implied by the combined odds.">' +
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
        '<span class="parlay-bar-text">Parlay slip' + (count >= 2 && combo ? ' · <strong>' + esc(fmtAmerican(combo.price)) + '</strong>' : ' · Add 1 more leg') + '</span>' +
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
    var slipBooks = [];
    slipState.legs.forEach(function (l) { var b = l.book ? bookDisplay(l.book) : ""; if (b && slipBooks.indexOf(b) < 0) slipBooks.push(b); });
    var sameBook = slipBooks.length === 1 && slipState.legs.every(function (l) { return !!l.book; });
    var legsHtml = count ? slipState.legs.map(function (l) {
      return '<div class="parlay-slip-leg">' +
        '<div class="parlay-slip-leg-main">' +
          '<div class="parlay-slip-leg-match small muted">' +
            sportMarkHtml(l.sport) +
            teamMarkHtml(l.sport, l.away_abbr, l.away_name) +
            teamLinkHtml(l.sport, l.away_abbr, l.away_name) +
            '<span>@</span>' +
            teamMarkHtml(l.sport, l.home_abbr, l.home_name) +
            teamLinkHtml(l.sport, l.home_abbr, l.home_name) +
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
      return {
        game_id: l.game_id,
        market: l.market,
        side: l.side,
        displayed_price: l.price,
        displayed_line: l.market === "moneyline" ? null : l.line,
        displayed_book: l.book || null
      };
    });

    comm.postParlay(payload, Math.round(u * 100) / 100, slipState.note).then(function (res) {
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
          market: btn.getAttribute("data-market"),
          side: btn.getAttribute("data-side"),
          line: btn.getAttribute("data-line") !== "" && btn.getAttribute("data-line") != null ? Number(btn.getAttribute("data-line")) : null,
          price: Number(btn.getAttribute("data-price")),
          book: btn.getAttribute("data-book") || ""
        };
        addLeg(legData, { open: false });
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
    buildEvParlays: buildEvParlays,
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
