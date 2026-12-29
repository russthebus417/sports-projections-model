const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const ROOT = path.resolve(__dirname, "..");
const welcomeJs = fs.readFileSync(path.join(ROOT, "welcome-signup.js"), "utf8");
const indexHtml = fs.readFileSync(path.join(ROOT, "index.html"), "utf8");
const stylesCss = fs.readFileSync(path.join(ROOT, "styles.css"), "utf8");

function makeStorage(initial = {}) {
  const map = new Map(Object.entries(initial));
  return {
    get length() { return map.size; },
    key(i) { return Array.from(map.keys())[i] ?? null; },
    getItem(k) { return map.has(k) ? map.get(k) : null; },
    setItem(k, v) { map.set(k, String(v)); },
    removeItem(k) { map.delete(k); }
  };
}

function createEnv(opts = {}) {
  const listeners = {};
  const timers = [];
  let nextTimerId = 1;
  let now = opts.now || 1_770_000_000_000;
  const storage = makeStorage(opts.storage || {});
  const bodyClasses = new Set(opts.bodyClasses || []);
  const appended = [];

  function makeClassList(set) {
    return {
      add(c) { set.add(c); },
      remove(c) { set.delete(c); },
      contains(c) { return set.has(c); }
    };
  }

  let overlayEl = null;
  const focused = [];

  const body = {
    classList: makeClassList(bodyClasses),
    appendChild(el) {
      el.parentNode = body;
      appended.push(el);
      if (el.id === "dscWelcomeOverlay") overlayEl = el;
      return el;
    }
  };

  const doc = {
    readyState: "complete",
    body,
    documentElement: body,
    activeElement: null,
    addEventListener(type, fn) { (listeners[type] ||= []).push(fn); },
    getElementById(id) {
      if (id === "dscWelcomeOverlay") return overlayEl;
      if (id === "headerAuthBtn") return opts.headerAuthBtn || null;
      return null;
    },
    querySelector(sel) {
      if (sel.includes("welcome-signup.js")) return { getAttribute: () => "./welcome-signup.js?v=r1229161500" };
      return null;
    },
    createElement(tag) {
      const el = {
        tagName: tag.toUpperCase(),
        id: "",
        className: "",
        hidden: false,
        innerHTML: "",
        parentNode: null,
        contains(child) { return !!child && (child === el || child._inOverlay); },
        querySelector(sel) {
          if (sel === '[data-welcome-act="signup"]' || sel === '[role="dialog"]') {
            return { focus() { focused.push(sel); } };
          }
          return null;
        },
        querySelectorAll() { return []; }
      };
      return el;
    }
  };

  const signInCalls = [];
  const win = {
    document: doc,
    localStorage: storage,
    location: Object.assign({ pathname: "/sports-projections-model/", search: "", hash: "" }, opts.location || {}),
    RussdexCommunityAuthReturn: opts.authReturn || null,
    RussdexCommunity: opts.community || null,
    RussdexWelcomeHost: opts.host || {
      isSignedIn: () => !!opts.signedIn,
      signIn: () => { signInCalls.push(Date.now()); }
    },
    setTimeout(fn, ms) {
      const id = nextTimerId++;
      timers.push({ id, fn, ms, cleared: false });
      return id;
    },
    clearTimeout(id) {
      const t = timers.find(x => x.id === id);
      if (t) t.cleared = true;
    },
    Date: class extends Date {
      constructor(...a) { super(...(a.length ? a : [now])); }
      static now() { return now; }
    }
  };
  win.window = win;
  win.globalThis = win;

  vm.runInNewContext(welcomeJs, win);

  return {
    win,
    doc,
    storage,
    timers,
    signInCalls,
    focused,
    bodyClasses,
    getOverlay: () => overlayEl,
    setNow: (v) => { now = v; },
    flushTimers() {
      const pending = timers.filter(t => !t.cleared);
      for (const t of pending) {
        t.cleared = true;
        t.fn();
      }
    },
    emit(type, ev) {
      for (const fn of listeners[type] || []) fn(ev);
    }
  };
}

test("index.html loads welcome-signup.js with bumped cache version and styles.css respects prefers-reduced-motion", () => {
  assert.match(indexHtml, /welcome-signup\.js\?v=r\d+/);
  assert.match(indexHtml, /app\.js\?v=r\d+/);
  assert.match(indexHtml, /styles\.css\?v=r\d+/);
  assert.match(stylesCss, /\.dsc-welcome-overlay/);
  assert.match(stylesCss, /prefers-reduced-motion:\s*reduce[\s\S]*\.dsc-welcome-overlay/);
});

test("shows welcome popup for signed-out visitors after delay with required content and no banned words", () => {
  const env = createEnv({ signedIn: false });
  assert.equal(env.timers.length, 1);
  assert.equal(env.timers[0].ms, 5000);
  assert.equal(env.getOverlay(), null);

  env.flushTimers();
  const overlay = env.getOverlay();
  assert.ok(overlay, "overlay created");
  assert.equal(overlay.hidden, false);
  const html = overlay.innerHTML;
  assert.match(html, /role="dialog"/);
  assert.match(html, /aria-modal="true"/);
  assert.match(html, /dsc-ticket\.svg/);
  assert.match(html, /Join the Club/);
  assert.match(html, /Sign up with Google/);
  assert.match(html, /Maybe later/);
  assert.match(html, /Powered by/);
  assert.match(html, /russdex-mark\.png/);
  assert.match(html, /Russdex/);
  assert.match(html, /privacy\.html/);
  assert.doesNotMatch(html, /\b(paper|bankroll|stake)\b/i);
});

test("never shows for signed-in users via Supabase localStorage token, host state, or auth change", () => {
  // 1. Supabase session token in localStorage (before auth loads)
  const env1 = createEnv({
    storage: { "sb-fvzbvcfklwkafnlwfqdz-auth-token": JSON.stringify({ access_token: "tok_123" }) }
  });
  assert.equal(env1.timers.length, 0);
  assert.equal(env1.win.RussdexWelcome.open(), false);

  // 2. Host reports signed in
  const env2 = createEnv({ signedIn: true });
  assert.equal(env2.timers.length, 0);
  assert.equal(env2.win.RussdexWelcome.open(), false);

  // 3. Auth finishes loading during the 5s delay -> cancels timer & never shows
  const env3 = createEnv({ signedIn: false });
  assert.equal(env3.timers.length, 1);
  env3.win.RussdexWelcome.onAuthChange({ session: { user: { id: "u1" } } });
  assert.equal(env3.timers[0].cleared, true);
  env3.flushTimers();
  assert.equal(env3.getOverlay(), null);
});

test("never shows on privacy.html or during OAuth return", () => {
  const envPrivacy = createEnv({ location: { pathname: "/sports-projections-model/privacy.html" } });
  assert.equal(envPrivacy.timers.length, 0);
  assert.equal(envPrivacy.win.RussdexWelcome.open({ force: true }), false);

  const envOAuth = createEnv({ location: { search: "?code=abc123" } });
  assert.equal(envOAuth.timers.length, 0);
  assert.equal(envOAuth.win.RussdexWelcome.open({ force: true }), false);
});

test("dismissal is remembered in localStorage for 7 days and Escape closes the dialog", () => {
  const startNow = 1_770_000_000_000;
  const env = createEnv({ now: startNow });
  env.flushTimers();
  assert.equal(env.getOverlay().hidden, false);

  // Press Escape to dismiss
  env.emit("keydown", { key: "Escape", preventDefault() {} });
  assert.equal(env.getOverlay().hidden, true);
  const storedTs = Number(env.storage.getItem("dsc_welcome_dismissed_v2"));
  assert.equal(storedTs, startNow);

  // New page load 3 days later -> still dismissed
  const threeDays = 3 * 24 * 60 * 60 * 1000;
  const envLater = createEnv({
    now: startNow + threeDays,
    storage: { dsc_welcome_dismissed_v2: String(startNow) }
  });
  assert.equal(envLater.timers.length, 0);
  assert.equal(envLater.win.RussdexWelcome.shouldAutoShow(), false);

  // New page load 8 days later -> eligible again
  const eightDays = 8 * 24 * 60 * 60 * 1000;
  const envExpired = createEnv({
    now: startNow + eightDays,
    storage: { dsc_welcome_dismissed_v2: String(startNow) }
  });
  assert.equal(envExpired.timers.length, 1);
  assert.equal(envExpired.win.RussdexWelcome.shouldAutoShow(), true);
});

test("sign-up button calls existing signIn flow and closes popup", () => {
  const env = createEnv({ signedIn: false });
  env.flushTimers();
  assert.equal(env.getOverlay().hidden, false);

  const btn = {
    _inOverlay: true,
    closest(sel) { return sel === "[data-welcome-act]" ? btn : null; },
    getAttribute(attr) { return attr === "data-welcome-act" ? "signup" : null; }
  };
  env.emit("click", { target: btn });

  assert.equal(env.signInCalls.length, 1);
  assert.equal(env.getOverlay().hidden, true);
});

test("first tap of a community/sign-in-gated action triggers popup early for signed-out visitors", () => {
  const env = createEnv({ signedIn: false });
  assert.equal(env.timers.length, 1);
  const tab = {
    closest(sel) { return sel.includes("community") ? tab : null; }
  };
  env.emit("click", { target: tab });
  assert.equal(env.timers[0].cleared, true);
  assert.equal(env.timers.length, 2);
  assert.equal(env.timers[1].ms, 60);
  env.flushTimers();
  assert.equal(env.getOverlay().hidden, false);
});

test("signing in forgets an old Maybe later, so the popup is back after signing out", () => {
  const key = "dsc_welcome_dismissed_v2", now = 1_770_000_000_000, token = "sb-abc-auth-token";
  const env = createEnv({ now, storage: { [key]: String(now), [token]: JSON.stringify({ access_token: "x" }) } });
  assert.equal(env.timers.length, 0); assert.equal(env.storage.getItem(key), null);
  assert.equal(createEnv({ now }).timers.length, 1);      // signed out, next visit
  const late = createEnv({ now, storage: { [key]: String(now) } });
  late.win.RussdexWelcome.onAuthChange({ session: { user: { id: "u1" } } }); assert.equal(late.storage.getItem(key), null);
  const tap = createEnv({ now }); tap.flushTimers();
  const btn = { _inOverlay: true, closest: (q) => (q === "[data-welcome-act]" ? btn : null), getAttribute: () => "signup" };
  tap.emit("click", { target: btn }); assert.equal(tap.storage.getItem(key), null);
});
