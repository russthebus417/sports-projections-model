/* Ask Russdex — AI chat (Supabase Edge Function -> Gemini free tier) + client-side rule-based fallback.
   Strictly locked to Russdex data. Enforces banned-word removal on all rendered output. */
(function (global) {
  "use strict";

  var SUPABASE_URL = "https://fvzbvcfklwkafnlwfqdz.supabase.co";
  var SUPABASE_PUBLISHABLE_KEY = "sb_publishable_WZO1jGY6pzk2EHVQwxs-fQ_BaZzk2aK";
  var DEFAULT_DAILY_CAP = 10;

  var SPORT_ALIASES = {
    nba: ["nba", "basketball", "hoops"],
    nfl: ["nfl", "pro football"],
    nhl: ["nhl", "hockey", "puck"],
    mlb: ["mlb", "baseball"],
    ncaaf: ["ncaaf", "cfb", "college football", "bowl"],
    ncaab: ["ncaab", "cbb", "college basketball", "college hoops"],
    soccer: ["soccer", "epl", "premier league", "mls", "ucl", "la liga", "serie a", "bundesliga"],
    ufc: ["ufc", "mma", "fight", "fights", "fighter"]
  };

  var STAT_LABELS = {
    pts: "points", reb: "rebounds", ast: "assists", fg3m: "3-pointers", pra: "PRA",
    sog: "shots on goal", hpts: "points", hast: "assists",
    pass_yds: "passing yards", pass_tds: "passing TDs", rush_yds: "rushing yards", rec: "receptions", rec_yds: "receiving yards"
  };

  function esc(s) {
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function sanitizeBannedWords(text) {
    return String(text || "")
      .replace(/\bbankrolls?\b/gi, function (m) { return m[0] === m[0].toUpperCase() ? "Units" : "units"; })
      .replace(/\bstaking\b/gi, function (m) { return m[0] === m[0].toUpperCase() ? "Sizing" : "sizing"; })
      .replace(/\bstaked\b/gi, function (m) { return m[0] === m[0].toUpperCase() ? "Sized" : "sized"; })
      .replace(/\bstakes?\b/gi, function (m) { return m[0] === m[0].toUpperCase() ? "Units" : "units"; })
      .replace(/\bpapers?\b/gi, function (m) { return m[0] === m[0].toUpperCase() ? "Tracked" : "tracked"; });
  }

  function norm(s) {
    return String(s || "").toLowerCase().replace(/[^a-z0-9\s]/g, " ").replace(/\s+/g, " ").trim();
  }

  function fmtPrice(p) {
    var n = Number(p);
    if (!Number.isFinite(n)) return "";
    return n > 0 ? "+" + Math.round(n) : String(Math.round(n));
  }

  function fmtPct(p) {
    var n = Number(p);
    if (!Number.isFinite(n)) return "";
    return (n * 100).toFixed(1) + "%";
  }

  function fmtLine(n) {
    var v = Number(n);
    if (!Number.isFinite(v)) return "";
    var str = Math.abs(v - Math.round(v)) < 0.01 ? String(Math.round(v)) : v.toFixed(1);
    return v > 0 ? "+" + str : str;
  }

  function fmtUnits(u) {
    var n = Number(u);
    if (!Number.isFinite(n)) return "";
    return (n >= 0 ? "+" : "") + n.toFixed(2) + "u";
  }

  function detectSports(qNorm) {
    var found = [];
    Object.keys(SPORT_ALIASES).forEach(function (sp) {
      var list = SPORT_ALIASES[sp];
      for (var i = 0; i < list.length; i++) {
        var re = new RegExp("\\b" + list[i].replace(/\s+/g, "\\s+") + "\\b");
        if (re.test(qNorm)) { found.push(sp); break; }
      }
    });
    return found;
  }

  function scoreGameMatch(g, qNorm, tokens) {
    if (!g || !g.away || !g.home) return 0;
    var score = 0;
    var sides = [g.away, g.home];
    for (var i = 0; i < sides.length; i++) {
      var t = sides[i];
      var abbr = norm(t.abbr);
      var sh = norm(t.short);
      var full = norm(t.name);
      if (abbr && abbr.length >= 2 && new RegExp("\\b" + abbr + "\\b").test(qNorm)) score += 6;
      if (sh && sh.length >= 3 && qNorm.indexOf(sh) >= 0) score += 8;
      if (full && full.length >= 4 && qNorm.indexOf(full) >= 0) score += 10;
      var words = full.split(" ").filter(function (w) { return w.length >= 4; });
      for (var j = 0; j < words.length; j++) {
        if (tokens.indexOf(words[j]) >= 0) score += 4;
      }
    }
    if (g.note && norm(g.note).length >= 4 && qNorm.indexOf(norm(g.note)) >= 0) score += 5;
    return score;
  }

  function gameToEntities(g) {
    var gid = g.sport + ":" + g.event_id;
    var teams = [];
    if (g.away && g.away.abbr) teams.push({ sport: g.sport, abbr: g.away.abbr, name: g.away.name || g.away.abbr });
    if (g.home && g.home.abbr) teams.push({ sport: g.sport, abbr: g.home.abbr, name: g.home.name || g.home.abbr });
    return {
      games: [{
        game_id: gid,
        sport: g.sport,
        away_abbr: g.away && g.away.abbr || "",
        away_name: g.away && (g.away.name || g.away.abbr) || "",
        home_abbr: g.home && g.home.abbr || "",
        home_name: g.home && (g.home.name || g.home.abbr) || "",
        start_time_et: g.start_time_et || ""
      }],
      teams: teams,
      players: []
    };
  }

  function formatMatchupAnswer(g) {
    var away = g.away.name || g.away.abbr;
    var home = g.home.name || g.home.abbr;
    var awayAbbr = g.away.abbr || away;
    var homeAbbr = g.home.abbr || home;
    var lines = [
      String(g.sport || "").toUpperCase() + ": " + away + " @ " + home + (g.start_time_et ? " (" + g.start_time_et + ")" : "") + (g.note ? " — " + g.note : "") + "."
    ];
    if (g.result && Number.isFinite(Number(g.result.away_score)) && Number.isFinite(Number(g.result.home_score))) {
      lines.push("Final score: " + awayAbbr + " " + g.result.away_score + ", " + homeAbbr + " " + g.result.home_score + ".");
    }
    var markets = Array.isArray(g.markets) ? g.markets : [];
    var spread = markets.find(function (m) { return m && m.market === "spread"; });
    var total = markets.find(function (m) { return m && m.market === "total"; });
    var ml = markets.find(function (m) { return m && m.market === "moneyline"; });

    if (spread && spread.model && spread.consensus) {
      var mLine = Number(spread.model.line);
      var bLine = Number(spread.consensus.line);
      if (Number.isFinite(mLine) && Number.isFinite(bLine)) {
        var diff = mLine - bLine;
        var leanSide = diff < 0 ? homeAbbr : (diff > 0 ? awayAbbr : "no spread edge");
        var bestS = (spread.best || []).find(function (b) { return b.side === leanSide; }) || (spread.best || [])[0];
        lines.push(
          "Spread: Books " + homeAbbr + " " + fmtLine(bLine) + " vs Russdex " + homeAbbr + " " + fmtLine(mLine) +
          " (" + Math.abs(diff).toFixed(1) + " pt gap" + (leanSide !== "no spread edge" ? " toward " + leanSide : "") +
          (bestS ? "; best " + bestS.side + " " + fmtLine(bestS.line) + " " + fmtPrice(bestS.price) + " at " + (bestS.book_display || bestS.book) : "") + ")."
        );
      }
    }
    if (ml && ml.model && ml.consensus) {
      var pa = Number(ml.model.prob_a), pb = Number(ml.model.prob_b);
      var fa = Number(ml.consensus.fair_prob_a), fb = Number(ml.consensus.fair_prob_b);
      if (Number.isFinite(pa) && Number.isFinite(pb)) {
        var fav = pa >= pb ? awayAbbr + " " + fmtPct(pa) : homeAbbr + " " + fmtPct(pb);
        var edgeStr = "";
        if (Number.isFinite(fa) && Number.isFinite(fb)) {
          var ea = pa - fa, eb = pb - fb;
          if (Math.max(ea, eb) >= 0.015) {
            edgeStr = "; biggest ML edge on " + (ea >= eb ? awayAbbr + " (+" + (ea * 100).toFixed(1) + "%)" : homeAbbr + " (+" + (eb * 100).toFixed(1) + "%)");
          }
        }
        lines.push("Win chance: Russdex favors " + fav + " (" + awayAbbr + " " + fmtPct(pa) + " / " + homeAbbr + " " + fmtPct(pb) + edgeStr + ").");
      }
    }
    if (total && total.model && total.consensus) {
      var mt = Number(total.model.line), bt = Number(total.consensus.line);
      if (Number.isFinite(mt) && Number.isFinite(bt)) {
        var leanT = mt > bt + 0.3 ? "Over" : (mt < bt - 0.3 ? "Under" : "near market");
        lines.push("Total: Books " + bt + " vs Russdex " + mt.toFixed(1) + " (" + leanT + ").");
      }
    }
    return { answer: sanitizeBannedWords(lines.join("\n")), entities: gameToEntities(g), intent: "matchup" };
  }

  function findMatchingPlayers(propsData, qNorm, tokens) {
    var games = (propsData && propsData.games) || {};
    var info = (propsData && propsData.game_info) || {};
    var hits = [];
    Object.keys(games).forEach(function (gid) {
      var sport = gid.split(":")[0];
      var gInf = info[gid] || {}; var matchup = gInf.matchup || (gInf.away && gInf.home ? gInf.away + " @ " + gInf.home : gid);
      var players = games[gid] || {};
      Object.keys(players).forEach(function (name) {
        var n = norm(name);
        if (!n) return;
        var score = 0;
        if (qNorm.indexOf(n) >= 0) score += 20;
        else {
          var parts = n.split(" ").filter(function (w) { return w.length >= 3; });
          var matched = parts.filter(function (w) { return tokens.indexOf(w) >= 0; });
          if (matched.length >= 2) score += 14;
          else if (matched.length === 1 && matched[0].length >= 5) score += 7;
        }
        if (score > 0) {
          hits.push({ score: score, sport: sport, game_id: gid, matchup: matchup, player: name, team: players[name].team || "", stats: players[name].stats || {} });
        }
      });
    });
    hits.sort(function (a, b) { return b.score - a.score; });
    return hits;
  }

  function formatPlayerPropAnswer(hit) {
    var lines = [hit.player + " (" + hit.sport.toUpperCase() + " " + hit.team + ", " + hit.matchup + "):"];
    var statKeys = Object.keys(hit.stats || {});
    if (!statKeys.length) {
      lines.push("No posted prop lines in today's Russdex snapshot.");
    } else {
      statKeys.forEach(function (sk) {
        var st = hit.stats[sk];
        if (!st) return;
        var label = STAT_LABELS[sk] || sk;
        var books = Array.isArray(st.books) ? st.books : [];
        var bestOver = books.reduce(function (a, b) { return (!a || Number(b.over) > Number(a.over)) ? b : a; }, null);
        var bestUnder = books.reduce(function (a, b) { return (!a || Number(b.under) > Number(a.under)) ? b : a; }, null);
        var pOver = Number(st.p_over);
        var lean = Number.isFinite(pOver) ? (pOver >= 0.5 ? "Over " + fmtPct(pOver) : "Under " + fmtPct(1 - pOver)) : "";
        var bestBook = Number.isFinite(pOver) && pOver < 0.5
          ? (bestUnder ? "best Under " + fmtPrice(bestUnder.under) + " (" + bestUnder.book + ")" : "")
          : (bestOver ? "best Over " + fmtPrice(bestOver.over) + " (" + bestOver.book + ")" : "");
        lines.push(
          "• " + label + " " + st.line + ": Russdex proj " + Number(st.proj).toFixed(2) +
          (lean ? " (" + lean + ")" : "") +
          (bestBook ? " — " + bestBook : "")
        );
      });
    }
    return {
      answer: sanitizeBannedWords(lines.join("\n")),
      entities: {
        games: [],
        teams: hit.team ? [{ sport: hit.sport, abbr: hit.team, name: hit.team }] : [],
        players: [{ sport: hit.sport, team: hit.team, name: hit.player }]
      },
      intent: "player_prop"
    };
  }

  function formatTopPropsAnswer(propsData, sports) {
    var top = (propsData && propsData.top) || {};
    var info = (propsData && propsData.game_info) || {};
    var items = [];
    Object.keys(top).forEach(function (gid) {
      var sp = gid.split(":")[0];
      if (sports.length && sports.indexOf(sp) < 0) return;
      (top[gid] || []).forEach(function (p) {
        items.push(Object.assign({}, p, { game_id: gid, sport: sp, matchup: (info[gid] && info[gid].matchup) || (info[gid] && info[gid].away && info[gid].home ? info[gid].away + " @ " + info[gid].home : gid) }));
      });
    });
    items.sort(function (a, b) {
      return (Number(b.official ? 1 : 0) - Number(a.official ? 1 : 0)) || ((Number(b.gap) || 0) - (Number(a.gap) || 0));
    });
    if (!items.length) {
      return {
        answer: sanitizeBannedWords("No top player props are listed for " + (sports.length ? sports.join("/").toUpperCase() : "today") + " in the current Russdex snapshot."),
        entities: { games: [], teams: [], players: [] },
        intent: "top_props"
      };
    }
    var pick = items.slice(0, 5);
    var lines = ["Top Russdex props" + (sports.length ? " (" + sports.join("/").toUpperCase() + ")" : "") + " today:"];
    var players = [];
    var seenP = {};
    pick.forEach(function (p) {
      var tag = p.official ? "Official" : "Watchlist";
      lines.push(
        "• " + p.player + " (" + p.team + ", " + p.matchup + "): " + p.side + " " + p.line + " " + (STAT_LABELS[p.stat] || p.stat) +
        " " + fmtPrice(p.price) + " (" + p.book + ") — Russdex " + fmtPct(p.ours) + " vs market " + fmtPct(p.market) + " (+" + (Number(p.gap) * 100).toFixed(1) + "% edge, " + tag + ")"
      );
      var pk = p.sport + ":" + p.player;
      if (!seenP[pk]) {
        seenP[pk] = 1;
        players.push({ sport: p.sport, team: p.team, name: p.player });
      }
    });
    return {
      answer: sanitizeBannedWords(lines.join("\n")),
      entities: { games: [], teams: [], players: players },
      intent: "top_props"
    };
  }

  function formatTopPlaysAnswer(dashboard, propsData, sports) {
    var slate = (dashboard && Array.isArray(dashboard.slate)) ? dashboard.slate : [];
    var edges = [];
    slate.forEach(function (g) {
      if (sports.length && sports.indexOf(g.sport) < 0) return;
      var markets = Array.isArray(g.markets) ? g.markets : [];
      var ml = markets.find(function (m) { return m && m.market === "moneyline"; });
      if (ml && ml.model && ml.consensus) {
        var ea = Number(ml.model.prob_a) - Number(ml.consensus.fair_prob_a);
        var eb = Number(ml.model.prob_b) - Number(ml.consensus.fair_prob_b);
        var bestEdge = Math.max(ea || 0, eb || 0);
        if (Number.isFinite(bestEdge) && bestEdge >= 0.02) {
          var side = ea >= eb ? g.away.abbr : g.home.abbr;
          var prob = ea >= eb ? ml.model.prob_a : ml.model.prob_b;
          var bestPrice = (ml.best || []).find(function (b) { return b.side === side; });
          edges.push({ g: g, edge: bestEdge, side: side, prob: prob, best: bestPrice });
        }
      }
    });
    edges.sort(function (a, b) { return b.edge - a.edge; });
    var topGames = edges.slice(0, 4);
    var propRes = formatTopPropsAnswer(propsData, sports);
    if (!topGames.length) return propRes;

    var lines = ["Strongest Russdex edges" + (sports.length ? " (" + sports.join("/").toUpperCase() + ")" : "") + " on today's board:"];
    var entGames = [];
    var entTeams = [];
    var seenT = {};
    topGames.forEach(function (x) {
      var g = x.g;
      lines.push(
        "• " + g.sport.toUpperCase() + " " + g.away.abbr + " @ " + g.home.abbr + ": Russdex leans " + x.side + " ML (" +
        fmtPct(x.prob) + ", +" + (x.edge * 100).toFixed(1) + "% vs market" +
        (x.best ? ", best " + fmtPrice(x.best.price) + " " + (x.best.book_display || x.best.book) : "") + ")"
      );
      entGames.push({ game_id: g.sport + ":" + g.event_id, sport: g.sport, away_abbr: g.away.abbr, away_name: g.away.name || g.away.abbr, home_abbr: g.home.abbr, home_name: g.home.name || g.home.abbr, start_time_et: g.start_time_et || "" });
      [g.away, g.home].forEach(function (t) {
        var tk = g.sport + ":" + t.abbr;
        if (!seenT[tk]) { seenT[tk] = 1; entTeams.push({ sport: g.sport, abbr: t.abbr, name: t.name || t.abbr }); }
      });
    });
    if (propRes.entities.players.length) {
      lines.push("Top prop highlight: " + propRes.answer.split("\n")[1]);
    }
    return {
      answer: sanitizeBannedWords(lines.join("\n")),
      entities: { games: entGames, teams: entTeams.slice(0, 4), players: propRes.entities.players.slice(0, 2) },
      intent: "top_plays"
    };
  }

  function formatRecordAnswer(dashboard, propResults, sports, qNorm) {
    var perfSports = (dashboard && dashboard.performance && dashboard.performance.sports) || {};
    var wantPropsOnly = /\b(prop|props)\b/.test(qNorm) && !/\b(spread|total|moneyline|game|games|sport|sports|all|overall)\b/.test(qNorm);
    var lines = [];

    if (!wantPropsOnly) {
      var spKeys = Object.keys(perfSports).filter(function (sp) { return !sports.length || sports.indexOf(sp) >= 0; });
      spKeys.forEach(function (sp) {
        var rawRow = perfSports[sp] || {};
        var row = rawRow.last || rawRow.first || rawRow;
        var bits = [];
        ["winner", "moneyline", "spread", "total", "overall"].forEach(function (mk) {
          var m = row[mk];
          if (m && (Number(m.w) || Number(m.l))) {
            bits.push(mk + " " + m.w + "-" + m.l + (m.p ? "-" + m.p : "") + (Number.isFinite(Number(m.units)) ? " (" + fmtUnits(m.units) + ")" : ""));
          }
        });
        if (bits.length) lines.push("• " + sp.toUpperCase() + ": " + bits.join(", "));
      });
    }

    if (propResults && propResults.record && (Number(propResults.record.w) || Number(propResults.record.l))) {
      var r = propResults.record;
      var by = Object.keys(r.by_sport || {})
        .filter(function (sp) { return !sports.length || sports.indexOf(sp) >= 0; })
        .map(function (sp) { var v = r.by_sport[sp]; return sp.toUpperCase() + " " + v.w + "-" + v.l + " (" + fmtUnits(v.units) + ")"; })
        .join(", ");
      if (!sports.length) {
        lines.push("• Props overall (since " + String(r.since || "").slice(0, 10) + "): " + r.w + "-" + r.l + " (" + fmtUnits(r.units) + ")" + (by ? " — " + by : ""));
      } else if (by) {
        lines.push("• Props: " + by);
      }
    }
    if (propResults && propResults.official_record) {
      var off = Object.keys(propResults.official_record)
        .filter(function (sp) { return !sports.length || sports.indexOf(sp) >= 0; })
        .map(function (sp) { var v = propResults.official_record[sp]; return sp.toUpperCase() + " " + v.w + "-" + v.l + " (" + fmtUnits(v.units) + ")"; })
        .join(", ");
      if (off) lines.push("• Official prop plays: " + off);
    }

    if (!lines.length) {
      return {
        answer: sanitizeBannedWords("Today's Russdex snapshot does not have a graded record for " + (sports.length ? sports.join("/").toUpperCase() : "that market") + "."),
        entities: { games: [], teams: [], players: [] },
        intent: "record"
      };
    }
    return {
      answer: sanitizeBannedWords("Russdex graded record" + (sports.length ? " (" + sports.join("/").toUpperCase() + ")" : "") + ":\n" + lines.join("\n")),
      entities: { games: [], teams: [], players: [] },
      intent: "record"
    };
  }

  function answerLocally(question, data) {
    var qNorm = norm(question);
    var tokens = qNorm.split(" ").filter(function (w) { return w.length >= 2; });
    var sports = detectSports(qNorm);
    var dash = (data && data.dashboard) || {};
    var propsData = (data && data.props) || {};
    var propResults = (data && data.propResults) || {};
    var slate = Array.isArray(dash.slate) ? dash.slate : [];
    var recent = Array.isArray(dash.recent) ? dash.recent : [];

    var wantRecord = /\b(record|win|wins|loss|losses|roi|units|accuracy|doing|performing|performance|grade|graded|history|track)\b/.test(qNorm);
    var wantProps = /\b(prop|props|player|points|pts|rebound|rebounds|reb|assist|assists|ast|shots|sog|threes|3s|pra|yards)\b/.test(qNorm);
    var wantPlays = /\b(play|plays|best|top|pick|picks|edge|value|tonight|today|strong|strongest|lean|leans)\b/.test(qNorm);

    // 1. Direct player prop lookup
    var playerHits = findMatchingPlayers(propsData, qNorm, tokens);
    if (playerHits.length && playerHits[0].score >= 10) {
      return formatPlayerPropAnswer(playerHits[0]);
    }

    // 2. Direct team / matchup lookup on today's slate
    var slateMatches = slate
      .map(function (g) { return { g: g, score: scoreGameMatch(g, qNorm, tokens) }; })
      .filter(function (x) { return x.score > 0; })
      .sort(function (a, b) { return b.score - a.score; });

    if (slateMatches.length) {
      return formatMatchupAnswer(slateMatches[0].g);
    }

    // 3. Player lookup with single-token match (e.g. last name only)
    if (playerHits.length) {
      return formatPlayerPropAnswer(playerHits[0]);
    }

    // 4. Record by sport or market
    if (wantRecord) {
      return formatRecordAnswer(dash, propResults, sports, qNorm);
    }

    // 5. Top props tonight
    if (wantProps) {
      return formatTopPropsAnswer(propsData, sports);
    }

    // 6. Top plays / strongest edges tonight
    if (wantPlays) {
      return formatTopPlaysAnswer(dash, propsData, sports);
    }

    // 7. Recent finals for a named team
    var recentMatches = recent
      .map(function (g) { return { g: g, score: scoreGameMatch(g, qNorm, tokens) }; })
      .filter(function (x) { return x.score > 0; })
      .sort(function (a, b) { return b.score - a.score; });
    if (recentMatches.length) {
      return formatMatchupAnswer(recentMatches[0].g);
    }

    // 8. Sport-only question -> show top plays for that sport
    if (sports.length) {
      return formatTopPlaysAnswer(dash, propsData, sports);
    }

    // 9. Not covered by today's Russdex data
    return {
      answer: sanitizeBannedWords("Today's Russdex data doesn't cover that question. Try asking about a team or game on today's slate, top props or plays tonight, a player's prop, or Russdex's record by sport."),
      entities: { games: [], teams: [], players: [] },
      intent: "out_of_scope"
    };
  }

  // ---------- UI State & Controller ----------
  var state = {
    open: false,
    busy: false,
    messages: [],
    quota: null,
    input: ""
  };

  function host() { return global.RussdexAskHost || {}; }

  function edgeUrl() {
    if (typeof global.RussdexAskEndpoint === "string" && global.RussdexAskEndpoint) {
      return global.RussdexAskEndpoint;
    }
    return SUPABASE_URL + "/functions/v1/ask-russdex";
  }

  function suggestedChips() {
    var h = host();
    var data = h.getData ? h.getData() : {};
    var chips = [];
    var slate = (data.dashboard && Array.isArray(data.dashboard.slate)) ? data.dashboard.slate : [];
    var propsTop = (data.props && data.props.top) || {};

    if (slate.length) {
      var featured = slate.find(function (g) { return g.sport === "ncaaf" || g.sport === "nba" || g.sport === "nhl"; }) || slate[0];
      if (featured && featured.away && featured.home) {
        chips.push(featured.away.abbr + " vs " + featured.home.abbr + " matchup");
      }
    }
    chips.push("Top props tonight");
    chips.push("Russdex record by sport");

    var firstProp = null;
    Object.keys(propsTop).some(function (gid) {
      var arr = propsTop[gid];
      if (Array.isArray(arr) && arr.length) { firstProp = arr[0]; return true; }
      return false;
    });
    if (firstProp && firstProp.player) {
      chips.push(firstProp.player + " props");
    } else {
      chips.push("Best plays tonight");
    }
    return chips.slice(0, 4);
  }

  function fallbackNote(reason, signedIn, quota) {
    if (!signedIn) return "Quick answers from today's Russdex data · Sign in for " + DEFAULT_DAILY_CAP + " AI answers/day";
    if (reason === "cap_reached") {
      var lim = (quota && (quota.daily_limit || quota.limit)) || DEFAULT_DAILY_CAP;
      return "Daily AI limit reached (" + lim + "/" + lim + " today ET) · Showing quick answers from Russdex data";
    }
    return "Giving quick answers from today's Russdex data";
  }

  function renderEntitiesHtml(entities) {
    if (!entities) return "";
    var h = host();
    var parts = [];
    var games = Array.isArray(entities.games) ? entities.games.slice(0, 3) : [];
    var teams = Array.isArray(entities.teams) ? entities.teams.slice(0, 4) : [];
    var players = Array.isArray(entities.players) ? entities.players.slice(0, 4) : [];

    games.forEach(function (g) {
      var lA = h.teamLogo ? h.teamLogo(g.sport, g.away_abbr) : "";
      var lH = h.teamLogo ? h.teamLogo(g.sport, g.home_abbr) : "";
      parts.push(
        '<button type="button" class="ask-entity-chip ask-entity-game" data-ask-act="open-game" data-gid="' + esc(g.game_id) + '">' +
        lA + '<span>' + esc(g.away_abbr) + ' @ ' + esc(g.home_abbr) + '</span>' + lH +
        '</button>'
      );
    });
    players.forEach(function (p) {
      var pic = h.playerPhoto ? h.playerPhoto(p.sport, p.team, p.name) : "";
      parts.push(
        '<button type="button" class="ask-entity-chip ask-entity-player" data-ask-act="open-player" data-sport="' + esc(p.sport) + '" data-team="' + esc(p.team) + '" data-name="' + esc(p.name) + '">' +
        pic + '<span>' + esc(p.name) + '</span>' +
        '</button>'
      );
    });
    teams.forEach(function (t) {
      var logo = h.teamLogo ? h.teamLogo(t.sport, t.abbr) : "";
      parts.push(
        '<button type="button" class="ask-entity-chip ask-entity-team" data-ask-act="open-team" data-sport="' + esc(t.sport) + '" data-abbr="' + esc(t.abbr) + '">' +
        logo + '<span>' + esc(t.abbr) + '</span>' +
        '</button>'
      );
    });
    if (!parts.length) return "";
    return '<div class="ask-entities">' + parts.join("") + '</div>';
  }

  function formatBodyHtml(text) {
    var clean = sanitizeBannedWords(text);
    return clean.split("\n").filter(function (line) { return line.trim().length > 0; }).map(function (line) {
      if (line.trim().indexOf("•") === 0 || line.trim().indexOf("- ") === 0) {
        return '<p class="ask-line ask-bullet">' + esc(line.trim()) + '</p>';
      }
      return '<p class="ask-line">' + esc(line) + '</p>';
    }).join("");
  }

  function quotaStatusText() {
    var h = host();
    var session = h.getSession ? h.getSession() : null;
    if (!session) return "Quick answers · Sign in for AI";
    if (state.quota && Number.isFinite(Number(state.quota.remaining))) {
      var qLim = state.quota.daily_limit || state.quota.limit || DEFAULT_DAILY_CAP;
      if (Number(state.quota.remaining) <= 0) return "AI cap reached (" + qLim + "/" + qLim + ")";
      return state.quota.remaining + " of " + qLim + " AI left today";
    }
    return DEFAULT_DAILY_CAP + " AI answers/day";
  }

  function render() {
    if (typeof document === "undefined") return;
    var overlay = document.getElementById("askOverlay");
    if (!overlay) return;
    overlay.hidden = !state.open;
    if (!state.open) return;

    var h = host();
    var session = h.getSession ? h.getSession() : null;
    var chips = suggestedChips();
    var chipsHtml = '<div class="ask-chips" role="group" aria-label="Suggested questions">' +
      chips.map(function (c) {
        return '<button type="button" class="ask-chip" data-ask-act="chip" data-q="' + esc(c) + '">' + esc(c) + '</button>';
      }).join("") + '</div>';

    var threadHtml = "";
    if (!state.messages.length) {
      threadHtml =
        '<div class="ask-empty">' +
          '<img class="ask-empty-mark" src="./russdex-mark.png" alt="" width="40" height="40">' +
          '<p class="ask-empty-title">Ask about today&rsquo;s games, props, or Russdex records</p>' +
          '<p class="ask-empty-sub">Answers stay locked to Degenerate Sports Club data — no invented stats.</p>' +
          chipsHtml +
        '</div>';
    } else {
      threadHtml = '<div class="ask-thread">' + state.messages.map(function (m) {
        if (m.role === "user") {
          return '<div class="ask-msg ask-msg-user"><div class="ask-bubble-user">' + esc(m.text) + '</div></div>';
        }
        var badge = m.mode === "ai" ? "Russdex AI" : "Quick answer";
        return (
          '<div class="ask-msg ask-msg-bot">' +
            '<div class="ask-msg-head">' +
              '<img class="ask-msg-mark" src="./russdex-mark.png" alt="" width="18" height="18">' +
              '<span class="ask-mode-badge">' + esc(badge) + '</span>' +
            '</div>' +
            '<div class="ask-bubble-bot">' +
              formatBodyHtml(m.text) +
              renderEntitiesHtml(m.entities) +
              (m.note ? '<p class="ask-quiet-note">' + esc(m.note) + '</p>' : '') +
            '</div>' +
          '</div>'
        );
      }).join("") +
      (state.busy ? '<div class="ask-msg ask-msg-bot"><div class="ask-bubble-bot ask-thinking">Checking Russdex data…</div></div>' : '') +
      '</div>' + chipsHtml;
    }

    var signInBtn = !session
      ? '<button type="button" class="ask-signin-link" data-ask-act="signin">Log in</button>'
      : '';

    overlay.innerHTML =
      '<div class="ask-panel" role="document">' +
        '<div class="ask-head">' +
          '<div class="ask-brand">' +
            '<img class="ask-head-mark" src="./russdex-mark.png" alt="" width="24" height="24">' +
            '<div>' +
              '<h2 class="ask-title">Ask Russdex</h2>' +
              '<div class="ask-quota">' + esc(quotaStatusText()) + ' ' + signInBtn + '</div>' +
            '</div>' +
          '</div>' +
          '<button type="button" class="ask-close" data-ask-act="close" aria-label="Close Ask Russdex">✕</button>' +
        '</div>' +
        '<div class="ask-body" id="askBody">' + threadHtml + '</div>' +
        '<form class="ask-form" id="askForm">' +
          '<input id="askInput" class="ask-input" type="text" maxlength="300" autocomplete="off" placeholder="Ask about a game, player prop, or record…" value="' + esc(state.input) + '" aria-label="Ask Russdex a question">' +
          '<button type="submit" class="ask-send"' + (state.busy ? ' disabled' : '') + '>Ask</button>' +
        '</form>' +
      '</div>';

    var bodyEl = document.getElementById("askBody");
    if (bodyEl) bodyEl.scrollTop = bodyEl.scrollHeight;
    if (h.hydrate) { try { h.hydrate(); } catch (e) {} }
  }

  async function submitQuestion(rawQuestion) {
    var q = String(rawQuestion || "").trim().replace(/\s+/g, " ");
    if (!q || state.busy) return null;
    state.input = "";
    state.busy = true;
    state.messages.push({ role: "user", text: q });
    render();

    var h = host();
    if (h.ensureProps) {
      try { await h.ensureProps(); } catch (e) {}
    }
    var data = h.getData ? h.getData() : {};
    var session = h.getSession ? h.getSession() : null;
    var accessToken = session && session.access_token ? session.access_token : "";

    // Signed-out users get instant client-side quick answers (0 AI cap).
    if (!accessToken || typeof global.fetch !== "function") {
      var localSignedOut = answerLocally(q, data);
      var msgOut = {
        role: "bot",
        mode: "fallback",
        text: sanitizeBannedWords(localSignedOut.answer),
        entities: localSignedOut.entities,
        note: fallbackNote("signed_out", false, null)
      };
      state.busy = false;
      state.messages.push(msgOut);
      render();
      return msgOut;
    }

    // Signed-in users call the Supabase Edge Function (Gemini free tier + server-side daily cap).
    try {
      var res = await global.fetch(edgeUrl(), {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "Authorization": "Bearer " + accessToken,
          "apikey": SUPABASE_PUBLISHABLE_KEY
        },
        body: JSON.stringify({ question: q })
      });
      var payload = await res.json().catch(function () { return null; });
      if (payload && payload.quota) state.quota = payload.quota;

      if (res.ok && payload && payload.ok && payload.answer) {
        var aiMsg = {
          role: "bot",
          mode: "ai",
          model: payload.model || "",
          text: sanitizeBannedWords(payload.answer),
          entities: payload.entities || { games: [], teams: [], players: [] },
          note: ""
        };
        state.busy = false;
        state.messages.push(aiMsg);
        render();
        return aiMsg;
      }

      var reason = (payload && payload.reason) || "upstream_error";
      var localFb = answerLocally(q, data);
      var fbMsg = {
        role: "bot",
        mode: "fallback",
        reason: reason,
        text: sanitizeBannedWords(localFb.answer),
        entities: localFb.entities,
        note: fallbackNote(reason, true, payload && payload.quota)
      };
      state.busy = false;
      state.messages.push(fbMsg);
      render();
      return fbMsg;
    } catch (err) {
      var localErr = answerLocally(q, data);
      var errMsg = {
        role: "bot",
        mode: "fallback",
        reason: "network_error",
        text: sanitizeBannedWords(localErr.answer),
        entities: localErr.entities,
        note: fallbackNote("network_error", true, state.quota)
      };
      state.busy = false;
      state.messages.push(errMsg);
      render();
      return errMsg;
    }
  }

  function open() {
    state.open = true;
    var h = host();
    if (h.ensureProps) { try { h.ensureProps(); } catch (e) {} }
    render();
    if (typeof document !== "undefined") {
      var inp = document.getElementById("askInput");
      if (inp && inp.focus) { try { inp.focus(); } catch (e) {} }
    }
  }

  function close() {
    state.open = false;
    render();
  }

  function bindDom() {
    if (typeof document === "undefined") return;
    document.addEventListener("click", function (e) {
      var t = e.target;
      if (t && t.id === "askOverlay") { close(); return; }
      var btn = t && t.closest ? t.closest("[data-ask-act]") : null;
      if (!btn) return;
      var act = btn.getAttribute("data-ask-act");
      var h = host();
      if (act === "close") close();
      else if (act === "chip") submitQuestion(btn.getAttribute("data-q") || "");
      else if (act === "signin") { close(); if (h.signIn) h.signIn(); }
      else if (act === "open-game") { close(); if (h.openGame) h.openGame(btn.getAttribute("data-gid")); }
      else if (act === "open-team") { close(); if (h.openTeam) h.openTeam(btn.getAttribute("data-sport"), btn.getAttribute("data-abbr")); }
      else if (act === "open-player") { close(); if (h.openPlayer) h.openPlayer(btn.getAttribute("data-sport"), btn.getAttribute("data-team"), btn.getAttribute("data-name")); }
    });
    document.addEventListener("submit", function (e) {
      if (e.target && e.target.id === "askForm") {
        e.preventDefault();
        var inp = document.getElementById("askInput");
        submitQuestion(inp ? inp.value : "");
      }
    });
    document.addEventListener("input", function (e) {
      if (e.target && e.target.id === "askInput") state.input = e.target.value;
    });
    document.addEventListener("keydown", function (e) {
      if (e.key === "Escape" && state.open) close();
    });
  }

  bindDom();

  var api = {
    open: open,
    close: close,
    ask: submitQuestion,
    answerLocally: answerLocally,
    sanitizeBannedWords: sanitizeBannedWords,
    getState: function () { return state; },
    reset: function () { state.messages = []; state.quota = null; state.busy = false; state.input = ""; render(); },
    onAuthChange: function () { state.quota = null; if (state.open) render(); }
  };

  global.RussdexAsk = api;
  if (typeof module !== "undefined" && module.exports) {
    module.exports = api;
  }
})(typeof window !== "undefined" ? window : globalThis);
