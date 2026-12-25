(function () {
  "use strict";

  var CAPS = { bet: 0.01, game: 0.015, slate: 0.05 };
  var BANK_KEY = "spm_bankroll";
  var SAVED_KEY = "spm_saved_games_v1";
  var state = {
    data: null,
    audit: null,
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
    sigTier: "all",
    sigScope: "all",
    sigSort: "tier",
    sigDir: "desc",
    bankroll: 1000,
    calc: { odds: "-110", prob: "55", oddsA: "-110", oddsB: "-110", side: "a" },
    loadedAt: null,
    error: null,
    auditError: null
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
      data.slate.forEach(function (g) {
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
      if (num(s.ev) && (best == null || s.ev > best)) best = s.ev;
    });
    return best;
  }

  function gameStake(g) {
    var sum = 0;
    signalsFor(g).forEach(function (s) { sum += num(s.stake_fraction) ? s.stake_fraction : 0; });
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
      if (state.scope === "signals" && !signalsFor(g).length) return false;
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

  function quoteAge(g) {
    var ages = [];
    var stale = false;
    (g.markets || []).forEach(function (m) {
      (m.best || []).forEach(function (b) {
        if (num(b.quote_age_min)) ages.push(b.quote_age_min);
        if (b.stale) stale = true;
      });
    });
    var max = ages.length ? Math.max.apply(null, ages) : null;
    return { max: max, stale: stale };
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

  function marketLine(g, m, value) {
    if (m.market === "moneyline") return "Moneyline";
    if (!num(value)) return "—";
    return m.market === "spread" ? (g.home && g.home.abbr || "Home") + " " + spreadFmt(value) : lineFmt(value);
  }
  function probPair(m, a, b) {
    var L = m.side_labels || { a: "A", b: "B" };
    if (!totalOrderKnown(m)) return "Side order unverified";
    if (!num(a) || !num(b)) return "—";
    return esc(m.market === "total" ? titleCase(L.a) : L.a) + " " + pct(a) + " · " + esc(m.market === "total" ? titleCase(L.b) : L.b) + " " + pct(b);
  }
  function marketCards(g) {
    return (g.markets || []).map(function (m) {
      var model = m.model || {}, cons = m.consensus || {};
      var threshold = m.market === "moneyline" ? "" : " at " + marketLine(g, m, cons.line);
      var hasThreshold = m.market === "moneyline" || num(cons.line);
      var informed = signalsFor(g).filter(function (sig) { return sig.market === m.market && num(sig.p_informed); }).map(function (sig) {
        return '<div>' + esc(sig.market === "total" ? titleCase(sig.side) : sig.side) + ' ' + esc(signalLine(sig)) + ' · ' + esc(sig.book) + ' · ' + pct(sig.p_informed) + '</div>';
      }).join("");
      var quotes = (m.best || []).map(function (b) {
        return '<span class="bookpill"><b>' + esc(b.book_display || b.book) + '</b> ' + esc(m.market === "total" ? titleCase(b.side) : b.side) +
          esc(lineForSide(m.market, b.line, b.side, g)) + ' (' + american(b.price) + ')' +
          (b.stale ? ' <span class="warn-text">stale</span>' : "") +
          (num(b.quote_age_min) ? ' <span class="muted">' + fixed(b.quote_age_min, 1) + 'm at snapshot</span>' : "") + '</span>';
      }).join("");
      return '<section class="market-card"><h4>' + esc(marketLabel(m.market)) + '</h4>' +
        (m.market !== "moneyline" ? '<div class="line"><span>Projected line</span><b>' + esc(marketLine(g, m, model.line)) + '</b></div>' : "") +
        '<div class="line"><span>Model' + esc(threshold) + '</span><span>' + (hasThreshold ? probPair(m, model.prob_a, model.prob_b) : "No market threshold") + '</span></div>' +
        '<div class="line"><span>Consensus' + esc(threshold) + '</span><span>' + (hasThreshold ? probPair(m, cons.fair_prob_a, cons.fair_prob_b) : "—") +
        (num(cons.n_books) ? '<div class="muted">' + cons.n_books + ' books</div>' : "") + '</span></div>' +
        '<div class="line"><span>Market-informed<br><small>Signal-specific</small></span><span>' + (informed || "No stored signal") + '</span></div>' +
        (quotes ? '<div class="bookpills">' + quotes + '</div>' : "") + '</section>';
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
    var u = g.uncertainty || {};
    var chips = (g.context_chips || []).map(function (c) {
      return '<span class="chip ' + esc(c.tone || "") + '">' + esc(c.text) + "</span>";
    }).join("");
    var drivers = (g.drivers || []).map(function (d) { return "<li>" + esc(d) + "</li>"; }).join("");
    var ci = u.home_win_prob_ci80;
    var alerts = (g.alerts || []).map(function (a) {
      return '<div class="chip ' + esc(a.tier_displayed || a.tier || "") + '">' + esc(marketLabel(a.market)) + " " + esc(a.side) +
        (a.line != null ? " " + (a.market === "total" ? lineFmt(a.line) : spreadFmt(a.line)) : "") +
        " · " + esc(a.book_display || a.book) + " " + american(a.price) +
        " · stake " + pct(a.stake_fraction || 0, 2) + "</div>" +
        (a.reason ? '<p class="muted small">' + esc(a.reason) + "</p>" : "");
    }).join("");
    return '<div class="detail">' +
      scenarioBlock(g) +
      "<h3>Score distribution</h3>" +
      '<p class="muted small">Simulation quantile bands (q05 / q25 / q50 / q75 / q95). The shaded band is the middle 50%.</p>' +
      quantileChart(u.margin_home, (g.home && g.home.abbr ? g.home.abbr : "Home") + " margin", true) +
      quantileChart(u.total, "Total", false) +
      (ci && ci.length === 2 ? '<p class="small muted">' + esc(g.home.abbr) + " win probability 80% interval: " + pct(ci[0]) + " – " + pct(ci[1]) + "</p>" : "") +
      "<h3>Market line movement</h3>" +
      movementChart(g) +
      "<h3>Projection drivers &amp; context</h3>" +
      (chips ? '<div class="chips">' + chips + "</div>" : '<p class="muted small">No context chips stored.</p>') +
      (drivers ? '<ul class="drivers">' + drivers + "</ul>" : "") +
      (alerts ? "<h3>Signals on this game</h3>" + alerts : "") +
      '<p class="muted small">Model ' + esc(g.model_version || "") + " · snapshot " + esc(g.snapshot_id || "") + "</p>" +
      "</div>";
  }


  function gameCard(g) {
    var id = gameKey(g), open = !!state.open[id], saved = !!state.saved[id];
    var qa = quoteAge(g), proj = g.proj || {}, list = signalsFor(g);
    var sp = (g.markets || []).find(function (m) { return m.market === "spread"; });
    var tot = (g.markets || []).find(function (m) { return m.market === "total"; });
    var ml = (g.markets || []).find(function (m) { return m.market === "moneyline"; });
    var modelML = ml && ml.model || {};
    var away = g.away || {}, home = g.home || {};
    var start = Date.parse(g.start_utc);
    var ended = g.result && num(g.result.away_score) && num(g.result.home_score);
    var time = isFinite(start) ? formatET(g.start_utc) : (g.start_time_et || "Time unavailable");
    var status = ended ? "Final: " + away.abbr + " " + g.result.away_score + " – " + home.abbr + " " + g.result.home_score : isFinite(start) && start <= Date.now() ? "Scheduled start passed" : time;
    function team(t, score, p) {
      var quote = (ml && ml.best || []).find(function (b) { return b.side === t.abbr; });
      return '<div class="teamrow"><div class="teamname"><b>' + esc(t.abbr) + '</b><span>' + esc(t.name || "") + '</span></div><strong>' + fixed(score, 1) + '</strong><span class="winprob">' + pct(p) + '</span><span class="winprob">' + (quote ? american(quote.price) + '<small>' + esc(quote.book_display || quote.book) + (quote.stale ? ' · stale' : '') + '</small>' : '—') + '</span></div>';
    }
    function mini(m, kind, fallback) {
      var mod = m && m.model || {}, con = m && m.consensus || {};
      var line = num(mod.line) ? mod.line : fallback;
      var format = kind === "spread" ? spreadFmt : lineFmt;
      return '<div class="mini-market"><div class="mini-label">' + (kind === "spread" ? esc(home.abbr) + ' spread' : 'Total') + '</div>' +
        '<div><span>Model</span><b>' + format(line) + '</b></div><div><span>Market</span><b>' + format(con.line) + '</b></div>' +
        (m && num(con.line) && totalOrderKnown(m) ? '<p>' + probPair(m, mod.prob_a, mod.prob_b) + ' at market line</p>' : '') + '</div>';
    }
    var quality = g.data_quality_badge || "unknown";
    var html = '<article class="card game-card" data-game="' + esc(id) + '">' +
      '<div class="game-top"><div><span class="league">' + esc(sportLabel(g.sport)) + '</span> <span class="badge ' + esc(quality) + '">' + esc(quality) + '</span>' +
      (qa.stale ? ' <span class="badge bad">Stale quote</span>' : '') +
      (g.carried_snapshot ? ' <span class="badge warn">Previous snapshot</span>' : '') +
      '<div class="meta-line">' + esc(status) + (status !== time ? ' · ' + esc(time) : '') + (g.snapshot_captured_at ? ' · model ' + esc(formatET(g.snapshot_captured_at)) : '') + '</div></div>' +
      '<button class="save-game' + (saved ? ' saved' : '') + '" data-act="save" data-id="' + esc(id) + '" aria-pressed="' + saved + '" aria-label="' + (saved ? 'Unsave ' : 'Save ') + esc(away.abbr + " at " + home.abbr) + '" type="button">' + (saved ? '★ Saved' : '☆ Save') + '</button></div>' +
      '<div class="teamhead"><span>Matchup</span><span>Proj.</span><span>Win %</span><span>Best ML</span></div>' +
      team(away, proj.away_score, modelML.prob_a) + team(home, proj.home_score, num(modelML.prob_b) ? modelML.prob_b : proj.home_win_prob) +
      '<div class="mini-grid">' + mini(sp, "spread", num(proj.margin_home) ? -proj.margin_home : null) + mini(tot, "total", proj.total) + '</div>';
    if (list.length) {
      html += '<div class="game-signals"><div class="sig-heading">Research signals <span>' + list.length + '</span></div>' + list.map(function (sig) {
        return '<div class="quick-sig"><div><b>' + esc(sig.market === "total" ? titleCase(sig.side) : sig.side) + ' ' + esc(signalLine(sig)) + '</b><span>' + esc(marketLabel(sig.market)) + ' · ' + esc(sig.book) + '</span></div><div><span class="badge ' + esc(sig.tier) + '">' + esc(sig.tier) + '</span><span>Est. EV ' + signedPct(sig.ev) + (sig.stake_fraction > 0 ? ' · paper' : '') + '</span></div></div>';
      }).join("") + '</div>';
    }
    html += '<div class="game-foot"><span>' + (qa.max !== null ? 'Quote age at snapshot: ' + fixed(qa.max, 1) + 'm' : 'Quote age not stored') + '</span><button class="details-link" type="button" data-act="toggle" data-id="' + esc(id) + '" aria-expanded="' + open + '">' + (open ? 'Hide details −' : 'Game details +') + '</button></div>';
    if (open) html += '<p class="small muted market-note">Spread and total probabilities are evaluated at the stored market line, excluding pushes. Best prices are snapshot quotes, not live odds.</p><div class="market-cards">' + marketCards(g) + '</div>' + detailBlock(g);
    return html + "</article>";
  }

  function sportPills(current, attr) {
    var sports = ["all", "nfl", "nba", "nhl", "mlb"];
    return '<div class="pills" role="group" aria-label="Sport filter">' + sports.map(function (s) {
      return '<button type="button" class="pill' + (current === s ? " active" : "") + '" data-act="' + attr + '" data-sport="' + s + '" aria-pressed="' + (current === s) + '">' +
        (s === "all" ? "All" : sportLabel(s)) + "</button>";
    }).join("") + "</div>";
  }

  function renderSlate() {
    var list = filteredGames(), meta = state.data.meta || {};
    var date = meta.date || "Published slate";
    if (meta.date_to && meta.date_to !== date) date += " – " + meta.date_to;
    var savedCount = games().filter(function (g) { return state.saved[gameKey(g)]; }).length;
    var signalGames = games().filter(function (g) { return signalsFor(g).length; }).length;
    var html = '<section class="slate-intro"><div><h2>Game day</h2><div class="section-note">' + esc(date) + ' · Research / paper tracking</div></div><button class="btn signal-nav" data-act="signals-view" type="button">View signals ›</button></section>';
    html += '<div class="slate-summary"><div><b>' + games().length + '</b><span>Games</span></div><div><b>' + signals().length + '</b><span>Signals</span></div><div><b>' + savedCount + '</b><span>Saved on slate</span></div></div>';
    html += '<div class="toolbar scope-toolbar"><div class="seg scope" role="group" aria-label="Game list">' + [["all","All games"],["signals","With signals (" + signalGames + ")"],["saved","Saved (" + savedCount + ")"]].map(function (x) {
      return '<button type="button" data-act="scope" data-scope="' + x[0] + '" class="' + (state.scope === x[0] ? "active" : "") + '" aria-pressed="' + (state.scope === x[0]) + '">' + x[1] + '</button>';
    }).join("") + '</div></div>';
    html += '<div class="toolbar">' + sportPills(state.sport, "sport") + '</div>';
    html += '<div class="toolbar cheat-filters"><div class="field search"><label for="q">Search teams</label><input id="q" type="search" placeholder="Team or matchup" value="' + esc(state.query) + '" data-act="query"></div>' +
      '<div class="field"><label for="sort">Sort</label><select id="sort" data-act="slate-sort">' +
      opt("start", "Start time", state.slateSort) + opt("ev", "Highest signal EV", state.slateSort) +
      opt("stake", "Paper exposure", state.slateSort) + opt("spread", "Closest to market", state.slateSort) + '</select></div></div>';
    html += '<div class="list-caption">' + list.length + ' of ' + games().length + ' games</div>';
    if (!list.length) html += '<div class="empty">' + (state.scope === "saved" ? "No saved games match. Save matchups from All games to build your cheat sheet." : "No games match these filters.") + '</div>';
    else html += '<div class="grid cards">' + list.map(gameCard).join("") + '</div>';
    var up = state.data.upcoming || [];
    if (up.length && state.scope === "all" && !state.query.trim()) {
      up = up.filter(function (u) { return state.sport === "all" || u.sport === state.sport; });
      if (up.length) html += '<h2 class="upcoming-title">Upcoming</h2><p class="section-note">Scheduled without a full projection.</p><div class="chips">' + up.slice(0, 12).map(function (u) {
        return '<span class="chip">' + esc(sportLabel(u.sport)) + ' ' + esc(u.matchup) + ' · ' + esc(u.start_time_et || "") + '</span>';
      }).join("") + '</div>';
    }
    return html;
  }

  function opt(v, label, cur) {
    return '<option value="' + esc(v) + '"' + (cur === v ? " selected" : "") + ">" + esc(label) + "</option>";
  }

  function filteredSignals() {
    var list = signals().filter(function (s) {
      if (state.sigSport !== "all" && s.sport !== state.sigSport) return false;
      if (state.sigMarket !== "all" && s.market !== state.sigMarket) return false;
      if (state.sigTier !== "all" && s.tier !== state.sigTier) return false;
      if (state.sigScope === "paper" && !(num(s.stake_fraction) && s.stake_fraction > 0)) return false;
      return true;
    });
    var dir = state.sigDir === "asc" ? 1 : -1;
    list = list.slice().sort(function (a, b) {
      var av, bv;
      if (state.sigSort === "tier") { av = TIER_RANK[a.tier] || 0; bv = TIER_RANK[b.tier] || 0; }
      else if (state.sigSort === "ev") { av = a.ev; bv = b.ev; }
      else if (state.sigSort === "stake") { av = a.stake_fraction; bv = b.stake_fraction; }
      else if (state.sigSort === "edge") { av = a.prob_edge; bv = b.prob_edge; }
      else if (state.sigSort === "start") { av = a.start_time_et; bv = b.start_time_et; }
      else { av = a.ev; bv = b.ev; }
      if (typeof av === "string" || typeof bv === "string") return dir * String(av || "").localeCompare(String(bv || ""));
      av = num(av) ? av : -Infinity;
      bv = num(bv) ? bv : -Infinity;
      if (av === bv) return (TIER_RANK[b.tier] || 0) - (TIER_RANK[a.tier] || 0);
      return dir * (av - bv);
    });
    return list;
  }

  function signalLine(s) {
    if (s.market === "moneyline" || s.line == null) return american(s.price);
    if (s.market === "total") return lineFmt(s.line) + " (" + american(s.price) + ")";
    return spreadFmt(s.line) + " (" + american(s.price) + ")";
  }

  function signalCard(s) {
    var stake = num(s.stake_fraction) ? s.stake_fraction : 0;
    return '<article class="sig">' +
      '<div class="sig-top"><div><div class="sig-title">' + esc(s.matchup) + "</div>" +
      '<div class="meta-line">' + esc(sportLabel(s.sport)) + " · " + esc(s.start_time_et || "") + " · " + esc(marketLabel(s.market)) + " " + esc(s.side) + " " + esc(signalLine(s)) + "</div>" +
      '<div class="chips"><span class="badge ' + esc(s.tier) + '">' + esc(s.tier) + "</span>" +
      '<span class="chip">' + esc(s.book) + "</span>" +
      (s.dq && s.dq !== "good" ? '<span class="chip warn">' + esc(s.dq) + "</span>" : "") +
      (stake > 0 ? '<span class="badge paper">paper position</span>' : '<span class="chip">research only</span>') +
      "</div></div>" +
      '<div class="stake">' + pct(stake, 2) + '<div class="muted small">' + money(stake * state.bankroll) + "</div></div></div>" +
      '<div class="kv">' +
        "<div><span>Independent</span>" + pct(s.p_indep) + "</div>" +
        "<div><span>Market-informed</span>" + pct(s.p_informed) + "</div>" +
        "<div><span>Market fair</span>" + pct(s.p_market) + "</div>" +
        "<div><span>Prob edge</span>" + signedPct(s.prob_edge) + "</div>" +
        "<div><span>EV</span>" + signedPct(s.ev) + "</div>" +
        "<div><span>Conservative EV</span>" + signedPct(s.ev_cons) + "</div>" +
        "<div><span>Fair price</span>" + american(s.fair_american) + "</div>" +
        "<div><span>Quote age at snapshot</span>" + (num(s.age_min) ? fixed(s.age_min, 1) + " min" : "—") + "</div>" +
      "</div></article>";
  }

  function exposure() {
    var byGame = {};
    var slate = 0;
    var maxBet = 0;
    signals().forEach(function (s) {
      var st = num(s.stake_fraction) ? s.stake_fraction : 0;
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
    html += '<p class="section-note">Stakes are the stored exposure-capped paper fractions (per bet 1.0%, per game 1.5%, slate 5.0%). Dollar amounts use your bankroll.</p>';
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
    var html = '<div class="banner"><strong>Paper-tracking mode.</strong> A signal is a research discrepancy. Only rows with a stored stake above 0% are paper positions.</div>';
    html += "<h2>Signals</h2>";
    html += '<p class="section-note">' + signals().length + " consolidated discrepancies on this slate. Stakes already include the exposure caps.</p>";
    html += '<div class="toolbar">' + sportPills(state.sigSport, "sig-sport") + "</div>";
    html += '<div class="toolbar">' +
      '<div class="field"><label for="sigMarket">Market</label><select id="sigMarket" data-act="sig-market">' +
        opt("all", "All markets", state.sigMarket) + opt("moneyline", "Moneyline", state.sigMarket) +
        opt("spread", "Spread", state.sigMarket) + opt("total", "Total", state.sigMarket) +
      "</select></div>" +
      '<div class="field"><label for="sigTier">Tier</label><select id="sigTier" data-act="sig-tier">' +
        opt("all", "All tiers", state.sigTier) + opt("strong", "Strong", state.sigTier) +
        opt("actionable", "Actionable", state.sigTier) + opt("watch", "Watch", state.sigTier) +
        opt("suspect", "Suspect", state.sigTier) +
      "</select></div>" +
      '<div class="field"><label for="sigScope">Scope</label><select id="sigScope" data-act="sig-scope">' +
        opt("all", "All research signals", state.sigScope) + opt("paper", "Paper positions only", state.sigScope) +
      "</select></div>" +
      '<div class="field"><label for="sigSort">Sort</label><select id="sigSort" data-act="sig-sort">' +
        opt("tier", "Tier", state.sigSort) + opt("ev", "EV", state.sigSort) +
        opt("stake", "Stake", state.sigSort) + opt("edge", "Probability edge", state.sigSort) +
      "</select></div></div>";
    html += '<div class="card">' + exposureBlock() + "</div>";
    if (!list.length) html += '<div class="empty" style="margin-top:12px">No signals match these filters.</div>';
    else {
      html += '<div class="sig-list mobile-only" style="margin-top:12px">' + list.map(signalCard).join("") + "</div>";
      html += '<div class="desktop-only card" style="margin-top:12px; overflow:auto"><table class="data"><thead><tr>' +
        "<th>Game</th><th>Market</th><th>Tier</th><th>Book</th><th>Indep.</th><th>Informed</th><th>Market</th><th>EV</th><th>Cons. EV</th><th>Stake</th><th>$</th>" +
        "</tr></thead><tbody>" + list.map(function (s) {
          var stake = num(s.stake_fraction) ? s.stake_fraction : 0;
          return "<tr><td>" + esc(sportLabel(s.sport)) + " " + esc(s.matchup) + '<div class="muted small">' + esc(s.start_time_et || "") + "</div></td>" +
            "<td>" + esc(marketLabel(s.market)) + " " + esc(s.side) + " " + esc(signalLine(s)) + "</td>" +
            '<td><span class="badge ' + esc(s.tier) + '">' + esc(s.tier) + "</span></td>" +
            "<td>" + esc(s.book) + "</td>" +
            "<td>" + pct(s.p_indep) + "</td><td>" + pct(s.p_informed) + "</td><td>" + pct(s.p_market) + "</td>" +
            "<td>" + signedPct(s.ev) + "</td><td>" + signedPct(s.ev_cons) + "</td>" +
            "<td>" + pct(stake, 2) + "</td><td>" + money(stake * state.bankroll) + "</td></tr>";
        }).join("") + "</tbody></table></div>";
    }
    return html;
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
    var r = calcResults();
    var html = '<div class="banner"><strong>Paper-tracking mode.</strong> This calculator assumes a two-outcome market with no pushes. It does not place bets or change stored paper stakes.</div>';
    html += "<h2>Bankroll &amp; Kelly</h2>";
    html += '<div class="two-col">';
    html += '<section class="card"><h3>Bankroll</h3>' +
      '<div class="field"><label for="bankroll">Bankroll ($)</label><input id="bankroll" type="number" min="0" step="10" inputmode="decimal" value="' + esc(state.bankroll) + '" data-act="bankroll"></div>' +
      '<p class="muted small">Saved on this device. Dollar stakes on Slate and Signals update from this amount.</p>' +
      exposureBlock() + "</section>";

    html += '<section class="card"><h3>Custom bet EV &amp; quarter-Kelly</h3>' +
      '<div class="toolbar">' +
      '<div class="field"><label for="odds">American odds</label><input id="odds" type="text" inputmode="decimal" value="' + esc(state.calc.odds) + '" data-act="calc-odds"></div>' +
      '<div class="field"><label for="prob">Model probability (%)</label><input id="prob" type="number" min="0" max="100" step="0.1" inputmode="decimal" value="' + esc(state.calc.prob) + '" data-act="calc-prob"></div>' +
      "</div>" +
      '<div class="calc-out">' +
        '<div class="stat"><div class="k">Decimal odds</div><div class="v">' + (r.bet.dec ? fixed(r.bet.dec, 3) : "—") + "</div></div>" +
        '<div class="stat"><div class="k">EV</div><div class="v">' + signedPct(r.bet.ev) + "</div></div>" +
        '<div class="stat"><div class="k">Full Kelly</div><div class="v">' + (r.bet.kelly == null ? "—" : pct(r.bet.kelly, 2)) + "</div></div>" +
        '<div class="stat"><div class="k">Quarter-Kelly</div><div class="v">' + (r.bet.qkelly == null ? "—" : pct(r.bet.qkelly, 2)) + "</div></div>" +
        '<div class="stat"><div class="k">Quarter-Kelly amount</div><div class="v">' + (r.bet.qkelly == null ? "—" : money(r.bet.qkelly * state.bankroll)) + "</div></div>" +
        '<div class="stat"><div class="k">Fair odds from prob</div><div class="v">' + american(r.bet.fairOdds) + "</div></div>" +
      "</div>" +
      '<p class="muted small">Quarter-Kelly is shown before the model\'s exposure caps. Negative Kelly is floored at 0%.</p>' +
      "<h3>Two-way devig</h3>" +
      '<div class="toolbar">' +
      '<div class="field"><label for="oddsA">Side A American odds</label><input id="oddsA" type="text" inputmode="decimal" value="' + esc(state.calc.oddsA) + '" data-act="calc-oddsA"></div>' +
      '<div class="field"><label for="oddsB">Side B American odds</label><input id="oddsB" type="text" inputmode="decimal" value="' + esc(state.calc.oddsB) + '" data-act="calc-oddsB"></div>' +
      "</div>" +
      '<div class="calc-out">' +
        '<div class="stat"><div class="k">Implied A</div><div class="v">' + pct(r.devig.ia) + "</div></div>" +
        '<div class="stat"><div class="k">Implied B</div><div class="v">' + pct(r.devig.ib) + "</div></div>" +
        '<div class="stat"><div class="k">Vig</div><div class="v">' + pct(r.devig.vig) + "</div></div>" +
        '<div class="stat"><div class="k">Fair A / Fair B</div><div class="v" style="font-size:.95rem">' + pct(r.devig.fairA) + " / " + pct(r.devig.fairB) + "</div></div>" +
      "</div>" +
      '<p class="muted small">Fair probabilities use proportional devig: implied probability divided by the sum of both implied probabilities.</p>' +
      "</section></div>";
    return html;
  }

  function kpi(label, value) {
    return '<div class="stat"><div class="k">' + esc(label) + '</div><div class="v">' + value + "</div></div>";
  }

  function windowBlock(name, w) {
    w = w || {};
    var rec = w.record || {};
    return '<section class="card"><h3>' + esc(name) + "</h3>" +
      '<div class="kpi">' +
        kpi("Graded games", String(w.n_games == null ? 0 : w.n_games)) +
        kpi("Bets", String(w.n_bets == null ? 0 : w.n_bets)) +
        kpi("Record", (rec.w || 0) + "-" + (rec.l || 0) + "-" + (rec.p || 0)) +
        kpi("Flat ROI", w.roi_flat == null ? "—" : signedPct(w.roi_flat)) +
        kpi("Kelly ROI", w.roi_kelly == null ? "—" : signedPct(w.roi_kelly)) +
        kpi("Mean CLV (prob)", w.mean_clv_prob == null ? "—" : signedPct(w.mean_clv_prob)) +
        kpi("Mean CLV (points)", w.mean_clv_points == null ? "—" : fixed(w.mean_clv_points, 2)) +
        kpi("Brier", w.brier == null ? "—" : fixed(w.brier, 4)) +
      "</div>" +
      (w.insufficient ? '<p class="muted small">Insufficient graded sample.</p>' : "") +
      reliability(w.reliability) +
      "</section>";
  }

  function reliability(bins) {
    if (!bins || !bins.length) return '<p class="muted small">No reliability bins yet.</p>';
    return '<table class="data"><thead><tr><th>Bin</th><th>N</th><th>Predicted</th><th>Observed</th></tr></thead><tbody>' +
      bins.map(function (b) {
        return "<tr><td>" + esc(b.bin || b.label || "") + "</td><td>" + esc(b.n == null ? "" : b.n) + "</td><td>" + pct(b.pred != null ? b.pred : b.mean_pred) + "</td><td>" + pct(b.obs != null ? b.obs : b.mean_obs) + "</td></tr>";
      }).join("") + "</tbody></table>";
  }

  function renderPerf() {
    var p = state.data.performance || {};
    var meta = state.data.meta || {};
    var graded = p.graded_games || 0;
    var html = '<div class="banner"><strong>Live prospective paper-tracking.</strong> This tab is not the historical backtest. Historical results are on the Audit tab.</div>';
    html += "<h2>Performance</h2>";
    html += '<p class="section-note">Drift status: <b>' + esc((meta.drift_status && meta.drift_status.level) || "unknown") + "</b> · evaluation runs: " + esc(p.evaluation_runs == null ? "—" : p.evaluation_runs) + "</p>";
    if (!graded) {
      html += '<div class="empty"><b>Waiting on finished games.</b><br>' + esc(p.message || "No completed games have been graded yet.") +
        "<br>Graded games: <b>0</b>. Rolling returns, CLV, and reliability stay blank until a stored pregame prediction has a final score.</div>";
    }
    var windows = p.windows || {};
    html += '<div class="grid" style="margin-top:12px">' +
      windowBlock("Rolling 7 days", windows["7d"]) +
      windowBlock("Rolling 30 days", windows["30d"]) +
      windowBlock("Season", windows.season) +
      "</div>";
    html += "<h3>By sport (season)</h3><div class=\"grid cards\">";
    var bySport = p.by_sport || {};
    ["nfl", "nba", "nhl", "mlb"].forEach(function (s) {
      var w = (bySport[s] && bySport[s].season) || {};
      html += '<section class="card"><b>' + sportLabel(s) + "</b><div class=\"muted small\">Graded games " + (w.n_games || 0) + " · bets " + (w.n_bets || 0) + "</div></section>";
    });
    html += "</div>";
    var ledger = state.data.paper_positions_history || [];
    html += "<h3>Paper-position ledger</h3>";
    if (!ledger.length) {
      html += '<div class="empty">No persisted paper-position history is stored yet.</div>';
    } else {
      html += '<div class="card table-scroll"><table class="data"><thead><tr><th>Sport</th><th>Market</th><th>Side</th><th>Book</th><th>Price</th><th>Tier</th><th>Stake</th></tr></thead><tbody>' +
        ledger.map(function (r) {
          return "<tr><td>" + esc(sportLabel(r.sport)) + "</td><td>" + esc(r.market) + "</td><td>" + esc(r.side) + "</td><td>" + esc(r.book) + "</td><td>" + american(r.price) + "</td><td>" + esc(r.tier) + "</td><td>" + pct(r.stake_fraction, 2) + "</td></tr>";
        }).join("") + "</tbody></table></div>";
    }
    html += '<p class="foot">Current slate paper stakes are on the Signals tab and are not graded results.</p>';
    return html;
  }

  function splitName(label) {
    if (label === "untouched_test") return "Untouched test";
    if (label === "historical_holdout_not_prospective") return "Historical holdout, not prospective";
    return label || "—";
  }

  function oddsCount(sport) {
    if (!state.audit || !state.audit.sports || !state.audit.sports[sport]) return null;
    var s = state.audit.sports[sport];
    var key = sport === "nfl" ? "historical_holdout_not_prospective" : "untouched_test";
    var te = s[key] || {};
    return te.n_with_odds;
  }

  function renderAudit() {
    var hb = state.data.historical_backtest || {};
    var sports = hb.sports || {};
    var html = '<div class="banner"><strong>Historical backtest &amp; challenger audit.</strong> ' + esc(hb.note || "Strictly separate from live prospective paper-tracking.") + " The system remains in paper-tracking mode.</div>";
    html += "<h2>Audit</h2>";
    html += '<p class="section-note">V2.5 ' + esc(hb.version || "") + ". Parameters were frozen before the untouched test was scored. Lower Brier is better.</p>";
    if (state.auditError) html += '<p class="muted small">Odds-covered counts from the backtest report could not be loaded. Game counts below are from the dashboard audit summary.</p>';
    html += '<div class="audit-cards mobile-only">';
    ["nba", "nhl", "mlb", "nfl"].forEach(function (s) {
      var r = sports[s];
      if (!r) return;
      var odds = oddsCount(s);
      html += '<section class="card"><div class="card-head"><b>' + sportLabel(s) + '</b><span class="badge none">' + esc(splitName(r.split_label)) + '</span></div>' +
        '<div class="kv">' +
        '<div><span>Games</span>' + esc(r.n_games) + '</div>' +
        '<div><span>With odds</span>' + (odds == null ? "—" : esc(odds)) + '</div>' +
        '<div><span>ML Brier (close)</span>' + fixed(r.ml_brier, 4) + " (" + fixed(r.ml_close, 4) + ')</div>' +
        '<div><span>Spread Brier (close)</span>' + fixed(r.spread_brier, 4) + " (" + fixed(r.spread_close, 4) + ')</div>' +
        '<div><span>Total Brier (close)</span>' + fixed(r.total_brier, 4) + " (" + fixed(r.total_close, 4) + ')</div>' +
        '<div><span>Sizing return</span>' + signedPct(r.uk_return) + '</div>' +
        '</div></section>';
    });
    html += '</div>';
    html += '<div class="desktop-only card table-scroll"><table class="data"><thead><tr><th>Sport</th><th>Split</th><th>Games</th><th>With odds</th><th>ML Brier (close)</th><th>Spread Brier (close)</th><th>Total Brier (close)</th><th>Sizing return</th></tr></thead><tbody>';

    ["nba", "nhl", "mlb", "nfl"].forEach(function (s) {
      var r = sports[s];
      if (!r) return;
      var odds = oddsCount(s);
      html += "<tr><td><b>" + sportLabel(s) + "</b></td><td>" + esc(splitName(r.split_label)) + "</td><td>" + esc(r.n_games) + "</td><td>" + (odds == null ? "—" : esc(odds)) + "</td>" +
        "<td>" + fixed(r.ml_brier, 4) + " (" + fixed(r.ml_close, 4) + ")</td>" +
        "<td>" + fixed(r.spread_brier, 4) + " (" + fixed(r.spread_close, 4) + ")</td>" +
        "<td>" + fixed(r.total_brier, 4) + " (" + fixed(r.total_close, 4) + ")</td>" +
        "<td>" + signedPct(r.uk_return) + "</td></tr>";
    });
    html += "</tbody></table></div>";
    html += '<p class="section-note" style="margin-top:8px">NFL primary untouched test is forward-only: 2026 Weeks 16–18 and playoffs, after the parameter freeze. The 2025 Weeks 16–18 + playoffs holdout is not prospective.</p>';

    var nhl = sports.nhl || {};
    html += '<section class="card"><h3>NHL Randomized-PIT coverage</h3>' +
      '<p class="small">Untouched test, ' + esc(nhl.n_games) + ' games. Targets are 50% and 80%.</p>' +
      '<div class="kpi">' +
        kpi("Margin 50%", pct(nhl.pit_50_margin)) +
        kpi("Margin 80%", pct(nhl.pit_80_margin)) +
        kpi("Total 50%", pct(nhl.pit_50_total)) +
        kpi("Total 80%", pct(nhl.pit_80_total)) +
      "</div></section>";

    var nba = sports.nba || {};
    if (nba.nba_inj_delta != null) {
      html += '<p class="section-note">NBA injury-join development delta stored in the audit: ' + fixed(nba.nba_inj_delta, 5) + " Brier.</p>";
    }

    var ch = hb.challengers || [];
    html += "<h3>Pure-NumPy ML challengers</h3>";
    html += '<p class="section-note">' + ch.length + " challengers. Promotion requires beating the champion on the untouched split and passing the error-correlation gate. Review the stored status for each challenger.</p>";
    html += '<div class="card table-scroll"><table class="data"><thead><tr><th>Sport</th><th>Challenger</th><th>Status</th><th>Weight</th><th>Brier C</th><th>Brier A/B</th><th>Δ log-loss</th><th>p</th><th>Corr</th></tr></thead><tbody>';
    ch.forEach(function (c) {
      html += "<tr><td>" + esc(sportLabel(c.sport)) + "</td><td>" + esc(c.challenger) + "</td><td>" + esc(c.status) + "</td><td>" + fixed(c.w_C, 1) + "</td>" +
        "<td>" + fixed(c.brier_C, 4) + "</td><td>" + fixed(c.brier_AB, 4) + "</td><td>" + fixed(c.delta_ll, 5) + "</td><td>" + fixed(c.p_ll, 4) + "</td><td>" + fixed(c.corr_CA, 4) + "</td></tr>";
    });
    html += "</tbody></table></div>";
    html += '<p class="foot">Compare model and closing-line metrics on the same stored split. Paper-tracking continues.</p>';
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
    if (state.view === "slate") html = renderSlate();
    else if (state.view === "signals") html = renderSignals();
    else if (state.view === "calc") html = renderCalc();
    else if (state.view === "perf") html = renderPerf();
    else html = renderAudit();
    app.innerHTML = '<div id="snapshotNotice">' + snapshotWarning() + "</div>" + html;
    document.querySelectorAll(".tab").forEach(function (t) {
      var active = t.getAttribute("data-view") === state.view;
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
    var oldError = state.refreshError, oldAuditError = state.auditError;
    var oldAudit = state.audit;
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
    await Promise.all([
      fetchDashboard(),
      getJSON("./data/backtest_v25_report.json").then(function (data) {
        state.audit = data;
        state.auditError = null;
      }).catch(function (e) {
        state.audit = null;
        state.auditError = String(e && e.message ? e.message : e);
      })
    ]);
    state.refreshing = false;
    if (btn) { btn.textContent = "Refresh"; btn.disabled = false; }
    if (manual || changed || !oldGeneration || !state.data || oldGeneration !== state.data.meta.generated_at_et ||
        oldError !== state.refreshError || oldAuditError !== state.auditError || (!oldAudit && state.audit)) {
      if (!manual && editingField() && state.data) liveRender(); else render();
    } else renderStatus();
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
    if (act === "slate-sort") { state.slateSort = t.value; render(); }
    else if (act === "sig-market") { state.sigMarket = t.value; render(); }
    else if (act === "sig-tier") { state.sigTier = t.value; render(); }
    else if (act === "sig-scope") { state.sigScope = t.value; render(); }
    else if (act === "sig-sort") { state.sigSort = t.value; render(); }
  }

  function boot() {
    loadBankroll();
    loadSaved();
    var hash = (location.hash || "").replace("#", "");
    if (["slate", "signals", "calc", "perf", "audit"].indexOf(hash) !== -1) state.view = hash;
    document.addEventListener("click", onClick);
    document.addEventListener("input", onInput);
    document.addEventListener("change", onChange);
    loadData(false);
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
