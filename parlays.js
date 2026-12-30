// Parlay builder, persistent slip, combined hit-chance, and +EV parlay suggestions.
// Pure presentation helper over published dashboard data and Supabase RPCs (never modifies model/).
(function (global) {
  "use strict";

  var STORAGE_KEY = "dsc_parlay_slip_v1";
  var MAX_LEGS = 8;
  var MIN_LEGS = 2;
  var MAX_PRICE_AGE = 90;
  var UNIT_PRESETS = [0.5, 1, 2, 3, 5];

  // +EV parlay suggestion guardrails (prevent stale/outlier/absurd EV)
  var EV_RULES = {
    minLegProb: 0.30,
    maxLegProb: 0.85,
    minLegEv: 0.015,      // +1.5% minimum per-leg EV
    maxLegEv: 0.25,       // 25% cap on per-leg EV (filters outlier/stale prices)
    maxLegEdge: 0.12,     // 12 percentage points max Russdex vs book implied gap
    minParlayEv: 0.03,    // +3% minimum combined parlay EV
    maxParlayEv: 0.65,    // 65% cap on combined parlay EV
    minCombinedProb: 0.12,
    minConsensusBooks: 2,
    maxSuggestions: 3
  };

  var BOOK_DISPLAY = {
    fanduel: "FanDuel", draftkings: "DraftKings", betmgm: "BetMGM",
    caesars: "Caesars", betrivers: "BetRivers", espnbet: "ESPN BET",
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

  function isGameCleanForEv(g, nowMs) {
    if (!g || !g.sport || !g.event_id) return false;
    var st = String(g.status || "").toUpperCase();
    if (st && st !== "STATUS_SCHEDULED" && st !== "SCHEDULED") return false;
    if (g.carried_snapshot) return false;
    var startMs = g.start_utc ? Date.parse(g.start_utc) : NaN;
    if (!isFinite(startMs) || startMs <= nowMs) return false;
    if (g.data_quality_badge !== "good") return false;
    if (Array.isArray(g.suspects) && g.suspects.length > 0) return false;
    if (Array.isArray(g.alerts) && g.alerts.some(function (a) {
      return a && (a.tier === "suspect" || a.tier_displayed === "suspect");
    })) return false;
    return true;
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

  function sideKeyForMarket(m, side) {
    var sl = m && m.side_labels;
    if (!sl) return null;
    if (side === sl.a) return "a";
    if (side === sl.b) return "b";
    if (sl.d && side === sl.d) return "d";
    return null;
  }

  function extractCandidateLegs(games, opts) {
    var o = opts || {};
    var nowMs = isFinite(o.nowMs) ? o.nowMs : Date.now();
    var rules = Object.assign({}, EV_RULES, o.rules || {});
    var byBook = Object.create(null); // bookKey -> array of best leg per game
    var bestAny = [];                 // best leg per game across books

    (Array.isArray(games) ? games : []).forEach(function (g) {
      if (!isGameCleanForEv(g, nowMs)) return;
      var gameId = g.sport + ":" + g.event_id;
      var awayAbbr = (g.away && g.away.abbr) || "";
      var homeAbbr = (g.home && g.home.abbr) || "";
      var awayName = (g.away && (g.away.name || g.away.abbr)) || "";
      var homeName = (g.home && (g.home.name || g.home.abbr)) || "";
      var awayLogo = (g.away && g.away.logo) || "";
      var homeLogo = (g.home && g.home.logo) || "";
      var bestForGame = null;
      var bestPerBookForGame = Object.create(null);

      (Array.isArray(g.markets) ? g.markets : []).forEach(function (m) {
        if (!m || (m.market !== "moneyline" && m.market !== "spread" && m.market !== "total")) return;
        var cons = m.consensus || {};
        if (num(cons.n_books) && cons.n_books < rules.minConsensusBooks) return;

        function evaluateOffer(side, line, price, bookRaw, stale, ageMin) {
          if (stale) return;
          if (num(ageMin) && ageMin > MAX_PRICE_AGE) return;
          var dec = americanToDecimal(price);
          if (!dec) return;
          var prob = sideProbForMarket(m, side);
          if (!num(prob) || prob < rules.minLegProb || prob > rules.maxLegProb) return;
          var implied = 1 / dec;
          var edge = prob - implied;
          var ev = prob * dec - 1;
          if (ev < rules.minLegEv || ev > rules.maxLegEv || edge > rules.maxLegEdge) return;
          // Ensure spread/total has a real numeric line
          if ((m.market === "spread" || m.market === "total") && !num(line)) return;

          var leg = {
            game_id: gameId,
            sport: g.sport,
            away_abbr: awayAbbr,
            home_abbr: homeAbbr,
            away_name: awayName,
            home_name: homeName,
            away_logo: awayLogo,
            home_logo: homeLogo,
            start_utc: g.start_utc,
            market: m.market,
            side: m.market === "total" ? String(side).toLowerCase() : String(side),
            line: m.market === "moneyline" ? null : Number(line),
            price: Math.round(Number(price)),
            decimal: dec,
            book: bookDisplay(bookRaw),
            book_key: String(bookRaw || "").toLowerCase().replace(/[^a-z0-9]/g, ""),
            russdex_prob: prob,
            implied_prob: implied,
            leg_ev: ev,
            leg_edge: edge
          };

          if (!bestForGame || leg.leg_ev > bestForGame.leg_ev) bestForGame = leg;
          if (leg.book_key) {
            if (!bestPerBookForGame[leg.book_key] || leg.leg_ev > bestPerBookForGame[leg.book_key].leg_ev) {
              bestPerBookForGame[leg.book_key] = leg;
            }
          }
        }

        // Evaluate per-book quotes first (enables same-sportsbook parlays)
        if (Array.isArray(m.books) && m.books.length) {
          var sl = m.side_labels || {};
          m.books.forEach(function (bk) {
            if (!bk || bk.stale) return;
            ["a", "b", "d"].forEach(function (k) {
              var q = bk[k];
              var side = sl[k];
              if (!q || !side || q.price == null) return;
              // Require line to match model/consensus line when present on spread/total
              if ((m.market === "spread" || m.market === "total") && num(cons.line)) {
                var expected = k === "a" && m.market === "spread" ? -cons.line : cons.line;
                if (num(q.line) && Math.abs(q.line - expected) > 0.05) return;
              }
              evaluateOffer(side, q.line, q.price, bk.book, bk.stale, bk.quote_age_min);
            });
          });
        }

        // Also evaluate m.best[] entries (in case a book only appears there)
        if (Array.isArray(m.best) && m.best.length) {
          m.best.forEach(function (b) {
            if (!b || b.stale) return;
            evaluateOffer(b.side, b.line, b.price, b.book_display || b.book, b.stale, b.quote_age_min);
          });
        }
      });

      if (bestForGame) bestAny.push(bestForGame);
      Object.keys(bestPerBookForGame).forEach(function (bk) {
        if (!byBook[bk]) byBook[bk] = [];
        byBook[bk].push(bestPerBookForGame[bk]);
      });
    });

    return { byBook: byBook, bestAny: bestAny };
  }

  function scoreCombo(legs, sameBook, rules) {
    var dec = 1, prob = 1;
    for (var i = 0; i < legs.length; i++) {
      dec *= legs[i].decimal;
      prob *= legs[i].russdex_prob;
    }
    var ev = prob * dec - 1;
    if (ev < rules.minParlayEv || ev > rules.maxParlayEv || prob < rules.minCombinedProb) return null;
    var implied = 1 / dec;
    // Prefer playable, realistic hit chances and same-sportsbook parlays
    var score = ev * Math.sqrt(prob) * (sameBook ? 1.25 : 1.0);
    return {
      legs: legs.slice(),
      leg_count: legs.length,
      same_book: sameBook,
      book: sameBook ? legs[0].book : "Best available",
      combined_decimal: Math.round(dec * 1e6) / 1e6,
      combined_price: decimalToAmerican(dec),
      russdex_prob: prob,
      implied_prob: implied,
      ev: ev,
      score: score,
      key: legs.map(function (l) { return l.game_id + ":" + l.market + ":" + l.side; }).sort().join("|")
    };
  }

  function generateCombos(pool, sameBook, rules) {
    var sorted = pool.slice().sort(function (a, b) { return b.leg_ev - a.leg_ev; }).slice(0, 8);
    var out = [];
    var n = sorted.length;
    for (var i = 0; i < n; i++) {
      for (var j = i + 1; j < n; j++) {
        var c2 = scoreCombo([sorted[i], sorted[j]], sameBook, rules);
        if (c2) out.push(c2);
        for (var k = j + 1; k < n; k++) {
          var c3 = scoreCombo([sorted[i], sorted[j], sorted[k]], sameBook, rules);
          if (c3) out.push(c3);
        }
      }
    }
    return out;
  }

  function buildEvParlays(games, opts) {
    var o = opts || {};
    var rules = Object.assign({}, EV_RULES, o.rules || {});
    var extracted = extractCandidateLegs(games, o);
    var candidates = [];

    // 1) Same-sportsbook 2-leg and 3-leg combos
    Object.keys(extracted.byBook).forEach(function (bk) {
      if (extracted.byBook[bk].length >= 2) {
        candidates = candidates.concat(generateCombos(extracted.byBook[bk], true, rules));
      }
    });

    // 2) Best-available across books (used as fallback if fewer than maxSuggestions same-book combos)
    var mixedCandidates = extracted.bestAny.length >= 2
      ? generateCombos(extracted.bestAny, false, rules)
      : [];

    candidates.sort(function (a, b) { return b.score - a.score; });
    mixedCandidates.sort(function (a, b) { return b.score - a.score; });

    var picked = [];
    var seenKeys = Object.create(null);
    var seenGameSets = Object.create(null);
    var usedGames = Object.create(null);

    function countOverlap(c) {
      var n = 0;
      for (var i = 0; i < c.legs.length; i++) if (usedGames[c.legs[i].game_id]) n++;
      return n;
    }

    function markPicked(c) {
      var gset = c.legs.map(function (l) { return l.game_id; }).sort().join(",");
      seenKeys[c.key] = true;
      seenGameSets[gset] = true;
      c.legs.forEach(function (l) { usedGames[l.game_id] = true; });
      picked.push(c);
    }

    function tryAdd(list, maxOverlap, targetLegCount, maxToAdd) {
      var added = 0;
      for (var i = 0; i < list.length && picked.length < rules.maxSuggestions; i++) {
        if (maxToAdd && added >= maxToAdd) break;
        var c = list[i];
        var gset = c.legs.map(function (l) { return l.game_id; }).sort().join(",");
        if (seenKeys[c.key] || seenGameSets[gset]) continue;
        if (targetLegCount && c.leg_count !== targetLegCount) continue;
        if (countOverlap(c) > maxOverlap) continue;
        markPicked(c);
        added++;
      }
    }

    // Pass 1: pick best 2-leg and best 3-leg with zero game overlap (same-book first)
    tryAdd(candidates, 0, 2, 1);
    tryAdd(candidates, 0, 3, 1);
    tryAdd(candidates, 0, null, rules.maxSuggestions);
    // Pass 2: allow up to 1 shared leg on same-book if we still need more
    if (picked.length < rules.maxSuggestions) tryAdd(candidates, 1, null);
    // Pass 3: fallback to best-available across books (disjoint first, then 1 overlap)
    if (picked.length < rules.maxSuggestions) tryAdd(mixedCandidates, 0, null);
    if (picked.length < rules.maxSuggestions) tryAdd(mixedCandidates, 1, null);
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
    lastEvList: []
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
    var list = (global.RussdexCommunityHost && global.RussdexCommunityHost.games) || [];
    for (var i = 0; i < list.length; i++) {
      var g = list[i];
      if ((g.sport + ":" + g.event_id) === gameId) return g;
    }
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
      russdex_prob: resolveLegProb(leg)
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

  function renderLogoHtml(logo, abbr, sport, teamName) {
    if (!logo) return "";
    var inner = '<img class="parlay-team-logo" src="' + esc(logo) + '" alt="' + esc(abbr || "") + '" loading="lazy">';
    if (sport && teamName) {
      return '<button type="button" class="parlay-logo-btn" data-act="team" data-sport="' + esc(sport) + '" data-team="' + esc(teamName) + '" title="' + esc(teamName) + '">' + inner + "</button>";
    }
    return inner;
  }

  function renderEvSection(games, opts) {
    var list = buildEvParlays(games, opts);
    slipState.lastEvList = list;
    var header = '<div class="ev-parlays-head">' +
      '<div><h2 class="ev-parlays-title">+EV Parlays</h2>' +
      '<p class="muted small ev-parlays-sub">2–3 independent legs (1 per game) where Russdex beats posted prices.</p></div>' +
      '</div>';

    if (!list.length) {
      return '<section class="ev-parlays-sec" aria-label="Suggested +EV parlays">' +
        header +
        '<div class="ev-parlays-empty muted small">No +EV parlays qualify right now. Suggestions appear when at least two upcoming games have clean, individually +EV prices.</div>' +
        '</section>';
    }

    var cards = list.map(function (c, idx) {
      var evPct = "+" + (c.ev * 100).toFixed(1) + "% EV";
      var rxPct = Math.round(c.russdex_prob * 100) + "%";
      var bkPct = Math.round(c.implied_prob * 100) + "%";
      var legsHtml = c.legs.map(function (l) {
        var awayLogo = renderLogoHtml(l.away_logo, l.away_abbr, l.sport, l.away_name);
        var homeLogo = renderLogoHtml(l.home_logo, l.home_abbr, l.sport, l.home_name);
        var sp = SPORT_LABELS[l.sport] || String(l.sport || "").toUpperCase();
        return '<div class="ev-parlay-leg">' +
          '<div class="ev-parlay-leg-match">' +
            '<span class="ev-parlay-sport">' + esc(sp) + '</span>' +
            awayLogo +
            '<button type="button" class="parlay-team-link" data-act="team" data-sport="' + esc(l.sport) + '" data-team="' + esc(l.away_name) + '">' + esc(l.away_abbr) + '</button>' +
            '<span class="muted">@</span>' +
            homeLogo +
            '<button type="button" class="parlay-team-link" data-act="team" data-sport="' + esc(l.sport) + '" data-team="' + esc(l.home_name) + '">' + esc(l.home_abbr) + '</button>' +
          '</div>' +
          '<div class="ev-parlay-leg-pick">' +
            '<strong>' + esc(fmtLegPick(l)) + '</strong>' +
            '<span class="ev-parlay-leg-odds">' + esc(fmtAmerican(l.price)) + '</span>' +
          '</div>' +
        '</div>';
      }).join("");

      return '<article class="ev-parlay-card">' +
        '<div class="ev-parlay-top">' +
          '<span class="ev-parlay-meta">' + c.leg_count + '-leg · ' + esc(c.book) + '</span>' +
          '<div class="ev-parlay-badges">' +
            '<span class="ev-parlay-odds">' + esc(fmtAmerican(c.combined_price)) + '</span>' +
            '<span class="ev-parlay-ev">' + esc(evPct) + '</span>' +
          '</div>' +
        '</div>' +
        '<div class="ev-parlay-legs">' + legsHtml + '</div>' +
        '<div class="ev-parlay-foot">' +
          '<div class="ev-parlay-stats small">' +
            '<span>Russdex <strong>' + rxPct + '</strong></span>' +
            '<span>Books <strong>' + bkPct + '</strong></span>' +
          '</div>' +
          '<button type="button" class="btn primary ev-parlay-load" data-parlay-act="load-ev" data-ev-idx="' + idx + '">Load into slip</button>' +
        '</div>' +
      '</article>';
    }).join("");

    return '<section class="ev-parlays-sec" aria-label="Suggested +EV parlays">' +
      header +
      '<div class="ev-parlays-grid">' + cards + '</div>' +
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
    var legsHtml = count ? slipState.legs.map(function (l) {
      var g = findHostGame(l.game_id);
      var awayLogo = l.away_logo || (g && g.away && g.away.logo) || "";
      var homeLogo = l.home_logo || (g && g.home && g.home.logo) || "";
      var sp = SPORT_LABELS[l.sport] || String(l.sport || "").toUpperCase();
      return '<div class="parlay-slip-leg">' +
        '<div class="parlay-slip-leg-main">' +
          '<div class="parlay-slip-leg-match small muted">' +
            '<span class="ev-parlay-sport">' + esc(sp) + '</span> ' +
            (awayLogo ? '<img class="parlay-team-logo" src="' + esc(awayLogo) + '" alt="">' : '') +
            esc(l.away_abbr) + ' @ ' +
            (homeLogo ? '<img class="parlay-team-logo" src="' + esc(homeLogo) + '" alt="">' : '') +
            esc(l.home_abbr) +
          '</div>' +
          '<div class="parlay-slip-leg-pick">' +
            '<strong>' + esc(fmtLegPick(l)) + '</strong>' +
            '<span class="parlay-slip-leg-price">' + esc(fmtAmerican(l.price)) + (l.book ? ' · ' + esc(l.book) : '') + '</span>' +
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
      var rxLine = combo.russdexProb != null
        ? '<span>Russdex chance <strong>' + Math.round(combo.russdexProb * 100) + '%</strong></span>'
        : '';
      summaryHtml = '<div class="parlay-slip-summary">' +
        '<div class="parlay-slip-row"><span>Combined odds</span><strong>' + esc(fmtAmerican(combo.price)) + '</strong></div>' +
        '<div class="parlay-slip-row"><span>Payout (' + esc(combo.units) + 'u)</span><strong>+' + combo.profitUnits.toFixed(2) + 'u <span class="muted small">(' + combo.payoutUnits.toFixed(2) + 'u total)</span></strong></div>' +
        (rxLine ? '<div class="parlay-slip-row">' + rxLine + '<span>Books <strong>' + Math.round(combo.impliedProb * 100) + '%</strong></span></div>' : '') +
      '</div>';
    }

    sheet.innerHTML = '<div class="comm-modal parlay-slip-modal">' +
      '<div class="comm-modal-head">' +
        '<h3>Parlay slip <span class="muted small">(' + count + '/' + MAX_LEGS + ')</span></h3>' +
        '<button type="button" class="comm-close-btn" data-parlay-act="close-slip" aria-label="Close">✕</button>' +
      '</div>' +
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
      (slipState.err ? '<p class="small warn-text">' + esc(slipState.err) + '</p>' : '') +
      '<div class="comm-modal-actions">' +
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
        displayed_line: l.market === "moneyline" ? null : l.line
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
        if (msg.indexOf("PRICE_CHANGED|") === 0) {
          var parts = msg.split("|");
          var gid = parts[1], newLine = parts[2], newPrice = Number(parts[3]), newBook = parts[4] || "";
          for (var i = 0; i < slipState.legs.length; i++) {
            if (slipState.legs[i].game_id === gid) {
              if (isFinite(newPrice)) slipState.legs[i].price = newPrice;
              if (newLine !== "" && isFinite(Number(newLine))) slipState.legs[i].line = Number(newLine);
              if (newBook) slipState.legs[i].book = bookDisplay(newBook);
            }
          }
          saveSlip();
          slipState.err = "A leg price moved — updated your slip to the live quote. Tap Post parlay to confirm.";
        } else {
          slipState.err = msg.replace(/^[A-Z_]+:s*/, "");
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
