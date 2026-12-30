/* Presentation helper for community pick hit-chance bars (pregame, live, final).
   Uses existing Russdex probabilities from dashboard data, books' fair (no-vig)
   fallback, ESPN's public live win probability for moneylines, and a simple normal
   approximation on remaining margin/points for live spreads and totals.
   Does not alter Russdex model math or grading. */
(function (global) {
  "use strict";

  var ESPN_SPORT = {
    nba: "basketball/nba",
    nfl: "football/nfl",
    nhl: "hockey/nhl",
    mlb: "baseball/mlb",
    ncaaf: "football/college-football",
    ncaab: "basketball/mens-college-basketball"
  };

  // Fallback full-game standard deviations when game.uncertainty is absent.
  var DEFAULT_SIGMA = {
    nfl:    { margin: 13.5, total: 13.5 },
    ncaaf:  { margin: 15.5, total: 15.5 },
    nba:    { margin: 12.0, total: 16.0 },
    ncaab:  { margin: 11.0, total: 15.0 },
    nhl:    { margin: 2.3,  total: 2.2  },
    mlb:    { margin: 3.2,  total: 3.5  },
    soccer: { margin: 1.4,  total: 1.5  }
  };

  var DEFAULT_TOTAL = {
    nfl: 45, ncaaf: 52, nba: 224, ncaab: 144, nhl: 6.0, mlb: 8.5, soccer: 2.6
  };

  var espnCache = {}; // gameId -> { at, busy, data }
  var ESPN_TTL_MS = 30000;

  function isNum(x) {
    return typeof x === "number" ? isFinite(x) : (x !== null && x !== "" && x !== undefined && isFinite(Number(x)));
  }

  function toNum(x) {
    return isNum(x) ? Number(x) : null;
  }

  function clamp(x, lo, hi) {
    return Math.max(lo, Math.min(hi, x));
  }

  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }

  // Standard normal CDF (Abramowitz & Stegun 7.1.26)
  function normalCdf(z) {
    if (!isFinite(z)) return z > 0 ? 1 : 0;
    var sign = z < 0 ? -1 : 1;
    var x = Math.abs(z) / Math.SQRT2;
    var t = 1 / (1 + 0.3275911 * x);
    var erf = 1 - (((((1.061405429 * t - 1.453152027) * t) + 1.421413741) * t - 0.284496736) * t + 0.254829592) * t * Math.exp(-x * x);
    return 0.5 * (1 + sign * erf);
  }

  function americanToImplied(price) {
    var p = toNum(price);
    if (p == null || p === 0) return null;
    if (p > 0) return 100 / (p + 100);
    return -p / (-p + 100);
  }

  // Power-method vig removal (same as app.js)
  function noFee(x, y) {
    if (!(x > 0 && y > 0)) return null;
    var lo = 1, hi = 5;
    for (var i = 0; i < 40; i++) {
      var k = (lo + hi) / 2;
      if (Math.pow(x, k) + Math.pow(y, k) > 1) lo = k;
      else hi = k;
    }
    var a = Math.pow(x, lo), b = Math.pow(y, lo);
    return a / (a + b);
  }

  function normSide(s) {
    return String(s || "").trim().toUpperCase();
  }

  function matchSideKey(pick, game, marketObj) {
    var side = normSide(pick && pick.side);
    var mkt = String(pick && pick.market || "").toLowerCase();
    if (!side) return null;
    if (mkt === "total") {
      if (side === "OVER" || side === "O") return "a";
      if (side === "UNDER" || side === "U") return "b";
      return null;
    }
    if (side === "DRAW" || side === "TIE") return "draw";
    var labels = marketObj && marketObj.side_labels;
    if (labels) {
      if (labels.a && normSide(labels.a) === side) return "a";
      if (labels.b && normSide(labels.b) === side) return "b";
    }
    var awayAbbr = normSide((game && game.away && game.away.abbr) || (pick && pick.away_abbr));
    var homeAbbr = normSide((game && game.home && game.home.abbr) || (pick && pick.home_abbr));
    if (awayAbbr && side === awayAbbr) return "a";
    if (homeAbbr && side === homeAbbr) return "b";
    return null;
  }

  function findMarket(game, marketName) {
    if (!game || !Array.isArray(game.markets)) return null;
    var target = String(marketName || "").toLowerCase();
    for (var i = 0; i < game.markets.length; i++) {
      var m = game.markets[i];
      if (m && String(m.market || "").toLowerCase() === target) return m;
    }
    return null;
  }

  function getSigma(game, sport, kind) {
    var u = game && game.uncertainty;
    var bucket = u && (kind === "margin" ? u.margin_home : u.total);
    if (bucket && isNum(bucket.q75) && isNum(bucket.q25)) {
      var s = (Number(bucket.q75) - Number(bucket.q25)) / 1.3489795;
      if (s > 0.25 && isFinite(s)) return s;
    }
    var def = DEFAULT_SIGMA[String(sport || "").toLowerCase()];
    return def ? def[kind] : (kind === "margin" ? 10 : 12);
  }

  function parseClockSeconds(str) {
    var m = String(str || "").match(/(\d{1,2}):(\d{2})/);
    if (!m) return null;
    return Number(m[1]) * 60 + Number(m[2]);
  }

  // Estimate fraction of regulation remaining in (0, 1].
  function parseRemainingFraction(sport, liveInfo) {
    var sp = String(sport || "").toLowerCase();
    var text = String((liveInfo && (liveInfo.text || liveInfo.detail)) || "").trim();
    var period = toNum(liveInfo && liveInfo.period);
    var clockSec = parseClockSeconds(liveInfo && liveInfo.clock) ;
    if (clockSec == null) clockSec = parseClockSeconds(text);

    if (/halftime|\bht\b/i.test(text)) return 0.5;
    if (/\bot\b|overtime|\bso\b|shootout/i.test(text)) return 0.06;

    if (period == null) {
      var pm = text.match(/\b(?:q|p)?([1-9])(?:st|nd|rd|th)?\b/i);
      if (pm) period = Number(pm[1]);
    }

    if (sp === "nfl" || sp === "ncaaf") {
      var qLen = 900;
      if (period != null && period >= 1 && period <= 4) {
        var remQ = /end\s+of/i.test(text) ? 0 : (clockSec != null ? Math.min(qLen, clockSec) : qLen * 0.5);
        return clamp(((4 - period) * qLen + remQ) / (4 * qLen), 0.02, 0.99);
      }
      if (period != null && period > 4) return 0.06;
    } else if (sp === "nba") {
      var nbaQ = 720;
      if (period != null && period >= 1 && period <= 4) {
        var remNba = /end\s+of/i.test(text) ? 0 : (clockSec != null ? Math.min(nbaQ, clockSec) : nbaQ * 0.5);
        return clamp(((4 - period) * nbaQ + remNba) / (4 * nbaQ), 0.02, 0.99);
      }
      if (period != null && period > 4) return 0.06;
    } else if (sp === "ncaab") {
      var halfLen = 1200;
      if (period != null && (period === 1 || period === 2)) {
        var remH = /end\s+of/i.test(text) ? 0 : (clockSec != null ? Math.min(halfLen, clockSec) : halfLen * 0.5);
        return clamp(((2 - period) * halfLen + remH) / (2 * halfLen), 0.02, 0.99);
      }
      if (period != null && period > 2) return 0.06;
    } else if (sp === "nhl") {
      var pLen = 1200;
      if (period != null && period >= 1 && period <= 3) {
        var remP = /end\s+of/i.test(text) ? 0 : (clockSec != null ? Math.min(pLen, clockSec) : pLen * 0.5);
        return clamp(((3 - period) * pLen + remP) / (3 * pLen), 0.02, 0.99);
      }
      if (period != null && period > 3) return 0.06;
    } else if (sp === "soccer") {
      var sm = text.match(/(\d{1,3})(?:\+(\d{1,2}))?\s*'/);
      if (sm) {
        var mins = Number(sm[1]) + (sm[2] ? Number(sm[2]) : 0);
        return clamp((90 - Math.min(89, mins)) / 90, 0.02, 0.99);
      }
    } else if (sp === "mlb") {
      var inn = period;
      var im = text.match(/(top|mid|bot|end)\s+(\d{1,2})/i);
      if (im) {
        inn = Number(im[2]);
        var phase = im[1].toLowerCase();
        var halfOffset = phase === "top" ? 0 : (phase === "mid" || phase === "bot" ? 0.5 : 1);
        if (inn >= 1 && inn <= 9) return clamp((9 - (inn - 1 + halfOffset)) / 9, 0.03, 0.99);
        if (inn > 9) return 0.06;
      }
      if (inn != null && inn >= 1 && inn <= 9) return clamp((9 - inn + 0.5) / 9, 0.03, 0.99);
    }

    return 0.5;
  }

  function probTier(prob) {
    if (prob == null || !isFinite(prob)) return 0;
    if (prob >= 0.75) return 5;
    if (prob >= 0.60) return 4;
    if (prob >= 0.45) return 3;
    if (prob >= 0.25) return 2;
    return 1;
  }

  function isDisagree(pick) {
    if (!pick || !pick.rx_side || !pick.side) return false;
    return normSide(pick.rx_side) !== normSide(pick.side);
  }

  function detectLive(pick, game, liveScore, espnLive) {
    if (espnLive && espnLive.state === "in" && !espnLive.final) return true;
    if (liveScore && liveScore.state === "in" && !liveScore.final) return true;
    var st = String((game && game.status) || (pick && pick.game_status) || "").toUpperCase();
    if (st.indexOf("IN_PROGRESS") >= 0 || st.indexOf("HALFTIME") >= 0) return true;
    if (pick && pick.live && String(pick.status || "") === "pending" && st.indexOf("FINAL") < 0 && st.indexOf("FULL_TIME") < 0) return true;
    return false;
  }

  function computePregame(pick, game, mktObj, sideKey) {
    var mkt = String(pick.market || "").toLowerCase();
    var sport = String((game && game.sport) || pick.sport || "").toLowerCase();
    var proj = (game && game.proj) || null;
    var model = mktObj && mktObj.model;
    var cons = mktObj && mktObj.consensus;
    var pickLine = toNum(pick.line);

    // 1. Moneyline
    if (mkt === "moneyline") {
      var rxProb = null;
      if (sideKey === "a") rxProb = toNum(model && model.prob_a) != null ? Number(model.prob_a) : toNum(proj && proj.away_win_prob);
      else if (sideKey === "b") rxProb = toNum(model && model.prob_b) != null ? Number(model.prob_b) : toNum(proj && proj.home_win_prob);
      else if (sideKey === "draw") rxProb = toNum(model && model.prob_draw) != null ? Number(model.prob_draw) : toNum(proj && proj.draw_prob);
      if (rxProb == null && sideKey === "a" && proj && isNum(proj.home_win_prob) && sport !== "soccer") {
        rxProb = 1 - Number(proj.home_win_prob);
      }
      if (rxProb != null && rxProb > 0 && rxProb < 1) {
        return { prob: rxProb, source: "Russdex" };
      }
      var fairMl = sideKey === "a" ? toNum(cons && cons.fair_prob_a) : sideKey === "b" ? toNum(cons && cons.fair_prob_b) : toNum(cons && cons.fair_prob_draw);
      if (fairMl != null && fairMl > 0 && fairMl < 1) {
        return { prob: fairMl, source: "Books" };
      }
    }

    // 2. Spread
    if (mkt === "spread" && pickLine != null && (sideKey === "a" || sideKey === "b")) {
      var consHomeLine = toNum(cons && cons.line);
      var consSideLine = consHomeLine != null ? (sideKey === "b" ? consHomeLine : -consHomeLine) : null;
      var exactLine = consSideLine != null && Math.abs(pickLine - consSideLine) <= 0.05;

      if (exactLine) {
        var rxSp = sideKey === "a" ? toNum(model && model.prob_a) : toNum(model && model.prob_b);
        if (rxSp != null && rxSp > 0 && rxSp < 1) {
          return { prob: rxSp, source: "Russdex" };
        }
      }
      if (proj && isNum(proj.margin_home)) {
        var muHome = Number(proj.margin_home);
        var sigM = getSigma(game, sport, "margin");
        var zSp = sideKey === "b" ? (muHome + pickLine) / sigM : (pickLine - muHome) / sigM;
        return { prob: clamp(normalCdf(zSp), 0.01, 0.99), source: exactLine ? "Russdex" : "Russdex est." };
      }
      if (exactLine) {
        var fairSp = sideKey === "a" ? toNum(cons && cons.fair_prob_a) : toNum(cons && cons.fair_prob_b);
        if (fairSp != null && fairSp > 0 && fairSp < 1) {
          return { prob: fairSp, source: "Books" };
        }
      }
    }

    // 3. Total
    if (mkt === "total" && pickLine != null && (sideKey === "a" || sideKey === "b")) {
      var consTotal = toNum(cons && cons.line);
      var exactTot = consTotal != null && Math.abs(pickLine - consTotal) <= 0.05;
      if (exactTot) {
        var rxTot = sideKey === "a" ? toNum(model && model.prob_a) : toNum(model && model.prob_b);
        if (rxTot != null && rxTot > 0 && rxTot < 1) {
          return { prob: rxTot, source: "Russdex" };
        }
      }
      if (proj && isNum(proj.total)) {
        var muTot = Number(proj.total);
        var sigT = getSigma(game, sport, "total");
        var zTot = sideKey === "a" ? (muTot - pickLine) / sigT : (pickLine - muTot) / sigT;
        return { prob: clamp(normalCdf(zTot), 0.01, 0.99), source: exactTot ? "Russdex" : "Russdex est." };
      }
      if (exactTot) {
        var fairTot = sideKey === "a" ? toNum(cons && cons.fair_prob_a) : toNum(cons && cons.fair_prob_b);
        if (fairTot != null && fairTot > 0 && fairTot < 1) {
          return { prob: fairTot, source: "Books" };
        }
      }
    }

    // 4. Fallback: pair of book prices at the pick's line (power-method no-vig), then single price implied
    if (mktObj && Array.isArray(mktObj.books) && (sideKey === "a" || sideKey === "b")) {
      for (var bi = 0; bi < mktObj.books.length; bi++) {
        var bk = mktObj.books[bi];
        if (!bk || !bk.a || !bk.b) continue;
        var aLine = toNum(bk.a.line), bLine = toNum(bk.b.line);
        var lineOk = mkt === "moneyline" || (pickLine != null && (sideKey === "a" ? aLine != null && Math.abs(aLine - pickLine) <= 0.05 : bLine != null && Math.abs(bLine - pickLine) <= 0.05));
        if (!lineOk) continue;
        var ia = americanToImplied(bk.a.price), ib = americanToImplied(bk.b.price);
        if (ia != null && ib != null) {
          var nf = sideKey === "a" ? noFee(ia, ib) : noFee(ib, ia);
          if (nf != null && nf > 0 && nf < 1) return { prob: nf, source: "Books" };
        }
      }
    }

    var imp = americanToImplied(pick.price);
    if (imp != null && imp > 0 && imp < 1) {
      return { prob: clamp(imp, 0.01, 0.99), source: "Books" };
    }
    return null;
  }

  function computeLive(pick, game, mktObj, sideKey, liveScore, espnLive) {
    var mkt = String(pick.market || "").toLowerCase();
    var sport = String((game && game.sport) || pick.sport || "").toLowerCase();
    var proj = (game && game.proj) || null;
    var pickLine = toNum(pick.line);

    // 1. Live Moneyline: prefer ESPN live win probability
    if (mkt === "moneyline" && espnLive && isNum(espnLive.homeWinProb)) {
      var hw = Number(espnLive.homeWinProb);
      var dw = isNum(espnLive.drawProb) ? Number(espnLive.drawProb) : 0;
      var aw = clamp(1 - hw - dw, 0, 1);
      var p = sideKey === "b" ? hw : sideKey === "a" ? aw : sideKey === "draw" ? dw : null;
      if (p != null) {
        return { prob: clamp(p, 0.01, 0.99), source: "ESPN", clinched: false };
      }
    }

    // Current live score + time remaining
    var curHome = toNum(espnLive && espnLive.h);
    var curAway = toNum(espnLive && espnLive.a);
    if (curHome == null || curAway == null) {
      curHome = toNum(liveScore && liveScore.h);
      curAway = toNum(liveScore && liveScore.a);
    }
    if (curHome == null || curAway == null) {
      curHome = toNum(pick.live_home_score);
      curAway = toNum(pick.live_away_score);
    }

    var clockInfo = {
      period: (espnLive && espnLive.period) || (liveScore && liveScore.period) || null,
      clock: (espnLive && espnLive.clock) || (liveScore && liveScore.clock) || "",
      text: (espnLive && espnLive.text) || (liveScore && liveScore.text) || pick.live_detail || ""
    };

    if (curHome != null && curAway != null && (sideKey === "a" || sideKey === "b")) {
      var f = parseRemainingFraction(sport, clockInfo);
      var sqrtF = Math.sqrt(Math.max(0.01, f));

      if (mkt === "total" && pickLine != null) {
        var curTot = curHome + curAway;
        if (curTot > pickLine) {
          return { prob: sideKey === "a" ? 1 : 0, source: "Live est.", clinched: true };
        }
        var muTot = proj && isNum(proj.total) ? Number(proj.total) : (DEFAULT_TOTAL[sport] || 50);
        var sigT = getSigma(game, sport, "total") * sqrtF;
        var expFinalTot = curTot + f * muTot;
        var zT = sideKey === "a" ? (expFinalTot - pickLine) / sigT : (pickLine - expFinalTot) / sigT;
        return { prob: clamp(normalCdf(zT), 0.01, 0.99), source: "Live est.", clinched: false };
      }

      if ((mkt === "spread" && pickLine != null) || mkt === "moneyline") {
        var lineEff = mkt === "moneyline" ? 0 : pickLine;
        var curHomeMargin = curHome - curAway;
        var muMargin = proj && isNum(proj.margin_home) ? Number(proj.margin_home) : 0;
        var sigM = getSigma(game, sport, "margin") * sqrtF;
        var expFinalMargin = curHomeMargin + f * muMargin;
        var zM = sideKey === "b" ? (expFinalMargin + lineEff) / sigM : (lineEff - expFinalMargin) / sigM;
        return { prob: clamp(normalCdf(zM), 0.01, 0.99), source: "Live est.", clinched: false };
      }
    }

    // Fallback during live game if score isn't available yet
    var pre = computePregame(pick, game, mktObj, sideKey);
    return pre ? { prob: pre.prob, source: pre.source, clinched: false } : null;
  }

  function computeHitChance(pick, opts) {
    if (!pick) return null;
    opts = opts || {};
    var status = String(pick.status || "pending").toLowerCase();
    var disagrees = isDisagree(pick);

    if (status === "won") {
      return { prob: 1, pct: 100, tier: 5, state: "won", source: "Final", label: "Hit", disagrees: disagrees, clinched: true };
    }
    if (status === "lost") {
      return { prob: 0, pct: 0, tier: 0, state: "lost", source: "Final", label: "Miss", disagrees: disagrees, clinched: true };
    }
    if (status === "push") {
      return { prob: null, pct: null, tier: 0, state: "push", source: "Final", label: "Push", disagrees: disagrees, clinched: true };
    }
    if (status === "void") {
      return { prob: null, pct: null, tier: 0, state: "void", source: "Final", label: "Void", disagrees: disagrees, clinched: true };
    }

    var game = opts.game || null;
    var liveScore = opts.liveScore || null;
    var espnLive = opts.espnLive || (espnCache[pick.game_id] && espnCache[pick.game_id].data) || null;
    var mktObj = findMarket(game, pick.market);
    var sideKey = matchSideKey(pick, game, mktObj);
    var isLive = detectLive(pick, game, liveScore, espnLive);

    if (isLive) {
      var lv = computeLive(pick, game, mktObj, sideKey, liveScore, espnLive);
      if (!lv) return null;
      var pctLive = Math.round(lv.prob * 100);
      var lblLive = lv.clinched
        ? (pctLive === 100 ? "Live 100% · Hit" : "Live 0% · Miss")
        : ("Live " + pctLive + "%" + (lv.source === "ESPN" ? " · ESPN" : ""));
      return {
        prob: lv.prob,
        pct: pctLive,
        tier: pctLive === 0 ? 0 : probTier(lv.prob),
        state: "live",
        source: lv.source,
        label: lblLive,
        disagrees: disagrees,
        clinched: !!lv.clinched
      };
    }

    var pre = computePregame(pick, game, mktObj, sideKey);
    if (!pre) return null;
    var pctPre = Math.round(pre.prob * 100);
    return {
      prob: pre.prob,
      pct: pctPre,
      tier: probTier(pre.prob),
      state: "pregame",
      source: pre.source,
      label: pctPre + "% to hit · " + pre.source,
      disagrees: disagrees,
      clinched: false
    };
  }

  function espnPathFor(sport, game) {
    var sp = String(sport || "").toLowerCase();
    if (ESPN_SPORT[sp]) return ESPN_SPORT[sp];
    if (sp === "soccer") {
      var slug = game && game.soccer && game.soccer.league;
      if (/^[a-z]{3,5}\.[a-z0-9.]{1,20}$/.test(slug || "")) return "soccer/" + slug;
    }
    return null;
  }

  function parseEspnSummary(j) {
    if (!j || typeof j !== "object") return null;
    var comp = j.header && j.header.competitions && j.header.competitions[0];
    var st = (comp && comp.status) || {};
    var stType = st.type || {};
    var comps = (comp && comp.competitors) || [];
    var h = null, a = null;
    for (var i = 0; i < comps.length; i++) {
      if (comps[i].homeAway === "home") h = toNum(comps[i].score);
      else if (comps[i].homeAway === "away") a = toNum(comps[i].score);
    }
    var wp = Array.isArray(j.winprobability) && j.winprobability.length ? j.winprobability[j.winprobability.length - 1] : null;
    var homeWinProb = wp && isNum(wp.homeWinPercentage) ? Number(wp.homeWinPercentage) : null;
    var drawProb = wp && isNum(wp.tiePercentage) ? Number(wp.tiePercentage) : 0;
    return {
      h: h,
      a: a,
      homeWinProb: homeWinProb,
      drawProb: drawProb,
      period: toNum(st.period),
      clock: String(st.displayClock || ""),
      text: String(stType.shortDetail || stType.detail || ""),
      state: String(stType.state || ""),
      final: stType.completed === true
    };
  }

  // Fetch ESPN live summary for an in-progress game (cached 30s, free public endpoint).
  function ensureEspnLive(gameId, game, onUpdate) {
    if (!gameId || typeof global.fetch !== "function") return;
    var parts = String(gameId).split(":");
    if (parts.length < 2) return;
    var sport = parts[0], eventId = parts[1];
    if (!/^\d+$/.test(eventId)) return;
    var path = espnPathFor(sport, game);
    if (!path) return;
    var entry = espnCache[gameId];
    var now = Date.now();
    if (entry && (entry.busy || now - entry.at < ESPN_TTL_MS)) return;
    espnCache[gameId] = { at: now, busy: true, data: entry ? entry.data : null };
    var url = "https://site.web.api.espn.com/apis/site/v2/sports/" + path + "/summary?event=" + encodeURIComponent(eventId);
    global.fetch(url, { credentials: "omit" })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (j) {
        var parsed = parseEspnSummary(j);
        espnCache[gameId] = { at: Date.now(), busy: false, data: parsed || (entry ? entry.data : null) };
        if (parsed && typeof onUpdate === "function") onUpdate(gameId, parsed);
      })
      .catch(function () {
        espnCache[gameId] = { at: Date.now(), busy: false, data: entry ? entry.data : null };
      });
  }

  // Smooth HSL scale from red (hue 0 at <=15%) through amber/yellow (~50%) to green (hue 130 at >=85%).
  function chanceColor(pct, state) {
    if (state === "won") return "hsl(130, 74%, 52%)";
    if (state === "lost") return "hsl(0, 74%, 54%)";
    if (state === "push" || state === "void") return null;
    if (pct == null || !isFinite(pct)) return null;
    var t = clamp((Number(pct) - 15) / 70, 0, 1);
    var hue = Math.round(Math.pow(t, 1.15) * 130);
    var sat = Math.round(78 + Math.sin(t * Math.PI) * 6 - t * 4);
    var light = Math.round(55 - t * 3);
    return "hsl(" + hue + ", " + sat + "%, " + light + "%)";
  }

  function renderHitBar(info, compact) {
    if (!info) return "";
    var isLost = info.state === "lost";
    var fillPct = isLost ? 100 : (info.pct != null ? clamp(info.pct, 0, 100) : 0);
    var color = chanceColor(info.pct, info.state);
    var cls = "pick-hit" +
      (compact ? " is-compact" : "") +
      " is-" + info.state +
      (info.tier ? " tier-" + info.tier : "") +
      (info.disagrees ? " is-rx-disagree" : "");
    var aria = info.pct != null ? (info.label + " (" + info.pct + "%)") : info.label;
    var wrapStyle = color ? ' style="--hit-color:' + color + '"' : "";
    var fillStyle = "width:" + fillPct + "%" + (color ? ";background:" + color : "");
    return '<div class="' + cls + '"' + wrapStyle + ' role="group" aria-label="Hit chance: ' + esc(aria) + '">' +
      '<div class="pick-hit-row">' +
        '<span class="pick-hit-label">' +
          (info.state === "live" ? '<span class="pick-hit-dot" aria-hidden="true"></span>' : "") +
          esc(info.label) +
        '</span>' +
        (info.disagrees ? '<span class="pick-hit-rx-flag" title="Opposite side of Russdex lean">Differs</span>' : "") +
      '</div>' +
      '<div class="pick-hit-track" aria-hidden="true">' +
        '<div class="pick-hit-fill" style="' + fillStyle + '"></div>' +
      '</div>' +
    '</div>';
  }

  var api = {
    normalCdf: normalCdf,
    noFee: noFee,
    parseRemainingFraction: parseRemainingFraction,
    parseEspnSummary: parseEspnSummary,
    chanceColor: chanceColor,
    computeHitChance: computeHitChance,
    renderHitBar: renderHitBar,
    ensureEspnLive: ensureEspnLive,
    _setEspnCacheForTest: function (gid, data) { espnCache[gid] = { at: Date.now(), busy: false, data: data }; },
    _clearEspnCacheForTest: function () { espnCache = {}; }
  };

  global.RussdexPickHit = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof window !== "undefined" ? window : globalThis);
