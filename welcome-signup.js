(function (global) {
  "use strict";

  var STORAGE_KEY = "dsc_welcome_dismissed_v2";
  var DISMISS_TTL_MS = 7 * 24 * 60 * 60 * 1000; // 7 days
  var AUTO_DELAY_MS = 5000; // 5s

  var state = {
    open: false,
    shownThisPage: false,
    timerId: null,
    prevFocus: null,
    rootEl: null
  };

  function getDoc() { return typeof document !== "undefined" ? document : null; }

  function isPrivacyPage() {
    try {
      var loc = global.location;
      if (loc && typeof loc.pathname === "string" && /privacy\.html(?:$|\?|#)/i.test(loc.pathname)) return true;
      var doc = getDoc();
      if (doc && doc.body && doc.body.classList && doc.body.classList.contains("privacy-page")) return true;
    } catch (e) {}
    return false;
  }

  function isOAuthReturn() {
    try {
      if (global.RussdexCommunityAuthReturn) return true;
      var loc = global.location;
      if (!loc) return false;
      var search = String(loc.search || "");
      var hash = String(loc.hash || "");
      if (/[?&](code|error|error_code|error_description|sb_flow_id)=/i.test(search)) return true;
      if (/[#&](access_token|refresh_token|error|error_code|error_description)=/i.test(hash)) return true;
    } catch (e) {}
    return false;
  }

  function hasSupabaseStoredSession() {
    try {
      var ls = global.localStorage;
      if (!ls || !ls.length) return false;
      for (var i = 0; i < ls.length; i++) {
        var k = ls.key(i);
        if (!k || !/^sb-.*-auth-token$/i.test(k)) continue;
        var raw = ls.getItem(k) || "";
        if (!raw) continue;
        if (raw.indexOf("access_token") >= 0) {
          try {
            var parsed = JSON.parse(raw);
            if (parsed && (parsed.access_token || (parsed.currentSession && parsed.currentSession.access_token))) return true;
          } catch (e) {
            return true;
          }
        }
      }
    } catch (e) {}
    return false;
  }

  function isSignedIn() {
    try {
      var host = global.RussdexWelcomeHost;
      if (host && typeof host.isSignedIn === "function" && host.isSignedIn()) return true;
    } catch (e) {}
    try {
      var comm = global.RussdexCommunity;
      if (comm && comm._kit && comm._kit.state && comm._kit.state.session) return true;
    } catch (e) {}
    if (hasSupabaseStoredSession()) return true;
    try {
      var doc = getDoc();
      var btn = doc && doc.getElementById && doc.getElementById("headerAuthBtn");
      if (btn && btn.classList && btn.classList.contains("signed-in")) return true;
    } catch (e) {}
    return false;
  }

  function isDismissed(now) {
    var t = typeof now === "number" ? now : Date.now();
    try {
      var ls = global.localStorage;
      if (!ls) return false;
      var raw = ls.getItem(STORAGE_KEY);
      if (!raw) return false;
      var ts = Number(raw);
      if (!isFinite(ts) || ts <= 0) return false;
      return (t - ts) < DISMISS_TTL_MS;
    } catch (e) {
      return false;
    }
  }

  function recordDismissal(now) {
    try {
      var ls = global.localStorage;
      if (ls) ls.setItem(STORAGE_KEY, String(typeof now === "number" ? now : Date.now()));
    } catch (e) {}
  }

  // Someone who has signed in is starting over if they sign out, so an old "Maybe later" no longer counts.
  function forgetDismissal() {
    try { var ls = global.localStorage; if (ls) ls.removeItem(STORAGE_KEY); } catch (e) {}
  }

  function shouldAutoShow() {
    if (state.shownThisPage || state.open) return false;
    if (isPrivacyPage() || isOAuthReturn()) return false;
    if (isSignedIn()) return false;
    if (isDismissed()) return false;
    return true;
  }

  function clearTimer() {
    if (state.timerId != null) {
      try { global.clearTimeout(state.timerId); } catch (e) {}
      state.timerId = null;
    }
  }

  function assetVersion() {
    try {
      var doc = getDoc();
      var tag = doc && doc.querySelector && doc.querySelector('script[src*="welcome-signup.js?v="], script[src*="app.js?v="]');
      var src = tag && tag.getAttribute("src");
      var m = src && /\?v=([a-z0-9_-]+)/i.exec(src);
      return m ? "?v=" + m[1] : "";
    } catch (e) {
      return "";
    }
  }

  function buildMarkup() {
    var v = assetVersion();
    return (
      '<div class="dsc-welcome-sheet" role="dialog" aria-modal="true" aria-labelledby="dscWelcomeTitle" aria-describedby="dscWelcomeSub" tabindex="-1">' +
        '<button type="button" class="dsc-welcome-close" data-welcome-act="dismiss" aria-label="Close welcome dialog">' +
          '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18"/></svg>' +
        '</button>' +
        '<div class="dsc-welcome-hero">' +
          '<div class="dsc-welcome-logo-wrap" aria-hidden="true">' +
            '<span class="dsc-welcome-halo"></span>' +
            '<img class="dsc-welcome-logo" src="./dsc-ticket.svg' + v + '" alt="" width="76" height="55">' +
            '<span class="dsc-welcome-shimmer"></span>' +
          '</div>' +
          '<div class="dsc-welcome-eyebrow">Degenerate Sports Club</div>' +
          '<h2 id="dscWelcomeTitle" class="dsc-welcome-title">Join the Club</h2>' +
          '<p id="dscWelcomeSub" class="dsc-welcome-sub">Free to join. Track your record, battle friends, and sweat every slate with the crew.</p>' +
        '</div>' +
        '<ul class="dsc-welcome-features">' +
          '<li class="dsc-welcome-feat">' +
            '<span class="dsc-welcome-ico" aria-hidden="true">' +
              '<svg viewBox="0 0 24 24" width="19" height="19"><path d="M4 7h16v3.5a2 2 0 0 0 0 3V17H4v-3.5a2 2 0 0 0 0-3z"/><path d="M9.5 12l2 2 4-4"/></svg>' +
            '</span>' +
            '<div><b>Post picks &amp; track your record</b><span>Lock pregame plays with units and notes, graded automatically.</span></div>' +
          '</li>' +
          '<li class="dsc-welcome-feat">' +
            '<span class="dsc-welcome-ico" aria-hidden="true">' +
              '<svg viewBox="0 0 24 24" width="19" height="19"><path d="M13 3L4 14h7l-1 7 9-11h-7z"/></svg>' +
            '</span>' +
            '<div><b>Head-to-head duels</b><span>Challenge friends on any slate and settle bragging rights.</span></div>' +
          '</li>' +
          '<li class="dsc-welcome-feat">' +
            '<span class="dsc-welcome-ico" aria-hidden="true">' +
              '<svg viewBox="0 0 24 24" width="19" height="19"><path d="M3 17l2-9 4.5 4L12 5l2.5 7L19 8l2 9z"/><path d="M4 20h16"/></svg>' +
            '</span>' +
            '<div><b>Weekly crowns, ladder &amp; badges</b><span>Climb the season leaderboard for crowns, hot-streak flames, and earned badges.</span></div>' +
          '</li>' +
          '<li class="dsc-welcome-feat">' +
            '<span class="dsc-welcome-ico" aria-hidden="true">' +
              '<svg viewBox="0 0 24 24" width="19" height="19"><path d="M4 6h16v10H9l-5 4V6z"/><path d="M8.5 10.5h7M8.5 13.5h4.5"/></svg>' +
            '</span>' +
            '<div><b>Live game chat &amp; following</b><span>Sweat games together and see picks from people you follow.</span></div>' +
          '</li>' +
          '<li class="dsc-welcome-feat">' +
            '<span class="dsc-welcome-ico" aria-hidden="true">' +
              '<svg viewBox="0 0 24 24" width="19" height="19"><path d="M4 18V9M10 18V5M16 18v-6M20 18v-9"/><path d="M3 19.5h18"/></svg>' +
            '</span>' +
            '<div><b>Community splits vs. Russdex</b><span>Compare crowd picks and unit splits against the model and line moves.</span></div>' +
          '</li>' +
        '</ul>' +
        '<div class="dsc-welcome-actions">' +
          '<button type="button" class="dsc-welcome-cta" data-welcome-act="signup">' +
            '<svg class="dsc-welcome-g" viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" d="M21.35 11.1h-9.18v2.98h5.27c-.23 1.38-1.46 4.05-5.27 4.05-3.17 0-5.76-2.63-5.76-5.88s2.59-5.88 5.76-5.88c1.81 0 3.02.77 3.71 1.43l2.53-2.44C16.78 3.84 14.68 3 12.17 3 7.1 3 3 7.1 3 12.25s4.1 9.25 9.17 9.25c5.3 0 8.81-3.72 8.81-8.97 0-.6-.06-1.06-.15-1.43z"/></svg>' +
            '<span>Sign up with Google</span>' +
          '</button>' +
          '<button type="button" class="dsc-welcome-later" data-welcome-act="dismiss">Maybe later</button>' +
        '</div>' +
        '<div class="dsc-welcome-foot">' +
          '<div class="dsc-welcome-powered">' +
            '<span class="dsc-welcome-powered-lbl">Powered by</span>' +
            '<img class="dsc-welcome-rx-mark" src="./russdex-mark.png' + v + '" alt="" width="20" height="20">' +
            '<span class="dsc-welcome-rx-word">Russdex</span>' +
          '</div>' +
          '<p class="dsc-welcome-legal">Free to join · <a href="./privacy.html">Privacy</a></p>' +
        '</div>' +
      '</div>'
    );
  }

  function focusables(container) {
    if (!container || !container.querySelectorAll) return [];
    var nodes = container.querySelectorAll('a[href], button:not([disabled]), input:not([disabled]), [tabindex]:not([tabindex="-1"])');
    var out = [];
    for (var i = 0; i < nodes.length; i++) out.push(nodes[i]);
    return out;
  }

  function ensureOverlay() {
    var doc = getDoc();
    if (!doc) return null;
    if (state.rootEl && state.rootEl.parentNode) return state.rootEl;
    var existing = doc.getElementById && doc.getElementById("dscWelcomeOverlay");
    if (existing) {
      state.rootEl = existing;
      return existing;
    }
    var el = doc.createElement("div");
    el.id = "dscWelcomeOverlay";
    el.className = "dsc-welcome-overlay";
    el.hidden = true;
    (doc.body || doc.documentElement).appendChild(el);
    state.rootEl = el;
    return el;
  }

  function triggerSignIn() {
    close(false);      // choosing to sign up isn't turning it down
    try {
      var host = global.RussdexWelcomeHost;
      if (host && typeof host.signIn === "function") {
        host.signIn();
        return;
      }
      var comm = global.RussdexCommunity;
      if (comm && typeof comm.signIn === "function") {
        comm.signIn();
        return;
      }
      var doc = getDoc();
      var btn = doc && doc.getElementById && doc.getElementById("headerAuthBtn");
      if (btn && typeof btn.click === "function") btn.click();
    } catch (e) {}
  }

  function open(opts) {
    var force = !!(opts && opts.force);
    if (!force && !shouldAutoShow()) return false;
    if (force && (isPrivacyPage() || isOAuthReturn())) return false;
    if (!force && isSignedIn()) return false;

    clearTimer();
    var overlay = ensureOverlay();
    if (!overlay) return false;

    var doc = getDoc();
    state.prevFocus = (doc && doc.activeElement) || null;
    overlay.innerHTML = buildMarkup();
    overlay.hidden = false;
    state.open = true;
    state.shownThisPage = true;

    try {
      if (doc && doc.body && doc.body.classList) doc.body.classList.add("dsc-welcome-open");
    } catch (e) {}

    try {
      var dialog = overlay.querySelector && overlay.querySelector('[role="dialog"]');
      if (dialog && typeof dialog.focus === "function") dialog.focus();
    } catch (e) {}

    return true;
  }

  function close(remember) {
    clearTimer();
    if (remember !== false) recordDismissal();
    var wasOpen = state.open;
    state.open = false;

    var doc = getDoc();
    if (state.rootEl) {
      state.rootEl.hidden = true;
      state.rootEl.innerHTML = "";
    }
    try {
      if (doc && doc.body && doc.body.classList) doc.body.classList.remove("dsc-welcome-open");
    } catch (e) {}

    if (wasOpen && state.prevFocus && typeof state.prevFocus.focus === "function") {
      try { state.prevFocus.focus(); } catch (e) {}
    }
    state.prevFocus = null;
  }

  function onAuthChange(info) {
    if (info && info.session) {
      clearTimer();
      if (state.open) close(false);
      forgetDismissal();
    }
  }

  function schedule(delayMs) {
    clearTimer();
    if (!shouldAutoShow()) return false;
    var ms = typeof delayMs === "number" ? delayMs : AUTO_DELAY_MS;
    state.timerId = global.setTimeout(function () {
      state.timerId = null;
      if (shouldAutoShow()) open();
    }, ms);
    return true;
  }

  function triggerFromAction() {
    if (!shouldAutoShow()) return false;
    return open();
  }

  function onDocClick(ev) {
    var target = ev && ev.target;
    if (!target) return;

    if (state.open && state.rootEl) {
      if (target === state.rootEl) {
        close(true);
        return;
      }
      var actEl = target.closest && target.closest("[data-welcome-act]");
      if (actEl && state.rootEl.contains(actEl)) {
        var act = actEl.getAttribute("data-welcome-act");
        if (act === "dismiss") {
          close(true);
          return;
        }
        if (act === "signup") {
          triggerSignIn();
          return;
        }
      }
      return;
    }

    if (!shouldAutoShow()) return;
    var gated = target.closest && target.closest(
      '.tab[data-view="community"], [data-cg-act="make-pick"], [data-comm-act="post-pick"], [data-comm-act="open-picker"], [data-comm-act="follow"], [data-comm-act="like-pick"]'
    );
    if (gated) {
      // Let the user's tap land, then surface the welcome sheet right away instead of waiting for the timer.
      clearTimer();
      global.setTimeout(function () {
        if (shouldAutoShow()) open();
      }, 60);
    }
  }

  function onDocKeyDown(ev) {
    if (!state.open || !state.rootEl) return;
    if (ev.key === "Escape") {
      if (ev.preventDefault) ev.preventDefault();
      close(true);
      return;
    }
    if (ev.key === "Tab") {
      var list = focusables(state.rootEl);
      if (!list.length) return;
      var first = list[0];
      var last = list[list.length - 1];
      var doc = getDoc();
      var active = doc && doc.activeElement;
      if (ev.shiftKey) {
        if (active === first || !state.rootEl.contains(active)) {
          if (ev.preventDefault) ev.preventDefault();
          if (last.focus) last.focus();
        }
      } else {
        if (active === last || !state.rootEl.contains(active)) {
          if (ev.preventDefault) ev.preventDefault();
          if (first.focus) first.focus();
        }
      }
    }
  }

  function init() {
    var doc = getDoc();
    if (doc && doc.addEventListener) {
      doc.addEventListener("click", onDocClick);
      doc.addEventListener("keydown", onDocKeyDown);
    }
    if (isSignedIn()) forgetDismissal();
    schedule();
  }

  global.RussdexWelcome = {
    open: open,
    close: close,
    isSignedIn: isSignedIn,
    isDismissed: isDismissed,
    shouldAutoShow: shouldAutoShow,
    onAuthChange: onAuthChange,
    schedule: schedule,
    triggerFromAction: triggerFromAction,
    constants: {
      STORAGE_KEY: STORAGE_KEY,
      DISMISS_TTL_MS: DISMISS_TTL_MS,
      AUTO_DELAY_MS: AUTO_DELAY_MS
    }
  };

  var doc = getDoc();
  if (doc) {
    if (doc.readyState === "loading" && doc.addEventListener) {
      doc.addEventListener("DOMContentLoaded", init);
    } else {
      init();
    }
  }
})(typeof window !== "undefined" ? window : globalThis);
