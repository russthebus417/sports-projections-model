// Free games inside Community: daily pick'em, one-a-day streak, private groups with survivor, rivalries, weekly recap, game chat.
// Loaded by community.js when needed. The database decides every result; this file only draws it.
(function (global) {
  "use strict";
  var kit = global.RussdexCommunity && global.RussdexCommunity._kit;
  if (!kit) return;
  var esc = kit.esc, S = kit.state, notify = kit.notify, oops = kit.humanizeError;
  var SPORTS = { all: "All sports", nfl: "NFL", ncaaf: "College football", nba: "NBA", ncaab: "College basketball", nhl: "NHL", mlb: "MLB" };
  var SHORT = { nfl: "NFL", ncaaf: "NCAAF", nba: "NBA", ncaab: "NCAAB", nhl: "NHL", mlb: "MLB" };
  var g = { hub: null, error: "", at: 0, busy: false, group: null, groupId: null, tab: "week", invite: null, form: "", formErr: "", formBusy: false, name: "", sport: "all", survivor: true, code: "", ask: "", modal: null, chat: null, saving: {} };

  function rpc(name, args) {
    return S.client.rpc(name, args || {}).then(function (res) {
      if (res.error) { var e = new Error(oops(res.error.message)); e.code = res.error.code; throw e; }
      return res.data;
    });
  }
  function signedIn() { return !!(S.session && S.profile); }
  function needAccount() { if (signedIn()) return false; notify(S.session ? "Choose a username first." : "Sign in to play. It's free."); return true; }
  function mark(sport, abbr) { var h = kit.host(); return h.mark ? h.mark(sport, abbr) : ""; }
  function pct(p) { return Math.round(100 * p) + "%"; }
  function clock(iso) { try { return new Intl.DateTimeFormat("en-US", { timeZone: "America/New_York", hour: "numeric", minute: "2-digit" }).format(new Date(iso)); } catch (e) { return ""; } }
  function dayClock(iso) { try { return new Intl.DateTimeFormat("en-US", { timeZone: "America/New_York", weekday: "short", hour: "numeric", minute: "2-digit" }).format(new Date(iso)); } catch (e) { return ""; } }
  function weekName(d) { try { return new Intl.DateTimeFormat("en-US", { timeZone: "UTC", month: "short", day: "numeric" }).format(new Date(d + "T12:00:00Z")); } catch (e) { return d; } }
  function nth(n) { var t = n % 100; return n + (t > 10 && t < 14 ? "th" : ["th", "st", "nd", "rd"][n % 10] || "th"); }
  function n0(n, one) { return n + " " + one + (Number(n) === 1 ? "" : "s"); }
  function rxFace(size) { return '<span class="comm-avatar rx ' + (size || "") + '" aria-hidden="true">R</span>'; }
  function face(p, size) { return p.rx ? rxFace(size) : kit.avatar(p, size); }
  function me() { return S.session && S.session.user ? S.session.user.id : null; }
  function redraw() { kit.render(); }

  // ----- Loading -----
  function load(force) {
    if (g.busy || (!force && Date.now() - g.at < 5000)) return Promise.resolve();
    g.busy = true;
    var jobs = [rpc("get_games").then(function (d) { g.hub = d; g.error = ""; })];
    if (g.groupId) jobs.push(loadGroup(g.groupId));
    return Promise.all(jobs).catch(function (e) {
      if (!g.hub) g.error = e.code === "PGRST202" ? "The games are being switched on. Check back soon." : e.message;
    }).then(function () { g.busy = false; g.at = Date.now(); if (S.tab === "games" && !typing()) redraw(); });
  }
  function loadGroup(id) {
    return rpc("get_group", { p_group: id }).then(function (d) { if (g.groupId === id) g.group = d; }).catch(function (e) { if (g.groupId === id) { g.group = null; g.groupId = null; notify(e.message); } });
  }
  function typing() { var a = document.activeElement; return !!a && /^(INPUT|TEXTAREA|SELECT)$/.test(a.tagName || "") && !!a.closest && !!a.closest("#communityRoot"); }

  // ----- Invites: kept for this browser tab so they survive the trip to Google and back -----
  function remember(code) { try { if (code) sessionStorage.setItem("russdex-join", code); else sessionStorage.removeItem("russdex-join"); } catch (e) {} }
  function invite(code) {
    code = String(code || "").toUpperCase();
    if (!/^[A-Z0-9]{8}$/.test(code)) return;
    remember(code);
    rpc("peek_group", { p_code: code }).then(function (d) {
      if (d && d.id) { remember(""); openGroup(d.id); return; }
      g.invite = d ? { code: code, name: d.name, members: d.members, sport: d.sport } : null;
      if (!d) { remember(""); notify("That invite link doesn't work anymore."); }
      redraw();
    }).catch(function () {});
  }
  function join(code) {
    if (needAccount() || g.formBusy) return;
    g.formBusy = true; g.formErr = ""; redraw();
    rpc("join_group", { p_code: code }).then(function (id) {
      g.formBusy = false; g.form = ""; g.code = ""; g.invite = null; remember(""); notify("You're in"); openGroup(id); load(true);
    }).catch(function (e) { g.formBusy = false; g.formErr = e.message; redraw(); });
  }
  function openGroup(id) { g.groupId = id; g.group = null; g.tab = "week"; g.ask = ""; redraw(); loadGroup(id).then(redraw); if (global.scrollTo) global.scrollTo(0, 0); }

  // ----- Picks -----
  function game(id) { return ((g.hub || {}).games || []).filter(function (x) { return x.id === id; })[0]; }
  function pick(id, side) {
    var x = game(id);
    if (!x || needAccount() || g.saving[id]) return;
    var was = x.mine, next = was === side ? "" : side;
    g.saving[id] = true; x.mine = next || null; redraw();
    rpc("pick_game", { p_game_id: id, p_side: next }).catch(function (e) { x.mine = was; notify(e.message); }).then(function () { delete g.saving[id]; load(true); redraw(); });
  }
  function pickStreak(id, side) {
    if (needAccount() || g.saving.streak) return;
    var st = g.hub.streak, was = st.today, undo = was && was.game === id && was.side === side;
    g.saving.streak = true; st.today = undo ? null : { game: id, side: side }; redraw();
    rpc("pick_streak", { p_game_id: id, p_side: undo ? "" : side }).then(function () { if (!undo) notify(side + " is your streak pick today"); }).catch(function (e) { st.today = was; notify(e.message); }).then(function () { delete g.saving.streak; redraw(); });
  }

  function sideBtn(x, k, act, on, note) {
    var side = x[k === "a" ? "away" : "home"], won = x.status === "final" && x.winner === side, lost = x.status === "final" && x.winner !== side;
    return '<button type="button" class="' + (on ? "on " : "") + (on && won ? "won" : on && lost ? "lost" : won ? "winner" : "") + '" data-game-act="' + act + '" data-id="' + esc(x.id) + '" data-side="' + esc(side) + '" aria-pressed="' + on + '"' + (x.open ? "" : " disabled") + ">" +
      mark(x.sport, side) + "<b>" + esc(side) + "</b><small>" + note + "</small></button>";
  }
  function pickemRow(x) {
    var rx = x.rx ? '<span class="rx">Russdex: ' + esc(x.rx) + "</span>" : "", c = x.crowd, all = c ? Number(c.a) + Number(c.h) : 0;
    var state = x.status === "void" ? "No result" : x.status === "final" ? (x.mine ? (x.mine === x.winner ? "Right, +" + (x.mine === x.away ? x.pts_a : x.pts_h) : "Missed") : "Final") : x.live ? "Live" : x.open ? clock(x.start) : "Started";
    return '<li class="gm-row"><div class="gm-when"><span>' + esc(SHORT[x.sport] || x.sport) + "</span><b>" + esc(state) + "</b></div>" +
      '<div class="gm-sides">' + sideBtn(x, "a", "pick", x.mine === x.away, x.pts_a + " pts") + "<i>@</i>" + sideBtn(x, "h", "pick", x.mine === x.home, x.pts_h + " pts") + "</div>" +
      '<div class="gm-note">' + rx + (all > 1 ? "<span>" + pct(c.a / all) + " took " + esc(x.away) + "</span>" : "") + "</div></li>";
  }

  // ----- Hub -----
  function boardHtml(rows, empty) {
    if (!rows || !rows.length || (rows.length === 1 && rows[0].rx && !Number(rows[0].w) && !Number(rows[0].l))) return '<p class="muted small">' + empty + "</p>";
    var last = null, rank = 0;
    return '<ol class="gm-board">' + rows.map(function (r, i) {
      if (Number(r.points) !== last) { rank = i + 1; last = Number(r.points); }
      var who = face(r, "sm") + "<b>" + (r.rx ? "Russdex" : esc(r.username) + (r.badge ? kit.badgeIcon(r.badge, 3, 1, "sm") : "")) + "</b>";
      return '<li class="' + (r.rx ? "rx" : r.user_id === me() ? "me" : "") + '"><i>' + rank + "</i>" + (r.rx ? '<span class="gm-who">' + who + "</span>" : '<button type="button" class="gm-who" data-comm-act="filter-user" data-u="' + esc(r.username) + '">' + who + "</button>") +
        "<small>" + esc(r.w + "–" + r.l) + "</small><strong>" + esc(r.points) + "</strong></li>";
    }).join("") + "</ol>";
  }
  function streakCard(h) {
    var st = h.streak, t = st.today, x = t && game(t.game), mine = st.me || { cur: 0, best: 0 }, rx = st.rx || { cur: 0, best: 0 };
    var close = h.games.filter(function (y) { return y.streak && y.open; }), locked = x && !x.open;
    var body = locked ? "<p>" + (x.status === "final" ? "<b>" + esc(t.side) + "</b> " + (t.side === x.winner ? "won. Streak alive." : "lost. A new one starts tomorrow.") : "<b>" + esc(t.side) + "</b> is locked in.") + "</p>" :
      close.length ? '<ul class="gm-list">' + close.slice(0, 6).map(function (y) {
        return '<li class="gm-row slim"><div class="gm-when"><span>' + esc(SHORT[y.sport] || y.sport) + "</span><b>" + clock(y.start) + '</b></div><div class="gm-sides">' + sideBtn(y, "a", "streak", !!t && t.game === y.id && t.side === y.away, pct(y.pa)) + "<i>@</i>" + sideBtn(y, "h", "streak", !!t && t.game === y.id && t.side === y.home, pct(y.ph)) + "</div></li>";
      }).join("") + "</ul>" : '<p class="muted small">No close games left today. The next set comes out in the morning.</p>';
    return '<section class="card gm-card"><h2>Streak</h2><p class="muted small">Pick one winner a day from the close games. Skip any day you like.</p>' +
      '<div class="gm-duo"><div><b>' + mine.cur + "</b><span>You, best " + mine.best + "</span></div><div><b>" + rx.cur + "</b><span>Russdex, best " + rx.best + "</span></div></div>" + body +
      (st.rx_today ? '<p class="muted small">Russdex took ' + esc(st.rx_today.side) + " today.</p>" : "") +
      (st.top.length ? "<h3>Longest runs right now</h3>" + '<ol class="gm-board">' + st.top.map(function (r, i) { return '<li><i>' + (i + 1) + '</i><button type="button" class="gm-who" data-comm-act="filter-user" data-u="' + esc(r.username) + '">' + kit.avatar(r, "sm") + "<b>" + esc(r.username) + "</b></button><strong>" + r.cur + "</strong></li>"; }).join("") + "</ol>" : "") + "</section>";
  }
  function pickemCard(h) {
    var open = h.games.filter(function (x) { return x.open; }), left = open.filter(function (x) { return !x.mine; }).length;
    return '<section class="card gm-card"><h2>Pick\'em</h2><p class="muted small">Pick the winners. Points come from the books\' average odds: favorites pay less, underdogs pay more. Everyone gets the same games, Russdex too.</p>' +
      (h.games.length ? (open.length ? '<p class="gm-left">' + (left ? n0(left, "game") + " left to pick today" : "All picked for today") + "</p>" : "") + '<ul class="gm-list">' + h.games.map(pickemRow).join("") + "</ul>" : '<p class="muted small">Today\'s games come out in the morning, once the books post them.</p>') +
      "<h3>This week</h3>" + boardHtml(h.board, "Points show up after today's games end.") + '<p class="muted small">Weeks run Tuesday to Monday.</p></section>';
  }
  function groupsCard(h) {
    var html = '<section class="card gm-card"><h2>Groups</h2><p class="muted small">A private table for you and your friends, with a survivor pool if you want one. Your pick\'em picks count in every group.</p>';
    if (h.groups.length) html += '<ul class="gm-groups">' + h.groups.map(function (x) { return '<li><button type="button" data-game-act="group" data-id="' + esc(x.id) + '"><span><b>' + esc(x.name) + "</b><small>" + esc(SPORTS[x.sport]) + ", " + n0(x.members, "person").replace("persons", "people") + "</small></span><em>Open</em></button></li>"; }).join("") + "</ul>";
    if (g.form === "new") {
      html += '<div class="gm-form"><label for="gmName">Group name</label><input id="gmName" type="text" maxlength="30" autocomplete="off" value="' + esc(g.name) + '"><label for="gmSport">Games</label><select id="gmSport">' + Object.keys(SPORTS).map(function (k) { return '<option value="' + k + '"' + (k === g.sport ? " selected" : "") + ">" + SPORTS[k] + "</option>"; }).join("") + "</select>" +
        '<label class="gm-check"><input type="checkbox" id="gmSurvivor"' + (g.survivor ? " checked" : "") + "><span>Add a survivor pool</span></label>" + (g.formErr ? '<p class="comm-err" role="alert">' + esc(g.formErr) + "</p>" : "") +
        '<div class="comm-acct-btns"><button type="button" class="btn primary" data-game-act="create"' + (g.formBusy ? " disabled" : "") + ">" + (g.formBusy ? "Creating…" : "Create group") + '</button><button type="button" class="btn" data-game-act="form" data-k="">Cancel</button></div></div>';
    } else if (g.form === "join") {
      html += '<div class="gm-form"><label for="gmCode">Invite code</label><input id="gmCode" type="text" maxlength="8" autocapitalize="characters" autocomplete="off" value="' + esc(g.code) + '">' + (g.formErr ? '<p class="comm-err" role="alert">' + esc(g.formErr) + "</p>" : "") +
        '<div class="comm-acct-btns"><button type="button" class="btn primary" data-game-act="join"' + (g.formBusy ? " disabled" : "") + '>Join group</button><button type="button" class="btn" data-game-act="form" data-k="">Cancel</button></div></div>';
    } else html += '<div class="comm-acct-btns"><button type="button" class="btn primary" data-game-act="form" data-k="new">Start a group</button><button type="button" class="btn" data-game-act="form" data-k="join">Join with a code</button></div>';
    return html + "</section>";
  }
  function rivalsCard(h) {
    var row = function (p) { return '<li><button type="button" data-game-act="rival" data-u="' + (p.rx ? "russdex" : esc(p.username)) + '"><span class="gm-who">' + face(p, "sm") + "<b>" + (p.rx ? "Russdex" : esc(p.username)) + "</b></span><em>Compare</em></button></li>"; };
    return '<section class="card gm-card"><h2>Rivals</h2><p class="muted small">You against one person: same games, who came out ahead. People you follow show up here.</p><ul class="gm-groups">' + [{ rx: true }].concat(h.rivals).map(row).join("") + "</ul></section>";
  }
  function html() {
    if (g.groupId) return groupHtml();
    var inv = g.invite ? '<section class="card gm-card gm-invite"><h2>You\'re invited</h2><p><b>' + esc(g.invite.name) + "</b>, " + n0(g.invite.members, "person").replace("persons", "people") + " so far. " + esc(SPORTS[g.invite.sport]) + ".</p>" + (g.formErr && !g.form ? '<p class="comm-err" role="alert">' + esc(g.formErr) + "</p>" : "") +
      (signedIn() ? "" : '<p class="muted small">' + (S.session ? "Choose a username above, then join." : "Sign in above, then join.") + "</p>") + '<div class="comm-acct-btns"><button type="button" class="btn primary" data-game-act="accept"' + (g.formBusy ? " disabled" : "") + '>Join</button><button type="button" class="btn" data-game-act="decline">No thanks</button></div></section>' : "";
    if (!g.hub) return inv + (g.error ? '<p class="err">' + esc(g.error) + "</p>" : '<p class="loading">Loading games…</p>');
    var h = g.hub;
    return inv + '<div class="gm">' + streakCard(h) + pickemCard(h) + (signedIn() ? groupsCard(h) + rivalsCard(h) +
      '<section class="card gm-card"><h2>Your week</h2><p class="muted small">Your picks, pick\'em and streak on one card you can share.</p><div class="comm-acct-btns"><button type="button" class="btn" data-game-act="recap" data-u="' + esc(S.profile.username) + '" data-back="0">This week</button><button type="button" class="btn" data-game-act="recap" data-u="' + esc(S.profile.username) + '" data-back="1">Last week</button></div></section>' :
      '<section class="card gm-card"><h2>Groups and rivals</h2><p class="muted small">Sign in to start a private group, join a survivor pool and compare yourself with friends or Russdex.</p></section>') +
      '<p class="muted small gm-foot">The games are free and just for fun. No money, no prizes.</p></div>';
  }

  // ----- One group -----
  function groupHtml() {
    var back = '<button type="button" class="btn back-btn" data-game-act="back">‹ Games</button>', d = g.group;
    if (!d) return back + '<p class="loading">Loading group…</p>';
    var own = d.owner === me(), tabs = { week: ["This week", d.board], last: ["Last week", d.last], all: ["All time", d.all] };
    var html = back + '<div class="gm"><section class="card gm-card"><h2>' + esc(d.name) + '</h2><p class="muted small">' + esc(SPORTS[d.sport]) + '</p><div class="gm-code"><span>Invite code <b>' + esc(d.code) + '</b></span><button type="button" class="btn primary comm-sm-btn" data-game-act="share-invite">Invite friends</button></div>' +
      '<div class="seg gm-seg" role="group" aria-label="Standings">' + Object.keys(tabs).map(function (k) { return '<button type="button" data-game-act="gtab" data-k="' + k + '" aria-pressed="' + (g.tab === k) + '">' + tabs[k][0] + "</button>"; }).join("") + "</div>" +
      boardHtml(tabs[g.tab][1], "No results yet.") + "</section>" + (d.survivor ? survivorCard(d, own) : own ? '<section class="card gm-card"><h2>Survivor</h2><p class="muted small">Pick one team a week to win. Lose and you\'re out. No using a team twice.</p><button type="button" class="btn" data-game-act="restart">Start a survivor pool</button></section>' : "");
    var others = own ? d.all.filter(function (r) { return !r.rx && r.user_id !== me(); }) : [];
    html += '<section class="card gm-card"><h2>Group settings</h2>' + (g.ask === "leave" ? '<div class="comm-delete-confirm"><p class="small">Leave ' + esc(d.name) + "? Your survivor picks here are erased.</p><div class=\"comm-acct-btns\"><button type=\"button\" class=\"btn comm-sm-btn comm-danger-btn\" data-game-act=\"leave\">Yes, leave</button><button type=\"button\" class=\"btn comm-sm-btn\" data-game-act=\"ask\" data-k=\"\">Stay</button></div></div>" :
      '<button type="button" class="btn comm-sm-btn comm-danger-btn" data-game-act="ask" data-k="leave">Leave group</button>') +
      (others.length ? '<details class="gm-manage"' + (/^x:/.test(g.ask) ? " open" : "") + "><summary>Remove someone</summary><ul class=\"gm-groups\">" + others.map(function (r) {
        return '<li class="gm-kick"><span class="gm-who">' + kit.avatar(r, "sm") + "<b>" + esc(r.username) + "</b></span>" + (g.ask === "x:" + r.user_id ? '<button type="button" class="btn comm-sm-btn comm-danger-btn" data-game-act="kick" data-id="' + esc(r.user_id) + '">Yes, remove</button><button type="button" class="btn comm-sm-btn" data-game-act="ask" data-k="">Cancel</button>' : '<button type="button" class="btn comm-sm-btn" data-game-act="ask" data-k="x:' + esc(r.user_id) + '">Remove</button>') + "</li>";
      }).join("") + '</ul><p class="muted small">Removing someone also changes the invite code.</p></details>' : "") + "</section></div>";
    return html;
  }
  function survivorCard(d, own) {
    var pool = (d.pool || []).filter(function (p) { return !p.late; }), mine = pool.filter(function (p) { return p.user_id === me(); })[0], late = (d.pool || []).some(function (p) { return p.late && p.user_id === me(); });
    var now = mine && mine.picks.filter(function (p) { return p.week === d.week; })[0], alive = pool.filter(function (p) { return !p.out; }), wait = d.pool_start > d.week, over = !wait && pool.length > 1 && alive.length < 2;
    var html = '<section class="card gm-card"><h2>Survivor</h2><p class="muted small">Pick one team a week to win. Lose or miss a week and you\'re out. No using a team twice. Russdex plays too.</p>';
    if (over) html += '<p class="gm-champ">' + (alive.length ? "<b>" + (alive[0].rx ? "Russdex" : esc(alive[0].username)) + "</b> is the last one standing." : "Everyone's out. No winner this time.") + "</p>";
    else if (wait) html += "<p>The pool starts Tuesday, " + esc(weekName(d.pool_start)) + ". Invite people before then.</p>";
    else if (late) html += "<p>This pool started before you joined. You can play in the next one.</p>";
    else if (mine && mine.out) html += "<p>You're out of this one.</p>";
    else if (now && now.locked) html += "<p><b>" + esc(now.side) + "</b> " + (now.result === "won" ? "won. You're through to next week." : now.result === "push" ? "didn't get a result, so you're through." : "is locked in for this week.") + "</p>";
    else if (mine) {
      var list = d.choices || [];
      html += "<p>" + (now ? "Your pick this week: <b>" + esc(now.side) + "</b>. You can change it until the game starts." : "You still need a pick this week.") + "</p>" + (list.length ? '<label class="gm-label" for="gmTeam">' + (now ? "Switch to" : "Pick a team") + '</label><select id="gmTeam" data-game-change="survivor"><option value="">Choose…</option>' + list.map(function (c) {
        return '<option value="' + esc(c.game + "|" + c.side) + '">' + esc(c.side + (c.at ? " at " : " vs ") + c.vs + ", " + dayClock(c.start) + ", " + pct(c.p) + " to win" + (d.sport === "all" ? " (" + (SHORT[c.sport] || c.sport) + ")" : "")) + "</option>";
      }).join("") + '</select><p class="muted small">Chances are the books\' average.</p>' : '<p class="muted small">No games to pick from right now. New ones show up each morning.</p>');
    }
    html += '<ul class="gm-pool">' + pool.map(function (p) {
      return '<li class="' + (p.out ? "out" : "") + '"><span class="gm-who">' + face(p, "sm") + "<b>" + (p.rx ? "Russdex" : esc(p.username)) + "</b></span><span class=\"gm-chips\">" + p.picks.map(function (k) { return '<i class="' + (k.result || "") + '">' + (k.side ? esc(k.side) : "Picked") + "</i>"; }).join("") + "</span><small>" + (p.out ? "Out" : "In") + "</small></li>";
    }).join("") + "</ul>";
    if (own) html += g.ask === "restart" ? '<div class="comm-delete-confirm"><p class="small">Start a new pool? This erases everyone\'s picks in the current one.</p><div class="comm-acct-btns"><button type="button" class="btn comm-sm-btn comm-danger-btn" data-game-act="restart">Yes, start over</button><button type="button" class="btn comm-sm-btn" data-game-act="ask" data-k="">Cancel</button></div></div>' : '<button type="button" class="btn comm-sm-btn" data-game-act="ask" data-k="restart">Start a new pool</button>';
    return html + "</section>";
  }
  function groupDo(name, args, done) {
    var id = g.groupId; g.ask = "";
    rpc(name, args).then(function () { if (done) done(); return g.groupId === id ? loadGroup(id) : null; }).then(redraw).catch(function (e) { notify(e.message); redraw(); });
  }
  function shareInvite() {
    var d = g.group, url = global.location.href.split("#")[0].split("?")[0] + "#join/" + d.code;
    share({ title: d.name, text: "Join my group " + d.name + " on The Russdex", url: url });
  }
  function share(o) {
    if (navigator.share) { navigator.share(o).catch(function () {}); return; }
    if (navigator.clipboard) navigator.clipboard.writeText(o.url).then(function () { notify("Link copied"); }, function () { notify(o.url); });
    else notify(o.url);
  }

  // ----- Pop-ups: rivalry and recap -----
  function openModal(kind, args, name) {
    var m = g.modal = { kind: kind, data: null, error: "", back: args.p_back || 0 };
    drawModal();
    rpc(name, args).then(function (d) { if (g.modal !== m) return; if (d) m.data = d; else m.error = "Nothing to show yet."; drawModal(); }).catch(function (e) { if (g.modal === m) { m.error = e.message; drawModal(); } });
  }
  function drawModal() {
    var el = document.getElementById("gmOverlay"), m = g.modal;
    if (!m) { if (el) el.hidden = true; return; }
    el = kit.overlay("gmOverlay"); el.hidden = false; el.classList.add("under");
    el.innerHTML = '<div class="comm-modal"><div class="comm-modal-head"><h3>' + (m.kind === "rival" ? "Head to head" : m.back ? "Last week" : "This week") + '</h3><button type="button" class="comm-close-btn" data-game-act="close" aria-label="Close">✕</button></div>' +
      (m.error ? '<p class="muted">' + esc(m.error) + "</p>" : !m.data ? '<p class="loading">Loading…</p>' : m.kind === "rival" ? rivalHtml(m.data) : recapHtml(m)) + "</div>";
  }
  function rivalHtml(d) {
    var who = d.rx ? "Russdex" : d.username, s = d.same, won = d.weeks.filter(function (w) { return Number(w.me) > Number(w.them); }).length, lost = d.weeks.filter(function (w) { return Number(w.me) < Number(w.them); }).length;
    var html = '<div class="gm-vs"><div>' + kit.avatar(S.profile) + "<b>You</b><strong>" + won + "</strong></div><span>weeks won</span><div>" + face(d) + "<b>" + esc(who) + "</b><strong>" + lost + "</strong></div></div>";
    if (!Number(s.n) && !d.weeks.length) return html + '<p class="muted small">Nothing to compare yet. Make your pick\'em picks and check back after the games.</p>';
    if (Number(s.n)) html += "<p>On the " + n0(s.n, "pick'em game") + " you both picked: <b>you " + s.me + "</b>, " + esc(who) + " " + s.them + " points.</p>" + (Number(s.differ) ? "<p>You disagreed " + n0(s.differ, "time") + ". You were right " + s.differ_me + ", " + esc(who) + " " + s.differ_them + ".</p>" : '<p class="muted small">You haven\'t disagreed on one yet.</p>');
    if (d.weeks.length) html += '<table class="data comm-split"><thead><tr><th>Week of</th><th>You</th><th>' + esc(who) + "</th></tr></thead><tbody>" + d.weeks.map(function (w) { return '<tr><th scope="row">' + esc(weekName(w.week)) + "</th><td>" + w.me + "</td><td>" + w.them + "</td></tr>"; }).join("") + "</tbody></table>";
    if (d.posted && Number(d.posted.n)) html += '<p class="muted small">On posted picks where you took opposite sides, you won ' + d.posted.me + " and " + esc(who) + " won " + d.posted.them + ".</p>";
    return html;
  }
  function recapLines(d) {
    var k = d.picks, out = [], n = Number(k.w) + Number(k.l) + Number(k.p);
    if (n) {
      out.push(["Posted picks", k.w + "–" + k.l + (Number(k.p) ? "–" + k.p : "")]); out.push(["Units", kit.fmtUnits(k.units)]);
      if (Number(k.expected)) out.push(["Wins the odds expected", Number(k.expected).toFixed(1)]);
      if (Number(k.rx_n)) out.push(["Russdex on the same bets", kit.fmtUnits(k.rx_units)]);
      if (d.best) out.push(["Best win", kit.fmtLine(d.best.market, d.best.side, d.best.line) + " " + kit.fmtPrice(d.best.price)]);
    }
    if (d.pickem && Number(d.pickem.w) + Number(d.pickem.l)) {
      out.push(["Pick'em", d.pickem.points + " points, " + nth(Number(d.pickem.rank)) + " of " + d.players]);
      if (d.rx) out.push(["Russdex pick'em", d.rx.points + " points"]);
    }
    if (d.streak && Number(d.streak.best)) out.push(["Streak", d.streak.cur + " now, " + d.streak.best + " best"]);
    return out;
  }
  function recapHtml(m) {
    var lines = recapLines(m.data);
    if (!lines.length) return '<p class="muted small">No results ' + (m.back ? "last week" : "yet this week") + ".</p>";
    if (!m.img) { try { m.canvas = drawCard(m.data, lines); m.img = m.canvas.toDataURL("image/png"); } catch (e) { m.img = "none"; } }
    return (m.img !== "none" ? '<img class="gm-card-img" src="' + m.img + '" alt="' + esc(lines.map(function (l) { return l[0] + ": " + l[1]; }).join(". ")) + '">' :
      '<table class="data comm-split"><tbody>' + lines.map(function (l) { return '<tr><th scope="row">' + esc(l[0]) + "</th><td>" + esc(l[1]) + "</td></tr>"; }).join("") + "</tbody></table>") +
      (m.img !== "none" ? '<div class="comm-modal-actions"><button type="button" class="btn primary" data-game-act="share-card">Share picture</button></div>' : "");
  }
  function drawCard(d, lines) {
    var W = 1080, top = 330, step = 112, H = top + lines.length * step + 130, c = document.createElement("canvas"), x = c.getContext("2d"), font = function (w, s) { return w + " " + s + "px " + (getComputedStyle(document.body).fontFamily || "sans-serif"); };
    c.width = W; c.height = H;
    var bg = x.createLinearGradient(0, 0, W, H); bg.addColorStop(0, "#0a2350"); bg.addColorStop(0.5, "#070d24"); bg.addColorStop(1, "#2a1250");
    x.fillStyle = bg; x.fillRect(0, 0, W, H);
    x.textBaseline = "alphabetic"; x.fillStyle = "#62c8ff"; x.font = font(800, 40); x.fillText("The Russdex", 72, 104);
    x.fillStyle = "#ffffff"; fit(x, font, 800, 84, d.username, W - 144); x.fillText(d.username, 72, 206);
    x.fillStyle = "#a9b6dc"; x.font = font(500, 36); x.fillText("Week of " + weekName(d.week), 72, 262);
    lines.forEach(function (l, i) {
      var y = top + i * step;
      x.fillStyle = "rgba(255,255,255,.12)"; x.fillRect(72, y, W - 144, 2);
      x.fillStyle = "#a9b6dc"; x.font = font(500, 36); x.fillText(l[0], 72, y + 70);
      x.textAlign = "right"; x.fillStyle = l[0] === "Units" || /same bets/.test(l[0]) ? (/^\+/.test(l[1]) ? "#62dda8" : /^-/.test(l[1]) ? "#ff8e9d" : "#fff") : "#ffffff";
      fit(x, font, 700, 46, l[1], W - 190 - 72 - Math.min(420, x.measureText(l[0]).width)); x.fillText(l[1], W - 72, y + 72); x.textAlign = "left";
    });
    x.fillStyle = "#7f8cb0"; x.font = font(500, 28); x.fillText("russthebus417.github.io/sports-projections-model", 72, H - 48);
    return c;
  }
  function fit(x, font, w, size, text, room) { do { x.font = font(w, size); size -= 2; } while (size > 22 && x.measureText(text).width > room); }
  function shareCard() {
    var m = g.modal;
    if (!m || !m.canvas) return;
    m.canvas.toBlob(function (blob) {
      var file = null;
      try { file = new File([blob], "russdex-week.png", { type: "image/png" }); } catch (e) {}
      if (file && navigator.canShare && navigator.canShare({ files: [file] })) { navigator.share({ files: [file] }).catch(function () {}); return; }
      var a = document.createElement("a"); a.href = URL.createObjectURL(blob); a.download = "russdex-week.png"; document.body.appendChild(a); a.click(); a.remove(); notify("Picture saved");
    }, "image/png");
  }

  // ----- Game chat: its own layer, so page refreshes never wipe what you're typing -----
  function openChat(id) {
    g.chat = { id: id, data: null, error: "", text: "", busy: false, sig: "" };
    drawChat(); kit.init().then(function () { loadChat(true); }).catch(function () { if (g.chat) { g.chat.error = "Chat can't load right now."; drawChat(); } });
  }
  function loadChat(first) {
    var c = g.chat;
    if (!c || !S.client) return Promise.resolve();
    return rpc("get_messages", { p_game_id: c.id }).then(function (d) {
      if (g.chat !== c) return;
      var fresh = !c.data; c.data = d; c.none = !d; c.error = "";
      if (fresh || first) drawChat(); else drawMessages();
    }).catch(function (e) { if (g.chat === c && !c.data) { c.error = e.code === "PGRST202" ? "Chat is being switched on. Check back soon." : e.message; drawChat(); } });
  }
  function drawChat() {
    var el = document.getElementById("gmChatOverlay"), c = g.chat;
    if (!c) { if (el) el.hidden = true; return; }
    el = kit.overlay("gmChatOverlay"); el.hidden = false; el.classList.add("under");
    var d = c.data, l = d && d.line, bits = [];
    if (l) { var fav = Number(l.pa) >= Number(l.ph); bits.push("Books: " + (fav ? d.away + " " + pct(l.pa) : d.home + " " + pct(l.ph))); if (l.ma != null && l.mh != null) { var rf = Number(l.ma) >= Number(l.mh); bits.push("Russdex: " + (rf ? d.away + " " + pct(l.ma) : d.home + " " + pct(l.mh))); } }
    if (d && d.crowd && Number(d.crowd.a) + Number(d.crowd.h)) bits.push("Pick'em: " + d.crowd.a + " " + d.away + ", " + d.crowd.h + " " + d.home);
    el.innerHTML = '<div class="comm-modal gm-chat"><div class="comm-modal-head"><h3>' + (d ? esc(d.away + " @ " + d.home) : "Game chat") + '</h3><button type="button" class="comm-close-btn" data-game-act="close-chat" aria-label="Close">✕</button></div>' +
      (bits.length ? '<p class="gm-chat-info">' + bits.map(function (b) { return "<span>" + esc(b) + "</span>"; }).join("") + "</p>" : "") +
      (c.error ? '<p class="comm-err">' + esc(c.error) + "</p>" : c.none ? '<p class="muted small">Chat opens on game day.</p>' : '<div class="gm-msgs" id="gmMsgs" aria-live="polite"></div>') +
      (d && !d.open ? '<p class="muted small">This chat is closed.</p>' : d && signedIn() ? '<form class="gm-say" data-game-form="chat"><input id="gmSay" type="text" maxlength="240" autocomplete="off" aria-label="Message" placeholder="Say something" value="' + esc(c.text) + '"><button type="submit" class="btn primary">Send</button></form>' :
        d ? '<p class="muted small">' + (S.session ? "Choose a username in Community to chat." : "Sign in to chat.") + "</p>" + (S.session ? "" : '<button type="button" class="btn primary" data-comm-act="google-signin">Continue with Google</button>') : "") + "</div>";
    c.sig = ""; drawMessages();
  }
  function drawMessages() {
    var box = document.getElementById("gmMsgs"), c = g.chat;
    if (!box || !c || !c.data) return;
    var list = c.data.messages, sig = list.map(function (m) { return m.id; }).join() + kit.canModerate() + (c.ask || "");
    if (sig === c.sig) return;
    var end = !c.sig || box.scrollHeight - box.scrollTop - box.clientHeight < 80;
    c.sig = sig;
    box.innerHTML = list.length ? list.map(function (m) {
      var own = m.user_id === me(), act = own || kit.canModerate() ? '<button type="button" data-game-act="' + (c.ask === m.id ? "del-msg" : "ask-msg") + '" data-id="' + esc(m.id) + '">' + (c.ask === m.id ? "Tap to confirm" : own ? "Delete" : "Remove") + "</button>" : "";
      if (!own && signedIn()) act += '<button type="button" data-comm-act="open-report" data-rtype="message" data-rid="' + esc(m.id) + '" data-rlabel="' + esc(m.username + ": " + m.body) + '">Report</button>';
      return '<div class="gm-msg' + (own ? " own" : "") + '">' + kit.avatar(m, "sm") + "<div><p><b>" + esc(m.username) + "</b>" + (m.badge ? kit.badgeIcon(m.badge, 3, 1, "sm") : "") + " <small>" + esc(kit.fmtRelTime(m.at)) + "</small></p><p>" + esc(m.body) + "</p>" + (act ? '<p class="gm-msg-acts">' + act + "</p>" : "") + "</div></div>";
    }).join("") : '<p class="muted small">No messages yet. Go first.</p>';
    if (end) box.scrollTop = box.scrollHeight;
  }
  function say() {
    var c = g.chat, input = document.getElementById("gmSay");
    if (!c || !input || c.busy || !input.value.trim()) return;
    var text = input.value; c.busy = true;
    rpc("post_message", { p_game_id: c.id, p_body: text }).then(function () { if (input.value === text) { input.value = ""; c.text = ""; } c.sig = ""; return loadChat(false); }).catch(function (e) { notify(e.message); }).then(function () { c.busy = false; });
  }

  // ----- Taps -----
  document.addEventListener("click", function (e) {
    var t = e.target && e.target.closest ? e.target.closest("[data-game-act]") : null;
    if (!t) return;
    var a = t.getAttribute("data-game-act"), id = t.getAttribute("data-id"), k = t.getAttribute("data-k") || "";
    if (a === "pick") pick(id, t.getAttribute("data-side"));
    else if (a === "streak") pickStreak(id, t.getAttribute("data-side"));
    else if (a === "form") { if (k && needAccount()) return; g.form = k; g.formErr = ""; redraw(); }
    else if (a === "create") {
      if (needAccount() || g.formBusy) return;
      g.formBusy = true; g.formErr = ""; redraw();
      rpc("create_group", { p_name: g.name, p_sport: g.sport, p_survivor: g.survivor }).then(function (d) { g.formBusy = false; g.form = ""; g.name = ""; openGroup(d.id); load(true); }).catch(function (x) { g.formBusy = false; g.formErr = x.message; redraw(); });
    }
    else if (a === "join") join(g.code);
    else if (a === "accept") join(g.invite.code);
    else if (a === "decline") { g.invite = null; remember(""); redraw(); }
    else if (a === "group") openGroup(id);
    else if (a === "back") { g.groupId = null; g.group = null; redraw(); load(true); }
    else if (a === "gtab") { g.tab = k; redraw(); }
    else if (a === "ask") { g.ask = k; redraw(); }
    else if (a === "share-invite") shareInvite();
    else if (a === "leave") { var gone = g.groupId; g.ask = ""; rpc("leave_group", { p_group: gone }).then(function () { g.groupId = null; g.group = null; notify("You left the group"); redraw(); return load(true); }).catch(function (x) { notify(x.message); redraw(); }); }
    else if (a === "kick") groupDo("leave_group", { p_group: g.groupId, p_user: id }, function () { notify("Removed"); });
    else if (a === "restart") groupDo("restart_survivor", { p_group: g.groupId }, function () { notify("New survivor pool started"); });
    else if (a === "rival") openRival(t.getAttribute("data-u"));
    else if (a === "recap") openRecap(t.getAttribute("data-u"), Number(t.getAttribute("data-back")) || 0);
    else if (a === "close") { g.modal = null; drawModal(); }
    else if (a === "share-card") shareCard();
    else if (a === "close-chat") { g.chat = null; drawChat(); }
    else if (a === "ask-msg" && g.chat) { g.chat.ask = id; drawMessages(); }
    else if (a === "del-msg" && g.chat) { g.chat.ask = ""; rpc("delete_message", { p_id: id }).then(function () { return loadChat(false); }).catch(function (x) { notify(x.message); }); }
  });
  document.addEventListener("input", function (e) {
    var t = e.target || {};
    if (t.id === "gmName") g.name = t.value; else if (t.id === "gmCode") g.code = t.value.toUpperCase(); else if (t.id === "gmSay" && g.chat) g.chat.text = t.value;
  });
  document.addEventListener("change", function (e) {
    var t = e.target || {};
    if (t.id === "gmSport") g.sport = t.value;
    else if (t.id === "gmSurvivor") g.survivor = !!t.checked;
    else if (t.id === "gmTeam" && t.value) { var v = t.value.split("|"); if (t.blur) t.blur(); groupDo("pick_survivor", { p_group: g.groupId, p_game_id: v[0], p_side: v[1] }, function () { notify(v[1] + " is your survivor pick"); }); }
  });
  document.addEventListener("submit", function (e) { if (e.target && e.target.getAttribute && e.target.getAttribute("data-game-form") === "chat") { e.preventDefault(); say(); } });
  if (typeof global.setInterval === "function") {
    global.setInterval(function () { if (!document.hidden && S.tab === "games" && !S.route && document.getElementById("communityRoot") && !typing()) load(true); }, 60000);
    global.setInterval(function () { if (!document.hidden && g.chat && !g.chat.error) loadChat(false); }, 8000);
  }

  function openRival(u) { if (!needAccount()) openModal("rival", { p_username: u }, "get_rivalry"); }
  function openRecap(u, back) { openModal("recap", { p_username: u, p_back: back }, "get_recap"); }
  global.RussdexGames = { html: html, load: load, invite: invite, openRival: openRival, openRecap: openRecap, openChat: openChat, _state: g };
})(typeof window !== "undefined" ? window : globalThis);
