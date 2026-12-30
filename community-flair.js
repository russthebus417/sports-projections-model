// Community flair: hot streak flames and shareable brag cards.
// Loaded by community.js. It only adds small decorations after the community draws itself,
// so the feed, profiles and games keep working if this file doesn't load.
(function (global) {
  "use strict";

  var kit = global.RussdexCommunity && global.RussdexCommunity._kit;
  if (!kit || typeof document === "undefined") return;
  var S = kit.state, esc = kit.esc, notify = kit.notify;
  var STREAK_MIN = 3;
  var streaks = {};          // user_id -> current win run (only runs of 3 or more)
  var asked = {};            // user_id -> true once looked up
  var missing = false;       // the database update isn't there yet
  var timer = null, busy = false;

  function version() {
    var own = document.querySelector('script[src*="community.js"]'), v = own && /\?v=[a-z0-9-]+/.exec(own.getAttribute("src") || "");
    return v ? v[0] : "";
  }
  function loadCss() {
    if (document.querySelector('link[href*="community-flair.css"]')) return;
    var l = document.createElement("link");
    l.rel = "stylesheet"; l.href = "./community-flair.css" + version();
    var host = document.head || document.body; if (host && host.appendChild) host.appendChild(l);
  }

  // ----- Hot streaks -----
  function streakOf(uid) { var n = Number(streaks[uid]); return n >= STREAK_MIN ? n : 0; }

  function flameHtml(n) {
    n = Number(n) || 0;
    if (n < STREAK_MIN) return "";
    var label = n + " wins in a row";
    return '<span class="flair-flame' + (n >= 5 ? " hot" : "") + '" role="img" aria-label="' + esc(label) + '" title="' + esc(label) + '">' +
      '<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="#ffb347" d="M12.4 2c.6 3.4 3.2 4.9 4.6 7.2.8 1.3 1.2 2.6 1.2 4A6.2 6.2 0 0 1 12 19.4a6.2 6.2 0 0 1-6.2-6.2c0-2.3 1-3.9 2.3-5.4.2 1.6.9 2.6 1.9 3.1C9.6 7.6 10.4 4.6 12.4 2z"/>' +
      '<path fill="#fff1b8" d="M12 10.2c.4 1.6 2.2 2.3 2.2 4.2A2.2 2.2 0 0 1 12 16.6a2.2 2.2 0 0 1-2.2-2.2c0-1.6 1.4-2.3 2.2-4.2z"/></svg><b>' + n + "</b></span>";
  }

  function demoStreaks() {
    var d = S.demoData;
    if (!d) return;
    streaks = {};
    var map = d.streaks || {};
    Object.keys(map).forEach(function (k) { streaks[k] = Number(map[k]) || 0; });
  }

  function wantedIds() {
    var ids = {};
    (S.feed || []).forEach(function (p) { if (p && p.user_id) ids[p.user_id] = true; });
    (S.leaderboard || []).forEach(function (r) { if (r && r.user_id) ids[r.user_id] = true; });
    var pu = S.prof && S.prof.data && S.prof.data.user;
    if (pu && pu.user_id) ids[pu.user_id] = true;
    return Object.keys(ids).filter(function (id) { return /^[0-9a-f-]{36}$/.test(id); });
  }

  function fetchStreaks() {
    if (S.demoData) { demoStreaks(); paint(); return; }
    if (missing || busy || !S.client) return;
    var ids = wantedIds().filter(function (id) { return !asked[id]; }).slice(0, 100);
    if (!ids.length) return;
    ids.forEach(function (id) { asked[id] = true; });
    busy = true;
    var settled = false;
    var timer = typeof global.setTimeout === "function" ? global.setTimeout(function () {
      if (settled) return;
      settled = true; busy = false;
      ids.forEach(function (id) { delete asked[id]; });
    }, 10000) : null;
    S.client.rpc("get_hot_streaks", { p_user_ids: ids }).then(function (res) {
      if (timer != null && typeof global.clearTimeout === "function") global.clearTimeout(timer);
      if (settled) return;
      settled = true; busy = false;
      if (res.error) {
        if (res.error.code === "PGRST202" || /get_hot_streaks/.test(res.error.message || "")) missing = true;
        else ids.forEach(function (id) { delete asked[id]; });
        return;
      }
      ids.forEach(function (id) { delete streaks[id]; });
      (res.data || []).forEach(function (r) { if (r && r.user_id) streaks[r.user_id] = Number(r.streak) || 0; });
      paint();
      fetchStreaks();
    }).catch(function () {
      if (timer != null && typeof global.clearTimeout === "function") global.clearTimeout(timer);
      if (settled) return;
      settled = true; busy = false;
      ids.forEach(function (id) { delete asked[id]; });
    });
  }

  function pickById(id) {
    var list = S.feed || [];
    for (var i = 0; i < list.length; i++) if (String(list[i].id) === String(id)) return list[i];
    var gf = S.gameFeeds || {};
    for (var k in gf) { var items = (gf[k] && gf[k].items) || []; for (var j = 0; j < items.length; j++) if (String(items[j].id) === String(id)) return items[j]; }
    return null;
  }

  function putFlame(anchor, uid, before) {
    if (!anchor) return;
    var n = streakOf(uid), have = anchor.parentNode && anchor.parentNode.querySelector(':scope > .flair-flame[data-uid="' + cssq(uid) + '"]');
    if (have && Number(have.getAttribute("data-n")) === n) return;
    if (have) have.remove();
    if (!n) return;
    var span = document.createElement("span");
    span.innerHTML = flameHtml(n);
    var el = span.firstChild;
    if (!el) return;
    el.setAttribute("data-uid", uid); el.setAttribute("data-n", n);
    if (before) anchor.parentNode.insertBefore(el, anchor); else anchor.insertAdjacentElement("afterend", el);
  }
  function cssq(s) { return String(s).replace(/["\\]/g, ""); }

  function me() { return S.session && S.session.user ? S.session.user.id : (S.demoData && S.demoData.demoUser ? S.demoData.demoUser.user_id : null); }

  function shareBtn(pid) {
    return '<button type="button" class="flair-share-btn" data-flair-share="' + esc(pid) + '" aria-label="Share this win" title="Share this win">' +
      '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 15V4M8 8l4-4 4 4"/><path d="M5 13v6h14v-6"/></svg></button>';
  }

  function paint() {
    // Feed and profile pick cards
    var cards = document.querySelectorAll(".comm-pick-card[data-pick-id]");
    for (var i = 0; i < cards.length; i++) {
      var card = cards[i], p = pickById(card.getAttribute("data-pick-id"));
      if (!p) continue;
      putFlame(card.querySelector(".comm-pick-name"), p.user_id);
      var meta = card.querySelector(".comm-pick-meta");
      if (meta && p.status === "won" && me() && me() === p.user_id && !meta.querySelector(".flair-share-btn")) meta.insertAdjacentHTML("beforeend", shareBtn(p.id));
    }
    // Leaderboard
    var rows = S.leaderboard || [];
    var lb = document.querySelectorAll(".comm-lb-table tbody tr .comm-user-btn b");
    for (var r = 0; r < lb.length && r < rows.length; r++) putFlame(lb[r], rows[r].user_id);
    // Profile header
    var pu = S.prof && S.prof.data && S.prof.data.user;
    if (pu) {
      var h1 = document.querySelector(".comm-prof-name h1");
      if (h1) {
        // Keep the profile name and its streak together; other badges may wrap below them.
        if (streakOf(pu.user_id) && !h1.parentNode.classList.contains("flair-profile-title")) {
          var title = document.createElement("span");
          title.className = "flair-profile-title";
          h1.parentNode.insertBefore(title, h1);
          title.appendChild(h1);
        }
        putFlame(h1, pu.user_id);
        var group = h1.parentNode;
        if (group.classList.contains("flair-profile-title") && !streakOf(pu.user_id)) {
          group.parentNode.insertBefore(h1, group);
          group.remove();
        }
      }
      // Tier frames on the badge cards
      var tiles = document.querySelectorAll(".comm-badges > *");
      for (var t = 0; t < tiles.length; t++) {
        var icon = tiles[t].querySelector(".comm-badge-icon");
        tiles[t].classList.toggle("flair-card-holo", !!icon && icon.classList.contains("holo"));
        tiles[t].classList.toggle("flair-card-gold", !!icon && icon.classList.contains("gold"));
      }
    }
  }

  function schedule() {
    if (timer) return;
    timer = setTimeout(function () {
      timer = null; paint(); fetchStreaks();
      // Some screens finish drawing a moment later without another change we can see; check again shortly.
      setTimeout(function () { paint(); fetchStreaks(); }, 400);
    }, 30);
  }

  // ----- Brag cards -----
  var logo = null;
  function loadLogo() {
    if (logo) return Promise.resolve(logo);
    return new Promise(function (resolve) {
      var img = new Image();
      img.onload = function () { logo = img; resolve(img); };
      img.onerror = function () { resolve(null); };
      img.src = "./icon-192.png" + version();
    });
  }

  function font(w, s) { return w + " " + s + "px " + ((document.body && getComputedStyle(document.body).fontFamily) || "sans-serif"); }
  function fit(x, w, size, text, room) { do { x.font = font(w, size); size -= 2; } while (size > 22 && x.measureText(text).width > room); }

  function backdrop(x, W, H) {
    var bg = x.createLinearGradient(0, 0, W, H);
    bg.addColorStop(0, "#0a2350"); bg.addColorStop(0.55, "#070d24"); bg.addColorStop(1, "#2a1250");
    x.fillStyle = bg; x.fillRect(0, 0, W, H);
    // Foil streaks
    var foil = x.createLinearGradient(0, H, W, 0);
    foil.addColorStop(0, "rgba(255,140,220,0)"); foil.addColorStop(0.35, "rgba(120,220,255,.10)"); foil.addColorStop(0.5, "rgba(255,255,255,.08)");
    foil.addColorStop(0.65, "rgba(190,140,255,.12)"); foil.addColorStop(1, "rgba(255,210,120,0)");
    x.fillStyle = foil; x.fillRect(0, 0, W, H);
    var gold = x.createLinearGradient(0, 0, W, 0);
    gold.addColorStop(0, "#8a5a0e"); gold.addColorStop(0.3, "#fff1b0"); gold.addColorStop(0.55, "#d49a22"); gold.addColorStop(0.8, "#fff6cc"); gold.addColorStop(1, "#8a5a0e");
    x.strokeStyle = gold; x.lineWidth = 10; x.strokeRect(28, 28, W - 56, H - 56);
    x.strokeStyle = "rgba(255,255,255,.18)"; x.lineWidth = 2; x.strokeRect(46, 46, W - 92, H - 92);
  }

  function header(x, W, img) {
    if (img) { x.save(); x.beginPath(); x.arc(118, 112, 42, 0, Math.PI * 2); x.clip(); x.drawImage(img, 76, 70, 84, 84); x.restore(); }
    x.textBaseline = "alphabetic"; x.textAlign = "left";
    x.fillStyle = "#62c8ff"; x.font = font(800, 44); x.fillText("Degenerate Sports Club", img ? 180 : 80, 126);
  }

  function footer(x, W, H) {
    x.textAlign = "left"; x.fillStyle = "#8f9cc4"; x.font = font(500, 28);
    x.fillText("russthebus417.github.io/sports-projections-model", 80, H - 70);
  }

  function goldText(x, x0, y, x1) {
    var g = x.createLinearGradient(x0, 0, x1, 0);
    g.addColorStop(0, "#c8901f"); g.addColorStop(0.35, "#fff1b0"); g.addColorStop(0.6, "#e0aa2e"); g.addColorStop(1, "#fff6cc");
    return g;
  }

  function fmtDate(iso) {
    try { return new Intl.DateTimeFormat("en-US", { timeZone: "America/New_York", month: "short", day: "numeric", year: "numeric" }).format(new Date(iso)); } catch (e) { return ""; }
  }

  // Only public pick details go on the card: username, matchup, selection, odds and result.
  function drawPickCard(p, img) {
    var W = 1080, H = 1080, c = document.createElement("canvas"), x = c.getContext("2d");
    c.width = W; c.height = H;
    backdrop(x, W, H); header(x, W, img);
    x.fillStyle = "#a9b6dc"; x.font = font(600, 34); x.fillText("COMMUNITY PICK", 80, 250);
    x.fillStyle = "#ffffff"; fit(x, 800, 92, String(p.username || ""), W - 160); x.fillText(String(p.username || ""), 80, 345);

    x.fillStyle = "#a9b6dc"; x.font = font(600, 40);
    var matchup = (p.away_abbr || "") + " @ " + (p.home_abbr || "") + (p.away_score != null && p.home_score != null ? "   " + p.away_score + "–" + p.home_score : "");
    x.fillText(matchup, 80, 470);

    var sel = kit.fmtLine(p.market, p.side, p.line) + "  " + kit.fmtPrice(p.price);
    x.fillStyle = "#ffffff"; fit(x, 800, 110, sel, W - 160); x.fillText(sel, 80, 590);

    x.font = font(800, 150); x.fillStyle = goldText(x, 80, 0, 520); x.fillText("WON", 80, 790);
    var wonW = x.measureText("WON").width;
    var net = Number(p.net_units);
    if (p.net_units != null && isFinite(net)) { x.fillStyle = "#62dda8"; x.font = font(800, 72); x.fillText(kit.fmtUnits(net), 80 + wonW + 36, 780); }

    x.fillStyle = "#a9b6dc"; x.font = font(500, 34);
    var when = fmtDate(p.start_utc || p.created_at);
    x.fillText((p.book ? p.book : "") + (p.book && when ? "  ·  " : "") + when, 80, 880);
    footer(x, W, H);
    return c;
  }

  function drawWeekCard(d, lines, img) {
    var W = 1080, top = 420, step = 112, H = Math.max(1080, top + lines.length * step + 150), c = document.createElement("canvas"), x = c.getContext("2d");
    c.width = W; c.height = H;
    backdrop(x, W, H); header(x, W, img);
    x.textAlign = "left";
    x.fillStyle = "#a9b6dc"; x.font = font(600, 34); x.fillText("WEEKLY RECAP", 80, 236);
    x.fillStyle = "#ffffff"; fit(x, 800, 92, String(d.username || ""), W - 160); x.fillText(String(d.username || ""), 80, 330);
    x.font = font(700, 42); x.fillStyle = goldText(x, 80, 0, 600); x.fillText("Week of " + weekName(d.week), 80, 386);
    lines.forEach(function (l, i) {
      var y = top + i * step;
      x.fillStyle = "rgba(255,255,255,.12)"; x.fillRect(80, y, W - 160, 2);
      x.fillStyle = "#a9b6dc"; x.font = font(500, 36); x.fillText(l[0], 80, y + 70);
      x.textAlign = "right";
      x.fillStyle = l[0] === "Units" || /same bets/.test(l[0]) ? (/^\+/.test(l[1]) ? "#62dda8" : /^-/.test(l[1]) ? "#ff8e9d" : "#fff") : "#ffffff";
      fit(x, 700, 46, l[1], 520); x.fillText(l[1], W - 80, y + 72); x.textAlign = "left";
    });
    footer(x, W, H);
    return c;
  }
  function weekName(d) { try { return new Intl.DateTimeFormat("en-US", { timeZone: "UTC", month: "short", day: "numeric" }).format(new Date(d + "T12:00:00Z")); } catch (e) { return String(d || ""); } }

  function shareCanvas(canvas, name) {
    canvas.toBlob(function (blob) {
      if (!blob) return;
      var file = null;
      try { file = new File([blob], name, { type: "image/png" }); } catch (e) {}
      if (file && navigator.share && navigator.canShare && navigator.canShare({ files: [file] })) {
        navigator.share({ files: [file], title: "Degenerate Sports Club" }).catch(function () {});
        return;
      }
      var a = document.createElement("a"); a.href = URL.createObjectURL(blob); a.download = name;
      document.body.appendChild(a); a.click(); a.remove();
      setTimeout(function () { URL.revokeObjectURL(a.href); }, 4000);
      if (notify) notify("Picture saved");
    }, "image/png");
  }

  var preview = null;
  function showPreview(canvas, name, alt) {
    var el = document.getElementById("flairOverlay");
    if (!el) { el = document.createElement("div"); el.id = "flairOverlay"; el.className = "flair-overlay"; document.body.appendChild(el); }
    preview = { canvas: canvas, name: name };
    el.hidden = false;
    el.innerHTML = '<div class="flair-dialog" role="dialog" aria-modal="true" aria-label="Share card"><div class="flair-dialog-head"><h3>Share card</h3>' +
      '<button type="button" class="comm-close-btn" data-flair-close aria-label="Close">✕</button></div>' +
      '<img src="' + canvas.toDataURL("image/png") + '" alt="' + esc(alt) + '">' +
      '<div class="comm-modal-actions"><button type="button" class="btn" data-flair-close>Close</button><button type="button" class="btn primary" data-flair-send>Share</button></div></div>';
    var b = el.querySelector("[data-flair-send]"); if (b && b.focus) b.focus();
  }
  function closePreview() { var el = document.getElementById("flairOverlay"); if (el) el.hidden = true; preview = null; }

  function openPickShare(p) {
    if (!p || p.status !== "won") return;
    loadLogo().then(function (img) {
      var c = drawPickCard(p, img);
      showPreview(c, "russdex-win.png", p.username + " won: " + kit.fmtLine(p.market, p.side, p.line) + " " + kit.fmtPrice(p.price));
    });
  }

  document.addEventListener("click", function (e) {
    var t = e.target && e.target.closest ? e.target.closest("[data-flair-share],[data-flair-close],[data-flair-send]") : null;
    if (!t) {
      if (e.target && e.target.id === "flairOverlay") closePreview();
      return;
    }
    if (t.hasAttribute("data-flair-share")) { e.preventDefault(); openPickShare(pickById(t.getAttribute("data-flair-share"))); }
    else if (t.hasAttribute("data-flair-close")) closePreview();
    else if (t.hasAttribute("data-flair-send") && preview) shareCanvas(preview.canvas, preview.name);
  });
  // The recap's own Share button sends the picture it first drew; send the flair version instead.
  document.addEventListener("click", function (e) {
    var t = e.target && e.target.closest ? e.target.closest('[data-game-act="share-card"]') : null;
    var img = t && document.querySelector("#gmOverlay img.gm-card-img[data-flair='1']");
    if (!t || !img || !weekCanvas) return;
    e.preventDefault(); e.stopPropagation();
    shareCanvas(weekCanvas, "russdex-week.png");
  }, true);
  document.addEventListener("keydown", function (e) { if (e.key === "Escape" && preview) closePreview(); });

  function start() {
    loadCss();
    // Watch the whole page: the app swaps in a new community root when you move between the feed and a profile.
    if (global.MutationObserver && document.body) new MutationObserver(schedule).observe(document.body, { childList: true, subtree: true });
    if (global.MutationObserver && document.body) new MutationObserver(scheduleWeek).observe(document.body, { childList: true, subtree: true });
    schedule();
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start); else start();

  // ----- Weekly recap: redraw the recap picture as a flair card (logo, gold frame) -----
  var weekBusy = false, weekTimer = null, weekCanvas = null;
  function recapLinesFromAlt(alt) {
    return String(alt || "").split(". ").map(function (s) { var i = s.indexOf(": "); return i > 0 ? [s.slice(0, i), s.slice(i + 2).replace(/\.$/, "")] : null; }).filter(Boolean);
  }
  function scheduleWeek() { if (weekTimer) return; weekTimer = setTimeout(function () { weekTimer = null; dressRecap(); }, 40); }
  function dressRecap() {
    var img = document.querySelector("#gmOverlay:not([hidden]) img.gm-card-img");
    if (!img || img.getAttribute("data-flair") || weekBusy) return;
    var lines = recapLinesFromAlt(img.getAttribute("alt"));
    if (!lines.length) return;
    var head = document.querySelector("#gmOverlay .comm-modal-head h3"), back = head && /Last week/.test(head.textContent || "") ? 1 : 0;
    var name = S.prof && S.prof.data && S.prof.data.user ? S.prof.data.user.username : (S.profile ? S.profile.username : "");
    var demo = S.demoData && S.demoData.recap;
    weekBusy = true;
    var data = demo ? Promise.resolve(demo) : (S.client && name ? S.client.rpc("get_recap", { p_username: name, p_back: back }).then(function (r) { return r && !r.error ? r.data : null; }) : Promise.resolve(null));
    Promise.all([data.catch(function () { return null; }), loadLogo()]).then(function (res) {
      weekBusy = false;
      var d = res[0] || { username: name, week: "" };
      if (!img.isConnected || img.getAttribute("data-flair")) return;
      try {
        var c = drawWeekCard({ username: d.username || name, week: d.week || "" }, lines, res[1]);
        img.setAttribute("data-flair", "1");
        weekCanvas = c;
        img.src = c.toDataURL("image/png");
      } catch (e) { img.setAttribute("data-flair", "skip"); }
    });
  }

  global.RussdexFlair = {
    flameHtml: flameHtml,
    drawPickCard: drawPickCard,
    drawWeekCard: drawWeekCard,
    recapLinesFromAlt: recapLinesFromAlt,
    openPickShare: openPickShare,
    refresh: schedule,
    _streaks: function () { return streaks; }
  };
})(typeof window !== "undefined" ? window : globalThis);
