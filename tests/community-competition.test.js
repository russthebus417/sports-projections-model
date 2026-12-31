const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const root = path.resolve(__dirname, "..");
const read = (f) => fs.readFileSync(path.join(root, f), "utf8");
const competeJs = read("community-compete.js");
const communityJs = read("community.js");
const gamesJs = read("games.js");
const sql = read("supabase/migrations/20261229_2_competition.sql");
const css = read("styles.css");

test("competition script is loaded on demand with the shared cache version", () => {
  assert.match(communityJs, /"\.\/community-compete\.js" \+ \(v \? v\[0\] : ""\)/);
  assert.doesNotMatch(read("index.html"), /community-compete\.js/);
  const versions = new Set([...(read("index.html") + read("manifest.json")).matchAll(/\?v=([a-z0-9-]+)/g)].map((m) => m[1]));
  assert.equal(versions.size, 1);
});

test("duels and bad beats live in one Community sub-tab, and the ladder lives in Leaderboard", () => {
  const tabs = [...communityJs.matchAll(/data-comm-act="tab" data-k="([a-z]+)"/g)].map((m) => m[1]);
  assert.deepEqual(tabs, ["latest", "following", "games", "leaderboard", "compete", "members", "reports"]);
  assert.match(communityJs, /cstate\.tab === "compete" && !cstate\.userFilter/);
  assert.match(communityJs, /compete\(\)\.leaderboardHtml\(\)/);
  assert.doesNotMatch(read("index.html"), /data-view="compete"/);
});

test("crowns are small marks next to usernames in the feed, leaderboard and profiles", () => {
  assert.equal((communityJs.match(/crownMark\((?:p|r|u)\.user_id\)/g) || []).length, 3);
  assert.match(css, /\.cx-crown-ico \{ width: 17px/);
});

test("challenge is offered from another person's profile and from the rival view", () => {
  assert.match(communityJs, /compete\(\)\.profileAction\(u\.username, own\)/);
  assert.match(gamesJs, /RussdexCompete\.rivalButton\(d\)/);
});

test("competition UI avoids forbidden words and secret keys", () => {
  for (const src of [competeJs, communityJs]) {
    assert.doesNotMatch(src, /\b(paper|bankroll|stake)\b/i);
    assert.doesNotMatch(src, /service_role|sb_secret_/i);
  }
});

test("crown and badge styling avoids the data colors green, red and yellow", () => {
  const block = css.slice(css.indexOf("/* Community: duels, weekly crowns"));
  assert.ok(block.length > 100);
  const decor = block.split("\n").filter((l) => /crown|beat\.crowned|zone/i.test(l)).join("\n");
  assert.doesNotMatch(decor, /var\(--(good|bad|warn)\)|green|red|yellow/i);
  assert.match(block, /#f0c75e/);
});

function loadCompete() {
  const ctx = { console, document: { addEventListener() {} } };
  ctx.window = ctx;
  ctx.globalThis = ctx;
  vm.runInNewContext(read("community.js").split("// End community ranking")[0] + "\n" + competeJs, ctx);
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const state = {
    demoData: { compete: { crowns: { holder: { user_id: "u1", username: "Ace", week: "2026-12-21" } } } },
    session: { user: { id: "me" } },
    profile: { user_id: "me", username: "Me" },
    tab: "compete"
  };
  ctx.RussdexCompete.start({
    state, esc, avatar: () => "", host: () => ({}), fmtLine: (m, s) => s, fmtPrice: (p) => String(p), fmtUnits: (u) => String(u),
    humanizeError: (m) => m, notify() {}, overlay: () => ({})
  });
  return { X: ctx.RussdexCompete, state };
}

test("the crown shows only next to the current holder", () => {
  const { X } = loadCompete();
  assert.match(X.crown("u1"), /cx-crown/);
  assert.equal(X.crown("u2"), "");
  assert.equal(X.crown(null), "");
});

test("usernames are escaped in duel lists and bad beats", () => {
  const { X, state } = loadCompete();
  const evil = '<img src=x onerror=alert(1)>';
  state.demoData.compete.duels = { duels: [{ id: "d1", day: "2026-12-30", status: "active", role: "challenger",
    challenger: { user_id: "me", username: "Me" }, opponent: { user_id: "u9", username: evil }, picks: [] }], days: [] };
  X.onDemo();
  const duels = X.pageHtml();
  assert.doesNotMatch(duels, /<img src=x/);
  assert.match(duels, /&lt;img src=x/);
  state.demoData.compete.view = "beats";
  X.onDemo();
  state.demoData.compete.beats = { week: "2026-12-28", current: true, beats: [{ pick_id: "b1", username: evil, user_id: "u9", label: evil, market: "spread", side: "NE", line: 3, price: -110, votes: 1 }] };
  const beats = X.pageHtml();
  assert.doesNotMatch(beats, /<img src=x/);
});

test("migration keeps new tables private with RLS and locks down function execution", () => {
  for (const tbl of ["duels", "duel_picks", "weekly_crowns", "season_divisions", "season_results", "bad_beats", "bad_beat_votes", "bad_beat_crowns"]) {
    assert.match(sql, new RegExp("alter table private\\." + tbl + " enable row level security"));
  }
  assert.doesNotMatch(sql, /create table (if not exists )?public\./);
  const definers = (sql.match(/security definer/g) || []).length;
  const paths = (sql.match(/set search_path = ''/g) || []).length;
  assert.ok(paths >= definers, "every function fixes search_path");
  assert.match(sql, /private\.player\(\)/);
  for (const fn of ["challenge_duel", "respond_duel", "set_duel_pick", "remove_duel_pick", "vote_bad_beat", "get_duels"]) {
    assert.match(sql, new RegExp("grant execute on function public\\." + fn + "\\([^)]*\\) to authenticated;"));
    assert.doesNotMatch(sql, new RegExp("grant execute on function public\\." + fn + "\\([^)]*\\) to anon"));
  }
  assert.match(sql, /cron\.schedule\(\s*'russdex-competition'/);
  assert.doesNotMatch(sql, /sync_russdex_from_github|grade_pending_picks\(\)\s*returns|create or replace function public\.(post_pick|get_leaderboard|get_community_feed)/);
});

test("duel rules: locked quote lines, three picks, limits, expiry and grading tiebreak", () => {
  assert.match(sql, /from public\.quotes where game_id = p_game_id and market = p_market and side = p_side for share/);
  assert.match(sql, /PRICE_CHANGED/);
  assert.match(sql, /v_count >= 3/);
  assert.match(sql, /private\.duel_open_count\(v_uid\) >= 3/);
  assert.match(sql, /DUEL_DAILY/);
  assert.match(sql, /expires_at <= now\(\)/);
  assert.match(sql, /a\.w <> b\.w/);
  assert.match(sql, /a\.u <> b\.u/);
  assert.match(sql, /is_banned/);
});

test("weekly crowns use Monday-to-Sunday Eastern weeks and the leaderboard minimum", () => {
  assert.match(sql, /extract\(isodow from p\)::int - 1/);
  assert.match(sql, /having count\(\*\) >= 10/);
  assert.match(sql, /private\.et_day/);
});

test("bad beat cards are full-width lists without default ordered-list indentation", () => {
  assert.match(competeJs, /<ol class="cx-beats">/);
  const rule = css.match(/\.cx-beats \{([^}]*)\}/);
  assert.ok(rule);
  assert.match(rule[1], /margin: 0;/);
  assert.match(rule[1], /padding: 0;/);
  assert.match(rule[1], /list-style: none;/);
});

test("bad beats recheck current results so corrected scores cannot leave pushes listed", () => {
  const fix = read("supabase/migrations/20261229_4_bad_beat_current_results.sql");
  const fns = fix.split("create or replace function ").slice(1);
  assert.deepEqual(fns.map((f) => f.slice(0, f.indexOf("("))), [
    "private.collect_bad_beats", "private.award_bad_beat", "public.get_bad_beats", "public.vote_bad_beat"
  ]);
  for (const f of fns) {
    assert.match(f, /private\.grade_side\([^)]*\) = 'lost'/);
    assert.match(f, /p\.status = 'lost'/);
    assert.match(f, /security definer set search_path = ''/);
  }
  for (const f of fns.slice(1)) {
    assert.match(f, /not gr\.is_void/);
    assert.match(f, /private\.bad_beat_margin\([^)]*\) is not null/);
  }
});

test("duel scoring: highest net units wins, wins break a tie, then a draw", () => {
  const fix = read("supabase/migrations/20261229_4_duel_scoring.sql");
  const fns = fix.split("create or replace function ").slice(1);
  assert.deepEqual(fns.map((f) => f.slice(0, f.indexOf("("))), ["private.settle_duels"]);
  assert.match(fix, /security definer set search_path = ''/);
  assert.match(fix, /revoke all on function private\.settle_duels\(\) from public, anon, authenticated;/);
  const unitsFirst = fix.indexOf("elsif a.u <> b.u then");
  const winsSecond = fix.indexOf("elsif a.w <> b.w then");
  assert.ok(unitsFirst > 0 && winsSecond > unitsFirst);
  assert.match(fix, /coalesce\(sum\(net_units\), 0\) u/);
  // Grading already pays each win at its locked price, one unit risked.
  assert.match(sql, /net_units = private\.price_units\(x\.new_status, dp\.price\)/);
  const priceUnits = read("supabase/migrations/20261228_4_profiles.sql");
  assert.match(priceUnits, /when 'won' then round\(case when p_price > 0 then p_price \/ 100\.0 else 100\.0 \/ \(-p_price\) end, 4\) when 'lost' then -1 when 'push' then 0/);
});

test("duel scores show net units with the W-L record underneath", () => {
  assert.match(competeJs, /<strong>" \+ esc\(units\(netOf\(mine\)\)\)/);
  assert.match(competeJs, /<small class=\\"cx-wl\\">" \+ wl\(mine\)/);
  assert.match(competeJs, /function wl\(list\) \{ return wins\(list\)/);
  assert.match(competeJs, /The most net units takes it, and wins break a tie\./);
  assert.doesNotMatch(competeJs, /Most wins takes it/);
});
