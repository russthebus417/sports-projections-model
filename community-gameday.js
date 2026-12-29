// Game-day community features for The Russdex.
// 1. Live sweat strip: while games are live, your open community picks and your saved My Picks show the
//    live score, the clock or period, and whether each pick is winning, losing or pushing right now.
// 2. Community lean row: one slim row on a matchup showing where community picks lean, next to the
//    Russdex side and the books' line.
// Scores come from ESPN's public scoreboard (CORS open to any site), falling back to the live score
// the site already has. Polling runs about every 45 seconds, only while live picks exist and the page is visible.
// No notifications or alerts.
(function (global) {
  "use strict";

  var SUPABASE_URL = "https://fvzbvcfklwkafnlwfqdz.supabase.co";
  var SUPABASE_KEY = "sb_publishable_WZO1jGY6pzk2EHVQwxs-fQ_BaZzk2aK";
  var MY_PICKS_KEY = "russdex_my_picks_v1";
  var POLL_MS = 45000;
  var PICKS_REFRESH_MS = 120000;
  var MIN_PICKS = 3;            // community lean stays hidden until a market has this many picks
  var ESPN = {
    nba: "basketball/nba", nfl: "football/nfl", nhl: "hockey/nhl", mlb: "baseball/mlb",
    ncaaf: "football/college-football", cfb: "football/college-football",
    ncaab: "basketball/mens-college-basketball", cbb: "basketball/mens-college-basketball",
    ufc: "mma/ufc"
  };

  var S = {
    demo: null,
    communityPicks: [],
    communityAt: 0,
    communityUser: null,
    scores: {},          // gameKey -> { a, h, state, text }
    scoresAt: 0,
    splits: {},          // gameKey -> { market: { total, sides } }
    splitAsked: {},
    market: {},          // gameKey -> chosen market on the lean row
    timer: null,
    busy: false,
    scheduled: null
  };

  function host() { return global.RussdexGamedayHost || null; }
  function esc(s) {
    return String(s == null ? "" : s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }
  function num(x) { return typeof x === "number" && isFinite(x); }
  function toNum(x) { if (x == null || x === "") return null; var n = Number(x); return isFinite(n) ? n : null; }
  function lineFmt(x) { var n = Number(x); if (!isFinite(n)) return ""; return String(Math.round(n * 10) / 10); }
  function signed(x) { var n = Number(x); if (!isFinite(n)) return ""; return (n > 0 ? "+" : n < 0 ? "\u2212" : "") + lineFmt(Math.abs(n)); }
  function gameKey(g) { return String(g.sport) + ":" + String(g.event_id); }
  function allGames() {
    var h = host();
    try { return h && typeof h.games === "function" ? (h.games() || []) : []; } catch (e) { return []; }
  }
  function findGame(key) {
    var list = allGames();
    for (var i = 0; i < list.length; i++) if (list[i] && gameKey(list[i]) === key) return list[i];
    return null;
  }
  function isFinalGame(g) { return !!(g && g.result && toNum(g.result.away_score) != null && toNum(g.result.home_score) != null); }

  // ---------- Who is signed in (read the saved Supabase session; no network needed) ----------
  function signedInUser() {
    if (S.demo) return S.demo.signedIn === false ? null : (S.demo.userId || "demo-user");
    try {
      var ls = global.localStorage;
      for (var i = 0; i < ls.length; i++) {
        var k = ls.key(i);
        if (!/^sb-fvzbvcfklwkafnlwfqdz-auth-token$/.test(k || "")) continue;
        var raw = ls.getItem(k) || "";
        if (raw.indexOf("base64-") === 0) { try { raw = global.atob(raw.slice(7)); } catch (e) { return null; } }
        var v = JSON.parse(raw);
        var sess = v && v.currentSession ? v.currentSession : v;
        var u = sess && sess.user;
        if (u && u.id && !u.is_anonymous) return String(u.id);
      }
    } catch (e) {}
    return null;
  }

  function myPicks() {
    if (S.demo) return (S.demo.myPicks || []).slice();
    var h = host();
    try { if (h && typeof h.myPicks === "function") return h.myPicks() || []; } catch (e) {}
    try {
      var raw = JSON.parse(global.localStorage.getItem(MY_PICKS_KEY) || "[]");
      return Array.isArray(raw) ? raw.filter(function (x) { return x && x.id && x.gameId && x.market && x.side; }) : [];
    } catch (e) { return []; }
  }

  // Open picks that could be live: community picks (signed in only) plus local My Picks.
  function openPicks() {
    var out = [], seen = {};
    if (signedInUser()) {
      (S.demo ? (S.demo.communityPicks || []) : S.communityPicks).forEach(function (p) {
        if (!p || p.status !== "pending" || !p.game_id) return;
        var k = "c|" + p.game_id + "|" + p.market;
        if (seen[k]) return; seen[k] = 1;
        out.push({ source: "Community", gameId: p.game_id, sport: p.sport, market: p.market, side: p.side, line: toNum(p.line), away: p.away_abbr, home: p.home_abbr });
      });
    }
    myPicks().forEach(function (p) {
      if (!p || p.settled) return;
      var k = "m|" + p.id;
      if (seen[k]) return; seen[k] = 1;
      out.push({ source: "My Picks", gameId: p.gameId, sport: p.sport, market: p.market, side: p.side, line: toNum(p.line), away: p.away, home: p.home, label: p.label, player: p.player });
    });
    return out;
  }

  // ---------- Live scores ----------
  function etDate(iso) {
    var t = Date.parse(iso);
    if (!isFinite(t)) t = Date.now();
    try {
      var parts = new Intl.DateTimeFormat("en-CA", { timeZone: "America/New_York", year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date(t));
      return parts.replace(/-/g, "");
    } catch (e) { return new Date(t).toISOString().slice(0, 10).replace(/-/g, ""); }
  }
  function scoreboardPath(g) {
    if (g.sport === "soccer") {
      var lg = (g.soccer || {}).league;
      return /^[a-z]{3,5}\.[a-z0-9.]{1,20}$/.test(lg || "") ? "soccer/" + lg : null;
    }
    var p = ESPN[g.sport];
    if (!p) return null;
    if (g.sport === "ncaaf" || g.sport === "cfb") return p + "?groups=80&limit=400";
    if (g.sport === "ncaab" || g.sport === "cbb") return p + "?groups=50&limit=400";
    return p + "?limit=300";
  }
  function readScoreboard(json, sport) {
    ((json && json.events) || []).forEach(function (e) {
      var c = (e.competitions || [])[0] || {}, st = c.status || {}, t = st.type || {}, by = {};
      (c.competitors || []).forEach(function (x) { by[x.homeAway] = x; });
      if (!by.home || !by.away) return;
      var h = toNum(by.home.score), a = toNum(by.away.score);
      S.scores[sport + ":" + e.id] = {
        a: a, h: h, state: String(t.state || ""), text: String(t.shortDetail || t.detail || ""),
        completed: t.completed === true
      };
    });
  }
  function fetchJson(url, opts) {
    return global.fetch(url, opts).then(function (r) { if (!r.ok) throw new Error("HTTP " + r.status); return r.json(); });
  }
  // Site's own live status, used when ESPN can't be reached.
  function siteScore(g) {
    if (!g) return null;
    if (isFinalGame(g)) return { a: Number(g.result.away_score), h: Number(g.result.home_score), state: "post", text: "Final" };
    if (g.now && toNum(g.now.a) != null && toNum(g.now.h) != null) return { a: Number(g.now.a), h: Number(g.now.h), state: g.now.state === "post" ? "post" : "in", text: String(g.now.text || "In progress") };
    return null;
  }
  function scoreFor(key, g) {
    if (S.demo) return (S.demo.scores || {})[key] || null;
    return S.scores[key] || siteScore(g);
  }

  function refreshScores(cands) {
    if (S.demo) return Promise.resolve();
    var jobs = {};
    cands.forEach(function (p) {
      var g = findGame(p.gameId);
      if (!g || isFinalGame(g)) return;
      var start = Date.parse(g.start_utc);
      if (isFinite(start) && start > Date.now()) return;
      var path = scoreboardPath(g);
      if (!path) return;
      var date = etDate(g.start_utc);
      var url = "https://site.web.api.espn.com/apis/site/v2/sports/" + path.split("?")[0] + "/scoreboard?dates=" + date + (path.indexOf("?") >= 0 ? "&" + path.split("?")[1] : "");
      jobs[url + "|" + g.sport] = 1;
    });
    var urls = Object.keys(jobs);
    if (!urls.length) return Promise.resolve();
    return Promise.all(urls.map(function (k) {
      var parts = k.split("|");
      return fetchJson(parts[0]).then(function (j) { readScoreboard(j, parts[1]); }).catch(function () {});
    })).then(function () { S.scoresAt = Date.now(); });
  }

  function refreshCommunityPicks() {
    if (S.demo) return Promise.resolve();
    var uid = signedInUser();
    if (!uid) { S.communityPicks = []; S.communityUser = null; return Promise.resolve(); }
    if (uid === S.communityUser && Date.now() - S.communityAt < PICKS_REFRESH_MS) return Promise.resolve();
    var url = SUPABASE_URL + "/rest/v1/picks?select=game_id,sport,market,side,line,status,games(away_abbr,home_abbr,start_utc,status)&user_id=eq." + encodeURIComponent(uid) + "&status=eq.pending&limit=100";
    return fetchJson(url, { headers: { apikey: SUPABASE_KEY } }).then(function (rows) {
      S.communityUser = uid; S.communityAt = Date.now();
      S.communityPicks = (Array.isArray(rows) ? rows : []).map(function (r) {
        var gm = r.games || {};
        return { game_id: r.game_id, sport: r.sport, market: r.market, side: r.side, line: r.line, status: r.status, away_abbr: gm.away_abbr, home_abbr: gm.home_abbr };
      });
    }).catch(function () {});
  }

  // ---------- Pick status against the locked line, as if the game ended now ----------
  function pickState(p, g, sc) {
    var a = Number(sc.a), h = Number(sc.h), sport = (g && g.sport) || p.sport;
    var away = (g && g.away && g.away.abbr) || p.away, home = (g && g.home && g.home.abbr) || p.home;
    var soccer = sport === "soccer";
    if (p.market === "prop") return null;
    if (p.market === "moneyline") {
      if (p.side === "DRAW") return a === h ? "winning" : "losing";
      if (a === h) return soccer ? "losing" : "pushing";
      if (p.side === away) return a > h ? "winning" : "losing";
      if (p.side === home) return h > a ? "winning" : "losing";
      return null;
    }
    if (p.line == null) return null;
    if (p.market === "total") {
      var tot = a + h;
      if (tot === p.line) return "pushing";
      if (p.side === "over") return tot > p.line ? "winning" : "losing";
      if (p.side === "under") return tot < p.line ? "winning" : "losing";
      return null;
    }
    if (p.market === "spread") {
      var mine = p.side === away ? a : p.side === home ? h : null;
      var opp = p.side === away ? h : p.side === home ? a : null;
      if (mine == null) return null;
      var m = mine + p.line - opp;
      return m > 0 ? "winning" : m < 0 ? "losing" : "pushing";
    }
    return null;
  }
  function pickLabel(p, g) {
    if (p.market === "prop") return p.label || ((p.player || "Player") + " " + p.side + (p.line != null ? " " + lineFmt(p.line) : ""));
    if (p.market === "moneyline") return p.side === "DRAW" ? "Draw" : p.side + " ML";
    if (p.market === "total") return (p.side === "under" ? "Under " : "Over ") + lineFmt(p.line);
    if (p.market === "spread") return p.side + " " + signed(p.line);
    return p.label || String(p.side || "");
  }
  function clockText(sc) {
    var t = String(sc.text || "").replace(/\s+-\s+/, " ").trim();
    return t || (sc.state === "post" ? "Final" : "Live");
  }

  function liveRows() {
    var rows = [];
    openPicks().forEach(function (p) {
      var g = findGame(p.gameId);
      if (g && isFinalGame(g) && !S.demo) return;
      var sc = scoreFor(p.gameId, g);
      if (!sc || sc.state !== "in" || toNum(sc.a) == null || toNum(sc.h) == null) return;
      var away = (g && g.away && g.away.abbr) || p.away || "Away";
      var home = (g && g.home && g.home.abbr) || p.home || "Home";
      rows.push({ pick: p, game: g, score: sc, away: away, home: home, state: pickState(p, g, sc), label: pickLabel(p, g) });
    });
    return rows;
  }

  function sweatHtml(rows) {
    if (!rows.length) return "";
    var demo = S.demo ? '<span class="gd-example">Example</span>' : "";
    return '<section class="gd-sweat" aria-label="Your live picks">' +
      '<div class="gd-sweat-head"><i class="gd-live-dot" aria-hidden="true"></i><b>Your live picks</b>' + demo + '<small>' + rows.length + (rows.length === 1 ? " pick" : " picks") + "</small></div>" +
      '<ul class="gd-sweat-list">' + rows.map(function (r) {
        var tone = r.state === "winning" ? "win" : r.state === "losing" ? "loss" : r.state === "pushing" ? "push" : "none";
        var word = r.state === "winning" ? "Winning" : r.state === "losing" ? "Losing" : r.state === "pushing" ? "Pushing" : "Live";
        var link = r.game ? ' data-act="comm-game" data-gid="' + esc(r.pick.gameId) + '"' : "";
        return '<li class="gd-sweat-item ' + tone + '">' +
          "<" + (r.game ? "button type=\"button\"" : "span") + ' class="gd-sweat-game"' + link + ">" +
            '<span class="gd-score">' + esc(r.away) + " <b>" + esc(r.score.a) + "</b> \u2013 " + esc(r.home) + " <b>" + esc(r.score.h) + "</b></span>" +
            '<span class="gd-clock">' + esc(clockText(r.score)) + "</span>" +
          "</" + (r.game ? "button" : "span") + ">" +
          '<span class="gd-sweat-pick"><b>' + esc(r.label) + "</b><small>" + esc(r.pick.source) + "</small></span>" +
          '<span class="gd-state ' + tone + '">' + word + "</span>" +
        "</li>";
      }).join("") + "</ul></section>";
  }

  // ---------- Community lean row ----------
  function marketOf(g, k) { return ((g && g.markets) || []).filter(function (m) { return m && m.market === k; })[0] || null; }
  function russdexSide(g, market) {
    var m = marketOf(g, market); if (!m) return null;
    var mod = m.model || {}, L = m.side_labels || {};
    if (market === "moneyline" && m.three_way) {
      var tri = [["a", toNum(mod.prob_a)], ["d", toNum(mod.prob_draw)], ["b", toNum(mod.prob_b)]].filter(function (x) { return x[1] != null; });
      if (tri.length < 3) return null;
      tri.sort(function (x, y) { return y[1] - x[1]; });
      if (tri[0][1] === tri[1][1]) return null;
      return tri[0][0] === "d" ? "DRAW" : L[tri[0][0]];
    }
    var pa = toNum(mod.prob_a), pb = toNum(mod.prob_b);
    if (pa == null || pb == null || pa === pb) return null;
    return pa > pb ? L.a : L.b;
  }
  function booksText(g, market) {
    var m = marketOf(g, market); if (!m) return "";
    var c = m.consensus || {}, L = m.side_labels || {};
    if (market === "moneyline") {
      var fa = toNum(c.fair_prob_a), fb = toNum(c.fair_prob_b), fd = toNum(c.fair_prob_draw);
      if (fa == null && fb == null) return "Moneyline";
      if (m.three_way && fd != null && fd > fa && fd > fb) return "Draw favored";
      if (fa == null || fb == null || fa === fb) return "Moneyline";
      return (fa > fb ? L.a : L.b) + " favored";
    }
    var ln = toNum(c.line);
    if (ln == null) return "";
    if (market === "total") return "O/U " + lineFmt(ln);
    // spread consensus line is the home side's line
    if (Math.abs(ln) < 0.01) return "Even";
    return (ln < 0 ? L.b : L.a) + " \u2212" + lineFmt(Math.abs(ln));
  }
  function sideName(side) { return side === "DRAW" ? "Draw" : side === "over" ? "Over" : side === "under" ? "Under" : side; }

  function leanHtml(g) {
    var key = gameKey(g);
    var split = S.demo ? ((S.demo.splits || {})[key] || null) : (S.splits[key] || null);
    var markets = ["spread", "total", "moneyline"].filter(function (k) { return marketOf(g, k) && !(k === "total" && g.sport === "ufc"); });
    if (!markets.length) return "";
    var cur = S.market[key] && markets.indexOf(S.market[key]) >= 0 ? S.market[key] : markets[0];
    var mName = cur === "moneyline" ? "ML" : cur === "spread" ? (g.sport === "nhl" || g.sport === "mlb" ? "Line" : "Spread") : "Total";
    var next = markets[(markets.indexOf(cur) + 1) % markets.length];
    // One small button cycles the market, so the row stays slim on a phone.
    var chip = markets.length > 1 ? '<button type="button" class="gd-lean-mk" data-gd-market="' + next + '" data-gd-game="' + esc(key) + '" aria-label="' + esc(mName) + '. Show next market">' + esc(mName) + "</button>" : '<span class="gd-lean-mk static">' + esc(mName) + "</span>";
    var ms = split && split[cur];
    var total = ms ? Number(ms.total) || 0 : 0;
    var rx = russdexSide(g, cur), books = booksText(g, cur);
    var disagree = false, cols;
    if (!split || total < MIN_PICKS) {
      cols = '<span class="gd-lean-cell crowd wide"><small>Community</small><span class="gd-lean-none">Not enough picks yet</span></span>';
    } else {
      var sides = ms.sides || {};
      var order = Object.keys(sides).sort(function (x, y) { return sides[y] - sides[x] || x.localeCompare(y); });
      var top = order.length && (order.length === 1 || sides[order[0]] > sides[order[1]]) ? order[0] : null;
      disagree = !!(top && rx && top !== rx);
      cols = order.slice(0, 3).map(function (sde) {
        var pct = Math.round(100 * sides[sde] / total);
        return '<span class="gd-lean-cell crowd' + (sde === top ? " top" : "") + '"><small>' + esc(sideName(sde)) + "</small><b>" + pct + "%</b>" +
          '<i class="gd-lean-bar" aria-hidden="true"><em style="width:' + pct + '%"></em></i></span>';
      }).join("");
    }
    return '<div class="gd-lean' + (disagree ? " disagree" : "") + '" data-gd-lean="' + esc(key) + '" role="group" aria-label="Community picks compared with Russdex and the books">' +
      chip + cols +
      '<span class="gd-lean-cell rx"><small>Russdex</small><b>' + esc(rx ? sideName(rx) : "\u2014") + "</b></span>" +
      '<span class="gd-lean-cell books"><small>Books</small><b>' + esc(books || "\u2014") + "</b></span>" +
      (disagree ? '<span class="gd-lean-flag" title="The crowd and Russdex are on different sides">Differs</span>' : "") +
      (S.demo ? '<span class="gd-example">Example</span>' : "") +
      "</div>";
  }

  function loadSplit(key) {
    if (S.demo || S.splitAsked[key]) return;
    S.splitAsked[key] = Date.now();
    global.fetch(SUPABASE_URL + "/rest/v1/rpc/get_community_split", {
      method: "POST", headers: { apikey: SUPABASE_KEY, "Content-Type": "application/json" }, body: JSON.stringify({ p_game_ids: [key] })
    }).then(function (r) { return r.ok ? r.json() : null; }).then(function (d) {
      if (d && typeof d === "object") { S.splits[key] = d[key] || {}; schedule(); }
    }).catch(function () { delete S.splitAsked[key]; });
  }

  // ---------- Placement ----------
  function viewKind() {
    var d = global.document;
    if (d.getElementById("communityRoot")) return "community";
    if (d.querySelector("#app .game-page")) return "game";
    var h = String((global.location && global.location.hash) || "");
    if (!h || h === "#" || /^#(slate|today)\b/.test(h)) return "slate";
    return "other";
  }
  function placeSweat() {
    var d = global.document, app = d.getElementById("app");
    if (!app) return;
    var kind = viewKind();
    var rows = kind === "slate" || kind === "community" ? liveRows() : [];
    var html = sweatHtml(rows);
    var existing = d.getElementById("gdSweat");
    if (!html) { if (existing && existing.parentNode) existing.parentNode.removeChild(existing); return; }
    var anchor = kind === "community" ? d.getElementById("communityRoot") : app;
    if (!anchor) return;
    if (!existing) { existing = d.createElement("div"); existing.id = "gdSweat"; }
    if (existing.getAttribute("data-html") !== html) { existing.innerHTML = html; existing.setAttribute("data-html", html); }
    if (kind === "community") {
      if (existing.nextSibling !== anchor || existing.parentNode !== anchor.parentNode) anchor.parentNode.insertBefore(existing, anchor);
    } else if (app.firstChild !== existing) {
      app.insertBefore(existing, app.firstChild);
    }
  }
  function placeLean() {
    var d = global.document;
    var details = d.querySelectorAll("#app .row-detail");
    Array.prototype.forEach.call(details, function (det) {
      var holder = det.closest("[data-game]");
      var key = holder && holder.getAttribute("data-game");
      var g = key && findGame(key);
      var slot = det.querySelector(":scope > .gd-lean-slot");
      if (!g || g.past) { if (slot) slot.parentNode.removeChild(slot); return; }
      loadSplit(key);
      var html = leanHtml(g);
      if (!html) { if (slot) slot.parentNode.removeChild(slot); return; }
      if (!slot) {
        slot = d.createElement("div"); slot.className = "gd-lean-slot";
        var head = det.querySelector(":scope > .detail-matchup");
        var actions = det.querySelector(":scope > .comm-matchup-actions");
        var after = actions || head;
        if (after && after.nextSibling) det.insertBefore(slot, after.nextSibling);
        else if (after) det.appendChild(slot);
        else det.insertBefore(slot, det.firstChild);
      }
      if (slot.getAttribute("data-html") !== html) { slot.innerHTML = html; slot.setAttribute("data-html", html); }
    });
  }

  function render() { try { placeSweat(); placeLean(); } catch (e) {} schedulePoll(); }
  function schedule() {
    if (S.scheduled) return;
    S.scheduled = global.setTimeout(function () { S.scheduled = null; render(); }, 30);
  }

  function candidates() {
    return openPicks().filter(function (p) {
      var g = findGame(p.gameId);
      if (!g) return false;
      if (isFinalGame(g)) return false;
      var t = Date.parse(g.start_utc);
      return !isFinite(t) || t <= Date.now();
    });
  }
  function tick() {
    if (global.document.hidden || S.busy || S.demo) return Promise.resolve();
    var uid = signedInUser();
    var mine = myPicks();
    if (!uid && !mine.length) { S.communityPicks = []; render(); return Promise.resolve(); }
    S.busy = true;
    return refreshCommunityPicks().then(function () {
      var c = candidates();
      return c.length ? refreshScores(c) : null;
    }).then(function () { S.busy = false; render(); }, function () { S.busy = false; });
  }
  function schedulePoll() {
    // Poll only while an open pick's game has started and isn't final, and only while the page is visible.
    var want = !S.demo && !global.document.hidden && candidates().length > 0;
    if (want && !S.timer) S.timer = global.setInterval(tick, POLL_MS);
    if (!want && S.timer) { global.clearInterval(S.timer); S.timer = null; }
  }

  function start() {
    var d = global.document;
    if (!d || !d.getElementById) return;
    d.addEventListener("click", function (e) {
      var b = e.target && e.target.closest ? e.target.closest("[data-gd-market]") : null;
      if (!b) return;
      e.preventDefault();
      S.market[b.getAttribute("data-gd-game")] = b.getAttribute("data-gd-market");
      var slot = b.closest(".gd-lean-slot"); if (slot) slot.removeAttribute("data-html");
      render();
    });
    d.addEventListener("visibilitychange", function () { if (!d.hidden) { S.communityAt = 0; tick(); } else schedulePoll(); });
    global.addEventListener("hashchange", schedule);
    global.addEventListener("storage", function (e) { if (!e || e.key === MY_PICKS_KEY) { S.communityAt = 0; tick(); } });
    if (global.MutationObserver) {
      var app = d.getElementById("app");
      if (app) new MutationObserver(function () { schedule(); }).observe(app, { childList: true, subtree: true });
    }
    render();
    tick();
  }

  global.RussdexGameday = {
    refresh: function () { return tick(); },
    render: render,
    _pickState: pickState,
    _liveRows: liveRows,
    _leanHtml: leanHtml,
    _state: S
  };

  var localHost = "";
  try { localHost = String(global.location && global.location.hostname || "").toLowerCase(); } catch (e) {}
  if (localHost === "localhost" || localHost === "127.0.0.1" || localHost === "[::1]") {
    // Local preview only: example live games and example community lean, never sent anywhere.
    global.RussdexGameday.setDemoData = function (data) {
      S.demo = data || null;
      if (S.timer) { global.clearInterval(S.timer); S.timer = null; }
      render();
    };
  }

  if (typeof module !== "undefined" && module.exports) module.exports = global.RussdexGameday;
  if (global.document) {
    if (global.document.readyState === "loading") global.document.addEventListener("DOMContentLoaded", start);
    else start();
  }
})(typeof window !== "undefined" ? window : globalThis);
