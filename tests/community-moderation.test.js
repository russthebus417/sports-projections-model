const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const root = path.resolve(__dirname, "..");
const communityJs = fs.readFileSync(path.join(root, "community.js"), "utf8");
const sql = fs.readFileSync(path.join(root, "supabase/migrations/20261228_3_community_moderation.sql"), "utf8");
const tick = async () => { for (let i = 0; i < 12; i++) await new Promise((r) => setImmediate(r)); };

function report(id = "r1", extra = {}) {
  return Object.assign({
    id, target_type: "pick", target_id: "p-" + id, reason: "spam",
    created_at: "2026-12-28T12:00:00Z", target_user_id: "u2", username: "PlayerTwo",
    username_hidden: false, is_banned: false, is_protected: false, open_count: 1,
    pick: { sport: "nba", market: "spread", side: "BOS", line: -3.5, price: -110, away_abbr: "BOS", home_abbr: "NYK", status: "pending" }
  }, extra);
}

async function setup(options = {}) {
  const el = { innerHTML: "" };
  const listeners = {};
  const calls = [];
  let authCallback = null;
  let session = options.signedOut ? null : { user: { id: "u1" } };
  let reports = options.reports || [report()];
  const client = {
    auth: {
      onAuthStateChange(cb) { authCallback = cb; },
      async getSession() { return { data: { session } }; },
      async signOut() { session = null; return { error: null }; }
    },
    from(table) {
      const result = table === "profiles" ? { data: { user_id: session && session.user.id, username: "Tester" } } : { data: [] };
      const chain = {
        select() { return chain; },
        eq() { return table === "profiles" ? chain : Promise.resolve(result); },
        maybeSingle() { return Promise.resolve(result); }
      };
      return chain;
    },
    async rpc(name, args) {
      calls.push({ name, args });
      if (options.rpc) {
        const custom = await options.rpc(name, args, session);
        if (custom !== undefined) return custom;
      }
      if (name === "community_is_moderator") return { data: !!options.moderator && !!session && session.user.id === "u1", error: null };
      if (name === "moderator_list_reports") {
        if (options.pages) {
          return { data: args.p_before_id ? options.pages[1] : options.pages[0], error: null };
        }
        return { data: { reports: reports.slice(), total: reports.length, has_more: false }, error: null };
      }
      if (name === "moderator_resolve_report") {
        reports = reports.filter((r) => r.id !== args.p_report_id);
        return { data: { ok: true }, error: null };
      }
      return { data: [], error: null };
    }
  };
  const ctx = {
    URLSearchParams, Promise, Date, console, setTimeout,
    location: { hostname: options.host || "russthebus417.github.io", origin: "https://example.com", pathname: "/", search: "", hash: "" },
    document: {
      addEventListener(type, cb) { listeners[type] = cb; },
      getElementById(id) { return id === "communityRoot" ? el : null; },
      querySelector() { return null; },
      createElement() { return { setAttribute() {}, set innerHTML(v) {}, get innerHTML() { return ""; } }; },
      body: { appendChild() {} }
    },
    supabase: { createClient() { return client; } }
  };
  ctx.window = ctx;
  ctx.globalThis = ctx;
  vm.runInNewContext(communityJs, ctx);
  await ctx.RussdexCommunity.completeAuthReturn();
  await tick();

  async function click(act, attrs = {}) {
    const data = Object.assign({ "data-comm-act": act }, attrs);
    const target = { getAttribute(k) { return data[k] == null ? null : data[k]; } };
    target.closest = () => target;
    listeners.click({ target });
    await tick();
  }
  return {
    ctx, el, calls, click,
    async auth(next) { session = next; authCallback("SIGNED_IN", next); await tick(); }
  };
}

test("moderation SQL adds only restricted, moderator-checked functions", () => {
  const defs = [...sql.matchAll(/create function public\.(\w+)\(/g)].map((m) => m[1]);
  assert.deepEqual(defs, ["community_is_moderator", "moderator_list_reports", "moderator_resolve_report"]);
  const parts = sql.split(/create function /).slice(1);
  for (const part of parts) {
    const body = part.split("$$;")[0];
    assert.match(body, /security definer/);
    assert.match(body, /set search_path = ''/);
    assert.match(body, /private\.moderators/);
    assert.match(body, /auth\.uid\(\)/);
  }
  for (const name of defs) {
    assert.match(sql, new RegExp("revoke all on function public\\." + name + "\\([^;]*from public, anon, authenticated;"));
    assert.match(sql, new RegExp("grant execute on function public\\." + name + "\\([^;]*to authenticated;"));
  }
  assert.doesNotMatch(sql, /\b(drop|truncate|delete from|alter table|create table|create policy)\b/i);
  assert.doesNotMatch(sql, /auth\.users|user_metadata/i);
  assert.match(sql, /perform public\.moderate_user\(v_target, p_action\)/);
  assert.match(sql, /for update/);
});

test("signed-out and regular users do not see or call moderator review", async () => {
  for (const options of [{ signedOut: true }, { moderator: false }]) {
    const h = await setup(options);
    assert.doesNotMatch(h.el.innerHTML, /data-k="reports"|Moderator reports/);
    await h.click("tab", { "data-k": "reports" });
    await h.click("mod-ban", { "data-rid": "r1" });
    await h.click("mod-dismiss", { "data-rid": "r1" });
    assert.doesNotMatch(h.el.innerHTML, /Open reports/);
    assert.equal(h.calls.filter((c) => c.name.startsWith("moderator_")).length, 0);
    if (options.signedOut) assert.equal(h.calls.filter((c) => c.name === "community_is_moderator").length, 0);
  }
});

test("moderator UI stays hidden when the database check fails", async () => {
  const h = await setup({
    moderator: true,
    rpc(name) { if (name === "community_is_moderator") return { data: null, error: { message: "unavailable" } }; }
  });
  assert.doesNotMatch(h.el.innerHTML, /data-k="reports"/);
  assert.match(h.el.innerHTML, /<b>Tester<\/b>/);
});

test("moderators can list and dismiss reports, with untrusted text escaped", async () => {
  const h = await setup({ moderator: true, reports: [report("r1", { username: '<img src=x onerror="bad">' })] });
  assert.match(h.el.innerHTML, /data-k="reports"/);
  await h.click("tab", { "data-k": "reports" });
  assert.match(h.el.innerHTML, /Open reports/);
  assert.match(h.el.innerHTML, /BOS -3\.5/);
  assert.doesNotMatch(h.el.innerHTML, /<img src=x/);
  assert.match(h.el.innerHTML, /&lt;img src=x/);
  await h.click("mod-dismiss", { "data-rid": "r1" });
  const action = h.calls.find((c) => c.name === "moderator_resolve_report");
  assert.deepEqual({ ...action.args }, { p_report_id: "r1", p_action: "dismiss" });
  assert.match(h.el.innerHTML, /Report dismissed/);
  assert.match(h.el.innerHTML, /No open reports/);
});

test("banning and hiding usernames require inline confirmation", async () => {
  const h = await setup({ moderator: true, reports: [report("r1"), report("r2", { target_user_id: "u3", username: "PlayerThree" })] });
  await h.click("tab", { "data-k": "reports" });
  await h.click("mod-ban", { "data-rid": "r1" });
  assert.match(h.el.innerHTML, /Yes, ban user/);
  await h.click("mod-cancel", { "data-rid": "r1" });
  assert.equal(h.calls.filter((c) => c.name === "moderator_resolve_report").length, 0);

  await h.click("mod-ban", { "data-rid": "r1" });
  await h.click("mod-confirm", { "data-rid": "r1" });
  await h.click("mod-hide_username", { "data-rid": "r2" });
  await h.click("mod-confirm", { "data-rid": "r2" });
  assert.deepEqual(
    h.calls.filter((c) => c.name === "moderator_resolve_report").map((c) => [c.args.p_report_id, c.args.p_action]),
    [["r1", "ban"], ["r2", "hide_username"]]
  );
});

test("deleted and protected targets can only be closed", async () => {
  const h = await setup({
    moderator: true,
    reports: [
      report("r1", { target_user_id: null, username: null, pick: null }),
      report("r2", { is_protected: true })
    ]
  });
  await h.click("tab", { "data-k": "reports" });
  assert.match(h.el.innerHTML, /Deleted account or item/);
  assert.doesNotMatch(h.el.innerHTML, /data-comm-act="mod-ban"|data-comm-act="mod-hide_username"/);
  await h.click("mod-reviewed", { "data-rid": "r1" });
  assert.match(h.el.innerHTML, /Report marked as reviewed/);
});

test("report queue loads additional pages with a cursor", async () => {
  const h = await setup({
    moderator: true,
    pages: [
      { reports: [report("r1")], total: 2, has_more: true },
      { reports: [report("r2", { username: "OlderReport" })], total: 2, has_more: false }
    ]
  });
  await h.click("tab", { "data-k": "reports" });
  await h.click("mod-more");
  const last = h.calls.filter((c) => c.name === "moderator_list_reports").pop();
  assert.equal(last.args.p_before_id, "r1");
  assert.equal(last.args.p_before_created_at, "2026-12-28T12:00:00Z");
  assert.match(h.el.innerHTML, /@PlayerTwo/);
  assert.match(h.el.innerHTML, /@OlderReport/);
  assert.doesNotMatch(h.el.innerHTML, /data-comm-act="mod-more"/);
});

test("signing out, switching accounts, or losing access removes moderator data", async () => {
  const h = await setup({ moderator: true });
  await h.click("tab", { "data-k": "reports" });
  await h.click("sign-out");
  assert.doesNotMatch(h.el.innerHTML, /data-k="reports"|@PlayerTwo/);

  const switched = await setup({ moderator: true });
  await switched.click("tab", { "data-k": "reports" });
  await switched.auth({ user: { id: "u9" } });
  assert.doesNotMatch(switched.el.innerHTML, /data-k="reports"|@PlayerTwo/);

  const revoked = await setup({
    moderator: true,
    rpc(name) {
      if (name === "moderator_resolve_report") return { data: null, error: { code: "42501", message: "FORBIDDEN: Moderator access required." } };
    }
  });
  await revoked.click("tab", { "data-k": "reports" });
  await revoked.click("mod-dismiss", { "data-rid": "r1" });
  assert.doesNotMatch(revoked.el.innerHTML, /data-k="reports"|@PlayerTwo/);
});

test("a failed moderation action keeps the report and shows the error", async () => {
  const h = await setup({
    moderator: true,
    rpc(name) {
      if (name === "moderator_resolve_report") return { data: null, error: { message: "REPORT_CLOSED: This report has already been reviewed." } };
    }
  });
  await h.click("tab", { "data-k": "reports" });
  await h.click("mod-dismiss", { "data-rid": "r1" });
  assert.match(h.el.innerHTML, /role="alert">This report has already been reviewed/);
  assert.match(h.el.innerHTML, /@PlayerTwo/);
});
