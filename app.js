(function () {
  "use strict";

  var CAPS = { bet: 0.01, game: 0.015, slate: 0.05 };
  var BANK_KEY = "spm_bankroll";
  var SAVED_KEY = "spm_saved_games_v1";
  var state = {
    data: null,
    view: "slate",
    sport: "all",
    query: "",
    slateSort: "start",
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
    sigSport: "all",
    sigMarket: "all",
    sigScope: "all",
    sigSort: "best",
    bankroll: 1000,
    calc: { odds: "-110", prob: "55", oddsA: "-110", oddsB: "-110", side: "a" },
    loadedAt: null,
    error: null,
    bets: [],
    guard: {},
    betKind: "paper",
    form: null,
    formError: null,
    confirmDel: null,
    confirmCool: null,
    changes: [],
    storageFailed: false,
    images: Object.create(null),
    props: null,
    propResults: null,
    propStat: {}
  };

  var TIER_RANK = { strong: 4, actionable: 3, watch: 2, suspect: 1, none: 0 };

  function $(sel, root) { return (root || document).querySelector(sel); }
  function esc(s) {
    return String(s == null ? "" : s)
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
    return titleCase(m);
  }
  function sportLabel(s) { return String(s || "").toUpperCase(); }

  function loadBankroll() {
    try {
      var v = parseFloat(localStorage.getItem(BANK_KEY));
      if (isFinite(v) && v >= 0) state.bankroll = v;
    } catch (e) {}
  }
  function saveBankroll() {
    try { localStorage.setItem(BANK_KEY, String(state.bankroll)); } catch (e) {}
  }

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
  function signalsFor(g) {
    return signals().filter(function (s) { return gameKey(s) === gameKey(g); });
  }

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
    if (order === "under_over") {
      function swap(obj, a, b) {
        if (!obj) return;
        var x = obj[a]; obj[a] = obj[b]; obj[b] = x;
      }
      data.slate.concat(data.recent || []).forEach(function (g) {
        (g.markets || []).forEach(function (m) {
          if (m.market !== "total") return;
          swap(m.model, "prob_a", "prob_b");
          swap(m.consensus, "fair_prob_a", "fair_prob_b");
          swap(m.market_informed, "prob_a", "prob_b");
        });
      });
      meta.total_probability_order = "over_under";
    }
    return data;
  }

  function totalOrderKnown(m) {
    return m.market !== "total" || state.data.meta.client_total_order !== "unknown";
  }
  function snapshotAge() {
    var t = Date.parse(state.data && state.data.meta.generated_at_et);
    return isFinite(t) && t <= Date.now() + 60000 ? Math.max(0, (Date.now() - t) / 60000) : null;
  }
  function snapshotWarning() {
    var age = snapshotAge();
    var connectionNote = state.liveBase && (state.liveStatus !== "connected" || state.source !== "live")
      ? '<div class="snapshot-warning" role="status"><b>' +
        (state.liveStatus === "connected" ? "Waiting for the model." : "Live feed reconnecting.") +
        '</b> Showing the last available snapshot until newer projections arrive.</div>' : "";
    if (state.refreshError) return connectionNote + '<div class="snapshot-warning" role="status"><b>Refresh failed.</b> Showing the last loaded snapshot. ' + esc(state.refreshError) + '</div>';
    if (age === null) return connectionNote + '<div class="snapshot-warning" role="status">Snapshot timestamp unavailable or invalid. Verify freshness before using these figures.</div>';
    if (age >= 30) return connectionNote + '<div class="snapshot-warning" role="status"><b>Older snapshot.</b> Published ' + (age >= 60 ? Math.floor(age / 60) + 'h ' + Math.floor(age % 60) + 'm' : Math.floor(age) + 'm') + ' ago. Lines and injuries may have changed.</div>';
    return connectionNote;
  }

  function topEV(g) {
    var best = null;
    signalsFor(g).forEach(function (s) {
      if (num(s.ev_cons) && (best == null || s.ev_cons > best)) best = s.ev_cons;
    });
    return best;
  }

  function gameStake(g) {
    var sum = 0;
    signalsFor(g).forEach(function (s) { sum += verdict(s).stake || 0; });
    return sum;
  }

  function spreadGap(g) {
    var sp = (g.markets || []).filter(function (m) { return m.market === "spread"; })[0];
    if (!sp || !sp.model || !sp.consensus || !num(sp.model.line) || !num(sp.consensus.line)) return Infinity;
    return Math.abs(sp.model.line - sp.consensus.line);
  }

  function filteredGames() {
    var q = state.query.trim().toLowerCase();
    var list = games().filter(function (g) {
      if (state.sport !== "all" && g.sport !== state.sport) return false;
      if (state.scope === "saved" && !state.saved[gameKey(g)]) return false;
      if (state.scope === "signals" && !allSignals().some(function (s) { return gameKey(s) === gameKey(g); })) return false;
      if (!q) return true;
      var blob = [
        g.sport, g.away && g.away.abbr, g.away && g.away.name,
        g.home && g.home.abbr, g.home && g.home.name, g.start_time_et
      ].join(" ").toLowerCase();
      return blob.indexOf(q) !== -1;
    });
    list = list.slice();
    list.sort(function (a, b) {
      if (state.slateSort === "ev") {
        var ea = topEV(a), eb = topEV(b);
        ea = ea == null ? -Infinity : ea;
        eb = eb == null ? -Infinity : eb;
        if (eb !== ea) return eb - ea;
      } else if (state.slateSort === "stake") {
        var sa = gameStake(a), sb = gameStake(b);
        if (sb !== sa) return sb - sa;
      } else if (state.slateSort === "spread") {
        var ga = spreadGap(a), gb = spreadGap(b);
        if (ga !== gb) return ga - gb;
      }
      return String(a.start_utc || "").localeCompare(String(b.start_utc || ""));
    });
    return list;
  }


  function sideName(g, market, side) {
    if (market === "total") return titleCase(side);
    return side;
  }

  function lineForSide(market, line, side, g) {
    if (market === "moneyline" || line == null) return "";
    if (market === "total") return " " + lineFmt(line);
    return " " + spreadFmt(line);
  }

  // One table per market: what the model thinks, what the market thinks, and where the best price is.
  function marketCards(g) {
    return (g.markets || []).map(function (m) {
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
        (ok ? '<table class="data chance"><thead><tr><th>Chance of</th><th>Model</th><th>Market</th></tr></thead><tbody>' + row("a", model.prob_a, cons.fair_prob_a) + row("b", model.prob_b, cons.fair_prob_b) + "</tbody></table>"
          : '<p class="muted small">' + (totalOrderKnown(m) ? "No market line yet." : "Side order unverified, so chances are hidden.") + "</p>") +
        (shopTable(m) || (quotes ? '<div class="bookpills">' + quotes + '</div>' : "")) + '</section>';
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

  function scenarioBlock(g) {
    var sc = g.scenarios || [];
    if (!sc.length) return '<p class="muted small">No Questionable or Day-To-Day star scenario split is stored for this game.</p>';
    var st = scenarioState(g);
    if (st.player >= sc.length) st.player = 0;
    var cur = sc[st.player];
    var playerBtns = sc.length > 1 ? '<div class="seg" role="group" aria-label="Scenario player">' + sc.map(function (s, i) {
      return '<button type="button" data-act="sc-player" data-id="' + esc(gameKey(g)) + '" data-player="' + i + '" class="' + (i === st.player ? "active" : "") + '">' +
        esc(s.team) + " " + esc(s.player) + "</button>";
    }).join("") + "</div>" : '<p class="small"><b>' + esc(cur.team) + " " + esc(cur.player) + "</b> · " + esc(cur.status) +
      (num(cur.p_out) ? ' · stored P(out) ' + pct(cur.p_out, 0) : "") + "</p>";

    var modes = [
      ["mix", "Weighted Mix"],
      ["plays", "Star Plays"],
      ["out", "Star Out"]
    ];
    var modeBtns = '<div class="seg" role="group" aria-label="Scenario">' + modes.map(function (m) {
      return '<button type="button" data-act="sc-mode" data-id="' + esc(gameKey(g)) + '" data-mode="' + m[0] + '" class="' + (st.mode === m[0] ? "active" : "") + '">' + m[1] + "</button>";
    }).join("") + "</div>";

    var margin, total, homeWin, score, note;
    if (st.mode === "mix") {
      margin = g.proj && g.proj.margin_home;
      total = g.proj && g.proj.total;
      homeWin = g.proj && g.proj.home_win_prob;
      score = g.proj ? { away: g.proj.away_score, home: g.proj.home_score } : null;
      note = "Weighted mix is the stored active projection" + (num(cur.p_out) ? " (P(out) " + pct(cur.p_out, 0) + ")." : ".");
    } else {
      var branch = cur[st.mode] || {};
      margin = branch.proj_margin_home;
      total = branch.proj_total;
      homeWin = branch.home_win_prob;
      score = scoresFromScenario(margin, total);
      note = (st.mode === "plays" ? "Star plays" : "Star out") + " branch stored for " + cur.player + ". Projected score is derived from that branch's stored margin and total.";
    }
    var homeAbbr = g.home && g.home.abbr;
    var awayAbbr = g.away && g.away.abbr;
    return "<h3>Questionable / Day-To-Day scenarios</h3>" +
      (sc.length > 1 ? '<p class="muted small">Each star has its own stored plays/out branch. Toggles show that star only; they do not invent a joint scenario.</p>' : "") +
      playerBtns + modeBtns +
      '<div class="scenario-readout">' +
        '<div class="stat"><div class="k">Home margin</div><div class="v">' + spreadFmt(margin) + '</div><div class="muted small">' + esc(homeAbbr) + " margin</div></div>" +
        '<div class="stat"><div class="k">' + esc(homeAbbr) + ' win</div><div class="v">' + pct(homeWin) + "</div></div>" +
        '<div class="stat"><div class="k">Proj. score</div><div class="v" style="font-size:.95rem">' +
          (score ? esc(awayAbbr) + " " + fixed(score.away, 1) + " – " + esc(homeAbbr) + " " + fixed(score.home, 1) : "—") +
        "</div><div class=\"muted small\">total " + fixed(total, 1) + "</div></div>" +
      "</div>" +
      '<p class="muted small">' + esc(note) + "</p>";
  }

  function quantileChart(q, title, zeroLine) {
    if (!q) return "";
    var pts = [
      ["q05", q.q05], ["q25", q.q25], ["q50", q.q50], ["q75", q.q75], ["q95", q.q95]
    ].filter(function (p) { return num(p[1]); });
    if (pts.length < 3) return "";
    var vals = pts.map(function (p) { return p[1]; });
    var min = Math.min.apply(null, vals);
    var max = Math.max.apply(null, vals);
    if (min === max) { min -= 1; max += 1; }
    var pad = (max - min) * 0.08;
    min -= pad; max += pad;
    var W = 340, H = 118, L = 16, R = 16, top = 28, bot = 86;
    function x(v) { return L + (v - min) / (max - min) * (W - L - R); }
    var q05 = q.q05, q25 = q.q25, q50 = q.q50, q75 = q.q75, q95 = q.q95;
    var svg = '<svg class="chart" viewBox="0 0 ' + W + " " + H + '" role="img" aria-label="' + esc(title) + ' quantile band">';
    svg += '<text x="12" y="18" fill="#9fb0c9" font-size="12">' + esc(title) + "</text>";
    if (num(q05) && num(q95)) {
      svg += '<line x1="' + x(q05) + '" y1="56" x2="' + x(q95) + '" y2="56" stroke="#64748b" stroke-width="3" stroke-linecap="round"/>';
    }
    if (num(q25) && num(q75)) {
      svg += '<rect x="' + x(q25) + '" y="44" width="' + Math.max(2, x(q75) - x(q25)) + '" height="24" rx="6" fill="#2dd4bf" opacity="0.35"/>';
    }
    if (num(q50)) {
      svg += '<line x1="' + x(q50) + '" y1="40" x2="' + x(q50) + '" y2="72" stroke="#fbbf24" stroke-width="3"/>';
    }
    if (zeroLine && min < 0 && max > 0) {
      svg += '<line x1="' + x(0) + '" y1="36" x2="' + x(0) + '" y2="76" stroke="#94a3b8" stroke-dasharray="3 3"/>';
    }
    pts.forEach(function (p) {
      svg += '<text x="' + x(p[1]) + '" y="104" fill="#cbd5e1" font-size="10" text-anchor="middle">' + esc(p[0].replace("q", "")) + " " + fixed(p[1], 0) + "</text>";
    });
    svg += "</svg>";
    return svg;
  }

  function movementChart(g) {
    var hist = g.line_history || [];
    var mv = g.movement || {};
    var series = [];
    var caption = "";
    if (hist.length >= 2) {
      series = hist.map(function (h) { return { t: h.t, spread: h.spread, total: h.total }; });
      caption = "Stored market snapshots (" + hist.length + "). Spread is the home line.";
    } else if (num(mv.spread_open) || num(mv.spread_now) || num(mv.total_open) || num(mv.total_now)) {
      series = [
        { t: "Open", spread: mv.spread_open, total: mv.total_open },
        { t: "Now", spread: mv.spread_now, total: mv.total_now }
      ];
      caption = "Only open and current consensus are stored for this game, so the chart shows those two points rather than a full snapshot history.";
    } else {
      return '<p class="muted small">No line movement is stored for this game.</p>';
    }
    var W = 340, H = 150, L = 36, R = 12, T = 24, B = 28;
    function draw(key, color) {
      var vals = series.map(function (p) { return p[key]; }).filter(num);
      if (vals.length < 2) return "";
      var min = Math.min.apply(null, vals), max = Math.max.apply(null, vals);
      if (min === max) { min -= 1; max += 1; }
      var pad = (max - min) * 0.15;
      min -= pad; max += pad;
      function x(i) { return L + (series.length === 1 ? 0 : i / (series.length - 1) * (W - L - R)); }
      function y(v) { return T + (1 - (v - min) / (max - min)) * (H - T - B); }
      var d = "";
      var dots = "";
      series.forEach(function (p, i) {
        if (!num(p[key])) return;
        d += (d ? " L " : "M ") + x(i).toFixed(1) + " " + y(p[key]).toFixed(1);
        dots += '<circle cx="' + x(i).toFixed(1) + '" cy="' + y(p[key]).toFixed(1) + '" r="3.5" fill="' + color + '"/>';
        dots += '<text x="' + x(i).toFixed(1) + '" y="' + (y(p[key]) - 8).toFixed(1) + '" fill="#e2e8f0" font-size="10" text-anchor="middle">' + fixed(p[key], 1) + "</text>";
      });
      return '<path d="' + d + '" fill="none" stroke="' + color + '" stroke-width="2.5"/>' + dots;
    }
    var labels = "";
    series.forEach(function (p, i) {
      var x = L + (series.length === 1 ? 0 : i / (series.length - 1) * (W - L - R));
      var lab = String(p.t || "");
      if (lab.length > 16) lab = lab.slice(5, 16);
      labels += '<text x="' + x.toFixed(1) + '" y="' + (H - 8) + '" fill="#9fb0c9" font-size="10" text-anchor="middle">' + esc(lab) + "</text>";
    });
    return '<svg class="chart" viewBox="0 0 ' + W + " " + H + '" role="img" aria-label="Market line movement">' +
      '<text x="12" y="16" fill="#38bdf8" font-size="11">Spread</text>' +
      '<text x="70" y="16" fill="#fbbf24" font-size="11">Total</text>' +
      draw("spread", "#38bdf8") + draw("total", "#fbbf24") + labels + "</svg>" +
      '<p class="muted small">' + esc(caption) + "</p>";
  }

  function detailBlock(g) {
    var u = g.uncertainty || {}, home = g.home && g.home.abbr || "Home";
    var chips = (g.context_chips || []).filter(function (c) { return c.kind !== "line_move" && c.kind !== "injury"; }).map(function (c) {
      return '<span class="chip ' + esc(c.tone || "") + '">' + esc(c.text) + "</span>";
    }).join("");
    var drivers = (g.drivers || []).map(function (d) { return "<li>" + esc(d) + "</li>"; }).join("");
    return '<div class="detail">' + keyPlayers(g) + (chips ? '<div class="chips">' + chips + "</div>" : "") +
      '<details class="more"' + (state.open["m:" + gameKey(g)] ? " open" : "") + '><summary data-act="more" data-id="' + esc(gameKey(g)) + '">Deeper numbers</summary>' +
      ((g.scenarios || []).length ? scenarioBlock(g) : "") +
      '<h3>Range of results</h3><p class="muted small">Half of simulated games land in the shaded band. The yellow line is the middle result.</p>' +
      quantileChart(u.margin_home, home + " winning margin", true) + quantileChart(u.total, "Total", false) +
      ((g.line_history || []).length >= 2 ? "<h3>Line movement</h3>" + movementChart(g) : "") +
      (drivers ? "<h3>What moved the projection</h3>" + '<ul class="drivers">' + drivers + "</ul>" : "") +
      '<p class="muted small">Prices are from the last update, not live. Model ' + esc(g.model_version || "") + ".</p></details></div>";
  }

  // Short team name: "Trail Blazers", "Spurs".
  function nick(sport, t) {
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
  function numbers(g) {
    var p = g.proj || {}, ml = marketOf(g, "moneyline"), sp = marketOf(g, "spread"), tot = marketOf(g, "total"), mod = (ml.model || {}).prob_b;
    return { margin: num(p.margin_home) ? p.margin_home : null, total: num(p.total) ? p.total : null, win: num(mod) ? mod : num(p.home_win_prob) ? p.home_win_prob : null,
      line: num((sp.consensus || {}).line) ? sp.consensus.line : null, tline: num((tot.consensus || {}).line) ? tot.consensus.line : null, mwin: num((ml.consensus || {}).fair_prob_b) ? ml.consensus.fair_prob_b : null };
  }
  function isFinal(g) { return !!g.result && num(g.result.away_score) && num(g.result.home_score); }

  // The sportsbook layout: each team's best spread, total and moneyline, then our number under the market's.
  function oddsGrid(g) {
    var n = numbers(g), mv = g.movement || {};
    function cell(k, side) {
      var m = marketOf(g, k), q = (m.best || []).filter(function (x) { return x.side === side; })[0];
      if (!q || !num(q.price) || (k === "total" && !totalOrderKnown(m))) return "<td>—</td>";
      var label = k === "moneyline" ? "" : k === "total" ? (side === "over" ? "O " : "U ") + lineFmt(q.line) : spreadFmt(q.line);
      return "<td>" + (label ? "<b>" + label + "</b><small>" + american(q.price) + "</small>" : "<b>" + american(q.price) + "</b>") + "</td>";
    }
    function team(t, ou) { return '<tr class="team"><th scope="row"><span class="teamname">' + teamBadge(g.sport, t.abbr) + "<b>" + esc(nick(g.sport, t)) + "</b></span></th>" + cell("spread", t.abbr) + cell("total", ou) + cell("moneyline", t.abbr) + "</tr>"; }
    function row(name, cls, a, b, c) { return '<tr class="' + cls + '"><th scope="row">' + name + "</th><td>" + a + "</td><td>" + b + "</td><td>" + c + "</td></tr>"; }
    var moved = (num(mv.spread_open) && num(n.line) && mv.spread_open !== n.line) || (num(mv.total_open) && num(n.tline) && mv.total_open !== n.tline);
    return '<table class="odds"><thead><tr><th></th><th scope="col">Spread</th><th scope="col">Total</th><th scope="col">To win</th></tr></thead><tbody>' + team(g.away, "over") + team(g.home, "under") +
      row("Our number", "ours", esc(favLine(g, num(n.margin) ? -n.margin : null)), halfPoint(n.total), esc(favChance(g, n.win))) +
      row(started(g) ? "Last line" : "Line now", "", esc(favLine(g, n.line)), lineFmt(n.tline), esc(favChance(g, n.mwin))) +
      (moved ? row("Opened", "", esc(favLine(g, mv.spread_open)), lineFmt(mv.total_open), "") : "") + "</tbody></table>";
  }

  // What happened against the line, and whether the side our number pointed to would have won.
  function gradeGame(g) {
    var n = numbers(g), h = g.result.home_score, a = g.result.away_score, margin = h - a, total = h + a, out = { margin: margin, total: total, n: n, rows: [] };
    function row(k, name, said, line, result, ours, actual) { out.rows.push({ k: k, name: name, said: said, line: line, result: result, hit: !ours || !actual ? null : ours === actual }); }
    if (num(n.line)) {
      var d = margin + n.line, side = d > 0 ? "h" : d < 0 ? "a" : null, gap = num(n.margin) ? n.margin + n.line : 0;
      row("spread", "Spread", favLine(g, num(n.margin) ? -n.margin : null), favLine(g, n.line), side ? (side === "h" ? g.home.abbr + " " + spreadFmt(n.line) : g.away.abbr + " " + spreadFmt(-n.line)) : "Push", Math.abs(gap) < 0.25 ? null : gap > 0 ? "h" : "a", side);
    }
    if (num(n.tline)) {
      var t = total - n.tline, ou = t > 0 ? "Over" : t < 0 ? "Under" : null, tg = num(n.total) ? n.total - n.tline : 0;
      row("total", "Total", halfPoint(n.total), lineFmt(n.tline), total + " " + (ou || "Push"), Math.abs(tg) < 0.25 ? null : tg > 0 ? "Over" : "Under", ou);
    }
    row("win", "Winner", favChance(g, n.win), favChance(g, n.mwin), margin ? (margin > 0 ? g.home : g.away).abbr : "Tie", !num(n.win) || n.win === 0.5 ? null : n.win > 0.5 ? "h" : "a", margin > 0 ? "h" : margin < 0 ? "a" : null);
    return out;
  }
  function finalBlock(g) {
    var x = gradeGame(g), n = x.n, digits = g.sport === "nba" || g.sport === "nfl" ? 0 : 1, known = num(n.margin) && num(n.total);
    function team(t, score, other, proj) {
      return '<tr class="team' + (score > other ? " won" : "") + '"><th scope="row"><span class="teamname">' + teamBadge(g.sport, t.abbr) + "<b>" + esc(nick(g.sport, t)) + "</b></span></th><td>" + score + "</td><td>" + (known ? fixed(proj, digits) : "—") + "</td></tr>";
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
  function finalsSummary(list) {
    var c = { spread: [0, 0], total: [0, 0], win: [0, 0] };
    list.forEach(function (g) { gradeGame(g).rows.forEach(function (r) { if (r.hit != null) c[r.k][r.hit ? 0 : 1]++; }); });
    function rec(k) { return c[k][0] + "-" + c[k][1]; }
    return '<p class="section-note">Our side went <b>' + rec("spread") + "</b> on spreads, <b>" + rec("total") + "</b> on totals and <b>" + rec("win") + "</b> picking winners. One day is mostly luck.</p>";
  }
  function myBetsOn(id) {
    return state.bets.filter(function (b) { return b.key === id; }).map(function (b) {
      return '<p class="my-bet"><span>Your ' + (b.kind === "real" ? "" : "paper ") + "bet: <b>" + esc(pickName(b)) + " " + american(b.price) + '</b></span><b class="' + (b.status === "W" ? "hit" : b.status === "L" ? "miss" : "") + '">' + ({ W: "Won", L: "Lost", P: "Push", V: "Void" }[b.status] || "Open") + "</b></p>";
    }).join("");
  }
  function injuryLine(g) {
    var by = { Out: [], Questionable: [] };
    injuries(g).forEach(function (p) { by[p[2] === "Out" ? "Out" : "Questionable"].push(esc(p[1]) + " (" + esc(p[0]) + ")"); });
    return ["Out", "Questionable"].map(function (k) { return by[k].length ? '<p class="card-verdict"><b>' + k + ":</b> " + by[k].join(", ") + "</p>" : ""; }).join("");
  }

  function gameCard(g) {
    var id = gameKey(g), open = !!state.open[id], saved = !!state.saved[id], away = g.away || {}, home = g.home || {}, ended = isFinal(g), live = !ended && started(g);
    var quality = g.data_quality_badge || "unknown", list = ended || live ? [] : allSignals().filter(function (s) { return gameKey(s) === id; });
    var status = ended ? "Final" + (/OT|SO/i.test(g.result.end_type || "") ? " (" + g.result.end_type + ")" : "") : live ? "Started. Waiting for the final score" : isFinite(Date.parse(g.start_utc)) ? formatET(g.start_utc) : g.start_time_et || "Time to be announced";
    var picks = list.filter(function (s) { return verdict(s).level === "pick"; });
    var line = picks.length ? '<p class="card-verdict yes">Edge: ' + picks.map(function (s) { return esc(pickName(s)) + " " + american(s.price); }).join(", ") + "</p>" :
      ended || live ? "" : '<p class="card-verdict">' + (quality !== "good" ? "No call. " + esc(titleCase(dqText(g) || "The data is incomplete")) + "." : list.length ? "Leans " + esc(pickName(list[0])) + ", but not by enough." : "No edge at these prices.") + "</p>";
    var props = propsFor(g), done = ended && propDone(g), past = !!g.past;
    function link(act, on, a, b) { return '<button class="details-link" type="button" data-act="' + act + '" data-id="' + esc(id) + '" aria-expanded="' + !!on + '">' + (on ? a : b) + "</button>"; }
    var foot = (past ? "" : link("toggle", open, "Hide details", ended || live ? "Last prices" : "Compare books")) + (props || done ? link("props", state.open["p:" + id], "Hide players", done ? "Player results" : "Player props") : "") +
      (ended || live ? "" : '<button class="details-link" type="button" data-act="log-game" data-id="' + esc(id) + '">Log a bet</button>');
    return '<article class="card game-card" data-game="' + esc(id) + '"><div class="game-top"><div class="meta-line"><span class="league">' + esc(sportLabel(g.sport)) + "</span> " + esc(status) + (g.carried_snapshot ? " · Older numbers" : "") + "</div>" +
      (past ? "" : '<button class="save-game' + (saved ? ' saved' : '') + '" data-act="save" data-id="' + esc(id) + '" aria-pressed="' + saved + '" aria-label="' + (saved ? 'Unsave ' : 'Save ') + esc(away.abbr + " at " + home.abbr) + '" type="button">' + (saved ? '★' : '☆') + '</button>') + '</div>' +
      (ended ? finalBlock(g) : oddsGrid(g)) + myBetsOn(id) + line + (ended ? "" : injuryLine(g)) + (foot ? '<div class="game-foot">' + foot + "</div>" : "") +
      (state.open["p:" + id] ? (done ? propResultsBlock(g) : propsBlock(g)) : "") + (open && !past ? '<div class="market-cards">' + marketCards(g) + "</div>" + detailBlock(g) : "") + "</article>";
  }

  // ---------- Companion layer: verdicts, bet log, guardrails, change strip ----------
  // Everything here reads the published snapshot. Bets and limits stay on this device.

  var BETS_KEY = "spm_bets_v1", GUARD_KEY = "spm_guard_v1", SEEN_KEY = "spm_seen_v1";
  var MAX_GAP = 0.20;        // model vs market win probability; mirrors model/quant_defaults.json
  var MAX_PRICE_AGE = 90;    // minutes before picks are held as out of date
  var HELPLINE = '<p class="help-line">If betting stops being fun, the National Problem Gambling Helpline is free and open 24/7: call or text <a href="tel:18006973738">1-800-MY-RESET</a>.</p>';

  function readStore(k, fallback) {
    try { var v = JSON.parse(localStorage.getItem(k) || "null"); return v == null ? fallback : v; } catch (e) { return fallback; }
  }
  function writeStore(k, v) {
    try { localStorage.setItem(k, JSON.stringify(v)); return true; } catch (e) { return false; }
  }
  function loadCompanion() {
    var b = readStore(BETS_KEY, []), g = readStore(GUARD_KEY, {});
    state.bets = Array.isArray(b) ? b.filter(function (x) { return x && typeof x.id === "string" && num(x.price) && num(x.stake); }) : [];
    state.guard = g && typeof g === "object" ? g : {};
  }
  function saveBets() { state.storageFailed = !writeStore(BETS_KEY, state.bets); }

  function started(g) { var t = Date.parse(g && g.start_utc); return isFinite(t) && t <= Date.now(); }
  function gameFor(k) { return games().filter(function (g) { return gameKey(g) === k; })[0] || null; }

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
    mlb_schedule_match_missing: "the pitching matchup couldn't be confirmed",
    elo_insufficient_history_fallback: "not enough team rating history yet",
    equal_ensemble_weights_fallback: "using default model weights"
  };
  function dqText(g) {
    var r = (g && g.data_quality_reasons || []).map(function (x) { return DQ_TEXT[x] || String(x).replace(/_/g, " "); });
    return r.length ? r.join("; ") : "";
  }

  // One rule decides whether anything is worth acting on, everywhere in the app.
  function verdict(s) {
    var g = gameFor(gameKey(s)), held = [], lean = [];
    var dq = s.dq || (g && g.data_quality_badge) || "unknown";
    var gap = num(s.p_indep) && num(s.p_market) ? Math.abs(s.p_indep - s.p_market) : null;
    var age = snapshotAge();
    if (started(g)) held.push("The game has started.");
    if (gap != null && gap > MAX_GAP) held.push("The model and the market are " + Math.round(gap * 100) + " points apart. That usually means the model is missing something.");
    else if (s.tier === "suspect") held.push(s.quarantine_reason || "The edge looks too big to be real.");
    if (dq !== "good") held.push("The model has incomplete data for this game" + (dqText(g) ? " (" + dqText(g) + ")" : "") + ".");
    if (age == null || age > MAX_PRICE_AGE) held.push("These prices are too old to trust.");
    if (!num(s.ev_cons) || s.ev_cons <= 0) lean.push("The edge disappears once the model's own uncertainty is counted.");
    else if (!(s.stake_fraction > 0)) lean.push("The edge is too small to stake.");
    var level = held.length ? "held" : lean.length ? "lean" : "pick";
    return { level: level, reasons: held.length ? held : lean, stake: level === "pick" ? s.stake_fraction : 0 };
  }
  var LEVEL_TEXT = { pick: "Edge", lean: "Not enough", held: "Ruled out" };
  var LEVEL_RANK = { pick: 2, lean: 1, held: 0 };

  // Worst price at the same line where cautious EV is still at least zero.
  function goodTo(s) {
    var d = americanToDecimal(s.price);
    if (!d || !num(s.ev_cons) || s.ev_cons <= 0) return null;
    var p = (1 + s.ev_cons) / d;
    if (!(p > 0 && p < 1)) return null;
    return Math.ceil(p >= 0.5 ? -100 * p / (1 - p) : 100 * (1 - p) / p);
  }

  function pickName(x) {
    if (x.market === "prop") return x.player + " " + x.side + " " + lineFmt(x.line) + " " + statName(x.stat);
    return (x.market === "total" ? titleCase(x.side) : x.side) + (x.market === "moneyline" ? " to win" : " " + (x.market === "total" ? lineFmt(x.line) : spreadFmt(x.line)));
  }
  function backtestReturn(sport) {
    var h = state.data && state.data.historical_backtest, s = h && h.sports && h.sports[sport];
    return s && num(s.uk_return) ? s.uk_return : null;
  }
  function trackRecord() {
    var p = state.data.performance || {}, lost = [], won = [];
    ["nfl", "nba", "nhl", "mlb"].forEach(function (s) {
      var r = backtestReturn(s);
      if (r != null) (r < 0 ? lost : won).push(sportLabel(s) + " " + signedPct(r));
    });
    var txt = p.graded_games ? p.graded_games + (p.graded_games === 1 ? " game" : " games") + " graded live so far" + (p.graded_games < 300 ? ", too few to judge." : ".") : "Still unproven: no live results yet";
    if (!p.graded_games) txt += lost.length && !won.length ? ", and it lost money on past games." : ".";
    return txt;
  }

  function pickCard(s) {
    var v = verdict(s), gt = v.level === "pick" ? goodTo(s) : null;
    var sid = gameKey(s) + "|" + s.market + "|" + s.side;
    var html = '<article class="pick-card ' + v.level + '"><div class="pick-top"><span class="verdict ' + v.level + '">' + LEVEL_TEXT[v.level] + "</span>" + matchBadges(s) + '<span class="meta-line">' +
      esc(sportLabel(s.sport)) + " · " + esc(s.matchup) + (s.start_time_et ? " · " + esc(s.start_time_et) : "") + "</span></div>";
    html += "<h3>" + esc(pickName(s)) + ' <span class="pick-price">' + american(s.price) + " at " + esc(s.book) + "</span></h3>";
    if (v.level === "pick") {
      html += "<p>After weighing the market, the model gives this " + pct(s.p_informed, 0) + ". The market says " + pct(s.p_market, 0) + ".</p>";
      html += '<div class="pick-nums">' + kpi("Cautious edge", signedPct(s.ev_cons)) + kpi("Good down to", american(gt)) + kpi("Suggested stake", money(v.stake * state.bankroll)) + "</div>";
      html += '<p class="muted small">If the price is worse than ' + american(gt) + ", pass." + "</p>";
    } else html += "<p>" + v.reasons.map(esc).join(" ") + "</p>";
    html += '<div class="pick-actions"><button class="btn' + (v.level === "pick" ? " primary" : "") + '" type="button" data-act="log-signal" data-id="' + esc(sid) + '">' + (v.level === "pick" ? "Log this bet" : "Track on paper") + '</button>' +
      '<button class="details-link" type="button" data-act="pick-nums" data-id="' + esc(sid) + '" aria-expanded="' + !!state.open["n:" + sid] + '">' + (state.open["n:" + sid] ? "Hide numbers" : "Show numbers") + "</button></div>";
    if (state.open["n:" + sid]) {
      html += '<div class="kv"><div><span>Model alone</span>' + pct(s.p_indep) + "</div><div><span>Model + market</span>" + pct(s.p_informed) + "</div><div><span>Market</span>" + pct(s.p_market) +
        "</div><div><span>Expected value</span>" + signedPct(s.ev) + "</div><div><span>Cautious EV</span>" + signedPct(s.ev_cons) + "</div><div><span>Fair price</span>" + american(s.fair_american) +
        "</div><div><span>Model's paper stake</span>" + pct(s.stake_fraction || 0, 2) + "</div><div><span>Price age at update</span>" + (num(s.age_min) ? fixed(s.age_min, 1) + " min" : "—") + "</div></div>";
    }
    return html + "</article>";
  }

  // ----- Price watch: one book paying more than the other books say is fair. Doesn't use the model. -----
  // Past games (model/research/edge_study.py): 1-5% gaps did better than ordinary prices, but aren't proven to profit.
  var WATCH = { min: 0.01, max: 0.05, books: 2, decimal: 3, age: 45 };
  function priceWatch() {
    var out = [], age = snapshotAge();
    if (age == null || age > WATCH.age) return out;
    games().forEach(function (g) {
      if (started(g) || g.carried_snapshot) return;
      (g.markets || []).forEach(function (m) {
        var L = m.side_labels || {}, rows = (m.books || []).map(function (q) {
          var a = q.a && americanToDecimal(q.a.price), b = q.b && americanToDecimal(q.b.price);
          var sum = a && b ? 1 / a + 1 / b : 0;
          return q.stale || sum < 1 || sum > 1.12 ? null : { q: q, line: m.market === "moneyline" ? 0 : q.b.line, p: 1 / a / sum };
        }).filter(Boolean);
        var best = null;   // one side per market: an outlier also distorts the other side
        ["a", "b"].forEach(function (k) {
          rows.forEach(function (r) {
            var oth = rows.filter(function (x) { return x !== r && x.line === r.line; });
            if (oth.length < WATCH.books) return;
            var z = oth.reduce(function (t, x) { return t + Math.log(x.p / (1 - x.p)); }, 0) / oth.length, pa = 1 / (1 + Math.exp(-z));
            var p = k === "a" ? pa : 1 - pa, x = r.q[k], d = americanToDecimal(x.price), ev = p * d - 1;
            if (!best || ev > best.ev) best = { d: d,
              sport: g.sport, event_id: g.event_id, matchup: g.away.abbr + " @ " + g.home.abbr, start_time_et: g.start_time_et, market: m.market, side: L[k],
              line: m.market === "moneyline" ? null : x.line, price: x.price, book: r.q.book, p: p, ev: ev, n: oth.length };
          });
        });
        if (best && best.ev >= WATCH.min && best.ev <= WATCH.max && best.d <= WATCH.decimal) out.push(best);
      });
    });
    return out.sort(function (a, b) { return b.ev - a.ev; });
  }
  function watchId(x) { return gameKey(x) + "|" + x.market + "|" + x.side; }
  function watchBlock() {
    var list = priceWatch();
    if (!list.length) return "";
    return '<section class="watch"><h2>Prices to watch</h2><p class="section-note">One book is paying more than the others say is fair. We\'re still testing whether these pay off, and the app grades every one automatically. Check the price first, because these gaps close fast.' + (state.data.price_watch && state.data.price_watch.all.graded ? " So far: " + watchScore(state.data.price_watch.all) + "." : "") + '</p><ul>' + list.slice(0, 6).map(function (x) {
      return "<li>" + matchBadges(x) + "<span><b>" + esc(pickName(x)) + " " + american(x.price) + "</b><small>" + esc(x.book) + " · " + signedPct(x.ev) + " vs " + x.n + ' other books</small></span><button class="btn" type="button" data-act="log-price" data-id="' + esc(watchId(x)) + '">Track</button></li>';
    }).join("") + "</ul></section>";
  }

  // Graded automatically by model/price_watch.py, one unit per flag at the first flagged price.
  function watchScore(x) { return x.w + "-" + x.l + (x.p ? "-" + x.p : "") + " · " + (x.units > 0 ? "+" : "") + fixed(x.units, 1) + " units"; }
  function watchRecord() {
    var r = state.data.price_watch, a = r && r.all;
    if (!a) return '<section class="card"><h3>Prices to watch</h3><p>Automatic tracking starts with the next update.</p></section>';
    var html = '<section class="card"><h3>Prices to watch</h3>';
    if (a.graded) html += '<div class="kpi">' + kpi("Record", a.w + "-" + a.l + "-" + a.p) + kpi("Return", a.roi == null ? "—" : signedPct(a.roi)) + kpi("Beat last line", a.close_n ? a.beat_close + " of " + a.close_n : "—") + kpi("Waiting", String(r.open)) + "</div>" +
      '<p class="muted small">' + (a.graded < 500 ? "Too few to judge yet. It takes several hundred to tell skill from luck." : "One unit on each flag.") + "</p>";
    else html += "<p>" + (r.open ? r.open + (r.open === 1 ? " flag is" : " flags are") + " waiting on final scores." : "Nothing flagged yet.") + "</p>";
    var sp = Object.keys(r.by_sport || {}).filter(function (k) { return r.by_sport[k].graded; });
    if (sp.length > 1) html += '<ul class="plain">' + sp.map(function (k) { return "<li><b>" + esc(sportLabel(k)) + "</b> " + esc(watchScore(r.by_sport[k])) + "</li>"; }).join("") + "</ul>";
    if ((r.latest || []).length) html += '<details class="more"' + (state.open["m:watch"] ? " open" : "") + '><summary data-act="more" data-id="watch">Latest flags</summary><ul>' + r.latest.map(function (b) {
      var word = { W: "Won", L: "Lost", P: "Push", "void": "No result" }[b.status] || "Waiting";
      return "<li>" + matchBadges(b) + "<span><b>" + esc(pickName(b)) + " " + american(b.price) + "</b><small>" + esc(b.book) + " · " + esc(b.score || formatET(b.start_utc)) + '</small></span><b class="res ' + (b.status === "W" ? "up" : b.status === "L" ? "down" : "") + '">' + word + "</b></li>";
    }).join("") + "</ul></details>";
    return html + '<p class="muted small">Every flag is logged at the first price seen, win or lose. Started ' + esc(formatET(r.started_at)) + ".</p></section>";
  }

  function sameGameNote(list) {
    var n = {};
    list.forEach(function (s) { var k = gameKey(s); n[k] = n[k] || { m: s.matchup, c: 0 }; n[k].c++; });
    return Object.keys(n).filter(function (k) { return n[k].c > 1; }).map(function (k) {
      return '<div class="snapshot-warning">Both ' + esc(n[k].m) + " picks tend to win or lose together. Treat them as one bet.</div>";
    }).join("");
  }

  function todayPicks() { return allSignals().filter(function (s) { return verdict(s).level === "pick"; }); }

  function heroBlock() {
    var pre = games().filter(function (g) { return !started(g); });
    var picks = todayPicks().sort(function (a, b) { return b.ev_cons - a.ev_cons; }), ids = {};
    picks.forEach(function (s) { ids[gameKey(s)] = 1; });
    var n = Object.keys(ids).length, blind = pre.filter(function (g) { return g.data_quality_badge !== "good"; }).length;
    var title = !pre.length ? "No more games to start today" : n ? n + (n === 1 ? " game" : " games") + " with an edge" : "No edges right now";
    var sub = !pre.length ? "" : pre.length + (pre.length === 1 ? " game" : " games") + " checked" + (blind ? ". " + blind + " can't be judged yet because data is missing." : ".");
    return '<section class="hero"><h2>' + title + "</h2>" + (sub ? "<p>" + sub + "</p>" : "") + "</section>" + sameGameNote(picks) +
      (picks.length ? '<div class="grid cards picks">' + picks.map(pickCard).join("") + "</div>" : "") +
      '<p class="hero-record">' + esc(trackRecord()) + ' <button type="button" class="text-link" data-act="view" data-v="audit">See record</button></p>';
  }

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
        if (!a || !b || !(state.saved[k] || state.bets.some(function (x) { return x.key === k && x.status === "open"; }))) return;
        var min = g.sport === "nfl" || g.sport === "nba" ? 1 : 0.5, m = g.away.abbr + " @ " + g.home.abbr;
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

  // ----- Bet log -----
  function betProfit(b) {
    var d = americanToDecimal(b.price);
    return b.status === "W" ? b.stake * (d - 1) : b.status === "L" ? -b.stake : 0;
  }
  function settle(b, g) {
    var r = g && g.result;
    if (!r || !num(r.home_score) || !num(r.away_score)) return null;
    var diff;
    if (b.market === "total") {
      diff = r.home_score + r.away_score - b.line;
      if (b.side === "under") diff = -diff;
    } else {
      diff = (r.home_score - r.away_score) * (b.side === g.home.abbr ? 1 : -1) + (b.market === "spread" ? b.line : 0);
    }
    return !num(diff) ? null : diff > 0 ? "W" : diff < 0 ? "L" : "P";
  }
  // Props grade from the published box scores. "dnp" means he never played, so the bet is void.
  function propGame(b) { return state.propResults && state.propResults.games[b.key] || null; }
  function propFinal(b) {
    var r = propGame(b), f = r && r.final;
    return f ? (Object.prototype.hasOwnProperty.call(f, b.player) ? f[b.player] : "missing") : null;
  }
  function settleProp(b) {
    var f = propFinal(b);
    if (f === "dnp") return { status: "V", score: "didn't play" };
    if (!f || f === "missing" || !num(f[b.stat]) || !num(b.line)) return null;
    var diff = (f[b.stat] - b.line) * (b.side === "under" ? -1 : 1);
    return { status: diff > 0 ? "W" : diff < 0 ? "L" : "P", score: f[b.stat] + " " + statName(b.stat) };
  }
  function propClose(b, before) {
    var c = null;
    if (before) {
      var p = state.props && state.props.games[b.key], m = p && p[b.player] && p[b.player].stats[b.stat];
      if (m) c = [m.line, m.p_over];
    } else {
      var r = propGame(b), q = r && r.players && r.players[b.player];
      c = q && q.close && q.close[b.stat];
    }
    return c && num(c[0]) && num(c[1]) ? { line: c[0], p: b.side === "under" ? 1 - c[1] : c[1] } : null;
  }
  function closeFor(b, g) {
    var m = (g.markets || []).filter(function (x) { return x.market === b.market; })[0];
    if (!m || !m.consensus || !totalOrderKnown(m)) return null;
    var isA = b.market === "total" ? b.side === "over" : b.side === g.away.abbr;
    var p = isA ? m.consensus.fair_prob_a : m.consensus.fair_prob_b, line = m.consensus.line;
    if (!num(p) || (b.market !== "moneyline" && !num(line))) return null;
    return { p: p, line: b.market === "moneyline" ? null : b.market === "spread" && isA ? -line : line };
  }
  // Better number than the last pregame line? Points first, then price at the same number.
  function clv(b) {
    var c = b.close;
    if (!c || !num(c.p)) return null;
    var pts = b.market === "moneyline" ? 0 : b.market === "spread" || b.side === "under" ? b.line - c.line : c.line - b.line;
    if (Math.abs(pts) >= 0.25) return { beat: pts > 0, text: b.market === "prop" ? lineFmt(Math.abs(pts)) + (pts > 0 ? " better" : " worse") : (pts > 0 ? "+" : "−") + lineFmt(Math.abs(pts)) + " pts", ev: null };
    var ev = c.p * americanToDecimal(b.price) - 1;
    return { beat: ev > 0, text: signedPct(ev), ev: ev };
  }
  function syncBets() {
    var dirty = false, pool = games().concat(state.data.recent || []);
    state.bets.forEach(function (b) {
      var g = pool.filter(function (x) { return gameKey(x) === b.key; })[0];
      if (b.market === "prop") {
        var at = g && g.start_utc || (propGame(b) || {}).start;
        if (at && b.start !== at) { b.start = at; dirty = true; }
        if (!(Date.parse(b.start) <= Date.now())) return;
        if (!b.close) { var pc = propClose(b); if (pc) { b.close = pc; dirty = true; } }
        var pr = b.status === "open" && !b.manual ? settleProp(b) : null;
        if (pr) { b.status = pr.status; b.score = pr.score; b.settledAt = new Date().toISOString(); dirty = true; }
        return;
      }
      if (!g) return;
      if (g.start_utc && b.start !== g.start_utc) { b.start = g.start_utc; dirty = true; }
      if (started(g) && !b.close) { var c = closeFor(b, g); if (c) { b.close = c; dirty = true; } }
      if (b.status === "open" && !b.manual) {
        var r = settle(b, g);
        if (r) { b.status = r; b.settledAt = new Date().toISOString(); b.score = g.away.abbr + " " + g.result.away_score + ", " + g.home.abbr + " " + g.result.home_score; dirty = true; }
      }
    });
    if (dirty) saveBets();
  }
  function betStats(list) {
    var o = { n: 0, w: 0, l: 0, p: 0, staked: 0, profit: 0, beat: 0, clvN: 0 };
    list.forEach(function (b) {
      var c = clv(b);
      if (c) { o.clvN++; if (c.beat) o.beat++; }
      if (!/^[WLP]$/.test(b.status)) return;
      o.n++; o[b.status.toLowerCase()]++; o.profit += betProfit(b);
      if (b.status !== "P") o.staked += b.stake;
    });
    return o;
  }

  function options() {
    var out = games().filter(function (g) { return !started(g) && !g.result; }).map(function (g) {
      return { key: gameKey(g), sport: g.sport, a: g.away.abbr, b: g.home.abbr, start: g.start_utc, when: g.start_time_et, g: g };
    });
    (state.data.upcoming || []).forEach(function (u) {
      var t = String(u.matchup || "").split(" @ ");
      if (t.length === 2) out.push({ key: gameKey(u), sport: u.sport, a: t[0], b: t[1], start: null, when: u.start_time_et, g: null });
    });
    return out;
  }
  function fillQuote(f) {
    var o = options().filter(function (x) { return x.key === f.key; })[0];
    if (!o) return;
    var board = o.g && propsFor(o.g);
    if (f.market === "prop" && !board) f.market = "moneyline";
    if (f.market === "prop") {
      if (!board[f.player]) f.player = propNames(board)[0];
      var stats = board[f.player].stats;
      if (!stats[f.stat]) f.stat = PROP_STATS.filter(function (s) { return stats[s[0]]; })[0][0];
      if (f.side !== "under") f.side = "over";
      var top = propTop(stats[f.stat], f.side);
      f.price = american(top[f.side]); f.line = String(top.line); f.book = top.book;
      return;
    }
    var sides = f.market === "total" ? ["over", "under"] : [o.a, o.b];
    if (sides.indexOf(f.side) === -1) f.side = sides[0];
    var m = o.g && (o.g.markets || []).filter(function (x) { return x.market === f.market; })[0];
    var q = m && (m.best || []).filter(function (x) { return x.side === f.side; })[0];
    f.price = q ? american(q.price) : "";
    f.line = q && num(q.line) ? String(q.line) : "";
    f.book = q ? (q.book_display || q.book) : "";
  }
  function openForm(key) {
    var o = options(), f = { key: key || (o[0] && o[0].key) || "", market: "moneyline", side: "", line: "", price: "", book: "", kind: "paper", stake: String(Math.max(1, Math.round(state.bankroll * 0.005))) };
    fillQuote(f);
    state.form = f; state.formError = null;
  }
  function openFormFromSignal(id) {
    var s = allSignals().filter(function (x) { return gameKey(x) + "|" + x.market + "|" + x.side === id; })[0];
    if (!s) return;
    var v = verdict(s);
    openForm(gameKey(s));
    state.form.market = s.market; state.form.side = s.side; state.form.price = american(s.price);
    state.form.line = num(s.line) ? String(s.line) : ""; state.form.book = s.book || "";
    if (v.stake > 0) state.form.stake = (v.stake * state.bankroll).toFixed(2);
  }
  function openFormFromProp(key, stat, player, side) {
    openForm(key);
    state.form.market = "prop"; state.form.stat = stat; state.form.player = player; state.form.side = side;
    fillQuote(state.form);
  }
  function submitForm() {
    var f = state.form, o = options().filter(function (x) { return x.key === f.key; })[0];
    var price = Number(String(f.price).replace("−", "-")), stake = Number(f.stake), line = Number(String(f.line).replace("−", "-"));
    state.formError = !o ? "That game has started or left the list. Pick another." :
      f.market === "prop" && !(o.g && (propsFor(o.g) || {})[f.player]) ? "That player's props are no longer listed. Pick another." :
      americanToDecimal(price) == null ? "Enter American odds, like -110 or +150." :
      f.market !== "moneyline" && (String(f.line).trim() === "" || !isFinite(line)) ? "Enter the line you got, like -3.5 or 47.5." :
      !(stake > 0 && isFinite(stake)) ? "Enter a stake above zero." : null;
    if (state.formError) return;
    var bet = { id: Date.now().toString(36) + Math.random().toString(36).slice(2, 6), key: f.key, sport: o.sport, matchup: o.a + " @ " + o.b, start: o.start,
      market: f.market, side: f.side, line: f.market === "moneyline" ? null : line, price: price, book: String(f.book).slice(0, 40), stake: stake,
      kind: f.kind === "real" ? "real" : "paper", at: new Date().toISOString(), status: "open", close: null };
    if (f.market === "prop") { bet.player = f.player; bet.stat = f.stat; }
    state.bets.unshift(bet);
    saveBets(); state.form = null; state.betKind = f.kind === "real" ? "real" : "paper";
  }

  function betForm() {
    var f = state.form, list = options(), o = list.filter(function (x) { return x.key === f.key; })[0];
    if (!list.length) return '<section class="card"><p>No upcoming games are listed right now. Check back after the next update.</p><button class="btn" type="button" data-act="form-cancel">Close</button></section>';
    var board = o && o.g && propsFor(o.g), prop = f.market === "prop" && board && board[f.player];
    var sides = !o ? [] : f.market === "total" || f.market === "prop" ? [["over", "Over"], ["under", "Under"]] : [[o.a, o.a], [o.b, o.b]];
    function input(k, label, mode) { return '<div class="field"><label for="f-' + k + '">' + label + '</label><input id="f-' + k + '" type="text" inputmode="' + mode + '" autocomplete="off" value="' + esc(f[k]) + '" data-act="form-text" data-k="' + k + '"></div>'; }
    return '<section class="card bet-form"><h3>Log a bet</h3><div class="toolbar"><div class="field wide"><label for="f-key">Game</label><select id="f-key" data-act="form-pick" data-k="key">' +
      (o ? "" : '<option value="" selected>Choose a game</option>') + list.map(function (x) { return opt(x.key, sportLabel(x.sport) + " " + x.a + " @ " + x.b + " · " + (x.when || ""), f.key); }).join("") + "</select></div>" +
      '<div class="field"><label for="f-market">Bet type</label><select id="f-market" data-act="form-pick" data-k="market">' + opt("moneyline", "Moneyline", f.market) + opt("spread", "Spread", f.market) + opt("total", "Total", f.market) + (board ? opt("prop", "Player prop", f.market) : "") + "</select></div>" +
      (prop ? '<div class="field"><label for="f-player">Player</label><select id="f-player" data-act="form-pick" data-k="player">' + propNames(board).map(function (n) { return opt(n, n + (board[n].team ? " (" + board[n].team + ")" : ""), f.player); }).join("") + "</select></div>" +
        '<div class="field"><label for="f-stat">Stat</label><select id="f-stat" data-act="form-pick" data-k="stat">' + PROP_STATS.filter(function (s) { return prop.stats[s[0]]; }).map(function (s) { return opt(s[0], s[1], f.stat); }).join("") + "</select></div>" : "") +
      '<div class="field"><label for="f-side">Side</label><select id="f-side" data-act="form-pick" data-k="side">' + sides.map(function (x) { return opt(x[0], x[1], f.side); }).join("") + "</select></div>" +
      (f.market === "moneyline" ? "" : input("line", "Line you got", "text")) + input("price", "Odds", "text") + input("stake", "Stake ($)", "decimal") + input("book", "Sportsbook", "text") + "</div>" +
      '<div class="seg" role="group" aria-label="Bet kind">' + [["paper", "Paper"], ["real", "Real money"]].map(function (x) { return '<button type="button" data-act="form-kind" data-k="' + x[0] + '" class="' + (f.kind === x[0] ? "active" : "") + '" aria-pressed="' + (f.kind === x[0]) + '">' + x[1] + "</button>"; }).join("") + "</div>" +
      (state.formError ? '<p class="err" role="alert">' + esc(state.formError) + "</p>" : "") +
      '<div class="pick-actions"><button class="btn primary" type="button" data-act="form-save">Save bet</button><button class="btn" type="button" data-act="form-cancel">Cancel</button></div>' +
      '<p class="muted small">This only records the bet. It doesn\'t place one.</p></section>';
  }

  function betRow(b) {
    var c = clv(b), open = b.status === "open", began = isFinite(Date.parse(b.start)) && Date.parse(b.start) <= Date.now();
    var word = { W: "Won", L: "Lost", P: "Push", V: "Void" }[b.status] || (began ? "Awaiting result" : "Open");
    var recap = c && (b.status === "W" || b.status === "L") ? (c.beat ? (b.status === "W" ? "Good number, and it paid off." : "Good number, unlucky result.") : (b.status === "W" ? "Won, but the last pregame line was better." : "Lost, and the last pregame line was better.")) : "";
    var g = gameFor(b.key), now = open && !began && g ? (b.market === "prop" ? propClose(b, true) : closeFor(b, g)) : null, live = now ? clv({ market: b.market, side: b.side, line: b.line, price: b.price, close: now }) : null;
    var mates = open ? state.bets.filter(function (x) { return x.key === b.key && x.status === "open"; }).length : 0;
    var html = '<article class="card bet"><div class="card-head"><div>' + matchBadges(b) + '<b>' + esc(pickName(b)) + " " + american(b.price) + '</b><div class="meta-line">' + esc(sportLabel(b.sport)) + " · " + esc(b.matchup) + (b.start ? " · " + esc(formatET(b.start)) : "") + (b.book ? " · " + esc(b.book) : "") + "</div></div>" +
      '<div class="bet-result ' + esc(b.status) + '"><b>' + word + "</b><span>" + (open ? money(b.stake) : b.status === "P" || b.status === "V" ? money(0) : (betProfit(b) > 0 ? "+" : "") + money(betProfit(b))) + "</span></div></div>";
    if (c) html += '<p class="small">Against the last pregame line: <b class="' + (c.beat ? "up" : "down") + '">' + c.text + "</b>" + (recap ? ". " + recap : "") + "</p>";
    else if (live) html += '<p class="small">Against the current line: <b class="' + (live.beat ? "up" : "down") + '">' + live.text + "</b></p>";
    if (b.score) html += '<p class="muted small">Final: ' + esc(b.score) + "</p>";
    if (open && b.market === "prop" && propFinal(b) === "missing") html += '<p class="warn-text small">He isn\'t in the final box score. Most books cancel the bet if he didn\'t play. Check yours, then set the result.</p>';
    if (mates > 1) html += '<p class="warn-text small">You have ' + mates + " open bets on this game. They can win or lose together.</p>";
    if (open && b.stake > state.bankroll * 0.02) html += '<p class="warn-text small">This stake is over 2% of your bankroll. The model never goes above 1%.</p>';
    html += '<div class="bet-actions">';
    if (open) html += (began || !b.start ? [["W", "Won"], ["L", "Lost"], ["P", "Push"], ["V", "Void"]].map(function (x) { return '<button type="button" data-act="bet-set" data-id="' + esc(b.id) + '" data-k="' + x[0] + '">' + x[1] + "</button>"; }).join("") : "");
    else html += '<button type="button" data-act="bet-set" data-id="' + esc(b.id) + '" data-k="open">Change result</button>';
    return html + '<button type="button" data-act="bet-del" data-id="' + esc(b.id) + '">' + (state.confirmDel === b.id ? "Tap again to delete" : "Delete") + "</button></div></article>";
  }

  function etDay(t) {
    try { return new Intl.DateTimeFormat("en-CA", { timeZone: "America/New_York", year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date(t)); } catch (e) { return ""; }
  }
  function lossToday() {
    var d = etDay(Date.now()), net = 0;
    state.bets.forEach(function (b) { if (b.kind === "real" && b.settledAt && etDay(b.settledAt) === d) net += betProfit(b); });
    return Math.max(0, -net);
  }
  function breakReason() {
    if (state.guard.coolUntil > Date.now()) return "You're on a break until " + formatET(new Date(state.guard.coolUntil).toISOString()) + ".";
    if (state.guard.dailyLimit > 0 && lossToday() >= state.guard.dailyLimit) return "You've reached your " + money(state.guard.dailyLimit) + " loss limit for today.";
    return null;
  }
  function breakCard(why) {
    return '<section class="hero"><h2>Done for now</h2><p>' + esc(why) + " Picks, odds and new bets are hidden until then. You can still settle bets in My bets.</p></section>" + HELPLINE;
  }

  function guardBlock() {
    var cool = state.guard.coolUntil > Date.now();
    return '<section class="card"><h3>Limits</h3><div class="field"><label for="limit">Daily loss limit for real money ($)</label><input id="limit" type="text" inputmode="decimal" placeholder="No limit set" value="' + esc(state.guard.dailyLimit || "") + '" data-act="limit"' + (breakReason() ? " disabled" : "") + '></div>' +
      '<p class="muted small">Lost today: ' + money(lossToday()) + ". When you reach the limit, picks hide until midnight ET.</p>" +
      (cool ? "<p>" + esc(breakReason()) + "</p>" : '<div class="pick-actions">' + [[1, "Take 24 hours off"], [7, "Take 7 days off"]].map(function (x) {
        return '<button class="btn" type="button" data-act="cool" data-k="' + x[0] + '">' + (state.confirmCool === String(x[0]) ? "Tap again to start" : x[1]) + "</button>";
      }).join("") + '</div><p class="muted small">A break can\'t be ended early in the app.</p>') + HELPLINE + "</section>";
  }

  function renderBets() {
    var why = breakReason(), list = state.bets.filter(function (b) { return b.kind === state.betKind; }), s = betStats(list);
    var html = '<div class="slate-intro"><h2>My bets</h2>' + (why || state.form ? "" : '<button class="btn primary" type="button" data-act="form-open">Log a bet</button>') + "</div>";
    if (state.storageFailed) html += '<div class="snapshot-warning">Your browser isn\'t saving data. Bets will disappear when you close this page.</div>';
    if (why) html += '<div class="snapshot-warning">' + esc(why) + " New bets are paused.</div>";
    else if (state.form) html += betForm();
    html += '<div class="seg scope two" role="group" aria-label="Bet list">' + [["paper", "Paper"], ["real", "Real money"]].map(function (x) {
      var n = state.bets.filter(function (b) { return b.kind === x[0]; }).length;
      return '<button type="button" data-act="bet-kind" data-k="' + x[0] + '" class="' + (state.betKind === x[0] ? "active" : "") + '" aria-pressed="' + (state.betKind === x[0]) + '">' + x[1] + " (" + n + ")</button>";
    }).join("") + "</div>";
    if (list.length) {
      html += '<div class="kpi">' + kpi("Record", s.w + "-" + s.l + "-" + s.p) + kpi("Profit", s.n ? (s.profit > 0 ? "+" : "") + money(s.profit) : "—") + kpi("Return on bets", s.staked ? signedPct(s.profit / s.staked) : "—") + kpi("Beat last line", s.clvN ? s.beat + " of " + s.clvN : "—") + "</div>";
      html += '<p class="section-note">' + (s.n < 100 ? "With " + s.n + " settled, this is mostly luck. " : "") + "Regularly beating the last pregame line is the earliest sign of a real edge.</p>";
      html += '<div class="grid cards">' + list.map(betRow).join("") + "</div>" + '<p><button class="btn" type="button" data-act="bet-csv">Download all as CSV</button></p>';
    } else html += '<div class="empty">No ' + (state.betKind === "real" ? "real-money" : "paper") + " bets yet. Log one and it settles itself after the game, player props included.</div>";
    return html + guardBlock() + '<p class="foot">Bets and limits are stored only in this browser. Clearing site data deletes them, so download a copy now and then.</p>';
  }

  function betCSV() {
    function cell(v) { v = v == null ? "" : String(v); if (/^[=+@\t\r]/.test(v) || (/^-/.test(v) && !/^-\d/.test(v))) v = "'" + v; return '"' + v.replace(/"/g, '""') + '"'; }
    var rows = [["Logged", "Kind", "Sport", "Game", "Start", "Type", "Side", "Line", "Odds", "Book", "Stake", "Result", "Profit", "Last pregame line", "Last pregame fair probability", "Player", "Stat"]];
    state.bets.forEach(function (b) {
      rows.push([b.at, b.kind, sportLabel(b.sport), b.matchup, b.start, b.market, b.side, b.line, b.price, b.book, b.stake, b.status, b.status === "open" ? "" : betProfit(b).toFixed(2), b.close && b.close.line, b.close && b.close.p, b.player, b.stat && statName(b.stat)]);
    });
    return rows.map(function (r) { return r.map(cell).join(","); }).join("\r\n");
  }
  function downloadCSV() {
    var a = document.createElement("a"), url = URL.createObjectURL(new Blob([betCSV()], { type: "text/csv" }));
    a.href = url; a.download = "my-bets.csv"; document.body.appendChild(a); a.click(); a.remove();
    setTimeout(function () { URL.revokeObjectURL(url); }, 1000);
  }

  function shopTable(m) {
    var L = m.side_labels || {}, rows = (m.books || []).filter(function (q) { return q.a && q.b; });
    if (rows.length < 2) return "";
    function best(k) {
      var top = null;
      rows.forEach(function (q) {
        var x = q[k]; if (q.stale || !num(x.price)) return;
        var ln = num(x.line) ? (m.market === "total" && k === "a" ? -x.line : x.line) : 0, d = americanToDecimal(x.price);
        if (!top || ln > top.ln || (ln === top.ln && d > top.d)) top = { ln: ln, d: d };
      });
      return function (q) { var x = q[k], ln = num(x.line) ? (m.market === "total" && k === "a" ? -x.line : x.line) : 0; return !!top && !q.stale && ln === top.ln && americanToDecimal(x.price) === top.d; };
    }
    var ba = best("a"), bb = best("b");
    function cell(x, hit) { return "<td" + (hit ? ' class="best"' : "") + ">" + (num(x.price) ? (m.market === "spread" ? spreadFmt(x.line) + " " : m.market === "total" ? lineFmt(x.line) + " " : "") + american(x.price) : "—") + "</td>"; }
    return '<table class="data shop"><thead><tr><th>Book</th><th>' + esc(titleCase(L.a)) + "</th><th>" + esc(titleCase(L.b)) + "</th></tr></thead><tbody>" + rows.map(function (q) {
      return "<tr><td>" + esc(q.book) + (q.stale ? ' <span class="warn-text">old</span>' : "") + "</td>" + cell(q.a, ba(q)) + cell(q.b, bb(q)) + "</tr>";
    }).join("") + "</tbody></table>";
  }

  // ---------- Player props: fair line, best price, every book, and our projection for context ----------
  var PROP_STATS = [["pts", "Points"], ["reb", "Rebounds"], ["ast", "Assists"], ["fg3m", "Threes"], ["pra", "Pts+Reb+Ast"],
    ["pass_yds", "Pass yards"], ["pass_tds", "Pass TDs"], ["rush_yds", "Rush yards"], ["rec", "Catches"], ["rec_yds", "Rec yards"]];
  function statName(k) {
    return { pts: "points", reb: "rebounds", ast: "assists", fg3m: "threes", pra: "points+rebounds+assists", pass_yds: "passing yards", pass_tds: "passing TDs", rush_yds: "rushing yards", rec: "catches", rec_yds: "receiving yards" }[k] || "";
  }
  function propNames(board) { return Object.keys(board).filter(function (n) { return PROP_STATS.some(function (s) { return board[n].stats[s[0]]; }); }).sort(); }
  // A better number beats a slightly better price, as long as the price is no worse than -120. Otherwise compare at the shared line.
  function propTop(m, side) {
    var fits = m.books.filter(function (b) { return b.line === m.line || ((side === "over" ? b.line < m.line : b.line > m.line) && americanToDecimal(b[side]) >= 1.83); });
    return fits.sort(function (a, b) { return (side === "over" ? a.line - b.line : b.line - a.line) || americanToDecimal(b[side]) - americanToDecimal(a[side]); })[0];
  }
  function propsFor(g) {
    var p = state.props && state.props.games && state.props.games[gameKey(g)];
    return p && !started(g) && !g.result && Object.keys(p).length ? p : null;
  }
  function propsBlock(g) {
    var all = propsFor(g), id = gameKey(g);
    if (!all) return "";
    var stats = PROP_STATS.filter(function (s) { return Object.keys(all).some(function (n) { return all[n].stats[s[0]]; }); });
    if (!stats.length) return "";
    var cur = stats.filter(function (s) { return s[0] === state.propStat[id]; })[0] || stats[0], k = cur[0];
    var rows = Object.keys(all).filter(function (n) { return all[n].stats[k]; }).sort(function (a, b) { return all[b].stats[k].line - all[a].stats[k].line || a.localeCompare(b); });
    var full = !!state.open["pa:" + id], age = (Date.now() - Date.parse(state.props.generated_at)) / 60000;
    var html = '<section class="props"><h3>Player props</h3>' + (age > MAX_PRICE_AGE ? '<p class="warn-text small">These prices are over ' + Math.floor(age / 60) + (age < 120 ? " hour" : " hours") + " old. Check your book first.</p>" : "") +
      '<p class="section-note">The best number and price on each side. Tap a player to compare books.' + (g.sport === "nba" ? " Our projection is for context: on past games it didn't beat these lines." : "") + "</p>" +
      '<div class="seg" role="group" aria-label="Stat">' + stats.map(function (s) {
        return '<button type="button" data-act="prop-stat" data-id="' + esc(id) + '" data-k="' + s[0] + '" class="' + (s[0] === k ? "active" : "") + '" aria-pressed="' + (s[0] === k) + '">' + s[1] + "</button>";
      }).join("") + "</div>";
    html += rows.slice(0, full ? rows.length : 8).map(function (n) { return propRow(g, n, all[n], k); }).join("");
    if (rows.length > 8) html += '<button class="btn" type="button" data-act="props-all" data-id="' + esc(id) + '">' + (full ? "Show fewer" : "Show all " + rows.length + " players") + "</button>";
    return html + "</section>";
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
    return '<section class="props"><h3>Player results</h3><div class="seg" role="group" aria-label="Stat">' + stats.map(function (s) {
      return '<button type="button" data-act="prop-stat" data-id="' + esc(id) + '" data-k="' + s[0] + '" class="' + (s[0] === k ? "active" : "") + '" aria-pressed="' + (s[0] === k) + '">' + s[1] + "</button>";
    }).join("") + '</div><table class="odds graded"><thead><tr><th scope="col">Player</th>' + (ours ? '<th scope="col">We said</th>' : "") + '<th scope="col">Line</th><th scope="col">Result</th></tr></thead><tbody>' + rowsFor(k).sort(function (a, b) { return r.players[b].close[k][0] - r.players[a].close[k][0]; }).map(function (n) {
      var line = r.players[n].close[k][0], f = r.final[n], v = f === "dnp" ? null : f[k], p = (r.players[n].proj || {})[k];
      return '<tr><th scope="row">' + esc(n) + "</th>" + (ours ? "<td>" + (num(p) ? fixed(p, 1) : "—") + "</td>" : "") + "<td>" + lineFmt(line) + "</td><td>" + (num(v) ? v + " " + (v > line ? "Over" : v < line ? "Under" : "Push") : "Didn't play") + "</td></tr>";
    }).join("") + "</tbody></table></section>";
  }
  function propRow(g, name, p, k) {
    var m = p.stats[k], key = "prop:" + gameKey(g) + ":" + k + ":" + name, o = propTop(m, "over"), u = propTop(m, "under");
    function log(side, b) { return '<button class="btn" type="button" data-act="log-prop" data-id="' + esc(gameKey(g)) + '" data-k="' + k + '" data-player="' + esc(name) + '" data-side="' + side + '">Log ' + side + " " + lineFmt(b.line) + "</button>"; }
    function cell(b, side) { return "<td" + (b.line === (side === "over" ? o : u).line && americanToDecimal(b[side]) === americanToDecimal((side === "over" ? o : u)[side]) ? ' class="best"' : "") + ">" + lineFmt(b.line) + " " + american(b[side]) + "</td>"; }
    var facts = [num(m.proj) ? "We project " + fixed(m.proj, 1) : "", num(m.avg) ? "last 10 games " + fixed(m.avg, 1) : "", p.sit >= 0.25 ? '<span class="warn-text">' + (p.sit < 0.95 ? "may sit out" : m.books.length >= 3 ? "injury report says out, but books still have him" : "listed as out") + "</span>" : ""].filter(Boolean).join(" · ");
    return '<details class="prop"' + (state.open["m:" + key] ? " open" : "") + '><summary data-act="more" data-id="' + esc(key) + '"><span class="prop-who"><b>' + esc(name) + "</b>" + (p.team ? " <small>" + esc(p.team) + "</small>" : "") + '</span><span class="prop-line">' + lineFmt(m.line) + "</span>" +
      (facts ? '<span class="prop-facts">' + facts + "</span>" : "") +
      '<span class="prop-price">Over ' + lineFmt(o.line) + " <b>" + american(o.over) + "</b> <small>" + esc(o.book) + '</small></span><span class="prop-price">Under ' + lineFmt(u.line) + " <b>" + american(u.under) + "</b> <small>" + esc(u.book) + "</small></span></summary>" +
      '<table class="data shop"><thead><tr><th>Book</th><th>Over</th><th>Under</th></tr></thead><tbody>' + m.books.map(function (b) { return "<tr><td>" + esc(b.book) + "</td>" + cell(b, "over") + cell(b, "under") + "</tr>"; }).join("") + "</tbody></table>" +
      '<p class="muted small">' + (m.n > 1 ? m.n + " books at " + lineFmt(m.line) + " put the chance of going over at " : "With the book's fee removed, the chance of going over is ") + pct(m.p_over, 0) + "." + (num(p.minutes) ? " We expect about " + fixed(p.minutes, 0) + " minutes." : "") + '</p><div class="pick-actions">' + log("over", o) + log("under", u) + "</div></details>";
  }
  // A separate file, so slow or missing props never hold up the projections.
  // Final player stats, fetched only when a logged prop needs them.
  async function loadPropResults() {
    var need = state.bets.some(function (b) { var age = Date.now() - Date.parse(b.start); return b.market === "prop" && age >= 0 && age < 15 * 864e5 && (b.status === "open" || !b.close); });
    var fresh = state.data && finishedGames().some(function (g) { return (g.sport === "nba" || g.sport === "nfl") && !propDone(g); });
    if (!need && !fresh) return;
    try {
      var r = await getJSON(state.automationUrl.replace("dashboard.json", "prop_results.json"));
      if (!r || typeof r.games !== "object" || !r.games) return;
      state.propResults = r;
      if (state.data) { syncBets(); if (editingField()) state.pendingLiveRender = true; else render(); }
    } catch (e) {}
  }
  async function loadProps() {
    if (!state.automationUrl) return;
    loadPropResults();
    try {
      var p = await getJSON(state.automationUrl.replace("dashboard.json", "props.json"));
      if (!p || typeof p.games !== "object" || !p.games || !isFinite(Date.parse(p.generated_at)) || (state.props && p.generated_at === state.props.generated_at)) return;
      state.props = p;
      if (state.data && state.view === "slate") { if (editingField()) state.pendingLiveRender = true; else render(); }
    } catch (e) {}
  }

  function recordSwitch() {
    return '<div class="seg scope two" role="group" aria-label="Track record">' + [["perf", "Live"], ["audit", "Backtest"]].map(function (x) {
      return '<button type="button" data-act="view" data-v="' + x[0] + '" class="' + (state.view === x[0] ? "active" : "") + '" aria-pressed="' + (state.view === x[0]) + '">' + x[1] + "</button>";
    }).join("") + "</div>";
  }

  // Returns true when it handled the action.
  function companionClick(act, t) {
    var k = t.getAttribute("data-k"), id = t.getAttribute("data-id");
    if (act !== "bet-del") state.confirmDel = null;
    if (act !== "cool") state.confirmCool = null;
    if (act === "view") { setView(t.getAttribute("data-v")); return true; }
    if (act === "log-price") {
      var w = priceWatch().filter(function (x) { return watchId(x) === id; })[0];
      if (w && !breakReason()) {
        openForm(gameKey(w));
        state.form.market = w.market; state.form.side = w.side; state.form.price = american(w.price); state.form.line = num(w.line) ? String(w.line) : ""; state.form.book = w.book;
      }
      setView("bets"); return true;
    }
    if (act === "log-signal" || act === "log-game" || act === "form-open") {
      if (!breakReason()) { if (act === "log-signal") openFormFromSignal(id); else openForm(id); }
      setView("bets"); return true;
    }
    if (act === "log-prop") {
      if (!breakReason()) openFormFromProp(id, k, t.getAttribute("data-player"), t.getAttribute("data-side"));
      setView("bets"); return true;
    }
    if (act === "more") { state.open["m:" + id] = !state.open["m:" + id]; return true; }
    if (act === "game-filter") { state.sport = t.getAttribute("data-sport"); state.scope = t.getAttribute("data-scope"); }
    else if (act === "pick-nums") state.open["n:" + id] = !state.open["n:" + id];
    else if (act === "props") state.open["p:" + id] = !state.open["p:" + id];
    else if (act === "props-all") state.open["pa:" + id] = !state.open["pa:" + id];
    else if (act === "prop-stat") state.propStat[id] = k;
    else if (act === "changes-clear") state.changes = [];
    else if (act === "form-cancel") { state.form = null; state.formError = null; }
    else if (act === "form-kind") state.form.kind = k;
    else if (act === "form-save") submitForm();
    else if (act === "bet-kind") state.betKind = k;
    else if (act === "bet-set") {
      state.bets.forEach(function (b) {
        if (b.id !== id) return;
        b.status = k; b.manual = true; b.score = null; b.settledAt = k === "open" ? null : new Date().toISOString();
      });
      saveBets();
    } else if (act === "bet-del") {
      if (state.confirmDel === id) { state.bets = state.bets.filter(function (b) { return b.id !== id; }); state.confirmDel = null; saveBets(); }
      else state.confirmDel = id;
    } else if (act === "cool") {
      if (state.confirmCool === k) { state.guard.coolUntil = Date.now() + (k === "7" ? 7 : 1) * 864e5; state.form = null; state.confirmCool = null; writeStore(GUARD_KEY, state.guard); }
      else state.confirmCool = k;
    } else if (act === "bet-csv") { downloadCSV(); return true; }
    else return false;
    render();
    return true;
  }

  // ----- Team and player badges: plain color tiles with letters, not official logos or photos -----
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
  function luminance(hex) {
    var c = [0, 2, 4].map(function (i) { var v = parseInt(hex.substr(i, 2), 16) / 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); });
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2];
  }
  function badgeStyle(sport, abbr) {
    var c = (TEAM_COLORS[sport] || {})[abbr] || ["334766", "8FA6C6"], l = luminance(c[0]);
    return "background:#" + c[0] + ";border-color:#" + c[1] + ";color:" + (1.05 / (l + 0.05) >= (l + 0.05) / 0.05 ? "#fff" : "#000");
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
  function teamBadge(sport, abbr, small) {
    var a = String(abbr || "?"), own = ownImage(sport, a, "own-img" + (small ? " sm" : ""));
    if (own) return own;
    return '<span class="team-badge' + (small ? " sm" : "") + (a.length > 3 ? " long" : "") + '" aria-hidden="true" style="' + badgeStyle(sport, a) + '">' + esc(a) + "</span>";
  }
  function matchBadges(x) {
    var t = String(x.matchup || "").split(" @ ");
    return t.length === 2 ? '<span class="pair">' + teamBadge(x.sport, t[0], true) + teamBadge(x.sport, t[1], true) + "</span>" : "";
  }
  // Players who matter to the projection: questionable stars, then notable absences.
  function injuries(g) {
    var seen = Object.create(null), list = [];
    function add(team, name, note) { if (!name || seen[name] || list.length >= 6) return; seen[name] = true; list.push([team, name, note]); }
    (g.scenarios || []).forEach(function (s) { add(s.team, s.player, s.status || "Questionable"); });
    (g.drivers || []).forEach(function (d) {
      var m = /^(OUT|Q|D|GTD): (\S+) (.+?) \((.*)\)$/.exec(String(d));
      if (m) add(m[2], m[3], m[1] === "OUT" ? "Out" : "Questionable");
    });
    return list;
  }
  function keyPlayers(g) {
    var list = injuries(g);
    if (!list.length) return "";
    return '<ul class="players" aria-label="Key injuries">' + list.map(function (p) {
      var w = String(p[1]).split(/\s+/), ini = (w[0] || "").charAt(0) + (w.length > 1 ? w[1].charAt(0) : "");
      return "<li>" + (ownImage(g.sport, p[1], "own-img face") || '<span class="player-badge" aria-hidden="true" style="' + badgeStyle(g.sport, p[0]) + '">' + esc(ini.toUpperCase()) + "</span>") + "<span><b>" + esc(p[1]) + "</b><small>" + esc(p[0]) + " · " + esc(p[2]) + "</small></span></li>";
    }).join("") + "</ul>";
  }

  function sportPills(current, attr) {
    var sports = ["all", "nfl", "nba", "nhl", "mlb"];
    return '<div class="pills" role="group" aria-label="Sport filter">' + sports.map(function (s) {
      return '<button type="button" class="pill' + (current === s ? " active" : "") + '" data-act="' + attr + '" data-sport="' + s + '" aria-pressed="' + (current === s) + '">' +
        (s === "all" ? "All" : sportLabel(s)) + "</button>";
    }).join("") + "</div>";
  }

  // The most recent finished day before today, from the short history that also settles bets.
  function lastFinals() {
    var list = (state.data.recent || []).filter(function (g) { return isFinal(g) && g.away && g.home && g.proj && num(g.proj.margin_home); });
    var day = list.map(function (g) { return etDay(g.start_utc); }).sort().pop();
    return list.filter(function (g) { return etDay(g.start_utc) === day; }).map(function (g) { return Object.assign({}, g, { past: true }); });
  }
  function dayName(t) { try { return new Intl.DateTimeFormat("en-US", { timeZone: "America/New_York", weekday: "long" }).format(new Date(t)); } catch (e) { return "the last game day"; } }
  function finishedGames() { return games().filter(isFinal).concat(lastFinals()); }
  function renderSlate() {
    var shown = filteredGames(), all0 = [["Upcoming", []], ["Started", []], ["Final", []]];
    shown.forEach(function (g) { all0[isFinal(g) ? 2 : started(g) ? 1 : 0][1].push(g); });
    all0.forEach(function (x, i) { x[1].sort(function (a, b) { return ((Date.parse(a.start_utc) || 9e15) - (Date.parse(b.start_utc) || 9e15)) * (i === 2 ? -1 : 1); }); });
    var last = state.scope === "all" && !state.query.trim() ? lastFinals().filter(function (g) { return state.sport === "all" || g.sport === state.sport; }) : [];
    var all = games(), sports = {};
    all.forEach(function (g) { sports[g.sport] = 1; });
    var savedCount = all.filter(function (g) { return state.saved[gameKey(g)]; }).length;
    var html = heroBlock() + watchBlock() + heldBlock() ;
    var tabs = [["all", "all", "All"]].concat(["nfl", "nba", "nhl", "mlb"].filter(function (s) { return sports[s]; }).map(function (s) { return [s, "all", sportLabel(s)]; }));
    if (savedCount || state.scope === "saved") tabs.push(["all", "saved", "★ Saved"]);
    if (tabs.length > 2 || state.scope === "saved") html += '<div class="toolbar"><div class="pills" role="group" aria-label="Filter games">' + tabs.map(function (t) {
      var on = state.sport === t[0] && state.scope === t[1];
      return '<button type="button" class="pill' + (on ? " active" : "") + '" data-act="game-filter" data-sport="' + t[0] + '" data-scope="' + t[1] + '" aria-pressed="' + on + '">' + t[2] + "</button>";
    }).join("") + "</div></div>";
    if (all.length > 10) html += '<div class="toolbar"><div class="field search"><label for="q">Find a team</label><input id="q" type="search" value="' + esc(state.query) + '" data-act="query"></div></div>';
    if (!shown.length) html += '<div class="empty">No games here. Try All.</div>';
    all0.forEach(function (x) {
      if (x[1].length) html += '<section class="slate-intro"><h2>' + x[0] + "</h2></section>" + (x[0] === "Final" ? finalsSummary(x[1]) : "") + '<div class="grid cards">' + x[1].map(gameCard).join("") + "</div>";
    });
    if (last.length) html += '<details class="more upcoming"' + (state.open["m:last"] ? " open" : "") + '><summary data-act="more" data-id="last">Results from ' + esc(dayName(last[0].start_utc)) + " (" + last.length + ")</summary>" + finalsSummary(last) + '<div class="grid cards">' + last.map(gameCard).join("") + "</div></details>";
    var up = (state.data.upcoming || []).filter(function (u) { return state.sport === "all" || u.sport === state.sport; });
    if (up.length && state.scope === "all" && !state.query.trim()) html += '<details class="more upcoming"' + (state.open["m:up"] ? " open" : "") + '><summary data-act="more" data-id="up">Coming up next (' + up.length + ")</summary><ul>" + up.map(function (u) {
      return "<li>" + matchBadges(u) + "<span>" + esc(u.matchup) + "<small>" + esc(u.start_time_et || "") + "</small></span></li>";
    }).join("") + "</ul></details>";
    return html + glossary();
  }

  // Everything the model flagged but the app won't recommend, with the reason.
  function heldBlock() {
    var rest = allSignals().filter(function (s) { var g = gameFor(gameKey(s)); return verdict(s).level !== "pick" && !(g && started(g)); });
    if (!rest.length) return "";
    return '<details class="more held-list"' + (state.open["m:held"] ? " open" : "") + '><summary data-act="more" data-id="held">' + rest.length + (rest.length === 1 ? " idea" : " ideas") + " the app ruled out</summary><ul>" + rest.map(function (s) {
      return "<li>" + matchBadges(s) + "<span><b>" + esc(pickName(s)) + " " + american(s.price) + "</b><small>" + esc(verdict(s).reasons[0]) + "</small></span></li>";
    }).join("") + '</ul><button class="details-link" type="button" data-act="signals-view">See their numbers</button></details>';
  }

  function glossary() {
    return '<details class="more"' + (state.open["m:help"] ? " open" : "") + '><summary data-act="more" data-id="help">How to read this</summary><dl>' +
      [["Edge", "The price pays more than the bet's real chance suggests it should."], ["Cautious edge", "The edge left after allowing for the model being wrong. This is the number to trust."],
        ["Price to watch", "One book pays more than the others suggest is fair. Promising on past games, not proven."], ["Good down to", "The worst odds worth taking. If your book is lower, skip it."], ["Our number, or Model", "Our own projection from team and player stats. It has been less accurate than the final line, so a gap isn't a reason to bet by itself."], ["Us ✓ or ✗", "On finished games: whether the side our number pointed to won. If we said Bears by 6 and the line was Bears by 3.5, our side was the Bears −3.5."], ["Market", "The average chance across sportsbooks with their fee removed. It's hard to beat."],
        ["Player props", "The big number is the most common line. Over and Under show the best deal: a better line if the odds are -120 or better, otherwise the best price."], ["No call", "The app is missing information, so it won't recommend anything on that game."]].map(function (x) { return "<dt>" + x[0] + "</dt><dd>" + x[1] + "</dd>"; }).join("") + "</dl></details>";
  }

  function opt(v, label, cur) {
    return '<option value="' + esc(v) + '"' + (cur === v ? " selected" : "") + ">" + esc(label) + "</option>";
  }

  function filteredSignals() {
    var list = allSignals().filter(function (s) {
      if (state.sigSport !== "all" && s.sport !== state.sigSport) return false;
      if (state.sigMarket !== "all" && s.market !== state.sigMarket) return false;
      if (state.sigScope !== "all" && verdict(s).level !== state.sigScope) return false;
      return true;
    });
    var val = function (s) { return state.sigSort === "ev" ? (num(s.ev) ? s.ev : -9) : num(s.ev_cons) ? s.ev_cons : -9; };
    list.sort(function (a, b) {
      return (state.sigSort === "best" ? LEVEL_RANK[verdict(b).level] - LEVEL_RANK[verdict(a).level] : 0) || val(b) - val(a);
    });
    return list;
  }

  function signalLine(s) {
    if (s.market === "moneyline" || s.line == null) return american(s.price);
    if (s.market === "total") return lineFmt(s.line) + " (" + american(s.price) + ")";
    return spreadFmt(s.line) + " (" + american(s.price) + ")";
  }

  function exposure() {
    var byGame = {};
    var slate = 0;
    var maxBet = 0;
    signals().forEach(function (s) {
      var st = verdict(s).stake || 0;
      if (st > maxBet) maxBet = st;
      slate += st;
      var k = s.sport + ":" + s.event_id;
      if (!byGame[k]) byGame[k] = { matchup: s.matchup, stake: 0 };
      byGame[k].stake += st;
    });
    var gamesExp = Object.keys(byGame).map(function (k) { return byGame[k]; }).sort(function (a, b) { return b.stake - a.stake; });
    return { maxBet: maxBet, slate: slate, games: gamesExp };
  }

  function meter(label, value, cap) {
    var ratio = cap > 0 ? value / cap : 0;
    var cls = ratio > 1.0001 ? "over" : ratio >= 0.85 ? "hot" : "";
    var width = Math.max(0, Math.min(100, ratio * 100));
    return '<div class="meter"><div class="meter-label"><span>' + esc(label) + "</span><span>" + pct(value, 2) + " / " + pct(cap, 1) + " cap · " + money(value * state.bankroll) + "</span></div>" +
      '<div class="track"><div class="fill ' + cls + '" style="width:' + width.toFixed(1) + '%"></div></div></div>';
  }

  function exposureBlock() {
    var ex = exposure();
    var html = "<h3>Slate exposure meter</h3>";
    html += '<p class="section-note">Counts only edges the app recommends. Limits are 1% per bet, 1.5% per game and 5% per day. Dollar amounts use your bankroll.</p>';
    html += meter("Largest single bet", ex.maxBet, CAPS.bet);
    var topGame = ex.games[0];
    html += meter(topGame ? "Largest game · " + topGame.matchup : "Largest game", topGame ? topGame.stake : 0, CAPS.game);
    html += meter("Slate total", ex.slate, CAPS.slate);
    ex.games.forEach(function (g) {
      if (g.stake > 0) html += '<p class="small">' + esc(g.matchup) + ": <b>" + pct(g.stake, 2) + "</b> · " + money(g.stake * state.bankroll) + "</p>";
    });
    return html;
  }

  function renderSignals() {
    var list = filteredSignals();
    var html = '<button class="details-link back" type="button" data-act="view" data-v="slate">‹ Today</button><h2>Everything the model flagged</h2><p class="section-note">Most of these are not edges. Each one says why.</p>';
    html += '<div class="toolbar">' + sportPills(state.sigSport, "sig-sport") + "</div>";
    html += '<div class="toolbar cheat-filters">' +
      '<div class="field"><label for="sigScope">Show</label><select id="sigScope" data-act="sig-scope">' + opt("all", "Everything", state.sigScope) + opt("pick", "Edges", state.sigScope) + opt("lean", "Not enough", state.sigScope) + opt("held", "Ruled out", state.sigScope) + "</select></div>" +
      '<div class="field"><label for="sigMarket">Bet type</label><select id="sigMarket" data-act="sig-market">' + opt("all", "All types", state.sigMarket) + opt("moneyline", "Moneyline", state.sigMarket) + opt("spread", "Spread", state.sigMarket) + opt("total", "Total", state.sigMarket) + "</select></div>" +
      '<div class="field"><label for="sigSort">Sort</label><select id="sigSort" data-act="sig-sort">' + opt("best", "Best first", state.sigSort) + opt("cons", "Cautious edge", state.sigSort) + opt("ev", "Raw EV", state.sigSort) + "</select></div></div>";
    html += sameGameNote(list.filter(function (s) { return verdict(s).level === "pick"; }));
    html += list.length ? '<div class="grid cards">' + list.map(pickCard).join("") + "</div>" : '<div class="empty">No signals match. That\'s normal on many days.</div>';
    return html + '<div class="card exposure">' + exposureBlock() + "</div>";
  }

  function americanToDecimal(odds) {
    if (!num(odds) || !Number.isInteger(odds) || odds === 0 || (odds > -100 && odds < 100)) return null;
    if (odds > 0) return 1 + odds / 100;
    return 1 + 100 / Math.abs(odds);
  }
  function implied(odds) {
    var d = americanToDecimal(odds);
    return d ? 1 / d : null;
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

  function renderCalc() {
    var r = calcResults(), ev = r.bet.ev, stake = r.bet.qkelly == null ? null : Math.min(r.bet.qkelly, CAPS.bet) * state.bankroll;
    function text(id, label, v, act) { return '<div class="field"><label for="' + id + '">' + label + '</label><input id="' + id + '" type="text" inputmode="text" autocomplete="off" value="' + esc(v) + '" data-act="' + act + '"></div>'; }
    var say = ev == null ? "Enter odds like -110 or +150, and a chance from 0 to 100." :
      ev > 0 ? "Worth it if your " + esc(state.calc.prob) + "% is right. You'd expect to make " + money(ev * 100) + " per $100 bet over time." : ev < 0 ? "Not worth it. You'd expect to lose " + money(-ev * 100) + " per $100 bet over time." : "Break even. There's no edge either way.";
    var html = '<h2>Calculator</h2><section class="card"><h3>Is this bet worth it?</h3><div class="toolbar">' + text("odds", "Odds", state.calc.odds, "calc-odds") +
      '<div class="field"><label for="prob">Your win chance (%)</label><input id="prob" type="text" inputmode="decimal" autocomplete="off" value="' + esc(state.calc.prob) + '" data-act="calc-prob"></div></div>' +
      '<p class="calc-say ' + (ev > 0 ? "up" : ev < 0 ? "down" : "") + '">' + say + "</p>" +
      '<div class="kpi">' + kpi("Edge", signedPct(ev)) + kpi("Break-even chance", r.bet.dec ? pct(1 / r.bet.dec) : "—") + kpi("Fair odds", american(r.bet.fairOdds)) + kpi("Suggested stake", stake == null ? "—" : money(stake)) + "</div>" +
      '<p class="muted small">The stake is a cautious quarter-Kelly amount and never goes over 1% of your bankroll.</p></section>';
    html += '<section class="card"><h3>What are the true odds?</h3><p class="section-note">Enter both sides of a bet to remove the sportsbook\'s fee.</p><div class="toolbar">' + text("oddsA", "Side A odds", state.calc.oddsA, "calc-oddsA") + text("oddsB", "Side B odds", state.calc.oddsB, "calc-oddsB") + "</div>" +
      '<div class="kpi three">' + kpi("Side A chance", pct(r.devig.fairA)) + kpi("Side B chance", pct(r.devig.fairB)) + kpi("Book's fee", pct(r.devig.vig)) + "</div></section>";
    return html + '<section class="card"><h3>Your bankroll</h3><div class="field"><label for="bankroll">Total set aside for betting ($)</label><input id="bankroll" type="number" min="0" step="10" inputmode="decimal" value="' + esc(state.bankroll) + '" data-act="bankroll"></div>' +
      '<p class="muted small">Saved on this device. Suggested stakes everywhere use this amount.</p></section>';
  }

  function kpi(label, value) {
    return '<div class="stat"><div class="k">' + esc(label) + '</div><div class="v">' + value + "</div></div>";
  }

  function reliability(bins) {
    if (!bins || !bins.length) return "";
    return '<h3>Did its percentages hold up?</h3><table class="data"><thead><tr><th>Predictions</th><th>It said</th><th>It happened</th></tr></thead><tbody>' + bins.map(function (b) {
      return "<tr><td>" + esc(b.n == null ? "" : b.n) + "</td><td>" + pct(b.pred != null ? b.pred : b.mean_pred, 0) + "</td><td>" + pct(b.obs != null ? b.obs : b.mean_obs, 0) + "</td></tr>";
    }).join("") + "</tbody></table>";
  }

  function renderPerf() {
    var p = state.data.performance || {}, w = p.windows || {}, graded = p.graded_games || 0;
    var html = "<h2>Record</h2>" + recordSwitch() + watchRecord() + '<section class="card"><h3>The model\'s edges</h3>';
    if (!graded) html += "<p>No finished games graded yet. Results appear here after final scores come in.</p>";
    else {
      html += '<div class="table-scroll"><table class="data"><thead><tr><th></th><th>Games</th><th>Record</th><th>Return</th></tr></thead><tbody>' + [["Last 7 days", w["7d"]], ["Last 30 days", w["30d"]], ["Season", w.season]].map(function (x) {
        var b = x[1] || {}, r = b.record || {};
        return "<tr><td>" + x[0] + "</td><td>" + (b.n_games || 0) + "</td><td>" + (r.w || 0) + "-" + (r.l || 0) + (r.p ? "-" + r.p : "") + "</td><td>" + (b.roi_flat == null ? "—" : signedPct(b.roi_flat)) + "</td></tr>";
      }).join("") + "</tbody></table></div>" + reliability((w.season || {}).reliability) + '<p class="muted small">Return assumes the same stake on every flagged bet.</p>';
    }
    return html + "</section>";
  }

  function renderAudit() {
    var hb = state.data.historical_backtest || {}, sports = hb.sports || {}, nhl = sports.nhl || {}, ch = hb.challengers || [];
    var order = ["nfl", "nba", "nhl", "mlb"].filter(function (k) { return sports[k]; });
    var html = "<h2>Record</h2>" + recordSwitch() + '<section class="card"><h3>What past games showed</h3>' +
      "<p><b>The model:</b> it didn't reliably beat the market in any sport, so for now it doesn't pick bets by itself. For NHL and MLB we replayed the full model on 10,277 games, goalies and starting pitchers included. The final price already knew what the model knew.</p>" +
      "<p><b>NBA lineups:</b> the model now works out who is likely to play and for how long. On 693 games it hadn't seen, that made it clearly more accurate, but the final price was still closer.</p>" +
      "<p><b>Still being tested:</b> whether the model beats earlier prices. The app is now saving prices through the day to find out." +
      "<p><b>Prices to watch:</b> 1,015 past NBA, NHL and MLB bets returned +2.1%, against −3.4% for ordinary prices. That's promising, not proven. The likely range runs from −3.5% to +8.4%, and the latest 225 lost 2.5%. There wasn't enough NFL price history to test.</p></section>";
    if (!order.length) return html + '<div class="empty">The older test results didn\'t load. Try Refresh.</div>';
    html += '<section class="card"><h3>Model against market</h3><p class="section-note">How far off each was at picking winners. Lower is better.</p><table class="data"><thead><tr><th></th><th>Games</th><th>Model</th><th>Market</th></tr></thead><tbody>' + order.map(function (k) {
      var r = sports[k], m = r.ml_brier < r.ml_close;
      return "<tr><td><b>" + sportLabel(k) + "</b></td><td>" + esc(r.n_games) + '</td><td class="' + (m ? "best" : "") + '">' + fixed(r.ml_brier, 3) + '</td><td class="' + (m ? "" : "best") + '">' + fixed(r.ml_close, 3) + "</td></tr>";
    }).join("") + '</tbody></table><p class="muted small">The better number is highlighted.</p></section>';
    html += '<section class="card"><h3>Returns on those games</h3><table class="data"><thead><tr><th></th><th>Old settings</th><th>New settings</th></tr></thead><tbody>' + order.map(function (k) {
      return "<tr><td><b>" + sportLabel(k) + "</b></td><td>" + signedPct(sports[k].uk_return) + "</td><td>" + ({ nba: "No bets", nhl: "No bets", mlb: "No bets", nfl: "No bets" }[k]) + "</td></tr>";
    }).join("") + "</tbody></table></section>";
    html += '<details class="more"' + (state.open["m:tech"] ? " open" : "") + '><summary data-act="more" data-id="tech">Technical details</summary><h3>Brier scores, model (closing line)</h3><div class="table-scroll"><table class="data"><thead><tr><th></th><th>Winner</th><th>Spread</th><th>Total</th></tr></thead><tbody>' + order.map(function (k) {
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

  function render() {
    var app = $("#app");
    if (state.error && !state.data) {
      app.innerHTML = '<div class="err">' + esc(state.error) + '</div><p><button class="btn primary" type="button" data-act="refresh">Try again</button></p>';
      updateStamp();
      return;
    }
    if (!state.data) {
      app.innerHTML = '<p class="loading">Loading projections…</p>';
      return;
    }
    var html = "";
    var why = breakReason();
    if (why && /^(slate|signals|calc)$/.test(state.view)) html = breakCard(why);
    else if (state.view === "bets") html = renderBets();
    else if (state.view === "slate") html = changesBlock() + renderSlate();
    else if (state.view === "signals") html = renderSignals();
    else if (state.view === "calc") html = renderCalc();
    else if (state.view === "perf") html = renderPerf();
    else html = renderAudit();
    app.innerHTML = '<div id="snapshotNotice">' + snapshotWarning() + "</div>" + html;
    document.querySelectorAll(".tab").forEach(function (t) {
      var active = t.getAttribute("data-view") === (state.view === "audit" ? "perf" : state.view === "signals" ? "slate" : state.view);
      t.classList.toggle("active", active);
      if (active) t.setAttribute("aria-current", "page"); else t.removeAttribute("aria-current");
    });
    updateStamp();
  }

  function updateStamp() {
    var el = $("#updated");
    if (!el) return;
    if (!state.data) { el.textContent = state.error ? "Data unavailable" : "Loading data…"; return; }
    var gen = state.data.meta && state.data.meta.generated_at_et;
    el.textContent = (state.source === "live" ? (state.liveStatus === "connected" ? "Live feed · " : "Last live · ") : state.source === "automation" ? "Auto-updated " : "Published ") + formatET(gen);
  }

  function setView(v) {
    state.view = v;
    if (location.hash !== "#" + v) {
      try { history.replaceState(null, "", "#" + v); } catch (e) {}
    }
    render();
    window.scrollTo(0, 0);
  }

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
    state.data = next;
    state.source = source;
    state.error = null;
    state.refreshError = null;
    state.loadedAt = new Date();
    syncBets();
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

  async function getJSON(path) {
    var controller = typeof AbortController !== "undefined" ? new AbortController() : null;
    var timer = controller ? setTimeout(function () { controller.abort(); }, 15000) : null;
    try {
      var res = await fetch(path + (path.indexOf("?") === -1 ? "?" : "&") + "v=" + Date.now(),
        { cache: "no-store", signal: controller ? controller.signal : undefined });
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
          try {
            changed = acceptSnapshot(await getJSON(state.automationUrl), "automation");
            return;
          } catch (e) {
            if (state.source === "automation") state.refreshError = "Automated data unavailable; using last available snapshot";
          }
        }
        changed = acceptSnapshot(await getJSON("./data/dashboard.json"), "published");
      } catch (e) {
        state.refreshError = String(e && e.message ? e.message : e);
        if (!state.data) state.error = "Could not load projections: " + state.refreshError;
      }
    }
    await fetchDashboard();
    state.refreshing = false;
    if (btn) { btn.textContent = "Refresh"; btn.disabled = false; }
    if (manual || changed || !oldGeneration || !state.data || oldGeneration !== state.data.meta.generated_at_et ||
        oldError !== state.refreshError) {
      if (!manual && editingField() && state.data) liveRender(); else render();
    } else renderStatus();
    loadProps();
  }

  function onClick(ev) {
    var t = ev.target.closest("[data-act], .tab, #refreshBtn");
    if (!t) return;
    if (t.id === "refreshBtn" || t.getAttribute("data-act") === "refresh") {
      loadData(true);
      return;
    }
    if (t.classList.contains("tab")) {
      setView(t.getAttribute("data-view"));
      return;
    }
    var act = t.getAttribute("data-act");
    if (companionClick(act, t)) return;
    if (act === "sport") { state.sport = t.getAttribute("data-sport"); render(); }
    else if (act === "signals-view") { setView("signals"); }
    else if (act === "scope") { state.scope = t.getAttribute("data-scope"); render(); }
    else if (act === "save") { var key = t.getAttribute("data-id"); if (state.saved[key]) delete state.saved[key]; else state.saved[key] = true; saveSaved(); render(); }
    else if (act === "sig-sport") { state.sigSport = t.getAttribute("data-sport"); render(); }
    else if (act === "toggle") {
      var id = t.getAttribute("data-id");
      state.open[id] = !state.open[id];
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
    if (act === "query") {
      state.query = t.value;
      var pos = t.selectionStart;
      render();
      var q = $("#q");
      if (q) { q.focus(); try { q.setSelectionRange(pos, pos); } catch (e) {} }
    } else if (act === "bankroll") {
      var v = parseFloat(t.value);
      state.bankroll = isFinite(v) && v >= 0 ? v : 0;
      saveBankroll();
      var posb = t.selectionStart;
      render();
      var b = $("#bankroll");
      if (b) { b.focus(); try { b.setSelectionRange(posb, posb); } catch (e) {} }
    } else if (act === "calc-odds") { state.calc.odds = t.value; rerenderKeep(t, "odds"); }
    else if (act === "form-text") { if (state.form) state.form[t.getAttribute("data-k")] = t.value; }
    else if (act === "limit") {
      var lim = parseFloat(t.value);
      state.guard.dailyLimit = isFinite(lim) && lim > 0 ? lim : null;
      writeStore(GUARD_KEY, state.guard);
    }
    else if (act === "calc-prob") { state.calc.prob = t.value; rerenderKeep(t, "prob"); }
    else if (act === "calc-oddsA") { state.calc.oddsA = t.value; rerenderKeep(t, "oddsA"); }
    else if (act === "calc-oddsB") { state.calc.oddsB = t.value; rerenderKeep(t, "oddsB"); }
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
    var act = t.getAttribute("data-act");
    if (act === "form-pick" && state.form) {
      state.form[t.getAttribute("data-k")] = t.value;
      fillQuote(state.form);
      render();
    }
    else if (act === "limit") render();
    else if (act === "slate-sort") { state.slateSort = t.value; render(); }
    else if (act === "sig-market") { state.sigMarket = t.value; render(); }
    else if (act === "sig-scope") { state.sigScope = t.value; render(); }
    else if (act === "sig-sort") { state.sigSort = t.value; render(); }
  }

  function boot() {
    loadBankroll();
    loadSaved();
    loadCompanion();
    var hash = (location.hash || "").replace("#", "");
    if (["slate", "signals", "bets", "calc", "perf", "audit"].indexOf(hash) !== -1) state.view = hash;
    document.addEventListener("click", onClick);
    document.addEventListener("input", onInput);
    document.addEventListener("change", onChange);
    loadData(false);
    loadImages();
    connectLive();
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
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", boot);
  else boot();
})();
