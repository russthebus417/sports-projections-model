// Competitive community inside Community: head-to-head duels, weekly crowns, the monthly season ladder, and Bad Beat of the Week.
// Loaded on demand by community.js. Reads and writes only through the competition RPCs.
(function (global) {
  "use strict";
  var kit = null, started = false;
  var x = {
    view: "duels",            // duels | beats
    crowns: null, crownsAt: 0, crownsLoading: false, crownsMissing: false,
    duels: null, duelsLoading: false, duelsError: "", duelsMissing: false,
    beats: null, beatsBack: 0, beatsLoading: false, beatsError: "",
    ladder: null, ladderDiv: null, ladderLoading: false, ladderError: "", ladderOpen: false, crownsOpen: false,
    records: {},              // username -> duel record
    open: null,               // duel id shown in detail
    compose: null,            // { to, day, busy, error }
    slate: {},                // day -> games
    pickFor: null,            // duel id choosing picks
    game: null,               // game id open in the picker
    busy: "", msg: "", err: ""
  };

  function S() { return kit.state; }
  function esc(s) { return kit.esc(s); }
  function demo() { return S().demoData || null; }
  function demoX() { var d = demo(); return d && d.compete ? d.compete : null; }
  function signedIn() { return !!(S().session && S().profile) || !!(demo() && S().profile); }
  function myId() { return S().session && S().session.user ? S().session.user.id : (S().profile && S().profile.user_id) || null; }
  function client() { return S().client; }
  function rerender() { if (kit.rerender) kit.rerender(); }
  function missing(err) { var m = String((err && (err.message || err.code)) || err || ""); return /PGRST202|42883|Could not find the function|does not exist/i.test(m); }
  function rpc(name, args) {
    var c = client();
    if (!c) return Promise.reject(new Error("Community is still loading."));
    return c.rpc(name, args || {}).then(function (res) { if (res.error) throw res.error; return res.data; });
  }
  function errText(e) {
    var m = String((e && e.message) || e || "");
    if (/PRICE_CHANGED/.test(m)) return kit.humanizeError(m) + " Tap it again to lock the new line.";
    return kit.humanizeError(m) || "Something went wrong. Try again.";
  }

  // ----- Crowns -----
  var CROWN = '<svg class="cx-crown-ico" viewBox="0 0 20 16" aria-hidden="true"><defs><linearGradient id="cxGold" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#fff3c4"/><stop offset=".45" stop-color="#f0c75e"/><stop offset="1" stop-color="#a8741a"/></linearGradient></defs><path d="M2 13.5 1 4.2l4.6 3.4L10 1.6l4.4 6 4.6-3.4-1 9.3z" fill="url(#cxGold)" stroke="#7a5410" stroke-width=".8" stroke-linejoin="round"/><rect x="2.2" y="12.2" width="15.6" height="2.4" rx=".8" fill="url(#cxGold)" stroke="#7a5410" stroke-width=".6"/><circle cx="10" cy="8.6" r="1.1" fill="#b794ff"/><circle cx="5.2" cy="9.6" r=".8" fill="#62c8ff"/><circle cx="14.8" cy="9.6" r=".8" fill="#62c8ff"/></svg>';
  function holderId() {
    var c = demoX() ? demoX().crowns : x.crowns;
    return c && c.holder ? c.holder.user_id : null;
  }
  function crown(userId) {
    if (!userId || holderId() !== userId) return "";
    var c = demoX() ? demoX().crowns : x.crowns;
    var wk = c && c.holder && c.holder.week ? " for the week of " + weekName(c.holder.week) : "";
    return '<span class="cx-crown" title="Weekly crown' + esc(wk) + '" aria-label="Weekly crown winner">' + CROWN + "</span>";
  }
  function loadCrowns(force) {
    if (demo() || x.crownsMissing || !client()) return;
    if (!force && (x.crownsLoading || Date.now() - x.crownsAt < 300000)) return;
    x.crownsLoading = true;
    rpc("get_crowns").then(function (d) { x.crowns = d; x.crownsAt = Date.now(); x.crownsLoading = false; rerender(); },
      function (e) { x.crownsLoading = false; if (missing(e)) x.crownsMissing = true; });
  }

  function weekName(d) {
    try { var p = String(d).split("-"); return new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric", timeZone: "UTC" }).format(new Date(Date.UTC(+p[0], +p[1] - 1, +p[2]))); } catch (e) { return String(d); }
  }
  function dayName(d) {
    try { var p = String(d).split("-"); return new Intl.DateTimeFormat("en-US", { weekday: "short", month: "short", day: "numeric", timeZone: "UTC" }).format(new Date(Date.UTC(+p[0], +p[1] - 1, +p[2]))); } catch (e) { return String(d); }
  }
  function monthName(d) {
    try { var p = String(d).split("-"); return new Intl.DateTimeFormat("en-US", { month: "long", year: "numeric", timeZone: "UTC" }).format(new Date(Date.UTC(+p[0], +p[1] - 1, 1))); } catch (e) { return String(d); }
  }
  function timeName(iso) {
    try { return new Intl.DateTimeFormat("en-US", { weekday: "short", hour: "numeric", minute: "2-digit", timeZone: "America/New_York" }).format(new Date(iso)) + " ET"; } catch (e) { return ""; }
  }
  function userBtn(p, extra) {
    return '<button type="button" class="comm-user-btn" data-comm-act="filter-user" data-u="' + esc(p.username) + '">' + kit.avatar(p, "sm") + "<b>" + esc(p.username) + "</b>" + crown(p.user_id) + (extra || "") + "</button>";
  }
  function units(v) { return kit.fmtUnits(Number(v || 0)); }
  function tone(v) { return Number(v) > 0 ? "up" : Number(v) < 0 ? "down" : ""; }

  // ----- Loading -----
  function loadDuels(force) {
    if (demo()) { var dx = demoX(); x.duels = dx ? dx.duels || null : null; return; }
    if (!signedIn() || x.duelsLoading || (x.duels && !force)) return;
    x.duelsLoading = true; x.duelsError = "";
    rpc("get_duels").then(function (d) { x.duels = d; x.duelsLoading = false; rerender(); }, function (e) {
      x.duelsLoading = false; if (missing(e)) x.duelsMissing = true; else x.duelsError = errText(e); rerender();
    });
  }
  function loadBeats(force) {
    if (demo()) { var dx = demoX(); x.beats = dx ? (dx.beats && dx.beats[x.beatsBack]) || dx.beats || null : null; return; }
    if (x.beatsLoading || (x.beats && !force)) return;
    x.beatsLoading = true; x.beatsError = "";
    rpc("get_bad_beats", { p_back: x.beatsBack }).then(function (d) { x.beats = d; x.beatsLoading = false; rerender(); }, function (e) {
      x.beatsLoading = false; x.beatsError = missing(e) ? "Bad beats need a site database update." : errText(e); rerender();
    });
  }
  function loadLadder(force) {
    if (demo()) { var dx = demoX(); x.ladder = dx ? dx.ladder || null : null; return; }
    if (x.ladderLoading || (x.ladder && !force)) return;
    x.ladderLoading = true; x.ladderError = "";
    rpc("get_season_ladder", { p_division: x.ladderDiv }).then(function (d) { x.ladder = d; x.ladderLoading = false; rerender(); }, function (e) {
      x.ladderLoading = false; x.ladderError = missing(e) ? "" : errText(e); rerender();
    });
  }
  function loadRecord(name) {
    if (!name || demo()) return;
    var key = name.toLowerCase();
    if (x.records[key] !== undefined) return;
    x.records[key] = null;
    var done = false;
    var timer = typeof global.setTimeout === "function" ? global.setTimeout(function () { if (!done) { done = true; x.records[key] = false; } }, 10000) : null;
    rpc("get_duel_record", { p_username: name }).then(function (d) {
      if (timer != null && typeof global.clearTimeout === "function") global.clearTimeout(timer);
      if (done) return; done = true;
      x.records[key] = d || false; rerender();
    }, function () {
      if (timer != null && typeof global.clearTimeout === "function") global.clearTimeout(timer);
      if (done) return; done = true;
      x.records[key] = false;
    });
  }
  function loadSlate(day) {
    if (x.slate[day]) return;
    if (demo()) { var dx = demoX(); x.slate[day] = (dx && dx.slates && dx.slates[day]) || []; return; }
    x.slate[day] = "loading";
    rpc("get_duel_slate", { p_day: day }).then(function (d) { x.slate[day] = d || []; rerender(); }, function (e) { x.slate[day] = []; x.err = errText(e); rerender(); });
  }

  // ----- Compete tab -----
  function pageHtml() {
    var html = '<div class="seg cx-views" role="group" aria-label="Compete view">' +
      '<button type="button" data-cx-act="view" data-k="duels" aria-pressed="' + (x.view === "duels") + '">Duels</button>' +
      '<button type="button" data-cx-act="view" data-k="beats" aria-pressed="' + (x.view === "beats") + '">Bad beats</button></div>';
    if (x.msg) html += '<p class="cx-msg" role="status">' + esc(x.msg) + "</p>";
    if (x.err) html += '<p class="err" role="alert">' + esc(x.err) + "</p>";
    return html + (x.view === "beats" ? beatsHtml() : duelsHtml());
  }

  function findDuel(id) { return ((x.duels && x.duels.duels) || []).filter(function (d) { return d.id === id; })[0] || null; }
  function sideOf(d, who) { return who === "me" ? (d.role === "challenger" ? d.challenger : d.opponent) : (d.role === "challenger" ? d.opponent : d.challenger); }
  function myPicks(d) { var me = sideOf(d, "me"); return (d.picks || []).filter(function (p) { return p.user_id === me.user_id; }); }
  function theirPicks(d) { var t = sideOf(d, "them"); return (d.picks || []).filter(function (p) { return p.user_id === t.user_id; }); }
  function wins(list) { return list.filter(function (p) { return p.status === "won"; }).length; }
  function losses(list) { return list.filter(function (p) { return p.status === "lost"; }).length; }
  function wl(list) { return wins(list) + "–" + losses(list); }
  function netOf(list) { return list.reduce(function (a, p) { return a + Number(p.net_units || 0); }, 0); }

  function statusText(d) {
    var them = sideOf(d, "them");
    if (d.status === "pending") return d.role === "opponent" ? "Challenged you" : "Waiting for " + them.username;
    if (d.status === "active") return "In progress";
    if (d.status === "done") {
      if (d.outcome === "void") return "No contest";
      if (d.outcome === "draw") return "Draw";
      return d.winner_id === sideOf(d, "me").user_id ? "You won" : them.username + " won";
    }
    return { declined: "Declined", expired: "Expired", canceled: "Canceled" }[d.status] || d.status;
  }

  function duelRow(d) {
    var them = sideOf(d, "them"), mine = myPicks(d), theirs = theirPicks(d);
    var score = d.status === "done" || d.status === "active" ? '<span class="cx-score"><b>' + esc(units(netOf(mine))) + " · " + esc(units(netOf(theirs))) + '</b><small>' + wl(mine) + " · " + wl(theirs) + "</small></span>" : "";
    var needs = (d.status === "pending" && d.role === "opponent") || ((d.status === "active" || (d.status === "pending" && d.role === "challenger")) && mine.length < 3);
    return '<button type="button" class="cx-duel-row' + (needs ? " needs" : "") + '" data-cx-act="open-duel" data-id="' + esc(d.id) + '">' +
      kit.avatar(them, "sm") + '<span class="cx-duel-main"><b>' + esc(them.username) + crown(them.user_id) + '</b><small>' + esc(dayName(d.day)) + " · " + esc(statusText(d)) +
      (needs && d.status !== "pending" ? " · " + mine.length + "/3 picks" : "") + "</small></span>" + score + '<em aria-hidden="true">›</em></button>';
  }

  function duelsHtml() {
    if (x.open) { var d = findDuel(x.open); if (d) return duelDetail(d); x.open = null; }
    var html = "";
    if (!signedIn()) {
      return '<section class="card comm-empty"><h2 class="cx-h">Head-to-head duels</h2><p>Challenge someone to a duel on a day\'s slate. You each lock in 3 picks, and the most net units takes it.</p><p class="muted small">Sign in with Google to send or accept a duel.</p></section>' + myRecordHtml();
    }
    if (x.duelsMissing) return '<section class="card comm-empty"><p>Duels need a site database update.</p></section>';
    html += '<div class="cx-head"><div><h2 class="cx-h">Head-to-head duels</h2><p class="muted small">Each of you locks in 3 picks from one day\'s slate. Each pick risks 1 unit at its locked price, so a win pays its odds. The most net units takes it, and wins break a tie.</p></div>' +
      '<button type="button" class="btn primary cx-sm" data-cx-act="new-duel">Challenge</button></div>';
    html += myRecordHtml();
    if (x.duelsLoading && !x.duels) return html + '<p class="loading">Loading duels…</p>';
    if (x.duelsError) return html + '<p class="err">' + esc(x.duelsError) + "</p>";
    var list = (x.duels && x.duels.duels) || [];
    var incoming = list.filter(function (d) { return d.status === "pending" && d.role === "opponent"; });
    var open = list.filter(function (d) { return (d.status === "pending" && d.role === "challenger") || d.status === "active"; });
    var past = list.filter(function (d) { return ["done", "declined", "expired", "canceled"].indexOf(d.status) >= 0; });
    if (!list.length) html += '<section class="card comm-empty"><p>No duels yet.</p><p class="muted small">Open someone\'s profile or the Rivals page and tap <b>Challenge</b>, or use the button above.</p></section>';
    if (incoming.length) html += '<h3 class="cx-sub">Waiting for you</h3><div class="cx-list">' + incoming.map(duelRow).join("") + "</div>";
    if (open.length) html += '<h3 class="cx-sub">Open</h3><div class="cx-list">' + open.map(duelRow).join("") + "</div>";
    if (past.length) html += '<h3 class="cx-sub">Recent</h3><div class="cx-list">' + past.map(duelRow).join("") + "</div>";
    return html;
  }

  function myRecordHtml() {
    var name = S().profile && S().profile.username;
    if (!name) return "";
    var r = demoX() ? demoX().myRecord : x.records[name.toLowerCase()];
    if (!demoX()) loadRecord(name);
    if (!r) return "";
    return '<p class="cx-record">Your duel record: <b>' + recText(r) + "</b></p>";
  }
  function recText(r) { return (r.w || 0) + "–" + (r.l || 0) + (Number(r.d) ? "–" + r.d : ""); }

  function pickLine(p, canRemove) {
    var mark = kit.host().mark || function () { return ""; };
    var hasScore = p.away_score != null && p.home_score != null;
    var body = p.hidden ? '<b class="muted">Hidden until the game starts</b>' : "<b>" + esc(kit.fmtLine(p.market, p.side, p.line)) + '</b> <small class="muted">' + esc(kit.fmtPrice(p.price)) + "</small>";
    var res = p.status && p.status !== "pending" ? '<span class="cx-res ' + esc(p.status) + '">' + esc(p.status === "won" ? "Won" : p.status === "lost" ? "Lost" : p.status === "push" ? "Push" : "Void") + "</span>"
      : p.locked ? '<span class="cx-res locked">Locked</span>' : "";
    return '<li class="cx-pick">' + mark(p.sport, p.away) + '<span class="cx-pick-game">' + esc(p.away) + (hasScore ? " " + esc(p.away_score) : "") + " @ " + esc(p.home) + (hasScore ? " " + esc(p.home_score) : "") + "</span>" +
      '<span class="cx-pick-sel">' + body + "</span>" + res +
      (canRemove && p.mine && !p.locked ? '<button type="button" class="cx-x" data-cx-act="remove-pick" data-id="' + esc(p.id) + '" aria-label="Remove this pick">✕</button>' : "") + "</li>";
  }

  function duelDetail(d) {
    var me = sideOf(d, "me"), them = sideOf(d, "them"), mine = myPicks(d), theirs = theirPicks(d);
    var live = d.status === "active" || d.status === "pending";
    var canPick = (d.status === "active" || (d.status === "pending" && d.role === "challenger")) && mine.length < 3;
    var html = '<button type="button" class="comm-profile-back" data-cx-act="close-duel">‹ Duels</button>';
    html += '<section class="card cx-duel"><div class="cx-vs"><div>' + kit.avatar(me) + "<b>You</b><strong>" + esc(units(netOf(mine))) + "</strong><small class=\"cx-wl\">" + wl(mine) + "</small></div><span>VS</span><div>" + kit.avatar(them) + "<b>" + esc(them.username) + crown(them.user_id) + "</b><strong>" + esc(units(netOf(theirs))) + "</strong><small class=\"cx-wl\">" + wl(theirs) + "</small></div></div>" +
      '<p class="cx-status">' + esc(dayName(d.day)) + " slate · " + esc(statusText(d)) + (d.status === "pending" ? ' · <span class="muted">expires ' + esc(timeName(d.expires_at)) + "</span>" : "") + "</p>";
    if (d.status === "pending" && d.role === "opponent") {
      html += '<div class="cx-actions"><button type="button" class="btn primary cx-sm" data-cx-act="accept" data-id="' + esc(d.id) + '"' + (x.busy ? " disabled" : "") + '>Accept</button>' +
        '<button type="button" class="btn cx-sm" data-cx-act="decline" data-id="' + esc(d.id) + '"' + (x.busy ? " disabled" : "") + ">Decline</button></div>";
    }
    html += '<div class="cx-cols"><div><h3 class="cx-sub">Your picks <small>' + mine.length + "/3</small></h3><ul class='cx-picks'>" + (mine.length ? mine.map(function (p) { return pickLine(p, live); }).join("") : '<li class="muted small">None yet.</li>') + "</ul>" +
      (canPick ? '<button type="button" class="btn cx-sm cx-add" data-cx-act="pick" data-id="' + esc(d.id) + '">+ Lock in a pick</button>' : "") + "</div>" +
      '<div><h3 class="cx-sub">' + esc(them.username) + "'s picks <small>" + theirs.length + "/3</small></h3><ul class='cx-picks'>" + (theirs.length ? theirs.map(function (p) { return pickLine(p, false); }).join("") : '<li class="muted small">None yet.</li>') + "</ul></div></div>";
    if (d.status === "pending" && d.role === "challenger") html += '<button type="button" class="text-link small" data-cx-act="decline" data-id="' + esc(d.id) + '">Take back challenge</button>';
    html += '<p class="muted small">Lines lock when you pick them, and each pick locks at its game\'s start. The other side\'s picks show once their game starts.</p></section>';
    return html;
  }

  // ----- Pick sheet and challenge sheet -----
  function overlayHtml() {
    if (x.compose) return challengeSheet();
    if (x.pickFor) return pickSheet();
    return "";
  }
  function challengeSheet() {
    var c = x.compose, days = (x.duels && x.duels.days) || [];
    var html = '<div class="comm-modal cx-modal" role="dialog" aria-modal="true" aria-label="Challenge to a duel"><div class="comm-modal-head"><h3>Challenge to a duel</h3><button type="button" class="comm-close-btn" data-cx-act="close-sheet" aria-label="Close">✕</button></div>';
    if (!signedIn()) return html + '<p class="muted">Sign in with Google to send a duel challenge.</p></div>';
    html += '<label class="cx-field"><span>Opponent</span><input id="cxOpponent" type="text" maxlength="20" autocomplete="off" autocapitalize="off" spellcheck="false" placeholder="Username" value="' + esc(c.to || "") + '"' + (c.locked ? " readonly" : "") + "></label>";
    html += '<div class="cx-field"><span>Slate</span><div class="seg cx-days">' + (days.length ? days.map(function (z) {
      return '<button type="button" data-cx-act="day" data-k="' + esc(z.day) + '" aria-pressed="' + (c.day === z.day) + '">' + esc(dayName(z.day)) + " <small>" + z.games + "</small></button>";
    }).join("") : '<span class="muted small">No upcoming slates with games that haven\'t started.</span>') + "</div></div>";
    html += '<p class="muted small">You each lock in 3 picks from that day. The challenge expires when the day\'s first game starts.</p>';
    if (c.error) html += '<p class="err" role="alert">' + esc(c.error) + "</p>";
    html += '<div class="comm-modal-actions"><button type="button" class="btn primary cx-sm" data-cx-act="send"' + (c.busy || !days.length ? " disabled" : "") + ">" + (c.busy ? "Sending…" : "Send challenge") + "</button></div></div>";
    return html;
  }
  function pickSheet() {
    var d = findDuel(x.pickFor);
    if (!d) return "";
    var games = x.slate[d.day], mine = myPicks(d);
    var html = '<div class="comm-modal cx-modal" role="dialog" aria-modal="true" aria-label="Lock in a duel pick"><div class="comm-modal-head"><h3>Lock in a pick <small class="muted">' + mine.length + '/3</small></h3><button type="button" class="comm-close-btn" data-cx-act="close-sheet" aria-label="Close">✕</button></div>';
    if (x.err) html += '<p class="err" role="alert">' + esc(x.err) + "</p>";
    if (!games || games === "loading") return html + '<p class="loading">Loading the slate…</p></div>';
    var used = {}; mine.forEach(function (p) { used[p.game_id] = p; });
    var mark = kit.host().mark || function () { return ""; };
    html += '<div class="cx-slate">' + games.map(function (g) {
      var open = x.game === g.game_id, u = used[g.game_id];
      var row = '<button type="button" class="cx-game' + (open ? " open" : "") + '" data-cx-act="game" data-gid="' + esc(g.game_id) + '" aria-expanded="' + open + '">' + mark(g.sport, g.away) + "<b>" + esc(g.away) + " @ " + esc(g.home) + "</b>" + mark(g.sport, g.home) +
        '<small>' + (u ? esc(kit.fmtLine(u.market, u.side, u.line)) : esc(timeName(g.start_utc))) + "</small></button>";
      if (!open) return row;
      var qs = g.quotes || [];
      return row + '<div class="comm-quote-grid cx-quotes">' + (qs.length ? qs.map(function (q) {
        return '<button type="button" class="comm-quote-opt' + (u && u.market === q.market && u.side === q.side ? " selected" : "") + '" data-cx-act="choose" data-gid="' + esc(g.game_id) + '" data-m="' + esc(q.market) + '" data-s="' + esc(q.side) + '" data-p="' + esc(q.price) + '" data-l="' + esc(q.line == null ? "" : q.line) + '"><b>' + esc(kit.fmtLine(q.market, q.side, q.line)) + "</b><span>" + esc(kit.fmtPrice(q.price)) + " · " + esc(q.book) + "</span></button>";
      }).join("") : '<p class="muted small">No current lines for this game.</p>') + "</div>";
    }).join("") + "</div>";
    html += '<p class="muted small">One pick per game. Tap a pick you locked in to change it before its game starts.</p></div>';
    return html;
  }
  function renderOverlay() {
    var html = overlayHtml(), el = document.getElementById("cxOverlay");
    if (!html) { if (el) el.hidden = true; return; }
    el = kit.overlay("cxOverlay"); el.hidden = false;
    var active = document.activeElement, keep = active && active.id === "cxOpponent" ? active.value : null;
    el.innerHTML = html;
    if (keep != null && x.compose) { var inp = document.getElementById("cxOpponent"); if (inp) { inp.value = keep; } }
  }

  // ----- Bad beats -----
  function beatsHtml() {
    var html = '<div class="cx-head"><div><h2 class="cx-h">Bad Beat of the Week</h2><p class="muted small">Community picks that lost by a point or less, or a moneyline lost by one score. Vote for the most painful.</p></div></div>';
    html += '<div class="seg cx-weeks" role="group" aria-label="Bad beat week"><button type="button" data-cx-act="beats-week" data-k="0" aria-pressed="' + (x.beatsBack === 0) + '">This week</button><button type="button" data-cx-act="beats-week" data-k="1" aria-pressed="' + (x.beatsBack === 1) + '">Last week</button></div>';
    if (x.beatsLoading && !x.beats) return html + '<p class="loading">Loading bad beats…</p>';
    if (x.beatsError) return html + '<p class="err">' + esc(x.beatsError) + "</p>";
    var b = x.beats, list = (b && b.beats) || [];
    if (!list.length) return html + '<section class="card comm-empty"><p>No close losses ' + (x.beatsBack ? "last week" : "yet this week") + ".</p></section>";
    var canVote = signedIn() && b.current;
    html += '<ol class="cx-beats">' + list.map(function (p) {
      var mark = kit.host().mark || function () { return ""; };
      var hasScore = p.away_score != null && p.home_score != null;
      return '<li class="card cx-beat' + (p.crowned ? " crowned" : "") + '">' +
        (p.crowned ? '<span class="cx-beat-crown">' + CROWN + " Bad Beat of the Week</span>" : "") +
        '<div class="cx-beat-top"><button type="button" class="comm-user-btn" data-comm-act="filter-user" data-u="' + esc(p.username) + '">' + kit.avatar(p, "sm") + "<b>" + esc(p.username) + "</b>" + crown(p.user_id) + "</button>" +
        '<span class="cx-beat-label">' + esc(p.label) + "</span></div>" +
        '<div class="cx-beat-pick"><b>' + esc(kit.fmtLine(p.market, p.side, p.line)) + '</b> <small class="muted">' + esc(kit.fmtPrice(p.price)) + '</small><span class="cx-beat-game">' + mark(p.sport, p.away_abbr) + esc(p.away_abbr) + (hasScore ? " " + esc(p.away_score) : "") + " @ " + mark(p.sport, p.home_abbr) + esc(p.home_abbr) + (hasScore ? " " + esc(p.home_score) : "") + "</span></div>" +
        '<div class="cx-beat-vote">' + (canVote
          ? '<button type="button" class="cx-vote' + (p.voted ? " on" : "") + '" data-cx-act="vote" data-id="' + esc(p.pick_id) + '"' + (p.voted || x.busy ? " disabled" : "") + ' aria-pressed="' + !!p.voted + '">▲ ' + (p.voted ? "Voted" : "Vote") + " · " + p.votes + "</button>"
          : '<span class="muted small">' + p.votes + (p.votes === 1 ? " vote" : " votes") + "</span>") + "</div></li>";
    }).join("") + "</ol>";
    if (!signedIn() && b.current) html += '<p class="muted small">Sign in with Google to vote.</p>';
    return html;
  }

  // ----- Leaderboard: crowns and season ladder -----
  function leaderboardHtml() {
    if (demo()) { var dx = demoX(); if (!dx) return ""; }
    var c = demoX() ? demoX().crowns : x.crowns;
    if (!demoX()) { loadCrowns(); }
    var html = "";
    if (c && (c.holder || (c.history && c.history.length))) {
      html += '<section class="cx-champ card">';
      if (c.holder) html += '<div class="cx-champ-now">' + CROWN + '<span><small>Weekly crown · week of ' + esc(weekName(c.holder.week)) + '</small><button type="button" class="comm-user-btn" data-comm-act="filter-user" data-u="' + esc(c.holder.username) + '"><b>' + esc(c.holder.username) + "</b></button></span><em>" + esc(units(c.holder.net_units)) + "</em></div>";
      var hist = (c.history || []).filter(function (h) { return !c.holder || h.week !== c.holder.week; });
      if (hist.length) html += '<details class="cx-hist"' + (x.crownsOpen ? " open" : "") + '><summary data-cx-act="crowns-history">Past champions</summary><ul>' + hist.map(function (h) {
        return '<li><span>' + esc(weekName(h.week)) + "</span><b>" + esc(h.username) + "</b><em>" + esc(units(h.net_units)) + "</em></li>";
      }).join("") + "</ul></details>";
      html += "</section>";
    }
    html += '<details class="cx-ladder card"' + (x.ladderOpen ? " open" : "") + '><summary data-cx-act="ladder-toggle">Season ladder <small class="muted">monthly divisions</small></summary>' + (x.ladderOpen ? ladderHtml() : "") + "</details>";
    return html;
  }
  var DIVS = [[4, "Diamond"], [3, "Gold"], [2, "Silver"], [1, "Bronze"]];
  function ladderHtml() {
    if (!demoX()) loadLadder();
    var l = x.ladder;
    if (x.ladderLoading && !l) return '<p class="loading">Loading the ladder…</p>';
    if (x.ladderError) return '<p class="err">' + esc(x.ladderError) + "</p>";
    if (!l) return '<p class="muted small">The season ladder isn\'t available yet.</p>';
    var div = Number(l.division);
    var html = '<p class="muted small">' + esc(monthName(l.season)) + " season. Ranked by net units, 5 graded picks to qualify. At month\'s end the top quarter of each division moves up and the bottom quarter moves down.</p>";
    if (l.last && Number(l.last.movement)) html += '<p class="cx-move">' + (Number(l.last.movement) > 0 ? "You moved up to " : "You moved down to ") + esc(({ 4: "Diamond", 3: "Gold", 2: "Silver", 1: "Bronze" })[l.last.next_division]) + " for this season.</p>";
    html += '<div class="seg cx-divs" role="group" aria-label="Division">' + DIVS.map(function (d) {
      return '<button type="button" class="cx-div-' + d[1].toLowerCase() + '" data-cx-act="division" data-k="' + d[0] + '" aria-pressed="' + (div === d[0]) + '">' + d[1] + (Number(l.my_division) === d[0] ? " · you" : "") + "</button>";
    }).join("") + "</div>";
    var rows = l.rows || [];
    var rankedLadder = false;
    if (rows.length && rows.every(global.RussdexRanking.hasRecord)) {
      rankedLadder = true;
      var eligible = global.RussdexRanking.rank(rows.filter(function (r) { return r.place != null; }), "net_units");
      var others = global.RussdexRanking.sort(rows.filter(function (r) { return r.place == null; }), "net_units");
      rows = eligible.rows.map(function (r, i) { return Object.assign({}, r, { place: eligible.ranks[i] }); }).concat(others);
    }
    if (!rows.length) return html + '<p class="muted small">Nobody is in this division yet.</p>';
    html += '<div class="table-scroll"><table class="data cx-ladder-table"><thead><tr><th>#</th><th>User</th><th>Graded</th><th>Net</th><th></th></tr></thead><tbody>' + rows.map(function (r) {
      var me = myId() && r.user_id === myId();
      var zone = r.zone === "up" ? '<span class="cx-zone up-zone" title="Promotion zone">▲</span>' : r.zone === "down" ? '<span class="cx-zone down-zone" title="Relegation zone">▼</span>' : "";
      return '<tr class="' + (me ? "comm-lb-me " : "") + (r.zone === "up" ? "cx-up" : r.zone === "down" ? "cx-down" : "") + '"><td>' + (r.place == null ? "–" : r.place) + "</td>" +
        '<td><button type="button" class="comm-user-btn" data-comm-act="filter-user" data-u="' + esc(r.username) + '">' + kit.avatar(r, "sm") + "<b>" + esc(r.username) + "</b>" + crown(r.user_id) + "</button></td>" +
        "<td>" + esc(r.graded) + '</td><td class="' + tone(r.net_units) + '"><b>' + esc(units(r.net_units)) + "</b></td><td>" + zone + "</td></tr>";
    }).join("") + "</tbody></table></div>";
    if (rankedLadder) html += global.RussdexRanking.note(rows);
    return html;
  }

  // ----- Profiles and rivals -----
  function profileHtml(username, userId, own) {
    if (!username) return "";
    var key = String(username).toLowerCase();
    var r;
    if (demoX()) r = (demoX().records || {})[key];
    else { loadRecord(username); r = x.records[key]; }
    var html = "";
    if (r && (Number(r.w) + Number(r.l) + Number(r.d) > 0 || Number(r.crowns) > 0)) {
      html += '<p class="cx-prof-record"><span>Duels <b>' + recText(r) + "</b></span>" + (Number(r.crowns) ? '<span class="cx-prof-crowns">' + CROWN + " " + r.crowns + (r.crowns === 1 ? " weekly crown" : " weekly crowns") + "</span>" : "") + "</p>";
    }
    return html;
  }
  function profileAction(username, own) {
    if (own || !signedIn() || !username) return "";
    return '<button type="button" class="btn comm-sm-btn cx-challenge" data-cx-act="challenge" data-u="' + esc(username) + '">Challenge</button>';
  }
  function rivalButton(d) {
    if (!d || d.rx || !d.username || !signedIn()) return "";
    return '<div class="cx-rival-cta"><button type="button" class="btn comm-sm-btn" data-cx-act="challenge" data-u="' + esc(d.username) + '">Challenge to a duel</button></div>';
  }

  // ----- Actions -----
  function openChallenge(to) {
    x.err = ""; x.msg = "";
    x.compose = { to: to || "", locked: !!to, day: null, busy: false, error: "" };
    if (!demo() && signedIn() && !x.duels) loadDuels(true);
    var days = (x.duels && x.duels.days) || [];
    if (days.length) x.compose.day = days[0].day;
    rerender();
  }
  function afterWrite(d) {
    if (x.duels && d && d.id) {
      var list = x.duels.duels || (x.duels.duels = []);
      var i = list.findIndex(function (z) { return z.id === d.id; });
      if (i >= 0) list[i] = d; else list.unshift(d);
    }
    if (!demo()) loadDuels(true);
  }
  function sendChallenge() {
    var c = x.compose; if (!c || c.busy) return;
    var inp = document.getElementById("cxOpponent");
    c.to = inp ? inp.value.trim() : c.to;
    if (!c.to) { c.error = "Enter a username."; rerender(); return; }
    if (!c.day) { c.error = "Pick a slate."; rerender(); return; }
    if (demo()) { c.error = "Example data for preview. Nothing is sent."; rerender(); return; }
    c.busy = true; c.error = ""; rerender();
    rpc("challenge_duel", { p_username: c.to, p_day: c.day }).then(function (d) {
      x.compose = null; x.msg = "Challenge sent."; x.view = "duels";
      if (S().route && kit.openCommunity) { S().tab = "compete"; kit.openCommunity(); }
      else S().tab = "compete";
      afterWrite(d); x.open = d && d.id; rerender();
    }, function (e) { c.busy = false; c.error = errText(e); rerender(); });
  }
  function respond(id, accept) {
    if (x.busy) return;
    if (demo()) return;
    x.busy = id; x.err = "";
    rpc("respond_duel", { p_duel: id, p_accept: accept }).then(function (d) { x.busy = ""; afterWrite(d); if (accept) { x.pickFor = d.id; x.game = null; loadSlate(d.day); } rerender(); },
      function (e) { x.busy = ""; x.err = errText(e); loadDuels(true); rerender(); });
  }
  function choose(gid, market, side, price, line) {
    var d = findDuel(x.pickFor); if (!d || x.busy) return;
    if (demo()) { x.err = "Example data for preview. Nothing is saved."; rerender(); return; }
    x.busy = gid; x.err = "";
    rpc("set_duel_pick", { p_duel: d.id, p_game_id: gid, p_market: market, p_side: side, p_displayed_price: Number(price), p_displayed_line: line === "" ? null : Number(line) }).then(function (nd) {
      x.busy = ""; afterWrite(nd); x.game = null;
      var me = sideOf(nd, "me"), n = (nd.picks || []).filter(function (p) { return p.user_id === me.user_id; }).length;
      if (n >= 3) x.pickFor = null;
      rerender();
    }, function (e) {
      x.busy = ""; x.err = errText(e);
      if (/PRICE_CHANGED/.test(String(e && e.message))) { delete x.slate[d.day]; loadSlate(d.day); }
      rerender();
    });
  }
  function removePick(id) {
    if (demo() || x.busy) return;
    x.busy = id;
    rpc("remove_duel_pick", { p_pick: id }).then(function (d) { x.busy = ""; afterWrite(d); rerender(); }, function (e) { x.busy = ""; x.err = errText(e); rerender(); });
  }
  function vote(id) {
    if (x.busy) return;
    if (!signedIn()) { kit.notify("Sign in with Google to vote."); return; }
    if (demo()) return;
    x.busy = id;
    rpc("vote_bad_beat", { p_pick: id }).then(function () { x.busy = ""; loadBeats(true); }, function (e) { x.busy = ""; x.beatsError = errText(e); rerender(); });
  }

  function onClick(e) {
    var t = e.target && e.target.closest ? e.target.closest("[data-cx-act]") : null;
    if (!t) {
      if ((x.compose || x.pickFor) && e.target && e.target.id === "cxOverlay") { x.compose = null; x.pickFor = null; x.err = ""; rerender(); }
      return;
    }
    var a = t.getAttribute("data-cx-act"), k = t.getAttribute("data-k");
    if (a === "view") { x.view = k === "beats" ? "beats" : "duels"; x.open = null; x.msg = ""; x.err = ""; if (x.view === "beats") loadBeats(); else loadDuels(); }
    else if (a === "new-duel") { openChallenge(""); return; }
    else if (a === "challenge") { var gm = document.getElementById("gmOverlay"); if (gm) gm.hidden = true; openChallenge(t.getAttribute("data-u")); return; }
    else if (a === "close-sheet") { x.compose = null; x.pickFor = null; x.err = ""; }
    else if (a === "day" && x.compose) { x.compose.day = k; var inp = document.getElementById("cxOpponent"); if (inp) x.compose.to = inp.value; }
    else if (a === "send") { sendChallenge(); return; }
    else if (a === "open-duel") { x.open = t.getAttribute("data-id"); x.err = ""; }
    else if (a === "close-duel") { x.open = null; }
    else if (a === "accept") { respond(t.getAttribute("data-id"), true); return; }
    else if (a === "decline") { respond(t.getAttribute("data-id"), false); return; }
    else if (a === "pick") { var d = findDuel(t.getAttribute("data-id")); if (d) { x.pickFor = d.id; x.game = null; x.err = ""; loadSlate(d.day); } }
    else if (a === "game") { var gid = t.getAttribute("data-gid"); x.game = x.game === gid ? null : gid; }
    else if (a === "choose") { choose(t.getAttribute("data-gid"), t.getAttribute("data-m"), t.getAttribute("data-s"), t.getAttribute("data-p"), t.getAttribute("data-l")); return; }
    else if (a === "remove-pick") { removePick(t.getAttribute("data-id")); return; }
    else if (a === "vote") { vote(t.getAttribute("data-id")); return; }
    else if (a === "beats-week") { x.beatsBack = k === "1" ? 1 : 0; x.beats = null; loadBeats(true); }
    else if (a === "ladder-toggle") { x.ladderOpen = !x.ladderOpen; if (x.ladderOpen) loadLadder(); }
    else if (a === "crowns-history") { x.crownsOpen = !x.crownsOpen; return; }
    else if (a === "division") { x.ladderDiv = Number(k) || null; x.ladder = null; loadLadder(true); }
    else return;
    rerender();
  }

  function start(k) {
    kit = k;
    if (!started) { started = true; document.addEventListener("click", onClick); }
    loadCrowns();
  }
  function onShow(tab) {
    if (demo()) { var dx = demoX(); if (dx) { if (dx.view) x.view = dx.view; if (dx.open) x.open = dx.open; if (dx.ladderOpen) x.ladderOpen = true; if (dx.beatsBack != null) x.beatsBack = dx.beatsBack; if (dx.compose) x.compose = dx.compose; if (dx.pickFor) x.pickFor = dx.pickFor; } }
    loadCrowns();
    if (tab === "compete") { if (x.view === "beats") loadBeats(true); else loadDuels(true); }
    if (tab === "leaderboard" && x.ladderOpen) loadLadder(true);
  }
  function onDemo() { x.duels = null; x.beats = null; x.ladder = null; x.slate = {}; onShow(S().tab); }

  global.RussdexCompete = {
    start: start, onShow: onShow, onDemo: onDemo, crown: crown, pageHtml: pageHtml, renderOverlay: renderOverlay,
    leaderboardHtml: leaderboardHtml, profileHtml: profileHtml, profileAction: profileAction, rivalButton: rivalButton,
    _state: x
  };
})(typeof window !== "undefined" ? window : globalThis);
