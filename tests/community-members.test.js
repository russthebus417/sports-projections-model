"use strict";
const test = require("node:test"), assert = require("node:assert/strict"), fs = require("node:fs"), path = require("node:path"), vm = require("node:vm");
const read = (...p) => fs.readFileSync(path.join(__dirname, "..", ...p), "utf8"), js = read("community.js"), sql = read("supabase", "migrations", "20261231_2_members_and_daily_email.sql"), me = "00000000-0000-0000-0000-000000000001";
const row = (n, x) => Object.assign({ user_id: "00000000-0000-0000-0000-0000000000" + (10 + n), username: "Member" + n, avatar_version: null, badge: null, joined: "2026-12-28T12:00:00Z", wins: 0, losses: 0, pushes: 0, net_units: 0, follower_count: n, member_count: 2 }, x);

async function launch(answers, signedIn = true) {
  const root = { innerHTML: "" }, on = {}, calls = [], profile = { user_id: me, username: "Tester", is_banned: false };
  const table = () => { const o = { maybeSingle: async () => ({ data: profile }), single: async () => ({ data: profile }), then: (f) => Promise.resolve({ data: [] }).then(f) }; ["select", "eq", "neq", "gt", "gte", "lte", "in", "order", "limit"].forEach((k) => { o[k] = () => o; }); return o; };
  const client = { auth: { onAuthStateChange() {}, async getSession() { return { data: { session: signedIn ? { user: { id: me } } : null } }; } }, from: table, async rpc(n, a) { calls.push([n, a]); const v = answers[n]; return typeof v === "function" ? v(a) : v || { data: [] }; } };
  const ctx = { console, URLSearchParams, Intl, setInterval() {}, setTimeout: (f, ms) => (ms >= 5000 ? 0 : setTimeout(f, 0)), clearTimeout, document: { hidden: false, addEventListener(k, f) { on[k] = f; }, getElementById: (id) => id === "communityRoot" ? root : null, querySelector: () => null, querySelectorAll: () => [], createElement: () => ({ setAttribute() {}, style: {} }), head: { appendChild() {} }, body: { appendChild() {} } }, localStorage: { getItem: () => null, setItem() {}, removeItem() {} }, location: { hash: "", href: "" } };
  ctx.window = ctx; ctx.supabase = { createClient: () => client }; vm.runInNewContext(js, ctx);
  const wait = () => new Promise((r) => setTimeout(r, 15));
  await ctx.RussdexCommunity.mount(null, { tab: "members" }); await wait();
  return { root, calls, wait, input: async (value) => { on.input({ target: { id: "commMemberSearch", value } }); await wait(); }, tap: async (act, x) => { const at = Object.assign({ "data-comm-act": act }, x); on.click({ target: { closest: () => ({ getAttribute: (k) => at[k] ?? null }) }, preventDefault() {}, stopPropagation() {} }); await wait(); } };
}

test("the members page lists public details, sorts, searches and loads more", async () => {
  const a = await launch({ get_members: (q) => ({ data: q.p_offset ? [row(2)] : [row(1, { username: "<b>x", wins: 3, losses: 1, net_units: 1.5 })] }), get_daily_email: { data: false } });
  assert.match(a.root.innerHTML, /&lt;b&gt;x/); assert.doesNotMatch(a.root.innerHTML, /<b>x/); assert.match(a.root.innerHTML, /3–1/); assert.match(a.root.innerHTML, /1 follower</);
  await a.tap("more-members"); assert.match(a.root.innerHTML, /Member2/); assert.match(a.root.innerHTML, /No graded picks/); assert.doesNotMatch(a.root.innerHTML, /more-members/);
  await a.tap("sort-members", { "data-k": "picks" }); await a.input(" tes "); const last = a.calls.filter((c) => c[0] === "get_members").pop()[1];
  assert.deepEqual([last.p_sort, last.p_search, last.p_offset], ["picks", "tes", 0]);
});
test("the daily email is off until asked for, and a failed save says so", async () => {
  let fail = false; const a = await launch({ get_members: { data: [] }, get_daily_email: { data: false }, set_daily_email: (q) => fail ? { error: { message: "down" } } : { data: q.p_on } });
  assert.match(a.root.innerHTML, /Email me daily/); assert.match(a.root.innerHTML, /haven't started yet/); assert.equal(a.calls.filter((c) => c[0] === "set_daily_email").length, 0);
  await a.tap("daily-email"); assert.match(a.root.innerHTML, /You're signed up/); fail = true; await a.tap("daily-email"); assert.match(a.root.innerHTML, /You're signed up/); assert.match(a.root.innerHTML, /role="alert">down/);
});
test("signed out, or before the database update, nothing breaks", async () => {
  const out = await launch({ get_members: { data: [row(1)] } }, false); assert.match(out.root.innerHTML, /Member1/); assert.doesNotMatch(out.root.innerHTML, /Daily email|toggle-follow/); assert.ok(!out.calls.some((c) => c[0] === "get_daily_email"));
  const none = { error: { code: "PGRST202", message: "no function" } }, old = await launch({ get_members: none, get_daily_email: none }); assert.match(old.root.innerHTML, /isn't on yet/); assert.doesNotMatch(old.root.innerHTML, /Daily email/);
  await old.tap("sort-members", { "data-k": "name" }); assert.equal(old.calls.filter((c) => c[0] === "get_daily_email").length, 1, "asked once, not on every redraw");
});
test("the database keeps the email list private", () => {
  assert.match(sql, /revoke all on private\.email_subscriptions from public, anon, authenticated/); assert.match(sql, /enable row level security/); assert.match(sql, /daily boolean not null default false/);
  const members = sql.slice(sql.indexOf("get_members"), sql.indexOf("-- 2.")); assert.match(members, /security invoker/); assert.doesNotMatch(members, /auth\.users|\bemail_/); assert.match(members, /not pr\.is_banned/);
  const page = read("unsubscribe.html"); assert.match(page, /b\.onclick/); assert.match(page, /sb_publishable_/); assert.doesNotMatch(page, /service_role|sb_secret/); assert.match(read("privacy.html"), /Daily email, only if you turn it on/);
});
