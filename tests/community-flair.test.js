"use strict";
// Badge finishes, hot streak flames and brag cards.
const test = require("node:test"), assert = require("node:assert/strict"), fs = require("node:fs"), path = require("node:path"), vm = require("node:vm");
const read = f => fs.readFileSync(path.join(__dirname, "..", f), "utf8");

const communitySrc = read("community.js").replace("  var localHost = \"\";", "  global.__test = {badgeIcon,badgesHtml,profileBadgeStrip,renderProfile,renderPickCard,cstate};\n  var localHost = \"\";");
function community() {
  const ctx = { console, setInterval() {}, document: { hidden: false, addEventListener() {}, getElementById: () => null, querySelector: () => null } };
  ctx.window = ctx; vm.runInNewContext(communitySrc, ctx); return ctx.__test;
}
function flair() {
  const ctx = { console };
  ctx.window = ctx; vm.runInNewContext(read("community-flair.js"), ctx); return ctx;
}

test("Badge tiers: bronze, silver, gold for one-time badges, holo for the top tier", () => {
  const t = community();
  assert.match(t.badgeIcon("streak", 1, 3), /comm-badge-icon bronze/);
  assert.match(t.badgeIcon("streak", 2, 3), /comm-badge-icon silver/);
  assert.match(t.badgeIcon("streak", 3, 3), /comm-badge-icon holo/);
  assert.match(t.badgeIcon("founder", 1, 1), /comm-badge-icon gold/);
  assert.match(t.badgeIcon("streak", 0, 3), /comm-badge-icon none/);
  // The small badge beside a name keeps its gold look and stays small.
  assert.match(t.badgeIcon("russdex", 3, 1, "sm"), /comm-badge-icon gold sm/);
  const html = t.badgesHtml({ badge: "" }, [{ id: "streak", value: 10, goals: [3, 5, 10] }, { id: "first", value: 1, goals: [1] }], false);
  assert.match(html, /comm-tier-label holo">holo/);
  assert.match(html, /comm-tier-label gold">Earned/);
});

test("Flair files load from community.js with the shared version, and add no tabs", () => {
  const src = read("community.js");
  assert.match(src, /community-flair\.js/);
  assert.match(read("community-flair.js"), /community-flair\.css/);
  assert.doesNotMatch(read("community-flair.js"), /comm-subtabs|data-comm-act="tab"/);
  const versions = [...(read("index.html") + read("manifest.json")).matchAll(/\?v=(r\d+)/g)].map(m => m[1]);
  assert.ok(versions.length >= 2 && new Set(versions).size === 1, "index.html and manifest.json share one version");
});

test("Badge CSS uses metallic gold and holo foil, keeps shimmer off small badges and feeds, and respects reduced motion", () => {
  const css = read("community-flair.css");
  assert.match(css, /\.comm-badge-icon\.gold \{[^}]*\}/s);
  assert.match(css, /conic-gradient/);
  assert.match(css, /#fff1b0/);
  assert.match(css, /\.comm-badge-icon\.sm::after[^{]*\{ display: none; \}/);
  assert.match(css, /@media \(prefers-reduced-motion: reduce\)/);
  assert.match(css, /@keyframes flair-shimmer \{\s*[^}]*transform/);
  assert.doesNotMatch(css, /animation:[^;]*(width|height|top|left|margin)/);
  // No green or red badge finishes.
  const badgeRules = css.split("\n").filter(l => /comm-badge-icon\.(bronze|silver|gold|holo)/.test(l)).join("\n");
  assert.doesNotMatch(badgeRules, /--good|--bad|#62dda8|#ff8e9d/i);
  // Team frames don't hide or restyle the logos themselves.
  assert.doesNotMatch(css, /comm-profile-teams[^{]*img[^{]*\{[^}]*(display:\s*none|visibility:\s*hidden|filter)/);
  assert.match(css, /\.comm-profile-teams button\.main/);
});

test("Flames show only for 3 or more wins in a row, with the count", () => {
  const ctx = flair();
  // Without a page, the file exits quietly.
  assert.equal(ctx.RussdexFlair, undefined);
  const src = read("community-flair.js");
  const m = /var STREAK_MIN = (\d+)/.exec(src);
  assert.equal(m[1], "3");
  assert.match(src, /if \(n < STREAK_MIN\) return ""/);
  assert.match(src, /wins in a row/);
  assert.match(src, /get_hot_streaks/);
  assert.match(src, /PGRST202/);
});

test("Share action appears only on your own winning picks, as a small icon", () => {
  const src = read("community-flair.js");
  assert.match(src, /p\.status === "won" && me\(\) && me\(\) === p\.user_id/);
  assert.match(src, /aria-label="Share this win"/);
  assert.match(src, /navigator\.canShare/);
  assert.match(src, /a\.download = name/);
  assert.doesNotMatch(src, /email/i);
});

test("Brag cards draw the logo, username, pick and result without private data", () => {
  const drawn = [];
  const gradient = { addColorStop() {} };
  const context = new Proxy({}, { get(o, k) {
    if (k === "measureText") return () => ({ width: 100 });
    if (k === "createLinearGradient" || k === "createRadialGradient") return () => gradient;
    if (k === "fillText") return (s) => drawn.push(String(s));
    return typeof k === "string" ? () => {} : undefined;
  }, set() { return true; } });
  const kit = { state: {}, esc: s => String(s), fmtLine: (m, s, l) => s + " " + l, fmtPrice: p => (p > 0 ? "+" : "") + p, fmtUnits: n => (n > 0 ? "+" : "") + Number(n).toFixed(2) + "u", host: () => ({}) };
  const ctx = { console, setTimeout, clearTimeout, getComputedStyle: () => ({ fontFamily: "sans-serif" }), RussdexCommunity: { _kit: kit }, document: { readyState: "complete", addEventListener() {}, querySelector: () => null, getElementById: () => null, querySelectorAll: () => [], createElement: () => ({ getContext: () => context }), body: {} }, MutationObserver: null };
  ctx.window = ctx;
  vm.runInNewContext(read("community-flair.js"), ctx);
  const f = ctx.RussdexFlair;
  assert.ok(f);
  f.drawPickCard({ username: "Hot_Hand", away_abbr: "BUF", home_abbr: "MIA", market: "spread", side: "BUF", line: 3.5, price: 145, status: "won", net_units: 1.45, book: "DraftKings", start_utc: "2026-12-27T18:00:00Z", email: "secret@example.com" }, null);
  for (const s of ["Degenerate Sports Club", "Hot_Hand", "BUF 3.5  +145", "WON", "BUF @ MIA"]) assert.ok(drawn.includes(s), s + " on card: " + drawn.join(" | "));
  assert.ok(!drawn.some(s => /secret|@example/.test(s)));
  drawn.length = 0;
  f.drawWeekCard({ username: "Hot_Hand", week: "2026-12-21" }, [["Posted picks", "5–2"], ["Units", "+3.10u"]], null);
  for (const s of ["Degenerate Sports Club", "Hot_Hand", "WEEKLY RECAP", "Week of Dec 21", "5–2"]) assert.ok(drawn.includes(s), s + " on week card: " + drawn.join(" | "));
  assert.equal(f.flameHtml(2), "");
  assert.match(f.flameHtml(4), /flair-flame" .*4 wins in a row.*<b>4<\/b>/);
  assert.match(f.flameHtml(6), /flair-flame hot/);
  assert.deepEqual(JSON.parse(JSON.stringify(f.recapLinesFromAlt("Posted picks: 5–2. Units: +3.10u"))), [["Posted picks", "5–2"], ["Units", "+3.10u"]]);
});

test("Streak migration is additive, read-only and locked down", () => {
  const sql = read("supabase/migrations/20261229_1_flair.sql");
  assert.match(sql, /create or replace function public\.get_hot_streaks\(p_user_ids uuid\[\]\)/);
  assert.match(sql, /security invoker set search_path = ''/);
  assert.match(sql, /revoke all on function public\.get_hot_streaks\(uuid\[\]\) from public;/);
  assert.match(sql, /grant execute on function public\.get_hot_streaks\(uuid\[\]\) to anon, authenticated;/);
  assert.match(sql, /not pr\.is_banned/);
  assert.doesNotMatch(sql, /\b(insert|update|delete|drop|alter|truncate)\b/i);
  assert.doesNotMatch(sql, /security definer/i);
});

test("Flair text never uses the reserved words", () => {
  for (const f of ["community-flair.js", "community-flair.css"]) assert.doesNotMatch(read(f), /\b(paper|bankroll|stake)\b/i, f);
});
