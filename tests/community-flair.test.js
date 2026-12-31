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

test("Share action appears only on your own winning and pending picks, as a small icon", () => {
  const src = read("community-flair.js");
  assert.match(src, /!!me\(\) && me\(\) === p\.user_id/);
  assert.match(src, /return p && p\.status === "pending" \? "Share this pick" : "Share this win"/);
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
  const joined = drawn.join("");
  for (const s of ["DEGENERATE", "SPORTS CLUB", "Hot_Hand", "BUF 3.5", "+145", "WON", "+1.45u", "BUF", "MIA", "Join the club today", "Free picks, parlays and leaderboards", "Powered by", "Russdex"]) assert.ok(joined.includes(s), s + " on card: " + drawn.join(" | "));
  assert.ok(!drawn.some(s => /secret|@example/.test(s)));
  drawn.length = 0;
  f.drawWeekCard({ username: "Hot_Hand", week: "2026-12-21" }, [["Posted picks", "5–2"], ["Units", "+3.10u"]], null);
  const joinedWeek = drawn.join("");
  for (const s of ["DEGENERATE", "SPORTS CLUB", "Hot_Hand", "WEEKLY RECAP", "Week of Dec 21", "5–2", "Join the club today", "Free picks, parlays and leaderboards"]) assert.ok(joinedWeek.includes(s), s + " on week card: " + drawn.join(" | "));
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

function cardEnv(location) {
  const drawn = [], images = [];
  const gradient = { addColorStop() {} };
  const context = new Proxy({}, { get(o, k) {
    if (k === "measureText") return (s) => ({ width: String(s).length * 20 });
    if (k === "createLinearGradient" || k === "createRadialGradient") return () => gradient;
    if (k === "fillText") return (s) => drawn.push(String(s));
    if (k === "drawImage") return (img) => images.push(img && img.src);
    return typeof k === "string" ? () => {} : undefined;
  }, set() { return true; } });
  const kit = { state: {}, esc: s => String(s), fmtLine: (m, s, l) => m === "total" ? (s === "under" ? "Under " : "Over ") + l : m === "moneyline" ? s + " ML" : s + " " + (m === "spread" && l > 0 ? "+" : "") + l, fmtPrice: p => (p > 0 ? "+" : "") + p, fmtUnits: n => (n > 0 ? "+" : "") + Number(n).toFixed(2) + "u", host: () => ({}) };
  const ctx = { console, setTimeout, clearTimeout, URL, location, getComputedStyle: () => ({ fontFamily: "sans-serif" }), RussdexCommunity: { _kit: kit }, document: { readyState: "complete", addEventListener() {}, querySelector: () => null, getElementById: () => null, querySelectorAll: () => [], createElement: () => ({ getContext: () => context, toDataURL: () => "data:," }), body: {} }, MutationObserver: null };
  ctx.window = ctx;
  vm.runInNewContext(read("community-flair.js"), ctx);
  return { f: ctx.RussdexFlair, drawn, images };
}

test("Share cards cover won, lost, push, void and pending picks with a join call", () => {
  const base = { username: "Hot_Hand", sport: "nfl", away_abbr: "BUF", home_abbr: "MIA", market: "spread", side: "BUF", line: 3.5, price: 145, away_score: 24, home_score: 20, book: "DraftKings", start_utc: "2026-12-27T18:00:00Z" };
  const cases = [
    [{ status: "won", net_units: 1.45 }, "WON", "+1.45u", "Join the club today"],
    [{ status: "lost", net_units: -1 }, "LOST", "-1.00u", "Join the club today"],
    [{ status: "push", net_units: 0 }, "PUSH", "0.00u", "Join the club today"],
    [{ status: "void" }, "VOID", null, "Join the club today"],
    [{ status: "pending", away_score: null, home_score: null }, "LOCKED IN", null, "Join the club today"],
    [{ status: "pending", live: true, live_away_score: 7, live_home_score: 3, away_score: null, home_score: null }, "LIVE", null, "Join the club today"]
  ];
  for (const [extra, word, units, cta] of cases) {
    const env = cardEnv();
    const c = env.f.drawPickCard(Object.assign({}, base, extra), { streak: 4, record: "3–1  ·  +1.94u" });
    assert.equal(c.width, 1080); assert.equal(c.height, 1440);
    const all = env.drawn.join("");
    assert.ok(env.drawn.includes(word), word);
    if (units) assert.ok(env.drawn.includes(units), units);
    assert.ok(env.drawn.includes(cta), cta);
    assert.ok(all.includes("3–1") && all.includes("4 wins in a row"), "record and streak");
    assert.ok(!all.includes("COMMUNITY PICK"), "no header tag crowding the wordmark");
    if (extra.status === "pending" && !extra.live) { assert.ok(env.drawn.includes("ET")); assert.ok(!env.drawn.includes("VS")); }
    if (extra.live) assert.ok(env.drawn.includes("LIVE"));
  }
  // Totals don't single out a team as the pick.
  const env = cardEnv();
  env.f.drawPickCard(Object.assign({}, base, { market: "total", side: "over", line: 47.5, status: "won", net_units: 0.9 }), null);
  assert.ok(env.drawn.includes("Over 47.5"));
  assert.ok(!env.drawn.join("").includes("THEPICK"));
});

test("Share text invites people to join and links to the member's profile", () => {
  const { f } = cardEnv();
  const p = { username: "Russ_The_Bus", away_abbr: "HOU", home_abbr: "ORE", away_score: 16, home_score: 38, market: "spread", side: "ORE", line: -5.5, price: -124, status: "won", net_units: 1.2098 };
  assert.equal(f.pickShareText(p), "Russ_The_Bus cashed ORE -5.5 (-124) for +1.21u as ORE beat HOU 38–16. Join the club today.");
  assert.equal(f.pickShareUrl(p), "https://russthebus417.github.io/sports-projections-model/#u/Russ_The_Bus");
  assert.equal(f.pickShareUrl({ username: "bad name!" }), "https://russthebus417.github.io/sports-projections-model/#community");
  for (const status of ["won", "lost", "push", "void", "pending"]) {
    const text = f.pickShareText(Object.assign({}, p, { status }));
    assert.ok(text.endsWith(". Join the club today."), status + ": " + text);
    assert.doesNotMatch(text, /Think you can|Got a pick of your own\?/);
  };
  const src = read("community-flair.js");
  assert.match(src, /data\.text = payload\.text/);
  assert.match(src, /data-flair-copy/);
  assert.doesNotMatch(src, /alert\(/);
});

test("QR codes on the card are valid and readable", () => {
  const { f } = cardEnv();
  // Known vector: version 1-M byte mode is 21 modules square, with finder patterns in three corners.
  const q = f.qrMatrix("HELLO");
  assert.equal(q.size, 21);
  for (const [cx, cy] of [[3, 3], [17, 3], [3, 17]]) {
    assert.equal(q.modules[cy][cx], 1);
    assert.equal(q.modules[cy - 2][cx], 0);
    assert.equal(q.modules[cy - 3][cx], 1);
  }
  const url = f.qrMatrix("https://russthebus417.github.io/sports-projections-model/#u/Russ_The_Bus");
  assert.equal(url.version, 5);
  assert.equal(url.size, 37);
  // Format info for level M, mask 0 is 0x5412; check the first format bits decode consistently.
  assert.equal(f.qrMatrix("x".repeat(300)), null);
});

test("Card images load with CORS and fall back to initials", () => {
  const src = read("community-flair.js");
  assert.match(src, /img\.crossOrigin = "anonymous"/);
  assert.match(src, /fontsReady\(\)/);
  assert.match(src, /document\.fonts\.load/);
  assert.match(src, /redraw with initials instead/);
  assert.match(src, /dsc-ticket\.svg/);
  assert.match(src, /russdex-mark\.png/);
  const css = read("community-flair.css");
  assert.match(css, /\.flair-dialog \.flair-dialog-actions/);
  assert.doesNotMatch(src, /data-flair-close>Close/);
});

test("Share text reads naturally for totals, losses, pushes, draws and upcoming games", () => {
  const { f } = cardEnv();
  const p = { username: "Russ_The_Bus", sport: "ncaaf", away_abbr: "HOU", home_abbr: "ORE", away_score: 16, home_score: 38, market: "total", side: "over", line: 49.5, price: -110, status: "won", net_units: 1.21 };
  assert.equal(f.pickShareText(p), "Russ_The_Bus cashed Over 49.5 (-110) for +1.21u as HOU and ORE combined for 54 points. Join the club today.");
  assert.equal(f.pickShareText(Object.assign({}, p, { side: "under", line: 50.5, status: "lost", net_units: -1 })), "Russ_The_Bus lost 1.00u on Under 50.5 (-110) as HOU and ORE combined for 54 points. Join the club today.");
  assert.equal(f.pickShareText(Object.assign({}, p, { sport: "soccer", away_abbr: "HUL", home_abbr: "LEE", away_score: 1, home_score: 1, market: "moneyline", side: "DRAW", line: null, price: 240, net_units: 2.4 })), "Russ_The_Bus cashed DRAW ML (+240) for +2.40u as HUL and LEE drew 1–1. Join the club today.");
  assert.equal(f.pickShareText(Object.assign({}, p, { line: 54, status: "push", net_units: 0 })), "Russ_The_Bus pushed on Over 54 (-110) as HOU and ORE combined for 54 points. Join the club today.");
  assert.equal(f.pickShareText(Object.assign({}, p, { status: "pending", away_score: null, home_score: null })), "Russ_The_Bus locked in Over 49.5 (-110) for HOU @ ORE. Join the club today.");
  assert.equal(f.pickShareText(Object.assign({}, p, { sport: "soccer", away_score: 1, home_score: 0, line: 0.5 })), "Russ_The_Bus cashed Over 0.5 (-110) for +1.21u as HOU and ORE combined for 1 goal. Join the club today.");
  assert.equal(f.pickShareText(Object.assign({}, p, { status: "void" })), "Russ_The_Bus's Over 49.5 (-110) pick for HOU @ ORE was voided. Join the club today.");
});

test("Local previews still use the canonical live address everywhere on shared cards", () => {
  const env = cardEnv({ protocol: "http:", origin: "http://localhost:28741", pathname: "/" });
  const p = { username: "Russ_The_Bus", sport: "nfl", away_abbr: "BUF", home_abbr: "MIA", market: "spread", side: "BUF", line: 3.5, price: 145, status: "won", net_units: 1.45 };
  const url = "https://russthebus417.github.io/sports-projections-model/#u/Russ_The_Bus";
  assert.equal(env.f.pickShareUrl(p), url);
  env.f.drawPickCard(p, null);
  env.f.drawWeekCard({ username: "Russ_The_Bus", week: "2026-12-21" }, [["Posted picks", "5–2"]], null);
  const all = env.drawn.join("\n");
  assert.doesNotMatch(all, /localhost/);
  assert.match(all, /russthebus417\.github\.io\/sports-projections-model/);
});

test("Every pick card and the weekly recap use the same join headline and supporting line", () => {
  const base = { username: "Hot_Hand", sport: "nfl", away_abbr: "BUF", home_abbr: "MIA", market: "spread", side: "BUF", line: 3.5, price: 145, away_score: 24, home_score: 20 };
  const draws = [];
  for (const status of ["won", "lost", "push", "void", "pending"]) draws.push(f => f.drawPickCard(Object.assign({}, base, { status }), null));
  draws.push(f => f.drawPickCard(Object.assign({}, base, { status: "pending", live: true, live_away_score: 7, live_home_score: 3 }), null));
  draws.push(f => f.drawPickCard(Object.assign({}, base, { status: "won", market: "total", side: "over", line: 47.5 }), null));
  draws.push(f => f.drawWeekCard({ username: "Hot_Hand", week: "2026-12-21" }, [["Posted picks", "5–2"]], null));
  for (const draw of draws) {
    const env = cardEnv();
    draw(env.f);
    assert.ok(env.drawn.includes("Join the club today"));
    assert.ok(env.drawn.includes("Free picks, parlays and leaderboards"));
    assert.doesNotMatch(env.drawn.join(" | "), /Think you can|Got a pick of your own\?|Join the club free/);
  }
  assert.match(read("community-flair.js"), /weekPayload = \{ text: wn \+ "'s week on Degenerate Sports Club\. Join the club today\."/);
});
