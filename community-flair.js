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

  function canShareItem(p) {
    return !!p && (p.status === "won" || p.status === "pending") && !!me() && me() === p.user_id;
  }
  function pickById(id) {
    var list = S.feed || [];
    for (var i = 0; i < list.length; i++) if (list[i] && list[i].kind !== "parlay" && String(list[i].id) === String(id)) return list[i];
    var gf = S.gameFeeds || {};
    for (var k in gf) { var items = (gf[k] && gf[k].items) || []; for (var j = 0; j < items.length; j++) if (items[j] && items[j].kind !== "parlay" && String(items[j].id) === String(id)) return items[j]; }
    return null;
  }
  function parlayById(id) {
    var list = (S.feed || []).concat(S.fresh || []);
    var gf = S.gameFeeds || {};
    for (var k in gf) list = list.concat((gf[k] && gf[k].items) || []);
    for (var i = 0; i < list.length; i++) if (list[i] && list[i].kind === "parlay" && String(list[i].id) === String(id)) return list[i];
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

  function shareLabel(p, parlay) {
    if (parlay) return "Share this parlay";
    return p && p.status === "pending" ? "Share this pick" : "Share this win";
  }
  function shareBtn(pid, p, parlay) {
    var label = shareLabel(p, parlay);
    return '<button type="button" class="flair-share-btn" ' + (parlay ? "data-flair-parlay" : "data-flair-share") + '="' + esc(pid) + '" aria-label="' + label + '" title="' + label + '">' +
      '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 15V4M8 8l4-4 4 4"/><path d="M5 13v6h14v-6"/></svg></button>';
  }

  function paintShare(card, p, parlay) {
    var meta = card.querySelector(".comm-pick-meta");
    if (!meta) return;
    var have = meta.querySelector(".flair-share-btn");
    if (!canShareItem(p)) { if (have) have.remove(); return; }
    if (!have) { meta.insertAdjacentHTML("beforeend", shareBtn(p.id, p, parlay)); return; }
    var label = shareLabel(p, parlay);
    if (have.getAttribute("aria-label") !== label) { have.setAttribute("aria-label", label); have.setAttribute("title", label); }
  }

  function paint() {
    // Feed and profile pick cards
    var cards = document.querySelectorAll(".comm-pick-card[data-pick-id]");
    for (var i = 0; i < cards.length; i++) {
      var card = cards[i], p = pickById(card.getAttribute("data-pick-id"));
      if (!p) continue;
      putFlame(card.querySelector(".comm-pick-name"), p.user_id);
      paintShare(card, p, false);
    }
    var parlays = document.querySelectorAll(".comm-parlay-card[data-parlay-id]");
    for (var pi = 0; pi < parlays.length; pi++) {
      var pa = parlayById(parlays[pi].getAttribute("data-parlay-id"));
      if (pa) paintShare(parlays[pi], pa, true);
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


  // ----- QR code (byte mode, error correction M, versions 1-10), drawn straight onto the card -----
  var QR_M = { // [ec codewords per block, group1 blocks, group1 data, group2 blocks, group2 data]
    1: [10, 1, 16, 0, 0], 2: [16, 1, 28, 0, 0], 3: [26, 1, 44, 0, 0], 4: [18, 2, 32, 0, 0], 5: [24, 2, 43, 0, 0],
    6: [16, 4, 27, 0, 0], 7: [18, 4, 31, 0, 0], 8: [22, 2, 38, 2, 39], 9: [22, 3, 36, 2, 37], 10: [26, 4, 43, 1, 44]
  };
  var QR_ALIGN = { 1: [], 2: [6, 18], 3: [6, 22], 4: [6, 26], 5: [6, 30], 6: [6, 34], 7: [6, 22, 38], 8: [6, 24, 42], 9: [6, 26, 46], 10: [6, 28, 50] };
  var GF_EXP = [], GF_LOG = [];
  (function () {
    var x = 1;
    for (var i = 0; i < 255; i++) { GF_EXP[i] = x; GF_LOG[x] = i; x <<= 1; if (x & 0x100) x ^= 0x11d; }
    for (var j = 255; j < 512; j++) GF_EXP[j] = GF_EXP[j - 255];
  })();
  function gfMul(a, b) { return a && b ? GF_EXP[GF_LOG[a] + GF_LOG[b]] : 0; }
  function rsGenerator(n) {
    var g = [1];
    for (var i = 0; i < n; i++) {
      var next = new Array(g.length + 1).fill(0);
      for (var j = 0; j < g.length; j++) { next[j] ^= g[j]; next[j + 1] ^= gfMul(g[j], GF_EXP[i]); }
      g = next;
    }
    return g;
  }
  function rsRemainder(data, n) {
    var g = rsGenerator(n), res = data.slice().concat(new Array(n).fill(0));
    for (var i = 0; i < data.length; i++) {
      var f = res[i];
      if (!f) continue;
      for (var j = 0; j < g.length; j++) res[i + j] ^= gfMul(g[j], f);
    }
    return res.slice(data.length);
  }
  function utf8Bytes(s) {
    var out = [], str = String(s);
    for (var i = 0; i < str.length; i++) {
      var c = str.charCodeAt(i);
      if (c < 0x80) out.push(c);
      else if (c < 0x800) out.push(0xc0 | (c >> 6), 0x80 | (c & 63));
      else if (c >= 0xd800 && c < 0xdc00 && i + 1 < str.length) {
        var c2 = str.charCodeAt(++i), cp = 0x10000 + ((c & 0x3ff) << 10) + (c2 & 0x3ff);
        out.push(0xf0 | (cp >> 18), 0x80 | ((cp >> 12) & 63), 0x80 | ((cp >> 6) & 63), 0x80 | (cp & 63));
      } else out.push(0xe0 | (c >> 12), 0x80 | ((c >> 6) & 63), 0x80 | (c & 63));
    }
    return out;
  }
  function qrMatrix(text) {
    var bytes = utf8Bytes(text), ver = 0, v;
    for (v = 1; v <= 10; v++) {
      var t = QR_M[v], dataCw = t[1] * t[2] + t[3] * t[4], countBits = v < 10 ? 8 : 16;
      if (4 + countBits + bytes.length * 8 <= dataCw * 8) { ver = v; break; }
    }
    if (!ver) return null;
    var info = QR_M[ver], totalData = info[1] * info[2] + info[3] * info[4];
    var bits = [];
    function put(val, len) { for (var i = len - 1; i >= 0; i--) bits.push((val >>> i) & 1); }
    put(4, 4); put(bytes.length, ver < 10 ? 8 : 16);
    bytes.forEach(function (b) { put(b, 8); });
    put(0, Math.min(4, totalData * 8 - bits.length));
    while (bits.length % 8) bits.push(0);
    var data = [];
    for (var i = 0; i < bits.length; i += 8) { var b = 0; for (var j = 0; j < 8; j++) b = (b << 1) | bits[i + j]; data.push(b); }
    for (var p = 0; data.length < totalData; p++) data.push(p % 2 ? 0x11 : 0xec);
    // Split into blocks, compute EC, interleave.
    var blocks = [], ecs = [], pos = 0, ecLen = info[0];
    for (var g = 0; g < info[1]; g++) { blocks.push(data.slice(pos, pos + info[2])); pos += info[2]; }
    for (var g2 = 0; g2 < info[3]; g2++) { blocks.push(data.slice(pos, pos + info[4])); pos += info[4]; }
    blocks.forEach(function (blk) { ecs.push(rsRemainder(blk, ecLen)); });
    var all = [], maxLen = Math.max.apply(null, blocks.map(function (b) { return b.length; }));
    for (var k = 0; k < maxLen; k++) blocks.forEach(function (blk) { if (k < blk.length) all.push(blk[k]); });
    for (var e = 0; e < ecLen; e++) ecs.forEach(function (ec) { all.push(ec[e]); });
    var stream = [];
    all.forEach(function (b) { for (var q = 7; q >= 0; q--) stream.push((b >> q) & 1); });

    var size = ver * 4 + 17, mod = [], fn = [];
    for (var r = 0; r < size; r++) { mod.push(new Array(size).fill(0)); fn.push(new Array(size).fill(false)); }
    function setF(x, y, dark) { if (x < 0 || y < 0 || x >= size || y >= size) return; mod[y][x] = dark ? 1 : 0; fn[y][x] = true; }
    function finder(cx, cy) {
      for (var dy = -4; dy <= 4; dy++) for (var dx = -4; dx <= 4; dx++) {
        var d = Math.max(Math.abs(dx), Math.abs(dy));
        setF(cx + dx, cy + dy, d !== 2 && d !== 4);
      }
    }
    finder(3, 3); finder(size - 4, 3); finder(3, size - 4);
    for (var t2 = 8; t2 < size - 8; t2++) { setF(t2, 6, t2 % 2 === 0); setF(6, t2, t2 % 2 === 0); }
    var al = QR_ALIGN[ver];
    for (var a = 0; a < al.length; a++) for (var b2 = 0; b2 < al.length; b2++) {
      var ax = al[a], ay = al[b2];
      if ((ax === 6 && ay === 6) || (ax === 6 && ay === size - 7) || (ax === size - 7 && ay === 6)) continue;
      for (var ddy = -2; ddy <= 2; ddy++) for (var ddx = -2; ddx <= 2; ddx++) setF(ax + ddx, ay + ddy, Math.max(Math.abs(ddx), Math.abs(ddy)) !== 1);
    }
    function formatBits(mask) {
      var d = (0 << 3) | mask, rem = d; // EC level M = 00
      for (var i = 0; i < 10; i++) rem = (rem << 1) ^ ((rem >>> 9) * 0x537);
      return ((d << 10) | rem) ^ 0x5412;
    }
    function drawFormat(mask) {
      var f = formatBits(mask), bit = function (i) { return ((f >> i) & 1) === 1; };
      for (var i = 0; i <= 5; i++) setF(8, i, bit(i));
      setF(8, 7, bit(6)); setF(8, 8, bit(7)); setF(7, 8, bit(8));
      for (var i2 = 9; i2 < 15; i2++) setF(14 - i2, 8, bit(i2));
      for (var i3 = 0; i3 < 8; i3++) setF(size - 1 - i3, 8, bit(i3));
      for (var i4 = 8; i4 < 15; i4++) setF(8, size - 15 + i4, bit(i4));
      setF(8, size - 8, true);
    }
    function drawVersion() {
      if (ver < 7) return;
      var rem = ver;
      for (var i = 0; i < 12; i++) rem = (rem << 1) ^ ((rem >>> 11) * 0x1f25);
      var vb = (ver << 12) | rem;
      for (var i2 = 0; i2 < 18; i2++) {
        var bit = ((vb >> i2) & 1) === 1, aa = size - 11 + (i2 % 3), bb = Math.floor(i2 / 3);
        setF(aa, bb, bit); setF(bb, aa, bit);
      }
    }
    drawFormat(0); drawVersion();
    // Place data
    var bi = 0;
    for (var right = size - 1; right >= 1; right -= 2) {
      if (right === 6) right = 5;
      for (var vert = 0; vert < size; vert++) {
        for (var jj = 0; jj < 2; jj++) {
          var xx = right - jj, upward = ((right + 1) & 2) === 0, yy = upward ? size - 1 - vert : vert;
          if (!fn[yy][xx] && bi < stream.length) { mod[yy][xx] = stream[bi]; bi++; }
        }
      }
    }
    function maskAt(m, x, y) {
      switch (m) {
        case 0: return (x + y) % 2 === 0;
        case 1: return y % 2 === 0;
        case 2: return x % 3 === 0;
        case 3: return (x + y) % 3 === 0;
        case 4: return (Math.floor(x / 3) + Math.floor(y / 2)) % 2 === 0;
        case 5: return (x * y) % 2 + (x * y) % 3 === 0;
        case 6: return ((x * y) % 2 + (x * y) % 3) % 2 === 0;
        default: return ((x + y) % 2 + (x * y) % 3) % 2 === 0;
      }
    }
    function applyMask(m) { for (var y = 0; y < size; y++) for (var x = 0; x < size; x++) if (!fn[y][x] && maskAt(m, x, y)) mod[y][x] ^= 1; }
    function penalty() {
      var score = 0, x, y, run, last;
      function lines(get) {
        for (var a = 0; a < size; a++) {
          run = 1; last = get(a, 0);
          var hist = [last];
          for (var b = 1; b < size; b++) {
            var c = get(a, b); hist.push(c);
            if (c === last) { run++; if (run === 5) score += 3; else if (run > 5) score++; } else { run = 1; last = c; }
          }
          var s = hist.join("");
          var re = /10111010000|00001011101/g, mm;
          while ((mm = re.exec(s))) { score += 40; re.lastIndex = mm.index + 1; }
        }
      }
      lines(function (a, b) { return mod[a][b]; });
      lines(function (a, b) { return mod[b][a]; });
      for (y = 0; y < size - 1; y++) for (x = 0; x < size - 1; x++) {
        var c0 = mod[y][x];
        if (c0 === mod[y][x + 1] && c0 === mod[y + 1][x] && c0 === mod[y + 1][x + 1]) score += 3;
      }
      var dark = 0;
      for (y = 0; y < size; y++) for (x = 0; x < size; x++) dark += mod[y][x];
      var pct = dark * 100 / (size * size);
      score += Math.floor(Math.abs(pct - 50) / 5) * 10;
      return score;
    }
    var best = 0, bestScore = Infinity, bestMod = null;
    for (var m = 0; m < 8; m++) {
      applyMask(m); drawFormat(m);
      var sc = penalty();
      if (sc < bestScore) { bestScore = sc; best = m; bestMod = mod.map(function (row) { return row.slice(); }); }
      applyMask(m);
    }
    return { size: size, version: ver, mask: best, modules: bestMod };
  }

  // ----- Brag cards -----
  // Premium share cards: DSC branding, the member's avatar and form, a scoreboard with team logos,
  // the pick and a bold result, and a join panel with a QR code.
  var SITE_URL = "https://russthebus417.github.io/sports-projections-model/";
  var SITE_LABEL = "russthebus417.github.io/sports-projections-model";
  var AVATAR_BASE = "https://fvzbvcfklwkafnlwfqdz.supabase.co/storage/v1/object/public/avatars/";
  var SPORT_LABELS = { nfl: "NFL", nba: "NBA", nhl: "NHL", mlb: "MLB", ncaaf: "College football", ncaab: "College basketball", soccer: "Soccer", ufc: "UFC" };
  var LOGO_ALIASES = {
    nba: { GSW: "GS", NOP: "NO", NYK: "NY", SAS: "SA", UTA: "UTAH", WAS: "WSH", PHO: "PHX", BRK: "BKN" },
    nfl: { LA: "LAR", WAS: "WSH", JAC: "JAX", OAK: "LV", SD: "LAC" },
    nhl: { LAK: "LA", NJD: "NJ", SJS: "SJ", TBL: "TB", MON: "MTL", VEG: "VGK", CLB: "CBJ", UTAH: "UTA", WAS: "WSH" },
    mlb: { CWS: "CHW", OAK: "ATH", AZ: "ARI", KCR: "KC", SDP: "SD", SFG: "SF", TBR: "TB", WAS: "WSH" }
  };
  // ESPN college team IDs, copied from the site's own logo table so cards work away from the feed too.
  var COLLEGE_IDS = (function () {
    var packed = {
    ncaaf: "NCAAF",
    ncaab: "NCAAB"
    }, out = {};
    Object.keys(packed).forEach(function (sp) {
      out[sp] = {};
      packed[sp].split(" ").forEach(function (pair) { var q = pair.split(":"); out[sp][q[0]] = q[1]; });
    });
    return out;
  })();

  var images = {};
  function loadImage(src, cors) {
    if (!src) return Promise.resolve(null);
    var key = (cors ? "c:" : "s:") + src;
    if (images[key]) return images[key];
    images[key] = new Promise(function (resolve) {
      var img = new Image(), done = false;
      var timer = setTimeout(function () { if (!done) { done = true; resolve(null); } }, 6000);
      if (cors) img.crossOrigin = "anonymous";
      img.onload = function () { if (!done) { done = true; clearTimeout(timer); resolve(img.naturalWidth === 0 ? null : img); } };
      img.onerror = function () { if (!done) { done = true; clearTimeout(timer); resolve(null); } };
      img.src = src;
    });
    return images[key];
  }
  function fontsReady() {
    try {
      if (!document.fonts || !document.fonts.load) return Promise.resolve();
      var loads = ["800 40px Archivo", "800 40px 'Barlow Condensed'", "italic 800 40px 'Barlow Condensed'", "800 40px Orbitron"].map(function (f) { return document.fonts.load(f).catch(function () {}); });
      return Promise.race([Promise.all(loads), new Promise(function (r) { setTimeout(r, 3000); })]);
    } catch (e) { return Promise.resolve(); }
  }

  function cardFor(p) {
    try {
      if (!p || !p.id || !document.querySelector) return null;
      return document.querySelector('.comm-pick-card[data-pick-id="' + cssq(p.id) + '"]');
    } catch (e) { return null; }
  }
  function safeImgSrc(src) {
    src = String(src || "");
    if (/^https:\/\/a\.espncdn\.com\//i.test(src) || /^https:\/\/fvzbvcfklwkafnlwfqdz\.supabase\.co\/storage\/v1\/object\/public\/avatars\//.test(src)) return { src: src, cors: true };
    if (/^(\.\/)?images\//.test(src) || /^data:image\//.test(src) || /^blob:/.test(src)) return { src: src, cors: false };
    try { if (location && location.origin && src.indexOf(location.origin + "/") === 0) return { src: src, cors: false }; } catch (e) {}
    return null;
  }
  function guessLogo(sport, abbr) {
    var a = String(abbr || "").toUpperCase();
    if (!a) return "";
    if (COLLEGE_IDS[sport]) { var id = COLLEGE_IDS[sport][a]; return id ? "https://a.espncdn.com/i/teamlogos/ncaa/500/" + id + ".png" : ""; }
    if (["nfl", "nba", "nhl", "mlb"].indexOf(sport) >= 0) {
      var m = (LOGO_ALIASES[sport] || {})[a] || a;
      return "https://a.espncdn.com/i/teamlogos/" + sport + "/500/" + m.toLowerCase() + ".png";
    }
    return "";
  }
  function teamArt(p, which) {
    var card = cardFor(p), out = { src: "", cors: true, color: "" };
    if (card) {
      var logos = card.querySelectorAll(".comm-ticket-matchup .match-logo");
      var el = logos[which === "away" ? 0 : 1];
      if (el) {
        var img = el.querySelector("img");
        var ok = img && safeImgSrc(img.getAttribute("src"));
        if (ok) { out.src = ok.src; out.cors = ok.cors; }
        var badge = el.querySelector(".team-badge, .club-badge, [style*='background']");
        var st = badge && badge.getAttribute("style") || "";
        var cm = /background(?:-color)?:\s*(#[0-9a-f]{3,8})/i.exec(st);
        if (cm) out.color = cm[1];
      }
    }
    if (!out.src) out.src = guessLogo(p.sport, p[which + "_abbr"]);
    return out;
  }
  function avatarArt(p) {
    var card = cardFor(p);
    if (!card && p && p.kind === "parlay") card = parlayCardFor(p);
    var img = card && card.querySelector(".comm-avatar img");
    var ok = img && safeImgSrc(img.getAttribute("src"));
    if (ok) return ok;
    if (p.avatar_version && /^[0-9a-f-]{36}$/.test(p.user_id || "")) return { src: AVATAR_BASE + p.user_id + "/avatar.jpg?v=" + Number(p.avatar_version), cors: true };
    return null;
  }

  function rpcRead(name, args) {
    if (S.demoData || !S.client || typeof S.client.rpc !== "function") return Promise.resolve(null);
    try {
      return Promise.resolve(S.client.rpc(name, args)).then(function (r) { return r && !r.error ? r.data : null; }, function () { return null; });
    } catch (e) { return Promise.resolve(null); }
  }
  function recordFrom(prof) {
    var t = prof && prof.total;
    if (!t) return "";
    var w = Number(t.w) || 0, l = Number(t.l) || 0, pu = Number(t.p) || 0;
    if (!w && !l && !pu) return "";
    var s = w + "–" + l + (pu ? "–" + pu : "");
    var u = Number(t.units);
    if (t.units != null && isFinite(u)) s += "  ·  " + kit.fmtUnits(u);
    return s;
  }

  // Loads everything the card draws, then draws it. Resolves with the canvas.
  function preparePickCard(p, refreshed) {
    p = p || {};
    if (!refreshed && isOpen(p)) return refreshItem(p).then(function (q) { return preparePickCard(q, true); });
    var away = teamArt(p, "away"), home = teamArt(p, "home"), av = avatarArt(p);
    var uid = p.user_id;
    var streakReq = (uid && streaks[uid] != null) || !uid ? Promise.resolve(null)
      : rpcRead("get_hot_streaks", { p_user_ids: [uid] }).then(function (rows) { (rows || []).forEach(function (r) { if (r && r.user_id) streaks[r.user_id] = Number(r.streak) || 0; }); return null; });
    var profReq = p.username ? rpcRead("get_profile", { p_username: p.username }) : Promise.resolve(null);
    return Promise.all([
      fontsReady(),
      loadImage("./dsc-ticket.svg" + version(), false),
      loadImage("./russdex-mark.png" + version(), false),
      away.src ? loadImage(away.src, away.cors) : Promise.resolve(null),
      home.src ? loadImage(home.src, home.cors) : Promise.resolve(null),
      av ? loadImage(av.src, av.cors) : Promise.resolve(null),
      streakReq, profReq
    ]).then(function (r) {
      var assets = { ticket: r[1], russdex: r[2], away: r[3], home: r[4], avatar: r[5], awayColor: away.color, homeColor: home.color,
        streak: streakOf(uid), record: recordFrom(r[7]) };
      try { return drawPickCard(p, assets); }
      catch (e) {
        // A tainted or broken image must never stop the share; redraw with initials instead.
        assets.away = assets.home = assets.avatar = null;
        return drawPickCard(p, assets);
      }
    });
  }

  // ----- Drawing helpers -----
  function face(fam, w, s, italic) {
    var stack = fam === "cond" ? '"Barlow Condensed", Archivo, sans-serif' : fam === "orbit" ? 'Orbitron, Archivo, sans-serif' : 'Archivo, system-ui, sans-serif';
    return (italic ? "italic " : "") + w + " " + Math.round(s) + "px " + stack;
  }
  function spaced(x, text, cx, y, spacing, align) {
    text = String(text);
    var chars = Array.from(text), total = 0, widths = chars.map(function (c) { var w = x.measureText(c).width; total += w; return w; });
    total += spacing * Math.max(0, chars.length - 1);
    var start = align === "left" ? cx : align === "right" ? cx - total : cx - total / 2;
    var prev = x.textAlign;
    x.textAlign = "left";
    chars.forEach(function (c, i) { x.fillText(c, start, y); start += widths[i] + spacing; });
    x.textAlign = prev;
    return total;
  }
  function spacedWidth(x, text, spacing) {
    var chars = Array.from(String(text)), total = spacing * Math.max(0, chars.length - 1);
    chars.forEach(function (c) { total += x.measureText(c).width; });
    return total;
  }
  function fitFont(x, fam, w, size, text, room, min, italic) {
    do { x.font = face(fam, w, size, italic); if (x.measureText(text).width <= room) break; size -= 2; } while (size > (min || 20));
    return size;
  }
  function ellipsis(x, text, room) {
    text = String(text || "");
    if (x.measureText(text).width <= room) return text;
    while (text.length > 1 && x.measureText(text + "…").width > room) text = text.slice(0, -1);
    return text.replace(/[\s_]+$/, "") + "…";
  }
  function roundRect(x, rx, ry, w, h, r) {
    r = Math.min(r, w / 2, h / 2);
    x.beginPath();
    x.moveTo(rx + r, ry); x.arcTo(rx + w, ry, rx + w, ry + h, r); x.arcTo(rx + w, ry + h, rx, ry + h, r);
    x.arcTo(rx, ry + h, rx, ry, r); x.arcTo(rx, ry, rx + w, ry, r); x.closePath();
  }
  function rgba(hex, a) {
    var h = String(hex || "").replace("#", "");
    if (h.length === 3) h = h[0] + h[0] + h[1] + h[1] + h[2] + h[2];
    if (!/^[0-9a-f]{6}$/i.test(h)) return "rgba(140,120,255," + a + ")";
    return "rgba(" + parseInt(h.slice(0, 2), 16) + "," + parseInt(h.slice(2, 4), 16) + "," + parseInt(h.slice(4, 6), 16) + "," + a + ")";
  }
  function drawContain(x, img, cx, cy, box) {
    var w = img.naturalWidth || img.width, h = img.naturalHeight || img.height;
    if (!w || !h) return;
    var s = Math.min(box / w, box / h);
    x.drawImage(img, cx - w * s / 2, cy - h * s / 2, w * s, h * s);
  }

  function backdrop(x, W, H, tone) {
    var bg = x.createLinearGradient(0, 0, W * 0.6, H);
    bg.addColorStop(0, "#120a33"); bg.addColorStop(0.45, "#080a22"); bg.addColorStop(1, "#05061a");
    x.fillStyle = bg; x.fillRect(0, 0, W, H);
    var glow = x.createRadialGradient(W * 0.5, 40, 20, W * 0.5, 40, 760);
    glow.addColorStop(0, "rgba(124,58,237,.55)"); glow.addColorStop(0.55, "rgba(76,40,190,.18)"); glow.addColorStop(1, "rgba(76,40,190,0)");
    x.fillStyle = glow; x.fillRect(0, 0, W, H);
    var side = x.createRadialGradient(W, H * 0.42, 10, W, H * 0.42, 620);
    side.addColorStop(0, "rgba(56,120,255,.20)"); side.addColorStop(1, "rgba(56,120,255,0)");
    x.fillStyle = side; x.fillRect(0, 0, W, H);
    if (tone) {
      var tg = x.createRadialGradient(W * 0.5, H * 0.71, 10, W * 0.5, H * 0.71, 520);
      tg.addColorStop(0, rgba(tone, 0.22)); tg.addColorStop(1, rgba(tone, 0));
      x.fillStyle = tg; x.fillRect(0, 0, W, H);
    }
    // Diagonal speed lines
    x.save();
    x.globalAlpha = 0.025; x.strokeStyle = "#ffffff"; x.lineWidth = 3;
    for (var i = -H; i < W + H; i += 64) { x.beginPath(); x.moveTo(i, 0); x.lineTo(i + H * 0.35, H); x.stroke(); }
    x.restore();
    // Fine frame
    var fr = x.createLinearGradient(0, 0, W, H);
    fr.addColorStop(0, "rgba(196,170,255,.75)"); fr.addColorStop(0.5, "rgba(120,100,220,.35)"); fr.addColorStop(1, "rgba(232,190,90,.55)");
    x.strokeStyle = fr; x.lineWidth = 4; roundRect(x, 22, 22, W - 44, H - 44, 40); x.stroke();
  }

  function brandHeader(x, W, assets, tag) {
    var ticket = assets && assets.ticket;
    var top = 62, th = 96;
    x.textBaseline = "alphabetic"; x.textAlign = "left";
    var tw = ticket ? th * ((ticket.naturalWidth || 489) / (ticket.naturalHeight || 352)) : 0;
    x.font = face("sans", 800, 56);
    var mainW = spacedWidth(x, "DEGENERATE", 2);
    var total = tw + (ticket ? 26 : 0) + mainW;
    var left = (W - total) / 2;
    if (ticket) {
      x.save(); x.shadowColor = "rgba(124,58,237,.6)"; x.shadowBlur = 28;
      x.drawImage(ticket, left, top, tw, th); x.restore();
    }
    var tx = left + (ticket ? tw + 26 : 0);
    x.fillStyle = "#ffffff"; x.font = face("sans", 800, 56);
    spaced(x, "DEGENERATE", tx, top + 51, 2, "left");
    x.fillStyle = "#d9d2ff"; x.font = face("sans", 600, 25);
    var subChars = Array.from("SPORTS CLUB").length, subW = x.measureText("SPORTS CLUB").width;
    var spacing = Math.max(2, (mainW - subW) / Math.max(1, subChars - 1));
    spaced(x, "SPORTS CLUB", tx, top + 88, spacing, "left");
    var ln = x.createLinearGradient(72, 0, W - 72, 0);
    ln.addColorStop(0, "rgba(180,150,255,0)"); ln.addColorStop(0.5, "rgba(180,150,255,.42)"); ln.addColorStop(1, "rgba(180,150,255,0)");
    x.fillStyle = ln; x.fillRect(72, 190, W - 144, 2);
  }

  // Shared cards always point to the public site, wherever the card is drawn.
  function siteUrl(hash) { return SITE_URL + (hash || ""); }
  function profileHash(name) { return /^[A-Za-z0-9_]{3,20}$/.test(name || "") ? "#u/" + name : "#community"; }

  function drawQr(x, text, qx, qy, box) {
    var q = qrMatrix(text);
    roundRect(x, qx, qy, box, box, 18);
    x.fillStyle = "#ffffff"; x.fill();
    if (!q) return;
    var quiet = 2, n = q.size + quiet * 2, cell = Math.floor((box - 12) / n), size = cell * n;
    var ox = qx + Math.round((box - size) / 2) + quiet * cell, oy = qy + Math.round((box - size) / 2) + quiet * cell;
    x.fillStyle = "#0b0726";
    for (var r = 0; r < q.size; r++) for (var c = 0; c < q.size; c++) if (q.modules[r][c]) x.fillRect(ox + c * cell, oy + r * cell, cell, cell);
  }

  function joinFooter(x, W, H, assets, headline, url) {
    var ph = 208, top = H - 316;
    var panel = x.createLinearGradient(0, top, W, H);
    panel.addColorStop(0, "#3b1d8f"); panel.addColorStop(0.55, "#2a1a78"); panel.addColorStop(1, "#1a1f6b");
    roundRect(x, 72, top, W - 144, ph, 30);
    x.fillStyle = panel; x.fill();

    var qrBox = 168, qx = W - 72 - 20 - qrBox, qy = top + 20;
    drawQr(x, url, qx, qy, qrBox);

    var lx = 108, room = qx - lx - 32;
    x.textAlign = "left"; x.textBaseline = "alphabetic";
    x.fillStyle = "#ffffff";
    fitFont(x, "cond", 800, 62, headline, room, 36, true);
    x.fillText(headline, lx, top + 72);
    var subline = "Free picks, parlays and leaderboards";
    x.fillStyle = "#e3dcff"; fitFont(x, "sans", 600, 30, subline, room, 20);
    x.fillText(subline, lx, top + 122);
    var label = SITE_LABEL;
    x.fillStyle = "#f6dc82";
    fitFont(x, "sans", 700, 26, label, room, 16);
    x.fillText(label, lx, top + 168);

    // Powered by Russdex
    var mark = assets && assets.russdex;
    x.font = face("orbit", 800, 22);
    var pw = x.measureText("Powered by").width, rw = x.measureText("Russdex").width;
    var mw = mark ? 30 : 0, gap = 10;
    var total = pw + gap + mw + (mark ? 8 : 0) + rw;
    var sx = W / 2 - total / 2, by = H - 58;
    x.textAlign = "left";
    x.fillStyle = "#b0a9d6"; x.fillText("Powered by", sx, by);
    if (mark) drawContain(x, mark, sx + pw + gap + mw / 2, by - 8, mw);
    x.fillStyle = "#d8d0ff"; x.fillText("Russdex", sx + pw + gap + mw + (mark ? 8 : 0), by);
  }

  // ----- Pending picks and current game scores -----
  var SHARE_ESPN = { nba: "basketball/nba", nfl: "football/nfl", nhl: "hockey/nhl", mlb: "baseball/mlb", ncaaf: "football/college-football", ncaab: "basketball/mens-college-basketball", ufc: "mma/ufc" };
  function scoreNum(v) {
    if (v == null || v === "") return null;
    var n = Number(v);
    return isFinite(n) ? n : null;
  }
  function hostSafe() {
    try { return (typeof kit.host === "function" && kit.host()) || {}; } catch (e) { return {}; }
  }
  function gameForItem(p) {
    try {
      var gid = p && p.game_id;
      if (!gid) return null;
      var h = hostSafe();
      var list = S.demoData && Array.isArray(S.demoData.boardGames) ? S.demoData.boardGames : typeof h.allGames === "function" ? h.allGames() || [] : [];
      for (var i = 0; i < list.length; i++) {
        var g = list[i];
        if (g && (g.game_id === gid || (g.sport + ":" + g.event_id) === gid)) return g;
      }
    } catch (e) {}
    return null;
  }
  function espnPath(p) {
    var sp = String(p.sport || String(p.game_id || "").split(":")[0] || "").toLowerCase();
    if (sp === "soccer") {
      var g = gameForItem(p), league = g && g.soccer && g.soccer.league;
      return league && /^[a-z]{3,5}\.[a-z0-9.-]{1,20}$/.test(league) ? "soccer/" + league : "soccer/all";
    }
    return SHARE_ESPN[sp] || "";
  }
  function timedJson(url, ms) {
    if (typeof global.fetch !== "function") return Promise.resolve(null);
    return new Promise(function (resolve) {
      var done = false;
      var timer = setTimeout(function () { if (!done) { done = true; resolve(null); } }, ms || 3500);
      function finish(v) { if (!done) { done = true; clearTimeout(timer); resolve(v); } }
      try {
        global.fetch(url, { credentials: "omit" }).then(function (r) { return r && r.ok ? r.json() : null; }).then(finish, function () { finish(null); });
      } catch (e) { finish(null); }
    });
  }
  function isOpen(p) { return !!p && (!p.status || p.status === "pending" || p.status === "live"); }
  function hasStarted(p) {
    var t = Date.parse(p.start_utc || "");
    return (isFinite(t) && t <= Date.now()) || !!p.live || /^(live|in_progress|status_in_progress|final|status_final)$/i.test(String(p.game_status || ""));
  }
  function currentItem(p, remote) {
    if (!isOpen(p)) return p;
    var g = gameForItem(p), ls = null;
    try {
      var h = hostSafe();
      if (S.demoData && S.demoData.liveScores) ls = S.demoData.liveScores[p.game_id] || null;
      else if (typeof h.liveScores === "function") ls = (h.liveScores() || {})[p.game_id] || null;
      if (!ls && g) ls = g.now || null;
    } catch (e) {}
    var q = Object.assign({}, p);
    var sc = remote || ls;
    if (!sc && g && g.result) sc = { a: g.result.away_score, h: g.result.home_score, state: "post", final: true };
    if (sc) {
      var a = scoreNum(sc.a), hm = scoreNum(sc.h);
      if ((sc.final || sc.state === "post") && a != null && hm != null) {
        q.away_score = a; q.home_score = hm; q.live = false; q.awaitingResult = true;
        return q;
      }
      if (sc.state === "in") {
        q.live = true; q.live_away_score = a; q.live_home_score = hm;
        q.shareClock = String(sc.text || "");
        return q;
      }
      if (sc.state === "pre" && !p.live) return Object.assign(q, { live: false });
    }
    var gs = String((g && g.status) || p.game_status || "").toLowerCase();
    if (p.away_score != null && p.home_score != null) { q.awaitingResult = true; return q; }
    if (gs === "live" || gs.indexOf("in_progress") >= 0 || gs.indexOf("halftime") >= 0) q.live = true;
    return q;
  }
  var scoreRequests = Object.create(null);
  function fetchGameScore(p) {
    if (!p || S.demoData || !p.game_id) return Promise.resolve(null);
    var parts = String(p.game_id).split(":");
    if (parts.length < 2 || !/^\d+$/.test(parts[1])) return Promise.resolve(null);
    var path = espnPath(p);
    if (!path || p.sport === "ufc") return Promise.resolve(null);
    var hit = scoreRequests[p.game_id];
    if (hit && Date.now() - hit.at < 15000) return hit.promise;
    var promise = timedJson("https://site.web.api.espn.com/apis/site/v2/sports/" + path + "/summary?event=" + encodeURIComponent(parts[1]), 3500).then(function (j) {
      try {
        if (j && global.RussdexPickHit && typeof global.RussdexPickHit.parseEspnSummary === "function") return global.RussdexPickHit.parseEspnSummary(j);
      } catch (e) {}
      return null;
    });
    scoreRequests[p.game_id] = { at: Date.now(), promise: promise };
    return promise;
  }
  function refreshItem(p) {
    if (!isOpen(p)) return Promise.resolve(p);
    if (!hasStarted(p)) return Promise.resolve(currentItem(p, null));
    return fetchGameScore(p).then(function (remote) { return currentItem(p, remote); });
  }
  function etParts(iso) {
    if (!iso) return null;
    try {
      var d = new Date(iso);
      if (!isFinite(d.getTime())) return null;
      return {
        date: new Intl.DateTimeFormat("en-US", { timeZone: "America/New_York", weekday: "short", month: "short", day: "numeric" }).format(d),
        time: new Intl.DateTimeFormat("en-US", { timeZone: "America/New_York", hour: "numeric", minute: "2-digit" }).format(d)
      };
    } catch (e) { return null; }
  }
  function etLabel(iso) {
    var t = etParts(iso);
    return t ? t.date + " · " + t.time + " ET" : "";
  }
  function unitCount(v) {
    var n = scoreNum(v);
    if (n == null || n <= 0) return "";
    return String(Math.round(n * 100) / 100) + "u";
  }
  function potentialWin(units, price) {
    var u = scoreNum(units), o = scoreNum(price);
    if (u == null || u <= 0 || o == null || o === 0) return "";
    var profit = o > 0 ? u * o / 100 : u * 100 / Math.abs(o);
    return profit.toFixed(2) + "u";
  }
  function itemLive(p) {
    return isOpen(p) && !(p.away_score != null && p.home_score != null) && !!p.live;
  }

  function fmtDate(iso) {
    try { return new Intl.DateTimeFormat("en-US", { timeZone: "America/New_York", month: "short", day: "numeric", year: "numeric" }).format(new Date(iso)); } catch (e) { return ""; }
  }

  function resultInfo(p) {
    var st = p.status, net = Number(p.net_units), hasNet = p.net_units != null && isFinite(net);
    if (st === "won") return { word: "WON", color: "#3ddc84", glow: "#22c76a", units: hasNet ? kit.fmtUnits(net) : "" };
    if (st === "lost") return { word: "LOST", color: "#ff6b7d", glow: "#e23b55", units: hasNet ? kit.fmtUnits(net) : "" };
    if (st === "push") return { word: "PUSH", color: "#dfe4f7", glow: "#8f9cc4", units: "0.00u" };
    if (st === "void") return { word: "VOID", color: "#dfe4f7", glow: "#8f9cc4", units: "" };
    var size = unitCount(p.units);
    if (p.live && !p.awaitingResult) return { word: "LIVE", color: "#ff9aa8", glow: "#ec5b86", units: size };
    return { word: "LOCKED IN", color: "#f6dc82", glow: "#9b6cff", units: size };
  }
  function pickedSide(p) {
    if (p.market === "total" || p.side === "DRAW") return "";
    if (p.side && p.side === p.away_abbr) return "away";
    if (p.side && p.side === p.home_abbr) return "home";
    return "";
  }

  function teamColumn(x, cx, cy, abbr, img, color, picked) {
    var R = 114;
    var tone = img && color ? color : "#6d4ae0";
    var halo = x.createRadialGradient(cx, cy, 10, cx, cy, R + 64);
    halo.addColorStop(0, rgba(tone, 0.42)); halo.addColorStop(1, rgba(tone, 0));
    x.fillStyle = halo; x.beginPath(); x.arc(cx, cy, R + 64, 0, Math.PI * 2); x.fill();
    x.beginPath(); x.arc(cx, cy, R, 0, Math.PI * 2);
    x.fillStyle = img ? "rgba(255,255,255,.07)" : "#30246e"; x.fill();
    x.lineWidth = picked ? 7 : 3;
    x.strokeStyle = picked ? "#f6dc82" : "rgba(255,255,255,.22)";
    if (picked) { x.save(); x.shadowColor = "rgba(246,220,130,.65)"; x.shadowBlur = 26; }
    x.stroke();
    if (picked) x.restore();
    if (img) {
      x.save(); x.shadowColor = "rgba(0,0,0,.45)"; x.shadowBlur = 18; x.shadowOffsetY = 6;
      drawContain(x, img, cx, cy, 168); x.restore();
    } else {
      x.fillStyle = "#ffffff"; x.textAlign = "center";
      fitFont(x, "cond", 800, 88, String(abbr || "?"), R * 1.5, 36);
      x.fillText(ellipsis(x, String(abbr || "?"), R * 1.5), cx, cy + 30);
    }
    x.textAlign = "center";
    x.fillStyle = picked ? "#ffffff" : "#c9c4ea";
    fitFont(x, "cond", 800, 56, String(abbr || ""), 290, 30);
    x.fillText(ellipsis(x, String(abbr || ""), 290), cx, cy + R + 62);
  }

  function memberRow(x, W, p, assets) {
    // Member row
    var ay = 294, ar = 58, ax = 76 + ar;
    x.save(); x.beginPath(); x.arc(ax, ay, ar, 0, Math.PI * 2);
    var uname = String(p.username || "");
    x.fillStyle = "#4b32a3"; x.fill();
    if (assets.avatar) { x.clip(); var aw = assets.avatar.naturalWidth || 1, ah = assets.avatar.naturalHeight || 1, s = Math.max(ar * 2 / aw, ar * 2 / ah); x.drawImage(assets.avatar, ax - aw * s / 2, ay - ah * s / 2, aw * s, ah * s); }
    x.restore();
    if (!assets.avatar) {
      x.fillStyle = "#ffffff"; x.textAlign = "center"; x.font = face("sans", 800, 52);
      x.fillText((uname.slice(0, 1) || "?").toUpperCase(), ax, ay + 18);
    }
    x.beginPath(); x.arc(ax, ay, ar + 4, 0, Math.PI * 2); x.strokeStyle = "rgba(214,196,255,.7)"; x.lineWidth = 4; x.stroke();

    var nx = ax + ar + 30;
    var sub = assets.record ? String(assets.record) : "";
    var streak = Number(assets.streak) || 0;
    var hasSub = !!sub || streak >= 3;
    x.textAlign = "left"; x.fillStyle = "#ffffff";
    var nameRoom = W - 76 - nx;
    fitFont(x, "sans", 800, 50, uname, nameRoom, 30);
    x.fillText(ellipsis(x, uname, nameRoom), nx, hasSub ? ay - 14 : ay + 17);
    var sy = ay + 46;
    x.font = face("sans", 600, 29);
    x.fillStyle = "#c1bae5";
    if (sub) { fitFont(x, "sans", 600, 29, sub, nameRoom, 20); x.fillText(sub, nx, sy); }
    if (streak >= 3) {
      var label = streak + " wins in a row";
      var subW = sub ? x.measureText(sub).width + 28 : 0;
      x.font = face("sans", 700, 28);
      var sx0 = nx + subW;
      x.textAlign = "left";
      // Flame, then the streak as plain text so the row stays light.
      x.save(); x.translate(sx0, sy - 26); x.scale(1.35, 1.35);
      x.fillStyle = "#ffb347"; x.beginPath();
      x.moveTo(12.4 * 0.9, 2 * 0.9); x.bezierCurveTo(13, 6, 15.6, 7.5, 17, 9.8); x.bezierCurveTo(17.8, 11.1, 18.2, 12.4, 18.2, 13.8);
      x.arc(12, 13.8, 6.2, 0, Math.PI, false); x.bezierCurveTo(5.8, 11.5, 6.8, 9.9, 8.1, 8.4); x.bezierCurveTo(8.3, 10, 9, 11, 10, 11.5); x.bezierCurveTo(9.6, 7.6, 10.4, 4.6, 12.4 * 0.9, 1.8);
      x.fill(); x.restore();
      x.fillStyle = "#f6dc82"; x.fillText(ellipsis(x, label, Math.max(40, W - 76 - sx0 - 34)), sx0 + 34, sy);
    }

    return uname;
  }

  // Only public pick details go on the card: username, avatar, record, matchup, selection, odds and result.
  function drawPickCard(p, assets) {
    p = p || {};
    if (assets && typeof assets === "object" && (assets.tagName === "IMG" || typeof assets.src === "string")) assets = { ticket: assets };
    assets = assets || {};
    var W = 1080, H = 1440, c = document.createElement("canvas"), x = c.getContext("2d");
    c.width = W; c.height = H;
    var res = resultInfo(p);
    backdrop(x, W, H, res.glow);
    brandHeader(x, W, assets);

    var uname = memberRow(x, W, p, assets);

    // Open scoreboard
    var hasScore = p.away_score != null && p.home_score != null;
    var openPick = isOpen(p);
    var live = !hasScore && p.live && p.live_away_score != null && p.live_home_score != null;
    var isLive = live || itemLive(p);
    var sport = SPORT_LABELS[p.sport] || String(p.sport || "").toUpperCase();
    var status = hasScore ? "FINAL" : isLive ? "LIVE" : "UPCOMING";
    var caption = [sport.toUpperCase(), status].filter(Boolean).join("   ·   ");
    if (openPick && isLive && p.shareClock && p.shareClock.length <= 18) caption += "   ·   " + p.shareClock.toUpperCase();
    x.textAlign = "center"; x.fillStyle = isLive ? "#ff9aa8" : "#b5aede"; x.font = face("sans", 700, 24);
    var capSpace = spacedWidth(x, caption, 4) > W - 160 ? 1 : 4;
    spaced(x, caption, W / 2, 426, capSpace, "center");

    var pick = pickedSide(p);
    var cy = 578;
    teamColumn(x, 218, cy, p.away_abbr, assets.away, assets.awayColor, pick === "away");
    teamColumn(x, W - 218, cy, p.home_abbr, assets.home, assets.homeColor, pick === "home");

    x.textAlign = "center";
    if (hasScore || live) {
      var a = String(hasScore ? p.away_score : p.live_away_score), h = String(hasScore ? p.home_score : p.live_home_score);
      var size = 144, aw2, hw, dw, gap, total;
      do {
        x.font = face("cond", 800, size);
        aw2 = x.measureText(a).width; hw = x.measureText(h).width;
        x.font = face("cond", 800, size * 0.6); dw = x.measureText("–").width;
        gap = Math.round(size * 0.15);
        total = aw2 + hw + dw + gap * 2;
        if (total <= 332) break;
        size -= 6;
      } while (size > 48);
      var left = W / 2 - total / 2, base = cy + size * 0.35;
      x.textAlign = "left";
      x.font = face("cond", 800, size);
      x.fillStyle = hasScore && Number(a) < Number(h) ? "#bdb8dc" : "#ffffff";
      x.fillText(a, left, base);
      x.fillStyle = "#8f89b8"; x.font = face("cond", 800, size * 0.6); x.fillText("–", left + aw2 + gap, base - size * 0.07);
      x.font = face("cond", 800, size);
      x.fillStyle = hasScore && Number(h) < Number(a) ? "#bdb8dc" : "#ffffff";
      x.fillText(h, left + aw2 + gap + dw + gap, base);
      x.textAlign = "center";
    } else if (openPick && etParts(p.start_utc)) {
      var when = etParts(p.start_utc);
      x.textAlign = "center";
      x.fillStyle = "#c1bae5";
      fitFont(x, "sans", 600, 30, when.date, 350, 20);
      x.fillText(when.date, W / 2, cy - 52);
      x.fillStyle = "#ffffff";
      fitFont(x, "cond", 800, 88, when.time, 350, 40);
      x.fillText(when.time, W / 2, cy + 36);
      x.fillStyle = "#c1bae5"; x.font = face("sans", 600, 25);
      x.fillText("ET", W / 2, cy + 80);
    } else {
      x.fillStyle = "#b5aede"; x.font = face("cond", 800, 80, true); x.fillText("VS", W / 2, cy + 28);
    }

    // Pick and odds on one centered line
    var sel = String(kit.fmtLine(p.market, p.side, p.line) || "");
    var price = String(kit.fmtPrice(p.price) || "");
    var ps = 112, sw, pw2, pg;
    do {
      x.font = face("cond", 800, ps); sw = x.measureText(sel).width;
      x.font = face("cond", 800, ps * 0.64); pw2 = price ? x.measureText(price).width : 0;
      pg = price ? 65 : 0;
      if (sw + pg + pw2 <= W - 160) break;
      ps -= 4;
    } while (ps > 48);
    if (sw + pg + pw2 > W - 160) {
      x.font = face("cond", 800, ps); sel = ellipsis(x, sel, W - 160 - pg - pw2); sw = x.measureText(sel).width;
    }
    var px0 = W / 2 - (sw + pg + pw2) / 2;
    x.textAlign = "left";
    x.font = face("cond", 800, ps); x.fillStyle = "#ffffff"; x.fillText(sel, px0, 888);
    if (price) {
      x.fillStyle = "rgba(200,185,255,.35)"; x.fillRect(px0 + sw + 31, 828, 3, 60);
      x.font = face("cond", 800, ps * 0.64); x.fillStyle = "#c9b8ff"; x.fillText(price, px0 + sw + pg, 888); }
    var meta = [p.book || "", fmtDate(p.start_utc || p.created_at)].filter(Boolean).join("   ·   ");
    if (openPick) {
      var win = potentialWin(p.units, p.price);
      var details = [p.book || ""];
      if (hasScore || live || !etParts(p.start_utc)) details.push(etLabel(p.start_utc) || fmtDate(p.start_utc || p.created_at));
      if (win) details.push("To win " + win);
      if (hasScore) details.push("Awaiting result");
      meta = details.filter(Boolean).join("   ·   ");
    }
    x.textAlign = "center"; x.fillStyle = "#b9b2e0";
    fitFont(x, "sans", 600, 28, meta, W - 160, 20);
    x.fillText(ellipsis(x, meta, W - 160), W / 2, 938);

    // Result
    var rs = 144, wordW, unW;
    do {
      x.font = face("cond", 800, rs, true); wordW = x.measureText(res.word).width;
      x.font = face("cond", 800, rs * 0.62, true); unW = res.units ? x.measureText(res.units).width + 36 : 0;
      if (wordW + unW <= W - 180) break;
      rs -= 4;
    } while (rs > 60);
    var startX = W / 2 - (wordW + unW) / 2;
    x.textAlign = "left";
    x.save(); x.shadowColor = rgba(res.glow, 0.55); x.shadowBlur = 36;
    x.font = face("cond", 800, rs, true); x.fillStyle = res.color;
    x.fillText(res.word, startX, 1076);
    x.restore();
    if (res.units) {
      x.font = face("cond", 800, rs * 0.62, true); x.fillStyle = res.color;
      x.fillText(res.units, startX + wordW + 36, 1072);
    }

    var headline = "Join the club today";
    joinFooter(x, W, H, assets, headline, siteUrl(profileHash(uname)));
    // Make sure the canvas can be exported (throws if tainted).
    if (typeof c.toDataURL === "function") c.toDataURL("image/png");
    return c;
  }

  function drawWeekCard(d, lines, img) {
    var assets = img && typeof img === "object" && !img.tagName ? img : { ticket: img || null };
    var W = 1080, top = 500, step = 108, H = Math.max(1440, top + lines.length * step + 388), c = document.createElement("canvas"), x = c.getContext("2d");
    c.width = W; c.height = H;
    backdrop(x, W, H);
    brandHeader(x, W, assets);
    x.textAlign = "left"; x.textBaseline = "alphabetic";
    var uname = String(d.username || "");
    x.fillStyle = "#b5aede"; x.font = face("sans", 700, 26);
    spaced(x, "WEEKLY RECAP", 80, 272, 4, "left");
    x.fillStyle = "#ffffff"; fitFont(x, "sans", 800, 72, uname, W - 160, 36);
    x.fillText(ellipsis(x, uname, W - 160), 80, 364);
    x.font = face("sans", 700, 34); x.fillStyle = "#f6dc82"; x.fillText("Week of " + weekName(d.week), 80, 430);
    var available = (H - 316 - 56) - top;
    var rowStep = lines.length ? Math.min(128, Math.max(step, available / lines.length)) : step;
    lines.forEach(function (l, i) {
      var y = top + i * rowStep;
      x.fillStyle = "rgba(200,185,255,.20)"; x.fillRect(80, y, W - 160, 2);
      var mid = y + rowStep / 2 + 12;
      x.textAlign = "left"; x.fillStyle = "#c1bae5";
      fitFont(x, "sans", 600, 36, l[0], 480, 24); x.fillText(l[0], 80, mid);
      x.textAlign = "right";
      x.fillStyle = l[0] === "Units" || /same bets/.test(l[0]) ? (/^\+/.test(l[1]) ? "#3ddc84" : /^-/.test(l[1]) ? "#ff6b7d" : "#fff") : "#ffffff";
      x.font = face("sans", 600, 36);
      // Keep the value clear of its label.
      var labelW = 0;
      x.save(); fitFont(x, "sans", 600, 36, l[0], 480, 24); labelW = x.measureText(l[0]).width; x.restore();
      var valueRoom = Math.max(200, W - 160 - labelW - 36);
      fitFont(x, "cond", 800, 58, l[1], valueRoom, 28); x.fillText(ellipsis(x, l[1], valueRoom), W - 80, mid + 2); x.textAlign = "left";
    });
    joinFooter(x, W, H, assets, "Join the club today", siteUrl(profileHash(uname)));
    return c;
  }
  // ----- Parlay cards -----
  function parlayCardFor(pa) {
    try {
      if (!pa || !pa.id || !document.querySelector) return null;
      return document.querySelector('.comm-parlay-card[data-parlay-id="' + cssq(pa.id) + '"]');
    } catch (e) { return null; }
  }
  function parlayLegs(pa) { return pa && Array.isArray(pa.legs) ? pa.legs.filter(Boolean) : []; }
  function parlayName(pa) {
    var name = String(pa && pa.name || "").trim();
    return name || (parlayLegs(pa).length || (pa && pa.leg_count) || 0) + "-leg parlay";
  }
  function parlaySameGame(pa) {
    var seen = Object.create(null);
    return parlayLegs(pa).some(function (l) {
      if (!l.game_id) return false;
      var k = String(l.game_id);
      if (seen[k]) return true;
      seen[k] = true; return false;
    });
  }
  function parlayPrice(pa) {
    var changed = pa.status === "won" && pa.effective_price != null && pa.effective_price !== pa.combined_price;
    var raw = changed ? pa.effective_price : pa.combined_price;
    if (raw == null || raw === "") return { value: null, text: "", estimated: parlaySameGame(pa) };
    var est = parlaySameGame(pa);
    var text = String(kit.fmtPrice(raw) || "");
    return { value: raw, text: text + (est ? " est." : ""), estimated: est };
  }
  function legSelection(l) {
    if (l.market === "prop") {
      if (global.RussdexParlays && typeof global.RussdexParlays.fmtLegPick === "function") return String(global.RussdexParlays.fmtLegPick(l) || "");
      return (String(l.side || "").toLowerCase() === "under" ? "Under" : "Over") + (l.line != null ? " " + l.line : "") + (l.stat_key ? " " + String(l.stat_key).replace(/_/g, " ") : "");
    }
    return String(kit.fmtLine(l.market, l.side, l.line) || "");
  }
  function parlayLive(pa) {
    return pa.status === "pending" && parlayLegs(pa).some(itemLive);
  }
  function parlayResult(pa) {
    var r = resultInfo(pa);
    if (pa.status === "pending" || !pa.status) {
      var live = parlayLive(pa);
      return { word: live ? "LIVE" : "LOCKED IN", color: live ? "#ff9aa8" : "#f6dc82", glow: live ? "#ec5b86" : "#9b6cff", units: unitCount(pa.units) };
    }
    return r;
  }
  function parlayShareText(pa) {
    pa = pa || {};
    var who = String(pa.username || "A member");
    var n = parlayLegs(pa).length || Number(pa.leg_count) || 0;
    var type = n + "-leg " + (parlaySameGame(pa) ? "same-game parlay" : "parlay");
    var name = String(pa.name || "").trim();
    var odds = parlayPrice(pa);
    var at = odds.text ? " at " + odds.text : "";
    var line;
    if (pa.status === "won") {
      var named = name ? "the " + type + " \"" + name + "\"" : "a " + type;
      line = who + " cashed " + named + at + (pa.net_units != null && isFinite(Number(pa.net_units)) ? " for " + kit.fmtUnits(Number(pa.net_units)) : "");
    } else if (pa.status === "lost") {
      line = who + "'s " + (name ? type + " \"" + name + "\"" : type) + at + " lost" + (pa.net_units != null && Number(pa.net_units) !== 0 ? " " + Math.abs(Number(pa.net_units)).toFixed(2) + "u" : "");
    } else if (pa.status === "push") {
      line = who + "'s " + (name ? type + " \"" + name + "\"" : type) + at + " pushed";
    } else if (pa.status === "void") {
      line = who + "'s " + (name ? type + " \"" + name + "\"" : type) + at + " was voided";
    } else {
      var label = name ? "the " + type + " \"" + name + "\"" : "a " + type;
      line = who + " locked in " + label + at;
      var legs = parlayLegs(pa), wins = legs.filter(function (l) { return l.status === "won"; }).length;
      if (parlayLive(pa)) line += ". It's live now" + (wins ? " with " + wins + " of " + n + " legs won" : "");
      else if (wins) line += ", and " + wins + " of " + n + " legs " + (wins === 1 ? "has" : "have") + " won";
      else {
        var first = firstParlayStart(pa), t = etParts(first);
        if (t && Date.parse(first) > Date.now()) line += ", with the first game starting " + t.date + " at " + t.time + " ET";
      }
    }
    return line + ". Join the club today.";
  }
  function firstParlayStart(pa) {
    var times = parlayLegs(pa).map(function (l) { return l.start_utc; }).filter(function (t) { return t && isFinite(Date.parse(t)); });
    times.sort(function (a, b) { return Date.parse(a) - Date.parse(b); });
    return times[0] || "";
  }

  function imageFromHtml(html) {
    html = String(html || "");
    var m = /<img\b[^>]*?\bsrc\s*=\s*"([^"]*)"/i.exec(html);
    if (!m) return null;
    var src = m[1].replace(/&quot;/g, '"').replace(/&#39;/g, "'").replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&amp;/g, "&");
    return safeImgSrc(src);
  }
  function teamLogoSource(l, abbr) {
    if (!abbr) return null;
    try {
      var h = hostSafe();
      var mark = typeof h.mark === "function" ? h.mark : global.RussdexParlayMarks && global.RussdexParlayMarks.mark;
      var found = mark ? imageFromHtml(mark(l.sport, abbr)) : null;
      if (found) return found;
    } catch (e) {}
    return safeImgSrc(guessLogo(l.sport, abbr));
  }
  var shareRosters = Object.create(null);
  function rosterHeadshot(l) {
    if (S.demoData || !l.player_name || !l.player_team) return Promise.resolve(null);
    try {
      var h = hostSafe();
      var html = typeof h.playerMark === "function" ? String(h.playerMark(l.sport, l.player_team, l.player_name) || "") : "";
      var km = /data-roster="([^"]+)"/.exec(html), pm = /data-person="([^"]+)"/.exec(html);
      if (!km || !pm) return Promise.resolve(null);
      var key = km[1], team = key.slice(key.indexOf(":") + 1), path = SHARE_ESPN[l.sport];
      if (!path || !team) return Promise.resolve(null);
      if (!shareRosters[key]) {
        shareRosters[key] = timedJson("https://site.web.api.espn.com/apis/site/v2/sports/" + path + "/teams/" + encodeURIComponent(team.toLowerCase()) + "/roster", 3500).then(function (j) {
          var names = Object.create(null);
          function add(n, url) {
            if (!n || !url) return;
            var k = String(n).normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase().replace(/['’.]/g, "").replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");
            if (k && !names[k]) names[k] = url;
          }
          function walk(rows) {
            (Array.isArray(rows) ? rows : []).forEach(function (row) {
              if (!row) return;
              if (Array.isArray(row.items)) { walk(row.items); return; }
              var a = row.athlete || row;
              var url = a.headshot && a.headshot.href;
              if (!url && /^\d+$/.test(String(a.id || ""))) url = "https://a.espncdn.com/i/headshots/" + l.sport + "/players/full/" + a.id + ".png";
              add(a.fullName, url); add(a.displayName, url); add(a.shortName, url);
              if (a.firstName && a.lastName) add(a.firstName + " " + a.lastName, url);
            });
          }
          if (j) walk(j.athletes);
          return names;
        });
      }
      return shareRosters[key].then(function (names) { return safeImgSrc(names[pm[1]]); });
    } catch (e) { return Promise.resolve(null); }
  }
  function loadArt(a) { return a && a.src ? loadImage(a.src, a.cors) : Promise.resolve(null); }
  function domImage(el) {
    if (!el) return null;
    var img = el.tagName === "IMG" ? el : el.querySelector("img");
    return img ? safeImgSrc(img.getAttribute("src")) : null;
  }
  function legArt(pa, l, i) {
    var card = parlayCardFor(pa), row = null;
    try { if (card) row = card.querySelectorAll(".comm-parlay-leg")[i] || null; } catch (e) {}
    function team(which) {
      var abbr = l[which + "_abbr"], found = null;
      try {
        if (row && !(l.market === "prop" && l.player_name)) {
          var logos = row.querySelectorAll(".match-logo");
          found = domImage(logos[which === "away" ? 0 : 1]);
        }
      } catch (e) {}
      return loadArt(found || teamLogoSource(l, abbr));
    }
    var initials = "";
    if (l.market === "prop" && (l.player_name || l.player)) {
      var words = String(l.player_name || l.player).trim().split(/\s+/);
      initials = (words[0].charAt(0) + (words.length > 1 ? words[words.length - 1].charAt(0) : "")).toUpperCase();
      var photo = null;
      try { photo = row ? domImage(row.querySelector(".comm-player-btn")) : null; } catch (e) {}
      if (!photo) {
        try {
          var h = hostSafe();
          var fn = typeof h.playerMark === "function" ? h.playerMark : global.RussdexParlayMarks && global.RussdexParlayMarks.playerMark;
          if (fn) photo = imageFromHtml(fn(l.sport, l.player_team || "", l.player_name || l.player));
        } catch (e) {}
      }
      return (photo ? Promise.resolve(photo) : rosterHeadshot(l)).then(loadArt).then(function (img) {
        if (img) return { images: [img], portrait: true, initials: initials };
        return loadArt(teamLogoSource(l, l.player_team)).then(function (logo) {
          return { images: logo ? [logo] : [], portrait: false, initials: initials };
        });
      });
    }
    if (l.market === "total" || l.side === "DRAW") {
      return Promise.all([team("away"), team("home")]).then(function (imgs) {
        return { images: imgs.filter(Boolean), portrait: false, initials: String(l.away_abbr || "?").slice(0, 4) };
      });
    }
    var side = l.side === l.away_abbr ? "away" : l.side === l.home_abbr ? "home" : "";
    if (!side) {
      return loadArt(teamLogoSource(l, l.side)).then(function (img) {
        return { images: [img].filter(Boolean), portrait: false, initials: String(l.side || "?") };
      });
    }
    return team(side).then(function (img) {
      return { images: img ? [img] : [], portrait: l.sport === "ufc", initials: String(l.side || "?") };
    });
  }

  function refreshParlay(pa) {
    if (!pa || pa.status !== "pending") return Promise.resolve(pa);
    return Promise.all(parlayLegs(pa).map(function (l) {
      return isOpen(l) ? refreshItem(l) : Promise.resolve(l);
    })).then(function (legs) { return Object.assign({}, pa, { legs: legs }); });
  }
  function prepareParlayCard(pa) {
    pa = Object.assign({ kind: "parlay" }, pa || {});
    return refreshParlay(pa).then(function (q) {
      var uid = q.user_id, av = avatarArt(q);
      var streakReq = (uid && streaks[uid] != null) || !uid ? Promise.resolve(null)
        : rpcRead("get_hot_streaks", { p_user_ids: [uid] }).then(function (rows) { (rows || []).forEach(function (r) { if (r && r.user_id) streaks[r.user_id] = Number(r.streak) || 0; }); return null; });
      var profReq = q.username ? rpcRead("get_profile", { p_username: q.username }) : Promise.resolve(null);
      return Promise.all([
        fontsReady(), loadImage("./dsc-ticket.svg" + version(), false), loadImage("./russdex-mark.png" + version(), false),
        loadArt(av), Promise.all(parlayLegs(q).map(function (l, i) { return legArt(q, l, i); })), streakReq, profReq
      ]).then(function (r) {
        var assets = { ticket: r[1], russdex: r[2], avatar: r[3], legs: r[4], streak: streakOf(uid), record: recordFrom(r[6]) };
        try { return drawParlayCard(q, assets); }
        catch (e) {
          // A tainted or broken image must never stop the share; redraw with initials instead.
          var fallback = { ticket: assets.ticket, russdex: assets.russdex, avatar: null, streak: assets.streak, record: assets.record,
            legs: assets.legs.map(function (a) { return { images: [], initials: a.initials }; }) };
          return drawParlayCard(q, fallback);
        }
      });
    });
  }

  function drawLegCircle(x, cx, cy, R, img, portrait, initials) {
    x.save();
    x.beginPath(); x.arc(cx, cy, R, 0, Math.PI * 2);
    x.fillStyle = img ? "rgba(255,255,255,.09)" : "#30246e"; x.fill();
    if (img) {
      x.save(); x.beginPath(); x.arc(cx, cy, R - 1, 0, Math.PI * 2); x.clip();
      if (portrait) {
        var w = img.naturalWidth || img.width || 1, h = img.naturalHeight || img.height || 1;
        var sc = Math.max(R * 2 / w, R * 2 / h);
        x.drawImage(img, cx - w * sc / 2, cy - h * sc / 2, w * sc, h * sc);
      } else drawContain(x, img, cx, cy, R * 1.48);
      x.restore();
    } else {
      var label = String(initials || "?");
      x.textAlign = "center"; x.fillStyle = "#ffffff";
      fitFont(x, "cond", 800, Math.round(R * 0.9), label, R * 1.6, 14);
      x.fillText(ellipsis(x, label, R * 1.6), cx, cy + Math.round(R * 0.28));
    }
    x.beginPath(); x.arc(cx, cy, R, 0, Math.PI * 2);
    x.strokeStyle = "rgba(214,196,255,.42)"; x.lineWidth = 2; x.stroke();
    x.restore();
  }

  function legDetail(l) {
    var matchup = l.away_abbr && l.home_abbr ? l.away_abbr + " @ " + l.home_abbr : "";
    var parts = [];
    if (l.market === "prop" && (l.player_name || l.player) && !matchup) parts.push(l.player_team || "");
    if (l.away_score != null && l.home_score != null && matchup) parts.push(l.away_abbr + " " + l.away_score + " @ " + l.home_abbr + " " + l.home_score + " · Final");
    else if (itemLive(l) && l.live_away_score != null && l.live_home_score != null && matchup) parts.push(l.away_abbr + " " + l.live_away_score + " @ " + l.home_abbr + " " + l.live_home_score + " · Live");
    else {
      parts.push(matchup);
      var t = etLabel(l.start_utc);
      if (t) parts.push(t);
    }
    return parts.filter(Boolean).join("   ·   ");
  }

  function drawParlayCard(pa, assets) {
    pa = pa || {}; assets = assets || {};
    var legs = parlayLegs(pa), n = legs.length;
    var W = 1080, H = 1440 + Math.max(0, n - 4) * 92;
    var c = document.createElement("canvas"), x = c.getContext("2d");
    c.width = W; c.height = H;
    var res = parlayResult(pa), odds = parlayPrice(pa), same = parlaySameGame(pa);
    backdrop(x, W, H, res.glow);
    brandHeader(x, W, assets);
    var uname = memberRow(x, W, pa, assets);

    function text(str, px, py, fam, weight, size, room, color, align, italic, min) {
      str = String(str == null ? "" : str);
      x.textAlign = align || "left"; x.fillStyle = color;
      fitFont(x, fam, weight, size, str, room, min || 18, italic);
      x.fillText(ellipsis(x, str, room), px, py);
      return x.measureText(str).width;
    }

    var sports = [];
    legs.forEach(function (l) { if (l.sport && sports.indexOf(l.sport) < 0) sports.push(l.sport); });
    var type = n + "-leg " + (same ? "same-game parlay" : "parlay");
    var caption = [sports.length === 1 ? (SPORT_LABELS[sports[0]] || sports[0]).toUpperCase() : sports.length > 1 ? "MULTI-SPORT" : "", type.toUpperCase()].filter(Boolean).join("   ·   ");

    text(caption, W / 2, 414, "sans", 700, 23, W - 160, "#b5aede", "center", false, 16);
    var oddsText = odds.text || "—";
    x.font = face("cond", 800, 80);
    var oddsW = Math.min(320, x.measureText(oddsText).width);
    var name = parlayName(pa);
    // The parlay name and combined odds share one line, separated by a thin divider.
    var oddsLabel = "COMBINED ODDS";
    var titleRoom = W - 160 - Math.max(oddsW, 190) - 64;
    text(name, 80, 493, "cond", 800, 76, titleRoom, "#ffffff", "left", false, 34);
    text(oddsText, W - 80, 484, "cond", 800, 80, 320, "#c9b8ff", "right", false, 36);
    text(oddsLabel, W - 80, 516, "sans", 700, 19, 320, "#b5aede", "right", false, 15);
    var divX = W - 80 - Math.max(oddsW, 190) - 32;
    x.fillStyle = "rgba(200,185,255,.28)"; x.fillRect(divX, 442, 2, 76);

    var top = 548, bottom = H - 502;
    var rowH = n ? Math.min(180, (bottom - top) / n) : 0;
    var listTop = top + Math.max(0, ((bottom - top) - rowH * n) / 2);

    legs.forEach(function (l, i) {
      var y = listTop + i * rowH, mid = y + rowH / 2;
      var art = (assets.legs && assets.legs[i]) || {};
      var imgs = art.images || [];
      var R = Math.min(49, rowH * 0.36);
      var cx = 80 + 50;
      if (imgs.length === 2) {
        x.save();
        x.beginPath(); x.arc(cx, mid, R, 0, Math.PI * 2);
        x.fillStyle = "rgba(255,255,255,.09)"; x.fill();
        x.strokeStyle = "rgba(214,196,255,.42)"; x.lineWidth = 2; x.stroke();
        drawContain(x, imgs[0], cx - R * 0.40, mid - R * 0.30, R * 1.02);
        drawContain(x, imgs[1], cx + R * 0.40, mid + R * 0.30, R * 1.02);
        x.restore();
      } else {
        var fallback = art.initials || (l.market === "prop" ? String(l.player_name || "?").slice(0, 1) : l.market === "total" ? (SPORT_LABELS[l.sport] || "O/U") : l.side) || "?";
        if (!imgs.length && !art.initials && l.market === "total") fallback = "O/U";
        drawLegCircle(x, cx, mid, R, imgs[0] || null, !!art.portrait, fallback);
      }

      var right = W - 80;
      var legPrice = l.price == null ? "" : String(kit.fmtPrice(l.price) || "");
      var st = { won: ["WON", "#3ddc84"], lost: ["LOST", "#ff6b7d"], push: ["PUSH", "#dfe4f7"], void: ["VOID", "#dfe4f7"] }[l.status];
      if (!st && itemLive(l)) st = ["LIVE", "#ff9aa8"];
      var rightW = 130;
      if (legPrice) text(legPrice, right, st ? mid - 4 : mid + 12, "cond", 700, rowH >= 100 ? 42 : 36, rightW, "#c9b8ff", "right", false, 22);
      if (st) text(st[0], right, legPrice ? mid + 29 : mid + 9, "sans", 700, rowH >= 100 ? 22 : 19, rightW, st[1], "right", false, 15);

      var tx = 208, room = right - rightW - 22 - tx;
      var prop = l.market === "prop" && (l.player_name || l.player);
      var main = prop ? String(l.player_name || l.player) : legSelection(l);
      var sub = legDetail(l);
      if (prop) sub = [legSelection(l), sub].filter(Boolean).join("   ·   ");
      var mainSize = rowH >= 125 ? 52 : rowH >= 100 ? 46 : 40;
      text(main, tx, mid - 5, "cond", 800, mainSize, room, "#ffffff", "left", false, 28);
      text(sub, tx, mid + (rowH >= 100 ? 34 : 29), "sans", 500, rowH >= 100 ? 25 : 22, room, "#b9b2e0", "left", false, 18);
      if (i < n - 1) {
        x.fillStyle = "rgba(200,185,255,.14)";
        x.fillRect(80, y + rowH - 1, W - 160, 1.5);
      }
    });

    var summary = [];
    var wonLegs = legs.filter(function (l) { return l.status === "won"; }).length;
    if (pa.status === "pending" || !pa.status) {
      if (wonLegs) summary.push(wonLegs + " of " + n + " legs won");
      var toWin = potentialWin(pa.units, odds.value);
      if (toWin) summary.push("To win " + toWin + (odds.estimated ? " est." : ""));
    } else if (pa.status === "won") {
      summary.push(wonLegs === n ? "All " + n + " legs won" : wonLegs + " of " + n + " legs won");
    }
    var books = [];
    legs.forEach(function (l) { if (l.book && books.indexOf(l.book) < 0) books.push(l.book); });
    if (!books.length && pa.book) books.push(pa.book);
    if (books.length === 1) summary.unshift(books[0]);
    else if (books.length > 1) summary.unshift("Multiple books");
    text(summary.join("   ·   "), W / 2, H - 458, "sans", 600, 27, W - 160, "#b9b2e0", "center", false, 18);

    var rs = 112, wordW, unW;
    do {
      x.font = face("cond", 800, rs, true); wordW = x.measureText(res.word).width;
      x.font = face("cond", 800, rs * 0.62, true); unW = res.units ? x.measureText(res.units).width + 36 : 0;
      if (wordW + unW <= W - 180) break;
      rs -= 4;
    } while (rs > 60);
    var startX = W / 2 - (wordW + unW) / 2;
    x.textAlign = "left";
    x.save(); x.shadowColor = rgba(res.glow, 0.55); x.shadowBlur = 36;
    x.font = face("cond", 800, rs, true); x.fillStyle = res.color;
    x.fillText(res.word, startX, H - 348);
    x.restore();
    if (res.units) {
      x.font = face("cond", 800, rs * 0.62, true); x.fillStyle = res.color;
      x.fillText(res.units, startX + wordW + 36, H - 351);
    }
    joinFooter(x, W, H, assets, "Join the club today", siteUrl(profileHash(uname)));
    if (typeof c.toDataURL === "function") c.toDataURL("image/png");
    return c;
  }

  function weekName(d) { try { return new Intl.DateTimeFormat("en-US", { timeZone: "UTC", month: "short", day: "numeric" }).format(new Date(d + "T12:00:00Z")); } catch (e) { return String(d || ""); } }

  function scorePhrase(p, away, home, isLive) {
    var a = Number(away), h = Number(home);
    var A = String(p.away_abbr || ""), Hm = String(p.home_abbr || "");
    if (a > h) return A + (isLive ? " leads " : " beat ") + Hm + " " + a + "–" + h;
    if (h > a) return Hm + (isLive ? " leads " : " beat ") + A + " " + h + "–" + a;
    return A + " and " + Hm + (isLive ? " are tied " : (p.sport === "soccer" ? " drew " : " tied ")) + a + "–" + h;
  }
  function pickShareText(p) {
    p = p || {};
    var who = String(p.username || "A member");
    var sel = String(kit.fmtLine(p.market, p.side, p.line) || "");
    var price = p.price == null ? "" : String(kit.fmtPrice(p.price) || "");
    var pick = sel + (price ? " (" + price + ")" : "");
    var net = Number(p.net_units), units = p.net_units != null && isFinite(net) ? kit.fmtUnits(net) : "";
    var hasGame = !!(p.away_abbr && p.home_abbr);
    var finished = p.status === "won" || p.status === "lost" || p.status === "push";
    var hasScore = p.away_score != null && p.home_score != null && isFinite(Number(p.away_score)) && isFinite(Number(p.home_score));
    var live = !finished && p.status !== "void" && p.live && p.live_away_score != null && p.live_home_score != null;
    var line;

    if (p.status === "won") { line = who + " cashed " + pick + (units ? " for " + units : ""); }
    else if (p.status === "lost") { line = units ? who + " lost " + Math.abs(net).toFixed(2) + "u on " + pick : who + " missed on " + pick; }
    else if (p.status === "push") { line = who + " pushed on " + pick; }
    else if (p.status === "void") { line = who + "'s " + pick + " pick was voided"; }
    else { line = who + " picked " + pick; }

    if (hasGame) {
      if (finished && hasScore) {
        if (p.market === "total") {
          var sum = Number(p.away_score) + Number(p.home_score);
          var unit = p.sport === "soccer" || p.sport === "nhl" ? "goal" : p.sport === "mlb" ? "run" : "point";
          line += " as " + p.away_abbr + " and " + p.home_abbr + " combined for " + sum + " " + unit + (sum === 1 ? "" : "s");
        } else {
          line += " as " + scorePhrase(p, p.away_score, p.home_score, false);
        }
      } else if (p.status === "void") {
        line = who + "'s " + pick + " pick for " + p.away_abbr + " @ " + p.home_abbr + " was voided";
      } else {
        line += " in " + p.away_abbr + " @ " + p.home_abbr;
        if (!finished && p.status !== "void" && !live) line = who + " picked " + pick + " for " + p.away_abbr + " @ " + p.home_abbr;
        if (live) line = who + " picked " + pick + " for " + p.away_abbr + " @ " + p.home_abbr + ", and " + scorePhrase(p, p.live_away_score, p.live_home_score, true);
        if (isOpen(p)) {
          var match = p.away_abbr + " @ " + p.home_abbr;
          var scheduled = etParts(p.start_utc);
          if (live) {
            if (p.market === "total") {
              var totalNow = Number(p.live_away_score) + Number(p.live_home_score);
              var noun = p.sport === "soccer" || p.sport === "nhl" ? "goal" : p.sport === "mlb" ? "run" : "point";
              if (totalNow === 0) line = who + " is riding " + pick + " live in " + match + ", with no " + noun + "s yet";
              else line = who + " is riding " + pick + " live in " + match + ", with " + totalNow + " combined " + noun + (totalNow === 1 ? "" : "s") + " so far";
            } else {
              line = who + " is riding " + pick + " live, and " + scorePhrase(p, p.live_away_score, p.live_home_score, true);
            }
          } else if (hasScore) {
            line = who + " locked in " + pick + " for " + match + ". The game ended " + p.away_abbr + " " + p.away_score + ", " + p.home_abbr + " " + p.home_score + ", and the pick is awaiting a result";
          } else if (p.live) {
            line = who + " is riding " + pick + " live in " + match;
          } else {
            line = who + " locked in " + pick + " for " + match;
            if (scheduled) line += (Date.parse(p.start_utc) > Date.now() ? ", starting " : ", scheduled for ") + scheduled.date + " at " + scheduled.time + " ET";
          }
        }
      }
    } else if (isOpen(p)) {
      line = who + " locked in " + pick;
    }
    return line + ". Join the club today.";
  }
  function pickShareUrl(p) { return siteUrl(profileHash(p && p.username)); }

  function downloadCanvas(blob, name) {
    var a = document.createElement("a"); a.href = URL.createObjectURL(blob); a.download = name;
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(function () { URL.revokeObjectURL(a.href); }, 4000);
    if (notify) notify("Picture saved");
  }

  function sendBlob(blob, name, payload) {
    if (!blob) return;
    payload = payload || {};
    var file = null;
    try { file = new File([blob], name, { type: "image/png" }); } catch (e) {}
    var filesOnly = file ? { files: [file] } : null;
    var supported = false;
    try { supported = !!(file && navigator.share && navigator.canShare && navigator.canShare(filesOnly)); } catch (e) {}
    if (supported) {
      var data = { files: [file], title: "Degenerate Sports Club" };
      // Put the link in the text. Android sends an image intent with one text extra,
      // and some receiving apps drop a separate URL when files are attached.
      if (payload.text) data.text = payload.text + (payload.url ? "\n" + payload.url : "");
      else if (payload.url) data.text = payload.url;
      try {
        var sent = navigator.share(data);
        if (sent && sent.catch) sent.catch(function (err) {
          // The person closed the share sheet; leave them on the preview.
          if (err && err.name === "AbortError") return;
          downloadCanvas(blob, name);
        });
        return;
      } catch (e) {}
    }
    downloadCanvas(blob, name);
  }

  function shareCanvas(canvas, name, payload) {
    if (preview && preview.canvas === canvas && preview.blob) { sendBlob(preview.blob, name, payload); return; }
    if (weekCanvas && weekCanvas === canvas && weekBlob) { sendBlob(weekBlob, name, payload); return; }
    canvas.toBlob(function (blob) { sendBlob(blob, name, payload); }, "image/png");
  }

  var preview = null;
  function showPreview(canvas, name, alt, payload) {
    var el = document.getElementById("flairOverlay");
    if (!el) { el = document.createElement("div"); el.id = "flairOverlay"; el.className = "flair-overlay"; document.body.appendChild(el); }
    var current = { canvas: canvas, name: name, payload: payload || null, blob: null };
    preview = current;
    // Prepare the image now so Share opens the phone's share sheet directly from the tap.
    if (canvas.toBlob) canvas.toBlob(function (blob) { if (blob) current.blob = blob; }, "image/png");
    el.hidden = false;
    el.innerHTML = '<div class="flair-dialog" role="dialog" aria-modal="true" aria-label="Share card"><div class="flair-dialog-head"><h3>Share card</h3>' +
      '<button type="button" class="comm-close-btn" data-flair-close aria-label="Close">✕</button></div>' +
      '<img src="' + canvas.toDataURL("image/png") + '" alt="' + esc(alt) + '">' +
      '<div class="comm-modal-actions flair-dialog-actions"><button type="button" class="btn primary flair-send-btn" data-flair-send>' +
      '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 15V4M8 8l4-4 4 4"/><path d="M5 13v6h14v-6"/></svg>Share</button>' +
      (payload && payload.url ? '<button type="button" class="btn flair-copy-btn" data-flair-copy>Copy link</button>' : "") + "</div></div>";
    var b = el.querySelector("[data-flair-send]"); if (b && b.focus) b.focus({ preventScroll: true });
  }
  function closePreview() { var el = document.getElementById("flairOverlay"); if (el) el.hidden = true; preview = null; }

  function copyPreviewLink(btn) {
    if (!preview || !preview.payload || !preview.payload.url) return;
    var url = preview.payload.url;
    var done = function () { if (btn) btn.textContent = "Link copied"; if (notify) notify("Link copied"); };
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) { navigator.clipboard.writeText(url).then(done, function () {}); return; }
    } catch (e) {}
  }

  var shareBusy = false;
  function openPickShare(p) {
    if (!p || (p.status !== "won" && p.status !== "pending") || shareBusy) return;
    shareBusy = true;
    refreshItem(p).then(function (q) {
      return preparePickCard(q, true).then(function (c) {
        shareBusy = false;
        var sel = kit.fmtLine(q.market, q.side, q.line);
        var won = q.status === "won";
        showPreview(c, "dsc-" + String(q.username || "pick").replace(/[^A-Za-z0-9_]/g, "") + (won ? "-win.png" : "-pick.png"),
          q.username + (won ? " won: " : " picked ") + sel + " " + kit.fmtPrice(q.price),
          { text: pickShareText(q), url: pickShareUrl(q) });
      });
    }).catch(function () { shareBusy = false; });
  }
  function openParlayShare(pa) {
    if (!pa || (pa.status !== "won" && pa.status !== "pending") || shareBusy) return;
    shareBusy = true;
    refreshParlay(Object.assign({ kind: "parlay" }, pa)).then(function (q) {
      return prepareParlayCard(q).then(function (c) {
        shareBusy = false;
        showPreview(c, "dsc-" + String(q.username || "pick").replace(/[^A-Za-z0-9_]/g, "") + "-parlay.png",
          q.username + " parlay: " + parlayName(q) + " " + parlayPrice(q).text,
          { text: parlayShareText(q), url: pickShareUrl(q) });
      });
    }).catch(function () { shareBusy = false; });
  }

  document.addEventListener("click", function (e) {
    var t = e.target && e.target.closest ? e.target.closest("[data-flair-share],[data-flair-parlay],[data-flair-close],[data-flair-send],[data-flair-copy]") : null;
    if (!t) {
      if (e.target && e.target.id === "flairOverlay") closePreview();
      return;
    }
    if (t.hasAttribute("data-flair-share")) {
      e.preventDefault();
      var picked = pickById(t.getAttribute("data-flair-share"));
      if (canShareItem(picked)) openPickShare(picked);
    }
    else if (t.hasAttribute("data-flair-parlay")) {
      e.preventDefault();
      var parlay = parlayById(t.getAttribute("data-flair-parlay"));
      if (canShareItem(parlay)) openParlayShare(parlay);
    }
    else if (t.hasAttribute("data-flair-close")) closePreview();
    else if (t.hasAttribute("data-flair-send") && preview) shareCanvas(preview.canvas, preview.name, preview.payload);
    else if (t.hasAttribute("data-flair-copy")) copyPreviewLink(t);
  });
  // The recap's own Share button sends the picture it first drew; send the flair version instead.
  document.addEventListener("click", function (e) {
    var t = e.target && e.target.closest ? e.target.closest('[data-game-act="share-card"]') : null;
    var img = t && document.querySelector("#gmOverlay img.gm-card-img[data-flair='1']");
    if (!t || !img || !weekCanvas) return;
    e.preventDefault(); e.stopPropagation();
    shareCanvas(weekCanvas, "dsc-week.png", weekPayload);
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
  var weekBusy = false, weekTimer = null, weekCanvas = null, weekPayload = null, weekBlob = null;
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
    Promise.all([data.catch(function () { return null; }), fontsReady(), loadImage("./dsc-ticket.svg" + version(), false), loadImage("./russdex-mark.png" + version(), false)]).then(function (res) {
      weekBusy = false;
      res[1] = { ticket: res[2], russdex: res[3] };
      var d = res[0] || { username: name, week: "" };
      if (!img.isConnected || img.getAttribute("data-flair")) return;
      try {
        var c = drawWeekCard({ username: d.username || name, week: d.week || "" }, lines, res[1]);
        img.setAttribute("data-flair", "1");
        weekCanvas = c;
        weekBlob = null;
        if (c.toBlob) c.toBlob(function (blob) { if (weekCanvas === c) weekBlob = blob; }, "image/png");
        var wn = d.username || name;
        weekPayload = { text: wn + "'s week on Degenerate Sports Club. Join the club today.", url: siteUrl(profileHash(wn)) };
        img.src = c.toDataURL("image/png");
      } catch (e) { img.setAttribute("data-flair", "skip"); }
    });
  }

  global.RussdexFlair = {
    flameHtml: flameHtml,
    drawPickCard: drawPickCard,
    preparePickCard: preparePickCard,
    pickShareText: pickShareText,
    pickShareUrl: pickShareUrl,
    qrMatrix: qrMatrix,
    drawWeekCard: drawWeekCard,
    recapLinesFromAlt: recapLinesFromAlt,
    openPickShare: openPickShare,
    drawParlayCard: drawParlayCard,
    prepareParlayCard: prepareParlayCard,
    parlayShareText: parlayShareText,
    openParlayShare: openParlayShare,
    refresh: schedule,
    _streaks: function () { return streaks; }
  };
})(typeof window !== "undefined" ? window : globalThis);
