// Rich Community Games board and per-game community hub (Sleeper + Action Network inspired).
// Loaded on demand by community.js. Uses anon REST reads with timeouts so it never hangs on auth locks.
(function (global) {
  "use strict";

  var kit = global.RussdexCommunity && global.RussdexCommunity._kit;
  if (!kit) return;

  var esc = kit.esc;
  var S = kit.state;
  var notify = kit.notify;
  var oops = kit.humanizeError;
  var SUPABASE_URL = (global.RussdexCommunity && global.RussdexCommunity.SUPABASE_URL) || "https://fvzbvcfklwkafnlwfqdz.supabase.co";
  var SUPABASE_KEY = "sb_publishable_WZO1jGY6pzk2EHVQwxs-fQ_BaZzk2aK";
  var RPC_TIMEOUT_MS = 9000;
  var MIN_SPLIT_PICKS = 3;
  var SPORT_ORDER = ["nfl", "nba", "nhl", "mlb", "ncaaf", "ncaab", "ufc", "soccer"];
  var SPORT_LABELS = { nfl: "NFL", nba: "NBA", nhl: "NHL", mlb: "MLB", ncaaf: "NCAAF", ncaab: "NCAAB", ufc: "UFC", soccer: "Soccer" };

  var st = {
    date: "auto",          // "auto" | "all" | "YYYY-MM-DD"
    sport: "all",          // "all" | sport key
    query: "",             // team search text
    mineOnly: false,       // "My games" filter
    selectedId: null,      // game_id when viewing a single community game
    market: {},            // game_id -> "spread" | "total" | "moneyline"
    splits: {},            // game_id -> { spread: { total, sides }, ... }
    splitAsked: {},        // game_id -> timestamp
    gamePicks: {},         // game_id -> { loading, error, items, loaded }
    gameChat: {},          // game_id -> { loading, error, data, text, busy, ask }
    myGameIds: {},         // game_id -> true (from signed-in user's community picks)
    myPicksLoadedFor: "",
    followingFeed: [],     // recent picks from people the signed-in user follows
    followingLoadedFor: "",
    boardPickPrefetched: {}, // game_id -> timestamp (quiet unit-split prefetch for cards)
    leaders: {},           // user_id -> { rank, wins, losses, pushes, net_units }
    leadersLoaded: false,
    streaks: {},           // user_id -> win streak count (>=3)
    streakAsked: {},       // user_id -> true
    focusChat: false
  };

  function host() { return kit.host ? kit.host() : {}; }
  function signedIn() { return !!(S.session && S.profile); }
  function myUid() { return S.session && S.session.user ? S.session.user.id : null; }
  function toNum(v) { if (v == null || v === "") return null; var n = Number(v); return isFinite(n) ? n : null; }
  function fmtDec(v) { var n = Number(v); if (!isFinite(n)) return ""; return String(Math.round(n * 10) / 10); }
  function fmtSigned(v) { var n = toNum(v); if (n == null) return ""; return (n > 0 ? "+" : n < 0 ? "\u2212" : "") + fmtDec(Math.abs(n)); }
  function gameKey(g) { return g && g.sport && g.event_id != null ? String(g.sport).toLowerCase() + ":" + String(g.event_id) : String((g && g.game_id) || ""); }

  function withTimeout(promise, ms, msg) {
    var timer = null;
    return new Promise(function (resolve, reject) {
      if (typeof global.setTimeout === "function") {
        timer = global.setTimeout(function () { reject(new Error(msg || "Request timed out.")); }, ms);
      }
      Promise.resolve(promise).then(function (v) {
        if (timer) global.clearTimeout(timer);
        resolve(v);
      }, function (e) {
        if (timer) global.clearTimeout(timer);
        reject(e);
      });
    });
  }

  function anonRpc(fn, args) {
    if (typeof global.fetch !== "function") return Promise.reject(new Error("Network unavailable."));
    var ctrl = typeof global.AbortController === "function" ? new global.AbortController() : null;
    var timer = ctrl && typeof global.setTimeout === "function"
      ? global.setTimeout(function () { try { ctrl.abort(); } catch (e) {} }, RPC_TIMEOUT_MS)
      : null;
    return global.fetch(SUPABASE_URL + "/rest/v1/rpc/" + fn, {
      method: "POST",
      headers: { apikey: SUPABASE_KEY, "Content-Type": "application/json" },
      body: JSON.stringify(args || {}),
      signal: ctrl ? ctrl.signal : undefined
    }).then(function (res) {
      if (timer) global.clearTimeout(timer);
      if (!res.ok) {
        return res.text().then(function (txt) {
          var msg = "Request failed (" + res.status + ")";
          try { var j = JSON.parse(txt); if (j && j.message) msg = oops(j.message); } catch (e) {}
          var err = new Error(msg); err.status = res.status; throw err;
        });
      }
      return res.json();
    }, function (e) {
      if (timer) global.clearTimeout(timer);
      throw new Error(e && e.name === "AbortError" ? "Request timed out. Try again." : (e && e.message) || "Network error.");
    });
  }

  function clientRpc(fn, args) {
    if (!S.client) return Promise.reject(new Error("Sign in first."));
    return withTimeout(S.client.rpc(fn, args || {}), RPC_TIMEOUT_MS, "Request timed out. Try again.").then(function (res) {
      if (res && res.error) throw new Error(oops(res.error.message));
      return res ? res.data : null;
    });
  }

  function etDayKey(iso) {
    if (!iso) return "";
    try {
      var d = new Date(iso);
      if (!isFinite(d.getTime())) return "";
      var parts = new Intl.DateTimeFormat("en-CA", { timeZone: "America/New_York", year: "numeric", month: "2-digit", day: "2-digit" }).formatToParts(d);
      var map = {};
      parts.forEach(function (p) { map[p.type] = p.value; });
      return map.year + "-" + map.month + "-" + map.day;
    } catch (e) { return String(iso).slice(0, 10); }
  }

  function shiftEtDay(baseDay, deltaDays) {
    var parts = String(baseDay).split("-").map(Number);
    if (parts.length !== 3) return baseDay;
    var d = new Date(Date.UTC(parts[0], parts[1] - 1, parts[2] + deltaDays, 12, 0, 0));
    return d.toISOString().slice(0, 10);
  }

  function fmtDateChip(dayKey, todayKey) {
    if (dayKey === todayKey) return "Today";
    if (dayKey === shiftEtDay(todayKey, -1)) return "Yesterday";
    if (dayKey === shiftEtDay(todayKey, 1)) return "Tomorrow";
    try {
      return new Intl.DateTimeFormat("en-US", { timeZone: "UTC", weekday: "short", month: "short", day: "numeric" }).format(new Date(dayKey + "T12:00:00Z"));
    } catch (e) { return dayKey; }
  }

  function fmtStartEt(iso) {
    if (!iso) return "";
    try {
      return new Intl.DateTimeFormat("en-US", { timeZone: "America/New_York", hour: "numeric", minute: "2-digit" }).format(new Date(iso)) + " ET";
    } catch (e) { return ""; }
  }

  function fmtDayTimeEt(iso) {
    if (!iso) return "";
    try {
      return new Intl.DateTimeFormat("en-US", { timeZone: "America/New_York", weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit" }).format(new Date(iso)) + " ET";
    } catch (e) { return ""; }
  }

  function sportLabel(s) {
    var h = host();
    if (typeof h.sportLabel === "function") return h.sportLabel(s);
    s = String(s || "").toLowerCase();
    return SPORT_LABELS[s] || s.toUpperCase();
  }

  function sportLogoHtml(s, g) {
    var h = host();
    if (typeof h.sportLogo === "function") return h.sportLogo(s, g) || "";
    return "";
  }

  function teamLogoHtml(sport, abbr) {
    var h = host();
    if (typeof h.mark === "function") return h.mark(sport, abbr) || "";
    return "";
  }

  function allSourceGames() {
    if (S.demoData && Array.isArray(S.demoData.boardGames)) return S.demoData.boardGames.slice();
    var h = host();
    try {
      if (typeof h.allGames === "function") return h.allGames() || [];
    } catch (e) {}
    return [];
  }

  function canMakePregamePick(g, phase) {
    var P = global.RussdexPregame;
    if (S.demoData || !P) return phase === "upcoming";
    var t = Date.parse(g.start_utc || "");
    if (P.closed(g)) return false;
    if (isFinite(t) && t <= Date.now()) return P.delayed(g);
    return phase === "upcoming";
  }
  if (global.RussdexPregame) global.RussdexPregame.subscribe(function () {
    if (S && !S.demoData && S.tab === "games" && typeof redraw === "function") redraw();
  });

  function liveScoreMap() {
    if (S.demoData && S.demoData.liveScores) return S.demoData.liveScores;
    var h = host();
    try {
      if (typeof h.liveScores === "function") return h.liveScores() || {};
    } catch (e) {}
    return {};
  }

  function gamePhase(g) {
    var key = gameKey(g);
    var ls = liveScoreMap()[key];
    if (g.result && toNum(g.result.away_score) != null && toNum(g.result.home_score) != null) return "final";
    if (ls && (ls.final || ls.state === "post")) return "final";
    if (ls && ls.state === "in") return "live";
    var status = String(g.status || "").toUpperCase();
    if (status.indexOf("FINAL") >= 0 || status.indexOf("FULL_TIME") >= 0) return "final";
    if (status.indexOf("IN_PROGRESS") >= 0 || status.indexOf("HALFTIME") >= 0) return "live";
    var t = Date.parse(g.start_utc || "");
    if (isFinite(t) && t <= Date.now() && Date.now() - t < 5 * 3600000) return "live";
    return "upcoming";
  }

  function gameScore(g) {
    var key = gameKey(g);
    var ls = liveScoreMap()[key];
    if (g.result && toNum(g.result.away_score) != null && toNum(g.result.home_score) != null) {
      return { away: Number(g.result.away_score), home: Number(g.result.home_score), clock: g.result.end_type && g.result.end_type !== "REG" ? "Final/" + g.result.end_type : "Final" };
    }
    if (ls && toNum(ls.a) != null && toNum(ls.h) != null) {
      return { away: Number(ls.a), home: Number(ls.h), clock: ls.text || (ls.final ? "Final" : "Live") };
    }
    return null;
  }

  function marketOf(g, name) {
    var ms = (g && g.markets) || [];
    for (var i = 0; i < ms.length; i++) if (ms[i] && ms[i].market === name) return ms[i];
    return null;
  }

  function consensusSpreadText(g) {
    var m = marketOf(g, "spread");
    if (!m || !m.consensus) return "";
    var ln = toNum(m.consensus.line);
    if (ln == null) return "";
    var L = m.side_labels || {};
    if (Math.abs(ln) < 0.01) return "PK";
    return (ln < 0 ? (L.b || g.home.abbr) : (L.a || g.away.abbr)) + " \u2212" + fmtDec(Math.abs(ln));
  }

  function consensusTotalText(g) {
    var m = marketOf(g, "total");
    if (!m || !m.consensus) return "";
    var ln = toNum(m.consensus.line);
    return ln != null ? "O/U " + fmtDec(ln) : "";
  }

  function consensusMlText(g) {
    var m = marketOf(g, "moneyline");
    if (!m || !m.consensus) return "";
    var fa = toNum(m.consensus.fair_prob_a), fb = toNum(m.consensus.fair_prob_b);
    var L = m.side_labels || {};
    if (fa == null || fb == null || fa === fb) return "";
    var fav = fa > fb ? (L.a || g.away.abbr) : (L.b || g.home.abbr);
    return fav + " " + Math.round(100 * Math.max(fa, fb)) + "%";
  }

  function russdexSide(g, market) {
    var m = marketOf(g, market);
    if (!m) return null;
    var mod = m.model || {};
    var L = m.side_labels || { a: g.away.abbr, b: g.home.abbr };
    if (market === "total") {
      var projT = (g.proj && toNum(g.proj.total) != null) ? toNum(g.proj.total) : toNum(mod.line);
      var lineT = m.consensus && toNum(m.consensus.line);
      if (projT != null && lineT != null && projT !== lineT) return projT > lineT ? "Over" : "Under";
      var po = toNum(mod.prob_a), pu = toNum(mod.prob_b);
      if (po != null && pu != null && po !== pu) return po > pu ? (L.a || "Over") : (L.b || "Under");
      return null;
    }
    if (market === "moneyline") {
      var md = toNum(mod.prob_draw != null ? mod.prob_draw : (g.proj && g.proj.draw_prob));
      var ma = toNum(mod.prob_a != null ? mod.prob_a : (g.proj && g.proj.away_win_prob));
      var mb = toNum(mod.prob_b != null ? mod.prob_b : (g.proj && g.proj.home_win_prob));
      if (mb != null && ma == null && md == null) ma = 1 - mb;
      if (ma != null && mb != null) {
        if (md != null && md > ma && md > mb) return "DRAW";
        if (ma !== mb) return ma > mb ? (L.a || g.away.abbr) : (L.b || g.home.abbr);
      }
      return null;
    }
    var pa = toNum(mod.prob_a), pb = toNum(mod.prob_b);
    if (pa != null && pb != null && pa !== pb) return pa > pb ? (L.a || g.away.abbr) : (L.b || g.home.abbr);
    if (market === "spread" && g.proj && toNum(g.proj.margin_home) != null && m.consensus && toNum(m.consensus.line) != null) {
      var edge = Number(g.proj.margin_home) + Number(m.consensus.line);
      if (Math.abs(edge) >= 0.2) return edge > 0 ? (L.b || g.home.abbr) : (L.a || g.away.abbr);
    }
    return null;
  }

  function russdexProjText(g, market) {
    var m = marketOf(g, market);
    var mod = (m && m.model) || {};
    var L = (m && m.side_labels) || { a: g.away.abbr, b: g.home.abbr };
    if (market === "spread") {
      var mh = g.proj ? toNum(g.proj.margin_home) : null;
      if (mh == null && toNum(mod.proj_value) != null) mh = toNum(mod.proj_value);
      if (mh == null && toNum(mod.line) != null) mh = -toNum(mod.line);
      if (mh == null) return null;
      if (Math.abs(mh) < 0.05) return "Even";
      return (mh > 0 ? (L.b || g.home.abbr) : (L.a || g.away.abbr)) + " by " + fmtDec(Math.abs(mh));
    }
    if (market === "total") {
      var pt = (g.proj && toNum(g.proj.total) != null) ? toNum(g.proj.total) : toNum(mod.line);
      if (pt == null) return null;
      return "Total " + fmtDec(pt);
    }
    if (market === "moneyline") {
      var md = toNum(mod.prob_draw != null ? mod.prob_draw : (g.proj && g.proj.draw_prob));
      var ma = toNum(mod.prob_a != null ? mod.prob_a : (g.proj && g.proj.away_win_prob));
      var mb = toNum(mod.prob_b != null ? mod.prob_b : (g.proj && g.proj.home_win_prob));
      if (mb != null && ma == null && md == null) ma = 1 - mb;
      if (ma == null || mb == null) return null;
      if (md != null && md >= ma && md >= mb) return "Draw " + Math.round(100 * md) + "%";
      var fav = ma >= mb ? (L.a || g.away.abbr) : (L.b || g.home.abbr);
      return fav + " " + Math.round(100 * Math.max(ma, mb)) + "%";
    }
    return null;
  }

  function sideLabel(s) {
    if (s === "over") return "Over";
    if (s === "under") return "Under";
    if (s === "DRAW") return "Draw";
    return String(s || "");
  }

  function lineMovementInfo(g) {
    var mv = g && g.movement;
    if (!mv || typeof mv !== "object") return null;
    var out = { spread: null, total: null, badge: "" };
    var so = toNum(mv.spread_open), sn = toNum(mv.spread_now);
    if (so != null && sn != null && Math.abs(sn - so) >= 0.25) {
      out.spread = { open: so, now: sn, delta: Math.round((sn - so) * 10) / 10 };
    }
    var to = toNum(mv.total_open), tn = toNum(mv.total_now);
    if (to != null && tn != null && Math.abs(tn - to) >= 0.5) {
      out.total = { open: to, now: tn, delta: Math.round((tn - to) * 10) / 10 };
    }
    if (out.spread) {
      out.badge = "Line " + fmtSigned(out.spread.open) + " \u2192 " + fmtSigned(out.spread.now);
    } else if (out.total) {
      out.badge = "O/U " + fmtDec(out.total.open) + " \u2192 " + fmtDec(out.total.now);
    }
    return (out.spread || out.total) ? out : null;
  }

  function myPickedGameSet() {
    var set = {};
    Object.keys(st.myGameIds).forEach(function (k) { if (st.myGameIds[k]) set[k] = true; });
    if (S.demoData && Array.isArray(S.demoData.myGameIds)) {
      S.demoData.myGameIds.forEach(function (k) { set[k] = true; });
    }
    var h = host();
    var localPicks = [];
    try { localPicks = typeof h.myPicks === "function" ? (h.myPicks() || []) : []; } catch (e) {}
    localPicks.forEach(function (p) { if (p && p.gameId) set[p.gameId] = true; });
    var uid = myUid();
    if (uid && Array.isArray(S.feed)) {
      S.feed.forEach(function (p) { if (p && p.user_id === uid && p.game_id) set[p.game_id] = true; });
    }
    return set;
  }

  function splitFor(gid) {
    if (S.demoData && S.demoData.splits && S.demoData.splits[gid]) return S.demoData.splits[gid];
    return st.splits[gid] || null;
  }

  function totalPicksFor(gid) {
    var sp = splitFor(gid);
    if (!sp) return 0;
    var n = 0;
    ["spread", "total", "moneyline"].forEach(function (m) {
      if (sp[m] && toNum(sp[m].total)) n += Number(sp[m].total);
    });
    return n;
  }

  function primaryMarketFor(g) {
    var gid = gameKey(g);
    var avail = ["spread", "total", "moneyline"].filter(function (k) { return marketOf(g, k) && !(k === "total" && g.sport === "ufc"); });
    if (!avail.length) return "moneyline";
    if (st.market[gid] && avail.indexOf(st.market[gid]) >= 0) return st.market[gid];
    var sp = splitFor(gid);
    if (sp) {
      var best = avail[0], bestN = -1;
      avail.forEach(function (m) {
        var n = (sp[m] && Number(sp[m].total)) || 0;
        if (n > bestN) { bestN = n; best = m; }
      });
      if (bestN > 0) return best;
    }
    return avail[0];
  }

  function followingSetMap() {
    if (S.demoData && S.demoData.followingSet && typeof S.demoData.followingSet === "object") {
      return S.demoData.followingSet;
    }
    if (!signedIn()) return {};
    if (S.followingSet && typeof S.followingSet === "object") return S.followingSet;
    return {};
  }

  function picksForGame(gid) {
    if (!gid) return [];
    var out = [];
    var seen = {};
    function addList(arr) {
      if (!Array.isArray(arr)) return;
      for (var i = 0; i < arr.length; i++) {
        var p = arr[i];
        if (!p || p.status === "void") continue;
        if (p.game_id && p.game_id !== gid) continue;
        var key = p.id ? String(p.id) : [p.user_id, p.market, p.side, p.created_at].join("|");
        if (seen[key]) continue;
        seen[key] = true;
        out.push(p);
      }
    }
    if (S.demoData) {
      if (S.demoData.gameFeeds && S.demoData.gameFeeds[gid]) addList(S.demoData.gameFeeds[gid]);
      if (Array.isArray(S.demoData.following)) addList(S.demoData.following.filter(function (p) { return p && p.game_id === gid; }));
      if (Array.isArray(S.demoData.latest)) addList(S.demoData.latest.filter(function (p) { return p && p.game_id === gid; }));
      return out;
    }
    if (st.gamePicks[gid] && Array.isArray(st.gamePicks[gid].items)) addList(st.gamePicks[gid].items);
    if (Array.isArray(st.followingFeed)) addList(st.followingFeed.filter(function (p) { return p && p.game_id === gid; }));
    if (Array.isArray(S.feed)) addList(S.feed.filter(function (p) { return p && p.game_id === gid; }));
    return out;
  }

  function unitSplitFor(gid, market, sideKeys) {
    if (!gid || !market || !sideKeys || !sideKeys.length) return null;
    var sp = splitFor(gid);
    var ms = sp && sp[market];
    var bySide = {};
    var totalUnits = 0;
    var pickCount = 0;

    if (ms && ms.units && typeof ms.units === "object") {
      Object.keys(ms.units).forEach(function (k) {
        var u = toNum(ms.units[k]);
        if (u != null && u > 0) {
          bySide[k] = u;
          totalUnits += u;
        }
      });
      pickCount = Number(ms.total) || 0;
    } else {
      var rows = picksForGame(gid);
      for (var i = 0; i < rows.length; i++) {
        var p = rows[i];
        if (!p || p.market !== market || !p.side) continue;
        var uVal = toNum(p.units);
        if (uVal == null || uVal <= 0) continue;
        bySide[p.side] = (bySide[p.side] || 0) + uVal;
        totalUnits += uVal;
        pickCount++;
      }
    }

    if (pickCount < MIN_SPLIT_PICKS || totalUnits <= 0) return null;
    var aKey = sideKeys[0], bKey = sideKeys[1];
    var aUnits = bySide[aKey] || 0;
    var bUnits = bKey ? (bySide[bKey] || 0) : 0;
    var aPct = Math.round(100 * aUnits / totalUnits);
    var bPct = bKey
      ? (sideKeys.length <= 2 ? Math.max(0, 100 - aPct) : Math.round(100 * bUnits / totalUnits))
      : 0;
    return {
      totalUnits: Math.round(totalUnits * 10) / 10,
      aUnits: Math.round(aUnits * 10) / 10,
      bUnits: Math.round(bUnits * 10) / 10,
      aPct: aPct,
      bPct: bPct
    };
  }

  function reverseLineMoveInfo(g, market) {
    if (!g || (market !== "spread" && market !== "total")) return null;
    var gid = gameKey(g);
    var sp = splitFor(gid);
    var ms = sp && sp[market];
    var total = ms ? Number(ms.total) || 0 : 0;
    if (!ms || total < MIN_SPLIT_PICKS) return null;
    var sides = ms.sides || {};
    var keys = Object.keys(sides).sort(function (a, b) { return (sides[b] || 0) - (sides[a] || 0) || a.localeCompare(b); });
    if (!keys.length) return null;
    var aKey = keys[0];
    var aCount = Number(sides[aKey]) || 0;
    if (aCount * 100 < total * 60) return null;
    var aPct = Math.round(100 * aCount / total);
    var mv = lineMovementInfo(g);
    if (!mv) return null;

    if (market === "spread" && mv.spread) {
      var delta = mv.spread.delta;
      var crowdSide = String(aKey || "").toLowerCase();
      var homeAbbr = String((g.home && g.home.abbr) || "").toLowerCase();
      var awayAbbr = String((g.away && g.away.abbr) || "").toLowerCase();
      if (crowdSide && crowdSide === homeAbbr && delta > 0) {
        return {
          market: "spread",
          crowdSide: aKey,
          crowdPct: aPct,
          movedToward: g.away.abbr,
          label: "Line moving vs crowd",
          detail: aPct + "% of picks on " + sideLabel(aKey) + ", line moved toward " + g.away.abbr
        };
      }
      if (crowdSide && crowdSide === awayAbbr && delta < 0) {
        return {
          market: "spread",
          crowdSide: aKey,
          crowdPct: aPct,
          movedToward: g.home.abbr,
          label: "Line moving vs crowd",
          detail: aPct + "% of picks on " + sideLabel(aKey) + ", line moved toward " + g.home.abbr
        };
      }
    }

    if (market === "total" && mv.total) {
      var tDelta = mv.total.delta;
      var tCrowd = String(aKey || "").toLowerCase();
      if (tCrowd === "over" && tDelta < 0) {
        return {
          market: "total",
          crowdSide: aKey,
          crowdPct: aPct,
          movedToward: "Under",
          label: "Line moving vs crowd",
          detail: aPct + "% of picks on Over, total moved down"
        };
      }
      if (tCrowd === "under" && tDelta > 0) {
        return {
          market: "total",
          crowdSide: aKey,
          crowdPct: aPct,
          movedToward: "Over",
          label: "Line moving vs crowd",
          detail: aPct + "% of picks on Under, total moved up"
        };
      }
    }
    return null;
  }

  function followingPicksForGame(gid) {
    var fset = followingSetMap();
    if (!Object.keys(fset).length) return [];
    var me = myUid();
    var rows = picksForGame(gid).filter(function (p) {
      return p && p.user_id && fset[p.user_id] && (!me || p.user_id !== me);
    });
    return rows.length ? rankPickItems(rows) : [];
  }

  function streakOf(uid) {
    if (!uid) return 0;
    if (S.demoData && S.demoData.streaks && S.demoData.streaks[uid]) return Number(S.demoData.streaks[uid]) || 0;
    if (st.streaks[uid]) return Number(st.streaks[uid]) || 0;
    if (global.RussdexFlair && typeof global.RussdexFlair._streaks === "function") {
      var m = global.RussdexFlair._streaks();
      if (m && m[uid]) return Number(m[uid]) || 0;
    }
    return 0;
  }

  function flameHtml(n) {
    n = Number(n) || 0;
    if (n < 3) return "";
    var label = n + " wins in a row";
    return '<span class="flair-flame' + (n >= 5 ? " hot" : "") + '" role="img" aria-label="' + esc(label) + '" title="' + esc(label) + '">' +
      '<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="#ffb347" d="M12.4 2c.6 3.4 3.2 4.9 4.6 7.2.8 1.3 1.2 2.6 1.2 4A6.2 6.2 0 0 1 12 19.4a6.2 6.2 0 0 1-6.2-6.2c0-2.3 1-3.9 2.3-5.4.2 1.6.9 2.6 1.9 3.1C9.6 7.6 10.4 4.6 12.4 2z"/>' +
      '<path fill="#fff1b8" d="M12 10.2c.4 1.6 2.2 2.3 2.2 4.2A2.2 2.2 0 0 1 12 16.6a2.2 2.2 0 0 1-2.2-2.2c0-1.6 1.4-2.3 2.2-4.2z"/></svg><b>' + n + "</b></span>";
  }

  // ----- Data loading (timeouts + graceful failure, no auth lock blocking) -----
  function loadSplitsFor(gameIds) {
    if (S.demoData) return;
    var now = Date.now();
    var need = [];
    for (var i = 0; i < gameIds.length; i++) {
      var id = gameIds[i];
      if (!id || (st.splitAsked[id] && now - st.splitAsked[id] < 60000)) continue;
      st.splitAsked[id] = now;
      need.push(id);
      if (need.length >= 40) break;
    }
    if (!need.length) return;
    anonRpc("get_community_split", { p_game_ids: need }).then(function (data) {
      if (data && typeof data === "object") {
        need.forEach(function (id) { st.splits[id] = data[id] || {}; });
        prefetchBoardUnitsFor(need);
        redraw();
      }
    }).catch(function () {
      need.forEach(function (id) { delete st.splitAsked[id]; });
    });
  }

  function prefetchBoardUnitsFor(gameIds) {
    if (S.demoData) return;
    var now = Date.now();
    var targets = [];
    for (var i = 0; i < gameIds.length; i++) {
      var id = gameIds[i];
      if (!id || totalPicksFor(id) < MIN_SPLIT_PICKS) continue;
      if (st.gamePicks[id] && (st.gamePicks[id].loaded || st.gamePicks[id].loading)) continue;
      if (st.boardPickPrefetched[id] && now - st.boardPickPrefetched[id] < 60000) continue;
      st.boardPickPrefetched[id] = now;
      targets.push(id);
      if (targets.length >= 6) break;
    }
    targets.forEach(function (gid) {
      var call = S.client ? clientRpc("get_community_feed", { p_mode: "game", p_game_id: gid, p_limit: 20 }).catch(function () { return anonRpc("get_community_feed", { p_mode: "game", p_game_id: gid, p_limit: 20 }); }) : anonRpc("get_community_feed", { p_mode: "game", p_game_id: gid, p_limit: 20 });
      call.then(function (rows) {
        if (Array.isArray(rows)) {
          st.gamePicks[gid] = { loading: false, error: "", items: rows, loaded: true };
          redraw();
        }
      }).catch(function () {});
    });
  }

  function loadFollowingFeed() {
    if (S.demoData || !signedIn() || !S.client) return;
    var fset = followingSetMap();
    if (!Object.keys(fset).length) return;
    var uid = myUid();
    if (!uid || st.followingLoadedFor === uid) return;
    st.followingLoadedFor = uid;
    clientRpc("get_community_feed", { p_mode: "following", p_limit: 20 }).then(function (rows) {
      if (Array.isArray(rows)) {
        st.followingFeed = rows;
        redraw();
      }
    }).catch(function () { st.followingLoadedFor = ""; });
  }

  function setLeaders(rows) {
    st.leaders = {};
    var ranked = global.RussdexRanking.rank(rows, "net_units");
    ranked.rows.forEach(function (r, idx) {
      if (r && r.user_id) st.leaders[r.user_id] = Object.assign({ rank: ranked.ranks[idx] }, r, { rank: ranked.ranks[idx] });
    });
  }
  function loadLeadersOnce() {
    if (S.demoData && S.demoData.leaderboard) {
      setLeaders(S.demoData.leaderboard.all || S.demoData.leaderboard.week || []);
      st.leadersLoaded = true;
      return;
    }
    if (st.leadersLoaded) return;
    st.leadersLoaded = true;
    anonRpc("get_leaderboard", { p_period: "all" }).then(function (rows) {
      if (Array.isArray(rows)) {
        setLeaders(rows);
        if (st.selectedId) redraw();
      }
    }).catch(function () { st.leadersLoaded = false; });
  }

  function loadMyCommunityGames() {
    if (S.demoData || !S.profile || !S.profile.username) return;
    var uname = S.profile.username;
    if (st.myPicksLoadedFor === uname) return;
    st.myPicksLoadedFor = uname;
    anonRpc("get_community_feed", { p_mode: "user", p_username: uname, p_limit: 50 }).then(function (rows) {
      if (Array.isArray(rows)) {
        rows.forEach(function (r) { if (r && r.game_id) st.myGameIds[r.game_id] = true; });
        redraw();
      }
    }).catch(function () { st.myPicksLoadedFor = ""; });
  }

  function loadStreaksFor(userIds) {
    if (S.demoData) return;
    var need = [];
    userIds.forEach(function (id) {
      if (id && !st.streakAsked[id] && !streakOf(id)) { st.streakAsked[id] = true; need.push(id); }
    });
    if (!need.length) return;
    anonRpc("get_hot_streaks", { p_user_ids: need.slice(0, 50) }).then(function (rows) {
      if (Array.isArray(rows)) {
        rows.forEach(function (r) { if (r && r.user_id) st.streaks[r.user_id] = Number(r.streak) || 0; });
        redraw();
      }
    }).catch(function () {});
  }

  function loadGamePicks(gid, force) {
    if (!gid) return;
    if (S.demoData) {
      var list = (S.demoData.gameFeeds && S.demoData.gameFeeds[gid]) || [];
      st.gamePicks[gid] = { loading: false, error: "", items: list.slice(), loaded: true };
      redraw();
      return;
    }
    var cur = st.gamePicks[gid];
    if (cur && cur.loading) return;
    if (cur && cur.loaded && !force) return;
    st.gamePicks[gid] = { loading: true, error: "", items: (cur && cur.items) || [], loaded: false };
    redraw();
    var call = S.client ? clientRpc("get_community_feed", { p_mode: "game", p_game_id: gid, p_limit: 50 }).catch(function () { return anonRpc("get_community_feed", { p_mode: "game", p_game_id: gid, p_limit: 50 }); }) : anonRpc("get_community_feed", { p_mode: "game", p_game_id: gid, p_limit: 50 });
    call.then(function (rows) {
      var items = Array.isArray(rows) ? rows : [];
      st.gamePicks[gid] = { loading: false, error: "", items: items, loaded: true };
      var uids = [];
      items.forEach(function (p) { if (p && p.user_id) uids.push(p.user_id); });
      loadStreaksFor(uids);
      redraw();
    }).catch(function (e) {
      st.gamePicks[gid] = { loading: false, error: (e && e.message) || "Could not load picks for this game.", items: [], loaded: true };
      redraw();
    });
  }

  function loadGameChat(gid, force) {
    if (!gid) return;
    if (S.demoData) {
      var d = (S.demoData.gameChats && S.demoData.gameChats[gid]) || null;
      st.gameChat[gid] = Object.assign({ text: "", busy: false, ask: "" }, st.gameChat[gid] || {}, { loading: false, error: "", data: d, loaded: true });
      redraw();
      return;
    }
    var cur = st.gameChat[gid] || { text: "", busy: false, ask: "" };
    if (cur.loading) return;
    if (cur.loaded && !force) return;
    cur.loading = true;
    cur.error = "";
    st.gameChat[gid] = cur;
    redraw();
    var call = S.client ? clientRpc("get_messages", { p_game_id: gid }).catch(function () { return anonRpc("get_messages", { p_game_id: gid }); }) : anonRpc("get_messages", { p_game_id: gid });
    call.then(function (data) {
      cur.loading = false;
      cur.loaded = true;
      cur.data = data || null;
      cur.error = "";
      redraw();
    }).catch(function (e) {
      cur.loading = false;
      cur.loaded = true;
      cur.error = (e && e.message) || "Chat is unavailable right now.";
      redraw();
    });
  }

  function sendChatMessage(gid) {
    var cur = st.gameChat[gid];
    var inp = global.document && global.document.getElementById("cgChatInput");
    if (!cur || !inp || cur.busy) return;
    var text = String(inp.value || "").trim();
    if (!text) return;
    if (!signedIn()) { notify(S.session ? "Choose a username first." : "Sign in to chat."); return; }
    cur.busy = true;
    cur.text = text;
    redraw();
    clientRpc("post_message", { p_game_id: gid, p_body: text }).then(function () {
      cur.busy = false;
      cur.text = "";
      loadGameChat(gid, true);
    }).catch(function (e) {
      cur.busy = false;
      notify((e && e.message) || "Could not send message.");
      redraw();
    });
  }

  function deleteChatMessage(gid, msgId) {
    var cur = st.gameChat[gid];
    if (!cur) return;
    cur.ask = "";
    clientRpc("delete_message", { p_id: msgId }).then(function () {
      loadGameChat(gid, true);
    }).catch(function (e) {
      notify((e && e.message) || "Could not remove message.");
      redraw();
    });
  }

  function redraw() {
    if (S.tab === "games" && !S.route && (!global.RussdexGames || !global.RussdexGames.page())) {
      kit.render();
    }
  }

  // ----- Filtering & Grouping -----
  function buildDateOptions(gamesList, todayKey) {
    var counts = {};
    gamesList.forEach(function (g) {
      var d = etDayKey(g.start_utc);
      if (d) counts[d] = (counts[d] || 0) + 1;
    });
    var yest = shiftEtDay(todayKey, -1);
    var tom = shiftEtDay(todayKey, 1);
    var primary = [yest, todayKey, tom];
    var future = Object.keys(counts).filter(function (d) { return d > tom; }).sort().slice(0, 4);
    var past = Object.keys(counts).filter(function (d) { return d < yest; }).sort().reverse().slice(0, 3);
    var ordered = primary.concat(future, past);
    return ordered.map(function (d) {
      return { key: d, label: fmtDateChip(d, todayKey), count: counts[d] || 0 };
    });
  }

  function resolveActiveDate(dates, todayKey) {
    if (st.date !== "auto") return st.date;
    var todayOpt = dates.filter(function (d) { return d.key === todayKey && d.count > 0; })[0];
    if (todayOpt) return todayKey;
    var firstWithGames = dates.filter(function (d) { return d.count > 0; })[0];
    return firstWithGames ? firstWithGames.key : todayKey;
  }

  function matchesQuery(g, q) {
    if (!q) return true;
    var hay = [
      g.sport, sportLabel(g.sport),
      g.away && g.away.abbr, g.away && g.away.name, g.away && g.away.short,
      g.home && g.home.abbr, g.home && g.home.name, g.home && g.home.short,
      g.note
    ].join(" ").toLowerCase();
    return hay.indexOf(q) >= 0;
  }

  function filterGames(gamesList, activeDate, mySet) {
    var q = String(st.query || "").trim().toLowerCase();
    return gamesList.filter(function (g) {
      if (!g || !g.away || !g.home) return false;
      if (activeDate !== "all" && etDayKey(g.start_utc) !== activeDate) return false;
      if (st.sport !== "all" && String(g.sport || "").toLowerCase() !== st.sport) return false;
      if (st.mineOnly && !mySet[gameKey(g)]) return false;
      if (!matchesQuery(g, q)) return false;
      return true;
    });
  }

  function groupGames(list) {
    var live = [], upcoming = [], finalList = [];
    list.forEach(function (g) {
      var ph = gamePhase(g);
      if (ph === "live") live.push(g);
      else if (ph === "final") finalList.push(g);
      else upcoming.push(g);
    });
    live.sort(function (a, b) { return String(a.start_utc || "").localeCompare(String(b.start_utc || "")); });
    upcoming.sort(function (a, b) { return String(a.start_utc || "").localeCompare(String(b.start_utc || "")); });
    finalList.sort(function (a, b) { return String(b.start_utc || "").localeCompare(String(a.start_utc || "")); });
    return { live: live, upcoming: upcoming, final: finalList };
  }

  // ----- Split Bar HTML -----
  function splitBarHtml(g, market, compact) {
    var gid = gameKey(g);
    var sp = splitFor(gid);
    var ms = sp && sp[market];
    var total = ms ? Number(ms.total) || 0 : 0;
    if (!ms || total < MIN_SPLIT_PICKS) {
      var msg = total > 0 && !compact
        ? "Not enough picks yet (" + total + " of " + MIN_SPLIT_PICKS + " needed)"
        : "Not enough picks yet";
      return '<div class="cg-split empty"><span class="muted small">' + esc(msg) + "</span></div>";
    }
    var sides = ms.sides || {};
    var keys = Object.keys(sides).sort(function (a, b) { return (sides[b] || 0) - (sides[a] || 0) || a.localeCompare(b); });
    var aKey = keys[0], bKey = keys[1];
    var aPct = Math.round(100 * (sides[aKey] || 0) / total);
    var bPct = bKey ? Math.max(0, 100 - aPct) : 0;
    var us = unitSplitFor(gid, market, keys);
    if (us) {
      if (compact) {
        return '<div class="cg-split has-units" aria-label="Community picks and units split">' +
          '<div class="cg-split-labels">' +
            '<span class="cg-split-a"><b>' + esc(sideLabel(aKey)) + '</b> <small>Picks ' + aPct + '% / Units ' + us.aPct + '%</small></span>' +
            (bKey ? '<span class="cg-split-b"><small>' + bPct + '% / ' + us.bPct + '%</small> <b>' + esc(sideLabel(bKey)) + '</b></span>' : "") +
          "</div>" +
          '<div class="cg-split-bars">' +
            '<div class="cg-split-track" role="img" aria-label="' + esc("Picks: " + sideLabel(aKey) + " " + aPct + "%" + (bKey ? ", " + sideLabel(bKey) + " " + bPct + "%" : "")) + '">' +
              '<i class="a" style="width:' + aPct + '%"></i>' +
              (bKey ? '<i class="b" style="width:' + bPct + '%"></i>' : "") +
            "</div>" +
            '<div class="cg-split-track units" role="img" aria-label="' + esc("Units: " + sideLabel(aKey) + " " + us.aPct + "%" + (bKey ? ", " + sideLabel(bKey) + " " + us.bPct + "%" : "")) + '">' +
              '<i class="a" style="width:' + us.aPct + '%"></i>' +
              (bKey ? '<i class="b" style="width:' + us.bPct + '%"></i>' : "") +
            "</div>" +
          "</div>" +
        "</div>";
      }
      return '<div class="cg-split has-units" aria-label="Community picks and units split">' +
        '<div class="cg-split-sub">' +
          '<div class="cg-split-labels">' +
            '<span class="cg-split-a"><em class="cg-split-kind">Picks</em> <b>' + aPct + "%</b> " + esc(sideLabel(aKey)) + " <small>(" + sides[aKey] + ")</small></span>" +
            (bKey ? '<span class="cg-split-b"><small>(' + sides[bKey] + ") </small>" + esc(sideLabel(bKey)) + " <b>" + bPct + "%</b></span>" : "") +
          "</div>" +
          '<div class="cg-split-track" role="img" aria-label="' + esc("Picks: " + sideLabel(aKey) + " " + aPct + "%" + (bKey ? ", " + sideLabel(bKey) + " " + bPct + "%" : "")) + '">' +
            '<i class="a" style="width:' + aPct + '%"></i>' +
            (bKey ? '<i class="b" style="width:' + bPct + '%"></i>' : "") +
          "</div>" +
        "</div>" +
        '<div class="cg-split-sub">' +
          '<div class="cg-split-labels">' +
            '<span class="cg-split-a"><em class="cg-split-kind">Units</em> <b>' + us.aPct + "%</b> " + esc(sideLabel(aKey)) + " <small>(" + esc(fmtDec(us.aUnits)) + "u)</small></span>" +
            (bKey ? '<span class="cg-split-b"><small>(' + esc(fmtDec(us.bUnits)) + "u) </small>" + esc(sideLabel(bKey)) + " <b>" + us.bPct + "%</b></span>" : "") +
          "</div>" +
          '<div class="cg-split-track units" role="img" aria-label="' + esc("Units: " + sideLabel(aKey) + " " + us.aPct + "%" + (bKey ? ", " + sideLabel(bKey) + " " + us.bPct + "%" : "")) + '">' +
            '<i class="a" style="width:' + us.aPct + '%"></i>' +
            (bKey ? '<i class="b" style="width:' + us.bPct + '%"></i>' : "") +
          "</div>" +
        "</div>" +
      "</div>";
    }
    return '<div class="cg-split" aria-label="Community pick split">' +
      '<div class="cg-split-labels">' +
        '<span class="cg-split-a"><b>' + aPct + "%</b> " + esc(sideLabel(aKey)) + (compact ? "" : " <small>(" + sides[aKey] + ")</small>") + "</span>" +
        (bKey ? '<span class="cg-split-b">' + (compact ? "" : "<small>(" + sides[bKey] + ")</small> ") + esc(sideLabel(bKey)) + " <b>" + bPct + "%</b></span>" : "") +
      "</div>" +
      '<div class="cg-split-track" role="img" aria-label="' + esc(sideLabel(aKey) + " " + aPct + "%" + (bKey ? ", " + sideLabel(bKey) + " " + bPct + "%" : "")) + '">' +
        '<i class="a" style="width:' + aPct + '%"></i>' +
        (bKey ? '<i class="b" style="width:' + bPct + '%"></i>' : "") +
      "</div>" +
    "</div>";
  }

  // ----- Game Card HTML -----
  function teamRowHtml(g, sideObj, scoreVal, lineText, isWinner) {
    var sport = String(g.sport || "").toLowerCase();
    var abbr = sideObj.abbr || "";
    var name = sideObj.short || sideObj.name || abbr;
    var recBits = [];
    if (sideObj.rank) recBits.push("#" + sideObj.rank);
    if (sideObj.record) recBits.push(sideObj.record);
    return '<div class="cg-team-row' + (isWinner ? " win" : "") + '">' +
      '<button type="button" class="cg-team-btn" data-cg-team="1" data-s="' + esc(sport) + '" data-a="' + esc(abbr) + '">' +
        teamLogoHtml(sport, abbr) +
        '<span class="cg-team-text"><b>' + esc(name) + "</b>" +
        (recBits.length ? '<small class="cg-rec">' + esc(recBits.join(" \u00b7 ")) + "</small>" : "") +
        "</span>" +
      "</button>" +
      '<span class="cg-team-right">' +
        (scoreVal != null ? '<strong class="cg-score">' + esc(scoreVal) + "</strong>" : '<span class="cg-line">' + esc(lineText || "\u2014") + "</span>") +
      "</span>" +
    "</div>";
  }

  function gameCardHtml(g, mySet) {
    var gid = gameKey(g);
    var phase = gamePhase(g);
    var score = gameScore(g);
    var pickCount = totalPicksFor(gid);
    var isMine = !!mySet[gid];
    var mkt = primaryMarketFor(g);
    var rx = russdexSide(g, mkt);
    var mv = lineMovementInfo(g);
    var spreadTxt = consensusSpreadText(g);
    var totalTxt = consensusTotalText(g);
    var mlTxt = consensusMlText(g);
    var awayRight = spreadTxt || mlTxt || "";
    var homeRight = totalTxt || (spreadTxt ? mlTxt : "") || "";
    var awayWin = phase === "final" && score && score.away > score.home;
    var homeWin = phase === "final" && score && score.home > score.away;

    var statusHtml = phase === "live"
      ? '<span class="cg-status live"><i class="cg-live-dot" aria-hidden="true"></i>' + esc((score && score.clock) || "Live") + "</span>"
      : phase === "final"
        ? '<span class="cg-status final">' + esc((score && score.clock) || "Final") + "</span>"
        : '<span class="cg-status">' + esc(fmtStartEt(g.start_utc)) + "</span>";

    var rlm = reverseLineMoveInfo(g, mkt);
    var folPicks = followingPicksForGame(gid);
    var folStripHtml = "";
    if (folPicks.length) {
      var seenU = {};
      var folUsers = [];
      folPicks.forEach(function (p) {
        if (p && p.user_id && !seenU[p.user_id]) { seenU[p.user_id] = true; folUsers.push(p); }
      });
      var avHtml = folUsers.slice(0, 3).map(function (u) { return kit.avatar(u, "sm"); }).join("");
      var folLabel = folUsers.length === 1
        ? esc(folUsers[0].username) + " picked"
        : folUsers.length + " following";
      var folTitle = folUsers.map(function (u) { return u.username; }).join(", ");
      folStripHtml = '<div class="cg-fol-strip" title="' + esc("People you follow: " + folTitle) + '">' +
        '<span class="cg-fol-avatars">' + avHtml + "</span>" +
        '<span class="cg-fol-label">' + folLabel + "</span>" +
      "</div>";
    }

    var metaPills = [];
    if (rx) metaPills.push('<span class="cg-chip rx">Russdex: <b>' + esc(sideLabel(rx)) + "</b></span>");
    if (mv && mv.badge) metaPills.push('<span class="cg-chip mv">' + esc(mv.badge) + "</span>");
    if (rlm) metaPills.push('<span class="cg-chip rlm" title="' + esc(rlm.detail) + '">' + esc(rlm.label) + "</span>");

    return '<article class="cg-card ' + phase + '" data-cg-card="' + esc(gid) + '">' +
      '<div class="cg-card-head">' +
        '<span class="cg-league">' + sportLogoHtml(g.sport, g) + "<span>" + esc(sportLabel(g.sport)) + "</span></span>" +
        '<span class="cg-head-right">' +
          (isMine ? '<span class="cg-mine-tag">My pick</span>' : "") +
          (pickCount > 0 ? '<span class="cg-pick-cnt">' + pickCount + (pickCount === 1 ? " pick" : " picks") + "</span>" : "") +
          statusHtml +
        "</span>" +
      "</div>" +
      '<div class="cg-card-body" data-cg-act="open-game" data-gid="' + esc(gid) + '" role="button" tabindex="0" aria-label="Open ' + esc((g.away.short || g.away.abbr) + " at " + (g.home.short || g.home.abbr)) + '">' +
        teamRowHtml(g, g.away, score ? score.away : null, awayRight, awayWin) +
        teamRowHtml(g, g.home, score ? score.home : null, homeRight, homeWin) +
      "</div>" +
      '<div class="cg-pulse">' +
        splitBarHtml(g, mkt, true) +
        (metaPills.length ? '<div class="cg-meta-pills">' + metaPills.join("") + "</div>" : "") +
        folStripHtml +
      "</div>" +
      '<div class="cg-card-foot">' +
        '<button type="button" class="cg-foot-btn primary" data-cg-act="open-game" data-gid="' + esc(gid) + '">Game hub</button>' +
        (canMakePregamePick(g, phase) ? '<button type="button" class="cg-foot-btn" data-cg-act="make-pick" data-gid="' + esc(gid) + '">+ Pick</button>' : "") +
        '<button type="button" class="cg-foot-btn" data-cg-act="open-chat" data-gid="' + esc(gid) + '">Chat</button>' +
      "</div>" +
    "</article>";
  }

  // ----- Board HTML -----
  function boardHtml() {
    var gamesList = allSourceGames();
    var todayKey = etDayKey(new Date().toISOString());
    var dates = buildDateOptions(gamesList, todayKey);
    var activeDate = resolveActiveDate(dates, todayKey);
    var mySet = myPickedGameSet();
    var myCount = Object.keys(mySet).filter(function (id) {
      return gamesList.some(function (g) { return gameKey(g) === id; });
    }).length;

    // Sports present in the active date (or all games if All dates)
    var sportCounts = {};
    gamesList.forEach(function (g) {
      if (!g || !g.sport) return;
      if (activeDate !== "all" && etDayKey(g.start_utc) !== activeDate) return;
      var sk = String(g.sport).toLowerCase();
      sportCounts[sk] = (sportCounts[sk] || 0) + 1;
    });
    var sports = SPORT_ORDER.filter(function (s) { return sportCounts[s] > 0; });
    Object.keys(sportCounts).forEach(function (s) { if (sports.indexOf(s) < 0) sports.push(s); });
    if (st.sport !== "all" && sports.indexOf(st.sport) < 0) st.sport = "all";

    var filtered = filterGames(gamesList, activeDate, mySet);
    var groups = groupGames(filtered);

    // Queue split lookups for visible games
    var visibleIds = groups.live.concat(groups.upcoming, groups.final).slice(0, 40).map(gameKey);
    if (visibleIds.length) loadSplitsFor(visibleIds);
    loadMyCommunityGames();
    loadFollowingFeed();
    loadLeadersOnce();

    // Compact Clubhouse quick strip (keeps Pick'em, Streak, Groups, Rivals 1 tap away)
    var clubStrip = '<div class="cg-club-strip" role="navigation" aria-label="Clubhouse games">' +
      '<button type="button" class="cg-club-pill" data-comm-act="club-go" data-k="games/pickem">Pick\'em</button>' +
      '<button type="button" class="cg-club-pill" data-comm-act="club-go" data-k="games/streak">Streak</button>' +
      '<button type="button" class="cg-club-pill" data-comm-act="club-go" data-k="games/groups">Groups</button>' +
      '<button type="button" class="cg-club-pill" data-comm-act="club-go" data-k="games/rivals">Rivals</button>' +
    "</div>";

    // Sticky Date Strip + Sport Chips + Search + My Games
    var dateHtml = '<div class="cg-dates" role="group" aria-label="Game date">' +
      dates.map(function (d) {
        var on = activeDate === d.key;
        return '<button type="button" class="cg-date-chip' + (on ? " active" : "") + '" data-cg-act="date" data-k="' + esc(d.key) + '" aria-pressed="' + on + '">' +
          '<span>' + esc(d.label) + "</span>" +
          (d.count ? "<small>" + d.count + "</small>" : "") +
        "</button>";
      }).join("") +
      '<button type="button" class="cg-date-chip' + (activeDate === "all" ? " active" : "") + '" data-cg-act="date" data-k="all" aria-pressed="' + (activeDate === "all") + '"><span>All</span><small>' + gamesList.length + "</small></button>" +
    "</div>";

    var sportHtml = '<div class="cg-sports" role="group" aria-label="Sport filter">' +
      '<button type="button" class="cg-sport-chip' + (st.sport === "all" ? " active" : "") + '" data-cg-act="sport" data-k="all" aria-pressed="' + (st.sport === "all") + '">All</button>' +
      sports.map(function (s) {
        var on = st.sport === s;
        return '<button type="button" class="cg-sport-chip' + (on ? " active" : "") + '" data-cg-act="sport" data-k="' + esc(s) + '" aria-pressed="' + on + '">' +
          sportLogoHtml(s) + "<span>" + esc(sportLabel(s)) + "</span>" +
        "</button>";
      }).join("") +
    "</div>";

    var toolsHtml = '<div class="cg-tools">' +
      '<div class="cg-search-wrap">' +
        '<svg class="cg-search-ico" viewBox="0 0 24 24" aria-hidden="true"><circle cx="11" cy="11" r="7"/><path d="M20 20l-3.8-3.8"/></svg>' +
        '<input id="cgSearch" class="cg-search" type="search" value="' + esc(st.query) + '" placeholder="Search team or matchup\u2026" aria-label="Search games by team name" autocomplete="off">' +
        (st.query ? '<button type="button" class="cg-search-clear" data-cg-act="clear-search" aria-label="Clear search">\u2715</button>' : "") +
      "</div>" +
      '<button type="button" class="cg-my-btn' + (st.mineOnly ? " active" : "") + '" data-cg-act="toggle-mine" aria-pressed="' + st.mineOnly + '">My games' + (myCount ? " <small>" + myCount + "</small>" : "") + "</button>" +
    "</div>";

    var sections = "";
    function addSection(title, list, cls) {
      if (!list.length) return;
      sections += '<section class="cg-group ' + cls + '" aria-label="' + esc(title) + ' games">' +
        '<h3 class="cg-group-head">' + (cls === "live" ? '<i class="cg-live-dot" aria-hidden="true"></i>' : "") + esc(title) + ' <small>' + list.length + "</small></h3>" +
        '<div class="cg-grid">' + list.map(function (g) { return gameCardHtml(g, mySet); }).join("") + "</div>" +
      "</section>";
    }
    addSection("Live", groups.live, "live");
    addSection("Upcoming", groups.upcoming, "upcoming");
    addSection("Final", groups.final, "final");

    if (!sections) {
      var emptyMsg = st.mineOnly
        ? "You haven\u2019t picked any games matching these filters yet."
        : st.query
          ? 'No games matching "' + st.query + '".'
          : "No games scheduled for this view.";
      sections = '<section class="card comm-empty cg-empty"><p>' + esc(emptyMsg) + "</p>" +
        '<p class="muted small"><button type="button" class="text-link small" data-cg-act="reset-filters">Show all games</button></p></section>';
    }

    return '<div class="cg-board">' +
      clubStrip +
      '<div class="cg-sticky">' + dateHtml + sportHtml + toolsHtml + "</div>" +
      sections +
    "</div>";
  }

  // ----- Rich Community Game View -----
  function extractPlayers(g) {
    var out = [], seen = {};
    var sport = String(g.sport || "").toLowerCase();
    function add(name, team, role) {
      if (!name || seen[name.toLowerCase()]) return;
      seen[name.toLowerCase()] = true;
      out.push({ name: String(name), team: String(team || ""), role: String(role || ""), sport: sport });
    }
    var ir = g.injury_report;
    if (ir && typeof ir === "object") {
      ["away", "home"].forEach(function (side) {
        var list = Array.isArray(ir[side]) ? ir[side] : (ir[side] && Array.isArray(ir[side].players) ? ir[side].players : []);
        var teamAbbr = g[side] && g[side].abbr;
        list.forEach(function (p) {
          if (p && (p.player || p.name)) add(p.player || p.name, p.team || teamAbbr, p.status || p.designation || "");
        });
      });
    }
    if (Array.isArray(g.scenarios)) {
      g.scenarios.forEach(function (s) {
        if (s && s.player) add(s.player, s.team || "", s.status || "");
      });
    }
    return out.slice(0, 8);
  }

  function rankPickItems(items) {
    return items.slice().sort(function (a, b) {
      var la = st.leaders[a.user_id], lb = st.leaders[b.user_id];
      var ua = la ? Number(la.net_units || 0) : -9999;
      var ub = lb ? Number(lb.net_units || 0) : -9999;
      if (ub !== ua) return ub - ua;
      var sa = streakOf(a.user_id), sb = streakOf(b.user_id);
      if (sb !== sa) return sb - sa;
      var ea = Number(a.likes || 0) + Number(a.tails || 0);
      var eb = Number(b.likes || 0) + Number(b.tails || 0);
      if (eb !== ea) return eb - ea;
      if (Number(b.likes || 0) !== Number(a.likes || 0)) return Number(b.likes || 0) - Number(a.likes || 0);
      return String(b.created_at || "").localeCompare(String(a.created_at || ""));
    });
  }

  function detailHtml() {
    var gid = st.selectedId;
    var gamesList = allSourceGames();
    var g = null;
    for (var i = 0; i < gamesList.length; i++) if (gameKey(gamesList[i]) === gid) { g = gamesList[i]; break; }
    if (!g) {
      return '<div class="cg-detail"><div class="cg-detail-nav"><button type="button" class="text-link" data-cg-act="back">\u2190 Back to Games</button></div><section class="card comm-empty"><p>Game not found in the current slate.</p></section></div>';
    }

    var phase = gamePhase(g);
    var score = gameScore(g);
    var mySet = myPickedGameSet();
    var isMine = !!mySet[gid];
    var sport = String(g.sport || "").toLowerCase();
    var availMarkets = ["spread", "total", "moneyline"].filter(function (k) { return marketOf(g, k) && !(k === "total" && sport === "ufc"); });
    var curMarket = primaryMarketFor(g);
    var rx = russdexSide(g, curMarket);
    var mv = lineMovementInfo(g);
    var players = extractPlayers(g);

    var picksState = st.gamePicks[gid] || { loading: true, error: "", items: [], loaded: false };
    var chatState = st.gameChat[gid] || { loading: true, error: "", data: null, text: "", busy: false, ask: "" };

    // Top bar
    var navHtml = '<div class="cg-detail-nav">' +
      '<button type="button" class="cg-back-btn" data-cg-act="back">\u2190 Games</button>' +
      '<button type="button" class="text-link small" data-comm-act="open-game" data-gid="' + esc(gid) + '">Full Russdex analysis \u2192</button>' +
    "</div>";

    // Scoreboard card
    var statusBadge = phase === "live"
      ? '<span class="cg-status live"><i class="cg-live-dot" aria-hidden="true"></i>' + esc((score && score.clock) || "Live") + "</span>"
      : phase === "final"
        ? '<span class="cg-status final">' + esc((score && score.clock) || "Final") + "</span>"
        : '<span class="cg-status">' + esc(fmtDayTimeEt(g.start_utc)) + "</span>";

    var scoreboardHtml = '<section class="card cg-hero">' +
      '<div class="cg-hero-meta">' +
        '<span class="cg-league">' + sportLogoHtml(g.sport, g) + "<span>" + esc(sportLabel(g.sport)) + "</span></span>" +
        statusBadge +
      "</div>" +
      '<div class="cg-matchup-grid">' +
        '<button type="button" class="cg-hero-team" data-cg-team="1" data-s="' + esc(sport) + '" data-a="' + esc(g.away.abbr) + '">' +
          teamLogoHtml(sport, g.away.abbr) +
          '<b>' + esc(g.away.short || g.away.name || g.away.abbr) + "</b>" +
          (g.away.rank || g.away.record ? '<small>' + esc((g.away.rank ? "#" + g.away.rank + " \u00b7 " : "") + (g.away.record || "")) + "</small>" : "") +
          (score ? '<strong class="cg-hero-score' + (phase === "final" && score.away > score.home ? " win" : "") + '">' + esc(score.away) + "</strong>" : "") +
        "</button>" +
        '<div class="cg-hero-mid">' +
          '<span class="cg-at">@</span>' +
          (consensusSpreadText(g) ? '<small class="cg-mid-line">' + esc(consensusSpreadText(g)) + "</small>" : "") +
          (consensusTotalText(g) ? '<small class="cg-mid-line">' + esc(consensusTotalText(g)) + "</small>" : "") +
        "</div>" +
        '<button type="button" class="cg-hero-team" data-cg-team="1" data-s="' + esc(sport) + '" data-a="' + esc(g.home.abbr) + '">' +
          teamLogoHtml(sport, g.home.abbr) +
          '<b>' + esc(g.home.short || g.home.name || g.home.abbr) + "</b>" +
          (g.home.rank || g.home.record ? '<small>' + esc((g.home.rank ? "#" + g.home.rank + " \u00b7 " : "") + (g.home.record || "")) + "</small>" : "") +
          (score ? '<strong class="cg-hero-score' + (phase === "final" && score.home > score.away ? " win" : "") + '">' + esc(score.home) + "</strong>" : "") +
        "</button>" +
      "</div>" +
      '<div class="cg-hero-actions">' +
        (canMakePregamePick(g, phase)
          ? '<button type="button" class="btn primary cg-make-pick" data-cg-act="make-pick" data-gid="' + esc(gid) + '">+ Make a pick</button>'
          : '<span class="muted small">' + (phase === "live" ? "Game in progress \u2014 pregame picks locked" : "Final \u2014 picks graded") + "</span>") +
        (isMine ? '<span class="cg-mine-tag">You picked this game</span>' : "") +
      "</div>" +
    "</section>";

    // Market, Community Split & Line Movement Card
    var marketTabsHtml = availMarkets.length > 1
      ? '<div class="seg cg-mkt-tabs" role="group" aria-label="Market">' + availMarkets.map(function (m) {
          var lbl = m === "moneyline" ? "Moneyline" : m === "spread" ? "Spread" : "Total";
          return '<button type="button" class="' + (m === curMarket ? "active" : "") + '" data-cg-act="market" data-gid="' + esc(gid) + '" data-k="' + esc(m) + '" aria-pressed="' + (m === curMarket) + '">' + esc(lbl) + "</button>";
        }).join("") + "</div>"
      : "";

    var rxProj = russdexProjText(g, curMarket);
    var booksTxt = curMarket === "total" ? (consensusTotalText(g) || "\u2014")
      : curMarket === "moneyline" ? (consensusMlText(g) || "\u2014")
      : (consensusSpreadText(g) || "\u2014");
    var booksDisagree = false;
    if (curMarket === "moneyline" && rx) {
      var mlM = marketOf(g, "moneyline");
      var mlC = mlM && mlM.consensus;
      if (mlC && toNum(mlC.fair_prob_a) != null && toNum(mlC.fair_prob_b) != null && mlC.fair_prob_a !== mlC.fair_prob_b) {
        var mlL = mlM.side_labels || { a: g.away.abbr, b: g.home.abbr };
        var bkFav = mlC.fair_prob_a > mlC.fair_prob_b ? (mlL.a || g.away.abbr) : (mlL.b || g.home.abbr);
        if (sideLabel(bkFav).toLowerCase() !== sideLabel(rx).toLowerCase()) booksDisagree = true;
      }
    }
    var crowdDisagree = false;
    if (rx) {
      var spCur = splitFor(gid);
      var msCur = spCur && spCur[curMarket];
      if (msCur && Number(msCur.total) >= MIN_SPLIT_PICKS && msCur.sides) {
        var sKeys = Object.keys(msCur.sides).sort(function (a, b) { return (msCur.sides[b] || 0) - (msCur.sides[a] || 0) || a.localeCompare(b); });
        if (sKeys.length && (sKeys.length === 1 || msCur.sides[sKeys[0]] > msCur.sides[sKeys[1]])) {
          if (sideLabel(sKeys[0]).toLowerCase() !== sideLabel(rx).toLowerCase()) crowdDisagree = true;
        }
      }
    }

    var movementHtml = "";
    if (mv) {
      var rows = [];
      if (mv.spread) {
        rows.push('<div class="cg-mv-row"><span>Spread</span><b>' + esc(fmtSigned(mv.spread.open)) + ' \u2192 ' + esc(fmtSigned(mv.spread.now)) + '</b><small>(' + esc(fmtSigned(mv.spread.delta)) + ')</small></div>');
      }
      if (mv.total) {
        rows.push('<div class="cg-mv-row"><span>Total</span><b>' + esc(fmtDec(mv.total.open)) + ' \u2192 ' + esc(fmtDec(mv.total.now)) + '</b><small>(' + esc(fmtSigned(mv.total.delta)) + ')</small></div>');
      }
      movementHtml = '<div class="cg-movement"><h4>Line movement</h4>' + rows.join("") + "</div>";
    }

    var detailRlm = reverseLineMoveInfo(g, curMarket);
    var detailRlmHtml = detailRlm
      ? '<div class="cg-rlm-row"><span class="cg-chip rlm">' + esc(detailRlm.label) + '</span><small class="muted">' + esc(detailRlm.detail) + "</small></div>"
      : "";

    var marketCardHtml = '<section class="card cg-panel">' +
      '<div class="cg-panel-head"><h3>Community split &amp; Russdex</h3>' +
        (crowdDisagree ? '<span class="cg-differs" title="Community lean differs from Russdex">Differs</span>' : "") +
        (totalPicksFor(gid) ? '<span class="cg-pick-cnt">' + totalPicksFor(gid) + ' total</span>' : "") + "</div>" +
      marketTabsHtml +
      splitBarHtml(g, curMarket, false) +
      detailRlmHtml +
      '<div class="cg-rx-row">' +
        '<div><small>Russdex side</small><b>' + esc(rx ? sideLabel(rx) : "\u2014") + "</b></div>" +
        '<div><small>Books</small><b' + (booksDisagree ? ' class="cg-disagree" title="Books favor the other side"' : "") + '>' + esc(booksTxt) + "</b></div>" +
        '<div><small>Russdex proj</small><b' + (rxProj ? "" : ' class="muted"') + '>' + esc(rxProj || "No Russdex number for this market") + "</b></div>" +
      "</div>" +
      movementHtml +
    "</section>";

    // Tappable Players strip (if any players exist on game object)
    var playersHtml = "";
    if (players.length) {
      playersHtml = '<section class="card cg-panel cg-players-panel"><h3>Players to watch</h3><div class="cg-player-chips">' +
        players.map(function (pl) {
          return '<button type="button" class="cg-player-chip" data-cg-player="1" data-s="' + esc(pl.sport) + '" data-t="' + esc(pl.team) + '" data-n="' + esc(pl.name) + '">' +
            '<b>' + esc(pl.name) + "</b>" +
            (pl.team || pl.role ? "<small>" + esc([pl.team, pl.role].filter(Boolean).join(" \u00b7 ")) + "</small>" : "") +
          "</button>";
        }).join("") +
      "</div></section>";
    }

    function pickRowHtml(p, extraCls) {
      var ldr = st.leaders[p.user_id];
      var stRun = streakOf(p.user_id);
      var recBadge = ldr ? '<span class="cg-rank-pill">#' + ldr.rank + " · " + esc(ldr.wins + "-" + ldr.losses) + " (" + esc(kit.fmtUnits(Number(ldr.net_units || 0))) + ")</span>" : "";
      var statusCls = p.status === "won" ? "up" : p.status === "lost" ? "down" : "";
      var pickText = kit.fmtLine(p.market, p.side, p.line) + " (" + kit.fmtPrice(p.price) + ")";
      return '<li class="cg-pick-item' + (extraCls ? " " + extraCls : "") + '">' +
        '<div class="cg-pick-top">' +
          '<button type="button" class="comm-user-btn" data-comm-act="filter-user" data-u="' + esc(p.username) + '">' +
            kit.avatar(p, "sm") + "<b>" + esc(p.username) + "</b>" + flameHtml(stRun) +
          "</button>" +
          recBadge +
        "</div>" +
        '<div class="cg-pick-main">' +
          '<span class="cg-pick-side ' + statusCls + '"><b>' + esc(pickText) + "</b>" +
            (p.book ? '<small class="muted"> · ' + esc(p.book) + "</small>" : "") +
          "</span>" +
          '<span class="cg-pick-meta">' +
            (p.units != null ? esc(Number(p.units) + "u") : "") +
            (Number(p.tails) > 0 ? " · " + Number(p.tails) + " tail" + (Number(p.tails) === 1 ? "" : "s") : "") +
            (typeof kit.likeButtonHtml === "function" ? kit.likeButtonHtml(p) : "") +
          "</span>" +
        "</div>" +
        (typeof kit.hitBarHtml === "function" ? kit.hitBarHtml(p, true) : "") +
        (p.note ? '<p class="cg-pick-note">' + esc(p.note) + "</p>" : "") +
      "</li>";
    }

    // People you follow on this game (hidden quietly if signed out or no matching picks)
    var followingPicks = followingPicksForGame(gid);
    var followingCardHtml = followingPicks.length
      ? '<section class="card cg-panel cg-following-panel">' +
          '<div class="cg-panel-head"><h3>People you follow</h3><small class="muted">' + followingPicks.length + (followingPicks.length === 1 ? " pick" : " picks") + "</small></div>" +
          '<ul class="cg-picks-list">' + followingPicks.map(function (p) { return pickRowHtml(p, "fol"); }).join("") + "</ul>" +
        "</section>"
      : "";

    // Top Community Picks for this game
    var picksBody = "";
    if (picksState.loading && !picksState.items.length) {
      picksBody = '<p class="loading">Loading community picks\u2026</p>';
    } else if (picksState.error) {
      picksBody = '<p class="err">' + esc(picksState.error) + ' <button type="button" class="text-link small" data-cg-act="retry-picks" data-gid="' + esc(gid) + '">Try again</button></p>';
    } else if (!picksState.items.length) {
      picksBody = '<p class="muted small">No community picks on this game yet.' + (phase === "upcoming" ? " Be the first to post one." : "") + "</p>";
    } else {
      var ranked = rankPickItems(picksState.items);
      picksBody = '<ul class="cg-picks-list">' + ranked.map(function (p) { return pickRowHtml(p, ""); }).join("") + "</ul>";
    }

    var picksCardHtml = '<section class="card cg-panel">' +
      '<div class="cg-panel-head"><h3>Top community picks</h3>' + (picksState.items.length ? '<small class="muted">' + picksState.items.length + (picksState.items.length === 1 ? " pick" : " picks") + "</small>" : "") + "</div>" +
      picksBody +
    "</section>";

    // Per-Game Chat Thread
    var chatBody = "";
    var cd = chatState.data;
    if (chatState.loading && !cd) {
      chatBody = '<p class="loading">Loading game chat\u2026</p>';
    } else if (chatState.error) {
      chatBody = '<p class="err">' + esc(chatState.error) + ' <button type="button" class="text-link small" data-cg-act="retry-chat" data-gid="' + esc(gid) + '">Try again</button></p>';
    } else if (!cd) {
      chatBody = '<p class="muted small">Game chat opens on game day.</p>';
    } else {
      var msgs = Array.isArray(cd.messages) ? cd.messages : [];
      var msgHtml = msgs.length
        ? '<div class="cg-chat-msgs" id="cgChatMsgs" aria-live="polite">' + msgs.map(function (m) {
            var own = myUid() && m.user_id === myUid();
            var canDel = own || (kit.canModerate && kit.canModerate());
            var acts = "";
            if (canDel) {
              acts += '<button type="button" data-cg-act="' + (chatState.ask === m.id ? "del-msg" : "ask-msg") + '" data-gid="' + esc(gid) + '" data-mid="' + esc(m.id) + '">' + (chatState.ask === m.id ? "Tap to confirm" : own ? "Delete" : "Remove") + "</button>";
            }
            if (!own && signedIn()) {
              acts += '<button type="button" data-comm-act="open-report" data-rtype="message" data-rid="' + esc(m.id) + '" data-rlabel="' + esc(m.username + ": " + m.body) + '">Report</button>';
            }
            return '<div class="gm-msg' + (own ? " own" : "") + '">' +
              kit.avatar(m, "sm") +
              '<div><p><button type="button" class="cg-chat-user" data-comm-act="filter-user" data-u="' + esc(m.username) + '"><b>' + esc(m.username) + "</b></button>" +
                (m.badge && kit.badgeIcon ? kit.badgeIcon(m.badge, 3, 1, "sm") : "") +
                ' <small>' + esc(kit.fmtRelTime(m.at)) + "</small></p>" +
                "<p>" + esc(m.body) + "</p>" +
                (acts ? '<p class="gm-msg-acts">' + acts + "</p>" : "") +
              "</div></div>";
          }).join("") + "</div>"
        : '<p class="muted small">No messages yet. Start the thread.</p>';

      var composer = "";
      if (!cd.open) {
        composer = '<p class="muted small cg-chat-closed">This chat is closed.</p>';
      } else if (signedIn()) {
        composer = '<form class="gm-say cg-chat-form" data-cg-form="chat" data-gid="' + esc(gid) + '">' +
          '<input id="cgChatInput" type="text" maxlength="240" autocomplete="off" aria-label="Game chat message" placeholder="Say something about this game\u2026" value="' + esc(chatState.text || "") + '">' +
          '<button type="submit" class="btn primary"' + (chatState.busy ? " disabled" : "") + '>Send</button>' +
        "</form>";
      } else {
        composer = '<div class="cg-chat-signin"><p class="muted small">' + (S.session ? "Choose a username to join the chat." : "Sign in to join the game chat.") + "</p>" +
          (S.session ? "" : '<button type="button" class="btn primary" data-comm-act="google-signin">Continue with Google</button>') + "</div>";
      }
      chatBody = msgHtml + composer;
    }

    var chatCardHtml = '<section class="card cg-panel cg-chat-panel" id="cgChatSection">' +
      '<div class="cg-panel-head"><h3>Game chat</h3>' + (cd && Array.isArray(cd.messages) ? '<small class="muted">' + cd.messages.length + " messages</small>" : "") + "</div>" +
      chatBody +
    "</section>";

    return '<div class="cg-detail">' + navHtml + scoreboardHtml + marketCardHtml + playersHtml + followingCardHtml + picksCardHtml + chatCardHtml + "</div>";
  }

  function openGame(gid, scrollToChat) {
    if (!gid) return;
    st.selectedId = gid;
    st.focusChat = !!scrollToChat;
    loadSplitsFor([gid]);
    loadLeadersOnce();
    loadFollowingFeed();
    loadGamePicks(gid, false);
    loadGameChat(gid, false);
    redraw();
    if (scrollToChat && global.setTimeout) {
      global.setTimeout(function () {
        var el = global.document && global.document.getElementById("cgChatSection");
        if (el && el.scrollIntoView) el.scrollIntoView({ behavior: "smooth", block: "start" });
      }, 60);
    } else if (global.scrollTo) {
      global.scrollTo(0, 0);
    }
  }

  function closeGame() {
    st.selectedId = null;
    st.focusChat = false;
    redraw();
  }

  function html() {
    return st.selectedId ? detailHtml() : boardHtml();
  }

  // ----- Event Delegation -----
  if (global.document && global.document.addEventListener) {
    global.document.addEventListener("click", function (e) {
      var teamBtn = e.target && e.target.closest ? e.target.closest("[data-cg-team]") : null;
      if (teamBtn) {
        e.stopPropagation();
        var h = host();
        if (typeof h.openTeam === "function") h.openTeam(teamBtn.getAttribute("data-s"), teamBtn.getAttribute("data-a"));
        return;
      }
      var playerBtn = e.target && e.target.closest ? e.target.closest("[data-cg-player]") : null;
      if (playerBtn) {
        e.stopPropagation();
        var hp = host();
        if (typeof hp.openPlayer === "function") hp.openPlayer(playerBtn.getAttribute("data-s"), playerBtn.getAttribute("data-t"), playerBtn.getAttribute("data-n"));
        return;
      }
      var t = e.target && e.target.closest ? e.target.closest("[data-cg-act]") : null;
      if (!t) return;
      var act = t.getAttribute("data-cg-act");
      var gid = t.getAttribute("data-gid");
      var k = t.getAttribute("data-k");
      if (act === "date") { st.date = k || "auto"; redraw(); }
      else if (act === "sport") { st.sport = k || "all"; redraw(); }
      else if (act === "toggle-mine") { st.mineOnly = !st.mineOnly; redraw(); }
      else if (act === "clear-search") { st.query = ""; redraw(); }
      else if (act === "reset-filters") { st.date = "all"; st.sport = "all"; st.query = ""; st.mineOnly = false; redraw(); }
      else if (act === "open-game" && gid) { openGame(gid, false); }
      else if (act === "open-chat" && gid) { openGame(gid, true); }
      else if (act === "back") { closeGame(); }
      else if (act === "make-pick" && gid) {
        if (global.RussdexCommunity && typeof global.RussdexCommunity.openPost === "function") {
          global.RussdexCommunity.openPost(gid);
        }
      }
      else if (act === "market" && gid && k) { st.market[gid] = k; redraw(); }
      else if (act === "retry-picks" && gid) { loadGamePicks(gid, true); }
      else if (act === "retry-chat" && gid) { loadGameChat(gid, true); }
      else if (act === "ask-msg" && gid) {
        if (st.gameChat[gid]) { st.gameChat[gid].ask = t.getAttribute("data-mid") || ""; redraw(); }
      }
      else if (act === "del-msg" && gid) { deleteChatMessage(gid, t.getAttribute("data-mid")); }
    });

    global.document.addEventListener("keydown", function (e) {
      if (e.key !== "Enter" && e.key !== " ") return;
      var card = e.target && e.target.closest ? e.target.closest(".cg-card-body[data-cg-act='open-game']") : null;
      if (card) {
        e.preventDefault();
        openGame(card.getAttribute("data-gid"), false);
      }
    });

    global.document.addEventListener("input", function (e) {
      var t = e.target || {};
      if (t.id === "cgSearch") {
        st.query = t.value || "";
        redraw();
        var el = global.document.getElementById("cgSearch");
        if (el) { el.focus(); try { el.setSelectionRange(el.value.length, el.value.length); } catch (err) {} }
      } else if (t.id === "cgChatInput" && st.selectedId && st.gameChat[st.selectedId]) {
        st.gameChat[st.selectedId].text = t.value || "";
      }
    });

    global.document.addEventListener("submit", function (e) {
      var f = e.target && e.target.getAttribute ? e.target : null;
      if (f && f.getAttribute("data-cg-form") === "chat") {
        e.preventDefault();
        sendChatMessage(f.getAttribute("data-gid"));
      }
    });
  }

  global.RussdexCommunityGames = {
    html: html,
    openGame: openGame,
    closeGame: closeGame,
    isDetailOpen: function () { return !!st.selectedId; },
    onShow: function () {
      loadMyCommunityGames();
      loadFollowingFeed();
      loadLeadersOnce();
    },
    _state: st,
    _helpers: {
      etDayKey: etDayKey,
      fmtDateChip: fmtDateChip,
      gamePhase: gamePhase,
      lineMovementInfo: lineMovementInfo,
      russdexSide: russdexSide,
      russdexProjText: russdexProjText,
      filterGames: filterGames,
      groupGames: groupGames,
      rankPickItems: rankPickItems,
      unitSplitFor: unitSplitFor,
      reverseLineMoveInfo: reverseLineMoveInfo,
      followingPicksForGame: followingPicksForGame
    }
  };
})(typeof window !== "undefined" ? window : globalThis);
