// Community leaderboard order: primary score, then win percentage, then wins.
(function (global) {
  "use strict";
  function wins(r) { return Number(r.w != null ? r.w : r.wins) || 0; }
  function losses(r) { return Number(r.l != null ? r.l : r.losses) || 0; }
  function hasRecord(r) { return !!r && ((r.w != null && r.l != null) || (r.wins != null && r.losses != null)); }
  function compare(a, b, key) {
    var primary = (Number(a[key]) || 0), other = Number(b[key]) || 0;
    var diff = other - primary;
    if (diff) return diff;
    var aw = wins(a), bw = wins(b), an = aw + losses(a), bn = bw + losses(b);
    var cross = bw * (an || 1) - aw * (bn || 1);
    return cross || bw - aw;
  }
  function sort(rows, key) {
    return (rows || []).slice().sort(function (a, b) { return compare(a, b, key); });
  }
  function rank(rows, key) {
    var out = [], list = sort(rows, key);
    list.forEach(function (r, i) {
      out.push(i > 0 && compare(list[i - 1], r, key) === 0 ? out[i - 1] : i + 1);
    });
    return { rows: list, ranks: out };
  }
  function note(rows) {
    return (rows || []).some(hasRecord) ? '<p class="muted small comm-tie-note">Ties go to the higher win %, then more wins.</p>' : "";
  }
  global.RussdexRanking = { compare: compare, sort: sort, rank: rank, hasRecord: hasRecord, note: note };
})(typeof window !== "undefined" ? window : globalThis);
// End community ranking

(function (global) {
  "use strict";

  var SUPABASE_URL = "https://fvzbvcfklwkafnlwfqdz.supabase.co";
  var SUPABASE_PUBLISHABLE_KEY = "sb_publishable_WZO1jGY6pzk2EHVQwxs-fQ_BaZzk2aK";
  var SUPABASE_SDK_URL = "./vendor/supabase-2.49.4.js";
  // Our own copy of the official release. The browser refuses it if it ever differs. Changing the version means changing this too.
  var SUPABASE_SDK_SRI = "sha384-rwykjmWNwVxboyFmvK9OXN0wj9hnMHA2aAHtits54DuACyCq0M2PrSNxhRb+hvXT";
  var PAGE_SIZE = 20;
  var PICK_LOAD_TIMEOUT_MS = 8000;
  var RULES_CACHE_MS = 10 * 60 * 1000;
  var MAX_TEAMS = 8;
  // Names and artwork for the badges worked out by get_badges() in the database. [name, what earns it, unit, icon path]
  var BADGES = {
    founder: ["Founding member", "Joined before February 2027", "", "M6 21V4M6 5h11l-2.500 4L17 13H6"],
    first: ["On the board", "Get your first pick graded", "pick", "M5 12.500l4.500 4.500L19 7"],
    streak: ["Hot hand", "Win picks in a row", "in a row", "M12 3c1 4 5 5.500 5 10.500a5 5 0 0 1-10 0c0-2 1-3.500 2-4.500.300 1.500 1 2.200 1.800 2.500C10.500 8.500 10.500 5.500 12 3z"],
    underdog: ["Underdog hunter", "Win at +150 or longer", "wins", "M5 5l3 3h8l3-3v8a7 7 0 0 1-14 0zM9.500 12h.010M14.500 12h.010M10.500 16h3"],
    russdex: ["Beat the Russdex", "Win when Russdex took the other side", "wins", "M7 4h10v4a5 5 0 0 1-10 0zM7 5H4c0 3 1 4.500 3.500 5M17 5h3c0 3-1 4.500-3.500 5M12 13v4M8.500 20h7M12 17v3"],
    mover: ["Ahead of the line", "Have the line move your way before the game", "picks", "M4 17l5-5 4 3 7-8M15 7h5v5"],
    green: ["In the green", "Be up in units after this many picks", "picks", "M12 3v18M16.500 7.500C15.500 6 14 5.500 12 5.500c-2.500 0-4.500 1-4.500 3.200 0 4.600 9 2 9 6.600 0 2.200-2 3.200-4.500 3.200-2.200 0-4-.700-5-2.500"],
    sports: ["All-rounder", "Win in different sports", "sports", "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM3 12h18M12 3c3 3 3 15 0 18M12 3c-3 3-3 15 0 18"],
    loyal: ["Ride or die", "Win backing the same team", "wins", "M12 20S4 15 4 9a4 4 0 0 1 8-1.500A4 4 0 0 1 20 9c0 6-8 11-8 11z"],
    reasons: ["Shows the work", "Say why you made the pick", "picks", "M4 5h16v11H10l-4 4v-4H4zM8 9h8M8 12h5"],
    crowd: ["Crowd favorite", "Get tailed on picks that win", "tails", "M9 11a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM3 20c0-4 2.500-6 6-6s6 2 6 6M16 5.500a3 3 0 0 1 0 5.500M17.500 14.500c2.200.700 3.500 2.500 3.500 5.500"],
    record: ["Track record", "Build a long graded record", "picks", "M5 20V10M12 20V4M19 20v-7"]
  };
  var BOOKS = ["DraftKings", "FanDuel", "BetMGM", "Caesars", "BetRivers", "bet365", "Fanatics", "Hard Rock", "theScore Bet", "Other"];   // same list as post_pick in the database

  var REPORT_REASONS = [
    { key: "offensive_username", label: "Offensive username" },
    { key: "offensive_picture", label: "Offensive picture or bio" },
    { key: "offensive_note", label: "Offensive text" },
    { key: "spam", label: "Spam" },
    { key: "impersonation", label: "Impersonation" },
    { key: "harassment", label: "Harassment" },
    { key: "other", label: "Other" }
  ];

  var cstate = {
    client: null,
    sdkPromise: null,
    ready: false,
    session: null,
    profile: null,
    tab: "latest",           // "latest" | "following" | "leaderboard" | "members"
    members: { rows: [], total: 0, sort: "new", search: "", loading: false, error: "" },
    daily: {},
    feedSport: "all", feedResult: "all", feedOrder: "latest", chartRange: "all", clubhouse: null,
    lbPeriod: "week",        // "week" | "all"
    feed: [],
    feedLoading: false,
    feedError: "",
    feedHasMore: false,
    feedCursor: null,        // { created_at, id }
    leaderboard: [],
    lbLoading: false,
    lbError: "",
    followingSet: {},        // user_id -> true
    userFilter: null,        // username string or null
    postGameId: null,        // open post-to-community modal for gameId
    postQuotes: [],
    postSelectedKey: "",
    postMarket: "",
    postUnits: "1",
    postDecimal: false,
    postRulesLoading: false,
    postRulesError: false,
    postPicker: false,
    postGames: [],
    postSearch: "",
    postSport: "all",
    postGameMeta: null,
    postSource: null,
    postNoteOpen: false,
    clubOpen: false, filtersOpen: false,
    postNote: "",
    postOwn: null,           // the line someone typed in: { sign, line, psign, price, book }
    people: null,            // open followers or following list: { kind, name, rows, error }
    tails: null,             // my own record on picks I tailed and faded
    delPick: null,           // own pick being deleted: { id, busy, error }
    postLoading: false,
    postSubmitting: false,
    postMessage: "",
    postError: "",
    reportTarget: null,      // { type: "pick"|"profile", id, label }
    reportReason: "offensive_username",
    reportBusy: false,
    reportMsg: "",
    confirmDelete: false,
    deleteBusy: false,
    usernameInput: "",
    usernameError: "",
    usernameBusy: false,
    gameFeeds: {},           // gameId -> { loading, error, items, loaded }
    authError: "",
    route: null,             // username of the profile on screen, or null for the feed
    prof: null,              // { loading, error, data, basic }
    profileBadgesOpen: false, profileSettingsOpen: false,
    fresh: [],               // picks that arrived while reading further down
    newIds: {},
    edit: null,              // open profile editor: { bio, team, blob, preview, remove, busy, error }
    demoData: null           // optional local preview/screenshot example data (never written to DB)
  };

  function esc(s) {
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function fmtPrice(p) {
    var n = Number(p);
    if (!isFinite(n)) return "";
    return n > 0 ? "+" + n : String(n);
  }

  function fmtLine(market, side, line) {
    if (market === "moneyline") {
      return side === "DRAW" ? "Draw" : side + " ML";
    }
    var n = Number(line);
    if (!isFinite(n)) return String(side || "");
    if (market === "spread") {
      return side + " " + (n > 0 ? "+" + n : String(n));
    }
    if (market === "total") {
      var lbl = String(side || "").toLowerCase() === "under" ? "Under" : "Over";
      return lbl + " " + n;
    }
    return String(side || "");
  }

  function fmtUnits(u) {
    var n = Number(u);
    if (!isFinite(n)) return "0.00u";
    var sign = n > 0 ? "+" : "";
    return sign + n.toFixed(2) + "u";
  }

  function fmtSize(u) { var n = Number(u); return n + (n === 1 || n === 0.5 ? " unit" : " units"); }

  // What a pick wins at these odds, in units.
  function toWin(price, units) { var p = Number(price); return units * (p > 0 ? p / 100 : 100 / -p); }

  // The line someone typed in for the chosen pick, or null when they kept the one shown.
  function ownLine(q) {
    var o = cstate.postOwn;
    if (!o || !q) return null;
    var price = Number(o.price) * o.psign, line = q.market === "moneyline" ? null : Number(o.line) * (q.market === "spread" ? o.sign : 1);
    if (!/^\d{3,5}$/.test(String(o.price).trim()) || Math.abs(price) < 100) return { error: "Enter your odds as a number like 110 or 250." };
    if (line !== null && (!/^\d{1,3}(\.\d+)?$/.test(String(o.line).trim()) || !isFinite(line))) return { error: "Enter your line as a number like 3.5." };
    return { price: price, line: line === null ? null : line || 0, book: o.book };
  }

  function chosenQuote() { return cstate.postQuotes.filter(function (x) { return quoteKey(x) === cstate.postSelectedKey; })[0] || null; }

  function validUnits() {
    var raw = String(cstate.postUnits).trim().replace(",", ".");
    if (!/^(?:\d+(?:\.\d{1,2})?|\.\d{1,2})$/.test(raw)) return null;
    var n = Number(raw);
    return n >= (cstate.postDecimal ? 0.01 : 0.5) && n <= 5 && (cstate.postDecimal || n * 2 === Math.trunc(n * 2)) ? n : null;
  }

  function unitsHint() {
    if (cstate.postRulesLoading) return "Checking unit options…";
    if (cstate.postRulesError) return "Unit options not verified · half-unit increments";
    return cstate.postDecimal ? "0.01–5 units · up to 2 decimals" : "0.5–5 units · half-unit increments until the database update";
  }
  function riskText() {
    var q = chosenQuote(), o = q && (ownLine(q) || q), units = validUnits();
    return !q ? "Choose a line to preview the pick." : o.error ? o.error : units === null ? unitsHint() : "Risk " + fmtSize(units) + " to win " + toWin(o.price, units).toFixed(2) + "u";
  }

  function composerPregameClosed() {
    var P = global.RussdexPregame, g = cstate.postGameMeta;
    if (!P || !g || cstate.postLive || cstate.demoData) return false;
    if (P.closed(g)) return true;
    var start = Date.parse(g.start_utc || "");
    if (!isFinite(start) || start > Date.now()) return false;
    return !P.delayed(g);
  }

  function watchPregame(gameId, seq) {
    var P = global.RussdexPregame;
    if (!P || typeof setTimeout !== "function") return;
    function tick() {
      if (seq !== postSeq || cstate.postGameId !== gameId || cstate.postLive || cstate.postMessage) return;
      var g = cstate.postGameMeta, start = Date.parse((g || {}).start_utc || "");
      if (!g) return;
      if (isFinite(start) && start <= Date.now() && !cstate.postSubmitting && !P.closed(g)) {
        P.check(g, true);
      }
      var delay = isFinite(start) && start > Date.now() ? Math.min(30000, Math.max(500, start - Date.now() + 100)) : 30000;
      if (typeof document !== "undefined") setTimeout(tick, delay);
    }
    if (typeof document !== "undefined") {
      var start = Date.parse((cstate.postGameMeta || {}).start_utc || "");
      var delay = isFinite(start) && start > Date.now() ? start - Date.now() + 100 : 30000;
      // Long-running timers are capped by browsers; recheck at least once a day.
      setTimeout(tick, Math.min(delay, 86400000));
    }
  }

  function postDisabled() {
    var q = chosenQuote(), o = q && ownLine(q);
    return composerPregameClosed() || cstate.postSubmitting || !q || validUnits() === null || !!(o && o.error) || !!(cstate.postSource && !cstate.postDecimal) || !!cstate.demoData;
  }

  function updatePostPreview() {
    var risk = document.getElementById("commRisk"), units = document.getElementById("commUnits"), button = document.getElementById("commSubmitPick");
    if (risk) risk.textContent = riskText();
    if (units && units.setAttribute) units.setAttribute("aria-invalid", String(validUnits() === null));
    if (button) {
      var cq = chosenQuote();
      var pickLbl = cq ? " · " + fmtLine(cq.market, cq.side, cq.line) : "";
      button.disabled = postDisabled();
      button.textContent = cstate.postSubmitting ? "Posting…" : (cstate.postLive ? "Post live pick" : "Post pick") + pickLbl + (validUnits() === null ? "" : " · " + validUnits() + "u");
    }
    if (typeof document !== "undefined" && document.querySelectorAll) {
      var curU = String(cstate.postUnits || "").trim();
      var pills = document.querySelectorAll(".comm-unit-pill");
      for (var pi = 0; pi < pills.length; pi++) {
        var isSel = pills[pi].getAttribute("data-u") === curU;
        if (pills[pi].classList) pills[pi].classList.toggle("selected", isSel);
        if (pills[pi].setAttribute) pills[pi].setAttribute("aria-pressed", String(isSel));
      }
    }
  }

  function canDelete(p) {
    return !!cstate.session && !!cstate.session.user && cstate.session.user.id === p.user_id && p.status === "pending" &&
      !p.line_locked_at && p.game_status !== "live" && p.game_status !== "final" && Date.parse(p.start_utc) > Date.now();
  }

  // Every copy of a pick on screen: the feed, waiting picks, matchup lists, and community games hub.
  function eachCopy(id, fn) {
    var hit = function (p) { if (p && p.id === id) fn(p); };
    cstate.feed.forEach(hit); cstate.fresh.forEach(hit);
    Object.keys(cstate.gameFeeds).forEach(function (k) { ((cstate.gameFeeds[k] || {}).items || []).forEach(hit); });
    var cgState = global.RussdexCommunityGames && global.RussdexCommunityGames._state;
    if (cgState) {
      if (Array.isArray(cgState.followingFeed)) cgState.followingFeed.forEach(hit);
      if (cgState.gamePicks) {
        Object.keys(cgState.gamePicks).forEach(function (k) {
          ((cgState.gamePicks[k] || {}).items || []).forEach(hit);
        });
      }
    }
  }

  var likeBusy = {};
  function togglePickLike(id) {
    if (!id || likeBusy[id]) return;
    if (!cstate.session) {
      if (global.RussdexWelcome && typeof global.RussdexWelcome.open === "function") {
        global.RussdexWelcome.open({ force: true });
      } else {
        notify("Sign in to like picks.");
      }
      return;
    }
    if (!cstate.profile) {
      notify("Choose a username first to like picks.");
      return;
    }
    var found = null;
    eachCopy(id, function (p) { if (!found) found = p; });
    if (!found) return;
    var prevLiked = !!found.liked_by_me;
    var prevLikes = Math.max(0, Number(found.likes) || 0);
    var nextLiked = !prevLiked;
    var nextLikes = Math.max(0, prevLikes + (nextLiked ? 1 : -1));
    eachCopy(id, function (p) { p.liked_by_me = nextLiked; p.likes = nextLikes; });
    renderAll();
    if (cstate.demoData) return;
    if (!cstate.client) return;
    likeBusy[id] = true;
    cstate.client.rpc("toggle_pick_like", { p_pick_id: id }).then(function (res) {
      delete likeBusy[id];
      if (!res || res.error) {
        eachCopy(id, function (p) { p.liked_by_me = prevLiked; p.likes = prevLikes; });
        notify(humanizeError(res && res.error && res.error.message || "Could not update like."));
        renderAll();
        return;
      }
      var d = res.data || {};
      var srvLiked = typeof d.liked === "boolean" ? d.liked : nextLiked;
      var srvLikes = typeof d.likes === "number" ? d.likes : nextLikes;
      eachCopy(id, function (p) { p.liked_by_me = srvLiked; p.likes = srvLikes; });
      renderAll();
    }).catch(function (e) {
      delete likeBusy[id];
      eachCopy(id, function (p) { p.liked_by_me = prevLiked; p.likes = prevLikes; });
      notify(humanizeError(e && e.message || "Could not update like."));
      renderAll();
    });
  }

  function likeButtonHtml(p) {
    var liked = !!p.liked_by_me;
    var cnt = Math.max(0, Number(p.likes) || 0);
    var aria = (liked ? "Unlike pick" : "Like pick") + (cnt ? ", " + cnt + (cnt === 1 ? " like" : " likes") : "");
    return '<button type="button" class="comm-like-btn' + (liked ? " on" : "") + '" data-comm-act="like-pick" data-pid="' + esc(p.id) + '" aria-pressed="' + (liked ? "true" : "false") + '" aria-label="' + esc(aria) + '">' +
      '<svg class="comm-heart" viewBox="0 0 24 24" width="15" height="15" aria-hidden="true"><path d="M12 21.35l-1.45-1.32C5.4 15.36 2 12.28 2 8.5 2 5.42 4.42 3 7.5 3c1.74 0 3.41.81 4.5 2.09C13.09 3.81 14.76 3 16.5 3 19.58 3 22 5.42 22 8.5c0 3.78-3.4 6.86-8.55 11.54L12 21.35z"/></svg>' +
      (cnt > 0 ? '<span class="comm-like-cnt">' + cnt + "</span>" : "") +
    "</button>";
  }

  function gameObjFor(gid) {
    if (!gid) return null;
    if (cstate.demoData && Array.isArray(cstate.demoData.boardGames)) {
      for (var di = 0; di < cstate.demoData.boardGames.length; di++) {
        var dg = cstate.demoData.boardGames[di];
        if (dg && (dg.game_id === gid || (dg.sport + ":" + dg.event_id) === gid)) return dg;
      }
    }
    var h = host();
    if (typeof h.allGames !== "function") return null;
    var list = h.allGames() || [];
    for (var i = 0; i < list.length; i++) {
      var g = list[i];
      if (g && (g.game_id === gid || (g.sport + ":" + g.event_id) === gid)) return g;
    }
    return null;
  }

  function liveScoreFor(gid) {
    if (!gid) return null;
    if (cstate.demoData && cstate.demoData.liveScores && cstate.demoData.liveScores[gid]) return cstate.demoData.liveScores[gid];
    var h = host();
    if (typeof h.liveScores !== "function") return null;
    var map = h.liveScores() || {};
    return map[gid] || null;
  }

  function hitBarHtml(p, compact) {
    var ph = global.RussdexPickHit;
    if (!ph || !p) return "";
    var g = gameObjFor(p.game_id);
    var ls = liveScoreFor(p.game_id);
    var info = ph.computeHitChance(p, { game: g, liveScore: ls });
    if (!info) return "";
    if (info.state === "live" && !cstate.demoData && typeof ph.ensureEspnLive === "function") {
      ph.ensureEspnLive(p.game_id, g, function () { renderAll(); });
    }
    return ph.renderHitBar(info, !!compact);
  }

  function openPeople(kind) {
    var u = cstate.prof && cstate.prof.data && cstate.prof.data.user;
    if (!u || !cstate.client) return;
    var p = cstate.people = { kind: kind, name: u.username, rows: null, error: "" };
    renderPeople();
    cstate.client.rpc("get_follow_list", { p_username: u.username, p_kind: kind }).then(function (res) {
      if (cstate.people !== p) return;
      if (res.error) p.error = humanizeError(res.error.message); else p.rows = res.data || [];
      renderPeople();
    }).catch(function (e) { p.error = humanizeError(e && e.message); if (cstate.people === p) renderPeople(); });
  }

  function renderPeople() {
    var el = document.getElementById("commPeopleOverlay"), p = cstate.people;
    if (!p) { if (el) el.hidden = true; return; }
    el = ensureOverlay("commPeopleOverlay");
    el.hidden = false;
    var me = cstate.session && cstate.session.user ? cstate.session.user.id : null, own = !!cstate.profile && cstate.profile.username === p.name;
    el.innerHTML = '<div class="comm-modal"><div class="comm-modal-head"><h3>' + (p.kind === "followers" ? "Followers" : "Following") + '</h3><button type="button" class="comm-close-btn" data-comm-act="close-people" aria-label="Close">✕</button></div>' +
      (p.error ? '<p class="comm-err">' + esc(p.error) + "</p>" : !p.rows ? '<p class="loading">Loading…</p>' : !p.rows.length ? '<p class="muted small">' + (p.kind === "followers" ? (own ? "No one follows you yet." : "No followers yet.") : own ? "You're not following anyone yet. Tap Follow on a pick you like." : "Not following anyone yet.") + "</p>" :
        '<ul class="comm-people">' + p.rows.map(function (x) {
          var on = !!cstate.followingSet[x.user_id], n = Number(x.wins) + Number(x.losses);
          return '<li><button type="button" class="comm-user-btn" data-comm-act="filter-user" data-u="' + esc(x.username) + '">' + avatar(x) + "<span><b>" + esc(x.username) + (x.badge ? badgeIcon(x.badge, 3, 1, "sm") : "") + "</b><small>" + (n ? esc(x.wins + "–" + x.losses) : "No graded picks yet") + "</small></span></button>" +
            (me && cstate.profile && me !== x.user_id ? '<button type="button" class="comm-follow-btn' + (on ? " on" : "") + '" data-comm-act="toggle-follow" data-uid="' + esc(x.user_id) + '">' + (on ? "Following" : "Follow") + "</button>" : "") + "</li>";
        }).join("") + "</ul>") + "</div>";
  }

  function tailsHtml() {
    var t = cstate.tails, any = t && t.basis === "posted_picks" && [t.tail, t.fade].some(function (x) { return Number(x.w) + Number(x.l) + Number(x.open); });
    if (!any) return "";
    var row = function (name, x) { return '<tr><th scope="row">' + name + "</th><td>" + x.w + "–" + x.l + "</td><td>" + x.open + "</td></tr>"; };
    return '<section class="card comm-prof-card"><h2>Your tails and fades</h2><table class="data comm-split"><thead><tr><th></th><th>Record</th><th>Waiting</th></tr></thead><tbody>' + row("Tailed", t.tail) + row("Faded", t.fade) + '</tbody></table><p class="muted small">Only actual picks you posted through Tail or Fade count. Results use your own posted line.</p></section>';
  }

  // Tail/Fade are a draft, never a reaction or submission on tap.
  function react(id, kind) {
    if (kind !== "tail" && kind !== "fade") return;
    var source = null;
    eachCopy(id, function (p) { source = p; });
    if (!source || source.status !== "pending" || Date.parse(source.start_utc) <= Date.now() || (cstate.session && source.user_id === cstate.session.user.id)) return;
    openPostModal(source.game_id, {source: Object.assign({}, source, {kind: kind}), game: source});
  }

  function reactionsHtml(p, isOwn) {
    // Older databases count reactions rather than published picks; don't label
    // those historical clicks as actual tails or fades.
    var linked = Object.prototype.hasOwnProperty.call(p, "source_kind");
    var tails = linked ? Number(p.tails) || 0 : 0, fades = linked ? Number(p.fades) || 0 : 0, mine = linked ? p.my_reaction : null;
    var open = p.status === "pending" && p.game_status !== "live" && p.game_status !== "final" && Date.parse(p.start_utc) > Date.now();
    if (isOwn || !open) {
      return tails + fades ? '<p class="comm-react-sum muted small">' + tails + " tailed, " + fades + " faded" + (mine ? ". You " + (mine === "tail" ? "tailed" : "faded") + " it" : "") + "</p>" : "";
    }
    return '<div class="comm-react" role="group" aria-label="Create a pick based on this one">' + [["tail", "Tail", tails], ["fade", "Fade", fades]].map(function (x) {
      var on = mine === x[0];
      return '<button type="button" class="' + x[0] + (on ? " on" : "") + '" data-comm-act="react" data-pid="' + esc(p.id) + '" data-kind="' + x[0] + '">' + (on ? (x[0] === "tail" ? "Tailed" : "Faded") : x[1]) + (x[2] ? " <b>" + x[2] + "</b>" : "") + "</button>";
    }).join("") + "</div>";
  }

  function attributionHtml(p) {
    if (!p.source_username || ["tail","fade"].indexOf(p.source_kind) < 0) return "";
    return '<div class="comm-attribution"><span aria-hidden="true">↪</span> ' + (p.source_kind === "tail" ? "Tailed " : "Faded ") + '<button type="button" class="text-link" data-comm-act="filter-user" data-u="' + esc(p.source_username) + '">@' + esc(p.source_username) + '</button></div>';
  }

  function deletePick() {
    var d = cstate.delPick;
    if (!d || d.busy || !cstate.client) return;
    d.busy = true; d.error = ""; renderAll();
    cstate.client.rpc("delete_pick", { p_pick_id: d.id }).then(function (res) {
      if (cstate.delPick !== d) return;
      if (res.error) {
        d.busy = false;
        if (String(res.error.message || "").indexOf("PICK_LOCKED:") === 0) {
          eachCopy(d.id, function(p) { p.line_locked_at = p.line_locked_at || new Date().toISOString(); });
          cstate.delPick = null;
          notify(humanizeError(res.error.message));
          renderAll();
          return;
        }
        d.error = res.error.code === "PGRST202" ? "Deleting picks isn't on yet. It needs a site database update." : humanizeError(res.error.message);
        renderAll();
        return;
      }
      cstate.delPick = null;
      dropPicks(function (p) { return p.id === d.id; });
      notify("Pick deleted");
      renderAll();
      if (cstate.route) loadProfile(cstate.route);
    }).catch(function (e) {
      d.busy = false; d.error = humanizeError(e && e.message); renderAll();
    });
  }

  // Take picks off every list on screen.
  function dropPicks(gone) {
    var keep = function (p) { return !gone(p); };
    cstate.feed = cstate.feed.filter(keep);
    cstate.fresh = cstate.fresh.filter(keep);
    Object.keys(cstate.gameFeeds).forEach(function (k) { var g = cstate.gameFeeds[k]; if (g && g.items) g.items = g.items.filter(keep); });
  }

  function fmtRelTime(iso) {
    if (!iso) return "";
    var ts = Date.parse(iso);
    if (!isFinite(ts)) return "";
    var diff = Math.max(0, Math.floor((Date.now() - ts) / 1000));
    if (diff < 60) return "just now";
    if (diff < 3600) return Math.floor(diff / 60) + "m ago";
    if (diff < 86400) return Math.floor(diff / 3600) + "h ago";
    return Math.floor(diff / 86400) + "d ago";
  }

  function fmtStatusBadge(status, netUnits) {
    if (status === "won") return '<span class="comm-badge comm-won">Won ' + esc(fmtUnits(netUnits)) + "</span>";
    if (status === "lost") return '<span class="comm-badge comm-lost">Lost ' + esc(fmtUnits(netUnits)) + "</span>";
    if (status === "push") return '<span class="comm-badge comm-push">Push 0.00u</span>';
    if (status === "void") return '<span class="comm-badge comm-push">Void</span>';
    return '<span class="comm-badge comm-pending">Pending</span>';
  }

  function host() { return global.RussdexCommunityHost || {}; }
  function notifyHeaderAuth() {
    var h = host();
    if (typeof h.authChanged === "function") {
      try {
        h.authChanged({
          session: cstate.session || null,
          profile: cstate.profile || null,
          avatarHtml: cstate.profile ? avatar(cstate.profile, "xs") : ""
        });
      } catch (e) {}
    }
  }

  function avatar(p, size) {
    var name = String(p.username || "?"), hue = 0;
    for (var i = 0; i < name.length; i++) hue = (hue * 31 + name.charCodeAt(i)) % 360;
    var src = p.preview || (p.avatar_version && /^[0-9a-f-]{36}$/.test(p.user_id || "")
      ? SUPABASE_URL + "/storage/v1/object/public/avatars/" + p.user_id + "/avatar.jpg?v=" + Number(p.avatar_version) : "");
    return '<span class="comm-avatar ' + (size || "") + '" style="--h:' + hue + '" aria-hidden="true">' + esc(name.slice(0, 1).toUpperCase()) +
      (src ? '<img src="' + esc(src) + '" alt="" loading="lazy" onerror="this.remove()">' : "") + "</span>";
  }

  function badgeTier(b) { return (Array.isArray(b.goals) ? b.goals : []).filter(function (g) { return Number(g) > 0 && Number(b.value) >= Number(g); }).length; }
  function badgeMetal(tier, goals) { return !tier ? "none" : goals !== 1 && tier >= 3 ? "holo" : goals === 1 || tier >= 3 ? "gold" : tier === 2 ? "silver" : "bronze"; }
  function badgeStats(list) {
    var rows = (Array.isArray(list) ? list : []).filter(function (b) {
      return b && Object.prototype.hasOwnProperty.call(BADGES, b.id) && Array.isArray(b.goals) && b.goals.length && b.goals.every(function (v) { return Number(v) > 0 && isFinite(Number(v)); }) && isFinite(Number(b.value));
    });
    var next = rows.filter(function (b) { return badgeTier(b) < b.goals.length; }).map(function (b) {
      var goal = Number(b.goals[badgeTier(b)]), have = Math.max(0, Math.min(Number(b.value), goal));
      return { id: b.id, have: have, goal: goal, progress: have / goal, tier: badgeTier(b) };
    }).sort(function (a,b) { return b.progress - a.progress || a.goal - a.have - (b.goal - b.have); });
    return { rows: rows, earned: rows.filter(badgeTier).length, tiers: rows.reduce(function (n,b) { return n+badgeTier(b); },0), total: rows.reduce(function (n,b) { return n+b.goals.length; },0), next: next[0] };
  }
  function badgeMilestone(x) {
    if (!x) return "";
    return '<div class="comm-milestone">' + badgeIcon(x.id, x.tier, 3) + '<div><b>' + esc(BADGES[x.id][0]) + '</b><small>' + esc(BADGES[x.id][1]) + '</small><span class="comm-prog" role="progressbar" aria-label="' + esc(BADGES[x.id][0]) + '" aria-valuemin="0" aria-valuemax="' + x.goal + '" aria-valuenow="' + x.have + '"><i style="width:' + Math.round(x.progress * 100) + '%"></i></span></div><strong>' + x.have + '/' + x.goal + '</strong></div>';
  }
  function badgeIcon(id, tier, goals, size) {
    var b = BADGES[id];
    if (!b) return "";
    var metal = badgeMetal(tier, goals);
    return '<span class="comm-badge-icon ' + metal + " " + (size || "") + '"' + (size === "sm" ? ' title="' + esc(b[0]) + '" role="img" aria-label="Badge: ' + esc(b[0]) + '"' : ' aria-hidden="true"') + '><svg viewBox="0 0 24 24"><path d="' + b[3] + '"/></svg></span>';
  }

  function badgesHtml(u, list, own) {
    var progress = badgeStats(list); list = progress.rows;
    var got = list.filter(badgeTier), todo = list.filter(function (b) { return badgeTier(b) < b.goals.length; });
    if (!list.length || (!own && !got.length)) return "";
    // Closest to done first.
    var next = function (b) { return b.goals[badgeTier(b)]; };
    todo.sort(function (a, b) { return b.value / next(b) - a.value / next(a); });
    var html = '<section class="card comm-prof-card comm-trophy"><div class="comm-section-head"><h2>Badges</h2><span class="muted small">' + progress.earned + '/' + list.length + ' earned</span></div><div class="comm-trophy-progress"><span><b>' + progress.tiers + '</b> / ' + progress.total + ' badge tiers unlocked</span><span class="comm-prog" role="progressbar" aria-label="Badge tiers unlocked" aria-valuemin="0" aria-valuemax="' + progress.total + '" aria-valuenow="' + progress.tiers + '"><i style="width:' + Math.round(100 * progress.tiers/progress.total) + '%"></i></span></div>' +
      (own && progress.next ? '<div class="comm-next-badge"><small>Closest next tier</small>' + badgeMilestone(progress.next) + '</div>' : '') + (got.length ? '<div class="comm-badges">' + got.map(function (b) {
      var t = badgeTier(b), on = u.badge === b.id, inner = badgeIcon(b.id, t, b.goals.length) + "<b>" + esc(BADGES[b.id][0]) + "</b><small>" + (b.goals.length > 1 ? (b.goals[t - 1] === 1 ? "1 " + esc(BADGES[b.id][2].replace(/s$/, "")) : b.goals[t - 1] + " " + esc(BADGES[b.id][2])) : on && own ? "Shown" : "Earned") + "</small>";
      inner += '<span class="comm-tier-label ' + badgeMetal(t, b.goals.length) + '">' + (b.goals.length === 1 ? "Earned" : badgeMetal(t,b.goals.length)) + "</span>";
      return own ? '<button type="button" class="' + (on ? "on" : "") + '" data-comm-act="wear-badge" data-b="' + b.id + '" aria-pressed="' + on + '">' + inner + "</button>" : "<div>" + inner + "</div>";
    }).join("") + "</div>" : '<p class="muted small">Your first badge comes with your first graded pick.</p>');
    if (own && got.length) html += '<p class="muted small">Choose a badge to show beside your name on community posts. Tap it again to take it off.</p>';
    if (own && todo.length) {
      html += '<details class="comm-badge-next"' + (cstate.badgesOpen ? " open" : "") + '><summary data-comm-act="badge-list">' + plural(todo.length, "badge") + " to go for</summary><ul>" + todo.map(function (b) {
        var goal = next(b), have = Math.max(0, Math.min(Number(b.value), goal));
        return "<li>" + badgeIcon(b.id, badgeTier(b), b.goals.length) + "<div><b>" + esc(BADGES[b.id][0]) + "</b><small>" + esc(BADGES[b.id][1]) + '</small><i class="comm-prog"><i style="width:' + (100 * have / goal).toFixed(0) + '%"></i></i></div><span>' + have + " of " + goal + "</span></li>";
      }).join("") + '</ul><p class="muted small">Badges come from graded picks. Picks with your own line don\'t count, and bigger units never help.</p></details>';
    }
    return html + "</section>";
  }

  // Only earned badges appear in the profile header. Keep the worn badge first.
  function profileBadgeStrip(u, list, own) {
    var progress = badgeStats(list), earned = progress.rows.filter(badgeTier);
    if (!progress.rows.length || (!own && !earned.length)) return "";
    earned.sort(function (a, b) {
      return Number(b.id === u.badge) - Number(a.id === u.badge) || badgeTier(b) - badgeTier(a);
    });
    var label = earned.length ? plural(earned.length, "earned badge") : "Badge progress";
    return '<button type="button" class="comm-profile-badges" data-comm-act="profile-badges" aria-label="' + esc(label) + ' · view badges" aria-expanded="' + cstate.profileBadgesOpen + '" aria-controls="commProfileBadgePanel">' +
      (earned.length ? earned.slice(0, 3).map(function (b) { return badgeIcon(b.id, badgeTier(b), b.goals.length, "sm"); }).join("") +
        (earned.length > 3 ? '<span class="comm-badge-more">+' + (earned.length - 3) + '</span>' : '') : '<span>Badges</span>') + '</button>';
  }

  function profileBadgePanel(u, list, own) {
    var content = badgesHtml(u, list, own);
    return content ? '<div class="comm-profile-badge-panel" id="commProfileBadgePanel"' + (cstate.profileBadgesOpen ? "" : " hidden") + '>' + content + '</div>' : "";
  }

  function wearBadge(id) {
    var d = cstate.prof && cstate.prof.data;
    if (!d || !cstate.client || !BADGES[id]) return;
    var next = d.user.badge === id ? "" : id;
    cstate.client.rpc("set_badge", { p_badge: next }).then(function (res) {
      if (res.error) { notify(humanizeError(res.error.message)); return; }
      d.user.badge = next;
      if (cstate.profile) cstate.profile.badge = next;
      cstate.feed.forEach(function (p) { if (p.user_id === d.user.user_id) p.badge = next; });
      notify(next ? BADGES[id][0] + " now shows next to your name" : "Badge taken off");
      renderAll();
    }).catch(function (e) { notify(humanizeError(e && e.message)); });
  }

  function openUser(name) {
    if (typeof host().openUser === "function") { host().openUser(name); return; }
    cstate.userFilter = name;
    cstate.tab = "latest";
    loadFeed(true);
  }

  function notify(msg) {
    if (global.RussdexCommunityHost && typeof global.RussdexCommunityHost.toast === "function") {
      global.RussdexCommunityHost.toast(msg);
    }
  }

  var INIT_TIMEOUT_MS = 8000;
  var RPC_TIMEOUT_MS = 12000;
  function withTimeout(promise, ms, message) {
    var timer = null;
    return new Promise(function (resolve, reject) {
      if (typeof global.setTimeout === "function") {
        timer = global.setTimeout(function () {
          timer = null;
          reject(new Error(message || "Request timed out."));
        }, ms);
      }
      Promise.resolve(promise).then(function (val) {
        if (timer != null && typeof global.clearTimeout === "function") global.clearTimeout(timer);
        resolve(val);
      }, function (err) {
        if (timer != null && typeof global.clearTimeout === "function") global.clearTimeout(timer);
        reject(err);
      });
    });
  }

  // Bypass browser navigator.locks so frozen background tabs (e.g. Android Chrome) cannot deadlock auth/RPC calls.
  // gotrue-js still serializes auth operations in-process via lockAcquired / pendingInLock.
  function inProcessAuthLock(_name, _acquireTimeout, fn) {
    return fn();
  }

  function timedSupabaseFetch(url, options) {
    var baseFetch = global.fetch;
    if (typeof baseFetch !== "function") return Promise.reject(new Error("fetch unavailable"));
    if (typeof global.AbortController !== "function" || typeof global.setTimeout !== "function") {
      return baseFetch(url, options);
    }
    var ctrl = new global.AbortController();
    var opts = {};
    if (options && typeof options === "object") {
      for (var k in options) {
        if (Object.prototype.hasOwnProperty.call(options, k)) opts[k] = options[k];
      }
    }
    var outerSignal = opts.signal;
    var onOuterAbort = null;
    if (outerSignal) {
      if (outerSignal.aborted) ctrl.abort();
      else if (typeof outerSignal.addEventListener === "function") {
        onOuterAbort = function () { ctrl.abort(); };
        outerSignal.addEventListener("abort", onOuterAbort, { once: true });
      }
    }
    opts.signal = ctrl.signal;
    var timer = global.setTimeout(function () { ctrl.abort(); }, RPC_TIMEOUT_MS);
    var cleanup = function () {
      if (typeof global.clearTimeout === "function") global.clearTimeout(timer);
      if (outerSignal && onOuterAbort && typeof outerSignal.removeEventListener === "function") {
        outerSignal.removeEventListener("abort", onOuterAbort);
      }
    };
    return Promise.resolve().then(function () {
      return baseFetch(url, opts);
    }).then(function (res) { cleanup(); return res; }, function (err) { cleanup(); throw err; });
  }

  function fetchPublicRpc(fnName, params) {
    if (typeof global.fetch !== "function") return Promise.reject(new Error("fetch unavailable"));
    return timedSupabaseFetch(SUPABASE_URL + "/rest/v1/rpc/" + encodeURIComponent(fnName), {
      method: "POST",
      headers: {
        apikey: SUPABASE_PUBLISHABLE_KEY,
        Authorization: "Bearer " + SUPABASE_PUBLISHABLE_KEY,
        "Content-Type": "application/json"
      },
      body: JSON.stringify(params || {})
    }).then(function (r) {
      return r.text().then(function (txt) {
        var body = null;
        try { body = txt ? JSON.parse(txt) : null; } catch (e) {}
        if (!r.ok) {
          return { error: { code: (body && body.code) || ("HTTP_" + r.status), message: (body && body.message) || ("HTTP " + r.status) } };
        }
        return { data: body, error: null };
      });
    });
  }

  function formatProfDetail(err) {
    if (!err) return "";
    var raw = "";
    if (typeof err === "string") raw = err;
    else if (err.code && err.message) raw = String(err.code) + ": " + String(err.message);
    else if (err.message) raw = String(err.message);
    else raw = String(err);
    raw = raw.replace(/\s+/g, " ").trim();
    return raw.length > 180 ? raw.slice(0, 177) + "…" : raw;
  }

  function loadSdk() {
    if (cstate.client) return Promise.resolve(cstate.client);
    if (cstate.sdkPromise) return cstate.sdkPromise;
    cstate.sdkPromise = withTimeout(new Promise(function (resolve, reject) {
      function initClient() {
        try {
          if (!global.supabase || typeof global.supabase.createClient !== "function") {
            return reject(new Error("Supabase client unavailable"));
          }
          var clientOpts = {
            auth: {
              persistSession: true,
              autoRefreshToken: true,
              detectSessionInUrl: false,
              flowType: "pkce",
              lock: inProcessAuthLock
            }
          };
          if (typeof global.fetch === "function") {
            clientOpts.global = { fetch: timedSupabaseFetch };
          }
          cstate.client = global.supabase.createClient(SUPABASE_URL, SUPABASE_PUBLISHABLE_KEY, clientOpts);
          resolve(cstate.client);
        } catch (e) {
          reject(e);
        }
      }
      if (global.supabase && typeof global.supabase.createClient === "function") {
        initClient();
        return;
      }
      var s = document.createElement("script");
      s.src = SUPABASE_SDK_URL;
      s.async = true;
      s.crossOrigin = "anonymous";
      s.integrity = SUPABASE_SDK_SRI;
      s.onload = initClient;
      s.onerror = function () { reject(new Error("Could not load Supabase client")); };
      document.head.appendChild(s);
    }), RPC_TIMEOUT_MS, "Could not load Supabase client").catch(function (e) {
      cstate.sdkPromise = null;
      throw e;
    });
    return cstate.sdkPromise;
  }

  var authReturn = global.RussdexCommunityAuthReturn || null;
  var initPromise = null;

  function authErrorHtml() {
    return cstate.authError ? '<p class="comm-err" role="alert">' + esc(cstate.authError) + "</p>" : "";
  }

  function init() {
    if (cstate.ready) return Promise.resolve();
    if (cstate.demoData) {
      cstate.ready = true;
      return Promise.resolve();
    }
    if (initPromise) return initPromise;
    initPromise = loadSdk().then(function (client) {
      client.auth.onAuthStateChange(function (_event, session) {
        var previousUid = cstate.session && cstate.session.user && cstate.session.user.id;
        cstate.session = session || null;
        var nextUid = session && session.user ? session.user.id : null;
        var wasReports = cstate.tab === "reports";
        if (!nextUid || (modState.uid && modState.uid !== nextUid)) resetModeration();
        if (!nextUid || previousUid !== nextUid) {
          cstate.profile = null;
          cstate.followingSet = {};
          cstate.clubhouse = null;
        }
        // Remove protected moderator markup immediately on account changes.
        if (wasReports && !canModerate()) renderCommunityRoot();
        // Supabase holds its auth lock while invoking this callback. No
        // Supabase calls may run here, including calls from render helpers.
        // Use a new macrotask rather than a promise microtask.
        global.setTimeout(function () {
          var currentUid = cstate.session && cstate.session.user ? cstate.session.user.id : null;
          if (currentUid !== nextUid) return;
          if (nextUid) {
            refreshProfile().then(function () { renderAll(); loadClubhouse(true); });
          } else {
            renderAll(); loadClubhouse(true);
          }
        }, 0);
      });
      var exchange = Promise.resolve();
      if (authReturn && !authReturn.done) {
        if (authReturn.error) {
          cstate.authError = authReturn.error;
        } else if (authReturn.code) {
          var code = authReturn.code;
          authReturn.code = "";
          exchange = Promise.resolve().then(function () {
            return client.auth.exchangeCodeForSession(code);
          }).then(function (res) {
            if (!res || res.error || !res.data || !res.data.session) {
              cstate.authError = "Google sign-in didn't complete. Please try again in the same browser.";
            } else {
              cstate.authError = "";
            }
          }).catch(function () {
            cstate.authError = "Google sign-in didn't complete. Please try again.";
          });
        }
      }
      return exchange.then(function () {
        if (authReturn) authReturn.done = true;
        return withTimeout(client.auth.getSession(), INIT_TIMEOUT_MS, "Session check timed out.")
          .catch(function () { return { data: { session: null } }; });
      }).then(function (res) {
        cstate.ready = true;
        cstate.session = (res && res.data && res.data.session) || null;
        if (cstate.session && cstate.session.user) {
          return withTimeout(refreshProfile(), INIT_TIMEOUT_MS, "Account sync timed out.").catch(function () {});
        }
        resetModeration();
      });
    }).then(function () {
      initPromise = null;
      renderAll();
    }, function (e) {
      initPromise = null;
      if (authReturn && !authReturn.done) {
        authReturn.done = true;
        authReturn.code = "";
        cstate.authError = "Google sign-in couldn't be completed because the community service is unavailable. Please try again.";
        renderAll();
      }
      throw e;
    });
    return initPromise;
  }

  function refreshProfile() {
    refreshModeration();
    if (!cstate.client || !cstate.session || !cstate.session.user) {
      cstate.profile = null;
      cstate.followingSet = {};
      return Promise.resolve();
    }
    var uid = cstate.session.user.id;
    return Promise.all([
      cstate.client.from("profiles").select("*").eq("user_id", uid).maybeSingle(),
      cstate.client.from("follows").select("followed_id").eq("follower_id", uid)
    ]).then(function (results) {
      if (!cstate.session || !cstate.session.user || cstate.session.user.id !== uid) return;
      cstate.profile = (results[0] && results[0].data) || null;
      var fset = {};
      var rows = (results[1] && results[1].data) || [];
      for (var i = 0; i < rows.length; i++) fset[rows[i].followed_id] = true;
      cstate.followingSet = fset;
    }).catch(function () {});
  }

  function signInWithGoogle() {
    cstate.authError = "";
    return init().then(function () {
      if (!cstate.client) return;
      var redirectTo = global.location.origin + global.location.pathname;
      return cstate.client.auth.signInWithOAuth({
        provider: "google",
        options: { redirectTo: redirectTo }
      });
    }).then(function (res) {
      if (res && res.error) {
        cstate.authError = res.error.message || "Google sign-in is not configured yet.";
        renderAll();
      }
    }).catch(function (e) {
      cstate.authError = (e && e.message) || "Could not start Google sign-in.";
      renderAll();
    });
  }

  function signOut() {
    if (!cstate.client) return;
    cstate.client.auth.signOut().then(function () {
      cstate.session = null;
      resetModeration();
      cstate.profile = null;
      cstate.followingSet = {};
      cstate.confirmDelete = false;
      notify("Signed out");
      renderAll();
    });
  }

  function submitUsername(raw) {
    var clean = String(raw || "").trim();
    if (!/^[A-Za-z0-9_]{3,20}$/.test(clean)) {
      cstate.usernameError = "Use 3–20 letters, numbers, or underscores.";
      renderAll();
      return;
    }
    cstate.usernameBusy = true;
    cstate.usernameError = "";
    renderAll();
    init().then(function () {
      return cstate.client.rpc("set_username", { p_username: clean });
    }).then(function (res) {
      cstate.usernameBusy = false;
      if (res.error) {
        cstate.usernameError = humanizeError(res.error.message);
      } else {
        cstate.profile = res.data;
        cstate.usernameInput = "";
        notify("Username saved: @" + res.data.username);
        openEditor();
      }
      renderAll();
    }).catch(function (e) {
      cstate.usernameBusy = false;
      cstate.usernameError = humanizeError(e && e.message);
      renderAll();
    });
  }

  function humanizeError(msg) {
    var s = String(msg || "Something went wrong.");
    var idx = s.indexOf(": ");
    if (/^(INVALID_USERNAME|USERNAME_RESERVED|USERNAME_TAKEN|ACCOUNT_BANNED|USERNAME_LOCKED|PROFILE_REQUIRED|INVALID_MARKET|DAILY_CAP_REACHED|GAME_NOT_FOUND|GAME_NOT_SCHEDULED|GAME_STARTED|GAME_OVER|NOT_LIVE|SCORE_CHANGED|INVALID_BIO|INVALID_TEAM|AVATAR_LOCKED|AVATAR_MISSING|INVALID_UNITS|INVALID_NOTE|INVALID_LINE|PICK_NOT_FOUND|PICK_LOCKED|INVALID_REACTION|INVALID_BADGE|INVALID_TEXT|INVALID_GROUP|INVALID_PICK|GROUP_NOT_FOUND|CHAT_CLOSED|SLOW_DOWN|PROTECTED_USER|QUOTE_NOT_FOUND|QUOTE_STALE|ALREADY_PICKED|FORBIDDEN):/.test(s)) {
      return s.slice(idx + 2);
    }
    if (s.indexOf("PRICE_CHANGED|") === 0) {
      var parts = s.split("|");
      return "Line moved to " + (parts[1] ? parts[1] + " " : "") + fmtPrice(parts[2]) + " (" + (parts[3] || "Market") + "). Tap Post again to lock the updated price.";
    }
    return s;
  }

  // ----- Members: everyone with a public profile. Never an email address. -----
  var memSeq = 0, memTimer = null, MEMBERS = 30;
  function onMembers() { return cstate.tab === "members" && !cstate.route && !cstate.userFilter; }
  function loadMembers(more) {
    var m = cstate.members, seq = ++memSeq;
    if (!more) m.rows = [];
    m.loading = true; m.error = ""; renderMembers();
    return init().then(function () {
      return withTimeout(cstate.client.rpc("get_members", { p_sort: m.sort, p_search: m.search, p_limit: MEMBERS, p_offset: m.rows.length }), RPC_TIMEOUT_MS, "Members took too long to load. Try again.");
    }).then(function (res) {
      if (seq !== memSeq) return;
      m.loading = false;
      if (res.error) m.error = res.error.code === "PGRST202" ? "The members page isn't on yet. It needs a site database update." : humanizeError(res.error.message);
      else {
        var known = {}, got = res.data || [];
        m.rows.forEach(function (r) { known[r.user_id] = true; });
        m.rows = m.rows.concat(got.filter(function (r) { return !known[r.user_id]; }));
        m.total = got.length ? Number(got[0].member_count) : more ? m.rows.length : 0;
      }
      renderMembers();
    }).catch(function (e) { if (seq !== memSeq) return; m.loading = false; m.error = humanizeError(e && e.message); renderMembers(); });
  }
  function membersList() {
    var m = cstate.members, uid = cstate.session && cstate.session.user ? cstate.session.user.id : null;
    var rows = m.rows.map(function (r) {
      var graded = Number(r.wins) + Number(r.losses) + Number(r.pushes), units = Number(r.net_units || 0), on = !!cstate.followingSet[r.user_id], joined = "";
      try { joined = new Intl.DateTimeFormat("en-US", { month: "short", year: "numeric" }).format(new Date(r.joined)); } catch (e) {}
      return '<li><button type="button" class="comm-user-btn" data-comm-act="filter-user" data-u="' + esc(r.username) + '">' + avatar(r, "sm") + "<span><b>" + esc(r.username) + "</b><small>" + (joined ? "Joined " + esc(joined) + " · " : "") + plural(Number(r.follower_count), "follower") + "</small></span></button>" +
        '<span class="comm-member-end"><span class="comm-member-rec">' + (graded ? "<b>" + esc(rec({ w: r.wins, l: r.losses, p: r.pushes })) + '</b><small class="' + tone(units) + '">' + esc(fmtUnits(units)) + "</small>" : '<small class="muted">No graded picks</small>') + "</span>" +
        (uid && cstate.profile && uid !== r.user_id ? '<button type="button" class="comm-follow-btn' + (on ? " on" : "") + '" data-comm-act="toggle-follow" data-uid="' + esc(r.user_id) + '">' + (on ? "Following" : "Follow") + "</button>" : "") + "</span></li>";
    }).join("");
    return (rows ? '<ul class="comm-people comm-members">' + rows + "</ul>" : "") + (m.error ? '<p class="err">' + esc(m.error) + '</p><button type="button" class="btn comm-sm-btn" data-comm-act="retry-members">Try again</button>' : m.loading ? '<p class="loading">Loading members…</p>' : !rows ? '<p class="muted">' + (m.search ? "No member has that in their name." : "No members yet.") + "</p>" : "") +
      (!m.loading && !m.error && m.rows.length < m.total ? '<div class="comm-more-wrap"><button type="button" class="btn comm-more-btn" data-comm-act="more-members">Show more</button></div>' : "");
  }
  function membersHtml() {
    var m = cstate.members, sorts = [["new", "Newest"], ["picks", "Most picks"], ["followers", "Most followed"], ["name", "A to Z"]];
    return '<section class="card comm-members-card"><h2>Club members</h2><label class="sr-only" for="commMemberSearch">Find a member</label><input type="search" id="commMemberSearch" maxlength="20" autocomplete="off" placeholder="Find a member" value="' + esc(m.search) + '">' +
      '<div class="seg comm-member-sort" role="group" aria-label="Sort members">' + sorts.map(function (s) { return '<button type="button" data-comm-act="sort-members" data-k="' + s[0] + '" aria-pressed="' + (m.sort === s[0]) + '">' + s[1] + "</button>"; }).join("") + '</div><div id="commMembers" aria-live="polite">' + membersList() + "</div></section>";
  }
  // Only the list is redrawn, so typing in the search box is never interrupted.
  function renderMembers() {
    if (!onMembers()) return;
    var el = typeof document !== "undefined" && document.getElementById("commMembers");
    if (el) el.innerHTML = membersList(); else renderCommunityRoot();
  }

  // ----- Daily email: off until someone turns it on -----
  function loadDailyEmail() {
    var uid = cstate.session && cstate.session.user ? cstate.session.user.id : null, d = cstate.daily;
    if (!uid || cstate.demoData || !cstate.client || d.uid === uid) return;      // asked once per sign-in, even if it can't be read
    d = cstate.daily = { uid: uid, ready: false, on: false, busy: false, error: "" };
    Promise.resolve(cstate.client.rpc("get_daily_email")).then(function (res) {
      if (cstate.daily !== d) return;
      d.ready = !!res && !res.error && typeof res.data === "boolean"; d.on = d.ready && res.data;      // if it can't be read, the switch isn't shown
      if (d.ready) renderCommunityRoot();
    }).catch(function () {});
  }
  function setDailyEmail() {
    var d = cstate.daily;
    if (!d.ready || d.busy) return;
    var want = !d.on; d.busy = true; d.error = ""; renderCommunityRoot();
    Promise.resolve(cstate.client.rpc("set_daily_email", { p_on: want })).then(function (res) {
      if (res.error) d.error = humanizeError(res.error.message); else d.on = res.data === true;
    }).catch(function () { d.error = "That didn't save. Try again."; }).then(function () { d.busy = false; if (cstate.daily === d) renderCommunityRoot(); });
  }
  function dailyEmailHtml() {
    var d = cstate.daily, uid = cstate.session && cstate.session.user ? cstate.session.user.id : null;
    if (!uid || !cstate.profile || d.uid !== uid || !d.ready) return "";
    return '<section class="card comm-daily"><div><h2>Daily email</h2><p class="muted small">' + (d.on ? "You're signed up. We'll send it to your Google sign-in address once emails start." : "Top picks, best games, yesterday's results and the club leaderboard, around 11 AM ET. Emails haven't started yet, but you can sign up now.") + ' Turn it off any time.</p>' + (d.error ? '<p class="comm-err" role="alert">' + esc(d.error) + "</p>" : "") + "</div>" +
      '<button type="button" class="btn comm-sm-btn' + (d.on ? "" : " primary") + '" data-comm-act="daily-email"' + (d.busy ? " disabled" : "") + ">" + (d.busy ? "Saving…" : d.on ? "Turn off" : "Email me daily") + "</button></section>";
  }

  var feedSeq = 0;
  function loadFeed(reset) {
    if (cstate.demoData) {
      cstate.feedLoading = false;
      cstate.feedError = "";
      var src = cstate.tab === "following" ? (cstate.demoData.following || []) : (cstate.demoData.latest || []);
      var demoParlays = cstate.tab === "following" ? (cstate.demoData.followingParlays || cstate.demoData.parlays || []) : (cstate.demoData.parlays || []);
      if (cstate.userFilter) {
        src = (cstate.demoData.latest || []).filter(function (x) { return x.username.toLowerCase() === cstate.userFilter.toLowerCase(); });
        demoParlays = (cstate.demoData.parlays || []).filter(function (x) { return x.username.toLowerCase() === cstate.userFilter.toLowerCase(); });
      }
      cstate.feed = src.concat(demoParlays).sort(function (a, b) { return String(b.created_at || "").localeCompare(String(a.created_at || "")); });
      cstate.feedHasMore = false;
      renderAll();
      return Promise.resolve();
    }
    if (cstate.feedLoading && !reset) return Promise.resolve();
    var seq = ++feedSeq;
    if (reset) {
      cstate.fresh = [];
      cstate.feed = [];
      cstate.feedCursor = null;
      cstate.feedHasMore = false;
    }
    cstate.feedLoading = true;
    cstate.feedError = "";
    renderAll();

    return init().then(function () {
      if (reset) loadClubhouse(false);
      var mode = cstate.userFilter ? "user" : (cstate.tab === "following" ? "following" : "latest");
      if (mode === "following" && !cstate.session) {
        cstate.feedLoading = false;
        cstate.feed = [];
        cstate.feedHasMore = false;
        renderAll();
        return;
      }
      var params = {
        p_mode: mode,
        p_limit: PAGE_SIZE,
        p_before_created_at: cstate.feedCursor ? cstate.feedCursor.created_at : null,
        p_before_id: cstate.feedCursor ? cstate.feedCursor.id : null,
        p_game_id: null,
        p_username: cstate.userFilter || null
      };
      var parlayParams = {
        p_mode: mode,
        p_limit: PAGE_SIZE,
        p_before_created_at: cstate.feedCursor ? cstate.feedCursor.created_at : null,
        p_before_id: null,
        p_username: cstate.userFilter || null
      };
      var parlayReq = withTimeout(Promise.resolve(cstate.client.rpc("get_community_parlays", parlayParams)), RPC_TIMEOUT_MS, "Parlays took too long to load.").then(
        function (r) { return (r && !r.error && Array.isArray(r.data)) ? r.data : []; },
        function () { return []; }
      );
      return Promise.all([
        withTimeout(cstate.client.rpc("get_community_feed", params), RPC_TIMEOUT_MS, "Picks took too long to load. Try again."),
        parlayReq
      ]).then(function (pair) {
        var res = pair[0], parlayRows = pair[1] || [];
        if (seq !== feedSeq) return;
        cstate.feedLoading = false;
        if (res.error) {
          cstate.feedError = humanizeError(res.error.message);
        } else {
          var rows = res.data || [];
          var merged = (reset ? [] : cstate.feed).concat(rows, parlayRows);
          var seen = Object.create(null);
          merged = merged.filter(function (item) {
            var k = (item.kind === "parlay" ? "pa:" : "pk:") + item.id;
            if (seen[k]) return false;
            seen[k] = true;
            return true;
          }).sort(function (a, b) {
            return String(b.created_at || "").localeCompare(String(a.created_at || ""));
          });
          cstate.feed = merged;
          cstate.feedHasMore = rows.length === PAGE_SIZE;
          if (rows.length) {
            var last = rows[rows.length - 1];
            cstate.feedCursor = { created_at: last.created_at, id: last.id };
          }
        }
        renderAll();
      });
    }).catch(function (e) {
      if (seq !== feedSeq) return;
      cstate.feedLoading = false;
      cstate.feedError = humanizeError(e && e.message);
      renderAll();
    });
  }

  var lbSeq = 0;
  function loadLeaderboard() {
    var seq = ++lbSeq, period = cstate.lbPeriod;
    if (cstate.demoData) {
      cstate.lbLoading = false;
      cstate.lbError = "";
      cstate.leaderboard = (cstate.demoData.leaderboard && cstate.demoData.leaderboard[cstate.lbPeriod]) || [];
      renderAll();
      return Promise.resolve();
    }
    cstate.lbLoading = true;
    cstate.lbError = "";
    renderAll();
    return init().then(function () {
      return cstate.client.rpc("get_leaderboard", { p_period: period, p_limit: 50 });
    }).then(function (res) {
      if (seq !== lbSeq || period !== cstate.lbPeriod) return;
      cstate.lbLoading = false;
      if (res.error) cstate.lbError = humanizeError(res.error.message);
      else cstate.leaderboard = res.data || [];
      renderAll();
    }).catch(function (e) {
      if (seq !== lbSeq || period !== cstate.lbPeriod) return;
      cstate.lbLoading = false;
      cstate.lbError = humanizeError(e && e.message);
      renderAll();
    });
  }

  function loadGameFeed(gameId) {
    if (!gameId) return Promise.resolve();
    if (cstate.demoData) {
      var list = (cstate.demoData.gameFeeds && cstate.demoData.gameFeeds[gameId]) || (cstate.demoData.latest || []).slice(0, 3);
      cstate.gameFeeds[gameId] = { loading: false, error: "", items: list, loaded: true };
      renderGameSection(gameId);
      return Promise.resolve();
    }
    cstate.gameFeeds[gameId] = { loading: true, error: "", items: [], loaded: false };
    renderGameSection(gameId);
    return init().then(function () {
      return cstate.client.rpc("get_community_feed", {
        p_mode: "game",
        p_limit: PAGE_SIZE,
        p_game_id: gameId
      });
    }).then(function (res) {
      if (res.error) {
        cstate.gameFeeds[gameId] = { loading: false, error: humanizeError(res.error.message), items: [], loaded: true };
      } else {
        cstate.gameFeeds[gameId] = { loading: false, error: "", items: res.data || [], loaded: true };
      }
      renderGameSection(gameId);
    }).catch(function (e) {
      cstate.gameFeeds[gameId] = { loading: false, error: humanizeError(e && e.message), items: [], loaded: true };
      renderGameSection(gameId);
    });
  }

  function toggleFollow(targetUserId) {
    if (!cstate.session || !cstate.profile) {
      notify("Sign in and pick a username to follow people.");
      return;
    }
    if (targetUserId === cstate.session.user.id) return;
    var isFollowing = !!cstate.followingSet[targetUserId];
    var op = isFollowing
      ? cstate.client.from("follows").delete().eq("follower_id", cstate.session.user.id).eq("followed_id", targetUserId)
      : cstate.client.from("follows").insert({ follower_id: cstate.session.user.id, followed_id: targetUserId });
    op.then(function (res) {
      if (res.error) {
        notify(humanizeError(res.error.message));
      } else {
        if (isFollowing) delete cstate.followingSet[targetUserId];
        else cstate.followingSet[targetUserId] = true;
        notify(isFollowing ? "Unfollowed" : "Following");
        renderAll();
      }
    });
  }

  var postSeq = 0, rulesCache = null;
  // Bound reads even if the SDK or a mobile connection never settles. Never
  // use this wrapper for a write: a timed-out write might still succeed.
  function pickRead(task, message) {
    if (typeof global.setTimeout !== "function" || typeof global.clearTimeout !== "function") {
      return Promise.resolve().then(function () { return task(null); });
    }
    var controller = typeof global.AbortController === "function" ? new global.AbortController() : null;
    return new Promise(function (resolve, reject) {
      var timer = global.setTimeout(function () {
        reject(new Error(message));
        if (controller) controller.abort();
      }, PICK_LOAD_TIMEOUT_MS);
      Promise.resolve().then(function () { return task(controller && controller.signal); }).then(function (data) {
        global.clearTimeout(timer); resolve(data);
      }, function (error) {
        global.clearTimeout(timer); reject(error);
      });
    });
  }

  function abortable(query, signal) {
    return signal && typeof query.abortSignal === "function" ? query.abortSignal(signal) : query;
  }

  // A game being played gets the sportsbook's live line, read by the database when asked. UFC has none.
  function inPlay(g) {
    var start = Date.parse((g || {}).start_utc);
    return !!g && g.sport !== "ufc" && isFinite(start) && start <= Date.now() && start > Date.now() - 6 * 36e5 && ["final", "canceled", "postponed"].indexOf(g.status || g.game_status || "") < 0;
  }

  function liveScore(x, away, home) {
    var score = x.away_score != null && x.home_score != null ? away + " " + x.away_score + ", " + home + " " + x.home_score : "";
    return [score, x.detail].filter(Boolean).join(" · ");
  }

  function resetPostDraft() {
    cstate.postLive = null;
    cstate.postQuotes = [];
    cstate.postSelectedKey = "";
    cstate.postUnits = "1";
    cstate.postDecimal = false;
    cstate.postRulesLoading = false;
    cstate.postRulesError = false;
    cstate.postNote = "";
    cstate.postNoteOpen = false;
    cstate.postMarket = "";
    cstate.postOwn = null;
    cstate.postError = "";
    cstate.postMessage = "";
    cstate.postLoading = true;
    cstate.postResetScroll = true;
  }

  function openPostPicker() {
    if (cstate.postSubmitting) return;
    var seq = ++postSeq;
    resetPostDraft();
    cstate.postGameId = null;
    cstate.postPicker = true;
    cstate.postGameMeta = cstate.postSource = null;
    cstate.postGames = [];
    cstate.postSearch = "";
    cstate.postSport = "all";
    renderPostModal();
    function done(rows, error) {
      if (seq !== postSeq) return;
      cstate.postLoading = false;
      cstate.postError = error || "";
      cstate.postGames = rows || [];
      renderPostModal();
    }
    if (cstate.demoData) { done(cstate.demoData.postGames || []); return; }
    return pickRead(function (signal) { return init().then(function () {
      var now = Date.now();
      var query = cstate.client.from("games").select("game_id,sport,away_abbr,home_abbr,away_name,home_name,start_utc,status,raw_status,quotes!inner(market,updated_at)")
        .eq("status", "scheduled").gt("start_utc", new Date(now).toISOString())
        .eq("quotes.is_stale", false).gte("quotes.updated_at", new Date(now - 90 * 60000).toISOString())
        .order("start_utc").limit(300);
      // Games being played are an extra: if they can't be read, upcoming ones still show.
      var playing = Promise.resolve().then(function () {
        return cstate.client.from("games").select("game_id,sport,away_abbr,home_abbr,away_name,home_name,start_utc,status,raw_status")
          .in("status", ["scheduled", "live"]).lte("start_utc", new Date(now).toISOString()).gt("start_utc", new Date(now - 5 * 36e5).toISOString())
          .order("start_utc", { ascending: false }).limit(60);
      }).then(function (q) { return q; }).catch(function () { return {}; });
      return Promise.all([abortable(query, signal), playing]);
    }); }, "Matchups are taking too long to load. Please retry.").then(function (both) {
      var res = both[0], P = global.RussdexPregame;
      var candidates = (both[1] || {}).data || [];
      var live = candidates.filter(inPlay);
      if (res.error && !live.length && !candidates.some(function(g){return g.sport === "ufc";})) { done([], humanizeError(res.error.message)); return; }
      var now = Date.now();
      var upcoming = (res.data || []).filter(function(g) {
        var start = Date.parse(g.start_utc), maxAge = start - now < 3 * 3600000 ? 45 : 90;
        return start > now && (!P || !P.closed(g)) && (g.quotes || []).some(function(q) { return Date.parse(q.updated_at) >= now - maxAge * 60000; });
      });
      if (!P) { done(live.concat(upcoming)); return; }
      // Show the list immediately; update labels only when ESPN confirms a delayed start.
      var delayedCandidates = candidates.filter(function(g) {
        var t = Date.parse(g.start_utc);
        return isFinite(t) && t <= now && now - t < 9 * 3600000 && !P.closed(g);
      });
      done(live.concat(upcoming));
      delayedCandidates.forEach(function(g) {
        P.check(g, false).then(function(open) {
          if (seq !== postSeq || !cstate.postPicker || !open) return;
          if (!cstate.postGames.some(function(x){return x.game_id === g.game_id;})) cstate.postGames.push(g);
          updatePickerPregameList();
        });
      });
    }).catch(function(e) { done([], humanizeError(e && e.message)); });
  }

  function updatePickerPregameList() {
    if (typeof document === "undefined") return;
    var el = document.getElementById("commGameList");
    if (el) el.innerHTML = pickerRowsHtml();
    else if (cstate.postPicker && cstate.postGames.length && !cstate.postError) renderPostModal();
  }

  function pickerRowsHtml() {
    var term = cstate.postSearch.toLowerCase().trim();
    var rows = cstate.postGames.filter(function(g) {
      return (cstate.postSport === "all" || g.sport === cstate.postSport) &&
        (!term || [g.away_name, g.home_name, g.away_abbr, g.home_abbr, sportName(g.sport)].join(" ").toLowerCase().indexOf(term) >= 0);
    });
    if (!rows.length) return '<p class="muted small">No matchups with current lines match your search.</p>';
    return rows.map(function(g) {
      var aLogo = composerLogoHtml(g.sport, g.away_abbr, g.away_name, "sm");
      var hLogo = composerLogoHtml(g.sport, g.home_abbr, g.home_name, "sm");
      return '<button type="button" class="comm-pick-game" data-comm-act="choose-post-game" data-gid="' + esc(g.game_id) + '"><span class="comm-pick-game-logos">' + aLogo + hLogo + '</span><span class="comm-pick-game-info"><b>' + esc((g.away_name || g.away_abbr) + " @ " + (g.home_name || g.home_abbr)) + '</b><small>' + (inPlay(g) && !(global.RussdexPregame && global.RussdexPregame.delayed(g, false)) ? '<em class="comm-live-tag">Live</em> ' + esc(sportName(g.sport)) : esc(sportName(g.sport) + " · " + startLabel(g.start_utc))) + '</small></span><span class="comm-pick-game-chev" aria-hidden="true">›</span></button>';
    }).join("");
  }

  function startLabel(value) {
    var d = new Date(value);
    if (!isFinite(d.getTime())) return "";
    return d.toLocaleString("en-US", {timeZone:"America/New_York", weekday:"short", month:"short", day:"numeric", hour:"numeric", minute:"2-digit"}) + " ET";
  }

  function openPostModal(gameId, opts) {
    if (cstate.postSubmitting) return;
    opts = opts || {};
    var seq = ++postSeq;
    resetPostDraft();
    cstate.postGameId = gameId;
    cstate.postPicker = false;
    cstate.postGameMeta = opts.game || (host().gameInfo ? host().gameInfo(gameId) : null);
    cstate.postSource = opts.source || null;
    var P = global.RussdexPregame;
    if (P && !cstate.demoData) {
      var meta = cstate.postGameMeta;
      var metaStart = Date.parse((meta || {}).start_utc || "");
      if (!meta && !opts.pregameChecked) {
        renderPostModal();
        return pickRead(function (signal) {
          return init().then(function () {
            return abortable(cstate.client.from("games").select("game_id,sport,away_abbr,home_abbr,away_name,home_name,start_utc,status,raw_status").eq("game_id", gameId).limit(1), signal);
          });
        }, "Matchups are taking too long to load. Please retry.").then(function (res) {
          if (seq !== postSeq) return;
          var found = res && !res.error && res.data && res.data[0];
          if (found) return openPostModal(gameId, Object.assign({}, opts, {game:found}));
          cstate.postLoading = false;
          cstate.postError = res && res.error ? humanizeError(res.error.message || "") : "Game not found in synced slate.";
          renderPostModal();
        }).catch(function (e) {
          if (seq !== postSeq) return;
          cstate.postLoading = false; cstate.postError = humanizeError(e && e.message); renderPostModal();
        });
      }
      if (meta && !opts.pregameChecked && isFinite(metaStart) && metaStart <= Date.now()) {
        renderPostModal();
        return P.check(meta, false).then(function (open) {
          if (seq !== postSeq) return;
          if (open) return openPostModal(gameId, Object.assign({}, opts, {game:meta, pregameChecked:true}));
          if (!cstate.postSource && inPlay(meta)) return loadLiveLine(gameId, seq);
          cstate.postLoading = false;
          cstate.postError = "Pregame picks are locked. The game has started or its pregame status could not be verified.";
          renderPostModal();
        });
      }
      if (meta && P.closed(meta) && (!isFinite(metaStart) || metaStart > Date.now())) {
        cstate.postLoading = false;
        cstate.postError = "Pregame picks are locked for this game.";
        renderPostModal();
        return;
      }
      if (meta) watchPregame(gameId, seq);
    } else if (!cstate.postSource && inPlay(cstate.postGameMeta) && !cstate.demoData) { loadLiveLine(gameId, seq); return; }
    renderPostModal();

    function done(rows, decimal, error) {
      if (seq !== postSeq) return;
      cstate.postLoading = false;
      cstate.postError = error || "";
      if (decimal !== null) cstate.postDecimal = decimal;
      var now = Date.now(), start = Date.parse((cstate.postGameMeta || {}).start_utc), age = isFinite(start) && start-now < 3*3600000 ? 45 : 90;
      cstate.postQuotes = (rows || []).filter(function (q) {
        var t = Date.parse(q.updated_at);
        return !q.is_stale && (cstate.demoData || (isFinite(t) && t >= now - age * 60000));
      });
      var source = cstate.postSource;
      if (source) {
        cstate.postQuotes = cstate.postQuotes.filter(function(q) {
          return q.market === source.market && (source.kind === "tail" ? q.side === source.side : q.side !== source.side);
        });
      }
      // Two alternatives on a three-way moneyline require an explicit choice.
      if (cstate.postQuotes.length === 1 || (!source && cstate.postQuotes.length)) cstate.postSelectedKey = quoteKey(cstate.postQuotes[0]);
      var firstSel = chosenQuote() || cstate.postQuotes[0];
      cstate.postMarket = firstSel ? firstSel.market : "";
      renderPostModal();
    }

    if (cstate.demoData) { done((cstate.demoData.postQuotes || {})[gameId] || [], true); return; }
    // The independent unit-rule lookup must never hold up the actual lines.
    // A successful capability check is reusable across matchups.
    if (rulesCache && Date.now() - rulesCache.checked < RULES_CACHE_MS) {
      cstate.postDecimal = rulesCache.decimal;
    }
    cstate.postRulesLoading = true;
    pickRead(function (signal) { return init().then(function () {
      return abortable(cstate.client.rpc("community_decimal_units"), signal);
    }); }, "Unit options could not be checked.").then(function (res) {
      if (res && !res.error && typeof res.data === "boolean") {
        // Verify again each time, but do not delay the composer on the network.
        rulesCache = {decimal:res.data, checked:Date.now()};
        if (seq !== postSeq) return;
        cstate.postDecimal = res.data;
        cstate.postRulesError = false;
      } else if (seq === postSeq) {
        cstate.postRulesError = !(rulesCache && Date.now() - rulesCache.checked < RULES_CACHE_MS);
      }
      if (seq !== postSeq) return;
      cstate.postRulesLoading = false;
      renderPostModal();
    }).catch(function () {
      if (seq !== postSeq) return;
      cstate.postRulesLoading = false;
      cstate.postRulesError = !(rulesCache && Date.now() - rulesCache.checked < RULES_CACHE_MS);
      renderPostModal();
    });
    return pickRead(function (signal) { return init().then(function () {
      var q = cstate.client.from("quotes").select("game_id,market,side,line,price,book,is_stale,updated_at").eq("game_id", gameId).eq("is_stale", false).order("market", {ascending:true});
      return abortable(q, signal);
    }); }, "The line service is taking too long. Please retry.").then(function (res) {
      done(res.data, null, res.error ? humanizeError(res.error.message) : "");
    }).catch(function (e) { done([], null, humanizeError(e && e.message)); });
  }

  var LIVE_EVERY = 5000;
  function loadLiveLine(gameId, seq) {
    cstate.postLive = cstate.postLive || {}; cstate.postDecimal = true; cstate.postLoading = true;
    renderPostModal();
    return pickRead(function (signal) { return init().then(function () { return abortable(cstate.client.rpc("get_live_line", { p_game_id: gameId }), signal); }); }, "The live line is taking too long. Please retry.").then(function (res) {
      if (seq !== postSeq) return;
      cstate.postLoading = false;
      if (res.error) { cstate.postQuotes = []; cstate.postError = /AUTH_REQUIRED/.test(res.error.message || "") ? "" : humanizeError(res.error.message); renderPostModal(); return; }
      useLiveLine(gameId, res.data || {});
      if (!chosenQuote() && cstate.postQuotes.length) { cstate.postSelectedKey = quoteKey(cstate.postQuotes[0]); cstate.postMarket = cstate.postQuotes[0].market; }
      keepLiveLine(gameId, seq);
      renderPostModal();
    }).catch(function (e) {
      if (seq !== postSeq) return;
      cstate.postLoading = false; cstate.postQuotes = []; cstate.postError = humanizeError(e && e.message); renderPostModal();
    });
  }

  // The live line keeps itself current while the window is open. Only the numbers change: the chosen side, units and note stay.
  function keepLiveLine(gameId, seq) {
    if (typeof setTimeout !== "function") return;
    setTimeout(function () {
      if (seq !== postSeq || !cstate.postLive || cstate.postMessage) return;
      if (cstate.postSubmitting || cstate.postLoading || (typeof document !== "undefined" && document.hidden) || !cstate.session) { keepLiveLine(gameId, seq); return; }
      cstate.client.rpc("get_live_line", { p_game_id: gameId }).then(function (res) {
        if (seq !== postSeq || cstate.postSubmitting || cstate.postMessage) return;
        if (!res.error && res.data) { useLiveLine(gameId, res.data); renderPostModal(); }
        keepLiveLine(gameId, seq);
      }).catch(function () { keepLiveLine(gameId, seq); });
    }, LIVE_EVERY);
  }

  function useLiveLine(gameId, d) {
    cstate.postLive = d;
    cstate.postQuotes = (d.quotes || []).map(function (q) { return Object.assign({ game_id: gameId }, q); });
    if (cstate.postQuotes.length) cstate.postError = "";
    else if (!cstate.postOwn) cstate.postError = d.state === "post" ? "This game is over." : d.state === "pre" ? "This game hasn't started yet." : "The sportsbook has paused live lines right now. They usually come back within a minute.";
    // A paused line keeps the choice, so it is still selected when it returns.
    if (!cstate.postSelectedKey && cstate.postQuotes.length) cstate.postSelectedKey = quoteKey(cstate.postQuotes[0]);
    if (!cstate.postMarket && cstate.postQuotes.length) cstate.postMarket = cstate.postQuotes[0].market;
  }

  // Close enough to post without asking again: 2 points in football and basketball, half a goal or run elsewhere, and about 5% in price.
  function smallMove(a, b, sport) {
    var chance = function (p) { p = Number(p); return p > 0 ? 100 / (p + 100) : -p / (100 - p); };
    return Math.abs(chance(a.price) - chance(b.price)) <= 0.05 && (a.market === "moneyline" || Math.abs(Number(a.line) - Number(b.line)) <= (["nba", "ncaab", "nfl", "ncaaf"].indexOf(sport) >= 0 ? 2 : 0.5));
  }

  function submitLivePick(q, units) {
    var seq = postSeq, shown = Object.assign({}, q), sport = (cstate.postGameMeta || {}).sport, own = cstate.postLive.flexible ? ownLine(q) : null, tries = 0, note = cstate.postNote.trim();
    function stop(text) { cstate.postSubmitting = false; if (seq !== postSeq) return; cstate.postError = text; renderPostModal(); }
    function send(now) {
      var live = cstate.postLive, got = own || now, args = { p_game_id: q.game_id, p_market: q.market, p_side: q.side, p_displayed_price: got.price, p_displayed_line: q.market === "moneyline" ? null : got.line, p_units: units, p_note: note, p_away_score: live.away_score, p_home_score: live.home_score };
      if (own) { args.p_custom = true; args.p_book = own.book; }
      cstate.client.rpc("post_live_pick", args).then(function (res) {
        var msg = res.error ? String(res.error.message || "") : "";
        if (seq !== postSeq) { cstate.postSubmitting = false; return; }
        if (!msg) { posted(own ? got : Object.assign({}, now, res.data && res.data.price ? { line: res.data.line, price: res.data.price, book: res.data.book || now.book } : {})); return; }
        if (msg.indexOf("PRICE_CHANGED|") === 0) {
          var x = msg.split("|"), moved = Object.assign({}, now, { line: x[1] ? Number(x[1]) : null, price: Number(x[2]), book: x[3] || now.book });
          cstate.postQuotes = cstate.postQuotes.map(function (y) { return quoteKey(y) === quoteKey(moved) ? moved : y; });
          if (++tries <= 6 && smallMove(shown, moved, sport)) send(moved); else stop("The live line moved a lot, to " + fmtLine(moved.market, moved.side, moved.line) + " (" + fmtPrice(moved.price) + "). Tap Post again to take it.");
          return;
        }
        // The score changed: get the new score and line, then carry on if the line is close to the one they chose.
        if (/^(SCORE_CHANGED|QUOTE_NOT_FOUND)/.test(msg) && ++tries <= 6) { setTimeout(newest, tries === 1 ? 50 : 2500); return; }
        stop(/^SCORE/.test(msg) ? "The score keeps changing. Try again in a moment." : humanizeError(msg));
      }).catch(function (e) { stop(humanizeError(e && e.message)); });
    }
    function newest() {
      if (seq !== postSeq) { cstate.postSubmitting = false; return; }
      cstate.client.rpc("get_live_line", { p_game_id: q.game_id }).then(function (res) {
        if (seq !== postSeq) { cstate.postSubmitting = false; return; }
        if (res.error || !res.data) { stop(humanizeError((res.error || {}).message)); return; }
        useLiveLine(q.game_id, res.data);
        var now = cstate.postQuotes.filter(function (y) { return quoteKey(y) === quoteKey(shown); })[0];
        if (!now) { if (++tries <= 6) setTimeout(newest, 2500); else stop("The sportsbook has paused that live line. Try again in a moment."); return; }
        if (!own && !smallMove(shown, now, sport)) { stop("The live line moved a lot, to " + fmtLine(now.market, now.side, now.line) + " (" + fmtPrice(now.price) + "). Tap Post again to take it."); return; }
        send(now);
      }).catch(function (e) { stop(humanizeError(e && e.message)); });
    }
    function posted(got) {
      cstate.postSubmitting = false;
      cstate.postMessage = "Posted live: " + fmtLine(q.market, q.side, got.line) + " (" + fmtPrice(got.price) + ", " + got.book + ") for " + fmtSize(units) + "." + (!own && (Number(got.price) !== Number(shown.price) || got.line != shown.line) ? " The line moved a little while you were posting, so this is the newest one." : "") + " Live picks can't be deleted.";
      notify("Live pick posted");
      cstate.postNote = ""; cstate.postOwn = null;
      if (typeof document !== "undefined" && document.getElementById("communityRoot") && !cstate.route && onFeed()) loadFeed(true);
      if (cstate.route) { loadProfile(cstate.route); loadFeed(true); }
      if (cstate.gameFeeds[q.game_id] && cstate.gameFeeds[q.game_id].loaded) loadGameFeed(q.game_id);
      renderPostModal();
    }
    send(shown);
  }

  function quoteKey(q) {
    return q.market + "|" + q.side;
  }

  function submitPostPick() {
    var q = null;
    for (var i = 0; i < cstate.postQuotes.length; i++) {
      if (quoteKey(cstate.postQuotes[i]) === cstate.postSelectedKey) { q = cstate.postQuotes[i]; break; }
    }
    if (!q || cstate.postSubmitting || cstate.postMessage || cstate.demoData || !cstate.session || !cstate.profile || !cstate.client) return;
    var units = validUnits();
    if (units === null) { cstate.postError = unitsHint(); renderPostModal(); return; }
    if (cstate.postSource && !cstate.postDecimal) { cstate.postError = "Tail/Fade posting requires the database update. No pick was posted."; renderPostModal(); return; }
    var mine = ownLine(q);
    if (mine && mine.error) { cstate.postMessage = ""; cstate.postError = mine.error; renderPostModal(); return; }
    cstate.postSubmitting = true;
    cstate.postError = "";
    cstate.postMessage = "";
    renderPostModal();

    if (cstate.postLive) { submitLivePick(q, units); return; }
    var P = global.RussdexPregame, preMeta = cstate.postGameMeta;
    var preStart = Date.parse((preMeta || {}).start_utc || "");
    if (P && preMeta && !cstate.pregameSubmitVerified &&
        (P.closed(preMeta) || (isFinite(preStart) && preStart <= Date.now()))) {
      var checkSeq = postSeq;
      P.check(preMeta, true).then(function(open) {
        if (checkSeq !== postSeq) return;
        cstate.postSubmitting = false;
        if (!open) {
          cstate.postError = "Pregame picks are locked. The game has started or its pregame status could not be verified.";
          renderPostModal();
          return;
        }
        cstate.pregameSubmitVerified = true;
        try { submitPostPick(); } finally { cstate.pregameSubmitVerified = false; }
      });
      return;
    }
    var note = cstate.postNote.trim(), got = mine || q, args = {
      p_game_id: q.game_id,
      p_market: q.market,
      p_side: q.side,
      p_displayed_price: got.price,
      p_displayed_line: q.market === "moneyline" ? null : got.line
    };
    var source = cstate.postSource, postArgs = Object.assign({ p_units: units, p_note: note }, mine ? { p_custom: true, p_book: got.book } : {}, args);
    if (source) { delete postArgs.p_game_id; delete postArgs.p_market; postArgs.p_source_pick_id = source.id; postArgs.p_kind = source.kind; }
    cstate.client.rpc(source ? "post_derived_pick" : "post_pick", postArgs).then(function (res) {
      // Never silently turn an attributed pick into an unrelated pick.
      if (source || !res.error || res.error.code !== "PGRST202") return res;
      if (units !== 1 || note || mine) return { error: { message: "Units, reasons and your own line need a site database update. For now, post a plain 1-unit pick." } };
      return cstate.client.rpc("post_pick", args);
    }).then(function (res) {
      cstate.postSubmitting = false;
      if (res.error) {
        var msg = String(res.error.message || "");
        cstate.postError = humanizeError(msg);
        if (msg.indexOf("PRICE_CHANGED|") === 0) {
          var parts = msg.split("|");
          q.line = parts[1] ? Number(parts[1]) : null;
          q.price = Number(parts[2]);
          q.book = parts[3] || q.book;
        }
      } else {
        cstate.postMessage = (source ? (source.kind === "tail" ? "Tailed @" : "Faded @") + source.username + ": " : "Posted: ") + fmtLine(q.market, q.side, got.line) + " (" + fmtPrice(got.price) + ", " + got.book + ") for " + fmtSize(units) + ". You can delete it only before its odds or line move and before the game starts.";
        notify("Posted to community");
        cstate.postNote = ""; cstate.postOwn = null;
        if (typeof document !== "undefined" && document.getElementById("communityRoot") && !cstate.route && onFeed()) loadFeed(true);
        if (cstate.route) { loadProfile(cstate.route); loadFeed(true); }
        if (cstate.gameFeeds[q.game_id] && cstate.gameFeeds[q.game_id].loaded) {
          loadGameFeed(q.game_id);
        }
      }
      renderPostModal();
    }).catch(function (e) {
      cstate.postSubmitting = false;
      cstate.postError = humanizeError(e && e.message);
      renderPostModal();
    });
  }

  function submitReport() {
    if (!cstate.reportTarget || !cstate.session || !cstate.profile) return;
    cstate.reportBusy = true;
    cstate.reportMsg = "";
    renderReportModal();
    cstate.client.from("reports").insert({
      reporter_id: cstate.session.user.id,
      target_type: cstate.reportTarget.type,
      target_id: cstate.reportTarget.id,
      reason: cstate.reportReason
    }).then(function (res) {
      cstate.reportBusy = false;
      if (res.error) {
        cstate.reportMsg = res.error.code === "23505"
          ? "You already reported this item."
          : humanizeError(res.error.message);
      } else {
        cstate.reportMsg = "Report submitted. Thanks for keeping the community clean.";
        notify("Report submitted");
      }
      renderReportModal();
    });
  }

  function executeDeleteAccount() {
    if (!cstate.client || !cstate.session) return;
    cstate.deleteBusy = true;
    renderAll();
    // The picture goes first: once the account is gone, nothing is left that is allowed to remove it.
    var gone = cstate.profile && cstate.profile.avatar_version && cstate.client.storage
      ? cstate.client.storage.from("avatars").remove([cstate.session.user.id + "/avatar.jpg"]) : Promise.resolve({});
    gone.then(function (r) {
      if (r && r.error) throw new Error("Your picture couldn't be removed, so nothing was deleted. Please try again.");
      return cstate.client.rpc("delete_my_account");
    }).then(function (res) {
      cstate.deleteBusy = false;
      if (res.error) {
        notify(humanizeError(res.error.message));
        renderAll();
        return;
      }
      return cstate.client.auth.signOut().then(function () {
        cstate.session = null;
        resetModeration();
        cstate.profile = null;
        cstate.followingSet = {};
        cstate.confirmDelete = false;
        notify("Your community account and picks have been deleted.");
        if (cstate.route && host().openUser) host().openUser(null);
        renderAll();
      });
    }).catch(function (e) {
      cstate.deleteBusy = false;
      notify(humanizeError(e && e.message));
      renderAll();
    });
  }

  function renderPickCard(p) {
    var pickTxt = fmtLine(p.market, p.side, p.line);
    var isOwn = cstate.session && cstate.session.user && cstate.session.user.id === p.user_id;
    var isFollowing = !!cstate.followingSet[p.user_id];
    var mark = host().mark || function () { return ""; };
    var hasScore = p.away_score != null && p.home_score != null;
    var rx = !p.rx_side ? "" : p.rx_side === p.side
      ? '<span class="comm-rx yes">Russdex agrees</span>'
      : '<span class="comm-rx">Russdex: ' + esc(fmtLine(p.market, p.rx_side, p.rx_line)) + "</span>";
    var stateClass = ["won","lost","push","void"].indexOf(p.status) >= 0 ? p.status : "pending";
    var matchup = '<button type="button" class="comm-game-btn" data-comm-act="open-game" data-gid="' + esc(p.game_id) + '">' +
      mark(p.sport, p.away_abbr) + "<span>" + esc(p.away_abbr) + (hasScore ? " " + esc(p.away_score) : "") + "</span><i>@</i>" + mark(p.sport, p.home_abbr) + "<span>" + esc(p.home_abbr) + (hasScore ? " " + esc(p.home_score) : "") + "</span></button>";
    var locked = !!p.line_locked_at && p.status === "pending" && !p.live;
    return '<article class="comm-pick-card pick-' + stateClass + (cstate.newIds[p.id] ? " is-new" : "") + '" data-pick-id="' + esc(p.id) + '">' +
      attributionHtml(p) + '<div class="comm-pick-top">' +
        '<button type="button" class="comm-user-btn" data-comm-act="filter-user" data-u="' + esc(p.username) + '">' + avatar(p) + '<span><b><span class="comm-pick-name">' + esc(p.username) + '</span>' + crownMark(p.user_id) + (p.badge ? badgeIcon(p.badge, 3, 1, "sm") : "") + "</b><small>" + esc(sportName(p.sport) + " · " + fmtRelTime(p.created_at)) + "</small></span></button>" +
        '<div class="comm-pick-top-right">' + fmtStatusBadge(p.status, p.net_units) +
          (!isOwn && cstate.session && cstate.profile && !cstate.route
            ? '<button type="button" class="comm-follow-btn' + (isFollowing ? " on" : "") + '" data-comm-act="toggle-follow" data-uid="' + esc(p.user_id) + '">' + (isFollowing ? "Following" : "Follow") + "</button>" : "") +
        "</div>" +
      "</div>" +
      '<div class="comm-pick-ticket"><div class="comm-ticket-matchup">' + matchup + '</div><div class="comm-pick-main">' +
        '<div class="comm-pick-sel"><b>' + esc(pickTxt) + '</b><small class="muted">' + esc(p.book) + '</small></div><div class="comm-ticket-price"><strong class="comm-price">' + esc(fmtPrice(p.price)) + '</strong>' +
        (p.units != null ? '<small>' + esc(fmtSize(p.units)) + '</small>' : "") + "</div></div>" +
        (p.custom || rx || locked || p.live ? '<div class="comm-ticket-tags">' + (p.live ? '<span class="comm-live-tag">Live pick</span><span class="muted small">at ' + esc(liveScore({ away_score: p.live_away_score, home_score: p.live_home_score, detail: p.live_detail }, p.away_abbr, p.home_abbr)) + "</span>" : "") + (p.custom ? '<span class="comm-size own">Own line</span>' : "") + rx +
          (locked ? '<span class="comm-lock-label" title="The posted line or odds moved. This pick can no longer be deleted."><svg viewBox="0 0 16 16" aria-hidden="true"><rect x="3" y="7" width="10" height="7" rx="2"/><path d="M5 7V5a3 3 0 0 1 6 0v2"/></svg>Locked · line moved</span>' : "") + '</div>' : "") +
        hitBarHtml(p, false) + "</div>" +
      (p.note ? '<p class="comm-note">' + esc(p.note) + "</p>" : "") + reactionsHtml(p, isOwn) +
      '<div class="comm-pick-meta">' +
        likeButtonHtml(p) +
        '<button type="button" class="comm-chat-link" data-comm-act="pick-chat" data-gid="' + esc(p.game_id) + '">Game chat</button>' +
        (p.note && !isOwn && canModerate() ? '<button type="button" class="comm-report-link" data-comm-act="clear-note" data-pid="' + esc(p.id) + '">Remove text</button>' : "") +
        (!isOwn && cstate.session && cstate.profile
          ? '<button type="button" class="comm-report-link" data-comm-act="open-report" data-rtype="pick" data-rid="' + esc(p.id) + '" data-rlabel="@' + esc(p.username) + " — " + esc(pickTxt) + '">Report</button>'
          : canDelete(p) ? '<button type="button" class="comm-report-link" data-comm-act="ask-del-pick" data-pid="' + esc(p.id) + '">Delete</button>' : "") +
      "</div>" + (cstate.delPick && cstate.delPick.id === p.id && isOwn && canDelete(p) ? '<div class="comm-delete-confirm"><p class="small">Delete this pick? It comes off your page and the feed.</p>' +
        (cstate.delPick.error ? '<p class="comm-err">' + esc(cstate.delPick.error) + "</p>" : "") +
        '<div class="comm-acct-btns"><button type="button" class="btn comm-sm-btn comm-danger-btn" data-comm-act="del-pick"' + (cstate.delPick.busy ? " disabled" : "") + ">" + (cstate.delPick.busy ? "Deleting…" : "Yes, delete") + '</button><button type="button" class="btn comm-sm-btn" data-comm-act="keep-pick">Keep it</button></div></div>' : "") +
    "</article>";
  }

  function deleteConfirmHtml(who) {
    if (!cstate.confirmDelete) return "";
    return '<div class="comm-delete-confirm">' +
      '<p class="small">Delete <b>' + esc(who) + '</b> and all posted community picks permanently? Your local My Picks stay untouched.</p>' +
      '<div class="comm-acct-btns">' +
        '<button type="button" class="btn comm-sm-btn comm-danger-btn" data-comm-act="confirm-delete"' + (cstate.deleteBusy ? " disabled" : "") + '>' + (cstate.deleteBusy ? "Deleting…" : "Yes, delete account") + "</button>" +
        '<button type="button" class="btn comm-sm-btn" data-comm-act="cancel-delete">Cancel</button>' +
      "</div>" +
    "</div>";
  }

  function renderAccountBar() {
    var html = '<section class="card comm-account-card">' + authErrorHtml();
    if (cstate.demoData) {
      html += '<div class="comm-demo-banner">Example data for preview — not stored in the live database.</div>';
    }
    if (!cstate.session) {
      html += '<div class="comm-auth-row">' +
        '<div><strong>Join the community</strong><p class="muted small">Browse freely, or sign in to post locked pregame picks and follow other people.</p></div>' +
        '<button type="button" class="btn primary comm-google-btn" data-comm-act="google-signin">Continue with Google</button>' +
      "</div>";
    } else if (!cstate.profile) {
      html += '<div class="comm-username-setup">' +
        '<strong>Choose your public username</strong>' +
        '<p class="muted small">3–20 letters, numbers, or underscores. Only this username is public — never your Google email or name.</p>' +
        '<form class="comm-username-form" data-comm-form="username">' +
          '<input type="text" name="username" maxlength="20" minlength="3" pattern="[A-Za-z0-9_]{3,20}" placeholder="e.g. DunkirkFan" value="' + esc(cstate.usernameInput) + '" required autocomplete="off">' +
          '<button type="submit" class="btn primary"' + (cstate.usernameBusy ? " disabled" : "") + '>' + (cstate.usernameBusy ? "Saving…" : "Save username") + "</button>" +
        "</form>" +
        (cstate.usernameError ? '<p class="comm-err">' + esc(cstate.usernameError) + "</p>" : "") +
        '<div class="comm-acct-btns">' +
          '<button type="button" class="btn comm-sm-btn" data-comm-act="sign-out">Sign out</button>' +
          '<button type="button" class="btn comm-sm-btn comm-danger-btn" data-comm-act="ask-delete">Delete account</button>' +
        "</div>" +
      "</div>" + deleteConfirmHtml("this account");
    } else {
      html += '<div class="comm-signed-in">' +
        '<button type="button" class="comm-me" data-comm-act="filter-user" data-u="' + esc(cstate.profile.username) + '">' + avatar(cstate.profile) + "<span><b>" + esc(cstate.profile.username) + "</b><small>View your profile and stats</small></span></button>" +

      "</div>";
    }
    if (!cstate.profile) html += '<p class="comm-privacy-note muted small">Privacy: <b>My Picks</b> stays private on this device. Community picks are public under your username only, keep the line they were posted at, and can be deleted only before the line or odds move and before the game starts. <a class="comm-privacy-link" href="./privacy.html">Privacy policy</a></p>';
    html += "</section>";
    return html;
  }

  var modState = emptyModState();
  var modAuthSeq = 0;
  var modListSeq = 0;

  function emptyModState() {
    return {
      allowed: false, uid: null, reports: [], total: 0, hasMore: false,
      loading: false, busy: false, error: "", message: "", confirmId: null, confirmAction: ""
    };
  }

  function resetModeration() {
    modAuthSeq++;
    modListSeq++;
    modState = emptyModState();
    if (cstate.tab === "reports") cstate.tab = "latest";
  }

  function canModerate() {
    if (cstate.demoData) return modState.allowed;
    return modState.allowed && !!cstate.session && !!cstate.session.user &&
      cstate.session.user.id === modState.uid;
  }

  function refreshModeration() {
    var uid = cstate.session && cstate.session.user ? cstate.session.user.id : null;
    if (!uid || cstate.demoData) {
      resetModeration();
      return;
    }
    if (modState.uid !== uid) resetModeration();
    if (!cstate.client || typeof cstate.client.rpc !== "function") return;
    var seq = ++modAuthSeq;
    Promise.resolve().then(function () {
      if (seq !== modAuthSeq) return null;
      return cstate.client.rpc("community_is_moderator");
    }).then(function (res) {
      if (seq !== modAuthSeq) return;
      if (!cstate.session || !cstate.session.user || cstate.session.user.id !== uid) return;
      if (res && !res.error && res.data === true) {
        modState.allowed = true;
        modState.uid = uid;
      } else {
        resetModeration();
      }
      renderCommunityRoot();
    }).catch(function () {
      if (seq !== modAuthSeq) return;
      resetModeration();
      renderCommunityRoot();
    });
  }

  function moderationError(msg) {
    var s = String(msg || "Something went wrong. Please try again.");
    var m = /^(FORBIDDEN|REPORT_NOT_FOUND|REPORT_CLOSED|PROFILE_NOT_FOUND|PROTECTED_USER): (.*)$/.exec(s);
    return m ? m[2] : s;
  }

  function loseModeration(error) {
    if (!error) return false;
    if (error.code === "42501" || /^FORBIDDEN:/.test(String(error.message || ""))) {
      resetModeration();
      renderAll();
      return true;
    }
    return false;
  }

  function loadModerationReports(more) {
    if (!canModerate()) return Promise.resolve();
    if (more && (modState.loading || !modState.hasMore || !modState.reports.length)) return Promise.resolve();
    if (cstate.demoData) {
      modState.reports = (cstate.demoData.reports || []).slice();
      modState.total = modState.reports.length;
      modState.hasMore = false;
      renderCommunityRoot();
      return Promise.resolve();
    }
    var seq = ++modListSeq;
    var params = { p_limit: 20 };
    if (more) {
      var last = modState.reports[modState.reports.length - 1];
      params.p_before_created_at = last.created_at;
      params.p_before_id = last.id;
    }
    modState.loading = true;
    modState.error = "";
    renderCommunityRoot();
    return Promise.resolve().then(function () {
      return cstate.client.rpc("moderator_list_reports", params);
    }).then(function (res) {
      if (seq !== modListSeq || !canModerate()) return;
      modState.loading = false;
      if (res && res.error) {
        if (loseModeration(res.error)) return;
        modState.error = moderationError(res.error.message);
      } else if (!res || !res.data || !Array.isArray(res.data.reports)) {
        modState.error = "Could not load reports. Please try again.";
      } else {
        var incoming = res.data.reports;
        if (more) {
          var seen = {};
          modState.reports.forEach(function (r) { seen[r.id] = true; });
          modState.reports = modState.reports.concat(incoming.filter(function (r) { return !seen[r.id]; }));
        } else {
          modState.reports = incoming.slice();
        }
        modState.hasMore = !!res.data.has_more;
        modState.total = Number(res.data.total) || 0;
      }
      renderCommunityRoot();
    }).catch(function (e) {
      if (seq !== modListSeq || !canModerate()) return;
      modState.loading = false;
      modState.error = moderationError(e && e.message);
      renderCommunityRoot();
    });
  }

  function modButton(r, action, label, primary) {
    return '<button type="button" class="btn comm-sm-btn' + (primary ? " primary" : "") +
      '" data-comm-act="' + action + '" data-rid="' + esc(r.id) + '"' +
      (modState.busy || modState.loading ? " disabled" : "") + ">" + label + "</button>";
  }

  function renderModeration() {
    if (!canModerate()) return "";
    var html = '<section class="comm-moderation" aria-label="Moderator reports">' +
      '<div class="comm-mod-head"><div><h3>Open reports' +
      (!modState.loading || modState.reports.length ? ' <span class="comm-badge comm-mod-badge">' + esc(modState.total) + "</span>" : "") +
      '</h3><p class="muted small">Only moderators can see this review queue.</p></div>' +
      '<button type="button" class="btn comm-sm-btn" data-comm-act="mod-refresh"' +
      (modState.busy || modState.loading ? " disabled" : "") + ">Refresh</button></div>";
    if (modState.message) html += '<p class="comm-mod-message" role="status">' + esc(modState.message) + "</p>";
    if (modState.error) html += '<p class="comm-err" role="alert">' + esc(modState.error) + "</p>";

    if (modState.reports.length) {
      html += '<div class="comm-feed-list">' + modState.reports.map(function (r) {
        var reason = REPORT_REASONS.filter(function (x) { return x.key === r.reason; })[0];
        var who = r.username ? "@" + r.username : "Deleted account or item";
        var out = '<article class="comm-pick-card comm-mod-card" data-report-id="' + esc(r.id) + '">' +
          '<div class="comm-pick-top"><strong>' + (r.username ? '<button type="button" class="text-link" data-comm-act="filter-user" data-u="' + esc(r.username) + '">' + esc(who) + "</button>" : esc(who)) + '</strong><span class="comm-time muted small">' + esc(fmtRelTime(r.created_at)) + "</span></div>" +
          '<div class="comm-mod-tags"><span class="comm-badge comm-mod-badge">' + esc(reason ? reason.label : r.reason) + "</span>" +
          '<span class="muted small">' + (r.target_type === "pick" ? "Reported pick" : r.target_type === "parlay" ? "Reported parlay" : "Reported profile") + "</span>" +
          (Number(r.open_count) > 1 ? '<span class="muted small">· ' + esc(r.open_count) + " open reports on this item</span>" : "") +
          (r.is_banned ? '<span class="comm-badge comm-mod-badge">Banned</span>' : "") +
          (r.username_hidden ? '<span class="comm-badge comm-mod-badge">Username hidden</span>' : "") +
          "</div>";
        if (r.message) {
          out += '<div class="comm-mod-pick"><p class="comm-note">' + esc(r.message.body) + '</p><small class="muted">Game chat, ' + esc(r.message.away_abbr + " @ " + r.message.home_abbr) + (r.message.removed === "reports" ? ". Hidden by reports. Dismiss puts it back." : r.message.removed ? ". Already deleted." : "") + "</small>" +
            (r.message.removed === "moderator" || r.message.removed === "author" ? "" : '<button type="button" class="btn comm-sm-btn" data-comm-act="drop-message" data-mid="' + esc(r.target_id) + '">Remove message</button>') + "</div>";
        }
        if (r.pick) {
          out += '<div class="comm-mod-pick"><b>' + esc(fmtLine(r.pick.market, r.pick.side, r.pick.line)) + "</b> " +
            esc(fmtPrice(r.pick.price)) + (r.pick.note ? '<p class="comm-note">' + esc(r.pick.note) + "</p>" : "") + '<div class="comm-pick-meta"><span class="comm-sport-tag">' +
            esc(String(r.pick.sport || "").toUpperCase()) + "</span><span>" +
            esc(r.pick.away_abbr + " @ " + r.pick.home_abbr) + "</span></div></div>";
        }
        if (modState.confirmId === r.id) {
          var ban = modState.confirmAction === "ban";
          out += '<div class="comm-delete-confirm" role="group" aria-label="Confirm moderation action"><p class="small">' +
            (ban
              ? "Ban <b>" + esc(who) + "</b>? They won't be able to post or rejoin with the same email, and their picks will be removed from the community feed and leaderboard. All open reports about this user will be closed."
              : "Hide the username of <b>" + esc(who) + "</b>? It will be replaced with a generic username. Open reports about this item and this user's username will be closed.") +
            '</p><div class="comm-mod-actions">' +
            modButton(r, "mod-confirm", modState.busy ? "Saving…" : (ban ? "Yes, ban user" : "Yes, hide username"), true) +
            modButton(r, "mod-cancel", "Cancel", false) + "</div></div>";
        } else {
          out += '<div class="comm-mod-actions">' +
            modButton(r, "mod-dismiss", "Dismiss", false) +
            modButton(r, "mod-reviewed", "Mark reviewed", false);
          if (r.target_user_id && !r.is_protected) {
            if (!r.username_hidden) out += modButton(r, "mod-hide_username", "Hide username", false);
            if (!r.is_banned) out += modButton(r, "mod-ban", "Ban user", false);
          }
          out += "</div>";
        }
        return out + "</article>";
      }).join("") + "</div>";
    } else if (modState.loading) {
      html += '<p class="loading">Loading reports…</p>';
    } else if (!modState.error) {
      html += '<section class="card comm-empty"><p>No open reports.</p></section>';
    }
    if (modState.hasMore) {
      html += '<div class="comm-more-wrap"><button type="button" class="btn comm-more-btn" data-comm-act="mod-more"' +
        (modState.loading || modState.busy ? " disabled" : "") + ">" +
        (modState.loading ? "Loading…" : "Load 20 more") + "</button></div>";
    }
    return html + "</section>";
  }

  function resolveModerationReport(r, action) {
    if (!canModerate() || modState.busy || modState.loading) return;
    var messages = {
      dismiss: "Report dismissed.",
      reviewed: "Report marked as reviewed.",
      hide_username: "Username hidden.",
      ban: "User banned."
    };
    if (cstate.demoData) {
      cstate.demoData.reports = (cstate.demoData.reports || []).filter(function (x) {
        if (x.id === r.id) return false;
        if (action === "ban" && x.target_user_id === r.target_user_id) return false;
        if (action === "hide_username" && x.target_user_id === r.target_user_id &&
            ((x.target_type === r.target_type && x.target_id === r.target_id) || x.reason === "offensive_username")) return false;
        return true;
      });
      modState.confirmId = null;
      modState.confirmAction = "";
      modState.message = messages[action];
      loadModerationReports(false);
      return;
    }
    var state = modState;
    modState.busy = true;
    modState.error = "";
    modState.message = "";
    renderCommunityRoot();
    Promise.resolve().then(function () {
      return cstate.client.rpc("moderator_resolve_report", { p_report_id: r.id, p_action: action });
    }).then(function (res) {
      if (state !== modState || !canModerate()) return;
      modState.busy = false;
      modState.confirmId = null;
      modState.confirmAction = "";
      if (!res || res.error) {
        var err = res && res.error;
        if (loseModeration(err)) return;
        modState.error = moderationError(err && err.message);
        renderCommunityRoot();
        return;
      }
      modState.message = messages[action];
      return loadModerationReports(false);
    }).catch(function (e) {
      if (state !== modState || !canModerate()) return;
      modState.busy = false;
      modState.confirmId = null;
      modState.confirmAction = "";
      modState.error = moderationError(e && e.message);
      renderCommunityRoot();
    });
  }

  function handleModerationClick(t, act) {
    if (!canModerate()) return;
    if (act === "mod-refresh") {
      if (modState.busy || modState.loading) return;
      modState.confirmId = null;
      modState.message = "";
      loadModerationReports(false);
      return;
    }
    if (act === "mod-more") {
      if (!modState.busy) loadModerationReports(true);
      return;
    }
    if (modState.busy || modState.loading) return;
    var id = t.getAttribute("data-rid");
    var r = modState.reports.filter(function (x) { return x.id === id; })[0];
    if (!r) return;
    var action = act.slice(4);
    if (action === "cancel") {
      modState.confirmId = null;
      modState.confirmAction = "";
      renderCommunityRoot();
    } else if (action === "dismiss" || action === "reviewed") {
      resolveModerationReport(r, action);
    } else if (action === "hide_username" || action === "ban") {
      if (!r.target_user_id || r.is_protected) return;
      modState.confirmId = id;
      modState.confirmAction = action;
      renderCommunityRoot();
    } else if (action === "confirm" && modState.confirmId === id) {
      resolveModerationReport(r, modState.confirmAction);
    }
  }

  function clubhouseKey() { return cstate.session && cstate.session.user ? String(cstate.session.user.id) : "guest"; }
  function onFeed() { return !cstate.route && !cstate.userFilter && (cstate.tab === "latest" || cstate.tab === "following"); }
  function loadClubhouse(force) {
    if (!onFeed() || !cstate.client || cstate.demoData) return;
    var key = clubhouseKey(), old = cstate.clubhouse, now = Date.now();
    if (!force && old && old.key === key && (old.loading || now - old.at < 60000)) return;
    var next = {key:key, at:now, loading:true, hub:old && old.key === key ? old.hub : null, badges:old && old.key === key ? old.badges : null};
    cstate.clubhouse = next;
    function read(name,args) {
      return Promise.resolve().then(function () { return cstate.client.rpc(name,args || {}); }).then(function (r) { return r && !r.error ? r.data : null; }).catch(function () { return null; });
    }
    return Promise.all([read("get_games"), cstate.profile && cstate.profile.user_id === key && key !== "guest" ? read("get_badges",{p_user_id:key}) : Promise.resolve(null)]).then(function (v) {
      if (cstate.clubhouse !== next || clubhouseKey() !== key) return;
      next.loading = false; next.hub = v[0] && Array.isArray(v[0].games) ? v[0] : null; next.badges = Array.isArray(v[1]) ? v[1] : null;
      if (onFeed() && typeof document !== "undefined" && document.getElementById("communityRoot") && !/^(INPUT|SELECT|TEXTAREA)$/.test((document.activeElement || {}).tagName || "")) renderCommunityRoot();
    });
  }
  function clubhouseHtml() {
    var cached = cstate.clubhouse, h = cached && cached.key === clubhouseKey() && cached.hub, st = h && h.streak || {}, signed = !!(cstate.session && cstate.profile);
    var games = h && h.games || [], open = games.filter(function (x) { return x.open && !x.mine; }).length, made = games.filter(function (x) { return x.mine; }).length;
    var mine = h && signed && (h.board || []).filter(function (r) { return r.user_id === clubhouseKey() && !r.rx; })[0];
    function tile(k, name, val, detail, cls) { return '<button type="button" class="comm-club-tile ' + cls + '" data-comm-act="club-go" data-k="games/' + k + '"><span>' + name + '</span><b>' + esc(val) + '</b><small>' + esc(detail) + '</small></button>'; }
    var badge = signed && cached && cached.key === clubhouseKey() && badgeStats(cached.badges);
    return '<details class="comm-clubhouse"' + (cstate.clubOpen ? " open" : "") + '><summary data-comm-act="toggle-club"><b>Community games</b><small>' + (h && signed && open ? open + " open picks" : "Pick’em · Streak · Groups") + '</small><span aria-hidden="true">⌄</span></summary><div class="comm-club-grid">' +
      tile("pickem","Pick'em",h ? (signed && games.length ? made + "/" + games.length : String(games.filter(function (x) { return x.open; }).length)) : "Open",h ? (signed ? (open ? open + " still to pick" : "See today's board") : "Open games") : "Today's matchups","pickem") +
      tile("streak","Streak",h && signed ? String(st.me ? st.me.cur : 0) : h && st.open != null ? String(st.open) : "Open",h && signed ? (st.live ? "Pick awaiting result" : "Current run") : h && st.open != null ? "Open questions" : "One pick at a time","streak") +
      tile("leaders","Standings",mine ? String(mine.points) : "View",mine ? "Your weekly points" : "Community & Russdex","leaders") +
      tile("groups","Groups",h && signed ? String((h.groups || []).length) : "Open",h && signed ? "Your groups" : "Play with friends","groups") + '</div>' +
      (badge && badge.next ? '<div class="comm-club-badge"><div class="comm-section-head"><small class="muted">Closest badge tier</small><button type="button" class="text-link small" data-comm-act="filter-user" data-u="' + esc(cstate.profile.username) + '">Your badges</button></div>' + badgeMilestone(badge.next) + '</div>' : '') + '</details>';
  }
  var SPORT_NAMES = {nfl:"NFL",nba:"NBA",nhl:"NHL",mlb:"MLB",ncaaf:"NCAAF",ncaab:"NCAAB",soccer:"Soccer",ufc:"UFC"};
  function sportName(s) { return SPORT_NAMES[s] || String(s || "Sport").toUpperCase(); }

  function parlayStatusBadge(pa) {
    if (pa.status === "won" || pa.status === "lost") return fmtStatusBadge(pa.status, pa.net_units);
    return fmtStatusBadge(pa.status, null);
  }

  function legStatusPill(st) {
    if (st === "won") return '<span class="parlay-leg-st st-won">Won</span>';
    if (st === "lost") return '<span class="parlay-leg-st st-lost">Lost</span>';
    if (st === "push") return '<span class="parlay-leg-st st-push">Push</span>';
    if (st === "void") return '<span class="parlay-leg-st st-push">Void</span>';
    return '<span class="parlay-leg-st st-pending">Pending</span>';
  }

  function canDeleteParlay(pa) {
    var legs = Array.isArray(pa.legs) ? pa.legs : [];
    return !!cstate.session && !!cstate.session.user && cstate.session.user.id === pa.user_id && pa.status === "pending" &&
      !pa.line_locked_at && legs.length > 0 && legs.every(function (l) {
        return l.game_status !== "live" && l.game_status !== "final" && Date.parse(l.start_utc) > Date.now();
      });
  }

  // Same structure, classes and helpers as renderPickCard, so a parlay reads like the rest of the feed.
  function renderParlayCard(pa) {
    var legs = Array.isArray(pa.legs) ? pa.legs : [];
    var isOwn = cstate.session && cstate.session.user && cstate.session.user.id === pa.user_id;
    var isFollowing = !!cstate.followingSet[pa.user_id];
    var mark = host().mark || function () { return ""; };
    var stateClass = ["won", "lost", "push", "void"].indexOf(pa.status) >= 0 ? pa.status : "pending";
    var n = pa.leg_count || legs.length;
    var sports = [];
    legs.forEach(function (l) { if (l.sport && sports.indexOf(l.sport) < 0) sports.push(l.sport); });
    var locked = !!pa.line_locked_at && pa.status === "pending";

    var legBooks = [];
    legs.forEach(function (l) { if (l.book && legBooks.indexOf(l.book) < 0) legBooks.push(l.book); });
    var sameLegBook = legBooks.length === 1 && legs.every(function (l) { return !!l.book; });
    var legsHtml = legs.map(function (l) {
      var hasScore = l.away_score != null && l.home_score != null;
      var sportMark = host().sportMark ? host().sportMark(l.sport) : "";
      var leftPart;
      if (l.market === "prop" && l.player_name) {
        var pm = host().playerMark ? host().playerMark(l.sport, l.player_team || "", l.player_name) : "";
        leftPart = '<button type="button" class="comm-player-btn" data-comm-act="open-player" data-s="' + esc(l.sport) + '" data-t="' + esc(l.player_team || "") + '" data-n="' + esc(l.player_name) + '">' +
          pm + '<span class="comm-player-name">' + esc(l.player_name) + '</span>' +
          (l.player_team ? '<small class="muted">' + esc(l.player_team) + '</small>' : '') +
          '</button>';
      } else {
        leftPart = '<button type="button" class="comm-game-btn" data-comm-act="open-game" data-gid="' + esc(l.game_id) + '">' +
          mark(l.sport, l.away_abbr) + "<span>" + esc(l.away_abbr) + (hasScore ? " " + esc(l.away_score) : "") + "</span><i>@</i>" +
          mark(l.sport, l.home_abbr) + "<span>" + esc(l.home_abbr) + (hasScore ? " " + esc(l.home_score) : "") + "</span></button>";
      }
      var pickTxt = l.market === "prop" && global.RussdexParlays && typeof global.RussdexParlays.fmtLegPick === "function"
        ? global.RussdexParlays.fmtLegPick(l)
        : fmtLine(l.market, l.side, l.line);
      var isProp = l.market === "prop" && !!l.player_name;
      if (isProp) host().hydrate && host().hydrate();
      var pickHtml = '<div class="comm-parlay-leg-pick"><b>' + esc(pickTxt) + '</b><small class="muted">' + esc(fmtPrice(l.price)) + (l.book && !sameLegBook ? " · " + esc(l.book) : "") + "</small></div>";
      if (isProp) {
        var propImg = host().playerMark ? host().playerMark(l.sport, l.player_team || "", l.player_name) : "";
        return '<li class="comm-parlay-leg comm-parlay-prop leg-' + esc(["won", "lost", "push", "void"].indexOf(l.status) >= 0 ? l.status : "pending") + '">' +
          '<div class="comm-ticket-matchup"><button type="button" class="comm-player-btn" data-comm-act="open-player" data-s="' + esc(l.sport) + '" data-t="' + esc(l.player_team || "") + '" data-n="' + esc(l.player_name) + '">' +
          propImg + '<span class="comm-prop-copy"><span class="comm-player-name">' + esc(l.player_name) + '</span>' + pickHtml.replace(/<div /g, "<span ").replace(/<\/div>$/, "</span>") + '</span></button></div>' +
          legStatusPill(l.status) + "</li>";
      }
      return '<li class="comm-parlay-leg' + (isProp ? " comm-parlay-prop" : "") + ' leg-' + esc(["won", "lost", "push", "void"].indexOf(l.status) >= 0 ? l.status : "pending") + '">' +
        '<div class="comm-ticket-matchup">' + (sportMark ? '<span class="parlay-sport-badge">' + sportMark + "</span>" : "") + leftPart + "</div>" +
        '<div class="comm-parlay-leg-pick"><b>' + esc(pickTxt) + '</b><small class="muted">' + esc(fmtPrice(l.price)) + (l.book && !sameLegBook ? " · " + esc(l.book) : "") + "</small></div>" +
        legStatusPill(l.status) +
      "</li>";
    }).join("");

    var hitBar = "";
    if (global.RussdexParlays && global.RussdexPickHit) {
      var hitInfo = global.RussdexParlays.computeParlayHitChance(pa, { getGame: gameObjFor, getLiveScore: liveScoreFor });
      if (hitInfo) {
        hitBar = global.RussdexPickHit.renderHitBar(hitInfo, false);
        if (hitInfo.state === "live" && !cstate.demoData && typeof global.RussdexPickHit.ensureEspnLive === "function") {
          legs.forEach(function (l) {
            if (l.status === "pending") global.RussdexPickHit.ensureEspnLive(l.game_id, gameObjFor(l.game_id), function () { renderAll(); });
          });
        }
      }
    }

    var effChanged = pa.status === "won" && pa.effective_price != null && pa.effective_price !== pa.combined_price;
    var cardSameGame = !!(global.RussdexParlays && global.RussdexParlays.hasSameGameLegs && global.RussdexParlays.hasSameGameLegs(legs));
    var priceHtml = effChanged
      ? '<strong class="comm-price">' + esc(fmtPrice(pa.effective_price)) + (cardSameGame ? ' est.' : '') + '</strong><small class="muted comm-parlay-was">was ' + esc(fmtPrice(pa.combined_price)) + "</small>"
      : '<strong class="comm-price">' + esc(fmtPrice(pa.combined_price)) + (cardSameGame ? ' est.' : '') + "</strong>";
    var books = [];
    legs.forEach(function (l) { if (l.book && books.indexOf(l.book) < 0) books.push(l.book); });
    var bookLabel = books.length ? books.join(", ") : (pa.book || "");
    var sameGame = !!(global.RussdexParlays && global.RussdexParlays.hasSameGameLegs && global.RussdexParlays.hasSameGameLegs(legs));
    if (sameGame) priceHtml += '<small class="muted comm-parlay-estimate">Estimated SGP odds</small>';
    var canDel = canDeleteParlay(pa);

    return '<article class="comm-pick-card comm-parlay-card pick-' + stateClass + '" data-parlay-id="' + esc(pa.id) + '">' +
      '<div class="comm-pick-top">' +
        '<button type="button" class="comm-user-btn" data-comm-act="filter-user" data-u="' + esc(pa.username) + '">' + avatar(pa) + '<span><b><span class="comm-pick-name">' + esc(pa.username) + '</span>' + crownMark(pa.user_id) + (pa.badge ? badgeIcon(pa.badge, 3, 1, "sm") : "") + "</b><small>" + esc("Parlay · " + n + " legs · " + (sports.length === 1 ? sportName(sports[0]) + " · " : "") + fmtRelTime(pa.created_at)) + "</small></span></button>" +
        '<div class="comm-pick-top-right">' + parlayStatusBadge(pa) +
          (!isOwn && cstate.session && cstate.profile && !cstate.route
            ? '<button type="button" class="comm-follow-btn' + (isFollowing ? " on" : "") + '" data-comm-act="toggle-follow" data-uid="' + esc(pa.user_id) + '">' + (isFollowing ? "Following" : "Follow") + "</button>" : "") +
        "</div>" +
      "</div>" +
      '<div class="comm-pick-ticket comm-parlay-ticket"><div class="comm-pick-main">' +
        '<ol class="comm-parlay-legs">' + legsHtml + "</ol>" +
        '<div class="comm-parlay-total"><div class="comm-pick-sel"><b' + (pa.name ? ' class="comm-parlay-name"' : '') + '>' + (pa.name ? esc(pa.name) : n + '-leg parlay') + '</b><small class="muted">' + esc(bookLabel) + '</small></div>' +
          '<div class="comm-ticket-price">' + priceHtml + (pa.units != null ? "<small>" + esc(fmtSize(pa.units)) + "</small>" : "") + "</div></div>" +
        (locked ? '<div class="comm-ticket-tags"><span class="comm-lock-label" title="A leg\'s posted line or odds moved. This parlay can no longer be deleted."><svg viewBox="0 0 16 16" aria-hidden="true"><rect x="3" y="7" width="10" height="7" rx="2"/><path d="M5 7V5a3 3 0 0 1 6 0v2"/></svg>Locked · line moved</span></div>' : "") +
        (sameGame ? '<p class="muted small comm-parlay-estimate-note" style="margin:4px 0 0">Estimated SGP odds adjusted for correlation. Books may price this differently.</p>' : '') +
        hitBar + "</div></div>" +
      (pa.note ? '<p class="comm-note">' + esc(pa.note) + "</p>" : "") +
      '<div class="comm-pick-meta">' +
        likeButtonHtml({ id: pa.id, likes: pa.likes, liked_by_me: pa.liked_by_me }).replace('data-comm-act="like-pick" data-pid=', 'data-comm-act="like-parlay" data-paid=').replace("Like pick", "Like parlay").replace("Unlike pick", "Unlike parlay") +
        (pa.note && !isOwn && canModerate() ? '<button type="button" class="comm-report-link" data-comm-act="clear-parlay-note" data-paid="' + esc(pa.id) + '">Remove text</button>' : "") +
        (!isOwn && cstate.session && cstate.profile
          ? '<button type="button" class="comm-report-link" data-comm-act="open-report" data-rtype="parlay" data-rid="' + esc(pa.id) + '" data-rlabel="' + esc(pa.username) + " — " + n + '-leg parlay">Report</button>'
          : canDel ? '<button type="button" class="comm-report-link" data-comm-act="ask-del-parlay" data-paid="' + esc(pa.id) + '">Delete</button>' : "") +
      "</div>" +
      (cstate.delParlay && cstate.delParlay.id === pa.id && isOwn && canDel ? '<div class="comm-delete-confirm"><p class="small">Delete this parlay? It comes off your page and the feed.</p>' +
        (cstate.delParlay.error ? '<p class="comm-err">' + esc(cstate.delParlay.error) + "</p>" : "") +
        '<div class="comm-acct-btns"><button type="button" class="btn comm-sm-btn comm-danger-btn" data-comm-act="del-parlay" data-paid="' + esc(pa.id) + '">' + (cstate.delParlay.busy ? "Deleting…" : "Yes, delete") + '</button><button type="button" class="btn comm-sm-btn" data-comm-act="keep-parlay">Keep it</button></div></div>' : "") +
    "</article>";
  }

  function renderFeedItem(item) {
    return item && item.kind === "parlay" ? renderParlayCard(item) : renderPickCard(item);
  }

  function toggleParlayLike(id) {
    if (!id) return;
    if (!cstate.session) {
      if (global.RussdexWelcome && global.RussdexWelcome.open) global.RussdexWelcome.open({ force: true });
      else notify("Sign in to like parlays");
      return;
    }
    cstate.client.rpc("toggle_parlay_like", { p_parlay_id: id }).then(function (res) {
      if (res.error) { notify(humanizeError(res.error.message)); return; }
      var d = res.data || {};
      cstate.feed.forEach(function (it) {
        if (it.kind === "parlay" && it.id === id) { it.liked_by_me = !!d.liked; it.likes = Number(d.likes) || 0; }
      });
      renderAll();
    }).catch(function (e) { notify(humanizeError(e && e.message)); });
  }

  function deleteParlay(id) {
    if (!id || !cstate.client) return;
    cstate.client.rpc("delete_parlay", { p_parlay_id: id }).then(function (res) {
      cstate.delParlay = null;
      if (res.error) { notify(humanizeError(res.error.message)); renderAll(); return; }
      cstate.feed = cstate.feed.filter(function (it) { return !(it.kind === "parlay" && it.id === id); });
      notify("Parlay deleted");
      renderAll();
    }).catch(function (e) { cstate.delParlay = null; notify(humanizeError(e && e.message)); renderAll(); });
  }

  function clearParlayNote(id) {
    if (!canModerate() || !id || !cstate.client) return;
    cstate.client.rpc("moderator_clear_parlay_note", { p_parlay_id: id }).then(function (res) {
      if (res.error) { notify(humanizeError(res.error.message)); return; }
      cstate.feed.forEach(function (it) { if (it.kind === "parlay" && it.id === id) it.note = ""; });
      notify("Text removed");
      renderAll();
    }).catch(function (e) { notify(humanizeError(e && e.message)); });
  }

  function feedView() {
    var list = cstate.feed.filter(function (p) {
      var sportOk = cstate.feedSport === "all" || p.sport === cstate.feedSport ||
        (p.kind === "parlay" && Array.isArray(p.legs) && p.legs.some(function (l) { return l.sport === cstate.feedSport; }));
      return sportOk && (cstate.feedResult === "all" || p.status === cstate.feedResult);
    });
    function linkedCount(p) { return Object.prototype.hasOwnProperty.call(p, "source_kind") ? (Number(p.tails)||0)+(Number(p.fades)||0) : 0; }
    if (cstate.feedOrder === "reactions") list.sort(function(a,b) { return linkedCount(b)-linkedCount(a) || String(b.created_at).localeCompare(String(a.created_at)); });
    return list;
  }
  function feedFilters() {
    var sports = Object.keys(SPORT_NAMES).concat(cstate.feed.map(function (p) { return p.sport; }).filter(function(k) { return k && !SPORT_NAMES[k]; })).filter(function(k,i,a) { return a.indexOf(k)===i; });
    function select(id,label,list,value) { return '<label><span>' + label + '</span><select id="' + id + '">' + list.map(function (x) { return '<option value="' + esc(x[0]) + '"' + (value === x[0] ? " selected" : "") + '>' + esc(x[1]) + '</option>'; }).join("") + '</select></label>'; }
    return '<details class="comm-filter-fold"' + (cstate.filtersOpen || cstate.feedSport !== "all" || cstate.feedResult !== "all" || cstate.feedOrder !== "latest" ? " open" : "") + '><summary data-comm-act="toggle-filters">Filter &amp; sort <span aria-hidden="true">⌄</span></summary><div class="comm-feed-filters">' + select("commFeedSport","Sport",[["all","All sports"]].concat(sports.map(function(k) { return [k,sportName(k)]; })),cstate.feedSport) +
      select("commFeedResult","Result",[["all","All results"],["pending","Pending"],["won","Won"],["lost","Lost"],["push","Push"],["void","Void"]],cstate.feedResult) +
      select("commFeedOrder","Sort",[["latest","Latest"],["reactions","Most tailed/faded"]],cstate.feedOrder) + '</div></details>' +
      (cstate.feedOrder === "reactions" || cstate.feedSport !== "all" || cstate.feedResult !== "all" ? '<p class="muted small comm-filter-note">Showing ' + feedView().length + ' of ' + cstate.feed.length + ' loaded posts. <button type="button" class="text-link small" data-comm-act="clear-feed-filters">Clear filters</button></p>' : '');
  }
  function renderCommunityRoot() {
    var root = document.getElementById("communityRoot");
    if (!root) return;
    if (cstate.route || onMembers()) loadDailyEmail();
    if (onMembers() && document.getElementById("commMembers") && (document.activeElement || {}).id === "commMemberSearch") { renderMembers(); return; }
    if (cstate.route) { root.innerHTML = renderProfile(); return; }
    if (cstate.tab === "games" && global.RussdexGames && global.RussdexGames.page()) { root.innerHTML = global.RussdexGames.html(); return; }      // each game is its own page

    var tabsHtml = '<div class="seg comm-subtabs" role="group" aria-label="Community view">' +
      '<button type="button" data-comm-act="tab" data-k="latest" aria-pressed="' + (cstate.tab === "latest" && !cstate.userFilter) + '">Latest</button>' +
      '<button type="button" data-comm-act="tab" data-k="following" aria-pressed="' + (cstate.tab === "following" && !cstate.userFilter) + '">Following</button>' +
      '<button type="button" data-comm-act="tab" data-k="games" aria-pressed="' + (cstate.tab === "games" && !cstate.userFilter) + '">Games</button>' +
      '<button type="button" data-comm-act="tab" data-k="leaderboard" aria-pressed="' + (cstate.tab === "leaderboard" && !cstate.userFilter) + '">Leaderboard</button>' +
      '<button type="button" data-comm-act="tab" data-k="compete" aria-pressed="' + (cstate.tab === "compete" && !cstate.userFilter) + '">Compete</button>' +
      '<button type="button" data-comm-act="tab" data-k="members" aria-pressed="' + (cstate.tab === "members" && !cstate.userFilter) + '">Members</button>' +
      (canModerate() ? '<button type="button" data-comm-act="tab" data-k="reports" aria-pressed="' + (cstate.tab === "reports") + '">Reports</button>' : "") +
    "</div>";

    var bodyHtml = "";
    if (cstate.userFilter) {
      bodyHtml += '<div class="comm-filter-bar"><span>Showing picks by <b>@' + esc(cstate.userFilter) + '</b></span><button type="button" class="text-link small" data-comm-act="clear-user">Back to feed</button></div>';
    }

    if (cstate.tab === "reports" && canModerate()) {
      bodyHtml += renderModeration();
    } else if (onMembers()) {
      bodyHtml += dailyEmailHtml() + membersHtml();
    } else if (cstate.tab === "games" && !cstate.userFilter) {
      bodyHtml += global.RussdexCommunityGames ? global.RussdexCommunityGames.html() : '<p class="loading">Loading games…</p>';
    } else if (cstate.tab === "compete" && !cstate.userFilter) {
      bodyHtml += compete() ? compete().pageHtml() : '<p class="loading">Loading…</p>';
    } else if (cstate.tab === "leaderboard" && !cstate.userFilter) {
      bodyHtml += compete() ? compete().leaderboardHtml() : "";
      bodyHtml += '<button type="button" class="live-games" data-comm-act="game-leaders"><span><b>Games leaderboard</b><small>Pick\'em and Streak, everyone and Russdex</small></span><em>Open</em></button><h2 class="comm-lb-title">Posted picks</h2>';
      bodyHtml += '<div class="comm-lb-head">' +
        '<div class="seg comm-period-seg" role="group" aria-label="Leaderboard timeframe">' +
          '<button type="button" data-comm-act="lb-period" data-k="week" aria-pressed="' + (cstate.lbPeriod === "week") + '">This week</button>' +
          '<button type="button" data-comm-act="lb-period" data-k="all" aria-pressed="' + (cstate.lbPeriod === "all") + '">All time</button>' +
        "</div>" +
        '<span class="muted small">Min 10 graded picks, ranked by net units. Own-line picks don\'t count.</span>' +
      "</div>";

      if (cstate.lbLoading) {
        bodyHtml += '<p class="loading">Loading leaderboard…</p>';
      } else if (cstate.lbError) {
        bodyHtml += '<p class="err">' + esc(cstate.lbError) + "</p>";
      } else if (!cstate.leaderboard.length) {
        bodyHtml += '<section class="card comm-empty"><p>No one has 10 graded picks ' + (cstate.lbPeriod === "week" ? "this week" : "all time") + ' yet.</p><p class="muted small">Post pregame picks from any matchup page to start building a verified record.</p></section>';
      } else {
        var lbRanked = global.RussdexRanking.rank(cstate.leaderboard, "net_units");
        cstate.leaderboard = lbRanked.rows;
        var personal = cstate.leaderboard.findIndex(function(r) { return cstate.session && cstate.session.user.id === r.user_id; });
        if (personal >= 0) {
          var row = cstate.leaderboard[personal], leader = cstate.leaderboard[0], gap = Number(leader.net_units)-Number(row.net_units);
          bodyHtml += '<div class="comm-lb-personal"><div><small>Your position</small><strong>#' + lbRanked.ranks[personal] + '</strong></div><div><small>Win rate</small><strong>' + pct({w:row.wins,l:row.losses}) + '</strong></div><div><small>' + (lbRanked.ranks[personal]===1 ? "Net units" : gap===0 ? "Behind on tiebreaker" : "Behind leader") + '</small><strong>' + esc(gap===0 && lbRanked.ranks[personal]>1 ? pct({w:leader.wins,l:leader.losses}) + " · " + leader.wins + " wins" : fmtUnits(lbRanked.ranks[personal]===1 ? Number(row.net_units) : gap)) + '</strong></div></div>';
        }
        bodyHtml += '<div class="table-scroll"><table class="data comm-lb-table"><thead><tr><th>#</th><th>User</th><th>W-L-P</th><th>Win %</th><th>Net</th><th></th></tr></thead><tbody>';
        for (var i = 0; i < cstate.leaderboard.length; i++) {
          var r = cstate.leaderboard[i];
          var uVal = Number(r.net_units || 0);
          var uCls = uVal > 0 ? "up" : uVal < 0 ? "down" : "";
          var isOwn = cstate.session && cstate.session.user && cstate.session.user.id === r.user_id;
          var isF = !!cstate.followingSet[r.user_id];
          bodyHtml += '<tr class="' + (isOwn ? "comm-lb-me " : "") + (lbRanked.ranks[i]<=3 ? "comm-medal-"+lbRanked.ranks[i] : "") + '">' +
            "<td>" + lbRanked.ranks[i] + "</td>" +
            '<td><button type="button" class="comm-user-btn" data-comm-act="filter-user" data-u="' + esc(r.username) + '">' + avatar(r, "sm") + "<b>" + esc(r.username) + "</b>" + crownMark(r.user_id) + "</button></td>" +
            "<td>" + esc(r.wins + "-" + r.losses + (Number(r.pushes) ? "-" + r.pushes : "")) + "</td>" +
            "<td>" + pct({w:r.wins,l:r.losses}) + "</td>" +
            '<td class="' + uCls + '"><b>' + esc(fmtUnits(uVal)) + "</b></td>" +
            '<td>' + (!isOwn && cstate.session && cstate.profile
              ? '<button type="button" class="comm-follow-btn' + (isF ? " on" : "") + '" data-comm-act="toggle-follow" data-uid="' + esc(r.user_id) + '">' + (isF ? "Following" : "Follow") + "</button>"
              : "") + "</td>" +
          "</tr>";
        }
        bodyHtml += "</tbody></table></div>" + global.RussdexRanking.note(cstate.leaderboard);
      }
    } else {
      if (cstate.tab === "following" && !cstate.session && !cstate.demoData) {
        bodyHtml += '<section class="card comm-empty"><p>Sign in with Google to follow community members and see their latest picks here.</p></section>';
      } else if (cstate.feedLoading && !cstate.feed.length) {
        bodyHtml += '<p class="loading">Loading community picks…</p>';
      } else if (cstate.feedError) {
        bodyHtml += '<p class="err">' + esc(cstate.feedError) + "</p>";
      } else if (!cstate.feed.length) {
        bodyHtml += '<section class="card comm-empty"><p>' +
          (cstate.tab === "following" ? "No picks from people you follow yet." : "No community picks posted yet.") +
          '</p><p class="muted small">Tap <b>Add pick</b> to choose a matchup and post.</p></section>';
      } else {
        
        var shown = feedView();
        bodyHtml += feedFilters() + (shown.length ? '<div class="comm-feed-list">' + shown.map(renderFeedItem).join("") + '</div>' : '<section class="card comm-empty"><p>No loaded picks match these filters.</p></section>');
        if (cstate.feedHasMore) {
          bodyHtml += '<div class="comm-more-wrap"><button type="button" class="btn comm-more-btn" data-comm-act="load-more"' + (cstate.feedLoading ? " disabled" : "") + '>' + (cstate.feedLoading ? "Loading…" : "Load 20 more") + "</button></div>";
        }
      }
    }

    root.innerHTML = '<div class="comm-title comm-feed-heading"><button type="button" class="btn primary comm-add-pick" data-comm-act="find-game">+ Add pick</button></div>'  + renderAccountBar() + tabsHtml + (cstate.tab === "latest" && !cstate.userFilter ? clubhouseHtml() : "") +
      (cstate.fresh.length && (cstate.tab === "latest" || cstate.tab === "following") ? '<button type="button" class="comm-fresh" data-comm-act="show-fresh">' + cstate.fresh.length + " new pick" + (cstate.fresh.length === 1 ? "" : "s") + "</button>" : "") + bodyHtml;
  }

  function renderGameSection(gameId) {
    var box = document.querySelector('[data-comm-game-body="' + gameId.replace(/"/g, '\"') + '"]');
    if (!box) return;
    var gf = cstate.gameFeeds[gameId];
    if (!gf || gf.loading) {
      box.innerHTML = '<p class="muted small">Loading community picks for this matchup…</p>';
      return;
    }
    if (gf.error) {
      box.innerHTML = '<p class="comm-err">' + esc(gf.error) + "</p>";
      return;
    }
    var headNote = cstate.demoData ? '<div class="comm-demo-banner">Example data for preview</div>' : "";
    if (!gf.items.length) {
      box.innerHTML = headNote + '<p class="muted small">No community picks posted on this game yet.</p>';
      return;
    }
    box.innerHTML = headNote + '<div class="comm-feed-list">' + gf.items.map(renderPickCard).join("") + "</div>";
  }

  function ensureOverlay(id) {
    var el = document.getElementById(id);
    if (!el) {
      el = document.createElement("div");
      el.id = id;
      el.className = "comm-overlay";
      el.setAttribute("role", "dialog");
      el.setAttribute("aria-modal", "true");
      document.body.appendChild(el);
    }
    return el;
  }

  function composerLogoHtml(sport, abbr, name, size) {
    var h = host(), raw = "";
    if (abbr && typeof h.mark === "function") {
      try { raw = h.mark(sport, abbr) || ""; } catch (e) { raw = ""; }
    }
    var cls = "comm-tile-logo" + (size ? " " + size : "");
    if (raw) return '<span class="' + cls + '" aria-hidden="true">' + raw + "</span>";
    var label = String(abbr || name || "?").replace(/[^A-Za-z0-9]/g, "").slice(0, 4).toUpperCase() || "?";
    return '<span class="' + cls + ' comm-tile-mono" aria-hidden="true">' + esc(label) + "</span>";
  }

  function composerGameInfo(game) {
    if (!game) return null;
    var extra = (game.game_id && host().gameInfo) ? host().gameInfo(game.game_id) : null;
    if (!extra) return game;
    return {
      game_id: game.game_id || extra.game_id,
      sport: game.sport || extra.sport,
      away_name: game.away_name || extra.away_name || game.away_abbr || extra.away_abbr,
      home_name: game.home_name || extra.home_name || game.home_abbr || extra.home_abbr,
      away_abbr: game.away_abbr || extra.away_abbr || "",
      home_abbr: game.home_abbr || extra.home_abbr || "",
      away_record: game.away_record || extra.away_record || "",
      home_record: game.home_record || extra.home_record || "",
      away_rank: game.away_rank || extra.away_rank || null,
      home_rank: game.home_rank || extra.home_rank || null,
      start_utc: game.start_utc || extra.start_utc
    };
  }

  function composerRecLabel(rank, rec) {
    var bits = [];
    if (rank) bits.push("#" + rank);
    if (rec) bits.push(rec);
    return bits.join(" · ");
  }

  function composerTileHtml(q, g, sel) {
    var k = quoteKey(q);
    var check = sel ? '<span class="comm-tile-check" aria-hidden="true"><svg viewBox="0 0 20 20"><path d="M5 10.5l3.2 3.2L15 7"/></svg></span>' : "";
    var priceLine = '<span class="comm-tile-meta">' + esc(fmtPrice(q.price) + (q.book ? " · " + q.book : "")) + "</span>";
    if (q.market === "total") {
      var isUnder = String(q.side || "").toLowerCase() === "under";
      var arrow = isUnder
        ? '<span class="comm-total-arrow under" aria-hidden="true"><svg viewBox="0 0 24 24"><path d="M12 5v14M6 13l6 6 6-6"/></svg></span>'
        : '<span class="comm-total-arrow over" aria-hidden="true"><svg viewBox="0 0 24 24"><path d="M12 19V5M6 11l6-6 6 6"/></svg></span>';
      return '<button type="button" class="comm-pick-tile comm-total-tile comm-quote-opt' + (sel ? " selected" : "") + '" data-comm-act="select-quote" data-qk="' + esc(k) + '" aria-pressed="' + sel + '">' +
        check + arrow +
        '<span class="comm-total-dir">' + (isUnder ? "UNDER" : "OVER") + '</span>' +
        '<b class="comm-tile-line">' + esc(q.line != null ? String(q.line) : "") + '</b>' +
        priceLine +
      "</button>";
    }
    var sideUp = String(q.side || "").toUpperCase();
    var isDraw = sideUp === "DRAW";
    var awayUp = String((g && g.away_abbr) || "").toUpperCase();
    var homeUp = String((g && g.home_abbr) || "").toUpperCase();
    var isAway = !isDraw && awayUp && sideUp === awayUp;
    var isHome = !isDraw && homeUp && sideUp === homeUp;
    var teamName = isDraw ? "Draw" : isAway ? (g.away_name || g.away_abbr) : isHome ? (g.home_name || g.home_abbr) : String(q.side || "");
    var rec = isAway ? composerRecLabel(g.away_rank, g.away_record) : isHome ? composerRecLabel(g.home_rank, g.home_record) : "";
    var logo = isDraw
      ? '<span class="comm-tile-logo comm-tile-mono" aria-hidden="true">TIE</span>'
      : composerLogoHtml(g && g.sport, isAway ? g.away_abbr : isHome ? g.home_abbr : q.side, teamName);
    var bigVal = q.market === "spread"
      ? (Number(q.line) > 0 ? "+" + Number(q.line) : String(q.line))
      : (isDraw ? fmtPrice(q.price) : "ML " + fmtPrice(q.price));
    var subMeta = q.market === "spread"
      ? esc(fmtPrice(q.price) + (q.book ? " · " + q.book : ""))
      : esc(q.book || "Moneyline");
    return '<button type="button" class="comm-pick-tile comm-quote-opt' + (sel ? " selected" : "") + '" data-comm-act="select-quote" data-qk="' + esc(k) + '" aria-pressed="' + sel + '">' +
      check + logo +
      '<span class="comm-tile-team">' + esc(teamName) + '</span>' +
      (rec ? '<span class="comm-tile-rec">' + esc(rec) + '</span>' : "") +
      '<b class="comm-tile-line">' + esc(bigVal) + '</b>' +
      '<span class="comm-tile-meta">' + subMeta + '</span>' +
    "</button>";
  }

  function renderPostModal() {
    var el = document.getElementById("commPostOverlay");
    if (!cstate.postGameId && !cstate.postPicker) {
      if (el) el.hidden = true;
      return;
    }
    el = ensureOverlay("commPostOverlay");
    el.hidden = false;
    if (el.setAttribute) el.setAttribute("aria-labelledby", "commPostTitle");

    var source = cstate.postSource, game = cstate.postGameMeta;
    var title = cstate.postPicker ? "Add pick" : source ? (source.kind === "tail" ? "Tail pick" : "Fade pick") : "Add pick";
    var inner = '<div class="comm-modal comm-composer"><div class="comm-modal-head"><h3 id="commPostTitle">' + title + '</h3><button type="button" class="comm-close-btn" data-comm-act="close-post" aria-label="Close"' + (cstate.postSubmitting ? " disabled" : "") + '>✕</button></div>';

    if (cstate.demoData) inner += '<div class="comm-demo-banner">Example data for preview</div>';
    inner += authErrorHtml();

    if (cstate.postPicker) {
      if (cstate.postLoading) inner += '<p class="loading">Finding matchups with current lines…</p>';
      else if (cstate.postError) inner += '<p class="comm-err" role="alert">' + esc(cstate.postError) + '</p><button type="button" class="btn" data-comm-act="find-game">Retry</button>';
      else if (!cstate.postGames.length) inner += '<p class="muted small">No upcoming matchups have current community lines yet.</p><button type="button" class="btn" data-comm-act="find-game">Refresh matchups</button>';
      else {
        var sports = [...new Set(cstate.postGames.map(function(g){return g.sport;}))];
        inner += '<div class="comm-picker-controls"><label for="commGameSearch" class="offscreen">Search by team or fighter</label><input id="commGameSearch" type="search" placeholder="Search teams or fighters" autocomplete="off" value="' + esc(cstate.postSearch) + '"><label for="commGameSport" class="offscreen">Sport</label><select id="commGameSport">' + [["all","All sports"]].concat(sports.map(function(k){return [k,sportName(k)];})).map(function(x){return '<option value="' + esc(x[0]) + '"' + (x[0] === cstate.postSport ? " selected" : "") + '>' + esc(x[1]) + '</option>';}).join("") + '</select></div><div id="commGameList" class="comm-game-list">' + pickerRowsHtml() + '</div>';
      }
    } else if (cstate.postMessage) {
      inner += '<div class="comm-post-success" role="status"><b>✓ Pick posted</b><p>' + esc(cstate.postMessage) + '</p></div><div class="comm-modal-actions"><button type="button" class="btn primary" data-comm-act="find-game">Add another pick</button><button type="button" class="btn" data-comm-act="close-post">Done</button></div>';
    } else {
      var gInfo = composerGameInfo(game);
      if (gInfo) {
        var aRec = composerRecLabel(gInfo.away_rank, gInfo.away_record);
        var hRec = composerRecLabel(gInfo.home_rank, gInfo.home_record);
        inner += '<div class="comm-compose-matchup">' +
          '<div class="comm-compose-teams">' +
            '<div class="comm-compose-side">' + composerLogoHtml(gInfo.sport, gInfo.away_abbr, gInfo.away_name, "sm") + '<div><b>' + esc(gInfo.away_abbr || gInfo.away_name || "") + '</b>' + (aRec ? '<small>' + esc(aRec) + '</small>' : "") + '</div></div>' +
            '<span class="comm-compose-at" aria-hidden="true">@</span>' +
            '<div class="comm-compose-side">' + composerLogoHtml(gInfo.sport, gInfo.home_abbr, gInfo.home_name, "sm") + '<div><b>' + esc(gInfo.home_abbr || gInfo.home_name || "") + '</b>' + (hRec ? '<small>' + esc(hRec) + '</small>' : "") + '</div></div>' +
          '</div>' +
          '<div class="comm-compose-meta"><small>' + (cstate.postLive ? '<em class="comm-live-tag">Live</em> ' + esc(liveScore(cstate.postLive, gInfo.away_abbr, gInfo.home_abbr) || sportName(gInfo.sport)) : esc(sportName(gInfo.sport) + " · " + startLabel(gInfo.start_utc))) + '</small>' + (source ? "" : '<button type="button" class="text-link small" data-comm-act="find-game">Change</button>') + '</div>' +
        '</div>';
      }
      if (source) inner += '<div class="comm-source-preview"><b>' + (source.kind === "tail" ? "Tailing " : "Fading ") + '@' + esc(source.username) + '</b><span>Original: ' + esc(fmtLine(source.market, source.side, source.line) + " (" + fmtPrice(source.price) + ")") + '</span><small>Choose the current ' + (source.kind === "tail" ? "matching" : "opposing") + ' line below. Your pick is graded at your posted line.</small></div>';
      if (!cstate.session && !cstate.demoData) {
        inner += '<p class="muted small">Sign in with Google to post your pick publicly.</p><button type="button" class="btn primary comm-google-btn" data-comm-act="google-signin">Continue with Google</button>';
      } else if (!cstate.profile && !cstate.demoData) {
        inner += '<p class="muted small">Choose a public username first (3–20 letters, numbers, or underscores).</p><form class="comm-username-form" data-comm-form="username"><input type="text" name="username" maxlength="20" minlength="3" pattern="[A-Za-z0-9_]{3,20}" placeholder="Username" value="' + esc(cstate.usernameInput) + '" required autocomplete="off"><button type="submit" class="btn primary"' + (cstate.usernameBusy ? " disabled" : "") + '>Save</button></form>' + (cstate.usernameError ? '<p class="comm-err">' + esc(cstate.usernameError) + '</p>' : "");
      } else if (cstate.postLoading) {
        inner += '<p class="loading" role="status">Loading synced lines…</p><button type="button" class="text-link" data-comm-act="retry-post-lines">Retry now</button>';
      } else if (!cstate.postQuotes.length) {
        inner += '<p class="muted small">' + (cstate.postError ? esc(cstate.postError) : source ? "No current matching line is available for this pick." : cstate.postLive ? "Live lines are paused right now." : "No active synced lines are available for this game yet.") + '</p><div class="comm-modal-actions"><button type="button" class="btn primary" data-comm-act="retry-post-lines">Retry lines</button>' + (source ? "" : '<button type="button" class="btn" data-comm-act="find-game">Choose another matchup</button>') + '</div>';
      } else {
        var marketOrder = [["spread","Spread"],["total","Total"],["moneyline","Moneyline"]];
        var availMarkets = marketOrder.filter(function(g) {
          return cstate.postQuotes.some(function(q) { return q.market === g[0]; });
        });
        var chosen = chosenQuote(), own = cstate.postOwn;
        var activeMarket = availMarkets.some(function(g) { return g[0] === cstate.postMarket; })
          ? cstate.postMarket
          : (chosen && availMarkets.some(function(g) { return g[0] === chosen.market; }) ? chosen.market : (availMarkets[0] ? availMarkets[0][0] : ""));
        if (availMarkets.length > 1) {
          inner += '<div class="comm-market-tabs" role="tablist" aria-label="Betting market">';
          availMarkets.forEach(function(g) {
            var isAct = g[0] === activeMarket;
            var hasPicked = chosen && chosen.market === g[0];
            inner += '<button type="button" role="tab" class="comm-market-tab' + (isAct ? " active" : "") + '" data-comm-act="post-market" data-m="' + g[0] + '" aria-selected="' + isAct + '">' + g[1] + (hasPicked ? '<span class="comm-market-dot" aria-hidden="true"></span>' : "") + '</button>';
          });
          inner += '</div>';
        }
        var activeQuotes = cstate.postQuotes.filter(function(q) { return !activeMarket || q.market === activeMarket; });
        var tileCols = activeQuotes.length === 3 ? " cols-3" : "";
        inner += '<div class="comm-pick-tiles' + tileCols + '">';
        activeQuotes.forEach(function(q) {
          var k = quoteKey(q), sel = k === cstate.postSelectedKey;
          inner += composerTileHtml(q, gInfo, sel);
        });
        inner += '</div>';
        if (cstate.postLive) inner += '<p class="muted small comm-live-note">Updates every few seconds. If the line moves a little while you post, you get the newest one.</p>';
        if (chosen && !own && (!cstate.postLive || cstate.postLive.flexible)) inner += '<button type="button" class="text-link small comm-own-link" data-comm-act="own-line">Edit line or odds</button>';
        if (chosen && own) {
          var signed = function (id, label, act, sign, value) {
            return '<label for="' + id + '">' + label + '</label><div class="comm-signed">' + (act ? '<button type="button" class="btn" data-comm-act="' + act + '" aria-label="' + (sign < 0 ? "Minus, tap for plus" : "Plus, tap for minus") + '">' + (sign < 0 ? "−" : "+") + '</button>' : "") + '<input id="' + id + '" type="text" inputmode="decimal" maxlength="6" autocomplete="off" value="' + esc(value) + '"></div>';
          };
          inner += '<div class="comm-own"><div class="comm-own-row">' + (chosen.market === "moneyline" ? "" : "<div>" + signed("commOwnLine", "Your line", chosen.market === "spread" ? "own-sign" : "", own.sign, own.line) + "</div>") + "<div>" + signed("commOwnPrice", "Your odds", "own-psign", own.psign, own.price) + "</div></div>" +
            '<label for="commOwnBook">Sportsbook</label><select id="commOwnBook">' + BOOKS.map(function (b) { return "<option" + (b === own.book ? " selected" : "") + ">" + esc(b) + "</option>"; }).join("") + '</select><p class="muted small">Own lines don’t count on the leaderboard. <button type="button" class="text-link small" data-comm-act="own-off">Use current line</button></p></div>';
        }
        var presets = ["0.5", "1", "2", "3", "5"];
        inner += '<div class="comm-unit-section">' +
          '<div class="comm-unit-head"><label for="commUnits">Units</label><small>' + esc(unitsHint()) + '</small></div>' +
          '<div class="comm-unit-controls">' +
            '<div class="comm-unit-pills" role="group" aria-label="Quick units">' +
              presets.map(function(u) {
                var actU = String(cstate.postUnits || "").trim() === u;
                return '<button type="button" class="comm-unit-pill' + (actU ? " selected" : "") + '" data-comm-act="pick-units" data-u="' + u + '" aria-pressed="' + actU + '">' + u + 'u</button>';
              }).join("") +
            '</div>' +
            '<div class="comm-unit-input"><input id="commUnits" type="text" inputmode="decimal" maxlength="5" autocomplete="off" value="' + esc(cstate.postUnits) + '" aria-describedby="commRisk" aria-invalid="' + (validUnits() === null) + '"><span>u</span></div>' +
          '</div>' +
          '<p class="comm-risk" id="commRisk" aria-live="polite">' + esc(riskText()) + '</p>' +
        '</div>' +
        '<div class="comm-note-box">' +
          '<div class="comm-note-head"><label for="commNote">Add a note <span class="comm-note-opt">Optional</span></label><span id="commNoteLeft" class="comm-note-count">' + cstate.postNote.length + '/280</span></div>' +
          '<textarea id="commNote" maxlength="280" rows="2" placeholder="Write something about this pick… (matchup, injury, line value)">' + esc(cstate.postNote) + '</textarea>' +
        '</div>';
        if (source && !cstate.postDecimal) inner += cstate.postRulesLoading ? '<p class="muted small">Checking whether attributed picks are available…</p>' : '<p class="comm-err">Attributed picks are not verified as available. You can review the line or retry.</p><button type="button" class="text-link" data-comm-act="retry-post-lines">Retry lines</button>';
        if (cstate.postError) inner += '<p class="comm-err" role="alert">' + esc(cstate.postError) + '</p>';
        var submitPickLabel = chosen ? " · " + fmtLine(chosen.market, chosen.side, chosen.line) : "";
        if (composerPregameClosed()) inner += '<p class="comm-err" role="status">Pregame picks are locked. The game has started or its pregame status is being checked.</p>';
        var canAddParlay = !!chosen && !cstate.postLive && !cstate.postOwn && chosen.price != null && !composerPregameClosed();
        inner += '<div class="comm-modal-actions comm-composer-footer">' +
          '<button type="button" id="commSubmitPick" class="btn primary comm-submit-btn" data-comm-act="submit-post"' + (postDisabled() ? " disabled" : "") + '>' + (cstate.postSubmitting ? "Posting…" : (cstate.postLive ? "Post live pick" : "Post pick") + submitPickLabel + (validUnits() === null ? "" : " · " + validUnits() + "u")) + '</button>' +
          (canAddParlay ? '<button type="button" class="btn comm-add-parlay-btn" data-comm-act="add-to-parlay">+ Add to parlay</button>' : '') +
          '<small class="muted">' + (cstate.postLive ? "Public pick · Live picks can\'t be deleted" : "Public pick · Deletion locks when line or odds move") + '</small></div>';
      }
    }
    inner += "</div>";
    var was = el.querySelector && el.querySelector(".comm-modal"), top = was && !cstate.postResetScroll ? was.scrollTop : 0;
    var active = document.activeElement, aid = active && active.id, selection = active && [active.selectionStart, active.selectionEnd];
    var keepFocus = !cstate.postResetScroll && ["commGameSearch","commGameSport","commUnits","commOwnPrice","commOwnLine","commOwnBook","commNote"].indexOf(aid) >= 0;
    cstate.postResetScroll = false;
    el.innerHTML = inner;
    was = el.querySelector && el.querySelector(".comm-modal");
    if (was) was.scrollTop = top;
    if (keepFocus) {
      var field = document.getElementById(aid);
      if (field && field.focus) {
        field.focus({preventScroll:true});
        if (field.setSelectionRange && selection && selection[0] != null) try { field.setSelectionRange(selection[0],selection[1]); } catch(e) {}
      }
    }
  }

  function renderReportModal() {
    var el = document.getElementById("commReportOverlay");
    if (!cstate.reportTarget) {
      if (el) el.hidden = true;
      return;
    }
    el = ensureOverlay("commReportOverlay");
    el.hidden = false;
    var opts = REPORT_REASONS.map(function (r) {
      return '<label class="comm-radio"><input type="radio" name="comm_reason" value="' + esc(r.key) + '"' + (cstate.reportReason === r.key ? " checked" : "") + '> ' + esc(r.label) + "</label>";
    }).join("");
    el.innerHTML = '<div class="comm-modal">' +
      '<div class="comm-modal-head"><h3>Report item</h3><button type="button" class="comm-close-btn" data-comm-act="close-report" aria-label="Close">✕</button></div>' +
      '<p class="muted small">' + esc(cstate.reportTarget.label || "") + "</p>" +
      '<div class="comm-radio-list">' + opts + "</div>" +
      (cstate.reportMsg ? '<p class="small">' + esc(cstate.reportMsg) + "</p>" : "") +
      '<div class="comm-modal-actions">' +
        '<button type="button" class="btn primary" data-comm-act="submit-report"' + (cstate.reportBusy ? " disabled" : "") + '>' + (cstate.reportBusy ? "Sending…" : "Submit report") + "</button>" +
        '<button type="button" class="btn" data-comm-act="close-report">Cancel</button>' +
      "</div>" +
    "</div>";
  }

  function renderAll() {
    notifyHeaderAuth();
    renderCommunityRoot();
    renderPostModal();
    renderReportModal();
    renderPeople();
    renderEditor();
    if (compete()) compete().renderOverlay();
  }

  function handleClick(e) {
    var t = e.target && e.target.closest ? e.target.closest("[data-comm-act]") : null;
    if (!t) return;
    var act = t.getAttribute("data-comm-act");
    if (act && act.indexOf("mod-") === 0) { handleModerationClick(t, act); return; }
    if (act === "google-signin") signInWithGoogle();
    else if (act === "sign-out") signOut();
    else if (act === "ask-delete") { cstate.profileSettingsOpen = false; cstate.confirmDelete = true; renderAll(); }
    else if (act === "cancel-delete") { cstate.confirmDelete = false; renderAll(); }
    else if (act === "confirm-delete") executeDeleteAccount();
    else if (act === "tab") {
      var nextTab = t.getAttribute("data-k") || "latest";
      if (nextTab === "reports" && !canModerate()) return;
      cstate.tab = nextTab;
      cstate.userFilter = null;
      modState.confirmId = null;
      if (host().tabChanged) host().tabChanged(nextTab);
      if (nextTab === "games") { if (global.RussdexGames) global.RussdexGames.setPage("games"); if (global.RussdexCommunityGames) global.RussdexCommunityGames.closeGame(); renderAll(); withGamesBoard(function (m) { m.onShow(); renderAll(); }); }
      else if (cstate.tab === "reports") {
        if (!modState.busy) loadModerationReports(false);
        else renderAll();
      }
      else if (cstate.tab === "leaderboard") { withCompete(function (m) { m.start(competeKit()); m.onShow("leaderboard"); renderAll(); }); loadLeaderboard(); }
      else if (cstate.tab === "members") loadMembers(false);
      else if (cstate.tab === "compete") { renderAll(); withCompete(function (m) { m.start(competeKit()); m.onShow("compete"); renderAll(); }); }
      else loadFeed(true);
    }
    else if (act === "lb-period") {
      cstate.lbPeriod = t.getAttribute("data-k") === "all" ? "all" : "week";
      loadLeaderboard();
    }
    else if (act === "load-more") loadFeed(false);
    else if (act === "more-members") loadMembers(true);
    else if (act === "retry-members") loadMembers(false);
    else if (act === "sort-members") { cstate.members.sort = t.getAttribute("data-k") || "new"; loadMembers(false); renderCommunityRoot(); }
    else if (act === "daily-email") setDailyEmail();
    else if (act === "clear-feed-filters") { cstate.feedSport = cstate.feedResult = "all"; cstate.feedOrder = "latest"; renderCommunityRoot(); }
    else if (act === "club-go") {
      var dest = t.getAttribute("data-k");
      if (/^games\/(pickem|streak|groups|leaders|rivals)$/.test(dest) && host().go) host().go(dest);
    }
    else if (act === "pick-chat") { var chatId = t.getAttribute("data-gid"); if (chatId) withGames(function (m) { m.openChat(chatId); }); }
    else if (act === "chart-range") { var range = t.getAttribute("data-k"); if (["10","30","100","all"].indexOf(range) >= 0) { cstate.chartRange = range; renderCommunityRoot(); } }
    else if (act === "filter-user") {
      cstate.people = null; renderPeople();
      openUser(t.getAttribute("data-u"));
    }
    else if (act === "open-game") { if (host().openGame) host().openGame(t.getAttribute("data-gid")); }
    else if (act === "find-game") openPostPicker();
    else if (act === "retry-post-lines" && cstate.postGameId && !cstate.postSubmitting) openPostModal(cstate.postGameId, {game:cstate.postGameMeta, source:cstate.postSource});
    else if (act === "choose-post-game") {
      var gid = t.getAttribute("data-gid"), game = cstate.postGames.filter(function(g){return g.game_id === gid;})[0];
      if (game) openPostModal(gid, {game:game});
    }
    else if (act === "toggle-club") cstate.clubOpen = !cstate.clubOpen;
    else if (act === "toggle-filters") cstate.filtersOpen = !cstate.filtersOpen;
    else if (act === "toggle-note") cstate.postNoteOpen = !cstate.postNoteOpen;
    else if (act === "back-feed") openUser(null);
    else if (act === "retry-profile" && cstate.route) { loadProfile(cstate.route); loadFeed(true); }
    else if (act === "show-fresh") { takeFresh(); renderAll(); if (global.scrollTo) global.scrollTo(0, 0); }
    else if (act === "edit-profile") openEditor();
    else if (act === "close-edit") { cstate.edit = null; renderEditor(); }
    else if (act === "save-edit") saveEditor();
    else if (act === "drop-picture" && cstate.edit) { cstate.edit.blob = null; cstate.edit.preview = ""; cstate.edit.remove = true; renderEditor(); }
    else if (act === "clear-profile" || act === "allow-pictures") moderateProfile(t.getAttribute("data-uid"), act === "allow-pictures");
    else if (act === "clear-user") {
      cstate.userFilter = null;
      loadFeed(true);
    }
    else if (act === "toggle-follow") toggleFollow(t.getAttribute("data-uid"));
    else if (act === "post-market") { cstate.postMarket = t.getAttribute("data-m") || ""; renderPostModal(); }
    else if (act === "pick-units") { cstate.postUnits = t.getAttribute("data-u") || "1"; renderPostModal(); }
    else if (act === "select-quote") { cstate.postSelectedKey = t.getAttribute("data-qk") || ""; var sq = chosenQuote(); if (sq) cstate.postMarket = sq.market; cstate.postOwn = null; cstate.postMessage = ""; cstate.postError = ""; renderPostModal(); }
    else if (act === "own-line") {
      var oq = chosenQuote();
      if (oq) cstate.postOwn = { sign: Number(oq.line) < 0 ? -1 : 1, line: oq.line == null ? "" : String(Math.abs(oq.line)), psign: oq.price < 0 ? -1 : 1, price: String(Math.abs(oq.price)), book: BOOKS.indexOf(oq.book) >= 0 ? oq.book : "Other" };
      renderPostModal();
    }
    else if (act === "own-off") { cstate.postOwn = null; cstate.postError = ""; renderPostModal(); }
    else if ((act === "own-sign" || act === "own-psign") && cstate.postOwn) { var sk = act === "own-sign" ? "sign" : "psign"; cstate.postOwn[sk] = -cstate.postOwn[sk]; renderPostModal(); }
    else if (act === "clear-note") clearNote(t.getAttribute("data-pid"));
    else if (act === "people") openPeople(t.getAttribute("data-k"));
    else if (act === "close-people") { cstate.people = null; renderPeople(); }
    else if (act === "profile-badges") {
      cstate.profileBadgesOpen = !cstate.profileBadgesOpen;
      var panel = document.getElementById("commProfileBadgePanel");
      if (panel) panel.hidden = !cstate.profileBadgesOpen;
      t.setAttribute("aria-expanded", String(cstate.profileBadgesOpen));
    }
    else if (act === "profile-settings") cstate.profileSettingsOpen = !cstate.profileSettingsOpen;
    else if (act === "badge-list") cstate.badgesOpen = !cstate.badgesOpen;      // the browser opens it; this keeps it open when the page redraws
    else if (act === "game-leaders") { if (host().go) host().go("games/leaders"); }
    else if (act === "rival") { var rv = t.getAttribute("data-u"); withGames(function (m) { m.openRival(rv); }); }
    else if (act === "recap") { var rc = t.getAttribute("data-u"); withGames(function (m) { m.openRecap(rc, 0); }); }
    else if (act === "drop-message" && canModerate()) {
      cstate.client.rpc("delete_message", { p_id: t.getAttribute("data-mid") }).then(function (res) { notify(res.error ? humanizeError(res.error.message) : "Message removed"); loadModerationReports(false); });
    }
    else if (act === "wear-badge") wearBadge(t.getAttribute("data-b"));
    else if (act === "open-team") { if (host().openTeam) host().openTeam(t.getAttribute("data-s"), t.getAttribute("data-a")); }
    else if (act === "open-player") { if (host().openPlayer) host().openPlayer(t.getAttribute("data-s"), t.getAttribute("data-t"), t.getAttribute("data-n")); }
    else if (act === "drop-team" && cstate.edit) { cstate.edit.teams = cstate.edit.teams.filter(function (k) { return k !== t.getAttribute("data-k"); }); renderEditor(); }
    else if (act === "main-team" && cstate.edit) { var mk = t.getAttribute("data-k"); cstate.edit.teams = [mk].concat(cstate.edit.teams.filter(function (k) { return k !== mk; })); renderEditor(); }
    else if (act === "react") react(t.getAttribute("data-pid"), t.getAttribute("data-kind"));
    else if (act === "like-pick") togglePickLike(t.getAttribute("data-pid"));
    else if (act === "like-parlay") toggleParlayLike(t.getAttribute("data-paid"));
    else if (act === "ask-del-parlay") { cstate.delParlay = { id: t.getAttribute("data-paid") }; renderAll(); }
    else if (act === "keep-parlay") { cstate.delParlay = null; renderAll(); }
    else if (act === "del-parlay") deleteParlay(t.getAttribute("data-paid"));
    else if (act === "clear-parlay-note") clearParlayNote(t.getAttribute("data-paid"));
    else if (act === "add-to-parlay") {
      var q = chosenQuote();
      var g = cstate.postGame || cstate.postGameMeta || (host().gameInfo ? host().gameInfo(cstate.postGameId) : null);
      if (q && global.RussdexParlays && composerPregameClosed()) {
        cstate.postError = "Pregame picks are locked for this game.";
        renderPostModal();
      } else if (q && global.RussdexParlays) {
        var r = global.RussdexParlays.addLeg({
          game_id: cstate.postGameId,
          sport: (g && g.sport) || q.sport || "",
          away_abbr: (g && g.away && g.away.abbr) || (g && g.away_abbr) || "",
          home_abbr: (g && g.home && g.home.abbr) || (g && g.home_abbr) || "",
          away_name: (g && g.away && (g.away.name || g.away.abbr)) || (g && (g.away_name || g.away_abbr)) || "",
          home_name: (g && g.home && (g.home.name || g.home.abbr)) || (g && (g.home_name || g.home_abbr)) || "",
          away_logo: (g && g.away && g.away.logo) || "",
          home_logo: (g && g.home && g.home.logo) || "",
          start_utc: (g && g.start_utc) || null,
          market: q.market,
          side: q.side,
          line: q.line,
          price: q.price,
          book: q.book
        }, { open: true });
        if (r && r.ok) { ++postSeq; cstate.postGameId = null; cstate.postPicker = false; renderPostModal(); }
      }
    }
    else if (act === "ask-del-pick") { cstate.delPick = { id: t.getAttribute("data-pid"), busy: false, error: "" }; renderAll(); }
    else if (act === "keep-pick") { cstate.delPick = null; renderAll(); }
    else if (act === "del-pick") deletePick();
    else if (act === "submit-post") submitPostPick();
    else if (act === "close-post" && !cstate.postSubmitting) { ++postSeq; cstate.postGameId = null; cstate.postPicker = false; renderPostModal(); }
    else if (act === "open-report") {
      cstate.reportTarget = {
        type: t.getAttribute("data-rtype") || "pick",
        id: t.getAttribute("data-rid"),
        label: t.getAttribute("data-rlabel") || ""
      };
      cstate.reportReason = cstate.reportTarget.type === "message" ? "offensive_note" : "offensive_username";
      cstate.reportMsg = "";
      renderReportModal();
    }
    else if (act === "close-report") { cstate.reportTarget = null; renderReportModal(); }
    else if (act === "submit-report") submitReport();
  }

  // The page redraws itself now and then; keep what someone is typing.
  function handleInput(e) {
    if (e.target && e.target.name === "username" && e.target.closest && e.target.closest('[data-comm-form="username"]')) cstate.usernameInput = e.target.value;
    if (e.target && e.target.id === "commUnits") { cstate.postUnits = e.target.value; updatePostPreview(); }
    if (e.target && e.target.id === "commMemberSearch") {
      cstate.members.search = e.target.value.trim().slice(0, 20);
      clearTimeout(memTimer); memTimer = setTimeout(function () { loadMembers(false); }, 300);
    }
    if (e.target && e.target.id === "commGameSearch") {
      cstate.postSearch = e.target.value;
      var list = document.getElementById("commGameList");
      if (list) list.innerHTML = pickerRowsHtml();
    }
    if (e.target && e.target.id === "commNote") {
      cstate.postNote = e.target.value;
      var room = document.getElementById("commNoteLeft");
      if (room) room.textContent = e.target.value.length + "/280";
    }
    if (e.target && cstate.postOwn && (e.target.id === "commOwnLine" || e.target.id === "commOwnPrice")) {
      cstate.postOwn[e.target.id === "commOwnLine" ? "line" : "price"] = e.target.value.trim();
      updatePostPreview();
    }
    if (e.target && cstate.edit && e.target.id === "commBio") {
      cstate.edit.bio = e.target.value;
      var left = document.getElementById("commBioLeft");
      if (left) left.textContent = 160 - e.target.value.length;
    }
  }

  function handleChange(e) {
    var id = e.target && e.target.id;
    if (id === "commGameSport") {
      cstate.postSport = e.target.value;
      var list = document.getElementById("commGameList");
      if (list) list.innerHTML = pickerRowsHtml();
      return;
    }
    if (id === "commFeedSport" || id === "commFeedResult" || id === "commFeedOrder") {
      var val = e.target.value;
      if (id === "commFeedSport") cstate.feedSport = val;
      if (id === "commFeedResult" && ["all","pending","won","lost","push","void"].indexOf(val) >= 0) cstate.feedResult = val;
      if (id === "commFeedOrder" && ["latest","reactions"].indexOf(val) >= 0) cstate.feedOrder = val;
      renderCommunityRoot(); return;
    }
    if (e.target && e.target.name === "comm_reason") {
      cstate.reportReason = e.target.value;
    }
    if (e.target && cstate.postOwn && e.target.id === "commOwnBook") cstate.postOwn.book = e.target.value;
    if (e.target && cstate.edit && e.target.id === "commTeam") {
      if (e.target.value && cstate.edit.teams.indexOf(e.target.value) < 0 && cstate.edit.teams.length < MAX_TEAMS) cstate.edit.teams.push(e.target.value);
      renderEditor();
    }
    if (e.target && cstate.edit && e.target.id === "commPhoto" && e.target.files && e.target.files[0]) choosePicture(e.target.files[0]);
  }

  function handleSubmit(e) {
    var form = e.target && e.target.closest ? e.target.closest('[data-comm-form="username"]') : null;
    if (!form) return;
    e.preventDefault();
    var inp = form.querySelector('input[name="username"]');
    cstate.usernameInput = inp ? inp.value : "";
    submitUsername(cstate.usernameInput);
  }

  if (typeof document !== "undefined") {
    document.addEventListener("click", handleClick);
    document.addEventListener("change", handleChange);
    document.addEventListener("input", handleInput);
    document.addEventListener("submit", handleSubmit);
    document.addEventListener("keydown", function(e) { if (e.key === "Escape" && (cstate.postGameId || cstate.postPicker) && !cstate.postSubmitting) { ++postSeq; cstate.postGameId = null; cstate.postPicker = false; renderPostModal(); } });
  }

  // ----- Live feed -----
  function takeFresh() {
    cstate.newIds = {};
    cstate.fresh.forEach(function (p) { cstate.newIds[p.id] = true; });
    cstate.feed = cstate.fresh.concat(cstate.feed);
    cstate.fresh = [];
  }

  function pollFeed() {
    if (typeof document === "undefined" || document.hidden || !document.getElementById("communityRoot") || !cstate.client) return;
    if (cstate.demoData || cstate.feedLoading) return;
    if (cstate.route) {
      var route = cstate.route, profileSeq = feedSeq;
      cstate.client.rpc("get_community_feed", { p_mode: "user", p_username: route, p_limit: PAGE_SIZE }).then(function(res) {
        if (route !== cstate.route || profileSeq !== feedSeq || res.error || !Array.isArray(res.data)) return;
        var changed = false;
        res.data.forEach(function(row) {
          eachCopy(row.id, function(p) {
            if (row.line_locked_at !== p.line_locked_at || row.game_status !== p.game_status) {
              p.line_locked_at = row.line_locked_at; p.game_status = row.game_status; changed = true;
            }
          });
        });
        if (changed) renderCommunityRoot();
      }).catch(function(){});
      return;
    }
    if (cstate.userFilter || (cstate.tab !== "latest" && cstate.tab !== "following")) return;
    if (cstate.tab === "following" && !cstate.session) return;
    loadClubhouse(false);
    var seq = feedSeq;
    cstate.client.rpc("get_community_feed", { p_mode: cstate.tab, p_limit: PAGE_SIZE }).then(function (res) {
      if (seq !== feedSeq || res.error || !Array.isArray(res.data) || cstate.route) return;
      var known = {}, changed = false, top = cstate.feed[0];
      cstate.feed.concat(cstate.fresh).forEach(function (p) { known[p.id] = p; });
      var incoming = res.data.filter(function (p) {
        var old = known[p.id];
        if (!old) return !top || p.created_at >= top.created_at;
        if (reacting[p.id]) return false;
        if (old.status !== p.status || old.away_score !== p.away_score || old.home_score !== p.home_score || old.avatar_version !== p.avatar_version || old.note !== p.note || old.tails !== p.tails || old.fades !== p.fades || old.badge !== p.badge || old.line_locked_at !== p.line_locked_at || old.game_status !== p.game_status) { Object.assign(old, p); changed = true; }
        return false;
      });
      // A pick missing from the newest page was deleted by its owner.
      var back = {}, oldest = res.data.length < PAGE_SIZE ? "" : res.data[res.data.length - 1].created_at, before = cstate.feed.length + cstate.fresh.length;
      res.data.forEach(function (p) { back[p.id] = true; });
      dropPicks(function (p) { return !back[p.id] && p.created_at > oldest; });
      if (before !== cstate.feed.length + cstate.fresh.length) changed = true;
      if (incoming.length) {
        cstate.fresh = incoming.concat(cstate.fresh);
        if (!(global.scrollY > 300)) takeFresh();
        changed = true;
      }
      if (changed) renderCommunityRoot();
    }).catch(function () {});
  }
  if (typeof document !== "undefined" && typeof global.setInterval === "function") global.setInterval(pollFeed, 20000);

  // ----- Profiles -----
  var profSeq = 0;
  function loadProfile(name) {
    var seq = ++profSeq;
    if (cstate.demoData) {
      cstate.prof = { data: (cstate.demoData.profiles || {})[name] || null, parlaySummary: (cstate.demoData.parlaySummaries || {})[name] || null };
      renderCommunityRoot();
      return Promise.resolve();
    }
    if (!cstate.prof || cstate.prof.error || !cstate.prof.data || !cstate.prof.data.user || cstate.prof.data.user.username !== name) {
      cstate.prof = { loading: true };
      renderCommunityRoot();
    }
    var primaryReq = init().then(function () {
      return withTimeout(
        cstate.client.rpc("get_profile", { p_username: name }),
        RPC_TIMEOUT_MS,
        "get_profile timed out after " + Math.round(RPC_TIMEOUT_MS / 1000) + "s."
      );
    });
    return primaryReq.then(function (res) {
      if (res && res.error && res.error.code !== "PGRST202" && /jwt|token|401|auth/i.test(String(res.error.message || "") + " " + String(res.error.code || "")) && typeof global.fetch === "function") {
        return withTimeout(fetchPublicRpc("get_profile", { p_username: name }), RPC_TIMEOUT_MS, "Public profile fallback timed out.");
      }
      return res;
    }, function (primaryErr) {
      if (typeof global.fetch === "function") {
        return withTimeout(fetchPublicRpc("get_profile", { p_username: name }), RPC_TIMEOUT_MS, "Public profile fallback timed out.")
          .catch(function (fbErr) {
            throw new Error(formatProfDetail(primaryErr) + " | fallback: " + formatProfDetail(fbErr));
          });
      }
      throw primaryErr;
    }).then(function (res) {
      if (seq !== profSeq) return;
      if (!res) cstate.prof = { error: "Could not load this profile right now. Try again.", detail: "Empty response from get_profile." };
      else if (res.error && res.error.code === "PGRST202") cstate.prof = { basic: true };      // the database update hasn't been run yet
      else if (res.error) cstate.prof = { error: humanizeError(res.error.message), detail: formatProfDetail(res.error) };
      else cstate.prof = { data: res.data && res.data.user ? res.data : null };
      cstate.tails = null;
      if (cstate.prof.data && cstate.session && cstate.session.user && cstate.session.user.id === cstate.prof.data.user.user_id) {
        withTimeout(cstate.client.rpc("get_my_tails"), RPC_TIMEOUT_MS, "Tails timed out.")
          .then(function (r) { if (seq === profSeq && r && !r.error && r.data && r.data.tail) { cstate.tails = r.data; renderCommunityRoot(); } })
          .catch(function () {});
      }
      renderCommunityRoot();
    }).catch(function (e) {
      if (seq !== profSeq) return;
      var msg = e && /timed out|too long/i.test(e.message || "")
        ? "This profile took too long to load. Check your connection and try again."
        : "Could not load this profile right now. Try again.";
      cstate.prof = { error: msg, detail: formatProfDetail(e) };
      renderCommunityRoot();
    });
  }

  function rec(x) { return x.w + "–" + x.l + (Number(x.p) ? "–" + x.p : ""); }
  function pct(x) { var n = Number(x.w) + Number(x.l); return n ? Math.round(100 * x.w / n) + "%" : "–"; }
  function tone(v) { return Number(v) > 0 ? "up" : Number(v) < 0 ? "down" : ""; }
  function plural(n, one) { return n + " " + one + (Number(n) === 1 ? "" : "s"); }

  // Running units on the same picks: this person against Russdex.
  function unitsChart(curve, who) {
    var you = [0], rx = [0];
    curve.forEach(function (c) { if (c[2] == null) return; you.push(you[you.length - 1] + Number(c[1])); rx.push(rx[rx.length - 1] + Number(c[2])); });
    if (you.length < 4) return "";
    var W = 320, H = 120, all = you.concat(rx), lo = Math.min.apply(null, all), hi = Math.max.apply(null, all), span = Math.max(hi - lo, 1);
    var x = function (i) { return (4 + i * (W - 8) / (you.length - 1)).toFixed(1); }, y = function (v) { return (8 + (hi - v) * (H - 16) / span).toFixed(1); };
    var path = function (a) { return a.map(function (v, i) { return (i ? "L" : "M") + x(i) + " " + y(v); }).join(""); };
    return '<figure class="comm-chart"><figcaption><span class="you">' + esc(who) + " " + esc(fmtUnits(you[you.length - 1])) + '</span><span class="rx">Russdex ' + esc(fmtUnits(rx[rx.length - 1])) + "</span></figcaption>" +
      '<svg viewBox="0 0 ' + W + " " + H + '" role="img" aria-label="Units over the last ' + (you.length - 1) + " graded picks: " + esc(who) + " " + esc(fmtUnits(you[you.length - 1])) + ", Russdex " + esc(fmtUnits(rx[rx.length - 1])) + '">' +
      '<line x1="0" x2="' + W + '" y1="' + y(0) + '" y2="' + y(0) + '" class="zero"/><path d="' + path(rx) + '" class="rx"/><path d="' + path(you) + '" class="you"/></svg>' +
      '<p class="muted small">Units over the last ' + (you.length - 1) + " graded picks, oldest to newest.</p></figure>";
  }

  function careerHtml(d, own) {
    var c = (d.curve || []).filter(function(r) { return Array.isArray(r) && ["won","lost","push"].indexOf(r[0]) >= 0; }), last = c.slice(-10);
    if (!last.length) return "";
    var current=0,best=0; c.forEach(function(r) { if (r[0] === "won") {current++; best=Math.max(best,current);} else if(r[0] === "lost") current=0; });
    var wins=last.filter(function(r){return r[0]==="won";}).length, losses=last.filter(function(r){return r[0]==="lost";}).length, pushes=last.length-wins-losses;
    return '<section class="card comm-prof-card comm-career"><div class="comm-section-head"><h2>Recent form</h2><span class="muted small">Last ' + last.length + ' graded</span></div><ol class="comm-form-run" aria-label="Recent results, oldest to newest">' + last.map(function(r) {
      return '<li class="' + r[0] + '" aria-label="' + (r[0]==="won"?"Win":r[0]==="lost"?"Loss":"Push") + '">' + (r[0]==="won"?"W":r[0]==="lost"?"L":"P") + '</li>';
    }).join("") + '</ol><div class="comm-career-metrics"><div><b>' + wins + '–' + losses + (pushes?"–"+pushes:"") + '</b><small>Recent record</small></div><div><b>' + best + '</b><small>Best win run · last ' + c.length + '</small></div><div><b>' + current + '</b><small>Current win run' + (c.length === 300 && current===c.length ? ' (at least)' : '') + '</small></div></div>' +
      (own ? '<button type="button" class="text-link small" data-comm-act="recap" data-u="' + esc(d.user.username) + '">Open weekly recap</button>' : '') + '</section>';
  }
  function profileTint(teams) {
    var t=teams && teams[0], c=t && host().colors && host().colors(t.sport,t.abbr);
    if (Array.isArray(c)) c=c[0];
    if (typeof c === "string" && /^[0-9a-f]{6}$/i.test(c)) c="#"+c;
    if (c && typeof c === "object") c=c.primary || c.color;
    return typeof c === "string" && /^#[0-9a-f]{6}$/i.test(c) ? ' style="--comm-team:' + c + '"' : "";
  }
  function safeSection(fn) {
    try { return fn() || ""; } catch (e) { return ""; }
  }
  function renderProfile() {
    var back = '<button type="button" class="comm-profile-back" data-comm-act="back-feed">‹ Community</button>', p = cstate.prof || { loading: true };
    if (p.loading) return back + '<p class="loading">Loading profile…</p>';
    if (p.error) return back + '<section class="card comm-empty"><p class="err">' + esc(p.error) + '</p><p><button type="button" class="btn comm-sm-btn" data-comm-act="retry-profile">Try again</button></p>' + (p.detail ? '<p class="muted small comm-prof-diag">' + esc(p.detail) + "</p>" : "") + "</section>";
    var parlaySummaryHtml = "";
    var ps = p.parlaySummary;
    if (ps && Number(ps.total) > 0) {
      var pNet = Number(ps.net_units || 0);
      var pNetStr = (pNet >= 0 ? "+" : "") + pNet.toFixed(2) + "u";
      parlaySummaryHtml = '<div class="comm-parlay-record small"><b>Parlays</b> (counted separately): ' +
        Number(ps.won || 0) + '–' + Number(ps.lost || 0) + (Number(ps.push || 0) ? '–' + Number(ps.push) : '') +
        (Number(ps.pending || 0) ? ' · ' + Number(ps.pending) + ' pending' : '') +
        ' · <strong class="' + (pNet > 0 ? 'pos' : pNet < 0 ? 'neg' : '') + '">' + pNetStr + '</strong></div>';
    }
    var picks = function (title) {
      return '<section class="comm-prof-picks"><h2>' + title + "</h2>" + parlaySummaryHtml + (cstate.feed.length ? '<div class="comm-feed-list">' + cstate.feed.map(renderFeedItem).join("") + "</div>" : '<p class="muted small">' + (cstate.feedLoading ? "Loading picks…" : cstate.feedError ? esc(cstate.feedError) + ' <button type="button" class="text-link small" data-comm-act="retry-profile">Try again</button>' : "No picks yet.") + "</p>") +
        (cstate.feedHasMore ? '<div class="comm-more-wrap"><button type="button" class="btn comm-more-btn" data-comm-act="load-more"' + (cstate.feedLoading ? " disabled" : "") + ">Load 20 more</button></div>" : "") + "</section>";
    };
    if (p.basic) {
      var mine = !!cstate.session && !!cstate.profile && cstate.profile.username === cstate.route;
      return back + '<section class="card comm-prof-head"><h1>' + esc(cstate.route) + '</h1><p class="muted small">Pictures and stats aren\'t on yet. They need a site database update.</p>' +
        (mine ? '<div class="comm-acct-btns"><button type="button" class="btn comm-sm-btn" data-comm-act="sign-out">Sign out</button><button type="button" class="btn comm-sm-btn comm-danger-btn" data-comm-act="ask-delete">Delete account</button></div>' + deleteConfirmHtml("@" + cstate.route) : "") + "</section>" + picks("Picks");
    }
    if (!p.data || !p.data.user) return back + '<section class="card comm-empty"><p>We couldn\'t find that profile.</p></section>';

    var d = p.data, u = d.user, uid = cstate.session && cstate.session.user ? cstate.session.user.id : null, own = !!uid && uid === u.user_id, you = own ? "You" : u.username, t = d.total || { w: 0, l: 0, p: 0, units: 0 };
    var curve = Array.isArray(d.curve) ? d.curve : [];
    var following = !!cstate.followingSet[u.user_id], graded = Number(t.w || 0) + Number(t.l || 0) + Number(t.p || 0), teams = myTeams(u);
    var joined = "";
    try { joined = new Intl.DateTimeFormat("en-US", { month: "short", year: "numeric" }).format(new Date(u.created_at)); } catch (e) {}
    var streak = 0, last = "";
    curve.slice().reverse().some(function (c) { if (!Array.isArray(c) || c[0] === "push") return false; if (!last) last = c[0]; if (c[0] !== last) return true; streak++; return false; });
    var badgeStrip = safeSection(function () { return profileBadgeStrip(u, d.badges, own); });
    var html = back + '<section class="card comm-prof-head comm-profile-banner"' + profileTint(teams) + '><div class="comm-prof-top">' + avatar(u, "lg") + '<div class="comm-prof-id"><div class="comm-prof-name"><h1>' + esc(u.username) + "</h1>" + crownMark(u.user_id) + badgeStrip + '</div>' +
      '<div class="comm-prof-meta"><button type="button" data-comm-act="people" data-k="followers"><b>' + esc(u.followers) + '</b> ' + (Number(u.followers) === 1 ? "follower" : "followers") + '</button><button type="button" data-comm-act="people" data-k="following"><b>' + esc(u.following) + "</b> following</button></div>" +
      (joined ? '<small class="comm-prof-joined">Joined ' + esc(joined) + '</small>' : "") + "</div></div>" +
      (u.bio ? '<p class="comm-bio">' + esc(u.bio) + "</p>" : "") +
      (teams.length ? '<div class="comm-teams comm-profile-teams" aria-label="Favorite teams">' + teams.map(function (x, i) {
        var logo = host().mark ? host().mark(x.sport, x.abbr) : "";
        return '<button type="button" class="' + (i ? "" : "main") + '" data-comm-act="open-team" data-s="' + esc(x.sport) + '" data-a="' + esc(x.abbr) + '" title="' + esc(x.name) + '" aria-label="' + esc(x.name) + '">' + (logo || '<span>' + esc(x.abbr) + '</span>') + (i === 0 && logo ? "<span>" + esc(x.name.split(/\s+/).pop()) + "</span>" : "") + "</button>";
      }).join("") + "</div>" : "") +
      '<div class="comm-acct-btns comm-profile-actions">' + (own
        ? '<button type="button" class="btn primary comm-sm-btn" data-comm-act="edit-profile">Edit profile</button><button type="button" class="btn comm-sm-btn" data-comm-act="recap" data-u="' + esc(u.username) + '">Your week</button><details class="comm-profile-settings"' + (cstate.profileSettingsOpen ? " open" : "") + '><summary data-comm-act="profile-settings" aria-label="Account settings" title="Account settings"><svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="5" cy="12" r="1.6"/><circle cx="12" cy="12" r="1.6"/><circle cx="19" cy="12" r="1.6"/></svg></summary><div><button type="button" data-comm-act="sign-out">Sign out</button><button type="button" class="comm-danger-btn" data-comm-act="ask-delete">Delete account</button></div></details>'
        : uid && cstate.profile
          ? '<button type="button" class="btn comm-sm-btn' + (following ? "" : " primary") + '" data-comm-act="toggle-follow" data-uid="' + esc(u.user_id) + '">' + (following ? "Following" : "Follow") + '</button><button type="button" class="btn comm-sm-btn" data-comm-act="rival" data-u="' + esc(u.username) + '">Compare</button>' + (compete() ? compete().profileAction(u.username, own) : "") + '<button type="button" class="btn comm-sm-btn comm-danger-btn" data-comm-act="open-report" data-rtype="profile" data-rid="' + esc(u.user_id) + '" data-rlabel="@' + esc(u.username) + '">Report</button>' : "") +
        (canModerate() && !own ? (u.avatar_locked ? '<button type="button" class="btn comm-sm-btn" data-comm-act="allow-pictures" data-uid="' + esc(u.user_id) + '">Moderator: allow pictures again</button>' : '<button type="button" class="btn comm-sm-btn comm-danger-btn" data-comm-act="clear-profile" data-uid="' + esc(u.user_id) + '">Moderator: remove picture and bio</button>') : "") +
      "</div>" + safeSection(function () { return compete() ? compete().profileHtml(u.username, u.user_id, own) : ""; }) + (own ? deleteConfirmHtml("@" + u.username) : "") + safeSection(function () { return profileBadgePanel(u, d.badges, own); }) + "</section>" + (own ? dailyEmailHtml() : "");

    if (!graded) {
      html += '<section class="card comm-empty"><p>' + (own ? "Your record starts with your first graded pick." : "No graded picks yet.") + '</p><p class="muted small">' + (Number(d.pending) ? plural(d.pending, "pick") + " waiting for a result. " : "") +
        "Then this page shows how " + (own ? "you do" : esc(u.username) + " does") + " against the books and against Russdex.</p></section>";
      return html + (own ? tailsHtml() : "") + picks("Picks");
    }

    var b = d.books || {}, r = d.russdex || {}, diff = Number(b.w) - Number(b.expected), max = Math.max(Number(b.w), Number(b.expected), 1);
    html += '<section class="card comm-prof-card"><h2>Record</h2><div class="comm-tiles">' +
      "<div><b>" + esc(rec(t)) + "</b><span>Record</span></div><div><b>" + pct(t) + '</b><span>Win rate</span></div><div><b class="' + tone(t.units) + '">' + esc(fmtUnits(t.units)) + "</b><span>Net units</span></div>" +
      (t.units_won == null ? "" : '<div><b class="' + tone(t.units_won) + '">' + Number(t.units_won).toFixed(2) + 'u</b><span>Units won</span></div><div><b class="' + tone(-t.units_lost) + '">' + Number(t.units_lost).toFixed(2) + "u</b><span>Units lost</span></div><div><b>" +
        (Number(t.risked) ? (t.units > 0 ? "+" : "") + (100 * t.units / t.risked).toFixed(1) + "%" : "–") + "</b><span>Return</span></div>") + "</div>" +
      '<p class="muted small">' + (streak > 1 ? (last === "won" ? "Won " : "Lost ") + streak + " in a row. " : "") + (Number(d.pending) ? plural(d.pending, "pick") + " waiting. " : "") + (t.units_won == null ? "Every pick counts as one unit at the odds it was posted.</p>" : "Units use the size and odds you posted.</p>".replace("you", own ? "you" : "they")) +
      (graded < 100 ? '<p class="comm-sample">' + plural(graded, "graded pick") + " so far. It takes a few hundred to tell skill from luck.</p>" : "") + "</section>";

    html += safeSection(function () { return careerHtml(d, own); });

    if (Number(b.n)) {
      html += '<section class="card comm-prof-card"><h2>' + esc(you) + " vs the books</h2>" +
        '<div class="comm-bars"><div><span>Wins the odds expected</span><i style="width:' + (100 * b.expected / max).toFixed(0) + '%"></i><b>' + Number(b.expected).toFixed(1) + '</b></div><div class="you"><span>Actual wins</span><i style="width:' + (100 * b.w / max).toFixed(0) + '%"></i><b>' + esc(b.w) + "</b></div></div>" +
        "<p>" + (Math.abs(diff) < 0.5 ? "Right about where the odds said, over " + plural(b.n, "pick") + "." : Math.abs(diff).toFixed(1) + (diff > 0 ? " more" : " fewer") + " wins than the odds expected over " + plural(b.n, "pick") + ".") + "</p>" +
        (Number(b.moved_n) ? '<p class="muted small">Before the game, the line moved toward ' + (own ? "your" : "their") + " side on " + b.moved_for + " of " + plural(b.moved_n, "pick") + " and away on " + b.moved_against + ". Lines moving your way is an early sign of good picks.</p>" : "") + "</section>";
    }
    if (Number(r.n)) {
      html += '<section class="card comm-prof-card"><h2>' + esc(you) + ' vs Russdex</h2><p class="muted small">On the same ' + plural(r.n, "bet") + " for the same units. Russdex's side is the one it liked more than the books did when the pick was posted.</p>" +
        '<table class="data comm-vs"><thead><tr><th></th><th>' + esc(you) + "</th><th>Russdex</th></tr></thead><tbody>" +
        "<tr><th scope=\"row\">Record</th><td>" + esc(rec(r.you)) + "</td><td>" + esc(rec(r.rx)) + "</td></tr><tr><th scope=\"row\">Win rate</th><td>" + pct(r.you) + "</td><td>" + pct(r.rx) + "</td></tr>" +
        '<tr><th scope="row">Units</th><td class="' + tone(r.you.units) + '">' + esc(fmtUnits(r.you.units)) + '</td><td class="' + tone(r.rx.units) + '">' + esc(fmtUnits(r.rx.units)) + "</td></tr></tbody></table>" +
        (Number(r.differ) ? "<p>" + (own ? "You" : esc(u.username)) + " and Russdex disagreed " + plural(r.differ, "time") + ": " + (own ? "you" : "they") + " won " + r.differ_you + ", Russdex won " + r.differ_rx + ".</p>" : "") +
        (Number(r.agree) ? '<p class="muted small">When you both agreed: '.replace("you both", own ? "you both" : "they") + r.agree_w + "–" + r.agree_l + ".</p>" : "") + (d.curve && d.curve.filter(function(c) { return c[2] != null; }).length >= 3 ? '<div class="seg comm-chart-filter" role="group" aria-label="Recent matched picks">' + [["10","10"],["30","30"],["100","100"],["all","All available"]].map(function(x) {
          return '<button type="button" data-comm-act="chart-range" data-k="' + x[0] + '" aria-pressed="' + (cstate.chartRange===x[0]) + '">' + x[1] + '</button>';
        }).join("") + '</div>' + unitsChart(cstate.chartRange === "all" ? d.curve : d.curve.filter(function(c){return c[2]!=null;}).slice(-Number(cstate.chartRange)), you) : "") + "</section>";
    }
    var MARKET = { moneyline: "To win", spread: "Spread", total: "Total" }, split = function (title, list, name) {
      return list.length ? '<table class="data comm-split"><thead><tr><th>' + title + "</th><th>Record</th><th>Units</th></tr></thead><tbody>" + list.map(function (x) { return '<tr><th scope="row">' + esc(name(x.name)) + "</th><td>" + esc(rec(x)) + '</td><td class="' + tone(x.units) + '">' + esc(fmtUnits(x.units)) + "</td></tr>"; }).join("") + "</tbody></table>" : "";
    };
    html += '<section class="card comm-prof-card"><h2>By sport and bet type</h2>' + split("Sport", Array.isArray(d.sports) ? d.sports : [], function (s) { return s === "soccer" ? "Soccer" : s.toUpperCase(); }) + split("Bet type", Array.isArray(d.markets) ? d.markets : [], function (m) { return MARKET[m] || m; }) + "</section>";
    return html + (own ? tailsHtml() : "") + picks("Recent picks");
  }

  // ----- Editing your profile -----
  // Saved teams with their names; ones we can't name right now still show by letters.
  function myTeams(u) {
    var all = host().teams ? host().teams() : [], keys = Array.isArray(u.favorite_teams) ? u.favorite_teams : u.favorite_team ? [u.favorite_team] : [];
    return keys.map(function (k) { return all.filter(function (t) { return t.key === k; })[0] || { key: k, sport: k.split("/")[0], abbr: k.split("/")[1] || k, name: k.split("/")[1] || k }; });
  }

  function openEditor() {
    if (!cstate.profile || !cstate.session) return;
    cstate.edit = { bio: cstate.profile.bio || "", teams: myTeams(cstate.profile).map(function (t) { return t.key; }), blob: null, preview: "", remove: false, busy: false, error: "" };
    renderEditor();
  }

  function renderEditor() {
    var el = document.getElementById("commEditOverlay"), e = cstate.edit;
    if (!e) { if (el) el.hidden = true; return; }
    el = ensureOverlay("commEditOverlay");
    el.hidden = false;
    var me = Object.assign({}, cstate.profile, { preview: e.preview });
    if (e.remove) me.avatar_version = null;
    var teams = host().teams ? host().teams() : [], names = { nfl: "NFL", nba: "NBA", nhl: "NHL", mlb: "MLB", ncaaf: "College football", ncaab: "College basketball" };
    var options = Object.keys(names).map(function (s) {
      var list = teams.filter(function (t) { return t.sport === s && e.teams.indexOf(t.key) < 0; }).sort(function (a, b) { return a.name < b.name ? -1 : 1; });
      return list.length ? '<optgroup label="' + names[s] + '">' + list.map(function (t) { return '<option value="' + esc(t.key) + '">' + esc(t.name) + "</option>"; }).join("") + "</optgroup>" : "";
    }).join("");
    var mine = myTeams({ favorite_teams: e.teams });
    var was = el.querySelector && el.querySelector(".comm-modal"), top = was ? was.scrollTop : 0;
    el.innerHTML = '<div class="comm-modal"><div class="comm-modal-head"><h3>Edit profile</h3><button type="button" class="comm-close-btn" data-comm-act="close-edit" aria-label="Close">✕</button></div>' +
      '<div class="comm-photo-row">' + avatar(me, "lg") + '<div class="comm-acct-btns">' + (me.avatar_locked ? '<p class="muted small">A moderator turned off pictures for this account.</p>' :
        '<label class="btn comm-sm-btn comm-file">Choose picture<input type="file" id="commPhoto" accept="image/*"></label>' + (e.preview || me.avatar_version ? '<button type="button" class="btn comm-sm-btn" data-comm-act="drop-picture">Remove</button>' : "")) + "</div></div>" +
      '<label class="comm-field" for="commBio">Bio <small><span id="commBioLeft">' + (160 - e.bio.length) + '</span> left</small></label><textarea id="commBio" maxlength="160" rows="3" placeholder="What do you follow? How do you pick?">' + esc(e.bio) + "</textarea>" +
      '<div class="comm-field"><label for="commTeam">Your teams</label><small>' + e.teams.length + " of " + MAX_TEAMS + "</small></div>" +
      (mine.length ? '<ul class="comm-team-edit">' + mine.map(function (t, i) {
        return "<li>" + (host().mark ? host().mark(t.sport, t.abbr) : "") + '<span class="comm-team-name">' + esc(t.name) + "<small>" + esc(names[t.sport] || t.sport.toUpperCase()) + "</small></span>" +
          (i ? '<button type="button" class="text-link small" data-comm-act="main-team" data-k="' + esc(t.key) + '">Make main</button>' : '<small class="comm-main">Main</small>') +
          '<button type="button" class="comm-close-btn" data-comm-act="drop-team" data-k="' + esc(t.key) + '" aria-label="Remove ' + esc(t.name) + '">✕</button></li>';
      }).join("") + "</ul>" : "") +
      (e.teams.length < MAX_TEAMS ? '<select id="commTeam"><option value="">Add a team</option>' + options + "</select>" : "") +
      '<p class="muted small">Your picture, bio and teams are public. No links, and no one else\'s photo.</p>' +
      (e.error ? '<p class="comm-err" role="alert">' + esc(e.error) + "</p>" : "") +
      '<div class="comm-modal-actions"><button type="button" class="btn primary" data-comm-act="save-edit"' + (e.busy ? " disabled" : "") + ">" + (e.busy ? "Saving…" : "Save") + '</button><button type="button" class="btn" data-comm-act="close-edit">Cancel</button></div></div>';
    was = el.querySelector && el.querySelector(".comm-modal");
    if (was) was.scrollTop = top;
  }

  // Cropped to a small square and saved as a new image, which also drops the location a phone hides inside photos.
  function choosePicture(file) {
    var edit = cstate.edit, fail = function () { if (cstate.edit === edit) { edit.error = "That picture couldn't be opened. Try a JPEG or PNG."; renderEditor(); } };
    if (!/^image\//.test(file.type || "image/") || file.size > 25e6) { fail(); return; }
    var url = URL.createObjectURL(file), img = new Image();
    img.onerror = function () { URL.revokeObjectURL(url); fail(); };
    img.onload = function () {
      try {
        var side = Math.min(img.naturalWidth, img.naturalHeight), size = Math.min(320, side), c = document.createElement("canvas");
        c.width = c.height = size;
        var ctx = c.getContext("2d");
        ctx.fillStyle = "#0c1530"; ctx.fillRect(0, 0, size, size); ctx.imageSmoothingQuality = "high";
        ctx.drawImage(img, (img.naturalWidth - side) / 2, (img.naturalHeight - side) / 2, side, side, 0, 0, size, size);
        URL.revokeObjectURL(url);
        c.toBlob(function (blob) {
          if (!blob || blob.size > 200000) { fail(); return; }
          if (cstate.edit !== edit) return;
          edit.blob = blob; edit.preview = c.toDataURL("image/jpeg", 0.85); edit.remove = false; edit.error = "";
          renderEditor();
        }, "image/jpeg", 0.85);
      } catch (e) { fail(); }
    };
    img.src = url;
  }

  function saveEditor() {
    var e = cstate.edit;
    if (!e || e.busy || !cstate.client || !cstate.session) return;
    e.busy = true; e.error = "";
    renderEditor();
    var path = cstate.session.user.id + "/avatar.jpg", box = cstate.client.storage.from("avatars");
    var check = function (res) { if (res && res.error) throw res.error; return res; };
    cstate.client.rpc("update_profile", { p_bio: e.bio, p_favorite_teams: e.teams }).then(function (res) {
      // Before the teams database update is run, only the main team can be saved.
      return res.error && res.error.code === "PGRST202" && e.teams.length < 2 ? cstate.client.rpc("update_profile", { p_bio: e.bio, p_favorite_team: e.teams[0] || "" }) : res;
    }).then(check).then(function () {
      if (e.blob) return box.upload(path, e.blob, { upsert: true, contentType: "image/jpeg", cacheControl: "31536000" }).then(check).then(function () { return cstate.client.rpc("set_avatar", { p_on: true }); }).then(check);
      if (e.remove) return cstate.client.rpc("set_avatar", { p_on: false }).then(check).then(function () { return box.remove([path]); }).then(check);
    }).then(refreshProfile).then(function () {
      cstate.edit = null;
      notify("Profile saved");
      renderAll();
      if (cstate.route) { loadProfile(cstate.route); loadFeed(true); }
    }).catch(function (err) {
      e.busy = false;
      e.error = err && err.code === "PGRST202" ? "Profiles are still being switched on. Please try again later." : humanizeError(err && err.message);
      renderEditor();
    });
  }

  function clearNote(id) {
    if (!canModerate() || !id || !cstate.client) return;
    cstate.client.rpc("moderator_clear_note", { p_pick_id: id }).then(function (res) {
      if (res.error) { notify(humanizeError(res.error.message)); return; }
      eachCopy(id, function (p) { p.note = ""; });
      notify("Text removed"); renderAll();
    }).catch(function (e) { notify(humanizeError(e && e.message)); });
  }

  function moderateProfile(uid, allow) {
    if (!canModerate() || !uid || !cstate.client) return;
    cstate.client.rpc("moderator_clear_profile", { p_user_id: uid, p_allow: allow }).then(function (res) {
      if (res.error) { notify(humanizeError(res.error.message)); return; }
      var done = function () { notify(allow ? "Pictures allowed again" : "Picture and bio removed"); if (cstate.route) loadProfile(cstate.route); };
      if (allow) { done(); return; }
      return cstate.client.storage.from("avatars").remove([uid + "/avatar.jpg"]).then(done);
    }).catch(function (e) { notify(humanizeError(e && e.message)); });
  }

  // The games live in their own file, fetched the first time someone opens them.
  var gamesLoad = null;
  function withGames(cb) {
    if (global.RussdexGames) { cb(global.RussdexGames); return; }
    if (!gamesLoad) gamesLoad = new Promise(function (resolve, reject) {
      var own = document.querySelector('script[src*="community.js"]'), v = own && /\?v=[a-z0-9-]+/.exec(own.getAttribute("src") || ""), s = document.createElement("script");
      s.src = "./games.js" + (v ? v[0] : ""); s.async = true;
      s.onload = function () { if (global.RussdexGames) resolve(); else reject(); };
      s.onerror = reject;
      (document.head || document.body).appendChild(s);
    });
    gamesLoad.then(function () { cb(global.RussdexGames); }, function () { gamesLoad = null; notify("The games couldn't load. Check your connection and try again."); });
  }

  // Rich Community games board and per-game hub, fetched on demand.
  var gamesBoardLoad = null;
  function withGamesBoard(cb) {
    if (global.RussdexCommunityGames) { cb(global.RussdexCommunityGames); return; }
    if (!gamesBoardLoad) gamesBoardLoad = new Promise(function (resolve, reject) {
      var own = document.querySelector('script[src*="community.js"]'), v = own && /\?v=[a-z0-9-]+/.exec(own.getAttribute("src") || ""), s = document.createElement("script");
      s.src = "./community-games.js" + (v ? v[0] : ""); s.async = true;
      s.onload = function () { if (global.RussdexCommunityGames) resolve(); else reject(); };
      s.onerror = reject;
      (document.head || document.body).appendChild(s);
    });
    gamesBoardLoad.then(function () { cb(global.RussdexCommunityGames); }, function () { gamesBoardLoad = null; notify("Community games couldn't load. Try refreshing."); });
  }

  // Competitive features (duels, crowns, season ladder, bad beats) load on demand from community-compete.js.
  var competeLoad = null;
  function withCompete(cb) {
    if (global.RussdexCompete) { cb(global.RussdexCompete); return; }
    if (!competeLoad) competeLoad = new Promise(function (resolve, reject) {
      var own = document.querySelector('script[src*="community.js"]'), v = own && /\?v=[a-z0-9-]+/.exec(own.getAttribute("src") || ""), el = document.createElement("script");
      el.src = "./community-compete.js" + (v ? v[0] : ""); el.async = true;
      el.onload = function () { if (global.RussdexCompete) resolve(); else reject(); };
      el.onerror = reject;
      (document.head || document.body).appendChild(el);
    });
    competeLoad.then(function () { cb(global.RussdexCompete); }, function () { competeLoad = null; });
  }
  function competeKit() {
    return { state: cstate, esc: esc, notify: notify, humanizeError: humanizeError, host: host, avatar: avatar, overlay: ensureOverlay, fmtLine: fmtLine, fmtPrice: fmtPrice, fmtUnits: fmtUnits,
      rerender: function () { renderAll(); },
      openCommunity: function () { if (host().go) host().go("compete"); } };
  }
  function compete() { return global.RussdexCompete || null; }
  function crownMark(uid) { var c = compete(); return c ? c.crown(uid) : ""; }

  function savedInvite() { try { return sessionStorage.getItem("russdex-join") || ""; } catch (e) { return ""; } }

  function mount(name, opts) {
    var code = !name && ((opts && opts.join) || savedInvite());
    if (opts && (opts.tab === "compete" || opts.tab === "members")) cstate.tab = opts.tab;
    if (code || (opts && /^games/.test(opts.tab || ""))) cstate.tab = "games";
    else if (cstate.tab === "games" && !name) cstate.tab = "latest";
    if (cstate.route !== (name || null)) { cstate.chartRange = "all"; cstate.profileBadgesOpen = false; cstate.profileSettingsOpen = false; cstate.badgesOpen = false; }
    cstate.route = name || null;
    cstate.userFilter = name || null;
    cstate.feed = [];
    cstate.newIds = {};
    cstate.confirmDelete = false;
    cstate.prof = name ? { loading: true } : null;
    var failed = function (e) {
      if (name && (cstate.route || null) === name) {
        cstate.prof = { error: "Could not load this profile right now. Try again.", detail: formatProfDetail(e) };
        cstate.feedLoading = false;
        renderCommunityRoot();
        return;
      }
      var root = document.getElementById("communityRoot");
      if (root) root.innerHTML = '<p class="err">Could not load community picks right now. Try refreshing.</p>';
    };
    if (cstate.tab === "games" && global.RussdexGames) global.RussdexGames.setPage(opts && opts.tab);
    renderCommunityRoot();
    withCompete(function (m) { m.start(competeKit()); m.onShow(cstate.tab); renderAll(); });      // crowns next to usernames
    return init().then(function () {
      if ((cstate.route || null) !== (name || null)) return;
      if (name) return Promise.all([loadProfile(name), loadFeed(true)]);
      if (cstate.tab === "games") {
        var subPage = (opts && opts.tab && opts.tab !== "games") || code;
        if (subPage) { withGames(function (m) { m.setPage(opts && opts.tab); renderCommunityRoot(); if (code) m.invite(code); m.load(true); }); }
        else { if (global.RussdexGames) global.RussdexGames.setPage("games"); withGamesBoard(function (m) { m.onShow(); renderCommunityRoot(); }); }
        withCompete(function (m) { m.start(competeKit()); renderAll(); });
        return;
      }
      if (cstate.tab === "reports" && canModerate()) return loadModerationReports(false);
      if (cstate.tab === "leaderboard") return loadLeaderboard();
      if (cstate.tab === "members") return loadMembers(false);
      if (cstate.tab === "compete") { withCompete(function (m) { m.start(competeKit()); m.onShow("compete"); renderAll(); }); return; }
      return loadFeed(true);
    }).catch(failed);
  }

  if (global.RussdexPregame) global.RussdexPregame.subscribe(function () {
    if (typeof document === "undefined") return;
    if (cstate.postPicker) { updatePickerPregameList(); return; }
    if (!cstate.postGameId || cstate.postLive || cstate.postMessage || cstate.postSubmitting) return;
    updatePostPreview();
    var overlay = document.getElementById("commPostOverlay");
    if (!overlay || overlay.hidden) return;
    var add = overlay.querySelector ? overlay.querySelector('[data-comm-act="add-to-parlay"]') : null;
    if (add) add.disabled = composerPregameClosed();
  });

  global.RussdexCommunity = {
    mount: mount,
    SUPABASE_URL: SUPABASE_URL,
    SUPABASE_SDK_URL: SUPABASE_SDK_URL,
    mountResults: function () { return mount(null); },
    openChat: function (id) { withGames(function (m) { m.openChat(id); }); },
    // Shared with games.js
    _kit: { competeKit: competeKit, withCompete: withCompete, state: cstate, esc: esc, notify: notify, humanizeError: humanizeError, host: host, avatar: avatar, badgeIcon: badgeIcon, overlay: ensureOverlay, canModerate: canModerate, init: init, fmtRelTime: fmtRelTime, fmtLine: fmtLine, fmtPrice: fmtPrice, fmtUnits: fmtUnits, likeButtonHtml: likeButtonHtml, hitBarHtml: hitBarHtml, render: function () { if (!cstate.route && cstate.tab === "games") renderCommunityRoot(); } },
    openPost: function (gameId) { openPostModal(gameId); },
    isSignedIn: function () { return !!cstate.session; },
    openCommunityTab: function (tab) {
      cstate.route = null;
      cstate.tab = tab || "latest";
      cstate.userFilter = null;
      if (host().tabChanged) host().tabChanged(cstate.tab);
      loadFeed(true);
    },
    postParlay: function (legs, units, note, name) {
      return init().then(function () {
        if (!cstate.session) return { ok: false, error: "Sign in to post a parlay." };
        return withTimeout(
          cstate.client.rpc("post_parlay", { p_legs: legs, p_units: units, p_note: note || "", p_name: name || null }),
          RPC_TIMEOUT_MS,
          "Posting parlay timed out. Please try again."
        ).then(function (res) {
          if (res.error) return { ok: false, error: res.error.message || "Could not post parlay." };
          notify("Parlay posted");
          loadFeed(true);
          return { ok: true, data: res.data };
        });
      });
    },
    openPicker: openPostPicker,
    signIn: signInWithGoogle,
    syncHeaderAuth: function () { return init().then(notifyHeaderAuth).catch(function () {}); },
    loadMatchup: function (gameId) {
      loadGameFeed(gameId);
    },
    completeAuthReturn: function () {
      return init().catch(function () {});
    },
    _fmtLine: fmtLine,
    _fmtPrice: fmtPrice,
    _fmtUnits: fmtUnits,
    _humanizeError: humanizeError
  };
  // Badge finishes, hot streak flames and brag cards live in their own file. The community works without it.
  if (typeof document !== "undefined" && typeof document.createElement === "function" && (document.head || document.body)) {
    try {
      var flairOwn = document.querySelector && document.querySelector('script[src*="community.js"]'), flairV = flairOwn && /\?v=[a-z0-9-]+/.exec(flairOwn.getAttribute("src") || ""), flairJs = document.createElement("script");
      flairJs.src = "./community-flair.js" + (flairV ? flairV[0] : ""); flairJs.async = true;
      (document.head || document.body).appendChild(flairJs);
    } catch (e) {}
  }

  var localHost = "";
  try { localHost = String(global.location && global.location.hostname || "").toLowerCase(); } catch (e) {}
  if (localHost === "localhost" || localHost === "127.0.0.1" || localHost === "[::1]") {
    global.RussdexCommunity.setDemoData = function (data) {
      cstate.demoData = data || null;
      cstate.ready = true;
      resetModeration();
      if (data && data.moderator === true) {
        modState.allowed = true;
        if (data.demoUser) {
          cstate.session = { user: { id: data.demoUser.user_id } };
          cstate.profile = data.demoUser;
          modState.uid = data.demoUser.user_id;
        }
        cstate.tab = "reports";
        modState.reports = (data.reports || []).slice();
        modState.total = modState.reports.length;
      }
      if (data && data.demoUser && data.moderator !== true) {      // signed-in preview without moderator tools
        cstate.session = { user: { id: data.demoUser.user_id } };
        cstate.profile = data.demoUser;
      }
      if (data) {
        cstate.feed = (data.latest || []).slice();
        cstate.leaderboard = (data.leaderboard && data.leaderboard[cstate.lbPeriod]) || [];
      }
      renderAll();
      withCompete(function (m) { m.start(competeKit()); m.onDemo(); renderAll(); });
      if (global.RussdexCommunityGames) { global.RussdexCommunityGames.onShow(); renderAll(); }
      if (data && data.gameFeeds) {
        Object.keys(data.gameFeeds).forEach(function (gid) { loadGameFeed(gid); });
      }
    };
  }
})(typeof window !== "undefined" ? window : globalThis);
