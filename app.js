(function () {
  "use strict";

  var SAVED_KEY = "spm_saved_games_v1";
  var MY_PICKS_KEY = "russdex_my_picks_v1";
  var state = {
    data: null,
    view: "slate",
    sport: "all",
    soccerLeague: "all",
    soccerStatsLeague: "all",
    scope: "all",
    saved: Object.create(null),
    refreshing: false,
    refreshError: null,
    liveBase: null,
    automationUrl: null,
    liveConnection: null,
    liveStatus: "disabled",
    source: "published",
    pendingLiveRender: false,
    open: {},
    scenario: {},
    calc: { odds: "-110", prob: "55", oddsA: "-110", oddsB: "-110", side: "a" },
    loadedAt: null,
    error: null,
    breakUntil: 0,
    changes: [],
    images: Object.create(null),
    props: null,
    propResults: null,
    books: null,
    propStat: {},
    gameTab: {},
    propView: { sport: "", stat: "", sort: "line", query: "" },
    resultSport: "all",
    resultPeriod: "week",
    rxTrendMetric: "win",
    rxDrill: null,
    rxSportMetric: "win",
    teams: null,
    live: { scores: {}, odds: {}, props: {}, at: {}, pulled: 0, busy: false, failed: "" },
    teamSport: "",
    teamSort: "win_pct",
    team: null,
    teamFiles: {},
    teamSorted: {},
    teamStat: {},
    whatif: {},
    priceDays: {},
    sessionLines: {},
    lineKind: {},
    pulseView: "games",
    slateSort: "time",
    slateFilter: "all",
    gapMarket: "all",
    injuryFilter: "key",
    resultsTab: "russdex",
    picksFilter: "all",
    myPicks: [],
    searchOpen: false,
    searchQuery: ""
  };


  function $(sel, root) { return (root || document).querySelector(sel); }
  // Rewrite known explanatory text from already-published data only when displaying it.
  function brandText(s) {
    if (typeof s !== "string" || !/model/i.test(s)) return s;
    return s
      .replace(/Dixon-Coles xG model projects /g, "Russdex (Dixon-Coles xG) projects ")
      .replace(/(^|>)model (spread|total|ML) /g, "$1Russdex $2 ")
      .replace(/\bmodel disagreement\b/g, "Russdex disagreement")
      .replace(/\blow model agreement\b/g, "low Russdex agreement")
      .replace(/\bModel and market disagree by /g, "Russdex and market disagree by ")
      .replace(/\bfirst pregame model and market forecasts\b/g, "first pregame Russdex and market forecasts")
      .replace(/\blineup model unavailable\b/g, "Russdex lineup data unavailable")
      .replace(/\bAwaiting model snapshot\b/g, "Waiting for Russdex");
  }
  function esc(s) {
    return brandText(String(s == null ? "" : s))
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }
  function num(x) { return typeof x === "number" && isFinite(x); }
  function pct(x, d) {
    if (!num(x)) return "—";
    return (x * 100).toFixed(d == null ? 1 : d) + "%";
  }
  function signedPct(x, d) {
    if (!num(x)) return "—";
    var v = (x * 100).toFixed(d == null ? 1 : d);
    return (x > 0 ? "+" : "") + v + "%";
  }
  function fixed(x, d) {
    if (!num(x)) return "—";
    return Number(x).toFixed(d == null ? 1 : d);
  }
  function lineFmt(x) { return num(x) ? String(Number(x.toFixed(3))) : "—"; }
  function spreadFmt(x) {
    if (!num(x)) return "—";
    var v = Number(x);
    var s = lineFmt(Math.abs(v));
    if (v > 0) return "+" + s;
    if (v < 0) return "−" + s;
    return "PK";
  }
  function american(x) {
    if (!num(x)) return "—";
    var v = Math.round(x);
    return (v > 0 ? "+" : "") + v;
  }
  function money(x) {
    if (!num(x)) return "—";
    var sign = x < 0 ? "-" : "";
    return sign + "$" + Math.abs(x).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }
  function titleCase(s) {
    s = String(s || "");
    return s ? s.charAt(0).toUpperCase() + s.slice(1) : s;
  }
  function marketLabel(m) {
    if (m === "moneyline") return "Moneyline";
    if (m === "spread") return "Spread";
    if (m === "total") return "Total";
    if (m === "prop") return "Player prop";
    return titleCase(m);
  }
  function sportLabel(s) { s = String(s || "").toLowerCase(); return ({ ncaaf: "NCAAF", ncaab: "NCAAB", cfb: "CFB", cbb: "CBB", ufc: "UFC", soccer: "Soccer" })[s] || s.toUpperCase(); }
  function isUfc(s) { return String(s || "").toLowerCase() === "ufc"; }
  function isSoccer(s) { return String(s || "").toLowerCase() === "soccer"; }


  function formatET(iso) {
    if (!iso) return "unknown";
    var d = new Date(iso);
    if (isNaN(d.getTime())) return String(iso);
    try {
      return new Intl.DateTimeFormat("en-US", {
        timeZone: "America/New_York",
        month: "short", day: "numeric",
        hour: "numeric", minute: "2-digit"
      }).format(d) + " ET";
    } catch (e) {
      return d.toISOString();
    }
  }

  function games() { return (state.data && state.data.slate) || []; }
  function signals() { return (state.data && state.data.consolidated_discrepancies) || []; }

  function gameKey(g) { return String(g.sport) + ":" + String(g.event_id); }

  function loadSaved() {
    try {
      var x = JSON.parse(localStorage.getItem(SAVED_KEY) || "[]");
      if (Array.isArray(x)) x.forEach(function (id) { if (typeof id === "string") state.saved[id] = true; });
    } catch (e) {}
  }
  function saveSaved() {
    try { localStorage.setItem(SAVED_KEY, JSON.stringify(Object.keys(state.saved))); } catch (e) {}
  }

  // The legacy V2.4 exporter stored total probabilities as under/over while
  // declaring over/under labels. Explicit producer metadata takes precedence.
  function normalizeDashboard(data) {
    if (!data || !data.meta || !Array.isArray(data.slate) || !Array.isArray(data.consolidated_discrepancies)) {
      throw new Error("Invalid dashboard snapshot");
    }
    var meta = data.meta;
    var order = meta.total_probability_order ||
      (meta.schema_version === "v2.4" && (!meta.dashboard_revision || meta.dashboard_revision === "v2.5-wave2") ? "under_over" : "unknown");
    meta.client_total_order = order === "under_over" ? "corrected" : order === "over_under" ? "verified" : "unknown";
    function swap(obj, a, b) {
      if (!obj) return;
      var x = obj[a]; obj[a] = obj[b]; obj[b] = x;
    }
    data.slate.concat(data.recent || []).forEach(function (g) {
      // College has always exported over/under. Older pro snapshots used under/over.
      // Explicit game metadata wins, including on carried and historical cards.
      var gameOrder = g.total_probability_order || (/^(ncaaf|ncaab|ufc|soccer)$/.test(g.sport) ? "over_under" : order);
      (g.markets || []).forEach(function (m) {
        if (m.market !== "total") return;
        var sourceOrder = m.total_probability_order || gameOrder;
        if (sourceOrder === "under_over") {
          swap(m.model, "prob_a", "prob_b");
          swap(m.consensus, "fair_prob_a", "fair_prob_b");
          swap(m.market_informed, "prob_a", "prob_b");
        }
        m.total_probability_order = sourceOrder === "under_over" || sourceOrder === "over_under" ? "over_under" : "unknown";
      });
      g.total_probability_order = gameOrder === "under_over" || gameOrder === "over_under" ? "over_under" : "unknown";
    });
    return data;
  }

  function totalOrderKnown(m) {
    return m.market !== "total" || (m.total_probability_order ? m.total_probability_order === "over_under" : state.data.meta.client_total_order !== "unknown");
  }
  // ---------- Straight from the public feeds ----------
  // Refresh asks ESPN for scores and Action Network for odds and props, from this device. The published file still
  // supplies our own numbers. If a feed fails or looks wrong, the published prices stay.
  var FEED = { nba: ["basketball/nba", "nba"], nfl: ["football/nfl", "nfl"], nhl: ["hockey/nhl", "nhl"], mlb: ["baseball/mlb", "mlb"], ncaaf: ["football/college-football", "ncaaf"], ncaab: ["basketball/mens-college-basketball", "ncaab"] };
  // College games come from model/college.py. No plays, props or injuries there yet.
  var COLLEGE = { ncaaf: "college football", ncaab: "college basketball" };
  function weekly(sport) { return sport === "nfl" || sport === "ncaaf"; }        // the odds feed lists the whole week at once
  // College basketball files are big, so this phone only fetches them while that list is open.
  function wanted(g) { return FEED[g.sport] && (g.sport !== "ncaab" || (state.view === "slate" && state.sport === "ncaab") || (state.view === "game" && state.game === gameKey(g))); }
  function soccerSlug(g) { var s = g.sport === "soccer" && (g.soccer || {}).league; return /^[a-z]{3,5}\.[a-z0-9.]{1,20}$/.test(s || "") ? s : null; }
  var FEED_BOOKS = { 68: "DraftKings", 69: "FanDuel", 75: "BetMGM", 49: "Caesars", 123: "Caesars", 71: "BetRivers" };
  var PROP_BOOKS = { 68: "DraftKings", 69: "FanDuel", 75: "BetMGM", 49: "Caesars", 71: "BetRivers" };
  var PROP_TYPES = {
    nba: { pts: "27_points", reb: "23_rebounds", ast: "26_assists", fg3m: "21_3fgm", pra: "85_points_rebounds_assists" },
    nfl: { pass_yds: "9_passing_yards", pass_tds: "11_passing_tds", rush_yds: "12_rushing_yards", rec: "15_receptions", rec_yds: "16_receiving_yards" },
    nhl: { sog: "31_shots_on_goal", hpts: "280_points", hast: "279_assists" }
  };
  var ABBR = { GSW: "GS", NOP: "NO", NYK: "NY", SAS: "SA", UTA: "UTAH", WAS: "WSH", PHO: "PHX", BRK: "BKN", LAR: "LA", LAK: "LA", NJD: "NJ", SJS: "SJ", TBL: "TB", MON: "MTL", VEG: "VGK", CLB: "CBJ", JAC: "JAX", CWS: "CHW", OAK: "ATH", AZ: "ARI", KCR: "KC", SDP: "SD", SFG: "SF", TBR: "TB" };
  function abbrKey(x) { x = String(x || "").toUpperCase(); return ABBR[x] || x; }
  function etDate(t) { return etDay(t).replace(/-/g, ""); }
  function lateGames() { return (state.data.recent || []).filter(function (g) { return !isFinal(g) && started(g) && g.away && g.home; }).map(function (g) { g.past = true; return g; }); }

  async function feed(url) {
    var controller = typeof AbortController !== "undefined" ? new AbortController() : null;
    var timer = controller ? setTimeout(function () { controller.abort(); }, 12000) : null;
    try {
      var res = await fetch(url, { signal: controller ? controller.signal : undefined, credentials: "omit" });
      if (!res.ok) throw new Error("HTTP " + res.status);
      return await res.json();
    } finally { if (timer !== null) clearTimeout(timer); }
  }

  // Run every request, keep whatever arrives, then report if any failed.
  async function each(jobs, fn) {
    var failed = 0;
    await Promise.all(Object.keys(jobs).map(async function (k) { try { await fn(k.split("|")); } catch (e) { failed++; } }));
    if (failed) throw new Error(failed + " requests failed");
  }
  async function pullScores() {
    var list = games().concat(lateGames()).filter(function (g) { return (wanted(g) || soccerSlug(g)) && !isFinal(g) && Date.parse(g.start_utc) <= Date.now() + 6e5; }), jobs = {};
    list.forEach(function (g) { jobs[g.sport + "|" + etDate(g.start_utc) + (g.sport === "soccer" ? "|" + soccerSlug(g) : "")] = 1; });
    await each(jobs, async function (p) {
      var j = await feed("https://site.web.api.espn.com/apis/site/v2/sports/" + (p[2] ? "soccer/" + p[2] : FEED[p[0]][0]) + "/scoreboard?dates=" + p[1] + (COLLEGE[p[0]] ? "&groups=" + (p[0] === "ncaaf" ? 80 : 50) + "&limit=400" : "&limit=100"));
      (j.events || []).forEach(function (e) {
        var c = (e.competitions || [])[0] || {}, t = (c.status || {}).type || {}, by = {};
        (c.competitors || []).forEach(function (x) { by[x.homeAway] = x; });
        if (window.RussdexPregame) window.RussdexPregame.record(p[0] + ":" + e.id, window.RussdexPregame.competitionState(c));
        if (!by.home || !by.away || !/^(in|post)$/.test(t.state)) return;
        var h = Number(by.home.score), a = Number(by.away.score);
        if (!isFinite(h) || !isFinite(a)) return;
        state.live.scores[p[0] + ":" + e.id] = { h: h, a: a, state: t.state, final: t.completed === true && (p[2] ? /^STATUS_FULL_TIME$/ : /FINAL/).test(t.name || ""), text: String(t.shortDetail || t.detail || ""), period: Number((c.status || {}).period) || null, clock: String((c.status || {}).displayClock || "") };
      });
    });
  }

  // Same fee removal as the server (power method): find k where x^k + y^k = 1.
  function noFee(x, y) {
    var lo = 1, hi = 5;
    for (var i = 0; i < 50; i++) { var k = (lo + hi) / 2; if (Math.pow(x, k) + Math.pow(y, k) > 1) lo = k; else hi = k; }
    return Math.pow(x, lo) / (Math.pow(x, lo) + Math.pow(y, lo));
  }
  // Main line per book: both sides at the same number, no alternates or live prices, closest to even.
  function bookQuote(rows, kind, g) {
    var ok = (Array.isArray(rows) ? rows : []).filter(function (o) { return o && !o.is_live && !o.is_alt_market && (!o.period || o.period === "event") && (o.line_status || "normal") === "normal" && americanToDecimal(o.odds); });
    var A = kind === "total" ? "over" : "away", B = kind === "total" ? "under" : "home", best = null;
    // A row whose side and team disagree belongs to nobody (the model's own reader skips these too).
    function mine(o, side) { return o.side === side || (side === "home" && o.team_id === g.home_team_id) || (side === "away" && o.team_id === g.away_team_id); }
    function is(o, side) { return mine(o, side) && !(side === "home" ? mine(o, "away") : side === "away" && mine(o, "home")); }
    ok.filter(function (o) { return is(o, A); }).forEach(function (a) {
      ok.filter(function (o) { return is(o, B); }).forEach(function (b) {
        if (kind !== "moneyline" && (!num(a.value) || !num(b.value) || (kind === "spread" ? a.value !== -b.value : a.value !== b.value))) return;
        var x = 1 / americanToDecimal(a.odds), y = 1 / americanToDecimal(b.odds);
        if (x + y < 1 || x + y > 1.12) return;
        var gap = Math.abs(x - y);
        if (!best || gap < best.gap) best = { gap: gap, p: noFee(x, y), line: kind === "moneyline" ? 0 : b.value, a: { price: a.odds, line: kind === "moneyline" ? null : a.value }, b: { price: b.odds, line: kind === "moneyline" ? null : b.value } };
      });
    });
    return best;
  }
  function fairAt(list) {   // most common line, then the average chance of the books on it
    var count = {}, mid = list.map(function (x) { return x.line; }).sort(function (a, b) { return a - b; })[Math.floor(list.length / 2)];
    list.forEach(function (x) { count[x.line] = (count[x.line] || 0) + 1; });
    var line = Number(Object.keys(count).sort(function (a, b) { return count[b] - count[a] || Math.abs(a - mid) - Math.abs(b - mid) || a - b; })[0]);
    var at = list.filter(function (x) { return x.line === line; }), z = at.reduce(function (t, x) { return t + Math.log(x.p / (1 - x.p)); }, 0) / at.length;
    return { line: line, p: 1 / (1 + Math.exp(-z)), n: at.length };
  }
  function findGame(sport, away, home, start) {
    return games().filter(function (g) { return g.sport === sport && abbrKey(g.away.abbr) === abbrKey(away) && abbrKey(g.home.abbr) === abbrKey(home) && Math.abs(Date.parse(g.start_utc) - Date.parse(start)) < 432e5; })[0];
  }
  // A feed sometimes hands a book's two prices to the wrong teams. Drop a moneyline that has the spread's underdog winning, and a spread far from the other books'.
  function dropSwapped(g, out) {
    var mid = function (x) { x = x.slice().sort(function (a, b) { return a - b; }); return x.length ? x[Math.floor(x.length / 2)] : null; }, close = g.sport === "nhl" || g.sport === "mlb" || g.sport === "soccer", old = (marketOf(g, "spread").consensus || {}).line;
    var lines = Object.keys(out.spread || {}).map(function (n) { return out.spread[n].line; }), line = lines.length > 2 || !num(old) ? mid(lines) : old;      // the home team's spread
    if (num(line) && !close) Object.keys(out.spread || {}).forEach(function (n) { if (Math.abs(out.spread[n].line - line) > 7) delete out.spread[n]; });
    if (num(line) && Math.abs(line) >= (close ? 1.5 : 2.5)) Object.keys(out.moneyline || {}).forEach(function (n) {
      var home = 1 - out.moneyline[n].p; if (line < 0 ? home < 0.45 : home > 0.55) delete out.moneyline[n];
    });
    Object.keys(out).forEach(function (k) { if (Object.keys(out[k]).length < 2) delete out[k]; });
  }
  async function pullOdds() {
    var jobs = {};
    games().forEach(function (g) { if (wanted(g) && !started(g)) jobs[g.sport + (weekly(g.sport) ? "|" : "|" + etDate(g.start_utc))] = 1; });
    await each(jobs, async function (p) {
      var j = await feed("https://api.actionnetwork.com/web/v2/scoreboard/" + FEED[p[0]][1] + "?bookIds=68,69,75,123,49,71&periods=event" + (p[0] === "ncaab" ? "&division=D1" : "") + (p[1] ? "&date=" + p[1] : ""));
      (j.games || []).forEach(function (x) {
        var t = {};
        (x.teams || []).forEach(function (y) { t[y.id] = y.abbr; });
        var g = x.status === "scheduled" && (COLLEGE[p[0]] ? games().filter(function (y) { return y.sport === p[0] && y.odds_id === x.id; })[0] : findGame(p[0], t[x.away_team_id], t[x.home_team_id], x.start_time));
        if (!g) return;
        var out = {};
        ["moneyline", "spread", "total"].forEach(function (kind) {
          var by = {};
          [49, 123, 68, 69, 75, 71].forEach(function (b) { var q = bookQuote((((x.markets || {})[b] || {}).event || {})[kind], kind, x); if (q) by[FEED_BOOKS[b]] = q; });
          out[kind] = by;
        });
        dropSwapped(g, out);
        if (Object.keys(out).length) { state.live.odds[gameKey(g)] = { at: Date.now(), markets: out }; state.live.at.odds = Date.now(); }
      });
    });
  }
  async function pullProps() {
    var jobs = {};
    games().forEach(function (g) { if (PROP_TYPES[g.sport] && !started(g)) Object.keys(PROP_TYPES[g.sport]).forEach(function (s) { jobs[g.sport + "|" + s + (g.sport === "nfl" ? "|" : "|" + etDate(g.start_utc))] = 1; }); });
    await each(jobs, async function (p) {
      var type = "core_bet_type_" + PROP_TYPES[p[0]][p[1]];
      var j = await feed("https://api.actionnetwork.com/web/v2/scoreboard/" + FEED[p[0]][1] + "/markets?customPickTypes=" + type + (p[2] ? "&date=" + p[2] : ""));
      var where = {}, names = {}, teams = {}, sides = {}, best = {}, found = {};
      (j.games || []).forEach(function (x) {
        var a = x.away_team || {}, h = x.home_team || {}, g = x.status === "scheduled" && findGame(p[0], a.abbr, h.abbr, x.start_time);
        if (g) { where[x.id] = gameKey(g); teams[a.id] = a.abbr; teams[h.id] = h.abbr; }
      });
      (j.players || []).forEach(function (x) { names[x.id] = [x.full_name, teams[x.team_id]]; });
      Object.keys(j.markets || {}).forEach(function (b) {
        if (!PROP_BOOKS[b]) return;
        ((j.markets[b].event || {})[type] || []).forEach(function (o) {
          if (!where[o.event_id] || !(names[o.player_id] || [])[0] || o.is_live || o.is_alt_market || (o.line_status || "normal") !== "normal" || !/^(over|under)$/.test(o.side) || !num(o.value) || !americanToDecimal(o.odds)) return;
          var id = [o.event_id, o.player_id, b, o.value].join("|"); (sides[id] = sides[id] || {})[o.side] = o.odds;
        });
      });
      Object.keys(sides).forEach(function (id) {
        var q = sides[id], x = id.split("|");
        if (!q.over || !q.under) return;
        var a = 1 / americanToDecimal(q.over), b = 1 / americanToDecimal(q.under), key = x.slice(0, 3).join("|"), gap = Math.abs(a / (a + b) - 0.5);
        if (a + b >= 1 && a + b <= 1.15 && (!best[key] || gap < best[key].gap)) best[key] = { gap: gap, p: a / (a + b), line: Number(x[3]), over: q.over, under: q.under, book: PROP_BOOKS[x[2]], event: x[0], player: x[1] };
      });
      Object.keys(best).forEach(function (key) { var b = best[key], g = found[where[b.event]] = found[where[b.event]] || {}; (g[b.player] = g[b.player] || []).push(b); });
      Object.keys(found).forEach(function (gk) {
        var board = {};
        Object.keys(found[gk]).forEach(function (pl) {
          var f = fairAt(found[gk][pl]);
          board[names[pl][0]] = { team: names[pl][1], line: f.line, p_over: f.p, n: f.n, books: found[gk][pl].map(function (b) { return { book: b.book, line: b.line, over: b.over, under: b.under }; }) };
        });
        state.live.at.props = Date.now();
        (state.live.props[gk] = state.live.props[gk] || {})[p[1]] = { at: Date.now(), board: board };
      });
    });
  }

  // Lay the newer pulls over the published file. Runs again whenever a new file arrives.
  function applyLive() {
    if (!state.data) return;
    var made = Date.parse(state.data.meta.generated_at_et) || 0, propsMade = state.props ? Date.parse(state.props.generated_at) || 0 : 0;
    games().concat(lateGames()).forEach(function (g) {
      var s = state.live.scores[gameKey(g)];
      if (!s || isFinal(g)) return;
      if (s.final) g.result = { home_score: s.h, away_score: s.a, end_type: (/(\d?OT|SO)\b/.exec(s.text) || ["REG"])[0] };
      else g.now = s;
    });
    games().forEach(function (g) {
      var o = state.live.odds[gameKey(g)];
      if (!o || o.at < made || started(g)) return;
      if (window.RussdexParlays && window.RussdexParlays.rememberPublishedGame) window.RussdexParlays.rememberPublishedGame(g);
      Object.keys(o.markets).forEach(function (kind) {
        var m = marketOf(g, kind), by = o.markets[kind], names = Object.keys(by), over = kind === "total";
        if (!m.market || !m.side_labels || (over && m.side_labels.a !== "over")) return;
        var f = fairAt(names.map(function (n) { return by[n]; })), old = m.consensus || {};
        if (kind !== "moneyline" && num(old.line) && old.line !== f.line && m.model) m.model = Object.assign({}, m.model, { prob_a: null, prob_b: null });   // that chance was for the old line
        m.consensus = Object.assign({}, old, { line: kind === "moneyline" ? null : f.line, fair_prob_a: f.p, fair_prob_b: 1 - f.p, n_books: f.n, books: names });
        m.books = names.map(function (n) { return { book: n, a: by[n].a, b: by[n].b, stale: false }; });
        m.best = ["a", "b"].map(function (k) {
          var top = names.slice().sort(function (x, y) {
            var p = by[x][k], q = by[y][k], better = kind === "moneyline" ? 0 : over && k === "a" ? p.line - q.line : q.line - p.line;
            return better || americanToDecimal(q.price) - americanToDecimal(p.price);
          })[0];
          return { side: m.side_labels[k], book: top, book_display: top, line: by[top][k].line, price: by[top][k].price, stale: false };
        });
      });
      g.pricedAt = o.at;
      var snap = { t: new Date(o.at).toISOString() }, sp = marketOf(g, "spread"), tt = marketOf(g, "total");
      if (num((sp.consensus || {}).line)) snap.spread = sp.consensus.line;
      if (num((tt.consensus || {}).line)) snap.total = tt.consensus.line;
      var hist = state.sessionLines[gameKey(g)] || (state.sessionLines[gameKey(g)] = []);
      if (!hist.length || hist[hist.length - 1].spread !== snap.spread || hist[hist.length - 1].total !== snap.total) hist.push(snap);
      if (hist.length > 40) hist.shift();
    });
    if (state.props && Object.keys(state.live.props).length && window.RussdexParlays && window.RussdexParlays.rememberPublishedProps) window.RussdexParlays.rememberPublishedProps(state.props);
    if (state.props) Object.keys(state.live.props).forEach(function (gk) {
      var g = gameFor(gk), pulled = state.live.props[gk];
      if (!g || started(g)) return;
      var rows = state.props.games[gk] = state.props.games[gk] || {};
      Object.keys(pulled).forEach(function (k) {
        if (pulled[k].at < propsMade) return;
        var board = pulled[k].board;
        Object.keys(rows).forEach(function (n) { if (!board[n] && rows[n].stats[k]) delete rows[n].stats[k]; });
        Object.keys(board).forEach(function (n) {
          var x = board[n], r = rows[n] = rows[n] || { team: x.team, stats: {} };
          r.stats[k] = Object.assign({}, r.stats[k], { line: x.line, p_over: x.p_over, n: x.n, books: x.books });
        });
      });
      var most = Object.keys(rows).map(function (n) { return Math.max.apply(null, [0].concat(Object.keys(rows[n].stats).map(function (s) { return rows[n].stats[s].books.length; }))); });
      var mid = most.slice().sort(function (a, b) { return a - b; })[Math.floor(most.length / 2)];
      Object.keys(rows).forEach(function (n, i) { if (!most[i] || (mid >= 3 && most[i] < 2)) delete rows[n]; });   // one leftover price usually means he is out
      ((state.props.top || {})[gk] || []).forEach(function (t) {
        var m = rows[t.player] && rows[t.player].stats[t.stat], at = m ? m.books.filter(function (b) { return b.line === t.line; }) : [];
        if (!t.floor) t.floor = floorFor(t);
        t.moved = !at.length ? (m ? m.line : "gone") : null;
        if (at.length) { var b = at.reduce(function (x, y) { return americanToDecimal(y[t.side]) > americanToDecimal(x[t.side]) ? y : x; }); t.price = b[t.side]; t.book = b.book; }
      });
    });
  }

  // full: scores and odds. Props are a bigger download, so they come with a tap on Refresh, on opening, or every 15 minutes.
  async function pullLive(full, props) {
    if (!state.data || state.live.busy || state.breakUntil > Date.now()) return;
    if (full && Date.now() - state.live.pulled < 15000) return;      // the feeds themselves only change every 30 seconds
    state.live.busy = true;
    var jobs = [["scores", pullScores]].concat(full ? [["odds", pullOdds]].concat(props || Date.now() - (state.live.propTry || 0) > 9e5 ? [["props", pullProps]] : []) : []), bad = [];
    await Promise.all(jobs.map(async function (x) { try { await x[1](); } catch (e) { bad.push(x[0]); } }));
    if (jobs.length === 3) state.live.propTry = Date.now();
    state.live.failed = bad.join(" and ");
    if (full) state.live.pulled = Date.now();
    state.live.busy = false;
    applyLive();
    if (editingField()) { state.pendingLiveRender = true; renderStatus(); } else render();
  }
  function gamesOn() { return games().concat(lateGames()).some(function (g) { return !isFinal(g) && started(g); }); }

  function snapshotAge() {
    var t = Date.parse(state.data && state.data.meta.generated_at_et);
    return isFinite(t) && t <= Date.now() + 60000 ? Math.max(0, (Date.now() - t) / 60000) : null;
  }
  function snapshotWarning() {
    var age = snapshotAge();
    var connectionNote = state.liveBase && (state.liveStatus !== "connected" || state.source !== "live")
      ? '<div class="snapshot-warning" role="status"><b>' +
        (state.liveStatus === "connected" ? "Waiting for Russdex." : "Live feed reconnecting.") +
        '</b> Showing the last available snapshot until newer projections arrive.</div>' : "";
    if (state.refreshError) return connectionNote + '<div class="snapshot-warning" role="status"><b>Refresh failed.</b> Showing the last loaded snapshot. ' + esc(state.refreshError) + '</div>';
    if (state.live.failed) connectionNote += '<div class="snapshot-warning" role="status">Couldn\'t get the latest ' + esc(state.live.failed) + ". Showing the last ones we have.</div>";
    if (age === null) return connectionNote + '<div class="snapshot-warning" role="status">Snapshot timestamp unavailable or invalid. Verify freshness before using these figures.</div>';
    if (age >= 30) return connectionNote + '<div class="snapshot-warning" role="status"><b>Older snapshot.</b> Published ' + (age >= 60 ? Math.floor(age / 60) + 'h ' + Math.floor(age % 60) + 'm' : Math.floor(age) + 'm') + ' ago. Injuries and our numbers may be out of date.</div>';
    return connectionNote;
  }




  function filteredGames() {
    var list = games().filter(function (g) {
      if (state.sport !== "all" && g.sport !== state.sport) return false;
      if (state.sport === "soccer" && state.soccerLeague !== "all" && ((g.soccer || {}).league_code || "") !== state.soccerLeague) return false;
      if (state.scope === "saved" && !state.saved[gameKey(g)]) return false;
      return true;
    });
    list = list.slice();
    list.sort(function (a, b) {
      return String(a.start_utc || "").localeCompare(String(b.start_utc || ""));
    });
    return list;
  }



  function lineForSide(market, line, side, g) {
    if (market === "moneyline" || line == null) return "";
    if (market === "total") return " " + lineFmt(line);
    return " " + spreadFmt(line);
  }

  // One table per market: what the model thinks, what the market thinks, and where the best price is.
  function marketCards(g, only) {
    return (g.markets || []).filter(function (m) { return !only || m.market === only; }).map(function (m) {
      var model = m.model || {}, cons = m.consensus || {}, L = m.side_labels || {}, ok = totalOrderKnown(m) && (m.market === "moneyline" || num(cons.line));
      var label = { moneyline: "Who wins", spread: "Spread", total: "Total points" }[m.market] || marketLabel(m.market);
      if (m.market === "total" && (g.sport === "nhl" || g.sport === "mlb")) label = g.sport === "nhl" ? "Total goals" : "Total runs";
      function row(k, mp, cp) {
        var name = m.market === "total" ? titleCase(L[k]) : L[k];
        if (m.market === "spread") name += " " + spreadFmt(k === "b" ? cons.line : -cons.line);
        if (m.market === "total") name += " " + lineFmt(cons.line);
        return "<tr><td>" + esc(name) + "</td><td>" + pct(mp, 0) + "</td><td>" + pct(cp, 0) + "</td></tr>";
      }
      var quotes = (m.best || []).map(function (b) {
        return '<span class="bookpill"><b>' + esc(b.book_display || b.book) + '</b> ' + esc(m.market === "total" ? titleCase(b.side) : b.side) +
          esc(lineForSide(m.market, b.line, b.side, g)) + ' (' + american(b.price) + ')' + (b.stale ? ' <span class="warn-text">old</span>' : "") + '</span>';
      }).join("");
      return '<section class="market-card"><h4>' + label + '</h4>' +
        (ok ? '<table class="data chance"><thead><tr><th>Chance of</th><th>Russdex</th><th>Market</th></tr></thead><tbody>' + row("a", model.prob_a, cons.fair_prob_a) + row("b", model.prob_b, cons.fair_prob_b) + "</tbody></table>"
          : '<p class="muted small">' + (totalOrderKnown(m) ? "No market line yet." : "Side order unverified, so chances are hidden.") + "</p>") +
        (shopTable(m, g) || (quotes ? '<div class="bookpills">' + quotes + '</div>' : "")) + '</section>';
    }).join("");
  }

  function scoresFromScenario(marginHome, total) {
    if (!num(marginHome) || !num(total)) return null;
    return {
      home: (total + marginHome) / 2,
      away: (total - marginHome) / 2
    };
  }

  function scenarioState(g) {
    var id = gameKey(g);
    if (!state.scenario[id]) state.scenario[id] = { player: 0, mode: "mix" };
    return state.scenario[id];
  }

  function marginLabel(g, value, digits) {
    if (!num(value)) return "—";
    var v = Math.abs(value), n = digits == null ? lineFmt(v) : fixed(v, digits);
    if (Number(n) === 0) return "Tie";
    return (value > 0 ? g.home.abbr : g.away.abbr) + " by " + n;
  }

  function scenarioBlock(g) {
    var sc = g.scenarios || [];
    if (!sc.length) return "";
    var st = scenarioState(g);
    if (st.player >= sc.length) st.player = 0;
    var cur = sc[st.player], p = g.proj || {};
    var playerBtns = sc.length > 1 ? '<div class="seg scenario-players" role="group" aria-label="Choose player">' + sc.map(function (s, i) {
      return '<button type="button" data-act="sc-player" data-id="' + esc(gameKey(g)) + '" data-player="' + i + '" class="' + (i === st.player ? "active" : "") + '" aria-pressed="' + (i === st.player) + '">' + esc(s.player) + '</button>';
    }).join("") + "</div>" : "";
    var modes = [["mix", "Current"], ["plays", "If he plays"], ["out", "If he sits"]];
    var modeBtns = '<div class="seg scenario-modes" role="group" aria-label="Injury scenario">' + modes.map(function(m) {
      return '<button type="button" data-act="sc-mode" data-id="' + esc(gameKey(g)) + '" data-mode="' + m[0] + '" class="' + (st.mode === m[0] ? "active" : "") + '" aria-pressed="' + (st.mode === m[0]) + '">' + m[1] + '</button>';
    }).join("") + '</div>';
    var margin, total, homeWin, awayWin, score;
    if (st.mode === "mix") {
      margin = p.margin_home; total = p.total; homeWin = p.home_win_prob; awayWin = p.away_win_prob;
      score = num(p.away_score) && num(p.home_score) ? {away:p.away_score,home:p.home_score} : scoresFromScenario(margin,total);
    } else {
      var branch = cur[st.mode] || {};
      margin = branch.proj_margin_home; total = branch.proj_total; homeWin = branch.home_win_prob; awayWin = branch.away_win_prob;
      score = scoresFromScenario(margin,total);
    }
    // Do not imply a two-way probability in a sport/game where ties can occur.
    if (!num(awayWin) && num(homeWin) && g.sport !== "nfl") awayWin = 1-homeWin;
    var digits = g.sport === "nhl" || g.sport === "mlb" ? 1 : 0;
    function team(t, pts, win) {
      return '<div class="scenario-team">' + teamLink(g.sport,t.abbr, teamBadge(g.sport,t.abbr) + '<span>' + esc(t.abbr) + '</span>', "inline-team") + '<b>' + fixed(pts,digits) + '</b>' + (num(win) ? '<small>' + pct(win,0) + ' win chance</small>' : '') + '</div>';
    }
    var status = String(cur.status || "Questionable").replace(/Day-To-Day/i,"Day-to-day");
    return '<h3>How injuries affect the game</h3><div class="analysis-card injury-scenario">' + playerBtns +
      '<div class="injury-title"><span class="player-line">' + playerLink(g.sport,cur.team,cur.player, playerPicture(g.sport,cur.team,cur.player) + '<b>' + esc(cur.player) + '</b>', "player-row-link", true) + ' ' + teamLink(g.sport, cur.team, '<span class="muted">' + esc(cur.team) + '</span>', "inline-team") + '</span><span class="injury-status">' + esc(status) + '</span></div>' +
      (num(cur.p_out) ? '<p class="muted small">Russdex estimates a ' + pct(cur.p_out,0) + ' chance he misses the game.</p>' : '') +
      (scenarioImpact(g,cur) ? '<p class="scenario-impact">' + esc(scenarioImpact(g,cur)) + '</p>' : '') + modeBtns +
      '<div class="scenario-label">' + (st.mode === "mix" ? "Current projected score" : st.mode === "plays" ? "Projected score if he plays" : "Projected score if he sits") + '</div>' +
      '<div class="scenario-score">' + team(g.away,score && score.away,awayWin) + '<span class="scenario-vs">–</span>' + team(g.home,score && score.home,homeWin) + '</div>' +
      '<div class="scenario-summary"><div><span>Projected winner</span><b>' + esc(marginLabel(g,margin,1)) + '</b></div><div><span>Projected total</span><b>' + fixed(total,1) + '</b></div></div>' +
      '<p class="muted small">' + (st.mode === "mix" ? "Current forecast accounts for injury uncertainty." : "This estimate changes only " + esc(cur.player) + "'s availability; other assumptions stay the same.") + '</p></div>';
  }

  function quantileChart(q, title, g) {
    if (!q || !num(q.q25) || !num(q.q50) || !num(q.q75)) return "";
    var outer = num(q.q05) && num(q.q95) && q.q05 <= q.q25 && q.q95 >= q.q75;
    var lo = outer ? q.q05 : q.q25, hi = outer ? q.q95 : q.q75;
    if (hi < lo || q.q25 > q.q50 || q.q50 > q.q75) return "";
    var value = function(v) { return g ? marginLabel(g,v,g.sport === "nhl" || g.sport === "mlb" ? 1 : 0) : lineFmt(v); };
    var pos = function(v) { return 6 + 88*(hi === lo ? .5 : (v-lo)/(hi-lo)); };
    var typical = value(q.q50), middle = value(q.q25) + ' to ' + value(q.q75);
    return '<section class="analysis-card result-range"><div class="range-title"><h4>' + esc(title) + '</h4><span>Middle result</span></div><b class="range-main">' + esc(typical) + '</b>' +
      '<div class="range-track" role="img" aria-label="' + esc("Middle result " + typical + "; middle 50% " + middle) + '"><span class="range-track-line"></span><span class="range-band" style="left:' + pos(q.q25).toFixed(2) + '%;width:' + Math.max(1,pos(q.q75)-pos(q.q25)).toFixed(2) + '%"></span><span class="range-center" style="left:' + pos(q.q50).toFixed(2) + '%"></span></div>' +
      '<div class="range-labels"><span><i class="range-key"></i> Middle 50%</span><b>' + esc(middle) + '</b></div>' +
      (outer ? '<div class="range-labels outer-range"><span>Middle 90%</span><b>' + esc(value(q.q05) + ' to ' + value(q.q95)) + '</b></div>' : '') + '</section>';
  }


  function detailBlock(g) {
    var u = g.uncertainty || {};
    var ranges = quantileChart(u.margin_home, "Winning margin", g) + quantileChart(u.total, "Total score");
    var chips = (g.context_chips || []).filter(function (c) { return c.kind !== "line_move" && c.kind !== "injury"; }).map(function (c) { return '<span class="chip ' + esc(c.tone || "") + '">' + esc(c.text) + "</span>"; }).join("");
    return '<div class="detail">' + (chips ? '<div class="chips">' + chips + "</div>" : "") + (ranges ? foldIn(gameKey(g), "Range of results", '<p class="muted small analysis-intro">Simulated outcomes for our forecast. Not guaranteed results.</p>' + ranges) : "") + "</div>";
  }

  function possessive(x) { return x + (/s$/.test(x) ? "'" : "'s"); }
  // Short team name: "Trail Blazers", "Spurs".
  function nick(sport, t) {
    if (COLLEGE[sport]) return String(t.short || t.name || t.abbr || "");
    var w = String(t.name || t.abbr || "").trim().split(/\s+/), last = w[w.length - 1];
    return /^(Sox|Jays|Blazers|Leafs|Wings|Jackets|Knights|Mammoth)$/.test(last) && w.length > 2 && last !== "Mammoth" ? w.slice(-2).join(" ") : last;
  }

  // ---------- Game cards ----------
  function marketOf(g, k) { return (g.markets || []).filter(function (m) { return m.market === k; })[0] || {}; }
  // A home-side line shown from the favorite's side: "MIN −4.5".
  function favLine(g, homeLine) {
    if (!num(homeLine)) return "—";
    var v = Math.round(Math.abs(homeLine) * 2) / 2;
    return v < 0.25 ? "Even" : (homeLine < 0 ? g.home : g.away).abbr + " −" + lineFmt(v);
  }
  function favChance(g, p) { return num(p) ? (p >= 0.5 ? g.home : g.away).abbr + " " + pct(Math.max(p, 1 - p), 0) : "—"; }
  function halfPoint(x) { return num(x) ? lineFmt(Math.round(x * 2) / 2) : "—"; }
  function projTotalFmt(sport, x) {
    if (!num(x)) return "—";
    if (isUfc(sport)) return fixed(x, 2) + " rds";
    return points(sport) ? halfPoint(x) : fixed(x, 1);
  }
  function consensusLineFor(m) {
    if (m && m.consensus && num(m.consensus.line)) return m.consensus.line;
    var all = (m && m.books || []).filter(function (b) { return b && b.a && b.b && num(b.b.line); });
    var fresh = all.filter(function (b) { return !b.stale; });
    var lines = (fresh.length ? fresh : all).map(function (b) { return b.b.line; }).sort(function (x, y) { return x - y; });
    return lines.length ? lines[Math.floor(lines.length / 2)] : null;
  }
  function altLineLimit(sport) { return isSoccer(sport) || sport === "nhl" || sport === "mlb" ? 0.5 : 1.5; }
  function isAltBookLine(g, m, q) {
    if (!m || (m.market !== "spread" && m.market !== "total")) return false;
    if (!q || !q.a || !q.b || !num(q.a.line) || !num(q.b.line)) return false;
    if (m.market === "spread" && Math.abs(q.a.line + q.b.line) >= 0.01) return true;
    var mid = consensusLineFor(m);
    if (!num(mid)) return false;
    return Math.abs(q.b.line - mid) > altLineLimit(g && g.sport);
  }
  function numbers(g) {
    var p = g.proj || {}, ml = marketOf(g, "moneyline"), sp = marketOf(g, "spread"), tot = marketOf(g, "total"), mod = (ml.model || {}).prob_b;
    return { margin: num(p.margin_home) ? p.margin_home : null, total: num(p.total) ? p.total : null, win: num(mod) ? mod : num(p.home_win_prob) ? p.home_win_prob : null,
      line: num((sp.consensus || {}).line) ? sp.consensus.line : null, tline: num((tot.consensus || {}).line) ? tot.consensus.line : null, mwin: num((ml.consensus || {}).fair_prob_b) ? ml.consensus.fair_prob_b : null };
  }
  // Soccer 1X2 vectors are always home, draw, away. Never treat the complement of home as away.
  function soccerTriplet(h, d, a) {
    if (!rcProb(h) || !rcProb(d)) return null;
    if (a == null) a = Number((1 - h - d).toFixed(10));
    if (!rcProb(a) || Math.abs(h + d + a - 1) > .001) return null;
    var z = h + d + a; return [h / z, d / z, a / z];
  }
  function soccerWinnerProbs(g) {
    var p = g.proj || {}, ml = marketOf(g, "moneyline"), m = ml.model || {}, c = ml.consensus || {};
    function val(x, y) { return rcProb(x) ? x : y; }
    return [soccerTriplet(val(m.prob_b, p.home_win_prob), val(m.prob_draw, p.draw_prob), val(m.prob_a, p.away_win_prob)),
            soccerTriplet(c.fair_prob_b, c.fair_prob_draw, c.fair_prob_a)];
  }
  function soccerOutcome(h, a) { return h > a ? 0 : h === a ? 1 : 2; }
  function soccerPick(p) {
    if (!p) return null;
    var best = Math.max.apply(null, p), picks = p.map(function (v, i) { return Math.abs(v-best)<1e-9 ? i : null; }).filter(function (i) { return i != null; });
    return picks.length === 1 ? picks[0] : null;
  }
  function soccerOutcomeLabel(g, i) { return i === 0 ? g.home.abbr : i === 1 ? "Draw" : g.away.abbr; }
  function soccerBlend(model, market, w) {
    if (w === 0) return market; if (w === 1) return model;
    var v = model.map(function (p, i) { return Math.pow(Math.max(p, 1e-6), w) * Math.pow(Math.max(market[i], 1e-6), 1-w); });
    var z = v.reduce(function (a,b) { return a+b; }, 0); return v.map(function (p) { return p/z; });
  }
  var DISPLAY_BLEND_WEIGHT=0.15, TRIAL_WEIGHTS=[0,5,10,15,25,50,100];
  function forecastBlend(raw,market,weight,prob) {
    if(!num(raw)||!num(market)||!num(weight)||weight<0||weight>1) return null;
    if(prob&&(raw<0||raw>1||market<0||market>1)) return null;
    if(weight===0) return market; if(weight===1) return raw;
    if(!prob) return weight*raw+(1-weight)*market;
    function logit(v){v=Math.max(.000001,Math.min(.999999,v));return Math.log(v/(1-v));}
    return 1/(1+Math.exp(-(weight*logit(raw)+(1-weight)*logit(market))));
  }
  function forecastValues(g) {
    var n=numbers(g), w=g.model_weight||{}, specs={margin:[n.margin,num(n.line)?-n.line:null,w.spread],total:[n.total,n.tline,w.total],win:[n.win,n.mwin,w.moneyline]}, out={};
    Object.keys(specs).forEach(function(k){
      var a=specs[k], published=!g.pricedAt&&g.forecast_comparison&&g.forecast_comparison[k], weight=num(a[2])&&a[2]>=0&&a[2]<=1?a[2]:null;
      var raw=published?published.model:a[0], market=published?published.market:a[1];
      out[k]={model:raw,market:market,calibrated:published?published.calibrated:forecastBlend(raw,market,weight,k==="win"),model_weight:published?published.model_weight:weight,
        experimental:forecastBlend(raw,market,DISPLAY_BLEND_WEIGHT,k==="win"),experimental_weight:DISPLAY_BLEND_WEIGHT};
    }); return out;
  }
  function forecastComparison(g,compact) {
    var n=numbers(g); function win(p){return num(p)?(p>=.5?g.home:g.away).abbr+" "+pct(Math.max(p,1-p),0):"—";}
    if(![n.margin,n.total,n.win,n.line,n.tline,n.mwin].some(num)) return "";
    if(compact) return '<div class="forecast-mini two" aria-label="Win chance comparison"><div class="model-emphasis"><small>Russdex</small><b>'+esc(win(n.win))+'</b></div><div><small>Sportsbooks</small><b>'+esc(win(n.mwin))+'</b></div></div>';
    var hero=scoreHero(g,true); return hero?'<section class="forecast-overview" aria-label="Projected score"><h3>Projected score</h3>'+hero+'</section>':"";
  }
  function isFinal(g) { return !!g.result && num(g.result.away_score) && num(g.result.home_score); }

  function teamStats(sport, abbr) { var t = state.teams && state.teams.sports[sport]; return t ? t.teams.filter(function (x) { return x.abbr === abbr; })[0] || null : null; }
  function teamRecord(sport, abbr) { var t = teamStats(sport, abbr); return t ? "<small>" + esc(t.record) + "</small>" : ""; }
  function matchup(g) {
    var a = teamStats(g.sport, g.away.abbr), h = teamStats(g.sport, g.home.abbr);
    if (!a || !h) return "";
    var low = g.sport === "nhl" || g.sport === "mlb" ? 2 : 1;
    function row(n, x, y) { return x == null && y == null ? "" : "<tr><th scope=\"row\">" + n + "</th><td>" + esc(x == null ? "—" : x) + "</td><td>" + esc(y == null ? "—" : y) + "</td></tr>"; }
    return '<h3>Team stats</h3><table class="odds matchup"><thead><tr><th></th><th scope="col">' + teamLink(g.sport, g.away.abbr, esc(g.away.abbr), "inline-team") + '</th><th scope="col">' + teamLink(g.sport, g.home.abbr, esc(g.home.abbr), "inline-team") + "</th></tr></thead><tbody>" + row("Record", a.record, h.record) + row(g.away.abbr + " road, " + g.home.abbr + " home", a.road, h.home) +
      row("Last 10", teamPageForm(g.sport, g.away.abbr, a).last10, teamPageForm(g.sport, g.home.abbr, h).last10) + row("Streak", teamPageForm(g.sport, g.away.abbr, a).streak, teamPageForm(g.sport, g.home.abbr, h).streak) + row("Scored per game", fixed(a.scored, low), fixed(h.scored, low)) + row("Allowed per game", fixed(a.allowed, low), fixed(h.allowed, low)) + "</tbody></table>" +
      '<p class="team-links">' + [g.away, g.home].map(function (t) { return '<button type="button" class="text-link" data-act="team" data-k="' + g.sport + '" data-id="' + esc(t.abbr) + '">' + esc(nick(g.sport, t)) + " trends</button>"; }).join("") + "</p>";
  }

  // The sportsbook layout: each team's best spread, total and moneyline, then our number under the market's.
  // Best number, then best price, among the books this person uses.
  function ownBest(m, k, side) {
    var L = m.side_labels || {}, x = L.a === side ? "a" : L.b === side ? "b" : null;
    var q = !x ? [] : (m.books || []).filter(function (b) { return mine(b.book) && !b.stale && b[x] && num(b[x].price); }).map(function (b) { return { line: b[x].line, price: b[x].price, book: b.book }; });
    return q.sort(function (a, b) { return (k === "moneyline" ? 0 : k === "total" && side === "over" ? a.line - b.line : b.line - a.line) || americanToDecimal(b.price) - americanToDecimal(a.price); })[0] || null;
  }
  function mainPairQuotes(g, m) {
    var k = m && m.market;
    if (!m || (k !== "spread" && k !== "total")) return null;
    var all = (m.books || []).filter(function (b) { return b && b.a && b.b && num(b.a.price) && num(b.b.price) && num(b.a.line) && num(b.b.line) && !isAltBookLine(g, m, b); });
    var fresh = all.filter(function (b) { return !b.stale; });
    var pool = fresh.length ? fresh : all;
    if (state.books) {
      var own = pool.filter(function (b) { return mine(b.book); });
      if (own.length) pool = own;
    }
    if (!pool.length) return null;
    function bestSide(slot) {
      return pool.map(function (b) { return { line: b[slot].line, price: b[slot].price, book: b.book }; })
        .sort(function (a, b) {
          var lineCmp = k === "total" && slot === "a" ? a.line - b.line : b.line - a.line;
          return lineCmp || americanToDecimal(b.price) - americanToDecimal(a.price);
        })[0] || null;
    }
    var L = m.side_labels || {}, out = {};
    if (L.a) out[L.a] = bestSide("a");
    if (L.b) out[L.b] = bestSide("b");
    return out;
  }
  function oddsBookName(q) {
    if (!q) return "";
    var b = String(q.book_display || q.book || "");
    var known = { draftkings: "DraftKings", fanduel: "FanDuel", betmgm: "BetMGM", caesars: "Caesars", williamhill_us: "Caesars", betrivers: "BetRivers" };
    return known[b.toLowerCase()] || b;
  }
  function soccerChanceText(g, a, d, b) {
    var ways = [[g.away.abbr, a], ["Draw", d], [g.home.abbr, b]].filter(function (x) { return num(x[1]); });
    if (!ways.length) return "—";
    var best = ways.slice().sort(function (x, y) { return y[1] - x[1]; })[0];
    return best[0] + " " + pct(best[1], 0);
  }
  function oddsGrid(g) {
    var n = numbers(g), mv = g.movement || {}, anyQuote = false;
    var mainPairs = { spread: mainPairQuotes(g, marketOf(g, "spread")), total: mainPairQuotes(g, marketOf(g, "total")) };
    function cell(k, side) {
      var m = marketOf(g, k), q = null;
      if (k !== "moneyline" && mainPairs[k] && mainPairs[k][side]) {
        q = mainPairs[k][side];
      } else {
        q = (m.best || []).filter(function (x) { return x.side === side; })[0] || null;
        if (state.books) q = ownBest(m, k, side) || q;
        if (q && k !== "moneyline") {
          var mid = consensusLineFor(m), L = m.side_labels || {};
          var homeEquiv = k === "spread" && L.a === side ? -q.line : q.line;
          if (num(mid) && num(homeEquiv) && Math.abs(homeEquiv - mid) > altLineLimit(g.sport)) q = null;
        }
      }
      if (!q || !num(q.price) || (k === "total" && !totalOrderKnown(m))) return "<td>—</td>";
      anyQuote = true;
      var label = k === "moneyline" ? "" : k === "total" ? (side === "over" ? "O " : "U ") + lineFmt(q.line) : spreadFmt(q.line);
      var book = oddsBookName(q);
      return "<td>" + (label ? "<b>" + label + "</b><small>" + american(q.price) + "</small>" : "<b>" + american(q.price) + "</b>") + (book ? '<small class="odds-book">' + esc(book) + "</small>" : "") + "</td>";
    }
    function team(t, ou) { return '<tr class="team"><th scope="row"><span class="teamname">' + teamLink(g.sport, t.abbr, teamBadge(g.sport, t.abbr) + "<b>" + esc(nick(g.sport, t)) + (isSoccer(g.sport) ? (t.record ? "<small>" + esc(t.record) + "</small>" : "") : teamRecord(g.sport, t.abbr)) + "</b>", "inline-team") + "</span></th>" + cell("spread", t.abbr) + cell("total", ou) + cell("moneyline", t.abbr) + "</tr>"; }
    function row(name, cls, a, b, c) { return '<tr class="' + cls + '"><th scope="row">' + name + "</th><td>" + a + "</td><td>" + b + "</td><td>" + c + "</td></tr>"; }
    var moved = (num(mv.spread_open) && num(n.line) && mv.spread_open !== n.line) || (num(mv.total_open) && num(n.tline) && mv.total_open !== n.tline);
    var ours = favChance(g, n.win), market = favChance(g, n.mwin), soccer = isSoccer(g.sport);
    if (soccer) {
      var p = g.proj || {}, ml = marketOf(g, "moneyline"), mo = ml.model || {}, c = ml.consensus || {};
      var pick = function (x, y) { return num(x) ? x : y; };
      ours = soccerChanceText(g, pick(p.away_win_prob, mo.prob_a), pick(p.draw_prob, mo.prob_draw), pick(p.home_win_prob, mo.prob_b));
      market = soccerChanceText(g, c.fair_prob_a, c.fair_prob_draw, c.fair_prob_b);
    }
    var teams = team(g.away, "over") + team(g.home, "under");
    return (anyQuote ? '<p class="odds-note"><b>' + (started(g) ? "Last pregame prices" : "Best available line for each side") + '</b><span>Each cell can come from a different sportsbook' + (state.books ? " among the books you picked" : "") + '. Below that, Russdex next to the usual line across the books.</span></p>' : "") +
      '<table class="odds odds-best"><thead><tr><th></th><th scope="col">Spread</th><th scope="col">Total</th><th scope="col">To win</th></tr></thead><tbody>' + teams +
      row("Russdex", "ours", esc(favLine(g, num(n.margin) ? -n.margin : null)), projTotalFmt(g.sport, n.total), esc(ours)) +
      row(started(g) ? "Last line" : "Line now", "", esc(favLine(g, n.line)), lineFmt(n.tline), esc(market)) +
      (moved ? row("Opened", "", esc(favLine(g, mv.spread_open)), lineFmt(mv.total_open), "") : "") + "</tbody></table>" +
      (soccer ? '<p class="odds-note"><span>Each soccer win chance treats a draw as a separate outcome. The full win, draw, and loss chances are shown separately.</span></p>' : "");
  }

  // What happened against the line, and whether the side our number pointed to would have won.
  function gradeGame(g) {
    var n = numbers(g), h = g.result.home_score, a = g.result.away_score, margin = h - a, total = isUfc(g.sport) ? (num(g.result.total_rounds) ? g.result.total_rounds : null) : h + a, out = { margin: margin, total: total, n: n, rows: [] };
    function row(k, name, said, line, result, ours, actual) { out.rows.push({ k: k, name: name, said: said, line: line, result: result, hit: !ours || !actual ? null : ours === actual }); }
    if (num(n.line)) {
      var d = margin + n.line, side = d > 0 ? "h" : d < 0 ? "a" : null, gap = num(n.margin) ? n.margin + n.line : 0;
      row("spread", "Spread", favLine(g, num(n.margin) ? -n.margin : null), favLine(g, n.line), side ? (side === "h" ? g.home.abbr + " " + spreadFmt(n.line) : g.away.abbr + " " + spreadFmt(-n.line)) : "Push", Math.abs(gap) < 0.25 ? null : gap > 0 ? "h" : "a", side);
    }
    if (num(n.tline) && num(total)) {
      var t = total - n.tline, ou = t > 0 ? "Over" : t < 0 ? "Under" : null, tg = num(n.total) ? n.total - n.tline : 0;
      row("total", isUfc(g.sport) ? "Rounds" : "Total", projTotalFmt(g.sport, n.total), lineFmt(n.tline), (isUfc(g.sport) ? fixed(total, 2) + " rds " : total + " ") + (ou || "Push"), Math.abs(tg) < 0.15 ? null : tg > 0 ? "Over" : "Under", ou);
    }
    if (isSoccer(g.sport)) {
      var probs = soccerWinnerProbs(g), pick = soccerPick(probs[0]), mk = soccerPick(probs[1]), actual = soccerOutcome(h,a);
      function chance(p, i) { return i == null ? "—" : soccerOutcomeLabel(g,i) + " " + pct(p[i],0); }
      row("win", "Winner", chance(probs[0],pick), chance(probs[1],mk), soccerOutcomeLabel(g,actual),
          pick == null ? null : String(pick), String(actual));
    } else row("win", "Winner", favChance(g, n.win), favChance(g, n.mwin), margin ? (margin > 0 ? g.home : g.away).abbr : "Tie", !num(n.win) || n.win === 0.5 ? null : n.win > 0.5 ? "h" : "a", margin > 0 ? "h" : margin < 0 ? "a" : null);
    return out;
  }
  function finalBlock(g) {
    var x = gradeGame(g), n = x.n, digits = points(g.sport) ? 0 : 1, known = num(n.margin) && num(n.total);
    function team(t, score, other, proj) {
      return '<tr class="team' + (score > other ? " won" : "") + '"><th scope="row"><span class="teamname">' + teamLink(g.sport, t.abbr, teamBadge(g.sport, t.abbr) + "<b>" + esc(matchName(g, t)) + "</b>", "inline-team") + "</span></th><td>" + score + "</td><td>" + (known ? fixed(proj, digits) : "—") + "</td></tr>";
    }
    var html = '<table class="odds scores"><thead><tr><th></th><th scope="col">Final</th><th scope="col">We said</th></tr></thead><tbody>' + team(g.away, g.result.away_score, g.result.home_score, (n.total - n.margin) / 2) + team(g.home, g.result.home_score, g.result.away_score, (n.total + n.margin) / 2) + "</tbody></table>" +
      '<table class="odds graded"><thead><tr><th></th><th scope="col">We said</th><th scope="col">Line</th><th scope="col">Result</th><th scope="col">Us</th></tr></thead><tbody>' + x.rows.map(function (r) {
        return '<tr><th scope="row">' + r.name + "</th><td>" + esc(r.said) + "</td><td>" + esc(r.line) + "</td><td>" + esc(r.result) + "</td><td>" + (r.hit == null ? "—" : '<b class="' + (r.hit ? "hit" : "miss") + '" role="img" aria-label="' + (r.hit ? "Our side won" : "Our side lost") + '">' + (r.hit ? "✓" : "✗") + "</b>") + "</td></tr>";
      }).join("") + "</tbody></table>";
    if (known && num(n.line) && num(n.tline)) {
      var off = function (v) { return fixed(Math.abs(v), digits); };
      html += '<p class="card-verdict">Off by: spread ' + off(x.margin - n.margin) + " (line " + off(x.margin + n.line) + "), total " + off(x.total - n.total) + " (line " + off(x.total - n.tline) + ").</p>";
    }
    return html;
  }
  function availabilityStatus(raw) {
    var t = String(raw || "").trim(), k = t.toLowerCase().replace(/_/g," ").replace(/-/g," ");
    if (/^(out|ir|injured reserve|injured list|il|suspended|inactive|pup|physically unable to perform)$/.test(k)) return {label:k === "ir" || k === "injured reserve" ? "Injured reserve" : k === "il" ? "Injured list" : titleCase(k), group:"out"};
    if (/^(q|questionable|day to day|gtd|game time decision|doubtful|probable|d)$/.test(k)) return {label: k === "q" ? "Questionable" : k === "d" ? "Doubtful" : k === "gtd" ? "Game-time decision" : k === "day to day" ? "Day-to-day" : titleCase(k),group:"uncertain"};
    if (/^(active|available|healthy)$/.test(k)) return {label:titleCase(k),group:"available"};
    return {label:t || "Status unknown",group:"unknown"};
  }
  function availabilityReport(g) {
    var rows = [], by = Object.create(null);
    function add(x) {
      if (!x || !x.player || !x.team) return;
      var team = mediaTeam(g.sport,x.team), key = team + ":" + slug(x.player);
      if (![g.away.abbr,g.home.abbr].some(function(a){return mediaTeam(g.sport,a) === team;})) return;
      if (by[key]) { if (x.scenario) by[key].scenario = x.scenario; return; }
      var status = availabilityStatus(x.status);
      var row = Object.assign({},x,{label:status.label,group:status.group});
      by[key] = row; rows.push(row);
    }
    (Array.isArray(g.injury_report) ? g.injury_report : []).forEach(add);
    // Older snapshots lack structured injury entries. The actual scenario and report chips remain usable.
    (g.scenarios || []).forEach(function(sc){add({team:sc.team,player:sc.player,status:sc.status || "Questionable",scenario:sc});});
    if (!Array.isArray(g.injury_report)) {
      (g.context_chips || []).forEach(function(c){
        if(c.kind !== "injury") return;
        var m = /^(\S+) (.+?) \(([^()]+)\)$/.exec(String(c.text||""));
        if(m) add({team:m[1],player:m[2],status:m[3]});
      });
      (g.drivers || []).forEach(function(d){
        var m = /^(OUT|Q|D|GTD): (\S+) (.+?) \(([^()]*)\)$/.exec(String(d));
        if(m) {add({team:m[2],player:m[3],status:m[1]==="OUT"?"Out":m[1]==="D"?"Doubtful":m[1]==="GTD"?"Game-time decision":m[4].split(",")[0].match(/day.to.day|questionable|doubtful/i)?.[0]||"Questionable"});return;}
        // NFL model notes use team, optional position, name, status.
        m = /^(\S+) ([A-Z]{1,4}) (.+?) \((Out|Injured Reserve|Questionable|Doubtful|Probable|Day-To-Day|Active)\)$/i.exec(String(d));
        if(m) add({team:m[1],position:m[2],player:m[3],status:m[4]});
      });
    }
    function order(x){return x.group==="uncertain"?0:x.group==="out"?1:x.group==="unknown"?2:3;}
    return rows.sort(function(a,b){return order(a)-order(b);});
  }
  function availabilityFor(g,team,name) {
    return availabilityReport(g).find(function(r){return mediaTeam(g.sport,r.team)===mediaTeam(g.sport,team)&&slug(r.player)===slug(name);});
  }
  function scenarioImpact(g,sc) {
    if(!sc || !sc.plays || !sc.out || !num(sc.plays.proj_margin_home) || !num(sc.out.proj_margin_home)) return "";
    var delta=sc.out.proj_margin_home-sc.plays.proj_margin_home, team=delta>=0?g.home:g.away;
    return Math.abs(delta)<0.05 ? "Little change in projected margin if out." : "If out, projected margin shifts " + fixed(Math.abs(delta),1) + " toward " + team.abbr + ".";
  }
  function injuryLine(g) {
    var list = availabilityReport(g), report = Array.isArray(g.injury_report), active = list.filter(function(r){return r.group!=="available";});
    var out = active.filter(function(r){return r.group==="out";}).length, uncertain = active.filter(function(r){return r.group==="uncertain";}).length;
    var counts = [out?out+" listed out":"",uncertain?uncertain+" uncertain":"",active.length-out-uncertain?(active.length-out-uncertain)+" other status":""].filter(Boolean).join(" · ");
    var oldCount = !report && (g.context_chips||[]).find(function(c){return c.kind==="injury" && /listed Out\/IR/.test(c.text||"");});
    var noData = !active.length ? (report?"No unresolved entries in this saved report. This does not confirm starting lineups.": "No detailed injury report saved for this game.") : "";
    return '<section class="analysis-card availability-card"><div class="analysis-heading"><h3>Injuries</h3></div>' +
      (g.conference_report ? '<p class="small">' + esc(g.conference_report.label + " · Published " + formatET(g.conference_report.published) + " · Checked " + formatET(g.conference_report.checked)) + '</p>' : '') +
      (counts?'<p class="availability-counts">'+esc(counts)+'</p>':'') +
      (oldCount?'<p class="muted small">'+esc(oldCount.text)+' in the report; older snapshots may omit names.</p>':'') +
      (active.length?'<details class="availability-list"' + (state.open["m:availability:"+gameKey(g)]?" open":"") + '><summary data-act="more" data-id="availability:'+esc(gameKey(g))+'">See who</summary><ul>'+active.map(function(r){
        var sc=r.scenario, desc=[r.position,r.detail].filter(Boolean).join(" · ");
        return '<li><div class="player-line">'+playerLink(g.sport,r.team,r.player,playerPicture(g.sport,r.team,r.player)+'<span><b>'+esc(r.player)+'</b><small>'+esc(r.team+(desc?" · "+desc:""))+'</small></span>', "player-row-link", true)+'</div><span class="availability-tag '+(r.group==="out"?"out":r.group==="uncertain"?"uncertain":"")+'">'+esc(r.label)+'</span>'+
          (sc&&num(sc.p_out)?'<small class="availability-impact">Russdex estimates '+pct(sc.p_out,0)+' chance of missing the game. '+esc(scenarioImpact(g,sc))+'</small>':'')+
          (r.report_timestamp&&isFinite(Date.parse(r.report_timestamp))?'<small class="availability-impact muted">'+esc(r.source==="nba_official"?"Official NBA report · ":"Report · ")+esc(formatET(r.report_timestamp))+'</small>':r.date&&isFinite(Date.parse(r.date))?'<small class="availability-impact muted">Report updated '+esc(formatET(r.date))+'</small>':'')+'</li>';
      }).join("")+'</ul></details>':'<p class="muted small">'+esc(noData)+'</p>')+
      '<p class="muted small">'+(g.snapshot_captured_at&&isFinite(Date.parse(g.snapshot_captured_at))?'Checked '+esc(formatET(g.snapshot_captured_at))+'. ':'')+'Lineups can change right up to the start.</p></section>';
  }
  function collegeAvailabilityBlock(g) {
    var r=g.availability_adjustment;
    if (!COLLEGE[g.sport] || !r || !r.baseline || !r.adjusted) return "";
    var b=r.baseline, q=r.adjusted, rows=(r.players||[]), applied=rows.filter(function(x){return x.status==="estimated";});
    return '<section class="calibrated-card"><h4>Player availability adjustment</h4>'+
      '<div class="table-scroll"><table class="data"><thead><tr><th>Projected score</th><th>Before</th><th>Adjusted</th></tr></thead><tbody>'+
      '<tr><th>'+teamLink(g.sport,g.away.abbr,esc(g.away.abbr),"inline-team")+'</th><td>'+fixed(b.away_score,1)+'</td><td><b>'+fixed(q.away_score,1)+'</b></td></tr>'+
      '<tr><th>'+teamLink(g.sport,g.home.abbr,esc(g.home.abbr),"inline-team")+'</th><td>'+fixed(b.home_score,1)+'</td><td><b>'+fixed(q.home_score,1)+'</b></td></tr></tbody></table></div>'+
      (applied.length?'<p class="small">'+applied.length+' availability estimates included in our score, spread, total and win chance.</p>':'<p class="muted small">No additional scoring adjustment supported by current data.</p>')+
      (rows.length?'<details><summary>Player impacts</summary><ul>'+rows.map(function(x){return '<li><b>'+playerLink(g.sport,x.team,x.player,esc(x.player),"inline-player")+'</b> · '+esc(x.team)+(x.status==="estimated"?' — team scoring −'+fixed(x.offense_loss,1)+', opponent scoring +'+fixed(x.defense_loss,1):' — no extra adjustment')+'<p class="muted small">'+esc(x.reason)+'</p></li>';}).join("")+'</ul></details>':'')+
      '<p class="muted small">'+(r.tested?"How much each kind of player matters comes from 2019-24 games, and it held up in 2025 and 2026. Those tests knew exactly who played, so expect less from news reports.":"These sizes are cautious guesses we haven't tested yet.")+'</p></section>';
  }
  // The pieces of our line (model/how.py), in points for the home team. They add up to it exactly.
  var HOW = {
    stretch: ["Favorites win more", "Our win chances used to sit too close to 50-50, so we lean a bit further towards the better team."],
    propstell: ["Player props", "Props the books pulled or set low tonight hint at who will play and how much."],
    pastlines: ["Books' earlier lines", "How the sportsbooks priced these teams' last games, compared with our numbers."],
    evidencepilot: ["Verified data pilot", "Limited adjustment from verified player or lineup input."],
    team: ["Results this season", "Who they beat, who they lost to and by how much. Recent games count more."], attack_away: ["attack", "Chances made, against an average club."], attack_home: ["attack", "Chances made, against an average club."], defense_away: ["defense", "Chances allowed, against an average club."], defense_home: ["defense", "Chances allowed, against an average club."], goals: ["Finishing and saves", "Goals scored and allowed, against what the chances were worth."], chances: ["Chances and goals", "How many good chances each side creates and allows, and how many goals follow."], talent: ["Players", "How good each regular rotation is, beyond what the results show."],
    missing: ["Injuries", "Players listed out or questionable."], qb: ["Quarterbacks", "How each has played, runs included. New starters count for more."], shots: ["Shot quality", "Scoring chances made and allowed at even strength."],
    special: ["Special teams", "Power play and penalty kill."], finishing: ["Finishing", "Scoring more or less than their chances say they should."], goalie: ["Goalies", "Goals saved above expected."],
    line_move: ["Big line move", "The betting line moved a lot, which usually means news, so we went part of the way with it."], home: ["Home field", "Playing at home."], rest: ["Rest", "Days off and back-to-backs."], other: ["Everything else", "Rounding, overtime and other small effects."],
    altitude: ["Altitude", "Thin air is harder on visitors."], mismatch: ["Lopsided matchup", "Big favorites tend to win by more than ratings alone say."], neutral: ["Neutral floor", "Games away from both teams’ home courts have fewer points than our ratings say."], level: ["Scoring lately", "Games have run over or under our forecasts across the sport."], weather: ["Weather", "Wind and rain at game time."], refs: ["Referees", "Some crews call more fouls, and free throws are points."], park: ["Ballpark", "Some parks give up more runs than others."],
    record: ["Record", "Wins and losses as a pro."], experience: ["Experience", "Number of pro fights."], striking: ["Strikes landed", "Punches and kicks landed a minute."], accuracy: ["Accuracy", "Share of strikes that land."], takedowns: ["Takedowns", "How often they score, and how often they work."], submissions: ["Submission threat", "Submission tries."], age: ["Age", "Fighters tend to slip after 35."], reach: ["Reach", "The longer fighter has a small edge."], strikepace: ["Striking pace", "Busier fighters finish sooner."], knockouts: ["Knockout power", "Knockout artists end fights early."]
  };
  // Pieces that belong to one team: its name, then what the piece is.
  var HOW_SIDE = {
    attack: ["offense", "Scoring, against an average team."], defense: ["defense", "What it gives up, against an average team."], results: ["results", "Every final score so far, by margin and opponent."], team: ["overall strength", "Results with the quarterback taken out."],
    qb: ["quarterback", "How he has played, runs included."], coach: ["coach", "How his past teams did against our numbers, or a stand-in for the bowl."], hurtoff: ["injuries on offense", "Players out or questionable."], hurtdef: ["injuries on defense", "Players out or questionable."], missing: ["missing players", "Players out or questionable."], season: ["season so far", "Points per 100 possessions, for and against."], recent: ["lately", "Recent games count most."],
    minutes: ["who's playing lately", "The last three lineups, against the whole season."], talent: ["roster", "How good the healthy rotation is, beyond results so far."], tired: ["tired legs", "Little or no rest."], pace: ["pace", "Faster games have more points."], powerplay: ["power play", "Chances made with the extra man."], penaltykill: ["penalty kill", "Chances allowed a man down."], finishing: ["finishing", "Goals scored, against what the chances were worth."],
    goalie: ["goalie", "Goals saved, against an average goalie."], saves: ["goalkeeping", "Goals allowed, against what the chances were worth."], form: ["form", "Points a match."], starter: ["starter", "Tonight's starting pitcher."], bullpen: ["bullpen", "Runs the team allows."], platoon: ["hitters vs this arm", "Left- and right-handed matchups."], tiredpen: ["tired bullpen", "Heavy relief work lately."]
  };
  function howSide(k) { var s = /^([a-z]+)_(home|away)$/.exec(k); return s && HOW_SIDE[s[1]] ? s : null; }
  function howKnown(k) { return !!(HOW[k] || howSide(k)); }
  function howName(g, k) {
    var s = howSide(k); if (s) return (matchName(g, g[s[2]]) || g[s[2]].abbr) + " " + (s[1] === "attack" && lowScoring(g) ? "attack" : HOW_SIDE[s[1]][0]);
    return k !== "home" ? HOW[k][0] : /^(nba|ncaab)$/.test(g.sport) ? "Home court" : g.sport === "nhl" ? "Home ice" : HOW[k][0];
  }
  function howWhat(k) { var s = howSide(k); return s ? HOW_SIDE[s[1]][1] : HOW[k][1]; }
  function lowScoring(g) { return g.sport === "nhl" || g.sport === "soccer"; }
  function howOdds(g) { return (g.how || {}).kind === "win"; }        // fights: pieces are win-chance points, not a score
  // What we explain, and only when it is the number on screen: "win" for the winner, "total" for the total.
  function howParts(g, which) {
    var x = g.how, n = numbers(g), t = which === "total"; if (!x || !Array.isArray(x.pieces)) return [];
    var part = t ? x.total : x, said = t ? n.total : howOdds(g) ? num(n.win) ? 100 * n.win - 50 : null : n.margin, ours = t ? (part || {}).total : x.margin_home;
    if (!part || !Array.isArray(part.pieces) || !num(said) || !num(ours) || Math.abs(ours - said) > (howOdds(g) && !t ? 0.06 : 0.011)) return [];     // never explain a number we aren't showing
    var small = howOdds(g) ? (t ? 0.03 : 0.5) : lowScoring(g) ? 0.03 : 0.1;
    return part.pieces.filter(function (p) { return Array.isArray(p) && howKnown(p[0]) && num(p[1]); }).map(function (p) { return { k: p[0], v: p[1], team: p[1] >= 0 ? g.home : g.away, small: Math.abs(p[1]) < small }; });
  }
  // A team's own rating is at full strength when its missing players have a row of their own, so say that.
  function howNote(g, k) {
    var s = howSide(k), out = s && /^(attack|defense|team|results|season)$/.test(s[1]) && (g.how.pieces || []).some(function (p) { return /^(missing|hurtoff|hurtdef)_/.test(p[0]) && p[0].split("_")[1] === s[2] && Math.abs(p[1]) >= (lowScoring(g) ? 0.05 : 0.5); });
    var said = howSaid(g, k); return out ? (said || howWhat(k)) + " Before counting who’s out." : said;
  }
  function howSaid(g, k) {
    var x = ((g.how || {}).notes || {})[k] || {}; if (x.text) return x.text;
    var h = (x.home || []).join(", "), a = (x.away || []).join(", ");
    if (k === "qb" || k === "goalie") return h && a ? a + " against " + h + "." : "";
    if (k === "missing" || k === "rest") return [[g.away, a], [g.home, h]].filter(function (y) { return y[1]; }).map(function (y) { return y[0].abbr + ": " + y[1] + "."; }).join(" ");
    if (k === "team" && g.away.record && g.home.record) return g.away.abbr + " are " + g.away.record + ", " + g.home.abbr + " are " + g.home.record + ".";
    return "";
  }
  // Every piece sits on the side of the team it helps: away on the left, home on the right, with an arrow pointing that way.
  // For the total, left is under and right is over.
  function howBlock(g) {
    var id = gameKey(g), have = ["win", "total"].filter(function (w) { return howParts(g, w).length; }); if (!have.length) return "";
    var which = have.indexOf(state.howView[id]) === -1 ? have[0] : state.howView[id], total = which === "total", parts = howParts(g, which), n = numbers(g), odds = howOdds(g) && !total, d = odds ? 1 : lowScoring(g) || howOdds(g) ? 2 : 1, tiny = d === 2 ? 0.005 : 0.05;
    var shown = parts.filter(function (p) { return !p.small; }), top = Math.max.apply(null, shown.map(function (p) { return Math.abs(p.v); }).concat(0.01)), MOST = 6;
    var rest = parts.filter(function (p) { return p.small; }).reduce(function (s, p) { return s + p.v; }, 0), unit = odds ? "%" : "";
    var logo = function (t) { return safely("Logo", function () { return matchLogo(g, t, "how-logo"); }); };
    var row = function (name, note, v) {
      var home = v >= 0, t = home ? g.home : g.away, who = total ? (home ? "Over" : "Under") : t.abbr, push = '<span class="how-push">' + (total ? '<span class="how-ou">' + who + "</span>" : logo(t)) + "<strong>" + (home ? "" : '<i aria-hidden="true">◀</i>') + (total ? "" : '<span class="sr">' + esc(who) + " </span>") + (total && !home ? "−" : "+") + fixed(Math.abs(v), d) + unit + (home ? '<i aria-hidden="true">▶</i>' : "") + "</strong></span>";
      return '<li class="how-row ' + (home ? "to-home" : "to-away") + '"><span class="how-side">' + (home ? "" : push) + '</span><span class="how-what"><b>' + esc(name) + "</b>" + (note ? "<small>" + linkedPlayerText(g, note) + "</small>" : "") + '</span><span class="how-side">' + (home ? push : "") + '</span><i class="how-bar" aria-hidden="true"><em style="width:' + Math.max(3, Math.abs(v) / top * 49).toFixed(1) + '%"></em></i></li>';
    };
    var end = function (t, home) { return '<span class="how-end ' + (home ? "to-home" : "to-away") + '">' + (total ? "" : logo(t)) + "<span>" + (home ? "" : '<i aria-hidden="true">◀</i> ') + (total ? home ? "Pushes it over" : "Pushes it under" : "Helps " + esc(t.abbr)) + (home ? ' <i aria-hidden="true">▶</i>' : "") + "</span></span>"; };
    var by = function (m, line) { var t = m > 0 ? g.home : g.away; return logo(t) + "<b>" + esc(t.abbr) + " by " + (line ? lineFmt(Math.round(Math.abs(m) * 2) / 2) : fixed(Math.abs(m), d)) + "</b>"; };
    var sum = function (label, body, cls) { return '<p class="how-total' + (cls || "") + '"><span>' + label + "</span><span>" + body + "</span></p>"; }, what = howOdds(g) ? "rounds" : g.sport === "mlb" ? "runs" : lowScoring(g) ? "goals" : "points";
    var rows = shown.map(function (p) { return row(howName(g, p.k), howNote(g, p.k) || howWhat(p.k), p.v); }).concat(Math.abs(rest) >= tiny ? [row("Small pieces", "Everything too small to list.", rest)] : []), more = rows.slice(MOST);
    var intro = total ? "We start from an average " + (howOdds(g) ? "fight at this weight" : "game") + ", then add what each side brings." : odds ? "We start at 50-50. Each arrow points to the fighter that factor helps, and by how much." : "Each arrow points to the team that factor helps, and by how many " + what + ".";
    var win = n.win >= 0.5 ? g.home : g.away, ends;
    if (total) ends = sum("Our total", "<b>" + fixed(n.total, d) + " " + what + "</b>") + (num(n.tline) ? sum("Sportsbooks", "<b>" + lineFmt(n.tline) + "</b>", " how-books") : "");
    else if (odds) ends = sum("Our number", logo(win) + "<b>" + esc(win.abbr) + " " + pct(Math.max(n.win, 1 - n.win), 0) + " to win</b>") + (num(n.mwin) ? sum("Sportsbooks", logo(n.mwin >= 0.5 ? g.home : g.away) + "<b>" + esc((n.mwin >= 0.5 ? g.home : g.away).abbr) + " " + pct(Math.max(n.mwin, 1 - n.mwin), 0) + "</b>", " how-books") : "");
    else ends = sum("Our number", Math.abs(n.margin) < tiny ? "<b>Even</b>" : by(n.margin)) + (num(n.line) && g.sport !== "nhl" && g.sport !== "mlb" ? sum("Sportsbooks", Math.abs(n.line) < 0.05 ? "<b>Even</b>" : by(-n.line, true), " how-books") : "");
    return '<div class="how">' + (have.length > 1 ? '<div class="seg how-tabs" role="group" aria-label="What to explain">' + [["win", howOdds(g) ? "Winner" : "Who wins by how much"], ["total", howOdds(g) ? "Rounds" : "Total " + what]].map(function (w) { return '<button type="button" data-act="how-view" data-id="' + esc(id) + '" data-k="' + w[0] + '" class="' + (w[0] === which ? "active" : "") + '" aria-pressed="' + (w[0] === which) + '">' + w[1] + "</button>"; }).join("") + "</div>" : "") +
      '<p class="how-intro">' + intro + '</p><div class="how-ends">' + end(g.away, false) + end(g.home, true) + "</div>" + (total ? sum("Average " + (howOdds(g) ? "fight" : "game"), "<b>" + fixed(g.how.total.start, d) + "</b>", " how-start") : "") + "<ul>" + rows.slice(0, MOST).join("") + "</ul>" +
      (more.length ? '<details class="how-more"' + (state.open["m:how:" + id] ? " open" : "") + '><summary data-act="more" data-id="how:' + esc(id) + '">' + more.length + " smaller factor" + (more.length === 1 ? "" : "s") + "</summary><ul>" + more.join("") + "</ul></details>" : "") + ends + "</div>";
  }
  // Kickoff weather, and where hockey's chance data comes from.
  function gameSetting(g) {
    var w=(g.football_challenger||{}).weather||{}, t="";
    if(w.status==="outdoor"&&num(w.temperature_2m)&&!(g.context_chips||[]).some(function(c){return c.kind==="weather";})) t="Kickoff weather"+(w.venue?" at "+w.venue:"")+": "+fixed(w.temperature_2m,0)+"°F"+(num(w.wind_speed_10m)?", "+fixed(w.wind_speed_10m,0)+" mph wind":"")+".";
    return (t?'<p class="small how-weather">'+esc(t)+'</p>':"")+(g.sport==="nhl"&&g.how?'<p class="muted small">Scoring chance data: <a href="https://moneypuck.com/data.htm" target="_blank" rel="noopener">MoneyPuck.com</a>.</p>':"");
  }
  // told: the page above has already said what is missing.
  // Why we and the books disagree (model/gap_reasons.py). Each reason says how sure we are.
  function gapReasons(g) {
    var list = g.gap_reasons; if (!Array.isArray(list) || !list.length || started(g) || isFinal(g)) return "";
    var tag = { confirmed: ["Confirmed", "good"], likely: ["Likely", "mid"], guess: ["Best guess", "low"] };
    return '<section class="analysis-card gap-why"><h3>Why we differ from the books</h3>' + list.map(function (x) {
      return '<p class="gap-head"><b>' + esc(x.head) + "</b></p><ul>" + (x.reasons || []).map(function (r) {
        var t = tag[r.level] || tag.guess, link = r.news && /^https:\/\//.test(r.news.url || "") ? ' <a class="text-link" href="' + esc(r.news.url) + '" target="_blank" rel="noopener noreferrer">' + esc(r.news.title) + "</a>" + (r.news.publisher ? " <small>(" + esc(r.news.publisher) + ")</small>" : "") : "";
        return '<li><span class="gap-tag ' + t[1] + '">' + t[0] + "</span><span>" + esc(r.text) + link + "</span></li>";
      }).join("") + "</ul>" + (x.trust ? '<p class="muted small">' + esc(x.trust) + "</p>" : "");
    }).join("") + "</section>";
  }
  // Tonight's starting fives (model/data/nba_lineups.py): expected until each team hands in its card, about half an hour before tip.
  function startersCard(g) {
    var l = g.lineups; if (!l || started(g) || isFinal(g)) return "";
    var sides = [g.away, g.home].filter(function (t) { return l[t.abbr] && (l[t.abbr].starters || []).length === 5; }); if (!sides.length) return "";
    return '<section class="analysis-card fives"><h3>Tonight\'s starters</h3><div class="fives-in">' + sides.map(function (t) {
      var x = l[t.abbr];
      return "<div><p><b>" + esc(t.abbr) + '</b> <span class="gap-tag ' + (x.confirmed ? 'good">Confirmed' : 'low">Expected') + "</span></p><ul>" + x.starters.map(function (p) { return "<li><small>" + esc(p.pos) + "</small> " + playerLink(g.sport, t.abbr, p.name, esc(p.name), "inline-player") + "</li>"; }).join("") + "</ul></div>";
    }).join("") + "</div></section>";
  }
  function projectionExplanation(g, told) {
    var n=numbers(g), p=g.proj||{}, unit=g.sport==="nhl"?"goals":g.sport==="mlb"?"runs":"points";
    if(!num(n.margin)&&!num(n.total)&&!num(n.win)) return "";
    var rows=[];
    if(num(n.margin)&&num(n.line)) {
      var delta=n.margin+n.line, team=delta>=0?g.home:g.away;
      rows.push(["Spread",favLine(g,n.line),favLine(g,-n.margin),Math.abs(delta)<0.05?"Same projected margin":fixed(Math.abs(delta),1)+" "+unit+" closer to "+team.abbr+" than the market margin"]);
    }
    if(num(n.total)&&num(n.tline)) {
      var d=n.total-n.tline;
      rows.push(["Total",lineFmt(n.tline),fixed(n.total,1),Math.abs(d)<0.05?"Same total":fixed(Math.abs(d),1)+" "+unit+" "+(d>0?"higher":"lower")+" than the line"]);
    }
    if(num(n.win)&&num(n.mwin)) {
      var side=n.win>=.5?g.home:g.away, model=n.win>=.5?n.win:1-n.win, market=n.win>=.5?n.mwin:1-n.mwin;
      rows.push([side.abbr+" win chance",pct(market,0),pct(model,0),Math.abs(model-market)<.005?"Nearly the same":fixed(Math.abs(model-market)*100,1)+" percentage points "+(model>market?"higher":"lower")+" than market"]);
    }
    var drivers=(g.drivers||[]).filter(function(d){return typeof d==="string"&&d.trim();}).slice(0,8);
    var q=g.data_quality_badge;
    var how = safely("Breakdown", function () { return howBlock(g); });
    return '<section class="analysis-card explanation"><div class="analysis-heading"><h3>'+(how?"How we got our number":rows.length?"Why our numbers differ":"What we have so far")+'</h3><span class="muted small">'+(how||!rows.length?"":"Russdex vs. market")+'</span></div>'+how+

      (how?"":rows.length?'<div class="explain-comparison"><div class="explain-cols"><span>Market</span><span>Russdex</span></div>'+rows.map(function(r){return '<div class="explain-row"><b>'+esc(r[0])+'</b><div class="explain-values"><span>'+esc(r[1])+'</span><strong>'+esc(r[2])+'</strong></div><small>'+esc(r[3])+'</small></div>';}).join("")+'</div>':'')+
      (drivers.length?(how?'':'<div class="driver-preview"><b>Russdex notes</b><ul>'+drivers.slice(0,2).map(function(d){return '<li>'+linkedPlayerText(g,brandText(d))+'</li>';}).join('')+'</ul></div>')+'<details class="explain-drivers"' + (state.open["m:drivers:"+gameKey(g)]?" open":"") + '><summary data-act="more" data-id="drivers:'+esc(gameKey(g))+'">All inputs noted by Russdex ('+drivers.length+')</summary><ul>'+drivers.map(function(d){return '<li>'+linkedPlayerText(g,brandText(d))+'</li>';}).join("")+'</ul></details>':'<p class="muted small">We don’t have the pieces of this one.</p>')+
      (told?'':dqBox(g))+
      collegeAvailabilityBlock(g) + gameSetting(g) + (how?'':'<p class="muted small">Differences are forecast comparisons, not proven edges. The background facts below are separate from Russdex adjustments.</p>') + '</section>';
  }

  // ---------- Plays: the only things in the app that ask for a decision ----------
  // The worst odds the tested rule would still take. NHL: a 2% edge. NBA: within 1% of fair.
  function floorFor(t) {
    var d = num(t.chance) ? 1.02 / t.chance : num(t.market) && t.market > 0 ? 0.99 / t.market : null, now = americanToDecimal(t.price);
    return d == null ? now : now ? Math.min(d, now) : d;
  }
  function oddsAtLeast(d) { return d >= 2 ? Math.ceil((d - 1) * 100 - 1e-6) : -Math.floor(100 / (d - 1) + 1e-6); }
  // The books this person uses. Null means all of them. Kept on this device only.
  var BOOKS = ["DraftKings", "FanDuel", "BetMGM", "Caesars", "BetRivers"], BOOKS_KEY = "spm_books_v1";
  function setBooks(list) {
    list = Array.isArray(list) ? BOOKS.filter(function (b) { return list.indexOf(b) !== -1; }) : [];
    state.books = list.length && list.length < BOOKS.length ? list : null;
  }
  function mine(book) { return !state.books || state.books.indexOf(book) !== -1; }
  function booksLine(sport) {
    var open = !!state.open.books, mineNow = plays(sport).length, chosen = state.books, away = 0;
    if (chosen) { state.books = null; try { away = plays(sport).length - mineNow; } finally { state.books = chosen; } }
    return '<div class="my-books"><p>' + (chosen ? "Your sportsbooks: <b>" + chosen.map(esc).join(", ") + "</b>." : "Showing prices from every sportsbook.") + ' <button type="button" class="text-link" data-act="open" data-id="books" aria-expanded="' + open + '">' + (open ? "Done" : chosen ? "Change" : "Pick yours") + "</button></p>" +
      (open ? '<div class="seg" role="group" aria-label="Your sportsbooks">' + BOOKS.map(function (b) { var on = !!chosen && chosen.indexOf(b) !== -1; return '<button type="button" data-act="book" data-k="' + b + '" class="' + (on ? "active" : "") + '" aria-pressed="' + on + '">' + b + "</button>"; }).join("") + (chosen ? '<button type="button" data-act="book" data-k="">Use all</button>' : "") + '</div><p class="muted small">Tap the ones you use. Plays then show only if one of them has a good enough price.</p>' : "") +
      (away > 0 ? '<p class="muted small">' + away + (away === 1 ? " more play is" : " more plays are") + " only at books you didn't pick.</p>" : "") + "</div>";
  }
  var _playsCacheKey = "", _playsCache = Object.create(null), _playCountMap = null;
  function playsCacheKey() {
    var d = state.data && state.data.meta ? state.data.meta.generated_at_et : "";
    var p = state.props ? state.props.generated_at : "";
    var b = Array.isArray(state.books) ? state.books.join(",") : "";
    var lv = state.live && state.live.at ? state.live.at.odds : 0;
    var sl = state.data && state.data.slate ? state.data.slate.length : 0;
    var lp = state.live ? state.live.pulled : 0;
    return d + "|" + p + "|" + b + "|" + lv + "|" + lp + "|" + state.source + "|" + sl + "|" + Math.floor(Date.now() / 60000);
  }
  function playCountFor(g) {
    var k = playsCacheKey();
    if (_playsCacheKey !== k || !_playCountMap) {
      plays("all");
    }
    return (_playCountMap && _playCountMap[gameKey(g)]) || 0;
  }
  function plays(sport) {
    var ck = playsCacheKey();
    if (_playsCacheKey !== ck) { _playsCacheKey = ck; _playsCache = Object.create(null); _playCountMap = null; }
    if (_playsCache[sport]) return _playsCache[sport];
    var out = [], P = state.props, fresh = propsMinutes() <= MAX_PRICE_AGE;   // never show a play on old prices
    games().forEach(function (g) {
      if (started(g) || isFinal(g) || (sport !== "all" && g.sport !== sport)) return;
      var all = propsFor(g);
      if (all && fresh) ((P.top || {})[gameKey(g)] || []).forEach(function (t) {
        var row = all[t.player], m = row && row.stats[t.stat], price = t.price, book = t.book, floor = t.floor || floorFor(t);
        if (!m || t.moved != null) return;                                // the line has gone
        if (!mine(book)) {
          var own = (m.books || []).filter(function (b) { return mine(b.book) && b.line === t.line && americanToDecimal(b[t.side]); }).sort(function (x, y) { return americanToDecimal(y[t.side]) - americanToDecimal(x[t.side]); })[0];
          if (!own) return;
          price = own[t.side]; book = own.book;
        }
        var d = americanToDecimal(price);
        if (!d || d < floor - 1e-9) return;                               // the price has gone
        var high = t.side === "under" ? t.proj > t.line : t.proj < t.line;
        out.push({ track: { market: "prop", side: t.side, line: t.line, player: t.player, stat: t.stat, team: row.team || "" }, id: gameKey(g) + ":" + t.player + ":" + t.stat, g: g, kind: g.sport, title: t.player, pick: titleCase(t.side) + " " + lineFmt(t.line) + " " + statName(t.stat), price: price, book: book, floor: floor, m: m, side: t.side, sit: row.sit, team: row.team,
          gap: num(t.ours) && num(t.market) ? t.ours - t.market : t.gap, playerStat: t.stat, us: num(t.chance) ? t.chance : null, need: 1 / d, why: (num(t.chance) ? "" : high ? "We project " + fixed(t.proj, 1) + ", but the odds pay enough for the " + t.side + "." : "We project " + fixed(t.proj, 1) + " against a line of " + lineFmt(t.line) + ".") });
      });
    });
    games().forEach(function (g) {
      var t = sport === "all" || sport === "nba" || sport === "ncaab" ? earlyTotal(g) : null;
      if (t) out.push({ track: { market: "total", side: t.side, line: t.line }, id: gameKey(g) + ":early", g: g, kind: "early", title: nick(g.sport, g.away) + " at " + nick(g.sport, g.home), pick: titleCase(t.side) + " " + lineFmt(t.line), price: t.price, book: t.book, floor: americanToDecimal(EARLY.price), us: null, need: 1 / americanToDecimal(t.price),
        why: "We project " + fixed(g.proj.total, 1) + ". It opened at " + lineFmt(t.open) + "." });
      var w = sport === "all" || sport === "nfl" ? windyUnder(g) : null;
      if (w) out.push({ track: { market: "total", side: "under", line: w.line }, id: gameKey(g) + ":wind", g: g, kind: "wind", title: nick(g.sport, g.away) + " at " + nick(g.sport, g.home), pick: "Under " + lineFmt(w.line), price: w.price, book: w.book, floor: americanToDecimal(WIND.price), us: null, need: 1 / w.d,
        why: "The forecast has " + Math.round(w.mph) + " mph wind at kickoff. Books don't lower totals enough for it." });
    });
    priceWatch().forEach(function (x) {
      if (sport !== "all" && x.sport !== sport) return;
      if (x.market === "total" && x.side === "over" && windyUnder(gameFor(gameKey(x)) || {})) return;      // never both sides of one total
      var g = gameFor(gameKey(x)), t = g && (x.side === g.home.abbr ? g.home : x.side === g.away.abbr ? g.away : null);
      var whyGap = x.interp ? "Includes " + x.interp + " half-point adjusted " + (x.interp === 1 ? "book." : "books.") : "";
      if (g) out.push({ track: { market: x.market, side: x.side, line: x.line }, id: gameKey(x) + ":" + x.market + ":" + x.side, g: g, kind: "gap", title: t ? nick(g.sport, t) : g.away.abbr + " at " + g.home.abbr, team: t && t.abbr, pick: x.market === "moneyline" ? "To win" : x.market === "total" ? titleCase(x.side) + " " + lineFmt(x.line) : spreadFmt(x.line) + " spread", price: x.price, book: x.book,
        floor: (1 + (x.exact ? 0.01 : 0.015)) / x.p, us: x.p, need: 1 / x.d, why: whyGap, n: x.n });
    });
    propPriceWatch().forEach(function (x) {
      if (sport !== "all" && x.sport !== sport) return;
      var g = gameFor(gameKey(x));
      if (g) out.push({ track: { market: "prop", side: x.side, line: x.line, player: x.player, stat: x.stat, team: x.team || "" }, id: gameKey(x) + ":prop_gap:" + x.player + ":" + x.stat, g: g, kind: "prop_gap", title: x.player, team: x.team, side: x.side, m: x.m, playerStat: x.stat,
        pick: titleCase(x.side) + " " + lineFmt(x.line) + " " + statName(x.stat) + " · Prop price", price: x.price, book: x.book,
        floor: 1.02 / x.p, us: x.p, need: 1 / x.d, why: "Player prop price beats " + x.n + " other books at " + lineFmt(x.line) + ".", n: x.n });
    });
    out.sort(function (a, b) { return Date.parse(a.g.start_utc) - Date.parse(b.g.start_utc) || (b.us || 0) * americanToDecimal(b.price) - (a.us || 0) * americanToDecimal(a.price); });
    _playsCache[sport] = out;
    if (sport === "all") {
      var cmap = Object.create(null);
      out.forEach(function (p) { var gk = gameKey(p.g); cmap[gk] = (cmap[gk] || 0) + 1; });
      _playCountMap = cmap;
    }
    return out;
  }
  // Early NBA totals. Must match find_early() in model/price_watch.py: a big gap to the opening total, and a book still offering it.
  var EARLY = { gap: 3.65, better: 1, price: -115 };
  // Each kind of play is judged by what it was worth at the closing price (model/clv_gate.py). Kinds that keep losing are paused.
  function playKinds() { return Object.assign({}, (state.propResults || {}).kinds, ((state.data || {}).price_watch || {}).kinds); }
  // Same rule as earned() in model/price_watch.py: 100 closed plays judged, worth at least 1% at the closing price.
  function earnedKind(k) { var x = playKinds()[k] || {}; return x.status === "on" && x.avg >= 0.01; }
  function pausedKind(k) { return /^(paused|retired)$/.test((playKinds()[k] || {}).status); }
  function kindName(k) {
    var p = k.split(":"), s = sportLabel(p[1]);
    return p[0] === "price" ? s + " better prices" : p[0] === "early" ? "Early " + s + " totals" : p[0] === "wind" ? "Windy " + s + " unders" : p[0] === "prop_price" ? s + " better prop prices" : sportLabel(p[0]) + " " + (p[1] === "pra" ? "pts+reb+ast" : statName(p[1]));
  }
  function kindsTable(sport) {
    var K = playKinds(), keys = Object.keys(K).filter(function (k) { return K[k].n && (sport === "all" || k.split(":").indexOf(sport) >= 0); }).sort(function (a, b) { return K[b].n - K[a].n; });
    if (!keys.length) return "";
    return '<h3 class="kinds-head">By kind of play</h3><table class="data record kinds"><thead><tr><th>Kind</th><th>Used to judge</th><th>Worth at close</th><th>Status</th></tr></thead><tbody>' + keys.map(function (k) {
      var x = K[k], left = x.status === "learning" ? "Too early" : x.status === "retired" ? '<b class="down">Stopped</b>' : x.status === "paused" ? '<b class="down">Paused</b>' : '<b class="up">Holding up</b>';
      return "<tr><td>" + esc(kindName(k)) + "</td><td>" + x.n + '</td><td class="' + (x.status === "learning" ? "" : x.avg > 0 ? "up" : x.avg < 0 ? "down" : "") + '">' + signedPct(x.avg) + "</td><td>" + left + "</td></tr>";
    }).join("") + '</tbody></table><p class="muted small">Each kind is judged after ' + K[keys[0]].need[0] + " closed plays over " + K[keys[0]].need[1] + " days. If it's clearly losing to the closing price, it stops being a play. Its record stays right here, we keep tracking it, and it comes back if it recovers. A stopped kind doesn't come back by itself." + "</p>";
  }
  // NFL unders in the wind. The rule, and what it was tested on, is find_wind() in model/price_watch.py.
  var WIND = { mph: 10, hours: 6, price: -115 };
  function windyUnder(g) {
    var w = (g.line_context || {}).weather || {}, m = marketOf(g, "total"), usual = (m.consensus || {}).line, left = Date.parse(g.start_utc) - Date.now(), age = g.pricedAt ? (Date.now() - g.pricedAt) / 6e4 : snapshotAge(), best = null;
    if (g.sport !== "nfl" || ((state.data.price_watch || {}).wind || {}).stopped || started(g) || isFinal(g) || g.carried_snapshot || w.indoor !== false || w.roof !== "open" || !num(w.wind_speed_10m) || w.wind_speed_10m < WIND.mph || !(left <= WIND.hours * 36e5) || !num(usual) || age == null || age > WATCH.age || !totalOrderKnown(m)) return null;
    (m.books || []).forEach(function (q) {
      var x = q.b || {}, a = q.a && americanToDecimal(q.a.price), d = americanToDecimal(x.price), fee = a && d ? 1 / a + 1 / d : 0;
      if (q.stale || !mine(q.book) || fee < 1 || fee > 1.09 || !num(x.line) || x.line < usual || d < americanToDecimal(WIND.price)) return;
      if (!best || x.line > best.line || (x.line === best.line && d > best.d)) best = { line: x.line, d: d, price: x.price, book: q.book, mph: w.wind_speed_10m };
    });
    return best;
  }
  function earlyTotal(g) {
    if (pausedKind("early:" + g.sport)) return null;
    var opened = (g.movement || {}).total_open, ours = (g.proj || {}).total, m = marketOf(g, "total"), past = (g.past_lines || {}).total, age = g.pricedAt ? (Date.now() - g.pricedAt) / 6e4 : snapshotAge();
    if (num(ours) && num(past)) ours -= past;      // the rule was tested on our number alone
    if (!(g.sport === "nba" || (g.sport === "ncaab" && earnedKind("early:ncaab"))) || started(g) || isFinal(g) || g.carried_snapshot || !num(opened) || !num(ours) || Math.abs(ours - opened) < (g.sport === "ncaab" ? 5 : EARLY.gap) || g.data_quality_badge !== "good" || age == null || age > WATCH.age || !totalOrderKnown(m)) return null;
    var over = ours > opened, best = null;
    (m.books || []).forEach(function (q) {
      var x = q[over ? "a" : "b"], a = q.a && americanToDecimal(q.a.price), b = q.b && americanToDecimal(q.b.price), fee = a && b ? 1 / a + 1 / b : 0;
      if (q.stale || !mine(q.book) || fee < 1 || fee > 1.12 || !num(x.line)) return;
      var gain = over ? opened - x.line : x.line - opened, d = americanToDecimal(x.price);
      if (gain < 0 || gain > EARLY.better || d < americanToDecimal(EARLY.price)) return;
      if (!best || gain > best.gain || (gain === best.gain && d > best.d)) best = { gain: gain, d: d, side: over ? "over" : "under", line: x.line, price: x.price, book: q.book, open: opened };
    });
    return best;
  }
  function when(g) {
    if (!isFinite(Date.parse(g.start_utc))) return "Time TBA";
    var t = clock(g.start_utc);
    return etDay(g.start_utc) === etDay(Date.now()) ? t : calendarDate(g.start_utc) + " · " + t;
  }
  function kindNote(k) {
    if (k === "early") {
      var e = (state.data.price_watch || {}).early;
      return "New and unproven. Our total is far from the opening total, and this book still has the opening number. Once the line moves our way, the play is gone. In testing, a simpler version of Russdex returned +4% on the newest 270 bets like this, with a likely range from −5% to +14%, and broke even on 700 older ones." + (e && e.graded ? " Since we started grading: " + recordText(e) + "." : "");
    }
    if (k === "wind") {
      var w = (state.data.price_watch || {}).wind;
      return "New. Outdoor NFL game, 10 mph wind or more forecast for kickoff. Since 2021 the under won 60.5% of 266 games like this at the closing number (+16%, with a likely range from +7% to +26%), and from 2006 to 2019 it won 54.9% of 709 using recorded wind. It did worse on a day-old forecast, so it only shows up in the last six hours." + (w && w.graded ? " Since we started grading: " + recordText(w) + "." : "");
    }
    if (k === "gap") {
      var W = state.data.price_watch || {}, a = W.all;
      return "This book pays more than the sharpness-weighted fair price from other books (power devig, v2 rules). On 1,015 past bets like this the return was +2%, with a likely range from −3% to +8%." + (a && a.graded ? " Since we started grading: " + recordText(a) + "." : "");
    }
    if (k === "prop_gap") {
      var pa = ((state.data.price_watch || {}).props || {}).all;
      return "Player prop price watch (v2, tracked separately from main lines). Requires at least 3 other books at the exact same line and 2%–6% above weighted fair price." + (pa && pa.graded ? " Prop price record so far: " + recordText(pa) + "." : " New and unproven.");
    }
    var rec = (state.propResults && state.propResults.posted_record || {})[k];
    return TOP_NOTE[k] + (rec && rec.w + rec.l + rec.p ? " Record so far: " + recordText(rec) + "." : "");
  }
  // How strong a play is, 1 (weakest) to 5 (strongest). Cut-offs follow what paid in testing (model/research/play_strength.py):
  // NHL shots paid more as the edge grew. NBA props only stood out at the biggest gaps. For the other two, size told us nothing, so they stay in the middle.
  var STRENGTH = ["", "Weakest", "Weak", "Medium", "Strong", "Strongest"];
  function strength(p) {
    if (p.kind === "nhl" && num(p.us)) { var ev = p.us * americanToDecimal(p.price) - 1; return ev >= 0.06 ? 5 : ev >= 0.04 ? 4 : ev >= 0.03 ? 3 : ev >= 0.025 ? 2 : 1; }
    if (p.kind === "nba" && num(p.gap)) return p.gap >= 0.06 ? 3 : 2;
    return p.kind === "wind" ? 4 : 3;
  }
  function strengthNote(p) {
    var n = strength(p);
    if (p.kind === "wind") return "Windy unders did best of anything we've tested, but there are only about 45 a season, so they get Strong and not Strongest. More wind than 10 mph didn't pay more.";
    if (p.kind === "nhl") return n >= 4 ? "Our edge here is big. Bigger edges on NHL shots paid more in testing." : n === 3 ? "Our edge here is average for an NHL play." : "Our edge here is small. NHL plays this thin lost a little in testing.";
    if (p.kind === "nba") return n === 3 ? "A normal-sized gap to the line. In testing, plays in this range all did about the same." : "A small gap to the line, close to the least we accept.";
    return p.kind === "early" ? "Every early total gets Medium, because a bigger gap didn't reliably pay more in testing." : p.kind === "prop_gap" ? "Every better-price prop gets Medium and is tracked separately from main-line better prices." : "Every better-price play gets Medium, because a bigger discount didn't pay more in testing.";
  }
  function strengthKey() {
    return '<div class="strength-key" role="img" aria-label="Play strength, from muted green for the weakest to bright green for the strongest"><span>Weakest</span>' + [1, 2, 3, 4, 5].map(function (n) { return '<i class="s' + n + '"></i>'; }).join("") + "<span>Strongest</span></div>";
  }
  function slip(p, place) {
    var key = (place === "game" ? "g:" : "s:") + p.id, open = !!state.open[key], ten = p.m && (p.m.l10 || []), n = ten ? ten.length : 0, hit = n ? ten.filter(function (v) { return p.side === "under" ? v < p.m.line : v > p.m.line; }).length : 0;
    var them = (p.kind === "gap" || p.kind === "prop_gap") ? "Other books" : "We", profileRow = p.playerStat && (propsFor(p.g)||{})[p.title];
    var meter = p.us == null ? "" : '<span class="meter" role="img" aria-label="' + them + " say " + pct(p.us, 0) + ", the odds need " + pct(p.need, 0) + '"><i style="width:' + (100 * p.us).toFixed(1) + '%"></i><em style="left:' + (100 * p.need).toFixed(1) + '%"></em></span><span class="slip-why">' + them + " say " + pct(p.us, 0) + ", odds need " + pct(p.need, 0) + "</span>";
    var hasGamePick = !p.m && (p.market === "spread" || p.market === "total" || p.market === "moneyline");
    var isPlayer = !!(p.m || (p.track && p.track.market === "prop"));
    var playPlayer = isPlayer ? knownPlayer(p.g.sport, p.team || (p.track && p.track.team) || "", (p.track && p.track.player) || p.title) : null;
    var card = '<article class="slip' + (open ? " open" : "") + (hasGamePick ? " slip-has-pick" : "") + '"><button class="slip-main" type="button" data-act="open" data-id="' + esc(key) + '" aria-expanded="' + open + '"><span class="slip-game">' + (place === "game" ? (p.kind === "gap" || p.kind === "prop_gap" ? "Price Watch" : "Official play") : sportLabel(p.g.sport) + ", " + esc(when(p.g)) + ", " + esc(p.g.away.abbr + " at " + p.g.home.abbr)) + '</span><span class="slip-identity">' + (p.m ? playerPicture(p.g.sport,p.team,p.title) : p.team ? teamBadge(p.g.sport,p.team) : '<span class="pair">' + teamBadge(p.g.sport,p.g.away.abbr,true) + teamBadge(p.g.sport,p.g.home.abbr,true) + '</span>') + '<span class="slip-name"><strong>' + (playPlayer ? playerLink(p.g.sport, playPlayer.team, playPlayer.name, esc(p.title), "inline-player explanation-player", false) : esc(p.title)) + '</strong><span class="slip-pick">' + esc(p.pick).replace(/([a-z])\+/g, "$1+<wbr>") + "</span></span></span>" + meter + (p.why ? '<span class="slip-why">' + linkedPlayerText(p.g, p.why) + "</span>" : "") + (p.sit >= 0.25 ? '<span class="slip-why warn-text">He may sit out.</span>' : "") + '</button>' +
      '<div class="slip-stub s' + strength(p) + '"><em>' + STRENGTH[strength(p)] + "</em><b>" + american(p.price) + "</b><span>" + esc(p.book) + "</span><small>" + american(oddsAtLeast(p.floor)) + " or better</small></div>" +
      slipActionBar(p) +
      (open ? '<div class="slip-more">' + (n ? "<p><b>" + titleCase(p.side) + " in " + hit + " of his last " + n + ".</b></p>" + (profileRow ? "" : lastTen(p.m)) : "") + (profileRow ? playerProfile(p.g,p.title,profileRow,p.playerStat) : "") + (p.m ? bookTable(p.m, { g: p.g, name: p.title, team: (profileRow && profileRow.team) || "", stat: p.playerStat }) : "") + "<p><b>" + STRENGTH[strength(p)] + ".</b> " + esc(strengthNote(p)) + "</p><p>" + esc(kindNote(p.kind)) + "</p></div>" : "") + "</article>"; 
    if (playPlayer) {
      card = card.replace('<button class="slip-main" type="button"', '<div class="slip-main slip-main-linked" role="button" tabindex="0"');
      card = card.replace('</button><div class="slip-stub', '</div><div class="slip-stub');
    }
    return card;

  }
  // Strongest first, then the earliest start.
  function strongest(list) { return list.map(function (p, i) { return [p, i, strength(p)]; }).sort(function (a, b) { return b[2] - a[2] || a[1] - b[1]; }).map(function (x) { return x[0]; }); }
  function playsBlock(sport, limit) {
    var list = strongest(plays(sport)), all = !!state.open.plays;
    if (!list.length) return "";
    return strengthKey() + '<div class="slips">' + list.slice(0, all ? 99 : limit).map(function (p) { return slip(p); }).join("") + "</div>" + (list.length > limit ? '<button class="btn" type="button" data-act="open" data-id="plays">' + (all ? "Show fewer" : "Show all " + list.length + " plays") + "</button>" : "");
  }

  // ---------- The board: one line per game, detail on tap ----------
  function mark(r) { return !r || r.hit == null ? '<i class="mark none">–</i>' : '<i class="mark ' + (r.hit ? "hit" : "miss") + '" role="img" aria-label="' + (r.hit ? "Our side won" : "Our side lost") + '">' + (r.hit ? "✓" : "✗") + "</i>"; }
  // ----- Today "Games" list: Russdex vs the books, spelled out per market (presentation only) -----
  // Reuses the matchup page's gap thresholds (MD_THRESHOLDS, MD_PROB_GAP) and gap-size tiers (mdGapTier).
  function gcSideLine(g, home, homeLine) {
    var t = home ? g.home : g.away, line = home ? homeLine : -homeLine;
    return t.abbr + " " + (Math.abs(line) < 0.05 ? "PK" : spreadFmt(line));
  }
  function gcGapText(v, unit) {
    var s = fixed(Math.abs(v), 1);
    return s + " " + (s === "1.0" ? unit.replace(/s$/, "") : unit);
  }
  function gcPts(v) { var s = fixed(Math.abs(v) * 100, 0); return s + (s === "1" ? " pt" : " pts"); }
  function gcThreshold(g, k) { return (MD_THRESHOLDS[g.sport] || { total: 2.5, spread: 2.5 })[k]; }
  function gcSpreadRow(g, n) {
    var sp = marketOf(g, "spread"), label = g.sport === "nhl" ? "Puck line" : g.sport === "mlb" ? "Run line" : g.sport === "soccer" ? "Handicap" : "Spread";
    if (!num(n.line)) return null;
    if (g.sport === "nhl" || g.sport === "mlb") {
      // Fixed 1.5 lines: compare each side's chance to cover, like the matchup page.
      var sm = sp.model || {}, sc = sp.consensus || {}, best = null;
      ["a", "b"].forEach(function (k) {
        var a = sm["prob_" + k], b = sc["fair_prob_" + k];
        if (!mdProb(a) || !mdProb(b)) return;
        if (!best || a - b > best.gap) best = { k: k, a: a, b: b, gap: a - b };
      });
      if (!best) return null;
      var home = best.k === "b", side = gcSideLine(g, home, n.line);
      var row = { label: label, rx: side, bk: side, rxSub: pct(best.a, 0) + " cover", bkSub: pct(best.b, 0) + " cover" };
      if (best.gap + 1e-9 < MD_PROB_GAP) row.agree = true;
      else { row.lean = side; row.gap = gcPts(best.gap); row.tier = mdGapTier(best.gap / MD_PROB_GAP); }
      return row;
    }
    if (!num(n.margin)) return null;
    var r = { label: label, rx: favLine(g, -n.margin), bk: favLine(g, n.line) };
    var sd = n.margin + n.line, th = gcThreshold(g, "spread");
    var rxHome = n.margin > 0.05, bkHome = n.line < -0.05, rxAway = n.margin < -0.05, bkAway = n.line > 0.05;
    var opposite = (rxHome && bkAway) || (rxAway && bkHome);
    if (Math.abs(sd) < 0.05 || (Math.abs(sd) + 1e-9 < th && !opposite)) r.agree = true;
    else {
      var leanHome = sd > 0;
      r.lean = gcSideLine(g, leanHome, n.line); r.gap = gcGapText(sd, unitOf(g.sport)); r.tier = Math.max(1, mdGapTier(Math.abs(sd) / th));
      r.opposite = opposite;
    }
    return r;
  }
  function gcTotalRow(g, n) {
    if (!num(n.total) && !num(n.tline)) return null;
    var r = { label: "Total", rx: projTotalFmt(g.sport, n.total), bk: num(n.tline) ? lineFmt(n.tline) : "—" };
    if (!num(n.total) || !num(n.tline)) return r;
    var td = n.total - n.tline, th = gcThreshold(g, "total");
    if (Math.abs(td) + 1e-9 < th) r.agree = true;
    else { r.lean = td > 0 ? "Over " + lineFmt(n.tline) : "Under " + lineFmt(n.tline); r.gap = gcGapText(td, unitOf(g.sport)); r.tier = mdGapTier(Math.abs(td) / th); }
    return r;
  }
  function gcWinRow(g, n) {
    if (!num(n.win) && !num(n.mwin)) return null;
    var r = { label: "Win", rx: favChance(g, n.win), bk: favChance(g, n.mwin) };
    if (!num(n.win) || !num(n.mwin)) return r;
    var d = n.win - n.mwin, side = d > 0 ? g.home : g.away;
    var opposite = (n.win - 0.5) * (n.mwin - 0.5) < 0;
    if (Math.abs(d) < 0.005 || (Math.abs(d) + 1e-9 < MD_PROB_GAP && !opposite)) r.agree = true;
    else { r.lean = side.abbr + " to win"; r.gap = gcPts(d); r.tier = Math.max(1, mdGapTier(Math.abs(d) / MD_PROB_GAP)); r.opposite = opposite; r.price = true; }
    return r;
  }
  function gcLeanHtml(r) {
    if (r.agree) return '<span class="gc-flag gc-agree" title="Agrees with books"><i aria-hidden="true">✓</i> Agrees</span>';
    if (!r.lean) return "";
    var t = r.tier || 1;
    return '<span class="gc-flag gc-lean gc-t' + t + (r.opposite ? " gc-opposite" : "") + '" title="Russdex lean ' + esc(r.lean) + '"><b><span class="gc-sr">Russdex </span>Lean ' + esc(r.lean) + "</b><small>" + esc(r.gap) + (r.price ? " higher" : "") + "</small></span>";
  }
  function gcRowHtml(r) {
    if (!r) return "";
    return '<span class="gc-m" role="row"><span class="gc-k">' + esc(r.label) + '</span><span class="gc-v gc-rx">' + "<b>" + esc(r.rx) + '</b>' + (r.rxSub ? '<small>' + esc(r.rxSub) + '</small>' : '') + '</span><span class="gc-v gc-bk">' + "<b>" + esc(r.bk) + '</b>' + (r.bkSub ? '<small>' + esc(r.bkSub) + '</small>' : '') + '</span><span class="gc-f">' + gcLeanHtml(r) + "</span></span>";
  }
  function gcSoccerHtml(g, n) {
    var p = g.proj || {}, html = "";
    var head = '<span class="gc-m gc-hd" aria-hidden="true"><span class="gc-k"></span><span>Russdex</span><span>Books</span><span></span></span>';
    if (num(p.away_score) && num(p.home_score)) html += '<span class="gc-m gc-score" role="row"><span class="gc-k">Score</span><span class="gc-v gc-rx gc-span"><b>' + esc(g.away.abbr) + " " + fixed(p.away_score, 1) + " – " + esc(g.home.abbr) + " " + fixed(p.home_score, 1) + '</b><small>projected</small></span><span class="gc-v gc-bk"></span><span class="gc-f"></span></span>';
    var tot = gcTotalRow(g, n);
    if (tot) { tot.label = "Goals"; if (num(n.total)) tot.rx = fixed(n.total, 2) + " xG"; }
    html += head + gcRowHtml(tot);
    var w = soccerWinnerProbs(g), rx = w[0], bk = w[1];
    if (rx || bk) {
      var names = [g.home.abbr, "Draw", g.away.abbr], order = [2, 1, 0];
      var flag = "";
      if (rx && bk) {
        var best = null;
        [0, 1, 2].forEach(function (i) { if (best == null || rx[i] - bk[i] > rx[best] - bk[best]) best = i; });
        var gap = rx[best] - bk[best], rp = soccerPick(rx), bp = soccerPick(bk), opposite = rp != null && bp != null && rp !== bp;
        if (gap < 0.005 || (gap + 1e-9 < MD_PROB_GAP && !opposite)) flag = '<span class="gc-flag gc-agree" title="Agrees with books"><i aria-hidden="true">✓</i> Agrees</span>';
        else { var t = Math.max(1, mdGapTier(gap / MD_PROB_GAP)); flag = '<span class="gc-flag gc-lean gc-t' + t + (opposite ? " gc-opposite" : "") + '" title="Russdex lean ' + esc(best === 1 ? "Draw" : names[best] + " win") + '"><b><span class="gc-sr">Russdex </span>Lean ' + esc(best === 1 ? "Draw" : names[best] + " win") + "</b><small>" + esc(gcPts(gap)) + " higher</small></span>"; }
      }
      function line(label, arr, cls) {
        return '<span class="gc-o"><span class="gc-k">' + label + "</span>" + order.map(function (i) {
          return '<b class="' + cls + '"><small>' + (i === 1 ? "Draw" : esc(names[i])) + "</small>" + (arr ? pct(arr[i], 0) : "—") + "</b>";
        }).join("") + "</span>";
      }
      html += '<span class="gc-3"><span class="gc-oh" aria-hidden="true"><span class="gc-k">Result</span>' + order.map(function (i) { return "<span>" + (i === 1 ? "Draw" : esc(names[i])) + "</span>"; }).join("") + "</span>" +
        line("Russdex", rx, "gc-rx") + line("Books", bk, "gc-bk") +
        (flag ? '<span class="gc-3f">' + flag + "</span>" : "") + "</span>";
    }
    return html;
  }
  function gcStar(g, label) {
    if (!upcomingOnly(g) || !gamesCompare(g)) return "";
    var saved = !!state.saved[gameKey(g)];
    return '<button type="button" class="pin gc-pin' + (isSoccer(g.sport) ? " gc-pin-sc" : "") + '" data-act="save" data-id="' + esc(gameKey(g)) + '" aria-pressed="' + saved + '" aria-label="' + (label || (saved ? "Remove from watchlist: " : "Add to watchlist: ") + esc(matchupName(g))) + '">' + (saved ? "★" : "☆") + "</button>";
  }
  function gamesCompare(g) {
    if (!upcomingOnly(g)) return "";
    var n = numbers(g), body;
    if (isSoccer(g.sport)) body = gcSoccerHtml(g, n);
    else if (isUfc(g.sport)) body = gcRowHtml(gcWinRow(g, n)) + gcRowHtml(gcTotalRow(g, n));
    else body = gcRowHtml(gcSpreadRow(g, n)) + gcRowHtml(gcTotalRow(g, n)) + gcRowHtml(gcWinRow(g, n));
    if (!body) return "";
    return '<span class="gc" role="table" aria-label="Russdex vs the books">' + (isSoccer(g.sport) ? "" : '<span class="gc-m gc-hd" aria-hidden="true"><span class="gc-k"></span><span>Russdex</span><span>Books</span><span></span></span>') + body + "</span>";
  }

  function boardRow(g) {
    if (isUfc(g.sport)) return ufcBoardRow(g);
    if (isSoccer(g.sport)) return soccerBoardRow(g);
    var id = gameKey(g), open = !!state.open[id], ended = isFinal(g), live = !ended && started(g), n = numbers(g), cells, count = ended || live || COLLEGE[g.sport] ? 0 : playCountFor(g);
    var time = ended ? "Final" + (/OT|SO/i.test(g.result.end_type || "") ? " " + g.result.end_type : "") : live ? (g.now && g.now.text ? g.now.text.replace(" - ", " ") : (typeof window !== "undefined" && window.RussdexPregame && window.RussdexPregame.delayed(g, false) ? "Waiting to start" : "Started")) : when(g);
    function pair(a, b, cls) { return '<span class="cell ' + (cls || "") + '"><b>' + a + "</b><b>" + b + "</b></span>"; }
    if (ended) {
      var x = gradeGame(g), by = {};
      x.rows.forEach(function (r) { by[r.k] = r; });
      cells = pair(g.result.away_score, g.result.home_score, "score" + (g.result.home_score > g.result.away_score ? " second" : g.result.home_score < g.result.away_score ? " first" : "")) + '<span class="cell marks">' + mark(by.spread) + mark(by.total) + mark(by.win) + "</span>";
    } else {
      cells = live ? (g.now ? pair(g.now.a, g.now.h, "score" + (g.now.h > g.now.a ? " second" : g.now.h < g.now.a ? " first" : "")) : pair("–", "–", "score")) + pair(esc(favLine(g, n.line)), lineFmt(n.tline)) : pair(esc(favLine(g, num(n.margin) ? -n.margin : null)), projTotalFmt(g.sport, n.total), "model-main") + pair(esc(favLine(g, n.line)), lineFmt(n.tline), "us");
      if (upcomingOnly(g)) cells = "";
    }
    return '<article class="row' + (open ? " open" : "") + (live ? " live" : "") + (!open && gamesCompare(g) ? " gc-card" : "") + '" data-game="' + esc(id) + '"><button class="row-main" type="button" data-act="toggle" data-id="' + esc(id) + '" aria-expanded="' + open + '"><span class="row-time"><b>' + esc(time) + "</b>" + rowLeague(g) + (count ? '<em>' + count + (count === 1 ? " play" : " plays") + "</em>" : "") + '</span><span class="row-teams">' + [g.away, g.home].map(function (t) { return "<span>" + teamLink(g.sport, t.abbr, matchLogo(g, t, "row-logo") + (t.rank ? '<i class="rank" aria-label="Ranked ' + esc(t.rank) + '">' + esc(t.rank) + "</i>" : "") + "<b>" + esc(nick(g.sport, t)) + "</b>", "row-team") + "</span>"; }).join("") + "</span>" + cells + "</button>" + (open ? gameDetail(g, ended, live) : "") + (open ? "" : safely("Russdex vs books", function () { return gamesCompare(g); })) + (open ? "" : gcStar(g)) + (open ? "" : safely("Preview", function () { return previewStrip(g); })) + (open || !live ? "" : safely("Live tracker", function () { return liveTracker(g, true); })) + "</article>";
  }
  function clubCrest(t, large) {
    var name = (t && (t.name || t.abbr)) || "?";
    var abbr = (t && t.abbr) || name.slice(0, 3).toUpperCase();
    var cls = "club-crest" + (large ? " lg" : "");
    var url = t && t.logo && /^https:\/\/a\.espncdn\.com\//i.test(t.logo) ? t.logo : "";
    if (!url && t && t.team_id && /^\d+$/.test(String(t.team_id))) url = "https://a.espncdn.com/i/teamlogos/soccer/500/" + t.team_id + ".png";
    var fallback = '<span class="' + cls + ' club-fallback" aria-hidden="true">' + esc(abbr.slice(0, 3)) + "</span>";
    if (!url) return fallback;
    return '<span class="media-icon ' + cls + '" aria-hidden="true">' + fallback + '<img class="own-img" src="' + esc(url) + '" alt="" loading="lazy" decoding="async" referrerpolicy="no-referrer" onload="this.classList.add(\'ok\')" onerror="this.remove()"></span>';
  }
  function soccerBoardRow(g) {
    var id = gameKey(g), open = !!state.open[id], ended = isFinal(g), live = !ended && started(g), n = numbers(g), sc = g.soccer || {}, p = g.proj || {};
    var time = ended ? "Final" : live ? (g.now && g.now.text) || "Started" : when(g);
    var ml = (g.markets || []).filter(function (m) { return m.market === "moneyline"; })[0];
    var bestMap = {};
    ((ml && ml.best) || []).forEach(function (b) { bestMap[b.side] = b; });
    var col1, col2;
    if (ended) {
      var x = gradeGame(g), by = {};
      x.rows.forEach(function (r) { by[r.k] = r; });
      col1 = '<span class="cell score' + (g.result.home_score > g.result.away_score ? " second" : g.result.home_score < g.result.away_score ? " first" : "") + '"><b>' + g.result.away_score + "</b><b>" + g.result.home_score + "</b></span>";
      col2 = '<span class="cell marks">' + mark(by.spread) + mark(by.total) + mark(by.win) + "</span>";
    } else {
      var xgTxt = num(p.away_score) && num(p.home_score) ? fixed(p.away_score, 1) + "–" + fixed(p.home_score, 1) : "—";
      if (live) col1 = '<span class="cell score' + (g.now && g.now.h > g.now.a ? " second" : g.now && g.now.h < g.now.a ? " first" : "") + '"><b>' + (g.now ? g.now.a : "–") + "</b><b>" + (g.now ? g.now.h : "–") + "</b></span>";
      else col1 = '<span class="cell model-main sc-cell"><b>' + esc(xgTxt) + "</b><small>" + (num(n.total) ? fixed(n.total, 2) + " xG" : "—") + "</small></span>";
      var favBest = [bestMap[g.home.abbr], bestMap[g.away.abbr]].filter(Boolean).sort(function (a, b) { return a.price - b.price; })[0];
      col2 = '<span class="cell us sc-cell"><b>' + (num(n.tline) ? "O/U " + lineFmt(n.tline) : "TBD") + "</b><small>" + (favBest ? esc(favBest.side) + " " + american(favBest.price) : "3-way") + "</small></span>";
      if (upcomingOnly(g)) { col1 = ""; col2 = ""; }
    }
    var metaBar = '<div class="sc-meta-line">' + (sc.league_code ? '<span class="sc-lg-pill">' + (gameSoccerLogo(g) || soccerBall()) + esc(sc.league_code) + "</span>" : "") + (sc.venue ? "<span>" + esc(sc.venue) + "</span>" : "") + (sc.broadcast ? "<span>· " + esc(sc.broadcast) + "</span>" : "") + "</div>";
    return '<article class="row sc-row' + (open ? " open" : "") + (live ? " live" : "") + (!open && gamesCompare(g) ? " gc-card" : "") + '" data-game="' + esc(id) + '">' + metaBar + '<button class="row-main" type="button" data-act="toggle" data-id="' + esc(id) + '" aria-expanded="' + open + '"><span class="row-time"><b>' + esc(time) + "</b>" + (sc.league_code ? esc(sc.league_code) : rowLeague(g)) + '</span><span class="row-teams">' +
      [g.away, g.home].map(function (t) {
        return "<span>" + teamLink(g.sport, t.abbr, clubCrest(t, false) + '<span class="sc-tname"><b>' + esc(t.short_name || t.name || t.abbr) + "</b>" + (t.record ? '<span class="sc-rec">' + (t.rank ? "#" + t.rank + " · " : "") + esc(t.record) + "</span>" : "") + "</span>", "row-team") + "</span>";
      }).join("") + "</span>" + col1 + col2 + "</button>" +
      (open ? gameDetail(g, ended, live) : "") +
      (open ? "" : safely("Russdex vs books", function () { return gamesCompare(g); })) + (open ? "" : gcStar(g, "Save fixture")) + (open ? "" : safely("Preview", function () { return soccerPreviewStrip(g); })) + "</article>";
  }
  function soccerPreviewStrip(g) {
    var p = g.proj || {}, ml = (g.markets || []).filter(function (m) { return m.market === "moneyline"; })[0];
    var pa = num(p.away_win_prob) ? p.away_win_prob : (num(p.home_win_prob) && num(p.draw_prob) ? Math.max(0, 1 - p.home_win_prob - p.draw_prob) : null);
    var pd = num(p.draw_prob) ? p.draw_prob : null;
    var pb = num(p.home_win_prob) ? p.home_win_prob : null;
    var bar = "";
    if (pa != null && pd != null && pb != null) {
      var cons = (ml && ml.consensus) || {};
      var bestMap = {};
      ((ml && ml.best) || []).forEach(function (b) { bestMap[b.side] = b; });
      var oddsLine = [
        bestMap[g.away.abbr] ? esc(g.away.abbr) + " " + american(bestMap[g.away.abbr].price) : "",
        bestMap.DRAW ? "Draw " + american(bestMap.DRAW.price) : "",
        bestMap[g.home.abbr] ? esc(g.home.abbr) + " " + american(bestMap[g.home.abbr].price) : ""
      ].filter(Boolean).join(" · ");
      bar = '<div class="sc-prob-bar">' +
        '<div class="sc-prob-labels">' +
          '<span><b>' + esc(g.away.abbr) + "</b> " + pct(pa, 0) + "</span>" +
          '<span class="muted">Draw ' + pct(pd, 0) + (num(cons.fair_prob_draw) ? " (Books " + pct(cons.fair_prob_draw, 0) + ")" : "") + "</span>" +
          "<span>" + pct(pb, 0) + " <b>" + esc(g.home.abbr) + "</b></span>" +
        "</div>" +
        '<div class="sc-prob-track">' +
          '<span class="sc-prob-away" style="width:' + (pa * 100).toFixed(1) + '%"></span>' +
          '<span class="sc-prob-draw" style="width:' + (pd * 100).toFixed(1) + '%"></span>' +
          '<span class="sc-prob-home" style="width:' + (pb * 100).toFixed(1) + '%"></span>' +
        "</div>" +
              "</div>";
    }
    if (bar && gamesCompare(g)) bar = "";
    if (!bar && gamesCompare(g)) return "";
    return '<div class="preview' + (bar ? "" : " slim gc-star-only") + '" style="--sport:' + sportStyle("soccer")[1] + '"><div class="preview-top">' + bar +
      (gamesCompare(g) ? "" : '<button type="button" class="pin" data-act="save" data-id="' + esc(gameKey(g)) + '" aria-pressed="' + (!!state.saved[gameKey(g)]) + '" aria-label="Save fixture">' + (state.saved[gameKey(g)] ? "★" : "☆") + "</button>") + "</div></div>";
  }
  function soccerLeagueStrip(list, active, actName) {
    var counts = {};
    list.forEach(function (g) {
      var lc = (g.soccer && g.soccer.league_code) || g.league_code || "";
      if (lc) counts[lc] = (counts[lc] || 0) + 1;
    });
    var order = ["EPL", "La Liga", "Serie A", "Bundesliga", "Ligue 1", "UCL", "MLS"];
    var present = order.filter(function (k) { return counts[k]; });
    Object.keys(counts).forEach(function (k) { if (present.indexOf(k) === -1) present.push(k); });
    if (!present.length) return "";
    var items = [["All Leagues (" + list.length + ")", 'data-act="' + actName + '" data-league="all"', active === "all"]].concat(
      present.map(function (lc) { return [soccerLeagueLogo(lc) + esc(lc) + " (" + counts[lc] + ")", 'data-act="' + actName + '" data-league="' + esc(lc) + '"', active === lc]; })
    );
    return '<div class="sc-league-strip">' + pills(items) + "</div>";
  }
  function ufcBoardRow(g) {
    var id = gameKey(g), open = !!state.open[id], ended = isFinal(g), live = !ended && started(g), n = numbers(g), u = g.ufc || {};
    var time = ended ? (g.result && g.result.round ? "R" + g.result.round + (g.result.clock ? " " + g.result.clock : "") : "Final") : live ? "Live" : when(g);
    var ml = (g.markets || []).filter(function (m) { return m.market === "moneyline"; })[0];
    var bestA = ml && ml.best && ml.best[0], bestB = ml && ml.best && ml.best[1];
    var favSide = num(n.win) ? (n.win >= 0.5 ? g.home : g.away) : null, favP = num(n.win) ? Math.max(n.win, 1 - n.win) : null;
    var col1, col2;
    if (ended) {
      var winner = g.result.home_score > g.result.away_score ? g.home : g.result.away_score > g.result.home_score ? g.away : null;
      col1 = '<span class="cell"><b>' + esc(winner ? winner.abbr : "Draw") + "</b><b>" + esc(winner ? "Won" : "NC") + "</b></span>";
      var x = gradeGame(g), by = {}; x.rows.forEach(function (r) { by[r.k] = r; });
      col2 = '<span class="cell marks">' + mark(by.total) + mark(by.win) + "</span>";
    } else {
      col1 = '<span class="cell model-main ufc-cell"><b>' + (favSide ? pct(favP, 0) : "—") + "</b><small>" + (favSide ? esc(favSide.abbr) : "") + (num(n.total) ? " · " + fixed(n.total, 1) + "r" : "") + "</small></span>";
      var favMl = bestA && bestB && num(bestA.price) && num(bestB.price) ? (bestB.price < bestA.price ? [g.home.abbr, american(bestB.price)] : [g.away.abbr, american(bestA.price)]) : null;
      col2 = '<span class="cell us ufc-cell"><b>' + (favMl ? esc(favMl[1]) : "TBD") + "</b><small>" + (favMl ? esc(favMl[0]) : u.scheduled_rounds ? u.scheduled_rounds + " Rnd" : "—") + "</small></span>";
      if (upcomingOnly(g)) { col1 = ""; col2 = ""; }
    }
    var metaBar = '<div class="ufc-meta-line">' + (u.card_segment ? '<span class="ufc-seg">' + esc(u.card_segment) + "</span>" : "") + (u.weight_class ? "<span>" + esc(u.weight_class) + "</span>" : "") + (u.event_name ? "<span>· " + esc(u.event_name) + "</span>" : "") + "</div>";
    return '<article class="row ufc-row' + (open ? " open" : "") + (live ? " live" : "") + '" data-game="' + esc(id) + '">' + metaBar + '<button class="row-main" type="button" data-act="toggle" data-id="' + esc(id) + '" aria-expanded="' + open + '"><span class="row-time"><b>' + esc(time) + "</b>" + rowLeague(g) + "</span>" +
      '<span class="row-teams">' + [g.away, g.home].map(function (t) {
        return "<span>" + teamLink(g.sport, t.abbr, fighterAvatar(t, false) + '<span class="ufc-fname"><b>' + esc(t.name || t.abbr) + "</b>" + (t.record ? '<span class="ufc-rec">' + esc(t.record) + "</span>" : "") + "</span>", "row-team") + "</span>";
      }).join("") + "</span>" + col1 + col2 + "</button>" +
      (open ? gameDetail(g, ended, live) : "") +
      (open ? "" : safely("Russdex vs books", function () { return gamesCompare(g); })) + (open ? "" : safely("Preview", function () { return ufcPreviewStrip(g); })) + "</article>";
  }
  function ufcPreviewStrip(g) {
    if (!upcomingOnly(g)) return "";
    var n = numbers(g), saved = !!state.saved[gameKey(g)], pa = num(n.win) ? (1 - n.win) * 100 : 50, pb = num(n.win) ? n.win * 100 : 50;
    var mktPos = num(n.mwin) ? (1 - n.mwin) * 100 : null;
    var bar = num(n.win) ? '<div class="ufc-prob-bar"><div class="ufc-prob-labels"><span><b>' + esc(g.away.abbr) + "</b> " + pct(1 - n.win, 0) + "</span><span class=\"muted\">Russdex win prob" + (num(n.mwin) ? " · Books " + esc(g.home.abbr) + " " + pct(n.mwin, 0) : "") + "</span><span>" + pct(n.win, 0) + " <b>" + esc(g.home.abbr) + '</b></span></div><div class="ufc-prob-track"><span class="ufc-prob-away" style="width:' + pa.toFixed(1) + '%"></span><span class="ufc-prob-home" style="width:' + pb.toFixed(1) + '%"></span>' + (mktPos != null ? '<span class="ufc-prob-mkt" style="left:' + mktPos.toFixed(1) + '%" title="Sportsbook fair prob"></span>' : "") + "</div></div>" : "";
    var note = (g.drivers || [])[0] || "";
    return '<div class="preview" style="--sport:' + sportStyle("ufc")[1] + '"><div class="preview-top">' + bar +
      '<button type="button" class="pin" data-act="save" data-id="' + esc(gameKey(g)) + '" aria-pressed="' + saved + '" aria-label="' + (saved ? "Remove from watchlist: " : "Add to watchlist: ") + esc(matchupName(g)) + '">' + (saved ? "★" : "☆") + "</button></div>" +
      "</div>";
  }
  function board(title, list, kind) {
    if (list.length && list.every(function (g) { return isUfc(g.sport); })) list = list.slice().sort(function (a, b) { return ((a.ufc || {}).card_order ?? 99) - ((b.ufc || {}).card_order ?? 99); });
    var allUfc = list.length && list.every(function (g) { return isUfc(g.sport); });
    var heads = allUfc ? ({ Upcoming: ["Russdex", "Odds"], Live: ["Bout", "Odds"], Final: ["Winner", '<span class="three"><i>Rnd</i><i>Win</i></span>'] }[kind]) : ({ Upcoming: ["Russdex", "Market"], Live: ["Score", "Line"], Final: ["Score", '<span class="three"><i>Spr</i><i>Tot</i><i>Win</i></span>'] }[kind]);
    return '<section class="board">' + (title ? "<h2>" + title + "</h2>" : "") + (kind === "Final" ? finalsSummary(list) : "") + '<div class="sheet">' + (kind === "Upcoming" ? "" : '<div class="row-head" aria-hidden="true"><span></span><span></span><span>' + heads[0] + "</span><span>" + heads[1] + "</span></div>") + list.map(boardRow).join("") + "</div></section>";
  }
  // A long college list opens on the ranked teams, with the rest one tap away.
  function longBoard(title, list, kind) {
    if (list.length <= 30 || !COLLEGE[list[0].sport]) return board(title, list, kind);
    var ranked = list.filter(function (g) { return g.away.rank || g.home.rank; }), id = "long" + kind + title, all = !!state.open[id], some = ranked.length >= 3 ? ranked : list.slice(0, 20);
    return board(title + (all || some !== ranked ? "" : ": top 25 teams"), all ? list : some, kind) + '<p class="more-games"><button class="btn" type="button" data-act="open" data-id="' + esc(id) + '">' + (all ? "Show fewer" : "Show all " + list.length + " games") + "</button></p>";
  }
  function pilotName(k) { return ({nba_injury_split:"Player offense / defense",nhl_skaters:"Skater availability",mlb_batting_order:"Posted batting orders",soccer_confirmed_xi:"Confirmed starting XI"})[k]||k; }
  function pilotCard(g) {
    var p=g.live_pilot;if(!p||!p.baseline||!p.forecast)return "";
    var b=p.baseline,a=p.forecast;
    var rows=[["Home margin","margin_home",1],["Total","total",1],["Home win chance","home_win_prob",100]];
    if(g.sport==="soccer")rows.push(["Draw chance","draw_prob",100],["Away win chance","away_win_prob",100]);
    var result=rows.filter(function(r){return num(b[r[1]])&&num(a[r[1]]);}).map(function(r){
      return '<tr><th scope="row">'+r[0]+'</th><td>'+fixed(b[r[1]]*r[2],r[2]===100?1:2)+(r[2]===100?"%":"")+'</td><td>'+fixed(a[r[1]]*r[2],r[2]===100?1:2)+(r[2]===100?"%":"")+'</td></tr>';
    }).join("");
    return '<details class="card"><summary><b>Live evidence adjustment</b> · '+esc(pilotName(p.factor))+'</summary><div class="md-news-body"><p class="section-note">'+fixed(p.weight*100,0)+'% of the tested correction, applied before recalculating the forecast.</p>'+
      '<div class="table-scroll"><table class="data"><thead><tr><th>Forecast</th><th>Before</th><th>Updated</th></tr></thead><tbody>'+result+'</tbody></table></div>'+
      '<p class="muted small">Source: '+esc(p.source||"Verified data")+'. Checked '+esc(clock(p.checked_at))+'. This is a monitored pilot, not proven accuracy.</p></div></details>';
  }
  function pilotResults(sport) {
    var f=state.data.forecast_pilot_results;if(!f||!f.factors)return "";
    var rows=Object.keys(f.factors).filter(function(k){return sport==="all"||f.factors[k].sport===sport;});
    if(!rows.length)return "";
    function metrics(m){return [["margin","Spread MAE"],["total","Total MAE"],["win","Win Brier"]].map(function(x){
      var v=(m||{})[x[0]]||{};return '<tr><th scope="row">'+x[1]+'</th><td>'+fixed(v.baseline,x[0]==="win"?4:2)+'</td><td>'+fixed(v.pilot,x[0]==="win"?4:2)+'</td></tr>';
    }).join("");}
    return '<section class="card"><h2>Live model adjustments</h2><p class="section-note">Same games, with and without the adjustment. Lower error is better.</p>'+
      rows.map(function(k){var r=f.factors[k],m=(r.metrics||{})[r.primary]||{};return '<details class="md-news"><summary><span><b>'+esc(sportLabel(r.sport)+" · "+pilotName(k))+'</b><small>'+esc(r.status==="rolled_back"?"Rolled back":"Active pilot")+' · '+fixed(r.weight*100,0)+'% weight · '+r.graded+' graded / '+r.pending+' pending</small></span></summary><div class="md-news-body">'+
        '<div class="table-scroll"><table class="data"><thead><tr><th>Error</th><th>Original</th><th>Pilot</th></tr></thead><tbody>'+metrics(r.metrics)+'</tbody></table></div>'+
        '<p class="muted small">Source: '+esc(r.source)+'. '+r.days+' dates graded.'+(r.rollback?" Disabled after "+r.rollback.graded+" graded games; requires review.":"")+'</p></div></details>';}).join("")+
      '<p class="muted small">A pilot can be rolled back after at least '+f.minimum_games+' graded games over '+f.minimum_days+' dates when error materially worsens with consistent paired evidence. Small samples do not prove improvement.</p></section>';
  }
  function soccerResearchName(k) { return ({ridge2:"Team ratings",fpl_attack:"Player attack availability",confirmed_xi_attack:"Confirmed XI attack"})[k]||k; }
  function soccerChallengerResults(sport) {
    var f=state.data.soccer_challenger_results;if(!f||["all","soccer"].indexOf(sport)<0)return "";
    var rows=Object.keys(f.variants||{});
    return '<section class="card"><h2>Soccer research results</h2><p class="section-note">Same first saved pregame forecasts. Lower probability error is better.</p>'+
      rows.map(function(k){var r=f.variants[k],p=r.probability_error||{},t=r.total_error||{},m=r.margin_error||{},b=r.market_paired||{};
        return '<details class="card"><summary><b>'+esc(soccerResearchName(k))+'</b> · '+r.graded+' graded · '+r.pending+' pending</summary>'+
          (r.graded?'<div class="table-scroll"><table class="data"><thead><tr><th>Average error</th><th>Russdex</th><th>Test</th></tr></thead><tbody>'+
            [["Win / draw / loss",p,4],["Total goals",t,2],["Goal difference",m,2]].map(function(x){return '<tr><th scope="row">'+x[0]+'</th><td>'+fixed(x[1].baseline,x[2])+'</td><td>'+fixed(x[1].test,x[2])+'</td></tr>';}).join("")+'</tbody></table></div>':'<p class="muted small">Waiting for completed test matches.</p>')+
            (b.n?'<p class="muted small">Same '+b.n+' matches with 3-way market odds: Russdex '+fixed(b.baseline,4)+' · Test '+fixed(b.test,4)+' · Market '+fixed(b.market,4)+'.</p>':'')+
            '<p class="muted small">'+r.changed+' forecasts changed · probability error is half the three-outcome Brier score (0 is perfect).</p></details>';
      }).join("")+'<p class="muted small">Research only. No automatic promotion; small samples can mislead.</p></section>';
  }
  function soccerResearchCard(g) {
    var r=g.soccer_research;if(!r)return "";
    var a=r.availability||{}, l=r.lineup||{}, v=r.variants||{}, p=(g.live_pilot||{}).baseline||g.proj||{}, age=(Date.now()-Date.parse(r.checked_at))/6e4;
    if(!isFinite(age)||age< -1||age>90)return '<p class="muted small">Player news here is out of date.</p>';
    var players=a.players||[], rows=Object.keys(v), label=a.status==="checked"?players.length+" availability reports":"Availability not verified";
    return '<details class="card"><summary><b>Player news and lineups</b> · '+esc(label)+'</summary><p class="muted small">Checked '+esc(clock(r.checked_at))+(g.live_pilot?' · The tests below are comparisons.':' · The tests below don’t change our number.')+'</p>'+
      '<p>'+esc(a.detail||"No injury list for this match.")+'</p>'+
      (a.status==="checked"?'<p><a href="https://fantasy.premierleague.com/" target="_blank" rel="noopener noreferrer">Official Fantasy Premier League</a></p>':'')+
      (players.length?'<ul class="md-news-items">'+players.map(function(x){return '<li><b>'+esc((g[x.side]||{}).abbr||"")+" · "+esc(x.name)+'</b> — '+esc(x.status)+(num(x.chance)?" · "+x.chance+"% next-round chance":"")+
        '<br><span class="muted small">'+esc(x.position||"")+(num(x.season_minutes)?" · "+x.season_minutes+" season min":"")+(num(x.recent_minutes)?" · "+x.recent_minutes+" min/game recently":"")+(x.impact_note?" · "+esc(x.impact_note):"")+'</span></li>';}).join("")+'</ul>':'')+
      '<p><b>Starting XIs</b> · '+esc(l.status==="confirmed"?"Confirmed by PitchAPI":l.status==="partial_or_unconfirmed"?"Partial or unconfirmed":l.detail||"Not verified")+'</p>'+
      ["home","away"].map(function(side){var x=l[side], c=x&&x.continuity;return x?'<details><summary>'+esc((g[side]||{}).name||side)+' · '+(x.confirmed?"Confirmed":"Unconfirmed")+(c?' · '+c.retained+'/11 starters retained':"")+'</summary><p>'+esc(x.players.join(", "))+'</p>'+(c?'<p class="muted small">Compared with '+esc(c.prior_date)+'. New to XI: '+esc(c.new_to_xi.join(", ")||"None")+'. Not in XI: '+esc(c.not_in_xi.join(", ")||"None")+'. Selection changes are not proof of injury.</p>':"")+'</details>':"";}).join("")+
      (rows.length?'<div class="table-scroll"><table class="data"><thead><tr><th>Forecast</th><th>Home</th><th>Draw</th><th>Away</th><th>Total</th></tr></thead><tbody>'+
        [["Russdex",p]].concat(rows.map(function(k){return [soccerResearchName(k),v[k]];})).map(function(x){var q=x[1];return '<tr><th scope="row">'+esc(x[0])+'</th>'+["home_win_prob","draw_prob","away_win_prob"].map(function(k){return '<td>'+fixed(q[k]*100,1)+'%</td>';}).join("")+'<td>'+fixed(q.home_score+q.away_score,2)+'</td></tr>';}).join("")+'</tbody></table></div>':'')+
      (l.impact_detail?'<p class="muted small">'+esc(l.impact_detail)+'</p>':'')+
      (r.confirmed_xi_attack?'<p class="muted small">The lineup test uses how often each man starts and the chances he creates.</p>':'')+
      (r.rating_note?'<p class="muted small">'+esc(r.rating_note)+'</p>':'')+
      '<p class="muted small">The test numbers here only cover attackers. Our main number also counts missing defenders and midfielders.</p></details>';
  }
  function footballResearchName(k) { return {weather:"Weather",matchup:"Passing / rushing matchup",combined:"Combined"}[k] || k; }
  function footballChallengerResults(sport) {
    var f=state.data.football_challenger_results;if(!f||["all","nfl","ncaaf"].indexOf(sport)<0)return "";
    var rows=[];Object.keys(f.sports||{}).filter(function(s){return sport==="all"||sport===s;}).forEach(function(s){
      Object.keys(f.sports[s]).forEach(function(k){Object.keys(f.sports[s][k]).forEach(function(m){rows.push([s,k,m,f.sports[s][k][m]]);});});
    });
    return '<section class="card"><h2>Football challenger results</h2><p class="section-note">Same first saved pregame forecast and same games for each comparison. Lower average miss is better.</p>'+(rows.length?'<div class="table-scroll"><table class="data"><thead><tr><th>Test</th><th>Graded / pending</th><th>Russdex</th><th>Test</th><th>Books</th></tr></thead><tbody>'+rows.map(function(x){var r=x[3];return '<tr><th scope="row">'+esc(sportLabel(x[0])+" · "+footballResearchName(x[1]))+'<small>'+ (x[2]==="margin"?"Spread":"Total")+' · '+r.active+' changed</small></th><td>'+r.graded+' / '+r.pending+'</td><td>'+fixed(r.baseline,2)+'</td><td>'+fixed(r.challenger,2)+'</td><td>'+fixed(r.market,2)+'</td></tr>';}).join("")+'</tbody></table></div>':'<p class="muted small">Waiting for eligible pregame forecasts.</p>')+'<p class="muted small">Research only. No automatic promotion; a small sample is not proof.</p></section>';
  }
  function nbaResearchName(k) { return {pace:"Lineup pace",scoring:"Lineup scoring",travel:"Travel fatigue",player_split_lineup:"Player offense / defense (rotation)",player_split_injuries:"Player offense / defense (injuries)",combined:"Combined"}[k] || k; }
  function nbaChallengerResults(sport) {
    var f=state.data.nba_challenger_results;if(!f||["all","nba"].indexOf(sport)<0)return "";
    var rows=[];Object.keys(f.variants||{}).forEach(function(k){Object.keys(f.variants[k]).forEach(function(m){rows.push([k,m,f.variants[k][m]]);});});
    return '<section class="card"><h2>NBA challenger results</h2><p class="section-note">Each challenger is compared with our first saved pregame forecast and the market on the same games. Lower error is better.</p>'+(rows.length?'<div class="table-scroll"><table class="data"><thead><tr><th>Test</th><th>Graded / pending</th><th>Model</th><th>Test</th><th>Books</th></tr></thead><tbody>'+rows.map(function(x){var r=x[2];return '<tr><th scope="row">'+esc(nbaResearchName(x[0]))+'<small>'+(x[1]==="margin"?"Spread":"Total")+' · '+r.active+' changed</small></th><td>'+r.graded+' / '+r.pending+'</td><td>'+fixed(r.baseline,2)+'</td><td>'+fixed(r.challenger,2)+'</td><td>'+fixed(r.market,2)+'</td></tr>';}).join("")+'</tbody></table></div>':'<p class="muted small">Waiting for first eligible games.</p>')+'<p class="muted small">No automatic promotion. Small samples can mislead.</p></section>';
  }
  function iceDiamondName(k) {
    return ({nhl_goalies:"NHL · Confirmed goalies (older test)",nhl_expected_goalies:"NHL · Without starter confirmations",nhl_special_teams:"NHL · Power-play opportunities",nhl_skaters:"NHL · Skater availability",nhl_recent_form:"NHL · Recent 5-on-5 form",mlb_lineups:"MLB · Batting order (older test)",mlb_confirmed_order:"MLB · Posted batting order",mlb_bullpen:"MLB · Bullpen workload"})[k]||k;
  }
  function iceDiamondChallengerResults(sport) {
    var f=state.data.ice_diamond_challenger_results;if(!f||["all","nhl","mlb"].indexOf(sport)<0)return "";
    var rows=[];Object.keys(f.variants||{}).forEach(function(k){if(sport!=="all"&&k.indexOf(sport+"_")!==0)return;Object.keys(f.variants[k]).forEach(function(m){rows.push([k,m,f.variants[k][m]]);});});
    return '<section class="card"><h2>NHL / MLB challenger results</h2><p class="section-note">Each challenger is compared with our first saved pregame forecast and the market on the same games. Lower error is better.</p>'+(rows.length?'<div class="table-scroll"><table class="data"><thead><tr><th>Test</th><th>Graded / pending</th><th>Model</th><th>Test</th><th>Books</th></tr></thead><tbody>'+rows.map(function(x){var r=x[2];return '<tr><th scope="row">'+esc(iceDiamondName(x[0]))+'<small>'+(x[1]==="margin"?"Spread":"Total")+' · '+r.active+' changed</small></th><td>'+r.graded+' / '+r.pending+'</td><td>'+fixed(r.baseline,2)+'</td><td>'+fixed(r.challenger,2)+'</td><td>'+fixed(r.market,2)+'</td></tr>';}).join("")+'</tbody></table></div>':'<p class="muted small">Waiting for first eligible games.</p>')+'<p class="muted small">No automatic promotion. Small samples can mislead.</p></section>';
  }
  function weightMetricName(k){return ({margin:"Spread",total:"Total",win:"Winner",park_total:"MLB park correction",qb_margin:"QB availability effect"})[k]||k;}
  function weightResearchResults(sport) {
    var f=state.data.weight_challenger_results||{}, hist=state.data.nfl_weight_audit, park=state.data.mlb_park_audit, ss=f.sports||{};
    if(["all","nfl","nba","nhl","mlb"].indexOf(sport)<0||(!Object.keys(ss).length&&!hist&&!park))return "";
    var rows=[];
    Object.keys(ss).forEach(function(s){if(sport!=="all"&&sport!==s)return;Object.keys(ss[s]).forEach(function(m){rows.push([s,m,ss[s][m]]);});});
    function fmt(m,v){return fixed(v,m==="win"?4:2);}
    var history="";
    if(hist&&(sport==="all"||sport==="nfl")){
      var q=hist.qb_margin_2026&&hist.qb_margin_2026.results;
      if(q)history='<p class="muted small">NFL 2026 QB-rating replay · '+q.n+' games · Current '+fixed(q.scores.incumbent,2)+' pts average margin error · 65% detailed '+fixed(q.scores.a_65,2)+' · books '+fixed(q.scores.market,2)+'. Frozen 2025 QB values, no live injuries. Retrospective, not proof.</p>';
    }
    if(park&&(sport==="all"||sport==="mlb")){var seasons=park.seasons||{},n=0,old=0,alt=0;Object.keys(seasons).forEach(function(y){var x=seasons[y].all;if(x&&x.variants){n+=x.n;old+=x.n*x.variants.existing.mae;alt+=x.n*x.variants.park_neutral_training.mae;}});if(n)history+='<p class="muted small">MLB 2024–26 park replay · '+n+' games · Existing '+fixed(old/n,3)+' runs average total error · Park-neutral '+fixed(alt/n,3)+'. Elo-only, historical sensitivity.</p>';}
    return '<section class="card"><h2>Internal weighting research</h2><p class="section-note">Lower average error is better. Scores use the same saved pregame games; winner uses probability error. No auto-promotion.</p>'+history+(rows.length?'<div class="table-scroll"><table class="data"><thead><tr><th>Test</th><th>Current</th><th>65% / context</th><th>Books</th></tr></thead><tbody>'+rows.map(function(row){var m=row[1],z=row[2],v=z.scores||{};return '<tr><th scope="row">'+esc(row[0].toUpperCase()+" "+weightMetricName(m))+'<small>'+z.graded+' graded · '+z.pending+' pending</small></th><td>'+fmt(m,v.incumbent)+'</td><td>'+fmt(m,m==="park_total"?v.park_neutral_elo:m==="qb_margin"?v.qb_passthrough:v.a_65)+'</td><td>'+fmt(m,v.market)+'</td></tr>';}).join("")+'</tbody></table></div><details><summary>All candidate weights</summary><div class="table-scroll"><table class="data"><thead><tr><th>Forecast</th><th>Elo only</th><th>25%</th><th>50%</th><th>80%</th><th>Detailed only</th></tr></thead><tbody>'+rows.filter(function(r){return r[1]!=="park_total"&&r[1]!=="qb_margin";}).map(function(r){var m=r[1],v=r[2].scores||{};return '<tr><th scope="row">'+esc(r[0].toUpperCase()+" "+weightMetricName(m))+'</th>'+["a_0","a_25","a_50","a_80","a_100"].map(function(k){return '<td>'+fmt(m,v[k])+'</td>';}).join("")+'</tr>';}).join("")+'</tbody></table></div></details>':'<p class="muted small">Waiting for eligible pregame forecasts.</p>')+'</section>';
  }
  // Presentation only: compare the Russdex projection shown on this page with the current consensus line.
  // These thresholds never create or change plays.
  var MD_THRESHOLDS = {
    soccer: { total: 0.5, spread: 0.5 }, nhl: { total: 0.5, spread: 0.5 }, mlb: { total: 0.75, spread: 0.75 },
    nfl: { total: 2.5, spread: 2.5 }, nba: { total: 3, spread: 3 }, ncaaf: { total: 3.5, spread: 3.5 },
    ncaab: { total: 4, spread: 3.5 }, ufc: { total: 0.5, spread: 0.5 }
  };
  var MD_PROB_GAP = 0.05;
  function mdExcluded(g) { return ["ncaaf", "ncaab", "soccer", "ufc"].indexOf(g.sport) >= 0; }
  function mdProb(x) { return num(x) && x >= 0 && x <= 1; }
  var DQ_FLAG = "Less certain than usual.";      // the details are in dqBox()
  function mdGameFlags(g) {
    var flags = [], q = g.data_quality_badge;
    if (q && q !== "good") flags.push(q === "missing_odds" ? "Some odds are missing." : DQ_FLAG);
    else if (!q) flags.push("Data quality is unknown.");
    if (g.carried_snapshot) flags.push("This forecast is from an earlier update.");
    // A gap we may have an explanation for is not shown as a strong one.
    if (behindNews(g)) flags.push("The line moved a lot and we may be missing something.");
    else if (!flags.length && ((g.availability_adjustment || {}).replacement_qbs || []).some(function (q) { return q.confirmed === false && (q.others || []).length; })) flags.push("We don’t know which quarterback starts.");
    var age = g.pricedAt ? (Date.now() - g.pricedAt) / 6e4 : snapshotAge();
    if (age == null || age > MAX_PRICE_AGE) flags.push("Prices may be out of date.");
    return flags;
  }
  function mdDiscrepancies(g) {
    if (!g || !g.away || !g.home) return [];
    var p = g.proj || {}, th = MD_THRESHOLDS[g.sport] || { total: 2.5, spread: 2.5 }, out = [];
    var unit = unitOf(g.sport), common = mdGameFlags(g);
    var suspects = (g.suspects || []).concat((g.alerts || []).filter(function (a) { return a && (a.tier === "suspect" || a.tier_displayed === "suspect"); }))
      .concat(signals().filter(function (s) { return s && gameKey(s) === gameKey(g) && s.tier === "suspect"; }));
    var downgraded = (((state.data || {}).meta || {}).drift_status || {}).downgraded_sports || [];

    function amount(v, u) {
      var s = fixed(Math.abs(v), 1);
      return s + " " + (s === "1.0" ? (u === "percentage points" ? "percentage point" : u.replace(/s$/, "")) : u);
    }
    function add(kind, row, threshold, sideKey) {
      var m = marketOf(g, kind), c = m.consensus || {}, mo = m.model || {};
      if (!num(row.gap) || Math.abs(row.gap) + 1e-9 < threshold) return;
      var flags = common.slice();
      suspects.forEach(function (s) {
        if (s && (!s.market || s.market === kind)) {
          var reason = s.quarantine_reason || s.reason;
          var text = "Flagged for review" + (reason ? ": " + brandText(String(reason)).replace(/\bmodel\b/gi, "Russdex").replace(/\b(paper|bankroll|stake)\b/gi, "bet") : "") + ".";
          text = text.replace(/\.\.$/, ".");
          if (flags.indexOf(text) < 0) flags.push(text);
        }
      });
      var books = m.books || [];
      if (m.stale || c.stale || (books.length && books.every(function (b) { return b.stale; }))) flags.push("These odds are out of date.");
      if (sideKey && (kind !== "total" || totalOrderKnown(m))) {
        var a = mo["prob_" + sideKey], b = c["fair_prob_" + sideKey];
        if (mdProb(a) && mdProb(b) && Math.abs(a - b) > MAX_GAP) flags.push(g.news_review ? "Unusually large difference. Review the news check below." : "Unusually large difference. Check for missed news.");
      }
      var w = g.model_weight, weight = w && typeof w === "object" ? w[kind] : w;
      row.market = kind;
      row.flags = flags;
      row.score = Math.abs(row.gap) / threshold;
      row.excluded = mdExcluded(g);
      row.untrusted = row.excluded || !num(weight) || weight <= 0 || downgraded.indexOf(g.sport) >= 0;
      out.push(row);
    }

    var tot = marketOf(g, "total"), tc = tot.consensus || {};
    if (num(p.total) && num(tc.line)) {
      var td = p.total - tc.line, over = td > 0;
      add("total", { gap: td, side: over ? "over" : "under", line: tc.line, team: null,
        title: (over ? "Over " : "Under ") + lineFmt(tc.line), label: "Total",
        ours: fixed(p.total, 1), lineText: lineFmt(tc.line), oursLabel: "Russdex", marketLabel: "Line",
        gapText: amount(td, unit) }, th.total, over ? "a" : "b");
    }

    var sp = marketOf(g, "spread"), sc = sp.consensus || {}, sm = sp.model || {};
    if (num(sc.line)) {
      if (g.sport === "nhl" || g.sport === "mlb") {
        // Puck lines and run lines are usually fixed at 1.5, so compare the chances of covering that line.
        ["a", "b"].forEach(function (k) {
          var a = sm["prob_" + k], b = sc["fair_prob_" + k];
          if (!mdProb(a) || !mdProb(b) || a <= b) return;
          var t = k === "a" ? g.away : g.home, line = k === "a" ? -sc.line : sc.line;
          var name = g.sport === "nhl" ? "Puck line" : "Run line";
          add("spread", { gap: a - b, side: t.abbr, line: line, team: t, title: matchName(g, t) + " " + spreadFmt(line), label: name + " · chance to cover",
            ours: pct(a, 0), lineText: pct(b, 0), oursLabel: "Russdex", marketLabel: "Market",
            gapText: amount((a - b) * 100, "percentage points") }, MD_PROB_GAP, k);
        });
      } else if (num(p.margin_home)) {
        var sd = p.margin_home + sc.line, home = sd > 0, team = home ? g.home : g.away;
        var teamLine = home ? sc.line : -sc.line;
        add("spread", { gap: sd, side: team.abbr, line: teamLine, team: team, title: matchName(g, team) + " " + spreadFmt(teamLine), label: "Spread",
          ours: team.abbr + " " + spreadFmt(Number((home ? -p.margin_home : p.margin_home).toFixed(1))),
          lineText: team.abbr + " " + spreadFmt(teamLine), oursLabel: "Russdex", marketLabel: "Line",
          gapText: amount(sd, unit) }, th.spread, home ? "b" : "a");
      }
    }

    var ml = marketOf(g, "moneyline"), mc = ml.consensus || {}, mm = ml.model || {}, best = null;
    ["a", "draw", "b"].forEach(function (k) {
      if (k === "draw" && !ml.three_way) return;
      var projected = k === "a" ? p.away_win_prob : k === "b" ? p.home_win_prob : p.draw_prob;
      var a = num(projected) ? projected : mm["prob_" + k];
      var b = mc["fair_prob_" + k];
      if (k === "a" && !num(a) && !isSoccer(g.sport) && !isUfc(g.sport) && g.sport !== "nfl" && mdProb(p.home_win_prob)) a = 1 - p.home_win_prob;
      if (k === "a" && !num(b) && !ml.three_way && !isSoccer(g.sport) && mdProb(mc.fair_prob_b)) b = 1 - mc.fair_prob_b;
      if (mdProb(a) && mdProb(b) && a > b && (!best || a - b > best.gap)) best = { k: k, a: a, b: b, gap: a - b };
    });
    if (best) {
      var mt = best.k === "draw" ? null : best.k === "a" ? g.away : g.home;
      add("moneyline", { gap: best.gap, side: mt ? mt.abbr : "DRAW", line: null, team: mt,
        // A moneyline lean is about price, not the likely winner: say Russdex rates this side higher than the market does.
        title: (mt ? matchName(g, mt) : "Draw") + " moneyline", cue: "Russdex rates " + (mt ? "them" : "it") + " higher than the market", label: "Moneyline",
        ours: pct(best.a, 0), lineText: pct(best.b, 0), oursLabel: "Russdex", marketLabel: "Market",
        gapText: amount(best.gap * 100, "percentage points") }, MD_PROB_GAP, best.k);
    }
    return out.map(function (r, i) { r.order = i; return r; }).sort(function (a, b) {
      return (a.flags.length ? 1 : 0) - (b.flags.length ? 1 : 0) || b.score - a.score || a.order - b.order;
    });
  }

  // Gap-size tiers: how many times the sport and market threshold the gap is. Presentation only.
  // Cutoffs 1.15 / 1.35 / 1.55 / 2.0 put a gap of about 1.6x (Hornets moneyline, 8.0 vs 5 points) in the green tier 4.
  var MD_TIER_CUTS = [1.15, 1.35, 1.55, 2];
  var MD_TIER_NAMES = ["Smaller gap", "Modest gap", "Medium gap", "Larger gap", "Largest gap"];
  function mdGapTier(score) {
    var t = 1;
    MD_TIER_CUTS.forEach(function (c) { if (score + 1e-9 >= c) t++; });
    return t;
  }
  function mdGapKey() {
    return '<div class="md-key" role="img" aria-label="Gap size, from smaller gap in muted green to largest gap in bright green. Color shows how big the gap is, not betting strength."><span>Smaller gap</span>' +
      [1, 2, 3, 4, 5].map(function (n) { return '<i class="s' + n + '"></i>'; }).join("") + "<span>Largest gap</span></div>";
  }

  // The review is a separate evidence layer. Search results are never player-status facts.
  function rosterResearchCard(g) {
    var x=g.ice_diamond_inputs||{}, kind=g.sport, body="", title="", sub="";
    var sides=["away","home"];
    if(kind==="mlb"&&x.batting_orders){
      title="Posted batting orders";sub="MLB preview box score · "+(g.live_pilot?"Limited live pilot":"Forecast test only");
      body=sides.map(function(side){
        var r=x.batting_orders[side]||{}, t=(g[side]||{}).abbr||side;
        if(r.status!=="posted")return '<p><b>'+esc(t)+'</b> · '+esc(r.status==="not_posted"?"Order not posted":"Order identity could not be verified")+'</p>';
        return '<details class="md-news"><summary><span><b>'+esc(t)+'</b><small>'+fixed(r.rated,0)+'/9 hitters rated'+(num(r.lineup_ops)?' · '+fixed(r.lineup_ops,3)+' lineup OPS':"")+'</small></span></summary><div class="md-news-body"><ol class="md-news-items">'+(r.players||[]).map(function(p){return '<li>'+esc(p.name)+' · '+(num(p.ops)?fixed(p.ops,3)+" prior OPS":"No reliable rating")+'</li>';}).join("")+'</ol>'+(num(r.team_ops)?'<p>Team baseline OPS: '+fixed(r.team_ops,3)+'</p>':"")+'</div></details>';
      }).join("");
      var trial=(((g.ice_diamond_challenger||{}).variants||{}).mlb_confirmed_order||{}), t=trial.total;
      if(t&&num(t.baseline)&&num(t.challenger))body+='<div class="md-news-estimate"><span>Full batting-order test total</span><b>'+fixed(t.baseline,2)+' → '+fixed(t.challenger,2)+'</b></div>';
      body+='<p class="md-news-note">Posted nine-player orders only. OPS is regressed towards league average. A missing rating is unknown. The full test is a comparison; only the limited live pilot, when eligible, affects the forecast.</p>';
    }else if(kind==="nhl"&&x.skater_coverage){
      var coverage=x.skater_coverage;
      title="Skater availability and usage";sub="Five-on-five numbers from MoneyPuck";
      body=sides.map(function(side){
        var r=coverage[side]||{}, t=(g[side]||{}).abbr||side;
        return '<div><b>'+esc(t)+'</b> · '+(r.reported?fixed(r.rated,0)+' of '+fixed(r.reported,0)+' reported skaters rated':"No eligible reports; not a clean bill of health")+
          '<ul class="md-news-items">'+(r.players||[]).map(function(p){
            return '<li><b>'+esc(p.name)+'</b> · '+esc(p.position||"")+' · '+esc(p.status||"Reported")+
              (num(p.minutes_per_game)?'<small>'+fixed(p.minutes_per_game,1)+' five-on-five min/game · '+fixed(p.games_played,0)+' games</small>':"")+
              (p.coverage==="rated"?'<small>On ice: '+fixed(p.on_xgf60,2)+' xGF/60, '+fixed(p.on_xga60,2)+' xGA/60 · Off ice: '+fixed(p.off_xgf60,2)+' xGF/60, '+fixed(p.off_xga60,2)+' xGA/60</small>':'<small>'+esc(p.coverage==="insufficient_history"?"Insufficient performance history":"No unique player / position match")+'; impact unknown.</small>')+'</li>';
          }).join("")+'</ul></div>';
      }).join("");
      body+='<p class="md-news-note">Our number counts missing skaters by their ice time and points this season. The on-ice rates here are background.</p>';
    }
    if(!title)return "";
    return '<details class="md-news"><summary><span><b>'+title+'</b><small>'+sub+'</small></span></summary><div class="md-news-body">'+body+'</div></details>';
  }
  function mdNewsReview(g, r) {
    var n=g.news_review;
    if(!n||[1,2,3,4,5,6].indexOf(n.version)<0||!Array.isArray(n.markets)||n.markets.indexOf(r.market)<0)return "";
    var at=Date.parse(n.checked_at), age=(Date.now()-at)/6e4,
        fresh=n.fresh&&isFinite(age)&&age>=-1&&age<=90;
    var reports=Array.isArray(n.reports)?n.reports:[], ev=n.evidence||{}, a=ev.availability||{},
        changes=a.changes||{}, weather=ev.weather||{}, metric=r.market==="moneyline"?"home_win_prob":r.market==="spread"?"margin_home":"total",
        adjusted=changes[metric], test=(weather.test||{})[metric==="margin_home"?"margin":metric];
    var label=n.status==="unavailable"?"Search unavailable":n.status==="queued"?"Search queued":
        !fresh?"News check out of date":reports.length?reports.length+" headline"+(reports.length===1?"":"s"):"No matching headlines";
    var id="md-news:"+gameKey(g)+":"+r.market, facts="", top="";
    var movement=(n.movement||{})[r.market];
    if(movement&&num(movement.opening)&&num(movement.current)&&num(movement.delta)){
      var ml=r.market==="moneyline", side=movement.side==="a"?(g.away||{}).abbr:movement.side==="b"?(g.home||{}).abbr:"Draw";
      var from=ml?pct(movement.opening,1):r.market==="spread"?spreadFmt(movement.opening):fixed(movement.opening,1);
      var to=ml?pct(movement.current,1):r.market==="spread"?spreadFmt(movement.current):fixed(movement.current,1);
      top="The line moved a lot";
      facts+='<p><b>The line moved a lot</b> · '+(ml?esc(side||"")+' fair win chance (first observed)':r.market==="spread"?"Home spread (opening → current)":"Total (opening → current)")+' '+esc(from)+' → '+esc(to)+'. '+(movement.observed_at?'First seen '+esc(formatET(movement.observed_at))+'. ':"")+'We haven’t confirmed why. News or heavy betting can both do it.</p>';
    }
    if(adjusted&&num(adjusted.delta)&&Math.abs(adjusted.delta)>=.005&&num(adjusted.before)&&num(adjusted.current)){
      var format=metric==="home_win_prob"?function(v){return pct(v,1);}:function(v){return fixed(v,1);};
      facts+='<p><b>What injuries changed.</b> '+(metric==="home_win_prob"?"Home win chance: ":metric==="margin_home"?"Projected home margin: ":"Projected total: ")+esc(format(adjusted.before))+' → '+esc(format(adjusted.current))+'.</p>';
      top="Injuries already counted in our number";
      if(a.forecast_captured_at) facts+='<p class="md-news-note">Our number was last updated '+esc(formatET(a.forecast_captured_at))+'</p>';
    }
    var investigation=(n.investigation||{})[r.market];
    if(investigation){
      var ib=investigation, ml=r.market==="moneyline", fmtBook=function(v){return ml?fixed(v,1)+"%":r.market==="spread"?spreadFmt(v):fixed(v,1);};
      if(num(ib.remaining_gap))facts+='<div class="md-news-estimate"><span>How far we still are from the books</span><b>'+fixed(ib.remaining_gap,1)+' '+esc(ib.gap_units||"")+'</b>'+(num(ib.before_gap)?'<small>Before injuries: '+fixed(ib.before_gap,1)+' '+esc(ib.gap_units||"")+'</small>':"")+'</div>';
      if(ib.book_count>0)facts+='<details class="md-news"><summary><span><b>Each book’s line</b><small>'+esc(ib.book_count)+' current book'+(ib.book_count===1?"":"s")+(num(ib.range)&&ib.range===0?" agree":"")+'</small></span></summary><div class="md-news-body"><ul class="md-news-items">'+(ib.books||[]).map(function(b){return '<li>'+esc(b.name)+' · '+esc(fmtBook(b.value))+'</li>';}).join("")+(ib.market_notes||[]).map(function(x){return '<li>'+esc(x)+'</li>';}).join("")+'</ul>'+((ib.timing_clues||[]).length?'<b>Possible related reports</b><ul class="md-news-items">'+ib.timing_clues.map(function(x){return '<li>'+esc(x)+'</li>';}).join("")+'</ul>':"")+'<p class="md-news-note">Book order and report timing are clues, not proof of why traders moved the line.</p></div></details>';
    }
    facts+=rosterResearchCard(g);
    var live=ev.live_player_inputs||{}, lteams=live.teams||{};
    if(Object.keys(lteams).length){
      var rows=Object.keys(lteams).map(function(team){
        var x=lteams[team], link=typeof x.source_url==="string"&&/^https:\/\//i.test(x.source_url)?' · <a href="'+esc(x.source_url)+'" target="_blank" rel="noopener noreferrer">Report</a>':"";
        if(live.kind==="goalies"){
          var title=x.name==="league_avg"?"Not known yet, so an average goalie":x.name;
          return '<li><b>'+esc(team+" · "+title)+'</b><small>'+esc(x.status==="confirmed"?"Confirmed starter, counted in our number":x.status==="expected"?"Expected, not confirmed":"Starter uncertain")+' · '+esc(x.source||"MoneyPuck")+link+'</small>'+
            (num(x.gsax60)?'<small>'+fixed(x.gsax60,2)+' goals saved above expected per 60 minutes</small>':"")+
            (x.prior_name&&x.prior_name!==x.name?'<small>We first expected '+esc(x.prior_name)+' → '+esc(x.name)+(num(x.opponent_raw_goals_delta)?' · that moves the other team’s goals by '+fixed(x.opponent_raw_goals_delta,2)+' goals':"")+'</small>':"")+
            (x.reported_at?'<small>Report time: '+esc(formatET(x.reported_at))+'</small>':"")+
            (x.confirmation_issue?'<small>'+esc((x.reported_name||"")+" · "+x.confirmation_issue)+'</small>':"")+'</li>';
        }
        if(live.kind==="pitchers")return '<li><b>'+esc(team+" · "+(x.pitcher==="TBD"?"Starter unavailable":x.pitcher||"Starter unavailable"))+'</b><small>Probable starter'+(num(x.fip)?' · '+fixed(x.fip,2)+' FIP':"")+'</small></li>';
        var q=x.qb, playerRows=(x.players||[]).map(function(p){
          var method=p.source==="lineup_model"?"":p.source==="unmatched_lineup_history"?"":p.source==="fallback_flat"?"an average for his position":p.source||"";
          return '<small>'+esc(p.player+(p.position?" ("+p.position+")":"")+" · "+(p.status||"Reported"))+' · '+(num(p.component_points)?fixed(p.component_points,2)+' points':(p.source==="unmatched_lineup_history"?'hasn\'t played enough to size':/^available$/i.test(p.status||"")?'playing':'already in our rating, or too small to matter'))+(method?' · '+esc(method):"")+'</small>';
        }).join("");
        return '<li><b>'+esc(team)+'</b>'+(q?'<small>Quarterback: '+esc(q.reference_qb||"Unidentified")+' · '+esc(q.source||"past games and injury reports")+'</small>'+(num(q.expected_rating_points)?'<small>Worth '+fixed(q.expected_rating_points,2)+' points against an average quarterback</small>':"")+(q.market_listing_lead?'<small>Sportsbook lists '+esc(q.market_listing_lead)+' as the starter. We wait for a report before switching.</small>':""):"")+playerRows+'</li>';
      }).join("");
      facts+='<details class="md-news"><summary><span><b>Players counted in our number</b><small>'+(live.kind==="goalies"?"Goalies":live.kind==="pitchers"?"Starting pitchers":"Points each absence costs his team")+'</small></span></summary><div class="md-news-body"><ul class="md-news-items">'+rows+'</ul><p class="md-news-note">These don’t simply add up to our final number. A player who has been out a while is already part of his team’s rating.</p></div></details>';
    }
    (a.replacement_qbs||[]).forEach(function(q){
      var link=typeof q.url==="string"&&/^https:\/\//i.test(q.url)?'<a href="'+esc(q.url)+'" target="_blank" rel="noopener noreferrer">Source</a>':'Source';
facts+='<p><b>'+esc(q.name)+'</b> '+(q.confirmed===false?'should start':'starts')+' for '+esc(q.team)+' in place of '+esc(q.replaces)+(q.confirmed===false?', but that isn\'t confirmed':'')+'. '+(num(q.career_attempts)?'He has thrown '+q.career_attempts+' college passes, and our number counts how well. ':'')+link+'</p>';
    });
    var rotation=(g.availability_adjustment&&g.availability_adjustment.players||[]).filter(function(p){return p.replacement;});
    if(rotation.length)facts+='<details class="md-news"><summary><span><b>Replacement minutes</b><small>Who picks up his minutes, from the last five games</small></span></summary><div class="md-news-body"><ul class="md-news-items">'+rotation.map(function(p){
      var v=p.replacement;
      return '<li><b>'+esc(p.player)+'</b><small>'+fixed(v.expected_minutes,1)+' minutes a game to fill (our estimate)</small>'+v.replacement_pool.map(function(x){return '<small>'+esc(x.player)+' · +'+fixed(x.extra_minutes,1)+' minutes</small>';}).join("")+'</li>';
    }).join("")+'</ul></div></details>';
    var units=a.unit_exposure||{}, unitRows=Array.isArray(units.units)?units.units:[];
    if(unitRows.length){
      facts+='<details class="md-news"><summary><span><b>Missing starters by position group</b><small>From recent starting lineups · '+unitRows.reduce(function(x,u){return x+(u.recent_regulars_out||0);},0)+' regulars out</small></span></summary><div class="md-news-body"><ul class="md-news-items">'+unitRows.map(function(u){
        return '<li><b>'+esc(u.team+' · '+u.label)+'</b><small>'+fixed(u.out_count,0)+' reported out · '+fixed(u.recent_regulars_out,0)+' recent regular starters'+(u.unknown_count?' · '+fixed(u.unknown_count,0)+' unknown history':'')+'</small>'+((units.players||[]).filter(function(p){return p.team===u.team&&p.unit===u.unit;}).map(function(p){return '<small>'+esc(p.player)+' · '+(p.coverage==="prior_starts"?fixed(p.starts,0)+' of '+fixed(p.covered_games,0)+' recent games started':'Starting history incomplete or unavailable')+'</small>';}).join(""))+'</li>';
      }).join("")+'</ul><p class="md-news-note">Only reported absences are counted. Regular starters without a box-score value count a little in our number, by how often they started.</p></div></details>';
    }
    var pace=a.pace_context||{};
    if(Object.keys(pace).length)facts+='<details class="md-news"><summary><span><b>Recent offensive play volume</b><small>Last 3 games vs previous 5</small></span></summary><div class="md-news-body">'+Object.keys(pace).map(function(team){var p=pace[team];return '<p><b>'+esc(team)+'</b> · '+fixed(p.prior_offensive_plays,1)+' → '+fixed(p.recent_offensive_plays,1)+' offensive plays/game. Combined game plays: '+fixed(p.prior_combined_plays,1)+' → '+fixed(p.recent_combined_plays,1)+'.</p>';}).join("")+'<p class="md-news-note">The score and the opponent affect this too. Not an automatic total adjustment.</p></div></details>';
    (a.coaching_context||[]).forEach(function(c){var url=typeof c.url==="string"&&/^https:\/\//i.test(c.url)?c.url:null;facts+='<p><b>Coaching report · '+esc(c.team)+'</b><br>'+esc(c.detail)+(url?' · <a href="'+esc(url)+'" target="_blank" rel="noopener noreferrer">Source</a>':'')+'<small> '+esc(formatET(c.published_at))+' · No point adjustment yet.</small></p>';});
    if(test&&num(test.challenger)&&num(test.baseline)&&num(test.delta)&&Math.abs(test.delta)>=.05){
      var testLabel=metric==="total"?"Test weather total":"Test weather margin";
      var line=metric==="total"?r.line:((marketOf(g,"spread").consensus||{}).line);
      var gap=metric==="total"&&num(line)?'<small>'+fixed(Math.abs(test.challenger-line),1)+' points from the market line</small>':"";
      facts+='<div class="md-news-estimate"><span>'+esc(testLabel)+'</span><b>'+fixed(test.baseline,1)+' → '+fixed(test.challenger,1)+'</b>'+gap+'</div><p class="md-news-note">A second weather estimate we’re testing. It doesn’t change our number.</p>';
    }
    if(weather.status==="outdoor"&&num(weather.wind_speed_10m)){
      facts+='<p><b>Kickoff weather</b> · '+esc(weather.venue||"Event venue")+'<br>'+fixed(weather.wind_speed_10m,0)+' mph wind'+(num(weather.wind_gusts_10m)?' · gusts '+fixed(weather.wind_gusts_10m,0)+' mph':"")+(num(weather.precipitation_probability)?' · '+fixed(weather.precipitation_probability,0)+'% precipitation chance':"")+(num(weather.temperature_2m)?' · '+fixed(weather.temperature_2m,0)+'°F':"")+'. <small>Open-Meteo forecast'+(weather.captured_at?' · '+esc(formatET(weather.captured_at)):"")+'</small></p>';
    }else if(weather.status&&weather.status!=="indoor"){
      facts+='<p class="md-news-note">Venue weather could not be verified.</p>';
    }else if(weather.status==="indoor")facts+='<p>Indoor venue; outdoor weather does not apply.</p>';
    var players=Array.isArray(a.reports)?a.reports:[];
    if(players.length)facts+='<p><b>Injury report</b></p><ul class="md-news-items">'+players.map(function(p){
      return '<li><b>'+esc((p.team?p.team+" · ":"")+p.player)+'</b> — '+esc(p.status||"Unspecified")+(p.detail?' · '+esc(p.detail):"")+(p.source?'<small>'+esc(p.source)+'</small>':"")+(Array.isArray(p.source_checks)?p.source_checks.map(function(c){
        var name=esc(c.name||"Tracker"),link=typeof c.url==="string"&&/^https:\/\//i.test(c.url)?'<a href="'+esc(c.url)+'" target="_blank" rel="noopener noreferrer">'+name+'</a>':name;
        return '<small>'+link+' · '+esc(c.reported||"reported")+(c.checked_at?' · checked '+esc(formatET(c.checked_at)):"")+'</small>';
      }).join(""):"")+'</li>';
    }).join("")+'</ul>';
    var impact=Array.isArray(a.player_impact)?a.player_impact.filter(function(x){return x.coverage==="impact_not_quantified";}):[];
    if(impact.length)facts+='<p><b>Not in our number yet:</b> '+esc(impact.map(function(x){return (x.team?x.team+" ":"")+x.player+(x.position?" ("+x.position+")":"");}).join(", "))+'. We can’t tell how much they matter.</p>';
    var ctx=a.player_context||{}, prow=Array.isArray(ctx.players)?ctx.players:[], qrows=Array.isArray(ctx.quarterbacks)?ctx.quarterbacks:[];
    if(prow.length){
      function recordedStats(p){
        var v=p.recent||{}, bits=[];
        if(num(v.tackles)&&v.tackles>0)bits.push(fixed(v.tackles,0)+" tackles");
        if(num(v.sacks)&&v.sacks>0)bits.push(fixed(v.sacks,1)+" sacks");
        if(num(v.tfl)&&v.tfl>0)bits.push(fixed(v.tfl,1)+" tackles for loss");
        if(num(v.pd)&&v.pd>0)bits.push(fixed(v.pd,0)+" passes defended");
        if(num(v.att)&&v.att>0)bits.push(fixed(v.att,0)+" pass attempts, "+fixed(v.pass_yds,0)+" pass yards");
        if(num(v.rush_yds)&&v.rush_yds!==0)bits.push(fixed(v.rush_yds,0)+" rush yards");
        if(num(v.rec_yds)&&v.rec_yds!==0)bits.push(fixed(v.rec_yds,0)+" receiving yards");
        return bits.join(" · ");
      }
      facts+='<details class="md-news"><summary><span><b>Player history</b><small>Recent stats for the injured players</small></span></summary><div class="md-news-body"><ul class="md-news-items">'+prow.map(function(p){
        var detail=p.coverage==="recorded_history"?(fixed(p.recorded_last5,0)+" of "+fixed(p.team_games,0)+" recent games with stats"+(p.last_recorded?" · last played "+p.last_recorded:"")+(recordedStats(p)?" · "+recordedStats(p):"")):"No stats found";
        return '<li><b>'+esc((p.team||"")+" · "+p.player)+'</b><small>'+esc(detail)+'</small></li>';
      }).join("")+'</ul>'+qrows.map(function(q){
        return '<p><b>'+esc(q.team||"")+' quarterbacks who have thrown</b> · '+((a.replacement_qbs||[]).some(function(x){return x.team===q.team&&x.confirmed!==false;})?"starter shown above":"starter not confirmed")+'</p>'+((q.candidates||[]).length?'<ul class="md-news-items">'+q.candidates.map(function(p){return '<li>'+esc(p.name)+'<small>'+fixed(p.season_pass_attempts,0)+' season pass attempts · '+fixed(p.season_pass_yards,0)+' pass yards · '+fixed(p.season_pass_td,0)+' TD · '+fixed(p.season_pass_int,0)+' INT</small></li>';}).join("")+'</ul>':'<p>No other recorded passer found.</p>');
      }).join("")+'<p class="md-news-note">Background only. A game with no stats doesn’t always mean he sat out.</p></div></details>';
    }
    if(!facts)facts='<p class="md-news-note">Nothing new that changes our number.</p>';
    var news=reports.length?'<ul class="md-news-items">'+reports.map(function(item){
      var title=esc(item.title||"Report"),url=typeof item.url==="string"&&/^https:\/\//i.test(item.url)?item.url:null;
      return '<li>'+(url?'<a href="'+esc(url)+'" target="_blank" rel="noopener noreferrer">'+title+'</a>':title)+'<small>'+esc(item.publisher||"News source")+(item.published_at?' · '+esc(formatET(item.published_at)):"")+(item.scope==="team"?' · about the team, maybe not this game':"")+'</small></li>';
    }).join("")+'</ul>': '<p class="md-news-note">'+(n.status==="queued"?"We’ll check soon.":n.status==="unavailable"?"The feed could not be reached.":"No recent headlines.")+'</p>';
    return '<details class="md-news"'+(state.open["m:"+id]?" open":"")+'><summary data-act="more" data-id="'+esc(id)+'"><span><b>News check</b><small>'+esc(top||label)+'</small></span><span class="md-news-status">'+esc(label)+'</span></summary><div class="md-news-body">'+
      (n.checked_at?'<p class="md-news-note">Last checked '+esc(formatET(n.checked_at))+(n.source?' · '+esc(n.source):'')+(!fresh?" · Older search":"")+'</p>':"")+
      facts+'<h4>Headlines</h4>'+news+'<p class="md-news-note">Headlines don’t change our number by themselves. Injuries, starters and weather do.</p></div></details>';
  }
  function mdRow(g, r, common) {
    var icon = r.team ? liLeanLogo(g, r.team) : '<span class="md-icon" aria-hidden="true">' + (r.side === "over" ? "↑" : r.side === "under" ? "↓" : "=") + "</span>";
    var gap = r.gapText.replace(/ percentage points?$/, "");
    var probability = / percentage points?$/.test(r.gapText);
    var tier = r.flags.length ? 0 : mdGapTier(r.score);
    return '<article class="md-card' + (r.flags.length ? " md-flagged" : " md-t" + tier) + '" data-md-market="' + esc(r.market) + '"' + (tier ? ' data-md-tier="' + tier + '"' : "") + '>' +
      '<div class="md-head">' + icon + '<div class="md-title"><small>' + esc(r.label) + " · " + (r.untrusted || r.flags.length ? "Russdex lean" : "Russdex difference") + "</small><strong>" + esc(r.title) + "</strong>" + (r.cue ? '<span class="md-cue">' + esc(r.cue) + "</span>" : "") + (tier ? '<span class="md-tier">' + MD_TIER_NAMES[tier - 1] + "</span>" : "") + "</div></div>" +
      '<div class="md-values"><div><small>' + esc(r.oursLabel) + "</small><b>" + esc(r.ours) + "</b></div>" +
      "<div><small>" + esc(r.marketLabel) + "</small><b>" + esc(r.lineText) + "</b></div>" +
      '<div class="md-gap"><small>Gap</small><b>' + esc(gap) + (probability ? "<em>percentage points</em>" : "") + "</b></div></div>" +
      (function () { var own = r.flags.filter(function (f) { return (common || []).indexOf(f) < 0; }); return own.length ? '<p class="md-warning">' + own.map(esc).join(" ") + "</p>" : ""; })() + mdNewsReview(g,r) + mdPickAction(g, r, false) + "</article>";
  }

  function mdOfficial(g, s) {
    var t = s.side === g.home.abbr ? g.home : s.side === g.away.abbr ? g.away : null;
    return '<article class="md-card md-official"><div class="md-head">' + (t ? liLeanLogo(g, t) : "") +
      '<div class="md-title"><small>Official play</small><strong>' + esc(pickName(s)) + "</strong></div>" +
      '<div class="md-price"><b>' + american(s.price) + "</b><small>" + esc(s.book || "") + "</small></div></div></article>";
  }

  // Markets already shown as an official play for this game (early totals, or a consolidated pick on a game market).
  function mdOfficialMarkets(minePlays, picks) {
    var seen = {};
    (minePlays || []).forEach(function (p) { if (p && (p.kind === "early" || p.kind === "wind")) seen.total = true; });
    (picks || []).forEach(function (s) { if (s && ["total", "spread", "moneyline"].indexOf(s.market) >= 0) seen[s.market] = true; });
    return seen;
  }

  // Every game gets an answer, even when the answer is that we agree or there's nothing to compare yet.
  function mdClose(g) {
    var n = numbers(g), unit = unitOf(g.sport), bits = [];
    if (!num(n.line) && !num(n.tline) && !num(n.mwin)) return "No odds yet, so there's nothing to compare. We'll check once sportsbooks post them.";
    if (num(n.margin) && num(n.line) && g.sport !== "nhl" && g.sport !== "mlb") bits.push(fixed(Math.abs(n.margin + n.line), 1) + " " + unit + " on the spread");
    if (num(n.total) && num(n.tline)) bits.push(fixed(Math.abs(n.total - n.tline), 1) + " " + unit + " on the total");
    if (num(n.win) && num(n.mwin)) bits.push(fixed(Math.abs(n.win - n.mwin) * 100, 0) + "% on who wins");
    return bits.length ? "Not by much here. We're " + (bits.length > 1 ? bits.slice(0, -1).join(", ") + " and " + bits[bits.length - 1] : bits[0]) + " away from the books." : "There isn't enough to compare on this one yet.";
  }
  // Scores and stats are whole numbers. Describe only outcomes that can actually happen.
  function conflictLineNote(g, high, low, spread) {
    var h = spread ? -high.line : high.line, l = low.line;
    // Split (quarter) lines settle differently; don't describe them as simple wins or losses.
    if (!Number.isInteger(h * 2) || !Number.isInteger(l * 2)) return "";
    var from = Math.floor(Math.min(h, l)), to = Math.ceil(Math.max(h, l));
    if (to - from > 1000) return "";
    function name(x) {
      if (spread) return x.side + " " + spreadFmt(x.line);
      return (x.side === "over" ? "Over " : "Under ") + lineFmt(x.line);
    }
    function verb(v) { return v > 0 ? "wins" : v < 0 ? "loses" : "pushes"; }
    var groups = [];
    for (var x = from; x <= to; x++) {
      if (!spread && x < 0) continue;
      if (spread && x === 0 && ["nba", "nhl", "mlb", "ncaab", "ncaaf"].indexOf(g.sport) >= 0) continue;
      var a = Math.sign(x - h), b = Math.sign(l - x);
      var kind = a > 0 && b > 0 ? "win" : a < 0 && b < 0 ? "loss" : (a === 0 || b === 0) ? "push" + a + ":" + b : "";
      if (!kind) continue;
      var found = groups.filter(function (q) { return q.kind === kind; })[0];
      if (!found) { found = { kind: kind, a: a, b: b, values: [] }; groups.push(found); }
      found.values.push(x);
    }
    groups.sort(function (a, b) {
      var order = function (q) { return q.kind === "win" ? 0 : q.kind === "loss" ? 1 : 2; };
      return order(a) - order(b);
    });
    function join(list) {
      return list.length < 2 ? list.join("") : list.slice(0, -1).join(", ") + " or " + list[list.length - 1];
    }
    return groups.map(function (q) {
      var vals = q.values, condition;
      if (spread) {
        // Group consecutive margins on the same side of zero.
        var parts = [], runs = [];
        vals.forEach(function (v) {
          var last = runs[runs.length - 1];
          if (last && Math.sign(last[0]) === Math.sign(v) && v === last[last.length - 1] + 1) last.push(v);
          else runs.push([v]);
        });
        runs.forEach(function (r) {
          var abs = r.map(Math.abs).sort(function (a, b) { return a - b; });
          var amount = abs.length === 1 ? String(abs[0]) : abs.length === 2 ? abs[0] + " or " + abs[1] : abs[0] + " to " + abs[abs.length - 1];
          if (r[0] === 0) parts.push("the game is tied");
          else {
            var team = r[0] > 0 ? g.home.abbr : g.away.abbr;
            parts.push(team + " wins by " + amount);
          }
        });
        condition = "If " + join(parts) + ", ";
      } else {
        var amount2 = vals.length === 1 ? String(vals[0]) : vals.length === 2 ? vals[0] + " or " + vals[1] : vals[0] + " to " + vals[vals.length - 1];
        condition = "If the result is " + amount2 + ", ";
      }
      if (q.kind === "win") return condition + "both win.";
      if (q.kind === "loss") return condition + "both lose.";
      if (q.a === 0 && q.b === 0) return condition + "both push.";
      return condition + name(high) + " " + verb(q.a) + " and " + name(low) + " " + verb(q.b) + ".";
    }).join(" ");
  }

  function matchupConflicts(g, minePlays, picks) {
    var signals = [];
    function sideName(sel) {
      if (sel.market === "moneyline") return sel.side === "DRAW" ? "Draw" : sel.side + " to win";
      if (sel.market === "spread") return sel.side + (num(sel.line) ? " " + spreadFmt(sel.line) : "");
      return titleCase(sel.side) + (num(sel.line) ? " " + lineFmt(sel.line) : "");
    }
    function add(sel, source, type, price, book) {
      if (!sel || !sel.market || !sel.side) return;
      var key = sel.market === "prop" ? "prop:" + pickNorm(sel.player) + ":" + sel.stat : sel.market;
      signals.push({ key: key, market: sel.market, side: sel.side, line: sel.line, source: source, type: type,
        text: sideName(sel), price: price, book: book, player: sel.player, stat: sel.stat });
    }
    (picks || []).forEach(function (x) {
      add({ market: x.market, side: x.side, line: x.line, player: x.player, stat: x.stat }, "Official play", "official", x.price, x.book);
    });
    (minePlays || []).forEach(function (x) {
      var watch = x.kind === "gap" || x.kind === "prop_gap";
      add(slipSelection(x), watch ? "Price Watch" : "Official play", watch ? "watch" : x.kind, x.price, x.book);
    });
    mdDiscrepancies(g).forEach(function (r) {
      add({ market: r.market, side: r.side, line: r.line }, "Russdex lean", "lean", null, "");
    });
    var groups = [], by = {};
    signals.forEach(function (x) {
      if (!by[x.key]) { by[x.key] = []; groups.push(by[x.key]); }
      by[x.key].push(x);
    });
    var items = [];
    groups.forEach(function (group) {
      var sides = [];
      group.forEach(function (x) { if (sides.indexOf(x.side) < 0) sides.push(x.side); });
      if (sides.length < 2) return;
      // Only explain conflicts involving at least one play.
      if (!group.some(function (x) { return x.type !== "lean"; })) return;
      var first = group[0], market = first.market;
      var title = market === "prop" ? first.player + " " + statName(first.stat) :
        market === "total" ? "Total" : market === "spread" ? (g.sport === "nhl" ? "Puck line" : g.sport === "mlb" ? "Run line" : "Spread") : "Winner";
      var seen = {}, lines = [];
      group.forEach(function (x) {
        var t = x.source + ": " + x.text + (num(x.price) ? " (" + american(x.price) + (x.book ? " at " + x.book : "") + ")" : "");
        if (!seen[t]) { seen[t] = 1; lines.push("<li><b>" + esc(x.source) + ":</b> " + esc(t.slice(x.source.length + 2)) + "</li>"); }
      });
      var reasons = [], p = g.proj || {};
      if (group.some(function (x) { return x.type === "watch"; })) reasons.push("Price Watch compares one sportsbook's price with other sportsbooks, not with the Russdex projection.");
      if (group.some(function (x) { return x.type === "lean" || x.type === "official" || x.type === g.sport; })) {
        if (market === "total" && num(p.total)) reasons.push("Russdex projects " + fixed(p.total, 1) + " " + unitOf(g.sport) + " in total.");
        else if (market === "spread" && num(p.margin_home)) reasons.push("Russdex projects " + (Math.abs(p.margin_home) < 0.05 ? "an even score" : (p.margin_home > 0 ? g.home.abbr : g.away.abbr) + " by " + fixed(Math.abs(p.margin_home), 1)) + ".");
        else if (market === "moneyline") reasons.push("A moneyline lean means Russdex rates that outcome higher than the market does; it isn't necessarily the most likely winner.");
        else if (market === "prop") reasons.push("The Russdex prop play compares its player projection with the prop line.");
        else reasons.push("Russdex compares its own projection with the line.");
      }
      if (group.some(function (x) { return x.type === "early"; })) reasons.push("Early totals compare Russdex with the opening line.");
      if (group.some(function (x) { return x.type === "wind"; })) reasons.push("The wind play is based on the forecast for an under in windy conditions.");
      if (!isUfc(g.sport) && (market === "total" || market === "prop" || market === "spread")) {
        var spread = market === "spread";
        var highs = group.filter(function (x) { return num(x.line) && x.side === (spread ? g.home.abbr : "over"); });
        var lows = group.filter(function (x) { return num(x.line) && x.side === (spread ? g.away.abbr : "under"); });
        highs.forEach(function (high) {
          lows.forEach(function (low) {
            var note = conflictLineNote(g, high, low, spread);
            if (note && reasons.indexOf(note) < 0) reasons.push(note);
          });
        });
      }
      items.push('<div class="md-conflict-item"><b class="md-conflict-market">' + esc(title) + '</b><ul>' + lines.join("") + '</ul><p>' + esc(reasons.join(" ")) + "</p></div>");
    });
    if (!items.length) return "";
    var visible = items.slice(0, 2).join("");
    var rest = items.length > 2 ? '<details><summary>' + (items.length - 2) + " more conflicting " + (items.length - 2 === 1 ? "signal" : "signals") + "</summary>" + items.slice(2).join("") + "</details>" : "";
    return '<section class="md-conflicts" aria-label="Conflicting signals"><h3>Signals point in different directions</h3>' + visible + rest + "</section>";
  }

  function matchupDiscrepancies(g, minePlays, picks, topWarning) {
    var status = String(g.status || "").toUpperCase();
    if (isFinal(g) || g.past || /CANCEL|POSTPON|FINAL|SUSPEND|IN_PROGRESS/.test(status)) return "";
    var shown = mdOfficialMarkets(minePlays, picks);
    var rows = mdDiscrepancies(g).filter(function (r) { return !shown[r.market]; }), list = strongest(minePlays || []), html = "";
    picks = picks || [];
    var total = list.length + picks.length;
    html += matchupConflicts(g, list, picks);
    if (total) {
      var allWatch = !picks.length && list.every(function (x) { return x.kind === "gap" || x.kind === "prop_gap"; });
      var heading = allWatch ? (total === 1 ? "Price Watch play" : total + " Price Watch plays") : (total === 1 ? "Play" : total + " plays");
      var cards = picks.map(function (s) { return mdOfficial(g, s); }).concat(list.map(function (x) { return slip(x, "game"); }));
      var key = "md-plays:" + gameKey(g);
      html += '<section class="md-plays" aria-label="Plays for this matchup"><h3>' + heading + '</h3><div class="slips">' + cards.slice(0, 2).join("") + "</div>";
      if (cards.length > 2) html += '<details class="md-more"' + (state.open["m:" + key] ? " open" : "") + '><summary data-act="more" data-id="' + esc(key) + '">' + (cards.length - 2) + " more " + (cards.length - 2 === 1 ? "play" : "plays") + '</summary><div class="slips">' + cards.slice(2).join("") + "</div></details>";
      html += "</section>";
    }
    if (rows.length) {
      var untrusted = rows.some(function (r) { return r.untrusted; });
      var note = mdExcluded(g) ? "Russdex leans only. " + sportLabel(g.sport) + " isn't included in Russdex plays." :
        untrusted ? "Russdex leans only. These differences haven't been shown to be a reliable betting edge." :
        "A difference from the line is not by itself a recommended play.";
      // Hide only short warnings already explained by the warning shown at the top.
      var visibleFlags = mdGameFlags(g).filter(function (f) {
        if (f === DQ_FLAG) return false;
        if (f === "The line moved a lot and we may be missing something." &&
            typeof topWarning === "string" &&
            topWarning.indexOf('<p class="heads-up"><b>We may be missing something.</b>') >= 0) return false;
        return true;
      });
      html += '<section class="md-section" aria-label="Where Russdex differs from the line"><h3>Where Russdex differs</h3>' + dqBox(g) + (visibleFlags.length ? '<p class="md-warning md-common">' + visibleFlags.map(esc).join(" ") + '</p>' : '') + (rows.some(function (r) { return !r.flags.length; }) ? mdGapKey() : "") + '<div class="md-list">' +
        rows.map(function (r) { return mdRow(g, r, mdGameFlags(g)); }).join("") + '</div><p class="md-note">' + esc(note) + "</p></section>";
    } else if (!Object.keys(shown).length) html += '<section class="md-section" aria-label="Where Russdex differs from the line"><h3>Where Russdex differs</h3><p class="md-close">' + esc(mdClose(g)) + "</p></section>";
    // A move can merit investigation even when our current numbers agree
    // with the market, or when an official play occupies the market card.
    var reviewed = (g.news_review||{}).markets || [];
    if(Array.isArray(reviewed)) reviewed.forEach(function(m){
      if(!rows.some(function(r){return r.market===m;})) html+=mdNewsReview(g,{market:m,line:(marketOf(g,m).consensus||{}).line});
    });
    return html;
  }

  // Four tabs, and nothing shows up in two of them: the quick read, the matchup, player lines, and prices.
  // ---------- Finished games: factual recap and the analysis saved before the start ----------
  var extraFiles = Object.create(null), localPregame = null;
  var PREGAME_KEY = "russdex-pregame-analysis";
  function lazyFile(file, ok, set, interval) {
    if (!state.automationUrl) return;
    var had = extraFiles[file], now = Date.now();
    if (had && (had.busy || now - had.at < (interval || 15 * 60 * 1000))) return;
    extraFiles[file] = { busy: true, at: now };
    getJSON(state.automationUrl.replace("dashboard.json", file)).then(function (x) {
      extraFiles[file] = { busy: false, at: Date.now() };
      if (x && ok(x)) { set(x); scheduleRender(); }
    }).catch(function () { extraFiles[file] = { busy: false, at: Date.now() }; });
  }
  function hasAnalysis(g) {
    return !!(g && (g.how || (g.drivers || []).length || (g.injury_report || []).length || (g.context_chips || []).length || g.availability_adjustment));
  }
  function validPregame(g, original) {
    if (!g) return false;
    var start = Date.parse(original.start_utc), captured = Date.parse(g.snapshot_captured_at), p = g.proj || {};
    return isFinite(start) && isFinite(captured) && captured < start &&
      (num(p.margin_home) || num(p.total) || num(p.home_win_prob) || num(p.away_win_prob));
  }
  function localPregames() {
    if (!localPregame) {
      var x = readStore(PREGAME_KEY, {});
      localPregame = x && typeof x === "object" && !Array.isArray(x) ? x : {};
    }
    return localPregame;
  }
  function rememberPregame(data) {
    try {
      var saved = localPregames(), now = Date.now(), changed = false;
      ((data && data.slate) || []).forEach(function (g) {
        if (!g || !g.away || !g.home || g.result || !validPregame(g, g) || Date.parse(g.start_utc) <= now || !hasAnalysis(g)) return;
        var id = gameKey(g), old = saved[id];
        if (old && Date.parse(old.snapshot_captured_at) > Date.parse(g.snapshot_captured_at)) return;
        var entry = { sport: g.sport, event_id: g.event_id, start_utc: g.start_utc, snapshot_captured_at: g.snapshot_captured_at,
          away: g.away.abbr, home: g.home.abbr };
        ["proj", "how", "drivers", "context_chips", "injury_report", "availability_adjustment", "movement", "data_quality_badge", "data_quality_reasons"].forEach(function (k) {
          if (g[k] != null) entry[k] = g[k];
        });
        entry.markets = (g.markets || []).map(function (m) {
          var c = m.consensus || {};
          return { market: m.market, side_labels: m.side_labels, model: m.model || null,
            consensus: { line: c.line, fair_prob_a: c.fair_prob_a, fair_prob_b: c.fair_prob_b, fair_prob_draw: c.fair_prob_draw } };
        });
        if (old && JSON.stringify(old) === JSON.stringify(entry)) return;
        saved[id] = entry; changed = true;
      });
      var keys = Object.keys(saved).sort(function (a, b) {
        return Math.abs(Date.parse(saved[a].start_utc) - now) - Math.abs(Date.parse(saved[b].start_utc) - now);
      });
      var size = 0;
      keys.forEach(function (k, i) {
        var len = JSON.stringify(saved[k]).length;
        size += len;
        if (Date.parse(saved[k].start_utc) < now - 14 * 864e5 || size > 350000) { delete saved[k]; changed = true; }
      });
      if (changed) writeStore(PREGAME_KEY, saved);
    } catch (e) {}
  }
  function savedPregame(g) {
    var id = gameKey(g), file = state.pregameArchive && state.pregameArchive[g.sport];
    var candidates = [];
    if (hasAnalysis(g)) candidates.push(g);
    [file && file.games && file.games[id], localPregames()[id]].forEach(function (x) {
      if (!x) return;
      if (x.away && canonTeam(g.sport, x.away) !== canonTeam(g.sport, g.away.abbr)) return;
      if (x.home && canonTeam(g.sport, x.home) !== canonTeam(g.sport, g.home.abbr)) return;
      candidates.push(x);
    });
    candidates = candidates.filter(function (x) { return validPregame(x, g); });
    candidates.sort(function (a, b) { return Date.parse(b.snapshot_captured_at) - Date.parse(a.snapshot_captured_at); });
    if (!candidates.length) return null;
    var best = candidates[0];
    return Object.assign({}, g, {
      proj: best.proj || {}, markets: best.markets || [], how: best.how || null,
      drivers: best.drivers || [], context_chips: best.context_chips || [],
      injury_report: Array.isArray(best.injury_report) ? best.injury_report : undefined,
      scenarios: best.scenarios || [], availability_adjustment: best.availability_adjustment || null,
      movement: best.movement || null, data_quality_badge: best.data_quality_badge || "unknown",
      data_quality_reasons: best.data_quality_reasons || [], snapshot_captured_at: best.snapshot_captured_at,
      football_challenger: null
    });
  }
  function recapPlayers(g) {
    var sport = g.sport, day = etDay(g.start_utc), out = [], file = state.teamFiles[sport], teams = file && file.data && file.data.teams;
    function same(a, b) { return canonTeam(sport, a) === canonTeam(sport, b); }
    function add(team, name, stats, before) {
      if (!team || !name || !stats || typeof stats !== "object") return;
      var side = same(team, g.away.abbr) ? g.away.abbr : same(team, g.home.abbr) ? g.home.abbr : null;
      if (!side) return;
      var hit = out.filter(function (x) { return x.team === side && (x.name === name || (playerBase(x.name) === playerBase(name) && nameMatch(x.name, name))); })[0];
      if (!hit) { hit = { team: side, name: name, stats: {}, before: {} }; out.push(hit); }
      Object.keys(stats).forEach(function (k) { if (num(stats[k])) hit.stats[k] = stats[k]; });
      if (before) Object.keys(before).forEach(function (k) { hit.before[k] = before[k]; });
    }
    var r = propDone(g);
    if (r) Object.keys(r.final).forEach(function (name) {
      var p = r.players[name];
      if (p && r.final[name] && typeof r.final[name] === "object") add(p.team, name, r.final[name]);
    });
    if (teams) Object.keys(teams).forEach(function (t) {
      (teams[t].players || []).concat(teams[t].extra_players || []).forEach(function (p) {
        var gs = p.games || [], idx = [];
        gs.forEach(function (x, i) {
          if (!Array.isArray(x) || x[0] !== day) return;
          var away = same(x[3], g.away.abbr) && same(x[1], g.home.abbr);
          var home = same(x[3], g.home.abbr) && same(x[1], g.away.abbr);
          if (away || home) idx.push(i);
        });
        if (idx.length !== 1) return;
        var i = idx[0], stats = {}, before = {};
        Object.keys(p.stats || {}).forEach(function (k) {
          var vals = (p.stats[k] || [])[1];
          if (!Array.isArray(vals) || vals.length !== gs.length || !num(vals[i])) return;
          stats[k] = vals[i];
          var prev = vals.slice(0, i).filter(num);
          if (prev.length >= 3) before[k] = mean(prev);
        });
        add(gs[i][3], p.name, stats, before);
      });
    });
    return out;
  }
  function recapPlayerLine(g, p) {
    var s = p.stats, parts = [];
    function add(k, label) {
      if (num(s[k])) parts.push(lineFmt(s[k]) + " " + (s[k] === 1 ? (label === "catches" ? "catch" : label.replace(/s$/, "")) : label));
    }
    var main = "";
    if (g.sport === "nba") { add("pts", "points"); add("reb", "rebounds"); add("ast", "assists"); main = "pts"; }
    else if (g.sport === "nhl") { add("hg", "goals"); add("hast", "assists"); if (!num(s.hg) && !num(s.hast)) add("hpts", "points"); add("sog", "shots"); main = "hpts"; }
    else if (g.sport === "nfl") {
      if (num(s.pass_yds) && s.pass_yds > 0) { add("pass_yds", "passing yards"); if (s.pass_tds) add("pass_tds", "passing TDs"); main = "pass_yds"; }
      if (num(s.rush_yds) && s.rush_yds > 0) { add("rush_yds", "rushing yards"); if (!main) main = "rush_yds"; }
      if (num(s.rec_yds) && (s.rec_yds > 0 || s.rec > 0)) { add("rec", "catches"); add("rec_yds", "receiving yards"); if (!main) main = "rec_yds"; }
    } else if (g.sport === "mlb") { add("h", "hits"); add("hr", "home runs"); add("rbi", "RBIs"); }
    if (!parts.length) return "";
    var known = knownPlayer(g.sport, p.team, p.name);
    var name = known ? playerLink(g.sport, p.team, known.name, esc(p.name), "inline-player explanation-player", false) : "<b>" + esc(p.name) + "</b>";
    var avg = main && num(p.before[main]) ? " <small>(averaged " + fixed(p.before[main], 1) + " " + esc(statName(main)) + " before this game)</small>" : "";
    return "<li><span>" + name + " <small>" + esc(p.team) + "</small><span class=\"recap-stat\">" + esc(parts.join(", ")) + avg + "</span></span></li>";
  }
  function recapScore(sport, p) {
    var s = p.stats, v = function (k) { return num(s[k]) ? s[k] : 0; };
    if (sport === "nba") return v("pts") + v("reb") * .7 + v("ast");
    if (sport === "nhl") return v("hg") * 3 + v("hast") * 2 + (num(s.hg) || num(s.hast) ? 0 : v("hpts") * 2) + v("sog") * .3;
    if (sport === "nfl") return v("pass_yds") / 25 + v("pass_tds") * 4 + (v("rush_yds") + v("rec_yds")) / 10;
    return 0;
  }
  function postgameBlock(g) {
    if (!isFinal(g)) return "";
    var sport = g.sport, r = g.result, h = r.home_score, a = r.away_score, n = numbers(g), lines = [];
    var pre = savedPregame(g), unit = sport === "nhl" || sport === "soccer" ? "goals" : sport === "mlb" ? "runs" : "points";
    var winner = h > a ? g.home : a > h ? g.away : null, loser = h > a ? g.away : g.home;
    var name = function (t) { return matchName(g, t); };
    if (isUfc(sport)) {
      var fw = r.winner_side === "home" ? g.home : r.winner_side === "away" ? g.away : winner;
      var fl = fw === g.home ? g.away : g.home;
      var method = r.method && !/^final$/i.test(String(r.method)) ? " by " + r.method : "";
      var round = num(r.round) ? " in round " + r.round + (r.clock ? " (" + r.clock + ")" : "") : "";
      lines.push(fw ? name(fw) + " beat " + name(fl) + method + round + "." : r.winner_side === "draw" ? "The fight ended in a draw" + round + "." : "The fight ended without a recorded winner.");
      winner = fw || null;
    } else if (winner) {
      var end = r.end_type === "OT" ? " in overtime" : r.end_type === "SO" ? " in a shootout" : "";
      lines.push(name(winner) + " beat " + name(loser) + " " + Math.max(h, a) + "–" + Math.min(h, a) + end + ".");
    } else lines.push(name(g.away) + " and " + name(g.home) + (isSoccer(sport) ? " drew " : " tied ") + a + "–" + h + ".");

    var blank = (isSoccer(sport) || isUfc(sport)) && !pre && !validPregame(g, g);
    if (!blank) {
      if (!isUfc(sport) && num(n.margin) && num(n.total)) {
        var pa = (n.total - n.margin) / 2, ph = (n.total + n.margin) / 2;
        var diffs = [[g.away, a, pa], [g.home, h, ph]].sort(function (x, y) { return Math.abs(y[1] - y[2]) - Math.abs(x[1] - x[2]); });
        var big = diffs[0], delta = big[1] - big[2];
        if (Math.abs(delta) >= (points(sport) ? 1 : .2)) {
          lines.push(big[0].abbr + " scored " + big[1] + " " + unit + ", compared with " + fixed(big[2], 1) + " projected by Russdex.");
        } else lines.push("Both teams finished close to their Russdex projected scores.");
      }
      if (winner && num(n.win)) {
        var chance = winner === g.home ? n.win : 1 - n.win;
        if (isSoccer(sport)) {
          var sp = g.proj || {};
          var draw = num(sp.draw_prob) ? sp.draw_prob : (marketOf(g, "moneyline").model || {}).prob_draw;
          if (winner === g.away) chance = num(sp.away_win_prob) ? sp.away_win_prob : num(draw) ? 1 - n.win - draw : null;
        }
        if (num(chance)) lines.push("Russdex gave " + name(winner) + " a " + pct(chance, 0) + " chance to win.");
      } else if (!winner && isSoccer(sport)) {
        var dp = num((g.proj || {}).draw_prob) ? g.proj.draw_prob : (marketOf(g, "moneyline").model || {}).prob_draw;
        if (num(dp)) lines.push("Russdex gave a draw a " + pct(dp, 0) + " chance.");
      }
    }
    if (!isUfc(sport) && num(n.tline)) {
      var total = h + a;
      lines.push("The teams combined for " + total + " " + unit + ", " + (total > n.tline ? "over" : total < n.tline ? "under" : "right on") + " the " + lineFmt(n.tline) + " line.");
    }
    var players = recapPlayers(g), top = [];
    var order = winner ? [winner, winner === g.home ? g.away : g.home] : [g.away, g.home];
    order.forEach(function (t, i) {
      players.filter(function (p) { return p.team === t.abbr; }).sort(function (x, y) { return recapScore(sport, y) - recapScore(sport, x); })
        .slice(0, i === 0 ? 2 : 1).forEach(function (p) { var line = recapPlayerLine(g, p); if (line) top.push(line); });
    });
    var html = '<section class="analysis-card postgame-recap"><div class="analysis-heading"><h3>Recap</h3></div><ul class="recap-lines">' +
      lines.map(function (l) { return "<li>" + esc(l) + "</li>"; }).join("") + "</ul>" +
      (top.length ? '<h4>Standout player stats</h4><ul class="lines recap-players">' + top.join("") + "</ul>" : "") + "</section>";

    var body = "";
    if (pre) {
      body = '<p class="muted small">Saved ' + esc(formatET(pre.snapshot_captured_at)) + ", before the start.</p>" +
        safely("Pregame analysis", function () { return projectionExplanation(pre); });
      var injuries = availabilityReport(pre).filter(function (x) { return x.group !== "available"; });
      if (injuries.length) body += '<section class="analysis-card"><h4>Injuries before the game</h4><ul class="recap-lines">' + injuries.map(function (x) {
        var k = knownPlayer(sport, x.team, x.player);
        return "<li>" + esc(x.team) + " " + (k ? playerLink(sport, x.team, k.name, esc(x.player), "inline-player explanation-player", false) : esc(x.player)) + " — " + esc(x.label) + (x.detail ? " (" + esc(x.detail) + ")" : "") + "</li>";
      }).join("") + "</ul></section>";
      var mv = pre.movement || {}, moves = [];
      if (num(mv.spread_open) && num(mv.spread_now) && mv.spread_open !== mv.spread_now) moves.push("Spread: " + favLine(pre, mv.spread_open) + " to " + favLine(pre, mv.spread_now));
      if (num(mv.total_open) && num(mv.total_now) && mv.total_open !== mv.total_now) moves.push("Total: " + lineFmt(mv.total_open) + " to " + lineFmt(mv.total_now));
      if (moves.length) body += '<section class="analysis-card"><h4>Line movement before the game</h4><ul class="recap-lines">' + moves.map(function (m) { return "<li>" + esc(m) + "</li>"; }).join("") + "</ul></section>";
      var chips = (pre.context_chips || []).filter(function (c) { return c && c.kind !== "injury" && c.kind !== "line_move" && c.text; });
      if (chips.length) body += '<div class="chips">' + chips.map(function (c) { return '<span class="chip">' + linkedPlayerText(pre, c.text) + "</span>"; }).join("") + "</div>";
    } else if (!blank && (num(n.margin) || num(n.total) || num(n.win))) {
      body = '<p class="muted small">Only the forecast numbers were saved for this game.</p>' + safely("Pregame analysis", function () { return projectionExplanation(g); });
    }
    if (body) html += fold("pregame:" + gameKey(g), "Pregame analysis", pre ? "Saved before the start" : "Saved forecast", body);
    else if (blank) html += '<p class="muted small">No pregame analysis was saved for this game.</p>';
    return html;
  }
  function loadGameExtras() {
    if (state.view === "slate" || state.view === "results") {
      lazyFile("daily_five.json", function (x) { return x.version === "five_v1" && Array.isArray(x.today); }, function (x) { state.dailyFive = x; }, 60000);
    }
    if (state.view === "slate") {
      loadAhead();
    }
    if (state.view !== "game" || !state.game) return;
    var sport = String(state.game).split(":")[0];
    var g = gameFor(state.game) || (state.data.recent || []).filter(function (x) { return gameKey(x) === state.game; })[0];
    if (!g || g.ahead) loadAhead();
    if (!g || (!gameFor(state.game) && !(state.data.recent || []).some(function (x) { return gameKey(x) === state.game; }))) {
      if (!state.teamFiles[sport]) loadTeamFile(sport, 18e5);
    }
    if (g && isFinal(g)) {
      lazyFile("pregame_analysis/" + sport + ".json", function (x) { return x.games && typeof x.games === "object"; }, function (x) {
        if (!state.pregameArchive) state.pregameArchive = {};
        state.pregameArchive[sport] = x;
      });
      if (!state.teamFiles[sport]) loadTeamFile(sport, 18e5);
      if (!state.propResults && !extraFiles["prop_results.json"]) {
        extraFiles["prop_results.json"] = { busy: false, at: Date.now() };
        loadPropResults(false);
      }
    }
  }

  function gameDetail(g, ended, live) {
    var id = gameKey(g), done = ended && propDone(g), all = propsFor(g), past = !!g.past, before = !ended && !live, tabs = [["main", ended ? "Result" : live ? "Now" : "Overview"]];
    if (!past) tabs.push(["stats", "Matchup"]);
    if (all || done) tabs.push(["players", "Players"]);
    if (!past) tabs.push(["books", before ? "Odds" : "Last prices"]);
    var cur = (tabs.filter(function (t) { return t[0] === state.gameTab[id]; })[0] || tabs[0])[0], html = "", quality = g.data_quality_badge || "unknown", saved = !!state.saved[id];
    if (cur === "main" && before) {
      var picks = allSignals().filter(function (s) { return gameKey(s) === id && verdict(s).level === "pick"; });
      var mine = plays("all").filter(function (p) { return p.g === g; });
      var bare = isUfc(g.sport) && !(g.markets || []).some(function (m) { return (m.books || []).length || num((m.consensus || {}).fair_prob_b); });      // no odds posted yet
      var topWarning = headsUp(g);
      var gaps = safely("Matchup differences", function () { return matchupDiscrepancies(g, mine, picks, topWarning); });
      html = (g.ahead ? '<p class="section-note">Early forecast, made ' + esc(clock(g.snapshot_captured_at)) + ". Injuries, starters and prices can still change it. Plays are picked on game day.</p>" : "") + topWarning + gaps + safely("My pick", function () { return gamePickBar(g); }) + forecastComparison(g, false) + (mine.length || picks.length ? "<h3>Odds</h3>" : "") +
        (bare ? "" : oddsGrid(g)) + (isSoccer(g.sport) ? safely("Win, draw, win", function () { return soccerThreeWay(g); }) : "") +
        (bare || gaps.indexOf("dq-note") >= 0 ? "" : dqBox(g)) +
        safely("Why we differ", function () { return gapReasons(g); }) + safely("Starters", function () { return startersCard(g); }) + projectionExplanation(g, true) + (g.conference_report || availabilityReport(g).length || (Array.isArray(g.injury_report) && !COLLEGE[g.sport]) ? injuryLine(g) : "") + safely("Injury ripple", function () { return fxRipple(g, "overview"); }) + safely("Worth knowing", function () { return notesBlock(g); }) + safely("Live evidence adjustment", function () { return pilotCard(g); }) + safely("Soccer research", function () { return soccerResearchCard(g); }) + (!g.news_review?safely("Roster research", function () { return rosterResearchCard(g); }):"") + marketResearch(g) + safely("Community", function () { return communityMatchupFold(g); });
    } else if (cur === "main") {
      html = (live ? safely("Live tracker", function () { return liveTracker(g, false); }) : "") + (ended ? finalBlock(g) + safely("Recap", function () { return postgameBlock(g); }) : g.now ? nowBlock(g) : oddsGrid(g)) + donePlays(g) + (ended ? "" : safely("Worth knowing", function () { return notesBlock(g); })) + safely("Community", function () { return communityMatchupFold(g); });
    } else if (cur === "players") html = done ? propResultsBlock(g) : safely("Injury ripple", function () { return fxRipple(g, "players"); }) + (propsBlock(g) || keyBlock(g, all));
    else if (cur === "books") html = oddsTab(g, before);
    else html = safely("Strength against weakness", function () { return versusBlock(g); }) + (safely("Matchup breakdown", function () { return matchupBreakdown(g); }) || matchup(g)) + (before && (g.scenarios || []).length ? scenarioBlock(g) : "") + safely("Compare players", function () { return fxCompare(g); }) + teamPageLinks(g) + detailBlock(g);
    return '<div class="row-detail"><div class="detail-matchup">' +
      '<span>' + matchLogo(g, g.away, "detail-logo") + '<b>' + esc(matchName(g, g.away)) + '</b></span>' +
      '<small>' + (isUfc(g.sport) ? "VS" : "@") + '</small>' +
      '<span>' + matchLogo(g, g.home, "detail-logo") + '<b>' + esc(matchName(g, g.home)) + '</b></span></div>' + (before && !past && !g.ahead && !(typeof pregameClosed === "function" ? pregameClosed(g) : (started(g) || isFinal(g))) && (g.markets || []).some(function(m) { return ["moneyline","spread","total"].indexOf(m.market) >= 0 && (m.books || []).some(function(b){return !b.stale;}); }) ? '<div class="comm-matchup-actions"><button type="button" class="btn primary comm-add-pick" data-act="comm-open-post" data-gid="' + esc(id) + '" aria-label="Add community pick">+ Add pick</button><button type="button" class="text-link" data-act="comm-chat" data-gid="' + esc(id) + '">Game chat</button></div>' : ((typeof delayedPregameActions === "function" && delayedPregameActions(g, id)) || (canPickLive(g) ? '<div class="comm-matchup-actions"><button type="button" class="btn primary comm-add-pick" data-act="comm-open-post" data-gid="' + esc(id) + '">+ Live pick</button><button type="button" class="text-link" data-act="comm-chat" data-gid="' + esc(id) + '">Game chat</button></div>' : ""))) + (tabs.length > 1 ? '<div class="subtabs" role="group" aria-label="Game detail">' + tabs.map(function (t) { return '<button type="button" data-act="game-tab" data-id="' + esc(id) + '" data-k="' + t[0] + '" aria-pressed="' + (t[0] === cur) + '">' + t[1] + "</button>"; }).join("") +
      '<button class="share-game" data-act="share-game" data-id="' + esc(id) + '" aria-label="Share ' + esc(matchupName(g)) + ' link" title="Share matchup" type="button">' + SHARE_ICON + "</button>" +
      (past ? "" : '<button class="save-game" data-act="save" data-id="' + esc(id) + '" aria-pressed="' + saved + '" aria-label="' + (saved ? "Unsave " : "Save ") + esc(g.away.abbr + " at " + g.home.abbr) + '" type="button">' + (saved ? "★" : "☆") + "</button>") + "</div>" : '<div class="subtabs subtabs-actions"><button class="share-game" data-act="share-game" data-id="' + esc(id) + '" aria-label="Share ' + esc(matchupName(g)) + ' link" title="Share matchup" type="button">' + SHARE_ICON + " Share</button></div>") + html + "</div>";
  }
  function delayedPregameActions(g, id) {
    if (!g || isFinal(g) || g.past || g.ahead || typeof window === "undefined" || !window.RussdexPregame || !window.RussdexPregame.delayed(g)) return "";
    return '<div class="comm-matchup-actions"><button type="button" class="btn primary comm-add-pick" data-act="comm-open-post" data-gid="' + esc(id) + '" aria-label="Add community pick">+ Add pick</button><button type="button" class="text-link" data-act="comm-chat" data-gid="' + esc(id) + '">Game chat</button></div>';
  }
  function canPickLive(g) { var t = Date.parse(g.start_utc); return started(g) && !isFinal(g) && !isUfc(g.sport) && !g.ahead && t > Date.now() - 6 * 36e5; }
  // Plays we made on this game once it has started: props and better prices, with results when they're in.
  function donePlays(g) {
    var done = postedPlays(gameKey(g)).map(function (x) {
      return [topLine(x), x.price, x.book, x.status, num(x.result) ? "He finished with " + x.result : x.status === "V" ? "He didn't play" : ""];
    });
    var W = state.data.price_watch || {};
    (W.latest || []).concat((W.early || {}).latest || [], (W.wind || {}).latest || []).forEach(function (b) {
      if (b.sport === g.sport && b.matchup === g.away.abbr + " @ " + g.home.abbr && etDay(b.start_utc) === etDay(g.start_utc)) done.push([pickName(b), b.price, b.book, b.status, ""]);
    });
    return done.length ? "<h3>Our plays</h3><ul class=\"lines\">" + done.map(function (x) {
      var end = { W: "✓", L: "✗", P: "Push", V: "Void" }[x[3]] || (isFinal(g) ? "Not graded yet" : "In play");
      return "<li><span><b>" + esc(x[0]) + " " + american(x[1]) + "</b><small>" + esc([x[2], x[4]].filter(Boolean).join(". ")) + '</small></span><b class="' + (x[3] === "W" ? "hit" : x[3] === "L" ? "miss" : "end small") + '">' + end + "</b></li>";
    }).join("") + "</ul>" : "";
  }
  // ---------- Worth knowing: facts about a game that aren't picks ----------
  // Each note: k kind, w how notable, t title, d sentence (plain text, escaped when shown).
  function gameNotes(g) {
    var out = [], sport = g.sport, sides = [g.away, g.home], day = etDay(g.start_utc), pts = points(sport), n = numbers(g), file = state.teamFiles[sport], data = file && file.data;
    var one = !!COLLEGE[sport], name = function (t) { return (one ? "" : "The ") + nick(sport, t); }, verb = function (many, single) { return one ? single : many; }, page = function (t) { return data && data.teams[t.abbr]; }, add = function (k, w, t, d) { out.push({ k: k, w: w, t: t, d: d, g: g }); };
    var past = function (t) { return ((page(t) || {}).games || []).filter(function (x) { return x[0] < day; }); };
    var regular = function (x) { return ((data && data.teams[x.team] || {}).players || []).some(function (p) { return p.name === x.player && p.stats.min && p.stats.min[0] >= 20; }); };
    newStarters(g).slice(0, 1).forEach(function (x) { add("qb", 9, x.name + " starts for the " + nick(sport, x.team), x.text); });
    // A regular whose status would move our number the most
    (g.scenarios || []).map(function (x) { return { x: x, d: x.out && x.plays ? x.out.proj_margin_home - x.plays.proj_margin_home : 0 }; }).filter(function (x) { return Math.abs(x.d) >= { nba: 1.5, nfl: 1.5 }[sport] && (sport !== "nba" || regular(x.x)); })
      .sort(function (a, b) { return Math.abs(b.d) - Math.abs(a.d); }).slice(0, 1).forEach(function (y) {
        add("injury", 6 + Math.abs(y.d) / 2, "Watch " + y.x.player, "He's listed as " + String(y.x.status).toLowerCase() + " for " + y.x.team + ". Our number is " + favLine(g, -y.x.plays.proj_margin_home).replace("Even", "even") + " if he plays and " + favLine(g, -y.x.out.proj_margin_home).replace("Even", "even") + " if he sits.");
      });
    // College: a missing starting quarterback, from the checked list
    if (one) (g.injury_report || []).filter(function (x) { return x.starting_qb && x.status !== "Questionable"; }).forEach(function (x) {
      var t = x.team === g.home.abbr ? g.home : g.away;
      var adj = g.availability_adjustment, impact = adj && (adj.players || []).find(function(p){return p.team===x.team && p.player===x.player;});
      var points = impact ? (impact.offense_loss || 0) + (impact.defense_loss || 0) : 0;
      add("qb", 9, x.status === "Out" ? nick(sport, t) + " without " + x.player : x.player + " may not play", "He's " + possessive(nick(sport, t)) + " regular quarterback. " + x.detail + "." + (points >= 0.05 ? " Our number takes off " + fixed(points, 1) + " points for it." : " Our number doesn't change for it."));
    });
    // Line moves. NHL opening numbers in this feed aren't reliable.
    var mv = g.movement || {}, a = mv.spread_open, b = num(n.line) ? n.line : mv.spread_now, c = mv.total_open, e = num(n.tline) ? n.tline : mv.total_now;
    if (pts && num(a) && num(b) && Math.abs(b - a) >= 2) add("move", 5 + Math.min(4, Math.abs(b - a) / 1.5), "Big line move", "It opened at " + favLine(g, a) + " and is now " + favLine(g, b) + ". " + liShort(g, "spread"));
    if (pts && num(c) && num(e) && Math.abs(e - c) >= 3) add("move", 4 + Math.min(3, Math.abs(e - c) / 2), "Total moving " + (e > c ? "up" : "down"), "It opened at " + lineFmt(c) + " and is now " + lineFmt(e) + ". " + liShort(g, "total"));
    // Rest
    var off = sides.map(function (t) { var p = past(t), l = p[p.length - 1]; return l ? Math.round((Date.parse(day) - Date.parse(l[0])) / 864e5) : null; });
    sides.forEach(function (t, i) {
      var o = off[1 - i], x = off[i]; if (x == null || o == null) return;
      if (sport === "nfl") { if (x <= 5 && o > 5) add("rest", 6, "Short week", name(t) + verb(" have ", " has ") + x + " days between games. " + name(sides[1 - i]) + verb(" have ", " has ") + o + "."); else if (x >= 13 && x < 20 && o < 13) add("rest", 5, "Extra rest", name(t) + verb(" are", " is") + " coming off a bye."); }
      else if (sport !== "mlb" && x === 1) { if (o > 1) add("rest", 6, "Tired legs", name(t) + " played yesterday. " + name(sides[1 - i]) + " didn't."); else if (i === 0) add("rest", 3.5, "Both on a back-to-back", "Both teams played yesterday."); }
    });
    // Earlier meetings this season
    var met = past(g.home).filter(function (x) { return x[1] === (one ? g.away.short : g.away.abbr); });
    if (met.length && sport !== "mlb") {
      var m = met[met.length - 1], won = m[3] > m[4], hi = Math.max(m[3], m[4]), lo = Math.min(m[3], m[4]), cover = pts && num(m[5]) ? m[3] - m[4] + m[5] : 0;
      add("met", 4.5, met.length > 1 ? "Met " + (met.length === 2 ? "twice" : met.length + " times") + " already" : "They've met before", (m[3] === m[4] ? "They tied " + hi + "-" + lo : name(won ? g.home : g.away) + " won " + (met.length > 1 ? "the last one " : "") + hi + "-" + lo) + " on " + shortDay(m[0]) + (cover && m[3] !== m[4] ? (cover > 0) === won ? " and covered" : ", but " + (one ? "" : "the ") + nick(sport, won ? g.away : g.home) + " covered" : "") + ".");
    }
    // Strength against weakness, from season scoring ranks
    var T = state.teams && state.teams.sports && state.teams.sports[sport], S = sides.map(function (t) { return teamStats(sport, t.abbr); });
    if (T && S[0] && S[1]) sides.forEach(function (t, i) {
      var me = S[i], op = S[1 - i], N = T.teams.length, o = 1 + T.teams.filter(function (x) { return x.scored > me.scored; }).length, d = 1 + T.teams.filter(function (x) { return x.allowed < op.allowed; }).length;
      if (o <= 6 && d > N - 6) add("rank", 6.5, "Good offense, weak defense", name(t) + verb(" rank ", " ranks ") + place(o) + " in scoring. " + name(sides[1 - i]) + verb(" rank ", " ranks ") + place(d) + " of " + N + " in points allowed.".replace("points", sport === "nhl" ? "goals" : sport === "mlb" ? "runs" : "points"));
      else if (o > N - 6 && d <= 6) add("rank", 6, "Hard matchup for the offense", name(t) + verb(" rank ", " ranks ") + place(o) + " of " + N + " in scoring, against " + (d === 1 ? "the best defense." : "the " + place(d) + "-best defense."));
      var st = /^([WL])(\d+)$/.exec(me.streak || "");
      if (st && +st[2] >= 4) add("streak", 3 + Math.min(4, st[2] * 0.4), nick(sport, t) + verb(" have ", " has ") + (st[1] === "W" ? "won " : "lost ") + st[2] + " straight", "They're " + me.record + " this season.");
    });
    // Team trends, and how each side does in tonight's role
    sides.forEach(function (t, i) {
      var list = past(t); if (!list.length) return;
      teamTrends(sport, list).slice(0, 2).forEach(function (x) { add("trend", 4.8, nick(sport, t) + ": " + x[0].toLowerCase(), x[1]); });
      if (!pts || !num(n.line) || !n.line) return;
      var fav = (i ? n.line : -n.line) < 0, o = teamSplit(list.filter(function (x) { return num(x[5]) && x[5] && (x[5] < 0) === fav; })), k = o.ats[0] + o.ats[1], p = o.ats[0] / k;
      if (k >= 6 && (p >= 0.68 || p <= 0.32)) add("role", 4.5 + Math.abs(p - 0.5) * 6, (p > 0.5 ? "Good" : "Poor") + " as " + (fav ? "favorites" : "underdogs"), name(t) + verb(" are ", " is ") + wlp(o.ats) + " against the spread as " + (fav ? "favorites" : "underdogs") + " this season.");
    });
    // Players: form against today's line, then changes in minutes or production
    var all = propsFor(g) || {}, form = [];
    Object.keys(all).forEach(function (who) {
      if (all[who].sit >= 0.5) return;
      Object.keys(all[who].stats).forEach(function (k) {
        var m = all[who].stats[k], v = m.l10 || [], low = v.filter(function (x) { return x < m.line; }).length, h = hits(m) >= low, c = h ? hits(m) : low, side = v.length >= 8 && num(m.line) ? c / v.length - 0.5 : 0;
        if (side >= 0.4 && m.line >= 1.5 && (sport !== "nhl" || k === "sog")) form.push({ who: who, w: side, line: m.line, d: "He's gone " + (h ? "over " : "under ") + lineFmt(m.line) + " " + String(statName(k)).toLowerCase() + " in " + c + " of his last " + v.length + "." });
      });
    });
    form.sort(function (x, y) { return y.w - x.w || y.line - x.line; }).filter(function (x, i, l) { return l.findIndex(function (y) { return y.who === x.who; }) === i; }).slice(0, 2).forEach(function (x) { add("form", 4.2 + (x.w - 0.4) * 18, x.who, x.d); });
    sides.forEach(function (t) {
      var p = page(t); if (!p || !TEAM_STATS[sport]) return;
      playerMovers(sport, p.players || [], sport === "nhl" ? ["sog", "toi"] : null).filter(function (x) { return Math.abs(x.z) >= 0.9; }).slice(0, 1).forEach(function (x) {
        var five = lastFive(x.s), up = five > x.s[0], role = x.k === "min" || x.k === "toi";
        add("mover", 4.4 + Math.min(1.5, Math.abs(x.z) - 0.9), x.p.name + (role ? (up ? ": bigger role" : ": smaller role") : up ? ": heating up" : ": cooling off"), "The " + nick(sport, t) + " player is averaging " + fixed(five, 1) + " " + TEAM_WORDS[x.k] + " over his last 5, " + (up ? "up" : "down") + " from " + fixed(x.s[0], 1) + ".");
      });
    });
    // Expected goalies
    var nets = (g.drivers || []).map(function (x) { return /^G: ([A-Z]{2,3}) (.+?) \((\w+)/.exec(x); }).filter(Boolean);
    if (nets.length === 2) add("goalie", 3.8, "In net", nets.map(function (x) { return x[2] + " for " + x[1]; }).join(" and ") + (nets.every(function (x) { return x[3] === "confirmed"; }) ? ", both confirmed." : ". Check before the game, since it isn't final."));
    (g.context_chips || []).filter(function (x) { return x.kind === "weather"; }).slice(0, 1).forEach(function (x) { add("weather", 6, "Weather", x.text + "."); });
    return out.sort(function (x, y) { return y.w - x.w; });
  }
  function notesBlock(g) {
    var list = gameNotes(g).slice(0, 8), item = function (x) { return "<li><span><b>" + linkedPlayerText(g, x.t) + "</b><small>" + linkedPlayerText(g, x.d) + "</small></span></li>"; };
    if (list.length) return '<h3>Worth knowing</h3><ul class="lines notes">' + list.slice(0, 3).map(item).join("") + "</ul>" + (list.length > 3 ? foldIn("notes:" + gameKey(g), (list.length - 3) + " more", '<ul class="lines notes">' + list.slice(3).map(item).join("") + "</ul>") : "") + '<p class="muted small">Background, not picks. The line usually accounts for these already.</p>';
    return "";
  }
  // The most notable fact from each upcoming game, at most two of a kind.
  function aroundBlock(list) {
    var kinds = {}, seen = {}, pick = [], pool = [];
    list.forEach(function (g) { pool = pool.concat(gameNotes(g).slice(0, 5)); });
    pool.sort(function (x, y) { return y.w - x.w; }).forEach(function (x) {
      if (pick.length >= 6 || seen[gameKey(x.g)] || (kinds[x.k] || 0) >= 2) return;
      kinds[x.k] = (kinds[x.k] || 0) + 1; seen[gameKey(x.g)] = 1; pick.push(x);
    });
    return pick.length > 1 ? '<section class="around"><h2>Around the games</h2><div class="sheet">' + pick.map(function (x) {
      return '<button type="button" class="note" data-act="note" data-id="' + esc(gameKey(x.g)) + '"><small>' + esc(sportLabel(x.g.sport) + ", " + x.g.away.abbr + " at " + x.g.home.abbr) + "</small><b>" + esc(x.t) + "</b><span>" + esc(x.d) + "</span></button>";
    }).join("") + "</div></section>" : "";
  }
  function keyBlock(g, all) {
    var lines = all ? keyLines(g, all) : [];
    return lines.length ? '<h3>Key player lines</h3><ul class="lines">' + lines.map(function (x) {
      var m = x[2], n = (m.l10 || []).length;
      return '<li><span class="player-line">' + playerLink(g.sport,x[3],x[0], playerPicture(g.sport,x[3],x[0]) + '<span><b>' + esc(x[0]) + "</b><small>" + esc(x[3] || "") + (n ? ", over in " + hits(m) + " of last " + n : "") + '</small></span>', "player-row-link", true) + '</span><span class="end"><b>' + lineFmt(m.line) + "</b><small>" + statName(x[1]) + "</small></span></li>";
    }).join("") + "</ul>" : "";
  }


  // ---------- Companion layer: verdicts, bet log, guardrails, change strip ----------

  var SEEN_KEY = "spm_seen_v1";
  var MAX_GAP = 0.20;        // model vs market win probability; mirrors model/quant_defaults.json
  var MAX_PRICE_AGE = 90;    // minutes before picks are held as out of date
  var HELPLINE = '<p class="help-line">If betting stops being fun, the National Problem Gambling Helpline is free and open 24/7: call or text <a href="tel:18006973738">1-800-MY-RESET</a>.</p>';

  function readStore(k, fallback) {
    try { var v = JSON.parse(localStorage.getItem(k) || "null"); return v == null ? fallback : v; } catch (e) { return fallback; }
  }
  function writeStore(k, v) {
    try { localStorage.setItem(k, JSON.stringify(v)); return true; } catch (e) { return false; }
  }
  // Bet logging was removed. A break someone already started still runs until it ends.
  function loadCompanion() {
    var g = readStore("spm_guard_v1", {});
    state.breakUntil = g && num(g.coolUntil) ? g.coolUntil : 0;
  }

  function pregameClosed(g) {
    if (!g) return false;
    var P = typeof window !== "undefined" && window.RussdexPregame;
    if (!P || (!isFinite(Date.parse(g.start_utc || "")) && !P.closed(g))) return started(g) || isFinal(g);
    return !P.isOpen(g);
  }
  function started(g) { var t = Date.parse(g && g.start_utc); return isFinite(t) && t <= Date.now(); }
  function gameFor(k) { return games().concat(aheadGames()).filter(function (g) { return gameKey(g) === k; })[0] || null; }
  // Forecasts for the days after today (model/ahead.py and preview() in model/college.py). Kept apart from games(), so they never count as today's games or plays.
  function aheadGames() {
    var today = etDay(Date.now()), have = Object.create(null);
    games().forEach(function (g) { have[gameKey(g)] = true; });
    return [].concat((state.ahead && state.ahead.games) || [], (state.collegePreview && state.collegePreview.games) || []).filter(function (g) {
      if (!g || !g.away || !g.home || have[gameKey(g)] || !(etDay(g.start_utc) > today)) return false;
      g.ahead = true; g.pricedAt = Date.parse(g.snapshot_captured_at) || 1; return true;      // these prices are as old as the forecast, not as the rest of the page
    });
  }
  function loadAhead() {
    var ok = function (x) { return Array.isArray(x.games); };
    lazyFile("ahead.json", ok, function (x) { state.ahead = x; });
    lazyFile("early_watch.json", function (x) { return Array.isArray(x.watch); }, function (x) { state.earlyLines = x; });
    lazyFile("college_preview.json", ok, function (x) { state.collegePreview = x; });
    lazyFile("college_ahead.json", ok, function (x) { state.collegeAhead = x; });
  }

  // Signals the model quarantined are published on each game card. Show them as held, with the reason.
  function allSignals() {
    var out = signals().slice();
    games().forEach(function (g) {
      if (started(g)) return;
      (g.suspects || []).forEach(function (a) {
        out.push({
          sport: g.sport, event_id: g.event_id, matchup: g.away.abbr + " @ " + g.home.abbr, start_time_et: g.start_time_et,
          market: a.market, side: a.side, line: a.line, book: a.book_display || a.book, price: a.price, tier: "suspect",
          p_indep: a.raw_model_prob, p_informed: a.model_prob, p_market: a.market_prob, prob_edge: a.prob_edge,
          ev: a.ev, ev_cons: a.conservative_ev, fair_american: a.fair_american, dq: g.data_quality_badge,
          stake_fraction: 0, quarantine_reason: a.quarantine_reason
        });
      });
    });
    return out;
  }

  var DQ_TEXT = {
    nba_player_stats_unavailable: "NBA player stats didn't load",
    nba_current_impact_fallback_pbpstats: "using backup NBA player ratings",
    nba_team_ratings: "NBA team ratings are missing",
    nba_ratings_unavailable: "the NBA ratings source is down",
    nfl_ratings_unavailable: "the NFL ratings source is down",
    nhl_ratings_unavailable: "the NHL ratings source is down",
    mlb_ratings_unavailable: "the MLB ratings source is down",
    nba_lineup_unavailable: "tonight's NBA lineups couldn't be worked out",
    league_injuries: "the injury report is missing",
    stadium_weather: "stadium weather is missing",
    nhl_home_goalie_unconfirmed: "the home goalie isn't confirmed yet",
    nhl_away_goalie_unconfirmed: "the away goalie isn't confirmed yet",
    mlb_schedule_match_missing: "the pitching matchup couldn't be confirmed",
    elo_insufficient_history_fallback: "not enough team rating history yet",
    equal_ensemble_weights_fallback: "using default Russdex weights",
    soccer_xg_rating_unavailable: "expected-goals ratings unavailable; using standings and scores"
  };
  // What we're less sure about in one game, each as one short sentence with the names in it. A note we have no plain words for is never shown raw.
  function dqItems(g) {
    var a = (g && g.availability_adjustment) || {}, out = [], men = function (list) { return list.slice(0, 3).join(", ").replace(/, ([^,]*)$/, " and $1") + (list.length > 3 ? " and " + (list.length - 3) + " more" : ""); };
    (g && g.data_quality_reasons || []).forEach(function (x) {
      x = String(x);
      if (/listed players have no quantified impact/.test(x)) {
        var who = (a.players || []).filter(function (p) { return p.coverage === "impact_not_quantified"; }).map(function (p) { return p.player + " (" + [p.team, p.position].filter(Boolean).join(", ") + ")"; }), n = who.length || Number(/^\d+/.exec(x)) || 1;
        out.push((who.length ? men(who) : n + (n === 1 ? " player" : " players") + " on the injury report") + (n === 1 ? " isn't" : " aren't") + " in our number. We can't tell yet how much " + (n === 1 ? "he matters." : "they matter."));
      }
      else if (/^QB absence estimate/.test(x)) {
        var qb = (a.players || []).filter(function (p) { return p.position === "QB" && p.status === "estimated" && p.coverage !== "usage_and_backup_record"; })[0];
        out.push(qb ? "We don't know who will replace quarterback " + qb.player + " (" + qb.team + ")." : "We don't know who the backup quarterback will be.");
      }
      else if (/^no verified player availability/.test(x)) out.push("We couldn't confirm who's available to play.");
      else if (/^Secondary injury report/.test(x)) out.push("An injury here comes from a news site, not an official report.");
      else if (/injury reports are stale/.test(x)) out.push("Some injury reports are old, so we didn't count them.");
      else if (/^only a few games/.test(x)) out.push(x.charAt(0).toUpperCase() + x.slice(1) + ".");
      else if (DQ_TEXT[x]) out.push(DQ_TEXT[x].charAt(0).toUpperCase() + DQ_TEXT[x].slice(1) + ".");
    });
    (a.replacement_qbs || []).forEach(function (q) { if (q.confirmed === false) out.push(q.name + " should start for " + q.team + " in place of " + q.replaces + ", but that isn't confirmed."); });
    return out.filter(function (x, i) { return out.indexOf(x) === i; });
  }
  function dqText(g) { return dqItems(g).slice(0, 2).join(" ").replace(/\.$/, ""); }
  function dqBox(g) {
    var list = dqItems(g), q = g.data_quality_badge;
    if (!list.length) return !q || q === "good" || q === "missing_odds" ? "" : '<p class="dq-note"><b>Less certain than usual.</b> Some of the information we use is missing.</p>';
    if (list.length === 1) return '<p class="dq-note"><b>Less certain than usual.</b> ' + linkedPlayerText(g, list[0]) + "</p>";
    var key = "dq:" + gameKey(g);
    return '<details class="dq-note"' + (state.open["m:" + key] ? " open" : "") + '><summary data-act="more" data-id="' + esc(key) + '">' + list.length + " things we’re less sure about</summary><ul>" + list.map(function (x) { return "<li>" + linkedPlayerText(g, x) + "</li>"; }).join("") + "</ul></details>";
  }

  // One rule decides whether anything is worth acting on, everywhere in the app.
  function verdict(s) {
    var g = gameFor(gameKey(s)), held = [], lean = [];
    var dq = s.dq || (g && g.data_quality_badge) || "unknown";
    var gap = num(s.p_indep) && num(s.p_market) ? Math.abs(s.p_indep - s.p_market) : null;
    var age = snapshotAge();
    if (started(g)) held.push("The game has started.");
    if (gap != null && gap > MAX_GAP) held.push("Russdex and the market are " + Math.round(gap * 100) + " points apart. That usually means Russdex is missing something.");
    else if (s.tier === "suspect") held.push(brandText(s.quarantine_reason) || "The edge looks too big to be real.");
    if (dq !== "good") held.push("We're less certain than usual about this game." + (dqText(g) ? " " + dqText(g) + "." : ""));
    if (age == null || age > MAX_PRICE_AGE) held.push("These prices are too old to trust.");
    if (!num(s.ev_cons) || s.ev_cons <= 0) lean.push("The edge disappears once Russdex's own uncertainty is counted.");
    else if (!(s.stake_fraction > 0)) lean.push("The edge is too small to stake.");
    var level = held.length ? "held" : lean.length ? "lean" : "pick";
    return { level: level, reasons: held.length ? held : lean, stake: level === "pick" ? s.stake_fraction : 0 };
  }


  function pickName(x) {
    if (x.market === "prop") return x.player + " " + x.side + " " + lineFmt(x.line) + " " + statName(x.stat);
    return (x.market === "total" ? titleCase(x.side) : x.side) + (x.market === "moneyline" ? " to win" : " " + (x.market === "total" ? lineFmt(x.line) : spreadFmt(x.line)));
  }


  // ----- Price watch (pw_v2): one book paying more than sharpness-weighted peer books say is fair. -----
  var WATCH = { version: "pw_v2", min: 0.01, interpMin: 0.015, max: 0.05, books: 2, decimal: 3, overround: 1.09, interpWeight: 0.65, age: 45 };
  var PROP_WATCH = { min: 0.02, max: 0.06, books: 3, decimal: 2.6, overround: 1.09, age: 45 };
  var PW_BOOK_WEIGHTS = { pinnacle: 3.0, betonline: 2.0, betonlineag: 2.0, draftkings: 1.5, "draftkings (espn)": 1.5, espn_draftkings: 1.5, fanduel: 1.5, betmgm: 1.0, caesars: 1.0, williamhill_us: 1.0, betrivers: 1.0 };
  var PW_SPORT_SD = { nfl: [13.5, 13.5], nba: [14.5, 19.5], nhl: [2.4, 2.1], mlb: [3.1, 3.2] };
  var PW_NFL_KEY = { 1: 1.05, 2: 0.85, 3: 1.6, 4: 1.1, 5: 0.85, 6: 1.2, 7: 1.45, 8: 1.05, 9: 0.9, 10: 1.25, 12: 0.95, 13: 1.05, 14: 1.2, 17: 1.1 };

  function pwBookWeight(name) {
    var k = String(name || "").trim().toLowerCase();
    return PW_BOOK_WEIGHTS[k] || 1.0;
  }
  function pwSynthetic(name) {
    var k = String(name || "").trim().toLowerCase();
    return k === "consensus" || k === "market consensus" || k === "fair";
  }
  function devigPower2Way(da, db) {
    var pa = 1 / da, pb = 1 / db, sum = pa + pb;
    if (sum <= 1 + 1e-12) return pa / sum;
    var lo = 0.01, hi = 100, i, k, s;
    for (i = 0; i < 64; i++) {
      k = 0.5 * (lo + hi);
      s = Math.pow(pa, k) + Math.pow(pb, k);
      if (Math.abs(s - 1) < 1e-10) break;
      if (s > 1) lo = k; else hi = k;
    }
    k = 0.5 * (lo + hi);
    var qa = Math.pow(pa, k), qb = Math.pow(pb, k);
    return qa / (qa + qb);
  }
  function weightedLogitMean(items) {
    var z = 0, w = 0;
    items.forEach(function (it) {
      var p = Math.min(1 - 1e-6, Math.max(1e-6, it.p));
      z += it.w * Math.log(p / (1 - p));
      w += it.w;
    });
    return 1 / (1 + Math.exp(-z / (w || 1)));
  }
  // Discrete push-aware side-a conditional win prob for +/-0.5 line translation (matches models/distributions.py)
  function pwDiscreteSideA(sport, market, mu, line) {
    var sds = PW_SPORT_SD[sport];
    if (!sds) return null;
    var sd = market === "spread" ? sds[0] : sds[1];
    var lo = market === "spread" ? -60 : 0, hi = market === "spread" ? 60 : Math.max(40, Math.round(mu + 5 * sd));
    var winA = 0, lossA = 0, x, w;
    for (x = lo; x <= hi; x++) {
      if (market === "spread" && sport === "nba" && x === 0) continue;
      w = Math.exp(-0.5 * Math.pow((x - mu) / sd, 2));
      if (sport === "nfl" && market === "spread") w *= (PW_NFL_KEY[Math.abs(x)] || 1);
      if (market === "spread") {
        var diff = x + line;
        if (diff < -1e-9) winA += w; else if (diff > 1e-9) lossA += w;
      } else {
        if (x > line + 1e-9) winA += w; else if (x < line - 1e-9) lossA += w;
      }
    }
    return winA + lossA > 0 ? winA / (winA + lossA) : 0.5;
  }
  function pwShiftProb(sport, market, lineFrom, pFrom, lineTo) {
    if ((market !== "spread" && market !== "total") || !PW_SPORT_SD[sport]) return null;
    var diff = lineTo - lineFrom;
    if (Math.abs(diff) < 1e-9) return pFrom;
    if (Math.abs(diff) > 0.5 + 1e-9 || pFrom < 0.03 || pFrom > 0.97) return null;
    var bounds = { nfl: [-30, 30, 24, 72], nba: [-30, 30, 175, 275], nhl: [-3, 3, 3.5, 9.5], mlb: [-3.5, 3.5, 5, 14.5] }[sport];
    var lo = market === "spread" ? bounds[0] : bounds[2], hi = market === "spread" ? bounds[1] : bounds[3];
    var pLo = pwDiscreteSideA(sport, market, lo, lineFrom), pHi = pwDiscreteSideA(sport, market, hi, lineFrom);
    if (pFrom < Math.min(pLo, pHi) || pFrom > Math.max(pLo, pHi)) return null;
    for (var i = 0; i < 24; i++) {
      var mid = 0.5 * (lo + hi), pMid = pwDiscreteSideA(sport, market, mid, lineFrom);
      if ((market === "spread" && pMid > pFrom) || (market === "total" && pMid < pFrom)) lo = mid; else hi = mid;
    }
    var out = pwDiscreteSideA(sport, market, 0.5 * (lo + hi), lineTo);
    return out == null ? null : Math.min(0.99, Math.max(0.01, out));
  }
  function priceWatch() {
    var out = [], age = snapshotAge();
    if (age == null) return out;
    games().forEach(function (g) {
      if (COLLEGE[g.sport] || isSoccer(g.sport) || isUfc(g.sport) || started(g) || g.carried_snapshot || (g.pricedAt ? (Date.now() - g.pricedAt) / 6e4 : age) > WATCH.age) return;
      if (pausedKind("price:" + g.sport)) return;
      (g.markets || []).forEach(function (m) {
        if (m.three_way) return;
        var L = m.side_labels || {}, rows = (m.books || []).map(function (q) {
          if (pwSynthetic(q.book) || q.stale) return null;
          var a = q.a && americanToDecimal(q.a.price), b = q.b && americanToDecimal(q.b.price);
          var sum = a && b ? 1 / a + 1 / b : 0;
          var line = m.market === "moneyline" ? 0 : (q.b ? q.b.line : null);
          if (sum < 1 || sum > WATCH.overround || (m.market !== "moneyline" && !num(line))) return null;
          return { q: q, line: line, p: devigPower2Way(a, b), w: pwBookWeight(q.book) };
        }).filter(Boolean);
        var best, found = [];
        ["a", "b"].forEach(function (k) {
          rows.forEach(function (r) {
            var peers = [], exact = 0, interp = 0;
            rows.forEach(function (x) {
              if (x === r) return;
              if (x.line === r.line) { peers.push({ p: x.p, w: x.w }); exact++; }
              else if (m.market === "spread" || m.market === "total") {
                var sp = pwShiftProb(g.sport, m.market, x.line, x.p, r.line);
                if (sp != null) { peers.push({ p: sp, w: x.w * WATCH.interpWeight }); interp++; }
              }
            });
            if (peers.length < WATCH.books) return;
            var pa = weightedLogitMean(peers), p = k === "a" ? pa : 1 - pa, x = r.q[k], d = americanToDecimal(x.price), ev = p * d - 1;
            var minEv = exact > 0 ? WATCH.min : WATCH.interpMin;
            found.push({ d: d, k: k, minEv: minEv, exact: exact, interp: interp,
              sport: g.sport, event_id: g.event_id, matchup: g.away.abbr + " @ " + g.home.abbr, start_time_et: g.start_time_et, market: m.market, side: L[k],
              line: m.market === "moneyline" ? null : x.line, price: x.price, book: r.q.book, p: p, ev: ev, n: peers.length });
          });
        });
        found.sort(function (x, y) { return y.ev - x.ev; });
        best = found[0];
        if (best && !mine(best.book)) best = found.filter(function (x) { return x.k === best.k && mine(x.book); })[0];
        if (best && best.ev >= best.minEv && best.ev <= WATCH.max && best.d <= WATCH.decimal) out.push(best);
      });
    });
    return out.sort(function (a, b) { return b.ev - a.ev; });
  }
  function propPriceWatch() {
    var out = [], age = snapshotAge();
    if (age == null || !state.props || !state.props.games) return out;
    games().forEach(function (g) {
      if (COLLEGE[g.sport] || isSoccer(g.sport) || isUfc(g.sport) || started(g) || g.carried_snapshot || age > PROP_WATCH.age || pausedKind("prop_price:" + g.sport)) return;
      var players = propsFor(g) || {};
      Object.keys(players).forEach(function (player) {
        var row = players[player] || {}, stats = row.stats || {};
        Object.keys(stats).forEach(function (stat) {
          var m = stats[stat], rows = ((m && m.books) || []).map(function (q) {
            if (pwSynthetic(q.book)) return null;
            var do_ = americanToDecimal(q.over), du = americanToDecimal(q.under);
            var sum = do_ && du ? 1 / do_ + 1 / du : 0;
            if (!num(q.line) || sum < 1 || sum > PROP_WATCH.overround) return null;
            return { q: q, line: Number(q.line), p: devigPower2Way(do_, du), w: pwBookWeight(q.book) };
          }).filter(Boolean);
          if (rows.length < PROP_WATCH.books + 1) return;
          var found = [];
          rows.forEach(function (r) {
            var peers = rows.filter(function (x) { return x !== r && x.line === r.line; });
            if (peers.length < PROP_WATCH.books) return;
            var po = weightedLogitMean(peers);
            [["over", po, r.q.over], ["under", 1 - po, r.q.under]].forEach(function (s) {
              var d = americanToDecimal(s[2]), ev = s[1] * d - 1;
              found.push({ sport: g.sport, event_id: g.event_id, matchup: g.away.abbr + " @ " + g.home.abbr, player: player, team: row.team || "", stat: stat, side: s[0], line: r.line, price: s[2], book: r.q.book, p: s[1], d: d, ev: ev, n: peers.length, m: m });
            });
          });
          found.sort(function (x, y) { return y.ev - x.ev; });
          var best = found[0];
          if (best && !mine(best.book)) best = found.filter(function (x) { return x.side === best.side && mine(x.book); })[0];
          if (best && best.ev >= PROP_WATCH.min && best.ev <= PROP_WATCH.max && best.d <= PROP_WATCH.decimal) out.push(best);
        });
      });
    });
    return out.sort(function (a, b) { return b.ev - a.ev; });
  }

  function todayPicks() { return allSignals().filter(function (s) { return verdict(s).level === "pick"; }); }


  // ----- What changed since the last visit -----
  function lineOf(g, market) {
    var m = (g.markets || []).filter(function (x) { return x.market === market; })[0];
    return m && m.consensus && num(m.consensus.line) ? m.consensus.line : null;
  }
  function trackChanges() {
    var seen = readStore(SEEN_KEY, null), now = { at: state.data.meta.generated_at_et, picks: {}, lines: {} }, out = [];
    if (seen && seen.at === now.at) return;
    todayPicks().forEach(function (s) { now.picks[gameKey(s) + "|" + s.market + "|" + s.side] = s.matchup + ": " + pickName(s); });
    games().forEach(function (g) { if (!started(g)) now.lines[gameKey(g)] = { s: lineOf(g, "spread"), t: lineOf(g, "total") }; });
    if (seen && seen.picks && seen.lines) {
      Object.keys(now.picks).forEach(function (k) { if (!seen.picks[k]) out.push("New pick. " + now.picks[k]); });
      Object.keys(seen.picks).forEach(function (k) {
        var g = gameFor(k.split("|")[0]);
        if (!now.picks[k] && g && !started(g)) out.push("No longer a pick. " + seen.picks[k]);
      });
      games().forEach(function (g) {
        var k = gameKey(g), a = seen.lines[k], b = now.lines[k];
        if (!a || !b || !state.saved[k]) return;
        var min = points(g.sport) ? 1 : 0.5, m = g.away.abbr + " @ " + g.home.abbr;
        if (num(a.s) && num(b.s) && Math.abs(a.s - b.s) >= min) out.push(m + " spread: " + g.home.abbr + " " + spreadFmt(a.s) + " to " + spreadFmt(b.s));
        if (num(a.t) && num(b.t) && Math.abs(a.t - b.t) >= min) out.push(m + " total: " + lineFmt(a.t) + " to " + lineFmt(b.t));
      });
    }
    writeStore(SEEN_KEY, now);
    if (out.length) state.changes = out.concat(state.changes).slice(0, 6);
  }
  function changesBlock() {
    if (!state.changes.length) return "";
    return '<section class="changes" role="status"><div class="card-head"><b>Since you last looked</b><button type="button" class="text-link" data-act="changes-clear">Dismiss</button></div><ul>' +
      state.changes.map(function (c) { return "<li>" + esc(c) + "</li>"; }).join("") + "</ul></section>";
  }





  function etDay(t) {
    try { return new Intl.DateTimeFormat("en-CA", { timeZone: "America/New_York", year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date(t)); } catch (e) { return ""; }
  }




  function shopTable(m, g) {
    var L = m.side_labels || {}, rows = (m.books || []).filter(function (q) { return q.a && q.b; }).map(function (q) {
      return { q: q, alt: isAltBookLine(g, m, q) };
    });
    if (rows.length < 2) return "";
    rows.sort(function (x, y) { return (x.alt ? 1 : 0) - (y.alt ? 1 : 0); });
    var mainOnly = rows.filter(function (r) { return !r.alt; }), bestPool = mainOnly.length ? mainOnly : rows;
    function best(k) {
      var top = null;
      bestPool.forEach(function (r) {
        var q = r.q, x = q[k]; if (q.stale || !num(x.price)) return;
        var ln = num(x.line) ? (m.market === "total" && k === "a" ? -x.line : x.line) : 0, d = americanToDecimal(x.price);
        if (!top || ln > top.ln || (ln === top.ln && d > top.d)) top = { ln: ln, d: d };
      });
      return function (r) { var q = r.q, x = q[k], ln = num(x.line) ? (m.market === "total" && k === "a" ? -x.line : x.line) : 0; return !!top && !q.stale && (!mainOnly.length || !r.alt) && ln === top.ln && americanToDecimal(x.price) === top.d; };
    }
    var ba = best("a"), bb = best("b");
    function cell(x, hit) { return "<td" + (hit ? ' class="best"' : "") + ">" + (num(x.price) ? (m.market === "spread" ? spreadFmt(x.line) + " " : m.market === "total" ? lineFmt(x.line) + " " : "") + american(x.price) : "—") + "</td>"; }
    return '<table class="data shop"><thead><tr><th>Book</th><th>' + esc(titleCase(L.a)) + "</th><th>" + esc(titleCase(L.b)) + "</th></tr></thead><tbody>" + rows.map(function (r) {
      var q = r.q;
      return "<tr" + (r.alt ? ' class="alt-row"' : "") + "><td>" + esc(q.book) + (r.alt ? ' <span class="alt-tag">Alternate</span>' : "") + (q.stale ? ' <span class="warn-text">old</span>' : "") + "</td>" + cell(q.a, ba(r)) + cell(q.b, bb(r)) + "</tr>";
    }).join("") + "</tbody></table>";
  }

  // ---------- Player props: fair line, best price, every book, and our projection for context ----------
  var PROP_STATS = [["pts", "Points"], ["reb", "Rebounds"], ["ast", "Assists"], ["fg3m", "Threes"], ["pra", "Pts+Reb+Ast"],
    ["pass_yds", "Pass yards"], ["pass_tds", "Pass TDs"], ["rush_yds", "Rush yards"], ["rec", "Catches"], ["rec_yds", "Rec yards"],
    ["sog", "Shots"], ["hpts", "Points"], ["hast", "Assists"]];
  function statName(k) {
    return { pts: "points", reb: "rebounds", ast: "assists", fg3m: "threes", pra: "points+rebounds+assists", pass_yds: "passing yards", pass_tds: "passing TDs", rush_yds: "rushing yards", rec: "catches", rec_yds: "receiving yards", sog: "shots on goal", hpts: "points", hast: "assists" }[k] || "";
  }
  // A better number beats a slightly better price, as long as the price is no worse than -120. Otherwise compare at the shared line.
  function propTop(m, side) {
    var own = m.books.filter(function (b) { return mine(b.book); });
    var fits = (own.some(function (b) { return b.line === m.line; }) ? own : m.books).filter(function (b) { return b.line === m.line || ((side === "over" ? b.line < m.line : b.line > m.line) && americanToDecimal(b[side]) >= 1.83); });
    return fits.sort(function (a, b) { return (side === "over" ? a.line - b.line : b.line - a.line) || americanToDecimal(b[side]) - americanToDecimal(a[side]); })[0];
  }
  function propsFor(g) {
    var p = state.props && state.props.games && state.props.games[gameKey(g)];
    return p && !started(g) && !g.result && Object.keys(p).length ? p : null;
  }
  function hits(m) { return (m.l10 || []).filter(function (v) { return v > m.line; }).length; }
  function parlayPublishedProps(props) { return window.RussdexParlays && window.RussdexParlays.publishedProps ? window.RussdexParlays.publishedProps(props) : props; }
  function parlayPublishedPropsAge() {
    var p = parlayPublishedProps(state.props);
    if (!p) return null;
    var t = Date.parse(p.generated_at);
    return isFinite(t) ? (Date.now() - t) / 60000 : null;
  }
  function propsMinutes() { return state.props ? (Date.now() - Math.max(Date.parse(state.props.generated_at), state.live.at.props || 0)) / 60000 : 0; }
  function propsAge() {
    var age = propsMinutes();
    return age > MAX_PRICE_AGE ? '<p class="warn-text small">These prices are over ' + Math.floor(age / 60) + (age < 120 ? " hour" : " hours") + " old. Check your book first.</p>" : "";
  }
  function statTabs(stats, k, act, id) {
    return '<div class="seg" role="group" aria-label="Stat">' + stats.map(function (s) {
      return '<button type="button" data-act="' + act + '" data-id="' + esc(id) + '" data-k="' + s[0] + '" class="' + (s[0] === k ? "active" : "") + '" aria-pressed="' + (s[0] === k) + '">' + s[1] + "</button>";
    }).join("") + "</div>";
  }
  function propsBlock(g) {
    var all = propsFor(g), id = gameKey(g);
    if (!all) return "";
    var stats = PROP_STATS.filter(function (s) { return Object.keys(all).some(function (n) { return all[n].stats[s[0]]; }); });
    if (!stats.length) return "";
    var k = (stats.filter(function (s) { return s[0] === state.propStat[id]; })[0] || stats[0])[0], full = !!state.open["pa:" + id];
    var rows = Object.keys(all).filter(function (n) { return all[n].stats[k]; }).sort(function (a, b) { return all[b].stats[k].line - all[a].stats[k].line || a.localeCompare(b); });
    return '<section class="props">' + propsAge() + statTabs(stats, k, "prop-stat", id) + PROP_L10_NOTE + PROP_HEAD + rows.slice(0, full ? rows.length : 8).map(function (n) { return propRow(g, n, all[n], k); }).join("") +
      (rows.length > 8 ? '<button class="btn" type="button" data-act="props-all" data-id="' + esc(id) + '">' + (full ? "Show fewer" : "Show all " + rows.length + " players") + "</button>" : "") + "</section>";
  }
  // Last ten games as bars, with the line drawn across.
  function lastTen(m) {
    var v = m.l10 || [];
    return v.length < 2 ? "" : barChart(v, m.line) + '<p class="muted small">Last ' + v.length + " games, newest on the right. The dashed line is " + lineFmt(m.line) + ".</p>";
  }
  function barChart(v, line) {
    var top = Math.max.apply(null, v.concat([line])) || 1, W = 300, H = 74, w = W / v.length, pad = v.length > 12 ? 1.5 : 3, y = function (x) { return 14 + (1 - Math.max(0, x) / top) * (H - 16); };
    return '<svg class="l10' + (v.length > 12 ? " many" : "") + '" viewBox="0 0 ' + W + " " + H + '" role="img" aria-label="Last ' + v.length + " games, newest on the right: " + v.join(", ") + '">' + v.map(function (x, i) {
      var h = Math.max(2, H - y(x));
      return '<rect x="' + (i * w + pad).toFixed(1) + '" y="' + (H - h).toFixed(1) + '" width="' + (w - 2 * pad).toFixed(1) + '" height="' + h.toFixed(1) + '" rx="' + (pad > 2 ? 3 : 2) + '" class="' + (x > line ? "over" : "under") + '"/><text x="' + (i * w + w / 2).toFixed(1) + '" y="' + (H - h - 4).toFixed(1) + '">' + Math.round(x) + "</text>";
    }).join("") + '<line x1="0" x2="' + W + '" y1="' + y(line).toFixed(1) + '" y2="' + y(line).toFixed(1) + '"/></svg>';
  }
  function bookTable(m, ctx) {
    var o = propTop(m, "over"), u = propTop(m, "under");
    var canP = !!(ctx && ctx.g && ctx.name && ctx.stat && !(typeof pregameClosed === "function" ? pregameClosed(ctx.g) : (started(ctx.g) || isFinal(ctx.g))) && !isFinal(ctx.g));
    function addBtn(b, side) {
      if (!canP || !num(b[side]) || !num(b.line)) return "";
      var g = ctx.g;
      return '<button type="button" class="prop-parlay-btn" data-parlay-act="add-leg"' +
        ' data-game-id="' + esc(gameKey(g)) + '" data-sport="' + esc(g.sport) + '"' +
        ' data-away="' + esc(g.away.abbr) + '" data-home="' + esc(g.home.abbr) + '"' +
        ' data-away-name="' + esc(g.away.name || g.away.abbr) + '" data-home-name="' + esc(g.home.name || g.home.abbr) + '"' +
        ' data-start="' + esc(g.start_utc || "") + '" data-pmarket="prop"' +
        ' data-player="' + esc(ctx.name) + '" data-team="' + esc(ctx.team || "") + '" data-stat="' + esc(ctx.stat) + '"' +
        ' data-side="' + side + '" data-line="' + esc(b.line) + '" data-price="' + esc(b[side]) + '" data-book="' + esc(b.book || "") + '"' +
        ' aria-label="Add ' + esc(ctx.name) + ' ' + side + ' ' + esc(b.line) + ' to parlay" title="Add ' + side + ' to parlay">+ Parlay</button>';
    }
    function cell(b, side) { var t = side === "over" ? o : u; return "<td" + (b.line === t.line && americanToDecimal(b[side]) === americanToDecimal(t[side]) ? ' class="best"' : "") + ">" + lineFmt(b.line) + " " + american(b[side]) + addBtn(b, side) + "</td>"; }
    return '<table class="data shop"><thead><tr><th>Book</th><th>Over</th><th>Under</th></tr></thead><tbody>' + m.books.slice().sort(function (a, b) { return mine(b.book) - mine(a.book); }).map(function (b) { return "<tr" + (state.books && !mine(b.book) ? ' class="not-mine"' : "") + "><td>" + esc(b.book) + "</td>" + cell(b, "over") + cell(b, "under") + "</tr>"; }).join("") + "</tbody></table>";
  }
  var PROP_HEAD = '<div class="prop-head" aria-hidden="true"><span>Player</span><span>Line</span><span>Russdex</span><span>Over (L10)</span></div>';
  var PROP_L10_NOTE = '<p class="muted small prop-l10-note">Over (L10) counts how many of the last 10 logged games went over today\'s line.</p>';
  function playerProfile(g,name,p,k) {
    var m=p.stats[k], v=(m.l10||[]).filter(num), n=v.length, avg=n?mean(v):null, five=n?mean(v.slice(-5)):null;
    var over=v.filter(function(x){return num(m.line)&&x>m.line;}).length, under=v.filter(function(x){return num(m.line)&&x<m.line;}).length;
    var knownLine=num(m.line), opp=mediaTeam(g.sport,p.team)===mediaTeam(g.sport,g.home.abbr)?g.away:mediaTeam(g.sport,p.team)===mediaTeam(g.sport,g.away.abbr)?g.home:null;
    var oppStats=opp&&teamStats(g.sport,opp.abbr), league=state.teams&&state.teams.sports&&state.teams.sports[g.sport], allow=oppStats&&oppStats.allowed;
    var ranked=league&&Array.isArray(league.teams)?league.teams.filter(function(t){return num(t.allowed);}):[], rank=num(allow)&&ranked.length?1+ranked.filter(function(t){return t.allowed<allow;}).length:null;
    var inj=availabilityFor(g,p.team,name);
    function metric(label,value){return '<div><span>'+esc(label)+'</span><b>'+esc(value)+'</b></div>';}
    var stats=PROP_STATS.filter(function(x){return x[0]!==k && p.stats[x[0]];});
    var units=g.sport==="nhl"?"goals":g.sport==="mlb"?"runs":"points";
    return '<section class="player-profile"><div class="profile-heading">'+playerLink(g.sport,p.team,name,playerPicture(g.sport,p.team,name)+'<div><h4>'+esc(name)+'</h4></div>', "player-row-link", true)+'<div><small>'+esc((p.team||"")+(opp?" vs "+opp.abbr:"")+' · '+statName(k))+'</small></div></div>'+
      '<div class="profile-metrics">'+metric("Market line",lineFmt(m.line))+metric("Russdex projection",num(m.proj)?fixed(m.proj,1):"Unavailable")+metric("Last "+(n||10)+" average",num(avg)?fixed(avg,1):"—")+metric("Last "+(Math.min(n,5)||5)+" average",num(five)?fixed(five,1):"—")+'</div>'+
      (n&&knownLine?'<p class="profile-record"><b>'+over+' over</b><b>'+under+' under</b><span>'+ (n-over-under)+' exactly on line</span></p>':'')+
      (n>=2?lastTen(m):'')+
      '<div class="profile-context">'+(num(p.minutes)?'<p><b>Projected minutes:</b> '+fixed(p.minutes,1)+' (Russdex estimate)</p>':'')+
      (inj?'<p><b>Reported status:</b> '+esc(inj.label)+(inj.detail?' · '+esc(inj.detail):'')+'</p>':'')+
      (num(p.sit)?'<p><b>Estimated chance of missing game:</b> '+pct(p.sit,0)+' (Russdex estimate)</p>':!inj?'<p class="muted small">No availability estimate saved; lineup not confirmed.</p>':'')+
      (opp&&num(allow)?'<p><b>Opponent defense:</b> '+esc(opp.abbr)+' allows '+fixed(allow,g.sport==="nhl"?2:1)+' '+units+' per game'+(rank?' (rank '+rank+' of '+ranked.length+', fewest allowed first)':'')+'. Team-wide, not position-specific.</p>':'')+'</div>'+
      (stats.length?'<details class="profile-other"'+(state.open["m:profile-other:"+gameKey(g)+":"+k+":"+name]?" open":"")+'><summary data-act="more" data-id="profile-other:'+esc(gameKey(g)+":"+k+":"+name)+'">Other player projections</summary><table class="data"><thead><tr><th>Stat</th><th>Line</th><th>Russdex</th><th>Recent avg.</th></tr></thead><tbody>'+stats.map(function(x){var z=p.stats[x[0]], vv=(z.l10||[]).filter(num);return '<tr><th scope="row">'+esc(x[1])+'</th><td>'+lineFmt(z.line)+'</td><td>'+fixed(z.proj,1)+'</td><td>'+fixed(mean(vv),1)+'</td></tr>';}).join("")+'</tbody></table></details>':'')+
      '<p class="muted small">Recent results are historical, not a prediction of the next game.</p></section>';
  }
  function propRow(g, name, p, k) {
    var m = p.stats[k], key = "prop:" + gameKey(g) + ":" + k + ":" + name, n = (m.l10 || []).length, avg = n ? m.l10.reduce(function (a, b) { return a + b; }, 0) / n : null;
    var reported = availabilityFor(g,p.team,name);
    var out = reported && reported.group === "out" ? reported.label : reported && reported.group === "uncertain" ? reported.label + " · May sit out" : p.sit >= 0.25 ? (p.sit < 0.95 ? "May sit out" : "Russdex expects player to miss game") : "";
    return '<details class="prop"' + (state.open["m:" + key] ? " open" : "") + '><summary data-act="more" data-id="' + esc(key) + '"><span class="prop-who">' + playerLink(g.sport,p.team,name, playerPicture(g.sport,p.team,name) + '<span class="player-text"><b>' + esc(name) + "</b><small>" + esc(p.team || "") + (out ? ' <i class="warn-text">' + out + "</i>" : "") + '</small></span>', "player-row-link", true) + '</span><b>' + lineFmt(m.line) + '</b><b class="us">' + (num(m.proj) ? fixed(m.proj, 1) : "–") + "</b><span>" + (n ? hits(m) + " of " + n : "–") + '</span></summary><div class="prop-more">' + playerProfile(g,name,p,k) + bookTable(m, { g: g, name: name, team: p.team || "", stat: k }) +
      "<p>" + (m.n > 1 ? m.n + " books at " + lineFmt(m.line) + " put the chance of going over at " : "With the book's fee removed, the chance of going over is ") + pct(m.p_over, 0) + "." + "</p></div></details>";
  }
  function topLine(x) { return x.player + " " + x.side + " " + lineFmt(x.line) + " " + statName(x.stat); }
  // Without tested picks, show the lines people look for first: passer, rusher and receiver, shooters, or scorers.
  function keyLines(g, all) {
    var want = { nfl: [["pass_yds", 1], ["rush_yds", 1], ["rec_yds", 1]], nhl: [["sog", 2]], nba: [["pts", 2]] }[g.sport] || [], out = [];
    var teams = Object.keys(all).map(function (n) { return all[n].team; }).filter(function (x, i, a) { return x && a.indexOf(x) === i; }).sort();
    want.forEach(function (w) {
      teams.forEach(function (team) {
        Object.keys(all).filter(function (n) { return all[n].team === team && all[n].stats[w[0]] && !(all[n].sit >= 0.95); }).sort(function (a, b) { return all[b].stats[w[0]].line - all[a].stats[w[0]].line; }).slice(0, w[1]).forEach(function (n) { out.push([n, w[0], all[n].stats[w[0]], team]); });
      });
    });
    return out;
  }

  var TOP_NOTE = {
    nba: "Where our projection differs most from the line and the best price is close to fair. In testing this returned +3% on the newest 1,109 props, but the likely range runs from −2% to +8%, so it isn't proven.",
    nhl: "Shots on goal only, and nearly always unders. In testing this broke even on earlier seasons and returned +6% on the newest 666 props. The likely range runs from 0% to +13%, so it isn't proven."
  };
  var NFL_NOTE = "No top props for the NFL. We project every stat, but in testing the sportsbooks' lines were more accurate.";
  function recordText(x) { return x.w + "-" + x.l + (x.p ? "-" + x.p : ""); }
  function renderProps() {
    var P = state.props, v = state.propView, rows = [], stats = {}, has = {};
    if (P) games().forEach(function (g) { if (propsFor(g)) has[g.sport] = 1; });
    var sport = v.sport || ["nba", "nfl", "nhl"].filter(function (x) { return has[x]; })[0] || "nba";
    if (P) games().forEach(function (g) {
      var all = g.sport === sport && propsFor(g);
      if (all) Object.keys(all).forEach(function (n) { Object.keys(all[n].stats).forEach(function (k) { stats[k] = 1; rows.push([g, n, all[n], k]); }); });
    });
    var html = "<h1>Player props</h1>" + pills(["nba", "nfl", "nhl"].map(function (x) { return [sportLabel(x), 'data-act="pv-sport" data-k="' + x + '"', x === sport]; })) + propsAge();
    if (!rows.length) return html + '<div class="empty">' + (!P ? "Player lines are loading, or haven't been posted yet." : "No " + sportLabel(sport) + " player lines right now. Books usually post them the day of the game.") + "</div>";
    var top = plays(sport).filter(function (p) { return p.m; });
    if (sport !== "nfl") html += booksLine(sport);
    if (top.length) {
      var propAllKey = "props-all:" + sport, showPropPlays = !!state.open[propAllKey], rankedProps = strongest(top);
      html += '<div class="props-jump"><button type="button" class="btn" data-act="props-jump">Browse every player ↓</button></div>';
      html += "<h2>" + top.length + (top.length === 1 ? " play" : " plays") + '</h2><p class="section-note">' + kindNote(sport) + '</p>' + strengthKey() + '<div class="slips">' + rankedProps.slice(0, showPropPlays ? rankedProps.length : 3).map(function (p) { return slip(p); }).join("") + "</div>";
      if (top.length > 3) html += '<button type="button" class="btn props-toggle" data-act="open" data-id="' + propAllKey + '" aria-expanded="' + showPropPlays + '">' + (showPropPlays ? "Show fewer plays" : "Show all " + top.length + " plays") + "</button>";
    }
    if (sport === "nfl") html += '<p class="section-note">' + NFL_NOTE + "</p>";
    html += safely("Injury ripple", function () { return fxPropsRipple(sport); });
    var list = PROP_STATS.filter(function (s) { return stats[s[0]]; }), k = stats[v.stat] ? v.stat : list[0][0], q = v.query.trim().toLowerCase();
    var ten = function (x) { var m = x[2].stats[k], n = (m.l10 || []).length; return n >= 5 ? Math.abs(hits(m) / n - 0.5) : -1; };
    var gap = function (x) { var m = x[2].stats[k]; return num(m.proj) ? Math.abs(m.proj - m.line) / Math.max(2, m.line) : -1; };
    rows = rows.filter(function (x) { return x[3] === k && (!q || (x[1] + " " + x[0].away.name + " " + x[0].home.name + " " + x[2].team).toLowerCase().indexOf(q) !== -1); });
    rows.sort(function (a, b) { return (v.sort === "hit" ? ten(b) - ten(a) : v.sort === "gap" ? gap(b) - gap(a) : 0) || b[2].stats[k].line - a[2].stats[k].line; });
    html += '<h2 id="props-every-player" tabindex="-1">Every player</h2>' + statTabs(list, k, "pv-stat", "") + '<div class="toolbar"><div class="field search"><label for="pq">Find a player or team</label><input id="pq" type="search" value="' + esc(v.query) + '" data-act="prop-query"></div><div class="field"><label for="psort">Sort by</label><select id="psort" data-act="prop-sort">' +
      [["line", "Highest line"], ["gap", "Our number vs line"], ["hit", "Last 10 streaks"]].map(function (x) { return '<option value="' + x[0] + '"' + (v.sort === x[0] ? " selected" : "") + ">" + x[1] + "</option>"; }).join("") + "</select></div></div>" +
      (v.sort === "hit" ? '<p class="section-note">Streaks are interesting, not predictive. In testing, following them lost money on the newest games.</p>' : "");
    return html + (rows.length ? PROP_L10_NOTE + '<section class="sheet">' + PROP_HEAD + rows.slice(0, state.open.pvall ? 400 : 25).map(function (x) { return propRow(x[0], x[1], x[2], k); }).join("") + "</section>" + (rows.length > 25 ? '<button class="btn" type="button" data-act="open" data-id="pvall">' + (state.open.pvall ? "Show fewer" : "Show all " + rows.length) + "</button>" : "") : '<div class="empty">No match.</div>');
  }

  function propDone(g) { var r = state.propResults && state.propResults.games[gameKey(g)]; return r && r.final && Object.keys(r.players || {}).length ? r : null; }
  function propResultsBlock(g) {
    var r = propDone(g), id = gameKey(g);
    if (!r) return "";
    function rowsFor(k) { return Object.keys(r.players).filter(function (n) { var c = (r.players[n].close || {})[k]; return c && num(c[0]) && Object.prototype.hasOwnProperty.call(r.final, n); }); }
    var stats = PROP_STATS.filter(function (s) { return rowsFor(s[0]).length; });
    if (!stats.length) return "";
    var k = (stats.filter(function (s) { return s[0] === state.propStat[id]; })[0] || stats[0])[0];
    var ours = rowsFor(k).some(function (n) { return num((r.players[n].proj || {})[k]); });
    return '<section class="props"><div class="seg" role="group" aria-label="Stat">' + stats.map(function (s) {
      return '<button type="button" data-act="prop-stat" data-id="' + esc(id) + '" data-k="' + s[0] + '" class="' + (s[0] === k ? "active" : "") + '" aria-pressed="' + (s[0] === k) + '">' + s[1] + "</button>";
    }).join("") + '</div><table class="odds graded"><thead><tr><th scope="col">Player</th>' + (ours ? '<th scope="col">We said</th>' : "") + '<th scope="col">Line</th><th scope="col">Result</th></tr></thead><tbody>' + rowsFor(k).sort(function (a, b) { return r.players[b].close[k][0] - r.players[a].close[k][0]; }).map(function (n) {
      var line = r.players[n].close[k][0], f = r.final[n], v = f === "dnp" ? null : f[k], p = (r.players[n].proj || {})[k];
      return '<tr><th scope="row"><span class="player-line">' + playerLink(g.sport,r.players[n].team,n, playerPicture(g.sport,r.players[n].team,n) + '<span>' + esc(n) + "</span>", "player-row-link", true) + "</span></th>" + (ours ? "<td>" + (num(p) ? fixed(p, 1) : "—") + "</td>" : "") + "<td>" + lineFmt(line) + "</td><td>" + (num(v) ? v + " " + (v > line ? "Over" : v < line ? "Under" : "Push") : "Didn't play") + "</td></tr>";
    }).join("") + "</tbody></table></section>";
  }
  async function loadExtra(file, ok, bust) {
    if (!state.automationUrl) return;
    try {
      var x = await getJSON(state.automationUrl.replace("dashboard.json", file), !!bust);
      if (!x || !ok(x)) return;
      scheduleRender();
    } catch (e) {}
  }
  function loadPropResults(bust) {
    return loadExtra("prop_results.json", function (x) { if (!x.games || typeof x.games !== "object" || (state.propResults && state.propResults.updated_at === x.updated_at)) return false; state.propResults = x; return true; }, bust);
  }
  async function loadProps(bust) {
    if (!state.automationUrl) return;
    var pPropRes = loadPropResults(bust);
    if (state.team) loadTeam(true);
    SPORTS.forEach(function (x) { if (games().some(function (g) { return g.sport === x && !isFinal(g); })) loadTeamFile(x, 18e5); });
    if (state.view === "game" && state.game) {
      loadPrices();
      var gsp = String(state.game).split(":")[0];
      if (gsp) loadTeamFile(gsp, 18e5);
    }
    if (state.view === "player" && state.player && state.player.sport) loadTeamFile(state.player.sport, 18e5);
    if (state.pulseView === "lines") loadPrices();
    var pLine = loadExtra("line_insights.json", function (x) {
      if (!x.games || typeof x.games !== "object" || (state.lineInsights && state.lineInsights.updated_at === x.updated_at)) return false;
      state.lineInsights = x; return true;
    }, bust);
    var pTeams = loadExtra("teams.json", function (x) { if (!x.sports || (state.teams && state.teams.generated_at === x.generated_at)) return false; state.teams = x; learnColors(); return true; }, bust);
    var pProps = (async function () {
      try {
        var p = await getJSON(state.automationUrl.replace("dashboard.json", "props.json"), !!bust);
        if (!p || typeof p.games !== "object" || !p.games || !isFinite(Date.parse(p.generated_at)) || (state.props && p.generated_at === state.props.generated_at)) return;
        state.props = p;
        applyLive();
        if (state.data && (state.view === "slate" || state.view === "props" || state.view === "game" || state.view === "player")) scheduleRender();
      } catch (e) {}
    })();
    await Promise.all([pProps, pLine, pTeams, pPropRes]);
  }


  // Returns true when it handled the action.
  function companionClick(act, t) {
    var k = t.getAttribute("data-k"), id = t.getAttribute("data-id");
    if (act === "ticker-toggle") {
      tickerPaused = !tickerPaused;
      var ticker = $("#linesTicker");
      if (ticker) ticker.classList.toggle("paused", tickerPaused);
      t.setAttribute("aria-pressed", String(tickerPaused));
      t.setAttribute("aria-label", (tickerPaused ? "Resume" : "Pause") + " scrolling lines");
      t.textContent = tickerPaused ? "▶" : "Ⅱ";
      return true;
    }
    if (act === "russdex-open" || act === "note") { goGame(id); return true; }
    if (act === "view") { setView(t.getAttribute("data-v")); return true; }
    if (act === "top5") { showTop5(); setView("results"); jumpToTop5(); return true; }
    if (act === "more") { state.open["m:" + id] = !state.open["m:" + id]; return true; }
    if (act === "log-tab") { state.logTab = k; state.open.donelist = false; render(); return true; }
    if (act === "book") {
      var has = state.books || [];
      setBooks(!k ? null : has.indexOf(k) === -1 ? has.concat(k) : has.filter(function (b) { return b !== k; }));
      writeStore(BOOKS_KEY, state.books); render(); return true;
    }
    if (act === "slate-day") { state.slateDay = k === etDay(Date.now()) ? "" : k; render(); return true; }
    if (act === "soccer-club-league") { state.soccerClubLeague = state.soccerClubLeague || {}; state.soccerClubLeague[id] = k; render(); return true; }
    if (act === "team") { goTeam(k, id); return true; }
    if (act === "player") { goPlayer(k, id, t.getAttribute("data-n")); return true; }
    if (act === "nav-back") { goBack(); return true; }
    if (act === "player-stat") { state.playerStat[id] = k; render(); return true; }
    if (act === "team-stat") state.teamStat[id] = k;
    else if (act === "game-filter") {
      state.sport = t.getAttribute("data-sport"); state.scope = t.getAttribute("data-scope");
      if (state.scope === "all") {
        var futureDays = futureDayGames(), todayET = etDay(Date.now());
        var hasToday = games().some(function (g) { return dayMatches(g) && etDay(g.start_utc) === todayET; });
        if (state.slateDay && !futureDays.some(function (g) { return etDay(g.start_utc) === state.slateDay; })) {
          state.slateDay = !hasToday && futureDays.length ? etDay(futureDays[0].start_utc) : "";
        } else if (!state.slateDay && state.sport !== "all" && !hasToday && futureDays.length) {
          state.slateDay = etDay(futureDays[0].start_utc);
        }
      } if (state.sport === "ncaab") { state.live.pulled = 0; setTimeout(function () { pullLive(true); }, 0); } }
    else if (act === "open") { state.open[id] = !state.open[id]; if (state.open[id] && !state.propResults && /^([sg]:)/.test(id)) loadPropResults(false); }
    else if (act === "props-all") state.open["pa:" + id] = !state.open["pa:" + id];
    else if (act === "prop-stat") state.propStat[id] = k;
    else if (act === "game-tab") { state.gameTab[id] = k; if ((state.view === "game" && state.game === id) || state.open[id]) { try { history.replaceState(history.state, "", gameUrlFor(id)); } catch (e) {} } }
    else if (act === "how-view") state.howView[id] = k;
    else if (act === "pv-stat") state.propView.stat = k;
    else if (act === "team-sport") { state.teamSport = k; if (COLLEGE[k]) loadTeamFile(k, 18e5); }
    else if (act === "pv-sport") { state.propView.sport = k; state.open.pvall = false; }
    else if (act === "rx-drill") {
      if (RXD_KINDS[k]) { state.rxDrill = k; state.rxDrillLoaded = false; rxdLoadLedgers(); render(); rxdFocusSheet(); }
      return true;
    }
    else if (act === "rxd-game") {
      var gid = t.getAttribute("data-id");
      state.rxDrill = null;
      if (gid && rxdKnown(gid)) {
        saveScroll();
        state.view = "game"; state.game = gid; state.gameTab[gid] = "main";
        try { history.pushState({ scrollY: 0 }, "", gameUrlFor(gid)); } catch (e) {}
        render(); window.scrollTo(0, 0);
      } else render();
      return true;
    }
    else if (act === "rxd-close") {
      state.rxDrill = null; render();
      return true;
    }
    else if (act === "rx-tip") {
      var boxEl = t && t.closest ? t.closest(".rx-chart-box") : null;
      if (boxEl) {
        var prev = boxEl.querySelectorAll('[data-act="rx-tip"].is-selected');
        for (var pi = 0; pi < prev.length; pi++) prev[pi].classList.remove("is-selected");
        if (t.classList) t.classList.add("is-selected");
        var tipEl = boxEl.querySelector(".rx-tip-bar");
        var tipMsg = t.getAttribute("data-tip") || "";
        var spFilter = t.getAttribute("data-sport-filter") || "";
        if (tipEl && tipMsg) {
          tipEl.innerHTML = '<span class="rx-tip-text">' + esc(tipMsg) + '</span>' +
            (spFilter ? '<button type="button" class="rx-tip-act" data-act="result-sport" data-k="' + esc(spFilter) + '">Filter ' + esc(sportLabel(spFilter)) + '</button>' : "");
          tipEl.classList.add("is-active");
        }
      }
      return true;
    }
    else if (act === "rx-trend-metric" || act === "rx-sport-metric") {
      if (k === "win" || k === "margin" || k === "total") {
        if (act === "rx-trend-metric") state.rxTrendMetric = k;
        else state.rxSportMetric = k;
      }
      render();
      return true;
    }
    else if (act === "result-sport" || act === "result-period" || act === "result-market" || act === "result-weight-market" || act === "result-trend-market" || act === "result-weight-source" || act === "result-more" || act === "result-less") {
      if (act === "result-sport") { state.resultSport = k; state.resultGameLimit = 6; }
      else if (act === "result-period") { if (MONITOR_PERIODS.some(function(p){return p[0]===k;})) state.resultPeriod=k; }
      else if (act === "result-market") { if (k === "all" || RC_MARKETS[k]) state.resultMarket = k; state.resultGameLimit = 6; }
      else if (act === "result-trend-market") { if (RC_MARKETS[k]) state.resultTrendMarket = k; }
      else if (act === "result-weight-market") { if (RC_MARKETS[k]) state.resultWeightMarket = k; }
      else if (act === "result-weight-source") state.resultWeightSource = k === "tracker" ? "tracker" : "recent";
      else if (act === "result-more") state.resultGameLimit = (state.resultGameLimit || 6) + 12;
      else if (act === "result-less") state.resultGameLimit = 6;
      render();
      if (document.activeElement && document.querySelectorAll) {
        var controls = document.querySelectorAll("[data-act]");
        for (var ci = 0; ci < controls.length; ci++) {
          var control = controls[ci];
          if (control.getAttribute("data-act") === act && control.getAttribute("data-k") === k && control.focus) { control.focus({ preventScroll: true }); break; }
        }
      }
      return true;
    }
    else if (act === "day") { state.open["m:" + id] = !!k; }
    else if (act === "team-sort") { state.teamSort = k; state.teamSorted[state.teamShown] = true; }
    else if (act === "changes-clear") state.changes = [];
    else return false;
    render();
    return true;
  }

  // ----- Sports media: owner uploads, ESPN logos and roster headshots, then letter badges -----
  var TEAM_COLORS = {
    nfl: "ARI:97233F,FFB612 ATL:A71930,000000 BAL:241773,9E7C0C BUF:00338D,C60C30 CAR:0085CA,101820 CHI:0B162A,C83803 CIN:FB4F14,000000 CLE:311D00,FF3C00 DAL:003594,869397 DEN:FB4F14,002244 DET:0076B6,B0B7BC GB:203731,FFB612 HOU:03202F,A71930 IND:002C5F,A2AAAD JAX:006778,D7A22A KC:E31837,FFB81C LV:000000,A5ACAF LAC:0080C6,FFC20E LAR:003594,FFA300 MIA:008E97,FC4C02 MIN:4F2683,FFC62F NE:002244,C60C30 NO:101820,D3BC8D NYG:0B2265,A71930 NYJ:125740,FFFFFF PHI:004C54,A5ACAF PIT:101820,FFB612 SF:AA0000,B3995D SEA:002244,69BE28 TB:D50A0A,34302B TEN:0C2340,4B92DB WSH:5A1414,FFB612",
    nba: "ATL:E03A3E,C1D32F BOS:007A33,BA9653 BKN:000000,FFFFFF CHA:1D1160,00788C CHI:CE1141,000000 CLE:860038,FDBB30 DAL:00538C,B8C4CA DEN:0E2240,FEC524 DET:C8102E,1D42BA GS:1D428A,FFC72C HOU:CE1141,C4CED4 IND:002D62,FDBB30 LAC:C8102E,1D428A LAL:552583,FDB927 MEM:5D76A9,12173F MIA:98002E,F9A01B MIL:00471B,EEE1C6 MIN:0C2340,78BE20 NO:0C2340,C8102E NY:006BB6,F58426 OKC:007AC1,EF3B24 ORL:0077C0,C4CED4 PHI:006BB6,ED174C PHX:1D1160,E56020 POR:E03A3E,000000 SAC:5A2D81,63727A SA:000000,C4CED4 TOR:CE1141,A1A1A4 UTAH:002B5C,F9A01B WSH:002B5C,E31837",
    nhl: "ANA:F47A38,B9975B BOS:000000,FFB81C BUF:003087,FFB81C CGY:D2001C,FAAF19 CAR:CE1126,A4A9AD CHI:CF0A2C,000000 COL:6F263D,236192 CBJ:002654,CE1126 DAL:006847,8F8F8C DET:CE1126,FFFFFF EDM:041E42,FF4C00 FLA:041E42,C8102E LA:111111,A2AAAD MIN:154734,A6192E MTL:AF1E2D,192168 NSH:FFB81C,041E42 NJ:CE1126,000000 NYI:00539B,F47D30 NYR:0038A8,CE1126 OTT:C52032,C2912C PHI:F74902,000000 PIT:000000,FCB514 SJ:006D75,EA7200 SEA:001628,99D9D9 STL:002F87,FCB514 TB:002868,FFFFFF TOR:00205B,FFFFFF UTAH:010101,69B3E7 UTA:010101,69B3E7 VAN:00205B,00843D VGK:333F42,B4975A WSH:041E42,C8102E WPG:041E42,AC162C",
    mlb: "ARI:A71930,E3D4AD ATH:003831,EFB21E ATL:13274F,CE1141 BAL:DF4601,000000 BOS:BD3039,0C2340 CHC:0E3386,CC3433 CHW:27251F,C4CED4 CIN:C6011F,000000 CLE:00385D,E50022 COL:333366,C4CED4 DET:0C2340,FA4616 HOU:002D62,EB6E1F KC:004687,BD9B60 LAA:BA0021,003263 LAD:005A9C,EF3E42 MIA:00A3E0,EF3340 MIL:12284B,FFC52F MIN:002B5C,D31145 NYM:002D72,FF5910 NYY:0C2340,C4CED3 PHI:E81828,002D72 PIT:27251F,FDB827 SD:2F241D,FFC425 SF:FD5A1E,27251F SEA:0C2C56,005C5C STL:C41E3A,0C2340 TB:092C5C,8FBCE6 TEX:003278,C0111F TOR:134A8E,E8291C WSH:AB0003,14225A"
  };
  Object.keys(TEAM_COLORS).forEach(function (sp) {
    var map = Object.create(null);
    TEAM_COLORS[sp].split(" ").forEach(function (x) { var i = x.indexOf(":"); map[x.slice(0, i)] = x.slice(i + 1).split(","); });
    TEAM_COLORS[sp] = map;
  });
  function learnColors() {
    function add(sport, t) { if (t && t.abbr && (t.colors || []).length) (TEAM_COLORS[sport] = TEAM_COLORS[sport] || Object.create(null))[t.abbr] = [t.colors[0], t.colors[1] || "FFFFFF"]; }
    Object.keys(COLLEGE).forEach(function (s) { (((state.teams || {}).sports || {})[s] || { teams: [] }).teams.forEach(function (t) { add(s, t); }); });
    games().concat((state.data || {}).recent || []).forEach(function (g) { if (COLLEGE[g.sport]) { add(g.sport, g.away); add(g.sport, g.home); } });
  }
  function luminance(hex) {
    var c = [0, 2, 4].map(function (i) { var v = parseInt(hex.substr(i, 2), 16) / 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); });
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2];
  }
  function badgeStyle(sport, abbr) {
    var c = isUfc(sport) ? ["43506C", "8FA6C6"] : isSoccer(sport) ? ["335C81", "8FA6C6"] : (TEAM_COLORS[sport] || {})[abbr] || ["334766", "8FA6C6"], l = luminance(c[0]);
    return "background:#" + c[0] + ";border-color:#" + c[1] + ";color:" + (1.05 / (l + 0.05) >= (l + 0.05) / 0.05 ? "#fff" : "#000");
  }
  function fighterAvatar(f, large) {
    var name = (f && (f.name || f.abbr)) || "TBD", parts = String(name).trim().split(/\s+/);
    var ini = ((parts[0] || "")[0] || "") + ((parts[parts.length - 1] || "")[0] || "");
    var url = f && f.headshot && /^https:\/\//.test(String(f.headshot)) ? f.headshot : "";
    return '<span class="fighter-ava' + (large ? " lg" : "") + '" aria-hidden="true">' + esc(ini.toUpperCase()) + (url ? '<img src="' + esc(url) + '" alt="" loading="lazy" decoding="async" onload="this.parentElement.classList.add(\'fighter-ready\')" onerror="this.parentElement.classList.remove(\'fighter-ready\');this.remove()">' : "") + "</span>";
  }
  // Images the site owner uploads to /images replace the badges. One request lists the folder.
  var IMAGE_LIST = "https://api.github.com/repos/russthebus417/sports-projections-model/git/trees/main?recursive=1";
  function slug(x) {
    return String(x || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase().replace(/['’.]/g, "").replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");
  }
  function ownImage(sport, name, cls) {
    var f = state.images[slug(sport) + "-" + slug(name)];
    return f ? '<img class="' + cls + '" src="./' + esc(encodeURI(f)) + '" alt="" loading="lazy">' : "";
  }
  function useImages(paths) {
    paths.forEach(function (f) {
      var m = /^images\/([^\/?#]+)\.(png|webp|jpe?g|svg)$/i.exec(String(f));
      if (m) state.images[slug(m[1])] = f;
    });
  }
  async function loadImages() {
    try {
      var hit = JSON.parse(sessionStorage.getItem("spm_images_v1") || "null");
      if (!Array.isArray(hit)) {
        hit = ((await getJSON(IMAGE_LIST)).tree || []).map(function (x) { return x.path; }).filter(function (x) { return /^images\//.test(x); });
        try { sessionStorage.setItem("spm_images_v1", JSON.stringify(hit)); } catch (e) {}
      }
      useImages(hit);
      if (Object.keys(state.images).length && state.data) liveRender();
    } catch (e) { /* badges remain */ }
  }
  var mediaFailed = Object.create(null), rosterCache = Object.create(null), rosterBusy = Object.create(null), rosterQueue = [], rosterActive = 0;
  var LOGO_ALIASES = {
    nba: { GSW:"GS", NOP:"NO", NYK:"NY", SAS:"SA", UTA:"UTAH", WAS:"WSH", PHO:"PHX", BRK:"BKN" },
    nfl: { LA:"LAR", WAS:"WSH", JAC:"JAX", OAK:"LV", SD:"LAC" },
    nhl: { LAK:"LA", NJD:"NJ", SJS:"SJ", TBL:"TB", MON:"MTL", VEG:"VGK", CLB:"CBJ", UTAH:"UTA", WAS:"WSH" },
    mlb: { CWS:"CHW", OAK:"ATH", AZ:"ARI", KCR:"KC", SDP:"SD", SFG:"SF", TBR:"TB", WAS:"WSH" }
  };
  function mediaTeam(sport, abbr) {
    var a = String(abbr || "").toUpperCase();
    return (LOGO_ALIASES[sport] || {})[a] || a;
  }
  function knownTeam(sport, abbr) { return !!((TEAM_COLORS[sport] || {})[mediaTeam(sport,abbr)]); }
  function remoteImage(url,cls) {
    return url && !mediaFailed[url] ? '<img class="' + cls + '" src="' + esc(url) + '" alt="" loading="lazy" decoding="async" referrerpolicy="no-referrer">' : "";
  }
  // ESPN college team IDs, matched to published college teams by name or unique abbreviation.
  var COLLEGE_LOGO_IDS = (function () {
    var packed = {
    ncaaf: "AFA:2005 AKR:2006 ALA:333 APP:2026 ARIZ:12 ARK:8 ARMY:349 ARST:2032 ASU:9 AUB:2 BALL:2050 BAY:239 BC:103 BGSU:189 BOIS:68 BUFF:2084 BYU:252 CAL:25 CCU:324 CIN:2132 CLEM:228 CLT:2429 CMU:2117 COLO:38 CONN:41 CSU:36 DEL:48 DUKE:150 ECU:151 EMU:2199 FAU:2226 FIU:2229 FLA:57 FRES:278 FSU:52 GASO:290 GAST:2247 GT:59 HAW:62 HOU:248 ILL:356 IOWA:2294 ISU:66 IU:84 JMU:256 JXST:55 KENN:338 KENT:2309 KSU:2306 KU:2305 LIB:2335 LOU:97 LSU:99 LT:2348 M-OH:193 MASS:113 MD:120 MEM:235 MIA:2390 MICH:130 MINN:135 MISS:145 MIZ:142 MOST:2623 MRSH:276 MSST:344 MSU:127 MTSU:2393 NAVY:2426 NCSU:152 ND:87 NDSU:2449 NEB:158 NEV:2440 NIU:2459 NMSU:166 NU:77 ODU:295 OHIO:195 OKST:197 ORE:2483 ORST:204 OSU:194 OU:201 PITT:221 PSU:213 PUR:2509 RICE:242 RUTG:164 SAC:16 SC:2579 SDSU:21 SHSU:2534 SJSU:23 SMU:2567 STAN:24 SYR:183 TA&M:245 TCU:2628 TEM:218 TENN:2633 TEX:251 TLSA:202 TOL:2649 TROY:2653 TTU:2641 TULN:2655 TXST:326 UAB:5 UCF:2116 UCLA:26 UGA:61 UK:96 UL:309 ULM:2433 UNC:153 UNLV:2439 UNM:167 UNT:249 USA:6 USC:30 USF:58 USM:2572 USU:328 UTAH:254 UTEP:2638 UTSA:2636 UVA:258 VAN:238 VT:259 WAKE:154 WASH:264 WIS:275 WKU:98 WMU:2711 WSU:265 WVU:277 WYO:2751",
    ncaab: "AAMU:2010 ACU:2000 AF:2005 AKR:2006 ALA:333 ALCN:2016 ALST:2011 AMCC:357 AMER:44 APP:2026 APSU:2046 ARIZ:12 ARK:8 ARMY:349 ARST:2032 ASU:9 AUB:2 BALL:2050 BAY:239 BC:103 BCU:2065 BEL:2057 BELL:91 BGSU:189 BING:2066 BOIS:68 BRAD:71 BRWN:225 BRY:2803 BTLR:2086 BU:104 BUCK:2083 BUF:2084 BYU:252 CAL:25 CAM:2097 CAN:2099 CARK:2110 CBU:2856 CCSU:2115 CCU:324 CHSO:2127 CHST:2130 CIN:2132 CIT:2643 CLE:325 CLEM:228 CLT:2429 CMU:2117 COFC:232 COLG:2142 COLO:38 COLU:171 CONN:41 COPP:2154 COR:172 CP:13 CREI:156 CSU:36 CSUB:2934 CSUF:2239 CSUN:2463 DART:159 DAV:2166 DAY:2168 DEL:48 DEN:2172 DEP:305 DETM:2174 DREX:2182 DRKE:2181 DSU:2169 DUKE:150 DUQ:2184 ECU:151 EIU:2197 EKU:2198 ELON:2210 EMU:2199 ETAM:2837 ETSU:2193 EVAN:339 EWU:331 FAIR:2217 FAMU:50 FAU:2226 FDU:161 FGCU:526 FIU:2229 FLA:57 FOR:2230 FRES:278 FSU:52 FUR:231 GASO:290 GAST:2247 GB:2739 GCU:2253 GMU:2244 GONZ:2250 GRAM:2755 GT:59 GTWN:46 GW:45 GWEB:2241 HALL:2550 HAMP:2261 HARV:108 HAW:62 HC:107 HCU:2277 HOF:2275 HOU:248 HOW:47 HPU:2272 IDHO:70 IDST:304 ILL:356 ILST:2287 INST:282 IONA:314 IOWA:2294 ISU:66 IU:84 IUIN:85 JAX:294 JKST:2296 JMU:256 JOES:2603 JXST:55 KC:140 KENN:338 KENT:2309 KSU:2306 KU:2305 L-MD:2352 LAF:322 LAM:2320 LAS:2325 LBSU:299 LEH:2329 LEM:2330 LIB:2335 LIN:2815 LIP:288 LIU:112358 LMU:2351 LONG:2344 LOU:97 LR:2031 LSU:99 LT:2348 LUC:2350 M-OH:193 MAN:2363 MARQ:269 MASS:113 MCN:2377 MD:120 ME:311 MEM:235 MER:2382 MERC:2385 MIA:2390 MICH:130 MILW:270 MINN:135 MISS:145 MIZ:142 MONM:2405 MONT:149 MORE:2413 MORG:2415 MOST:2623 MRMK:2771 MRSH:276 MRST:2368 MSM:116 MSST:344 MSU:127 MTST:147 MTSU:2393 MUR:93 MVSU:2400 NAU:2464 NAVY:2426 NCAT:2448 NCCU:2428 NCSU:152 ND:87 NDSU:2449 NE:111 NEB:158 NEV:2440 NHVN:2441 NIA:315 NICH:2447 NIU:2459 NJIT:2885 NKU:94 NMSU:166 NOLA:2443 NORF:2450 NU:77 NWST:2466 OAK:2473 ODU:295 OHIO:195 OKST:197 OMA:2437 ORE:2483 ORST:204 ORU:198 OSU:194 OU:201 PAC:279 PENN:219 PEPP:2492 PFW:2870 PITT:221 PORT:2501 PRES:2506 PRIN:163 PROV:2507 PRST:2502 PSU:213 PUR:2509 PV:2504 QUC:2511 QUIN:2514 RAD:2515 RGV:292 RICE:242 RICH:257 RID:2520 RMU:2523 RUTG:164 SAC:16 SAM:2535 SBU:179 SC:2579 SCST:2569 SCU:2541 SDAK:233 SDST:2571 SDSU:21 SEA:2547 SELA:2545 SEMO:2546 SF:2539 SFA:2617 SHSU:2534 SHU:2529 SIE:2561 SIU:79 SIUE:2565 SJSU:23 SJU:2599 SLU:139 SMC:2608 SMU:2567 SOU:2582 SPU:2612 STAN:24 STBK:2619 STET:56 STMN:2900 STO:284 SUU:253 SYR:183 TA&M:245 TAR:2627 TCU:2628 TEM:218 TENN:2633 TEX:251 TLSA:202 TNST:2634 TNTC:2635 TOL:2649 TOW:119 TROY:2653 TTU:2641 TULN:2655 TXSO:2640 TXST:326 UAB:5 UALB:399 UAPB:2029 UCD:302 UCF:2116 UCI:300 UCLA:26 UCR:27 UCSB:2540 UCSD:28 UGA:61 UIC:82 UIW:2916 UK:96 UL:309 ULM:2433 UMBC:2378 UMES:2379 UML:2349 UNA:2453 UNC:153 UNCA:2427 UNCG:2430 UNCO:2458 UNCW:350 UND:155 UNF:2454 UNH:160 UNI:2460 UNLV:2439 UNM:167 UNT:249 UPST:2908 URI:227 USA:6 USC:30 USD:301 USF:58 USI:88 USM:2572 USU:328 UTA:250 UTAH:254 UTC:236 UTEP:2638 UTM:2630 UTSA:2636 UTU:3101 UVA:258 UVM:261 UVU:3084 UWF:2697 VAL:2674 VAN:238 VCU:2670 VILL:222 VMI:2678 VT:259 W&M:2729 WAG:2681 WAKE:154 WASH:264 WCU:2717 WEB:2692 WGA:2698 WICH:2724 WIN:2737 WIS:275 WIU:2710 WKU:98 WMU:2711 WOF:2747 WRST:2750 WSU:265 WVU:277 WYO:2751 XAV:2752 YALE:43 YSU:2754"
  }, out = {};
    Object.keys(packed).forEach(function (sp) {
      out[sp] = Object.create(null);
      packed[sp].split(" ").forEach(function (pair) { var p = pair.split(":"); out[sp][p[0]] = p[1]; });
    });
    return out;
  })();
  function publishedTeamMedia(sport, abbr) {
    var t = teamStats(sport, abbr);
    if (t && (t.logo || t.headshot || t.team_id)) return t;
    var all = games().concat((state.data || {}).recent || []);
    for (var i = 0; i < all.length; i++) {
      var g = all[i];
      if (g.sport !== sport) continue;
      if (g.away && g.away.abbr === abbr) return g.away;
      if (g.home && g.home.abbr === abbr) return g.home;
    }
    return t || {};
  }
  function safeLogo(url) { return typeof url === "string" && /^https:\/\/a\.espncdn\.com\//i.test(url) ? url : ""; }
  function logoURL(sport, abbr) {
    var a = String(abbr || "").toUpperCase();
    if (isUfc(sport)) {
      var f = publishedTeamMedia(sport, abbr);
      return safeLogo(f.headshot);
    }
    if (isSoccer(sport) || COLLEGE[sport]) {
      var t = publishedTeamMedia(sport, abbr), direct = safeLogo(t.logo);
      if (direct) return direct;
      var id = t.team_id || (COLLEGE[sport] && COLLEGE_LOGO_IDS[sport] && COLLEGE_LOGO_IDS[sport][a]);
      if (id && /^\d+$/.test(String(id))) return "https://a.espncdn.com/i/teamlogos/" + (isSoccer(sport) ? "soccer" : "ncaa") + "/500/" + id + ".png";
      return "";
    }
    if (!knownTeam(sport,abbr)) return "";
    return "https://a.espncdn.com/i/teamlogos/" + sport + "/500/" + mediaTeam(sport,abbr).toLowerCase() + ".png";
  }
  function teamBadge(sport, abbr, small) {
    var a = String(abbr || "?"), cls = "own-img" + (small ? " sm" : "");
    var own = ownImage(sport,a,cls), img = own || remoteImage(logoURL(sport,a),cls);
    var fallback = '<span class="team-badge' + (small ? " sm" : "") + (a.length > 3 ? " long" : "") + '" aria-hidden="true" style="' + badgeStyle(sport,mediaTeam(sport,a)) + '">' + esc(a) + '</span>';
    return '<span class="media-icon team-media' + (small ? " sm" : "") + '" aria-hidden="true">' + fallback + img + '</span>';
  }
  function rosterMap(j,sport) {
    var names = Object.create(null), conflicts = Object.create(null);
    function add(n,url) { var key = slug(n); if (!key) return; if (names[key] && names[key] !== url) conflicts[key] = true; else names[key] = url; }
    function walk(rows) {
      (Array.isArray(rows) ? rows : []).forEach(function(a) {
        if (Array.isArray(a.items)) { walk(a.items); return; }
        var athlete = a.athlete || a, url = (athlete.headshot || {}).href;
        if (!/^https:\/\/a\.espncdn\.com\/i\/headshots\/[a-z]+\/players\/[^?#]+\.(png|jpg|webp)(?:\?[^#]*)?$/i.test(String(url||""))) {
          url = /^\d+$/.test(String(athlete.id || "")) ? "https://a.espncdn.com/i/headshots/" + sport + "/players/full/" + athlete.id + ".png" : "";
        }
        if (!url) return;
        [athlete.fullName, athlete.displayName, athlete.shortName, athlete.firstName && athlete.lastName ? athlete.firstName + " " + athlete.lastName : ""].forEach(function(n){add(n,url);});
      });
    }
    walk(j.athletes);
    Object.keys(conflicts).forEach(function(k){delete names[k];});
    return names;
  }
  // Load roster headshots independently of the DOM so page redraws cannot cancel them.
  var headshotLoads = Object.create(null);
  function headshotState(url) {
    if (!url || mediaFailed[url]) return "failed";
    if (typeof Image !== "function" || typeof document === "undefined" || typeof document.querySelectorAll !== "function") return "ready";
    var h = headshotLoads[url];
    if (!h) {
      h = headshotLoads[url] = { status: "loading", tries: 0, image: null };
      var start = function () {
        var im = h.image = new Image();
        im.referrerPolicy = "no-referrer";
        im.onload = function () {
          h.status = "ready";
          document.querySelectorAll(".player-media[data-roster]").forEach(function(el) {
            var key = el.getAttribute("data-roster"), person = el.getAttribute("data-person");
            if (rosterCache[key] && rosterCache[key][person] === url) paintRoster(key);
          });
        };
        im.onerror = function () {
          if (h.tries++ < 1) { setTimeout(start, 500); return; }
          h.status = "failed";
          mediaFailed[url] = true;
        };
        im.src = url;
      };
      start();
    }
    return h.status;
  }
  function playerPicture(sport,team,name) {
    var key = sport + ":" + mediaTeam(sport,team), person = slug(name), w = String(name||"").trim().split(/\s+/), ini = (w[0]||"").charAt(0) + (w.length>1?w[w.length-1].charAt(0):"");
    var own = ownImage(sport,name,"own-img face"), photo = rosterCache[key] && rosterCache[key][person];
    var photoReady = !own && photo && typeof document !== "undefined" && typeof document.querySelectorAll === "function" ? headshotState(photo) : "ready";
    var img = own || (photoReady === "ready" ? remoteImage(photo,"own-img face") : "");
    return '<span class="media-icon player-media" aria-hidden="true"' + (!own && knownTeam(sport,team) && person ? ' data-roster="' + esc(key) + '" data-person="' + esc(person) + '"' : "") + '><span class="player-badge" style="' + badgeStyle(sport,mediaTeam(sport,team)) + '">' + esc(ini.toUpperCase()) + '</span>' + img + '</span>';
  }
  function mediaEvent(ev) {
    var img = ev.target, outer = img && img.parentElement;
    if (img && img.tagName === "IMG" && img.hasAttribute && img.hasAttribute("data-league-logo")) {
      if (ev.type === "error") {
        mediaFailed[img.getAttribute("src")] = true;
        if (outer) outer.remove();
      }
      return;
    }
    if (!outer || !outer.classList.contains("media-icon") || img.tagName !== "IMG") return;
    if (img.hasAttribute("data-li-logo")) {
      if (ev.type === "load") liDecodeLogo(img);
      else if (ev.type === "error") liLogoError(img);
      return;
    }
    if (ev.type === "load" && img.naturalWidth > 0) outer.classList.add("media-ready");
    else if (ev.type === "error") { mediaFailed[img.getAttribute("src")] = true; outer.classList.remove("media-ready"); img.remove(); }
  }
  function paintRoster(key) {
    if (!rosterCache[key] || typeof document.createElement !== "function") return;
    document.querySelectorAll(".player-media[data-roster]").forEach(function(el){
      if (el.getAttribute("data-roster") !== key || el.querySelector("img")) return;
      var url = rosterCache[key][el.getAttribute("data-person")];
      if (!url || mediaFailed[url]) return;
      if (headshotState(url) !== "ready") return;
      var img = document.createElement("img");
      img.className = "own-img face"; img.alt = ""; img.loading = "lazy"; img.decoding = "async"; img.referrerPolicy = "no-referrer";
      el.appendChild(img); img.src = url;
    });
  }
  function rosterDrain() {
    while (rosterActive < 4 && rosterQueue.length) {
      (function(key){
        rosterActive++;
        var parts = key.split(":"), sport = parts[0], team = parts[1], path = "https://site.web.api.espn.com/apis/site/v2/sports/" + FEED[sport][0] + "/teams/" + encodeURIComponent(team.toLowerCase()) + "/roster";
        feed(path).then(function(j) {
          rosterCache[key] = rosterMap(j,sport);
          try { sessionStorage.setItem("spm_roster_v1:"+key,JSON.stringify({at:Date.now(),names:rosterCache[key]})); } catch(e) {}
          paintRoster(key);
        }).catch(function(){ /* no fake pictures; initials remain */ }).finally(function(){ rosterBusy[key] = Date.now(); rosterActive--; rosterDrain(); });
      })(rosterQueue.shift());
    }
  }
  function liDecodeLogo(img) {
    var outer = img.parentElement, src = img.getAttribute("src");
    if (!outer || img._liDecoding === src) return;
    img._liDecoding = src;
    var ready = function () {
      img._liDecoding = null;
      if (img.parentElement !== outer || img.getAttribute("src") !== src) return;
      if (img.naturalWidth > 0) outer.classList.add("media-ready");
      else liLogoError(img);
    };
    if (typeof img.decode === "function") {
      img.decode().then(ready, function () {
        if (img.parentElement === outer && img.getAttribute("src") === src) {
          img._liDecoding = null;
          liLogoError(img);
        }
      });
    } else ready();
  }
  function liLogoError(img) {
    var outer = img.parentElement;
    if (!outer) return;
    mediaFailed[img.getAttribute("src")] = true;
    outer.classList.remove("media-ready");
    var rest = [];
    try { rest = JSON.parse(img.getAttribute("data-li-logo") || "[]"); } catch (e) {}
    rest = rest.filter(function (u) { return !mediaFailed[u]; });
    if (rest.length) {
      img.setAttribute("data-li-logo", JSON.stringify(rest.slice(1)));
      img.setAttribute("src", rest[0]);
    } else img.remove();
  }
  function hydrateMedia() {
    document.querySelectorAll(".fighter-ava img").forEach(function(img){if(img.complete && img.naturalWidth>0) img.parentElement.classList.add("fighter-ready");});
    document.querySelectorAll(".media-icon img").forEach(function(img){
      if (img.hasAttribute("data-li-logo")) {
        if (img.complete) { if (img.naturalWidth > 0) liDecodeLogo(img); else liLogoError(img); }
      } else if (img.complete && img.naturalWidth > 0) img.parentElement.classList.add("media-ready");
    });
    var seen = Object.create(null);
    document.querySelectorAll(".player-media[data-roster]").forEach(function(el){
      var key = el.getAttribute("data-roster");
      if (seen[key]) return;
      seen[key] = true;
      if (rosterCache[key]) {paintRoster(key);return;}
      if (rosterBusy[key] === true || Date.now()-rosterBusy[key] < 300000) return;
      rosterBusy[key] = true;
      try {
        var cached = JSON.parse(sessionStorage.getItem("spm_roster_v1:"+key)||"null");
        if (cached && cached.names && Date.now()-cached.at < 6*3600000) {
          var safe = Object.create(null);
          Object.keys(cached.names).forEach(function(n){var u=cached.names[n]; if(/^https:\/\/a\.espncdn\.com\/i\/headshots\//.test(u)) safe[n]=u;});
          rosterCache[key]=safe; paintRoster(key);return;
        }
      } catch(e) {}
      rosterQueue.push(key);
    });
    rosterDrain();
  }
  var parlayMediaTimer = null;
  function queueParlayMedia() {
    if (parlayMediaTimer || typeof setTimeout !== "function") return;
    parlayMediaTimer = setTimeout(function () { parlayMediaTimer = null; hydrateMedia(); }, 0);
  }
  function matchBadges(x) {
    var t = String(x.matchup || "").split(" @ ");
    return t.length === 2 ? '<span class="pair">' + teamBadge(x.sport, t[0], true) + teamBadge(x.sport, t[1], true) + "</span>" : "";
  }
  // Players who matter to the projection: questionable stars, then notable absences.
  function injuries(g) {
    return availabilityReport(g).filter(function(r){return r.group!=="available";}).slice(0,6).map(function(r){return [r.team,r.player,r.label];});
  }


  // The most recent finished day before today.
  function lastFinals(sport) {
    var list = (state.data.recent || []).filter(function (g) { return (sport === "all" ? g.sport !== "ncaab" : g.sport === sport) && isFinal(g) && g.away && g.home && g.proj && num(g.proj.margin_home); });
    var day = list.map(function (g) { return etDay(g.start_utc); }).sort().pop();
    return list.filter(function (g) { return etDay(g.start_utc) === day; }).map(function (g) { return Object.assign({}, g, { past: true }); });
  }
  function dayName(t) { try { return new Intl.DateTimeFormat("en-US", { timeZone: "America/New_York", weekday: "long" }).format(new Date(t)); } catch (e) { return "the last game day"; } }










  function americanToDecimal(odds) {
    if (!num(odds) || !Number.isInteger(odds) || odds === 0 || (odds > -100 && odds < 100)) return null;
    if (odds > 0) return 1 + odds / 100;
    return 1 + 100 / Math.abs(odds);
  }
  function implied(odds) {
    var d = americanToDecimal(odds);
    return d ? 1 / d : null;
  }

  var SPORTS = ["nfl", "ncaaf", "nba", "ncaab", "nhl", "mlb", "ufc", "soccer"];
  // Each page keeps its own sport, so a choice on one never hides games on another.
  // Official league artwork published by ESPN. Text labels always remain visible.
  var LEAGUE_LOGOS = {
    nfl: "https://a.espncdn.com/i/teamlogos/leagues/500/nfl.png",
    nba: "https://a.espncdn.com/i/teamlogos/leagues/500/nba.png",
    nhl: "https://a.espncdn.com/i/teamlogos/leagues/500/nhl.png",
    mlb: "https://a.espncdn.com/i/teamlogos/leagues/500/mlb.png",
    ufc: "https://a.espncdn.com/i/teamlogos/leagues/500/ufc.png",
    ncaaf: "https://a.espncdn.com/redesign/assets/img/icons/NCAASports_Football.png",
    ncaab: "https://a.espncdn.com/redesign/assets/img/icons/NCAASports_MensBasketball.png"
  };
  LEAGUE_LOGOS.cfb = LEAGUE_LOGOS.ncaaf;
  LEAGUE_LOGOS.cbb = LEAGUE_LOGOS.ncaab;
  var SOCCER_LEAGUE_IDS = {
    "epl": 23, "eng.1": 23, "premier league": 23,
    "la liga": 15, "laliga": 15, "esp.1": 15,
    "serie a": 12, "ita.1": 12,
    "bundesliga": 10, "ger.1": 10,
    "ligue 1": 9, "fra.1": 9,
    "ucl": 2, "uefa.champions": 2, "champions league": 2, "uefa champions league": 2,
    "mls": 19, "usa.1": 19
  };
  function leagueImage(url) {
    if (!url || mediaFailed[url]) return "";
    return '<span class="league-logo" aria-hidden="true"><img data-league-logo src="' + esc(url) + '" alt="" loading="lazy" decoding="async" referrerpolicy="no-referrer"></span>';
  }
  function soccerBall() {
    return '<svg class="league-soccer" viewBox="0 0 24 24" aria-hidden="true" focusable="false" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round"><circle cx="12" cy="12" r="9.5"/><path d="m12 7.2 4.2 3-1.6 4.9H9.4l-1.6-4.9L12 7.2Z" fill="currentColor"/><path d="M12 7.2V2.6m4.2 7.6 4.9-1.6m-6.5 6.5 3.1 4.2m-8.4-4.2-3.1 4.2m1.5-9.1-4.9-1.6"/></svg>';
  }
  function soccerLeagueLogo(league) {
    var key = String(league || "").toLowerCase();
    var id = Object.prototype.hasOwnProperty.call(SOCCER_LEAGUE_IDS, key) ? SOCCER_LEAGUE_IDS[key] : null;
    return id ? leagueImage("https://a.espncdn.com/i/leaguelogos/soccer/500/" + id + ".png") : "";
  }
  function gameSoccerLogo(g) {
    var sc = (g && g.soccer) || {};
    return soccerLeagueLogo(sc.league_code || (g && g.league_code)) || soccerLeagueLogo(sc.league) || soccerLeagueLogo(sc.league_name);
  }
  function sportLogo(s, g) {
    s = String(s || "").toLowerCase();
    if (s === "soccer") return (g && gameSoccerLogo(g)) || soccerBall();
    return Object.prototype.hasOwnProperty.call(LEAGUE_LOGOS, s) ? leagueImage(LEAGUE_LOGOS[s]) : "";
  }
  function rowLeague(g) {
    return '<span class="row-league">' + sportLogo(g.sport, g) + '<span>' + esc(isSoccer(g.sport) ? ((g.soccer || {}).league_code || "Soccer") : sportLabel(g.sport)) + '</span></span>';
  }

  function pills(tabs) {
    function pillLogo(attrs) {
      var act = /data-act="([^"]+)"/.exec(attrs), m;
      if (!act) return "";
      if (act[1] === "game-filter") {
        m = /data-sport="([^"]+)"/.exec(attrs);
        return m && !/data-scope="saved"/.test(attrs) ? sportLogo(m[1]) : "";
      }
      if (["result-sport", "team-sport", "pv-sport"].indexOf(act[1]) !== -1) {
        m = /data-k="([^"]+)"/.exec(attrs);
        return m ? sportLogo(m[1]) : "";
      }
      return "";
    }
    return '<div class="toolbar"><div class="scroll-wrap pills-wrap"><div class="pills" role="group" aria-label="Sport">' + tabs.map(function (t) {
      return '<button type="button" class="pill' + (t[2] ? " active" : "") + '" ' + t[1] + ' aria-pressed="' + !!t[2] + '">' + pillLogo(t[1]) + t[0] + "</button>";
    }).join("") + '</div><span class="scroll-cue left" aria-hidden="true">‹</span><span class="scroll-cue right" aria-hidden="true">›</span></div></div>';
  }
  function pagePills(act, cur, all) {
    return pills((all ? ["all"] : []).concat(sportList()).map(function (x) { return [x === "all" ? "All" : sportLabel(x), 'data-act="' + act + '" data-k="' + x + '"', x === cur]; }));
  }
  // College totals recorded days ahead, while the opening number is still up. Being tested, not plays.
  function earlyCollege() {
    var W = (state.data || {}).price_watch || {}, now = Date.now(), k = playKinds()["early:ncaab"] || {}, need = (k.need || [100])[0];
    var list = (((W.aside || {}).latest) || []).filter(function (b) { return b.kind === "early" && b.sport === "ncaab" && b.status === "open" && Date.parse(b.start_utc) > now; }).sort(function (x, y) { return Date.parse(x.start_utc) - Date.parse(y.start_utc) || Math.abs(y.ours - y.open) - Math.abs(x.ours - x.open); });
    if (!list.length) return "";
    var item = function (b) { return "<li><span><b>" + esc(String(b.matchup || "").replace(" @ ", " at ")) + ": " + esc(titleCase(b.side)) + " " + lineFmt(b.line) + "</b><small>" + esc(calendarDate(b.start_utc)) + " · we have " + fixed(b.ours, 1) + ", it opened at " + lineFmt(b.open) + '</small></span><span class="end"><b>' + american(b.price) + "</b><small>" + esc(b.book || "") + "</small></span></li>"; };
    return '<section class="card early-college"><h2>Early totals we\'re testing</h2><p class="section-note">Our total is 5 or more points from where the line opened. That won 56% to 60% in each of the last three seasons, if you got the opening number. These become plays if they hold up at prices we can really get: ' + Math.min(k.n || 0, need) + " of " + need + ' checked so far.</p><ul class="lines">' + list.slice(0, 5).map(item).join("") + "</ul>" + (list.length > 5 ? foldIn("early-college", (list.length - 5) + " more", '<ul class="lines">' + list.slice(5).map(item).join("") + "</ul>") : "") + "</section>";
  }
  // Coming games where our number was far from the first line and the line has hardly moved (model/early_record.py). Being tested, never a play.
  function earlyLines(sport) {
    var E = state.earlyLines || {}, now = Date.now(), R = E.record || {}, name = { total: "totals", spread: "spreads" };
    var list = (E.watch || []).filter(function (x) { return (sport === "all" || x.sport === sport) && Date.parse(x.start_utc) > now && (!x.checked || now - Date.parse(x.checked) <= 10800000); });
    var fresh = Object.keys(R).filter(function (k) { return /:fresh$/.test(k) && (sport === "all" || k.indexOf(sport + ":") === 0); }).map(function (k) {
      var r = R[k], p = k.split(":"), study = (E.studies || {})[k], a = study && study.all;
      var summary = sportLabel(p[0]) + " " + (name[p[1]] || p[1]) + " · " + recordText(r);
      if (!a) return summary;
      var cv = a.closing_value, checks = a.checked_again;
      return summary + " · " + study.phase + " · return " + signedPct(a.return.mean) +
        (cv.n ? " · closing value " + signedPct(cv.mean) + " across " + cv.n + " lines on " + cv.days + " game days" : " · no closing comparison yet") +
        (checks ? " · same line at −115 or better on " + a.available_again + " of " + checks + " rechecks (median wait " + fixed(a.median_minutes_to_next_check, 0) + " min)" : " · no recheck yet");
    });
    if (!list.length && !fresh.length) return "";
    var num1 = function (x, v) { return x.market === "total" ? lineFmt(v) : v === 0 ? "even" : (v > 0 ? x.home : x.away) + " −" + lineFmt(Math.abs(v)); };
    var item = function (x) {
      return '<li><span><b>' + esc(x.away + " at " + x.home) + ": " + esc(x.market === "total" ? x.side + " " + lineFmt(x.now) : x.side + (x.side === x.home ? spreadFmt(-x.now).replace(/^/, " ") : spreadFmt(x.now).replace(/^/, " "))) + "</b><small>" + esc(sportLabel(x.sport) + " · " + calendarDate(x.start_utc)) + " · we have " + esc(num1(x, Math.round(x.ours * 10) / 10)) + (x.fresh ? " · new line observed" : " · opening time unknown") + (x.book ? " · " + esc(x.book) + " " + american(x.price) : "") + '</small></span><span class="end"><b>' + fixed(x.gap, 1) + "</b><small>points apart</small></span></li>";
    };
    return fold("early-lines", "Early lines", "Testing, not plays" + (list.length ? " · " + list.length + " now" : ""), '<p class="muted small">We only count a new line if we checked that game and market within three hours before it appeared. We track prices of −115 or better. Prices can change between checks. Closing value estimates how the first price compared with the market just before the game.</p>' +
      (list.length ? '<ul class="lines">' + list.slice(0, 12).map(item).join("") + "</ul>" : '<p class="muted">None right now.</p>') + '<p class="muted small">' + (fresh.length ? "New lines with a recorded price · " + fresh.map(esc).join(".<br>") + "." : "No finished games yet from lines we saw go up.") + "</p>");
  }
  function noGames(sport) {
    var next = (state.data.upcoming || []).filter(function (u) { return u.sport === sport; })[0], month = new Date().getMonth();
    return '<div class="empty">' + (next ? "No " + sportLabel(sport) + " games today. Next: " + esc(next.matchup) + ", " + esc(next.start_time_et || "") + "." :
      sport === "mlb" && (month >= 10 || month <= 1) ? "MLB is in its offseason. Games return in the spring." : "No " + sportLabel(sport) + " games on the schedule right now.") +
      '<br><button class="details-link" type="button" data-act="view" data-v="stats">See ' + sportLabel(sport) + " team stats</button></div>";
  }
  // ---------- Browse games by day (Eastern time) ----------
  function calendarDate(t) {
    try {
      var d = new Date(t), opts = { timeZone: "America/New_York", weekday: "short", month: "short", day: "numeric" };
      var year = function (x) { return new Intl.DateTimeFormat("en-US", { timeZone: "America/New_York", year: "numeric" }).format(x); };
      if (year(d) !== year(new Date())) opts.year = "numeric";
      return new Intl.DateTimeFormat("en-US", opts).format(d);
    } catch (e) { return ""; }
  }
  function scheduledTime(u) {
    if (u.start_utc && isFinite(Date.parse(u.start_utc))) return u.start_utc;
    var m = /^(Mon|Tue|Wed|Thu|Fri|Sat|Sun)\s+([A-Z][a-z]{2})\s+(\d{1,2}),?\s+(?:(\d{4})\s+)?(\d{1,2}):(\d{2})\s*(AM|PM)/i.exec(String(u.start_time_et || ""));
    if (!m) return "";
    var month = ["jan","feb","mar","apr","may","jun","jul","aug","sep","oct","nov","dec"].indexOf(m[2].toLowerCase());
    if (month < 0) return "";
    var base = Date.parse((state.data && state.data.meta && state.data.meta.generated_at_et) || "");
    if (!isFinite(base)) base = Date.now();
    var year = Number(etDay(base).slice(0, 4)), day = Number(m[3]);
    var candidates = (m[4] ? [Number(m[4])] : [year - 1, year, year + 1]).filter(function (y) {
      var d = new Date(Date.UTC(y, month, day));
      return d.getUTCMonth() === month && d.getUTCDate() === day && ["Sun","Mon","Tue","Wed","Thu","Fri","Sat"][d.getUTCDay()].toLowerCase() === m[1].toLowerCase();
    }).sort(function (a, b) { return Math.abs(Date.UTC(a, month, day) - base) - Math.abs(Date.UTC(b, month, day) - base); });
    if (!candidates.length) return "";
    var hour = Number(m[5]) % 12 + (m[7].toUpperCase() === "PM" ? 12 : 0);
    var wall = Date.UTC(candidates[0], month, day, hour, Number(m[6]));
    function offset(ms) {
      var parts = {};
      new Intl.DateTimeFormat("en-US", { timeZone: "America/New_York", year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23" })
        .formatToParts(new Date(ms)).forEach(function (p) { parts[p.type] = Number(p.value); });
      return Date.UTC(parts.year, parts.month - 1, parts.day, parts.hour, parts.minute, parts.second) - ms;
    }
    var t = wall - offset(wall);
    t = wall - offset(t);
    return new Date(t).toISOString();
  }
  function previewTeam(sport, value) {
    var list = (state.teams && state.teams.sports && state.teams.sports[sport] && state.teams.sports[sport].teams) || [];
    var v = String(value || "").trim();
    var t = list.filter(function (x) { return x.abbr === v; })[0] ||
      list.filter(function (x) { return x.name === v || x.short === v; })[0] ||
      (!COLLEGE[sport] ? teamStats(sport, canonTeam(sport, v)) : null);
    return t ? Object.assign({}, t, { abbr: t.abbr, name: t.name || t.short || v }) : { abbr: v, name: v };
  }
  function scheduledGames() {
    var by = Object.create(null);
    games().concat(aheadGames()).forEach(function (g) { if (g && g.away && g.home) by[gameKey(g)] = g; });
    ((state.data && state.data.recent) || []).forEach(function (g) {
      if (g && g.away && g.home && !by[gameKey(g)]) by[gameKey(g)] = g;
    });
    ((state.collegeAhead && state.collegeAhead.games) || []).forEach(function (c) {
      if (!c || !c.away || !c.home) return;
      var id = gameKey(c);
      if (by[id]) return;
      by[id] = Object.assign({}, c, { previewOnly: true,
        away: Object.assign(previewTeam(c.sport, c.away.abbr), c.away),
        home: Object.assign(previewTeam(c.sport, c.home.abbr), c.home) });
    });
    ((state.data && state.data.upcoming) || []).forEach(function (u) {
      if (!u || !u.sport || u.event_id == null || by[gameKey(u)]) return;
      var text = String(u.matchup || ""), event = "", parts;
      if (isUfc(u.sport)) {
        var m = /^(.*?)\s+vs\.?\s+(.*?)(?:\s+\((.*)\))?$/i.exec(text);
        parts = m ? [m[1], m[2]] : [text, "TBD"];
        event = m && m[3] || "";
      } else parts = text.split(" @ ");
      if (parts.length !== 2) return;
      by[gameKey(u)] = { sport: u.sport, event_id: u.event_id, previewOnly: true,
        away: previewTeam(u.sport, parts[0]), home: previewTeam(u.sport, parts[1]),
        start_utc: scheduledTime(u), start_time_et: u.start_time_et || "",
        proj: {}, markets: [], ufc: event ? { event_name: event } : undefined };
    });
    return Object.keys(by).map(function (k) { return by[k]; });
  }
  function scheduledPreview(id) {
    return scheduledGames().filter(function (g) { return g.previewOnly && gameKey(g) === id; })[0] || null;
  }
  function dayMatches(g) {
    if (state.sport !== "all" && g.sport !== state.sport) return false;
    if (state.sport === "soccer" && state.soccerLeague !== "all" && ((g.soccer || {}).league_code || "") !== state.soccerLeague) return false;
    return true;
  }
  function futureDayGames() {
    var today = etDay(Date.now());
    return scheduledGames().filter(function (g) {
      return dayMatches(g) && isFinite(Date.parse(g.start_utc)) && etDay(g.start_utc) > today;
    }).sort(function (a, b) { return Date.parse(a.start_utc) - Date.parse(b.start_utc); });
  }
  function selectedSlateDay() {
    var d = state.slateDay;
    if (!d || state.scope !== "all" || d <= etDay(Date.now())) return "";
    return d;
  }
  function dayPicker() {
    var today = etDay(Date.now()), counts = Object.create(null), future = futureDayGames();
    future.forEach(function (g) { var d = etDay(g.start_utc); counts[d] = (counts[d] || 0) + 1; });
    var selected = selectedSlateDay();
    if (selected && !counts[selected]) counts[selected] = 0;
    var days = Object.keys(counts).sort();
    if (!days.length) return "";
    var tomorrowDate = new Date(today + "T12:00:00Z");
    tomorrowDate.setUTCDate(tomorrowDate.getUTCDate() + 1);
    var tomorrow = tomorrowDate.toISOString().slice(0, 10);
    function button(d) {
      var active = (selected || today) === d;
      var date = d + "T17:00:00Z";
      var label = d === today ? "Today" : d === tomorrow ? "Tomorrow" : dayName(date).slice(0, 3);
      var md = shortDay(d);
      if (d.slice(0, 4) !== today.slice(0, 4)) md += ", " + d.slice(0, 4);
      return '<button type="button" class="day-option' + (active ? " active" : "") + '" data-act="slate-day" data-k="' + esc(d) + '" aria-pressed="' + active + '" aria-label="' + esc(dayTitle(date)) + '"><b>' + esc(label) + "</b><small>" + esc(md) + "</small></button>";
    }
    return '<div class="day-picker" role="group" aria-label="Choose a day">' + [today].concat(days).map(button).join("") + "</div>";
  }
  function previewName(g, t) {
    if (isUfc(g.sport)) return t.name || t.abbr || "TBD";
    if (isSoccer(g.sport)) return matchName(g, t);
    return t.name || t.short || t.abbr || "TBD";
  }
  function previewCard(g) {
    var n = numbers(g), facts = [];
    if (!isUfc(g.sport) && num(n.margin) && num(n.total)) {
      facts.push(["Russdex score", fixed((n.total - n.margin) / 2, 1) + " – " + fixed((n.total + n.margin) / 2, 1)]);
    } else if (num(n.total)) facts.push([isUfc(g.sport) ? "Russdex rounds" : "Russdex total", fixed(n.total, 1)]);
    if (num(n.win)) {
      var fav = n.win >= .5 ? g.home : g.away;
      if (!isSoccer(g.sport)) facts.push(["Russdex win chance", fav.abbr + " " + pct(Math.max(n.win, 1 - n.win), 0)]);
    }
    if (num(n.line) && !isUfc(g.sport) && !isSoccer(g.sport)) facts.push(["Market spread", favLine(g, n.line)]);
    if (num(n.tline)) facts.push(["Market total", lineFmt(n.tline)]);
    function side(t) {
      return '<span class="preview-team">' + matchLogo(g, t, "preview-logo") + "<b>" + esc(previewName(g, t)) + "</b>" + (t.record ? "<small>" + esc(t.record) + "</small>" : "") + "</span>";
    }
    return '<button type="button" class="preview-card" data-act="note" data-id="' + esc(gameKey(g)) + '" aria-label="' + esc("Preview " + previewName(g, g.away) + (isUfc(g.sport) ? " vs " : " at ") + previewName(g, g.home)) + '">' +
      '<span class="preview-top">' + sportTag(g.sport, g) + "<span>" + esc(when(g)) + (isFinite(Date.parse(g.start_utc)) ? " ET" : "") + "</span></span>" +
      '<span class="preview-teams">' + side(g.away) + '<span class="preview-at">' + (isUfc(g.sport) || g.neutral ? "vs" : "at") + "</span>" + side(g.home) + "</span>" +
      (facts.length ? '<span class="preview-facts">' + facts.map(function (f) { return "<span><small>" + esc(f[0]) + "</small><b>" + esc(f[1]) + "</b></span>"; }).join("") + "</span>" : "") +
      '<span class="preview-open">View preview ›</span></button>';
  }
  function renderFutureDay(html, day) {
    var list = futureDayGames().filter(function (g) { return etDay(g.start_utc) === day; });
    html += '<header class="lead day-heading"><h1>' + esc(dayTitle(day + "T17:00:00Z") + (day.slice(0, 4) !== etDay(Date.now()).slice(0, 4) ? ", " + day.slice(0, 4) : "")) + "</h1><p>" +
      list.length + " " + (list.length === 1 ? "game" : "games") + ". Tap one for a preview.</p></header>";
    if (!list.length) return html + '<div class="empty">No games published for this day and sport.</div>' + glossary() + HELPLINE;
    var full = list.filter(function (g) { return !g.previewOnly; }), early = list.filter(function (g) { return g.previewOnly; });
    if (full.length) {
      var groups = [["Upcoming", full.filter(function (g) { return !isFinal(g); })], ["Live", []], ["Final", full.filter(isFinal)]];
      var filtered = applySlateSortFilter(groups);
      var count = filtered[0][1].length + filtered[2][1].length;
      html += slateControlsBar(full.length, count);
      if (filtered[0][1].length) html += longBoard("", filtered[0][1], "Upcoming");
      if (filtered[2][1].length) html += longBoard("Final", filtered[2][1], "Final");
      if (!count) html += '<div class="empty">No games match that filter. <button type="button" class="text-link" data-act="slate-filter" data-k="all">Show all ' + full.length + " games</button></div>";
    }
    var limit = state.open["day:" + day] ? early.length : 30;
    if (early.length) html += (full.length ? "<h2>More games</h2>" : "") + '<div class="preview-list">' + early.slice(0, limit).map(previewCard).join("") + "</div>";
    if (limit < early.length) html += '<p class="more-games"><button type="button" class="btn" data-act="open" data-id="day:' + esc(day) + '">Show all ' + early.length + " games</button></p>";
    return html + glossary() + HELPLINE;
  }
  function renderScheduledPreview(g) {
    var sport = g.sport, n = numbers(g), title = previewName(g, g.away) + (isUfc(sport) ? " vs " : " at ") + previewName(g, g.home);
    function team(t) {
      var known = teamKnown(sport, t.abbr);
      var inner = matchLogo(g, t, "detail-logo") + "<b>" + esc(previewName(g, t)) + "</b>";
      return "<span>" + (known ? teamLink(sport, t.abbr, inner, "inline-team") : inner) + "</span>";
    }
    var html = backBar() + '<h1 class="offscreen">' + esc(title) + '</h1><section class="game-page scheduled-preview" data-game="' + esc(gameKey(g)) + '"><p class="game-when">' + sportTag(sport, g) + "<b>" + esc(when(g)) + (isFinite(Date.parse(g.start_utc)) ? " ET" : "") + "</b></p>" +
      '<div class="row-detail"><div class="detail-matchup">' + team(g.away) + "<small>" + (isUfc(sport) ? "VS" : "@") + "</small>" + team(g.home) + "</div>";
    if (g.ufc && g.ufc.event_name) html += '<p class="section-note">' + esc(g.ufc.event_name) + "</p>";
    var rows = [];
    if (!isUfc(sport) && num(n.margin) && num(n.total)) {
      rows.push(["Projected score", previewName(g, g.away) + " " + fixed((n.total - n.margin) / 2, 1) + " – " + fixed((n.total + n.margin) / 2, 1) + " " + previewName(g, g.home), "—"]);
    } else if (num(n.margin)) rows.push(["Spread", favLine(g, -n.margin), num(n.line) ? favLine(g, n.line) : "—"]);
    if (num(n.total)) rows.push(["Total", fixed(n.total, 1), num(n.tline) ? lineFmt(n.tline) : "—"]);
    else if (num(n.tline)) rows.push(["Total", "—", lineFmt(n.tline)]);
    if (num(n.line)) rows.push(["Spread", num(n.margin) ? favLine(g, -n.margin) : "—", favLine(g, n.line)]);
    if (num(n.win) || num(n.mwin)) {
      [g.away, g.home].forEach(function (t, i) {
        var p = g.proj || {}, ml = marketOf(g, "moneyline"), c = ml.consensus || {};
        var ours = i ? n.win : num(p.away_win_prob) ? p.away_win_prob : !isSoccer(sport) && num(n.win) ? 1 - n.win : null;
        var market = i ? n.mwin : c.fair_prob_a;
        rows.push([previewName(g, t) + " to win", num(ours) ? pct(ours, 0) : "—", num(market) ? pct(market, 0) : "—"]);
      });
    }
    if (rows.length) html += '<section class="analysis-card"><h3>Early preview</h3><table class="odds"><thead><tr><th></th><th scope="col">Russdex</th><th scope="col">Market</th></tr></thead><tbody>' +
      rows.map(function (r) { return '<tr><th scope="row">' + esc(r[0]) + "</th><td>" + esc(r[1]) + "</td><td>" + esc(r[2]) + "</td></tr>"; }).join("") + "</tbody></table></section>";
    else html += '<section class="analysis-card"><h3>Early preview</h3><p>Russdex hasn\'t published a forecast for this game yet. ' + (isUfc(sport) ? "We add fights once the full card is set." : sport === "ncaab" ? "Smaller college games get one once sportsbooks post a line." : "It should show up within the hour.") + '</p></section>';

    var mv = g.movement || {}, moves = [];
    if (num(mv.spread_open) && num(mv.spread_now)) moves.push("Spread opened at " + favLine(g, mv.spread_open) + (mv.spread_open === mv.spread_now ? " and hasn't changed." : " and is now " + favLine(g, mv.spread_now) + "."));
    if (num(mv.total_open) && num(mv.total_now)) moves.push("Total opened at " + lineFmt(mv.total_open) + (mv.total_open === mv.total_now ? " and hasn't changed." : " and is now " + lineFmt(mv.total_now) + "."));
    if (moves.length) html += '<section class="analysis-card"><h3>Line movement</h3><ul class="recap-lines">' + moves.map(function (m) { return "<li>" + esc(m) + "</li>"; }).join("") + "</ul></section>";

    var stats = [g.away, g.home].map(function (t) { return teamStats(sport, t.abbr) || teamStats(sport, canonTeam(sport, t.abbr)); });
    if (!isUfc(sport) && stats.some(Boolean)) {
      var unit = sport === "nhl" || isSoccer(sport) ? "goals" : sport === "mlb" ? "runs" : "points";
      html += '<section class="analysis-card"><h3>Season so far</h3><div class="preview-season">' + [g.away, g.home].map(function (t, i) {
        var s = stats[i];
        if (!s) return '<div><h4>' + esc(previewName(g, t)) + '</h4><p class="muted small">No team stats published.</p></div>';
        var parts = [];
        if (s.record) parts.push("Record: " + s.record);
        if (num(s.scored)) parts.push("Scores " + fixed(s.scored, 1) + " " + unit + " a game");
        if (num(s.allowed)) parts.push("Allows " + fixed(s.allowed, 1) + " " + unit + " a game");
        var page = teamPageOf(sport, t.abbr), recent = ((page && page.games) || []).filter(function (x) { return Array.isArray(x) && x[0] < etDay(Date.now()) && num(x[3]) && num(x[4]); }).slice(-5);
        return "<div><h4>" + esc(previewName(g, t)) + "</h4>" + parts.map(function (p) { return "<p>" + esc(p) + "</p>"; }).join("") +
          (recent.length ? "<p>Last " + recent.length + ": " + esc(recent.map(function (x) { return x[3] > x[4] ? "W" : x[3] < x[4] ? "L" : "T"; }).join(" ")) + "</p>" : "") + "</div>";
      }).join("") + "</div></section>";
    }
    var books = [];
    (g.markets || []).forEach(function (m) {
      (m.books || []).forEach(function (b) {
        if (!b) return;
        var vals = ["a", "b"].map(function (side) {
          var q = b[side]; if (!q) return "";
          var label = m.market === "total" ? (side === "a" ? "Over" : "Under") : side === "a" ? g.away.abbr : g.home.abbr;
          return label + (num(q.line) ? " " + (m.market === "spread" ? spreadFmt(q.line) : lineFmt(q.line)) : "") + (num(q.price) ? " (" + american(q.price) + ")" : "");
        }).filter(Boolean);
        if (vals.length) books.push("<li><span><b>" + esc(b.book || "Book") + " · " + esc(m.market === "total" ? "Total" : m.market === "spread" ? "Spread" : "Winner") + "</b><small>" + esc(vals.join(" / ")) + "</small></span></li>");
      });
    });
    if (books.length) html += fold("preview-books:" + gameKey(g), "Sportsbook prices", "", '<ul class="lines">' + books.join("") + "</ul>");
    return html + "</div></section>";
  }

  function fiveRow(t, results) {
    var title = titleCase(t.side) + " " + lineFmt(t.line) + " " + statName(t.stat);
    var price = american(t.price) + " · " + t.book, grade = { W: "Won", L: "Lost", V: "Void", P: "Push" }[t.status];
    var note = grade ? grade + (num(t.result) ? " · " + t.result + " " + statName(t.stat) : " · " + t.reason) :
      (Date.parse(t.start) <= Date.now() ? "Awaiting result" : "Locked");
    if (!results && !grade && Date.parse(t.start) > Date.now()) {
      var row = (((state.props || {}).games || {})[t.game] || {})[t.player];
      var market = row && row.stats && row.stats[t.stat];
      var quote = market && (market.books || []).find(function (b) { return b.book === t.book && b.line === t.line; });
      note = !mine(t.book) ? "Outside your books" : !quote || !num(quote[t.side]) || !(propsMinutes() <= 15) ? "Price unconfirmed" :
        americanToDecimal(quote[t.side]) < americanToDecimal(t.limit) ? "Below price limit" : "Last seen " + american(quote[t.side]);
    }
    return '<li><div class="five-head"><b>' + esc("#" + t.rank + " " + t.player) + '</b><span>' + esc(note) + '</span></div>' +
      '<div>' + esc(title + " · " + price) + '</div><small>' + esc(t.away + " at " + t.home + " · Locked " + formatET(t.entry)) +
      '</small><small>' + esc("Model " + lineFmt(t.proj) + " · Adjusted chance " + pct(t.probability) + " vs " + pct(t.peers) +
        " at other books · Limit " + american(t.limit)) + (num(t.cv) ? " · Closing value " + signedPct(t.cv) : "") + '</small></li>';
  }

  function dailyFive(sport, results) {
    var d = state.dailyFive;
    if (!d || !d.records || !d.records[sport]) return "";
    var r = d.records[sport], list = (results ? d.recent : d.day === etDay(Date.now()) ? d.today : []).filter(function (t) { return sport === "all" || t.sport === sport; });
    var title = results ? "Top 5 record" : "Today's Top 5";
    var html = '<section class="daily-five"><div class="five-head"><h2>' + title + '</h2><span>Testing</span></div>';
    var rows = '<ul>' + list.map(function (t) { return fiveRow(t, results); }).join("") + '</ul>';
    if (!results) {
      var reason = list.length ? rows : '<p>No picks locked here yet.</p>';
      return html + '<p>Up to five NBA and NHL props across all books. We lock picks on the first fresh update within an hour of 11 am, 5:30 pm and 8:30 pm ET.</p>' +
        reason +
        '<button type="button" class="five-record" data-act="top5"><span><small>Record</small><b>' + esc(r.w + r.l + r.p ? recordText(r) + " · " + (r.units > 0 ? "+" : "") + fixed(r.units, 2) + " units" : "No results yet") + '</b></span><span>See all picks →</span></button></section>';
    }
    html += '<b class="five-total">' + esc(recordText(r) + " · " + (r.units > 0 ? "+" : "") + fixed(r.units, 2) + " units") + "</b>" + fiveDays(list) + '<p>' + esc(r.void + " void · Return " + signedPct(r.roi) +
        " · Closing value " + signedPct(r.cv) + " (" + r.closed + " comparisons)") + '</p><p>Since ' + esc(formatET(d.since)) +
        '. Each pick counts once at the locked price. No replacements. The full prop record is separate.</p></section>';
    return html + (list.length ? fold("five-history", "Recent locked picks", "Latest 50 across sports", '<div class="daily-five">' + rows + '</div>') : "");
  }
  // Wins and losses by day, newest first, from the picks the file still lists.
  function fiveDays(list) {
    var days = {}, order = [];
    list.forEach(function (t) { var i = "WLP".indexOf(t.status || "-"); if (i < 0) return; if (!days[t.day]) { days[t.day] = { w: 0, l: 0, p: 0 }; order.push(t.day); } days[t.day]["wlp"[i]]++; });
    order.sort().reverse();
    return order.length ? '<ul class="five-days" aria-label="Record by day">' + order.slice(0, 7).map(function (k) { return "<li><small>" + esc(shortDay(k)) + "</small><b>" + esc(recordText(days[k])) + "</b></li>"; }).join("") + "</ul>" : "";
  }
  function fiveAccuracy(sport) {
    var d = state.dailyFive;
    if (!d || !d.records || !d.records[sport]) return "";
    var groups = Object.keys(d.calibration).filter(function (k) { return sport === "all" || k.split(":")[0] === sport; }).sort();
    var body = '<p class="muted small">The first two-book forecast for each player and stat counts, including props outside the Top 5. We start with 25% of the model’s difference from the market and learn a weight after 100 results over 20 game days. Pushes and missing results are excluded. Lower Brier scores mean smaller probability errors. Ranges use game days and appear after 20 days.</p>';
    groups.forEach(function (k) {
      var a = d.calibration[k], b = a.brier, parts = k.split(":"), diff = a.brier_difference_range;
      body += '<h3>' + esc(sportLabel(parts[0]) + " " + statName(parts[1])) + '</h3><p class="small">' +
        esc(a.n + " results · " + a.days + " days · Model weight " + pct(a.weight, 0)) +
        '</p><p class="small">Brier scores · Market ' + fixed(b.market,4) + ' · Current ' + fixed(b.current,4) + ' · Adjusted ' + fixed(b.adjusted,4) + '</p>' +
        (diff ? '<p class="small">Adjusted minus market, 95% range · ' + fixed(diff[0],4) + " to " + fixed(diff[1],4) + '</p>' : "") +
        '<div class="table-scroll"><table class="data"><thead><tr><th>Over chance</th><th>Average</th><th>Hit rate</th><th>Count</th></tr></thead><tbody>' +
        Object.keys(a.bins).map(function (bin) {
          var x = a.bins[bin], range = x.actual_range;
          return '<tr><th>' + Number(bin) + "–" + (Number(bin)+5) + '%</th><td>' + pct(x.forecast) + '</td><td>' + pct(x.actual) +
            (range ? '<br><small>' + pct(Math.max(0,range[0])) + "–" + pct(Math.min(1,range[1])) + '</small>' : "") + '</td><td>' + esc(x.n) + '</td></tr>';
        }).join("") + '</tbody></table></div>';
    });
    return fold("five-calibration", "How accurate are our prop chances?", groups.length ? "Testing" : "Waiting for results", body);
  }

  function renderSlate() {
    var shown = filteredGames(), groups = [["Upcoming", []], ["Live", []], ["Final", []]], all = games(), plain = state.scope === "all";
    if (plain) shown = shown.concat(lateGames().filter(function (g) { return state.sport === "all" || g.sport === state.sport; }));
    if (plain && state.sport === "all") shown = shown.filter(function (g) { return g.sport !== "ncaab"; });      // up to 150 a day: they get their own tab
    if (plain) shown = shown.filter(function (g) { return !isFinite(Date.parse(g.start_utc)) || etDay(g.start_utc) <= etDay(Date.now()); });
    var ahead = {};
    shown = shown.filter(function (g) { if (!laterCard(g)) return true; ahead[g.sport] = (ahead[g.sport] || 0) + 1; return false; });
    shown.forEach(function (g) { groups[isFinal(g) ? 2 : started(g) ? 1 : 0][1].push(g); });
    groups.forEach(function (x, i) { x[1].sort(function (a, b) { return ((Date.parse(a.start_utc) || 9e15) - (Date.parse(b.start_utc) || 9e15)) * (i === 2 ? -1 : 1); }); });
    var last = plain ? lastFinals(state.sport) : [], college = plain && state.sport === "all" ? all.filter(function (g) { return g.sport === "ncaab" && (!isFinite(Date.parse(g.start_utc)) || etDay(g.start_utc) <= etDay(Date.now())); }).length : 0, ncaa = COLLEGE[state.sport];
    if (state.sport === "soccer" && state.soccerLeague !== "all") last = last.filter(function (g) { return ((g.soccer || {}).league_code || "") === state.soccerLeague; });
    var tabs = ["all"].concat(sportList()).map(function (x) { return [x, "all", x === "all" ? "All" : sportLabel(x)]; });
    if (!plain || all.some(function (g) { return state.saved[gameKey(g)]; })) tabs.push(["all", "saved", "Saved"]);
    var n = plays(state.sport).length, html = pills(tabs.map(function (t) { return [t[2], 'data-act="game-filter" data-sport="' + t[0] + '" data-scope="' + t[1] + '"', state.sport === t[0] && state.scope === t[1]]; }));
    if (state.sport === "soccer") html += soccerLeagueStrip(all.filter(function (g) { return isSoccer(g.sport); }), state.soccerLeague, "soccer-league");
    // Views of the day, one at a time: the games, biggest gaps, best prices, injuries, and storylines.
    var view = plain && /^(gaps|lines|injuries|story)$/.test(state.pulseView) ? state.pulseView : "games";
    if (plain) html += pulseToggle();
    if (plain && view === "games") {
      html += dayPicker();
      var chosenDay = selectedSlateDay();
      if (chosenDay) return renderFutureDay(html, chosenDay);
      html += safely("Daily Top 5", function () { return dailyFive(state.sport, false); });
      if (state.sport === "all") html += '<div id="liveStrip">' + safely("Live picks", liveStrip) + "</div>";
    }
    if (view === "gaps") return html + safely("Biggest Russdex gaps", function () { return biggestGapsBlock(); }) + HELPLINE;
    if (view === "lines") return html + (safely("Best lines", function () { return bestLinesBlock(); }) || '<div class="empty">No lines to compare right now.</div>') + safely("Lines that could move", function () { return liTeaser(); }) + HELPLINE;
    if (view === "injuries") return html + safely("Injury board", function () { return injuryBoardBlock(); }) + HELPLINE;
    if (view === "story") return html + safely("Featured matchup", function () { return featuredMatchup(groups[0][1]); }) + safely("Around the games", function () { return aroundBlock(groups[0][1]); }) + safely("Slate pulse", function () { return pulseBlock(); }) + safely("Lines that could move", function () { return liTeaser(); }) + HELPLINE;
    html += safely("Watchlist", function () { return watchlistStrip(); });
    if (plain && ncaa && shown.length) html += '<header class="lead"><h1>' + titleCase(ncaa) + "</h1><p>Our independent projections come first. Compare them with the sportsbooks' lines. College predictions are still being validated.</p></header>" + booksLine(state.sport);
    else if (plain && groups[0][1].length) html += n ? '<header class="lead"><h1>Today\'s plays</h1><p>They fit rules we tested, but none is proven yet. <button type="button" class="text-link" data-act="view" data-v="results">See the record</button></p></header>' + playsBlock(state.sport, 3) + booksLine(state.sport) : '<header class="lead"><h1>Today\'s games</h1><p>' + (propsMinutes() > MAX_PRICE_AGE ? "The prices we have are too old to trust. Tap Refresh to try again." : "No tested plays right now.") + "</p></header>" + booksLine(state.sport);
    if (plain && state.sport === "ncaab") html += safely("Early college totals", function () { return earlyCollege(); });
    if (plain) html += safely("Early lines", function () { return earlyLines(state.sport); });
    if (plain && window.RussdexParlays && typeof window.RussdexParlays.renderEvSection === "function") {
      html += safely("+EV Parlays", function () {
        var pool = state.sport === "all" ? games() : games().filter(function (g) { return g.sport === state.sport; });
        var kinds = playKinds(), paused = {};
        Object.keys(kinds).forEach(function (k) { if (pausedKind(k)) paused[k] = 1; });
        return window.RussdexParlays.renderEvSection(pool.map(function (g) { return window.RussdexParlays.publishedGame ? window.RussdexParlays.publishedGame(g) : g; }), { snapshotAgeMin: snapshotAge(), pausedKinds: paused, props: parlayPublishedProps(state.props), propsAgeMin: parlayPublishedPropsAge() });
      });
    }
    var preFilterCount = shown.length;
    var filteredGroups = applySlateSortFilter(groups);
    var visibleCount = filteredGroups[0][1].length + filteredGroups[1][1].length + filteredGroups[2][1].length;
    if (preFilterCount > 0) html += slateControlsBar(preFilterCount, visibleCount);
    if (!preFilterCount) html += plain && state.sport !== "all" ? noGames(state.sport) : '<div class="empty">' + (plain ? "No games today." : "No saved games today.") + "</div>";
    else if (!visibleCount) html += '<div class="empty">No games match that filter. <button type="button" class="text-link" data-act="slate-filter" data-k="all">Show all ' + preFilterCount + " games</button></div>";
    [1, 0, 2].forEach(function (i) { if (filteredGroups[i][1].length) html += longBoard(filteredGroups[i][0] === "Upcoming" ? "Games" : filteredGroups[i][0], filteredGroups[i][1], filteredGroups[i][0]); });
    if (college) html += '<p class="more-games"><button class="btn" type="button" data-act="game-filter" data-sport="ncaab" data-scope="all">' + college + " college basketball " + (college === 1 ? "game" : "games") + "</button></p>";
    Object.keys(ahead).forEach(function (s) { html += '<p class="more-games"><button class="btn" type="button" data-act="game-filter" data-sport="' + s + '" data-scope="all">' + ahead[s] + " upcoming " + (isUfc(s) ? "UFC " + (ahead[s] === 1 ? "fight" : "fights") : "soccer " + (ahead[s] === 1 ? "match" : "matches")) + "</button></p>"; });
    if (last.length) html += foldIn("last", "Results from " + calendarDate(last[0].start_utc) + " (" + last.length + ")", longBoard("", last, "Final"));
    var up = plain ? futureDayGames() : [];
    if (up.length) html += '<details class="more upcoming"' + (state.open["m:up"] ? " open" : "") + '><summary data-act="more" data-id="up">Coming up next (' + up.length + ')</summary><div class="preview-list">' + up.slice(0, state.open.upAll ? up.length : 6).map(previewCard).join("") + "</div>" +
      (up.length > 6 ? '<button type="button" class="btn" data-act="open" data-id="upAll">' + (state.open.upAll ? "Show fewer" : "Show all " + up.length + " games") + "</button>" : "") + "</details>";
    if (plain) html += safely("Trend builder", function () { return fxTrend("today"); });
    return html + glossary() + HELPLINE;
  }
  function glossary() {
    return '<details class="more"' + (state.open["m:help"] ? " open" : "") + '><summary data-act="more" data-id="help">How to read this</summary><dl>' +
      [["Plays", "Bets that fit a rule we tested on past games: NBA and NHL props, and prices that beat the other sportsbooks. A play disappears if its line moves or the price drops too far."],
        ["Strength", "The color on each play runs from dark red (weakest) to dark green (strongest). It compares plays with each other. Even dark green isn't a sure thing."],
        ["−130 or better", "The worst odds still worth taking. −125 or +100 would be better than −130, and −140 would be worse. If your sportsbook pays less, pass."],
        ["Russdex", "Our independent projection. The sportsbooks' numbers are shown beside it. A gap between them is not a proven edge."],
        ["✓ and ✗", "On finished games, whether our side won the spread, the total and the game. If we said Bears by 6 and the line was Bears by 3.5, our side was the Bears −3.5."],
        ["College", "College football and basketball show our number, the line and every price, but no plays. Ratings come from scores and schedules, and basketball also counts transfers. For bowl games, the site reads three opt-out trackers through the day. If two agree a player is missing, he's listed, and a quarterback, runner or receiver also moves our number. Other injuries aren't in it."],
        ["Market", "The average chance across sportsbooks with their fee removed. It's hard to beat."]].map(function (x) { return "<dt>" + x[0] + "</dt><dd>" + x[1] + "</dd>"; }).join("") + "</dl></details>";
  }

  function tally(list) {
    var c = { spread: [0, 0], total: [0, 0], win: [0, 0], off: [0, 0, 0, 0], n: 0 };
    list.forEach(function (g) {
      var x = gradeGame(g), n = x.n;
      x.rows.forEach(function (r) { if (r.hit != null) c[r.k][r.hit ? 0 : 1]++; });
      if (num(n.margin) && num(n.total) && num(n.line) && num(n.tline)) { c.n++; [x.margin - n.margin, x.margin + n.line, x.total - n.total, x.total - n.tline].forEach(function (v, i) { c.off[i] += Math.abs(v); }); }
    });
    return c;
  }
  // While a game is on: the score beside our projection, and which side of the line it is on right now.
  function nowBlock(g) {
    var x = gradeGame({ sport: g.sport, away: g.away, home: g.home, proj: g.proj, markets: g.markets, result: { home_score: g.now.h, away_score: g.now.a } }), n = x.n, known = num(n.margin) && num(n.total), digits = points(g.sport) ? 0 : 1;
    function team(t, score, other, proj) { return '<tr class="team' + (score > other ? " won" : "") + '"><th scope="row"><span class="teamname">' + teamLink(g.sport, t.abbr, teamBadge(g.sport, t.abbr) + "<b>" + esc(matchName(g, t)) + "</b>", "inline-team") + "</span></th><td>" + score + "</td><td>" + (known ? fixed(proj, digits) : "—") + "</td></tr>"; }
    var now = { spread: x.margin ? (x.margin > 0 ? g.home : g.away).abbr + " by " + Math.abs(x.margin) : "Tied", total: String(x.total), win: x.margin ? (x.margin > 0 ? g.home : g.away).abbr : "Tied" };
    return '<table class="odds scores"><thead><tr><th></th><th scope="col">Now</th><th scope="col">We said</th></tr></thead><tbody>' + team(g.away, g.now.a, g.now.h, (n.total - n.margin) / 2) + team(g.home, g.now.h, g.now.a, (n.total + n.margin) / 2) + '</tbody></table><table class="odds graded"><thead><tr><th></th><th scope="col">We said</th><th scope="col">Line</th><th scope="col">Now</th></tr></thead><tbody>' +
      x.rows.map(function (r) { return '<tr><th scope="row">' + r.name + "</th><td>" + esc(r.said) + "</td><td>" + esc(r.line) + "</td><td>" + esc(now[r.k]) + "</td></tr>"; }).join("") + "</tbody></table>";
  }
  function finalsSummary(list) {
    var c = tally(list), rec = function (k) { return "<b>" + c[k][0] + "-" + c[k][1] + "</b>"; };
    return '<p class="section-note">Our side went ' + rec("spread") + " on spreads, " + rec("total") + " on totals and " + rec("win") + " picking winners. One day is mostly luck.</p>";
  }
  function allFinals() {
    var seen = {}, list = games().filter(isFinal).concat((state.data.recent || []).filter(function (g) { return isFinal(g) && g.away && g.home; }).map(function (g) { return Object.assign({}, g, { past: true }); }));
    return list.filter(function (g) { var k = gameKey(g); return seen[k] ? false : (seen[k] = true); }).sort(function (a, b) { return String(b.start_utc).localeCompare(String(a.start_utc)); });
  }

  // How far off our projections are, next to the sportsbooks' own lines. In plain units, folded away below the record.
  function accuracyBlock(sport) {
    var p = state.data.performance, prop = state.propResults && state.propResults.accuracy, sports = sport === "all" ? SPORTS : [sport], rows = [], n = 0;
    sports.forEach(function (s) {
      var x = p && p.sports && p.sports[s] && p.sports[s].last || {};
      [["spread", "margin", 1], ["total", "total", 1]].forEach(function (m) { var r = x[m[0]]; if (r && r.n) { rows.push([sportLabel(s) + " " + m[1], r.n, r.model_error, r.market_error, m[2]]); if (m[0] === "spread") n += r.n; } });
      var y = (prop && prop.by_sport || {})[s] || {};
      Object.keys(y).sort().forEach(function (k) { var r = y[k]; if (r.n) rows.push([sportLabel(s) + " " + statName(k), r.n, r.model_abs / r.n, r.line_abs / r.n, s === "nfl" ? 1 : 2]); });
    });
    return '<details class="more"' + (state.open["m:accuracy"] ? " open" : "") + '><summary data-act="more" data-id="accuracy">How close our projections are</summary>' + (rows.length ? '<table class="data"><thead><tr><th>Average miss</th><th>Results</th><th>Us</th><th>Line</th></tr></thead><tbody>' + rows.map(function (x) {
      return "<tr><td>" + esc(x[0]) + "</td><td>" + x[1] + '</td><td class="' + (x[2] < x[3] ? "best" : "") + '">' + fixed(x[2], x[4]) + '</td><td class="' + (x[3] < x[2] ? "best" : "") + '">' + fixed(x[3], x[4]) + "</td></tr>";
    }).join("") + '</tbody></table><p class="muted small">How far the final number landed from our last projection, and from the last sportsbook line. Smaller is better, and the closer one is highlighted.' + (n && n < 100 ? " Under 100 games, this is mostly luck." : "") + "</p>" : '<p class="muted small">Nothing graded yet.</p>') + "</details>";
  }
  function updatesBlock() {
    var meta = state.data.meta || {}, a = meta.automation || {}, age = snapshotAge(), bad = (a.feeds || []).filter(function (f) { return f.errors; });
    var rows = [["Our projections", formatET(meta.generated_at_et) + (age != null && age >= 90 ? " (running late)" : "")], ["Plays graded", state.propResults && state.propResults.updated_at ? formatET(state.propResults.updated_at) : "Not loaded yet"],
      ["Data sources", bad.length ? "Trouble with " + bad.map(function (f) { return sportLabel(f.sport); }).filter(function (x, i, l) { return l.indexOf(x) === i; }).join(", ") : "All working"]];
    return '<details class="more"' + (state.open["m:updates"] ? " open" : "") + '><summary data-act="more" data-id="updates">When this was updated</summary><table class="data"><tbody>' + rows.map(function (r) { return "<tr><td>" + esc(r[0]) + "</td><td>" + esc(r[1]) + "</td></tr>"; }).join("") + '</tbody></table><p class="muted small"><a class="text-link" href="https://github.com/russthebus417/sports-projections-model/actions/workflows/free-projections.yml">See every automatic update</a></p></details>';
  }

  // One section with bad data must never stop the rest of a page from opening.
  function safely(name, f) {
    try { return f(); } catch (e) {
      if (typeof console !== "undefined" && console.error) console.error(name, e);
      return '<section class="card"><p class="muted small">' + name + " couldn't load. Tap Refresh to try again.</p></section>";
    }
  }

  function collegeRosterResults(sport) {
    var r=(state.data.college_availability_validation||{})[sport];
    if (!r) return "";
    return '<section class="card"><h2>Do roster adjustments help?</h2><p class="muted small">'+r.games+' finished games with estimated player impacts, saved before kickoff or tipoff.</p>'+
      (r.games?'<div class="table-scroll"><table class="data"><thead><tr><th>Average error</th><th>Before</th><th>Adjusted</th></tr></thead><tbody>'+
        [["Margin (pts)","margin_error",1],["Total (pts)","total_error",1],["Win probability score","brier",3]].map(function(x){return '<tr><td>'+x[0]+'</td><td>'+fixed(r["baseline_"+x[1]],x[2])+'</td><td>'+fixed(r["adjusted_"+x[1]],x[2])+'</td></tr>';}).join("")+'</tbody></table></div>':'<p>Waiting for the first adjusted forecast to finish.</p>')+
      (r.replacement_study?'<p class="muted small">Replacement-aware margin test: '+r.replacement_study.games+' games · before '+fixed(r.replacement_study.replacement_baseline_margin_error,2)+' / adjusted '+fixed(r.replacement_study.replacement_margin_error,2)+' points average miss.</p>':'')+'<p class="muted small">Lower error is better. Experimental results are not proof of improvement, especially with small samples.</p></section>';
  }
  function forecastTrackerBlock(sport) {
    var tr=state.data.forecast_tracker||{}, sports=tr.sports||{}, pending=tr.pending||{}, selected=sport==="all"?SPORTS:[sport], rows=[];
    selected.forEach(function(s){var block=sports[s]||{}; [["margin","Margin miss"],["total","Total miss"],["win","Win chance error"]].forEach(function(item){var r=block[item[0]];if(s==="soccer"&&item[0]==="win"&&tr.soccer_winner_scoring!=="three_way_brier_half")return;if(r&&r.n) rows.push([s,item[1],r]);});});
    var wait=selected.reduce(function(n,s){return n+(pending[s]||0);},0);
    return '<section class="card forecast-tracker"><h2>Russdex tracker</h2><p class="section-note">First saved pregame forecasts, compared on the same finished games. Lower error is better.</p>'+
      (rows.length?'<div class="table-scroll"><table class="data tracker-table"><thead><tr><th>Prediction</th><th>Games</th><th>Russdex</th><th>Market</th></tr></thead><tbody>'+rows.map(function(x){
        var r=x[2], min=Math.min(r.model,r.market);
        function cell(k){return '<td class="'+(r[k]===min?'best':'')+'">'+fixed(r[k],2)+'</td>';}
        return '<tr><th scope="row">'+(sport==="all"?esc(sportLabel(x[0]))+'<small>':'')+esc(x[1])+(sport==="all"?"</small>":"")+'</th><td>'+r.n+'</td>'+cell("model")+cell("market")+'</tr>';
      }).join("")+'</tbody></table></div><p class="muted small">Margin and total compare the posted lines in score units. Win chance error is squared probability error × 100.</p>':'<p class="muted small">Waiting for the first newly recorded pregame comparisons to finish. Earlier forecasts aren’t recreated with today’s weights.</p>')+
      (wait?'<p class="muted small">'+wait+' recorded '+(wait===1?"game":"games")+' awaiting results.</p>':'')+'</section>';
  }
  function modelVersionBlock(sport) {
    var versions=(state.data.forecast_tracker||{}).by_model_version||{}, selected=sport==="all"?SPORTS:[sport], rows=[];
    selected.forEach(function(s){Object.keys(versions[s]||{}).sort().forEach(function(v){
      [["margin","Spread"],["total","Total"],["win","Winner"]].forEach(function(m){var r=versions[s][v][m[0]];if(s==="soccer"&&m[0]==="win"&&(state.data.forecast_tracker||{}).soccer_winner_scoring!=="three_way_brier_half")return;if(r&&r.n) rows.push([s,v,m[1],r]);});
    });});
    if (!rows.length) return "";
    return '<section class="card"><details class="more"><summary>Accuracy by Russdex version</summary><p class="section-note">Version recorded with the first pregame forecast for each market. Older records without a saved version remain unrecorded. Lower error is better.</p><div class="table-scroll"><table class="data"><thead><tr><th>Sport / version / market</th><th>Games</th><th>Russdex</th><th>Test mix</th><th>Market</th></tr></thead><tbody>'+rows.map(function(x){
      var r=x[3];return '<tr><th scope="row">'+esc(sportLabel(x[0])+" · "+x[2])+'<small>'+esc(x[1]==="unrecorded"?"Version not recorded":x[1])+'</small></th><td>'+r.n+'</td><td>'+fixed(r.model,2)+'</td><td>'+fixed(r.experimental,2)+'</td><td>'+fixed(r.market,2)+'</td></tr>';
    }).join("")+'</tbody></table></div><p class="muted small">Spread and total compare posted lines in score units; winner uses squared probability error × 100. Versions may have different game samples.</p></details></section>';
  }
  function weightStudyBlock(sport) {
    var tr=state.data.forecast_tracker||{}, study=tr.weight_study||{}, sports=study.sports||{}, weights=study.weights||TRIAL_WEIGHTS, selected=(sport==="all"?SPORTS:[sport]).filter(function(s){return sports[s]&&Object.keys(sports[s]).length;});
    var metrics=[["margin","Margin"],["total","Total"],["win","Win %"]];
    function table(s){
      var stats=Object.assign({},sports[s]);
      if(s==="soccer"&&tr.soccer_winner_scoring!=="three_way_brier_half")delete stats.win;
      function cell(m,w){var r=stats[m], values=r&&r.errors;if(!values||!num(values[w]))return '<td>—</td>';var min=Math.min.apply(null,weights.map(function(k){return values[k];}).filter(num));return '<td class="'+(values[w]===min?'best':'')+'">'+fixed(values[w],2)+'</td>';}
      return '<div class="table-scroll"><table class="data weight-table"><thead><tr><th>Russdex weight</th>'+metrics.map(function(m){return '<th>'+m[1]+'<small>'+((stats[m[0]]||{}).n||0)+' games</small></th>';}).join("")+'</tr></thead><tbody>'+weights.map(function(w){return '<tr class="'+(w===15?'experimental-emphasis':'')+'"><th scope="row">'+w+'%'+(w===15?' <small>test</small>':w===0?' <small>market</small>':w===100?' <small>Russdex</small>':'')+'</th>'+metrics.map(function(m){return cell(m[0],w);}).join("")+'</tr>';}).join("")+'</tbody></table></div>';
    }
    return '<section class="card weight-study"><h2>Weight experiment</h2><p class="section-note">Seven fixed blends, calculated from the same saved pregame forecasts. Lower error is better. The 15% one is the test mix.</p>'+
      (selected.length?selected.map(function(s,i){return sport==="all"?'<details class="more weight-sport"'+(i===0?' open':'')+'><summary>'+esc(sportLabel(s))+'</summary>'+table(s)+'</details>':table(s);}).join(""):'<p class="muted small">Waiting for saved pregame forecasts to finish. Every weight will be graded on the same games.</p>')+
      '<p class="muted small">Margin and total are average score-unit misses. Win % is squared probability error × 100. Lower is better; small samples can mislead. No weight changes automatically, and these are not posted plays.</p></section>';
  }
  // ----- Results: visual comparison of saved pregame forecasts and sportsbooks -----
  var RC_MARKETS = { margin: "Spread", total: "Total", win: "Winner" };
  function rcMarkets() {
    var m = state.resultMarket;
    return RC_MARKETS[m] ? [m] : ["margin", "total", "win"];
  }
  function rcProb(v) { return num(v) && v >= 0 && v <= 1; }
  function rcLoss(m, p, y) {
    if (Array.isArray(p)) return 50 * p.reduce(function (sum, v, i) { return sum + Math.pow(v - (i === y ? 1 : 0), 2); }, 0);
    return m === "win" ? 100 * (p - y) * (p - y) : Math.abs(p - y);
  }
  function rcBlend(m, model, market, w) {
    return Array.isArray(model) ? soccerBlend(model, market, w) : forecastBlend(model, market, w, m === "win");
  }
  function rcWho(a, b) { return !num(a) || !num(b) ? "none" : Math.abs(a - b) < 1e-9 ? "tie" : a < b ? "model" : "books"; }
  function rcFmt(m, v) { return num(v) ? fixed(v, m === "win" ? 2 : 1) : "—"; }
  function rcCount(n, one, many) { return n + " " + (n === 1 ? one : (many || one + "s")); }
  function rcData(sport) {
    var finals = allFinals().filter(function (g) { return g && g.home && g.away && (sport === "all" || g.sport === sport); });
    var rows = [], excluded = 0;
    finals.forEach(function (g) {
      var start = Date.parse(g.start_utc), cap = g.snapshot_captured_at;
      if (g.carried_snapshot || (cap && (!isFinite(Date.parse(cap)) || !isFinite(start) || Date.parse(cap) >= start)) ||
          (g.pricedAt && (!isFinite(start) || g.pricedAt >= start))) { excluded++; return; }
      var n = numbers(g), h = g.result.home_score, a = g.result.away_score;
      var soccer = isSoccer(g.sport), probs = soccer ? soccerWinnerProbs(g) : null;
      var pairs = isUfc(g.sport) ? {
        margin: [null, null, null],
        total: [n.total, n.tline, num(g.result.total_rounds) ? g.result.total_rounds : null],
        win: [n.win, n.mwin, h === a ? null : h > a ? 1 : 0]
      } : soccer ? {
        margin: [n.margin, num(n.line) ? -n.line : null, h - a],
        total: [n.total, n.tline, h + a],
        win: [probs[0], probs[1], soccerOutcome(h,a)]
      } : {
        margin: [n.margin, num(n.line) ? -n.line : null, h - a],
        total: [n.total, n.tline, h + a],
        win: [n.win, n.mwin, h === a ? null : h > a ? 1 : 0]
      };
      Object.keys(pairs).forEach(function (m) {
        var p = pairs[m];
        if (soccer && m === "win") { if (!p[0] || !p[1]) return; }
        else {
          if (!p.every(num)) return;
          if (m === "win" && (!rcProb(p[0]) || !rcProb(p[1]))) return;
        }
        var blend = rcBlend(m, p[0], p[1], DISPLAY_BLEND_WEIGHT);
        rows.push({ g: g, key: gameKey(g), m: m, model: p[0], market: p[1], blend: blend, actual: p[2],
          em: rcLoss(m, p[0], p[2]), eb: rcLoss(m, p[1], p[2]), ex: rcLoss(m, blend, p[2]), start: start });
      });
    });
    rows.sort(function (a, b) {
      var x = isFinite(a.start) ? a.start : 9e15, y = isFinite(b.start) ? b.start : 9e15;
      return x - y || a.key.localeCompare(b.key);
    });
    return { finals: finals, rows: rows, excluded: excluded };
  }
  function rcStats(rows) {
    var s = { n: rows.length, model: null, market: null, blend: null, closer: 0, books: 0, ties: 0, blendCloser: 0,
      modelHits: 0, marketHits: 0, modelPicks: 0, marketPicks: 0, modelLog: null, marketLog: null };
    if (!rows.length) return s;
    var sm = 0, sb = 0, sx = 0, lm = 0, lb = 0, nl = 0;
    function ll(p, y) { p = Math.max(.000001, Math.min(.999999, p)); return -(y ? Math.log(p) : Math.log(1 - p)); }
    rows.forEach(function (r) {
      sm += r.em; sb += r.eb; sx += r.ex;
      var w = rcWho(r.em, r.eb);
      if (w === "model") s.closer++; else if (w === "books") s.books++; else s.ties++;
      if (rcWho(r.ex, r.eb) === "model") s.blendCloser++;
      if (r.m === "win") {
        nl++;
        var three = Array.isArray(r.model);
        lm += three ? ll(r.model[r.actual],1) : ll(r.model,r.actual);
        lb += three ? ll(r.market[r.actual],1) : ll(r.market,r.actual);
        var mp = three ? soccerPick(r.model) : r.model === .5 ? null : r.model > .5 ? 1 : 0;
        var bp = three ? soccerPick(r.market) : r.market === .5 ? null : r.market > .5 ? 1 : 0;
        if (mp != null) { s.modelPicks++; if (mp === r.actual) s.modelHits++; }
        if (bp != null) { s.marketPicks++; if (bp === r.actual) s.marketHits++; }
      }
    });
    s.model = sm / s.n; s.market = sb / s.n; s.blend = sx / s.n;
    if (nl) { s.modelLog = lm / nl; s.marketLog = lb / nl; }
    return s;
  }
  function rcUnits(rows) {
    var units = [];
    rows.forEach(function (r) { var u = unitOf(r.g.sport); if (units.indexOf(u) < 0) units.push(u); });
    return units;
  }
  function rcVerdict(a, b, m, unit) {
    var w = rcWho(a, b);
    if (w === "none") return '<span class="rc-badge rc-tie">Not available</span>';
    if (w === "tie") return '<span class="rc-badge rc-tie">Equally close</span>';
    var diff = Math.abs(a - b);
    var amount = m === "win" ? fixed(diff, 2) : fixed(diff, 1) + " " + unit;
    if (m !== "win" && Number(diff.toFixed(1)) === 0) amount = fixed(diff, 2) + " " + unit;
    return '<span class="rc-badge rc-' + w + '">' + (w === "model" ? "Russdex" : "Books") + " closer by " + esc(amount) + "</span>";
  }
  function rcSvg(w, h, label, body, cls) {
    return '<svg class="rc-svg ' + (cls || "") + '" viewBox="0 0 ' + w + " " + h + '" role="img" aria-label="' + esc(label) + '" xmlns="http://www.w3.org/2000/svg"><title>' + esc(label) + "</title>" + body + "</svg>";
  }
  function rcText(x, y, text, anchor, cls) {
    return '<text x="' + Number(x).toFixed(1) + '" y="' + Number(y).toFixed(1) + '" text-anchor="' + (anchor || "start") + '" class="' + (cls || "") + '">' + esc(text) + "</text>";
  }
  function rcEmpty(text) { return '<p class="rc-empty">' + esc(text) + "</p>"; }
  function rcLegend(items) {
    return '<div class="rc-legend">' + items.map(function (x) { return '<span><i class="rc-key rc-key-' + x[0] + '" aria-hidden="true"></i>' + esc(x[1]) + "</span>"; }).join("") + "</div>";
  }
  function rcGames(rows) {
    var seen = {};
    rows.forEach(function (r) { seen[r.key] = true; });
    return Object.keys(seen).length;
  }
  function rcClosing(sport) {
    var p = state.data.performance || {}, c = p.clv && p.clv[sport];
    return c && num(c.n) ? c : null;
  }
  var RC_NORM_NOTE = "Sports score differently, so this compares the size of our misses with the books'. +5% means ours were 5% bigger. Below zero means ours were smaller.";
  var RC_LITERAL_NOTE = "Pick one sport to see points, goals or runs.";
  function rcSports(rows) {
    var sports = [];
    rows.forEach(function (r) { if (sports.indexOf(r.g.sport) < 0) sports.push(r.g.sport); });
    return sports;
  }
  function rcRelative(rows) {
    var out = { n: 0, excluded: 0, model: null, market: null, blend: null }, sums = { model: 0, blend: 0 };
    rcSports(rows).forEach(function (sp) {
      var list = rows.filter(function (r) { return r.g.sport === sp; }), s = rcStats(list);
      if (!(s.market > 0)) { out.excluded += s.n; return; }
      out.n += s.n;
      sums.model += s.n * 100 * (s.model - s.market) / s.market;
      sums.blend += s.n * 100 * (s.blend - s.market) / s.market;
    });
    if (out.n) { out.model = sums.model / out.n; out.blend = sums.blend / out.n; out.market = 0; }
    return out;
  }
  function rcSigned(v, digits) {
    if (!num(v)) return "—";
    var d = digits == null ? 1 : digits, rounded = Number(v.toFixed(d));
    return (rounded > 0 ? "+" : "") + fixed(rounded === 0 ? 0 : rounded, d) + "%";
  }
  function rcExcluded(n) {
    return n ? " " + rcCount(n, "game") + " excluded because the books' average miss for that sport was zero, so no percentage can be calculated." : "";
  }
  // Plain-language scorecard: average miss in real points, goals or runs, one row per sport. Different sports are never averaged together.
  function rcScore(sport, data, rows, markets) {
    var n = rcGames(rows), html = '<section class="rc-section" id="rc-score"><h2>Our numbers against the sportsbooks</h2>';
    if (!n) return html + rcEmpty("No finished " + (sport === "all" ? "" : sportLabel(sport) + " ") + "games with both our number and a sportsbook line yet.") + "</section>";
    var about = { margin: ["Winning margin", "Average miss"], total: ["Total score", "Average miss"], win: ["Picking winners", "Winners picked"] };
    if (markets.indexOf("margin") >= 0 || markets.indexOf("total") >= 0) html += '<p class="rc-note">A miss is how far a number was from the final score. Say we had a team winning by 6, the books had 3, and they won by 10: we missed by 4 and the books missed by 7. Smaller is better.</p>';
    html += '<div class="rc-plain">';
    markets.forEach(function (m) {
      var list = rows.filter(function (r) { return r.m === m; }), x = rcStats(list);
      html += '<article class="card rc-kpi" data-rc-kpi="' + m + '"><h3>' + about[m][0] + "</h3>";
      if (!x.n) { html += "<p>No finished games to compare yet.</p></article>"; return; }
      if (m === "win") html += "<p>We picked <b>" + x.modelHits + " of " + x.modelPicks + "</b> outcomes correctly. The sportsbooks picked <b>" + x.marketHits + " of " + x.marketPicks + "</b> correctly.</p>";
      else html += "<p>We were closer in <b>" + x.closer + "</b> of " + rcCount(x.n, "game") + ". The sportsbooks were closer in <b>" + x.books + "</b>" + (x.ties ? ", and " + x.ties + " tied" : "") + ".</p>";
      html += '<table class="data"><thead><tr><th scope="col">' + about[m][1] + '</th><th scope="col">Us</th><th scope="col">Books</th></tr></thead><tbody>' + rcSports(list).sort(function (p, q) { return SPORTS.indexOf(p) - SPORTS.indexOf(q); }).map(function (sp) {
        var s = rcStats(list.filter(function (r) { return r.g.sport === sp; })), win = m === "win", us = win ? s.modelHits / (s.modelPicks || 1) : -s.model, them = win ? s.marketHits / (s.marketPicks || 1) : -s.market;
        var cell = function (v, best) { return '<td class="' + (best ? "best" : "") + '">' + v + "</td>"; };
        return '<tr><th scope="row">' + esc(sportLabel(sp)) + "<small>" + rcCount(s.n, "game") + (win ? "" : ", in " + esc(unitOf(sp))) + "</small></th>" +
          cell(win ? s.modelHits + " of " + s.modelPicks : rcFmt(m, s.model), us - them > 1e-9) + cell(win ? s.marketHits + " of " + s.marketPicks : rcFmt(m, s.market), them - us > 1e-9) + "</tr>";
      }).join("") + "</tbody></table>";
      if (m === "win") { var w = rcWho(x.model, x.market); html += '<p class="rc-hint">Soccer counts a draw as an outcome and scores all three probabilities (half-sum Brier × 100). Being right about how likely each outcome was matters too. ' + (w === "tie" ? "We and the books were equally accurate on that." : (w === "model" ? "Our" : "The books'") + " win chances were more accurate so far.") + "</p>"; }
      html += "</article>";
    });
    html += '</div><p class="rc-note">The better number is highlighted. The books\' number is their last line before the game. ' + (n < 100 ? "Only " + rcCount(n, "game") + " so far, which is too few to tell skill from luck." : rcCount(n, "game") + " so far.") +
      (data.excluded ? " " + rcCount(data.excluded, "more game") + (data.excluded === 1 ? " isn't" : " aren't") + " counted because we can't show our number was saved before the game started." : "") + "</p></section>";
    return html;
  }

  function rcBars(list, m, label, sport) {
    var s = rcStats(list), max = Math.max(s.model, s.market, s.blend, .000001), w = rcWho(s.model, s.market);
    var series = [["Russdex", s.model, w], ["Test mix", s.blend, "blend"], ["Books", s.market, "book"]];
    var body = "";
    series.forEach(function (v, i) {
      var y = 8 + i * 29, width = 218 * v[1] / max;
      body += rcText(0, y + 13, v[0]) + '<rect class="rc-track" x="70" y="' + y + '" width="218" height="18" rx="3"/>' +
        '<rect class="rc-fill-' + v[2] + '" x="70" y="' + y + '" width="' + width.toFixed(1) + '" height="18" rx="3"><title>' + esc(v[0] + ": " + rcFmt(m, v[1])) + "</title></rect>" +
        rcText(296, y + 13, rcFmt(m, v[1]), "start", "rc-strong");
    });
    var unit = m === "win" ? "" : unitOf(sport);
    return '<div class="rc-bar-group">' + (sport ? sportTag(sport) : "") + ' <b>' + esc(label) + '</b><span class="rc-mini">' + rcCount(s.n, "game") + " · " + (m === "win" ? "probability error × 100" : esc(unit)) + "</span>" +
      rcSvg(340, 94, (sport ? sportLabel(sport) + " " : "") + label + ": Russdex " + rcFmt(m, s.model) + ", test mix " + rcFmt(m, s.blend) + ", books " + rcFmt(m, s.market) + ". Lower is better.", body) +
      rcVerdict(s.model, s.market, m, unit) + "</div>";
  }
  function rcHead(sport, rows, markets) {
    var groups = "";
    (sport === "all" ? SPORTS : [sport]).forEach(function (sp) {
      markets.forEach(function (m) {
        var list = rows.filter(function (r) { return r.g.sport === sp && r.m === m; });
        if (list.length) groups += rcBars(list, m, RC_MARKETS[m], sp);
      });
    });
    return '<section class="card rc-card" id="rc-head"><h2>Head-to-head by sport and market</h2><p class="rc-note">Shorter bars are better: they mean smaller misses.</p><p class="rc-note"><b>Test mix</b> is 85% the sportsbooks\' number and 15% ours. We\'re checking whether a little of our number makes theirs better. It doesn\'t affect any plays.</p>' +
      (groups ? rcLegend([["model", "Russdex beats books"], ["books", "Books beat Russdex"], ["tie", "Tie"], ["blend", "Test mix"], ["book", "Sportsbooks"]]) + '<div class="rc-bars">' + groups + "</div>" : rcEmpty("Waiting for finished games to compare Russdex and sportsbooks.")) + "</section>";
  }

  function rcNice(v) {
    if (!(v > 0)) return 1;
    var p = Math.pow(10, Math.floor(Math.log(v) / Math.LN10)), f = v / p;
    return (f <= 1 ? 1 : f <= 2 ? 2 : f <= 2.5 ? 2.5 : f <= 5 ? 5 : 10) * p;
  }
  function rcTick(v) {
    var a = Math.abs(v);
    return String(Number(v.toFixed(2)));
  }
  // Generic responsive line chart. Series use distinct colors and dash patterns.
  function rcLines(label, series, xs, xlabels, options) {
    options = options || {};
    var W = 360, H = options.height || 230, L = 43, R = 18, T = 18, B = 43;
    if (options.inset) { L += 8; }
    if (options.percentChange) { L += 20; }
    var vals = [];
    series.forEach(function (s) { s.values.forEach(function (v) { if (num(v)) vals.push(v); }); });
    if (!vals.length) return rcEmpty("No values available for this chart yet.");
    var lo = Math.min.apply(null, vals), hi = Math.max.apply(null, vals);
    if (options.fixed) { lo = 0; hi = 1; }
    else {
      if (options.zero || lo >= 0 && !options.fit) lo = Math.min(0, lo);
      if (options.includeZero) { lo = Math.min(0, lo); hi = Math.max(0, hi); }
      if (hi === lo) { var pad = Math.abs(hi) * .1 || 1; hi += pad; if (lo !== 0) lo -= pad; }
      var step = rcNice((hi - lo) / 4);
      lo = Math.floor(lo / step) * step; hi = Math.ceil(hi / step) * step;
    }
    var xmin = xs[0], xmax = xs[xs.length - 1];
    function X(v) { return xmax === xmin ? (L + W - R) / 2 : L + (v - xmin) / (xmax - xmin) * (W - L - R); }
    function Y(v) { return T + (hi - v) / (hi - lo) * (H - T - B); }
    var body = "", ticks = 4;
    for (var i = 0; i <= ticks; i++) {
      var v = lo + (hi - lo) * i / ticks, y = Y(v);
      body += '<line class="rc-gridline" x1="' + L + '" x2="' + (W - R) + '" y1="' + y.toFixed(1) + '" y2="' + y.toFixed(1) + '"/>' +
        rcText(L - (options.percentChange ? 13 : 7), y + 4, options.percent ? Math.round(v * 100) + "%" : rcTick(v) + (options.percentChange ? "%" : ""), "end");
    }
    if (lo < 0 && hi > 0) body += '<line class="rc-zero" x1="' + L + '" x2="' + (W - R) + '" y1="' + Y(0).toFixed(1) + '" y2="' + Y(0).toFixed(1) + '"/>';
    xlabels.forEach(function (idx) {
      var anchor = options.inset ? "middle" : idx === 0 && xs.length > 1 ? "start" : idx === xs.length - 1 && xs.length > 1 ? "end" : "middle";
      body += rcText(X(xs[idx]), H - B + 19, options.xformat ? options.xformat(idx) : String(xs[idx]), anchor);
    });
    if (options.xlabel) body += rcText((L + W - R) / 2, H - 5, options.xlabel, "middle");
    series.forEach(function (s) {
      var d = "", startedPath = false;
      s.values.forEach(function (v, i) {
        if (!num(v)) { startedPath = false; return; }
        d += (startedPath ? " L" : " M") + X(xs[i]).toFixed(1) + " " + Y(v).toFixed(1); startedPath = true;
      });
      if (s.area && s.values.length > 1 && s.values.every(num)) {
        var base = Y(Math.max(lo, Math.min(hi, 0)));
        body += '<path class="rc-area rc-area-' + s.kind + '" d="' + d + " L" + X(xs[xs.length - 1]).toFixed(1) + " " + base.toFixed(1) + " L" + X(xs[0]).toFixed(1) + " " + base.toFixed(1) + ' Z"/>';
      }
      body += '<path class="rc-line rc-line-' + s.kind + '" d="' + d.trim() + '"/>';
      s.values.forEach(function (v, i) {
        if (!num(v)) return;
        var cx = X(xs[i]), cy = Y(v), title = "<title>" + esc(s.name + " · " + (options.tip ? options.tip(i) : String(xs[i])) + ": " + (options.percentChange ? rcSigned(v, 2) : fixed(v, 2))) + "</title>";
        if (s.values.length <= 40 || i === s.values.length - 1) {
          if (s.kind === "book") body += '<rect class="rc-point rc-fill-book" x="' + (cx - 3).toFixed(1) + '" y="' + (cy - 3).toFixed(1) + '" width="6" height="6">' + title + "</rect>";
          else body += '<circle class="rc-point rc-fill-' + s.kind + '" cx="' + cx.toFixed(1) + '" cy="' + cy.toFixed(1) + '" r="3.5">' + title + "</circle>";
        }
        if (options.highlight) body += options.highlight(i, cx, cy, s);
      });
    });
    return rcSvg(W, H, label, body);
  }

  function rcTrend(rows, markets) {
    var html = '<section class="card rc-card" id="rc-trend"><h2>Russdex vs Books over time</h2>';
    if (!rows.length) return html + rcEmpty("The trend will appear after the first graded game.") + "</section>";
    var m = markets.length === 1 ? markets[0] : RC_MARKETS[state.resultTrendMarket] ? state.resultTrendMarket : "margin";
    if (markets.length > 1 && !rows.some(function (r) { return r.m === m; })) {
      var available = markets.filter(function (k) { return rows.some(function (r) { return r.m === k; }); });
      if (available.length) m = available[0];
    }
    var trendRows = rows.filter(function (r) { return r.m === m; });
    var mixed = m !== "win" && rcSports(trendRows).length > 1;
    var order = [], by = {};
    trendRows.forEach(function (r) {
      if (!isFinite(r.start)) return;
      if (!by[r.key]) { by[r.key] = []; order.push(r.key); }
      by[r.key].push(r);
    });
    if (!order.length) return html + rcEmpty("No dated graded games are available yet.") + "</section>";
    var cumulative = [], model = [], books = [], blend = [], net = [], days = [];
    order.forEach(function (k) {
      cumulative = cumulative.concat(by[k]);
      var s = rcStats(cumulative);
      var shown = mixed ? rcRelative(cumulative) : s;
      model.push(shown.model); books.push(shown.market); blend.push(shown.blend);
      net.push(!m ? s.closer - s.books : s.market > 0 ? 100 * (s.market - s.model) / s.market : 0);
      var d = etDay(by[k][0].g.start_utc); if (days.indexOf(d) < 0) days.push(d);
    });
    var xs = order.map(function (_, i) { return i + 1; }), labels = [0];
    if (xs.length > 2) labels.push(Math.floor((xs.length - 1) / 2));
    if (xs.length > 1) labels.push(xs.length - 1);
    var relative = !m;
    if (markets.length > 1) html += '<div class="rc-controls" role="group" aria-label="Trend chart market">' + Object.keys(RC_MARKETS).map(function (k) {
      return '<button type="button" data-act="result-trend-market" data-k="' + k + '" aria-pressed="' + (k === m) + '">' + RC_MARKETS[k] + "</button>";
    }).join("") + "</div>";
    if (!order.length) return html + rcEmpty("No graded games for this trend yet.") + "</section>";
    var trendNote = (!m ? "Running count: comparisons where Russdex was closer, minus those where the books were closer. Above zero, Russdex leads; below zero, the books lead." :
      mixed ? "Cumulative " + RC_MARKETS[m].toLowerCase() + " error, % vs books. " + RC_NORM_NOTE + " Recalculated after each game; below 0% beats the books. " + RC_LITERAL_NOTE + rcExcluded(rcRelative(cumulative).excluded) :
      "Cumulative " + (m === "win" ? "win probability error × 100" : RC_MARKETS[m].toLowerCase() + " average miss (" + esc(rcUnits(trendRows)[0]) + ")") + " after each game. Lower is better.");
    html += '<p class="rc-note">' + (mixed ? RC_MARKETS[m] + " error vs books. Below 0%, Russdex is more accurate." :
      m === "win" ? "Win probability error × 100. Lower is better." :
      RC_MARKETS[m] + " average miss (" + esc(rcUnits(trendRows)[0]) + "). Lower is better.") + "</p>";
    var series;
    if (relative) {
      var last = net[net.length - 1];
      series = [{ name: !m ? "Russdex minus books" : "Russdex advantage (%)", kind: last > 0 ? "model" : last < 0 ? "books" : "tie", values: net, area: true }];
    } else series = [
      { name: "Books", kind: "book", values: books },
      { name: "Test mix", kind: "blend", values: blend },
      { name: "Russdex", kind: "primary", values: model }
    ];
    if (!relative) html += rcLegend([["primary", "Russdex"], ["blend", "Test mix"], ["book", "Sportsbooks"]]);
    html += rcLines(mixed ? "Cumulative Russdex versus sportsbooks performance, percentage versus books" : "Cumulative Russdex versus sportsbooks performance", series, xs, labels, {
      includeZero: relative || mixed, zero: !relative && !mixed, fit: mixed, percentChange: mixed, xlabel: "Finished games, oldest to newest",
      tip: function (i) { var g = by[order[i]][0].g; return formatDay(g.start_utc) + " " + g.away.abbr + " at " + g.home.abbr; }
    });
    html += '<details class="rc-details rc-chart-about"' + (state.open["m:rc-chart-about"] ? " open" : "") + '><summary data-act="more" data-id="rc-chart-about">Chart notes and daily results</summary><p class="rc-note">' + trendNote + "</p>";
    html += '<p class="rc-note">' + (days.length === 1 ? "All " + rcCount(order.length, "graded game") + " so far " + (order.length === 1 ? "is" : "are") + " from " + esc(shortDay(days[0])) + " (ET). This shows game-by-game progress, not yet a multi-day trend." :
      esc(shortDay(days[0])) + " to " + esc(shortDay(days[days.length - 1])) + " (ET). " + rcCount(order.length, "game") + " across " + rcCount(days.length, "day") + ".") + "</p>";
    if (days.length > 1) {
      html += '<details class="rc-details"' + (state.open["m:rc-days"] ? " open" : "") + '><summary data-act="more" data-id="rc-days">Daily breakdown</summary><table class="rc-table"><thead><tr><th>Date (ET)</th><th>Games</th><th>Russdex closer</th><th>Books closer</th></tr></thead><tbody>' +
        days.slice().reverse().map(function (d) { var list = trendRows.filter(function (r) { return isFinite(r.start) && etDay(r.g.start_utc) === d; }), s = rcStats(list); return "<tr><th>" + esc(shortDay(d)) + "</th><td>" + rcGames(list) + '</td><td class="rc-model">' + s.closer + '</td><td class="rc-books">' + s.books + "</td></tr>"; }).join("") + "</tbody></table></details>";
    }
    html += "</details>";
    return html + "</section>";
  }

  function rcWeightData(sport, rows, m, source) {
    var tr = state.data.forecast_tracker || {}, study = tr.weight_study || {};
    var weights = (Array.isArray(study.weights) && study.weights.length ? study.weights : TRIAL_WEIGHTS).filter(function (w) { return num(w) && w >= 0 && w <= 100; }).slice().sort(function (a, b) { return a - b; });
    var groups = [];
    (sport === "all" ? SPORTS : [sport]).forEach(function (sp) {
      if (source === "tracker") {
        var r = study.sports && study.sports[sp] && study.sports[sp][m];
        if (sp === "soccer" && m === "win" && tr.soccer_winner_scoring !== "three_way_brier_half") return;
        if (r && num(r.n) && r.n > 0 && r.errors) groups.push({ sport: sp, n: r.n, values: weights.map(function (w) { return num(r.errors[w]) ? r.errors[w] : null; }) });
      } else {
        var list = rows.filter(function (r) { return r.g.sport === sp && r.m === m; });
        if (list.length) groups.push({ sport: sp, n: list.length, values: weights.map(function (w) {
          return list.reduce(function (sum, r) { return sum + rcLoss(m, rcBlend(m, r.model, r.market, w / 100), r.actual); }, 0) / list.length;
        }) });
      }
    });
    var units = [];
    groups.forEach(function (g) { var u = unitOf(g.sport); if (units.indexOf(u) < 0) units.push(u); });
    var normalized = m !== "win" && groups.length > 1, excluded = 0;
    if (normalized) {
      var before = groups.reduce(function (sum, g) { return sum + g.n; }, 0);
      groups = groups.filter(function (g) { var i = weights.indexOf(0); return i >= 0 && num(g.values[i]) && g.values[i] > 0; }).map(function (g) {
        var base = g.values[weights.indexOf(0)];
        return { sport: g.sport, n: g.n, values: g.values.map(function (v) { return num(v) ? 100 * (v - base) / base : null; }) };
      });
      excluded = before - groups.reduce(function (sum, g) { return sum + g.n; }, 0);
    }
    var n = groups.reduce(function (sum, g) { return sum + g.n; }, 0);
    var values = weights.map(function (_, i) {
      if (!n || groups.some(function (g) { return !num(g.values[i]); })) return null;
      return groups.reduce(function (sum, g) { return sum + g.values[i] * g.n; }, 0) / n;
    });
    return { weights: weights, values: values, n: n, normalized: normalized, excluded: excluded, unit: normalized ? "% vs books" : m === "win" ? "probability error × 100" : units[0] || "points" };
  }
  function rcWeights(sport, rows, markets) {
    var tr = state.data.forecast_tracker || {}, study = tr.weight_study || {};
    var m = markets.length === 1 ? markets[0] : RC_MARKETS[state.resultWeightMarket] ? state.resultWeightMarket : "win";
    var official = rcWeightData(sport, rows, m, "tracker");
    var source = state.resultWeightSource === "tracker" ? "tracker" : "recent";
    var d = source === "tracker" ? official : rcWeightData(sport, rows, m, "recent");
    var html = '<section class="card rc-card" id="rc-weights"><h2>How much should Russdex count?</h2><p class="rc-note">Fixed blend weights, from 0% (sportsbooks only) to 100% (Russdex only). Lower error is better.</p>';
    if (markets.length > 1) html += '<div class="rc-controls" role="group" aria-label="Weight chart market">' + Object.keys(RC_MARKETS).map(function (k) {
      return '<button type="button" data-act="result-weight-market" data-k="' + k + '" aria-pressed="' + (k === m) + '">' + RC_MARKETS[k] + "</button>";
    }).join("") + "</div>";
    html += '<div class="rc-controls" role="group" aria-label="Weight chart data"><button type="button" data-act="result-weight-source" data-k="recent" aria-pressed="' + (source === "recent") + '">Recent finished games</button><button type="button" data-act="result-weight-source" data-k="tracker" aria-pressed="' + (source === "tracker") + '">First-forecast experiment</button></div>';
    html += '<p class="rc-note">' + (source === "recent" ? "Exploratory calculation using the recent finished games on this page. Separate from the official first-forecast experiment." : "Official experiment using the first saved pregame forecasts. Every weight is graded on the same games.") + "</p>";
    var valid = d.values.filter(num);
    if (valid.length) {
      var best = Math.min.apply(null, valid), bestWeights = d.weights.filter(function (_, i) { return num(d.values[i]) && Math.abs(d.values[i] - best) < 1e-9; });
      var labels = d.weights.map(function (_, i) { return i; });
      if (labels.length > 8) labels = [0, Math.floor((d.weights.length - 1) / 2), d.weights.length - 1];
      html += rcLegend([["blend", "Test mix"], ["best", "Lowest error so far"]]);
      html += rcLines(RC_MARKETS[m] + " error across Russdex weights", [{ name: RC_MARKETS[m] + " error", kind: "primary", values: d.values }], d.weights.map(function (_, i) { return i; }), labels, {
        fit: true, inset: true, percentChange: d.normalized, xlabel: "Tested Russdex weights (evenly spaced)", xformat: function (i) { return d.weights[i] + "%"; }, tip: function (i) { return d.weights[i] + "% Russdex"; },
        highlight: function (i, x, y) {
          var out = "";
          if (bestWeights.indexOf(d.weights[i]) >= 0) out += '<circle class="rc-best-ring" cx="' + x.toFixed(1) + '" cy="' + y.toFixed(1) + '" r="8"/>';
          if (d.weights[i] === 15) out += '<path class="rc-fill-blend rc-point" d="M' + x.toFixed(1) + " " + (y - 5).toFixed(1) + " l5 5 -5 5 -5 -5 Z\"/>";
          return out;
        }
      });
      var i15 = d.weights.indexOf(15);
      html += '<p class="rc-note">Vertical axis: ' + esc(d.unit) + '.</p><p class="rc-callout"><b>Lowest error so far: ' + bestWeights.map(function (w) { return w + "%"; }).join(", ") + "</b> (" + (d.normalized ? rcSigned(best, 2) : fixed(best, 2)) + ")." +
        (i15 >= 0 && num(d.values[i15]) ? " The test mix (15% ours): <b>" + (d.normalized ? rcSigned(d.values[i15], 2) : fixed(d.values[i15], 2)) + "</b>." : "") + " Based on " + rcCount(d.n, "game") + ".</p>";
      html += '<div class="rc-weight-values' + (d.normalized ? ' rc-weight-relative' : '') + '">' + d.weights.map(function (w, i) {
        return '<div class="' + (w === 15 ? "rc-weight-trial" : "") + '"><span>' + w + "%</span><b>" + (d.normalized ? rcSigned(d.values[i], 1) : fixed(d.values[i], 2)) + "</b>" + (bestWeights.indexOf(w) >= 0 ? "<small>Lowest</small>" : w === 15 ? "<small>Test</small>" : "") + "</div>";
      }).join("") + "</div>";
      html += '<p class="rc-note">The vertical axis fits the observed range to make small differences visible.' + (d.normalized ? " " + RC_NORM_NOTE + " 0% equals the books. " + RC_LITERAL_NOTE + rcExcluded(d.excluded) : "") + " The lowest observed weight is not automatically adopted.</p>";
    } else html += rcEmpty(d.excluded ? "Percentage comparison unavailable." + rcExcluded(d.excluded) : source === "tracker" ? "The first-forecast experiment has no graded games for this selection yet." : "No graded games for this weight curve yet.");
    if (source === "recent" && !official.n) {
      var pending = tr.pending || {}, wait = (sport === "all" ? SPORTS : [sport]).reduce(function (n, sp) { return n + (num(pending[sp]) ? pending[sp] : 0); }, 0);
      html += '<p class="rc-note rc-pending">Official first-forecast experiment: no graded ' + esc(RC_MARKETS[m].toLowerCase()) + " results yet" + (wait ? "; " + rcCount(wait, "recorded game") + " awaiting results" : "") + ". It will appear under First-forecast experiment when available.</p>";
    }
    return html + "</section>";
  }

  function rcBins(rows, key, outcome) {
    var bins = [];
    for (var i = 0; i < 5; i++) bins.push({ n: 0, p: 0, y: 0 });
    rows.forEach(function (r) {
      var three = Array.isArray(r[key]), i = outcome == null ? 0 : outcome;
      if (!three && i !== 0) return;
      var p = three ? r[key][i] : r[key], y = three ? Number(r.actual === i) : r.actual;
      var b = bins[Math.min(4, Math.floor(p * 5))]; b.n++; b.p += p; b.y += y;
    });
    return bins.map(function (b, i) { return { n: b.n, lo: i / 5, hi: (i + 1) / 5, p: b.n ? b.p / b.n : null, y: b.n ? b.y / b.n : null }; });
  }
  function rcCalibration(rows, markets) {
    var html = '<section class="card rc-card" id="rc-calibration"><h2>Are the win probabilities reliable?</h2>';
    if (markets.indexOf("win") < 0) return html + rcEmpty("Win probability calibration is shown for Winner or All markets.") + "</section>";
    var list = rows.filter(function (r) { return r.m === "win"; });
    if (!list.length) return html + rcEmpty("No graded win probabilities yet. The calibration chart will appear when games finish.") + "</section>";
    var model = rcBins(list, "model"), books = rcBins(list, "market");
    var W = 360, H = 290, L = 48, R = 18, T = 15, B = 43;
    function X(v) { return L + v * (W - L - R); }
    function Y(v) { return T + (1 - v) * (H - T - B); }
    var body = "";
    [0, .25, .5, .75, 1].forEach(function (v) {
      body += '<line class="rc-gridline" x1="' + L + '" x2="' + (W - R) + '" y1="' + Y(v) + '" y2="' + Y(v) + '"/>' +
        rcText(L - 7, Y(v) + 4, Math.round(v * 100) + "%", "end") + rcText(X(v), H - B + 23, Math.round(v * 100) + "%", "middle");
    });
    body += rcText((L + W - R) / 2, H - 5, "Predicted home-team win chance", "middle");
    body += '<line class="rc-diagonal" x1="' + X(0) + '" y1="' + Y(0) + '" x2="' + X(1) + '" y2="' + Y(1) + '"/>';
    [["book", "Books", books], ["primary", "Russdex", model]].forEach(function (s) {
      var bins = s[2].filter(function (b) { return b.n; });
      body += '<path class="rc-line rc-line-' + s[0] + '" d="' + bins.map(function (b, i) { return (i ? "L" : "M") + X(b.p).toFixed(1) + " " + Y(b.y).toFixed(1); }).join(" ") + '"/>';
      bins.forEach(function (b) {
        var x = X(b.p), y = Y(b.y), title = "<title>" + esc(s[1] + ": predicted " + pct(b.p, 1) + ", actual " + pct(b.y, 1) + ", " + rcCount(b.n, "game")) + "</title>";
        if (s[0] === "book") body += '<rect class="rc-point rc-fill-book" x="' + (x - 4).toFixed(1) + '" y="' + (y - 4).toFixed(1) + '" width="8" height="8">' + title + "</rect>";
        else body += '<circle class="rc-point rc-fill-primary" cx="' + x.toFixed(1) + '" cy="' + y.toFixed(1) + '" r="4.5">' + title + "</circle>";
      });
    });
    html += '<p class="rc-note">Vertical axis: how often the home team actually won. The dashed diagonal is perfect calibration. Above it, home wins happened more often than predicted; below it, less often.</p>' +
      rcLegend([["primary", "Russdex"], ["book", "Sportsbooks"], ["diagonal", "Perfect calibration"]]) + rcSvg(W, H, "Calibration chart: predicted versus actual home win probability for Russdex and sportsbooks", body);
    if (list.length < 100) html += '<p class="rc-note rc-pending">Early sample: ' + rcCount(list.length, "game") + ". Bins are calculated from these finished games; with so few games, each result moves the chart a lot. Soccer draws count as no home win; ties in other sports are excluded.</p>";
    html += '<details class="rc-details"' + (state.open["m:rc-cal"] ? " open" : "") + '><summary data-act="more" data-id="rc-cal">See calibration groups</summary><table class="rc-table"><thead><tr><th>Home win chance</th><th>Russdex: predicted → actual</th><th>Books: predicted → actual</th></tr></thead><tbody>' +
      model.map(function (b, i) {
        var c = books[i];
        function cell(x) { return x.n ? pct(x.p, 0) + " → " + pct(x.y, 0) + "<small>" + rcCount(x.n, "game") + "</small>" : "—"; }
        return "<tr><th>" + Math.round(b.lo * 100) + "–" + Math.round(b.hi * 100) + "%</th><td>" + cell(b) + "</td><td>" + cell(c) + "</td></tr>";
      }).join("") + "</tbody></table></details>";
    if (list.some(function(r) { return Array.isArray(r.model); })) {
      [[1,"Draw"],[2,"Away win"]].forEach(function (pair) {
        var a = rcBins(list,"model",pair[0]), b = rcBins(list,"market",pair[0]);
        html += '<details class="rc-details"><summary>Soccer: ' + pair[1] + ' calibration</summary><table class="rc-table"><thead><tr><th>Probability</th><th>Russdex: predicted → actual</th><th>Books: predicted → actual</th></tr></thead><tbody>' +
          a.map(function (v,i) {
            function cell(x) { return x.n ? pct(x.p,0) + " → " + pct(x.y,0) + "<small>" + rcCount(x.n,"game") + "</small>" : "—"; }
            return "<tr><th>" + Math.round(v.lo*100) + "–" + Math.round(v.hi*100) + "%</th><td>" + cell(v) + "</td><td>" + cell(b[i]) + "</td></tr>";
          }).join("") + "</tbody></table></details>";
      });
    }
    return html + "</section>";
  }

  function rcValue(g, m, v, actual) {
    if (m === "win" && isSoccer(g.sport)) {
      if (actual) return v == null ? "—" : esc(soccerOutcomeLabel(g,v)) + (v === 1 ? "" : " won");
      if (!Array.isArray(v)) return "—";
      return esc(soccerOutcomeLabel(g,0)) + " " + pct(v[0],1) + [1,2].map(function(i) { return "<small>" + esc(soccerOutcomeLabel(g,i)) + " " + pct(v[i],1) + "</small>"; }).join("");
    }
    if (!num(v)) return "—";
    if (m === "total") return actual ? String(v) : fixed(v, 1);
    if (m === "win") {
      if (actual) return esc((v === 1 ? g.home : g.away).abbr) + " won";
      return esc(g.home.abbr) + " " + pct(v, 1);
    }
    var digits = actual ? 0 : 1;
    if (Number(Math.abs(v).toFixed(digits)) === 0) return "Tie";
    return esc((v > 0 ? g.home : g.away).abbr) + "<small>by " + fixed(Math.abs(v), digits) + "</small>";
  }
  function rcGameList(sport, data, rows, markets) {
    var html = '<section class="rc-section" id="rc-games"><h2>Game-by-game comparison</h2><p class="rc-note">Russdex projection, last saved pregame sportsbook line, and actual final. Tap a team to open its page. Soccer winner probabilities show home, draw and away; other sports show home win chance.</p>';
    if (!data.finals.length) return html + rcEmpty("No finished games for this selection yet.") + "</section>";
    var limit = state.resultGameLimit || 6, list = data.finals.slice(0, limit);
    html += '<div class="rc-game-grid">';
    list.forEach(function (g) {
      var h = g.result.home_score, a = g.result.away_score;
      function team(t, score) {
        return teamLink(g.sport, t.abbr, matchLogo(g, t, "row-logo") + "<b>" + esc(t.abbr) + '</b><span class="rc-score">' + esc(score) + "</span>", "rc-team");
      }
      html += '<article class="rc-game"><div class="rc-game-head">' + sportTag(g.sport, g) + "<span>" + esc(formatET(g.start_utc)) + '</span><span class="rc-final">Final</span></div><div class="rc-teams">' + team(g.away, a) + '<span class="rc-at">at</span>' + team(g.home, h) + "</div>";
      html += '<table class="rc-table rc-game-table"><thead><tr><th scope="col">Market</th><th scope="col">Russdex</th><th scope="col">Books</th><th scope="col">Actual</th></tr></thead><tbody>';
      markets.forEach(function (m) {
        var r = rows.filter(function (x) { return x.key === gameKey(g) && x.m === m; })[0];
        if (!r) {
          var actual = m === "margin" ? h - a : m === "total" ? h + a : isSoccer(g.sport) ? soccerOutcome(h,a) : h === a ? null : h > a ? 1 : 0;
          html += '<tr><th scope="row">' + RC_MARKETS[m] + '</th><td>—</td><td>—</td><td>' + (m === "win" && actual == null ? "Tie" : rcValue(g, m, actual, true)) + '</td></tr><tr class="rc-verdict-row"><td colspan="4"><span class="rc-badge rc-tie">No paired pregame comparison</span></td></tr>';
          return;
        }
        var unit = unitOf(g.sport);
        html += '<tr><th scope="row">' + RC_MARKETS[m] + "</th><td>" + rcValue(g, m, r.model, false) + "</td><td>" + rcValue(g, m, r.market, false) + "</td><td><b>" + rcValue(g, m, r.actual, true) + "</b></td></tr>" +
          '<tr class="rc-verdict-row"><td colspan="4"><div class="rc-game-verdict">' + rcVerdict(r.em, r.eb, m, unit) + '<span>Miss: Russdex ' + fixed(r.em, 2) + " · books " + fixed(r.eb, 2) + (m === "win" ? " (×100)" : "") + "</span></div>" +
          '<div class="rc-blend-note">Test mix: ' + (m === "win" && isSoccer(g.sport) ? r.blend.map(function(p,i) { return esc(soccerOutcomeLabel(g,i)) + " " + pct(p,1); }).join(" · ") : esc(m === "margin" ? marginLabel(g, r.blend, 1) : m === "win" ? g.home.abbr + " " + pct(r.blend, 1) : fixed(r.blend, 1))) + "</div></td></tr>";
      });
      html += "</tbody></table>";
      if (g.snapshot_captured_at) html += '<p class="rc-captured">Saved ' + esc(formatET(g.snapshot_captured_at)) + "</p>";
      html += "</article>";
    });
    html += "</div>";
    if (data.finals.length > limit) html += '<button type="button" class="btn rc-more" data-act="result-more">Show more games (' + (data.finals.length - limit) + " remaining)</button>";
    else if (limit > 6 && data.finals.length > 6) html += '<button type="button" class="btn rc-more" data-act="result-less">Show fewer games</button>';
    return html + "</section>";
  }

  function rcClosingBlock(sport, markets) {
    var p = state.data.performance || {}, c = rcClosing(sport), watch = state.data.price_watch || {};
    var w = sport === "all" ? watch.all : (watch.by_sport || {})[sport];
    var html = '<section class="card rc-card" id="rc-closing"><h2>Closing-line breakdown</h2><p class="rc-note">Two different questions: was the forecast close to the final result, and was a watched price better than the later market price?</p>';
    if (markets.length > 1) {
      html += '<div class="rc-close-grid"><div><h3>Verified closing-line value</h3>';
      if (c && (c.n > 0 || c.moved_n > 0)) {
        html += "<p>" + (c.n > 0 ? esc(c.positive) + " of " + esc(c.n) + " unchanged-line prices had positive value. Average value: " + (num(c.mean) ? signedPct(c.mean, 1) : "—") + "." : "No comparable unchanged-line prices yet.") + "</p><p>" +
          (num(c.moved_n) && c.moved_n > 0 ? esc(c.moved_positive) + " of " + esc(c.moved_n) + " moved lines moved in the watched direction." : "No graded line movements yet.") + "</p>";
      } else html += "<p>No qualifying comparisons yet.</p>";
      html += '<p class="rc-hint">Only later quotes from at least two books, captured within 60 minutes before the start, count here.</p></div><div><h3>Watched prices</h3>';
      if (w && num(w.close_n) && w.close_n > 0 && num(w.beat_close)) html += '<p><b class="rc-' + (w.beat_close * 2 > w.close_n ? "model" : w.beat_close * 2 < w.close_n ? "books" : "tie") + '">' + w.beat_close + " of " + w.close_n + "</b> watched prices beat their last saved market price.</p>";
      else html += "<p>No watched prices with a closing comparison yet.</p>";
      html += '<p class="rc-hint">Broader price-watch measure; it does not require the same timing checks. These are selected prices, not every Russdex forecast.</p></div></div>';
    } else html += rcEmpty("Published price and closing-line value totals are not split by market. Choose All markets to view them.");

    var ps = p.sports || {}, table = "";
    (sport === "all" ? SPORTS : [sport]).forEach(function (sp) {
      markets.forEach(function (m) {
        var key = m === "margin" ? "spread" : m === "win" ? "winner" : "total";
        if (sp === "soccer" && m === "win" && p.soccer_winner_scoring !== "three_way_brier_half") return;
        var first = ps[sp] && ps[sp].first && ps[sp].first[key], last = ps[sp] && ps[sp].last && ps[sp].last[key];
        function cell(x) {
          if (!x || !num(x.n) || !x.n || !num(x.model_error) || !num(x.market_error)) return "<td>—</td>";
          var scale = m === "win" ? 100 : 1;
          return '<td><span class="rc-' + rcWho(x.model_error, x.market_error) + '">' + rcFmt(m, x.model_error * scale) + "</span> / " + rcFmt(m, x.market_error * scale) + "<small>" + rcCount(x.n, "game") + "</small></td>";
        }
        if ((first && first.n) || (last && last.n)) table += "<tr><th scope=\"row\">" + sportTag(sp) + "<small>" + RC_MARKETS[m] + "</small></th>" + cell(first) + cell(last) + "</tr>";
      });
    });
    html += "<h3>First vs last saved forecasts</h3>";
    html += table ? '<p class="rc-note">Longer-running tracker' + (p.since ? " since " + esc(formatET(p.since)) : "") + '. Each cell shows Russdex / books error; lower is better. Win probability errors are × 100.</p><table class="rc-table"><thead><tr><th>Sport / market</th><th>First saved</th><th>Last pregame</th></tr></thead><tbody>' + table + "</tbody></table>" :
      rcEmpty("No longer-running tracker results for this selection yet.");
    return html + "</section>";
  }

  function rcHistorical(sport, markets) {
    var h = state.data.historical_backtest, groups = "";
    if (h && h.sports) (sport === "all" ? SPORTS : [sport]).forEach(function (sp) {
      var x = h.sports[sp];
      if (!x) return;
      markets.forEach(function (m) {
        var prefix = m === "win" ? "ml" : m === "margin" ? "spread" : "total";
        var a = x[prefix + "_brier"], b = x[prefix + "_close"];
        if (!num(a) || !num(b)) return;
        a *= 100; b *= 100;
        var max = Math.max(a, b, .00001), who = rcWho(a, b);
        var body = [[ "Russdex", a, who ], [ "Closing line", b, "book" ]].map(function (v, i) {
          var y = 5 + i * 28;
          return rcText(0, y + 13, i ? "Close" : "Russdex") + '<rect class="rc-track" x="60" y="' + y + '" width="220" height="18" rx="3"/><rect class="rc-fill-' + v[2] + '" x="60" y="' + y + '" width="' + (220 * v[1] / max).toFixed(1) + '" height="18" rx="3"/>' + rcText(289, y + 13, fixed(v[1], 2), "start", "rc-strong");
        }).join("");
        groups += '<div class="rc-bar-group">' + sportTag(sp) + " <b>" + RC_MARKETS[m] + '</b><span class="rc-mini">' + (num(x.n_games) ? rcCount(x.n_games, "game") : "") + "</span>" +
          rcSvg(340, 62, sportLabel(sp) + " historical " + RC_MARKETS[m] + ": Russdex " + fixed(a, 2) + ", closing line " + fixed(b, 2), body) + rcVerdict(a, b, "win", "") + "</div>";
      });
    });
    return '<details class="more rc-history"' + (state.open["m:rc-history"] ? " open" : "") + '><summary data-act="more" data-id="rc-history">Past seasons: Russdex vs closing lines</summary><p class="rc-note">Separate historical backtest. These games are not included in the live results above. All values are squared probability errors × 100, including spread and total probabilities. Lower is better.</p>' +
      (groups ? '<div class="rc-bars">' + groups + "</div>" : rcEmpty("No historical closing-line comparison is available for this selection.")) + "</details>";
  }

  function rcOverview(sport, rows, markets) {
    var n = rcGames(rows);
    var html = '<section class="card results-accuracy" id="results-accuracy"><div class="results-card-head"><h2>Russdex vs Books</h2>' +
      (n ? "<span>" + rcCount(n, "game") + "</span>" : "") + "</div>";
    if (!n) return html + rcEmpty("No finished " + (sport === "all" ? "" : sportLabel(sport) + " ") + "games with both Russdex and a sportsbook line yet.") + "</section>";
    var normalized = sport === "all";
    var shown = markets.filter(function (m) { return !isUfc(sport) || m !== "margin" || rows.some(function (r) { return r.m === m; }); });
    if (normalized) {
      html += '<div class="results-compare">';
      shown.forEach(function (m) {
        var list = rows.filter(function (r) { return r.m === m; }), x = rcStats(list);
        html += '<div class="results-compare-row" data-results-market="' + m + '"><span>' + (m === "win" ? "Winners picked" : RC_MARKETS[m] + " error") + "</span>";
        if (!x.n) html += '<span class="muted">No games yet</span>';
        else if (m === "win") {
          var w = x.modelHits > x.marketHits ? "model" : x.modelHits < x.marketHits ? "books" : "tie";
          html += '<span class="results-compare-value"><b class="rc-' + w + '">' + x.modelHits + " of " + x.modelPicks + "</b><small>Books: " + x.marketHits + " of " + x.marketPicks + "</small></span>";
        } else {
          var rel = rcRelative(list), who = rcWho(rel.model, rel.market);
          html += '<span class="results-compare-value"><b class="rc-' + who + '">' + rcSigned(rel.model) + "</b>" +
            (num(rel.model) ? "<small>vs books</small>" : "") + "</span>";
        }
        html += "</div>";
      });
      html += "</div>";
      if (shown.indexOf("margin") >= 0 || shown.indexOf("total") >= 0)
        html += '<p class="rc-note">Negative % means Russdex missed by less than the books.</p>';
    } else {
      html += '<table class="data results-compare-table"><thead><tr><th scope="col">Average miss</th><th scope="col">Russdex</th><th scope="col">Books</th></tr></thead><tbody>';
      shown.forEach(function (m) {
        var x = rcStats(rows.filter(function (r) { return r.m === m; })), win = m === "win";
        var us = win ? (x.modelPicks ? x.modelHits / x.modelPicks : null) : x.model;
        var them = win ? (x.marketPicks ? x.marketHits / x.marketPicks : null) : x.market;
        var who = win ? rcWho(them, us) : rcWho(us, them);
        html += '<tr data-results-market="' + m + '"><th scope="row">' + (win ? "Winners picked" : RC_MARKETS[m]) + "</th>" +
          '<td class="' + (who === "model" ? "rc-model" : "") + '">' + (!x.n ? "—" : win ? x.modelHits + " of " + x.modelPicks : rcFmt(m, x.model)) + "</td>" +
          '<td class="' + (who === "books" ? "rc-model" : "") + '">' + (!x.n ? "—" : win ? x.marketHits + " of " + x.marketPicks : rcFmt(m, x.market)) + "</td></tr>";
      });
      html += "</tbody></table>";
      if (shown.indexOf("margin") >= 0 || shown.indexOf("total") >= 0)
        html += '<p class="rc-note">Misses are in ' + esc(unitOf(sport)) + ". Smaller is better.</p>";
    }
    return html + "</section>";
  }

  function resultsDashboard(sport, part) {
    var data = rcData(sport), markets = rcMarkets(), rows = data.rows.filter(function (r) { return markets.indexOf(r.m) >= 0; });
    var current = markets.length === 1 ? markets[0] : "all";
    var filter = '<div class="rc-market-filter" role="group" aria-label="Market">' + [["all", "All markets"], ["margin", "Spread"], ["total", "Total"], ["win", "Winner"]].map(function (m) {
      return '<button type="button" data-act="result-market" data-k="' + m[0] + '" aria-pressed="' + (current === m[0]) + '">' + m[1] + "</button>";
    }).join("") + "</div>";
    var top = "", details = "";
    if (part !== "details") {
      top = safely("Accuracy summary", function () { return rcOverview(sport, rows, markets); });
      if (rows.length || part !== "summary") top += fold("performance-trend","Performance over time","See the detailed chart",'<div class="results-main-chart">' + safely("Performance trend", function () { return rcTrend(rows, markets); }) + "</div>");
      if (current !== "all" && part === "summary") top += '<p class="results-filter-note">Showing ' + esc(RC_MARKETS[current].toLowerCase()) + ' only. <button type="button" class="text-link" data-act="result-market" data-k="all">Show all markets</button></p>';
    }
    if (part !== "summary") {
      details = fold("accuracy-details", "Accuracy details", "Every sport and market, compared with the books",
        '<div class="rc-dashboard">' + filter + safely("Scorecard", function () { return rcScore(sport, data, rows, markets); }) +
        (part === "details" ? safely("Accuracy", function () { return accuracyBlock(sport); }) : "") + "</div>") +
      '<div class="rc-dashboard results-secondary">' +
      fold("charts", "More charts", "By sport, reliability, and closing lines", safely("Head-to-head chart", function () { return rcHead(sport, rows, markets); }) + '<div class="rc-chart-grid">' +
      safely("Weight chart", function () { return rcWeights(sport, rows, markets); }) +
      safely("Calibration chart", function () { return rcCalibration(rows, markets); }) +
      safely("Closing-line breakdown", function () { return rcClosingBlock(sport, markets); }) + "</div>") +
      (part === "details" ? "" : fold("games", "Game by game", "Russdex, the sportsbooks and the final", safely("Game comparisons", function () { return rcGameList(sport, data, rows, markets); })) +
      safely("Historical comparison", function () { return rcHistorical(sport, markets); })) + "</div>";
    }
    return '<div class="rc-dashboard' + (part ? " results-" + part : "") + '">' + top + details + "</div>";
  }

  function resultsGameComparisons(sport) {
    var data = rcData(sport), markets = rcMarkets(), rows = data.rows.filter(function (r) { return markets.indexOf(r.m) >= 0; });
    return '<div class="rc-dashboard results-secondary">' + fold("games", "Game by game", "Russdex, the sportsbooks and the final", safely("Game comparisons", function () { return rcGameList(sport, data, rows, markets); })) + "</div>";
  }

  // Long sections stay folded until tapped, so the page opens on the record itself.
  function fold(id, title, note, body) {
    return body ? '<details class="more fold"' + (state.open["m:" + id] ? " open" : "") + '><summary data-act="more" data-id="' + id + '"><span>' + title + (note ? "<small>" + note + "</small>" : "") + '</span></summary><div class="fold-body">' + body + "</div></details>" : "";
  }
  // The record since tracking began. The table under it only reaches back ten days.
  function lifetimePicks(sport) {
    var p = state.data.performance || {}, S = p.sports || {}, rows = (sport === "all" ? SPORTS : [sport]).filter(function (s) { return S[s] && S[s].last && S[s].last.graded; });
    if (!rows.length) return "";
    return '<section class="card"><p class="section-note">Our side on every graded game since ' + esc(shortDay(etDay(p.since))) + '. Nothing drops off this one.</p><table class="data"><thead><tr><th></th><th>Games</th><th>Spread</th><th>Total</th><th>Winner</th></tr></thead><tbody>' + rows.map(function (s) {
      var x = S[s].last; return "<tr><td><b>" + sportLabel(s) + "</b></td><td>" + x.graded + "</td>" + ["spread", "total", "winner"].map(function (m) { return "<td>" + (s==="soccer"&&m==="winner"&&p.soccer_winner_scoring!=="three_way_brier_half"?"—":x[m].w + "-" + x[m].l) + "</td>"; }).join("") + "</tr>";
    }).join("") + "</tbody></table></section>";
  }
  // Plain-language Results, from complete published ledgers rather than the rolling play log.
  var MONITOR_CATEGORIES = {model_props:"Russdex player props",main_price:"Better game prices",prop_price:"Better player prices",early:"Early totals",wind:"Windy NFL unders"};
  var MONITOR_PERIODS = [["today","Today"],["yesterday","Yesterday"],["week","7 days"],["month","30 days"],["all","All time"]];
  var MONITOR_FIELDS = ["w","l","p","void","open","units","games","close_n","close_positive","close_sum","moved_n","moved_positive"];
  function monitorBlocks(period,sport) {
    var sports = period && period.sports || {};
    return (sport === "all" ? SPORTS : [sport]).filter(function(s){return !!sports[s];}).map(function(s){return [s,sports[s]];});
  }
  function monitorSum(blocks,category) {
    var total={max_per_game:0};
    MONITOR_FIELDS.forEach(function(k){total[k]=0;});
    blocks.forEach(function(pair){
      var x=(pair[1].plays||{})[category];
      if(!x)return;
      MONITOR_FIELDS.forEach(function(k){total[k]+=num(x[k])?x[k]:0;});
      total.max_per_game=Math.max(total.max_per_game,x.max_per_game||0);
    });
    return total;
  }
  function monitorRecord(x) { return x.w+"–"+x.l+(x.p?"–"+x.p:""); }
  function monitorReturn(x) { var n=x.w+x.l+x.p; return n ? signedPct(x.units/n,1) : "—"; }
  function monitorCount(x) { return x.w+x.l+x.p; }
  function monitorPlayNote(x) {
    var n=monitorCount(x);
    return (n?rcCount(n,"graded play")+" across "+rcCount(x.games,"game"):"No graded plays")+(x.open?" · "+x.open+" waiting":"")+(x.close_n?" · "+x.close_positive+"/"+x.close_n+" better closes":"");
  }
  function monitorPriceDetails(blocks, category, x) {
    var rows=blocks.filter(function(pair){return (pair[1].plays||{})[category];});
    return '<p class="rc-note">Return assumes one equal unit per recorded play, not real-money winnings. Pushes return the unit. Voids are excluded; all prices are the original posted prices.</p>'+
      (x.games?'<p><b>'+x.max_per_game+'</b> was the most plays from a single game. '+(x.max_per_game>1?'Plays in one game can be correlated, so the number of separate games matters.':'')+'</p>':'')+
      '<div class="table-scroll"><table class="data monitor-table"><thead><tr><th>Sport</th><th>Record</th><th>Return</th><th>Games</th><th>Waiting</th></tr></thead><tbody>'+
      rows.map(function(pair){var r=pair[1].plays[category];return '<tr><th>'+esc(sportLabel(pair[0]))+'</th><td>'+monitorRecord(r)+'</td><td>'+monitorReturn(r)+'</td><td>'+r.games+'</td><td>'+r.open+'</td></tr>';}).join("")+
      '</tbody></table></div><h3>Were the posted prices better?</h3>'+
      (x.close_n?'<p><b>'+x.close_positive+' of '+x.close_n+'</b> same-line prices beat the later fair price. Average value <b>'+signedPct(x.close_sum/x.close_n,1)+'</b>.</p>':'<p>No qualifying same-line closing prices yet.</p>')+
      (x.moved_n?'<p>'+x.moved_positive+' of '+x.moved_n+' changed lines moved in the pick’s favor.</p>':'')+
      '<p class="rc-note">Only a later quote in the last hour before start counts.'+(category.indexOf("model_props")===-1?' Price-watch quotes require at least two books.':' Russdex prop quotes are the last saved fair prices; book counts are not recorded.')+' '+x.void+' void'+(x.void===1?'':'s')+'.</p>';
  }
  function monitorMetricRows(blocks, market) {
    return blocks.map(function(pair){return [pair[0],(pair[1].accuracy||{})[market]];}).filter(function(pair){return pair[1]&&pair[1].n;});
  }
  function monitorMetricSummary(list,market,sport) {
    var n=0,model=0,books=0,h=0,p=0,bh=0,bp=0,rel=0,rn=0;
    list.forEach(function(pair){var x=pair[1];n+=x.n;model+=x.model*x.n;books+=x.books*x.n;h+=x.model_hits; p+=x.model_picks;bh+=x.books_hits;bp+=x.books_picks;
      if(x.books>0){rn+=x.n;rel+=x.n*(x.model-x.books)/x.books;}});
    if(!n)return ["—","No paired forecasts yet",""];
    if(market==="win")return [h+" of "+p,"Books: "+bh+" of "+bp,rcWho(bp?bh/bp:null,p?h/p:null)];
    if(sport==="all"){
      if(!rn)return ["—","Books had zero error for these samples",""];
      var r=rel/rn;
      return [Math.abs(r)<.0005?"Even":pct(Math.abs(r),1)+" "+(r<0?"smaller":"larger"),"Average miss vs books",r<-.0005?"model":r>.0005?"books":"tie"];
    }
    return [fixed(model/n,1)+" "+unitOf(sport),"Books: "+fixed(books/n,1)+" "+unitOf(sport),rcWho(model,books)];
  }
  function monitorMetricDetails(list,market) {
    if(!list.length)return rcEmpty("No comparable saved pregame forecasts.");
    return '<p class="rc-note">'+(market==="win"?'Correct picks use the most likely outcome. Draws are included in soccer. Probability error (Brier × 100) also measures how accurate the stated chances were, even when the pick loses.':'An average miss is the distance between the forecast and final score, in that sport’s own scoring units. A positive bias means the forecast was too high; negative means it was too low.')+' Lower error is better.</p>'+
      '<div class="table-scroll"><table class="data monitor-table"><thead><tr><th>Sport</th><th>Games</th><th>Russdex</th><th>Books</th><th>Test mix</th></tr></thead><tbody>'+
      list.map(function(pair){var sp=pair[0],x=pair[1],who=rcWho(x.model,x.books);return '<tr><th>'+esc(sportLabel(sp))+(market==="win"?'<small>'+x.model_hits+'/'+x.model_picks+' right · books '+x.books_hits+'/'+x.books_picks+'</small>':'<small>'+esc(unitOf(sp))+'</small>')+'</th><td>'+x.n+'</td><td class="rc-'+who+'">'+rcFmt(market,x.model)+'</td><td>'+rcFmt(market,x.books)+'</td><td>'+rcFmt(market,x.mix)+'</td></tr>'+(market!=="win"?'<tr><td colspan="5"><small>Average direction: Russdex '+(x.model_bias>0?"+":"")+fixed(x.model_bias,2)+' · books '+(x.books_bias>0?"+":"")+fixed(x.books_bias,2)+'</small></td></tr>':"");}).join("")+
      '</tbody></table></div><p class="rc-note">Test mix: 15% Russdex and 85% books, saved before the game. Research only; not used to change the live model.</p>';
  }
  function monitorDisclosure(id,title,value,note,body,who) {
    return '<details class="monitor-disclosure"' +(state.open["m:"+id]?" open":"")+'><summary data-act="more" data-id="'+esc(id)+'"><span><b>'+esc(title)+'</b><small>'+esc(note)+'</small></span><strong class="rc-'+(who||"none")+'">'+esc(value)+'</strong></summary><div class="monitor-body">'+body+'</div></details>';
  }
  function monitorHealth(report,blocks) {
    var source=report.sources||{}, latest=source.projections||(state.data.meta||{}).generated_at_et,
        age=(Date.now()-Date.parse(latest))/6e4, late=!isFinite(age)||age>90;
    var behind=blocks.reduce(function(n,p){return n+(p[1].overdue||0);},0);
    var labels={projections:"Projections",forecasts:"Forecast grading",price_watch:"Price grading",props:"Prop grading",timing:"Timing study"};
    function stale(t){var mins=(Date.now()-Date.parse(t))/6e4;return !isFinite(mins)||mins>90||mins< -1;}
    var staleCount=Object.keys(labels).filter(function(k){return stale(k==="projections"?latest:source[k]);}).length;
    late=late||staleCount>0;
    var body='<table class="data monitor-table"><tbody>'+Object.keys(labels).map(function(k){
      var t=k==="projections"?latest:source[k],isStale=stale(t);
      return '<tr><th>'+labels[k]+'</th><td>'+ (t?esc(formatET(t)):"Not published")+'</td><td class="'+(isStale?"warn-text":"")+'">'+(isStale?"Behind":"Current")+'</td></tr>';
    }).join("")+'</tbody></table><p class="rc-note">A game still waiting after six hours is flagged for review; it may be postponed, abandoned or missing a result.</p><p><a class="text-link" href="https://github.com/russthebus417/sports-projections-model/actions/workflows/free-projections.yml">Open GitHub update history</a></p>';
    return monitorDisclosure("monitor-health","Data and grading",late?"Behind":"Current", (latest?"Updated "+formatET(latest):"No publication timestamp")+(staleCount?" · "+staleCount+" source"+(staleCount===1?"":"s")+" behind":"")+(behind?" · "+behind+" older games waiting":""),body,late?"books":"model");
  }
  function monitorResearch(report,sport) {
    var all=report.periods.all||{}, evidence=(all.evidence||[]).filter(function(x){return sport==="all"||x.sport===sport;});
    var ready=evidence.filter(function(x){return x.review_ready;}).length;
    var body='<p class="rc-note">The production forecast stays unchanged. We review one sport, market and model version at a time after at least '+report.minimum_games+' paired games and '+report.minimum_days+' game days. Reaching that threshold starts review; it is not proof of an advantage.</p>'+
      (evidence.length?'<div class="table-scroll"><table class="data monitor-table"><thead><tr><th>Sport / market</th><th>Games</th><th>Days</th><th>Test mix vs books</th></tr></thead><tbody>'+evidence.map(function(x){var gain=x.books? (x.books-x.mix)/x.books:null;return '<tr><th>'+esc(sportLabel(x.sport)+" · "+RC_MARKETS[x.market])+'<small>'+esc(x.version)+'</small></th><td>'+x.n+'/'+report.minimum_games+'</td><td>'+x.days+'/'+report.minimum_days+'</td><td>'+ (gain==null?"—":signedPct(gain,1))+'</td></tr>';}).join("")+'</tbody></table></div>':rcEmpty("No graded research comparisons yet."))+
      '<p class="rc-note">Positive mix advantage means smaller errors than the books. Results are from the full tracked period, separate from the date filter.</p>';
    return monitorDisclosure("monitor-research","Model experiments",ready?ready+" ready for review":"Still learning",evidence.length?ready+" of "+evidence.length+" version/market groups meet the minimum":"Waiting for saved results",body,ready?"model":"none");
  }
  function monitorTiming(report,sport) {
    var rows=(report.timing||[]).filter(function(x){return sport==="all"||x.sport===sport;});
    var withActual=rows.filter(function(x){return x.actual&&x.actual.n;});
    var ordered=["12-36h","6-12h","2-6h","30m-2h","near_close"];
    var label={"12-36h":"12–36 hours","6-12h":"6–12 hours","2-6h":"2–6 hours","30m-2h":"30 min–2 hours","near_close":"Last 30 minutes"};
    var body='<p class="rc-note">For each window, the latest genuinely pregame forecast is compared with the books and the actual result. The 15% test mix is research only. Different windows may cover different games, so don’t compare raw misses across windows as if the samples were identical.</p>';
    if(!rows.length)body+=rcEmpty("Waiting for timing-study data.");
    (sport==="all"?SPORTS:[sport]).forEach(function(sp){
      var list=rows.filter(function(x){return x.sport===sp;}).sort(function(a,b){return ordered.indexOf(a.window)-ordered.indexOf(b.window)||a.metric.localeCompare(b.metric);});
      if(!list.length)return;
      body+='<details class="rc-details"><summary>'+esc(sportLabel(sp))+' · '+list.length+' window/market groups</summary><div class="table-scroll"><table class="data monitor-table"><thead><tr><th>Before start / market</th><th>Finished</th><th>Us / books / mix</th><th>Line moved toward us</th></tr></thead><tbody>'+list.map(function(x){
        var a=x.actual,e=a&&a.errors,z=x.direction||{}, scale=x.metric==="win"?100:1;
        return '<tr><th>'+esc(label[x.window]||x.window)+'<small>'+esc(RC_MARKETS[x.metric]||x.metric)+(x.metric==="win"&&sp==="soccer"?" (home win only)":"")+'</small><small>'+esc(x.model_version||"Unrecorded")+'</small></th><td>'+(a?a.n:"—")+'</td><td>'+(e?fixed(e.model*scale,2)+' / '+fixed(e.market*scale,2)+' / '+fixed(e.blend15*scale,2):"—")+'</td><td>'+(z.moved?z.toward_model+' of '+z.moved:"—")+'</td></tr>';
      }).join("")+'</tbody></table></div></details>';
    });
    return monitorDisclosure("monitor-timing","Best time to forecast",withActual.length?withActual.length+" tested groups":"Collecting data","Compare forecasts hours before the game and near kickoff",body,"none");
  }
  function diagnosticComparisons(blocks) {
    var prices=[], factors=[];
    blocks.forEach(function(pair) {
      var sp=pair[0], data=pair[1];
      ["margin","total"].forEach(function(m){
        var r=(data.price_accuracy||{})[m]; if(r&&r.n) prices.push([sp,m,r]);
      });
      Object.keys(data.factor_accuracy||{}).forEach(function(k){
        var r=data.factor_accuracy[k]; if(r&&r.n) factors.push([sp,k,r]);
      });
    });
    var priceBody='<p class="rc-note">A puck line of ±1.5 does not mean a team is expected to win by 1.5. We remove the vig and use both prices to estimate the expected score. These are estimates based on the scoring distribution, not official book forecasts. Hockey and baseball use only book lines and prices for the scoring assumptions. At least two books and a saved pregame snapshot are required. All three columns use identical games.</p>'+
      (prices.length?'<div class="table-scroll"><table class="data monitor-table"><thead><tr><th>Sport / metric</th><th>Games</th><th>Russdex</th><th>Book estimate</th><th>Posted line</th></tr></thead><tbody>'+prices.map(function(x){
        var r=x[2]; return '<tr><th>'+esc(sportLabel(x[0]))+'<small>'+esc(RC_MARKETS[x[1]])+'</small></th><td>'+r.n+'</td><td>'+fixed(r.model,2)+'</td><td>'+fixed(r.market,2)+'</td><td>'+fixed(r.posted_line,2)+'</td></tr>';
      }).join("")+'</tbody></table></div>':rcEmpty("Waiting for newly saved odds-implied score comparisons to finish."))+
      '<p class="rc-note">Lower average miss is better. Older posted-line results are preserved separately above.</p>';
    var factorBody='<p class="rc-note">Independent, fixed tests on identical saved games. No change to the production forecast. Lower error is better.</p>'+
      (factors.length?factors.map(function(x){
        var r=x[2], c=x[1]==="cbb_mismatch", title=c?"College basketball: mismatch scoring boost":"NBA: win chance before vs after simulation";
        function row(label,v){return '<tr><th>'+esc(label)+'</th><td>'+v.n+'</td><td>'+fixed(v.baseline,2)+'</td><td>'+fixed(c?v.half:v.pre_sim,2)+'</td>'+(c?'<td>'+fixed(v.none,2)+'</td>':"")+'</tr>';}
        return '<h3>'+esc(title)+'</h3><div class="table-scroll"><table class="data monitor-table"><thead><tr><th>Sample</th><th>Games</th><th>Current</th><th>'+(c?"Half boost":"Before sim")+'</th>'+(c?'<th>No boost</th>':"")+'</tr></thead><tbody>'+
          row("All games",r)+(c&&r.affected&&r.affected.n?row("Boost applied",r.affected):"")+'</tbody></table></div>';
      }).join(""):rcEmpty("Waiting for the first graded diagnostic tests."));
    return monitorDisclosure("monitor-price-accuracy","Odds-implied score accuracy",prices.length?"Compare":"Collecting data","Account for the prices, not just the posted line",priceBody,"none")+
      monitorDisclosure("monitor-factor-accuracy","Forecast diagnostics",factors.length?"Compare":"Collecting data","College scoring boost and NBA win probabilities",factorBody,"none");
  }

  // ----- Russdex Results visual charts (inline SVG, presentation only) -----
  function rxPeriodRows(sport, period) {
    var all = rcData(sport).rows, from = period && period.from ? period.from : "", to = period && period.to ? period.to : "9999-99-99";
    var out = { win: [], margin: [], total: [] };
    all.forEach(function (r) {
      var d = etDay(r.g && r.g.start_utc);
      if (from && d && d < from) return;
      if (to && d && d > to) return;
      if (out[r.m]) out[r.m].push(r);
    });
    return out;
  }
  function rxWinHit(r, which) {
    var p = which === "market" ? r.market : r.model;
    var pick = Array.isArray(p) ? soccerPick(p) : p === 0.5 ? null : p > 0.5 ? 1 : 0;
    if (pick == null) return null;
    return pick === r.actual ? 1 : 0;
  }
  function rxRingSvg(frac, color, size) {
    var s = size || 40, r = (s - 6) / 2, c = 2 * Math.PI * r, f = isFinite(frac) ? Math.max(0, Math.min(1, frac)) : 0;
    var off = c * (1 - f);
    return '<svg class="rx-ring" width="' + s + '" height="' + s + '" viewBox="0 0 ' + s + " " + s + '" aria-hidden="true">' +
      '<circle cx="' + (s / 2) + '" cy="' + (s / 2) + '" r="' + r.toFixed(1) + '" fill="none" stroke="rgba(98,200,255,.14)" stroke-width="4.2"/>' +
      '<circle class="rx-ring-arc" cx="' + (s / 2) + '" cy="' + (s / 2) + '" r="' + r.toFixed(1) + '" fill="none" stroke="' + color + '" stroke-width="4.2" stroke-linecap="round" stroke-dasharray="' + c.toFixed(2) + '" stroke-dashoffset="' + off.toFixed(2) + '" transform="rotate(-90 ' + (s / 2) + " " + (s / 2) + ')"/>' +
      "</svg>";
  }
  function rxSparkSvg(vals, stroke, gradId) {
    if (!vals || vals.length < 2) return "";
    var w = 68, h = 24, pad = 2.5, mn = Math.min.apply(null, vals), mx = Math.max.apply(null, vals);
    if (mx - mn < 0.001) { mn -= 0.1; mx += 0.1; }
    var pts = vals.map(function (v, i) {
      var x = pad + (i / (vals.length - 1)) * (w - pad * 2);
      var y = h - pad - ((v - mn) / (mx - mn)) * (h - pad * 2);
      return [x, y];
    });
    var line = pts.map(function (p) { return p[0].toFixed(1) + "," + p[1].toFixed(1); }).join(" ");
    var area = pts[0][0].toFixed(1) + "," + h + " " + line + " " + pts[pts.length - 1][0].toFixed(1) + "," + h;
    var last = pts[pts.length - 1];
    return '<svg class="rx-spark" width="' + w + '" height="' + h + '" viewBox="0 0 ' + w + " " + h + '" aria-hidden="true">' +
      '<defs><linearGradient id="' + gradId + '" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stop-color="' + stroke + '" stop-opacity=".38"/><stop offset="100%" stop-color="' + stroke + '" stop-opacity="0"/></linearGradient></defs>' +
      '<polygon points="' + area + '" fill="url(#' + gradId + ')"/>' +
      '<polyline class="rx-spark-line" fill="none" stroke="' + stroke + '" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" points="' + line + '"/>' +
      '<circle cx="' + last[0].toFixed(1) + '" cy="' + last[1].toFixed(1) + '" r="2.6" fill="' + stroke + '"/>' +
      "</svg>";
  }
  function rxRunningCloser(rows) {
    var vals = [], closer = 0, total = 0;
    rows.forEach(function (r) {
      total++;
      if (rcWho(r.em, r.eb) === "model") closer++;
      vals.push(closer / total);
    });
    if (vals.length > 18) {
      var step = (vals.length - 1) / 15, sampled = [];
      for (var i = 0; i < 16; i++) sampled.push(vals[Math.round(i * step)]);
      return sampled;
    }
    return vals;
  }
  function rxHeroTiles(blocks, sport, pRows) {
    var winRows = monitorMetricRows(blocks, "win");
    var mHits = 0, mPicks = 0, bHits = 0, bPicks = 0;
    winRows.forEach(function (pair) { var x = pair[1]; mHits += x.model_hits; mPicks += x.model_picks; bHits += x.books_hits; bPicks += x.books_picks; });
    var winRate = mPicks ? mHits / mPicks : null, bookRate = bPicks ? bHits / bPicks : null;
    var winWho = winRate != null && bookRate != null ? (winRate > bookRate + 0.0005 ? "good" : winRate < bookRate - 0.0005 ? "bad" : "neutral") : "neutral";
    var winColor = winWho === "good" ? "var(--good)" : winWho === "bad" ? "var(--bad)" : "var(--blue)";

    function accTile(market, title, sparkId) {
      var list = monitorMetricRows(blocks, market), n = 0, mod = 0, bks = 0, rel = 0, rn = 0, closer = 0;
      list.forEach(function (pair) {
        var x = pair[1]; n += x.n; mod += x.model * x.n; bks += x.books * x.n; closer += x.closer || 0;
        if (x.books > 0) { rn += x.n; rel += x.n * (x.model - x.books) / x.books; }
      });
      var val = "—", sub = "No finished games", cls = "neutral", stroke = "#62c8ff";
      if (n) {
        if (sport === "all" && rn) {
          var r = rel / rn;
          val = Math.abs(r) < 0.0005 ? "Even" : (r < 0 ? "-" : "+") + pct(Math.abs(r), 1);
          sub = (r < -0.0005 ? "Smaller miss" : r > 0.0005 ? "Larger miss" : "Tied") + " · " + closer + "/" + n + " closer";
          cls = r < -0.0005 ? "good" : r > 0.0005 ? "bad" : "neutral";
        } else {
          var avgM = mod / n, avgB = bks / n;
          val = fixed(avgM, 1) + " " + unitOf(sport);
          sub = "Books " + fixed(avgB, 1) + " · " + closer + "/" + n + " closer";
          cls = avgM < avgB - 0.005 ? "good" : avgM > avgB + 0.005 ? "bad" : "neutral";
        }
        stroke = cls === "good" ? "#62dda8" : cls === "bad" ? "#ff8e9d" : "#62c8ff";
      }
      var spark = rxSparkSvg(rxRunningCloser(pRows[market] || []), stroke, sparkId);
      return '<button type="button" class="rx-hero-tile rx-tone-' + cls + '" data-act="rx-drill" data-k="' + (market === "margin" ? "spread" : "total") + '" aria-haspopup="dialog" aria-label="' + esc(title + ": " + val + ". " + sub + ". How we got it") + '">' +
        '<div class="rx-hero-top"><span class="rx-hero-lbl">' + esc(title) + '</span>' + spark + '</div>' +
        '<strong class="rx-hero-val">' + esc(val) + '</strong>' +
        '<span class="rx-hero-sub">' + esc(sub) + '</span>' + rxdHint() + '</button>';
    }

    var bestCat = null, bestStats = null;
    Object.keys(MONITOR_CATEGORIES).forEach(function (cat) {
      var x = monitorSum(blocks, cat), cnt = monitorCount(x);
      if (!cnt) return;
      if (!bestStats || cnt > monitorCount(bestStats) || (cnt === monitorCount(bestStats) && x.units > bestStats.units)) {
        bestCat = cat; bestStats = x;
      }
    });
    var playVal = "Waiting", playSub = "No graded plays yet", playFrac = 0, playCls = "neutral", playColor = "var(--violet)";
    if (bestStats) {
      var pn = monitorCount(bestStats), ret = pn ? bestStats.units / pn : 0, wr = (bestStats.w + bestStats.l) ? bestStats.w / (bestStats.w + bestStats.l) : 0;
      playVal = signedPct(ret, 1);
      playSub = monitorRecord(bestStats) + " · " + (bestCat === "model_props" ? "Player props" : bestCat === "main_price" ? "Game prices" : bestCat === "prop_price" ? "Prop prices" : "Early totals");
      playFrac = wr;
      playCls = bestStats.units > 0.001 ? "good" : bestStats.units < -0.001 ? "bad" : "neutral";
      playColor = playCls === "good" ? "var(--good)" : playCls === "bad" ? "var(--bad)" : "var(--violet)";
    }

    return '<div class="rx-hero-grid" aria-label="Performance highlights">' +
      '<button type="button" class="rx-hero-tile rx-tone-' + winWho + '" data-act="rx-drill" data-k="winners" aria-haspopup="dialog" aria-label="Winners: ' + (winRate != null ? pct(winRate, 1) : "no finished games") + '. How we got it">' +
        '<div class="rx-hero-row"><div class="rx-hero-copy"><span class="rx-hero-lbl">Winners</span>' +
        '<strong class="rx-hero-val">' + (winRate != null ? pct(winRate, 1) : "—") + '</strong></div>' +
        rxRingSvg(winRate != null ? winRate : 0, winColor, 38) + '</div>' +
        '<span class="rx-hero-sub">' + (mPicks ? mHits + "–" + (mPicks - mHits) + (bookRate != null ? " · Books " + pct(bookRate, 1) : "") : "No finished games") + '</span>' + rxdHint() + '</button>' +
      accTile("margin", "Spread", "rxSparkSpr") +
      accTile("total", "Total", "rxSparkTot") +
      '<button type="button" class="rx-hero-tile rx-tone-' + playCls + '" data-act="rx-drill" data-k="plays" aria-haspopup="dialog" aria-label="Top plays: ' + esc(playVal + ". " + playSub) + '. How we got it">' +
        '<div class="rx-hero-row"><div class="rx-hero-copy"><span class="rx-hero-lbl">Top plays</span>' +
        '<strong class="rx-hero-val">' + esc(playVal) + '</strong></div>' +
        rxRingSvg(playFrac, playColor, 38) + '</div>' +
        '<span class="rx-hero-sub">' + esc(playSub) + '</span>' + rxdHint() + '</button>' +
      '</div>';
  }

  function rxVsBooksChart(blocks, sport) {
    var winList = monitorMetricRows(blocks, "win");
    var sprList = monitorMetricRows(blocks, "margin");
    var totList = monitorMetricRows(blocks, "total");
    if (!winList.length && !sprList.length && !totList.length) return "";

    function sumAcc(list) {
      var o = { n: 0, closer: 0, books_closer: 0, ties: 0, mHits: 0, mPicks: 0, bHits: 0, bPicks: 0, rel: 0, rn: 0, mod: 0, bks: 0 };
      list.forEach(function (pair) {
        var x = pair[1];
        o.n += x.n || 0; o.closer += x.closer || 0; o.books_closer += x.books_closer || 0; o.ties += x.ties || 0;
        o.mHits += x.model_hits || 0; o.mPicks += x.model_picks || 0; o.bHits += x.books_hits || 0; o.bPicks += x.books_picks || 0;
        o.mod += (x.model || 0) * (x.n || 0); o.bks += (x.books || 0) * (x.n || 0);
        if (x.books > 0) { o.rn += x.n; o.rel += x.n * (x.model - x.books) / x.books; }
      });
      return o;
    }

    var w = sumAcc(winList), s = sumAcc(sprList), t = sumAcc(totList);
    var rowsHtml = "";

    if (w.mPicks) {
      var mp = w.mHits / w.mPicks, bp = w.bPicks ? w.bHits / w.bPicks : 0;
      var wTip = "Winners: Russdex " + w.mHits + "/" + w.mPicks + " (" + pct(mp, 1) + ") vs Sportsbooks " + w.bHits + "/" + w.bPicks + " (" + pct(bp, 1) + ")";
      rowsHtml += '<button type="button" class="rx-vs-row" data-act="rx-drill" data-k="winners" aria-haspopup="dialog" data-tip="' + esc(wTip) + '">' +
        '<div class="rx-vs-head"><span>Winner hit rate</span><b>' + pct(mp, 1) + ' <small>vs ' + pct(bp, 1) + '</small></b>' + rxdHint("rxd-hint-inline") + '</div>' +
        '<div class="rx-pair-bars">' +
          '<div class="rx-pair-track"><span class="rx-pair-tag">RX</span><div class="rx-bar-bg"><span class="rx-bar-fill rx-fill-rx" style="--w:' + (mp * 100).toFixed(1) + '%"></span></div><em>' + w.mHits + '/' + w.mPicks + '</em></div>' +
          '<div class="rx-pair-track"><span class="rx-pair-tag">BK</span><div class="rx-bar-bg"><span class="rx-bar-fill rx-fill-bk" style="--w:' + (bp * 100).toFixed(1) + '%"></span></div><em>' + w.bHits + '/' + w.bPicks + '</em></div>' +
        '</div></button>';
    }

    function splitRow(label, o) {
      if (!o.n) return "";
      var tot = o.closer + o.ties + o.books_closer || o.n;
      var pRx = (o.closer / tot) * 100, pTie = (o.ties / tot) * 100, pBk = (o.books_closer / tot) * 100;
      var edgeStr = sport === "all" && o.rn ? (Math.abs(o.rel / o.rn) < 0.0005 ? "even avg miss" : pct(Math.abs(o.rel / o.rn), 1) + (o.rel < 0 ? " smaller" : " larger") + " avg miss")
        : "avg miss " + fixed(o.mod / o.n, 1) + " vs " + fixed(o.bks / o.n, 1) + " " + unitOf(sport);
      var tip = label + ": Russdex closer " + o.closer + " (" + fixed(pRx, 0) + "%), Books closer " + o.books_closer + " (" + fixed(pBk, 0) + "%)" + (o.ties ? ", " + o.ties + " ties" : "") + " · " + edgeStr;
      return '<button type="button" class="rx-vs-row" data-act="rx-drill" data-k="' + (label === "Spread" ? "spread" : "total") + '" aria-haspopup="dialog" data-tip="' + esc(tip) + '">' +
        '<div class="rx-vs-head"><span>' + esc(label) + ' closer</span><b><i class="up">' + o.closer + '</i> – <i class="down">' + o.books_closer + '</i>' + (o.ties ? ' <small>(' + o.ties + ' tie)</small>' : '') + '</b>' + rxdHint("rxd-hint-inline") + '</div>' +
        '<div class="rx-split-bar" aria-hidden="true">' +
          (pRx > 0 ? '<span class="rx-seg-good" style="--w:' + pRx.toFixed(1) + '%"></span>' : '') +
          (pTie > 0 ? '<span class="rx-seg-tie" style="--w:' + pTie.toFixed(1) + '%"></span>' : '') +
          (pBk > 0 ? '<span class="rx-seg-bad" style="--w:' + pBk.toFixed(1) + '%"></span>' : '') +
        '</div>' +
        '<div class="rx-split-labels"><span class="up">Russdex ' + fixed(pRx, 0) + '%</span><span class="down">Books ' + fixed(pBk, 0) + '%</span></div>' +
      '</button>';
    }

    rowsHtml += splitRow("Spread", s) + splitRow("Total", t);
    if (!rowsHtml) return "";
    return '<div class="rx-chart-box rx-vs-box">' + rowsHtml + '<div class="rx-tip-bar" role="status" aria-live="polite"><span class="rx-tip-text">Tap a row to see how it was worked out</span></div></div>';
  }

  function rxTrendChart(pRows, period, sport) {
    var m = state.rxTrendMetric === "margin" || state.rxTrendMetric === "total" ? state.rxTrendMetric : "win";
    var pills = '<div class="rx-pills" role="group" aria-label="Trend metric">' +
      [["win", "Winners"], ["margin", "Spread"], ["total", "Total"]].map(function (pair) {
        return '<button type="button" data-act="rx-trend-metric" data-k="' + pair[0] + '" aria-pressed="' + (m === pair[0]) + '">' + pair[1] + '</button>';
      }).join("") + '</div>';

    var raw = pRows[m] || [];
    var points = [];
    if (m === "win") {
      var mH = 0, mP = 0, bH = 0, bP = 0;
      raw.forEach(function (r) {
        var mh = rxWinHit(r, "model"), bh = rxWinHit(r, "market");
        if (mh != null) { mP++; mH += mh; }
        if (bh != null) { bP++; bH += bh; }
        if (mP > 0) {
          var day = etDay(r.g.start_utc);
          points.push({ day: day, n: mP, rx: (mH / mP) * 100, bk: bP ? (bH / bP) * 100 : null, rec: mH + "–" + (mP - mH), bkRec: bH + "–" + (bP - bH) });
        }
      });
    } else {
      var closer = 0, cnt = 0;
      raw.forEach(function (r) {
        cnt++;
        if (rcWho(r.em, r.eb) === "model") closer++;
        points.push({ day: etDay(r.g.start_utc), n: cnt, rx: (closer / cnt) * 100, bk: 50, closer: closer });
      });
    }

    // Group to end-of-day checkpoints if > 16 points, or downsample if still > 16
    if (points.length > 16) {
      var byDay = [], dayIdx = {};
      points.forEach(function (pt) {
        if (dayIdx[pt.day] == null) { dayIdx[pt.day] = byDay.length; byDay.push(pt); }
        else byDay[dayIdx[pt.day]] = pt;
      });
      if (byDay.length >= 2) points = byDay;
    }
    if (points.length > 16) {
      var step = (points.length - 1) / 13, slim = [];
      for (var si = 0; si < 14; si++) slim.push(points[Math.round(si * step)]);
      points = slim;
    }

    var title = m === "win" ? "Cumulative winner accuracy" : (m === "margin" ? "Cumulative spread closeness" : "Cumulative total closeness");
    var sub = m === "win" ? "Russdex vs sportsbooks over graded games" : "% of games Russdex beat the book line (50% = even)";

    if (points.length < 2) {
      return '<section class="card monitor-card rx-chart-card"><div class="monitor-head"><h3>' + esc(title) + '</h3>' + pills + '</div>' +
        '<p class="rc-note">' + esc(sub) + '</p>' +
        '<div class="rx-empty-box"><p>Needs at least 2 finished games in this window to plot a trend.</p>' +
        (state.resultPeriod !== "week" ? '<button type="button" class="rx-empty-btn" data-act="result-period" data-k="week">View 7 days</button>' : '') +
        '</div></section>';
    }

    var W = 360, H = 158, padL = 34, padR = 14, padT = 14, padB = 26;
    var vals = [];
    points.forEach(function (pt) { vals.push(pt.rx); if (pt.bk != null) vals.push(pt.bk); });
    var lo = Math.max(0, Math.floor((Math.min.apply(null, vals) - 8) / 10) * 10);
    var hi = Math.min(100, Math.ceil((Math.max.apply(null, vals) + 8) / 10) * 10);
    if (hi - lo < 20) { lo = Math.max(0, lo - 10); hi = Math.min(100, hi + 10); }
    var xOf = function (i) { return padL + (i / (points.length - 1)) * (W - padL - padR); };
    var yOf = function (v) { return padT + (1 - (v - lo) / (hi - lo)) * (H - padT - padB); };

    var grid = "";
    for (var g = 0; g <= 3; g++) {
      var gv = lo + (g / 3) * (hi - lo), gy = yOf(gv);
      grid += '<line x1="' + padL + '" y1="' + gy.toFixed(1) + '" x2="' + (W - padR) + '" y2="' + gy.toFixed(1) + '" stroke="rgba(170,183,214,.14)" stroke-dasharray="3 3"/>' +
        '<text x="' + (padL - 5) + '" y="' + (gy + 3.5).toFixed(1) + '" text-anchor="end" class="rx-axis-lbl">' + Math.round(gv) + '%</text>';
    }

    var rxPts = points.map(function (pt, i) { return xOf(i).toFixed(1) + "," + yOf(pt.rx).toFixed(1); }).join(" ");
    var areaPts = xOf(0).toFixed(1) + "," + (H - padB) + " " + rxPts + " " + xOf(points.length - 1).toFixed(1) + "," + (H - padB);
    var bkPts = points.filter(function (pt) { return pt.bk != null; }).length >= 2
      ? points.map(function (pt, i) { return pt.bk != null ? xOf(i).toFixed(1) + "," + yOf(pt.bk).toFixed(1) : ""; }).filter(Boolean).join(" ")
      : "";

    var dots = points.map(function (pt, i) {
      var cx = xOf(i).toFixed(1), cy = yOf(pt.rx).toFixed(1), isLast = i === points.length - 1;
      var tip = shortDay(pt.day) + " · " + pt.n + " games · " + (m === "win"
        ? "Russdex " + fixed(pt.rx, 1) + "% (" + pt.rec + ")" + (pt.bk != null ? " vs Books " + fixed(pt.bk, 1) + "% (" + pt.bkRec + ")" : "")
        : "Russdex closer on " + pt.closer + "/" + pt.n + " (" + fixed(pt.rx, 1) + "%)");
      return '<g class="rx-pt-hit' + (isLast ? " is-selected" : "") + '" data-act="rx-tip" data-tip="' + esc(tip) + '" role="button" tabindex="0" aria-label="' + esc(tip) + '">' +
        '<circle cx="' + cx + '" cy="' + cy + '" r="13" fill="transparent"/>' +
        '<circle class="rx-pt-dot" cx="' + cx + '" cy="' + cy + '" r="' + (isLast ? 4.4 : 3.2) + '"/>' +
      '</g>';
    }).join("");

    var xIdx = [0, Math.floor((points.length - 1) / 2), points.length - 1];
    var xLabels = xIdx.filter(function (v, idx, arr) { return arr.indexOf(v) === idx; }).map(function (idx) {
      var anc = idx === 0 ? "start" : idx === points.length - 1 ? "end" : "middle";
      return '<text x="' + xOf(idx).toFixed(1) + '" y="' + (H - 6) + '" text-anchor="' + anc + '" class="rx-axis-lbl">' + esc(shortDay(points[idx].day)) + '</text>';
    }).join("");

    var lastPt = points[points.length - 1];
    var defaultTip = shortDay(lastPt.day) + " · " + lastPt.n + " games · " + (m === "win"
      ? "Russdex " + fixed(lastPt.rx, 1) + "% (" + lastPt.rec + ")" + (lastPt.bk != null ? " vs Books " + fixed(lastPt.bk, 1) + "%" : "")
      : "Russdex closer on " + lastPt.closer + "/" + lastPt.n + " (" + fixed(lastPt.rx, 1) + "%)");

    var svg = '<svg class="rx-area-svg" viewBox="0 0 ' + W + " " + H + '" role="img" aria-label="' + esc(title) + '">' +
      '<defs>' +
        '<linearGradient id="rxAreaFill" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stop-color="#62c8ff" stop-opacity=".34"/><stop offset="65%" stop-color="#b794ff" stop-opacity=".12"/><stop offset="100%" stop-color="#b794ff" stop-opacity="0"/></linearGradient>' +
        '<linearGradient id="rxLineGrad" x1="0" y1="0" x2="1" y2="0"><stop offset="0%" stop-color="#b794ff"/><stop offset="100%" stop-color="#62c8ff"/></linearGradient>' +
      '</defs>' +
      grid +
      '<polygon class="rx-area-poly" points="' + areaPts + '" fill="url(#rxAreaFill)"/>' +
      (bkPts ? '<polyline fill="none" stroke="#8e9ec7" stroke-width="1.6" stroke-dasharray="4 4" points="' + bkPts + '"/>' : '') +
      '<polyline class="rx-area-line" fill="none" stroke="url(#rxLineGrad)" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round" points="' + rxPts + '"/>' +
      dots + xLabels + '</svg>';

    var legend = '<div class="rx-legend"><span><i class="rx-dot-rx"></i>Russdex</span><span><i class="rx-dot-bk"></i>' + (m === "win" ? "Sportsbooks" : "50% even") + '</span></div>';

    return '<section class="card monitor-card rx-chart-card"><div class="monitor-head"><h3>' + esc(title) + '</h3>' + pills + '</div>' +
      '<p class="rc-note">' + esc(sub) + '</p>' +
      '<div class="rx-chart-box">' + legend + svg +
      '<div class="rx-tip-bar is-active" role="status" aria-live="polite"><span class="rx-tip-text">' + esc(defaultTip) + '</span></div></div></section>';
  }

  function rxSportBreakdown(blocks, sport) {
    if (sport !== "all") return "";
    var active = blocks.filter(function (pair) { return (pair[1].paired_games || 0) > 0; });
    if (active.length < 2) return "";
    var m = state.rxSportMetric === "margin" || state.rxSportMetric === "total" ? state.rxSportMetric : "win";
    var pills = '<div class="rx-pills" role="group" aria-label="Sport breakdown metric">' +
      [["win", "Winners"], ["margin", "Spread"], ["total", "Total"]].map(function (pair) {
        return '<button type="button" data-act="rx-sport-metric" data-k="' + pair[0] + '" aria-pressed="' + (m === pair[0]) + '">' + pair[1] + '</button>';
      }).join("") + '</div>';

    var sorted = active.slice().sort(function (a, b) { return (b[1].paired_games || 0) - (a[1].paired_games || 0); });
    var rows = sorted.map(function (pair) {
      var sp = pair[0], acc = (pair[1].accuracy || {})[m];
      if (!acc || !acc.n) return "";
      var logo = sportLogo(sp);
      if (m === "win") {
        var mp = acc.model_picks ? acc.model_hits / acc.model_picks : 0;
        var bp = acc.books_picks ? acc.books_hits / acc.books_picks : 0;
        var ahead = mp >= bp - 0.0005;
        var tip = sportLabel(sp) + " (" + acc.n + " games): Russdex " + acc.model_hits + "/" + acc.model_picks + " (" + pct(mp, 1) + ") vs Books " + acc.books_hits + "/" + acc.books_picks + " (" + pct(bp, 1) + ")";
        return '<button type="button" class="rx-sp-row" data-act="rx-tip" data-sport-filter="' + esc(sp) + '" data-tip="' + esc(tip) + '">' +
          '<span class="rx-sp-id">' + logo + '<b>' + esc(sportLabel(sp)) + '</b><small>' + acc.n + 'g</small></span>' +
          '<span class="rx-sp-track"><span class="rx-bar-fill ' + (ahead ? "rx-fill-good" : "rx-fill-rx") + '" style="--w:' + (mp * 100).toFixed(1) + '%"></span>' +
          '<i class="rx-bk-pin" style="left:' + (bp * 100).toFixed(1) + '%" title="Books ' + pct(bp, 0) + '"></i></span>' +
          '<span class="rx-sp-val ' + (ahead ? "up" : "") + '">' + pct(mp, 0) + '</span>' +
        '</button>';
      } else {
        var rel = acc.books > 0 ? ((acc.model - acc.books) / acc.books) * 100 : 0;
        // Negative rel = Russdex had smaller miss (better = green right of center)
        var better = rel < -0.05, worse = rel > 0.05;
        var mag = Math.min(50, Math.abs(rel) * 1.8);
        var tip = sportLabel(sp) + " " + (m === "margin" ? "Spread" : "Total") + " (" + acc.n + "g): Russdex " + fixed(acc.model, 1) + " vs Books " + fixed(acc.books, 1) + " " + unitOf(sp) + " · closer " + acc.closer + "/" + acc.n;
        return '<button type="button" class="rx-sp-row" data-act="rx-tip" data-sport-filter="' + esc(sp) + '" data-tip="' + esc(tip) + '">' +
          '<span class="rx-sp-id">' + logo + '<b>' + esc(sportLabel(sp)) + '</b><small>' + acc.n + 'g</small></span>' +
          '<span class="rx-div-track"><i class="rx-div-zero"></i>' +
          (better ? '<span class="rx-div-bar rx-div-good" style="left:50%;width:' + mag.toFixed(1) + '%"></span>' :
           worse ? '<span class="rx-div-bar rx-div-bad" style="left:' + (50 - mag).toFixed(1) + '%;width:' + mag.toFixed(1) + '%"></span>' : '') +
          '</span>' +
          '<span class="rx-sp-val ' + (better ? "up" : worse ? "down" : "") + '">' + (Math.abs(rel) < 0.05 ? "Even" : (rel < 0 ? "-" : "+") + fixed(Math.abs(rel), 1) + "%") + '</span>' +
        '</button>';
      }
    }).filter(Boolean).join("");

    if (!rows) return "";
    var leg = m === "win"
      ? '<div class="rx-legend"><span><i class="rx-dot-rx"></i>Russdex win %</span><span><i class="rx-pin-key"></i>Books marker</span></div>'
      : '<div class="rx-legend"><span><i class="rx-dot-good"></i>Right = Russdex closer</span><span><i class="rx-dot-bad"></i>Left = Books closer</span></div>';

    return '<section class="card monitor-card rx-chart-card"><div class="monitor-head"><h3>By sport</h3>' + pills + '</div>' +
      '<div class="rx-chart-box">' + leg + '<div class="rx-sp-list">' + rows + '</div>' +
      '<div class="rx-tip-bar" role="status" aria-live="polite"><span class="rx-tip-text">Tap a sport to inspect or filter</span></div></div></section>';
  }

  function rxDailyFormStrip(pRows) {
    var days = {}, order = [];
    function ensure(d) {
      if (!days[d]) { days[d] = { day: d, w: 0, l: 0, bw: 0, bl: 0, sprC: 0, sprN: 0, totC: 0, totN: 0 }; order.push(d); }
      return days[d];
    }
    (pRows.win || []).forEach(function (r) {
      var d = etDay(r.g.start_utc); if (!d) return;
      var o = ensure(d), mh = rxWinHit(r, "model"), bh = rxWinHit(r, "market");
      if (mh === 1) o.w++; else if (mh === 0) o.l++;
      if (bh === 1) o.bw++; else if (bh === 0) o.bl++;
    });
    (pRows.margin || []).forEach(function (r) {
      var d = etDay(r.g.start_utc); if (!d || !days[d]) return;
      days[d].sprN++; if (rcWho(r.em, r.eb) === "model") days[d].sprC++;
    });
    (pRows.total || []).forEach(function (r) {
      var d = etDay(r.g.start_utc); if (!d || !days[d]) return;
      days[d].totN++; if (rcWho(r.em, r.eb) === "model") days[d].totC++;
    });
    order.sort();
    var valid = order.map(function (d) { return days[d]; }).filter(function (o) { return o.w + o.l > 0; });
    if (!valid.length) return "";
    var shown = valid.slice(-10);

    var streak = 0;
    for (var i = valid.length - 1; i >= 0; i--) {
      if (valid[i].w >= valid[i].l) streak++; else break;
    }
    var badge = streak >= 2 ? streak + " winning days in a row" : rcCount(valid.length, "active day");

    var tiles = shown.map(function (o, idx) {
      var tot = o.w + o.l, rate = o.w / tot;
      var cls = rate >= 0.55 ? "hot" : rate < 0.45 ? "cold" : "mid";
      var tip = shortDay(o.day) + ": Winners " + o.w + "–" + o.l + " (" + pct(rate, 0) + ")" +
        (o.bw + o.bl ? " vs Books " + o.bw + "–" + o.bl : "") +
        (o.sprN ? " · Spread closer " + o.sprC + "/" + o.sprN : "") +
        (o.totN ? " · Total closer " + o.totC + "/" + o.totN : "");
      return '<button type="button" class="rx-day-tile rx-day-' + cls + (idx === shown.length - 1 ? " is-selected" : "") + '" data-act="rx-tip" data-tip="' + esc(tip) + '">' +
        '<span class="rx-day-dt">' + esc(shortDay(o.day)) + '</span>' +
        '<strong class="rx-day-rec">' + o.w + '–' + o.l + '</strong>' +
        '<span class="rx-day-pct">' + pct(rate, 0) + '</span></button>';
    }).join("");

    var last = shown[shown.length - 1], lRate = last.w / (last.w + last.l);
    var initTip = shortDay(last.day) + ": Winners " + last.w + "–" + last.l + " (" + pct(lRate, 0) + ")" +
      (last.bw + last.bl ? " vs Books " + last.bw + "–" + last.bl : "") +
      (last.sprN ? " · Spread closer " + last.sprC + "/" + last.sprN : "");

    return '<section class="card monitor-card rx-chart-card"><div class="monitor-head"><h3>Daily form</h3><span>' + esc(badge) + '</span></div>' +
      '<p class="rc-note">Winner pick record by game day (ET). Green ≥ 55%, violet 45–54%, coral &lt; 45%.</p>' +
      '<div class="rx-chart-box"><div class="rx-day-strip">' + tiles + '</div>' +
      '<div class="rx-tip-bar is-active" role="status" aria-live="polite"><span class="rx-tip-text">' + esc(initTip) + '</span></div></div></section>';
  }

  function rxPlaysChart(blocks) {
    var rows = [];
    Object.keys(MONITOR_CATEGORIES).forEach(function (cat) {
      var x = monitorSum(blocks, cat), n = monitorCount(x);
      if (!n) return;
      var wr = (x.w + x.l) ? x.w / (x.w + x.l) : 0;
      var pW = (x.w / n) * 100, pP = (x.p / n) * 100, pL = (x.l / n) * 100;
      var ret = x.units / n, retCls = x.units > 0.001 ? "up" : x.units < -0.001 ? "down" : "";
      var closeTxt = x.close_n ? Math.round((x.close_positive / x.close_n) * 100) + "% beat close" : "";
      var tip = MONITOR_CATEGORIES[cat] + ": " + monitorRecord(x) + " (" + pct(wr, 1) + " win rate), " + signedPct(ret, 1) + " return across " + rcCount(x.games, "game") + (x.close_n ? " · " + x.close_positive + "/" + x.close_n + " beat close" : "");
      rows.push('<button type="button" class="rx-play-row" data-act="rx-tip" data-tip="' + esc(tip) + '">' +
        '<div class="rx-play-head"><b>' + esc(MONITOR_CATEGORIES[cat]) + '</b><span class="' + retCls + '">' + esc(signedPct(ret, 1)) + '</span></div>' +
        '<div class="rx-split-bar" aria-hidden="true">' +
          (pW > 0 ? '<span class="rx-seg-good" style="--w:' + pW.toFixed(1) + '%"></span>' : '') +
          (pP > 0 ? '<span class="rx-seg-tie" style="--w:' + pP.toFixed(1) + '%"></span>' : '') +
          (pL > 0 ? '<span class="rx-seg-bad" style="--w:' + pL.toFixed(1) + '%"></span>' : '') +
        '</div>' +
        '<div class="rx-play-meta"><span>' + esc(monitorRecord(x)) + ' · ' + pct(wr, 1) + ' wins</span>' + (closeTxt ? '<span>' + esc(closeTxt) + '</span>' : '') + '</div>' +
      '</button>');
    });
    if (!rows.length) return "";
    return '<div class="rx-chart-box rx-plays-box">' + rows.join("") + '<div class="rx-tip-bar" role="status" aria-live="polite"><span class="rx-tip-text">Tap a play type for details</span></div></div>';
  }

  // ----- Russdex Performance drill-downs: how each Performance number was worked out (presentation only) -----
  // Rebuilds the per-game and per-play rows behind results_monitor with the same rules as model/results_monitor.py,
  // from the published ledgers (forecast_tracker.json, price_watch.json, prop_results.json). Nothing here grades or changes a model.
  function rxdFocusSheet() {
    try { var el = document.querySelector && document.querySelector(".rxd-sheet"); if (el && el.focus) el.focus({ preventScroll: true }); } catch (e) {}
  }
  function rxdHint(cls) { return '<span class="rxd-hint' + (cls ? " " + cls : "") + '" aria-hidden="true">How?<i>›</i></span>'; }
  var RXD_KINDS = { winners: "Winners", spread: "Spread", total: "Total", plays: "Top plays" };
  var RXD_MARKET = { winners: "win", spread: "margin", total: "total" };
  function rxdFinite(x) { return typeof x === "number" && isFinite(x); }
  function rxdProb(x) { return rxdFinite(x) && x >= 0 && x <= 1; }
  function rxdPick(v) {
    if (Array.isArray(v)) {
      var best = Math.max.apply(null, v), picks = v.map(function (x, i) { return Math.abs(x - best) < 1e-9 ? i : null; }).filter(function (i) { return i != null; });
      return picks.length === 1 ? picks[0] : null;
    }
    return v !== 0.5 ? (v > 0.5 ? 1 : 0) : null;
  }
  function rxdTriplet(t) {
    if (!Array.isArray(t) || t.length !== 3 || !t.every(rxdProb)) return null;
    var z = t[0] + t[1] + t[2];
    return Math.abs(z - 1) > 0.001 || z <= 0 ? null : [t[0] / z, t[1] / z, t[2] / z];
  }
  // One graded forecast, scored like metric_row() in the monitor.
  function rxdScore(sport, m, v, res) {
    var h = res && res.home, a = res && res.away;
    if (!(rxdFinite(h) && h >= 0 && rxdFinite(a) && a >= 0)) return null;
    var raw = v.model, market = v.market, y;
    if (m === "margin") { if (sport === "ufc") return null; y = h - a; }
    else if (m === "total") y = sport === "ufc" ? res.total_rounds : h + a;
    else if (m === "win") y = sport === "soccer" ? (h > a ? 0 : h === a ? 1 : 2) : h !== a ? (h > a ? 1 : 0) : null;
    else return null;
    if (y == null || ![raw, market, y].every(rxdFinite)) return null;
    if (m === "win" && sport === "soccer") {
      raw = rxdTriplet(v.model3); market = rxdTriplet(v.market3);
      if (!raw || !market) return null;
    } else if (m === "win" && !(rxdProb(raw) && rxdProb(market))) return null;
    var em, eb;
    if (m === "win") {
      if (Array.isArray(raw)) {
        em = 50 * raw.reduce(function (s, x, i) { return s + Math.pow(x - (i === y ? 1 : 0), 2); }, 0);
        eb = 50 * market.reduce(function (s, x, i) { return s + Math.pow(x - (i === y ? 1 : 0), 2); }, 0);
      } else { em = 100 * Math.pow(raw - y, 2); eb = 100 * Math.pow(market - y, 2); }
    } else { em = Math.abs(raw - y); eb = Math.abs(market - y); }
    return { raw: raw, market: market, y: y, em: em, eb: eb, mp: m === "win" ? rxdPick(raw) : null, bp: m === "win" ? rxdPick(market) : null };
  }
  function rxdForecastRows(ledger) {
    var out = [], now = Date.now();
    Object.keys((ledger && ledger.games) || {}).forEach(function (key) {
      var g = ledger.games[key], start = Date.parse(g.start_utc), sport = g.sport;
      if (!sport || !isFinite(start) || now < start) return;
      Object.keys(g.metrics || {}).forEach(function (m) {
        var v = g.metrics[m], cap = Date.parse(v.captured_at), rec = Date.parse(v.recorded_at);
        if (!isFinite(cap) || !isFinite(rec) || !(cap <= rec && rec < start)) return;
        var s = rxdScore(sport, m, v, g.result || {});
        if (s) out.push(Object.assign({ key: key, sport: sport, m: m, day: etDay(g.start_utc), start: start, teams: g.teams || [], result: g.result || {} }, s));
      });
    });
    return out.sort(function (a, b) { return b.start - a.start || a.key.localeCompare(b.key); });
  }
  function rxdDecimal(p) { return !rxdFinite(p) || Math.abs(p) < 100 ? null : 1 + (p > 0 ? p / 100 : -100 / p); }
  // Recorded plays, filtered like play_rows() in the monitor.
  function rxdPlayRows(watch, props) {
    var picks = [], now = Date.now();
    watch = watch || {}; props = props || {};
    [["bets", "main_price"], ["prop_bets", "prop_price"], ["early", "early"], ["wind", "wind"]].forEach(function (z) {
      (watch[z[0]] || []).forEach(function (b) { picks.push({ b: b, cat: z[1], held: !!b.held, key: b.game, sport: b.sport, start: b.start_utc, entry: b.flagged_at }); });
    });
    var posted = props.posted || {}, paused = props.paused_plays || {};
    [[posted, false], [paused, true]].forEach(function (z) {
      Object.keys(z[0]).forEach(function (key) {
        (z[0][key].plays || []).forEach(function (b) { picks.push({ b: b, cat: "model_props", held: z[1], key: key, sport: key.split(":")[0], start: z[0][key].start, entry: b.entry }); });
      });
    });
    Object.keys(props.games || {}).forEach(function (key) {
      if (key in posted || key in paused) return;
      var cp = props.games[key].clv_picks || {};
      Object.keys(cp).forEach(function (k) { var b = cp[k]; picks.push({ b: b, cat: "model_props", held: !!b.held, key: key, sport: key.split(":")[0], start: props.games[key].start, entry: b.entry }); });
    });
    var out = [];
    picks.forEach(function (p) {
      var start = Date.parse(p.start), entry = Date.parse(p.entry), d = rxdDecimal(p.b.price);
      if (!p.key || !p.sport || !isFinite(start) || !isFinite(entry) || !(entry < start) || entry > now || d == null) return;
      var st = String(p.b.status || "open").toLowerCase();
      st = { w: "w", l: "l", p: "p", v: "void", void: "void" }[st] || "open";
      if (start > now && st !== "open") return;
      out.push(Object.assign({}, p, { day: etDay(p.start), st: st, dec: d, profit: st === "w" ? d - 1 : st === "l" ? -1 : 0, startMs: start }));
    });
    return out.sort(function (a, b) { return b.startMs - a.startMs; });
  }
  function rxdInPeriod(day, period) {
    var to = period && period.to ? period.to : "9999-99-99", from = period && period.from ? period.from : "";
    return !!day && day <= to && (!from || day >= from);
  }
  function rxdKnown(key) {
    var list = allKnownGames();
    for (var i = 0; i < list.length; i++) if (gameKey(list[i]) === key) return list[i];
    return null;
  }
  function rxdTeams(key, sport, ledgerTeams) {
    var g = rxdKnown(key);
    if (g) return { away: g.away, home: g.home };
    var t = ledgerTeams || [];
    return { away: { abbr: t[0] || "?", name: t[0] || "" }, home: { abbr: t[1] || "?", name: t[1] || "" } };
  }
  function rxdTeamHtml(sport, t) {
    return teamLink(sport, t.abbr, teamBadge(sport, t.abbr, true) + "<b>" + esc(nick(sport, t)) + "</b>", "rxd-team");
  }
  function rxdMatchup(key, sport, teams) {
    var known = !!rxdKnown(key);
    var inner = rxdTeamHtml(sport, teams.away) + '<span class="rxd-at">at</span>' + rxdTeamHtml(sport, teams.home);
    return '<div class="rxd-match">' + inner + (known ? '<button type="button" class="rxd-open" data-act="rxd-game" data-id="' + esc(key) + '" aria-label="Open ' + esc(teams.away.abbr + " at " + teams.home.abbr) + ' game">Game ›</button>' : "") + "</div>";
  }
  function rxdMarginText(sport, teams, v) {
    if (!rxdFinite(v)) return "—";
    if (Math.abs(v) < 0.05) return "Even";
    return esc((v > 0 ? teams.home : teams.away).abbr) + " by " + fixed(Math.abs(v), 1);
  }
  function rxdWinText(sport, teams, v) {
    if (Array.isArray(v)) return esc(teams.home.abbr) + " " + pct(v[0], 0) + " · Draw " + pct(v[1], 0) + " · " + esc(teams.away.abbr) + " " + pct(v[2], 0);
    if (!rxdFinite(v)) return "—";
    var p = rxdPick(v);
    if (p == null) return "50–50";
    return esc((p === 1 ? teams.home : teams.away).abbr) + " " + pct(p === 1 ? v : 1 - v, 0);
  }
  function rxdOutcomeText(sport, teams, y) {
    if (sport === "soccer") return y === 0 ? esc(teams.home.abbr) + " won" : y === 1 ? "Draw" : esc(teams.away.abbr) + " won";
    return esc((y === 1 ? teams.home : teams.away).abbr) + " won";
  }
  function rxdScoreText(sport, teams, res) {
    if (sport === "ufc" && rxdFinite(res.total_rounds)) return esc(teams.away.abbr) + " " + res.away + ", " + esc(teams.home.abbr) + " " + res.home + " · " + lineFmt(res.total_rounds) + " rounds";
    return esc(teams.away.abbr) + " " + res.away + ", " + esc(teams.home.abbr) + " " + res.home;
  }
  function rxdTag(cls, text) { return '<span class="rxd-tag rxd-' + cls + '">' + esc(text) + "</span>"; }

  function rxdLoadLedgers() {
    if (!state.automationUrl) return;
    var base = state.automationUrl.replace("dashboard.json", "");
    function get(file, key, ok) {
      if (state[key] || state[key + "Busy"]) return;
      state[key + "Busy"] = true;
      getJSON(base + file, false).then(function (x) { state[key + "Busy"] = false; if (x && ok(x)) { state[key] = x; scheduleRender(); } else { state[key + "Failed"] = true; scheduleRender(); } },
        function () { state[key + "Busy"] = false; state[key + "Failed"] = true; scheduleRender(); });
    }
    get("forecast_tracker.json", "rxLedger", function (x) { return x.games && typeof x.games === "object"; });
    get("price_watch.json", "rxWatch", function (x) { return typeof x === "object"; });
    if (!state.propResults) loadPropResults(false);
  }

  function rxdPeriodLabel(key) {
    var p = MONITOR_PERIODS.filter(function (x) { return x[0] === key; })[0];
    return p ? p[1] : key;
  }
  function rxdTopCategory(blocks) {
    var bestCat = null, bestStats = null;
    Object.keys(MONITOR_CATEGORIES).forEach(function (cat) {
      var x = monitorSum(blocks, cat), cnt = monitorCount(x);
      if (!cnt) return;
      if (!bestStats || cnt > monitorCount(bestStats) || (cnt === monitorCount(bestStats) && x.units > bestStats.units)) { bestCat = cat; bestStats = x; }
    });
    return { cat: bestCat, stats: bestStats };
  }

  function rxdGameList(kind, rows, sport) {
    var m = RXD_MARKET[kind];
    if (!rows.length) return '<p class="rxd-empty">No graded games in this view.</p>';
    return '<ol class="rxd-list">' + rows.map(function (r) {
      var teams = rxdTeams(r.key, r.sport, r.teams), res = r.result;
      var rx, bk, fin, tag;
      if (m === "win") {
        rx = rxdWinText(r.sport, teams, r.raw); bk = rxdWinText(r.sport, teams, r.market);
        fin = rxdScoreText(r.sport, teams, res) + " · " + rxdOutcomeText(r.sport, teams, r.y);
        var right = r.mp == null ? null : r.mp === r.y, bRight = r.bp == null ? null : r.bp === r.y;
        tag = right == null ? rxdTag("tie", "No pick") : right ? rxdTag("good", "Russdex right") : rxdTag("bad", "Russdex wrong");
        if (bRight != null) tag += rxdTag(bRight ? "muted" : "muted", bRight ? "Books right" : "Books wrong");
      } else {
        if (m === "margin") { rx = rxdMarginText(r.sport, teams, r.raw); bk = rxdMarginText(r.sport, teams, r.market); fin = rxdMarginText(r.sport, teams, r.y) + " (" + rxdScoreText(r.sport, teams, res) + ")"; }
        else { rx = fixed(r.raw, 1); bk = lineFmt(r.market); fin = lineFmt(r.y) + " (" + rxdScoreText(r.sport, teams, res) + ")"; }
        var who = Math.abs(r.em - r.eb) <= 1e-9 ? "tie" : r.em < r.eb ? "model" : "books";
        tag = who === "tie" ? rxdTag("tie", "Equally close") : who === "model" ? rxdTag("good", "Russdex closer") : rxdTag("bad", "Books closer");
        tag += '<span class="rxd-miss">Miss: Russdex ' + fixed(r.em, 1) + " · Books " + fixed(r.eb, 1) + "</span>";
      }
      return '<li class="rxd-item"' + (rxdKnown(r.key) ? ' data-act="rxd-game" data-id="' + esc(r.key) + '"' : "") + '><div class="rxd-item-top">' + rxdMatchup(r.key, r.sport, teams) + (sport === "all" ? '<span class="rxd-sport">' + esc(sportLabel(r.sport)) + "</span>" : "") + "</div>" +
        '<div class="rxd-cells"><span><small>Russdex</small><b>' + rx + '</b></span><span><small>Books</small><b>' + bk + '</b></span><span><small>Final</small><b>' + fin + "</b></span></div>" +
        '<div class="rxd-tags">' + tag + "</div></li>";
    }).join("") + "</ol>";
  }

  function rxdPlayList(rows, sport) {
    if (!rows.length) return '<p class="rxd-empty">No graded plays in this view.</p>';
    return '<ol class="rxd-list">' + rows.map(function (r) {
      var b = r.b, teams = rxdTeams(r.key, r.sport, null), isProp = !!b.player;
      var name = isProp ? playerLink(r.sport, b.team || "", b.player, (typeof playerPicture === "function" ? playerPicture(r.sport, b.team || "", b.player) : "") + "<b>" + esc(b.player) + "</b>", "rxd-player") + " " + esc(titleCase(b.side || "")) + " " + lineFmt(b.line) + " " + esc(statName(b.stat) || b.stat || "")
        : esc(pickName(b));
      var res = r.st === "w" ? rxdTag("good", "Won") : r.st === "l" ? rxdTag("bad", "Lost") : rxdTag("tie", "Push");
      var actual = isProp && rxdFinite(b.result) ? "Finished with " + lineFmt(b.result) : b.score ? String(b.score) : "";
      return '<li class="rxd-item"' + (rxdKnown(r.key) ? ' data-act="rxd-game" data-id="' + esc(r.key) + '"' : "") + '><div class="rxd-item-top">' + rxdMatchup(r.key, r.sport, teams) + (sport === "all" ? '<span class="rxd-sport">' + esc(sportLabel(r.sport)) + "</span>" : "") + "</div>" +
        '<div class="rxd-play"><span class="rxd-play-name">' + name + '</span><span class="rxd-play-price">' + esc(american(b.price)) + (b.book ? " · " + esc(b.book) : "") + "</span></div>" +
        '<div class="rxd-tags">' + res + (actual ? '<span class="rxd-miss">' + esc(actual) + "</span>" : "") + '<span class="rxd-miss">' + (r.profit > 0 ? "+" : r.profit < 0 ? "−" : "") + fixed(Math.abs(r.profit), 2) + " units</span></div></li>";
    }).join("") + "</ol>";
  }

  function rxdStat(label, value, cls) { return '<div class="rxd-stat"><small>' + esc(label) + '</small><b' + (cls ? ' class="' + cls + '"' : "") + ">" + esc(value) + "</b></div>"; }

  function rxdSheet() {
    var kind = state.rxDrill;
    if (!RXD_KINDS[kind]) return "";
    var report = state.data && state.data.results_monitor;
    if (!report || !report.periods) return "";
    var sport = state.resultSport || "all", key = state.resultPeriod || "week";
    var period = report.periods[key] || report.periods.week;
    key = report.periods[key] ? key : "week";
    var blocks = monitorBlocks(period, sport);
    var scope = rxdPeriodLabel(key) + " · " + (sport === "all" ? "All sports" : sportLabel(sport));
    var range = period.from === period.to ? shortDay(period.to) : (period.from ? shortDay(period.from) + " – " : "Through ") + shortDay(period.to);
    var body = "", title = RXD_KINDS[kind];

    if (kind === "plays") {
      var top = rxdTopCategory(blocks), x = top.stats;
      var catName = top.cat ? MONITOR_CATEGORIES[top.cat] : "";
      var n = x ? monitorCount(x) : 0;
      body += '<p class="rxd-formula"><b>What counts:</b> the recorded play type with the most graded plays in this view' + (top.cat ? ", which is <b>" + esc(catName) + "</b>" : "") + ". Only official recorded plays count; tracked-only plays are left out. Each play is graded Won, Lost or Push from the published result.</p>";
      if (x && n) {
        var ret = x.units / n;
        body += '<p class="rxd-formula"><b>The big number</b> is the average return per graded play if each play used one equal unit at its posted price: total units ÷ graded plays. A win returns the profit at that price, a loss returns −1, and a push returns 0.</p>';
        body += '<div class="rxd-stats">' + rxdStat("Return per play", signedPct(ret, 1), ret > 0.001 ? "up" : ret < -0.001 ? "down" : "") +
          rxdStat("Record", monitorRecord(x)) + rxdStat("Total units", (x.units > 0 ? "+" : x.units < 0 ? "−" : "") + fixed(Math.abs(x.units), 2)) +
          rxdStat("Graded plays", String(n)) + rxdStat("Games", String(x.games || 0)) + (x.w + x.l ? rxdStat("Win rate", pct(x.w / (x.w + x.l), 1)) : "") + "</div>";
        body += '<p class="rxd-calc">' + (x.units >= 0 ? "+" : "−") + fixed(Math.abs(x.units), 2) + " units ÷ " + n + " graded plays = " + esc(signedPct(ret, 1)) + ". Record " + esc(monitorRecord(x)) + " means " + x.w + " won, " + x.l + " lost" + (x.p ? ", " + x.p + " pushed" : "") + ".</p>";
      } else body += '<p class="rxd-empty">No graded plays for this view yet.</p>';
      var playsReady = state.rxWatch && state.propResults;
      if (top.cat) {
        if (playsReady) {
          var pr = rxdPlayRows(state.rxWatch, state.propResults).filter(function (r) { return !r.held && r.cat === top.cat && "wlp".indexOf(r.st) >= 0 && rxdInPeriod(r.day, period) && (sport === "all" || r.sport === sport); });
          body += '<h3 class="rxd-h">Plays that went into it <span>' + pr.length + "</span></h3>" + rxdPlayList(pr, sport);
        } else body += '<p class="rxd-empty">' + (state.rxWatchFailed ? "The play list couldn't be loaded right now." : "Loading the plays…") + "</p>";
      }
    } else {
      var m = RXD_MARKET[kind], list = monitorMetricRows(blocks, m);
      var o = { n: 0, closer: 0, books_closer: 0, ties: 0, mHits: 0, mPicks: 0, bHits: 0, bPicks: 0, rel: 0, rn: 0, mod: 0, bks: 0 };
      list.forEach(function (pair) {
        var s = pair[1];
        o.n += s.n || 0; o.closer += s.closer || 0; o.books_closer += s.books_closer || 0; o.ties += s.ties || 0;
        o.mHits += s.model_hits || 0; o.mPicks += s.model_picks || 0; o.bHits += s.books_hits || 0; o.bPicks += s.books_picks || 0;
        o.mod += (s.model || 0) * (s.n || 0); o.bks += (s.books || 0) * (s.n || 0);
        if (s.books > 0) { o.rn += s.n; o.rel += s.n * (s.model - s.books) / s.books; }
      });
      if (kind === "winners") {
        body += '<p class="rxd-formula"><b>How it works:</b> Russdex picks the side it gives the better chance to win (for soccer, the most likely of home win, draw or away win). The books\' pick is the side their odds favor. A pick is right when that side won. Games with no clear favorite are not counted.</p>';
        body += '<div class="rxd-stats">' + rxdStat("Russdex hit rate", o.mPicks ? pct(o.mHits / o.mPicks, 1) : "—") + rxdStat("Russdex right", o.mHits + " of " + o.mPicks) +
          rxdStat("Books hit rate", o.bPicks ? pct(o.bHits / o.bPicks, 1) : "—") + rxdStat("Books right", o.bHits + " of " + o.bPicks) + "</div>";
        if (o.mPicks) body += '<p class="rxd-calc">' + o.mHits + " right ÷ " + o.mPicks + " picks = " + pct(o.mHits / o.mPicks, 1) + ". The books got " + o.bHits + " of " + o.bPicks + " right" + (o.bPicks ? " (" + pct(o.bHits / o.bPicks, 1) + ")" : "") + ".</p>";
      } else {
        var what = kind === "spread" ? "final margin" : "final total";
        body += '<p class="rxd-formula"><b>Miss</b> means how far a projection was from the ' + what + ", in that sport's scoring units. Each game's miss is measured for Russdex and for the books' posted line, then averaged.</p>";
        if (o.n && sport === "all" && o.rn) {
          var r = o.rel / o.rn;
          body += '<p class="rxd-formula"><b>The big number</b> compares those average misses sport by sport, because points, goals and runs are different sizes. For each sport, the difference between the two average misses is divided by the books\' average miss. Those sport results are then averaged, weighted by games. ' +
            (Math.abs(r) < 0.0005 ? "Here they came out even." : "Here Russdex's misses were <b>" + pct(Math.abs(r), 1) + " " + (r < 0 ? "smaller" : "larger") + "</b> than the books'.") + "</p>";
        } else if (o.n) {
          body += '<p class="rxd-formula"><b>The big number</b> is Russdex\'s average miss in ' + esc(unitOf(sport)) + ", shown next to the books' average miss.</p>";
        }
        if (o.n) {
          body += '<div class="rxd-stats">' + (sport === "all" && o.rn ? rxdStat("Russdex vs books", Math.abs(o.rel / o.rn) < 0.0005 ? "Even" : (o.rel / o.rn < 0 ? "−" : "+") + pct(Math.abs(o.rel / o.rn), 1), o.rel / o.rn < -0.0005 ? "up" : o.rel / o.rn > 0.0005 ? "down" : "") : "") +
            rxdStat("Games", String(o.n)) + rxdStat("Russdex closer", o.closer + " of " + o.n) + rxdStat("Books closer", o.books_closer + " of " + o.n) + (o.ties ? rxdStat("Ties", String(o.ties)) : "") + "</div>";
          body += '<div class="rxd-sports"><div class="rxd-sports-head"><span>Sport</span><span>Games</span><span>Russdex avg miss</span><span>Books avg miss</span></div>' +
            list.map(function (pair) {
              var s = pair[1], rel = s.books > 0 ? (s.model - s.books) / s.books : null;
              return '<div class="rxd-sports-row"><span>' + esc(sportLabel(pair[0])) + "<small>" + esc(unitOf(pair[0])) + "</small></span><span>" + s.n + '</span><span class="' + (s.model < s.books ? "up" : s.model > s.books ? "down" : "") + '">' + fixed(s.model, 2) + "</span><span>" + fixed(s.books, 2) + "</span></div>" +
                (sport === "all" && rel != null ? '<div class="rxd-sports-note">Russdex miss ' + pct(Math.abs(rel), 1) + " " + (rel < 0 ? "smaller" : rel > 0 ? "larger" : "the same") + "</div>" : "");
            }).join("") + "</div>";
        } else body += '<p class="rxd-empty">No finished games in this view.</p>';
      }
      if (state.rxLedger) {
        var rows = rxdForecastRows(state.rxLedger).filter(function (row) { return row.m === m && rxdInPeriod(row.day, period) && (sport === "all" || row.sport === sport); });
        body += '<h3 class="rxd-h">Games that went into it <span>' + rows.length + "</span></h3>" +
          '<p class="rxd-note">First saved forecast before each game, compared with the books at the same time.</p>' + rxdGameList(kind, rows, sport);
      } else body += '<p class="rxd-empty">' + (state.rxLedgerFailed ? "The game list couldn't be loaded right now." : "Loading the games…") + "</p>";
    }
    return '<div class="rxd-overlay"><button type="button" class="rxd-backdrop" data-act="rxd-close" aria-label="Close" tabindex="-1"></button><section class="rxd-sheet" role="dialog" aria-modal="true" aria-labelledby="rxdTitle" tabindex="-1">' +
      '<div class="rxd-grip" aria-hidden="true"></div>' +
      '<header class="rxd-head"><div><h2 id="rxdTitle">' + esc(title) + ': how we got it</h2><p>' + esc(scope) + " · " + esc(range) + ' ET</p></div>' +
      '<button type="button" class="rxd-close" data-act="rxd-close" aria-label="Close">✕</button></header>' +
      '<div class="rxd-body">' + body + "</div></section></div>";
  }

  function resultsMonitorBlock(sport) {
    var report=state.data.results_monitor;
    if(!report||report.version!==1||!report.periods||!report.periods.week)return "";
    var key=state.resultPeriod||"week", period=report.periods[key]||report.periods.week, blocks=monitorBlocks(period,sport);
    var filter='<div class="monitor-periods" role="group" aria-label="Results time range">'+MONITOR_PERIODS.map(function(p){return '<button type="button" data-act="result-period" data-k="'+p[0]+'" aria-pressed="'+(key===p[0])+'">'+p[1]+'</button>';}).join("")+'</div>';
    var dateRange=period.from===period.to?shortDay(period.to):(period.from?shortDay(period.from)+" – ":"Through ")+shortDay(period.to);
    var games=blocks.reduce(function(n,p){return n+(p[1].paired_games||0);},0);
    var pending=blocks.reduce(function(n,p){return n+(p[1].pending||0);},0);
    var markets=[["win","Correct outcomes"],["margin","Posted spread accuracy"],["total","Posted total accuracy"]];
    var pRows=rxPeriodRows(sport,period);
    var html='<section class="card monitor-card" id="results-monitor"><div class="monitor-head"><h2>Performance</h2><span>'+esc(dateRange)+' · ET</span></div>'+filter+
      rxHeroTiles(blocks,sport,pRows)+
      '<div class="monitor-group"><div class="monitor-head"><h3>Russdex vs books</h3><span>'+rcCount(games,"game")+'</span></div>';
    html+=rxVsBooksChart(blocks,sport);
    html+='<p class="rc-note">First saved pregame forecasts vs the books at the same time. Spread and total above use posted lines, not odds-implied expected scores.</p>';
    html+=markets.map(function(pair){var rows=monitorMetricRows(blocks,pair[0]),x=monitorMetricSummary(rows,pair[0],sport);return monitorDisclosure("monitor-"+pair[0],pair[1],x[0],x[1],monitorMetricDetails(rows,pair[0]),x[2]);}).join("");
    html+=diagnosticComparisons(blocks);
    if(pending)html+='<p class="rc-note">'+rcCount(pending,"game")+" waiting for a result.</p>";
    html+='</div><div class="monitor-group"><div class="monitor-head"><h3>Recorded plays</h3><span>By type</span></div>'+rxPlaysChart(blocks);
    var categories=Object.keys(MONITOR_CATEGORIES), any=false;
    categories.forEach(function(category){var x=monitorSum(blocks,category);if(!monitorCount(x)&&!x.open&&!x.void)return;any=true;
      var n=monitorCount(x), note=monitorPlayNote(x);
      html+=monitorDisclosure("monitor-"+category,MONITOR_CATEGORIES[category],n?monitorRecord(x)+" · "+monitorReturn(x):"Waiting",note,monitorPriceDetails(blocks,category,x),n&&x.units>0?"model":n&&x.units<0?"books":"none");
    });
    if(!any)html+=rcEmpty("No official recorded plays for this date range and sport.");
    var held=categories.filter(function(c){var x=monitorSum(blocks,"tracked_"+c);return monitorCount(x)||x.open||x.void;});
    if(held.length){
      var details=held.map(function(c){var x=monitorSum(blocks,"tracked_"+c);return monitorDisclosure("monitor-held-"+c,MONITOR_CATEGORIES[c],monitorCount(x)?monitorRecord(x)+" · "+monitorReturn(x):"Waiting",monitorPlayNote(x),monitorPriceDetails(blocks,"tracked_"+c,x),"none");}).join("");
      html+=monitorDisclosure("monitor-held","Tracked only","", "Untested or paused; not official plays",details,"none");
    }
    html+='<p class="rc-note">Records by type are not combined because selections can overlap.</p></div></section>';
    html+=rxTrendChart(pRows,period,sport)+rxSportBreakdown(blocks,sport)+rxDailyFormStrip(pRows);
    html+='<section class="card monitor-card" id="monitor-validation"><div class="monitor-head"><h2>Model validation</h2><span>All time</span></div>'+
      monitorHealth(report,monitorBlocks(report.periods.all,sport))+monitorResearch(report,sport)+monitorTiming(report,sport)+'</section>';
    return html;
  }

  function renderResults() {
    var pickCount = (state.myPicks || []).length;
    var rTab = state.resultsTab === "picks" ? "picks" : "russdex";
    var tabBar = '<div class="seg results-mode" role="group" aria-label="Results view">' +
      '<button type="button" data-act="results-tab" data-k="russdex" aria-pressed="' + (rTab === "russdex") + '">Russdex record</button>' +
      '<button type="button" data-act="results-tab" data-k="picks" aria-pressed="' + (rTab === "picks") + '">My Picks' + (pickCount ? " (" + pickCount + ")" : "") + "</button></div>";
    // Russdex branding for the Results page. Option A (committed): the old neon Russdex mark plus the name.
    // Option B (text only): drop the <img> and add class "rx-text" to the h1; see styles.css.
    var header = '<div class="results-header"><h1 class="rx-title"><img class="rx-mark" src="./russdex-mark.png?v=r1229133552" alt="" width="34" height="34"><span class="rx-word">Russdex</span></h1>' + tabBar + "</div>";
    if (rTab === "picks") return '<div class="results-page">' + header + safely("My Picks", function () { return renderMyPicks(); }) + "</div>";
    var sport = state.resultSport, all = allFinals(), list = all.filter(function (g) { return sport === "all" || g.sport === sport; });
    var monitor = safely("Performance",function(){return resultsMonitorBlock(sport);});
    if (monitor && state.rxDrill && !state.rxDrillLoaded) { state.rxDrillLoaded = true; setTimeout(rxdLoadLedgers, 0); }
    var html = '<div class="results-page">' + header + '<div class="rc-results-sports">' + pagePills("result-sport", sport, true) + "</div>" +
      (monitor || ((COLLEGE[sport] ? '<p class="results-college">No ' + COLLEGE[sport] + " plays yet. Below is how close Russdex came on every game.</p>" :
        safely("Our plays", function () { return proofBlock(sport, "summary"); })) +
      safely("Results dashboard", function () { return resultsDashboard(sport, "summary"); }))) +
      '<div id="top5Record">' + safely("Top 5 record", function () { return dailyFive(sport, true); }) + "</div>";

    html += '<section class="results-details" aria-label="Detailed results"><h2>More details</h2>'+(monitor?'<p class="rc-note">The sections below show the full recent game log and lifetime research, independent of the date filter above.</p>':"");
    if(monitor)html+=fold("recent-performance","Recent game accuracy","Last saved numbers, by game and market",safely("Results dashboard",function(){return resultsDashboard(sport,"summary");}));
    if (!COLLEGE[sport]) html += safely("Play details", function () { return proofBlock(sport, "details"); });
    html += safely("Results details", function () { return resultsDashboard(sport, "details"); });
    html += safely("Prop chances", function () { return fiveAccuracy(sport); });

    var every = "", dayHtml = "";
    if (list.length) {
      var life = lifetimePicks(sport);
      every = '<h2>Picking every game</h2>' + (life || '<section class="card"><p class="section-note">How our number did on every game from the last ' + (sport === "ncaab" ? "5 days" : "10 days" + (sport === "all" ? " (5 for college basketball)" : "")) + ", including all the ones we wouldn't call a play.</p>" + '<div class="table-scroll"><table class="data"><thead><tr><th></th><th>Spread</th><th>Total</th><th>Winner</th></tr></thead><tbody>' + (sport === "all" ? SPORTS : [sport]).map(function (s) {
        var x = list.filter(function (g) { return g.sport === s; }), c = tally(x);
        return c.spread.concat(c.total, c.win).some(Boolean) ? "<tr><td><b>" + sportLabel(s) + "</b></td><td>" + c.spread.join("-") + "</td><td>" + c.total.join("-") + "</td><td>" + c.win.join("-") + "</td></tr>" : "";
      }).join("") + "</tbody></table></div>" + "</section>");
    } else every = '<div class="empty">No finished ' + (sport === "all" ? "" : sportLabel(sport) + " ") + "games in the last " + (sport === "ncaab" ? 5 : 10) + " days.</div>";
    var days = [];
    list.forEach(function (g) { var d = etDay(g.start_utc), x = days[days.length - 1]; if (!x || x[0] !== d) days.push(x = [d, []]); x[1].push(g); });
    days.forEach(function (d, i) {
      var id = "day" + d[0], open = !!state.open["m:" + id];
      dayHtml += '<details class="more day"' + (open ? " open" : "") + '><summary data-act="day" data-id="' + id + '" data-k="' + (open ? "" : "1") + '">' + esc(dayTitle(d[1][0].start_utc)) + " (" + d[1].length + (d[1].length === 1 ? " game" : " games") + ")</summary>" + (open ? longBoard("", d[1], "Final") : "") + "</details>";
    });
    html += fold("past-games", "Past games", "Every game, by day", every +
      safely("Game comparisons", function () { return resultsGameComparisons(sport); }) + dayHtml);
    var experiments = fold("tests", "Experiments", "Changes we're testing before they count", safely("Russdex tracker", function () { return forecastTrackerBlock(sport); }) +
      safely("Weight experiment", function () { return weightStudyBlock(sport); }) +
      safely("Russdex version accuracy", function () { return modelVersionBlock(sport); }) +
      safely("Football challenger results", function () { return footballChallengerResults(sport); }) +
      safely("NBA challenger results", function () { return nbaChallengerResults(sport); }) +
      safely("Soccer challenger results", function () { return soccerChallengerResults(sport); }) +
      safely("NHL/MLB challenger results", function () { return iceDiamondChallengerResults(sport); }) +
      safely("Internal weight research", function () { return weightResearchResults(sport); }));
    if (COLLEGE[sport]) html += fold("college-roster", "Roster adjustments", "", safely("College roster results", function () { return collegeRosterResults(sport); }));
    html += safely("Live model adjustments", function () { return pilotResults(sport); }) + experiments;
    html += fold("results-history", "Past seasons and updates", "", '<div class="rc-dashboard results-secondary">' +
      safely("Historical comparison", function () { return rcHistorical(sport, rcMarkets()); }) + "</div>" +
      safely("Updates", updatesBlock) + '<p><button class="btn" type="button" data-act="view" data-v="audit">How Russdex did on past seasons</button></p>');
    return html + "</section></div>" + (state.rxDrill ? safely("How we got it", rxdSheet) : "");
  }
  function dayTitle(t) { try { return new Intl.DateTimeFormat("en-US", { timeZone: "America/New_York", weekday: "long", month: "short", day: "numeric" }).format(new Date(t)); } catch (e) { return String(t).slice(0, 10); } }
  // ----- Proof: every play we posted, at the first price we showed -----
  function postedPlays(key) {
    var R = state.propResults; if (!R) return [];
    var old = (R.posted || {})[key], g = (R.games || {})[key];
    if (old) return old.plays || [];
    return g && g.clv_picks ? Object.keys(g.clv_picks).map(function (k) { return g.clv_picks[k]; }).filter(function (t) { return !t.held; }) : g && g.top || [];
  }
  function closeText(x) {
    if (!x.close) return "";
    var fair = x.close.p > 0 && x.close.p < 1 ? decimalOdds(1 / x.close.p) : "", moved = x.close.line != null && x.close.line !== x.line;
    return moved ? (x.market === "spread" ? spreadFmt(x.close.line) : lineFmt(x.close.line)) : fair;
  }
  function decimalOdds(d) { return american(d >= 2 ? Math.round((d - 1) * 100) : -Math.round(100 / (d - 1))); }
  function ledger(sport) {
    var R = state.propResults, W = state.data.price_watch || {}, out = [], keys = {}, bad = 0;
    var take = function (f) { try { f(); } catch (e) { bad++; } };
    if (R) {
      Object.keys(R.posted || {}).concat(Object.keys(R.games || {})).forEach(function (k) { keys[k] = 1; });
      Object.keys(keys).forEach(function (k) {
        var s = k.split(":")[0], start = ((R.posted || {})[k] || (R.games || {})[k] || {}).start; if (sport !== "all" && s !== sport) return;
        postedPlays(k).forEach(function (t) { take(function () {
          out.push({ kind: s, strength: t.strength || 0, start: start, name: topLine(t), price: t.price, book: t.book, at: t.entry, line: t.line, close: t.close, status: t.status || "", beat: t.beat, note: num(t.result) ? "Finished with " + t.result : t.status === "V" ? "Didn't play" : "" });
        }); });
      });
    }
    [[W.latest, "gap"], [(W.early || {}).latest, "early"], [(W.wind || {}).latest, "wind"]].forEach(function (z) {
      (z[0] || []).forEach(function (b) { take(function () {
        if (sport === "all" || b.sport === sport) out.push({ kind: z[1], strength: z[1] === "wind" ? 4 : 3, start: b.start_utc, name: (b.market === "total" ? String(b.matchup || "").replace(" @ ", " at ") + " " : "") + pickName(b), price: b.price, book: b.book, at: b.flagged_at, line: b.line, market: b.market, close: b.close, status: b.status === "open" ? "" : b.status === "void" ? "V" : b.status, beat: b.beat_close, note: b.score || "" });
      }); });
    });
    (((W.props || {}).latest) || []).forEach(function (b) { take(function () {
      if (sport === "all" || b.sport === sport) out.push({ kind: "prop_gap", strength: 3, start: b.start_utc, name: b.player + " " + titleCase(b.side) + " " + lineFmt(b.line) + " " + statName(b.stat) + " (Prop price)", price: b.price, book: b.book, at: b.flagged_at, line: b.line, market: "prop", close: b.close, status: b.status === "open" ? "" : b.status === "void" ? "V" : b.status, beat: b.beat_close, note: num(b.result) ? "Finished with " + b.result : b.status === "void" ? "Didn't play" : "" });
    }); });
    // Tracked, but not plays: the log shows them with the reason.
    (((W.aside || {}).latest) || []).forEach(function (b) { take(function () {
      if (sport === "all" || b.sport === sport) out.push({ aside: b.why === "retired" ? "Stopped kind" : b.why === "paused" ? "Paused kind" : "Not a play, untested", kind: b.kind === "prop_price" ? "prop_gap" : b.kind === "early" || b.kind === "wind" ? b.kind : "gap", strength: 0, start: b.start_utc, name: b.player ? b.player + " " + titleCase(b.side) + " " + lineFmt(b.line) + " " + statName(b.stat) : String(b.matchup || "").replace(" @ ", " at ") + " " + pickName(b), price: b.price, book: b.book, at: b.flagged_at, line: b.line, market: b.market, close: b.close, status: b.status === "open" ? "" : b.status === "void" ? "V" : b.status, beat: b.beat_close, note: b.score || "" });
    }); });
    Object.keys((R || {}).paused_plays || {}).forEach(function (k) {
      var s = k.split(":")[0], g = R.paused_plays[k]; if (sport !== "all" && s !== sport) return;
      g.plays.forEach(function (t) { take(function () { out.push({ aside: "Paused kind", kind: s, strength: 0, start: g.start, name: topLine(t), price: t.price, book: t.book, at: t.entry, line: t.line, close: t.close, status: t.status || "", beat: t.beat, note: num(t.result) ? "Finished with " + t.result : "" }); }); });
    });
    return out.sort(function (a, b) { return String(b.start).localeCompare(String(a.start)); });
  }
  function proofBlock(sport, part) {
    var R = state.propResults || {}, W = state.data.price_watch || {}, list = ledger(sport), zero = { w: 0, l: 0, p: 0, units: 0, beat: 0, closed: 0 }, rows = [];
    var fromWatch = function (x) { return x ? { w: x.w, l: x.l, p: x.p, units: x.units, beat: x.beat_close || 0, closed: x.close_n || 0 } : zero; };
    ["nba", "nhl"].forEach(function (k) { if (sport === "all" || sport === k) rows.push([sportLabel(k) + " props", (R.posted_record || {})[k] || zero]); });
    if (sport === "all" || sport === "nba" || (sport === "ncaab" && earnedKind("early:ncaab"))) rows.push([earnedKind("early:ncaab") ? "Early totals" : pausedKind("early:nba") ? "Early NBA totals (stopped)" : "Early NBA totals", fromWatch(W.early)]);
    if (W.wind && (sport === "all" || sport === "nfl")) rows.push(["Windy NFL unders", fromWatch(W.wind)]);
    rows.push(["Better prices", fromWatch(sport === "all" ? W.all : (W.by_sport || {})[sport])]);
    var wp = W.props || {};
    if (wp.open || (wp.all && wp.all.graded)) rows.push(["Better prop prices", fromWatch(sport === "all" ? wp.all : (wp.by_sport || {})[sport])]);
    var t = rows.reduce(function (a, x) { Object.keys(zero).forEach(function (k) { a[k] += x[1][k] || 0; }); return a; }, Object.assign({}, zero)), n = t.w + t.l + t.p, risked = t.w + t.l;
    var K = playKinds(), worth = Object.keys(K).filter(function (k) { return K[k].n && (sport === "all" || k.split(":").indexOf(sport) >= 0); }).reduce(function (a, k) { return [a[0] + K[k].n, a[1] + K[k].n * K[k].avg]; }, [0, 0]);
    var avg = worth[0] ? worth[1] / worth[0] : null;
    var rounded = num(avg) ? Number((avg * 100).toFixed(1)) : null;
    var closeVerdict = rounded == null ? "No closing prices yet" : rounded > 0 ? "Ahead of the close" : rounded < 0 ? "Behind the close" : "Even with the close";
    var summary = '<section class="card results-overview" id="results-overview"><div class="results-overview-grid">' +
      '<div><span class="results-label">Official record</span><b class="results-number">' + (n ? recordText(t) : "—") + "</b>" +
      '<span class="results-sub">' + (risked ? '<b class="' + (t.units > 0 ? "up" : t.units < 0 ? "down" : "") + '">' + signedPct(t.units / risked) + "</b> return" : "No graded plays yet") + "</span></div>" +
      '<div><span class="results-label">Closing-line value</span><b class="results-number ' + (rounded > 0 ? "up" : rounded < 0 ? "down" : "") + '">' + (worth[0] ? signedPct(avg) : "–") + "</b>" +
      '<span class="results-sub">' + closeVerdict + "</span></div></div>" +
      (risked && risked < 500 ? '<p class="results-early">Early sample. It takes several hundred plays to tell skill from luck.</p>' : "") + "</section>";
    var detail = '<section class="card proof"><div class="proof-main"><b>' + (worth[0] ? signedPct(worth[1] / worth[0]) : "–") + "</b><span>" + (worth[0] ? "average value at the closing price, across " + worth[0] + " tracked plays used to judge each kind" : "of value at the closing price. None have closed yet.") + '</span></div><p class="muted small">The closing price is the last one before a game starts, and it\'s the hardest to beat. Above zero means we got better prices than the final, fair ones. That shows real skill much sooner than wins and losses do.' + (worth[0] < 500 ? " It still takes several hundred plays to know." : "") + "</p>" + kindsTable(sport) +
      '<h3 class="kinds-head">Official plays: wins and losses</h3><table class="data record"><thead><tr><th></th><th>Record</th><th>Return</th><th>Beat close</th></tr></thead><tbody>' + rows.concat(rows.length > 1 ? [["All plays", t]] : []).map(function (x) {
        var r = x[1], k = r.w + r.l, all = x[0] === "All plays";
        return "<tr" + (all ? ' class="all"' : "") + "><td>" + x[0] + "</td><td>" + recordText(r) + '</td><td class="' + (k && r.units > 0 ? "up" : k && r.units < 0 ? "down" : "") + '">' + (k ? signedPct(r.units / k) : "–") + "</td><td>" + (r.closed ? r.beat + " of " + r.closed : "–") + "</td></tr>";
      }).join("") + '</tbody></table><p class="muted small">' + (risked < 500 ? (n ? n + " official plays graded so far" + (t.p ? ", including " + t.p + " push" + (t.p === 1 ? "" : "es") : "") + ". " : "") + "It takes several hundred to tell skill from luck. " : "") + "Every play counts at the first price we posted, win or lose, even if it was gone by game time.</p>" + asideRecord(sport, t) + "</section>";
    var graded = list.filter(function (x) { return x.status; }).length;
    var counts = resultLogCounts(list);
    var logNote = '<p class="muted small">Play log: ' + counts.official + " official graded" + (counts.aside ? " + " + counts.aside + " tracked only" : "") + (counts.voids ? " + " + counts.voids + " void" : "") + ", " + (list.length - graded) + " waiting.</p>";
    var html = fold("play-breakdown", "Play breakdown", "By type of play and strength", detail + resultCountsBlock(t, worth[0], counts) +
      fold("strength", "Record by strength", "Do the greens beat the reds?", strengthRecord(sport, list))) +
      fold("plays", "Play log", "Every recorded play and its result", (function () { var log = playLog(list); return log ? logNote + log : ""; })());
    if (part === "summary") return summary;
    if (part === "details") return html;
    return summary + html;
  }
  function resultLogCounts(list) {
    var c = { official: 0, aside: 0, voids: 0, other: 0, total: 0, waiting: 0 };
    list.forEach(function (x) {
      if (!x.status) { c.waiting++; return; }
      c.total++;
      if (x.status === "V") c.voids++;
      else if (x.aside) c.aside++;
      else if (/^[WLP]$/.test(x.status)) c.official++;
      else c.other++;
    });
    return c;
  }
  function resultCountsBlock(t, worth, c) {
    var n = t.w + t.l + t.p;
    if (!n && !worth && !c.total) return "";
    function item(label, value, note) {
      return "<div><dt>" + label + "</dt><dd><b>" + value + "</b><span>" + note + "</span></dd></div>";
    }
    var log = c.official + " official + " +  c.aside + " tracked only + " + c.voids + " void" + (c.other ? " + " + c.other + " other" : "") + ". Recent plays only.";
    return '<details class="result-counts"' + (state.open["m:result-counts"] ? " open" : "") + '><summary data-act="more" data-id="result-counts">Why these counts differ</summary><dl>' +
      item("Official plays graded", n, t.w + " won, " + t.l + " lost" + (t.p ? ", " + t.p + " pushed" : "") + ". All time, excluding voids.") +
      item("Beat the close", t.closed, "Official plays with a closing price from the final hour. " + Math.max(0, n - t.closed) + " had none.") +
      item("Worth at close", worth, "Plays with comparable closing prices, including tracked-only plays. Earlier rounds of paused kinds are excluded.") +
      item("Every play log", c.total, log) +
      "</dl></details>";
  }
  // Does a darker green really do better? Each play keeps the strength it had when we first posted it.
  // Everything we record that isn't one of the plays above: same bets counted another way, paused kinds, and sports still being tested.
  function asideRecord(sport, t) {
    var R = state.propResults || {}, A = ((state.data.price_watch || {}).aside || {}).by_kind || {}, H = R.held_record || {}, top = sport === "all" ? R.record : ((R.record || {}).by_sport || {})[sport], rows = [], sum = Object.assign({}, t), any = false;
    var line = function (name, x, note) { var k = x.w + x.l; return "<tr><td>" + esc(name) + (note ? "<small>" + note + "</small>" : "") + "</td><td>" + recordText(x) + '</td><td class="' + (k && x.units > 0 ? "up" : k && x.units < 0 ? "down" : "") + '">' + (k ? signedPct(x.units / k) : "–") + "</td></tr>"; };
    ["nba", "nhl"].forEach(function (k) { var x = (R.official_record || {})[k]; if (x && x.w + x.l && (sport === "all" || sport === k)) rows.push(line("First three " + sportLabel(k) + " props per game", x, "What you’d have if you took only the first three we posted on each game" + (x.closed && num(x.value) ? ". Worth " + signedPct(x.value / x.closed) + " at the closing price" : ""))); });
    if (top && top.w + top.l) rows.push(line("Our top picks at game time", top, "The best few per game, only if still available at the start"));
    var put = function (k, x, why) {
      if (sport !== "all" && k.split(":").indexOf(sport) < 0) return;
      any = true; ["w", "l", "p", "units"].forEach(function (f) { sum[f] += x[f] || 0; });
      rows.push(line(kindName(k), x, (why === "retired" ? "Stopped Dec 31. It ignored what we learned from the books’ earlier lines. Recorded, not a play" : why === "paused" ? "Paused for losing to the closing price" : k === "early:ncaab" ? "Did well on past games. Being checked live before it counts as a play" : "Never tested, so not shown as plays") + (x.open ? ", " + x.open + " waiting" : "")));
    };
    Object.keys(H).forEach(function (k) { put(k, H[k], "paused"); }); Object.keys(A).forEach(function (k) { put(k, A[k], A[k].why); });
    if (any) rows.push(line("Plays plus everything tracked", sum));
    return rows.length ? '<h3 class="kinds-head">Counted other ways</h3><table class="data record aside"><thead><tr><th></th><th>Record</th><th>Return</th></tr></thead><tbody>' + rows.join("") + "</tbody></table>" : "";
  }
  function strengthRecord(sport, list) {
    var W = state.data.price_watch || {}, by = {}, wait = {}, total = 0;
    function row(n) { return by[n] = by[n] || { w: 0, l: 0, p: 0, units: 0, beat: 0, closed: 0 }; }
    list.forEach(function (x) {
      if (x.aside) return;
      if (!x.status) { wait[x.strength] = (wait[x.strength] || 0) + 1; return; }
      if (x.kind === "gap" || x.kind === "early" || x.kind === "wind" || x.kind === "prop_gap" || !/^[WLP]$/.test(x.status)) return;      // those two are added below from their full record
      var r = row(x.strength), d = americanToDecimal(x.price) || 1; r[x.status.toLowerCase()]++; r.units += x.status === "W" ? d - 1 : x.status === "L" ? -1 : 0;
      if (x.beat === true || x.beat === false) { r.closed++; if (x.beat) r.beat++; }
    });
    [sport === "all" ? W.all : (W.by_sport || {})[sport], sport === "all" ? (W.props || {}).all : ((W.props || {}).by_sport || {})[sport], sport === "all" || sport === "nba" ? W.early : null, sport === "all" || sport === "nfl" ? W.wind : null].forEach(function (x, i) {
      if (!x) return; var r = row(i === 3 ? 4 : 3); r.w += x.w || 0; r.l += x.l || 0; r.p += x.p || 0; r.units += x.units || 0; r.beat += x.beat_close || 0; r.closed += x.close_n || 0;
    });
    var html = [5, 4, 3, 2, 1].concat(by[0] || wait[0] ? [0] : []).map(function (n) {
      var r = by[n] || { w: 0, l: 0, p: 0, units: 0, beat: 0, closed: 0 }, k = r.w + r.l; total += k + r.p;
      return '<tr><td><span class="strength-name">' + (n ? '<i class="s' + n + '"></i>' + STRENGTH[n] : "Not rated") + "</span></td><td>" + recordText(r) + '</td><td class="' + (k && r.units > 0 ? "up" : k && r.units < 0 ? "down" : "") + '">' + (k ? signedPct(r.units / k) : "–") + "</td><td>" + (r.closed ? r.beat + " of " + r.closed : "–") + "</td><td>" + (wait[n] || 0) + "</td></tr>";
    }).join("");
    return '<h2>Record by strength</h2><section class="card"><table class="data record strengths"><thead><tr><th></th><th>Record</th><th>Return</th><th>Beat close</th><th>Waiting</th></tr></thead><tbody>' + html + '</tbody></table><p class="muted small">If the colors mean something, the greens should do better than the reds over time.' + (total < 300 ? " Each color needs a hundred or more results before you can tell." : "") + " Early totals and better prices always count as Medium.</p></section>";
  }
  function playLog(list) {
    var done = list.filter(function (x) { return x.status; }), wait = list.filter(function (x) { return !x.status; }).reverse(), tab = state.logTab || (done.length ? "done" : "wait"), show = tab === "done" ? done : wait, all = !!state.open.donelist;
    if (!list.length) return "<h2>Every play</h2>" + '<div class="empty">No plays posted yet.</div>';
    return '<h2>Every play</h2><div class="seg" role="group" aria-label="Plays to show">' + [["done", "Settled (" + done.length + ")"], ["wait", "Waiting (" + wait.length + ")"]].map(function (x) { return '<button type="button" data-act="log-tab" data-k="' + x[0] + '" class="' + (tab === x[0] ? "active" : "") + '" aria-pressed="' + (tab === x[0]) + '">' + x[1] + "</button>"; }).join("") + "</div>" +
      (show.length ? '<section class="sheet log-list">' + (all ? show : show.slice(0, 10)).map(function (x) {
        var c = closeText(x), end = { W: "✓", L: "✗", P: "Push", V: "Void" }[x.status], beat = x.beat === true ? '<span class="up">Beat the close</span>' : x.beat === false ? "<span>Didn't beat the close</span>" : "";
        return '<div class="log-row"><div><b>' + (x.strength ? '<i class="strength-dot s' + x.strength + '" role="img" aria-label="' + STRENGTH[x.strength] + '"></i>' : "") + esc(x.name) + "</b>" + (x.aside ? '<em class="aside-tag">' + esc(x.aside) + "</em>" : "") + "<small>" + esc(x.status ? [x.note, formatDay(x.start)].filter(Boolean).join(". ") : "Starts " + formatET(x.start)) + "</small></div>" + (end ? '<strong class="' + (x.status === "W" ? "hit" : x.status === "L" ? "miss" : "small") + '" aria-label="' + ({ W: "Won", L: "Lost" }[x.status] || end) + '">' + end + "</strong>" : "<span></span>") +
          '<dl><div><dt>Posted</dt><dd>' + american(x.price) + (x.book ? " <small>" + esc(x.book) + "</small>" : "") + "</dd></div><div><dt>" + (x.status ? "Closed" : "Fair now") + "</dt><dd>" + (c || "–") + "</dd></div>" + (beat ? "<div><dt>Result</dt><dd>" + beat + "</dd></div>" : "") + "</dl></div>";
      }).join("") + "</section>" + (show.length > 10 ? '<button class="btn" type="button" data-act="open" data-id="donelist">' + (all ? "Show fewer" : "Show all " + show.length) + "</button>" : "") : '<div class="empty">' + (tab === "done" ? "Nothing graded yet. Plays are graded soon after each game ends." : "No plays waiting on a game.") + "</div>") +
      '<p class="muted small">"Closed" is the fair price once the sportsbooks\' fee is removed, or the new number if the line moved.</p>';
  }
  function formatDay(t) { return shortDay(etDay(t)); }

  function renderStats() {
    var T = state.teams && state.teams.sports, s = state.teamSport || (state.sport !== "all" ? state.sport : (games()[0] || {}).sport) || "nba";
    var html = "<h1>Team stats</h1>" + pagePills("team-sport", s, false) + safely("Trend builder", function () { return fxTrend("stats"); });
    if (!T || !T[s]) return html + '<div class="empty">Team stats are loading, or haven\'t been published yet.</div>';
    state.teamShown = s;
    if (isSoccer(s)) {
      var allClubs = (T.soccer.teams || []).slice();
      var scRows = allClubs.filter(function (c) { return state.soccerStatsLeague === "all" || c.league_code === state.soccerStatsLeague; })
        .sort(function (a, b) { return (b.pts || 0) - (a.pts || 0) || (b.gd || 0) - (a.gd || 0) || (b.gf || 0) - (a.gf || 0); });
      return "<h1>Soccer clubs</h1>" + pagePills("team-sport", s, false) + safely("Trend builder", function () { return fxTrend("stats"); }) +
        soccerLeagueStrip(allClubs, state.soccerStatsLeague, "soccer-stats-league") +
        '<section class="card"><div class="scroll-wrap table-wrap"><p class="scroll-hint-note">Swipe table for more stats ›</p><div class="table-scroll"><table class="data teams soccer-clubs"><thead><tr><th scope="col">Club</th><th scope="col">Pts</th><th scope="col">W-D-L</th><th scope="col">GD</th><th scope="col">PPG</th><th scope="col">GF</th><th scope="col">GA</th></tr></thead><tbody>' +
        scRows.map(function (c) {
          var gd = num(c.gd) ? (c.gd > 0 ? "+" + c.gd : String(c.gd)) : "0";
          var gdCls = num(c.gd) ? (c.gd > 0 ? "up" : c.gd < 0 ? "down" : "") : "";
          return '<tr><td><button type="button" class="team-open club-open" data-act="team" data-k="soccer" data-id="' + esc(c.abbr) + '" aria-label="Open ' + esc(c.name || c.abbr) + '">' + clubCrest(c, false) + '<span class="club-meta"><b>' + esc(c.name || c.abbr) + '</b><small class="sc-lg-sub">' + soccerLeagueLogo(c.league_code) + esc(c.league_code || "—") + '</small></span></button></td><td><b>' + (num(c.pts) ? c.pts : "—") + "</b></td><td>" + esc(c.record || "—") + '</td><td class="' + gdCls + '">' + esc(gd) + "</td><td>" + (num(c.ppg) ? fixed(c.ppg, 2) : "—") + "</td><td>" + (num(c.gf) ? c.gf : "—") + "</td><td>" + (num(c.ga) ? c.ga : "—") + "</td></tr>";
        }).join("") + '</tbody></table></div><span class="scroll-cue left" aria-hidden="true">‹</span><span class="scroll-cue right" aria-hidden="true">›</span></div><p class="muted small">Tap any club to open their standings profile, xG splits, and match log.</p></section><p><button class="btn" type="button" data-act="view" data-v="calc">Open the odds calculator</button></p>';
    }
    if (isUfc(s)) {
      var frows = (T.ufc.teams || []).slice().sort(function (a, b) { return (b.w || 0) - (a.w || 0); });
      return "<h1>UFC fighters</h1>" + pagePills("team-sport", s, false) + safely("Trend builder", function () { return fxTrend("stats"); }) + '<div class="stats-league">' + sportTag("ufc") + '</div><section class="card"><div class="table-scroll"><table class="data teams"><thead><tr><th scope="col">Fighter</th><th scope="col">Record</th><th scope="col">Division</th><th scope="col">Reach</th><th scope="col">SLpM</th><th scope="col">Str. Acc</th><th scope="col">TD Acc</th></tr></thead><tbody>' +
        frows.map(function (f) {
          return '<tr><td><button type="button" class="team-open" data-act="team" data-k="ufc" data-id="' + esc(f.abbr) + '" aria-label="Open ' + esc(f.name || f.abbr) + '">' + fighterAvatar(f, false) + "<b>" + esc(f.name || f.abbr) + "</b></button></td><td>" + esc(f.record || "—") + "</td><td>" + esc(f.weight_class || "—") + "</td><td>" + esc(f.reach || "—") + "</td><td>" + (num(f.slpm) ? fixed(f.slpm, 2) : "—") + "</td><td>" + (num(f.sacc) ? fixed(f.sacc, 0) + "%" : "—") + "</td><td>" + (num(f.tdacc) ? fixed(f.tdacc, 0) + "%" : "—") + "</td></tr>";
        }).join("") + '</tbody></table></div><p class="muted small">Tap any fighter to open their profile, stats, and bout history.</p></section><p><button class="btn" type="button" data-act="view" data-v="calc">Open the odds calculator</button></p>';
    }
    var ncaa = !!COLLEGE[s], k = ncaa && !state.teamSorted[s] ? "rating" : !ncaa && state.teamSort === "rating" ? "win_pct" : state.teamSort, digits = s === "nhl" || s === "mlb" ? 2 : 1, month = new Date().getMonth();
    var val = { rating: function (t) { return t.rating; }, win_pct: function (t) { return t.win_pct; }, scored: function (t) { return t.scored; }, allowed: function (t) { return -t.allowed; }, diff: function (t) { return t.scored - t.allowed; }, last10: function (t) { var x = String(t.last10 || "").split("-").map(Number); return x.length > 1 ? x[0] * 2 + (x[2] || 0) : -1; } }[k];
    var rows = T[s].teams.slice().sort(function (a, b) { return val(b) - val(a); }), ten = rows.some(function (t) { return t.last10; }), many = rows.length > 40 && !state.open["st:" + s], total = rows.length;
    if (many) rows = rows.slice(0, 25);
    html += '<div class="stats-league">' + sportTag(s) + '</div>';
    function head(key, label) { return '<th scope="col"><button type="button" data-act="team-sort" data-k="' + key + '" aria-pressed="' + (k === key) + '">' + label + (k === key ? " ▾" : "") + "</button></th>"; }
    return html + (s === "mlb" && (month >= 10 || month <= 1) ? '<p class="section-note">Offseason. These are last season\'s numbers.</p>' : "") + '<section class="card"><div class="table-scroll"><table class="data teams"><thead><tr><th scope="col">Team</th>' + (ncaa ? head("rating", "Rating") : "") + head("win_pct", "W-L") + (ten ? head("last10", "Last 10") : "") + head("scored", "Scored") + head("allowed", "Allowed") + head("diff", "+/−") + '<th scope="col">Streak</th><th scope="col">Home</th><th scope="col">Road</th></tr></thead><tbody>' + rows.map(function (t) {
      var d = t.scored - t.allowed;
      return '<tr><td><button type="button" class="team-open" data-act="team" data-k="' + s + '" data-id="' + esc(t.abbr) + '" aria-label="Open ' + esc(t.name || t.abbr) + '">' + teamBadge(s, t.abbr, true) + "<b>" + esc(nick(s, t)) + "</b></button></td>" + (ncaa ? "<td><b>" + (t.rating > 0 ? "+" : t.rating < 0 ? "−" : "") + fixed(Math.abs(t.rating), 1) + "</b></td>" : "") + "<td>" + esc(t.record) + "</td>" + (ten ? "<td>" + esc(t.last10 || "—") + "</td>" : "") + "<td>" + fixed(t.scored, digits) + "</td><td>" + fixed(t.allowed, digits) + '</td><td class="' + (d > 0 ? "up" : d < 0 ? "down" : "") + '">' + (d > 0 ? "+" : "") + fixed(d, digits) + "</td><td>" + esc(t.streak || "—") + "</td><td>" + esc(t.home || "—") + "</td><td>" + esc(t.road || "—") + "</td></tr>";
    }).join("") + '</tbody></table></div><p class="muted small">' + (ncaa ? "Tap a team for its trends and games." : "Tap a team for its trends, players and games.") + ' Tap a heading to sort. Scored and Allowed are per game.' + (ncaa ? " Rating is how many points better than an average team we have them, after schedule strength." : "") + "</p></section>" + (ncaa && total > 40 ? '<p class="more-games"><button class="btn" type="button" data-act="open" data-id="st:' + s + '">' + (many ? "Show all " + total + " teams" : "Show the top 25") + "</button></p>" : "") + '<p><button class="btn" type="button" data-act="view" data-v="calc">Open the odds calculator</button></p>';
  }

  // ---------- One team: trends, players, games ----------
  // Game rows: [date, opponent, home, scored, allowed, spread for this team, total, moneyline].
  var TEAM_STATS = { ncaaf: [], ncaab: [], nba: [["pts", "Points"], ["reb", "Rebounds"], ["ast", "Assists"], ["fg3m", "Threes"], ["min", "Minutes"]],
    nfl: [["pass_yds", "Pass yards"], ["pass_tds", "Pass TDs"], ["rush_yds", "Rush yards"], ["rec_yds", "Rec yards"], ["rec", "Catches"], ["tgt", "Targets"]],
    nhl: [["sog", "Shots"], ["hpts", "Points"], ["hg", "Goals"], ["hast", "Assists"], ["toi", "Ice time"]] };
  var TEAM_WORDS = { pts: "points", reb: "rebounds", ast: "assists", fg3m: "threes", min: "minutes", pass_yds: "passing yards", pass_tds: "passing TDs", rush_yds: "rushing yards", rec_yds: "receiving yards", rec: "catches", tgt: "targets", sog: "shots", hpts: "points", hg: "goals", hast: "assists", toi: "minutes" };
  var teamBusy = {};
  async function loadTeam(again) { return loadTeamFile(state.team.sport, again ? 3e5 : 0); }
  // maxAge 0: only when we have nothing yet.
  async function loadTeamFile(sport, maxAge) {
    var now = Date.now(), had = state.teamFiles[sport];
    if (!state.automationUrl || teamBusy[sport] || (had && (!maxAge || now - had.at < maxAge))) return;
    teamBusy[sport] = true;
    try {
      var x = await getJSON(state.automationUrl.replace("dashboard.json", "teams/" + sport + ".json"));
      if (x && x.teams) state.teamFiles[sport] = { at: now, data: x }; else if (!had) state.teamFiles[sport] = { at: now, data: null };
    } catch (e) { if (!had) state.teamFiles[sport] = { at: now, data: null }; }
    teamBusy[sport] = false;
    if ((state.view === "team" && state.team && state.team.sport === sport) || (state.view === "player" && state.player && state.player.sport === sport) || state.view === "slate" || state.view === "props" || state.view === "game") { if (editingField()) state.pendingLiveRender = true; else render(); }
  }
  function mean(v) { return v.length ? v.reduce(function (a, b) { return a + b; }, 0) / v.length : null; }
  function teamSplit(list) {
    var o = { n: list.length, w: 0, l: 0, t: 0, ats: [0, 0, 0], ou: [0, 0, 0], stake: 0, won: 0, edge: [] };
    list.forEach(function (g) {
      var m = g[3] - g[4], d = m + g[5], x = g[3] + g[4] - g[6], dec = num(g[7]) ? americanToDecimal(g[7]) : null;
      if (m > 0) o.w++; else if (m < 0) o.l++; else o.t++;
      if (num(g[5])) { o.ats[d > 0 ? 0 : d < 0 ? 1 : 2]++; o.edge.push(d); }
      if (num(g[6])) o.ou[x > 0 ? 0 : x < 0 ? 1 : 2]++;
      if (dec && m) { o.stake++; o.won += m > 0 ? dec - 1 : -1; }
    });
    o.pf = mean(list.map(function (g) { return g[3]; })); o.pa = mean(list.map(function (g) { return g[4]; }));
    return o;
  }
  function wlp(a) { return a[0] + a[1] + a[2] ? a[0] + "-" + a[1] + (a[2] ? "-" + a[2] : "") : "–"; }
  function points(sport) { return sport === "nfl" || sport === "nba" || !!COLLEGE[sport]; }
  function teamTrends(sport, list) {
    var N = weekly(sport) ? 5 : 10, need = weekly(sport) ? 4 : 7, last = teamSplit(list.slice(-N)), all = teamSplit(list), out = [], big = { nfl: 5, ncaaf: 8, nba: 4, ncaab: 6, nhl: 0.7, mlb: 1 }[sport], dg = points(sport) ? 1 : 2, unit = sport === "nhl" ? "goals" : sport === "mlb" ? "runs" : "points";
    if (list.length < N + 3) return out;
    if (points(sport) && last.ats[0] + last.ats[1] >= N - 2) {
      if (last.ats[0] >= need) out.push(["Covering", "They beat the spread in " + last.ats[0] + " of their last " + N + ", by " + fixed(mean(last.edge), 1) + " points a game on average."]);
      else if (last.ats[1] >= need) out.push(["Not covering", "They lost against the spread in " + last.ats[1] + " of their last " + N + "."]);
    }
    if (last.ou[0] >= need) out.push(["Overs", "The over hit in " + last.ou[0] + " of their last " + N + " games."]);
    else if (last.ou[1] >= need) out.push(["Unders", "The under hit in " + last.ou[1] + " of their last " + N + " games."]);
    var off = last.pf - all.pf, def = last.pa - all.pa;
    if (Math.abs(off) >= big) out.push([off > 0 ? "Scoring up" : "Scoring down", fixed(last.pf, dg) + " " + unit + " a game over the last " + N + ", against " + fixed(all.pf, dg) + " for the season."]);
    if (Math.abs(def) >= big) out.push([def > 0 ? "Defense slipping" : "Defense improving", "They allowed " + fixed(last.pa, dg) + " a game over the last " + N + ", against " + fixed(all.pa, dg) + " for the season."]);
    var h = teamSplit(list.filter(function (g) { return g[2] === 1; })), a = teamSplit(list.filter(function (g) { return !g[2]; })), gap = (h.pf - h.pa) - (a.pf - a.pa);
    if (h.n >= 5 && a.n >= 5 && Math.abs(gap) >= 2.4 * big) out.push([gap > 0 ? "Much better at home" : "Better on the road", spreadFmt(Math.round((h.pf - h.pa) * 10) / 10) + " a game at home, " + spreadFmt(Math.round((a.pf - a.pa) * 10) / 10) + " on the road."]);
    return out;
  }
  // Each bar is one game's margin. On NBA and NFL games a marker shows the margin the spread asked for.
  function marginChart(sport, list) {
    var v = list.slice(-15), W = 340, w = W / v.length, need = function (g) { return points(sport) && num(g[5]) ? -g[5] : null; };
    var all = v.map(function (g) { return g[3] - g[4]; }).concat(v.map(need).filter(num)), hi = Math.max.apply(null, all.concat([0])), lo = Math.min.apply(null, all.concat([0])), scale = 100 / Math.max(hi - lo, 1), zero = 14 + hi * scale, H = Math.round(zero - lo * scale + 14);
    var y = function (m) { return zero - m * scale; }, any = v.some(function (g) { return need(g) != null; });
    return '<svg class="margins" viewBox="0 0 ' + W + " " + H + '" role="img" aria-label="Margin in the last ' + v.length + " games, newest on the right: " + v.map(function (g) { return g[3] - g[4]; }).join(", ") + '">' + v.map(function (g, i) {
      var m = g[3] - g[4], a = y(Math.max(m, 0)), b = y(Math.min(m, 0)), n = need(g);
      return '<rect x="' + (i * w + 3).toFixed(1) + '" y="' + a.toFixed(1) + '" width="' + (w - 6).toFixed(1) + '" height="' + Math.max(1.5, b - a).toFixed(1) + '" rx="2" class="' + (m > 0 ? "over" : "under") + '"/><text x="' + (i * w + w / 2).toFixed(1) + '" y="' + (m > 0 ? a - 4 : b + 11).toFixed(1) + '">' + Math.abs(m) + "</text>" +
        (n == null ? "" : '<line class="need" x1="' + (i * w + 1).toFixed(1) + '" x2="' + ((i + 1) * w - 1).toFixed(1) + '" y1="' + y(n).toFixed(1) + '" y2="' + y(n).toFixed(1) + '"/>');
    }).join("") + '<line class="zero" x1="0" x2="' + W + '" y1="' + zero.toFixed(1) + '" y2="' + zero.toFixed(1) + '"/></svg><p class="muted small">Last ' + v.length + " games, newest on the right. Wins rise, losses drop." + (any ? " The green mark is the margin they needed to cover." : "") + "</p>";
  }
  // Today's sportsbook line for a player. NHL logs shorten first names.
  function playerLine(sport, abbr, name, stat) {
    var g = games().filter(function (x) { return x.sport === sport && (x.home.abbr === abbr || x.away.abbr === abbr) && propsFor(x); })[0], all = g && propsFor(g);
    if (!all) return null;
    var hit = all[name] ? [name] : /^[A-Z]\. /.test(name) ? Object.keys(all).filter(function (n) { return n.charAt(0) === name.charAt(0) && n.slice(n.indexOf(" ") + 1) === name.slice(3); }) : [];
    return hit.length === 1 && all[hit[0]].stats[stat] || null;
  }
  function lastFive(s) { return mean(s[1].slice(-5)); }
  function playerMovers(sport, list, only) {
    var up = [];
    list.forEach(function (p) {
      var best = null;
      TEAM_STATS[sport].forEach(function (k) {
        var s = p.stats[k[0]]; if (!s || (only && only.indexOf(k[0]) < 0) || s[1].length < 8 || (s[0] < 2 && sport !== "nhl")) return;
        var m = mean(s[1]), sd = Math.sqrt(mean(s[1].map(function (x) { return (x - m) * (x - m); }))), z = sd > 0 ? (lastFive(s) - s[0]) / sd : 0;
        if (!best || Math.abs(z) > Math.abs(best.z)) best = { z: z, p: p, k: k[0], s: s };
      });
      if (best && Math.abs(best.z) >= 0.6) up.push(best);
    });
    return up.sort(function (a, b) { return Math.abs(b.z) - Math.abs(a.z); });
  }
  function teamPlayers(sport, abbr, list, through) {
    var stats = TEAM_STATS[sport].filter(function (k) { return list.some(function (p) { return p.stats[k[0]]; }); });
    if (!stats.length) return "";
    var id = sport + ":" + abbr, k = (stats.filter(function (x) { return x[0] === (state.teamStat[id] || (sport === "nfl" ? "rec_yds" : "")); })[0] || stats[0])[0], rows = list.filter(function (p) { return p.stats[k]; }).sort(function (a, b) { return b.stats[k][0] - a.stats[k][0]; });
    var movers = playerMovers(sport, list), latest = list.map(function (p) { return p.last; }).sort().pop(), html = "";
    [["Heating up", 1], ["Cooling off", -1]].forEach(function (d) {
      var x = movers.filter(function (m) { return m.z * d[1] > 0; }).slice(0, 3);
      if (x.length) html += "<h3>" + d[0] + '</h3><ul class="lines">' + x.map(function (m) {
        var line = playerLine(sport, abbr, m.p.name, m.k);
        return '<li><span class="player-line">' + playerPicture(sport,abbr,m.p.name) + '<span><b>' + esc(m.p.name) + "</b><small>" + fixed(lastFive(m.s), 1) + " " + TEAM_WORDS[m.k] + " over his last 5, season " + fixed(m.s[0], 1) + '</small></span></span>' + (line ? '<span class="end"><b>' + lineFmt(line.line) + "</b><small>today's line</small></span>" : '<span class="end"><b class="' + (d[1] > 0 ? "up" : "down") + '">' + spreadFmt(Math.round((lastFive(m.s) - m.s[0]) * 10) / 10) + "</b></span>") + "</li>";
      }).join("") + "</ul>";
    });
    html = "<h2>Player trends</h2>" + (html ? '<section class="card">' + html + '<p class="muted small">When we tested betting on hot streaks in NBA props, it lost money on the newest games. Check the line first.</p></section>' : "");
    return html + '<div class="player-stats">' + statTabs(stats, k, "team-stat", id) + '</div><section class="sheet"><div class="prop-head" aria-hidden="true"><span>Player</span><span>Season</span><span>Last 5</span><span>Change</span></div>' + rows.map(function (p) {
      var s = p.stats[k], five = lastFive(s), d = Math.round((five - s[0]) * 10) / 10, key = "tp:" + id + ":" + k + ":" + p.name, m = playerLine(sport, abbr, p.name, k), away = sport === "nfl" ? +latest - +p.last > 1 : (Date.parse(latest) - Date.parse(p.last)) / 864e5 > 6;
      return '<details class="prop"' + (state.open["m:" + key] ? " open" : "") + '><summary data-act="more" data-id="' + esc(key) + '"><span class="prop-who">' + playerPicture(sport,abbr,p.name) + '<span class="player-text"><b>' + esc(p.name) + "</b><small>" + [p.pos ? esc(p.pos) : "", p.gp + " games"].filter(Boolean).join(", ") + (away ? ' <i class="warn-text">last played ' + (sport === "nfl" ? "week " + esc(p.last) : esc(shortDay(p.last))) + "</i>" : "") + "</small></span></span><b>" + fixed(s[0], 1) + "</b><b>" + fixed(five, 1) + '</b><span class="' + (d > 0 ? "up" : d < 0 ? "down" : "") + '">' + (d > 0 ? "+" : d < 0 ? "−" : "") + fixed(Math.abs(d), 1) + '</span></summary><div class="prop-more">' +
        barChart(s[1], m ? m.line : s[0]) + '<p class="muted small">Last ' + s[1].length + " games, newest on the right. The dashed line is " + (m ? "today's line, " + lineFmt(m.line) : "his season average") + ".</p>" + (m ? bookTable(m) : "") + "</div></details>";
    }).join("") + '</section><p class="muted small team-foot">' + (through ? "Player games through " + (/^Week/.test(through) ? through.toLowerCase() : esc(shortDay(through))) + "." : "") + "</p>";
  }
  function shortDay(d) { try { return new Intl.DateTimeFormat("en-US", { timeZone: "UTC", month: "short", day: "numeric" }).format(new Date(d + "T12:00:00Z")); } catch (e) { return d; } }
  function place(n) { var t = n % 100; return n + (t > 10 && t < 14 ? "th" : ["th", "st", "nd", "rd"][n % 10] || "th"); }
  function renderTeam() {
    var t = state.team, sport = t.sport, file = state.teamFiles[sport], page = file && file.data && file.data.teams[t.abbr], T = state.teams && state.teams.sports && state.teams.sports[sport], me = teamStats(sport, t.abbr), dg = points(sport) ? 1 : 2;
    var html = '<p><button type="button" class="text-link back" data-act="view" data-v="stats">All ' + sportLabel(sport) + ' teams</button></p><header class="team-head">' + teamBadge(sport, t.abbr) + "<div>" + sportTag(sport) + "<h1>" + esc(me && me.name || t.abbr) + "</h1>";
    if (me && T) {
      var rank = function (f) { return place(1 + T.teams.filter(function (x) { return f(x) > f(me); }).length); };
      html += "<p>" + [esc(me.record), /^[WL]\d+$/.test(me.streak || "") ? (me.streak.charAt(0) === "W" ? "won " : "lost ") + (me.streak === "W1" || me.streak === "L1" ? "their last game" : me.streak.slice(1) + " straight") : ""].filter(Boolean).join(", ") + ".</p><p>Scoring " + fixed(me.scored, dg) + " a game (" + rank(function (x) { return x.scored; }) + "), allowing " + fixed(me.allowed, dg) + " (" + rank(function (x) { return -x.allowed; }) + ").</p>";
    }
    if (me && num(me.rating)) html += "<p>We rate them " + fixed(Math.abs(me.rating), 1) + " points " + (me.rating < 0 ? "below" : "above") + " an average team, " + place(me.place) + " of " + T.teams.length + ".</p>";
    html += "</div></header>";
    var next = games().filter(function (g) { return g.sport === sport && !isFinal(g) && (g.home.abbr === t.abbr || g.away.abbr === t.abbr); })[0];
    if (next) html += board(started(next) ? "Playing now" : "Next game", [next], started(next) ? "Live" : "Upcoming");
    if (!page) return html + '<div class="empty">' + (file && !file.data ? "Team trends couldn't load. Tap Refresh to try again." : file ? "No trends for this team yet." : "Loading trends…") + "</div>";
    var list = page.games, N = weekly(sport) ? 5 : 10, tr = teamTrends(sport, list), last = sport === "mlb" && !next ? "Last season's" : "";
    html += "<h2>" + (last ? "How they finished" : "What stands out") + '</h2><section class="card">' + (tr.length ? '<ul class="lines trends">' + tr.map(function (x) { return "<li><span><b>" + x[0] + "</b><small>" + x[1] + "</small></span></li>"; }).join("") + "</ul>" : "<p>Nothing unusual in their last " + N + " games.</p>") + marginChart(sport, list) + '<p class="muted small">Trends say what happened. The line usually accounts for them already.</p></section>';
    var lined = list.filter(function (g) { return num(g[6]); }).length;
    var fav = list.filter(function (g) { return points(sport) ? num(g[5]) && g[5] < 0 : num(g[7]) && g[7] < 0; }), dog = list.filter(function (g) { return points(sport) ? num(g[5]) && g[5] > 0 : num(g[7]) && g[7] > 0; }), money = !points(sport);
    var splits = [["Season", list], ["Last " + N, list.slice(-N)], ["Home", list.filter(function (g) { return g[2] === 1; })], ["Road", list.filter(function (g) { return !g[2]; })], ["Favorite", fav], ["Underdog", dog]].filter(function (x) { return x[1].length; });
    html += '<h2>Records</h2><section class="card"><table class="data splits"><thead><tr><th></th><th>W-L</th><th>' + (money ? "Bet return" : "Spread") + "</th><th>Over-under</th><th>+/−</th></tr></thead><tbody>" + splits.map(function (x) {
      var o = teamSplit(x[1]), d = o.pf - o.pa, roi = o.stake ? o.won / o.stake : null;
      return "<tr><td>" + x[0] + "</td><td>" + wlp([o.w, o.l, o.t]) + "</td><td" + (money && roi != null ? ' class="' + (roi > 0 ? "up" : "down") + '"' : "") + ">" + (money ? roi == null ? "–" : signedPct(roi, 0) : wlp(o.ats)) + "</td><td>" + wlp(o.ou) + "</td><td>" + (d > 0 ? "+" : d < 0 ? "−" : "") + fixed(Math.abs(d), dg) + "</td></tr>";
    }).join("") + '</tbody></table><p class="muted small">' + (money ? "Bet return is what the same bet on them to win every game would have made. " : "Spread is their record against the closing spread. ") + "Over-under is how often the over hit against the under." + (sport === "nhl" ? " Overtime losses count as losses." : "") + "</p>" + (lined < list.length - 2 ? '<p class="warn-text small">We have odds for ' + lined + " of their " + list.length + " games so far. " + (COLLEGE[sport] ? "We began saving college lines on December 26, 2026." : "More load with each update.") + "</p>" : "") + "</section>";
    if (page.players.length) html += teamPlayers(sport, t.abbr, page.players, file.data.players_through);
    var all = !!state.open["tg:" + sport + t.abbr], log = list.slice().reverse().slice(0, all ? 200 : 10);
    html += '<h2>Games</h2><section class="card"><table class="data log"><thead><tr><th>Date</th><th>Opponent</th><th>Score</th><th>' + (money ? "Odds" : "Spread") + "</th><th>Total</th></tr></thead><tbody>" + log.map(function (g) {
      var m = g[3] - g[4], d = m + g[5], x = g[3] + g[4] - g[6];
      return "<tr><td>" + esc(shortDay(g[0])) + "</td><td>" + (g[2] === 2 ? "vs. " : g[2] ? "" : "at ") + esc(g[1]) + '</td><td><b class="' + (m > 0 ? "up" : m < 0 ? "down" : "") + '">' + (m > 0 ? "W" : m < 0 ? "L" : "T") + "</b> " + g[3] + "-" + g[4] + "</td><td>" + (money ? num(g[7]) ? american(g[7]) : "–" : num(g[5]) ? spreadFmt(g[5]) + " " + (d > 0 ? '<b class="up" role="img" aria-label="Covered">✓</b>' : d < 0 ? '<b class="down" role="img" aria-label="Did not cover">✗</b>' : "push") : "–") + "</td><td>" + (num(g[6]) ? lineFmt(g[6]) + " " + (x > 0 ? "over" : x < 0 ? "under" : "push") : "–") + "</td></tr>";
    }).join("") + "</tbody></table></section>" + (list.length > 10 ? '<button class="btn" type="button" data-act="open" data-id="tg:' + sport + esc(t.abbr) + '">' + (all ? "Show fewer" : "Show all " + list.length + " games") + "</button>" : "");
    return html;
  }

  function renderCalc() {
    var r = calcResults(), ev = r.bet.ev;
    function text(id, label, v, act) { return '<div class="field"><label for="' + id + '">' + label + '</label><input id="' + id + '" type="text" inputmode="text" autocomplete="off" value="' + esc(v) + '" data-act="' + act + '"></div>'; }
    var say = ev == null ? "Enter odds like -110 or +150, and a chance from 0 to 100." :
      ev > 0 ? "A good price if your " + esc(state.calc.prob) + "% is right." : ev < 0 ? "A bad price if your " + esc(state.calc.prob) + "% is right." : "A fair price. There's no edge either way.";
    return '<h1>Odds calculator</h1><section class="card"><h3>Is this a good price?</h3><div class="toolbar">' + text("odds", "Odds", state.calc.odds, "calc-odds") +
      '<div class="field"><label for="prob">Chance it wins (%)</label><input id="prob" type="text" inputmode="decimal" autocomplete="off" value="' + esc(state.calc.prob) + '" data-act="calc-prob"></div></div>' +
      '<p class="calc-say ' + (ev > 0 ? "up" : ev < 0 ? "down" : "") + '">' + say + "</p>" +
      '<div class="kpi three">' + kpi("Edge", signedPct(ev)) + kpi("Break-even chance", r.bet.dec ? pct(1 / r.bet.dec) : "—") + kpi("Fair odds", american(r.bet.fairOdds)) + "</div></section>" +
      '<section class="card"><h3>What are the true odds?</h3><p class="section-note">Enter both sides to remove the sportsbook\'s fee.</p><div class="toolbar">' + text("oddsA", "Side A odds", state.calc.oddsA, "calc-oddsA") + text("oddsB", "Side B odds", state.calc.oddsB, "calc-oddsB") + "</div>" +
      '<div class="kpi three">' + kpi("Side A chance", pct(r.devig.fairA)) + kpi("Side B chance", pct(r.devig.fairB)) + kpi("Book's fee", pct(r.devig.vig)) + "</div></section>";
  }

  function calcResults() {
    function strictNumber(v) { return /^[+-]?(?:\d+(?:\.\d*)?|\.\d+)$/.test(String(v).trim()) ? Number(v) : NaN; }
    var odds = strictNumber(state.calc.odds);
    var probPct = strictNumber(state.calc.prob);
    var p = probPct / 100;
    var dec = americanToDecimal(odds);
    var out = { ev: null, kelly: null, qkelly: null, dec: dec, fairOdds: null };
    if (dec && isFinite(p) && p >= 0 && p <= 1) {
      out.ev = p * dec - 1;
      var b = dec - 1;
      var k = b > 0 ? (p * b - (1 - p)) / b : null;
      out.kelly = k;
      out.qkelly = k == null ? null : Math.max(0, k / 4);
      if (p > 0 && p < 1) {
        out.fairOdds = p >= 0.5 ? -100 * p / (1 - p) : 100 * (1 - p) / p;
      }
    }
    var oa = strictNumber(state.calc.oddsA);
    var ob = strictNumber(state.calc.oddsB);
    var ia = implied(oa), ib = implied(ob);
    var devig = { ia: ia, ib: ib, vig: null, fairA: null, fairB: null };
    if (ia != null && ib != null && ia + ib > 0) {
      devig.vig = ia + ib - 1;
      devig.fairA = ia / (ia + ib);
      devig.fairB = ib / (ia + ib);
    }
    return { bet: out, devig: devig, p: p };
  }


  function kpi(label, value) {
    return '<div class="stat"><div class="k">' + esc(label) + '</div><div class="v">' + value + "</div></div>";
  }



  function renderAudit() {
    var hb = state.data.historical_backtest || {}, sports = hb.sports || {}, nhl = sports.nhl || {}, ch = hb.challengers || [];
    var order = ["nfl", "nba", "nhl", "mlb"].filter(function (k) { return sports[k]; });
    var html = '<h1>How Russdex tests out</h1><p><button class="details-link" type="button" data-act="view" data-v="results">‹ Back to results</button></p>' + '<section class="card"><h3>What past games showed</h3>' +
      "<p><b>Russdex:</b> it didn't reliably beat the market in any sport, so for now it doesn't pick bets by itself. For NHL and MLB we replayed Russdex in full on 10,277 games, goalies and starting pitchers included. The final price already knew what Russdex knew.</p>" +
      "<p><b>College basketball:</b> Russdex now looks past the final score, at shooting luck, scoring per possession, pace, rest and players who sat out. On 9,000 games it hadn't seen, that made both the margin and the total more accurate, but the sportsbooks' line was still closer.</p>" +
      "<p><b>NBA lineups:</b> Russdex now works out who is likely to play and for how long. On 693 games it hadn't seen, that made it clearly more accurate, but the final price was still closer.</p>" +
      "<p><b>Still being tested:</b> whether Russdex beats earlier prices. The app is now saving prices through the day to find out.</p>" +
      "<p><b>Prices to watch:</b> 1,015 past NBA, NHL and MLB bets returned +2.1%, against −3.4% for ordinary prices. That's promising, not proven. The likely range runs from −3.5% to +8.4%, and the latest 225 lost 2.5%. There wasn't enough NFL price history to test.</p>" +
      "<p><b>College:</b> on the newest two seasons, which we didn't use to build them, our ratings missed the final margin by more than the last line did: 0.6 to 1.1 points more in football, 0.4 to 0.9 in basketball. Prices that beat the other books were too rare and too mixed to use, so there are no college plays.</p></section>";
    if (!order.length) return html + '<div class="empty">The older test results didn\'t load. Try Refresh.</div>';
    html += '<section class="card"><h3>Russdex against market</h3><p class="section-note">How far off each was at picking winners. Lower is better.</p><table class="data"><thead><tr><th></th><th>Games</th><th>Russdex</th><th>Market</th></tr></thead><tbody>' + order.map(function (k) {
      var r = sports[k], m = r.ml_brier < r.ml_close;
      return "<tr><td><b>" + sportLabel(k) + "</b></td><td>" + esc(r.n_games) + '</td><td class="' + (m ? "best" : "") + '">' + fixed(r.ml_brier, 3) + '</td><td class="' + (m ? "" : "best") + '">' + fixed(r.ml_close, 3) + "</td></tr>";
    }).join("") + '</tbody></table><p class="muted small">The better number is highlighted.</p></section>';
    html += '<section class="card"><h3>Returns on those games</h3><table class="data"><thead><tr><th></th><th>Old settings</th><th>New settings</th></tr></thead><tbody>' + order.map(function (k) {
      return "<tr><td><b>" + sportLabel(k) + "</b></td><td>" + signedPct(sports[k].uk_return) + "</td><td>" + ({ nba: "No bets", nhl: "No bets", mlb: "No bets", nfl: "No bets" }[k]) + "</td></tr>";
    }).join("") + "</tbody></table></section>";
    html += '<details class="more"' + (state.open["m:tech"] ? " open" : "") + '><summary data-act="more" data-id="tech">Technical details</summary><h3>Brier scores, Russdex (closing line)</h3><div class="table-scroll"><table class="data"><thead><tr><th></th><th>Winner</th><th>Spread</th><th>Total</th></tr></thead><tbody>' + order.map(function (k) {
      var r = sports[k]; function c(a, b) { return "<td>" + fixed(a, 4) + " (" + fixed(b, 4) + ")</td>"; }
      return "<tr><td>" + sportLabel(k) + "</td>" + c(r.ml_brier, r.ml_close) + c(r.spread_brier, r.spread_close) + c(r.total_brier, r.total_close) + "</tr>";
    }).join("") + "</tbody></table></div>" +
      '<p class="muted small">NFL uses 2025 weeks 16–18 and playoffs. NFL 2026 weeks 16 onward are being kept as a forward-only test.</p>' +
      (nhl.pit_50_margin != null ? '<p class="small">NHL range check: ' + pct(nhl.pit_50_margin) + " of margins landed in the 50% range and " + pct(nhl.pit_80_margin) + " in the 80% range.</p>" : "") +
      (ch.length ? '<h3>Other models tested</h3><p class="muted small">None met every test needed to replace the current one.</p><div class="table-scroll"><table class="data"><thead><tr><th>Sport</th><th>Model</th><th>Brier</th><th>Current</th></tr></thead><tbody>' + ch.map(function (c) {
        return "<tr><td>" + esc(sportLabel(c.sport)) + "</td><td>" + esc(String(c.challenger).replace(/^C\d\w?_/, "").replace(/_/g, " ")) + "</td><td>" + fixed(c.brier_C, 4) + "</td><td>" + fixed(c.brier_AB, 4) + "</td></tr>";
      }).join("") + "</tbody></table></div>" : "") + "</details>";
    return html;
  }

  // ----- Russdex featured matchup, lines ticker, and entrance effects -----
  function matchLogo(g, t, size) {
    if (!t) return "";
    var sport = g.sport, inner;
    if (isUfc(sport)) {
      var known = teamStats(sport, t.abbr) || {};
      inner = fighterAvatar(Object.assign({}, known, t, { headshot: t.headshot || known.headshot }), false);
    } else if (isSoccer(sport)) {
      var club = teamStats(sport, t.abbr) || {};
      inner = clubCrest(Object.assign({}, club, t, { logo: t.logo || club.logo }), false);
    } else {
      inner = teamBadge(sport, t.abbr, false);
    }
    if (size === "feature-logo" || size === "detail-logo") inner = inner.replace(/loading="lazy"/g, 'loading="eager"');
    return '<span class="match-logo ' + (size || "") + '" aria-hidden="true">' + inner + "</span>";
  }
  function matchName(g, t) {
    if (isUfc(g.sport)) return String(t.name || t.abbr || "TBD");
    if (isSoccer(g.sport)) return String(t.short_name || t.short || t.name || t.abbr || "");
    return nick(g.sport, t);
  }
  function marketLines(g) {
    var n = numbers(g), out = [];
    if (!isUfc(g.sport) && !isSoccer(g.sport) && num(n.line)) out.push({ label: "Spread", value: favLine(g, n.line) });
    if (!isUfc(g.sport) && num(n.tline)) out.push({ label: "Total", value: lineFmt(n.tline) });
    var ml = marketOf(g, "moneyline"), best = ml.best || [];
    if (isUfc(g.sport) || isSoccer(g.sport) || !out.length) {
      var sides = isSoccer(g.sport) ? [g.away.abbr, "DRAW", g.home.abbr] : [g.away.abbr, g.home.abbr];
      sides.forEach(function (side) {
        var q = best.filter(function (b) { return b.side === side && num(b.price); })[0];
        if (q) out.push({ label: side === "DRAW" ? "Draw" : side, value: american(q.price) });
      });
    }
    return out;
  }
  function featuredGame(list) {
    var upcoming = (list || []).filter(function (g) {
      return g && g.away && g.home && upcomingOnly(g) && Date.parse(g.start_utc) > Date.now();
    });
    var today = etDay(Date.now());
    var todays = upcoming.filter(function (g) { return etDay(g.start_utc) === today; });
    var pool = todays.length ? todays : upcoming, sound = pool.filter(function (g) { return !behindNews(g); });
    if (sound.length) pool = sound;
    pool = pool.slice().sort(function (a, b) {
      var ga = disagreeGap(a), gb = disagreeGap(b);
      var va = num(ga) ? Math.abs(ga) : -1, vb = num(gb) ? Math.abs(gb) : -1;
      return vb - va || Date.parse(a.start_utc) - Date.parse(b.start_utc);
    });
    return pool[0] || null;
  }
  function featuredMatchup(list) {
    var g = featuredGame(list);
    if (!g) return "";
    var n = numbers(g), p = g.proj || {}, gap = disagreeGap(g);
    var side = num(gap) ? (gap >= 0 ? "home" : "away") : (num(n.win) && n.win < .5 ? "away" : "home");
    // Soccer is three-way: show the home win chance that the featured gap measures.
    if (isSoccer(g.sport)) side = "home";
    var chosen = g[side];
    var rw = num(n.win) ? (side === "home" ? n.win : 1 - n.win) : null;
    var mw = num(n.mwin) ? (side === "home" ? n.mwin : 1 - n.mwin) : null;
    function competitor(t) {
      return '<div class="feature-team">' + matchLogo(g, t, "feature-logo") +
        '<strong>' + esc(matchName(g, t)) + '</strong>' +
        (t.record ? '<small>' + esc(t.record) + '</small>' : '') + '</div>';
    }
    var lines = marketLines(g);
    var projected = num(p.away_score) && num(p.home_score) && !isUfc(g.sport)
      ? fixed(p.away_score, isSoccer(g.sport) || g.sport === "nhl" ? 1 : 0) + " – " + fixed(p.home_score, isSoccer(g.sport) || g.sport === "nhl" ? 1 : 0)
      : "—";
    var reason = num(gap) ? "Biggest Russdex vs market gap" : "Next upcoming matchup";
    var day = etDay(g.start_utc) === etDay(Date.now()) ? "Today" : calendarDate(g.start_utc);
    return '<section class="feature-card" aria-label="Featured matchup"><span class="feature-neon" aria-hidden="true"><span></span></span>' +
      '<div class="feature-top"><span class="feature-kicker">Featured matchup</span><span class="feature-time">' + sportTag(g.sport, g) + ' ' + esc(day + " · " + clock(g.start_utc) + " ET") + '</span></div>' +
      '<div class="feature-teams">' + competitor(g.away) + '<span class="feature-vs">' + (isUfc(g.sport) ? "VS" : "@") + '</span>' + competitor(g.home) + '</div>' +
      '<div class="feature-compare"><div class="feature-reason"><span>' + reason + '</span>' +
        (num(gap) ? '<b>' + fixed(Math.abs(gap) * 100, 1) + ' pts</b>' : '') + '</div>' +
      '<div class="feature-probs"><div><small>Russdex · ' + esc(isUfc(g.sport) ? matchName(g, chosen).split(' ').slice(-1)[0] : chosen.abbr) + '</small><b class="feature-russdex">' + pct(rw, 0) + '</b></div>' +
      '<div><small>Market · ' + esc(isUfc(g.sport) ? matchName(g, chosen).split(' ').slice(-1)[0] : chosen.abbr) + '</small><b>' + pct(mw, 0) + '</b></div>' +
      '<div><small>' + (projected !== "—" ? "Russdex score" : "Russdex total") + '</small><b>' + esc(projected !== "—" ? projected : num(n.total) ? fixed(n.total, 1) : "—") + '</b></div></div></div>' +
      '<div class="feature-bottom"><div class="feature-lines">' + (lines.length ? lines.map(function (l) { return '<span><small>' + esc(l.label) + '</small><b>' + esc(l.value) + '</b></span>'; }).join("") : '<span class="muted">Market lines unavailable</span>') + '</div>' +
      '<button type="button" class="feature-open" data-act="russdex-open" data-id="' + esc(gameKey(g)) + '">View matchup <span aria-hidden="true">→</span></button></div>' +
      '<p class="feature-note">Win chances shown for ' + esc(matchName(g, chosen)) + '. A gap is not a proven edge.</p></section>';
  }

  function tickerGames() {
    var list = games().filter(function (g) { return g && g.away && g.home && upcomingOnly(g) && !laterCard(g) && marketLines(g).length; });
    list.sort(function (a, b) { return Date.parse(a.start_utc) - Date.parse(b.start_utc); });
    // Interleave sports so the ticker represents the whole slate.
    var groups = Object.create(null), order = [], out = [];
    list.forEach(function (g) {
      if (!groups[g.sport]) { groups[g.sport] = []; order.push(g.sport); }
      groups[g.sport].push(g);
    });
    while (out.length < 18 && order.some(function (s) { return groups[s].length; })) {
      for (var i = 0; i < order.length && out.length < 18; i++) {
        if (groups[order[i]].length) out.push(groups[order[i]].shift());
      }
    }
    return out;
  }
  var tickerSignature = "", tickerPaused = false;
  function renderTicker() {
    var el = $("#linesTicker");
    if (!el) return;
    var hidden = !state.data || (state.breakUntil > Date.now());
    var list = hidden ? [] : tickerGames();
    if (!list.length) { el.hidden = true; el.innerHTML = ""; tickerSignature = ""; return; }
    function group(copy) {
      return '<div class="ticker-group"' + (copy ? ' aria-hidden="true"' : '') + '>' + list.map(function (g) {
        var name = isUfc(g.sport) ? matchName(g, g.away).split(" ").slice(-1)[0] + " vs " + matchName(g, g.home).split(" ").slice(-1)[0] : g.away.abbr + " @ " + g.home.abbr;
        return '<button type="button" class="ticker-item" data-act="russdex-open" data-id="' + esc(gameKey(g)) + '"' + (copy ? ' tabindex="-1"' : '') + '>' +
          '<span class="ticker-sport">' + sportLogo(g.sport, g) + esc(sportLabel(g.sport)) + '</span>' +
          '<span class="ticker-logos">' + matchLogo(g, g.away, "ticker-logo") + matchLogo(g, g.home, "ticker-logo") + '</span>' +
          '<b>' + esc(name) + '</b>' + marketLines(g).map(function (l) { return '<span class="ticker-line"><small>' + esc(l.label) + '</small> ' + esc(l.value) + '</span>'; }).join("") + '</button>';
      }).join("") + '</div>';
    }
    var content = group(false) + group(true);
    el.hidden = false;
    if (content === tickerSignature) return;
    tickerSignature = content;
    el.innerHTML = '<span class="ticker-label">Lines</span><div class="ticker-window"><div class="ticker-track" style="--ticker-duration:' + Math.max(35, list.length * 6) + 's">' + content + '</div></div>' +
      '<button type="button" class="ticker-toggle" data-act="ticker-toggle" aria-label="' + (tickerPaused ? "Resume" : "Pause") + ' scrolling lines" aria-pressed="' + tickerPaused + '">' + (tickerPaused ? "▶" : "Ⅱ") + '</button>';
    el.classList.toggle("paused", tickerPaused);
    hydrateMedia();
  }

  var visualView = "", visualAnimations = [];
  function reducedMotion() {
    return typeof window !== "undefined" && window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  }
  function animateView() {
    if (typeof window === "undefined" || !window.requestAnimationFrame || !document.createTreeWalker) return;
    var key = [state.view, state.view === "slate" ? state.sport + ":" + state.scope + ":" + state.soccerLeague : "", state.view === "team" && state.team ? state.team.sport + ":" + state.team.abbr : "", state.view === "player" && state.player ? JSON.stringify(state.player) : "", state.view === "game" ? state.game : ""].join("|");
    visualAnimations.forEach(function (a) { if (a.cancel) a.cancel(); });
    visualAnimations = [];
    if (key === visualView) return;
    visualView = key;
    if (reducedMotion()) return;
    var app = $("#app");
    if (!app) return;
    var cards = Array.prototype.slice.call(app.querySelectorAll(".feature-card, .pulse, .card, .row, .rc-kpi, .rc-card, .rc-game, .prop, .hero-head, .kpi-card"));
    var visible = cards.filter(function (el) {
      var r = el.getBoundingClientRect();
      return r.width > 0 && r.bottom > 0 && r.top < window.innerHeight;
    }).slice(0, 14);
    visible.forEach(function (el, i) {
      if (!el.animate) return;
      el.animate([{ opacity: 0, transform: "translateY(12px)" }, { opacity: 1, transform: "translateY(0)" }],
        { duration: 420, delay: Math.min(i * 35, 210), easing: "cubic-bezier(.2,.7,.2,1)", fill: "backwards" });
    });
    var targets = app.querySelectorAll(".feature-probs b, .pc-total b, .rc-kpi .rc-value, .kpi-card b, .pi-num, .forecast-mini b, .row .model-main b, .rc-game .rc-score, .prop-value, .pulse b");
    var count = 0;
    Array.prototype.forEach.call(targets, function (el) {
      if (count >= 40) return;
      var walker = document.createTreeWalker(el, 4), node;
      while ((node = walker.nextNode())) {
        var original = node.nodeValue, m = /^(\s*[+−-]?)(\d+(?:\.\d+)?)(%?\s*)$/.exec(original);
        if (!m) continue;
        count++;
        (function (textNode, finalText, match) {
          var value = Number(match[2]), decimals = (match[2].split(".")[1] || "").length, start = null, done = false;
          var last = finalText;
          function restore() { if (textNode.nodeValue === last) textNode.nodeValue = finalText; done = true; }
          var control = { cancel: restore };
          visualAnimations.push(control);
          function frame(now) {
            if (done) return;
            if (!textNode.isConnected || reducedMotion()) { restore(); return; }
            if (textNode.nodeValue !== last) { done = true; return; }
            if (start === null) start = now;
            var progress = Math.min(1, (now - start) / 650);
            if (progress >= 1) { restore(); return; }
            var eased = 1 - Math.pow(1 - progress, 3);
            last = match[1] + (value * eased).toFixed(decimals) + match[3];
            textNode.nodeValue = last;
            window.requestAnimationFrame(frame);
          }
          window.requestAnimationFrame(frame);
        })(node, original, m);
        break;
      }
    });
  }

  function render() {
    explanationPlayerCache = null;
    var app = $("#app");
    if (state.error && !state.data) {
      app.innerHTML = '<div class="err">' + esc(state.error) + '</div><p><button class="btn primary" type="button" data-act="refresh">Try again</button></p>';
      renderTicker();
      updateStamp();
      return;
    }
    if (!state.data) {
      app.innerHTML = '<p class="loading">Loading projections…</p>';
      return;
    }
    var html = "", community = state.view === "community" && !(state.breakUntil > Date.now()), commKey = community ? "c:" + (state.commUser || state.commTab || "") : "";
    // The community page draws itself and updates live. Redrawing it here every minute would wipe what someone is typing.
    if (community && app.getAttribute("data-comm") === commKey && $("#communityRoot")) { renderTicker(); updateStamp(); return; }
    if (app.setAttribute) app.setAttribute("data-comm", commKey);
    if (state.breakUntil > Date.now() && state.view !== "results" && state.view !== "stats" && state.view !== "team" && state.view !== "player") html = '<section class="hero"><h2>Done for now</h2><p>You\'re on a break until ' + esc(formatET(new Date(state.breakUntil).toISOString())) + ". Odds are hidden until then. Results and team stats are still open.</p></section>" + HELPLINE;
    else html = safely("This page", function () {
      return community ? '<div id="communityRoot" class="comm-root"><p class="loading">Loading community picks…</p></div>' : state.view === "slate" ? changesBlock() + renderSlate() : state.view === "props" ? renderProps() : state.view === "stats" ? renderStats() : state.view === "team" ? renderTeamPlus() : state.view === "player" ? renderPlayer() : state.view === "game" ? renderGame() :
        state.view === "calc" ? renderCalc() : state.view === "moves" ? renderMoves() : state.view === "audit" ? renderAudit() : renderResults();
    });
    app.innerHTML = '<div id="snapshotNotice">' + snapshotWarning() + "</div>" + html;
    try { loadGameExtras(); } catch (e) {}
    try { loadProfileExtras(); } catch (e) {}
    try { if (community) ensureCommunityLoaded(function (c) { c.mount(state.commUser, { tab: state.commTab, join: state.commJoin }); state.commJoin = null; }); loadLiveFeed(); } catch (e) {}
    renderTicker();
    hydrateMedia();
    animateView();
    jumpToTop5();
    syncScrollHints();
    document.querySelectorAll(".tab").forEach(function (t) {
      var active = t.getAttribute("data-view") === (state.view === "moves" || state.view === "game" ? "slate" : state.view === "audit" ? "results" : state.view === "calc" || state.view === "team" || state.view === "player" ? "stats" : state.view);
      t.classList.toggle("active", active);
      if (active) t.setAttribute("aria-current", "page"); else t.removeAttribute("aria-current");
    });
    updateStamp();
  }

  function clock(t) { try { return new Intl.DateTimeFormat("en-US", { timeZone: "America/New_York", hour: "numeric", minute: "2-digit" }).format(new Date(t)); } catch (e) { return ""; } }
  function shortClock(t) { return clock(t).replace(/\s*[AP]M$/i, ""); }
  function updateStamp() {
    var el = $("#updated");
    if (!el) return;
    if (!state.data) { el.textContent = state.error ? "Data unavailable" : "Loading data…"; return; }
    var gen = state.data.meta && state.data.meta.generated_at_et;
    if (state.live.at.odds > Date.parse(gen)) { el.textContent = "Odds " + shortClock(state.live.at.odds) + " · Russdex " + shortClock(gen); return; }
    el.textContent = (state.source === "live" ? (state.liveStatus === "connected" ? "Live feed · " : "Last live · ") : state.source === "automation" ? "Auto-updated " : "Published ") + formatET(gen);
  }

  function syncScrollHints() {
    if (typeof document === "undefined" || !document.querySelectorAll) return;
    var run = function () {
      var update = function (wrap) {
        var sc = wrap.querySelector(".pills, .table-scroll, .pulse-toggle");
        if (!sc) return;
        wrap.classList.toggle("has-left", sc.scrollLeft > 4);
        wrap.classList.toggle("has-right", sc.scrollLeft + sc.clientWidth < sc.scrollWidth - 4);
      };
      document.querySelectorAll(".scroll-wrap").forEach(function (wrap) {
        var sc = wrap.querySelector(".pills, .table-scroll, .pulse-toggle");
        if (!sc) return;
        update(wrap);
        if (!sc._scrollCueBound) {
          sc._scrollCueBound = true;
          sc.addEventListener("scroll", function () { update(wrap); }, { passive: true });
        }
      });
    };
    run();
    if (typeof requestAnimationFrame === "function") requestAnimationFrame(run);
  }
  function gameUrlFor(id) {
    var tab = id && state.gameTab[id];
    return "#game/" + encodeURIComponent(id || "") + (tab && tab !== "main" ? "/" + encodeURIComponent(tab) : "");
  }
  function viewHash(v) {
    if (v === "team" && state.team) return "#team/" + state.team.sport + "/" + encodeURIComponent(state.team.abbr);
    if (v === "player" && state.player) return "#player/" + state.player.sport + "/" + encodeURIComponent(state.player.team || "-") + "/" + encodeURIComponent(state.player.slug);
    if (v === "game") return gameUrlFor(state.game);
    if (v === "community" && state.commUser) return "#u/" + state.commUser;
    if (v === "community" && state.commTab) return "#" + state.commTab;
    return "#" + v;
  }
  function saveScroll() {
    var y = 0;
    try { y = window.scrollY || window.pageYOffset || 0; } catch (e) {}
    var curHash = location.hash || ("#" + state.view);
    state.scrollByHash = state.scrollByHash || {};
    state.scrollByHash[curHash] = y;
    try {
      var st = (history.state && typeof history.state === "object") ? Object.assign({}, history.state, { scrollY: y }) : { scrollY: y };
      history.replaceState(st, "", curHash);
    } catch (e) {}
    return y;
  }
  function restoreScroll(y) {
    var target = num(y) ? y : 0;
    try { window.scrollTo(0, target); } catch (e) {}
    if (typeof requestAnimationFrame === "function") {
      requestAnimationFrame(function () { try { window.scrollTo(0, target); } catch (e) {} });
    }
  }
  function setView(v) {
    var push = v === "team" || v === "player" || v === "game" || (v === "community" && (!!state.commUser || /\//.test(state.commTab || "")));
    if (push) saveScroll();
    var tag = viewHash(v);
    state.view = v;
    if (location.hash !== tag) {
      try { history[push ? "pushState" : "replaceState"]({ scrollY: 0 }, "", tag); } catch (e) {}
    }
    render();
    window.scrollTo(0, 0);
  }

  if (typeof window !== "undefined" && window.RussdexPregame) window.RussdexPregame.subscribe(function () {
    if (typeof state === "undefined" || !state || !state.data) return;
    if (editingField()) state.pendingLiveRender = true;
    else render();
  });

  function editingField() {
    return /^(INPUT|SELECT|TEXTAREA)$/.test((document.activeElement || {}).tagName || "");
  }

  function renderStatus() {
    updateStamp();
    var notice = $("#snapshotNotice");
    if (notice) notice.innerHTML = snapshotWarning();
  }

  // Do not replace a newer live snapshot with an older GitHub snapshot
  // during a reconnect or refresh. Never change published generation times.
  function acceptSnapshot(data, source) {
    var next = normalizeDashboard(data);
    var newTime = Date.parse(next.meta.generated_at_et);
    var oldTime = state.data ? Date.parse(state.data.meta.generated_at_et) : NaN;
    if (source === "live" && !isFinite(newTime)) throw new Error("Invalid live generation timestamp");
    if (isFinite(oldTime) && (!isFinite(newTime) || newTime < oldTime)) return false;
    if (newTime === oldTime && state.source === "live" && source !== "live") return false;
    if (newTime === oldTime && source === state.source && !state.refreshError) return false;
    state.data = next; learnColors();
    rememberPregame(next);
    state.source = source;
    state.error = null;
    state.refreshError = null;
    state.loadedAt = new Date();
    applyLive();
    trackChanges();
    return true;
  }

  function liveRender() {
    if (editingField() && state.data) {
      state.pendingLiveRender = true;
      renderStatus();
    } else {
      state.pendingLiveRender = false;
      render();
    }
  }

  var DEFAULT_AUTOMATION_URL = "https://raw.githubusercontent.com/russthebus417/sports-projections-model/model-data/dashboard.json";
  var _renderQueued = false;
  function scheduleRender() {
    if (!state.data) return;
    if (editingField()) { state.pendingLiveRender = true; return; }
    if (_renderQueued) return;
    _renderQueued = true;
    Promise.resolve().then(function () { _renderQueued = false; if (state.data && !editingField()) render(); });
  }
  async function getJSON(path, bust) {
    var controller = typeof AbortController !== "undefined" ? new AbortController() : null;
    var timer = controller ? setTimeout(function () { controller.abort(); }, 15000) : null;
    try {
      var url = bust ? path + (path.indexOf("?") === -1 ? "?" : "&") + "v=" + Date.now() : path;
      var res = await fetch(url, { cache: bust ? "no-store" : "no-cache", signal: controller ? controller.signal : undefined });
      if (!res.ok) throw new Error("HTTP " + res.status);
      return await res.json();
    } finally { if (timer !== null) clearTimeout(timer); }
  }

  var configReady = null;
  function readLiveConfig() {
    if (!configReady) configReady = getJSON("./data/live-config.json").catch(function () { return null; });
    return configReady;
  }
  async function connectLive() {
    if (typeof EventSource === "undefined") return;
    try {
      var config = await readLiveConfig();
      if (!config || !config.base_url) return;
      var url = new URL(config.base_url);
      if (url.protocol !== "https:" && !(url.protocol === "http:" && /^(localhost|127\.0\.0\.1)$/.test(url.hostname))) return;
      if (url.username || url.password || url.search || url.hash) return;
      state.liveBase = url.href.replace(/\/$/, "");
      state.liveStatus = "connecting";
      renderStatus();
      var stream = new EventSource(state.liveBase + "/api/events");
      state.liveConnection = stream;
      stream.onopen = function () { state.liveStatus = "connected"; renderStatus(); };
      stream.addEventListener("heartbeat", function () { state.liveStatus = "connected"; renderStatus(); });
      stream.addEventListener("snapshot", function (event) {
        try {
          var changed = acceptSnapshot(JSON.parse(event.data), "live");
          state.liveStatus = "connected";
          if (changed) liveRender();
          else renderStatus();
        } catch (e) {
          state.liveStatus = "invalid";
          renderStatus();
        }
      });
      stream.onerror = function () {
        state.liveStatus = "reconnecting";
        renderStatus();
        // EventSource automatically reconnects. The regular fallback check
        // remains active until an actual live snapshot is received again.
      };
    } catch (e) {
      // A missing config is normal for the static deployment.
      if (state.liveBase) { state.liveStatus = "reconnecting"; renderStatus(); }
    }
  }

  async function loadData(manual) {
    if (state.refreshing) return;
    if (!manual && state.source === "live" && state.liveStatus === "connected") {
      renderStatus();
      return;
    }
    state.refreshing = true;
    var btn = $("#refreshBtn");
    if (btn) { btn.textContent = "Checking…"; btn.disabled = true; }
    var oldGeneration = state.data && state.data.meta.generated_at_et;
    var oldError = state.refreshError;
    var changed = false;
    async function fetchDashboard() {
      try {
        if (manual && state.liveBase) {
          try {
            changed = acceptSnapshot(await getJSON(state.liveBase + "/api/snapshot"), "live");
            return;
          } catch (e) {
            state.liveStatus = "reconnecting";
          }
        }
        var cfg = await readLiveConfig();
        if (cfg && typeof cfg.automation_snapshot_url === "string" &&
            /^https:\/\/raw\.githubusercontent\.com\/russthebus417\/sports-projections-model\/model-data\/dashboard\.json$/.test(cfg.automation_snapshot_url)) {
          state.automationUrl = cfg.automation_snapshot_url;
          // Start props/line_insights/teams in parallel with dashboard.json instead of waiting sequentially
          if (!manual && !state.props) { loadProps(false); }
          try {
            changed = acceptSnapshot(await getJSON(state.automationUrl, !!manual), "automation");
            return;
          } catch (e) {
            if (state.source === "automation") state.refreshError = "Automated data unavailable; using last available snapshot";
          }
        }
        changed = acceptSnapshot(await getJSON("./data/dashboard.json", !!manual), "published");
      } catch (e) {
        state.refreshError = String(e && e.message ? e.message : e);
        if (!state.data) state.error = "Could not load projections: " + state.refreshError;
      }
    }
    await fetchDashboard();
    var full = manual || !state.live.pulled || Date.now() - state.live.pulled > 3e5;
    if (manual) { await loadProps(); await pullLive(true, true); }
    state.refreshing = false;
    if (btn) { btn.textContent = "Refresh"; btn.disabled = false; }
    if (manual || changed || !oldGeneration || !state.data || oldGeneration !== state.data.meta.generated_at_et ||
        oldError !== state.refreshError) {
      if (!manual && editingField() && state.data) liveRender(); else render();
    } else renderStatus();
    if (!manual) { SPORTS.forEach(function (x) { if (games().some(function (g) { return g.sport === x && !isFinal(g); })) loadTeamFile(x, 18e5); }); if (!state.props) await loadProps(false); if (full) await pullLive(true); else if (gamesOn()) await pullLive(false); }
  }

  function onClick(ev) {
    if (ev.target && ev.target.id === "globalSearch") { closeGlobalSearch(); return; }
    var t = ev.target.closest("[data-act], .tab, #refreshBtn, #searchBtn, #askBtn, #headerAuthBtn");
    if (!t) return;
    if (t.id === "searchBtn") { openGlobalSearch(); return; }
    if (t.id === "askBtn") { if (window.RussdexAsk && typeof window.RussdexAsk.open === "function") window.RussdexAsk.open(); return; }
    if (t.id === "headerAuthBtn") { handleHeaderAuthClick(); return; }
    if (t.id === "refreshBtn" || t.getAttribute("data-act") === "refresh") {
      loadData(true); newerApp();
      return;
    }
    if (t.classList.contains("tab")) {
      if (t.getAttribute("data-view") === "community") { state.commUser = null; state.commTab = null; }
      setView(t.getAttribute("data-view"));
      return;
    }
    var act = t.getAttribute("data-act");
    if (fxClick(act, t, ev)) return;
    if ((act === "team" || act === "player") && ev.preventDefault && t.closest && t.closest("summary")) ev.preventDefault();
    if (companionClick(act, t)) return;
    if (act === "sport") { state.sport = t.getAttribute("data-sport"); render(); }
    else if (act === "soccer-league") { state.soccerLeague = t.getAttribute("data-league") || "all"; render(); }
    else if (act === "soccer-stats-league") { state.soccerStatsLeague = t.getAttribute("data-league") || "all"; render(); }
    else if (act === "scope") { state.scope = t.getAttribute("data-scope"); render(); }
    else if (act === "pulse-view") { var pv = t.getAttribute("data-k"); state.pulseView = /^(gaps|lines|injuries|story)$/.test(pv || "") ? pv : "games"; if (state.pulseView === "lines") loadPrices(); render(); }
    else if (act === "slate-filter") { var sf = t.getAttribute("data-k"); state.slateFilter = sf === "plays" || sf === "gaps" ? sf : "all"; render(); }
    else if (act === "slate-sort") { var ss = t.getAttribute("data-k"); state.slateSort = ss === "plays" || ss === "gap" ? ss : "time"; render(); }
    else if (act === "gap-market") { var gm = t.getAttribute("data-k"); state.gapMarket = ["spread", "total", "moneyline"].indexOf(gm) >= 0 ? gm : "all"; render(); }
    else if (act === "injury-filter") { var inf = t.getAttribute("data-k"); state.injuryFilter = inf === "questionable" || inf === "all" ? inf : "key"; render(); }
    else if (act === "results-tab") { state.resultsTab = t.getAttribute("data-k") === "picks" ? "picks" : "russdex"; render(); }
    else if (act === "comm-user") openCommunityUser(t.getAttribute("data-u"));
    else if (act === "comm-feed") { state.commTab = null; openCommunityUser(null); }
    else if (act === "comm-games") { state.commUser = null; state.commTab = "games"; setView("community"); }
    else if (act === "comm-chat") { var chatId = t.getAttribute("data-gid"); if (chatId) ensureCommunityLoaded(function (c) { c.openChat(chatId); }); }
    else if (act === "comm-game") goGame(t.getAttribute("data-gid"));
    else if (act === "comm-open-post") { var cgid = t.getAttribute("data-gid"); ensureCommunityLoaded(function (c) { if (cgid) c.openPost(cgid); else c.openPicker(); }); }
    else if (act === "view-my-picks") { state.resultsTab = "picks"; setView("results"); }
    else if (act === "picks-filter") { var pf = t.getAttribute("data-k"); state.picksFilter = pf === "pending" || pf === "graded" ? pf : "all"; render(); }
    else if (act === "toggle-pick") { handleTogglePickBtn(t); }
    else if (act === "props-jump") {
      var every = document.getElementById ? document.getElementById("props-every-player") : null;
      if (every) {
        var header = document.querySelector("header"), offset = header ? header.getBoundingClientRect().height + 12 : 12;
        window.scrollTo(0, Math.max(0, every.getBoundingClientRect().top + (window.scrollY || 0) - offset));
        if (every.focus) every.focus({ preventScroll: true });
      }
    }
    else if (act === "remove-pick") { removeMyPick(t.getAttribute("data-id")); render(); }
    else if (act === "clear-graded-picks") { clearGradedPicks(); render(); }
    else if (act === "share-game") { handleShareGame(t.getAttribute("data-id")); }
    else if (act === "share-play") { handleSharePlay(t); }
    else if (act === "gsearch-close") { closeGlobalSearch(); }
    else if (act === "gsearch-clear") { state.searchQuery = ""; renderGlobalSearch(true); }
    else if (act === "gsearch-game") { var gid = t.getAttribute("data-id"); closeGlobalSearch(); goGame(gid); }
    else if (act === "gsearch-team") { var tsp = t.getAttribute("data-k"), tab = t.getAttribute("data-id"); closeGlobalSearch(); goTeam(tsp, tab); }
    else if (act === "gsearch-player") { var psp = t.getAttribute("data-k"), ptm = t.getAttribute("data-id"), pnm = t.getAttribute("data-n"); closeGlobalSearch(); goPlayer(psp, ptm, pnm); }
    else if (act === "li-market") { var lm = t.getAttribute("data-k"); state.liMarket = ["spread", "total", "moneyline"].indexOf(lm) >= 0 ? lm : "all"; state.liAll = false; render(); }
    else if (act === "li-expand") { state.liAll = !state.liAll; render(); }
    else if (act === "line-kind") { var lk = t.getAttribute("data-k"); state.lineKind[t.getAttribute("data-id")] = lk === "total" || lk === "moneyline" ? lk : "spread"; render(); }
    else if (act === "save") { var key = t.getAttribute("data-id"); if (state.saved[key]) delete state.saved[key]; else state.saved[key] = true; saveSaved(); render(); }
    else if (act === "toggle") {
      var id = t.getAttribute("data-id");
      var opening = !state.open[id];
      if (opening) {
        saveScroll();
        state.open[id] = true;
        try { history.pushState({ inlineGame: id, scrollY: 0 }, "", gameUrlFor(id)); } catch (e) {}
      } else {
        state.open[id] = false;
        var anyOpen = Object.keys(state.open).some(function (k) { return state.open[k] && k.indexOf(":") !== -1 && k.indexOf("m:") !== 0 && k.indexOf("pa:") !== 0 && k.indexOf("st:") !== 0; });
        if (!anyOpen && state.view === "slate" && /^#game\//.test(location.hash || "")) {
          try { history.replaceState(history.state, "", "#slate"); } catch (e) {}
        }
      }
      render();
    } else if (act === "sc-mode") {
      var sid = t.getAttribute("data-id");
      if (!state.scenario[sid]) state.scenario[sid] = { player: 0, mode: "mix" };
      state.scenario[sid].mode = t.getAttribute("data-mode");
      state.open[sid] = true;
      render();
    } else if (act === "sc-player") {
      var pid = t.getAttribute("data-id");
      if (!state.scenario[pid]) state.scenario[pid] = { player: 0, mode: "mix" };
      state.scenario[pid].player = parseInt(t.getAttribute("data-player"), 10) || 0;
      state.open[pid] = true;
      render();
    }
  }

  function onInput(ev) {
    var t = ev.target;
    var act = t.getAttribute("data-act");
    if (!act) return;
    if (act === "gsearch-input") { state.searchQuery = t.value; renderGlobalSearch(false); }
    else if (act === "prop-query") { state.propView.query = t.value; rerenderKeep(t, "pq");
    } else if (act === "calc-odds") { state.calc.odds = t.value; rerenderKeep(t, "odds"); }
    else if (act === "calc-prob") { state.calc.prob = t.value; rerenderKeep(t, "prob"); }
    else if (act === "calc-oddsA") { state.calc.oddsA = t.value; rerenderKeep(t, "oddsA"); }
    else if (act === "calc-oddsB") { state.calc.oddsB = t.value; rerenderKeep(t, "oddsB"); }
    else if (act === "wf-ufc") {
      var uid = t.getAttribute("data-id"), us = state.whatif[uid] || (state.whatif[uid] = {});
      us.ufcProb = parseFloat(t.value);
      var ug = gameFor(uid);
      if (ug) {
        var uo = document.getElementById("wufo-" + uid);
        if (uo) uo.innerHTML = ufcWhatIfOut(ug, us.ufcProb / 100);
        var ul = t.previousElementSibling;
        if (ul && ul.tagName === "LABEL") { var ub = ul.querySelector("b"); if (ub) ub.textContent = Math.round(us.ufcProb) + "%"; }
      }
    }
    else if (act === "wf-line" || act === "wf-shift" || act === "wf-total") {
      var wid = t.getAttribute("data-id"), ws = state.whatif[wid] || (state.whatif[wid] = { line: null, shift: 0, total: null });
      var val = parseFloat(t.value);
      if (act === "wf-line") ws.line = val; else if (act === "wf-shift") ws.shift = val; else ws.total = val;
      var gg = gameFor(wid);
      if (gg) {
        var o1 = document.getElementById("wo-" + wid), o2 = document.getElementById("wto-" + wid);
        if (o1) o1.innerHTML = whatIfOut(gg);
        if (o2) o2.innerHTML = whatIfTotalOut(gg);
        var lab = t.previousElementSibling;
        if (lab && lab.tagName === "LABEL") {
          var bb = lab.querySelector("b");
          if (bb) bb.textContent = act === "wf-line" ? gg.home.abbr + " " + spreadFmt(val) : act === "wf-shift" ? (val > 0 ? "+" : "") + fixed(val, 1) : lineFmt(val);
        }
      }
    }
  }

  function rerenderKeep(t, id) {
    var pos = null;
    try { pos = t.selectionStart; } catch (e) {}
    render();
    var el = document.getElementById(id);
    if (el) {
      el.focus();
      if (pos != null) { try { el.setSelectionRange(pos, pos); } catch (e) {} }
    }
  }

  function onChange(ev) {
    var t = ev.target;
    if (fxChange(t)) return;
    var act = t.getAttribute("data-act");
    if (act === "prop-sort") { state.propView.sort = t.value; render(); }
    else if (act === "slate-sort") { state.slateSort = t.value === "plays" || t.value === "gap" ? t.value : "time"; render(); }
  }

  // The Top 5 record sits under Performance on Results, so its link (also #top5) goes straight to it. What's above it can still be
  // loading, so it stays in place for a few seconds or until someone touches the page.
  function jumpToTop5() {
    if (!(state.top5Until > Date.now())) return;
    var el = state.view === "results" && document.getElementById("top5Record");
    if (el && el.firstChild) el.scrollIntoView();
  }
  ["touchstart", "wheel", "keydown", "mousedown"].forEach(function (k) { if (typeof window !== "undefined" && window.addEventListener) window.addEventListener(k, function () { state.top5Until = 0; }, { passive: true }); });
  function showTop5() { state.top5Until = Date.now() + 6000; state.view = "results"; state.resultsTab = "russdex"; state.resultSport = "all"; state.open["m:five-history"] = true; }
  function openHash(hash) {
    try { hash = decodeURIComponent(hash); } catch (e) {}
    var t = /^team\/([a-z0-9]{2,12})\/([A-Z0-9&-]{1,6})$/.exec(hash);
    if (!t) t = /^team\/(ufc)\/([A-Z0-9&.-]{1,20})$/.exec(hash);
    var pl = /^player\/([a-z0-9]{2,12})\/([^\/]{1,40})\/([^\/]{1,120})$/.exec(hash);
    if (t) { state.view = "team"; state.team = { sport: t[1], abbr: decodeURIComponent(t[2]) }; }
    else if (pl) { var pn = decodeURIComponent(pl[3]); state.view = "player"; state.player = { sport: pl[1], team: pl[2] === "-" ? "" : decodeURIComponent(pl[2]), name: pn.replace(/-/g, " "), slug: pn }; }
    else if (/^game\/([a-z0-9]{2,12}:[^\/]{1,80})(?:\/(main|stats|players|books))?$/.test(hash)) { var gm = /^game\/([a-z0-9]{2,12}:[^\/]{1,80})(?:\/(main|stats|players|books))?$/.exec(hash); state.view = "game"; state.game = gm[1]; state.gameTab[gm[1]] = gm[2] || "main"; }
    else if (/^u\/[A-Za-z0-9_]{3,20}$/.test(hash)) { state.view = "community"; state.commUser = hash.slice(2); }
    else if (/^games(\/(streak|pickem|groups|rivals|leaders|g\/[0-9a-f-]{36}))?$/.test(hash) || /^join\/[A-Za-z0-9]{8}$/.test(hash)) { state.view = "community"; state.commUser = null; state.commTab = hash.slice(0, 5) === "games" ? hash : "games"; if (hash.slice(0, 5) === "join/") state.commJoin = hash.slice(5); }
    else if (hash === "members") { state.view = "community"; state.commUser = null; state.commTab = "members"; }
    else if (hash === "top5") showTop5();
    else if (hash === "community") { state.view = "community"; state.commUser = null; state.commTab = null; }
    else if (["slate", "props", "results", "stats", "calc", "audit", "moves"].indexOf(hash) !== -1) state.view = hash;
  }
  // Refresh used to reload only the numbers, so an open page could run an old version of the site for days. This swaps in the new
  // one, but never in the middle of reading: only on a tap of Refresh, on opening the page, or on coming back to it.
  function pageVersion(html) { var m = /app\.js\?v=([a-z0-9-]+)/.exec(html || ""); return m ? m[1] : null; }
  async function newerApp() {
    try {
      // Don't reload while a sign-in return is being completed.
      if (typeof window !== "undefined" && window.RussdexCommunityAuthReturn && !window.RussdexCommunityAuthReturn.done) return false;
      var tag = document.querySelector('script[src*="app.js?v="]'), mine = pageVersion(tag && tag.getAttribute("src")); if (!mine) return false;
      var res = await fetch("./index.html?check=" + Date.now(), { cache: "no-store" }); if (!res.ok) return false;
      var now = pageVersion(await res.text()); if (!now || now === mine) return false;
      if (sessionStorage.getItem("russdex_version") === now) return false;      // tried already: never loop
      sessionStorage.setItem("russdex_version", now);
      location.replace(location.pathname + "?u=" + encodeURIComponent(now) + location.hash); return true;
    } catch (e) { return false; }
  }
  function boot() {
    loadSaved();
    loadMyPicks();
    loadCompanion();
    var hash = (location.hash || "").replace("#", "");
    if (hash === "perf") hash = "results";
    openHash(hash);
    if (window.RussdexCommunityAuthReturn) {
      state.view = "community";
      state.commUser = null;
    }
    setBooks(readStore(BOOKS_KEY, null));
    try { if (history && "scrollRestoration" in history) history.scrollRestoration = "manual"; } catch (e) {}
    if (window.addEventListener) {
      window.addEventListener("resize", syncScrollHints, { passive: true });
      if (document.fonts && document.fonts.ready) document.fonts.ready.then(syncScrollHints);
      window.addEventListener("popstate", function (e) {
        var raw = (location.hash || "#slate").replace("#", "");
        var prev = state.trail && state.trail.length ? state.trail.pop() : null;
        if (!/^game\//.test(raw)) {
          Object.keys(state.open).forEach(function (k) { if (k.indexOf(":") !== -1 && k.indexOf("m:") !== 0 && k.indexOf("pa:") !== 0 && k.indexOf("st:") !== 0) delete state.open[k]; });
        }
        openHash(raw);
        if (state.view === "team") loadTeam();
        if (state.view === "player" && state.player) loadTeamFile(state.player.sport, 3e5);
        render();
        var y = (e && e.state && num(e.state.scrollY)) ? e.state.scrollY
          : (prev && num(prev.y)) ? prev.y
          : (state.scrollByHash && num(state.scrollByHash[location.hash || ("#" + raw)])) ? state.scrollByHash[location.hash || ("#" + raw)]
          : 0;
        restoreScroll(y);
      });
    }
    document.addEventListener("load", mediaEvent, true);
    document.addEventListener("error", mediaEvent, true);
    document.addEventListener("click", onClick);
    document.addEventListener("input", onInput);
    document.addEventListener("change", onChange);
    document.addEventListener("keydown", onKeyDown);
    loadData(false);
    loadImages();
    connectLive(); newerApp();
    var lastVisRefresh = 0;
    document.addEventListener("visibilitychange", function () {
      if (!document.hidden && !editingField()) {
        newerApp();
        var now = Date.now();
        if (!state.refreshing && now - lastVisRefresh >= 45000) {
          lastVisRefresh = now;
          loadData(false);
        }
      }
    });
    try {
      if (typeof localStorage !== "undefined" && localStorage.length) {
        for (var li = 0; li < localStorage.length; li++) {
          var lk = localStorage.key(li);
          if (lk && /^sb-.*-auth-token$/.test(lk)) {
            var lv = localStorage.getItem(lk) || "";
            if (lv.indexOf("access_token") >= 0) {
              ensureCommunityLoaded(function (c) { if (c && c.syncHeaderAuth) c.syncHeaderAuth(); });
              break;
            }
          }
        }
      }
    } catch (e) {}
    document.addEventListener("focusout", function () {
      if (!state.pendingLiveRender) return;
      setTimeout(function () {
        if (state.pendingLiveRender && !editingField()) liveRender();
      }, 0);
    });
    setInterval(function () {
      if (!document.hidden && !state.refreshing && !editingField()) {
        if (state.pendingLiveRender) liveRender();
        else loadData(false);
      }
    }, 60000);
    // Scores and clocks while games are being played. The full refresh above still runs every minute.
    setInterval(function () { if (!document.hidden && !state.refreshing && !editingField() && state.data && gamesOn()) pullLive(false); }, 20000);
  }


  // ---------- Grok redesign: slate pulse, matchup previews, deep-dive analyzer ----------
  // Everything below reads the published snapshot only. Nothing here invents a number.
  var SPORT_STYLE = {
    nfl: ["NFL", "#475569"], nba: ["NBA", "#5b6ee1"], nhl: ["NHL", "#2e7ea8"], mlb: ["MLB", "#6d5ba8"],
    ncaaf: ["NCAAF", "#3b6998"], cfb: ["CFB", "#3b6998"], ncaab: ["NCAAB", "#7b5ea7"], cbb: ["CBB", "#7b5ea7"], ufc: ["UFC", "#43506c"], soccer: ["SOCCER", "#335c81"]
  };
  var FALLBACK_COLORS = ["#475569", "#5b6ee1", "#2e7ea8", "#6d5ba8", "#3b6998", "#7b5ea7"];
  function sportStyle(s) {
    s = String(s || "").toLowerCase();
    if (SPORT_STYLE[s]) return SPORT_STYLE[s];
    var h = 0; for (var i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) >>> 0;
    return [s.toUpperCase() || "—", FALLBACK_COLORS[h % FALLBACK_COLORS.length]];
  }
  function sportTag(s, g) { return '<span class="sport-tag" style="--sport:' + sportStyle(s)[1] + '">' + sportLogo(s, g) + esc(sportStyle(s)[0]) + "</span>"; }
  function sportList() {
    var out = SPORTS.slice(), add = function (s) { s = String(s || "").toLowerCase(); if (s && out.indexOf(s) === -1) out.push(s); };
    if (state.data) {
      ((state.data.meta || {}).sports || []).forEach(add);
      games().concat(state.data.recent || [], state.data.upcoming || []).forEach(function (g) { add(g.sport); });
    }
    return out;
  }
  function unitOf(sport) { return sport === "nhl" || sport === "soccer" ? "goals" : sport === "mlb" ? "runs" : sport === "ufc" ? "rounds" : "points"; }
  function upcomingOnly(g) { return !isFinal(g) && !started(g) && !g.past; }
  // Soccer and UFC are listed days or weeks ahead. Outside their own tabs, show only today's.
  function laterCard(g) { return state.sport !== g.sport && state.scope !== "saved" && (isSoccer(g.sport) || isUfc(g.sport)) && etDay(g.start_utc) > etDay(Date.now()); }
  function slateUpcoming() {
    return games().filter(function (g) { return upcomingOnly(g) && !laterCard(g) && (state.sport === "all" || g.sport === state.sport) && (state.scope !== "saved" || state.saved[gameKey(g)]); });
  }
  function matchupName(g) { return isUfc(g.sport) ? (g.away.name || g.away.abbr) + " vs " + (g.home.name || g.home.abbr) : g.away.abbr + " @ " + g.home.abbr; }
  function matchupLinks(g) {
    if (!g || !g.away || !g.home) return esc(g ? matchupName(g) : "");
    return '<span class="linked-matchup">' + matchLogo(g, g.away, "ticker-logo") +
      teamLink(g.sport, g.away.abbr, esc(isUfc(g.sport) ? (g.away.name || g.away.abbr) : g.away.abbr), "inline-team") +
      (isUfc(g.sport) ? " vs " : " @ ") + matchLogo(g, g.home, "ticker-logo") +
      teamLink(g.sport, g.home.abbr, esc(isUfc(g.sport) ? (g.home.name || g.home.abbr) : g.home.abbr), "inline-team") + '</span>';
  }
  function jumpBtn(g, cls, inner, label) {
    return '<button type="button" class="' + cls + '" data-act="note" data-id="' + esc(gameKey(g)) + '"' + (label ? ' aria-label="' + esc(label) + '"' : "") + ">" + inner + "</button>";
  }

  // Price Watch flags recorded by the publisher for this game.
  function watchFlags(g) {
    var W = (state.data && state.data.price_watch) || {}, name = matchupName(g), day = etDay(g.start_utc);
    return (W.latest || []).concat((W.early || {}).latest || [], (W.wind || {}).latest || []).filter(function (b) {
      return b && (b.status !== "open" || mine(b.book)) && b.sport === g.sport && b.matchup === name && (!b.start_utc || etDay(b.start_utc) === day);
    });
  }
  function moveOf(g) {
    var mv = g.movement || {}, n = numbers(g);
    var sp = num(mv.spread_open) && num(n.line) ? n.line - mv.spread_open : num(mv.spread_open) && num(mv.spread_now) ? mv.spread_now - mv.spread_open : null;
    var tt = num(mv.total_open) && num(n.tline) ? n.tline - mv.total_open : num(mv.total_open) && num(mv.total_now) ? mv.total_now - mv.total_open : null;
    return { spread: sp, total: tt };
  }
  function bigMove(g) {
    var m = moveOf(g), s = g.sport === "nhl" || g.sport === "mlb" ? 0.5 : g.sport === "nfl" || g.sport === "ncaaf" || g.sport === "cfb" ? 2.5 : 2;
    var t = g.sport === "nhl" || g.sport === "mlb" ? 0.5 : 3;
    return (num(m.spread) && Math.abs(m.spread) >= s) || (num(m.total) && Math.abs(m.total) >= t);
  }
  // The line moved a long way and our number stayed near the old one; the cause is unknown.
  function behindNews(g) {
    var m = moveOf(g).spread, open = (g.movement || {}).spread_open, n = numbers(g), need = { nfl: 4, ncaaf: 5, nba: 5, ncaab: 5 }[g.sport];
    if (!need || !num(m) || Math.abs(m) < need || !num(open) || !num(n.margin)) return false;
    return (n.line + n.margin) * (m > 0 ? 1 : -1) > Math.abs(m) / 2;      // still closer to where it opened
  }
  function disagreeGap(g) {
    var n = numbers(g);
    return num(n.win) && num(n.mwin) ? n.win - n.mwin : null;
  }
  function injuryBits(g) {
    var rep = Array.isArray(g.injury_report) ? g.injury_report : [];
    var out = rep.filter(function (r) { return /^(out|injured reserve|ir|suspension|suspended)$/i.test(String(r.status || "")); }).length;
    var q = rep.filter(function (r) { return /questionable|day-to-day|doubtful|game.time/i.test(String(r.status || "")); }).length;
    return { out: out, q: q, stars: (g.scenarios || []).length };
  }
  // Quarterbacks we switched to because sportsbooks posted lines for them (posted_starters in model/models/nfl.py).
  function newStarters(g) {
    return (g.drivers || []).map(function (d) {
      var x = typeof d === "string" && /^([A-Z]{2,3}) QB (.+?) expected to start, .*?(?:\(([+-]\d+(?:\.\d+)?) points\))?$/.exec(d); if (!x) return null;
      var home = x[1] === g.home.abbr, change = parseFloat(x[3]) || 0, other = home ? g.away : g.home, own = home ? g.home : g.away, m = numbers(g).margin;
      return { team: own, name: x[2], text: "We switched to " + x[2] + " at quarterback for " + own.abbr + ", because sportsbooks expect him to start. " +
        (Math.abs(change) < 0.1 ? "Our number barely changes" : "That moves our number " + fixed(Math.abs(change), 1) + " points toward " + (change > 0 ? own : other).abbr) + (num(m) ? (Math.abs(m) < 0.05 ? ", to even." : ", to " + (m > 0 ? g.home : g.away).abbr + " by " + fixed(Math.abs(m), 1) + ".") : ".") };
    }).filter(Boolean);
  }
  function gameTags(g) {
    var tags = [], n = numbers(g), inj = injuryBits(g), gap = disagreeGap(g);
    if (num(n.mwin) && Math.abs(n.mwin - 0.5) <= 0.06) tags.push(["close", "Close game"]);
    if (newStarters(g).length) tags.push(["star", "New starting QB"]);
    if (bigMove(g)) tags.push(["move", "Big line move"]);
    if (inj.stars) tags.push(["star", "Star questionable"]);
    else if (inj.q) tags.push(["star", "Questionable players"]);
    if (inj.out >= 3) tags.push(["injury", inj.out + " listed out"]);
    if (watchFlags(g).some(function (b) { return b.status === "open"; })) tags.push(["watch", "Price Watch"]);
    if (behindNews(g)) tags.push(["model", "Large unresolved gap"]);
    else if (num(gap) && Math.abs(gap) >= 0.06) tags.push(["model", "Russdex disagrees"]);
    if (roughWeather(g)) tags.push(["watch", "Bad weather"]);
    if (state.saved[gameKey(g)]) tags.push(["saved", "★ Watchlist"]);
    return tags;
  }
  var TAG_ORDER = ["Bad weather", "Large unresolved gap", "New starting QB", "Star questionable", "Big line move", "Russdex disagrees"];
  // The two that matter most for a closed row. Our number being behind the news always comes first.
  function tagsHtml(g) {
    var t = gameTags(g).filter(function (x) { return TAG_ORDER.indexOf(x[1]) >= 0; }).sort(function (x, y) { return TAG_ORDER.indexOf(x[1]) - TAG_ORDER.indexOf(y[1]); }).slice(0, 2);
    return t.length ? '<div class="gtags">' + t.map(function (x) { return '<span class="gtag ' + x[0] + '">' + esc(x[1]) + "</span>"; }).join("") + "</div>" : "";
  }


  function tugBar(g, compact) {
    var n = numbers(g);
    if (!num(n.mwin)) return "";
    var home = Math.max(0, Math.min(1, n.mwin)) * 100, model = num(n.win) ? Math.max(0, Math.min(1, n.win)) * 100 : null;
    return '<div class="tug' + (compact ? " compact" : "") + '">' +
      '<div class="tug-labels"><span><b>' + esc(g.away.abbr) + "</b> " + pct(1 - n.mwin, 0) + "</span><span>market win chance</span><span>" + pct(n.mwin, 0) + " <b>" + esc(g.home.abbr) + "</b></span></div>" +
      '<div class="tug-track" role="img" aria-label="' + esc(g.away.abbr + " " + pct(1 - n.mwin, 0) + ", " + g.home.abbr + " " + pct(n.mwin, 0) + " market win chance" + (model != null ? "; Russdex has " + g.home.abbr + " " + pct(n.win, 0) : "")) + '">' +
      '<span class="tug-away" style="width:' + (100 - home).toFixed(1) + '%"></span><span class="tug-home" style="width:' + home.toFixed(1) + '%"></span>' +
      (model != null ? '<span class="tug-model" style="left:' + model.toFixed(1) + '%" title="Russdex"></span>' : "") + "</div>" +
      (model != null ? '<div class="tug-key"><i></i> Russdex: ' + esc(g.home.abbr) + " " + pct(n.win, 0) + "</div>" : "") + "</div>";
  }

  function scoreHero(g,plain) {
    var p = g.proj || {}, n = numbers(g), d = g.sport === "nhl" || g.sport === "mlb" ? 1 : 1;
    if (!num(p.away_score) || !num(p.home_score)) return "";
    var total = "";
    if (!plain && num(n.total) && num(n.tline)) {
      var diff = n.total - n.tline, span = Math.max(Math.abs(diff), n.tline * 0.06, 1), pos = 50 + 40 * diff / span;
      total = '<div class="ou"><div class="ou-labels"><span>Line ' + lineFmt(n.tline) + "</span><span>Russdex " + fixed(n.total, 1) + "</span></div>" +
        '<div class="ou-track"><span class="ou-mid"></span><span class="ou-dot" style="left:' + Math.max(4, Math.min(96, pos)).toFixed(1) + '%"></span></div>' +
        '<small>' + (Math.abs(diff) < 0.05 ? "Russdex matches the total" : "Russdex total " + fixed(Math.abs(diff), 1) + " " + unitOf(g.sport) + " " + (diff > 0 ? "higher" : "lower")) + "</small></div>";
    }
    return '<div class="hero-score' + (Math.max(p.away_score, p.home_score) >= 99.95 ? " wide" : "") + '"><div class="hs-team">' + teamLink(g.sport, g.away.abbr, teamBadge(g.sport, g.away.abbr) + "<span>" + esc(g.away.abbr) + "</span>", "hs-link") + "<b>" + fixed(p.away_score, d) + "</b></div>" +
      '<span class="hs-separator" aria-hidden="true">–</span>' +
      '<div class="hs-mid"><small>Russdex margin</small><b class="margin-pill">' + esc(marginLabel(g, n.margin, 1)) + "</b></div>" +
      '<div class="hs-team right"><b>' + fixed(p.home_score, d) + "</b>" + teamLink(g.sport, g.home.abbr, "<span>" + esc(g.home.abbr) + "</span>" + teamBadge(g.sport, g.home.abbr), "hs-link") + "</div></div>" + total;
  }

  // Closed rows stay short: who's likelier to win, and at most two things to know. The rest is one tap away.
  function previewStrip(g) {
    if (!upcomingOnly(g)) return "";
    var saved = !!state.saved[gameKey(g)], n = numbers(g);
    var wins = [["Russdex", n.win], ["Books", n.mwin]].filter(function (x) { return num(x[1]); }).map(function (x) { return '<span class="' + (x[0] === "Russdex" ? "model-main" : "") + '">' + x[0] + " <b>" + esc(favChance(g, x[1])) + "</b></span>"; }).join("");
    if (gamesCompare(g) && !tagsHtml(g)) return "";
    return '<div class="preview slim" style="--sport:' + sportStyle(g.sport)[1] + '"><div class="slim-text">' + (wins && !gamesCompare(g) ? '<p class="slim-win">' + wins + "</p>" : "") + tagsHtml(g) + "</div>" +
      (gamesCompare(g) ? "" : '<button type="button" class="pin" data-act="save" data-id="' + esc(gameKey(g)) + '" aria-pressed="' + saved + '" aria-label="' + (saved ? "Remove from watchlist: " : "Add to watchlist: ") + esc(matchupName(g)) + '">' + (saved ? "★" : "☆") + "</button>") + "</div>";
  }

  // ----- Quantile math: piecewise-linear interpolation of the published simulated quantiles -----
  function qPoints(q) {
    if (!q) return null;
    var pts = [["q05", 0.05], ["q25", 0.25], ["q50", 0.5], ["q75", 0.75], ["q95", 0.95]].filter(function (x) { return num(q[x[0]]); }).map(function (x) { return [q[x[0]], x[1]]; });
    if (pts.length < 3) return null;
    for (var i = 1; i < pts.length; i++) if (pts[i][0] < pts[i - 1][0]) return null;
    return pts;
  }
  // P(X <= x), extended past the 5th/95th percentile with the nearest segment slope.
  function cdfAt(pts, x) {
    var n = pts.length;
    function seg(i) { var a = pts[i], b = pts[i + 1]; return b[0] === a[0] ? 0 : (b[1] - a[1]) / (b[0] - a[0]); }
    if (x <= pts[0][0]) return Math.max(0.005, pts[0][1] - (pts[0][0] - x) * seg(0));
    if (x >= pts[n - 1][0]) return Math.min(0.995, pts[n - 1][1] + (x - pts[n - 1][0]) * seg(n - 2));
    for (var i = 0; i < n - 1; i++) if (x >= pts[i][0] && x <= pts[i + 1][0]) return pts[i][1] + (x - pts[i][0]) * seg(i);
    return null;
  }
  function fairAmerican(p) {
    if (!num(p) || p <= 0.005 || p >= 0.995) return "—";
    return american(p >= 0.5 ? -Math.round(100 * p / (1 - p)) : Math.round(100 * (1 - p) / p));
  }

  function distChart(g, kind, marker, markerLabel, shift) {
    var u = g.uncertainty || {}, q = kind === "margin" ? u.margin_home : u.total, pts = qPoints(q);
    if (!pts) return "";
    shift = num(shift) ? shift : 0;
    pts = pts.map(function (p) { return [p[0] + shift, p[1]]; });
    var lo = pts[0][0] - (pts[1][0] - pts[0][0]) * 0.6, hi = pts[pts.length - 1][0] + (pts[pts.length - 1][0] - pts[pts.length - 2][0]) * 0.6;
    if (num(marker)) { lo = Math.min(lo, marker - (hi - lo) * 0.05); hi = Math.max(hi, marker + (hi - lo) * 0.05); }
    var W = 320, H = 120, L = 8, R = 312, TOP = 14, BASE = 98, N = 64, dens = [], maxD = 0;
    for (var i = 0; i <= N; i++) {
      var x = lo + (hi - lo) * i / N, e = (hi - lo) / N;
      var dd = Math.max(0, cdfAt(pts, x + e) - cdfAt(pts, x - e));
      dens.push([x, dd]); if (dd > maxD) maxD = dd;
    }
    var X = function (v) { return L + (R - L) * (v - lo) / (hi - lo); };
    var Y = function (dv) { return BASE - (BASE - TOP) * (maxD ? dv / maxD : 0); };
    var path = dens.map(function (p, i) { return (i ? "L" : "M") + X(p[0]).toFixed(1) + " " + Y(p[1]).toFixed(1); }).join(" ");
    var area = "";
    if (num(marker)) {
      // Shade the side the marker splits: for margin, home covers when margin_home > -home line.
      var right = dens.filter(function (p) { return kind === "margin" ? p[0] > marker : p[0] > marker; });
      if (right.length) area = '<path class="dist-area" d="M' + X(Math.max(marker, lo)).toFixed(1) + " " + BASE + " " + right.map(function (p) { return "L" + X(p[0]).toFixed(1) + " " + Y(p[1]).toFixed(1); }).join(" ") + " L" + X(right[right.length - 1][0]).toFixed(1) + " " + BASE + ' Z"/>';
    }
    var ticks = kind === "margin" ? [pts[0][0], pts[Math.floor(pts.length / 2)][0], pts[pts.length - 1][0]] : [pts[0][0], pts[Math.floor(pts.length / 2)][0], pts[pts.length - 1][0]];
    var fmt = function (v) { return kind === "margin" ? marginLabel(g, v, 0) : lineFmt(Math.round(v)); };
    var mk = num(marker) ? '<line class="dist-marker" x1="' + X(marker).toFixed(1) + '" x2="' + X(marker).toFixed(1) + '" y1="' + (TOP - 6) + '" y2="' + BASE + '"/><text class="dist-mlabel" x="' + Math.max(40, Math.min(280, X(marker))).toFixed(1) + '" y="9" text-anchor="middle">' + esc(markerLabel || "") + "</text>" : "";
    return '<svg class="dist-plot" viewBox="0 0 ' + W + " " + H + '" role="img" aria-label="' + esc((kind === "margin" ? "Simulated margin" : "Simulated total") + " distribution" + (markerLabel ? ", " + markerLabel : "")) + '">' + area +
      '<path class="dist-line" d="' + path + '"/><line class="dist-base" x1="' + L + '" x2="' + R + '" y1="' + BASE + '" y2="' + BASE + '"/>' + mk +
      ticks.map(function (t) { return '<text class="dist-tick" x="' + X(t).toFixed(1) + '" y="' + (H - 6) + '" text-anchor="middle">' + esc(fmt(t)) + "</text>"; }).join("") + "</svg>";
  }

  function ufcTaleOfTape(g) {
    var a = g.away || {}, h = g.home || {}, sa = a.stats || {}, sh = h.stats || {}, rows = [];
    function add(label, av, hv, at, ht, better) {
      if (at == null && ht == null) return;
      rows.push({ label: label, av: av, hv: hv, at: at || "—", ht: ht || "—", better: better || "high" });
    }
    add("Record", recordWins(a.record), recordWins(h.record), a.record || null, h.record || null, "high");
    if (a.age || h.age) add("Age", a.age, h.age, a.age ? String(a.age) : null, h.age ? String(h.age) : null, "none");
    if (a.height || h.height) add("Height", null, null, a.height || null, h.height || null, "none");
    if (a.reach || h.reach) {
      var ra = parseFloat(String(a.reach || "")), rh = parseFloat(String(h.reach || ""));
      add("Reach", isFinite(ra) ? ra : null, isFinite(rh) ? rh : null, a.reach || null, h.reach || null, "high");
    }
    if (a.stance || h.stance) add("Stance", null, null, a.stance || null, h.stance || null, "none");
    if (num(sa.strikeLPM) || num(sh.strikeLPM)) add("Sig. strikes / min", sa.strikeLPM, sh.strikeLPM, num(sa.strikeLPM) ? fixed(sa.strikeLPM, 2) : null, num(sh.strikeLPM) ? fixed(sh.strikeLPM, 2) : null, "high");
    if (num(sa.strikeAccuracy) || num(sh.strikeAccuracy)) add("Strike accuracy", sa.strikeAccuracy, sh.strikeAccuracy, num(sa.strikeAccuracy) ? fixed(sa.strikeAccuracy, 1) + "%" : null, num(sh.strikeAccuracy) ? fixed(sh.strikeAccuracy, 1) + "%" : null, "high");
    if (num(sa.takedownAccuracy) || num(sh.takedownAccuracy)) add("Takedown accuracy", sa.takedownAccuracy, sh.takedownAccuracy, num(sa.takedownAccuracy) ? fixed(sa.takedownAccuracy, 1) + "%" : null, num(sh.takedownAccuracy) ? fixed(sh.takedownAccuracy, 1) + "%" : null, "high");
    if (num(sa.takedownAvg) || num(sh.takedownAvg)) add("Takedowns / 15m", sa.takedownAvg, sh.takedownAvg, num(sa.takedownAvg) ? fixed(sa.takedownAvg, 2) : null, num(sh.takedownAvg) ? fixed(sh.takedownAvg, 2) : null, "high");
    var koA = num(sa.koPercentage) || num(sa.tkoPercentage) ? (sa.koPercentage || 0) + (sa.tkoPercentage || 0) : null;
    var koH = num(sh.koPercentage) || num(sh.tkoPercentage) ? (sh.koPercentage || 0) + (sh.tkoPercentage || 0) : null;
    if (koA != null || koH != null) add("KO / TKO win %", koA, koH, koA != null ? fixed(koA, 0) + "%" : null, koH != null ? fixed(koH, 0) + "%" : null, "high");
    if (!rows.length) return "";
    var body = rows.map(function (r) {
      var adv = "", cls = "even";
      if (r.better !== "none" && num(r.av) && num(r.hv) && Math.abs(r.hv - r.av) > 1e-9) {
        adv = (r.hv > r.av ? h.abbr : a.abbr) + " edge"; cls = "edge";
      }
      var max = Math.max(Math.abs(num(r.av) ? r.av : 0), Math.abs(num(r.hv) ? r.hv : 0)) || 1;
      var wa = num(r.av) ? Math.max(6, 100 * Math.abs(r.av) / max) : 0, wh = num(r.hv) ? Math.max(6, 100 * Math.abs(r.hv) / max) : 0;
      return '<div class="h2h-row"><div class="h2h-val away"><b>' + esc(r.at) + '</b><span class="h2h-track"><i class="h2h-bar away" style="width:' + wa.toFixed(0) + '%"></i></span></div>' +
        '<div class="h2h-mid"><span>' + esc(r.label) + "</span>" + (adv ? '<small class="h2h-adv ' + cls + '">' + esc(adv) + "</small>" : "") + "</div>" +
        '<div class="h2h-val home"><b>' + esc(r.ht) + '</b><span class="h2h-track"><i class="h2h-bar home" style="width:' + wh.toFixed(0) + '%"></i></span></div></div>';
    }).join("");
    return '<section class="analysis-card h2h ufc-tape"><div class="analysis-heading"><h3>Tale of the tape</h3><span class="muted small">' + esc((g.ufc || {}).weight_class || "UFC") + "</span></div>" +
      '<div class="h2h-head"><span>' + teamLink("ufc", a.abbr, fighterAvatar(a, false) + " <b>" + esc(a.name || a.abbr) + "</b>", "inline-team", true) + "</span><span>" + teamLink("ufc", h.abbr, "<b>" + esc(h.name || h.abbr) + "</b> " + fighterAvatar(h, false), "inline-team", true) + "</span></div>" +
      body + '<p class="muted small">Fighter physicals and career striking/grappling rates from ESPN MMA.</p></section>';
  }
  function ufcWhatIf(g) {
    var id = gameKey(g), n = numbers(g);
    if (!num(n.win)) return "";
    var st = state.whatif[id] || (state.whatif[id] = { ufcProb: Math.round(n.win * 100) });
    var pHome = num(st.ufcProb) ? Math.max(10, Math.min(90, st.ufcProb)) / 100 : n.win;
    var pAway = 1 - pHome;
    return '<section class="analysis-card whatif"><div class="analysis-heading"><h3>What-if win probability</h3><span class="muted small">Fair moneyline explorer</span></div>' +
      '<label class="wf-label" for="wufc-' + esc(id) + '">' + esc(g.home.name || g.home.abbr) + ' win chance: <b>' + pct(pHome, 0) + '</b></label>' +
      '<input id="wufc-' + esc(id) + '" class="wf-range" type="range" min="10" max="90" step="1" value="' + Math.round(pHome * 100) + '" data-act="wf-ufc" data-id="' + esc(id) + '">' +
      '<div class="wf-out" id="wufo-' + esc(id) + '">' + ufcWhatIfOut(g, pHome) + '</div>' +
      '<p class="muted small">Slide to test your own win probability estimate and see the equivalent no-vig fair moneylines.</p></section>';
  }
  function ufcWhatIfOut(g, pHome) {
    var pAway = 1 - pHome;
    return '<div class="wf-grid"><div><span>' + esc(g.away.name || g.away.abbr) + '</span><b>' + pct(pAway, 0) + '</b><small>fair ' + fairAmerican(pAway) + '</small></div>' +
      '<div><span>' + esc(g.home.name || g.home.abbr) + '</span><b>' + pct(pHome, 0) + '</b><small>fair ' + fairAmerican(pHome) + '</small></div></div>';
  }
  function whatIf(g) {
    if (isUfc(g.sport)) return ufcWhatIf(g);
    var id = gameKey(g), n = numbers(g), u = g.uncertainty || {};
    var mp = qPoints(u.margin_home), tp = qPoints(u.total);
    if (!mp && !tp) return "";
    var st = state.whatif[id] || (state.whatif[id] = { line: null, shift: 0, total: null });
    var step = g.sport === "nhl" || g.sport === "mlb" ? 0.5 : 0.5;
    var line = num(st.line) ? st.line : num(n.line) ? n.line : 0;
    var total = num(st.total) ? st.total : num(n.tline) ? n.tline : null;
    var out = '<section class="analysis-card whatif"><div class="analysis-heading"><h3>What-if explorer</h3><span class="muted small">Uses this game\'s simulated range</span></div>';
    if (mp && num(n.line)) {
      var span = Math.max(6, Math.ceil((mp[mp.length - 1][0] - mp[0][0]) / 6));
      out += '<label class="wf-label" for="wl-' + esc(id) + '">Home spread to test: <b>' + esc(g.home.abbr) + " " + spreadFmt(line) + "</b></label>" +
        '<input id="wl-' + esc(id) + '" class="wf-range" type="range" min="' + (n.line - span) + '" max="' + (n.line + span) + '" step="' + step + '" value="' + line + '" data-act="wf-line" data-id="' + esc(id) + '">' +
        '<label class="wf-label" for="ws-' + esc(id) + '">If ' + esc(g.home.abbr) + ' plays better or worse than projected: <b>' + (st.shift > 0 ? "+" : "") + fixed(st.shift, 1) + "</b></label>" +
        '<input id="ws-' + esc(id) + '" class="wf-range" type="range" min="-10" max="10" step="0.5" value="' + st.shift + '" data-act="wf-shift" data-id="' + esc(id) + '">' +
        '<div class="wf-out" id="wo-' + esc(id) + '">' + whatIfOut(g) + "</div>";
    }
    if (tp && num(total)) {
      out += '<label class="wf-label" for="wt-' + esc(id) + '">Total to test: <b>' + lineFmt(total) + "</b></label>" +
        '<input id="wt-' + esc(id) + '" class="wf-range" type="range" min="' + (n.tline - 12) + '" max="' + (n.tline + 12) + '" step="0.5" value="' + total + '" data-act="wf-total" data-id="' + esc(id) + '">' +
        '<div class="wf-out" id="wto-' + esc(id) + '">' + whatIfTotalOut(g) + "</div>";
    }
    return out + '<p class="muted small">Probabilities are read from the published 5th to 95th percentile range, so treat them as approximate. They are not a betting recommendation.</p></section>';
  }
  function whatIfOut(g) {
    var id = gameKey(g), n = numbers(g), st = state.whatif[id] || {}, pts = qPoints((g.uncertainty || {}).margin_home);
    if (!pts || !num(n.line)) return "";
    var line = num(st.line) ? st.line : n.line, shift = num(st.shift) ? st.shift : 0;
    var shifted = pts.map(function (p) { return [p[0] + shift, p[1]]; });
    var homeCover = 1 - cdfAt(shifted, -line);
    return '<div class="wf-grid"><div><span>' + esc(g.home.abbr) + " " + spreadFmt(line) + ' covers</span><b>' + pct(homeCover, 0) + "</b><small>fair " + fairAmerican(homeCover) + "</small></div>" +
      '<div><span>' + esc(g.away.abbr) + " " + spreadFmt(-line) + ' covers</span><b>' + pct(1 - homeCover, 0) + "</b><small>fair " + fairAmerican(1 - homeCover) + "</small></div></div>" +
      distChart(g, "margin", -line, "Line: " + g.home.abbr + " " + spreadFmt(line), shift) +
      '<p class="muted small">Shaded area: simulated outcomes where ' + esc(g.home.abbr) + " covers.</p>";
  }
  function whatIfTotalOut(g) {
    var id = gameKey(g), n = numbers(g), st = state.whatif[id] || {}, pts = qPoints((g.uncertainty || {}).total);
    if (!pts || !num(n.tline)) return "";
    var total = num(st.total) ? st.total : n.tline, over = 1 - cdfAt(pts, total);
    return '<div class="wf-grid"><div><span>Over ' + lineFmt(total) + "</span><b>" + pct(over, 0) + "</b><small>fair " + fairAmerican(over) + "</small></div>" +
      '<div><span>Under ' + lineFmt(total) + "</span><b>" + pct(1 - over, 0) + "</b><small>fair " + fairAmerican(1 - over) + "</small></div></div>" +
      distChart(g, "total", total, "Line " + lineFmt(total), 0) + '<p class="muted small">Shaded area: simulated outcomes that go over.</p>';
  }

  function shopGrid(g) {
    var blocks = (g.markets || []).map(function (m) {
      var rows = (m.books || []).filter(function (b) { return b && b.a && b.b && num(b.a.price) && num(b.b.price); });
      if (!rows.length) return "";
      var L = m.side_labels || {};
      function score(b, k) { var x = b[k], ln = num(x.line) ? (m.market === "total" && k === "a" ? -x.line : x.line) : 0; return [ln, americanToDecimal(x.price) || 0]; }
      function isBest(b, k) {
        if (b.stale) return false;
        var s = score(b, k);
        return rows.every(function (o) { if (o.stale) return true; var t = score(o, k); return t[0] < s[0] || (t[0] === s[0] && t[1] <= s[1] + 1e-9); });
      }
      var title = m.market === "moneyline" ? "Moneyline" : m.market === "spread" ? "Spread" : "Total";
      return '<div class="shop-block"><h4>' + title + '</h4><div class="shop-scroll"><table class="shop-grid"><thead><tr><th>Book</th><th>' + (m.market === "total" ? "Over" : teamLink(g.sport, L.a, esc(L.a), "inline-team")) + "</th><th>" + (m.market === "total" ? "Under" : teamLink(g.sport, L.b, esc(L.b), "inline-team")) + "</th><th>Hold</th></tr></thead><tbody>" +
        rows.map(function (b) {
          var da = americanToDecimal(b.a.price), db = americanToDecimal(b.b.price), hold = da && db ? 1 / da + 1 / db - 1 : null;
          function c(k) { var x = b[k]; return '<td class="' + (isBest(b, k) ? "shop-best" : "") + '">' + (m.market === "moneyline" ? "" : m.market === "spread" ? spreadFmt(x.line) + " " : lineFmt(x.line) + " ") + american(x.price) + "</td>"; }
          return "<tr><th scope=\"row\">" + esc(b.book) + (b.stale ? ' <span class="warn-text">old</span>' : "") + "</th>" + c("a") + c("b") + "<td>" + (num(hold) ? pct(hold, 1) : "—") + "</td></tr>";
        }).join("") + "</tbody></table></div></div>";
    }).join("");
    return blocks ? '<section class="analysis-card line-shop"><div class="analysis-heading"><h3>Line shopper</h3><span class="muted small">Best price in green</span></div><div class="shop-blocks">' + blocks + '</div><p class="muted small">Hold is the book\'s built-in margin on both sides. Prices are from the last update.</p></section>' : "";
  }

  function contextPills(g) {
    var items = [];
    (g.drivers || []).forEach(function (d) {
      if (typeof d !== "string") return;
      var m = /\(([-\d.]+)pts\)/.exec(d);
      items.push(contextPill(g, d));
    });
    (g.context_chips || []).filter(function (c) { return c.kind !== "injury" || !items.length; }).forEach(function (c) { var cp = chipPlayer(c); items.push('<span class="ctx-pill ' + esc(c.tone || "") + '">' + (cp && teamOnGame(g, cp.team) ? playerLink(g.sport, cp.team, cp.name, esc(c.text), "pill-link", true) : esc(c.text)) + "</span>"); });
    return items.length ? '<section class="analysis-card"><div class="analysis-heading"><h3>Injuries and context</h3></div><div class="ctx-pills">' + items.join("") + "</div></section>" : "";
  }

  // Prices, one market at a time: how the line moved, then who has the best number.
  function oddsTab(g, before) {
    var id = gameKey(g), kinds = (isUfc(g.sport) ? [["moneyline", "To win"], ["total", "Rounds"]] : isSoccer(g.sport) ? [["moneyline", "To win"], ["spread", "Spread"], ["total", "Total"]] : [["spread", "Spread"], ["total", "Total"], ["moneyline", "To win"]]).filter(function (k) { return k[0] === "moneyline" || (g.markets || []).some(function (m) { return m.market === k[0]; }); });
    var kind = (kinds.filter(function (k) { return k[0] === state.lineKind[id]; })[0] || kinds[0])[0], flags = before ? watchFlags(g) : [];
    return (kinds.length > 1 ? '<div class="seg odds-kinds" role="group" aria-label="Market">' + kinds.map(function (k) { return '<button type="button" data-act="line-kind" data-id="' + esc(id) + '" data-k="' + k[0] + '" aria-pressed="' + (k[0] === kind) + '">' + k[1] + "</button>"; }).join("") + "</div>" : "") +
      (flags.length ? '<div class="watch-flags">' + flags.map(function (b) { return '<span class="gtag watch">Price Watch: ' + esc(pickName(b)) + " " + american(b.price) + " · " + esc(b.book || "") + " · " + esc(b.status) + "</span>"; }).join("") + "</div>" : "") +
      '<div class="market-cards">' + marketCards(g, kind) + "</div>" + (before ? safely("Line movement", function () { return kind === "moneyline" ? liWhy(g, "moneyline", false) : intradayChart(g); }) : "") +
      (before ? foldIn("whatif:" + id, "Try your own line", safely("What-if", function () { return whatIf(g); })) : "");
  }
  // Said before anything else: the line ran past our number, so something is missing from ours.
  // Our college football total takes a little off for wind and rain (sky_delta in model/college.py). Say so when the forecast is rough.
  function roughWeather(g) {
    var w = (g.football_challenger || {}).weather || {}, wind = num(w.wind_speed_10m) ? w.wind_speed_10m : 0, gust = num(w.wind_gusts_10m) ? w.wind_gusts_10m : 0, dry = w.roof === "canopy";
    if (g.sport !== "ncaaf" || w.status !== "outdoor" || started(g) || isFinal(g)) return "";
    var snow = !dry && num(w.snowfall) && w.snowfall > 0.05, rain = !dry && !snow && num(w.precipitation) && w.precipitation >= 0.04;
    if (wind < 15 && gust < 35 && !snow && !rain) return "";
    return [wind >= 10 ? fixed(wind, 0) + " mph wind" : "", gust >= 25 ? "gusts to " + fixed(gust, 0) : "", snow ? "snow" : rain ? "rain" : ""].filter(Boolean).join(", ");
  }
  function headsUp(g) {
    var sky = roughWeather(g);
    var off = (g.football_inputs || {}).baseline_weather_delta;
    return (sky ? '<p class="heads-up"><b>Bad weather: ' + esc(sky) + ".</b> " + (num(off) && off <= -0.1 ? "We took " + fixed(-off, 1) + " points off our total for it. That's a small, careful adjustment, and books often move further." : "Our college total doesn't count weather for this game, so don't rely on it.") + "</p>" : "") + lineAhead(g);
  }
  function lineAhead(g) {
    var pulled=((g.proj||{}).line_pull||{});
    if ((num(pulled.margin)&&Math.abs(pulled.margin)>=.1)||(num(pulled.total)&&Math.abs(pulled.total)>=.1))
      return '<p class="heads-up"><b>Earlier market-adjusted snapshot.</b> The prior method moved toward the line without confirming why it changed. Awaiting the independent refresh.</p>';
    return behindNews(g)?'<p class="heads-up"><b>We may be missing something.</b> The line has moved '+lineFmt(Math.abs(moveOf(g).spread))+' points and our number is still closer to where it opened. See who’s out before you read this as an edge.</p>':"";
  }
  // Comparisons that don't feed the forecast go below the numbers that do.
  function marketResearch(g) {
    var research=g.market_follow_research, bits=[];
    if(research&&research.research_only===true) ["spread","total"].forEach(function(k){
      var m=(research.metrics||{})[k];
      if(!m||!num(m.independent)||!num(m.challenger)||!num(m.market_line))return;
      var f=k==="spread"?function(v){return spreadFmt(-v);}:function(v){return fixed(v,1);};
      bits.push('<p><b>'+ (k==="spread"?"Home spread":"Total") +'</b> · Russdex '+esc(f(m.independent))+' · Market '+esc(k==="spread"?spreadFmt(m.market_line):fixed(m.market_line,1))+' · Market-following test '+esc(f(m.challenger))+'</p>');
    });
    return (bits.length?foldIn("market-research:"+gameKey(g),"What following the line would say (not used)",bits.join("")+'<p class="muted small">Comparison only. The live forecast, probabilities and plays do not use these numbers. No cause is assumed.</p>'):"");
  }
  function foldIn(key, title, body) { return body ? '<details class="more game-fold"' + (state.open["m:" + key] ? " open" : "") + '><summary data-act="more" data-id="' + esc(key) + '">' + esc(title) + "</summary>" + body + "</details>" : ""; }
  function teamPageLinks(g) {
    return '<p class="team-links">' + [g.away, g.home].map(function (t) { return '<button type="button" class="text-link" data-act="team" data-k="' + g.sport + '" data-id="' + esc(t.abbr) + '">' + esc(nick(g.sport, t)) + " page</button>"; }).join("") + "</p>";
  }
  // Each side's strength against what the other side allows, by league rank (model/matchup.py). 1 is best.
  function versusBlock(g) {
    var m = g.matchup; if (!m || !num(m.of) || !m.of) return "";
    var third = function (r) { return !num(r) ? "" : r <= m.of / 3 ? "top" : r > m.of * 2 / 3 ? "low" : "mid"; }, rank = function (r) { return '<b class="vs-rank ' + third(r) + '">#' + r + "</b>"; };
    var verdict = function (t, o, d) { var gap = (d - o) / m.of; return gap >= .25 ? ["good", "Good spot for " + t.abbr] : gap <= -.25 ? ["bad", "Tough spot for " + t.abbr] : ["", "Even"]; };
    var card = function (t, other, rows) {
      return (rows || []).length ? '<section class="analysis-card vs-card"><div class="vs-head"><h3>' + esc(g.sport === "nhl" || isSoccer(g.sport) ? "When " + nick(g.sport, t) + " attack" : "When " + nick(g.sport, t) + " have the ball") + '</h3></div><div class="vs-cols"><span>' + esc(t.abbr) + " offense</span><span></span><span>" + esc(other.abbr) + " defense</span></div>" + rows.map(function (x) {
        var v = verdict(t, x[1], x[2]); return '<div class="vs-row">' + rank(x[1]) + "<span>" + esc(x[0]) + '<small class="' + v[0] + '">' + esc(v[1]) + "</small></span>" + rank(x[2]) + "</div>";
      }).join("") + "</section>" : "";
    };
    var more = (m.more || []).length ? foldIn("versus:" + gameKey(g), "More numbers", '<table class="data vs-more"><thead><tr><th></th><th>' + esc(g.away.abbr) + "</th><th>" + esc(g.home.abbr) + "</th></tr></thead><tbody>" + m.more.map(function (x) {
      var c = function (v, r) { return "<td>" + esc(v) + (num(r) ? '<small class="' + third(r) + '">#' + r + "</small>" : "") + "</td>"; }; return '<tr><th scope="row">' + esc(x[0]) + "</th>" + c(x[1], x[2]) + c(x[3], x[4]) + "</tr>";
    }).join("") + "</tbody></table>") : "";
    return '<p class="muted small vs-note">Ranks out of ' + m.of + ", 1 is best. " + esc(m.note || "") + "</p>" + card(g.away, g.home, m.away) + card(g.home, g.away, m.home) + more;
  }
  // Kept for games under way: the score against our number.
  function analyzer(g) { return scoreNow(g) ? '<section class="analyzer" aria-label="Live">' + safely("Live tracker", function () { return liveTracker(g, false); }) + "</section>" : ""; }

  // ----- Slate pulse -----
  function pulseBlock() {
    var list = slateUpcoming();
    if (!list.length) return "";
    var bySport = {};
    list.forEach(function (g) { bySport[g.sport] = (bySport[g.sport] || 0) + 1; });
    var disagree = list.filter(function (g) { return num(disagreeGap(g)) && !behindNews(g); }).sort(function (a, b) { return Math.abs(disagreeGap(b)) - Math.abs(disagreeGap(a)); }).slice(0, 3);
    var movers = list.map(function (g) { return { g: g, m: moveOf(g) }; }).filter(function (x) { return (num(x.m.spread) && x.m.spread !== 0) || (num(x.m.total) && x.m.total !== 0); })
      .sort(function (a, b) { var sa = Math.max(Math.abs(a.m.spread || 0), Math.abs(a.m.total || 0) * 0.8), sb = Math.max(Math.abs(b.m.spread || 0), Math.abs(b.m.total || 0) * 0.8); return sb - sa; }).slice(0, 3);
    var close = list.filter(function (g) { return num(numbers(g).mwin); }).sort(function (a, b) { return Math.abs(numbers(a).mwin - 0.5) - Math.abs(numbers(b).mwin - 0.5); })[0];
    var high = list.filter(function (g) { return num(numbers(g).tline) && (g.sport === "nba" || g.sport === "ncaab" || g.sport === "cbb"); }).sort(function (a, b) { return numbers(b).tline - numbers(a).tline; })[0]
      || list.filter(function (g) { return num((g.proj || {}).total); }).sort(function (a, b) { return (b.proj.total / (numbers(b).tline || b.proj.total)) - (a.proj.total / (numbers(a).tline || a.proj.total)); })[0];
    var W = state.data.price_watch || {}, openFlags = (W.latest || []).concat((W.early || {}).latest || [], (W.wind || {}).latest || []).filter(function (b) {
      return b && b.status === "open" && mine(b.book) && (state.sport === "all" || b.sport === state.sport) &&
        list.some(function (g) { return g.sport === b.sport && matchupName(g) === b.matchup && (!b.start_utc || etDay(b.start_utc) === etDay(g.start_utc)); });
    });
    var rec = state.sport === "all" ? W.all || {} : (W.by_sport || {})[state.sport] || {};
    function findFlag(b) { return list.concat(games()).filter(function (g) { return g.sport === b.sport && matchupName(g) === b.matchup; })[0]; }
    var html = '<section class="pulse" aria-label="Slate pulse"><div class="pulse-head"><div><p class="eyebrow">Slate pulse</p><h2>Today\'s storylines</h2></div><div class="pulse-counts">' +
      '<span class="pc-total"><b>' + list.length + "</b> games</span>" + sportList().filter(function (s) { return bySport[s]; }).map(function (s) { return '<span class="sport-tag" style="--sport:' + sportStyle(s)[1] + '">' + esc(sportStyle(s)[0]) + " " + bySport[s] + "</span>"; }).join("") + "</div></div>";
    html += '<div class="pulse-grid">';
    html += '<div class="pulse-card"><h3>Where Russdex disagrees most</h3><p class="muted small">Raw Russdex vs. market win chance. A gap is not a proven edge.</p>' + (disagree.length ? '<ul class="pulse-list">' + disagree.map(function (g) {
      var gap = disagreeGap(g), side = gap > 0 ? g.home : g.away, n = numbers(g);
      return "<li>" + jumpBtn(g, "pulse-item", sportTag(g.sport, g) + '<span class="pi-main"><b>' + matchupLinks(g) + "</b><small>Russdex " + esc(side.abbr) + " " + pct(gap > 0 ? n.win : 1 - n.win, 0) + " · market " + pct(gap > 0 ? n.mwin : 1 - n.mwin, 0) + '</small></span><b class="pi-num">' + fixed(Math.abs(gap) * 100, 1) + "<small>pts</small></b>") + "</li>";
    }).join("") + "</ul>" : '<p class="muted small">No win chances to compare yet.</p>') + "</div>";
    var moversEarly = movers.some(function (x) {
      var useSpread = Math.abs(x.m.spread || 0) >= Math.abs(x.m.total || 0) * 0.8;
      var ex = liExplanation(x.g, useSpread ? "spread" : "total");
      return !!(ex && ex.early_timing);
    });
    html += '<div class="pulse-card"><h3>Biggest line movers</h3><p class="muted small">Opening line to the current line. Possible reasons, not proven causes.</p>' + (movers.length ? '<ul class="pulse-list">' + movers.map(function (x) {
      var g = x.g, mv = g.movement || {}, n = numbers(g), useSpread = Math.abs(x.m.spread || 0) >= Math.abs(x.m.total || 0) * 0.8;
      var d = useSpread ? x.m.spread : x.m.total;
      var txt = useSpread ? favLine(g, mv.spread_open) + " → " + favLine(g, n.line) : "Total " + lineFmt(mv.total_open) + " → " + lineFmt(n.tline);
      return "<li>" + jumpBtn(g, "pulse-item", sportTag(g.sport, g) + '<span class="pi-main"><b>' + matchupLinks(g) + "</b><small>" + esc(txt) + '</small></span><b class="pi-num">' + (d > 0 ? "▲" : "▼") + " " + lineFmt(Math.abs(d)) + "</b>") + '<p class="li-pulse">' + esc(liShort(g, useSpread ? "spread" : "total")) + "</p></li>";
    }).join("") + "</ul>" + (moversEarly ? '<p class="muted small li-caveat">Some reports predate saved line history (opening time unknown).</p>' : "") : '<p class="muted small">No lines have moved since they opened.</p>') + "</div>";
    html += '<div class="pulse-card watch"><h3>Price Watch</h3><div class="pw-kpis"><div><b>' + openFlags.length + "</b><span>shown open flags</span></div><div><b>" + (num(rec.w) ? rec.w : 0) + "-" + (num(rec.l) ? rec.l : 0) + (rec.p ? "-" + rec.p : "") + "</b><span>graded record (all books)</span></div><div><b>" + (num(rec.roi) ? signedPct(rec.roi, 1) : "—") + "</b><span>return</span></div></div>" +
      (openFlags.length ? '<ul class="pulse-list">' + openFlags.slice(0, 3).map(function (b) {
        var g = findFlag(b), inner = sportTag(b.sport, g) + '<span class="pi-main"><b>' + (g ? matchupLinks(g) : esc(b.matchup)) + "</b><small>" + esc(pickName(b)) + " " + american(b.price) + " · " + esc(b.book || "") + "</small></span>";
        return "<li>" + (g ? jumpBtn(g, "pulse-item", inner) : '<span class="pulse-item">' + inner + "</span>") + "</li>";
      }).join("") + "</ul>" : '<p class="muted small">No open Price Watch flags for this selection.</p>') + '<p class="muted small">Tracked results only; a small sample is not proof.</p></div>';
    html += '<div class="pulse-card"><h3>Quick reads</h3><ul class="pulse-list">' +
      (close ? "<li>" + jumpBtn(close, "pulse-item", '<span class="pi-ico">⚖️</span><span class="pi-main"><b>Closest game</b><small>' + matchupLinks(close) + " · " + esc(favChance(close, numbers(close).mwin)) + "</small></span>") + "</li>" : "") +
      (high ? "<li>" + jumpBtn(high, "pulse-item", '<span class="pi-ico">🔥</span><span class="pi-main"><b>Highest total</b><small>' + matchupLinks(high) + " · line " + lineFmt(numbers(high).tline) + (num((high.proj || {}).total) ? " · Russdex " + fixed(high.proj.total, 1) : "") + "</small></span>") + "</li>" : "") +
      "</ul></div>";
    return html + "</div></section>";
  }


  // ---------- Site upgrades: watchlist strip, best lines, intraday chart, matchup breakdown, live tracker ----------
  // Every number below comes from the published snapshot, the published price history, the published team files,
  // or the live score/odds pulls already wired above. Missing fields hide their row.

  function etClock(t) {
    var ms = typeof t === "number" ? t : Date.parse(t);
    if (!isFinite(ms)) return "";
    try { return new Intl.DateTimeFormat("en-US", { timeZone: "America/New_York", hour: "numeric", minute: "2-digit" }).format(new Date(ms)); } catch (e) { return ""; }
  }
  function historyStamp(t) { return /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?$/.test(String(t)) ? t + "Z" : t; }
  function dayShift(day, n) {
    var d = new Date(day + "T12:00:00Z");
    if (isNaN(d.getTime())) return "";
    d.setUTCDate(d.getUTCDate() + n);
    return d.toISOString().slice(0, 10);
  }
  function allKnownGames() {
    var seen = {}, out = [];
    games().concat(lateGames(), (state.data && state.data.recent) || []).forEach(function (g) {
      if (!g || !g.away || !g.home) return;
      var k = gameKey(g);
      if (seen[k]) return;
      seen[k] = 1; out.push(g);
    });
    return out;
  }
  function findKnown(id) { return allKnownGames().filter(function (g) { return gameKey(g) === id; })[0] || null; }

  async function loadPrices() {
    if (!state.automationUrl || !state.data) return;
    var days = {};
    games().concat(lateGames()).forEach(function (g) { var d = etDay(g.start_utc); if (d) { days[d] = 1; days[dayShift(d, -1)] = 1; } });
    var changed = false;
    await Promise.all(Object.keys(days).filter(Boolean).map(async function (day) {
      var had = state.priceDays[day];
      if (had && Date.now() - had.at < 4 * 60000) return;
      try {
        var x = await getJSON(state.automationUrl.replace("dashboard.json", "prices/" + day + ".json"));
        if (x && typeof x === "object" && !Array.isArray(x)) { state.priceDays[day] = { at: Date.now(), data: x }; changed = true; }
      } catch (e) { state.priceDays[day] = had || { at: Date.now(), data: null }; }
    }));
    if (changed && state.data && state.view === "slate") { if (editingField()) state.pendingLiveRender = true; else render(); }
  }

  function publishedHistory(g) {
    var key = gameKey(g), out = [];
    Object.keys(state.priceDays).forEach(function (day) {
      var data = state.priceDays[day] && state.priceDays[day].data, row = data && data[key];
      if (row && Array.isArray(row.history)) out = out.concat(row.history);
    });
    return out;
  }

  // Series of consensus lines: opening line (no timestamp is published for it), saved snapshots, current line, and this browser's newer odds pull.
  function lineSeries(g, kind) {
    var mv = g.movement || {}, n = numbers(g), pts = [], seen = {};
    function add(t, v, src) {
      var ms = Date.parse(t);
      if (!isFinite(ms) || !num(v)) return;
      var k = Math.round(ms / 1000);
      if (seen[k]) return;
      seen[k] = 1;
      pts.push({ t: ms, v: v, src: src });
    }
    var pub = publishedHistory(g);
    pub.forEach(function (h) { var f = h && h.fair && h.fair[kind]; if (f) add(h.t, f.line, "saved"); });
    if (!pub.length) (g.line_history || []).forEach(function (h) { add(historyStamp(h.t), h[kind], "saved"); });
    (state.sessionLines[gameKey(g)] || []).forEach(function (h) { add(h.t, h[kind], "live"); });
    pts.sort(function (a, b) { return a.t - b.t; });
    var now = kind === "spread" ? (num(n.line) ? n.line : mv.spread_now) : (num(n.tline) ? n.tline : mv.total_now);
    var nowAt = num(g.pricedAt) ? g.pricedAt : Date.parse(g.snapshot_captured_at || (state.data.meta || {}).generated_at_et);
    if (num(now)) {
      if (!pts.length || pts[pts.length - 1].v !== now || (isFinite(nowAt) && nowAt - pts[pts.length - 1].t > 60000)) {
        var t = isFinite(nowAt) ? nowAt : Date.now();
        if (pts.length && t <= pts[pts.length - 1].t) t = pts[pts.length - 1].t + 1000;
        pts.push({ t: t, v: now, src: num(g.pricedAt) ? "live" : "now" });
      }
    }
    var open = kind === "spread" ? mv.spread_open : mv.total_open;
    return { open: num(open) ? open : null, pts: pts, snapshots: pts.filter(function (p) { return p.src === "saved"; }).length };
  }

  function lineText(g, kind, v) {
    if (!num(v)) return "—";
    return kind === "spread" ? favLine(g, v) : lineFmt(v);
  }

  // ---------- Line movement insights ----------
  function liGame(g) {
    var data = state.lineInsights, all = data && data.games;
    return all && g ? all[gameKey(g)] || null : null;
  }
  function liExplanation(g, kind) {
    var x = liGame(g);
    return x && x.explanations ? x.explanations[kind] || null : null;
  }
  function liMinMove(sport, kind) {
    if (kind === "moneyline") return 3;
    if (sport === "nhl" || sport === "mlb" || sport === "soccer") return 0.5;
    if (sport === "nba" || sport === "ncaab") return kind === "spread" ? 1 : 1.5;
    if (sport === "ncaaf") return 1.5;
    return 1;
  }
  function liShort(g, kind) {
    var e = liExplanation(g, kind);
    if (!e || !e.moved) return "No clear reason was found in the available data.";
    if (e.reasons && e.reasons.length) return e.reasons[0].text;
    if (e.minor_only) return "No clear cause found for a move this size; only minor injuries matched.";
    return "No clear reason was found in the available data.";
  }
  function liMore(id, label, body) {
    return '<details class="li-more"' + (state.open["m:" + id] ? " open" : "") + '><summary data-act="more" data-id="' + esc(id) + '">' + esc(label) + '</summary><div class="li-more-body">' + body + "</div></details>";
  }
  function liList(items) {
    return items.length ? "<ul>" + items.map(function (x) { return "<li>" + esc(typeof x === "string" ? x : x.text) + "</li>"; }).join("") + "</ul>" : "";
  }
  function liWhy(g, kind, chartMoved) {
    var e = liExplanation(g, kind), id = gameKey(g);
    if (!e) {
      if (!chartMoved) return "";
      var mv = g.movement || {}, n = numbers(g);
      var a = kind === "spread" ? mv.spread_open : kind === "total" ? mv.total_open : null;
      var b = kind === "spread" ? n.line : kind === "total" ? n.tline : null;
      if (num(a) && num(b) && Math.abs(b - a) + 1e-9 < liMinMove(g.sport, kind)) return "";
      return '<div class="li-why"><h4>Why this line may have moved</h4><p>No clear reason was found in the available data.</p></div>';
    }
    var n2 = numbers(g), current = kind === "spread" ? n2.line : kind === "total" ? n2.tline : null;
    var newer = !started(g) && num(current) && num(e.to) && Math.abs(current - e.to) > 0.001;
    if (!e.moved) return "";
    var reasons = e.reasons || [], notes = (e.market_notes || []).concat(e.context || []);
    var html = '<div class="li-why"><h4>Why this line may have moved</h4><p>' + esc(e.summary) + "</p>";
    if (!reasons.length && e.summary.indexOf("No clear") < 0) html += "<p>No clear reason was found in the available data.</p>";
    if (reasons.length) html += '<p class="li-label">Possible reasons, not proven causes:</p>' + liList(reasons);
    if (e.early_timing) html += '<p class="muted small li-caveat">Some reports predate saved line history (opening time unknown).</p>';
    if (notes.length) html += liMore("li-why:" + id + ":" + kind, "How the books moved and other context", liList(notes));
    if (newer) html += '<p class="muted small">The line has changed since this explanation was published. The next update will recheck it.</p>';
    return html + "</div>";
  }
  function liMoveRange(g, kind, e) {
    if (e && e.move_text) return e.move_text;
    if (e && num(e.from) && num(e.to)) {
      if (kind === "spread") return favLine(g, e.from) + " → " + favLine(g, e.to);
      if (kind === "total") return lineFmt(e.from) + " → " + lineFmt(e.to);
      return fixed(e.from, 1) + "% → " + fixed(e.to, 1) + "%";
    }
    return "";
  }
  function liTierNum(f) {
    if (num(f && f.tier) && f.tier >= 1 && f.tier <= 5) return Math.round(f.tier);
    var lvl = String((f && f.level) || "").toLowerCase();
    return lvl === "higher" ? 4 : lvl === "moderate" ? 3 : 2;
  }
  function liRankMetric(f) { return num(f && f.norm_move) ? f.norm_move : (num(f && f.score) ? f.score / 25 : 0); }
  function liLeanLogo(g, t) {
    if (!t) return "";
    if (isUfc(g.sport)) return matchLogo(g, t, "li-lean-logo");
    var sport = g.sport, a = String(t.abbr || t.name || "?");
    var own = state.images[slug(sport) + "-" + slug(a)];
    var urls = [];
    function add(u) { if (u && urls.indexOf(u) < 0 && !mediaFailed[u]) urls.push(u); }
    if (own) add("./" + encodeURI(own));
    var direct = safeLogo(t.logo), known = safeLogo(logoURL(sport, t.abbr));
    var primary = isSoccer(sport) ? (direct || known) : (known || direct);
    [primary, direct, known].forEach(function (u) {
      if (!u) return;
      var m = /^https:\/\/a\.espncdn\.com(\/i\/teamlogos\/[^?#]+)$/i.exec(u);
      if (m) add("https://a.espncdn.com/combiner/i?img=" + m[1] + "&w=96&h=96");
      add(u);
    });
    if (!primary && !isSoccer(sport) && t.team_id && /^\d+$/.test(String(t.team_id))) {
      var league = COLLEGE[sport] ? "ncaa" : sport;
      if (/^[a-z]+$/.test(String(league))) add("https://a.espncdn.com/i/teamlogos/" + league + "/500/" + t.team_id + ".png");
    }
    var fallback = '<span class="team-badge" aria-hidden="true" style="' + badgeStyle(sport, mediaTeam(sport, a)) + '">' + esc(a.slice(0, 4)) + '</span>';
    var img = urls.length ? '<img class="own-img" src="' + esc(urls[0]) + '" data-li-logo="' + esc(JSON.stringify(urls.slice(1))) + '" alt="" loading="eager" decoding="async" referrerpolicy="no-referrer">' : "";
    return '<span class="match-logo li-lean-logo" aria-hidden="true"><span class="media-icon team-media" aria-hidden="true">' + fallback + img + '</span></span>';
  }
  function liLeanBox(g, f, k) {
    var ln = f && f.lean;
    if (!ln && f && f.direction && f.direction_text) {
      ln = { kind: "market", side: null, team: null, label: "Possible lean: " + f.direction_text, detail: "", move_text: "", strong: false, swings: null };
    }
    if (!ln || ln.kind === "neutral") return '<div class="li-lean-neutral">Could go either way</div>';
    var icon = "";
    if (k === "total") {
      icon = '<span class="li-lean-tot" aria-hidden="true"><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"><path d="' + (ln.side === "over" ? "M12 20V4M5 11l7-7 7 7" : "M12 4v16M5 13l7 7 7-7") + '"/></svg></span>';
    } else if (ln.side === "away" || ln.side === "home") {
      icon = liLeanLogo(g, ln.side === "away" ? g.away : g.home);
    }
    var swHtml = "";
    var sw = ln.swings;
    if (sw && (sw.a_val > 0 || sw.b_val > 0)) {
      var tot = (sw.a_val || 0) + (sw.b_val || 0);
      var pa = tot > 0 ? Math.max(12, Math.min(88, Math.round((sw.a_val / tot) * 100))) : 50;
      var pb = 100 - pa;
      var aBig = ln.side ? ln.side === sw.a_side : sw.a_val > sw.b_val;
      var bBig = ln.side ? ln.side === sw.b_side : sw.b_val > sw.a_val;
      swHtml = '<div class="li-swing" aria-label="Possible swing by side"><div class="li-swing-lbls"><span>' + (aBig ? "<b>" : "") + esc(sw.a_label) + (aBig ? "</b>" : "") + "</span>" +
        "<span>" + (bBig ? "<b>" : "") + esc(sw.b_label) + (bBig ? "</b>" : "") + "</span></div>" +
        '<div class="li-swing-bar"><span class="li-swing-seg' + (aBig ? " is-big" : "") + '" style="width:' + pa + '%"></span>' +
        '<span class="li-swing-seg' + (bBig ? " is-big" : "") + '" style="width:' + pb + '%"></span></div></div>';
    }
    return '<div class="li-lean-box' + (ln.strong ? " li-lean-strong" : "") + '"><div class="li-lean-main">' + icon +
      '<div class="li-lean-copy"><div class="li-lean-head"><span class="li-lean-title">' + esc(ln.label) + "</span></div></div></div>" + swHtml + "</div>";
  }
  function liLines(g, f, k) {
    var label = { spread: "Spread", total: "Total", moneyline: "Win chance" }[k];
    var pc = f.projected_close, ln = f.lean || {};
    var now = pc && pc.now ? pc.now : f.line_text;
    if (!pc || !pc.text) return '<div class="li-line"><div class="li-line-row"><span>Now · ' + esc(label) + "</span><b>" + esc(now) + "</b></div></div>";
    if (Array.isArray(pc.rows) && pc.rows.length) {
      if (pc.kind === "range") {
        var note = "";
        if (ln.detail && /^Could (drop|rise|move toward)/.test(ln.detail)) note = '<p class="li-line-note">' + esc(pc.note || ln.detail) + "</p>";
        var range = String(pc.rows[0].value);
        if (k === "spread" || k === "moneyline") {
          return '<div class="li-line"><div class="li-line-row li-line-now"><span>Now · ' + esc(label) + "</span><b>" + esc(now) + '</b></div><div class="li-line-row"><span>Possible close</span><b>' + esc(range) + "</b></div>" + note + "</div>";
        }
        return '<div class="li-line li-line-pair"><div class="li-line-col"><span>Now · ' + esc(label) + "</span><b>" + esc(now) + '</b></div><div class="li-line-col"><span>Possible close</span><b>' + esc(range) + "</b></div>" + note + "</div>";
      }
      return '<div class="li-line"><div class="li-line-row li-line-now"><span>Now · ' + esc(label) + "</span><b>" + esc(now) + "</b></div>" +
        pc.rows.map(function (r) {
          var hi = ln.direction && r.direction === ln.direction;
          return '<div class="li-line-row' + (hi ? " is-lean" : "") + '"><span>' + esc(r.label) + "</span><b>" + esc(r.value) + "</b></div>";
        }).join("") + "</div>";
    }
    return '<div class="li-line"><div class="li-line-row"><span>Now · ' + esc(label) + "</span><b>" + esc(now) + '</b></div><div class="li-line-row"><span>Possible close</span><b>' + esc(String(pc.text).replace(/~/g, "")) + "</b></div></div>";
  }
  function liShortReason(s) {
    if (s.short) return s.short;
    var t = String(s.text || "").replace(/\s*\([^()]*\)/g, "").trim().replace(/\.$/, "");
    var words = t.split(/\s+/);
    return words.length > 8 ? words.slice(0, 8).join(" ") + "…" : t;
  }
  function liMoveKey() {
    return '<div class="strength-key li-move-key" role="img" aria-label="Potential move size, from pale for smaller to bright blue for largest"><span>Smaller</span>' + [1, 2, 3, 4, 5].map(function (n) { return '<i class="s' + n + '"></i>'; }).join("") + "<span>Largest move</span></div>";
  }
  function liName(g) { return isUfc(g.sport) ? (g.away.name || g.away.abbr) + " vs " + (g.home.name || g.home.abbr) : g.away.abbr + " @ " + g.home.abbr; }
  // One line for a closed row: the number now, and which way it could go.
  function liOneLine(x) {
    var pc = x.f.projected_close || {}, ln = x.f.lean, now = pc.now || x.f.line_text || "", what = { spread: "", total: "Total ", moneyline: "Win chance " }[x.k];
    return what + now + " · " + (ln && ln.kind !== "neutral" && ln.label ? ln.label : x.f.direction_text ? x.f.direction_text : "Could go either way");
  }
  // Today only gets the top three. Everything else is on its own page.
  function liTeaser() {
    var list = state.lineInsights ? liRanked("all") : []; if (!list.length) return "";
    return '<section class="li-teaser" aria-labelledby="li-teaser-title"><h2 id="li-teaser-title">Lines that could move</h2><ul>' + list.slice(0, 3).map(function (x) {
      return '<li><button type="button" data-act="note" data-id="' + esc(gameKey(x.g)) + '"><b>' + esc(liName(x.g)) + "</b><small>" + esc(liOneLine(x)) + "</small></button></li>";
    }).join("") + '</ul><button type="button" class="text-link" data-act="view" data-v="moves">See all ' + list.length + "</button></section>";
  }
  function renderMoves() {
    return '<p><button type="button" class="text-link back" data-act="view" data-v="slate">Back to Today</button></p>' + pills(["all"].concat(sportList()).map(function (s) { return [s === "all" ? "All" : sportLabel(s), 'data-act="game-filter" data-sport="' + s + '" data-scope="all"', state.sport === s && state.scope === "all"]; })) + liRankSection();
  }
  function liRanked(only) {
    var filter = only || state.liMarket || "all", out = [];
    filteredGames().forEach(function (g) {
      var t = Date.parse(g.start_utc), status = String(g.status || "").toUpperCase();
      if (!isFinite(t) || t <= Date.now() || isFinal(g) || g.past || g.carried_snapshot || /CANCEL|POSTPON|FINAL|SUSPEND|IN_PROGRESS/.test(status)) return;
      if (laterCard(g)) return;
      var x = liGame(g), fs = x && x.forecasts;
      if (!fs) return;
      var best = null;
      ["spread", "total", "moneyline"].forEach(function (k) {
        var f = fs[k];
        if (!f || !f.substantive || (!num(f.norm_move) && !num(f.score)) || (filter !== "all" && filter !== k)) return;
        if (!best || liRankMetric(f) > liRankMetric(best.f) || (liRankMetric(f) === liRankMetric(best.f) && (f.score || 0) > (best.f.score || 0))) best = { g: g, f: f, k: k };
      });
      if (best) out.push(best);
    });
    return out.sort(function (a, b) { return liRankMetric(b.f) - liRankMetric(a.f) || (b.f.score || 0) - (a.f.score || 0) || Date.parse(a.g.start_utc) - Date.parse(b.g.start_utc); });
  }
  function liRankSection() {
    var data = state.lineInsights, filter = state.liMarket || "all", list = liRanked();
    var limit = state.liAll ? 40 : 10;
    var html = '<section class="li-rank" id="lines-likely-to-move" aria-labelledby="li-rank-title"><div class="li-head"><div><h1 id="li-rank-title">Lines that could move</h1></div><span class="li-badge">Experimental</span></div>' +
      '<p class="li-intro">Biggest possible moves first. Tap one to see why. This is about the sportsbooks\' lines, not our picks.</p>';
    if (!data) return html + '<p class="muted small li-empty">Line movement insights are not available for this update yet.</p></section>';
    html += liMoveKey();
    html += '<div class="li-filters" role="group" aria-label="Ranked line market">' + [["all", "All markets"], ["spread", "Spread"], ["total", "Total"], ["moneyline", "Win chance"]].map(function (x) {
      return '<button type="button" data-act="li-market" data-k="' + x[0] + '" aria-pressed="' + (filter === x[0]) + '">' + x[1] + "</button>";
    }).join("") + "</div>";
    var updated = Date.parse(data.updated_at);
    if (isFinite(updated) && Date.now() - updated > 2 * 3600000) html += '<p class="li-stale">These signals are from ' + esc(formatET(data.updated_at)) + " and may be out of date.</p>";
    if (!list.length) html += '<p class="muted small li-empty">No upcoming lines in this selection have a clear signal right now.</p>';
    else html += '<ol class="li-list">' + list.slice(0, limit).map(function (x) {
      var g = x.g, f = x.f, k = x.k, sig = f.signals || [];
      var id = "li-row:" + gameKey(g) + ":" + k;
      var item = function (s) { return "<li>" + esc(liShortReason(s)) + "</li>"; };
      var tNum = liTierNum(f);
      var tLbl = f.tier_label || (["", "Smaller", "Modest", "Medium", "Large", "Largest"][tNum]);
      var pillTxt = tLbl;
      var extra = Math.max(0, sig.length - 2);
      var moreLbl = extra ? "Details + " + extra + " more reason" + (extra === 1 ? "" : "s") : "Details";
      return '<li class="li-item li-s' + tNum + '"><details class="li-row"' + (state.open["m:" + id] ? " open" : "") + '><summary data-act="more" data-id="' + esc(id) + '"><span class="li-game"><b>' + esc(liName(g)) + "</b><small>" + esc(liOneLine(x)) + '</small></span><span class="li-tier li-s' + tNum + '">' + esc(pillTxt) + '</span></summary><p class="li-when">' + esc(sportLabel(g.sport)) + " · " + esc(formatET(g.start_utc)) + "</p>" +
        liLeanBox(g, f, k) +
        liLines(g, f, k) +
        (sig.length ? '<ul class="li-signals li-card-reasons">' + sig.slice(0, 2).map(item).join("") + "</ul>" +
        liMore("li-rank:" + gameKey(g) + ":" + k, moreLbl, '<ul class="li-signals">' + sig.map(function (s) { return "<li>" + esc(s.text) + "</li>"; }).join("") + "</ul>") : "") +
        '<button type="button" class="text-link li-open" data-act="note" data-id="' + esc(gameKey(g)) + '">Open this game</button></details></li>';
    }).join("") + "</ol>";
    if (list.length > 10) html += '<button type="button" class="btn li-expand" data-act="li-expand" aria-expanded="' + !!state.liAll + '">' + (state.liAll ? "Show fewer" : "Show more (" + Math.min(40, list.length) + ")") + "</button>";
    var how = '<p>Ranked by estimated potential move size across sports and markets. Estimates only — not a proven edge or a betting recommendation.</p><p>Each line\'s potential move size is estimated from unresolved key injuries (scaled for status already partly priced in), unconfirmed starters, book gaps, public betting splits (Action Network), recent team news and transactions (ESPN), lagging books, price/key-number pressure, weather, and back-to-back lineup uncertainty. Russdex projections are not used.</p>' +
      '<p>To compare sports and markets fairly, estimated moves are normalized by each market\'s typical move unit (1 pt NFL/NBA spread, 1.5 pts NBA total, 0.5 NHL/MLB/soccer goals or runs, 3% win chance) and shaded from pale (smaller) to bright blue (largest). Closing lines are shown as possible scenarios (e.g., if a questionable star sits vs. plays) or ranges rather than single-number forecasts, because single-point estimates were less accurate than assuming the line stays put on saved history.</p>' +
      '<p>On a non-overlapping replay across 312 saved snapshots (Dec 25–27, 110 graded lines), the top two tiers moved more often (5 of 8, avg 1.23× typical move) than lower tiers (30 of 102, avg 0.56×; r = +0.15), but the top-tier sample is too small to treat as proven. Possible close ranges contained the actual close 66 of 110 times (60.0%) versus 61 of 110 (55.5%) for a same-width range centered on the current line. Estimates are saved to grade over a larger sample.</p>';
    var ev = data.evaluation || {}, levels = ["Higher", "Moderate", "Lower"].filter(function (l) { return ev[l] && ev[l].n; });
    if (levels.length) how += "<p>Saved scores so far: " + levels.map(function (l) { return esc(l) + " " + esc(ev[l].moved) + " of " + esc(ev[l].n) + " moved"; }).join(" · ") + ".</p>";
    html += liMore("li-how", "How this ranking works", how);
    if (isFinite(updated)) html += '<p class="muted small li-updated">Updated ' + esc(formatET(data.updated_at)) + ".</p>";
    return html + "</section>";
  }

  function intradayChart(g) {
    var kind = state.lineKind[gameKey(g)] === "total" ? "total" : "spread";
    var s = lineSeries(g, kind), pts = s.pts;
    var head = '<div class="analysis-heading"><h3>Line movement today</h3></div>';
    if (!pts.length && s.open == null) return '<section class="analysis-card intraday">' + head + '<p class="muted small">No saved ' + kind + ' lines for this game yet.</p>' + liWhy(g, "moneyline", false) + "</section>";
    var first = s.open != null ? s.open : pts.length ? pts[0].v : null;
    var last = pts.length ? pts[pts.length - 1].v : s.open;
    var delta = num(first) && num(last) ? last - first : null;
    var tone = !num(delta) || Math.abs(delta) < 0.01 ? "flat" : "moved";
    var deltaText = !num(delta) ? "" : Math.abs(delta) < 0.01 ? "No change " + (s.open != null ? "from open" : "since first snapshot") : "Moved from " + lineText(g, kind, first) + " to " + lineText(g, kind, last);
    var pill = deltaText ? '<span class="delta-pill ' + tone + (num(delta) && Math.abs(delta) >= 0.01 ? (delta > 0 ? " rise" : " fall") : "") + '">' + esc(deltaText) + "</span>" : "";

    var W = 340, H = 150, L = 14, R = 326, TOP = 16, BOT = 112;
    var vals = pts.map(function (p) { return p.v; }).concat(s.open != null ? [s.open] : []);
    var lo = Math.min.apply(null, vals), hi = Math.max.apply(null, vals);
    if (hi - lo < 1) { lo -= 0.5; hi += 0.5; }
    var pad = (hi - lo) * 0.15; lo -= pad; hi += pad;
    var t0 = pts.length ? pts[0].t : 0, t1 = pts.length ? pts[pts.length - 1].t : 1;
    var left = s.open != null ? L + 34 : L;
    function X(t) { return t1 > t0 ? left + (R - left) * (t - t0) / (t1 - t0) : (left + R) / 2; }
    function Y(v) { return TOP + (BOT - TOP) * (hi - v) / (hi - lo); }
    var svg = "";
    if (pts.length) {
      var path = pts.map(function (p, i) { return (i ? "L" : "M") + X(p.t).toFixed(1) + " " + Y(p.v).toFixed(1); }).join(" ");
      if (s.open != null) path = "M" + L.toFixed(1) + " " + Y(s.open).toFixed(1) + " L" + X(pts[0].t).toFixed(1) + " " + Y(pts[0].v).toFixed(1) + " " + path.replace(/^M/, "L");
      var dots = pts.map(function (p) { return '<circle cx="' + X(p.t).toFixed(1) + '" cy="' + Y(p.v).toFixed(1) + '" r="' + (p.src === "saved" ? 2.6 : 3.6) + '" class="lp ' + p.src + '"/>'; }).join("");
      var labels = "";
      if (pts.length === 1) labels = '<text x="' + X(pts[0].t).toFixed(1) + '" y="136" text-anchor="middle" class="lt">' + esc(etClock(pts[0].t)) + "</text>";
      else {
        labels = '<text x="' + X(pts[0].t).toFixed(1) + '" y="136" text-anchor="start" class="lt">' + esc(etClock(pts[0].t)) + "</text>" +
          '<text x="' + R + '" y="136" text-anchor="end" class="lt">' + esc(etClock(pts[pts.length - 1].t)) + "</text>";
        var midT = (t0 + t1) / 2, mid = pts.reduce(function (b, p) { return Math.abs(p.t - midT) < Math.abs(b.t - midT) ? p : b; }, pts[0]);
        var mx = X(mid.t);
        if (mx - X(pts[0].t) > 62 && R - mx > 62) labels += '<text x="' + mx.toFixed(1) + '" y="136" text-anchor="middle" class="lt">' + esc(etClock(mid.t)) + "</text>";
      }
      svg = '<svg class="intraday-plot" viewBox="0 0 ' + W + " " + H + '" role="img" aria-label="' + esc((kind === "spread" ? "Spread" : "Total") + " from " + lineText(g, kind, first) + " to " + lineText(g, kind, last) + " across " + pts.length + " snapshots") + '">' +
        '<line x1="' + L + '" x2="' + R + '" y1="' + BOT + '" y2="' + BOT + '" class="laxis"/>' +
        (s.open != null ? '<line x1="' + L + '" x2="' + R + '" y1="' + Y(s.open).toFixed(1) + '" y2="' + Y(s.open).toFixed(1) + '" class="lopen"/>' : "") +
        '<path d="' + path + '" class="lline"/>' + dots +
        (s.open != null ? '<circle cx="' + L + '" cy="' + Y(s.open).toFixed(1) + '" r="3.6" class="lp open"/><text x="' + L + '" y="136" text-anchor="start" class="lt">Open</text>' : "") +
        labels +
        '<text x="' + R + '" y="' + Math.max(11, Y(last) - 7).toFixed(1) + '" text-anchor="end" class="lv">' + esc(lineText(g, kind, last)) + "</text></svg>";
    }
    var loaded = Object.keys(state.priceDays).some(function (d) { return state.priceDays[d] && state.priceDays[d].data; });
    var caption;
    if (s.snapshots >= 2) caption = s.snapshots + " saved snapshots of the consensus line" + (pts.some(function (p) { return p.src === "live"; }) ? ", plus this browser's latest odds pull" : "") + ". Times are ET.";
    else if (s.open != null && pts.length) caption = "Only the opening line and the current line are available for this game" + (loaded ? "." : "; the saved intraday snapshots haven't loaded.");
    else caption = "Only one line is available for this game so far.";
    var ends = '<div class="movement-points"><div><span>' + (s.open != null ? "Open" : "First saved") + "</span><b>" + esc(lineText(g, kind, first)) + "</b></div><span aria-hidden=\"true\">→</span><div><span>Now</span><b>" + esc(lineText(g, kind, last)) + "</b>" + (pts.length ? "<small>" + esc(etClock(pts[pts.length - 1].t)) + " ET</small>" : "") + "</div></div>";
    return '<section class="analysis-card intraday">' + head + '<div class="intraday-top">' + pill + "</div>" + ends + svg + '<p class="muted small">' + esc(caption) + "</p>" + safely("Line movement explanation", function () { return liWhy(g, kind, pts.some(function (p) { return p.v !== first; })); }) + "</section>";
  }

  function recordWins(rec) {
    var p = String(rec || "").split("-").map(Number);
    if (p.length < 2 || !isFinite(p[0]) || !isFinite(p[1])) return null;
    var t = p[2] || 0, n = p[0] + p[1] + t;
    return n ? (p[0] + t * 0.5) / n : null;
  }
  function teamLog(g, t) {
    var file = state.teamFiles[g.sport], data = file && file.data, page = data && data.teams && data.teams[t.abbr];
    if (!page || !Array.isArray(page.games)) return null;
    var day = etDay(g.start_utc);
    return page.games.filter(function (x) { return Array.isArray(x) && x[0] < day; });
  }
  function formText(list, n) {
    if (!list || !list.length) return null;
    var last = list.slice(-n), w = 0, l = 0, t = 0;
    last.forEach(function (x) { if (x[3] > x[4]) w++; else if (x[3] < x[4]) l++; else t++; });
    return { text: w + "-" + l + (t ? "-" + t : ""), v: (w + t * 0.5) / last.length, n: last.length };
  }

  function soccerThreeWay(g) {
    var a = g.away || {}, h = g.home || {}, p = g.proj || {}, sc = g.soccer || {};
    var ml = (g.markets || []).filter(function (m) { return m.market === "moneyline"; })[0];
    var cons = (ml && ml.consensus) || {};
    var bestMap = {};
    ((ml && ml.best) || []).forEach(function (b) { bestMap[b.side] = b; });
    var pa = num(p.away_win_prob) ? p.away_win_prob : null;
    var pd = num(p.draw_prob) ? p.draw_prob : null;
    var pb = num(p.home_win_prob) ? p.home_win_prob : null;

    var probTable = '<div class="sc-3way-card"><div class="sc-3way-head"><h4>Win, draw or loss</h4>' +
      (num(p.away_score) && num(p.home_score) ? '<span class="muted small">Projected goals: ' + esc(a.abbr) + " " + fixed(p.away_score, 2) + " – " + fixed(p.home_score, 2) + " " + esc(h.abbr) + " (" + fixed(p.total, 2) + " total)</span>" : "") +
      '</div><table class="data sc-3way-table"><thead><tr><th>Outcome</th><th>Russdex</th><th>Books</th><th>Best price</th></tr></thead><tbody>' +
      [
        [esc(a.short_name || a.name || a.abbr) + " Win", pa, cons.fair_prob_a, bestMap[a.abbr]],
        ["Draw", pd, cons.fair_prob_draw, bestMap.DRAW],
        [esc(h.short_name || h.name || h.abbr) + " Win", pb, cons.fair_prob_b, bestMap[h.abbr]]
      ].map(function (r) {
        return "<tr><td><b>" + r[0] + "</b></td><td>" + pct(r[1], 1) + "</td><td>" + (num(r[2]) ? pct(r[2], 1) : "—") + "</td><td>" + (r[3] ? american(r[3].price) + ' <small class="muted">' + esc(r[3].book_display || r[3].book || "") + "</small>" : "—") + "</td></tr>";
      }).join("") + "</tbody></table></div>";

    return probTable;
  }
  function soccerBreakdown(g) {
    var a = g.away || {}, h = g.home || {}, sc = g.soccer || {};
    var rows = [
      ["Table rank", a.rank ? -a.rank : null, h.rank ? -h.rank : null, a.rank ? "#" + a.rank : "—", h.rank ? "#" + h.rank : "—"],
      ["Record (W-D-L)", a.points, h.points, a.record || "—", h.record || "—"],
      ["Points (PPG)", a.ppg, h.ppg, num(a.points) ? a.points + " (" + fixed(a.ppg, 2) + ")" : "—", num(h.points) ? h.points + " (" + fixed(h.ppg, 2) + ")" : "—"],
      ["Goals for / against", a.gd, h.gd, num(a.gp) && a.gp > 0 ? a.gf + " / " + a.ga + " (" + (a.gd > 0 ? "+" : "") + a.gd + ")" : "—", num(h.gp) && h.gp > 0 ? h.gf + " / " + h.ga + " (" + (h.gd > 0 ? "+" : "") + h.gd + ")" : "—"]
    ];
    var formTable = '<div class="breakdown"><h4>Season so far</h4><table class="data"><thead><tr><th>Metric</th><th>' + esc(a.abbr) + "</th><th>" + esc(h.abbr) + "</th></tr></thead><tbody>" +
      rows.map(function (r) { return "<tr><td>" + esc(r[0]) + "</td><td>" + esc(r[3]) + "</td><td>" + esc(r[4]) + "</td></tr>"; }).join("") +
      "</tbody></table></div>";
    return formTable;
  }
  function matchupBreakdown(g) {
    if (isUfc(g.sport)) return ufcTaleOfTape(g);
    if (isSoccer(g.sport)) return soccerBreakdown(g);
    var a = teamStats(g.sport, g.away.abbr), h = teamStats(g.sport, g.home.abbr);
    var la = teamLog(g, g.away), lh = teamLog(g, g.home);
    var rows = [];
    function row(label, av, hv, at, ht, better, note) {
      if (av == null && hv == null && !at && !ht) return;
      rows.push({ label: label, av: av, hv: hv, at: at == null ? "—" : at, ht: ht == null ? "—" : ht, better: better || "high", note: note || "" });
    }
    if (a || h) {
      row("Record", a && num(a.win_pct) ? a.win_pct : a ? recordWins(a.record) : null, h && num(h.win_pct) ? h.win_pct : h ? recordWins(h.record) : null, a && a.record, h && h.record, "high");
      if (g.neutral) row("Win rate", a && recordWins(a.road), h && recordWins(h.road), a && a.road, h && h.road, "high", "road records, neutral site");
      else row(g.away.abbr + " road · " + g.home.abbr + " home", a && recordWins(a.road), h && recordWins(h.home), a && a.road, h && h.home, "high");
      if ((a && a.last10) || (h && h.last10)) row("Last 10", a && recordWins(a.last10), h && recordWins(h.last10), a && a.last10, h && h.last10, "high");
      var fa = formText(la, 5), fh = formText(lh, 5);
      if (fa || fh) row("Last 5 games", fa && fa.v, fh && fh.v, fa && fa.text, fh && fh.text, "high");
      var low = g.sport === "nhl" || g.sport === "mlb" ? 2 : 1, unit = unitOf(g.sport);
      row("Scored per game", a && a.scored, h && h.scored, a && num(a.scored) ? fixed(a.scored, low) : null, h && num(h.scored) ? fixed(h.scored, low) : null, "high");
      row("Allowed per game", a && a.allowed, h && h.allowed, a && num(a.allowed) ? fixed(a.allowed, low) : null, h && num(h.allowed) ? fixed(h.allowed, low) : null, "low");
      if (a && h && num(a.scored) && num(a.allowed) && num(h.scored) && num(h.allowed)) row("Scoring margin", a.scored - a.allowed, h.scored - h.allowed, (a.scored - a.allowed > 0 ? "+" : "") + fixed(a.scored - a.allowed, low), (h.scored - h.allowed > 0 ? "+" : "") + fixed(h.scored - h.allowed, low), "high", unit);
      if ((a && num(a.rating)) || (h && num(h.rating))) row("Rating", a && a.rating, h && h.rating, a && num(a.rating) ? fixed(a.rating, 1) + (num(a.place) ? " · #" + a.place : "") : null, h && num(h.rating) ? fixed(h.rating, 1) + (num(h.place) ? " · #" + h.place : "") : null, "high");
      if ((a && a.streak) || (h && h.streak)) {
        var sa = a && teamPageForm(g.sport, g.away.abbr, a), sh = h && teamPageForm(g.sport, g.home.abbr, h);
        row("Streak", null, null, sa && sa.streak, sh && sh.streak, "none");
      }
    }
    function rest(list) {
      if (!list || !list.length) return null;
      var last = list[list.length - 1][0];
      var d = Math.round((Date.parse(etDay(g.start_utc)) - Date.parse(last)) / 864e5);
      return isFinite(d) ? d : null;
    }
    var ra = rest(la), rh = rest(lh);
    if (ra != null || rh != null) row("Days since last game", ra, rh, ra == null ? null : String(ra), rh == null ? null : String(rh), "high");

    var goalies = (g.drivers || []).map(function (d) { return typeof d === "string" ? /^G: ([A-Z0-9]{2,5}) (.+?) \((\w+)(?:, GSAx60=([+-]?\d+(?:\.\d+)?))?\)/.exec(d) : null; }).filter(Boolean);
    var ga = goalies.filter(function (x) { return x[1] === g.away.abbr; })[0], gh = goalies.filter(function (x) { return x[1] === g.home.abbr; })[0];
    if (ga || gh) {
      var va = ga && ga[4] != null ? Number(ga[4]) : null, vh = gh && gh[4] != null ? Number(gh[4]) : null;
      row("Goalie GSAx/60", va, vh, ga ? playerLink(g.sport, g.away.abbr, ga[2], esc(ga[2]), "inline-player") + (va == null ? "" : " " + (va > 0 ? "+" : "") + fixed(va, 2)) : null, gh ? playerLink(g.sport, g.home.abbr, gh[2], esc(gh[2]), "inline-player") + (vh == null ? "" : " " + (vh > 0 ? "+" : "") + fixed(vh, 2)) : null, "high", "expected goalies");
      if (rows.length && rows[rows.length - 1].label === "Goalie GSAx/60") rows[rows.length - 1].html = true;
    }
    var weather = (g.context_chips || []).filter(function (c) { return c.kind === "weather"; })[0];

    if (!rows.length && !weather) return "";
    var body = rows.map(function (r) {
      var adv = "", cls = "even";
      if (r.better !== "none" && num(r.av) && num(r.hv)) {
        var diff = r.hv - r.av;
        if (Math.abs(diff) < 1e-9) adv = "Even";
        else {
          var homeBetter = r.better === "low" ? diff < 0 : diff > 0;
          adv = (homeBetter ? g.home.abbr : g.away.abbr) + " edge";
          cls = "edge";
        }
      }
      var max = Math.max(Math.abs(num(r.av) ? r.av : 0), Math.abs(num(r.hv) ? r.hv : 0)) || 1;
      var wa = num(r.av) ? Math.max(4, 100 * Math.abs(r.av) / max) : 0, wh = num(r.hv) ? Math.max(4, 100 * Math.abs(r.hv) / max) : 0;
      if (r.label === "Record" || /road|Last/.test(r.label)) { wa = num(r.av) ? Math.max(4, 100 * r.av) : 0; wh = num(r.hv) ? Math.max(4, 100 * r.hv) : 0; }
      return '<div class="h2h-row"><div class="h2h-val away"><b>' + (r.html ? r.at : esc(r.at)) + '</b><span class="h2h-track"><i class="h2h-bar away" style="width:' + wa.toFixed(0) + '%"></i></span></div>' +
        '<div class="h2h-mid"><span>' + esc(r.label) + "</span>" + (adv ? '<small class="h2h-adv ' + cls + '">' + esc(adv) + "</small>" : r.note ? '<small class="muted">' + esc(r.note) + "</small>" : "") + "</div>" +
        '<div class="h2h-val home"><b>' + (r.html ? r.ht : esc(r.ht)) + '</b><span class="h2h-track"><i class="h2h-bar home" style="width:' + wh.toFixed(0) + '%"></i></span></div></div>';
    }).join("");
    var missing = [];
    if (!la || !lh) missing.push("game logs");
    if (!weather && (g.sport === "nfl" || g.sport === "ncaaf")) missing.push("weather");
    return '<section class="analysis-card h2h"><div class="analysis-heading"><h3>Season so far</h3><span class="muted small">' + esc(g.away.abbr) + " vs " + esc(g.home.abbr) + "</span></div>" +
      '<div class="h2h-head"><span>' + teamLink(g.sport, g.away.abbr, teamBadge(g.sport, g.away.abbr, true) + " <b>" + esc(g.away.abbr) + "</b>", "inline-team", true) + "</span><span>" + teamLink(g.sport, g.home.abbr, "<b>" + esc(g.home.abbr) + "</b> " + teamBadge(g.sport, g.home.abbr, true), "inline-team", true) + "</span></div>" +
      body + (weather ? '<p class="small h2h-weather">Weather: ' + esc(weather.text) + "</p>" : "") +
(missing.indexOf("game logs") >= 0 ? '<p class="muted small">Recent games aren\'t loaded for both teams.</p>' : "") + "</section>";
  }

  function scoreNow(g) {
    if (isFinal(g)) return { a: g.result.away_score, h: g.result.home_score, text: "Final" + (/OT|SO/i.test(g.result.end_type || "") ? " " + g.result.end_type : ""), final: true };
    if (g.now && num(g.now.a) && num(g.now.h)) return { a: g.now.a, h: g.now.h, text: String(g.now.text || "In progress").replace(" - ", " "), final: g.now.state === "post" };
    return null;
  }
  // Share of regulation played, only when the clock text says so. Null when it can't be read.
  function gameFraction(g, text, final) {
    if (final) return 1;
    var s = String(text || ""), sport = g.sport;
    if (/halftime/i.test(s)) return 0.5;
    var periods = sport === "nhl" ? 3 : sport === "ncaab" || sport === "cbb" ? 2 : 4;
    var plen = sport === "nfl" || sport === "ncaaf" || sport === "cfb" ? 15 : sport === "nba" ? 12 : sport === "nhl" ? 20 : sport === "ncaab" || sport === "cbb" ? 20 : 0;
    if (sport === "mlb") {
      var inn = /(top|bot|bottom|mid|middle|end)\s*(\d+)/i.exec(s);
      if (!inn) return null;
      var half = /top/i.test(inn[1]) ? 0 : /end/i.test(inn[1]) ? 1 : 0.5;
      return Math.min(1, (Number(inn[2]) - 1 + half) / 9);
    }
    if (!plen) return null;
    if (/\bOT\b|overtime|shootout/i.test(s)) return 1;
    var p = /(\d+)(?:st|nd|rd|th)/i.exec(s);
    if (!p) return null;
    var idx = Number(p[1]);
    if (idx < 1 || idx > periods) return null;
    var c = /(\d+):(\d\d)/.exec(s), left;
    if (c) left = Number(c[1]) + Number(c[2]) / 60;
    else if (/^end of/i.test(s.trim())) left = 0;
    else return null;
    return Math.max(0, Math.min(1, ((idx - 1) * plen + (plen - left)) / (periods * plen)));
  }
  function oneScore(sport) { return sport === "nfl" || sport === "ncaaf" || sport === "cfb" ? 8 : sport === "nhl" || sport === "mlb" || sport === "soccer" ? 1 : 3; }

  function trackPill(tone, text) { return '<span class="track-pill ' + tone + '">' + esc(text) + "</span>"; }

  function liveTracker(g, compact) {
    var sc = scoreNow(g);
    if (!sc) return "";
    var n = numbers(g), p = g.proj || {}, unit = unitOf(g.sport), tight = oneScore(g.sport);
    var margin = sc.h - sc.a, total = sc.a + sc.h;
    var frac = gameFraction(g, sc.text, sc.final);
    var pills = [];
    if (num(n.line)) {
      var cover = margin + n.line; // > 0 home side of the market spread is covering
      var who = cover > 0 ? g.home.abbr : g.away.abbr;
      if (Math.abs(cover) < 0.001) pills.push(trackPill("tight", "Spread tied"));
      else if (Math.abs(cover) <= tight) pills.push(trackPill("tight", who + " covering by " + lineFmt(Math.abs(cover)) + " · tight"));
      else pills.push(trackPill("good", who + " covering by " + lineFmt(Math.abs(cover))));
    }
    if (num(n.margin)) {
      var dm = margin - n.margin;
      var leader = dm > 0 ? g.home.abbr : g.away.abbr;
      if (Math.abs(dm) <= tight) pills.push(trackPill("tight", "Margin within " + lineFmt(Math.abs(dm)) + " of Russdex"));
      else pills.push(trackPill("flat", leader + " " + lineFmt(Math.abs(dm)) + " " + unit + " better than the Russdex margin"));
    }
    if (num(n.tline)) {
      if (total > n.tline) pills.push(trackPill("good", "Over " + lineFmt(n.tline) + " already"));
      else if (sc.final) pills.push(trackPill(n.tline - total <= tight ? "tight" : "bad", "Under " + lineFmt(n.tline) + " by " + lineFmt(n.tline - total)));
      else if (frac != null && frac >= 0.08) {
        var pace = total / frac, gap = pace - n.tline;
        if (Math.abs(gap) <= tight) pills.push(trackPill("tight", "Pace " + fixed(pace, 1) + " · tight to " + lineFmt(n.tline)));
        else if (gap > 0) pills.push(trackPill("good", "Pace " + fixed(pace, 1) + " · over pace"));
        else pills.push(trackPill("bad", "Pace " + fixed(pace, 1) + " · behind pace"));
      } else pills.push(trackPill("flat", total + " scored · line " + lineFmt(n.tline)));
    }
    var flags = watchFlags(g).filter(function (b) { return b.status === "open" || sc.final || b.status; });
    var flagHtml = flags.slice(0, 2).map(function (b) {
      var status = "", tone = "flat";
      if (b.market === "total" && num(b.line)) {
        var over = String(b.side).toLowerCase() === "over";
        if (over) { status = total > b.line ? "already over" : sc.final ? "finished under" : "needs " + lineFmt(b.line - total + 0.01) + " more"; tone = total > b.line ? "good" : sc.final ? "bad" : "tight"; }
        else { status = total > b.line ? (sc.final ? "finished over" : "already over the line") : sc.final ? "stayed under" : "still under"; tone = total > b.line ? "bad" : sc.final ? "good" : "tight"; }
      } else if (b.market === "spread" && num(b.line)) {
        var sideHome = b.side === g.home.abbr, m = sideHome ? margin : -margin, c = m + b.line;
        status = Math.abs(c) < 0.001 ? "push so far" : (c > 0 ? "covering" : "behind") + " by " + lineFmt(Math.abs(c));
        tone = Math.abs(c) < 0.001 || Math.abs(c) <= tight ? "tight" : c > 0 ? "good" : "bad";
      } else if (b.market === "moneyline") {
        var sideHome2 = b.side === g.home.abbr, m2 = sideHome2 ? margin : -margin;
        status = m2 > 0 ? "ahead" : m2 < 0 ? "behind" : "tied";
        tone = m2 > 0 ? "good" : m2 < 0 ? (Math.abs(m2) <= tight ? "tight" : "bad") : "tight";
      }
      return '<div class="track-flag"><span class="gtag watch">Price Watch</span><span>' + esc(pickName(b)) + " " + american(b.price) + " · " + esc(b.book || "") + "</span>" + (status ? trackPill(tone, status) : "") + "</div>";
    }).join("");
    var pa = num(p.away_score) ? p.away_score : num(p.margin_home) && num(p.total) ? (p.total - p.margin_home) / 2 : null;
    var ph = num(p.home_score) ? p.home_score : num(p.margin_home) && num(p.total) ? (p.total + p.margin_home) / 2 : null;
    var proj = num(pa) && num(ph) ? fixed(pa, 1) + " – " + fixed(ph, 1) : "—";
    return '<div class="tracker' + (compact ? " compact" : "") + '"><div class="tracker-top"><span class="tracker-clock">' + esc(sc.final ? sc.text : "Live · " + sc.text) + '</span><span class="tracker-score"><b>' + teamLink(g.sport, g.away.abbr, esc(g.away.abbr), "inline-team") + " " + sc.a + "</b><span>–</span><b>" + sc.h + " " + teamLink(g.sport, g.home.abbr, esc(g.home.abbr), "inline-team") + '</b></span><span class="tracker-proj">Projected ' + esc(proj) + "</span></div>" +
      (pills.length ? '<div class="track-pills">' + pills.join("") + "</div>" : "") + flagHtml + "</div>";
  }

  function watchlistStrip() {
    var list = allKnownGames().filter(function (g) { return state.saved[gameKey(g)]; });
    if (!list.length) return "";
    list.sort(function (a, b) { return (Date.parse(a.start_utc) || 0) - (Date.parse(b.start_utc) || 0); });
    return '<section class="watchstrip" aria-label="My watchlist"><div class="watchstrip-head"><h2>My Watchlist</h2><span class="muted small">' + list.length + (list.length === 1 ? " game" : " games") + '</span></div><div class="watchstrip-row">' +
      list.map(function (g) {
        var sc = scoreNow(g), n = numbers(g), live = !isFinal(g) && started(g);
        var when = sc ? (sc.final ? "Final " : "") + sc.a + "–" + sc.h : live ? "Live" : when0(g);
        var line = num(n.line) ? favLine(g, n.line) : num(n.tline) ? "O/U " + lineFmt(n.tline) : "";
        return '<div class="watchchip">' + jumpBtn(g, "watchchip-main", '<span class="watchchip-text"><b>' + matchupLinks(g) + "</b><small>" + esc(when) + (line ? " · " + esc(line) : "") + "</small></span>", "Open " + matchupName(g)) +
          '<button type="button" class="watchchip-x" data-act="save" data-id="' + esc(gameKey(g)) + '" aria-label="Unpin ' + esc(matchupName(g)) + '">×</button></div>';
      }).join("") + "</div></section>";
  }
  function when0(g) {
    var t = etClock(g.start_utc);
    var day = etDay(g.start_utc), today = etDay(Date.now());
    if (day && today && day !== today) {
      try { return calendarDate(g.start_utc) + " · " + t + " ET"; } catch (e) { return t; }
    }
    return t ? t + " ET" : (g.start_time_et || "");
  }

  function quoteBetter(m, k, a, b) {
    // positive if a is better for the bettor than b
    if (m.market !== "moneyline" && num(a.line) && num(b.line) && a.line !== b.line) {
      var aLineBetter = m.market === "total" && k === "a" ? a.line < b.line : a.line > b.line;
      return aLineBetter ? 1 : -1;
    }
    return (americanToDecimal(a.price) || 0) - (americanToDecimal(b.price) || 0);
  }
  // Every best price for one game: the better number first, then the better odds, among this person's books.
  function bestLinesFor(g) {
    var out = {}, any = false;
    (g.markets || []).forEach(function (m) {
      if (m.market === "total" && !totalOrderKnown(m)) return;
      var books = (m.books || []).filter(function (b) { return b && !b.stale && mine(b.book) && b.a && b.b && num(b.a.price) && num(b.b.price); });
      if (m.market !== "moneyline") {
        // Drop alternate lines that sit far from the consensus number; they are not the same bet.
        var lines = books.map(function (b) { return b.b.line; }).filter(num).sort(function (x, y) { return x - y; }), mid = num((m.consensus || {}).line) ? m.consensus.line : lines[Math.floor(lines.length / 2)];
        var lim = g.sport === "nhl" || g.sport === "mlb" ? 1.5 : 3;
        books = books.filter(function (b) { return num(b.b.line) && num(b.a.line) && (!num(mid) || Math.abs(b.b.line - mid) <= lim) && (m.market !== "spread" || Math.abs(b.a.line + b.b.line) < 0.01); });
      }
      if (!books.length) return;
      any = true; out[m.market] = {};
      ["a", "b"].forEach(function (k) {
        var qs = books.map(function (b) { return { book: b.book, line: b[k].line, price: b[k].price }; }).sort(function (x, y) { return quoteBetter(m, k, y, x); }), top = qs[0];
        top.same = qs.filter(function (q) { return quoteBetter(m, k, top, q) === 0; }).map(function (q) { return q.book; });
        top.every = qs.length > 2 && top.same.length === qs.length;
        out[m.market][k] = top;
      });
    });
    return any ? out : null;
  }
  var SHORT_BOOK = { DraftKings: "DK", FanDuel: "FD", BetMGM: "MGM", Caesars: "CZR", BetRivers: "BR" };
  function bestLinesCard(g, lines) {
    function cell(market, k) {
      var q = (lines[market] || {})[k]; if (!q) return '<span class="bl-cell"><b>—</b></span>';
      var label = market === "moneyline" ? american(q.price) : (market === "spread" ? spreadFmt(q.line) : (k === "a" ? "O " : "U ") + lineFmt(q.line));
      return '<span class="bl-cell"><b>' + esc(label) + "</b>" + (market === "moneyline" ? "" : "<span>" + american(q.price) + "</span>") + "<small>" + esc(q.every ? "Every book" : q.same.length > 1 ? q.same.map(function (b) { return SHORT_BOOK[b] || b; }).join(", ") : q.book) + "</small></span>";
    }
    function team(t, k) { return '<span class="bl-row"><span class="bl-team">' + teamLink(g.sport, t.abbr, teamBadge(g.sport, t.abbr, true) + (/\S{11}/.test(nick(g.sport, t)) ? '<b class="tight">' : "<b>") + esc(nick(g.sport, t)).replace(/\S{11,}/g, function (w) { return w.replace(/^(North|South|East|West|Middle)|(?=(?:town|ville|burg|field|bama|sippi)$)/, "$1&shy;"); }) + "</b>", "inline-team") + "</span>" + cell("spread", k) + cell("total", k) + cell("moneyline", k) + "</span>"; }
    return jumpBtn(g, "bl-card", '<span class="bl-head">' + sportTag(g.sport, g) + "<span>" + esc(when0(g)) + '</span></span><span class="bl-row bl-cols" aria-hidden="true"><span></span><span>' + (g.sport === "nhl" ? "Puck line" : g.sport === "mlb" ? "Run line" : "Spread") + "</span><span>Total</span><span>To win</span></span>" + team(g.away, "a") + team(g.home, "b"), "Open " + matchupName(g));
  }
  function bestLinesBlock() {
    var list = slateUpcoming().map(function (g) { return [g, bestLinesFor(g)]; }).filter(function (x) { return x[1]; }).sort(function (a, b) { return (Date.parse(a[0].start_utc) || 9e15) - (Date.parse(b[0].start_utc) || 9e15); }), all = !!state.open.shopAll;
    return '<section class="bestlines" aria-label="Best lines"><h2>Best lines</h2><p class="section-note">The best number for each side' + (state.books ? " at your sportsbooks" : "") + ", and who has it. Tap a game for every price.</p>" +
      (list.length ? '<div class="bl-list">' + list.slice(0, all ? 200 : 12).map(function (x) { return bestLinesCard(x[0], x[1]); }).join("") + "</div>" + (list.length > 12 ? '<button type="button" class="btn" data-act="open" data-id="shopAll">' + (all ? "Show fewer" : "Show all " + list.length + " games") + "</button>" : "") : '<div class="empty">No prices on upcoming games right now.</div>') + "</section>";
  }
  function pulseToggle() {
    var v = /^(gaps|lines|injuries|story)$/.test(state.pulseView) ? state.pulseView : "games";
    return '<div class="scroll-hint"><div class="seg pulse-toggle" role="group" aria-label="Slate view">' + [["games", "Games"], ["gaps", "Biggest gaps"], ["lines", "Best lines"], ["injuries", "Injuries"], ["story", "Storylines"]].map(function (x) {
      return '<button type="button" data-act="pulse-view" data-k="' + x[0] + '" aria-pressed="' + (v === x[0]) + '">' + x[1] + "</button>";
    }).join("") + "</div></div>";
  }


  // ---------- Team and player pages: clickable teams and players, trend explorers ----------
  // Every number here comes from the published team files (teams.json, teams/{sport}.json),
  // props.json, and the game cards in dashboard.json. Nothing is estimated or filled in.
  state.trail = [];
  state.player = null;
  state.playerStat = {}; state.howView = {};

  function trailPush() {
    var y = 0;
    try { y = window.scrollY || window.pageYOffset || 0; } catch (e) {}
    state.trail.push({ view: state.view, team: state.team, player: state.player, game: state.game, hash: location.hash || "", y: y });
    if (state.trail.length > 30) state.trail.shift();
  }
  function goTeam(sport, abbr) {
    if (!sport || !abbr) return;
    trailPush();
    state.team = { sport: String(sport).toLowerCase(), abbr: String(abbr) };
    loadTeamFile(state.team.sport, 3e5);
    setView("team");
  }
  function goPlayer(sport, team, name) {
    if (!sport || !name) return;
    if (window.RussdexParlays && window.RussdexParlays.getSlip && window.RussdexParlays.getSlip().open) window.RussdexParlays.closeSlip();
    trailPush();
    state.player = { sport: String(sport).toLowerCase(), team: String(team || ""), name: String(name), slug: slug(name) };
    loadTeamFile(state.player.sport, 3e5);
    setView("player");
  }
  function goBack() {
    var prev = state.trail.pop();
    if (!prev) {
      if (state.view === "player" && state.player && state.player.team) { state.team = { sport: state.player.sport, abbr: canonTeam(state.player.sport, state.player.team) }; loadTeamFile(state.team.sport, 3e5); setView("team"); }
      else setView(state.view === "team" ? "stats" : "slate");
      return;
    }
    state.view = prev.view; state.team = prev.team; state.player = prev.player; state.game = prev.game;
    try { history.replaceState(null, "", prev.hash || "#" + prev.view); } catch (e) {}
    if (state.view === "team" && state.team) loadTeamFile(state.team.sport, 3e5);
    if (state.view === "player" && state.player) loadTeamFile(state.player.sport, 3e5);
    render();
    restoreScroll(prev.y || 0);
  }
  function backLabel() {
    var prev = state.trail[state.trail.length - 1];
    if (!prev) return state.view === "player" ? "Team page" : state.view === "game" ? "Today" : "All teams";
    if (prev.view === "game") { var pg = gameFor(prev.game) || scheduledPreview(prev.game); return "Back to " + (pg ? pg.away.abbr + " at " + pg.home.abbr : "the game"); }
    if (prev.view === "team") return "Back to " + ((teamStats(prev.team.sport, prev.team.abbr) || {}).short || prev.team.abbr);
    if (prev.view === "player") return "Back to " + prev.player.name;
    return "Back to " + ({ slate: "Today", moves: "line moves", props: "Props", results: "Results", stats: "Stats", calc: "the calculator", audit: "Results" }[prev.view] || "where you were");
  }
  function goGame(id) {
    if (!id) return;
    if (state.view === "game" && state.game === id) return;
    trailPush();
    state.game = id; state.gameTab[id] = "main";
    setView("game");
    var g = gameFor(id); if (g && g.sport === "ncaab") { state.live.pulled = 0; pullLive(true); }
  }
  function renderGame() {
    var g = gameFor(state.game) || lateGames().concat(state.data.recent || []).filter(function (x) { return gameKey(x) === state.game; })[0];
    if (!g) {
      var preview = scheduledPreview(state.game);
      if (preview) return renderScheduledPreview(preview);
    }
    if (!g) return backBar() + '<section class="card"><h1>Game not found</h1><p>This game is no longer on the board.</p><p><button type="button" class="btn primary" data-act="view" data-v="slate">See today\'s games</button></p></section>';
    var ended = isFinal(g), live = !ended && started(g), sc = g.soccer || {}, n = matchName(g, g.away) + (isUfc(g.sport) || g.neutral ? " vs " : " at ") + matchName(g, g.home);
    var time = ended ? "Final" : live ? (g.now && g.now.text ? "Live, " + g.now.text.replace(" - ", " ") : typeof window !== "undefined" && window.RussdexPregame && window.RussdexPregame.delayed(g, false) ? when(g) + " · Waiting to start" : "Started") : when(g);
    return backBar() + '<h1 class="offscreen">' + esc(n) + '</h1><section class="game-page' + (live ? " live" : "") + '" data-game="' + esc(gameKey(g)) + '"><p class="game-when">' + sportTag(g.sport, g) + "<b>" + esc(time) + "</b>" + (sc.venue ? "<span>" + esc(sc.venue) + "</span>" : "") + "</p>" + gameDetail(g, ended, live) + "</section>";
  }
  function backBar(extra) {
    return '<p class="back-bar"><button type="button" class="btn back-btn" data-act="nav-back">‹ ' + esc(backLabel()) + "</button>" + (extra || "") + "</p>";
  }

  // Props feeds use ESPN-style abbreviations (TBL, NJD, WAS); team files use the dashboard ones (TB, NJ, WSH).
  function canonTeam(sport, abbr) {
    var a = String(abbr || "").toUpperCase(), list = state.teams && state.teams.sports[sport] && state.teams.sports[sport].teams;
    if (list && list.some(function (t) { return t.abbr === a; })) return a;
    var m = mediaTeam(sport, a);
    if (list && list.some(function (t) { return t.abbr === m; })) return m;
    var file = state.teamFiles[sport];
    if (file && file.data && file.data.teams) { if (file.data.teams[a]) return a; if (file.data.teams[m]) return m; }
    return m || a;
  }
  function teamKnown(sport, abbr) {
    var a = canonTeam(sport, abbr), list = state.teams && state.teams.sports[sport] && state.teams.sports[sport].teams, file = state.teamFiles[sport];
    return !!((list && list.some(function (t) { return t.abbr === a; })) || (file && file.data && file.data.teams && file.data.teams[a]));
  }
  // College game logs name opponents ("Georgia", "Abilene Chrstn"); map the ones that are in the team list.
  function oppAbbr(sport, label) {
    var s = String(label || ""), list = state.teams && state.teams.sports[sport] && state.teams.sports[sport].teams;
    if (!list) return /^[A-Z0-9&-]{1,6}$/.test(s) && !COLLEGE[sport] ? s : null;
    var hit = list.filter(function (t) { return t.abbr === s; })[0] || list.filter(function (t) { return t.short === s || t.name === s; })[0];
    return hit ? hit.abbr : null;
  }
  function teamFullName(sport, abbr) {
    var t = teamStats(sport, canonTeam(sport, abbr));
    return t ? (t.name || t.short || t.abbr) : String(abbr || "");
  }

  function teamLink(sport, abbr, inner, cls, cue) {
    if (!sport || !abbr) return inner;
    var a = canonTeam(sport, abbr);
    return '<span class="tap-team' + (cls ? " " + cls : "") + '" role="link" tabindex="0" data-act="team" data-k="' + esc(String(sport).toLowerCase()) + '" data-id="' + esc(a) + '" aria-label="Open ' + esc(teamFullName(sport, a)) + ' team page">' + inner + (cue ? '<i class="tap-cue" aria-hidden="true">›</i>' : "") + "</span>";
  }
  function playerLink(sport, team, name, inner, cls, cue) {
    if (!sport || !name) return inner;
    return '<span class="tap-player' + (cls ? " " + cls : "") + '" role="link" tabindex="0" data-act="player" data-k="' + esc(String(sport).toLowerCase()) + '" data-id="' + esc(canonTeam(sport, team)) + '" data-n="' + esc(name) + '" aria-label="Open ' + esc(name) + ' player page">' + inner + (cue ? '<i class="tap-cue" aria-hidden="true">›</i>' : "") + "</span>";
  }

  // Driver strings that name a player: "Q: WSH Anthony Davis (Day-To-Day, -1.6pts)", "OUT: POR Damian Lillard (-1.2pts)",
  // "G: SJ Alex Nedeljkovic (expected, GSAx60=-0.05)", "CIN WR Colbie Young (Questionable)".
  function driverPlayer(d) {
    d = String(d || "");
    var m = /^(OUT|Q|D|GTD|P):\s+(\S+)\s+(.+?)\s+\(([^()]*)\)$/.exec(d);
    if (m) return { team: m[2], name: m[3], note: m[4], kind: m[1] === "G" ? "player" : "injury" };
    m = /^G:\s+([A-Z0-9&-]{2,6})\s+(.+?)\s+\((\w+)(?:,\s*GSAx60=([+-]?\d+(?:\.\d+)?))?\)/.exec(d);
    if (m) return { team: m[1], name: m[2], note: m[3], gsax: m[4] == null ? null : Number(m[4]), kind: "goalie" };
    m = /^(\S+)\s+([A-Z]{1,4})\s+(.+?)\s+\((Out|Injured Reserve|Questionable|Doubtful|Probable|Day-To-Day|Active)\)$/i.exec(d);
    if (m) return { team: m[1], name: m[3], note: m[4], kind: "injury" };
    return null;
  }
  function chipPlayer(c) {
    if (!c || c.kind !== "injury") return null;
    var m = /^(\S+)\s+(.+?)\s+\(([^()]+)\)$/.exec(String(c.text || ""));
    return m ? { team: m[1], name: m[2], note: m[3] } : null;
  }
  function teamPlayerLogs(sport, team) {
    var page = teamPageOf(sport, team);
    return page ? (page.players || []).concat(page.extra_players || []) : [];
  }
  function playerLogFor(sport, team, name) {
    var page = teamPageOf(sport, team);
    var hit = page ? findNamed(page.players || [], name, "name") || findNamed(page.extra_players || [], name, "name") : null;
    if (hit) return hit;
    // A player may have changed teams since his last published game.
    if (!team || !name || String(name).trim().split(/\s+/).length < 2 || /^\p{L}\.\s/u.test(String(name))) return null;
    var file = state.teamFiles[sport], teams = file && file.data && file.data.teams, found = [];
    if (!teams) return null;
    Object.keys(teams).forEach(function (t) {
      if (t === canonTeam(sport, team)) return;
      (teams[t].players || []).concat(teams[t].extra_players || []).forEach(function (q) {
        if (playerBase(q.name) === playerBase(name) && nameMatch(q.name, name)) found.push(q);
      });
    });
    if (found.length === 1) return found[0];
    if (found.length > 1 && found[0].player_id && found.every(function (q) { return q.player_id === found[0].player_id; })) return found[0];
    return null;
  }

  var explanationPlayerCache = null;
  function explanationPlayers(g) {
    if (!g || !g.away || !g.home || ["nba", "nfl", "nhl"].indexOf(g.sport) < 0) return [];
    var key = gameKey(g);
    if (explanationPlayerCache && explanationPlayerCache[key]) return explanationPlayerCache[key];
    var out = [];
    var sport = g.sport;
    function add(team, name) {
      if (!name || String(name).trim().split(/\s+/).length < 2) return;
      var t = canonTeam(sport, team);
      if (!teamOnGame(g, t)) return;
      var existing = out.filter(function (x) { return x.team === t && nameMatch(x.name, name); })[0];
      if (existing) {
        if (existing.aliases.indexOf(name) < 0) existing.aliases.push(name);
        if (playerSuffix(name) && !playerSuffix(existing.name)) existing.name = name;
      } else out.push({ team: t, name: name, aliases: [name] });
    }
    [g.away.abbr, g.home.abbr].forEach(function (t) {
      teamPlayerLogs(sport, t).forEach(function (q) { add(t, q.name); });
    });
    var props = state.props && state.props.games && state.props.games[key];
    if (props) Object.keys(props).forEach(function (n) { add(props[n].team, n); });
    if (!explanationPlayerCache) explanationPlayerCache = {};
    explanationPlayerCache[key] = out;
    return out;
  }
  function knownPlayer(sport, team, name) {
    if (!sport || !name) return null;
    var t = canonTeam(sport, team), log = playerLogFor(sport, t, name);
    if (log) return { team: t, name: playerSuffix(log.name) || !playerSuffix(name) ? ( /^\p{L}\.\s/u.test(log.name) ? name : log.name) : name };
    var props = propsEntries(sport, t, name);
    if (props.length) return { team: t || canonTeam(sport, props[0].p.team), name: props[0].name };
    return null;
  }
  function linkedPlayerText(g, text) {
    text = String(text == null ? "" : text);
    var candidates = explanationPlayers(g), aliases = Object.create(null);
    candidates.forEach(function (c) {
      c.aliases.forEach(function (a) {
        if (!aliases[a]) aliases[a] = [];
        if (aliases[a].indexOf(c) < 0) aliases[a].push(c);
      });
    });
    var names = Object.keys(aliases).sort(function (a, b) { return b.length - a.length; });
    if (!names.length || !text) return esc(text);
    var pattern = new RegExp("(^|[^\\p{L}\\p{N}])(" + names.map(function (n) { return n.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"); }).join("|") + ")(?=$|[^\\p{L}\\p{N}])", "gu");
    var out = "", last = 0, m;
    while ((m = pattern.exec(text))) {
      var start = m.index + m[1].length, name = m[2], hits = aliases[name];
      if (!hits || hits.length !== 1) continue;
      out += esc(text.slice(last, start)) + playerLink(g.sport, hits[0].team, hits[0].name, esc(name), "inline-player explanation-player", false);
      last = start + name.length;
    }
    return out + esc(text.slice(last));
  }

  function contextPill(g, d) {
    var cls = /^OUT/.test(d) ? " out" : /^Q:/.test(d) ? " q" : /^G:/.test(d) ? " goalie" : "", p = driverPlayer(d);
    var inner = linkedPlayerText(g, d);
    if (p && (p.kind === "goalie" || teamOnGame(g, p.team))) inner = playerLink(g.sport, p.team, p.name, esc(d), "pill-link", true);
    return '<span class="ctx-pill' + cls + '">' + inner + "</span>";
  }
  function teamOnGame(g, team) {
    var t = mediaTeam(g.sport, team);
    return mediaTeam(g.sport, g.away.abbr) === t || mediaTeam(g.sport, g.home.abbr) === t;
  }

  // ----- Collecting what is published about one player -----
  function playerBase(n) {
    var s = slug(n);
    return s.split("-").length >= 3 ? s.replace(/-(jr|sr|ii|iii|iv)$/, "") : s;
  }
  function playerSuffix(n) {
    var s = slug(n), m = s.split("-").length >= 3 ? /-(jr|sr|ii|iii|iv)$/.exec(s) : null;
    return m ? m[1] : "";
  }
  function nameMatch(a, b) {
    if (slug(a) === slug(b)) return 2;
    var sa = playerSuffix(a), sb = playerSuffix(b);
    if (sa && sb && sa !== sb) return 0;
    if (playerBase(a) && playerBase(a) === playerBase(b)) return 1.5;
    function parts(n) {
      n = String(n || "").trim();
      var m = /^(\p{L})\.\s+(.+)$/u.exec(n);
      if (m) return { ini: slug(m[1]), last: slug(m[2]), short: true };
      var w = n.split(/\s+/);
      return { ini: slug(w[0]).charAt(0), last: slug(w.slice(1).join(" ")), short: false };
    }
    var x = parts(a), y = parts(b);
    return (x.short || y.short) && x.last && x.last === y.last && x.ini === y.ini ? 1 : 0;
  }
  function findNamed(list, name, key) {
    var best = null, score = 0, ties = 0;
    (list || []).forEach(function (p) {
      var s = nameMatch(key ? p[key] : p, name);
      if (s > score) { best = p; score = s; ties = 1; } else if (s && s === score) ties++;
    });
    return ties === 1 ? best : null;
  }
  function teamPageOf(sport, abbr) {
    var file = state.teamFiles[sport], a = canonTeam(sport, abbr);
    return file && file.data && file.data.teams ? file.data.teams[a] || null : null;
  }
  function propsEntries(sport, team, name) {
    var out = [], P = state.props && state.props.games;
    if (!P) return out;
    Object.keys(P).forEach(function (gk) {
      if (gk.split(":")[0] !== sport) return;
      var all = P[gk] || {};
      Object.keys(all).forEach(function (n) {
        var p = all[n];
        if (team && canonTeam(sport, p.team) !== canonTeam(sport, team)) return;
        if (nameMatch(n, name)) out.push({ key: gk, name: n, p: p, score: nameMatch(n, name) });
      });
    });
    return out.sort(function (a, b) { return b.score - a.score; });
  }
  function gameByKey(k) {
    return allKnownGames().filter(function (g) { return gameKey(g) === k; })[0] || null;
  }
  function playerReports(sport, team, name) {
    var out = [];
    allKnownGames().forEach(function (g) {
      if (g.sport !== sport) return;
      if (team && !teamOnGame(g, team)) return;
      availabilityReport(g).forEach(function (r) {
        if (team && canonTeam(sport, r.team) !== canonTeam(sport, team)) return;
        if (nameMatch(r.player, name)) out.push({ g: g, r: r });
      });
      (g.drivers || []).forEach(function (d) {
        var p = typeof d === "string" ? driverPlayer(d) : null;
        if (p && (!team || canonTeam(sport, p.team) === canonTeam(sport, team)) && nameMatch(p.name, name)) out.push({ g: g, d: p, text: d });
      });
      var adj = g.availability_adjustment;
      ((adj && adj.players) || []).forEach(function (x) {
        if ((!team || canonTeam(sport, x.team) === canonTeam(sport, team)) && nameMatch(x.player, name)) out.push({ g: g, adj: x });
      });
    });
    return out;
  }
  function teamGamesFor(sport, team) {
    var a = canonTeam(sport, team);
    return allKnownGames().filter(function (g) { return g.sport === sport && (canonTeam(sport, g.away.abbr) === a || canonTeam(sport, g.home.abbr) === a); })
      .sort(function (x, y) { return (Date.parse(x.start_utc) || 0) - (Date.parse(y.start_utc) || 0); });
  }

  // ----- Small pieces -----
  function formPills(list, n) {
    var v = list.slice(-n);
    if (!v.length) return '<span class="muted small">No games yet</span>';
    return '<span class="form-pills">' + v.map(function (g) {
      var m = g[3] - g[4], r = m > 0 ? "w" : m < 0 ? "l" : "t";
      return '<i class="fp ' + r + '" title="' + esc(shortDay(g[0]) + " " + (g[2] ? "vs " : "at ") + g[1] + " " + g[3] + "-" + g[4]) + '">' + r.toUpperCase() + "</i>";
    }).join("") + "</span>";
  }
  // Use the same completed games as the recent-form row. ESPN standings cover the regular season only.
  function teamPageForm(sport, abbr, me) {
    var page = teamPageOf(sport, abbr), file = state.teamFiles[sport];
    var list = page && Array.isArray(page.games) ? page.games : [];
    if (!me || !list.length) return me;
    if (num(me.played) && list.length < me.played) return me;
    var games = list.filter(function (g) { return Array.isArray(g) && num(g[3]) && num(g[4]); })
      .slice().sort(function (a, b) { return String(a[0]).localeCompare(String(b[0])); });
    if (!games.length) return me;
    var result = function (g) { return g[3] > g[4] ? "W" : g[3] < g[4] ? "L" : "T"; };
    var k = result(games[games.length - 1]), n = 0;
    for (var i = games.length - 1; i >= 0 && result(games[i]) === k; i--) n++;
    var last = teamSplit(games.slice(-10));
    return Object.assign({}, me, { streak: k + n, last10: wlp([last.w, last.l, last.t]),
      form_postseason: num(me.played) && games.length > me.played });
  }

  function streakPill(s) {
    if (!/^[WLT]\d+$/.test(String(s || ""))) return s ? '<span class="streak-pill">' + esc(s) + "</span>" : "";
    var k = s.charAt(0);
    return '<span class="streak-pill ' + (k === "W" ? "w" : k === "L" ? "l" : "") + '">' + esc(s) + " streak</span>";
  }
  function kpiCard(label, value, cls, sub) {
    return '<div class="kpi-card"><span>' + esc(label) + '</span><b class="' + (cls || "") + '">' + value + "</b>" + (sub ? "<small>" + sub + "</small>" : "") + "</div>";
  }
  function daysBetween(a, b) { var d = Math.round((Date.parse(b) - Date.parse(a)) / 864e5); return isFinite(d) ? d : null; }

  // Margin bars for the last games, green for wins and red for losses, with the opponent under each bar and the average drawn across.
  function collegeChartKey(list) {
    var v = list.slice(-12);
    if (v.length < 2) return "";
    return '<ol class="college-chart-key" aria-label="Games in the charts above">' + v.map(function (g, i) {
      return '<li><span class="ck-n">' + (i + 1) + '</span><span class="ck-name">' + esc((g[2] ? "" : "@ ") + g[1]) + '<small>' + esc(shortDay(g[0])) + '</small></span></li>';
    }).join("") + "</ol>";
  }

  function marginTrendChart(sport, list) {
    var v = list.slice(-12), n = v.length;
    if (n < 2) return "";
    var college = !!COLLEGE[sport];
    var W = 360, H0 = college ? 170 : 150, top = college ? 20 : 16, bot = college ? 46 : 26, ms = v.map(function (g) { return g[3] - g[4]; }), avg = mean(ms);
    var hi = Math.max.apply(null, ms.concat([0])), lo = Math.min.apply(null, ms.concat([0])), span = Math.max(hi - lo, 1);
    var y = function (m) { return top + (hi - m) / span * (H0 - top - bot); }, zero = y(0), w = W / n;
    var body = v.map(function (g, i) {
      var m = ms[i], a = y(Math.max(m, 0)), b = y(Math.min(m, 0));
      return '<rect x="' + (i * w + w * 0.18).toFixed(1) + '" y="' + a.toFixed(1) + '" width="' + (w * 0.64).toFixed(1) + '" height="' + Math.max(1.5, b - a).toFixed(1) + '" rx="2" class="' + (m > 0 ? "win" : m < 0 ? "loss" : "tie") + '"/>' +
        '<text class="mv" x="' + (i * w + w / 2).toFixed(1) + '" y="' + (m >= 0 ? a - 4 : b + 11).toFixed(1) + '">' + (m > 0 ? "+" : m < 0 ? "−" : "") + Math.abs(m) + "</text>" +
        '<text class="op" x="' + (i * w + w / 2).toFixed(1) + '" y="' + (H0 - 8) + '">' + (college ? String(i + 1) : esc((g[2] ? "" : "@") + g[1]).slice(0, 7)) + "</text>";
    }).join("");
    return '<svg class="trend-chart margin-trend' + (college ? " college-trend" : "") + '" viewBox="0 0 ' + W + " " + H0 + '" role="img" aria-label="Scoring margin in the last ' + n + " games, oldest on the left: " + ms.join(", ") + '">' + body +
      '<line class="zero" x1="0" x2="' + W + '" y1="' + zero.toFixed(1) + '" y2="' + zero.toFixed(1) + '"/>' +
      '<line class="avg" x1="0" x2="' + W + '" y1="' + y(avg).toFixed(1) + '" y2="' + y(avg).toFixed(1) + '"/></svg>' +
      '<p class="chart-key"><span><i class="k-win"></i>Win</span><span><i class="k-loss"></i>Loss</span><span><i class="k-avg"></i>Average margin ' + (avg > 0 ? "+" : avg < 0 ? "−" : "") + fixed(Math.abs(avg), 1) + '</span></p>' +
      '<p class="muted small">Last ' + n + " games, oldest on the left. @ means on the road.</p>";
  }
  // Points scored and points allowed in each of the last games.
  function scoringTrendChart(sport, list) {
    var v = list.slice(-12), n = v.length;
    if (n < 2) return "";
    var college = !!COLLEGE[sport];
    var W = 360, H = 160, top = 14, bot = 26, left = college ? 32 : 24, pf = v.map(function (g) { return g[3]; }), pa = v.map(function (g) { return g[4]; });
    var hi = Math.max.apply(null, pf.concat(pa)) || 1, lo = Math.min(0, Math.min.apply(null, pf.concat(pa)));
    var x = function (i) { return college ? left + (i + 0.5) * (W - left) / n : left + (n === 1 ? 0 : i * (W - left - 8) / (n - 1)); }, y = function (s) { return top + (hi - s) / Math.max(hi - lo, 1) * (H - top - bot); };
    function line(arr, cls) { return '<polyline class="' + cls + '" points="' + arr.map(function (s, i) { return x(i).toFixed(1) + "," + y(s).toFixed(1); }).join(" ") + '"/>' + arr.map(function (s, i) { return '<circle class="' + cls + '" cx="' + x(i).toFixed(1) + '" cy="' + y(s).toFixed(1) + '" r="3"/>'; }).join(""); }
    var ticks = [hi, Math.round((hi + lo) / 2), lo].map(function (t) { return '<text class="ax" x="' + (left - 4) + '" y="' + (y(t) + 3).toFixed(1) + '">' + t + '</text><line class="grid" x1="' + left + '" x2="' + W + '" y1="' + y(t).toFixed(1) + '" y2="' + y(t).toFixed(1) + '"/>'; }).join("");
    var labels = v.map(function (g, i) { return college ? '<text class="op" x="' + x(i).toFixed(1) + '" y="' + (H - 8) + '">' + (i + 1) + "</text>" : n > 8 && i % 2 ? "" : '<text class="op" x="' + x(i).toFixed(1) + '" y="' + (H - 8) + '">' + esc((g[2] ? "" : "@") + g[1]).slice(0, 6) + "</text>"; }).join("");
    var unit = unitOf(sport), dg = points(sport) ? 1 : 2;
    return '<svg class="trend-chart score-trend' + (college ? " college-trend" : "") + '" viewBox="0 0 ' + W + " " + H + '" role="img" aria-label="' + esc(unit) + " scored and allowed in the last " + n + ' games">' + ticks + line(pf, "pf") + line(pa, "pa") + labels + "</svg>" +
      '<p class="chart-key"><span><i class="k-pf"></i>Scored (avg ' + fixed(mean(pf), dg) + ')</span><span><i class="k-pa"></i>Allowed (avg ' + fixed(mean(pa), dg) + ')</span></p>' +
      '<p class="muted small">Combined ' + esc(unit) + " per game over these " + n + ": " + fixed(mean(pf.map(function (s, i) { return s + pa[i]; })), dg) + ".</p>";
  }

  function nextGameCard(sport, abbr, title) {
    var list = teamGamesFor(sport, abbr).filter(function (g) { return !isFinal(g); });
    var g = list.filter(function (x) { return !x.past; })[0] || list[0];
    if (!g) return "";
    var a = canonTeam(sport, abbr), home = canonTeam(sport, g.home.abbr) === a, opp = home ? g.away : g.home, p = g.proj || {}, n = numbers(g), live = started(g) && !isFinal(g);
    var mine = home ? p.home_score : p.away_score, theirs = home ? p.away_score : p.home_score;
    return "<h2>" + esc(title || (live ? "Playing now" : "Next game")) + '</h2><section class="card next-game" data-game="' + esc(gameKey(g)) + '"><div class="ng-top">' + sportTag(sport, g) + "<span>" + esc(live ? "Live" : when0(g)) + "</span></div>" +
      '<div class="ng-teams">' + teamLink(sport, g.away.abbr, matchLogo(g, g.away, "row-logo") + "<b>" + esc(nick(sport, g.away)) + "</b>", "ng-team") + '<span class="ng-at">' + (g.neutral ? "vs" : "@") + "</span>" + teamLink(sport, g.home.abbr, matchLogo(g, g.home, "row-logo") + "<b>" + esc(nick(sport, g.home)) + "</b>", "ng-team") + "</div>" +
      '<p class="muted small">' + (home ? (g.neutral ? "Neutral site" : "Home") : g.neutral ? "Neutral site" : "On the road") + " against " + esc(nick(sport, opp)) + (num(mine) && num(theirs) ? " · projected " + esc(nick(sport, home ? g.home : g.away)) + " " + fixed(mine, 1) + ", " + esc(nick(sport, opp)) + " " + fixed(theirs, 1) : "") +
      (num(n.line) ? " · line " + esc(favLine(g, n.line)) : "") + (num(n.tline) ? " · total " + lineFmt(n.tline) : "") + "</p>" +
      '<button type="button" class="btn primary" data-act="note" data-id="' + esc(gameKey(g)) + '">Open game page</button></section>';
  }

  // Players tied to a team: the published player stats plus anyone on today's availability report or model notes.
  function teamRoster(sport, abbr) {
    var page = teamPageOf(sport, abbr), rows = [], seen = {};
    ((page && page.players) || []).forEach(function (p) {
      // Only merge spelling variants; distinct players can share abbreviated NHL names.
      var duplicate = rows.filter(function (r) {
        return r.name !== p.name && playerBase(r.name) === playerBase(p.name) && nameMatch(r.name, p.name) &&
          !(r.p.player_id && p.player_id && r.p.player_id !== p.player_id);
      })[0];
      if (duplicate) {
        var preferred = playerSuffix(p.name) && !playerSuffix(duplicate.name) ? p.name : duplicate.name;
        if ((p.gp || 0) > (duplicate.p.gp || 0)) duplicate.p = p;
        duplicate.name = preferred;
        return;
      }
      seen[slug(p.name)] = rows.length;
      rows.push({ name: p.name, pos: p.pos || "", p: p, status: null });
    });
    function addStatus(name, label, group, detail) {
      var hit = findNamed(rows, name, "name");
      if (!hit) {
        var extra = findNamed((page && page.extra_players) || [], name, "name");
        if (extra) {
          hit = { name: extra.name, pos: extra.pos || "", p: extra, status: null, extra: true };
          rows.push(hit);
        }
      }
      if (hit) { if (!hit.status) { hit.status = label; hit.group = group; hit.detail = detail; } return; }
      if (seen["x:" + slug(name)] != null) return;
      seen["x:" + slug(name)] = 1;
      rows.push({ name: name, pos: "", p: null, status: label, group: group, detail: detail, extra: true });
    }
    teamGamesFor(sport, abbr).forEach(function (g) {
      availabilityReport(g).forEach(function (r) { if (canonTeam(sport, r.team) === canonTeam(sport, abbr) && r.group !== "available") addStatus(r.player, r.label + (/opted out/i.test(r.detail || "") ? " · Bowl opt-out" : ""), r.group, r.detail); });
      (g.drivers || []).forEach(function (d) { var p = typeof d === "string" ? driverPlayer(d) : null; if (p && canonTeam(sport, p.team) === canonTeam(sport, abbr)) addStatus(p.name, p.kind === "goalie" ? "Goalie · " + p.note : p.note.split(",")[0], p.kind === "goalie" ? "goalie" : /^out|injured/i.test(p.note) || p.kind === "injury" && /^OUT/.test(d) ? "out" : "uncertain", ""); });
      var all = state.props && state.props.games && state.props.games[gameKey(g)];
      if (all) Object.keys(all).forEach(function (n) {
        if (canonTeam(sport, all[n].team) !== canonTeam(sport, abbr)) return;
        var hit = findNamed(rows, n, "name");
        if (!hit) {
          var extra = findNamed((page && page.extra_players) || [], n, "name");
          if (extra) {
            hit = { name: extra.name, pos: extra.pos || "", p: extra, status: null, extra: true };
            rows.push(hit);
          }
        }
        if (hit) {
          hit.props = true;
          if (hit.p && hit.name !== n) hit.full = playerSuffix(hit.name) && !playerSuffix(n) && playerBase(hit.name) === playerBase(n) ? hit.name : n;
        }
        else if (seen["x:" + slug(n)] == null) { seen["x:" + slug(n)] = 1; rows.push({ name: n, pos: "", p: null, props: true, extra: true }); }
      });
    });
    return rows;
  }
  function rosterBlock(sport, abbr) {
    var extra = profilePlayers(sport, abbr);
    if (extra) return extra;
    var rows = teamRoster(sport, abbr), file = state.teamFiles[sport];
    if (!rows.length) {
      if (!file) return "<h2>Players</h2><div class=\"empty\">Loading players…</div>";
      return "<h2>Players</h2><section class=\"card\"><p class=\"muted small\">No player stats or availability notes are published for this team yet.</p></section>";
    }
    var flagged = rows.filter(function (r) { return r.status; });
    var html = "";
    if (flagged.length) html += '<h3>Injury and availability watch</h3><ul class="roster-list watch">' + flagged.map(function (r) { return rosterRow(sport, abbr, r); }).join("") + "</ul>";
    var rest = rows.filter(function (r) { return !r.status; });
    if (rest.length) html += (flagged.length ? "<h3>Everyone else listed</h3>" : "") + '<ul class="roster-list">' + rest.map(function (r) { return rosterRow(sport, abbr, r); }).join("") + "</ul>";
    return "<h2>Players</h2><section class=\"card\">" + html + '<p class="muted small">Tap a player for their page.' + (file && file.data && file.data.players_through ? " Player stats through " + (/^Week/.test(file.data.players_through) ? file.data.players_through.toLowerCase() : esc(shortDay(file.data.players_through))) + "." : "") + "</p></section>";
  }
  function rosterRow(sport, abbr, r) {
    var main = "", s = r.p && r.p.stats, keys = (TEAM_STATS[sport] || []).filter(function (k) { return s && s[k[0]] && k[0] !== "min" && k[0] !== "toi" && k[0] !== "tgt"; });
    if (keys.length) { var k = keys[0]; main = fixed(s[k[0]][0], 1) + " " + TEAM_WORDS[k[0]]; }
    var bits = [r.pos, r.p ? r.p.gp + " games" : "", main, r.props ? "prop posted today" : ""].filter(Boolean).join(" · ");
    return '<li>' + playerLink(sport, abbr, r.full || r.name, playerPicture(sport, abbr, r.full || r.name) + '<span class="rl-text"><b>' + esc(r.full || r.name) + "</b><small>" + esc(bits) + "</small></span>", "roster-link", true) +
      (r.status ? '<span class="availability-tag ' + (r.group === "out" ? "out" : r.group === "uncertain" ? "uncertain" : "") + '">' + esc(r.status) + "</span>" : "") + "</li>";
  }

  // ----- Extra display-only profiles: college, soccer and MLB players, and UFC fight history -----
  var profileFiles = Object.create(null);
  var PROFILE_PHOTOS = { ncaab: "mens-college-basketball", ncaaf: "college-football", mlb: "mlb", soccer: "soccer" };
  function profileAbbr(sport, abbr) {
    return sport === "soccer" || sport === "ufc" ? String(abbr || "") : canonTeam(sport, abbr);
  }
  function profileFile(sport, abbr) {
    var h = 0, a = String(abbr || "");
    for (var i = 0; i < a.length; i++) h = (h * 31 + a.charCodeAt(i)) % 8;
    return "teams/profiles/" + sport + "-" + h + ".json";
  }
  function loadProfileExtras() {
    if (state.view !== "team" || !state.team) return;
    var sport = state.team.sport;
    if (["ncaab", "ncaaf", "mlb", "soccer", "ufc"].indexOf(sport) < 0) return;
    var file = profileFile(sport, profileAbbr(sport, state.team.abbr)), now = Date.now(), had = profileFiles[file];
    if (!state.automationUrl || (had && (had.busy || now - had.at < (interval || 15 * 60 * 1000)))) return;
    profileFiles[file] = { busy: true, at: now, data: had ? had.data : null };
    getJSON(state.automationUrl.replace("dashboard.json", file)).then(function (x) {
      var valid = x && x.sport === sport && x.teams && typeof x.teams === "object";
      profileFiles[file] = { busy: false, at: Date.now(), data: valid ? x : (had && had.data) || null };
      if (state.view === "team" && state.team && state.team.sport === sport) scheduleRender();
    }).catch(function () {
      profileFiles[file] = { busy: false, at: Date.now(), data: (had && had.data) || null };
    });
  }
  function profileExtra(sport, abbr) {
    var a = profileAbbr(sport, abbr), f = profileFiles[profileFile(sport, a)];
    var x = f && f.data && f.data.teams && f.data.teams[a];
    if (!x) return null;
    var tf = state.teamFiles[sport], page = tf && tf.data && tf.data.teams && tf.data.teams[a];
    if (page) {
      var expected = sport === "ufc" ? page.athlete_id : sport === "soccer" ? page.team_id : null;
      if (expected && String(expected) !== String(x.id)) return null;
      if (PROFILE_PHOTOS[sport] && sport !== "soccer" && tf.data.season && x.season && Number(tf.data.season) !== Number(x.season)) return null;
    }
    return x;
  }
  function profilePlayerRow(sport, p, status) {
    var words = String(p.name || "").trim().split(/\s+/);
    var ini = (words[0] || "").charAt(0) + (words.length > 1 ? words[words.length - 1].charAt(0) : "");
    var own = ownImage(sport, p.name, "own-img face");
    var url = p.photo && /^\d+$/.test(String(p.id || "")) && PROFILE_PHOTOS[sport] ?
      "https://a.espncdn.com/i/headshots/" + PROFILE_PHOTOS[sport] + "/players/full/" + p.id + ".png" : "";
    var img = own || remoteImage(url, "own-img face");
    var bits = [p.pos, p.jersey != null && p.jersey !== "" ? "#" + p.jersey : "", COLLEGE[sport] ? p.class : ""].filter(Boolean).join(" · ");
    return '<li><span class="profile-player"><span class="media-icon player-media" aria-hidden="true"><span class="player-badge" style="background:#334766;border-color:#8FA6C6;color:#fff">' + esc(ini.toUpperCase()) + "</span>" + img + '</span><span class="rl-text"><b>' + esc(p.name) + "</b>" +
      (bits ? "<small>" + esc(bits) + "</small>" : "") + (p.stats ? '<span class="profile-player-stats">' + esc(p.stats) + "</span>" : "") + "</span></span>" +
      (status && status.status ? '<span class="availability-tag ' + (status.group === "out" ? "out" : status.group === "uncertain" ? "uncertain" : "") + '">' + esc(status.status) + "</span>" : "") + "</li>";
  }
  function profilePlayers(sport, abbr) {
    if (!PROFILE_PHOTOS[sport]) return "";
    var x = profileExtra(sport, abbr);
    if (!x || !Array.isArray(x.players) || !x.players.length) return "";
    var players = x.players.filter(function (p) { return p && p.name; });
    if (!players.length) return "";
    var notes = sport === "soccer" ? [] : teamRoster(sport, abbr);
    var row = function (p) { return profilePlayerRow(sport, p, findNamed(notes, p.name, "name")); };
    var first = players.slice(0, 5), rest = players.slice(5), openKey = "profiles:" + sport + ":" + abbr;
    var html = "<h2>" + (x.ranked ? "Key players" : "Players") + '</h2><section class="card profile-players"><ul class="roster-list">' + first.map(row).join("") + "</ul>";
    if (rest.length) {
      html += '<details class="profile-more"' + (state.open[openKey] ? " open" : "") + ' data-profile-more="' + esc(openKey) + '"><summary>Show ' + rest.length + ' more players</summary><ul class="roster-list">' + rest.map(row).join("") + "</ul></details>";
    }
    var other = notes.filter(function (r) {
      return (r.status || r.props) && !findNamed(players, r.name, "name");
    });
    if (other.length) html += '<h3>Other players and availability</h3><ul class="roster-list">' + other.map(function (r) { return rosterRow(sport, abbr, r); }).join("") + "</ul>";
    var season = x.season ? (sport === "ncaab" ? (Number(x.season) - 1) + "–" + String(x.season).slice(-2) : String(x.season)) : "";
    var detail = [];
    if (sport === "soccer") {
      if (x.competition) detail.push(x.competition);
      if (season && x.competition !== "MLS") season = season + "–" + String(Number(x.season) + 1).slice(-2);
    }
    if (season) detail.push(season + " season");
    var note = x.ranked ? (sport === "ncaab" ? "Per-game averages. " : "Season totals. ") : "From the current roster. ";
    html += '<p class="muted small">' + esc(note + (detail.length ? detail.join(" · ") + ". " : "") + "Source: ESPN.") + "</p></section>";
    return html;
  }
  if (typeof document !== "undefined" && document.addEventListener) {
    document.addEventListener("toggle", function (ev) {
      var el = ev.target;
      if (el && el.getAttribute && el.hasAttribute && el.hasAttribute("data-profile-more")) state.open[el.getAttribute("data-profile-more")] = !!el.open;
    }, true);
  }
  function profileDate(d) {
    try { return new Intl.DateTimeFormat("en-US", { timeZone: "UTC", month: "short", day: "numeric", year: "numeric" }).format(new Date(d + "T12:00:00Z")); }
    catch (e) { return String(d || ""); }
  }
  function fighterHistory(fights) {
    var file = state.teamFiles.ufc, teams = file && file.data && file.data.teams || {};
    var list = fights.slice().sort(function (a, b) { return String(b.date).localeCompare(String(a.date)); });
    return '<h2>Fight history</h2><section class="card"><ul class="fight-history">' + list.map(function (f) {
      var opp = Object.keys(teams).filter(function (k) { return f.opponent_id && String(teams[k].athlete_id) === String(f.opponent_id); })[0];
      var name = opp ? '<span class="tap-team" role="link" tabindex="0" data-act="team" data-k="ufc" data-id="' + esc(opp) + '">' + esc(f.opponent) + "</span>" : esc(f.opponent);
      var r = f.result || "", cls = r === "W" ? "w" : r === "L" ? "l" : "";
      var label = r === "W" ? "Win" : r === "L" ? "Loss" : r === "D" ? "Draw" : r === "NC" ? "No contest" : "Final";
      var detail = [f.method, f.round ? "Round " + f.round : ""].filter(Boolean).join(" · ");
      return '<li><span class="fight-result ' + cls + '" aria-label="' + esc(label) + '">' + esc(r || "–") + '</span><div><b>' + name + "</b><small>" + esc([profileDate(f.date), f.event].filter(Boolean).join(" · ")) + "</small>" +
        (detail ? '<span class="fight-method">' + esc(detail) + "</span>" : "") + "</div></li>";
    }).join("") + '</ul><p class="muted small">Last ' + list.length + (list.length === 1 ? " fight" : " fights") + ", newest first. Source: ESPN.</p></section>";
  }

  function renderUfcFighter(abbr) {
    var file = state.teamFiles.ufc, page = file && file.data && file.data.teams && file.data.teams[abbr];
    var summary = (((state.teams || {}).sports || {}).ufc || { teams: [] }).teams.filter(function (x) { return x.abbr === abbr; })[0];
    var matchGame = games().concat((state.data || {}).recent || []).filter(function (g) { return isUfc(g.sport) && (g.away.abbr === abbr || g.home.abbr === abbr); })[0];
    var fromCard = matchGame ? (matchGame.away.abbr === abbr ? matchGame.away : matchGame.home) : null;
    var f = Object.assign({}, summary || {}, fromCard || {}, page || {});
    var name = f.name || abbr, st = f.stats || {};
    var bioBits = [
      f.weight_class || (matchGame && matchGame.ufc && matchGame.ufc.weight_class),
      f.stance,
      f.height ? "Ht " + f.height : "",
      f.reach ? "Reach " + f.reach : "",
      num(f.age) ? "Age " + f.age : "",
      f.country
    ].filter(Boolean);
    var html = backBar(sportTag("ufc")) +
      '<section class="card hero-card"><div class="hero-head">' + fighterAvatar(f, true) + '<div><div class="hero-tags">' + sportTag("ufc") + (f.record ? '<span class="gtag">' + esc(f.record) + "</span>" : "") + "</div><h1>" + esc(name) + "</h1>" +
      (f.nickname ? '<p class="muted">“' + esc(f.nickname) + "”</p>" : "") +
      (bioBits.length ? '<div class="ufc-bio-chips">' + bioBits.map(function (b) { return '<span class="ufc-bio-chip">' + esc(b) + "</span>"; }).join("") + "</div>" : "") +
      "</div></div>";
    var metricItems = [
      ["Sig. strikes / min", num(st.strikeLPM) ? fixed(st.strikeLPM, 2) : null],
      ["Strike accuracy", num(st.strikeAccuracy) ? fixed(st.strikeAccuracy, 1) + "%" : null],
      ["Takedown accuracy", num(st.takedownAccuracy) ? fixed(st.takedownAccuracy, 1) + "%" : null],
      ["Takedowns / 15m", num(st.takedownAvg) ? fixed(st.takedownAvg, 2) : null],
      ["Submissions / 15m", num(st.submissionAvg) ? fixed(st.submissionAvg, 2) : null],
      ["KO / TKO win %", (num(st.koPercentage) || num(st.tkoPercentage)) ? fixed((st.koPercentage || 0) + (st.tkoPercentage || 0), 0) + "%" : null]
    ].filter(function (x) { return x[1] != null; });
    if (metricItems.length) {
      html += '<div class="ufc-stat-grid">' + metricItems.map(function (x) { return '<div class="ufc-stat-box"><span>' + esc(x[0]) + "</span><b>" + esc(x[1]) + "</b></div>"; }).join("") + "</div>";
    }
    html += "</section>";
    var nextBout = games().filter(function (g) { return isUfc(g.sport) && !isFinal(g) && (g.away.abbr === abbr || g.home.abbr === abbr); })[0];
    if (nextBout) {
      var opp = nextBout.away.abbr === abbr ? nextBout.home : nextBout.away;
      var n = numbers(nextBout), myWin = num(n.win) ? (nextBout.home.abbr === abbr ? n.win : 1 - n.win) : null;
      html += '<h2>Upcoming bout</h2><section class="card"><p><b>' + esc(name) + " vs " + esc(opp.name || opp.abbr) + "</b> · " + esc((nextBout.ufc || {}).event_name || "UFC") + "</p>" +
        '<p class="muted small">' + esc(when0(nextBout)) + (myWin != null ? " · Russdex win chance: " + pct(myWin, 0) : "") + "</p>" +
        '<p><button type="button" class="btn" data-act="note" data-id="' + esc(gameKey(nextBout)) + '">Open fight page</button></p></section>';
    }
    var history = profileExtra("ufc", abbr);
    if (history && Array.isArray(history.fights) && history.fights.length) {
      var fights = history.fights.slice();
      var latest = fights.map(function (f) { return f.date; }).sort().slice(-1)[0];
      // A finished bout can reach the board before the saved fight history refreshes.
      ((state.data || {}).recent || []).concat((state.data || {}).slate || []).forEach(function (g) {
        if (!isUfc(g.sport) || !g.result || !g.away || !g.home || (g.away.abbr !== abbr && g.home.abbr !== abbr)) return;
        var side = g.away.abbr === abbr ? "away" : "home", other = side === "away" ? "home" : "away";
        var id = String(g.event_id || ""), day = etDay(g.start_utc);
        if (!day || day <= latest || fights.some(function (f) { return String(f.id) === id || f.date === day; })) return;
        var mine = g.result[side + "_score"], theirs = g.result[other + "_score"];
        if (!num(mine) || !num(theirs) || mine === theirs) return;
        fights.push({ id: id, date: day, opponent: g[other].name || g[other].abbr, opponent_id: g[other].athlete_id || "",
          result: mine > theirs ? "W" : "L", event: (g.ufc || {}).event_name || "", method: g.result.method || "", round: g.result.round || null });
      });
      fights.sort(function (a, b) { return String(b.date).localeCompare(String(a.date)); });
      return html + fighterHistory(fights.slice(0, 5));
    }
    var log = (page && Array.isArray(page.games) ? page.games : []).slice().reverse();
    if (log.length) {
      html += '<h2>Recent UFC bouts</h2><section class="card"><div class="table-scroll"><table class="data log"><thead><tr><th>Date</th><th>Opponent</th><th>Result</th><th>Round</th></tr></thead><tbody>' +
        log.map(function (r) {
          var won = r[3] > r[4], draw = r[3] === r[4];
          return "<tr><td>" + esc(shortDay(r[0])) + '</td><td class="opp-cell" data-act="team" data-k="ufc" data-id="' + esc(r[1]) + '" role="link" tabindex="0">vs ' + esc(r[1]) + '</td><td><b class="' + (won ? "up" : draw ? "" : "down") + '">' + (won ? "W" : draw ? "D" : "L") + "</b></td><td>" + (r[6] ? "R" + r[6] + (r[7] ? " " + esc(r[7]) : "") : esc(r[5] || "Final")) + "</td></tr>";
        }).join("") + "</tbody></table></div></section>";
    }
    return html;
  }
  var SOCCER_COMPETITIONS = { "EPL": "Premier League", "La Liga": "La Liga", "Serie A": "Serie A", "Bundesliga": "Bundesliga", "Ligue 1": "Ligue 1", "MLS": "MLS", "UCL": "Champions League" };
  function soccerClubCompetitions(abbr, base, page) {
    var comps = {}, fields = ["record", "rank", "gp", "wins", "draws", "losses", "gf", "ga", "gd", "points", "ppg"];
    function copy(src, code, name) {
      var out = { league_code: code, league_name: name || SOCCER_COMPETITIONS[code] || code };
      fields.forEach(function (f) { if (src[f] !== undefined) out[f] = src[f]; });
      if (!num(out.points) && num(src.pts)) out.points = src.pts;
      return out;
    }
    var all = games().concat((state.data || {}).recent || []).filter(function (g) {
      return isSoccer(g.sport) && g.away && g.home && (g.away.abbr === abbr || g.home.abbr === abbr);
    });
    // Older finished cards can carry older standings; prefer the entry with more matches played.
    all.forEach(function (g) {
      var sc = g.soccer || {}, code = sc.league_code, t = g.away.abbr === abbr ? g.away : g.home;
      if (!code || !SOCCER_COMPETITIONS[code]) return;
      if (!t.record && !(num(t.gp) && t.gp > 0) && !t.rank) return;
      var old = comps[code];
      if (!old || (t.gp || 0) > (old.gp || 0)) comps[code] = copy(t, code, sc.league_name);
    });
    var baseCode = base.league_code;
    if (baseCode && (page || base.record || base.rank || base.gp)) comps[baseCode] = copy(base, baseCode, base.league_name);
    var log = page && Array.isArray(page.games) ? page.games : [];
    log.forEach(function (r) {
      var code = r[5];
      if (code && !comps[code]) comps[code] = { league_code: code, league_name: SOCCER_COMPETITIONS[code] || code };
    });
    if (page && page.competitions) Object.keys(page.competitions).forEach(function (code) {
      var published = page.competitions[code];
      if (published && (published.gp !== undefined || !comps[code])) comps[code] = Object.assign({}, published);
      else if (published && published.games) comps[code] = Object.assign({}, comps[code], { games: published.games });
    });
    Object.keys(comps).forEach(function (code) {
      if (!Array.isArray(comps[code].games)) comps[code].games = log.filter(function (r) { return (r[5] || baseCode) === code; });
    });
    var keys = Object.keys(comps).sort(function (a, b) { return (a === "UCL" ? 1 : 0) - (b === "UCL" ? 1 : 0); });
    var domestic = keys.filter(function (k) { return k !== "UCL" && SOCCER_COMPETITIONS[k]; })[0];
    return { comps: comps, keys: keys, initial: domestic || (comps[baseCode] ? baseCode : keys[0]) || baseCode || "Soccer" };
  }

  function renderSoccerClub(abbr) {
    var file = state.teamFiles.soccer, page = file && file.data && file.data.teams && file.data.teams[abbr];
    var summary = (((state.teams || {}).sports || {}).soccer || { teams: [] }).teams.filter(function (x) { return x.abbr === abbr; })[0];
    var matchGame = games().concat((state.data || {}).recent || []).filter(function (g) { return isSoccer(g.sport) && (g.away.abbr === abbr || g.home.abbr === abbr); })[0];
    var fromCard = matchGame ? (matchGame.away.abbr === abbr ? matchGame.away : matchGame.home) : null;
    var c = Object.assign({}, summary || {}, fromCard || {}, page || {});
    var name = c.name || abbr;
    var competitionData = soccerClubCompetitions(abbr, Object.assign({}, summary || {}, page || {}), page);
    var chosen = (state.soccerClubLeague || {})[abbr];
    var lgCode = competitionData.comps[chosen] ? chosen : competitionData.initial;
    var selectedComp = competitionData.comps[lgCode];
    if (selectedComp) {
      ["record", "rank", "gp", "wins", "draws", "losses", "gf", "ga", "gd", "points", "pts", "ppg", "form"].forEach(function (f) { delete c[f]; });
      Object.assign(c, selectedComp);
    }
    var lgName = selectedComp ? selectedComp.league_name : c.league_name || (matchGame && matchGame.soccer && matchGame.soccer.league_name) || "";
    var pts = num(c.points) ? c.points : num(c.pts) ? c.pts : null;
    var html = backBar(sportTag("soccer")) +
      '<section class="card hero-card"><div class="hero-head">' + clubCrest(c, true) + '<div><div class="hero-tags">' + sportTag("soccer") + '<span class="sc-lg-pill">' + soccerLeagueLogo(lgCode) + esc(lgCode) + "</span>" + (c.rank ? '<span class="gtag">#' + esc(c.rank) + " in table</span>" : "") + (c.record ? '<span class="gtag">' + esc(c.record) + "</span>" : "") + "</div><h1>" + esc(name) + "</h1>" +
      (lgName ? '<p class="muted">' + esc(lgName) + "</p>" : "") + "</div></div>";
    var stats = [
      ["Points", pts != null ? String(pts) : null],
      ["Points / game", num(c.ppg) ? fixed(c.ppg, 2) : null],
      ["Goals for", num(c.gf) ? String(c.gf) : null],
      ["Goals against", num(c.ga) ? String(c.ga) : null],
      ["Goal diff", num(c.gd) ? (c.gd > 0 ? "+" : "") + c.gd : null],
      ["Matches played", num(c.gp) && c.gp > 0 ? String(c.gp) : null]
    ].filter(function (x) { return x[1] != null; });
    if (competitionData.keys.length > 1) {
      html += '<div class="club-competitions" role="group" aria-label="Competition">' + competitionData.keys.map(function (code) {
        return '<button type="button" class="pill' + (code === lgCode ? " active" : "") + '" data-act="soccer-club-league" data-id="' + esc(abbr) + '" data-k="' + esc(code) + '" aria-pressed="' + (code === lgCode) + '">' + esc(competitionData.comps[code].league_name) + "</button>";
      }).join("") + "</div>";
    }
    if (stats.length) {
      html += '<div class="ufc-stat-grid">' + stats.map(function (x) { return '<div class="ufc-stat-box"><span>' + esc(x[0]) + "</span><b>" + esc(x[1]) + "</b></div>"; }).join("") + "</div>";
    } else if (selectedComp) html += '<p class="muted small">Standings for this competition aren\'t published yet.</p>';
    html += "</section>";
    var rawLog = selectedComp ? selectedComp.games : (page && Array.isArray(page.games) ? page.games : []);
    var formChars = rawLog.length
      ? rawLog.slice(-5).map(function (r) { return r[3] > r[4] ? "W" : r[3] === r[4] ? "D" : "L"; })
      : String(c.form || "").replace(/[^WDL]/gi, "").toUpperCase().slice(-5).split("");
    if (formChars.length) {
      var l5 = rawLog.slice(-5);
      var fW = formChars.filter(function (ch) { return ch === "W"; }).length;
      var fD = formChars.filter(function (ch) { return ch === "D"; }).length;
      var fL = formChars.filter(function (ch) { return ch === "L"; }).length;
      var fGf = l5.reduce(function (a, r) { return a + (Number(r[3]) || 0); }, 0);
      var fGa = l5.reduce(function (a, r) { return a + (Number(r[4]) || 0); }, 0);
      html += '<section class="card form-card" aria-label="Recent form"><div class="form-line"><span>Recent form</span><span class="form-pills">' +
        formChars.map(function (ch) { return '<i class="fp ' + (ch === "W" ? "w" : ch === "D" ? "t" : "l") + '">' + ch + "</i>"; }).join("") +
        '</span></div><p class="muted small">Last ' + formChars.length + ": " + fW + "W–" + fD + "D–" + fL + "L" + (l5.length ? " · " + fGf + " scored · " + fGa + " allowed" : "") + "</p></section>";
    }
    var nextMatch = games().filter(function (g) { return isSoccer(g.sport) && !isFinal(g) && (g.away.abbr === abbr || g.home.abbr === abbr); })[0];
    var pubNext = page && page.next && page.next.opp_abbr ? page.next : null;
    if (nextMatch) {
      var isHome = nextMatch.home.abbr === abbr, p = nextMatch.proj || {};
      var myWin = isHome ? p.home_win_prob : p.away_win_prob;
      html += '<h2>Next fixture</h2><section class="card"><p><b>' + esc(nextMatch.away.short_name || nextMatch.away.name) + " @ " + esc(nextMatch.home.short_name || nextMatch.home.name) + "</b> · " + sportLogo("soccer", nextMatch) + esc((nextMatch.soccer || {}).league_code || "Soccer") + "</p>" +
        '<p class="muted small">' + esc(when0(nextMatch)) + (num(myWin) ? " · Russdex win chance: " + pct(myWin, 0) + (num(p.draw_prob) ? " (Draw " + pct(p.draw_prob, 0) + ")" : "") : "") + "</p>" +
        '<p><button type="button" class="btn" data-act="note" data-id="' + esc(gameKey(nextMatch)) + '">Open match page</button></p></section>';
    } else if (pubNext) {
      var nxWhen = pubNext.time_valid === false ? shortDay(pubNext.date) + " · Time TBD" : formatET(pubNext.date);
      html += '<h2>Next fixture</h2><section class="card next-fixture-card"><p><b>' + (pubNext.home ? "vs " : "@ ") + esc(pubNext.opp_name || pubNext.opp_abbr) + "</b> · " + soccerLeagueLogo(pubNext.league_code || lgCode) + esc(pubNext.league_code || lgCode) + "</p>" +
        '<p class="muted small">' + esc(nxWhen) + (pubNext.venue ? " · " + esc(pubNext.venue) : "") + "</p></section>";
    } else {
      html += '<h2>Next fixture</h2><section class="card"><p class="muted small">No fixture scheduled.</p></section>';
    }
    html += profilePlayers("soccer", abbr);
    var log = rawLog.slice().reverse();
    if (log.length) {
      html += '<h2>Recent matches</h2><section class="card"><div class="table-scroll"><table class="data log"><thead><tr><th>Date</th><th>Opponent</th><th>Score</th><th>Result</th><th>League</th></tr></thead><tbody>' +
        log.map(function (r) {
          var won = r[3] > r[4], draw = r[3] === r[4];
          return "<tr><td>" + esc(shortDay(r[0])) + '</td><td class="opp-cell" data-act="team" data-k="soccer" data-id="' + esc(r[1]) + '" role="link" tabindex="0">' + (r[2] ? "vs " : "@ ") + esc(r[1]) + "</td><td>" + r[3] + "–" + r[4] + '</td><td><b class="' + (won ? "up" : draw ? "" : "down") + '">' + (won ? "W" : draw ? "D" : "L") + "</b></td><td>" + esc(r[5] || lgCode) + "</td></tr>";
        }).join("") + "</tbody></table></div></section>";
    }
    return html;
  }
  function renderTeamPlus() {
    if (state.team && isUfc(state.team.sport)) return renderUfcFighter(state.team.abbr);
    if (state.team && isSoccer(state.team.sport)) return renderSoccerClub(state.team.abbr);
    var t = state.team, sport = t.sport, abbr = canonTeam(sport, t.abbr), me = teamStats(sport, abbr), T = state.teams && state.teams.sports && state.teams.sports[sport];
    var file = state.teamFiles[sport], page = teamPageOf(sport, abbr), dg = points(sport) ? 1 : 2, unit = unitOf(sport);
    me = teamPageForm(sport, abbr, me);
    var html = backBar('<button type="button" class="text-link" data-act="view" data-v="stats">All ' + sportLabel(sport) + " teams</button>");
    html += '<header class="team-head hero-head">' + teamBadge(sport, abbr) + '<div><div class="hero-tags">' + sportTag(sport) + (me && me.streak ? streakPill(me.streak) : "") + (me && num(me.rating) ? '<span class="rating-pill">Rating ' + (me.rating > 0 ? "+" : me.rating < 0 ? "−" : "") + fixed(Math.abs(me.rating), 1) + (num(me.place) && T ? " · #" + me.place + " of " + T.teams.length : "") + "</span>" : "") + "</div><h1>" + esc(me && me.name || abbr) + "</h1>";
    if (me) html += "<p>" + [esc(me.record), /^[WL]\d+$/.test(me.streak || "") ? (me.streak.charAt(0) === "W" ? "won " : "lost ") + (me.streak === "W1" || me.streak === "L1" ? "their last game" : me.streak.slice(1) + " straight") : ""].filter(Boolean).join(", ") + ".</p>" + (me.form_postseason ? '<p class="hero-sub">' + (sport === "mlb" || sport === "nba" || sport === "nfl" || sport === "nhl" ? "Record is regular season. Streak and recent form include the postseason." : "Streak and recent form include all games in the log.") + "</p>" : "") + (me.group ? '<p class="hero-sub">' + esc(me.group) + "</p>" : "");
    if (me && T) {
      var rank = function (f) { return place(1 + T.teams.filter(function (x) { return f(x) > f(me); }).length); };
      html += "<p>Scoring " + fixed(me.scored, dg) + " a game (" + rank(function (x) { return x.scored; }) + "), allowing " + fixed(me.allowed, dg) + " (" + rank(function (x) { return -x.allowed; }) + ").</p>";
    }
    if (me && num(me.rating) && T) html += "<p>We rate them " + fixed(Math.abs(me.rating), 1) + " points " + (me.rating < 0 ? "below" : "above") + " an average team, " + place(me.place) + " of " + T.teams.length + ".</p>";
    html += "</div></header>";
    html += nextGameCard(sport, abbr);
    if (!page) return html + '<div class="empty">' + (file && !file.data ? "Team trends couldn't load. Tap Refresh to try again." : file ? "No trends for this team yet." : "Loading trends…") + "</div>" + rosterBlock(sport, abbr);
    var list = page.games || [], N = weekly(sport) ? 5 : 10;
    if (list.length) {
      var all = teamSplit(list), lastN = teamSplit(list.slice(-N)), h = teamSplit(list.filter(function (g) { return g[2] === 1; })), rd = teamSplit(list.filter(function (g) { return !g[2]; }));
      var net = all.pf - all.pa, lastDate = list[list.length - 1][0], next = teamGamesFor(sport, abbr).filter(function (g) { return !isFinal(g); })[0];
      var rest = daysBetween(lastDate, next ? etDay(next.start_utc) : etDay(Date.now()));
      html += '<div class="kpi-grid">' +
        kpiCard("Scored / game", fixed(all.pf, dg), "", esc(unit)) +
        kpiCard("Allowed / game", fixed(all.pa, dg), "", esc(unit)) +
        kpiCard("Net margin", (net > 0 ? "+" : net < 0 ? "−" : "") + fixed(Math.abs(net), dg), net > 0 ? "up" : net < 0 ? "down" : "", "per game") +
        kpiCard("Home", esc(me && me.home || wlp([h.w, h.l, h.t])), "", h.n ? (h.pf - h.pa > 0 ? "+" : h.pf - h.pa < 0 ? "−" : "") + fixed(Math.abs(h.pf - h.pa), dg) + " margin" : "") +
        kpiCard("Road", esc(me && me.road || wlp([rd.w, rd.l, rd.t])), "", rd.n ? (rd.pf - rd.pa > 0 ? "+" : rd.pf - rd.pa < 0 ? "−" : "") + fixed(Math.abs(rd.pf - rd.pa), dg) + " margin" : "") +
        kpiCard("Last " + Math.min(N, list.length), wlp([lastN.w, lastN.l, lastN.t]), "", fixed(lastN.pf, dg) + " scored · " + fixed(lastN.pa, dg) + " allowed") +
        '</div>';
      html += '<section class="card form-card"><div class="form-line"><span>Last 10</span>' + formPills(list, 10) + '</div><div class="form-line"><span>Last 5</span>' + formPills(list, 5) + "</div>" +
        (rest != null && rest >= 0 ? '<div class="form-line"><span>' + (next ? "Rest before next game" : "Days since last game") + "</span><b>" + rest + (rest === 1 ? " day" : " days") + "</b></div>" : "") + "</section>";
      var tr = teamTrends(sport, list);
      html += "<h2>What stands out</h2><section class=\"card\">" + (tr.length ? '<ul class="lines trends">' + tr.map(function (x) { return "<li><span><b>" + x[0] + "</b><small>" + x[1] + "</small></span></li>"; }).join("") + "</ul>" : "<p>Nothing unusual in their last " + N + " games.</p>") + '<p class="muted small">Trends say what happened. The line usually accounts for them already.</p></section>';
      html += '<h2>Trends</h2><section class="card"><h3>Scoring margin</h3>' + marginTrendChart(sport, list) + "<h3>" + titleCase(unit) + " scored vs. allowed</h3>" + scoringTrendChart(sport, list) + (COLLEGE[sport] ? collegeChartKey(list) : "") + "</section>";
      html += marginChart(sport, list).replace(/^/, '<section class="card"><h3>Margin vs. the spread</h3>') + "</section>";

      var lined = list.filter(function (g) { return num(g[6]); }).length;
      var fav = list.filter(function (g) { return points(sport) ? num(g[5]) && g[5] < 0 : num(g[7]) && g[7] < 0; }), dog = list.filter(function (g) { return points(sport) ? num(g[5]) && g[5] > 0 : num(g[7]) && g[7] > 0; }), money = !points(sport);
      var splits = [["Season", list], ["Last " + N, list.slice(-N)], ["Home", list.filter(function (g) { return g[2] === 1; })], ["Road", list.filter(function (g) { return !g[2]; })], ["Favorite", fav], ["Underdog", dog]].filter(function (x) { return x[1].length; });
      html += '<h2>Records</h2><section class="card"><table class="data splits"><thead><tr><th></th><th>W-L</th><th>' + (money ? "Bet return" : "Spread") + "</th><th>Over-under</th><th>+/−</th></tr></thead><tbody>" + splits.map(function (x) {
        var o = teamSplit(x[1]), d = o.pf - o.pa, roi = o.stake ? o.won / o.stake : null;
        return "<tr><td>" + x[0] + "</td><td>" + wlp([o.w, o.l, o.t]) + "</td><td" + (money && roi != null ? ' class="' + (roi > 0 ? "up" : "down") + '"' : "") + ">" + (money ? roi == null ? "–" : signedPct(roi, 0) : wlp(o.ats)) + "</td><td>" + wlp(o.ou) + "</td><td>" + (d > 0 ? "+" : d < 0 ? "−" : "") + fixed(Math.abs(d), dg) + "</td></tr>";
      }).join("") + '</tbody></table><p class="muted small">' + (money ? "Bet return is what the same bet on them to win every game would have made. " : "Spread is their record against the closing spread. ") + "Over-under is how often the over hit against the under." + (sport === "nhl" ? " Overtime losses count as losses." : "") + (me && num(me.played) && list.length > me.played ? " These include the postseason, so they won't match the standings record." : "") + "</p>" + (lined < list.length - 2 ? '<p class="warn-text small">We have odds for ' + lined + " of their " + list.length + " games so far. " + (COLLEGE[sport] ? "We began saving college lines on December 26, 2026." : "More load with each update.") + "</p>" : "") + "</section>";
    }
    if (page.players && page.players.length) html += teamPlayersLinked(sport, abbr, page.players, file.data.players_through);
    html += rosterBlock(sport, abbr);
    if (list.length) {
      var openAll = !!state.open["tg:" + sport + abbr], log = list.slice().reverse().slice(0, openAll ? 200 : 10), money2 = !points(sport);
      html += '<h2>Game log</h2><section class="card"><div class="table-scroll"><table class="data log"><thead><tr><th>Date</th><th>Opponent</th><th>Score</th><th>' + (money2 ? "Odds" : "Spread") + "</th><th>Total</th></tr></thead><tbody>" + log.map(function (g) {
        var m = g[3] - g[4], d = m + g[5], x = g[3] + g[4] - g[6], oa = oppAbbr(sport, g[1]);

        return "<tr><td>" + esc(shortDay(g[0])) + "</td><td" + (oa ? ' data-act="team" data-k="' + esc(sport) + '" data-id="' + esc(oa) + '" role="link" tabindex="0" class="opp-cell"' : "") + ">" + (g[2] === 2 ? "vs. " : g[2] ? "" : "at ") + esc(g[1]) + '</td><td><b class="' + (m > 0 ? "up" : m < 0 ? "down" : "") + '">' + (m > 0 ? "W" : m < 0 ? "L" : "T") + "</b> " + g[3] + "-" + g[4] + "</td><td>" + (money2 ? num(g[7]) ? american(g[7]) : "–" : num(g[5]) ? spreadFmt(g[5]) + " " + (d > 0 ? '<b class="up" role="img" aria-label="Covered">✓</b>' : d < 0 ? '<b class="down" role="img" aria-label="Did not cover">✗</b>' : "push") : "–") + "</td><td>" + (num(g[6]) ? lineFmt(g[6]) + " " + (x > 0 ? "over" : x < 0 ? "under" : "push") : "–") + "</td></tr>";
      }).join("") + '</tbody></table></div><p class="muted small">“at” means on the road and “vs.” a neutral site. Tap an opponent to open their team page.</p></section>' + (list.length > 10 ? '<button class="btn" type="button" data-act="open" data-id="tg:' + sport + esc(abbr) + '">' + (openAll ? "Show fewer" : "Show all " + list.length + " games") + "</button>" : "");
    }
    return html;
  }

  // Existing player-trends block, with each player's name turned into a link to their page.
  function teamPlayersLinked(sport, abbr, list, through) {
    var html = teamPlayers(sport, abbr, list, through);
    list.forEach(function (p) {
      var safe = esc(p.name);
      html = html.split("<b>" + safe + "</b>").join("<b>" + playerLink(sport, abbr, p.name, safe, "inline-player", false) + "</b>");
    });
    return html;
  }

  // ----- Player page -----
  function playerStatList(sport, tp, props) {
    var out = [], seen = {};
    (TEAM_STATS[sport] || []).forEach(function (k) { if (tp && tp.stats[k[0]]) { out.push(k); seen[k[0]] = 1; } });
    if (tp) Object.keys(tp.stats).forEach(function (k) { if (!seen[k]) { out.push([k, titleCase(TEAM_WORDS[k] || k)]); seen[k] = 1; } });
    if (props) Object.keys(props.stats || {}).forEach(function (k) { if (!seen[k]) { out.push([k, titleCase(statName(k) || TEAM_WORDS[k] || k)]); seen[k] = 1; } });
    return out;
  }
  function playerBars(v, avg, line) {
    var n = v.length, W = 340, H = 150, top = 18, bot = 20, ref = num(line) ? line : avg;
    var hi = Math.max.apply(null, v.concat([avg || 0], num(line) ? [line] : [])) || 1, w = W / n;
    var y = function (x) { return top + (1 - Math.max(0, x) / hi) * (H - top - bot); };
    var bars = v.map(function (x, i) {
      var cls = num(ref) ? (x > ref ? "over" : x < ref ? "under" : "push") : "plain";
      return '<rect x="' + (i * w + w * 0.18).toFixed(1) + '" y="' + y(x).toFixed(1) + '" width="' + (w * 0.64).toFixed(1) + '" height="' + Math.max(1.5, H - bot - y(x)).toFixed(1) + '" rx="2" class="' + cls + '"/>' +
        '<text x="' + (i * w + w / 2).toFixed(1) + '" y="' + (y(x) - 4).toFixed(1) + '">' + (Math.round(x * 10) / 10) + "</text>" +
        '<text class="op" x="' + (i * w + w / 2).toFixed(1) + '" y="' + (H - 5) + '">' + (i === n - 1 ? "latest" : "−" + (n - 1 - i)) + "</text>";
    }).join("");
    return '<svg class="trend-chart player-bars" viewBox="0 0 ' + W + " " + H + '" role="img" aria-label="Last ' + n + " games, oldest on the left: " + v.join(", ") + '">' + bars +
      (num(avg) ? '<line class="avg" x1="0" x2="' + W + '" y1="' + y(avg).toFixed(1) + '" y2="' + y(avg).toFixed(1) + '"/>' : "") +
      (num(line) ? '<line class="pline" x1="0" x2="' + W + '" y1="' + y(line).toFixed(1) + '" y2="' + y(line).toFixed(1) + '"/>' : "") + "</svg>";
  }
  function renderPlayer() {
    var pl = state.player, sport = pl.sport, team = canonTeam(sport, pl.team), file = state.teamFiles[sport];
    var tp = playerLogFor(sport, team, pl.name);
    var props = propsEntries(sport, team, pl.name), pe = props[0] || null, pp = pe && pe.p;
    if (!team && pp) team = canonTeam(sport, pp.team);
    var display = pe ? pe.name : tp ? tp.name : pl.name;
    if (tp && pe && playerBase(tp.name) === playerBase(pe.name) && playerSuffix(tp.name) && !playerSuffix(pe.name)) display = tp.name;
    var reports = playerReports(sport, team, pl.name).concat(pe && pe.name !== pl.name ? playerReports(sport, team, pe.name).filter(function (x) { return !playerReports(sport, team, pl.name).some(function (y) { return y.g === x.g && (y.r === x.r || y.d === x.d); }); }) : []);
    var me = teamStats(sport, team);
    var status = null, statusGroup = "", impact = "", notes = [];
    reports.forEach(function (x) {
      if (x.r && !status) { status = x.r.label + (/opted out/i.test(x.r.detail || "") ? " · Bowl opt-out" : ""); statusGroup = x.r.group; if (x.r.detail && !/opted out/i.test(x.r.detail)) notes.push(x.r.detail); if (x.r.position) notes.push(x.r.position); }
      if (x.d) {
        var pts = /([+-]?\d+(?:\.\d+)?)pts/.exec(x.d.note || "");
        if (pts && !impact) impact = (Number(pts[1]) > 0 ? "+" : Number(pts[1]) < 0 ? "−" : "") + fixed(Math.abs(Number(pts[1])), 1) + " pts";
        if (!status && x.d.kind !== "goalie") { status = x.d.kind === "injury" && /^OUT/.test(x.text) ? "Out" : x.d.note.split(",")[0]; statusGroup = status && /^out|injured/i.test(status) ? "out" : "uncertain"; }
        if (x.d.kind === "goalie") notes.push("Expected goalie (" + x.d.note + ")" + (num(x.d.gsax) ? ", GSAx/60 " + (x.d.gsax > 0 ? "+" : "") + fixed(x.d.gsax, 2) : ""));
      }
      if (x.adj) notes.push(x.adj.status === "estimated" ? "Availability adjustment: team scoring −" + fixed(x.adj.offense_loss, 1) + ", opponent scoring +" + fixed(x.adj.defense_loss, 1) + (x.adj.reason ? " (" + x.adj.reason + ")" : "") : "Listed, no extra scoring adjustment" + (x.adj.reason ? ": " + x.adj.reason : ""));
      if (x.r && x.r.scenario && num(x.r.scenario.p_out)) notes.push("Russdex estimates a " + pct(x.r.scenario.p_out, 0) + " chance he misses the game. " + scenarioImpact(x.g, x.r.scenario));
    });
    notes = notes.filter(function (x, i, a) { return x && a.indexOf(x) === i; });

    var html = backBar();
    html += '<header class="team-head hero-head player-hero">' + playerPicture(sport, team, display) + '<div><div class="hero-tags">' + sportTag(sport) +
      (status ? '<span class="availability-tag status-pill ' + (statusGroup === "out" ? "out" : statusGroup === "uncertain" ? "uncertain" : "") + '">' + esc(status) + (impact ? " · " + esc(impact) : "") + "</span>" : impact ? '<span class="availability-tag status-pill">Russdex impact ' + esc(impact) + "</span>" : "") + "</div><h1>" + esc(display) + "</h1>" +
      '<p class="hero-sub">' + (team ? teamLink(sport, team, teamBadge(sport, team, true) + "<span>" + esc(teamFullName(sport, team)) + "</span>", "inline-team", true) : "") + (tp && tp.pos ? " · " + esc(tp.pos) : "") + (tp ? " · <span class='nowrap'>" + tp.gp + " games played</span>" : "") + "</p></div></header>";
    if (notes.length) html += '<section class="card note-card"><ul class="lines">' + notes.map(function (x) { return "<li><span><small>" + esc(x) + "</small></span></li>"; }).join("") + "</ul></section>";

    var stats = playerStatList(sport, tp, pp), id = sport + ":" + team + ":" + pl.slug;
    var propKeys = pp ? Object.keys(pp.stats || {}) : [];
    var k = state.playerStat[id] || (propKeys.filter(function (x) { return stats.some(function (s) { return s[0] === x; }); })[0]) || (stats.filter(function (s) { return s[0] !== "min" && s[0] !== "toi" && s[0] !== "tgt"; })[0] || stats[0] || [])[0];
    if (stats.length && k) {
      if (stats.length > 1) html += '<div class="player-stats">' + statTabs(stats, k, "player-stat", id) + "</div>";
      var s = tp && tp.stats[k], pm = pp && pp.stats[k];
      var series = s && Array.isArray(s[1]) ? s[1].filter(num) : pm && Array.isArray(pm.l10) ? pm.l10.filter(num) : [];
      var season = s && num(s[0]) ? s[0] : null, l10 = series.length ? mean(series.slice(-10)) : null, l5 = series.length ? mean(series.slice(-5)) : null;
      var line = pm && num(pm.line) ? pm.line : null, word = TEAM_WORDS[k] || statName(k) || k;
      var trend = num(l5) && num(season) ? Math.round((l5 - season) * 10) / 10 : num(l5) && num(l10) ? Math.round((l5 - l10) * 10) / 10 : null;
      var arrow = trend == null ? "" : trend > 0 ? ' <span class="up" aria-label="up">▲</span>' : trend < 0 ? ' <span class="down" aria-label="down">▼</span>' : "";
      html += "<h2>" + esc(titleCase(word)) + '</h2><div class="kpi-grid">' +
        kpiCard("Season avg", num(season) ? fixed(season, 1) : "—", "", s ? "published season average" : "not published") +
        kpiCard("Last 10 avg", num(l10) ? fixed(l10, 1) : "—", "", series.length ? "last " + Math.min(10, series.length) + " logged games" : "") +
        kpiCard("Last 5 avg", num(l5) ? fixed(l5, 1) + arrow : "—", trend > 0 ? "up" : trend < 0 ? "down" : "", trend == null ? "" : (trend > 0 ? "+" : trend < 0 ? "−" : "") + fixed(Math.abs(trend), 1) + (num(season) ? " vs season" : " vs last 10")) +
        (line != null ? kpiCard("Today's line", lineFmt(line), "", num(pm.proj) ? "Russdex " + fixed(pm.proj, 1) : "") : pm && num(pm.proj) ? kpiCard("Russdex projection", fixed(pm.proj, 1), "", "") : "") +
        "</div>";
      if (series.length >= 2) {
        var ref = line != null ? line : season != null ? season : l10;
        var shownSeries = series.slice(-10), over = shownSeries.filter(function (x) { return x > ref; }).length, under = shownSeries.filter(function (x) { return x < ref; }).length;
        html += '<section class="card"><h3>Game by game</h3>' + playerBars(series.slice(-10), season != null ? season : l10, line) +
          '<p class="chart-key">' + (num(season) || !num(line) ? '<span><i class="k-avg"></i>' + (num(season) ? "Season average " + fixed(season, 1) : "Average " + fixed(l10, 1)) + "</span>" : '<span><i class="k-avg"></i>Average ' + fixed(l10, 1) + "</span>") + (line != null ? '<span><i class="k-line"></i>Today\'s line ' + lineFmt(line) + "</span>" : "") + '<span><i class="k-over"></i>Above ' + (line != null ? "the line" : "average") + '</span><span><i class="k-under"></i>Below</span></p>' +
          '<p class="muted small">' + over + " above, " + under + " below " + (line != null ? "today's line of " + lineFmt(line) : "the average") + " in these " + shownSeries.length + " logged games." + (s && tp && s[1].length < tp.gp ? " The log keeps his last " + s[1].length + " games of " + tp.gp + " played." : "") + "</p></section>";
        var rawVals = s && Array.isArray(s[1]) ? s[1] : null;
        var rawGames = tp && Array.isArray(tp.games) ? tp.games : null;
        var hasLogMeta = !!(rawVals && rawGames && rawGames.length === rawVals.length && rawGames.some(function (gm) { return gm && (gm[0] || gm[1]); }));
        if (hasLogMeta) {
          var pairs = [];
          for (var pi = 0; pi < rawVals.length; pi++) {
            if (num(rawVals[pi])) pairs.push([rawVals[pi], rawGames[pi]]);
          }
          pairs.reverse();
          html += '<h2>Game log</h2><section class="card"><div class="table-scroll"><table class="data log"><thead><tr><th>Date</th><th>Opponent</th><th>Result</th><th>' + esc(titleCase(word)) + "</th><th>vs avg</th>" + (line != null ? "<th>vs line</th>" : "") + "</tr></thead><tbody>" + pairs.map(function (pr) {
            var x = pr[0], gm = pr[1] || [];
            var base = season != null ? season : l10, dv = num(base) ? Math.round((x - base) * 10) / 10 : null;
            var dText = gm[0] ? (/^\d{4}-\d{2}-\d{2}/.test(String(gm[0])) ? shortDay(gm[0]) : String(gm[0])) : "–";
            var opp = gm[1] ? String(gm[1]) : "";
            var haPrefix = gm[2] === 1 || gm[2] === 2 ? "vs " : "@ ";
            var oppCell = opp ? '<td class="opp-cell" data-act="team" data-k="' + esc(sport) + '" data-id="' + esc(opp) + '" role="link" tabindex="0">' + haPrefix + esc(opp) + "</td>" : "<td>–</td>";
            var pf = gm[4], pa = gm[5];
            var resCell = num(pf) && num(pa)
              ? '<td><b class="' + (pf > pa ? "up" : pf < pa ? "down" : "") + '">' + (pf > pa ? "W" : pf < pa ? "L" : "T") + "</b> " + pf + "–" + pa + "</td>"
              : "<td>–</td>";
            return "<tr><td>" + esc(dText) + "</td>" + oppCell + resCell + "<td><b>" + x + '</b></td><td class="' + (dv > 0 ? "up" : dv < 0 ? "down" : "") + '">' + (dv == null ? "–" : (dv > 0 ? "+" : dv < 0 ? "−" : "") + fixed(Math.abs(dv), 1)) + "</td>" +
              (line != null ? '<td class="' + (x > line ? "up" : x < line ? "down" : "") + '">' + (x > line ? "Over" : x < line ? "Under" : "Push") + "</td>" : "") + "</tr>";
          }).join("") + '</tbody></table></div><p class="muted small">Newest first.</p></section>';
        } else {
          var rev = series.slice().reverse();
          html += '<h2>Game log</h2><section class="card"><div class="table-scroll"><table class="data log"><thead><tr><th>Game</th><th>' + esc(titleCase(word)) + "</th><th>vs average</th>" + (line != null ? "<th>vs line</th>" : "") + "</tr></thead><tbody>" + rev.map(function (x, i) {
            var base = season != null ? season : l10, dv = num(base) ? Math.round((x - base) * 10) / 10 : null;
            return "<tr><td>" + (i === 0 ? "Latest" : i + (i === 1 ? " game before" : " games before")) + "</td><td><b>" + x + '</b></td><td class="' + (dv > 0 ? "up" : dv < 0 ? "down" : "") + '">' + (dv == null ? "–" : (dv > 0 ? "+" : dv < 0 ? "−" : "") + fixed(Math.abs(dv), 1)) + "</td>" +
              (line != null ? '<td class="' + (x > line ? "up" : x < line ? "down" : "") + '">' + (x > line ? "Over" : x < line ? "Under" : "Push") + "</td>" : "") + "</tr>";
          }).join("") + '</tbody></table></div><p class="muted small">Newest first. The published player log lists game values only, without dates or opponents.</p></section>';
        }
      } else html += '<section class="card"><p class="muted small">No game-by-game log is published for this stat.</p></section>';
    } else if (!file) {
      html += '<div class="empty">Loading player stats…</div>';
    }

    // Other stats at a glance
    if (tp && stats.length > 1) {
      html += '<h2>All stats</h2><section class="card"><div class="table-scroll"><table class="data"><thead><tr><th>Stat</th><th>Season</th><th>Last 10</th><th>Last 5</th><th>Today\'s line</th></tr></thead><tbody>' + stats.filter(function (x) { return tp.stats[x[0]]; }).map(function (x) {
        var z = tp.stats[x[0]], v = (z[1] || []).filter(num), pl2 = pp && pp.stats[x[0]];
        return '<tr><th scope="row">' + esc(x[1]) + "</th><td>" + fixed(z[0], 1) + "</td><td>" + (v.length ? fixed(mean(v.slice(-10)), 1) : "—") + "</td><td>" + (v.length ? fixed(mean(v.slice(-5)), 1) : "—") + "</td><td>" + (pl2 && num(pl2.line) ? lineFmt(pl2.line) : "–") + "</td></tr>";
      }).join("") + "</tbody></table></div></section>";
    }

    if (pp && propKeys.length) {
      var pg = gameByKey(pe.key);
      html += "<h2>Today's props</h2>" + propKeys.map(function (x) {
        var m = pp.stats[x], v = (m.l10 || []).filter(num);
        return '<section class="card prop-card"><h3>' + esc(titleCase(statName(x) || TEAM_WORDS[x] || x)) + ' <small class="muted">line ' + lineFmt(m.line) + (num(m.proj) ? " · Russdex " + fixed(m.proj, 1) : "") + "</small></h3>" +
          (v.length ? '<p class="small">Over ' + lineFmt(m.line) + " in <b>" + v.filter(function (z) { return z > m.line; }).length + " of his last " + v.length + "</b> logged games.</p>" : "") +
          bookTable(m) + "</section>";
      }).join("") + '<p class="muted small">Best price for each side is highlighted.' + (pg ? " Game: " + esc(matchupName(pg)) + ", " + esc(when0(pg)) + "." : "") + "</p>";
    }

    if (team) html += nextGameCard(sport, team, "Next game");
    var missing = [];
    if (!tp) missing.push(COLLEGE[sport] ? "college player game logs aren't published" : file ? "no season game log is published for this player" : "");
    if (!pp) missing.push("no prop line is posted for him today");
    missing = missing.filter(Boolean);
    if (missing.length) html += '<p class="muted small missing-note">Not available: ' + esc(missing.join("; ")) + ". Everything shown above is from the published reports.</p>";
    if (!tp && !pp && !reports.length && file) html += '<div class="empty">No stats, props, or availability notes are published for this player yet.</div>';
    return html;
  }


  // ---------- Site experience batch 2: global search, biggest gaps, sort/filter, share, My Picks, injury board ----------
  var SHARE_ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="18" cy="5" r="2.7"/><circle cx="6" cy="12" r="2.7"/><circle cx="18" cy="19" r="2.7"/><path d="M8.5 10.7l7-4.4M8.5 13.3l7 4.4"/></svg>';

  function onKeyDown(ev) {
    if (!ev) return;
    var target = ev.target;
    if ((ev.key === "Enter" || ev.key === " ") && target && target.getAttribute &&
        (target.getAttribute("role") === "link" || (target.classList && target.classList.contains("slip-main-linked"))) &&
        target.hasAttribute && target.hasAttribute("data-act")) {
      ev.preventDefault();
      target.click();
      return;
    }
    if (ev.key === "Escape" && state.rxDrill) { state.rxDrill = null; render(); return; }
    if (ev.key === "Escape" && state.searchOpen) {
      closeGlobalSearch();
      return;
    }
    if (ev.key === "/" && !state.searchOpen && !editingField() && !ev.metaKey && !ev.ctrlKey && !ev.altKey) {
      if (ev.preventDefault) ev.preventDefault();
      openGlobalSearch();
    }
  }

  // ----- 12. Direct-link sharing -----
  var toastTimer = null;
  function showToast(msg) {
    var el = document.getElementById ? document.getElementById("shareToast") : null;
    if (!el) return;
    el.textContent = String(msg || "");
    el.hidden = false;
    el.classList.add("show");
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(function () {
      el.classList.remove("show");
      el.hidden = true;
    }, 2200);
  }

  function fullGameUrl(id) {
    var hash = gameUrlFor(id);
    try {
      var origin = location && location.origin && location.origin !== "null" ? location.origin : "";
      var path = (location && location.pathname) || "/";
      return origin ? origin + path + hash : hash;
    } catch (e) {
      return hash;
    }
  }

  function copyTextFallback(text) {
    try {
      var ta = document.createElement("textarea");
      ta.value = text;
      ta.setAttribute("readonly", "");
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      var ok = document.execCommand && document.execCommand("copy");
      document.body.removeChild(ta);
      return !!ok;
    } catch (e) { return false; }
  }

  async function shareItem(opts) {
    var url = opts.url || fullGameUrl(opts.id);
    var title = opts.title || "Degenerate Sports Club";
    var text = opts.text || title;
    try {
      if (typeof navigator !== "undefined" && typeof navigator.share === "function") {
        await navigator.share({ title: title, text: text, url: url });
        return { method: "native", url: url };
      }
    } catch (e) {
      if (e && e.name === "AbortError") return { method: "cancelled", url: url };
    }
    var copied = false;
    try {
      if (typeof navigator !== "undefined" && navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
        await navigator.clipboard.writeText(url);
        copied = true;
      }
    } catch (e) {}
    if (!copied) copied = copyTextFallback(url);
    showToast(copied ? "Link copied" : "Copy link: " + url);
    return { method: copied ? "clipboard" : "fallback", url: url };
  }

  function handleShareGame(id) {
    var g = gameFor(id) || gameByKey(id);
    var title = g ? matchupName(g) + " — Degenerate Sports Club" : "Degenerate Sports Club";
    var text = g ? sportLabel(g.sport) + ": " + matchupName(g) + " on Degenerate Sports Club" : "Check out this matchup on Degenerate Sports Club";
    return shareItem({ id: id, title: title, text: text, url: fullGameUrl(id) });
  }

  function handleSharePlay(t) {
    var id = t.getAttribute("data-id");
    var title = t.getAttribute("data-share-title") || "Degenerate Sports Club play";
    var text = t.getAttribute("data-share-text") || title;
    return shareItem({ id: id, title: title, text: text, url: fullGameUrl(id) });
  }

  // ----- 13. My Picks (localStorage + automatic grading, zero money wording) -----
  function loadMyPicks() {
    try {
      var raw = JSON.parse(localStorage.getItem(MY_PICKS_KEY) || "[]");
      state.myPicks = Array.isArray(raw) ? raw.filter(function (x) { return x && x.id && x.gameId && x.market && x.side; }) : [];
    } catch (e) {
      state.myPicks = [];
    }
    return state.myPicks;
  }

  function saveMyPicks() {
    try { localStorage.setItem(MY_PICKS_KEY, JSON.stringify(state.myPicks || [])); } catch (e) {}
  }

  function makePickId(gameId, market, side, line) {
    var ln = num(line) ? Number(line.toFixed(3)) : "ml";
    return [gameId, market, side, ln].join("|");
  }

  function hasMyPick(id) {
    return (state.myPicks || []).some(function (p) { return p.id === id; });
  }

  function pickNorm(name) {
    var v = String(name == null ? "" : name).toLowerCase();
    if (v.normalize) v = v.normalize("NFKD").replace(/[\u0300-\u036f]/g, "");
    return v.replace(/\b(jr|sr|ii|iii|iv)\b\.?/g, "").replace(/[^a-z0-9]/g, "");
  }
  function pickLookup(obj, name) {
    if (!obj || typeof obj !== "object") return undefined;
    if (Object.prototype.hasOwnProperty.call(obj, name)) return obj[name];
    var key = pickNorm(name), found = Object.keys(obj).filter(function (k) { return pickNorm(k) === key; });
    return found.length === 1 ? obj[found[0]] : undefined;
  }
  function propPickId(gameId, player, stat, side, line) {
    return [gameId, "prop", encodeURIComponent(pickNorm(player)), stat, side, num(line) ? Number(line.toFixed(3)) : "ml"].join("|");
  }
  function pickSlot(m, side) {
    var L = (m && m.side_labels) || {};
    if (L.a === side) return "a";
    if (L.b === side) return "b";
    if (side === "DRAW" || side === "draw") return "d";
    return null;
  }
  // Best available quote for a saved selection. exact=true keeps the price tied to the saved line.
  function pickQuote(g, pick, exact) {
    if (!g || !pick) return null;
    var quotes = [];
    if (pick.market === "prop") {
      var all = (state.props && state.props.games && state.props.games[gameKey(g)]) || {};
      var row = pickLookup(all, pick.player), m = row && row.stats && row.stats[pick.stat];
      ((m && m.books) || []).forEach(function (b) {
        if (!b || b.stale || !num(b.line) || !americanToDecimal(b[pick.side])) return;
        if (exact && num(pick.line) && b.line !== pick.line) return;
        quotes.push({ line: b.line, price: b[pick.side], book: oddsBookName(b) });
      });
    } else {
      var mk = marketOf(g, pick.market), slot = pickSlot(mk, pick.side);
      if (pick.market === "total" && !totalOrderKnown(mk)) return null;
      if (slot) (mk.books || []).forEach(function (b) {
        var q = b && b[slot];
        if (!q || b.stale || !americanToDecimal(q.price)) return;
        if (pick.market !== "moneyline") {
          if (!num(q.line)) return;
          if (exact && num(pick.line) && q.line !== pick.line) return;
          if (!exact && isAltBookLine(g, mk, b)) return;
        }
        quotes.push({ line: pick.market === "moneyline" ? null : q.line, price: q.price, book: oddsBookName(b) });
      });
      if (!quotes.length) {
        (mk.best || []).forEach(function (b) {
          if (!b || b.side !== pick.side || b.stale || !americanToDecimal(b.price)) return;
          if (pick.market !== "moneyline" && (!num(b.line) || (exact && num(pick.line) && b.line !== pick.line))) return;
          quotes.push({ line: pick.market === "moneyline" ? null : b.line, price: b.price, book: oddsBookName(b) });
        });
      }
    }
    if (state.books) {
      var own = quotes.filter(function (q) { return mine(q.book); });
      if (own.length) quotes = own;
    }
    var under = (pick.market === "total" || pick.market === "prop") && pick.side === "under";
    quotes.sort(function (a, b) {
      var diff = pick.market === "moneyline" ? 0 : under ? b.line - a.line : a.line - b.line;
      // For spreads, the larger (more favorable) handicap is better.
      if (pick.market === "spread") diff = b.line - a.line;
      return diff || americanToDecimal(b.price) - americanToDecimal(a.price);
    });
    return quotes[0] || null;
  }
  function pickPropRecord(pick) {
    var R = state.propResults || {}, key = pick.gameId, g = (R.games || {})[key] || null;
    var out = { game: g, value: null, dnp: false, close: null };
    if (g) {
      var f = pickLookup(g.final, pick.player), pl = pickLookup(g.players, pick.player);
      if (f === "dnp") out.dnp = true;
      else if (f && typeof f === "object" && num(f[pick.stat])) out.value = f[pick.stat];
      var c = pl && pl.close && pl.close[pick.stat];
      if (Array.isArray(c) && num(c[0])) out.close = { line: c[0] };
    }
    var lists = [];
    [((R.posted || {})[key] || {}).plays, ((R.paused_plays || {})[key] || {}).plays,
     g && g.top, g && g.clv_picks ? Object.keys(g.clv_picks).map(function (k) { return g.clv_picks[k]; }) : null,
     ((R.graded_picks || {})[key] || {}).top].forEach(function (l) { if (Array.isArray(l)) lists = lists.concat(l); });
    lists.forEach(function (t) {
      if (!t || t.stat !== pick.stat || pickNorm(t.player) !== pickNorm(pick.player)) return;
      if (!num(out.value) && !out.dnp && num(t.result)) out.value = t.result;
      if (!num(out.value) && t.status === "V") out.dnp = true;
      if (!out.close && t.close && num(t.close.line)) out.close = { line: t.close.line };
    });
    return out;
  }
  function gradePropPick(pick, g) {
    var r = pickPropRecord(pick);
    if (num(r.value) && num(pick.line)) {
      var diff = (r.value - pick.line) * (pick.side === "under" ? -1 : 1);
      return { status: diff > 0 ? "won" : diff < 0 ? "lost" : "push", scoreText: "Finished with " + lineFmt(r.value) + " " + statName(pick.stat), game: g, actual: r.value };
    }
    if (r.dnp) return { status: "void", scoreText: "Void: the player didn't play or no stat was recorded", game: g };
    if (pick.settled && pick.settled.status) return { status: pick.settled.status, scoreText: pick.settled.scoreText || "", game: g, actual: pick.settled.actual };
    var began = g ? started(g) || isFinal(g) : Date.parse(pick.startUtc) <= Date.now();
    if (!began) return { status: "pending", scoreText: "", game: g };
    if (g && !isFinal(g)) return { status: "live", scoreText: g.now && num(g.now.a) && num(g.now.h) ? g.away.abbr + " " + g.now.a + " – " + g.home.abbr + " " + g.now.h : "In progress", game: g };
    return { status: "pending", scoreText: !state.propResults ? "Player results haven't loaded yet" : "Waiting for published " + (statName(pick.stat) || "player") + " result for " + (pick.player || "this player"), game: g };
  }
  function pickLineText(pick, line) {
    if (!num(line)) return "";
    if (pick.market === "spread") return pick.side + " " + spreadFmt(line);
    if (pick.market === "total" || pick.market === "prop") return titleCase(pick.side) + " " + lineFmt(line);
    return "";
  }
  function pickMarketInfo(pick, g) {
    var began = g ? started(g) || isFinal(g) : Date.parse(pick.startUtc) <= Date.now();
    var info = { line: null, price: null, book: "", chance: null };
    if (pick.market === "prop") {
      if (began) {
        var r = pickPropRecord(pick);
        if (r.close) info.line = r.close.line;
      } else if (g) {
        var all = (state.props && state.props.games && state.props.games[gameKey(g)]) || {};
        var row = pickLookup(all, pick.player), m = row && row.stats && row.stats[pick.stat];
        if (m && num(m.line)) info.line = m.line;
        var q = pickQuote(g, pick, false);
        if (q) { info.line = q.line; info.price = q.price; info.book = q.book; }
      }
    } else if (g) {
      var mk = marketOf(g, pick.market), c = mk.consensus || {};
      if (pick.market === "spread" && num(c.line)) info.line = pick.side === g.home.abbr ? c.line : -c.line;
      else if (pick.market === "total" && num(c.line)) info.line = c.line;
      else if (pick.market === "moneyline") {
        var slot = pickSlot(mk, pick.side);
        if (!slot) slot = pick.side === g.away.abbr ? "a" : pick.side === g.home.abbr ? "b" : null;
        var prob = slot === "d" ? c.fair_prob_draw : slot ? c["fair_prob_" + slot] : null;
        if (num(prob)) info.chance = prob;
      }
      if (!began) {
        var best = pickQuote(g, pick, false);
        if (best) {
          if (pick.market !== "moneyline") info.line = best.line;
          info.price = best.price; info.book = best.book;
        }
      }
    }
    var has = num(info.line) || num(info.price) || num(info.chance);
    if (!has && began && pick.closing) info = pick.closing;
    return { began: began, info: info, has: num(info.line) || num(info.price) || num(info.chance) };
  }
  function pickPriceDetails(pick, gr) {
    var g = gr.game, mi = pickMarketInfo(pick, g), i = mi.info;
    var saved = [];
    var sl = pickLineText(pick, pick.line);
    if (sl) saved.push(sl);
    if (num(pick.price)) saved.push(american(pick.price));
    var savedNote = num(pick.price) ? (pick.book || "") : pick.priceTracked ? "No price available at this line when saved" : "Price wasn't recorded for this earlier pick";
    var now = [];
    if (num(i.line)) now.push(pickLineText(pick, i.line));
    if (num(i.price)) now.push(american(i.price));
    else if (num(i.chance)) now.push(pct(i.chance, 0) + " fair chance");
    var label = mi.began ? "Closing" : "Best now";
    return '<div class="pick-prices"><div><small>Saved</small><b>' + esc(saved.join(" · ") || "—") + '</b>' + (savedNote ? '<span>' + esc(savedNote) + '</span>' : '') + '</div>' +
      '<div><small>' + label + '</small><b>' + esc(now.join(" · ") || "—") + '</b>' +
      (mi.has ? (i.book ? '<span>' + esc(i.book) + '</span>' : mi.began ? '<span>Last published pregame line</span>' : '') :
        '<span>' + (mi.began ? "Closing line not available" : "Current line not available") + '</span>') + '</div></div>';
  }

  function toggleMyPick(pick) {
    if (!pick || !pick.gameId || !pick.market || !pick.side) return false;
    var id = pick.id || makePickId(pick.gameId, pick.market, pick.side, pick.line);
    var idx = -1;
    for (var i = 0; i < (state.myPicks || []).length; i++) {
      if (state.myPicks[i].id === id) { idx = i; break; }
    }
    if (idx >= 0) {
      state.myPicks.splice(idx, 1);
      saveMyPicks();
      showToast("Removed from My Picks");
      return false;
    }
    var entry = {
      id: id,
      gameId: pick.gameId,
      sport: String(pick.sport || ""),
      away: String(pick.away || ""),
      home: String(pick.home || ""),
      matchup: String(pick.matchup || ""),
      startUtc: pick.startUtc || "",
      market: pick.market,
      side: String(pick.side),
      label: String(pick.label || ""),
      line: num(pick.line) ? Number(pick.line) : null,
      source: pick.source || "custom",
      savedAt: new Date().toISOString(),
      priceTracked: true
    };
    if (pick.market === "prop") {
      entry.player = String(pick.player || "");
      entry.stat = String(pick.stat || "");
      entry.team = String(pick.team || "");
    }
    var quote = null;
    if (num(pick.price)) quote = { price: pick.price, book: pick.book || "" };
    else {
      try { quote = pickQuote(findGameForPick(entry), entry, true); } catch (e) { quote = null; }
    }
    if (quote) { entry.price = quote.price; entry.book = String(quote.book || ""); }
    state.myPicks = [entry].concat(state.myPicks || []);
    saveMyPicks();
    showToast("Saved to My Picks");
    return true;
  }

  function removeMyPick(id) {
    state.myPicks = (state.myPicks || []).filter(function (p) { return p.id !== id; });
    saveMyPicks();
  }

  function clearGradedPicks() {
    state.myPicks = (state.myPicks || []).filter(function (p) {
      var st = gradeUserPick(p).status;
      return st === "pending" || st === "live";
    });
    saveMyPicks();
    showToast("Cleared graded picks");
  }

  function findGameForPick(pick) {
    var all = games().concat(allFinals());
    for (var i = 0; i < all.length; i++) {
      if (gameKey(all[i]) === pick.gameId) return all[i];
    }
    var day = pick.startUtc ? etDay(pick.startUtc) : "";
    for (var j = 0; j < all.length; j++) {
      var g = all[j];
      if (!g || !g.away || !g.home || g.sport !== pick.sport) continue;
      if (g.away.abbr === pick.away && g.home.abbr === pick.home && (!day || etDay(g.start_utc) === day)) return g;
    }
    return null;
  }

  function gradeUserPick(pick) {
    var g = findGameForPick(pick);
    if (pick.market === "prop") return gradePropPick(pick, g);
    if (!g) return { status: "pending", scoreText: "", game: null };
    if (isFinal(g)) {
      var a = g.result.away_score, h = g.result.home_score;
      var scoreText = g.away.abbr + " " + a + " – " + g.home.abbr + " " + h;
      var status = "pending";
      if (pick.market === "moneyline") {
        if (pick.side === "DRAW") status = a === h ? "won" : "lost";
        else if (pick.side === g.away.abbr) status = a > h ? "won" : (a === h ? (isSoccer(pick.sport) ? "lost" : "push") : "lost");
        else if (pick.side === g.home.abbr) status = h > a ? "won" : (a === h ? (isSoccer(pick.sport) ? "lost" : "push") : "lost");
      } else if (pick.market === "total" && num(pick.line)) {
        var tot = a + h;
        if (tot === pick.line) status = "push";
        else if (pick.side === "over") status = tot > pick.line ? "won" : "lost";
        else if (pick.side === "under") status = tot < pick.line ? "won" : "lost";
      } else if (pick.market === "spread" && num(pick.line)) {
        var pickedScore = pick.side === g.away.abbr ? a : pick.side === g.home.abbr ? h : null;
        var oppScore = pick.side === g.away.abbr ? h : pick.side === g.home.abbr ? a : null;
        if (pickedScore != null && oppScore != null) {
          var margin = pickedScore + pick.line - oppScore;
          status = margin > 0 ? "won" : margin < 0 ? "lost" : "push";
        }
      }
      return { status: status, scoreText: scoreText, game: g };
    }
    if (started(g)) {
      var liveScore = g.now && num(g.now.a) && num(g.now.h) ? g.away.abbr + " " + g.now.a + " – " + g.home.abbr + " " + g.now.h : "In progress";
      return { status: "live", scoreText: liveScore, game: g };
    }
    return { status: "pending", scoreText: "", game: g };
  }

  function myPicksSummary(list) {
    var out = { won: 0, lost: 0, push: 0, pending: 0, live: 0, graded: 0, hitRate: null };
    (list || []).forEach(function (p) {
      var r = gradeUserPick(p);
      if (r.status === "won") out.won++;
      else if (r.status === "lost") out.lost++;
      else if (r.status === "push") out.push++;
      else if (r.status === "void") out.void = (out.void || 0) + 1;
      else if (r.status === "live") out.live++;
      else out.pending++;
    });
    out.graded = out.won + out.lost + out.push + (out.void || 0);
    var decided = out.won + out.lost;
    out.hitRate = decided ? out.won / decided : null;
    return out;
  }

  function pickBtnHtml(g, market, side, line, label, source, cls) {
    if (!g || !market || !side) return "";
    var gid = gameKey(g), id = makePickId(gid, market, side, line), saved = hasMyPick(id);
    return '<button type="button" class="' + (cls || "pick-chip") + (saved ? " saved" : "") + '" data-act="toggle-pick"' +
      ' data-id="' + esc(id) + '" data-gid="' + esc(gid) + '" data-sport="' + esc(g.sport) + '"' +
      ' data-away="' + esc(g.away.abbr) + '" data-home="' + esc(g.home.abbr) + '"' +
      ' data-matchup="' + esc(matchupName(g)) + '" data-start="' + esc(g.start_utc || "") + '"' +
      ' data-market="' + esc(market) + '" data-side="' + esc(side) + '"' +
      ' data-line="' + (num(line) ? esc(String(line)) : "") + '"' +
      ' data-label="' + esc(label) + '" data-source="' + esc(source || "custom") + '"' +
      ' aria-pressed="' + saved + '">' + (saved ? "✓ Saved" : "+ Save pick") + "</button>";
  }

  function handleTogglePickBtn(t) {
    var lineRaw = t.getAttribute("data-line");
    var lineVal = lineRaw !== null && lineRaw !== "" ? parseFloat(lineRaw) : null;
    toggleMyPick({
      id: t.getAttribute("data-id"),
      gameId: t.getAttribute("data-gid"),
      sport: t.getAttribute("data-sport"),
      away: t.getAttribute("data-away"),
      home: t.getAttribute("data-home"),
      matchup: t.getAttribute("data-matchup"),
      startUtc: t.getAttribute("data-start"),
      market: t.getAttribute("data-market"),
      side: t.getAttribute("data-side"),
      line: isFinite(lineVal) ? lineVal : null,
      label: t.getAttribute("data-label"),
      source: t.getAttribute("data-source") || "custom",
      player: t.getAttribute("data-player"),
      stat: t.getAttribute("data-stat"),
      team: t.getAttribute("data-team"),
      price: t.getAttribute("data-price") != null && t.getAttribute("data-price") !== "" ? Number(t.getAttribute("data-price")) : null,
      book: t.getAttribute("data-book") || ""
    });
    render();
  }

  function mdPickAction(g, r, withOpen) {
    if (!g || !r || !r.market || !r.side) return "";
    var pickBtn = pickBtnHtml(g, r.market, r.side, num(r.line) ? r.line : null, r.title, "lean", "md-pick-btn");
    var openBtn = withOpen ? '<button type="button" class="md-open-btn" data-act="note" data-id="' + esc(gameKey(g)) + '">Open matchup →</button>' : "";
    return '<div class="md-actions">' + pickBtn + openBtn + "</div>";
  }

  function slipSelection(p) {
    if (!p || !p.g) return null;
    if (p.track) return p.track;
    if (!p.m && (p.market === "spread" || p.market === "total" || p.market === "moneyline")) {
      var side = p.side;
      if (p.market === "spread" || p.market === "moneyline") {
        if (side === "away") side = p.g.away.abbr;
        else if (side === "home") side = p.g.home.abbr;
      }
      return side ? { market: p.market, side: side, line: p.line } : null;
    }
    return null;
  }
  function slipActionBar(p) {
    if (!p || !p.g) return "";
    var gid = gameKey(p.g);
    var shareTitle = p.title + " — " + p.pick;
    var shareText = sportLabel(p.g.sport) + " (" + p.g.away.abbr + " @ " + p.g.home.abbr + "): " + p.title + " " + p.pick + " (" + american(p.price) + " at " + p.book + ")";
    var pickHtml = "", sel = slipSelection(p);
    if (sel && sel.side && (sel.market !== "prop" || (sel.player && sel.stat && num(sel.line)))) {
      var pid = sel.market === "prop" ? propPickId(gid, sel.player, sel.stat, sel.side, sel.line) : makePickId(gid, sel.market, sel.side, num(sel.line) ? sel.line : null);
      var saved = hasMyPick(pid);
      var label = sel.market === "prop" ? sel.player + " — " + titleCase(sel.side) + " " + lineFmt(sel.line) + " " + statName(sel.stat) : (p.pick || p.title);
      if (sel.market === "moneyline" || sel.market === "spread") {
        if (p.track) label = sel.market === "moneyline" ? sel.side + " to win" : sel.side + " " + spreadFmt(sel.line);
      }
      pickHtml = '<button type="button" class="slip-icon-btn slip-pick-icon' + (saved ? " saved" : "") + '" data-act="toggle-pick"' +
        ' data-id="' + esc(pid) + '" data-gid="' + esc(gid) + '" data-sport="' + esc(p.g.sport) + '"' +
        ' data-away="' + esc(p.g.away.abbr) + '" data-home="' + esc(p.g.home.abbr) + '"' +
        ' data-matchup="' + esc(p.g.away.abbr + " @ " + p.g.home.abbr) + '" data-start="' + esc(p.g.start_utc || "") + '"' +
        ' data-market="' + esc(sel.market) + '" data-side="' + esc(sel.side) + '"' +
        ' data-line="' + (num(sel.line) ? esc(sel.line) : "") + '"' +
        ' data-label="' + esc(label) + '" data-source="play"' +
        (num(p.price) ? ' data-price="' + esc(p.price) + '" data-book="' + esc(p.book || "") + '"' : "") +
        (sel.market === "prop" ? ' data-player="' + esc(sel.player) + '" data-stat="' + esc(sel.stat) + '" data-team="' + esc(sel.team || "") + '"' : "") +
        ' aria-pressed="' + saved + '" aria-label="' + (saved ? "Remove saved pick" : "Save pick") + '" title="' + (saved ? "Saved to My Picks" : "Save to My Picks") + '">' + (saved ? "✓" : "+") + "</button>";
      if (num(p.price) && !(typeof pregameClosed === "function" ? pregameClosed(p.g) : (started(p.g) || isFinal(p.g))) && !isFinal(p.g)) {
        pickHtml += '<button type="button" class="slip-icon-btn slip-parlay-btn" data-parlay-act="add-leg"' +
          ' data-game-id="' + esc(gid) + '" data-sport="' + esc(p.g.sport) + '"' +
          ' data-away="' + esc(p.g.away.abbr) + '" data-home="' + esc(p.g.home.abbr) + '"' +
          ' data-away-name="' + esc(p.g.away.name || p.g.away.abbr) + '" data-home-name="' + esc(p.g.home.name || p.g.home.abbr) + '"' +
          ' data-away-logo="' + esc(p.g.away.logo || "") + '" data-home-logo="' + esc(p.g.home.logo || "") + '"' +
          ' data-start="' + esc(p.g.start_utc || "") + '"' +
          ' data-pmarket="' + esc(sel.market) + '" data-side="' + esc(sel.side) + '"' +
          ' data-line="' + (num(sel.line) ? esc(sel.line) : "") + '"' +
          (sel.market === "prop" ? ' data-player="' + esc(sel.player) + '" data-stat="' + esc(sel.stat) + '" data-team="' + esc(sel.team || "") + '"' : "") +
          ' data-price="' + esc(p.price) + '" data-book="' + esc(p.book || "") + '"' +
          ' aria-label="Add to parlay" title="Add to parlay">+ Parlay</button>';
      }
    }
    return '<div class="slip-corner-acts">' +
      pickHtml +
      '<button type="button" class="slip-icon-btn" data-act="share-play" data-id="' + esc(gid) + '" data-share-title="' + esc(shareTitle) + '" data-share-text="' + esc(shareText) + '" aria-label="Share play link" title="Share play">' + SHARE_ICON + "</button>" +
      "</div>";
  }
  function gamePickBar(g) {
    if (!g || isFinal(g) || (typeof pregameClosed === "function" ? pregameClosed(g) : (started(g) || isFinal(g))) || g.past) return "";
    var opts = [];
    var sp = marketOf(g, "spread"), sc = sp.consensus || {};
    if (num(sc.line) && !isUfc(g.sport) && !isSoccer(g.sport)) {
      opts.push({ m: "spread", s: g.away.abbr, ln: -sc.line, lbl: g.away.abbr + " " + spreadFmt(-sc.line) });
      opts.push({ m: "spread", s: g.home.abbr, ln: sc.line, lbl: g.home.abbr + " " + spreadFmt(sc.line) });
    }
    var tot = marketOf(g, "total"), tc = tot.consensus || {};
    if (num(tc.line) && !isUfc(g.sport)) {
      opts.push({ m: "total", s: "over", ln: tc.line, lbl: "Over " + lineFmt(tc.line) });
      opts.push({ m: "total", s: "under", ln: tc.line, lbl: "Under " + lineFmt(tc.line) });
    }
    var ml = marketOf(g, "moneyline"), mc = ml.consensus || {};
    if (num(mc.fair_prob_b) || (ml.books && ml.books.length)) {
      opts.push({ m: "moneyline", s: g.away.abbr, ln: null, lbl: g.away.abbr + " ML" });
      if (ml.three_way) opts.push({ m: "moneyline", s: "DRAW", ln: null, lbl: "Draw" });
      opts.push({ m: "moneyline", s: g.home.abbr, ln: null, lbl: g.home.abbr + " ML" });
    }
    if (!opts.length) return "";
    var gid = gameKey(g);
    var savedCount = opts.filter(function (o) { return hasMyPick(makePickId(gid, o.m, o.s, o.ln)); }).length;
    return '<details class="pick-bar-card private-pick-fold"' + (savedCount ? " open" : "") + '><summary><b>Save privately to My Picks</b><small>' + (savedCount ? savedCount + " saved" : "On this device") + '</small></summary><div class="pick-chips">'  + opts.map(function (o) {
        var id = makePickId(gid, o.m, o.s, o.ln), saved = hasMyPick(id);
        return '<button type="button" class="pick-chip' + (saved ? " saved" : "") + '" data-act="toggle-pick"' +
          ' data-id="' + esc(id) + '" data-gid="' + esc(gid) + '" data-sport="' + esc(g.sport) + '"' +
          ' data-away="' + esc(g.away.abbr) + '" data-home="' + esc(g.home.abbr) + '"' +
          ' data-matchup="' + esc(matchupName(g)) + '" data-start="' + esc(g.start_utc || "") + '"' +
          ' data-market="' + esc(o.m) + '" data-side="' + esc(o.s) + '"' +
          ' data-line="' + (num(o.ln) ? esc(String(o.ln)) : "") + '"' +
          ' data-label="' + esc(o.lbl) + '" data-source="custom" aria-pressed="' + saved + '">' +
          (saved ? "✓ " : "") + esc(o.lbl) + "</button>";
      }).join("") + "</div>" + (savedCount ? '<button type="button" class="text-link small" data-act="view-my-picks">View My Picks</button>' : "") + "</details>";
  }

  function renderMyPicks() {
    var list = state.myPicks || [];
    if (!list.length) {
      return '<section class="card my-picks-empty"><h2>No saved picks yet</h2><p class="section-note">Tap <b>+ Save pick</b> on any matchup, play, or Russdex lean to track it here. Finished games grade automatically from published scores. Saved locally on this device.</p>' +
        '<p><button type="button" class="btn primary" data-act="view" data-v="slate">Browse today\'s games</button></p></section>';
    }
    var retained = false;
    list.forEach(function (p) {
      var gr = gradeUserPick(p), g = gr.game;
      if (p.market === "prop" && !p.settled && ["won", "lost", "push", "void"].indexOf(gr.status) >= 0) {
        p.settled = { status: gr.status, scoreText: gr.scoreText, actual: num(gr.actual) ? gr.actual : null };
        retained = true;
      }
      if (g && (isFinal(g)) && !p.closing) {
        var mi = pickMarketInfo(p, g);
        if (mi.has) { p.closing = mi.info; retained = true; }
      }
    });
    if (retained) saveMyPicks();
    var sum = myPicksSummary(list);
    var filter = state.picksFilter || "all";
    var gradedRows = list.map(function (p) { return { pick: p, grade: gradeUserPick(p) }; });
    var shown = gradedRows.filter(function (x) {
      if (filter === "pending") return x.grade.status === "pending" || x.grade.status === "live";
      if (filter === "graded") return x.grade.status === "won" || x.grade.status === "lost" || x.grade.status === "push" || x.grade.status === "void";
      return true;
    });
    var recStr = sum.won + "-" + sum.lost + (sum.push ? "-" + sum.push : "");
    var html = '<section class="picks-summary" aria-label="My Picks summary">' +
      '<div class="picks-kpi"><small>Record</small><b>' + esc(recStr) + "</b></div>" +
      '<div class="picks-kpi"><small>Hit rate</small><b>' + (sum.hitRate == null ? "—" : pct(sum.hitRate, 0)) + "</b></div>" +
      '<div class="picks-kpi"><small>Open</small><b>' + (sum.pending + sum.live) + "</b></div>" +
      "</section>";
    html += '<div class="picks-toolbar"><div class="seg" role="group" aria-label="Filter saved picks">' +
      [["all", "All (" + list.length + ")"], ["pending", "Open (" + (sum.pending + sum.live) + ")"], ["graded", "Graded (" + sum.graded + ")"]].map(function (x) {
        return '<button type="button" data-act="picks-filter" data-k="' + x[0] + '" aria-pressed="' + (filter === x[0]) + '">' + x[1] + "</button>";
      }).join("") + "</div>" +
      (sum.graded ? '<button type="button" class="text-link small" data-act="clear-graded-picks">Clear graded</button>' : "") + "</div>";

    if (!shown.length) {
      html += '<div class="empty">No picks in this filter.</div>';
      return html;
    }
    html += '<ul class="picks-list">' + shown.map(function (x) {
      var p = x.pick, gr = x.grade, st = gr.status;
      var badge = st === "won" ? "Won" : st === "lost" ? "Lost" : st === "push" ? "Push" : st === "void" ? "Void" : st === "live" ? "Live" : "Pending";
      return '<li class="pick-card pick-' + st + '">' +
        '<div class="pick-main">' +
          '<div class="pick-meta">' + sportTag(p.sport, gr.game) + '<button type="button" class="text-link pick-game-link" data-act="note" data-id="' + esc(p.gameId) + '">' + esc(p.matchup || (p.away + " @ " + p.home)) + "</button></div>" +
          '<strong class="pick-title">' + esc(p.label) + "</strong>" +
          '<div class="pick-sub">' + esc(marketLabel(p.market)) + (gr.scoreText ? " · " + esc(gr.scoreText) : p.startUtc ? " · " + esc(formatET(p.startUtc)) : "") + "</div>" +
          pickPriceDetails(p, gr) +
        "</div>" +
        '<div class="pick-side">' +
          '<span class="pick-badge pick-badge-' + st + '">' + badge + "</span>" +
          '<button type="button" class="pick-del" data-act="remove-pick" data-id="' + esc(p.id) + '" aria-label="Remove ' + esc(p.label) + '">×</button>' +
        "</div></li>";
    }).join("") + "</ul>";
    return html;
  }

  // ----- 8. Slate-wide Biggest Russdex Gaps -----
  function slateGaps(marketFilter) {
    var list = slateUpcoming();
    if (state.sport === "soccer" && state.soccerLeague !== "all") {
      list = list.filter(function (g) { return ((g.soccer || {}).league_code || "") === state.soccerLeague; });
    }
    var out = [];
    list.forEach(function (g) {
      mdDiscrepancies(g).forEach(function (r) {
        if (marketFilter && marketFilter !== "all" && r.market !== marketFilter) return;
        out.push({ g: g, r: r });
      });
    });
    return out.sort(function (a, b) {
      return (a.r.flags.length ? 1 : 0) - (b.r.flags.length ? 1 : 0) || b.r.score - a.r.score || ((Date.parse(a.g.start_utc) || 9e15) - (Date.parse(b.g.start_utc) || 9e15));
    });
  }

  function biggestGapsBlock() {
    var mf = state.gapMarket || "all";
    var allItems = slateGaps("all");
    var items = mf === "all" ? allItems : allItems.filter(function (x) { return x.r.market === mf; });
    var html = '<section class="gaps-board" aria-label="Biggest Russdex gaps">' +
      '<h2>Biggest Russdex gaps</h2>' +
      '<p class="section-note">Largest differences between Russdex projections and current lines across today\'s games. These are Russdex leans, not official plays.</p>' +
      mdGapKey() +
      '<div class="seg gap-markets" role="group" aria-label="Filter gaps by market">' +
      [["all", "All (" + allItems.length + ")"], ["spread", "Spread"], ["total", "Total"], ["moneyline", "Moneyline"]].map(function (x) {
        return '<button type="button" data-act="gap-market" data-k="' + x[0] + '" aria-pressed="' + (mf === x[0]) + '">' + x[1] + "</button>";
      }).join("") + "</div>";

    if (!items.length) {
      return html + '<div class="empty">No large Russdex gaps on the board right now.</div></section>';
    }
    var showAll = !!state.open.gapsAll;
    var slice = items.slice(0, showAll ? 100 : 20);
    html += '<div class="md-list">' + slice.map(function (x) {
      var g = x.g, r = x.r;
      var icon = r.team ? liLeanLogo(g, r.team) : '<span class="md-icon" aria-hidden="true">' + (r.side === "over" ? "↑" : r.side === "under" ? "↓" : "=") + "</span>";
      var gap = r.gapText.replace(/ percentage points?$/, "");
      var probability = / percentage points?$/.test(r.gapText);
      var tier = r.flags.length ? 0 : mdGapTier(r.score);
      return '<article class="md-card' + (r.flags.length ? " md-flagged" : " md-t" + tier) + '" data-md-market="' + esc(r.market) + '"' + (tier ? ' data-md-tier="' + tier + '"' : "") + '>' +
        '<div class="gap-game-meta">' + sportTag(g.sport, g) + '<span>' + esc(matchupName(g)) + "</span><small>" + esc(when(g)) + "</small></div>" +
        '<div class="md-head">' + icon + '<div class="md-title"><small>' + esc(r.label) + ' · Russdex lean</small><strong>' + esc(r.title) + "</strong>" + (r.cue ? '<span class="md-cue">' + esc(r.cue) + "</span>" : "") + (tier ? '<span class="md-tier">' + MD_TIER_NAMES[tier - 1] + "</span>" : "") + "</div></div>" +
        '<div class="md-values"><div><small>' + esc(r.oursLabel) + "</small><b>" + esc(r.ours) + "</b></div>" +
        "<div><small>" + esc(r.marketLabel) + "</small><b>" + esc(r.lineText) + "</b></div>" +
        '<div class="md-gap"><small>Gap</small><b>' + esc(gap) + (probability ? "<em>percentage points</em>" : "") + "</b></div></div>" +
        (r.flags.length ? '<p class="md-warning">' + esc(r.flags[0]) + "</p>" : "") +
        mdPickAction(g, r, true) + "</article>";
    }).join("") + "</div>";
    if (items.length > 20) {
      html += '<button type="button" class="btn" data-act="open" data-id="gapsAll">' + (showAll ? "Show fewer" : "Show all " + items.length + " gaps") + "</button>";
    }
    return html + "</section>";
  }

  // ----- 9. Sort & filter Today games list -----
  function gamePlaysCount(g) {
    if (!g || isFinal(g) || started(g) || COLLEGE[g.sport]) return 0;
    var id = gameKey(g);
    var pCount = playCountFor(g);
    var sigCount = allSignals().filter(function (s) { return gameKey(s) === id && verdict(s).level === "pick"; }).length;
    return pCount + sigCount;
  }

  function gameTopGapScore(g) {
    if (!g || isFinal(g) || started(g)) return 0;
    var rows = mdDiscrepancies(g).filter(function (r) { return !r.flags.length; });
    return rows.length ? rows[0].score : 0;
  }

  function applySlateSortFilter(groups) {
    var flt = state.slateFilter || "all";
    var srt = state.slateSort || "time";
    return groups.map(function (grp, idx) {
      var list = grp[1].slice();
      if (flt === "plays") list = list.filter(function (g) { return gamePlaysCount(g) > 0; });
      else if (flt === "gaps") list = list.filter(function (g) { return gameTopGapScore(g) > 0; });
      if (srt === "plays") {
        list.sort(function (a, b) {
          return (gamePlaysCount(b) - gamePlaysCount(a)) || (gameTopGapScore(b) - gameTopGapScore(a)) || ((Date.parse(a.start_utc) || 9e15) - (Date.parse(b.start_utc) || 9e15));
        });
      } else if (srt === "gap") {
        list.sort(function (a, b) {
          return (gameTopGapScore(b) - gameTopGapScore(a)) || (gamePlaysCount(b) - gamePlaysCount(a)) || ((Date.parse(a.start_utc) || 9e15) - (Date.parse(b.start_utc) || 9e15));
        });
      } else {
        list.sort(function (a, b) { return ((Date.parse(a.start_utc) || 9e15) - (Date.parse(b.start_utc) || 9e15)) * (idx === 2 ? -1 : 1); });
      }
      return [grp[0], list];
    });
  }

  function slateControlsBar(totalCount, shownCount) {
    var flt = state.slateFilter || "all", srt = state.slateSort || "time";
    return '<div class="slate-controls" role="region" aria-label="Sort and filter games">' +
      '<div class="seg slate-filter-seg" role="group" aria-label="Filter games">' +
      [["all", "All"], ["plays", "Has plays"], ["gaps", "Big gaps"]].map(function (x) {
        return '<button type="button" data-act="slate-filter" data-k="' + x[0] + '" aria-pressed="' + (flt === x[0]) + '">' + x[1] + "</button>";
      }).join("") + "</div>" +
      '<label class="slate-sort-wrap"><span class="sr-only">Sort games by</span><select data-act="slate-sort" aria-label="Sort games by">' +
      '<option value="time"' + (srt === "time" ? " selected" : "") + '>Sort: Start time</option>' +
      '<option value="plays"' + (srt === "plays" ? " selected" : "") + '>Sort: Most plays</option>' +
      '<option value="gap"' + (srt === "gap" ? " selected" : "") + '>Sort: Biggest gap</option>' +
      "</select></label>" +
      (flt !== "all" ? '<span class="slate-count muted small">' + shownCount + " of " + totalCount + "</span>" : "") +
      "</div>";
  }

  // ----- 14. Injury board -----
  function isAbsenceStatus(r) {
    if (!r) return false;
    if (r.group === "out") return true;
    return /doubtful|suspended|opt[s-]?out|injured reserve|\bir\b|\bdnp\b/i.test(String(r.status || "") + " " + String(r.label || ""));
  }

  function injuryContext(g) {
    var gid = gameKey(g);
    var drivers = (g && Array.isArray(g.drivers) ? g.drivers : []).map(String);
    var chips = (g && Array.isArray(g.context_chips) ? g.context_chips : []).map(function (c) { return String((c && c.text) || "").toLowerCase(); });
    var liGame = state.lineInsights && state.lineInsights.games ? state.lineInsights.games[gid] : null;
    var liText = liGame ? JSON.stringify(liGame).toLowerCase() : "";
    var propMap = propsFor(g) || {};
    var propNames = Object.create(null);
    Object.keys(propMap).forEach(function (k) { propNames[k.toLowerCase()] = true; });
    return { drivers: drivers, chips: chips, liText: liText, propNames: propNames };
  }

  function injuryImportance(g, r, ctx) {
    if (!r) return { score: 0, impactText: "" };
    var c = ctx || injuryContext(g);
    var name = String(r.player || "").trim();
    var nl = name.toLowerCase();
    var st = String(r.status || "") + " " + String(r.label || "");
    var isIr = /injured reserve|\bir\b|\bpup\b|\bltir\b/i.test(st);
    var pos = String(r.position || "").toUpperCase();
    var score = 0, impactText = "";

    if (nl) {
      for (var i = 0; i < c.drivers.length; i++) {
        var d = c.drivers[i];
        if (d.toLowerCase().indexOf(nl) !== -1) {
          var pm = d.match(/([+-]?\d+(?:\.\d+)?)\s*p(?:ts?|oints?)/i);
          var pts = pm ? Math.abs(parseFloat(pm[1])) : 0;
          if (pts >= 1) {
            score += 50 + Math.round(pts * 10);
            impactText = "~" + fixed(pts, 1) + " pts";
          } else {
            score += isIr ? 18 : 30;
          }
          break;
        }
      }
      if (c.liText && c.liText.indexOf(nl) !== -1) score += 35;
      if (c.propNames[nl]) score += 25;
      for (var j = 0; j < c.chips.length; j++) {
        if (c.chips[j].indexOf(nl) !== -1) { score += 15; break; }
      }
    }
    if (!isIr && g && ((g.sport === "nfl" && pos === "QB") || (g.sport === "nhl" && pos === "G"))) {
      score += 30;
    }
    return { score: score, impactText: impactText };
  }

  function isKeyAbsence(r, g, ctx) {
    if (!isAbsenceStatus(r)) return false;
    if (!g) return true;
    return injuryImportance(g, r, ctx).score >= 25;
  }

  function slateInjuries(filter) {
    var list = slateUpcoming();
    if (state.sport === "soccer" && state.soccerLeague !== "all") {
      list = list.filter(function (g) { return ((g.soccer || {}).league_code || "") === state.soccerLeague; });
    }
    var out = [];
    list.forEach(function (g) {
      var ctx = injuryContext(g);
      var rows = [];
      availabilityReport(g).forEach(function (r) {
        if (r.group === "available") return;
        var imp = injuryImportance(g, r, ctx);
        if (filter === "key" && !(isAbsenceStatus(r) && imp.score >= 25)) return;
        if (filter === "questionable" && r.group !== "uncertain") return;
        rows.push(Object.assign({}, r, { _imp: imp }));
      });
      if (!rows.length) return;
      rows.sort(function (a, b) { return (b._imp.score - a._imp.score) || String(a.player || "").localeCompare(String(b.player || "")); });
      var keyCount = rows.filter(function (r) { return isAbsenceStatus(r) && r._imp.score >= 25; }).length;
      var maxScore = rows[0] ? rows[0]._imp.score : 0;
      out.push({ g: g, rows: rows, keyCount: keyCount, maxScore: maxScore });
    });
    return out.sort(function (a, b) {
      return (b.maxScore - a.maxScore) || (b.keyCount - a.keyCount) || (b.rows.length - a.rows.length) || ((Date.parse(a.g.start_utc) || 9e15) - (Date.parse(b.g.start_utc) || 9e15));
    });
  }

  function injuryBoardBlock() {
    var flt = state.injuryFilter || "key";
    var groups = slateInjuries(flt);
    var totalPlayers = groups.reduce(function (n, x) { return n + x.rows.length; }, 0);
    var label = flt === "key" ? "key absences" : flt === "questionable" ? "questionable players" : "listed players";
    var html = '<section class="injury-board" aria-label="Injury board">' +
      '<h2>Injury board</h2>' +
      '<p class="section-note">' + (totalPlayers ? totalPlayers + " " + label + " across " + groups.length + (groups.length === 1 ? " game" : " games") + " today." : "No " + label + " reported on today\'s slate.") + "</p>" +
      '<div class="seg" role="group" aria-label="Filter injuries">' +
      [["key", "Key absences"], ["questionable", "Questionable"], ["all", "All listed"]].map(function (x) {
        return '<button type="button" data-act="injury-filter" data-k="' + x[0] + '" aria-pressed="' + (flt === x[0]) + '">' + x[1] + "</button>";
      }).join("") + "</div>";

    if (!groups.length) {
      return html + '<div class="empty">No matching injury entries right now.</div></section>';
    }
    html += '<div class="inj-cards">' + groups.map(function (x) {
      var g = x.g;
      var byTeam = [[g.away, []], [g.home, []]];
      x.rows.forEach(function (r) {
        var mt = mediaTeam(g.sport, r.team);
        if (mt === mediaTeam(g.sport, g.away.abbr)) byTeam[0][1].push(r);
        else byTeam[1][1].push(r);
      });
      return '<article class="inj-card">' +
        '<div class="inj-card-head">' +
          '<button type="button" class="inj-game-btn" data-act="note" data-id="' + esc(gameKey(g)) + '">' + sportTag(g.sport, g) + "<b>" + esc(matchupName(g)) + "</b><small>" + esc(when(g)) + "</small></button>" +
        "</div>" +
        byTeam.filter(function (bt) { return bt[1].length; }).map(function (bt) {
          var tm = bt[0], list = bt[1];
          return '<div class="inj-team-block"><div class="inj-team-name">' + teamBadge(g.sport, tm.abbr, true) + "<span>" + esc(matchName(g, tm)) + '</span><small>' + list.length + "</small></div>" +
            '<ul class="inj-list">' + list.map(function (r) {
              var stCls = r.group === "out" ? "out" : r.group === "uncertain" ? "uncertain" : "other";
              var who = teamKnown(g.sport, tm.abbr) ? playerLink(g.sport, tm.abbr, r.player, esc(r.player), "inj-player") : '<span class="inj-player">' + esc(r.player) + "</span>";
              var meta = [r.position, r._imp && r._imp.impactText, r.detail].filter(Boolean).join(" · ");
              return '<li class="inj-row"><span class="inj-status inj-' + stCls + '">' + esc(r.label || r.status || "Out") + '</span><span class="inj-who">' + who + (meta ? '<small class="muted">' + esc(meta) + "</small>" : "") + "</span></li>";
            }).join("") + "</ul></div>";
        }).join("") +
        safely("Injury ripple", function () { return fxRipple(g, "injuries"); }) +
        "</article>";
    }).join("") + "</div></section>";
    return html;
  }

  // ---------- Features 1: injury ripple, trend builder, player comparison ----------
  var fx = { open: Object.create(null), sel: Object.create(null), history: Object.create(null), profiles: Object.create(null), trend: null };
  var fxCache = new WeakMap();
  var FX_LABEL = { min: "Minutes", toi: "Ice time", usage: "Usage share", opps: "Carries + targets", pts: "Points", reb: "Rebounds", ast: "Assists",
    fg3m: "Threes", pra: "Pts+Reb+Ast", sog: "Shots", hpts: "Points", hg: "Goals", hast: "Assists",
    pass_yds: "Pass yards", pass_tds: "Pass TDs", rush_yds: "Rush yards", tgt: "Targets", rec: "Catches", rec_yds: "Rec yards" };
  var FX_TREND_SPORTS = ["nba", "nfl", "nhl", "mlb", "ncaaf", "ncaab"];

  function fxPro(sport) { return sport === "nba" || sport === "nfl" || sport === "nhl"; }
  function fxCount(n, word) { return n + " " + (word || "game") + (n === 1 ? "" : "s"); }
  function fxDate(d) {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(String(d || ""))) return "";
    return new Intl.DateTimeFormat("en-US", { timeZone: "UTC", month: "short", day: "numeric" }).format(new Date(d + "T12:00:00Z"));
  }
  function fxFold(id, title, body, hint) {
    var open = !!fx.open[id];
    return '<details class="fx-fold"' + (open ? " open" : "") + '><summary data-act="fx-toggle" data-id="' + esc(id) + '"><span><b>' + esc(title) + "</b>" +
      (hint ? "<small>" + esc(hint) + "</small>" : "") + '</span></summary>' + (open ? '<div class="fx-body">' + body() + "</div>" : "") + "</details>";
  }
  function fxSelect(id, label, options, value, act, key, target) {
    return '<label class="fx-field"><span>' + esc(label) + '</span><select id="' + esc(id) + '" data-act="' + act + '" data-k="' + esc(key) + '" data-id="' + esc(target || "") + '">' +
      options.map(function (o) { return '<option value="' + esc(o[0]) + '"' + (String(o[0]) === String(value) ? " selected" : "") + ">" + esc(o[1]) + "</option>"; }).join("") + "</select></label>";
  }
  function fxTeamData(sport) {
    if (!state.teamFiles[sport]) loadTeamFile(sport, 0);
    var f = state.teamFiles[sport];
    return f && f.data ? f.data : null;
  }
  function fxHistory(sport) {
    var now = Date.now(), h = fx.history[sport];
    if (state.automationUrl && (!h || (!h.busy && now - h.at >= 15 * 60 * 1000))) {
      var entry = fx.history[sport] = { busy: true, at: now, data: h ? h.data : null };
      getJSON(state.automationUrl.replace("dashboard.json", "teams/history/" + sport + ".json")).then(function (x) {
        entry.busy = false; entry.at = Date.now();
        if (x && x.version === 1 && x.sport === sport && x.teams && Array.isArray(x.stats)) entry.data = x;
        scheduleRender();
      }).catch(function () { entry.busy = false; entry.at = Date.now(); scheduleRender(); });
      h = entry;
    }
    var d = h && h.data, tf = state.teamFiles[sport] && state.teamFiles[sport].data;
    if (d && tf && tf.season && d.season && Number(tf.season) !== Number(d.season)) return null;
    return d;
  }
  function fxFind(list, name, pos) {
    var best = [], score = 0;
    (list || []).forEach(function (p) {
      var s = nameMatch(p.name, name);
      if (s > score) { best = [p]; score = s; }
      else if (s && s === score) best.push(p);
    });
    if (best.length > 1 && pos) {
      var same = best.filter(function (p) { return String(p.pos || "").toUpperCase() === String(pos).toUpperCase(); });
      if (same.length) best = same;
    }
    return best.length === 1 ? best[0] : null;
  }
  function fxOut(r) {
    return !!r && (r.group === "out" || /^(out|out for season|injured reserve|ir|ltir|suspended|inactive)$/i.test(String(r.status || "")));
  }
  function fxIsOut(g, team, p) {
    return availabilityReport(g).some(function (r) {
      return fxOut(r) && canonTeam(g.sport, r.team) === canonTeam(g.sport, team) && nameMatch(p.name, r.player) > 0;
    });
  }
  function fxAvg(values) {
    var v = values.filter(num);
    return v.length ? mean(v) : null;
  }
  function fxLegacy(sport, team) {
    var page = teamPageOf(sport, team);
    if (!page) return null;
    var cached = fxCache.get(page);
    if (cached) return cached;
    var tm = canonTeam(sport, team), gamesBy = Object.create(null), players = [], seen = Object.create(null);
    (page.players || []).concat(page.extra_players || []).forEach(function (p) {
      if (!p || !Array.isArray(p.games) || !p.games.length) return;
      var id = p.player_id ? String(p.player_id) : playerBase(p.name);
      if (seen[id] || seen[playerBase(p.name) + "|" + (p.pos || "")]) return;
      seen[id] = 1; seen[playerBase(p.name) + "|" + (p.pos || "")] = 1;
      var log = Object.create(null), dates = [];
      p.games.forEach(function (gm, i) {
        if (!Array.isArray(gm) || !/^\d{4}-\d{2}-\d{2}$/.test(String(gm[0] || ""))) return;
        dates.push(gm[0]);
        if (canonTeam(sport, gm[3]) !== tm) return;
        var key = gm[6] ? "id:" + String(gm[6]) : "d:" + gm[0] + ":" + canonTeam(sport, gm[1]);
        gamesBy[key] = { key: key, date: gm[0] };
        var stats = {};
        Object.keys(p.stats || {}).forEach(function (k) {
          var a = p.stats[k] && p.stats[k][1];
          if (Array.isArray(a) && a.length === p.games.length && num(a[i])) stats[k] = a[i];
        });
        log[key] = stats;
      });
      dates.sort();
      if (!dates.length) return;
      var complete = num(p.gp) && p.gp <= p.games.length;
      var since = complete ? "" : dates[0];
      // Don't treat games before a traded player's first game with this team as absences.
      var other = p.games.filter(function (gm) { return gm && gm[3] && canonTeam(sport, gm[3]) !== tm && /^\d{4}-/.test(String(gm[0])); });
      other.forEach(function (gm) { if (gm[0] >= since) since = gm[0] + "~"; });
      players.push({ id: id, name: p.name, pos: p.pos || "", since: since, log: log });
    });
    var out = { full: false, games: Object.keys(gamesBy).map(function (k) { return gamesBy[k]; }).sort(function (a, b) { return a.date.localeCompare(b.date); }), players: players };
    out.through = out.games.length ? out.games[out.games.length - 1].date : null;
    fxCache.set(page, out);
    return out;
  }
  function fxFullTeam(sport, team, history) {
    var t = history && history.teams[canonTeam(sport, team)];
    if (!t || !Array.isArray(t.games) || !Array.isArray(t.players)) return null;
    var cached = fxCache.get(t);
    if (cached) return cached;
    var gs = t.games.map(function (g, i) { return { key: String(i), date: g[0] }; });
    var ps = t.players.map(function (p) {
      var log = Object.create(null);
      (p.rows || []).forEach(function (r) {
        if (!Array.isArray(r) || !gs[r[0]]) return;
        var stats = {};
        history.stats.forEach(function (k, j) { if (num(r[j + 1])) stats[k] = r[j + 1]; });
        log[String(r[0])] = stats;
      });
      return { id: String(p.id), name: p.name, pos: p.pos || "", since: gs[p.since || 0] ? gs[p.since || 0].date : (p.since ? "9999" : ""), log: log };
    });
    var out = { full: true, games: gs, players: ps, through: history.through };
    fxCache.set(t, out);
    return out;
  }
  function fxPlayerValues(p, k) {
    return Object.keys(p.log).map(function (id) { return p.log[id][k]; }).filter(num);
  }
  function fxImportance(sport, p) {
    var a = function (k) { return fxAvg(fxPlayerValues(p, k)) || 0; };
    if (sport === "nba") return a("min") >= 20 || a("pts") >= 12 ? a("min") + a("pts") : 0;
    if (sport === "nhl") return a("toi") >= 16 || a("hpts") >= .6 ? a("toi") + 10 * a("hpts") : 0;
    if (sport === "nfl") {
      if (p.pos === "QB" && a("pass_yds") >= 100) return 100 + a("pass_yds") / 10;
      var y = a("rush_yds") + a("rec_yds");
      return y >= 35 || a("tgt") >= 4 || a("opps") >= 8 ? y / 2 + a("tgt") * 2 : 0;
    }
    return 0;
  }
  function fxAbsences(g) {
    return availabilityReport(g).filter(fxOut);
  }
  function fxRippleData(g, team) {
    var h = fxHistory(g.sport);
    return fxFullTeam(g.sport, team, h) || fxLegacy(g.sport, team);
  }
  function fxSplit(data, injured, mate, before) {
    var out = { with: [], without: [] };
    data.games.forEach(function (gm) {
      if (before && gm.date >= before) return;
      if (injured.since && gm.date < injured.since) return;
      if (mate.since && gm.date < mate.since) return;
      var m = mate.log[gm.key];
      if (!m) return;
      (injured.log[gm.key] ? out.with : out.without).push(m);
    });
    return out;
  }
  function fxProp(g, team, p) {
    var all = propsFor(g);
    if (!all) return null;
    var list = Object.keys(all).filter(function (n) { return all[n] && canonTeam(g.sport, all[n].team) === canonTeam(g.sport, team); })
      .map(function (n) { return { name: n, pos: "", data: all[n] }; });
    var hit = fxFind(list, p.name, p.pos);
    return hit ? hit.data : null;
  }
  function fxStatValue(stats, k) {
    if (k === "pra") return num(stats.pts) && num(stats.reb) && num(stats.ast) ? stats.pts + stats.reb + stats.ast : null;
    return num(stats[k]) ? stats[k] : null;
  }
  function fxFormat(v, k) {
    if (!num(v)) return "—";
    return fixed(v, 1) + (k === "usage" ? "%" : "");
  }
  function fxMainStats(sport, p, prop) {
    var keys;
    if (sport === "nba") keys = ["min", "usage", "pts", "reb", "ast"];
    else if (sport === "nhl") keys = ["toi", "sog", "hpts"];
    else if (p.pos === "QB") keys = ["pass_yds", "pass_tds", "rush_yds"];
    else if (p.pos === "RB" || p.pos === "FB") keys = ["opps", "rush_yds", "rec", "rec_yds"];
    else keys = ["tgt", "rec", "rec_yds"];
    if (prop && prop.stats) Object.keys(prop.stats).forEach(function (k) { if (FX_LABEL[k] && keys.indexOf(k) < 0) keys.push(k); });
    return keys;
  }
  function fxMateCard(g, team, mate, split) {
    var prop = fxProp(g, team, mate), nw = split.with.length, no = split.without.length;
    var small = nw < 5 || no < 5;
    var html = '<article class="fx-player"><div class="fx-person">' + playerPicture(g.sport, team, mate.name) +
      '<div>' + playerLink(g.sport, team, mate.name, "<b>" + esc(mate.name) + "</b>", "inline-player") + '</div>' +
      (small ? '<span class="fx-small">Small sample</span>' : "") + "</div>";
    if (!nw || !no) return html + '<p class="muted small">With: ' + fxCount(nw) + " · Without: " + fxCount(no) + ". Not enough games to compare.</p></article>";
    var rows = fxMainStats(g.sport, mate, prop).map(function (k) {
      var a = fxAvg(split.with.map(function (s) { return fxStatValue(s, k); }));
      var b = fxAvg(split.without.map(function (s) { return fxStatValue(s, k); }));
      if (!num(a) && !num(b)) return "";
      var line = prop && prop.stats && prop.stats[k] && prop.stats[k].line;
      var diff = num(a) && num(b) ? Number(b.toFixed(1)) - Number(a.toFixed(1)) : 0;
      return '<tr><th scope="row">' + esc(FX_LABEL[k]) + "</th><td>" + fxFormat(a, k) + '</td><td class="' + (diff > 0 ? "up" : diff < 0 ? "down" : "") + '"><b>' + fxFormat(b, k) + "</b></td><td>" + (num(line) ? lineFmt(line) : "—") + "</td></tr>";
    }).join("");
    return html + '<table class="fx-table"><thead><tr><th scope="col">Average</th><th scope="col">With<small>' + fxCount(nw) + '</small></th><th scope="col">Without<small>' + fxCount(no) + '</small></th><th scope="col">Current line</th></tr></thead><tbody>' + rows + "</tbody></table></article>";
  }
  function fxRipple(g, place) {
    if (!g || !fxPro(g.sport) || g.past || isFinal(g) || started(g)) return "";
    var absent = fxAbsences(g);
    if (!absent.length) return "";
    var id = "ripple:" + place + ":" + gameKey(g);
    return fxFold(id, "Injury ripple", function () {
      fxTeamData(g.sport);
      var options = [];
      [g.away, g.home].forEach(function (t) {
        var team = canonTeam(g.sport, t.abbr), data = fxRippleData(g, team);
        if (!data) return;
        absent.forEach(function (r) {
          if (canonTeam(g.sport, r.team) !== team) return;
          var p = fxFind(data.players, r.player, r.position);
          if (!p) return;
          var importance = fxImportance(g.sport, p);
          if (importance > 0) options.push({ team: team, p: p, r: r, data: data, importance: importance, key: team + "|" + p.id });
        });
      });
      options.sort(function (a, b) { return b.importance - a.importance; });
      if (!options.length) {
        var loading = (fx.history[g.sport] && fx.history[g.sport].busy) || (teamBusy[g.sport]);
        return '<p class="muted small">' + (loading ? "Loading player history…" : "No dated history is available for a key player who is out.") + "</p>";
      }
      var chosen = options.filter(function (o) { return o.key === fx.sel[id]; })[0] || options[0];
      var before = isFinite(Date.parse(g.start_utc)) ? etDay(g.start_utc) : "";
      var mates = chosen.data.players.filter(function (p) { return p !== chosen.p && !fxIsOut(g, chosen.team, p); }).map(function (p) {
        var split = fxSplit(chosen.data, chosen.p, p, before);
        var prop = fxProp(g, chosen.team, p);
        var time = fxAvg(fxPlayerValues(p, g.sport === "nba" ? "min" : g.sport === "nhl" ? "toi" : "opps")) || 0;
        if (g.sport === "nfl") time += ((fxAvg(fxPlayerValues(p, "pass_yds")) || 0) / 20);
        return { p: p, split: split, prop: prop, time: time, both: split.with.length && split.without.length ? 1 : 0 };
      }).filter(function (x) { return x.split.with.length + x.split.without.length > 0; });
      mates.sort(function (a, b) { return b.both - a.both || (b.prop ? 1 : 0) - (a.prop ? 1 : 0) || b.time - a.time; });
      var html = fxSelect("fx-" + id, "Player out", options.map(function (o) { return [o.key, o.r.player + " · " + o.team]; }), chosen.key, "fx-select", "choice", id);
      html += '<p class="fx-note">Teammates\' averages per game, with and without ' + esc(chosen.r.player) + ".</p>";
      var card = function (x) { return fxMateCard(g, chosen.team, x.p, x.split); };
      if (!mates.length) html += '<p class="muted small">No teammate games to compare.</p>';
      html += mates.slice(0, 3).map(card).join("");
      if (mates.length > 3) html += fxFold(id + ":more", "More teammates (" + (mates.length - 3) + ")", function () { return mates.slice(3).map(card).join(""); });
      html += '<p class="fx-note">' + (chosen.data.full ? "This season" : "Recent published games") + (chosen.data.through ? ", through " + esc(fxDate(chosen.data.through)) : "") + ".</p>";
      html += fxFold(id + ":about", "About these numbers", function () {
        return '<p class="fx-note">Only games the teammate played for this team are counted. Without means the injured player has no recorded game for this team. Other injuries can also affect these averages; they don\'t change Russdex projections. Fewer than 5 games on either side is a small sample.</p>' +
          (g.sport === "nba" ? '<p class="fx-note">Usage share is the player\'s share of team field-goal attempts, free-throw attempts (weighted) and turnovers. It appears when season history is published.</p>' : "");
      });
      return html;
    }, absent.length ? "How teammates play without key players" : "");
  }
  function fxPropsRipple(sport) {
    var list = games().filter(function (g) { return g.sport === sport && fxPro(sport) && !g.past && !isFinal(g) && !started(g) && fxAbsences(g).length; });
    if (!list.length) return "";
    var id = "props-ripple:" + sport;
    return fxFold(id, "Injury ripple", function () {
      var g = list.filter(function (x) { return gameKey(x) === fx.sel[id]; })[0] || list[0];
      var inner = "ripple:props:" + gameKey(g);
      // The outer section is already open; show the selected game directly.
      var previous = fx.open[inner];
      fx.open[inner] = true;
      var body = fxRipple(g, "props");
      fx.open[inner] = previous;
      var start = body.indexOf('<div class="fx-body">');
      if (start >= 0) body = body.slice(start + '<div class="fx-body">'.length).replace(/<\/div><\/details>$/, "");
      return fxSelect("fx-" + id, "Game", list.map(function (x) { return [gameKey(x), matchupName(x)]; }), gameKey(g), "fx-select", "choice", id) + body;
    }, "Teammate stats and current prop lines");
  }

  function fxDayDiff(a, b) {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(String(a || "")) || !/^\d{4}-\d{2}-\d{2}$/.test(String(b || ""))) return null;
    return Math.round((Date.parse(b + "T00:00:00Z") - Date.parse(a + "T00:00:00Z")) / 86400000);
  }
  function fxRestOptions(sport) {
    if (sport === "nfl" || sport === "ncaaf") return [["any", "Any rest"], ["short", "Short week (5 days or less)"], ["normal", "6–7 days between games"], ["long", "8+ days between games"]];
    return [["any", "Any rest"], ["b2b", "Back-to-back"], ["one", "One day off"], ["rested", "Two or more days off"]];
  }
  function fxSpreadOptions(sport) {
    if (sport === "nhl" || sport === "mlb") return [["any", "Any size"], ["small", "Under 1.5"], ["medium", "1.5"], ["large", "Over 1.5"]];
    if (sport === "nfl" || sport === "ncaaf") return [["any", "Any size"], ["small", "3 or less"], ["medium", "Over 3 to 7"], ["large", "Over 7"]];
    return [["any", "Any size"], ["small", "3.5 or less"], ["medium", "Over 3.5 to 8.5"], ["large", "Over 8.5"]];
  }
  function fxSpreadSize(sport, spread) {
    if (!num(spread)) return null;
    var a = Math.abs(spread);
    if (sport === "nhl" || sport === "mlb") return a < 1.5 ? "small" : a === 1.5 ? "medium" : "large";
    if (sport === "nfl" || sport === "ncaaf") return a <= 3 ? "small" : a <= 7 ? "medium" : "large";
    return a <= 3.5 ? "small" : a <= 8.5 ? "medium" : "large";
  }
  function fxRestMatch(gap, filter) {
    if (filter === "any") return true;
    if (!num(gap)) return false;
    if (filter === "b2b") return gap <= 1;
    if (filter === "one") return gap === 2;
    if (filter === "rested") return gap >= 3;
    if (filter === "short") return gap <= 5;
    if (filter === "normal") return gap >= 6 && gap <= 7;
    if (filter === "long") return gap >= 8;
    return false;
  }
  function fxRole(sport, spread, ml, prob) {
    if (sport === "nhl" || sport === "mlb") {
      if (num(prob)) return prob > .5 ? "favorite" : prob < .5 ? "underdog" : "even";
      if (num(ml) && ml !== 0) return ml < 0 ? "favorite" : ml > 100 ? "underdog" : "even";
      return null;
    }
    if (num(spread)) return spread < 0 ? "favorite" : spread > 0 ? "underdog" : "even";
    return null;
  }
  function fxTrendMatch(x, f) {
    if (f.location !== "any" && x.location !== f.location) return false;
    if (f.role !== "any" && x.role !== f.role) return false;
    if (!fxRestMatch(x.gap, f.rest)) return false;
    if (f.size !== "any" && fxSpreadSize(f.sport, x.spread) !== f.size) return false;
    return true;
  }
  function fxTrendHistory(data, f, today) {
    var out = { teamGames: 0, spread: [0, 0, 0], total: [0, 0, 0], spreadGames: 0, totalGames: 0 };
    if (!data || !data.teams) return out;
    var totals = Object.create(null);
    var collegePair = new Map();
    if (COLLEGE[f.sport]) {
      var byDay = Object.create(null);
      Object.keys(data.teams).forEach(function (team) {
        (data.teams[team].games || []).forEach(function (r) {
          if (Array.isArray(r) && num(r[6])) (byDay[r[0]] = byDay[r[0]] || []).push({ team: team, r: r });
        });
      });
      Object.keys(byDay).forEach(function (day) {
        var rows = byDay[day];
        rows.forEach(function (a) {
          if (oppAbbr(f.sport, a.r[1])) return;
          var matches = rows.filter(function (b) {
            return b.team !== a.team && b.r[3] === a.r[4] && b.r[4] === a.r[3] && b.r[6] === a.r[6] &&
              ((a.r[2] === 2 && b.r[2] === 2) || (a.r[2] !== 2 && b.r[2] !== 2 && a.r[2] !== b.r[2]));
          });
          if (matches.length === 1) {
            collegePair.set(a.r, matches[0].team);
            if (!collegePair.has(matches[0].r)) collegePair.set(matches[0].r, a.team);
          }
        });
      });
    }
    Object.keys(data.teams).forEach(function (team) {
      var rows = (data.teams[team].games || []).filter(function (r) { return Array.isArray(r) && /^\d{4}-\d{2}-\d{2}$/.test(String(r[0])) && num(r[3]) && num(r[4]) && (!today || r[0] < today); })
        .slice().sort(function (a, b) { return a[0].localeCompare(b[0]); });
      var occurrences = Object.create(null);
      rows.forEach(function (r, i) {
        var opp = oppAbbr(f.sport, r[1]) || collegePair.get(r) || String(r[1]);
        var pair = [team + ":" + r[3], opp + ":" + r[4]].sort().join("|");
        var base = r[0] + "|" + pair;
        occurrences[base] = (occurrences[base] || 0) + 1;
        var x = { location: r[2] === 2 ? "neutral" : r[2] === 1 ? "home" : r[2] === 0 ? "road" : "", spread: r[5],
          role: fxRole(f.sport, r[5], r[7], null), gap: i ? fxDayDiff(rows[i - 1][0], r[0]) : null };
        if (!fxTrendMatch(x, f)) return;
        out.teamGames++;
        if (num(r[5])) {
          var d = r[3] - r[4] + r[5];
          out.spread[d > 0 ? 0 : d < 0 ? 1 : 2]++; out.spreadGames++;
        }
        if (num(r[6])) {
          var key = base + "|" + occurrences[base];
          if (!totals[key]) {
            totals[key] = true;
            var t = r[3] + r[4] - r[6];
            out.total[t > 0 ? 0 : t < 0 ? 1 : 2]++; out.totalGames++;
          }
        }
      });
    });
    return out;
  }
  function fxTrendToday(data, f, today) {
    var out = [];
    games().forEach(function (g) {
      if (g.sport !== f.sport || !g.away || !g.home || etDay(g.start_utc) !== today) return;
      var spread = consensusLineFor(marketOf(g, "spread")), ml = marketOf(g, "moneyline").consensus || {};
      var sides = [];
      ["away", "home"].forEach(function (side) {
        var team = canonTeam(f.sport, g[side].abbr), page = teamPageOf(f.sport, team);
        var dates = page ? (page.games || []).map(function (r) { return r[0]; }).filter(function (d) { return d < today; }) : [];
        // Include finished games that reached the board before the team history.
        (state.data.recent || []).concat(games()).forEach(function (prev) {
          if (prev.sport !== f.sport || !isFinal(prev) || !prev.away || !prev.home) return;
          if (canonTeam(f.sport, prev.away.abbr) !== team && canonTeam(f.sport, prev.home.abbr) !== team) return;
          var d = etDay(prev.start_utc);
          if (d < today || (d === today && prev !== g && Date.parse(prev.start_utc) < Date.parse(g.start_utc))) dates.push(d);
        });
        dates.sort();
        var sp = num(spread) ? (side === "home" ? spread : -spread) : null;
        var prob = side === "home" ? ml.fair_prob_b : ml.fair_prob_a;
        var x = { location: g.neutral ? "neutral" : side === "home" ? "home" : "road", spread: sp,
          role: fxRole(f.sport, sp, null, num(prob) ? prob : null), gap: dates.length ? fxDayDiff(dates[dates.length - 1], today) : null };
        if (fxTrendMatch(x, f)) sides.push({ team: g[side], spread: sp, role: x.role });
      });
      if (sides.length) out.push({ g: g, sides: sides });
    });
    return out.sort(function (a, b) { return Date.parse(a.g.start_utc) - Date.parse(b.g.start_utc); });
  }
  function fxTrend(place) {
    var id = "trend:" + place;
    return fxFold(id, "Trend builder", function () {
      if (!fx.trend) {
        var initial = place === "stats" ? (state.teamSport || state.sport) : state.sport;
        fx.trend = { sport: FX_TREND_SPORTS.indexOf(initial) >= 0 ? initial : "nba", location: "home", role: "any", rest: "any", size: "any" };
      }
      var f = fx.trend, data = fxTeamData(f.sport), today = etDay(Date.now());
      var select = function (key, label, options) { return fxSelect("fx-" + id + "-" + key, label, options, f[key], "fx-trend", key, id); };
      var html = '<div class="fx-filters">' +
        select("sport", "Sport", FX_TREND_SPORTS.map(function (s) { return [s, sportLabel(s)]; })) +
        select("location", "Home or road", [["any", "Any"], ["home", "Home"], ["road", "Road"]]) +
        select("role", "Favorite or underdog", [["any", "Any"], ["favorite", "Favorite"], ["underdog", "Underdog"]]) +
        select("rest", "Rest", fxRestOptions(f.sport)) +
        select("size", f.sport === "nhl" ? "Puck line size" : f.sport === "mlb" ? "Run line size" : "Spread size", fxSpreadOptions(f.sport)) +
        '</div>';
      if (!data) return html + '<p class="fx-note">' + (teamBusy[f.sport] ? "Loading past games…" : "Past games aren't available for this sport yet.") + "</p>";
      var h = fxTrendHistory(data, f, today);
      var rec = function (a, labels) {
        return '<b>' + a[0] + "–" + a[1] + (a[2] ? "–" + a[2] : "") + "</b><small>" + labels + (a[2] ? "–push" : "") + "</small>";
      };
      html += '<div class="fx-results"><div><span>' + (f.sport === "nhl" ? "Against puck line" : f.sport === "mlb" ? "Against run line" : "Against the spread") + "</span>" +
        (h.spreadGames ? rec(h.spread, "Cover–miss") : "<b>—</b><small>No lines</small>") + "<small>" + fxCount(h.spreadGames) + "</small>" +
        (h.spreadGames < 20 ? '<em class="fx-small">Small sample</em>' : "") + "</div><div><span>Over / under</span>" +
        (h.totalGames ? rec(h.total, "Over–under") : "<b>—</b><small>No lines</small>") + "<small>" + fxCount(h.totalGames) + "</small>" +
        (h.totalGames < 20 ? '<em class="fx-small">Small sample</em>' : "") + "</div></div>";
      html += '<p class="fx-note">' + h.teamGames + (h.teamGames === 1 ? " matching team game" : " matching team games") + " this season. Past trends don't guarantee future results.</p>";
      var todayGames = fxTrendToday(data, f, today);
      html += "<h4>Today's matching games (" + todayGames.length + ")</h4>";
      if (!todayGames.length) html += '<p class="fx-note">No games today match these filters.</p>';
      var row = function (x) {
        var g = x.g;
        return '<li><button type="button" class="fx-game" data-act="note" data-id="' + esc(gameKey(g)) + '"><span class="fx-game-top"><b>' + esc(matchupName(g)) + "</b><small>" +
          esc(isFinal(g) ? "Final" : started(g) ? "Started" : when(g)) + ' ›</small></span><span class="fx-game-sides">' +
          x.sides.map(function (s) { return '<span>' + teamBadge(g.sport, s.team.abbr, true) + esc(s.team.abbr) + (num(s.spread) ? " " + esc(spreadFmt(s.spread)) : "") + "</span>"; }).join("") + "</span></button></li>";
      };
      html += '<ul class="fx-games">' + todayGames.slice(0, 5).map(row).join("") + "</ul>";
      if (todayGames.length > 5) html += fxFold(id + ":more", "Show " + (todayGames.length - 5) + " more games", function () { return '<ul class="fx-games">' + todayGames.slice(5).map(row).join("") + "</ul>"; });
      html += fxFold(id + ":about", "How these are counted", function () {
        return '<p class="fx-note">Spread results are for the team matching your filters. If both teams match, each counts against the spread, but the game counts once for over/under. Games without a saved line are left out of that record. Neutral-site games are neither home nor road. Under 20 games is a small sample.' +
          (f.sport === "nhl" || f.sport === "mlb" ? " Favorites and underdogs come from the moneyline." : "") + "</p>";
      });
      return html;
    }, "Filter past games and find today's matches");
  }

  function fxComparePlayers(sport, team) {
    var page = teamPageOf(sport, team), seen = Object.create(null), out = [];
    if (!page) return out;
    (page.players || []).concat(page.extra_players || []).forEach(function (p) {
      if (!p || !p.name || !p.stats) return;
      var id = p.player_id ? String(p.player_id) : "";
      var key = playerBase(p.name) + "|" + (sport === "nhl" ? p.pos || "" : "");
      if ((id && seen["id:" + id]) || seen[key]) return;
      if (id) seen["id:" + id] = 1;
      seen[key] = 1;
      out.push({ p: p, key: id || key });
    });
    return out;
  }
  function fxRecent(p, k, n) {
    var a = p && p.stats && p.stats[k] && p.stats[k][1];
    return Array.isArray(a) ? a.slice(-n).filter(num) : [];
  }
  function fxPrimary(sport, p) {
    if (sport === "nba") return "pts";
    if (sport === "nhl") return "sog";
    if (p.pos === "QB" || (p.stats && p.stats.pass_yds)) return "pass_yds";
    if (p.pos === "RB" || (p.stats && p.stats.rush_yds && !p.stats.rec_yds)) return "rush_yds";
    return "rec_yds";
  }
  function fxCompare(g) {
    if (!g || !fxPro(g.sport) || g.past) return "";
    var id = "compare:" + gameKey(g);
    return fxFold(id, "Compare players", function () {
      var data = fxTeamData(g.sport);
      if (!data) return '<p class="fx-note">' + (teamBusy[g.sport] ? "Loading players…" : "Player history isn't available for this game.") + "</p>";
      var lists = [g.away, g.home].map(function (t) { return fxComparePlayers(g.sport, t.abbr); });
      if (!lists[0].length || !lists[1].length) return '<p class="fx-note">Player game logs aren\'t available for both teams.</p>';
      var n = fx.sel[id + ":n"] === "10" ? 10 : 5;
      var chosen = [];
      [0, 1].forEach(function (i) {
        var list = lists[i], team = [g.away, g.home][i].abbr;
        var hit = list.filter(function (x) { return x.key === fx.sel[id + ":" + i]; })[0];
        if (!hit) {
          var available = list.filter(function (x) { return !fxIsOut(g, team, x.p); });
          if (!available.length) available = list;
          if (i === 1 && g.sport === "nfl" && chosen[0]) {
            var pos = chosen[0].p.pos;
            hit = available.filter(function (x) { return x.p.pos === pos; })[0];
          }
          hit = hit || available[0];
        }
        chosen.push(hit);
      });
      var html = '<div class="fx-compare-head">' + [0, 1].map(function (i) {
        var t = [g.away, g.home][i], p = chosen[i].p;
        return '<div class="fx-compare-side"><div class="fx-compare-person">' + playerPicture(g.sport, t.abbr, p.name) + "<span>" + esc(t.abbr) + (p.pos ? " · " + esc(p.pos) : "") + "</span></div>" +
          fxSelect("fx-" + id + "-" + i, "Choose " + t.abbr + " player", lists[i].map(function (x) { return [x.key, x.p.name + (fxIsOut(g, t.abbr, x.p) ? " (out)" : "")]; }), chosen[i].key, "fx-select", "choice", id + ":" + i) + "</div>";
      }).join("") + "</div>";
      html += '<div class="fx-period" role="group" aria-label="Games to compare">' + [5, 10].map(function (v) {
        return '<button type="button" data-act="fx-period" data-id="' + esc(id) + '" data-k="' + v + '" aria-pressed="' + (n === v) + '">Last ' + v + " games</button>";
      }).join("") + "</div>";
      var keys = [];
      chosen.forEach(function (c) { fxMainStats(g.sport, c.p, null).forEach(function (k) { if (k !== "usage" && k !== "opps" && keys.indexOf(k) < 0) keys.push(k); }); });
      if (g.sport === "nhl") keys.push("hg", "hast");
      var rows = keys.map(function (k) {
        var vals = chosen.map(function (c) { return fxAvg(fxRecent(c.p, k, n)); });
        if (!vals.some(num)) return "";
        return '<tr><th scope="row">' + esc(FX_LABEL[k]) + "</th>" + vals.map(function (v) { return "<td>" + fxFormat(v, k) + "</td>"; }).join("") + "</tr>";
      }).join("");
      var counts = chosen.map(function (c) {
        var p = c.p, max = 0;
        Object.keys(p.stats || {}).forEach(function (k) { max = Math.max(max, fxRecent(p, k, n).length); });
        return max;
      });
      html += '<table class="fx-table fx-compare"><thead><tr><th scope="col">Average</th>' + [0, 1].map(function (i) {
        return '<th scope="col">' + esc([g.away, g.home][i].abbr) + "<small>" + fxCount(counts[i]) + "</small></th>";
      }).join("") + "</tr></thead><tbody>" + rows + "</tbody></table>";
      var primary = chosen.map(function (c) { return fxPrimary(g.sport, c.p); });
      html += "<h4>Consistency</h4><table class=\"fx-table fx-compare\"><tbody>" +
        '<tr><th scope="row">Stat</th>' + primary.map(function (k) { return "<td>" + esc(FX_LABEL[k]) + "</td>"; }).join("") + "</tr>" +
        '<tr><th scope="row">Low–high</th>' + chosen.map(function (c, i) {
          var v = fxRecent(c.p, primary[i], n);
          return "<td>" + (v.length ? lineFmt(Math.min.apply(null, v)) + "–" + lineFmt(Math.max.apply(null, v)) : "—") + "</td>";
        }).join("") + "</tr>" +
        '<tr><th scope="row">Average swing</th>' + chosen.map(function (c, i) {
          var v = fxRecent(c.p, primary[i], n), a = fxAvg(v);
          return "<td>" + (v.length >= 2 ? "±" + fixed(mean(v.map(function (x) { return Math.abs(x - a); })), 1) : "—") + "</td>";
        }).join("") + "</tr></tbody></table>";
      html += '<p class="fx-note">Average swing is how far a game usually was from that player\'s average. Lower means steadier.</p>';
      if (counts.some(function (c) { return c < 5; })) html += '<p class="fx-note"><span class="fx-small">Small sample</span> Fewer than 5 games for one or both players.</p>';
      html += fxFold(id + ":games", "Game-by-game values", function () {
        return chosen.map(function (c, i) {
          var p = c.p, k = primary[i], a = p.stats[k] && p.stats[k][1] || [], start = Math.max(0, a.length - n);
          return '<div class="fx-log"><b>' + esc(p.name) + " · " + esc(FX_LABEL[k]) + "</b><ul>" + a.slice(start).map(function (v, j) {
            var gm = Array.isArray(p.games) && p.games.length === a.length ? p.games[start + j] : null;
            return "<li><span>" + esc(gm ? fxDate(gm[0]) + (gm[1] ? " · " + (gm[2] === 1 ? "vs " : gm[2] === 2 ? "vs " : "at ") + gm[1] : "") : "Game " + (j + 1)) + "</span><b>" + (num(v) ? lineFmt(v) : "—") + "</b></li>";
          }).reverse().join("") + "</ul></div>";
        }).join("");
      });
      return html;
    }, "Recent production, consistency and playing time");
  }

  function fxClick(act, t, ev) {
    if (act === "fx-toggle") {
      if (ev && ev.preventDefault) ev.preventDefault();
      var id = t.getAttribute("data-id");
      fx.open[id] = !fx.open[id];
      render();
      return true;
    }
    if (act === "fx-period") {
      fx.sel[t.getAttribute("data-id") + ":n"] = t.getAttribute("data-k") === "10" ? "10" : "5";
      render(); return true;
    }
    return false;
  }
  function fxChange(t) {
    var act = t.getAttribute("data-act");
    if (act !== "fx-select" && act !== "fx-trend") return false;
    if (act === "fx-select") fx.sel[t.getAttribute("data-id")] = t.value;
    else if (fx.trend) {
      var k = t.getAttribute("data-k");
      if (k === "sport" && FX_TREND_SPORTS.indexOf(t.value) >= 0) {
        fx.trend.sport = t.value;
        if (!fxRestOptions(t.value).some(function (o) { return o[0] === fx.trend.rest; })) fx.trend.rest = "any";
      } else if (["location", "role", "rest", "size"].indexOf(k) >= 0) fx.trend[k] = t.value;
    }
    if (document.activeElement && document.activeElement.blur) document.activeElement.blur();
    render();
    return true;
  }


  // ----- 7. Global search (games, teams, players) -----
  function searchCatalog(rawQuery) {
    var q = String(rawQuery || "").trim().toLowerCase();
    if (!q) return { games: [], teams: [], players: [] };
    var tokens = q.split(/\s+/).filter(Boolean);
    function matches(hay) {
      var s = String(hay || "").toLowerCase();
      return tokens.every(function (tk) { return s.indexOf(tk) !== -1; });
    }

    var seenG = Object.create(null), gameHits = [];
    games().concat(lateGames()).forEach(function (g) {
      if (!g || !g.away || !g.home) return;
      var id = gameKey(g);
      if (seenG[id]) return;
      seenG[id] = true;
      var hay = [g.sport, sportLabel(g.sport), g.away.abbr, g.away.name, nick(g.sport, g.away), g.home.abbr, g.home.name, nick(g.sport, g.home), (g.soccer || {}).league_name || ""].join(" ");
      if (matches(hay)) gameHits.push(g);
    });

    var seenT = Object.create(null), teamHits = [];
    var sportsObj = (state.teams && state.teams.sports) || {};
    Object.keys(sportsObj).forEach(function (sp) {
      var list = (sportsObj[sp] && sportsObj[sp].teams) || [];
      list.forEach(function (t) {
        if (!t || !t.abbr) return;
        var tk = sp + ":" + t.abbr;
        if (seenT[tk]) return;
        var hay = [sp, sportLabel(sp), t.abbr, t.short, t.name, t.league || ""].join(" ");
        if (matches(hay)) {
          seenT[tk] = true;
          teamHits.push({ sport: sp, abbr: t.abbr, name: t.name || t.short || t.abbr, record: t.record || "" });
        }
      });
    });

    var seenP = Object.create(null), playerHits = [];
    function addPlayer(sport, team, name, note) {
      if (!sport || !name) return;
      var pk = sport + ":" + (team ? canonTeam(sport, team) : "-") + ":" + playerBase(name);
      if (seenP[pk]) return;
      var hay = [name, team, sport, sportLabel(sport), note || ""].join(" ");
      if (matches(hay)) {
        seenP[pk] = true;
        playerHits.push({ sport: sport, team: team || "", name: name, note: note || "" });
      }
    }
    var pg = (state.props && state.props.games) || {};
    Object.keys(pg).forEach(function (gk) {
      var sp = gk.split(":")[0], playersMap = pg[gk] || {};
      Object.keys(playersMap).forEach(function (name) {
        var row = playersMap[name] || {};
        addPlayer(sp, row.team || "", name, "Props today");
      });
    });
    Object.keys(state.teamFiles || {}).forEach(function (sp) {
      var tf = state.teamFiles[sp], teamsMap = tf && tf.data && tf.data.teams;
      if (!teamsMap) return;
      Object.keys(teamsMap).forEach(function (abbr) {
        ((teamsMap[abbr] && teamsMap[abbr].players) || []).concat((teamsMap[abbr] && teamsMap[abbr].extra_players) || []).forEach(function (pl) {
          if (pl && pl.name) addPlayer(sp, abbr, pl.name, pl.pos || "");
        });
      });
    });
    games().forEach(function (g) {
      availabilityReport(g).forEach(function (r) {
        if (r && r.player) addPlayer(g.sport, r.team || "", r.player, r.label || r.status || "");
      });
    });

    return {
      games: gameHits.slice(0, 8),
      teams: teamHits.slice(0, 8),
      players: playerHits.slice(0, 10)
    };
  }

  function renderGlobalSearchHtml(query) {
    var q = String(query || "");
    var trimmed = q.trim();
    var res = trimmed ? searchCatalog(trimmed) : { games: [], teams: [], players: [] };
    var total = res.games.length + res.teams.length + res.players.length;
    var body = "";
    if (!trimmed) {
      body = '<p class="gsearch-hint">Search any matchup, team, club, fighter, or player across Degenerate Sports Club.</p>';
    } else if (!total) {
      body = '<p class="gsearch-empty">No matches for "' + esc(trimmed) + '".</p>';
    } else {
      if (res.games.length) {
        body += '<div class="gsearch-group"><h3>Games (' + res.games.length + ')</h3><ul>' + res.games.map(function (g) {
          return '<li><button type="button" class="gsearch-item" data-act="gsearch-game" data-id="' + esc(gameKey(g)) + '">' +
            sportTag(g.sport, g) + '<span class="gsearch-label"><b>' + esc(matchupName(g)) + '</b><small>' + esc(when(g)) + "</small></span></button></li>";
        }).join("") + "</ul></div>";
      }
      if (res.teams.length) {
        body += '<div class="gsearch-group"><h3>Teams &amp; Fighters (' + res.teams.length + ')</h3><ul>' + res.teams.map(function (t) {
          return '<li><button type="button" class="gsearch-item" data-act="gsearch-team" data-k="' + esc(t.sport) + '" data-id="' + esc(t.abbr) + '">' +
            sportTag(t.sport) + '<span class="gsearch-label"><b>' + esc(t.name) + '</b><small>' + esc(t.abbr + (t.record ? " · " + t.record : "")) + "</small></span></button></li>";
        }).join("") + "</ul></div>";
      }
      if (res.players.length) {
        body += '<div class="gsearch-group"><h3>Players (' + res.players.length + ')</h3><ul>' + res.players.map(function (p) {
          return '<li><button type="button" class="gsearch-item" data-act="gsearch-player" data-k="' + esc(p.sport) + '" data-id="' + esc(p.team || "-") + '" data-n="' + esc(p.name) + '">' +
            sportTag(p.sport) + '<span class="gsearch-label"><b>' + esc(p.name) + '</b><small>' + esc([p.team, p.note].filter(Boolean).join(" · ")) + "</small></span></button></li>";
        }).join("") + "</ul></div>";
      }
    }
    return '<div class="gsearch-panel">' +
      '<div class="gsearch-bar">' +
        '<input id="globalSearchInput" type="search" data-act="gsearch-input" value="' + esc(q) + '" placeholder="Search games, teams, players…" autocomplete="off" aria-label="Search games, teams, and players">' +
        (q ? '<button type="button" class="gsearch-clear" data-act="gsearch-clear" aria-label="Clear search">×</button>' : "") +
        '<button type="button" class="gsearch-close" data-act="gsearch-close">Close</button>' +
      "</div>" +
      '<div id="globalSearchResults" class="gsearch-results">' + body + "</div>" +
      "</div>";
  }

  function renderGlobalSearch(focusInput) {
    var box = document.getElementById ? document.getElementById("globalSearch") : null;
    if (!box) return;
    if (!state.searchOpen) {
      box.hidden = true;
      box.innerHTML = "";
      return;
    }
    box.hidden = false;
    var existingInput = document.getElementById("globalSearchInput");
    var existingRes = document.getElementById("globalSearchResults");
    if (existingInput && existingRes && !focusInput) {
      var tmp = renderGlobalSearchHtml(state.searchQuery);
      var m = /<div id="globalSearchResults" class="gsearch-results">([\s\S]*)<\/div><\/div>$/.exec(tmp);
      if (m) existingRes.innerHTML = m[1];
      return;
    }
    box.innerHTML = renderGlobalSearchHtml(state.searchQuery);
    if (focusInput) {
      var inp = document.getElementById("globalSearchInput");
      if (inp && inp.focus) { try { inp.focus(); } catch (e) {} }
    }
  }

  function openGlobalSearch() {
    state.searchOpen = true;
    if (!state.props && typeof loadProps === "function") loadProps();
    var base = state.automationUrl ? state.automationUrl.replace("dashboard.json", "") : "./data/";
    if (!state.teams) {
      getJSON(base + "teams.json").then(function (x) {
        if (x && x.sports) { state.teams = x; learnColors(); if (state.searchOpen) renderGlobalSearch(false); }
      }).catch(function () {});
    }
    if (!state.props) {
      getJSON(base + "props.json").then(function (p) {
        if (p && p.games) { state.props = p; if (state.searchOpen) renderGlobalSearch(false); }
      }).catch(function () {});
    }
    renderGlobalSearch(true);
  }

  function closeGlobalSearch() {
    state.searchOpen = false;
    renderGlobalSearch(false);
  }

  // ---------- Live community picks on Today ----------
  // One small request for the newest picks. If it fails or there is nothing yet, Today works exactly the same.
  var COMMUNITY_API = { url: "https://fvzbvcfklwkafnlwfqdz.supabase.co", key: "sb_publishable_WZO1jGY6pzk2EHVQwxs-fQ_BaZzk2aK" };
  var liveFeed = { at: 0, busy: false, items: null };
  function openCommunityUser(name) {
    var next = /^[A-Za-z0-9_]{3,20}$/.test(name || "") ? name : null;
    if (state.view === "community" && (state.commUser || null) === next) return;
    state.commUser = next; setView("community");
  }
  // Keeps the address in step when someone switches tabs inside Community.
  function communityTabChanged(k) {
    state.commTab = k === "games" || k === "members" ? k : null;
    if (state.view !== "community" || state.commUser) return;
    var app = $("#app"); if (app && app.setAttribute) app.setAttribute("data-comm", "c:" + (state.commTab || ""));
    try { history.replaceState(history.state, "", viewHash("community")); } catch (e) {}
  }
  function communityTeams() {
    var out = [], sports = ((state.teams || {}).sports) || {};
    ["nfl", "nba", "nhl", "mlb", "ncaaf", "ncaab"].forEach(function (s) {
      ((sports[s] || {}).teams || []).forEach(function (t) { if (t && /^[A-Z0-9&-]{1,6}$/.test(t.abbr || "")) out.push({ key: s + "/" + t.abbr, sport: s, abbr: t.abbr, name: t.name || t.abbr }); });
    });
    return out;
  }
  function commAvatar(p, size) {
    var name = String(p.username || "?"), hue = 0;
    for (var i = 0; i < name.length; i++) hue = (hue * 31 + name.charCodeAt(i)) % 360;
    var pic = p.avatar_version && /^[0-9a-f-]{36}$/.test(p.user_id || "") ? '<img src="' + COMMUNITY_API.url + "/storage/v1/object/public/avatars/" + p.user_id + "/avatar.jpg?v=" + Number(p.avatar_version) + '" alt="" loading="lazy" onerror="this.remove()">' : "";
    return '<span class="comm-avatar ' + (size || "") + '" style="--h:' + hue + '" aria-hidden="true">' + esc(name.slice(0, 1).toUpperCase()) + pic + "</span>";
  }
  function commAgo(iso) { var s = Math.max(0, (Date.now() - Date.parse(iso)) / 1000); return s < 60 ? "now" : s < 3600 ? Math.floor(s / 60) + "m" : s < 86400 ? Math.floor(s / 3600) + "h" : Math.floor(s / 86400) + "d"; }
  function commPick(p) { var n = Number(p.line); return p.market === "moneyline" ? (p.side === "DRAW" ? "Draw" : p.side + " ML") : p.market === "total" ? (p.side === "under" ? "Under " : "Over ") + n : p.side + " " + (n > 0 ? "+" : "") + n; }
  function liveStrip() {
    var list = (liveFeed.items || []).filter(function (p) { return Date.now() - Date.parse(p.created_at) < 1728e5; });
    var head = '<div class="live-strip-head"><h2><i class="live-dot" aria-hidden="true"></i>Community picks</h2><div class="comm-live-actions"><button type="button" class="text-link small" data-act="comm-feed">See all</button><button type="button" class="btn primary comm-add-pick" data-act="comm-open-post">+ Add pick</button></div></div>';
    if (!list.length) return '<section class="live-strip empty" aria-label="Community picks">' + head + '</section>';
    return '<section class="live-strip" aria-label="Live community picks">' + head + '<div class="live-strip-row">' + list.map(function (p) {
      return '<article class="live-pick"><button type="button" class="live-pick-who" data-act="comm-user" data-u="' + esc(p.username) + '">' + commAvatar(p, "sm") + "<b>" + esc(p.username) + "</b><small>" + commAgo(p.created_at) + "</small></button>" +
        '<button type="button" class="live-pick-what" data-act="comm-game" data-gid="' + esc(p.game_id) + '"><b>' + esc(commPick(p)) + "</b><span>" + american(p.price) + "</span><small>" + (p.units != null ? Number(p.units) + "u · " : "") + esc(p.away_abbr + " @ " + p.home_abbr) + (p.status === "won" ? ' · <i class="up">Won</i>' : p.status === "lost" ? ' · <i class="down">Lost</i>' : "") + "</small>" + (p.source_username && (p.source_kind === "tail" || p.source_kind === "fade") ? '<small class="live-attribution">' + (p.source_kind === "tail" ? "Tailed @" : "Faded @") + esc(p.source_username) + '</small>' : "") + (p.note ? '<em>' + esc(p.note) + "</em>" : "") + "</button></article>";
    }).join("") + "</div></section>";
  }
  function loadLiveFeed() {
    if (state.view !== "slate" || liveFeed.busy || Date.now() - liveFeed.at < 45000 || typeof fetch !== "function" || document.hidden) return;
    liveFeed.busy = true; liveFeed.at = Date.now();
    fetch(COMMUNITY_API.url + "/rest/v1/rpc/get_community_feed", { method: "POST", headers: { apikey: COMMUNITY_API.key, "Content-Type": "application/json" }, body: JSON.stringify({ p_mode: "latest", p_limit: 12 }) })
      .then(function (r) { return r.ok ? r.json() : null; }).then(function (x) {
        liveFeed.busy = false; if (!Array.isArray(x)) return;
        liveFeed.items = x; var el = $("#liveStrip"), row = el && el.querySelector(".live-strip-row"), left = row ? row.scrollLeft : 0;
        if (el) { el.innerHTML = safely("Live picks", liveStrip); row = el.querySelector(".live-strip-row"); if (row) row.scrollLeft = left; }
      }).catch(function () { liveFeed.busy = false; });
  }

  // ---------- Header Log in / Profile chip ----------
  var headerAuthState = { session: null, profile: null, avatarHtml: "" };
  function renderHeaderAuth() {
    var btn = $("#headerAuthBtn");
    if (!btn) return;
    if (headerAuthState.session && headerAuthState.profile && headerAuthState.profile.username) {
      var uname = headerAuthState.profile.username;
      btn.className = "top-auth-btn signed-in";
      if (btn.setAttribute) {
        btn.setAttribute("aria-label", "Open profile for " + uname);
        btn.setAttribute("title", "View your profile");
      }
      btn.innerHTML = (headerAuthState.avatarHtml || '<span class="comm-avatar xs" aria-hidden="true">' + esc(uname.slice(0, 1).toUpperCase()) + '</span>') +
        '<span class="top-auth-name">' + esc(uname) + '</span>';
    } else if (headerAuthState.session) {
      btn.className = "top-auth-btn signed-in";
      if (btn.setAttribute) {
        btn.setAttribute("aria-label", "Finish setting up your profile");
        btn.setAttribute("title", "Finish profile setup");
      }
      btn.innerHTML = '<span class="comm-avatar xs" aria-hidden="true">?</span><span class="top-auth-name">Profile</span>';
    } else {
      btn.className = "top-auth-btn";
      if (btn.setAttribute) btn.setAttribute("aria-label", "Log in with Google");
      if (btn.removeAttribute) btn.removeAttribute("title");
      btn.textContent = "Log in";
    }
  }
  if (typeof window !== "undefined") window.RussdexAskHost = {
    getData: function () { return { dashboard: state.data, props: state.props, propResults: state.propResults, dailyFive: state.dailyFive }; },
    ensureProps: function () {
      var tasks = [];
      if (!state.props) tasks.push(loadProps(false));
      else if (!state.propResults) tasks.push(loadPropResults(false));
      return Promise.all(tasks);
    },
    getSession: function () { return (headerAuthState && headerAuthState.session) || null; },
    signIn: function () {
      ensureCommunityLoaded(function (c) {
        if (c && typeof c.signIn === "function") c.signIn();
        else setView("community");
      });
    },
    teamLogo: function (sport, abbr) { try { return matchLogo({ sport: sport }, { abbr: abbr }, "ask-logo"); } catch (e) { return ""; } },
    playerPhoto: function (sport, team, name) { try { return playerPicture(sport, team, name); } catch (e) { return ""; } },
    openGame: goGame,
    openTeam: goTeam,
    openPlayer: goPlayer,
    hydrate: queueParlayMedia
  };
  if (typeof window !== "undefined") window.RussdexWelcomeHost = {
    isSignedIn: function () { return !!(headerAuthState && headerAuthState.session); },
    signIn: function () {
      ensureCommunityLoaded(function (c) {
        if (c && typeof c.signIn === "function") c.signIn();
        else setView("community");
      });
    }
  };
  // Logo helpers for parlay suggestions and the slip, which render before the community host exists.
  globalThis.RussdexParlayMarks = {
    hydrate: queueParlayMedia,
    mark: function (sport, abbr) { try { return matchLogo({ sport: sport }, { abbr: abbr }, "comm-logo"); } catch (e) { return ""; } },
    sportMark: function (sport) { try { return sportLogo(sport); } catch (e) { return ""; } },
    playerMark: function (sport, team, name) { try { return playerPicture(sport, team, name); } catch (e) { return ""; } }
  };
  function handleHeaderAuthClick() {
    if (headerAuthState.session && headerAuthState.profile && headerAuthState.profile.username) {
      openCommunityUser(headerAuthState.profile.username);
      return;
    }
    if (headerAuthState.session) {
      state.commUser = null;
      setView("community");
      return;
    }
    ensureCommunityLoaded(function (c) {
      if (c && typeof c.signIn === "function") c.signIn();
      else setView("community");
    });
  }

  // ---------- Community picks (lazy-loaded only when opened) ----------
  var communityLoadPromise = null;
  function ensureCommunityLoaded(cb) {
    window.RussdexCommunityHost = { toast: showToast, openUser: openCommunityUser, openTeam: goTeam, tabChanged: communityTabChanged, authChanged: function (info) { headerAuthState = info || { session: null, profile: null, avatarHtml: "" }; renderHeaderAuth(); if (window.RussdexWelcome && typeof window.RussdexWelcome.onAuthChange === "function") window.RussdexWelcome.onAuthChange(headerAuthState); if (window.RussdexAsk && typeof window.RussdexAsk.onAuthChange === "function") window.RussdexAsk.onAuthChange(headerAuthState); }, colors: function (sport, abbr) { return (TEAM_COLORS[sport] || {})[mediaTeam(sport, abbr)] || null; }, logo: function (sport, abbr) { try { return matchLogo({ sport: sport }, { abbr: abbr }, "gp-logo"); } catch (e) { return ""; } },
      go: function (tab) { state.commUser = null; state.commTab = tab; setView("community"); }, openGame: goGame, teams: communityTeams, gameInfo: function(id) { var g = gameFor(id); return g ? {game_id:id, sport:g.sport, away_name:g.away.name || g.away.abbr, home_name:g.home.name || g.home.abbr, away_abbr:g.away.abbr, home_abbr:g.home.abbr, away_record:g.away.record || "", home_record:g.home.record || "", away_rank:g.away.rank || null, home_rank:g.home.rank || null, start_utc:g.start_utc,status:g.status} : null; },
      mark: function (sport, abbr) { try { return matchLogo({ sport: sport }, { abbr: abbr }, "comm-logo"); } catch (e) { return ""; } },
      sportMark: function (sport) { try { return sportLogo(sport); } catch (e) { return ""; } },
      playerMark: function (sport, team, name) { try { return playerPicture(sport, team, name); } catch (e) { return ""; } },
      openPlayer: function (sport, team, name) { if (window.RussdexParlays && window.RussdexParlays.closeSlip) window.RussdexParlays.closeSlip(); goPlayer(sport, team, name); },
      hydrate: queueParlayMedia,
      propData: function () { return state.props; },
      allGames: function () { var seen = {}, out = []; games().concat(lateGames(), allFinals(), aheadGames()).forEach(function (g) { if (!g || !g.away || !g.home) return; var k = gameKey(g); if (!seen[k]) { seen[k] = 1; out.push(g); } }); return out; },
      liveScores: function () { return (state.live && state.live.scores) || {}; },
      myPicks: function () { return state.myPicks || []; },
      sportLogo: sportLogo,
      sportLabel: sportLabel,
      openPlayer: goPlayer };
    if (window.RussdexCommunity) {
      if (cb) cb(window.RussdexCommunity);
      return Promise.resolve(window.RussdexCommunity);
    }
    if (!communityLoadPromise) {
      communityLoadPromise = new Promise(function (resolve, reject) {
        if (typeof document === "undefined" || !document.createElement) return reject(new Error("No DOM"));
        var s = document.createElement("script");
        var appTag = document.querySelector && document.querySelector('script[src*="app.js?v="]');
        var version = pageVersion(appTag && appTag.getAttribute("src"));
        s.src = "./community.js" + (version ? "?v=" + encodeURIComponent(version) : "");
        s.async = true;
        s.onload = function () {
          if (window.RussdexCommunity) resolve(window.RussdexCommunity);
          else { communityLoadPromise = null; reject(new Error("Community module failed to initialize")); }
        };
        s.onerror = function () {
          communityLoadPromise = null;
          reject(new Error("Could not load community module"));
        };
        (document.head || document.body).appendChild(s);
      });
    }
    return communityLoadPromise.then(function (mod) {
      if (cb) cb(mod);
      return mod;
    }).catch(function () {
      var root = document.getElementById && document.getElementById("communityRoot");
      if (root) root.innerHTML = '<p class="err">Could not load community picks right now. Try refreshing.</p>';
    });
  }

  function communityMatchupFold(g) {
    if (!g) return "";
    var gid = gameKey(g);
    return '<details class="comm-matchup-fold" data-comm-game="' + esc(gid) + '">' +
      '<summary><span>Community picks</span><small class="muted">Tap to view</small></summary>' +
      '<div class="comm-matchup-body" data-comm-game-body="' + esc(gid) + '"><p class="muted small">Tap above to load community picks for this matchup.</p></div>' +
    "</details>";
  }

  if (typeof document !== "undefined" && document.addEventListener) {
    document.addEventListener("toggle", function (e) {
      var el = e.target;
      if (el && el.tagName === "DETAILS" && el.open && el.hasAttribute("data-comm-game")) {
        var gid = el.getAttribute("data-comm-game");
        if (gid) ensureCommunityLoaded(function (c) { c.loadMatchup(gid); });
      }
    }, true);
  }

  // Game-day community features (live sweat strip and community lean row) live in community-gameday.js.
  if (typeof window !== "undefined") window.RussdexGamedayHost = {
    games: function () { try { return games().concat(lateGames()).concat(allFinals()); } catch (e) { return []; } },
    myPicks: function () { try { return state.myPicks || []; } catch (e) { return []; } }
  };
  (function loadGameday() {
    try {
      if (typeof document === "undefined" || !document.querySelector || !document.createElement) return;
      var own = document.querySelector('script[src*="app.js"]'), v = own && /\?v=[a-z0-9-]+/.exec(own.getAttribute("src") || ""), s = document.createElement("script");
      s.src = "./community-gameday.js" + (v ? v[0] : ""); s.async = true;
      (document.head || document.body).appendChild(s);
    } catch (e) {}
  })();

  // Capture Google sign-in returns before routing or lazy loading can change the URL.
  (function checkAuthReturn() {
    try {
      var loc = window.location;
      if (!loc || typeof URLSearchParams === "undefined") return;
      var q = new URLSearchParams(String(loc.search || ""));
      var h = new URLSearchParams(String(loc.hash || "").replace(/^#/, ""));
      var hasError = q.has("error") || q.has("error_code") || q.has("error_description") ||
        h.has("error") || h.has("error_code") || h.has("error_description");
      var legacy = h.has("access_token") || h.has("refresh_token");
      if (!q.has("code") && !hasError && !legacy) return;

      var error = "";
      if (hasError) {
        var kind = q.get("error") || h.get("error") || q.get("error_code") || h.get("error_code") || "";
        error = kind === "access_denied"
          ? "Google sign-in was canceled or denied. You can try again."
          : "Google sign-in didn't complete. Please try again.";
      } else if (legacy) {
        error = "Please sign in with Google again.";
      } else if (!q.get("code")) {
        error = "Google sign-in didn't complete. Please try again.";
      }

      window.RussdexCommunityAuthReturn = {
        code: error ? "" : q.get("code"),
        error: error,
        done: false
      };
      ["code", "error", "error_code", "error_description", "sb_flow_id"].forEach(function (k) { q.delete(k); });
      var rest = q.toString();
      try {
        history.replaceState(history.state, "", loc.pathname + (rest ? "?" + rest : "") + "#community");
      } catch (e) {}
      state.view = "community";
      state.commUser = null;
      // Complete sign-in even if the dashboard is slow or unavailable.
      ensureCommunityLoaded(function (c) {
        if (c && typeof c.completeAuthReturn === "function") c.completeAuthReturn();
      });
    } catch (e) {}
  })();

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", boot);
  else boot();
})();
