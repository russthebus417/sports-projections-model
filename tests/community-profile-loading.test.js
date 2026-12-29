const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const ROOT = path.resolve(__dirname, "..");
const SRC = fs.readFileSync(path.join(ROOT, "community.js"), "utf8");

function makeSandbox(opts = {}) {
  const rootEl = { id: "communityRoot", innerHTML: "" };
  const handlers = {};
  const timers = [];
  let nextTimer = 1;
  const document = {
    getElementById: (id) => (id === "communityRoot" ? rootEl : null),
    querySelector: () => null,
    querySelectorAll: () => [],
    createElement: () => ({ setAttribute() {}, style: {}, appendChild() {} }),
    head: { appendChild() {} },
    body: { appendChild() {} },
    addEventListener: (ev, fn) => { handlers[ev] = fn; }
  };
  const ctx = {
    console,
    Date,
    Math,
    JSON,
    Number,
    String,
    Array,
    Object,
    RegExp,
    Error,
    Promise,
    Intl,
    encodeURIComponent,
    decodeURIComponent,
    document,
    location: { hostname: "example.com", origin: "https://example.com", pathname: "/", hash: "#u/Tester" },
    setTimeout: (fn, ms) => {
      const id = nextTimer++;
      const t = { id, fn, ms, cleared: false };
      timers.push(t);
      return id;
    },
    clearTimeout: (id) => {
      const t = timers.find((x) => x.id === id);
      if (t) t.cleared = true;
    },
    setInterval: () => 0,
    clearInterval: () => {},
    supabase: opts.supabase
  };
  ctx.window = ctx;
  ctx.globalThis = ctx;
  vm.runInNewContext(SRC, ctx);
  return {
    ctx,
    rootEl,
    handlers,
    runTimers(maxMs = Infinity) {
      for (const t of timers.slice()) {
        if (!t.cleared && t.ms <= maxMs) {
          t.cleared = true;
          t.fn();
        }
      }
    }
  };
}

function flush() {
  return new Promise((r) => setImmediate(r)).then(() => new Promise((r) => setImmediate(r)));
}

const SAMPLE_PROFILE = {
  user: {
    user_id: "00000000-0000-0000-0000-000000000001",
    username: "Russ_The_Bus",
    bio: "Test bio",
    favorite_team: "",
    favorite_teams: [],
    badge: "",
    avatar_version: null,
    avatar_locked: false,
    created_at: "2026-12-01T00:00:00Z",
    followers: 1,
    following: 1
  },
  badges: [],
  pending: 0,
  total: { w: 2, l: 1, p: 0, units: 0.9, units_won: 1.9, units_lost: 1.0, risked: 3.0 },
  books: { n: 0, w: 0, expected: 0 },
  russdex: { n: 0 },
  sports: [],
  markets: [],
  curve: [["won", 0.9, null]]
};

test("Profile loads even when auth.getSession() hangs past the init timeout", async () => {
  const rpcCalls = [];
  const sb = makeSandbox({
    supabase: {
      createClient: () => ({
        auth: {
          onAuthStateChange: () => {},
          getSession: () => new Promise(() => {}) // never resolves
        },
        rpc: (name, args) => {
          rpcCalls.push([name, args]);
          if (name === "get_profile") return Promise.resolve({ data: SAMPLE_PROFILE });
          if (name === "get_community_feed") return Promise.resolve({ data: [] });
          return Promise.resolve({ data: null });
        }
      })
    }
  });

  const p = sb.ctx.RussdexCommunity.mount("Russ_The_Bus");
  await flush();
  assert.match(sb.rootEl.innerHTML, /Loading profile/);
  // Trigger the init getSession timeout
  sb.runTimers(8500);
  await p;
  assert.match(sb.rootEl.innerHTML, /Russ_The_Bus/);
  assert.doesNotMatch(sb.rootEl.innerHTML, /Loading profile/);
  assert.ok(rpcCalls.some((c) => c[0] === "get_profile" && c[1].p_username === "Russ_The_Bus"));
});

test("Profile clears loading state on get_profile timeout and recovers via Try again", async () => {
  let attempt = 0;
  const sb = makeSandbox({
    supabase: {
      createClient: () => ({
        auth: {
          onAuthStateChange: () => {},
          getSession: () => Promise.resolve({ data: { session: null } })
        },
        rpc: (name) => {
          if (name === "get_profile") {
            attempt++;
            if (attempt === 1) return new Promise(() => {}); // hangs
            return Promise.resolve({ data: SAMPLE_PROFILE });
          }
          if (name === "get_community_feed") return Promise.resolve({ data: [] });
          return Promise.resolve({ data: null });
        }
      })
    }
  });

  const p = sb.ctx.RussdexCommunity.mount("Russ_The_Bus");
  await flush();
  assert.match(sb.rootEl.innerHTML, /Loading profile/);
  sb.runTimers(12500);
  await p;
  assert.doesNotMatch(sb.rootEl.innerHTML, /Loading profile/);
  assert.match(sb.rootEl.innerHTML, /took too long to load/i);
  assert.match(sb.rootEl.innerHTML, /data-comm-act="retry-profile"/);

  // Tap Try again
  sb.handlers.click({
    target: {
      closest: (sel) => sel === "[data-comm-act]" ? { getAttribute: (k) => (k === "data-comm-act" ? "retry-profile" : null) } : null
    }
  });
  await flush();
  assert.match(sb.rootEl.innerHTML, /Russ_The_Bus/);
  assert.doesNotMatch(sb.rootEl.innerHTML, /Loading profile/);
});

test("Profile renders cleanly even if optional compete section throws", async () => {
  const sb = makeSandbox({
    supabase: {
      createClient: () => ({
        auth: {
          onAuthStateChange: () => {},
          getSession: () => Promise.resolve({ data: { session: null } })
        },
        rpc: (name) => {
          if (name === "get_profile") return Promise.resolve({ data: SAMPLE_PROFILE });
          if (name === "get_community_feed") return Promise.resolve({ data: [] });
          return Promise.resolve({ data: null });
        }
      })
    }
  });
  sb.ctx.RussdexCompete = {
    start() {},
    onShow() {},
    crown() { return ""; },
    profileHtml() { throw new Error("boom"); },
    profileAction() { return ""; },
    renderOverlay() {}
  };

  await sb.ctx.RussdexCommunity.mount("Russ_The_Bus");
  assert.match(sb.rootEl.innerHTML, /Russ_The_Bus/);
  assert.doesNotMatch(sb.rootEl.innerHTML, /Loading profile/);
});

test("Profile clears loading state when SDK load fails and recovers on retry", async () => {
  let failLoad = true;
  const sb = makeSandbox({
    supabase: {
      createClient: () => {
        if (failLoad) throw new Error("Network down");
        return {
          auth: {
            onAuthStateChange: () => {},
            getSession: () => Promise.resolve({ data: { session: null } })
          },
          rpc: (name) => {
            if (name === "get_profile") return Promise.resolve({ data: SAMPLE_PROFILE });
            if (name === "get_community_feed") return Promise.resolve({ data: [] });
            return Promise.resolve({ data: null });
          }
        };
      }
    }
  });

  await sb.ctx.RussdexCommunity.mount("Russ_The_Bus");
  assert.doesNotMatch(sb.rootEl.innerHTML, /Loading profile/);
  assert.match(sb.rootEl.innerHTML, /Could not load this profile/);
  assert.match(sb.rootEl.innerHTML, /data-comm-act="retry-profile"/);

  // Recover on Try again (verifies cstate.sdkPromise was cleared)
  failLoad = false;
  sb.handlers.click({
    target: {
      closest: (sel) => sel === "[data-comm-act]" ? { getAttribute: (k) => (k === "data-comm-act" ? "retry-profile" : null) } : null
    }
  });
  await flush();
  assert.match(sb.rootEl.innerHTML, /Russ_The_Bus/);
  assert.doesNotMatch(sb.rootEl.innerHTML, /Loading profile/);
});


test("createClient uses an in-process auth.lock (no navigator.locks) and timed fetch wrapper", async () => {
  let capturedOpts = null;
  let fetchAborted = false;
  const sb = makeSandbox({
    supabase: {
      createClient: (_u, _k, opts) => {
        capturedOpts = opts;
        return {
          auth: { onAuthStateChange: () => {}, getSession: () => Promise.resolve({ data: { session: null } }) },
          rpc: () => Promise.resolve({ data: SAMPLE_PROFILE })
        };
      }
    }
  });
  // Attach AbortController + hanging fetch to sandbox before mounting
  sb.ctx.AbortController = AbortController;
  sb.ctx.fetch = (_url, init) => new Promise((_res, rej) => {
    const onAbort = () => { fetchAborted = true; rej(new Error("aborted")); };
    if (init.signal.aborted) return onAbort();
    init.signal.addEventListener("abort", onAbort);
  });

  await sb.ctx.RussdexCommunity.mount("Russ_The_Bus");
  await flush();

  assert.equal(typeof capturedOpts.auth.lock, "function", "auth.lock must be a custom in-process function");
  let ran = false;
  const lockVal = await capturedOpts.auth.lock("lock:test", -1, async () => { ran = true; return 42; });
  assert.equal(ran, true);
  assert.equal(lockVal, 42);

  assert.equal(typeof capturedOpts.global.fetch, "function", "global.fetch must be wrapped with a timeout");
  let caughtErr = null;
  const fp = capturedOpts.global.fetch("https://example.com/auth/v1/token", {}).catch((e) => { caughtErr = e; });
  await flush();
  sb.runTimers(12000);
  await fp;
  assert.equal(fetchAborted, true, "hung Supabase fetch should be aborted on timeout");
  assert.ok(caughtErr, "timed-out Supabase fetch should reject");
});

test("Profile falls back to direct anon REST fetch when client.rpc hangs", async () => {
  let fetchUrl = "";
  const sb = makeSandbox({
    supabase: {
      createClient: () => ({
        auth: { onAuthStateChange: () => {}, getSession: () => Promise.resolve({ data: { session: null } }) },
        rpc: (name) => {
          if (name === "get_profile") return new Promise(() => {}); // hangs forever
          return Promise.resolve({ data: [] });
        }
      })
    }
  });
  sb.ctx.AbortController = AbortController;
  sb.ctx.fetch = (url) => {
    fetchUrl = url;
    return Promise.resolve({
      ok: true,
      status: 200,
      text: () => Promise.resolve(JSON.stringify(SAMPLE_PROFILE))
    });
  };

  const p = sb.ctx.RussdexCommunity.mount("Russ_The_Bus");
  await flush();
  sb.runTimers(12000);
  await p;
  await flush();

  assert.match(fetchUrl, /\/rest\/v1\/rpc\/get_profile$/);
  assert.match(sb.rootEl.innerHTML, /<h1>Russ_The_Bus<\/h1>/);
  assert.doesNotMatch(sb.rootEl.innerHTML, /Loading profile/);
});

test("Profile error screen renders diagnostic detail in muted small text under Try again", async () => {
  const sb = makeSandbox({
    supabase: {
      createClient: () => ({
        auth: { onAuthStateChange: () => {}, getSession: () => Promise.resolve({ data: { session: null } }) },
        rpc: (name) => {
          if (name === "get_profile") return Promise.resolve({ error: { code: "PGRST500", message: "boom detail" } });
          return Promise.resolve({ data: [] });
        }
      })
    }
  });

  await sb.ctx.RussdexCommunity.mount("Russ_The_Bus");
  await flush();

  assert.match(sb.rootEl.innerHTML, /data-comm-act="retry-profile"/);
  assert.match(sb.rootEl.innerHTML, /<p class="muted small comm-prof-diag">PGRST500: boom detail<\/p>/);
});
