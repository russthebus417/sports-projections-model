"use strict";
const test = require("node:test"), assert = require("node:assert/strict"), fs = require("node:fs"), path = require("node:path"), vm = require("node:vm");
const read = f => fs.readFileSync(path.join(__dirname, "..", f), "utf8");

function environment(opts = {}) {
  const drawn = [], images = [], handlers = {};
  const gradient = { addColorStop() {} };
  const context = new Proxy({}, {
    get(o, k) {
      if (k in o) return o[k];
      if (k === "measureText") return s => ({ width: Array.from(String(s)).length * 12 });
      if (k === "createLinearGradient" || k === "createRadialGradient") return () => gradient;
      if (k === "fillText") return s => drawn.push(String(s));
      if (k === "drawImage") return img => images.push(img && img.src);
      return typeof k === "string" ? () => {} : undefined;
    },
    set(o, k, v) { o[k] = v; return true; }
  });
  const state = { session: { user: { id: "me" } }, feed: opts.feed || [], gameFeeds: opts.gameFeeds || {}, demoData: null };
  const cards = [];
  function addCard(p) {
    let button = null;
    const meta = {
      querySelector: () => button,
      insertAdjacentHTML(_, html) {
        const attrs = {};
        for (const m of html.matchAll(/([a-z-]+)="([^"]*)"/g)) attrs[m[1]] = m[2];
        button = {
          html, attrs,
          getAttribute: k => attrs[k],
          setAttribute: (k, v) => { attrs[k] = v; },
          hasAttribute: k => k in attrs,
          remove: () => { button = null; },
          closest() { return this; }
        };
      }
    };
    const card = { item: p, querySelector: sel => sel === ".comm-pick-meta" ? meta : null, getAttribute: () => String(p.id), get button() { return button; } };
    cards.push(card);
    return card;
  }
  [...state.feed, ...Object.values(state.gameFeeds).flatMap(g => g.items)].forEach(addCard);
  const overlay = { hidden: true, innerHTML: "", querySelector: () => null };
  const document = {
    readyState: "complete", addEventListener: (type, fn) => { (handlers[type] ||= []).push(fn); },
    querySelector: () => null,
    getElementById: id => id === "flairOverlay" ? overlay : null,
    querySelectorAll: sel => {
      if (sel === ".comm-pick-card[data-pick-id]") return cards.filter(c => c.item.kind !== "parlay");
      if (sel === ".comm-parlay-card[data-parlay-id]") return cards.filter(c => c.item.kind === "parlay");
      return [];
    },
    createElement: () => ({ getContext: () => context, toDataURL: () => "data:image/png;base64,", toBlob: cb => cb({ type: "image/png" }) }),
    body: {}
  };
  class FakeImage {
    set src(v) { this._src = v; this.naturalWidth = 100; this.naturalHeight = 100; Promise.resolve().then(() => this.onload && this.onload()); }
    get src() { return this._src; }
  }
  const host = Object.assign({
    mark: (sport, abbr) => '<span class="match-logo"><img src="https://a.espncdn.com/i/teamlogos/' + sport + '/500/' + String(abbr).toLowerCase() + '.png"></span>',
    playerMark: (sport, team, name) => '<span class="player-media" data-roster="' + sport + ':' + team + '" data-person="' + name.toLowerCase().replace(/ /g, "-") + '"></span>'
  }, opts.host || {});
  const kit = {
    state, esc: String, notify() {}, host: () => host,
    fmtLine: (m, s, l) => m === "total" ? (s === "under" ? "Under " : "Over ") + l : m === "moneyline" ? s + " ML" : s + " " + l,
    fmtPrice: p => Number(p) > 0 ? "+" + p : String(p),
    fmtUnits: n => (n > 0 ? "+" : "") + Number(n).toFixed(2) + "u"
  };
  const ctx = { console, setTimeout, clearTimeout, URL, Intl, Date, document, Image: FakeImage, RussdexCommunity: { _kit: kit }, getComputedStyle: () => ({ fontFamily: "sans-serif" }), MutationObserver: null };
  if (opts.fetch) ctx.fetch = opts.fetch;
  if (opts.pickHit) ctx.RussdexPickHit = opts.pickHit;
  ctx.window = ctx;
  const src = read("community-flair.js").replace("  global.RussdexFlair = {", "  global.__paint = paint;\n  global.RussdexFlair = {");
  vm.runInNewContext(src, ctx);
  const click = target => { for (const fn of handlers.click || []) fn({ target, preventDefault() {}, stopPropagation() {} }); };
  return { f: ctx.RussdexFlair, ctx, state, cards, drawn, images, overlay, paint: ctx.__paint, click };
}

const future = "2099-01-01T00:30:00Z";
function pick(extra = {}) {
  return Object.assign({ id: "p1", user_id: "me", username: "Russ_The_Bus", game_id: "nfl:123", sport: "nfl", away_abbr: "BUF", home_abbr: "MIA", market: "moneyline", side: "BUF", line: null, price: -110, book: "DraftKings", status: "pending", units: 2, start_utc: future }, extra);
}
function makeParlay(n = 3, extra = {}) {
  const legs = Array.from({ length: n }, (_, i) => pick({ id: "l" + i, game_id: "nfl:" + (200 + i), market: "spread", line: -3.5 }));
  return Object.assign({ id: "pa1", kind: "parlay", user_id: "me", username: "Russ_The_Bus", name: "Sunday Special", status: "pending", units: 1, combined_price: 650, legs }, extra);
}
const tick = () => new Promise(r => setTimeout(r, 20));

test("Owners can share pending, live and winning picks and parlays, but nobody else's", async () => {
  const own = pick();
  const live = pick({ id: "live", live: true, live_away_score: 3, live_home_score: 0 });
  const won = pick({ id: "won", status: "won" });
  const lost = pick({ id: "lost", status: "lost" });
  const push = pick({ id: "push", status: "push" });
  const other = pick({ id: "other", user_id: "someone" });
  const pa = makeParlay();
  const paWon = makeParlay(2, { id: "pawon", status: "won" });
  const paOther = makeParlay(2, { id: "paother", user_id: "someone" });
  const paLost = makeParlay(2, { id: "palost", status: "lost" });
  const game = pick({ id: "game" });
  const env = environment({ feed: [own, live, won, lost, push, other, pa, paWon, paOther, paLost], gameFeeds: { g: { items: [game] } } });
  env.paint();
  const shown = Object.fromEntries(env.cards.map(c => [c.item.id, c.button ? c.button.getAttribute("aria-label") : null]));
  assert.deepEqual(shown, { p1: "Share this pick", live: "Share this pick", won: "Share this win", lost: null, push: null, other: null, pa1: "Share this parlay", pawon: "Share this parlay", paother: null, palost: null, game: "Share this pick" });
  env.paint();

  env.click(env.cards[0].button);
  await tick();
  assert.equal(env.overlay.hidden, false);
  assert.match(env.overlay.innerHTML, /Russ_The_Bus picked BUF ML/);
  env.overlay.hidden = true;

  const stale = env.cards[0].button;
  own.status = "lost";
  env.click(stale);
  await tick();
  assert.equal(env.overlay.hidden, true, "a click rechecks whether the pick can still be shared");
  env.paint();
  assert.equal(env.cards[0].button, null);

  env.click(env.cards.find(c => c.item === pa).button);
  await tick();
  assert.equal(env.overlay.hidden, false);
  assert.match(env.overlay.innerHTML, /Sunday Special/);

  env.state.session = null;
  env.paint();
  assert.equal(env.cards.filter(c => c.button).length, 0);
});

test("Pending cards show Eastern time and a locked-in result", () => {
  const env = environment();
  // UTC January 1 is still December 31 in Eastern time.
  const p = pick({ start_utc: "2099-01-01T00:30:00Z" });
  env.f.drawPickCard(p, null);
  for (const s of ["Wed, Dec 31", "7:30 PM", "ET", "LOCKED IN", "2u", "Join the club today"]) assert.ok(env.drawn.includes(s), s + ": " + env.drawn.join(" | "));
  assert.ok(!env.drawn.includes("PENDING"));
  assert.equal(env.f.pickShareText(p), "Russ_The_Bus locked in BUF ML (-110) for BUF @ MIA, starting Wed, Dec 31 at 7:30 PM ET. Join the club today.");

  env.drawn.length = 0;
  env.f.drawPickCard(pick({ start_utc: "2099-07-01T23:00:00Z" }), null);
  assert.ok(env.drawn.includes("7:00 PM"), "daylight saving time is respected");
});

test("A pending pregame pick uses the current live score without changing the feed", async () => {
  let requests = 0;
  const p = pick({ start_utc: "2020-01-01T00:00:00Z", game_status: "live", live: false });
  const env = environment({
    host: { liveScores: () => ({ "nfl:123": { state: "in", a: 14, h: 10, text: "3rd 5:00" } }) },
    fetch: async url => {
      requests++;
      return { ok: true, json: async () => ({ header: { competitions: [{ status: { type: { state: "in", completed: false, shortDetail: "3rd 4:00" } }, competitors: [{ homeAway: "home", score: "10" }, { homeAway: "away", score: "17" }] }] } }) };
    }
  });
  vm.runInNewContext(read("pick-hit-chance.js"), env.ctx);
  await env.f.openPickShare(p);
  await tick();
  assert.equal(requests, 1);
  for (const s of ["LIVE", "17", "10"]) assert.ok(env.drawn.includes(s), s + ": " + env.drawn.join(" | "));
  assert.ok(!env.drawn.includes("LOCKED IN"));
  assert.equal(p.live, false);
  assert.equal(p.live_away_score, undefined);

  // If the live request fails, use the score already on the site.
  const fallback = environment({
    host: { liveScores: () => ({ "nfl:123": { state: "in", a: 14, h: 10, text: "3rd 5:00" } }) },
    fetch: async () => { throw new Error("offline"); }
  });
  await fallback.f.preparePickCard(p);
  assert.ok(fallback.drawn.includes("14") && fallback.drawn.includes("LIVE"));

  const livePick = pick({ live: true, live_away_score: 14, live_home_score: 10 });
  assert.equal(env.f.pickShareText(livePick), "Russ_The_Bus is riding BUF ML (-110) live, and BUF leads MIA 14–10. Join the club today.");
  assert.equal(env.f.pickShareText(Object.assign({}, livePick, { market: "total", side: "over", line: 44.5 })), "Russ_The_Bus is riding Over 44.5 (-110) live in BUF @ MIA, with 24 combined points so far. Join the club today.");
});

test("Parlay cards draw up to eight legs with team logos and player headshots", async () => {
  const pa = makeParlay(8);
  pa.legs[1] = Object.assign({}, pa.legs[1], { sport: "nba", market: "prop", player_name: "Jayson Tatum", player_team: "BOS", stat_key: "points", side: "over", line: 26.5 });
  pa.legs[2] = Object.assign({}, pa.legs[2], { market: "total", side: "under", line: 47.5 });
  pa.legs[3] = Object.assign({}, pa.legs[3], { game_id: pa.legs[0].game_id });
  const env = environment({
    feed: [pa],
    fetch: async () => ({ ok: true, json: async () => ({ athletes: [{ fullName: "Jayson Tatum", headshot: { href: "https://a.espncdn.com/i/headshots/nba/players/full/4065648.png" } }] }) })
  });
  pa.note = "private note";
  const c = await env.f.prepareParlayCard(pa);
  assert.equal(c.width, 1080);
  assert.ok(c.height >= 1440);
  for (const s of ["Sunday Special", "+650 est.", "Jayson Tatum", "Under 47.5", "LOCKED IN", "Join the club today"]) assert.ok(env.drawn.includes(s), s + ": " + env.drawn.join(" | "));
  assert.equal(env.drawn.filter(s => s === "BUF -3.5").length, 6);
  assert.ok(env.images.includes("https://a.espncdn.com/i/headshots/nba/players/full/4065648.png"));
  assert.ok(env.images.includes("https://a.espncdn.com/i/teamlogos/nfl/500/buf.png"));
  assert.ok(env.images.includes("https://a.espncdn.com/i/teamlogos/nfl/500/mia.png"));
  assert.ok(!env.drawn.join(" ").includes("private note"));
  assert.equal(env.f.parlayShareText(pa), 'Russ_The_Bus locked in the 8-leg same-game parlay "Sunday Special" at +650 est., with the first game starting Wed, Dec 31 at 7:30 PM ET. Join the club today.');
});

test("Winning, unnamed and live parlays have matching cards and share text", () => {
  const env = environment();
  const won = makeParlay(2, { name: "", status: "won", net_units: 6.5 });
  won.legs.forEach(l => { l.status = "won"; });
  env.f.drawParlayCard(won, null);
  for (const s of ["2-leg parlay", "+650", "WON", "+6.50u", "Join the club today"]) assert.ok(env.drawn.includes(s), s + ": " + env.drawn.join(" | "));
  assert.equal(env.f.parlayShareText(won), "Russ_The_Bus cashed a 2-leg parlay at +650 for +6.50u. Join the club today.");

  const live = makeParlay(3);
  live.legs[0].status = "won";
  Object.assign(live.legs[1], { live: true, live_away_score: 7, live_home_score: 3 });
  env.drawn.length = 0;
  env.f.drawParlayCard(live, null);
  assert.ok(env.drawn.includes("LIVE"));
  assert.equal(env.f.parlayShareText(live), 'Russ_The_Bus locked in the 3-leg parlay "Sunday Special" at +650. It\'s live now with 1 of 3 legs won. Join the club today.');
});
