// Free games inside Community: daily pick'em, one-a-day streak, private groups with survivor, rivalries, weekly recap, game chat.
// Loaded by community.js when needed. The database decides every result; this file only draws it.
(function (global) {
  "use strict";
  var kit = global.RussdexCommunity && global.RussdexCommunity._kit;
  if (!kit) return;
  var esc = kit.esc, S = kit.state, notify = kit.notify, oops = kit.humanizeError;
  var SPORTS = { all: "All sports", nfl: "NFL", ncaaf: "College football", nba: "NBA", ncaab: "College basketball", nhl: "NHL", mlb: "MLB" };
  var SHORT = { nfl: "NFL", ncaaf: "NCAAF", nba: "NBA", ncaab: "NCAAB", nhl: "NHL", mlb: "MLB" };
  var g = { hub: null, error: "", at: 0, busy: false, group: null, groupId: null, tab: "week", invite: null, form: "", formErr: "", formBusy: false, name: "", sport: "all", survivor: true, code: "", ask: "", modal: null, chat: null, saving: {}, page: "lobby", streak: null, streakErr: "", sboard: "month", doneOpen: false, rival: null, leaders: null, lgame: "all", lperiod: "week", leadErr: "" };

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
    if (g.page === "streak") jobs.push(rpc("get_streak").then(function (d) { g.streak = d; g.streakErr = ""; news(d); }).catch(function (e) { if (!g.streak) g.streakErr = e.code === "PGRST202" ? "Streak is being switched on. Check back soon." : e.message; }));
    if (g.page === "leaders") jobs.push(loadLeaders());
    if (g.page === "rivals" && signedIn()) jobs.push(rpc("get_rivalry", { p_username: "russdex" }).then(function (d) { g.rival = d; }));
    return Promise.all(jobs).catch(function (e) {
      if (!g.hub) g.error = e.code === "PGRST202" ? "The games are being switched on. Check back soon." : e.message;
    }).then(function () { g.busy = false; g.at = Date.now(); if (S.tab === "games" && !typing()) redraw(); });
  }
  // Say how a pick turned out the next time someone looks.
  function news(d) {
    var m = d.me;
    if (!m) return;
    var now = me() + ":" + m.w + "-" + m.l + ":" + m.best, was = null;
    try { was = localStorage.getItem("russdex-streak"); localStorage.setItem("russdex-streak", now); } catch (e) { return; }
    if (was && was !== now && was.split(":")[0] === me() && m.last.length) {
      var prior=was.split(":")[1].split("-").map(Number);
      if (Number(m.w)>prior[0] || Number(m.l)>prior[1]) notify(m.last[m.last.length - 1] === "won" ? "You got it. Streak is " + m.cur + "." : "That one missed. Back to zero.");
    }
  }
  function loadLeaders() {
    var a = g.lgame, b = g.lperiod;
    return rpc("get_game_leaders", { p_game: a, p_period: b }).then(function (d) { if (a === g.lgame && b === g.lperiod) { g.leaders = d; g.leadErr = ""; } })
      .catch(function (e) { if (a === g.lgame && b === g.lperiod) g.leadErr = e.code === "PGRST202" ? "The leaderboard is being switched on. Check back soon." : e.message; });
  }
  function loadGroup(id) {
    return rpc("get_group", { p_group: id }).then(function (d) { if (g.groupId === id) g.group = d; }).catch(function (e) { if (g.groupId === id) { notify(e.message); go("games/groups"); } });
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
      g.formBusy = false; g.form = ""; g.code = ""; g.invite = null; remember(""); notify("You're in"); openGroup(id);
    }).catch(function (e) { g.formBusy = false; g.formErr = e.message; redraw(); });
  }

  // ----- Pages: each game has its own address inside Community, so Back works and links can be shared -----
  function setPage(tab) {
    var m = /^games\/(?:g\/([0-9a-f-]{36})|(streak|pickem|groups|rivals|leaders))$/.exec(tab || ""), id = m && m[1] ? m[1] : null;
    g.page = m ? (id ? "group" : m[2]) : "lobby";
    if (id !== g.groupId) { g.groupId = id; g.group = null; g.tab = "week"; g.ask = ""; }
  }
  function go(tab) { var h = kit.host(); if (h.go) h.go(tab); else { setPage(tab); redraw(); load(true); } }
  function openGroup(id) { go("games/g/" + id); }

  // ----- Picks -----
  function game(id) { return ((g.hub || {}).games || []).filter(function (x) { return x.id === id; })[0]; }
  function pick(id, side) {
    var x = game(id);
    if (!x || needAccount() || g.saving[id]) return;
    var was = x.mine, next = was === side ? "" : side;
    g.saving[id] = true; x.mine = next || null; redraw();
    rpc("pick_game", { p_game_id: id, p_side: next }).catch(function (e) { x.mine = was; notify(e.message); }).then(function () { delete g.saving[id]; load(true); redraw(); });
  }
  function prop(id) { return ((g.streak || {}).props || []).filter(function (p) { return String(p.id) === String(id); })[0]; }
  function livePick() { var l = g.streak && g.streak.me && g.streak.me.live; return l ? prop(l.prop) || null : null; }
  function pickStreak(id, side) {
    var p = prop(id);
    if (!p || needAccount() || g.saving.streak) return;
    var me0 = g.streak.me, was = me0.live, undo = was && String(was.prop) === String(id) && was.side === side;
    g.saving.streak = true; me0.live = undo ? null : { prop: p.id, side: side }; redraw();
    rpc("pick_streak", { p_prop: p.id, p_side: undo ? "" : side }).then(function () { if (!undo) notify("You're on " + sideName(p, side)); }).catch(function (e) { me0.live = was; notify(e.message); })
      .then(function () { delete g.saving.streak; load(true); redraw(); });
  }

  // ----- Shared pieces -----
  function tint(sport, abbr) { var h = kit.host(), c = h.colors ? h.colors(sport, abbr) : null; return c && /^[0-9A-Fa-f]{6}$/.test(c[0]) ? "#" + c[0] : "#33507a"; }
  function logo(sport, abbr) { var h = kit.host(); return h.logo ? h.logo(sport, abbr) : mark(sport, abbr); }
  function num(n) { n = Number(n); return (n > 0 ? "+" : "") + n; }
  function sideName(p, k) {
    if (p.market === "total") return (k === "a" ? "Over " : "Under ") + Number(p.line);
    var t = k === "a" ? p.away : p.home;
    return p.market === "spread" ? t + " " + num(k === "a" ? p.line : -p.line) : t;
  }
  function question(p) {
    if (p.market === "moneyline") return "Who wins?";
    if (p.market === "spread") return "Who covers?";
    return "Over or under " + Number(p.line) + (p.sport === "nhl" || p.sport === "soccer" ? " goals?" : p.sport === "mlb" ? " runs?" : " points?");
  }
  function until(iso) {
    var m = Math.round((Date.parse(iso) - Date.now()) / 60000);
    return m < 1 ? "Starting" : m < 60 ? "Locks in " + m + "m" : m < 1440 ? "Locks in " + Math.floor(m / 60) + "h " + (m % 60 ? m % 60 + "m" : "") : dayClock(iso);
  }
  // One half of a matchup: team colors, a big logo, and what it's worth.
  function half(o) {
    return '<button type="button" class="gp-half ' + (o.cls || "") + (o.on ? " on" : o.other ? " off" : "") + (o.won ? " won" : o.lost ? " lost" : "") + '" style="--t:' + o.color + '" data-game-act="' + o.act + '" data-id="' + esc(o.id) + '" data-side="' + esc(o.side) + '" aria-pressed="' + !!o.on + '"' + (o.open ? "" : " disabled") + ">" +
      (o.rx ? '<span class="gp-rx">Russdex</span>' : "") + o.art + '<b>' + esc(o.title) + "</b><small>" + o.note + "</small>" + (o.on ? '<svg class="gp-tick" viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12.500l4.500 4.500L19 7"/></svg>' : "") + "</button>";
  }
  function crowdBar(c, l, r) {
    var n = c ? Number(c.a) + Number(c.h != null ? c.h : c.b) : 0;
    if (n < 2) return "";
    var a = Math.round(100 * c.a / n);
    return '<div class="gp-crowd"><span>' + a + "% " + esc(l) + '</span><i style="--a:' + a + '%"></i><span>' + (100 - a) + "% " + esc(r) + "</span></div>";
  }
  function hero(kind, back, title, inner, style) {
    return '<header class="gp-hero ' + kind + '"' + (style ? ' style="' + style + '"' : "") + ">" + ART[kind.split(" ")[0]] + '<button type="button" class="gp-back" data-game-act="go" data-k="' + back[0] + '">‹ ' + back[1] + "</button><h1>" + title + "</h1>" + inner + "</header>";
  }
  var ART = {
    streak: '<svg class="gp-art flame" viewBox="0 0 200 240" aria-hidden="true"><path class="f1" d="M104 6c10 44 62 66 62 134a66 66 0 0 1-132 0c0-30 14-50 30-64 0 20 8 30 20 34C78 74 88 40 104 6z"/><path class="f2" d="M104 82c6 28 34 40 34 76a38 38 0 0 1-76 0c0-18 8-30 18-38 1 12 6 17 13 19-2-22 3-40 11-57z"/><path class="f3" d="M101 146c3 14 16 20 16 37a17 17 0 0 1-34 0c0-9 4-14 9-18 1 5 3 7 6 8-1-10 0-18 3-27z"/></svg>',
    pickem: '<svg class="gp-art field" viewBox="0 0 400 200" preserveAspectRatio="none" aria-hidden="true"><path d="M40 0L0 200M90 0L66 200M140 0L132 200M200 0V200M260 0L268 200M310 0L334 200M360 0L400 200"/></svg>',
    groups: '<svg class="gp-art shield" viewBox="0 0 200 220" aria-hidden="true"><path d="M100 8l80 28v66c0 54-34 90-80 110C54 192 20 156 20 102V36z"/><path d="M100 38l54 19v46c0 37-22 62-54 78-32-16-54-41-54-78V57z"/></svg>',
    rivals: '<span class="gp-art split" aria-hidden="true"></span>',
    leaders: '<svg class="gp-art cup" viewBox="0 0 200 220" aria-hidden="true"><path class="c1" d="M52 14h96v62a48 48 0 0 1-96 0z"/><path class="c2" d="M52 30H20c0 40 14 58 40 64M148 30h32c0 40-14 58-40 64"/><path class="c1" d="M90 122h20v34H90zM62 156h76v18H62zM46 174h108v22H46z"/></svg>'
  };
  var HEAT = [[10, "Unstoppable", "h4"], [6, "On fire", "h3"], [3, "Hot", "h2"], [1, "Warming up", "h1"], [0, "Cold", "h0"]];
  function heat(n) { return HEAT.filter(function (h) { return Number(n) >= h[0]; })[0]; }

  var RK = global.RussdexRanking;
  function boardRanks(rows,key) {
    var ranks=Object.create(null), ranked=RK.rank(rows,key);
    ranked.rows.forEach(function(r,i) { ranks[r.rx?"rx":r.user_id]=ranked.ranks[i]; });
    return ranks;
  }
  function gameStat(label,value,note) { return '<div><small>' + esc(label) + '</small><strong>' + esc(value) + '</strong>' + (note ? '<small>' + esc(note) + '</small>' : '') + '</div>'; }
  function gameStats(items) { return '<div class="gp-game-stats">' + items.map(function(x) { return gameStat(x[0],x[1],x[2]); }).join("") + '</div>'; }
  function personalStanding(rows, mine, key, unit, rank) {
    if (!mine || !rows.length) return "";
    rows=RK.sort(rows,key);
    var leader=rows[0], model=rows.filter(function(r){return r.rx;})[0], gap=Math.max(0,Number(leader[key])-Number(mine[key]));
    var diff=model?Number(mine[key])-Number(model[key]):null;
    function tieNote(other, value) {
      if (!other || other === mine || Number(value) !== 0) return "";
      var c=RK.compare(mine,other,key);
      return c > 0 ? "Lower on win % or wins" : c < 0 ? "Higher on win % or wins" : "Tied";
    }
    return '<section class="gp-personal card"><h2>Your standing</h2>' + gameStats([["Rank",rank == null ? "—" : "#" + rank,rank == null ? "Full board needed" : ""],["Behind leader",gap,tieNote(leader,gap) ? unit+" · "+tieNote(leader,gap) : unit],["Vs Russdex",diff==null?"—":(diff>0?"+":"")+diff,tieNote(model,diff) ? unit+" · "+tieNote(model,diff) : unit]]) + '</section>';
  }
  function boardHtml(rows, empty, key, previous, partial) {
    key = key || "points";
    rows = RK.sort(rows,key);
    if (!rows.length || rows.every(function (r) { return !Number(r[key]) && !Number(r.w) && !Number(r.l); })) return '<p class="muted small">' + empty + "</p>";
    var rank = 0, prev = previous && boardRanks(previous,key);
    return '<ol class="gm-board">'  + rows.map(function (r, i) {
      if (i === 0 || RK.compare(rows[i-1],r,key) !== 0) { rank = i + 1; }
      var who = face(r, "sm") + "<b>" + (r.rx ? "Russdex" : esc(r.username) + (r.badge ? kit.badgeIcon(r.badge, 3, 1, "sm") : "")) + "</b>";
      var old=prev && previous.filter(function(p){return (p.rx && r.rx || !p.rx && !r.rx && r.user_id===p.user_id) && Number(p.w)+Number(p.l)>0;})[0];
      var change=old && Number(r.w)+Number(r.l)>0 ? prev[r.rx?"rx":r.user_id]-rank : null;
      return '<li class="' + (r.rx ? "rx" : r.user_id === me() ? "me" : "") + (rank === 1 ? " top" : "") + '"><i>' + (partial && i>=10 ? '–' : rank) + (change!=null ? '<small class="gp-rank-change ' + (change>0?"up":change<0?"down":"") + '" title="Position vs last week">' + (change>0?"↑"+change:change<0?"↓"+Math.abs(change):"—") + '</small>' : '') + "</i>" + (r.rx ? '<span class="gm-who">' + who + "</span>" : '<button type="button" class="gm-who" data-comm-act="filter-user" data-u="' + esc(r.username) + '">' + who + "</button>") +
        "<small>" + (r.w != null ? esc(r.w + "–" + r.l) : "") + "</small><strong>" + esc(r[key]) + "</strong></li>";
    }).join("") + "</ol>" + RK.note(rows);
  }
  function seg(act, list, now, label) { return '<div class="seg gm-seg" role="group" aria-label="' + label + '">' + list.map(function (x) { return '<button type="button" data-game-act="' + act + '" data-k="' + x[0] + '" aria-pressed="' + (now === x[0]) + '">' + x[1] + "</button>"; }).join("") + "</div>"; }
  function signIn(why) { return signedIn() ? "" : '<div class="gp-signin"><p>' + why + "</p>" + (S.session ? '<button type="button" class="btn primary" data-game-act="go" data-k="games">Choose a username</button>' : '<button type="button" class="btn primary" data-comm-act="google-signin">Continue with Google</button>') + "</div>"; }

  // ----- Lobby -----
  function lobby() {
    var inv = g.invite ? '<section class="card gm-card gm-invite"><h2>You\'re invited</h2><p><b>' + esc(g.invite.name) + "</b>, " + people(g.invite.members) + " so far. " + esc(SPORTS[g.invite.sport]) + ".</p>" + (g.formErr && !g.form ? '<p class="comm-err" role="alert">' + esc(g.formErr) + "</p>" : "") +
      (signedIn() ? "" : '<p class="muted small">' + (S.session ? "Choose a username above, then join." : "Sign in above, then join.") + "</p>") + '<div class="comm-acct-btns"><button type="button" class="btn primary" data-game-act="accept"' + (g.formBusy ? " disabled" : "") + '>Join</button><button type="button" class="btn" data-game-act="decline">No thanks</button></div></section>' : "";
    if (!g.hub) return inv + (g.error ? '<p class="err">' + esc(g.error) + "</p>" : '<p class="loading">Loading games…</p>');
    var h = g.hub, st = h.streak || {}, cur = st.me ? st.me.cur : 0, rxm = st.rx ? st.rx.month : 0, t = heat(cur), open = h.games.filter(function (x) { return x.open; }), left = open.filter(function (x) { return !x.mine; }).length, made = h.games.filter(function (x) { return x.mine; }).length;
    var mine = h.board.filter(function (r) { return r.user_id && r.user_id === me(); })[0], rx = h.board.filter(function (r) { return r.rx; })[0];
    var tile = function (k, cls, big, title, line, cta) { return '<button type="button" class="gp-tile ' + cls + '" data-game-act="go" data-k="games/' + k + '">' + ART[cls.split(" ")[0]] + (big !== "" ? '<strong>' + big + "</strong>" : "") + "<span><b>" + title + "</b><small>" + line + "</small></span><em>" + cta + "</em></button>"; };
    return inv + (signedIn() ? '<section class="card gp-lobby-summary"><div class="comm-section-head"><h2>This week</h2><button type="button" class="text-link small" data-game-act="recap" data-u="' + esc(S.profile.username) + '" data-back="0">Recap</button></div>' + gameStats([["Pick’em points",mine?mine.points:0],["Current streak",cur],["Groups",h.groups.length]]) + '</section>' : '') + '<div class="gp-lobby">' +
      tile("streak", "streak " + t[2], cur, "Streak", (st.live ? "Your pick is in. " : st.open ? n0(st.open, "question") + " open. " : "New questions in the morning. ") + "Russdex's best this month: " + rxm + ".", st.live ? "See your pick" : st.open ? "Make a pick" : "Open") +
      tile("pickem", "pickem", mine ? mine.points : 0, "Pick'em", (h.games.length ? (left ? left + " of " + h.games.length + " left to pick today. " : open.length ? "All picked today. " : made ? "Today's picks are locked. " : "") : "Today's games come out in the morning. ") + "Russdex has " + (rx ? rx.points : 0) + " this week.", left ? "Make picks" : "Open") +
      '<div class="gp-pair">' + tile("groups", "groups", "", "Groups", h.groups.length ? n0(h.groups.length, "group") : "Play with friends, run a survivor pool", h.groups.length ? "Open" : "Start one") + tile("rivals", "rivals", "", "Rivals", "You against Russdex or a friend", "Compare") + "</div>" +
      tile("leaders", "leaders", "", "Leaderboard", "Everyone in the community, and Russdex, across all the games.", "See who's on top") +
      (signedIn() ? '<section class="card gm-card gp-week"><div><h2>Your week</h2><p class="muted small">Picks, pick\'em and streak on one card to share.</p></div><div class="comm-acct-btns"><button type="button" class="btn" data-game-act="recap" data-u="' + esc(S.profile.username) + '" data-back="0">This week</button><button type="button" class="btn" data-game-act="recap" data-u="' + esc(S.profile.username) + '" data-back="1">Last week</button></div></section>' : "") +
      '<p class="muted small gm-foot">Free and just for fun. No money, no prizes.</p></div>';
  }
  function people(n) { return n + (Number(n) === 1 ? " person" : " people"); }

  // ----- Streak -----
  function propCard(p, locked) {
    var live = g.streak.me && g.streak.me.live, on = live && String(live.prop) === String(p.id) ? live.side : p.mine && p.result ? p.mine : null, canTap = p.open && !locked, tot = p.market === "total";
    var h = function (k) {
      var team = k === "a" ? p.away : p.home, done = p.status === "final";
      return half({ cls: tot ? (k === "a" ? "over" : "under") : "", on: on === k, other: !!on && on !== k, won: done && p.winner === k && on === k, lost: done && on === k && p.winner !== k, color: tot ? (k === "a" ? "#7c4dff" : "#0f86c9") : tint(p.sport, team), act: "streak", id: p.id, side: k, open: canTap, rx: p.rx === k,
        art: tot ? '<svg class="gp-arrow" viewBox="0 0 48 48" aria-hidden="true"><path d="' + (k === "a" ? "M24 40V9M10 23L24 9l14 14" : "M24 8v31M10 25l14 14 14-14") + '"/></svg>' : logo(p.sport, team), title: tot ? (k === "a" ? "Over" : "Under") : team + (p.market === "spread" ? " " + num(k === "a" ? p.line : -p.line) : ""), note: "Books " + (k === "a" ? Math.round(100 * p.pa) : 100 - Math.round(100 * p.pa)) + "%" });
    };
    var state = p.status === "void" ? "No result" : p.status === "final" ? (p.result === "won" ? "You won" : p.result === "lost" ? "You lost" : "Final") : p.live ? "Live" : p.open ? until(p.start) : "Started";
    return '<article class="gp-q' + (on && !p.result ? " mine" : "") + '"><div class="gp-qtop"><span>' + esc(SHORT[p.sport] || "Soccer") + "</span><b" + (p.live ? ' class="live"' : "") + ">" + state + "</b></div><h3>" + question(p) + "</h3>" + '<button type="button" class="gp-game" data-comm-act="open-game" data-gid="' + esc(p.game) + '">' + (tot ? mark(p.sport, p.away) : "") + "<span>" + esc(p.away + " @ " + p.home) + "</span>" + (tot ? mark(p.sport, p.home) : "") + "</button>" +
      '<div class="gp-duel">' + h("a") + '<i aria-hidden="true">' + (tot ? "or" : "vs") + "</i>" + h("b") + "</div>" + crowdBar(p.crowd, tot ? "over" : p.away, tot ? "under" : p.home) + "</article>";
  }
  // Consecutive wins needed to rank strictly above Russdex, including the tiebreaker.
  function winsToPass(m, rx) {
    var target = Number(rx.month) || 0;
    var p = { month: Number(m.month) || 0, w: Number(m.w) || 0, l: Number(m.l) || 0 };
    var other = { month: target, w: Number(rx.w) || 0, l: Number(rx.l) || 0 };
    if (p.month > 0 && RK.compare(p, other, "month") < 0) return 0;
    var run = Math.min(Number(m.cur) || 0, p.month, p.w);
    for (var k = 1; k <= target + 1; k++) {
      run++; p.w++; p.month = Math.max(p.month, run);
      if (RK.compare(p, other, "month") < 0) return k;
    }
    return target + 1;
  }
  function beatText(d, m, rx) {
    var month = esc(d.month);
    if (Number(m.month) === 0 && Number(rx.month) === 0) return "Longest run in " + month + " wins. Nobody's on the board yet.";
    var same = Number(m.month) === Number(rx.month);
    var k = winsToPass(m, rx);
    if (k === 0) return "You're ahead of Russdex in " + month + (same ? " on the win % or wins tiebreaker." : ".");
    if (same && RK.compare({month:m.month,w:m.w,l:m.l},{month:rx.month,w:rx.w,l:rx.l},"month") === 0) return "You're level with Russdex in " + month + ".";
    if (same) return "Russdex ranks ahead of you in " + month + " on the win % or wins tiebreaker. You need " + k + " more " + (k === 1 ? "win" : "wins") + " in a row to pass it.";
    return "Russdex's best run in " + month + " is " + rx.month + ". You need " + k + " more" + ((Number(m.cur) || 0) < Number(m.month) ? (k === 1 ? " win in a row" : " wins in a row") : "") + " to pass it.";
  }
  function streakPage() {
    var d = g.streak, back = ["games", "Games"];
    if (!d) return hero("streak h0", back, "Streak", g.streakErr ? '<p class="gp-line">' + esc(g.streakErr) + "</p>" : '<p class="gp-line">Loading…</p>');
    var m = d.me || { cur: 0, month: 0, w: 0, l: 0, last: [], live: null }, t = heat(m.cur), rx = d.rx, lp = livePick(), locked = !!lp && !lp.open;
    var html = hero("streak " + t[2], back, "Streak", '<div class="gp-num"><strong>' + m.cur + "</strong><span>" + (signedIn() ? t[1] : "Start yours") + "</span></div>" +
      (m.last.length ? '<ol class="gp-last" aria-label="Last picks, newest on the right">' + m.last.slice(-8).map(function (r) { return '<li class="' + (r === "won" ? "w" : "l") + '">' + (r === "won" ? "W" : "L") + "</li>"; }).join("") + "</ol>" : '<p class="gp-line">Pick one winner at a time. Every right answer adds one, a miss sends you back to zero.</p>'));
    if (signedIn()) {
      var next = [3,6,10].filter(function(n) {return n>Number(m.cur);})[0];
      html += '<section class="card gp-progress-card"><h2>Your streak record</h2>' + gameStats([["All-time best",m.best || 0],["Best this month",m.month || 0],["This month",Number(m.w || 0) + "–" + Number(m.l || 0)]]) +
        (next ? '<div class="gp-milestone"><span><b>' + esc(heat(next)[1]) + '</b><small>' + m.cur + ' of ' + next + ' consecutive wins</small></span><span class="comm-prog" role="progressbar" aria-label="Next streak milestone" aria-valuemin="0" aria-valuemax="' + next + '" aria-valuenow="' + m.cur + '"><i style="width:' + Math.round(100 * Number(m.cur)/next) + '%"></i></span></div>' : '<p class="muted small">You reached the highest streak tier.</p>') + '</section>';
    }
    var max = Math.max(Number(m.month), Number(rx.month), 1);
    html += '<section class="gp-beat"><h2>Beat Russdex</h2><p>' + beatText(d, m, rx) + "</p>" +
      '<div class="gp-bars"><div><span>You</span><i style="--w:' + (100 * m.month / max) + '%"></i><b>' + m.month + '</b></div><div class="rx"><span>Russdex</span><i style="--w:' + (100 * rx.month / max) + '%"></i><b>' + rx.month + "</b></div></div></section>";
    html += signIn("Look around all you like. Sign in to start a streak.");
    if (lp) html += '<section class="gp-sec"><h2>' + (locked ? "Your pick is in play" : "Your pick") + '</h2><p class="muted small">' + (locked ? "You can pick again as soon as it's final." : "Change it any time before it starts.") + "</p>" + propCard(lp, locked) + "</section>";
    var open = d.props.filter(function (p) { return p.open && p !== lp; }), done = d.props.filter(function (p) { return !p.open && p !== lp; });
    html += '<section class="gp-sec"><h2>' + (lp ? "Coming up" : "Today's board") + "</h2>" + (open.length ? (locked ? '<p class="muted small">Locked until your pick finishes.</p>' : lp ? '<p class="muted small">Tap a side to switch to it.</p>' : "") + open.map(function (p) { return propCard(p, locked); }).join("") : '<p class="muted small">Nothing left to pick today. New questions come out each morning.</p>') + "</section>";
    if (done.length) html += '<details class="gp-sec gp-done"' + (g.doneOpen ? " open" : "") + '><summary data-game-act="done">Earlier today (' + done.length + ")</summary>" + done.map(function (p) { return propCard(p, true); }).join("") + "</details>";
    html += '<section class="card gm-card"><h2>' + esc(d.month) + " leaders</h2>" + seg("sboard", [["month", "Longest run"], ["cur", "Right now"], ["wins", "Most wins"]], g.sboard, "Leaderboard") + boardHtml(d.boards[g.sboard], "No one's on this board yet.", "n") + "</section>";
    return html + '<p class="muted small gm-foot">Russdex plays by the same rules, one pick at a time.</p>';
  }

  // ----- Pick'em -----
  function pickemRow(x) {
    var h = function (k) {
      var side = k === "a" ? x.away : x.home, done = x.status === "final";
      return half({ cls: "slim" + (done && x.winner === side ? " winner" : ""), on: x.mine === side, other: !!x.mine && x.mine !== side, won: done && x.mine === side && x.winner === side, lost: done && x.mine === side && x.winner !== side, color: tint(x.sport, side), act: "pick", id: x.id, side: side, open: x.open, rx: x.rx === side, art: logo(x.sport, side), title: side, note: "<em>" + (k === "a" ? x.pts_a : x.pts_h) + "</em> pts" });
    };
    var state = x.status === "void" ? "No result" : x.status === "final" ? (x.mine ? (x.mine === x.winner ? "Right, +" + (x.mine === x.away ? x.pts_a : x.pts_h) : "Missed") : "Final") : x.live ? "Live" : x.open ? clock(x.start) : "Started";
    return '<article class="gp-q slim"><div class="gp-qtop"><span>' + esc(SHORT[x.sport] || x.sport) + "</span><b" + (x.live ? ' class="live"' : /^Right/.test(state) ? ' class="up"' : "") + ">" + esc(state) + '</b></div><div class="gp-duel">' + h("a") + '<i aria-hidden="true">@</i>' + h("h") + "</div>" + crowdBar(x.crowd, x.away, x.home) + "</article>";
  }
  function pickemPage() {
    var h = g.hub, back = ["games", "Games"];
    if (!h) return hero("pickem", back, "Pick'em", '<p class="gp-line">' + (esc(g.error) || "Loading…") + "</p>");
    var ordered = RK.sort(h.board,"points"), mine = ordered.filter(function (r) { return r.user_id && r.user_id === me(); })[0], humans = ordered.filter(function (r) { return !r.rx; }), rank = mine && (humans.length === Number(h.players) || ordered.indexOf(mine) < 10) ? boardRanks(humans,"points")[mine.user_id] : null, made = h.games.filter(function (x) { return x.mine; }).length, open = h.games.filter(function (x) { return x.open; });
    var groups = [["To pick", open.filter(function (x) { return !x.mine; })], ["Picked", open.filter(function (x) { return x.mine; })], ["In progress / locked", h.games.filter(function (x) { return !x.open && x.status !== "final" && x.status !== "void"; })], ["Results", h.games.filter(function (x) { return x.status === "final" || x.status === "void"; })]];
    var today = h.games.filter(function(x) { return !!x.mine; }), won = today.filter(function(x){return x.status==="final" && x.mine===x.winner;}), lost=today.filter(function(x){return x.status==="final" && x.winner && x.mine!==x.winner;}), pending=today.filter(function(x){return x.status!=="final" && x.status!=="void";}), voids=today.filter(function(x){return x.status==="void";});
    var pts=won.reduce(function(n,x){return n+Number(x.mine===x.away?x.pts_a:x.pts_h);},0);
    var roundCard=signedIn()? '<section class="card gp-progress-card"><h2>Today’s scorecard</h2>' + gameStats([["Right / wrong",won.length+"–"+lost.length],["Points earned",pts],["Awaiting result",pending.length]]) + (voids.length?'<p class="muted small">'+voids.length+' without a result.</p>':'') +
      (today.length>0 && won.length===today.length && made===h.games.length && !open.length?'<p class="gp-perfect">Perfect board · every pick was right</p>':'') + '</section>':"";
    return hero("pickem", back, "Pick'em", '<div class="gp-num"><strong>' + (mine ? mine.points : 0) + "</strong><span>points this week" + (rank != null && h.players > 1 ? "<br>" + nth(rank) + " of " + h.players : "") + "</span></div>" + (h.games.length ? '<div class="gp-prog" role="img" aria-label="' + made + " of " + h.games.length + ' picked today">' + h.games.map(function (x) { return '<i class="' + (x.status === "final" && x.mine ? (x.mine === x.winner ? "w" : x.winner ? "l" : "void") : x.status === "void" ? "void" : x.mine ? "on" : "") + '"></i>'; }).join("") + '</div><p class="gp-line">' + made + " of " + h.games.length + " picked today</p>" : "")) +
      signIn("Sign in to make your picks. It's free.") + roundCard + '<p class="muted small gp-how">Points come from the books\' average odds: favorites pay less, underdogs pay more. Everyone gets the same games.</p>' +
      (h.games.length ? groups.map(function (s) { return s[1].length ? '<section class="gp-sec"><h2>' + s[0] + "</h2>" + '<div class="gp-grid">' + s[1].map(pickemRow).join("") + "</div></section>" : ""; }).join("") : '<p class="muted">Today\'s games come out in the morning, once the books post them.</p>') +
      '<section class="card gm-card"><h2>This week</h2>' + boardHtml(h.board, "Points show up after today's games end.","points",null,humans.length<Number(h.players)) + '<p class="muted small">Weeks run Tuesday to Monday.' + (humans.length<Number(h.players) ? ' <button type="button" class="text-link small" data-game-act="go" data-k="games/leaders">Full standings</button>' : '') + '</p></section>';
  }

  // ----- Leaderboard: the whole community across the games -----
  function rankedLeaders(d) {
    var ranked = RK.rank(d.rows,"n");
    return Object.assign({},d,{rows:ranked.rows.map(function (r,i) {
      // Only the server can rank a player below the returned top 50.
      var pos = r.pos != null && (d.tiebreak || Number(r.pos) > 50) ? Number(r.pos) : ranked.ranks[i];
      return Object.assign({},r,{pos:pos});
    })});
  }
  function leadersPage() {
    var d = g.leaders, unit = g.lgame === "streak" ? "longest run" : "points", when = { week: "this week", month: "this month", all: "all time" }[g.lperiod];
    var html = hero("leaders", ["games", "Games"], "Leaderboard", '<p class="gp-line">Everyone in the community, plus Russdex.</p>') +
      '<div class="gp-filters">' + seg("lgame", [["all", "All games"], ["pickem", "Pick\'em"], ["streak", "Streak"]], g.lgame, "Game") + seg("lperiod", [["week", "This week"], ["month", "This month"], ["all", "All time"]], g.lperiod, "Period") + "</div>";
    if (!d) return html + (g.leadErr ? '<p class="err">' + esc(g.leadErr) + "</p>" : '<p class="loading">Loading…</p>');
    if (!d.rows.length) return html + '<section class="card gm-card"><p>No results ' + when + ' yet.</p><p class="muted small">Make your picks now and you could be first on the board.</p><div class="comm-acct-btns"><button type="button" class="btn primary" data-game-act="go" data-k="games/pickem">Play Pick\'em</button><button type="button" class="btn" data-game-act="go" data-k="games/streak">Play Streak</button></div></section>';
    d = rankedLeaders(d);
    var top = d.rows.filter(function (r) { return Number(r.pos) <= 3; }).slice(0, 3), order = top.length === 3 ? [1, 0, 2] : top.length === 2 ? [1, 0] : [0], mine = d.rows.filter(function (r) { return r.user_id && r.user_id === me(); })[0];
    if (mine) html += personalStanding(d.rows,mine,"n",g.lgame==="streak"?"wins":"points",mine.pos);
    var who = function (r) { return r.rx ? "Russdex" : esc(r.username); }, tap = function (r, cls, inner) { return r.rx ? '<span class="' + cls + '">' + inner + "</span>" : '<button type="button" class="' + cls + '" data-comm-act="filter-user" data-u="' + esc(r.username) + '">' + inner + "</button>"; };
    html += '<div class="gp-podium" aria-label="Top three, ' + unit + '">' + order.map(function (i) { var r = top[i]; return tap(r, "p" + r.pos + (r.rx ? " rx" : r === mine ? " me" : ""), face(r, "lg") + "<b>" + who(r) + "</b><i><strong>" + esc(r.n) + "</strong><small>" + nth(Number(r.pos)) + "</small></i>"); }).join("") + "</div>";
    var rest = d.rows.filter(function (r) { return top.indexOf(r) < 0; });
    if (rest.length) html += '<section class="card gm-card"><ol class="gm-board">' + rest.map(function (r) { return '<li class="' + (r.rx ? "rx" : r === mine ? "me" : "") + '"><i>' + r.pos + "</i>" + tap(r, "gm-who", face(r, "sm") + "<b>" + who(r) + (r.badge ? kit.badgeIcon(r.badge, 3, 1, "sm") : "") + "</b>") + "<small>" + esc(r.w + "–" + r.l) + "</small><strong>" + esc(r.n) + "</strong></li>"; }).join("") + "</ol></section>";
    html += '<p class="muted small gp-how">' + (g.lgame === "all" ? "Pick\'em points plus 20 for each Streak win, the same as an even Pick\'em game." : g.lgame === "pickem" ? "Ranked by Pick\'em points. Underdogs are worth more." : "Ranked by longest run of wins " + (g.lperiod === "all" ? "ever" : when) + ".") + (d.rows.some(RK.hasRecord) ? " Ties go to the higher win %, then more wins." : "") + "</p>";
    var rate = function (x) { var n = Number(x.w) + Number(x.l); return n ? 100 * x.w / n : null; }, rows = [["You", d.me, "you"], ["Community", d.others, "all"], ["Russdex", d.rx, "rx"]], a = rate(d.me), b = rate(d.others);
    html += '<section class="gp-beat"><h2>You vs the community</h2><p>' + (a === null ? (signedIn() ? "Your bar shows up after your first result " + when + "." : "Sign in and play to see how you compare.") : b === null ? "You're the only one with results " + when + ". Invite some competition." : Math.abs(a - b) < 0.5 ? "You're picking at the same rate as everyone else." : "You're right " + a.toFixed(0) + "% of the time. Everyone else is at " + b.toFixed(0) + "%.") + "</p>" +
      '<div class="gp-bars">' + rows.map(function (r) { var v = rate(r[1]); return '<div class="' + r[2] + '"><span>' + r[0] + '</span><i style="--w:' + (v || 0).toFixed(0) + '%"></i><b>' + (v === null ? "–" : v.toFixed(0) + "%") + "</b></div>"; }).join("") + '</div><p class="muted small">Share of answers right ' + when + (Number(d.others.people) ? ", from " + people(d.others.people) + (a === null ? "" : " besides you") : "") + ".</p></section>";
    return html + signIn("Sign in to get on the board.");
  }

  // ----- Groups -----
  function groupsPage() {
    var h = g.hub, html = hero("groups", ["games", "Games"], "Groups", '<p class="gp-line">Your own standings in Pick\'em and Streak, plus a survivor pool. Invite up to 50 people.</p>');
    if (!signedIn()) return html + signIn("Sign in to start a group or join one.");
    if (!h) return html + '<p class="loading">Loading…</p>';
    if (h.groups.length) html += '<div class="gp-list">' + h.groups.map(function (x) { return '<button type="button" class="gp-group" data-game-act="group" data-id="' + esc(x.id) + '"><span class="gp-crest" aria-hidden="true">' + esc(x.name.slice(0, 1).toUpperCase()) + "</span><span><b>" + esc(x.name) + "</b><small>" + esc(SPORTS[x.sport]) + ", " + people(x.members) + (x.survivor ? ", survivor on" : "") + "</small></span><em>Open</em></button>"; }).join("") + "</div>";
    html += '<section class="card gm-card">';
    if (g.form === "new") {
      html += '<h2>New group</h2><div class="gm-form"><label for="gmName">Group name</label><input id="gmName" type="text" maxlength="30" autocomplete="off" value="' + esc(g.name) + '"><label for="gmSport">Pick\'em games</label><select id="gmSport">' + Object.keys(SPORTS).map(function (k) { return '<option value="' + k + '"' + (k === g.sport ? " selected" : "") + ">" + SPORTS[k] + "</option>"; }).join("") + "</select>" +
        '<label class="gm-check"><input type="checkbox" id="gmSurvivor"' + (g.survivor ? " checked" : "") + "><span>Add a survivor pool</span></label>" + (g.formErr ? '<p class="comm-err" role="alert">' + esc(g.formErr) + "</p>" : "") +
        '<div class="comm-acct-btns"><button type="button" class="btn primary" data-game-act="create"' + (g.formBusy ? " disabled" : "") + ">" + (g.formBusy ? "Creating…" : "Create group") + '</button><button type="button" class="btn" data-game-act="form" data-k="">Cancel</button></div></div>';
    } else if (g.form === "join") {
      html += '<h2>Join a group</h2><div class="gm-form"><label for="gmCode">Invite code</label><input id="gmCode" type="text" maxlength="8" autocapitalize="characters" autocomplete="off" value="' + esc(g.code) + '">' + (g.formErr ? '<p class="comm-err" role="alert">' + esc(g.formErr) + "</p>" : "") +
        '<div class="comm-acct-btns"><button type="button" class="btn primary" data-game-act="join"' + (g.formBusy ? " disabled" : "") + '>Join group</button><button type="button" class="btn" data-game-act="form" data-k="">Cancel</button></div></div>';
    } else html += '<div class="comm-acct-btns"><button type="button" class="btn primary" data-game-act="form" data-k="new">Start a group</button><button type="button" class="btn" data-game-act="form" data-k="join">Join with a code</button></div>';
    return html + "</section>";
  }

  // ----- Rivals -----
  function rivalsPage() {
    var html = hero("rivals", ["games", "Games"], "Rivals", '<div class="gp-faceoff"><div>' + (signedIn() ? kit.avatar(S.profile, "lg") : '<span class="comm-avatar lg" style="--h:210">?</span>') + "<b>You</b></div><strong>VS</strong><div>" + rxFace("lg") + "<b>Russdex</b></div></div>");
    if (!signedIn()) return html + signIn("Sign in to go head to head.");
    html += '<section class="card gm-card"><h2>You against Russdex</h2>' + (g.rival ? rivalHtml(g.rival, true) : '<p class="loading">Loading…</p>') + "</section>";
    var list = (g.hub || {}).rivals || [];
    return html + '<section class="gp-sec"><h2>People you follow</h2>' + (list.length ? '<div class="gp-list">' + list.map(function (p) { return '<button type="button" class="gp-group" data-game-act="rival" data-u="' + esc(p.username) + '">' + kit.avatar(p) + "<span><b>" + esc(p.username) + "</b></span><em>Compare</em></button>"; }).join("") + "</div>" : '<p class="muted small">Follow someone in Community and they show up here.</p>') + "</section>";
  }

  function html() {
    return g.page === "streak" ? streakPage() : g.page === "pickem" ? pickemPage() : g.page === "groups" ? groupsPage() : g.page === "rivals" ? rivalsPage() : g.page === "leaders" ? leadersPage() : g.page === "group" ? groupHtml() : lobby();
  }

  // ----- One group -----
  function groupHtml() {
    var d = g.group;
    if (!d) return hero("groups", ["games/groups", "Groups"], "Group", '<p class="gp-line">Loading…</p>');
    var own = d.owner === me(), tabs = { week: d.board, last: d.last, all: d.all }, humans = d.all.filter(function (r) { return !r.rx; });
    var weekRows=RK.sort(d.board || [],"points"), weekMine=weekRows.filter(function(r){return r.user_id===me() && !r.rx;})[0], lastChamp=RK.sort(d.last || [],"points").filter(function(r){return Number(r.w)+Number(r.l)>0;})[0];
    var html = hero("groups", ["games/groups", "Groups"], esc(d.name), '<div class="gp-faces">' + humans.slice(0, 7).map(function (r) { return kit.avatar(r, "sm"); }).join("") + rxFace("sm") + "<span>" + people(humans.length) + ' and Russdex</span></div><div class="gm-code"><span>Code <b>' + esc(d.code) + '</b></span><button type="button" class="btn primary comm-sm-btn" data-game-act="share-invite">Invite friends</button></div>') +
      (weekMine && Number(weekMine.w)+Number(weekMine.l)>0 ? personalStanding(weekRows,weekMine,"points","points",boardRanks(weekRows,"points")[weekMine.user_id]) : "") +
      (lastChamp ? '<section class="gp-last-champ card"><div class="comm-section-head"><h2>Last week’s leader</h2><span class="muted small">' + esc(lastChamp.points) + ' pts</span></div><p>' + face(lastChamp,"sm") + '<b>' + (lastChamp.rx ? "Russdex" : esc(lastChamp.username)) + '</b></p></section>' : "") +
      (d.survivor ? survivorCard(d, own) : own ? '<section class="card gm-card"><h2>Survivor</h2><p class="muted small">Pick one team a week to win. Lose and you\'re out. No using a team twice.</p><button type="button" class="btn" data-game-act="restart">Start a survivor pool</button></section>' : "") +
      '<section class="card gm-card"><h2>Pick\'em</h2><p class="muted small">' + esc(SPORTS[d.sport]) + '. <button type="button" class="text-link small" data-game-act="go" data-k="games/pickem">Make today\'s picks</button></p>' + seg("gtab", [["week", "This week"], ["last", "Last week"], ["all", "All time"]], g.tab, "Standings") + boardHtml(tabs[g.tab], "No results yet.","points",g.tab==="week"?d.last:null) + "</section>" +
      '<section class="card gm-card"><h2>Streak</h2><p class="muted small">Longest run this month. <button type="button" class="text-link small" data-game-act="go" data-k="games/streak">Make a pick</button></p>' + boardHtml((d.streaks || []).map(function (r) { return Object.assign({ n: r.month }, r); }), "No streaks yet this month.", "n") + "</section>";
    var others = own ? humans.filter(function (r) { return r.user_id !== me(); }) : [];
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
    html += gameStats([["Still in",alive.length],["Eliminated",pool.length-alive.length],["Eligible entries",pool.length]]) +
      (pool.length ? '<div class="gp-survivor-meter"><span class="comm-prog" role="progressbar" aria-label="Eligible entries still in" aria-valuemin="0" aria-valuemax="' + pool.length + '" aria-valuenow="' + alive.length + '"><i style="width:' + Math.round(100*alive.length/pool.length) + '%"></i></span></div>' : "");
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
      return '<li class="' + (p.out ? "out" : "") + '"><span class="gm-who">' + face(p, "sm") + "<b>" + (p.rx ? "Russdex" : esc(p.username)) + "</b></span><span class=\"gm-chips\">" + p.picks.map(function (k) { return '<i class="' + (k.result || "") + '">' + (k.side ? esc(k.side) : "Picked") + "</i>"; }).join("") + "</span><small>" + (p.out ? "Out" : "Still in") + "</small></li>";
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
    share({ title: d.name, text: "Join my group " + d.name + " on Degenerate Sports Club", url: url });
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
  function rivalHtml(d, plain) {
    var who = d.rx ? "Russdex" : d.username, s = d.same, won = d.weeks.filter(function (w) { return Number(w.me) > Number(w.them); }).length, lost = d.weeks.filter(function (w) { return Number(w.me) < Number(w.them); }).length;
    var html = plain ? (d.weeks.length ? "<p>Weeks won: <b>you " + won + "</b>, " + esc(who) + " " + lost + ".</p>" : "") : '<div class="gm-vs"><div>' + kit.avatar(S.profile) + "<b>You</b><strong>" + won + "</strong></div><span>weeks won</span><div>" + face(d) + "<b>" + esc(who) + "</b><strong>" + lost + "</strong></div></div>";
    if (!Number(s.n) && !d.weeks.length) return html + '<p class="muted small">Nothing to compare yet. Make your pick\'em picks and check back after the games.</p>';
    if (Number(s.n)) html += "<p>On the " + n0(s.n, "pick'em game") + " you both picked: <b>you " + s.me + "</b>, " + esc(who) + " " + s.them + " points.</p>" + (Number(s.differ) ? "<p>You disagreed " + n0(s.differ, "time") + ". You were right " + s.differ_me + ", " + esc(who) + " " + s.differ_them + ".</p>" : '<p class="muted small">You haven\'t disagreed on one yet.</p>');
    if (d.weeks.length) html += '<div class="gp-rival-summary">' + gameStats([["Weeks won",won],["Weeks lost",lost],["Tied weeks",d.weeks.length-won-lost]]) + '</div><table class="data comm-split"><thead><tr><th>Week of</th><th>You</th><th>' + esc(who) + "</th></tr></thead><tbody>" + d.weeks.map(function (w) { return '<tr><th scope="row">' + esc(weekName(w.week)) + "</th><td>" + w.me + "</td><td>" + w.them + "</td></tr>"; }).join("") + "</tbody></table>";
    if (d.posted && Number(d.posted.n)) html += '<p class="muted small">On posted picks where you took opposite sides, you won ' + d.posted.me + " and " + esc(who) + " won " + d.posted.them + ".</p>";
    if (!d.rx && global.RussdexCompete) html += global.RussdexCompete.rivalButton(d);      // head-to-head duel challenge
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
    x.textBaseline = "alphabetic"; x.fillStyle = "#62c8ff"; x.font = font(800, 40); x.fillText("Degenerate Sports Club", 72, 104);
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
      rpc("create_group", { p_name: g.name, p_sport: g.sport, p_survivor: g.survivor }).then(function (d) { g.formBusy = false; g.form = ""; g.name = ""; openGroup(d.id); }).catch(function (x) { g.formBusy = false; g.formErr = x.message; redraw(); });
    }
    else if (a === "join") join(g.code);
    else if (a === "accept") join(g.invite.code);
    else if (a === "decline") { g.invite = null; remember(""); redraw(); }
    else if (a === "group") openGroup(id);
    else if (a === "go") go(k);
    else if (a === "sboard") { g.sboard = k; redraw(); }
    else if (a === "lgame" || a === "lperiod") { g[a] = k; g.leaders = null; g.leadErr = ""; redraw(); loadLeaders().then(redraw); }
    else if (a === "done") g.doneOpen = !g.doneOpen;
    else if (a === "gtab") { g.tab = k; redraw(); }
    else if (a === "ask") { g.ask = k; redraw(); }
    else if (a === "share-invite") shareInvite();
    else if (a === "leave") { var gone = g.groupId; g.ask = ""; rpc("leave_group", { p_group: gone }).then(function () { notify("You left the group"); go("games/groups"); }).catch(function (x) { notify(x.message); redraw(); }); }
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
  global.RussdexGames = { html: html, setPage: setPage, page: function () { return g.page === "lobby" ? "" : g.page; }, load: load, invite: invite, openRival: openRival, openRecap: openRecap, openChat: openChat, _state: g };
})(typeof window !== "undefined" ? window : globalThis);
