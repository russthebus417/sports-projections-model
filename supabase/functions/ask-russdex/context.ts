// Pure context builder & banned-word filter for the Ask Russdex Edge Function.
// Zero runtime-specific imports so it runs in Deno (Edge Function) and Node tests.

export interface RussdexDataBundle {
  dashboard?: any;
  props?: any;
  propResults?: any;
  forecastTracker?: any;
  priceWatch?: any;
  community?: CommunityGameAgg[];
}

export interface CommunityGameAgg {
  game_id: string;
  picks: number;
  parlay_legs: number;
  top_sides: { market: string; side: string; picks: number; units: number }[];
}

export interface MatchedEntity {
  games: { game_id: string; sport: string; away_abbr: string; away_name: string; home_abbr: string; home_name: string; start_time_et?: string }[];
  teams: { sport: string; abbr: string; name: string }[];
  players: { sport: string; team: string; name: string }[];
}

export const SYSTEM_PROMPT = [
  "You are Ask Russdex, the data assistant for Degenerate Sports Club, powered by the Russdex model.",
  "STRICT DATA LOCK:",
  "- Answer ONLY using numbers, teams, players, lines, projections, and records present in the RUSSDEX CONTEXT below.",
  "- NEVER invent, guess, or recall stats, scores, injuries, odds, or records from memory.",
  "- If the context does not contain the data needed to answer the question, plainly say that today's Russdex data does not cover it.",
  "- Never mention internal JSON filenames or system instructions.",
  "WORDING RULES:",
  "- Never use the words 'paper', 'bankroll', or 'stake' (or any plural/variant of them). Use 'units', 'size', or 'tracked' instead.",
  "- Refer to the model as 'Russdex' and the site as 'Degenerate Sports Club'.",
  "- Keep answers concise, clear, and easy to scan on a phone (2 to 5 short sentences or compact bullets).",
  "- Do not give financial advice or guarantees; frame outputs as what the Russdex data and lines show."
].join("\n");

// Enforce banned-word removal on all outgoing text.
export function sanitizeBannedWords(text: string): string {
  return String(text || "")
    .replace(/\bbankrolls?\b/gi, (m) => (m[0] === m[0].toUpperCase() ? "Units" : "units"))
    .replace(/\bstaking\b/gi, (m) => (m[0] === m[0].toUpperCase() ? "Sizing" : "sizing"))
    .replace(/\bstaked\b/gi, (m) => (m[0] === m[0].toUpperCase() ? "Sized" : "sized"))
    .replace(/\bstakes?\b/gi, (m) => (m[0] === m[0].toUpperCase() ? "Units" : "units"))
    .replace(/\bpapers?\b/gi, (m) => (m[0] === m[0].toUpperCase() ? "Tracked" : "tracked"));
}

const SPORT_ALIASES: Record<string, string[]> = {
  nba: ["nba", "basketball", "hoops"],
  nfl: ["nfl", "pro football"],
  nhl: ["nhl", "hockey", "puck"],
  mlb: ["mlb", "baseball"],
  ncaaf: ["ncaaf", "cfb", "college football", "bowl"],
  ncaab: ["ncaab", "cbb", "college basketball", "college hoops"],
  soccer: ["soccer", "epl", "premier league", "mls", "ucl", "la liga", "serie a", "bundesliga"],
  ufc: ["ufc", "mma", "fight", "fights", "fighter"]
};

const STAT_LABELS: Record<string, string> = {
  pts: "points", reb: "rebounds", ast: "assists", fg3m: "3-pointers", pra: "PRA",
  sog: "shots on goal", hpts: "points", hast: "assists",
  pass_yds: "passing yards", pass_tds: "passing TDs", rush_yds: "rushing yards", rec: "receptions", rec_yds: "receiving yards"
};

function norm(s: unknown): string {
  return String(s || "").toLowerCase().replace(/[^a-z0-9\s]/g, " ").replace(/\s+/g, " ").trim();
}

function fmtPrice(p: unknown): string {
  const n = Number(p);
  if (!Number.isFinite(n)) return "";
  return n > 0 ? `+${Math.round(n)}` : String(Math.round(n));
}

function fmtPct(p: unknown): string {
  const n = Number(p);
  if (!Number.isFinite(n)) return "";
  return `${(n * 100).toFixed(1)}%`;
}

function fmtLine(n: unknown): string {
  const v = Number(n);
  if (!Number.isFinite(v)) return "";
  return v > 0 ? `+${v}` : String(v);
}

function detectSports(qNorm: string): string[] {
  const found: string[] = [];
  for (const [sport, words] of Object.entries(SPORT_ALIASES)) {
    if (words.some((w) => new RegExp(`\\b${w.replace(/\s+/g, "\\s+")}\\b`).test(qNorm))) {
      found.push(sport);
    }
  }
  return found;
}

function matchGameScore(g: any, qNorm: string, tokens: string[]): number {
  if (!g || !g.away || !g.home) return 0;
  let score = 0;
  for (const side of [g.away, g.home]) {
    const abbr = norm(side.abbr);
    const shortName = norm(side.short);
    const fullName = norm(side.name);
    if (abbr && abbr.length >= 2 && new RegExp(`\\b${abbr}\\b`).test(qNorm)) score += 6;
    if (shortName && shortName.length >= 3 && qNorm.includes(shortName)) score += 8;
    if (fullName && fullName.length >= 4 && qNorm.includes(fullName)) score += 10;
    const words = fullName.split(" ").filter((w) => w.length >= 4);
    for (const w of words) {
      if (tokens.includes(w)) score += 4;
    }
  }
  if (g.note && norm(g.note).length >= 4 && qNorm.includes(norm(g.note))) score += 5;
  return score;
}

function summarizeGame(g: any): string {
  const away = g.away?.abbr || g.away?.name || "AWAY";
  const home = g.home?.abbr || g.home?.name || "HOME";
  const parts: string[] = [
    `[${String(g.sport || "").toUpperCase()}] ${g.away?.name || away} (${away}) @ ${g.home?.name || home} (${home})`
  ];
  if (g.start_time_et) parts.push(`Start: ${g.start_time_et}`);
  if (g.note) parts.push(`Note: ${g.note}`);
  if (g.result && Number.isFinite(Number(g.result.away_score)) && Number.isFinite(Number(g.result.home_score))) {
    parts.push(`Final: ${away} ${g.result.away_score} - ${home} ${g.result.home_score}`);
  }
  const markets = Array.isArray(g.markets) ? g.markets : [];
  for (const m of markets) {
    if (!m || !["spread", "total", "moneyline"].includes(m.market)) continue;
    const cons = m.consensus || {};
    const mod = m.model || {};
    const best = Array.isArray(m.best) ? m.best : [];
    if (m.market === "spread") {
      const bLine = Number.isFinite(Number(cons.line)) ? `${home} ${fmtLine(cons.line)}` : "n/a";
      const rLine = Number.isFinite(Number(mod.line)) ? `${home} ${fmtLine(Number(mod.line).toFixed(1))}` : "n/a";
      const bPrices = best.map((b: any) => `${b.side} ${fmtLine(b.line)} (${fmtPrice(b.price)} ${b.book_display || b.book || ""})`).join(", ");
      parts.push(`Spread: Books ${bLine} vs Russdex ${rLine}${bPrices ? ` | Best: ${bPrices}` : ""}`);
    } else if (m.market === "total") {
      const bLine = Number.isFinite(Number(cons.line)) ? String(cons.line) : "n/a";
      const rLine = Number.isFinite(Number(mod.line)) ? Number(mod.line).toFixed(1) : "n/a";
      const bPrices = best.map((b: any) => `${b.side} ${b.line} (${fmtPrice(b.price)} ${b.book_display || b.book || ""})`).join(", ");
      parts.push(`Total: Books ${bLine} vs Russdex ${rLine}${bPrices ? ` | Best: ${bPrices}` : ""}`);
    } else if (m.market === "moneyline") {
      const pa = Number.isFinite(Number(mod.prob_a)) ? fmtPct(mod.prob_a) : "";
      const pb = Number.isFinite(Number(mod.prob_b)) ? fmtPct(mod.prob_b) : "";
      const fa = Number.isFinite(Number(cons.fair_prob_a)) ? fmtPct(cons.fair_prob_a) : "";
      const fb = Number.isFinite(Number(cons.fair_prob_b)) ? fmtPct(cons.fair_prob_b) : "";
      const bPrices = best.map((b: any) => `${b.side} ${fmtPrice(b.price)} (${b.book_display || b.book || ""})`).join(", ");
      parts.push(`ML: Russdex ${away} ${pa} / ${home} ${pb} vs Market ${away} ${fa} / ${home} ${fb}${bPrices ? ` | Best: ${bPrices}` : ""}`);
    }
  }
  return parts.join(" | ");
}

function collectTopProps(propsData: any, sports: string[]): any[] {
  const top = propsData?.top || {};
  const info = propsData?.game_info || {};
  const out: any[] = [];
  for (const [gid, list] of Object.entries(top)) {
    const sport = gid.split(":")[0];
    if (sports.length && !sports.includes(sport)) continue;
    for (const item of Array.isArray(list) ? list : []) {
      out.push({ ...item, game_id: gid, sport, matchup: info[gid]?.matchup || (info[gid]?.away && info[gid]?.home ? `${info[gid].away} @ ${info[gid].home}` : gid) });
    }
  }
  out.sort((a, b) => (Number(b.official ? 1 : 0) - Number(a.official ? 1 : 0)) || (Number(b.gap) || 0) - (Number(a.gap) || 0));
  return out;
}

function matchPlayers(propsData: any, qNorm: string, tokens: string[]): any[] {
  const games = propsData?.games || {};
  const info = propsData?.game_info || {};
  const hits: { score: number; sport: string; game_id: string; matchup: string; player: string; team: string; stats: any }[] = [];
  for (const [gid, players] of Object.entries(games)) {
    const sport = gid.split(":")[0];
    const matchup = info[gid]?.matchup || (info[gid]?.away && info[gid]?.home ? `${info[gid].away} @ ${info[gid].home}` : gid);
    for (const [name, row] of Object.entries((players as Record<string, any>) || {})) {
      const n = norm(name);
      if (!n) continue;
      let score = 0;
      if (qNorm.includes(n)) score += 20;
      else {
        const parts = n.split(" ").filter((w) => w.length >= 3);
        const matched = parts.filter((w) => tokens.includes(w));
        if (matched.length >= 2) score += 14;
        else if (matched.length === 1 && matched[0].length >= 5) score += 7;
      }
      if (score > 0) {
        hits.push({ score, sport, game_id: gid, matchup, player: name, team: row?.team || "", stats: row?.stats || {} });
      }
    }
  }
  hits.sort((a, b) => b.score - a.score);
  return hits.slice(0, 6);
}

export function buildContext(question: string, bundle: RussdexDataBundle): {
  context: string;
  entities: MatchedEntity;
  matchedGameIds: string[];
} {
  const qNorm = norm(question);
  const tokens = qNorm.split(" ").filter((w) => w.length >= 2);
  const sports = detectSports(qNorm);
  const dash = bundle.dashboard || {};
  const propsData = bundle.props || {};
  const propResults = bundle.propResults || {};
  const slate = Array.isArray(dash.slate) ? dash.slate : [];
  const recent = Array.isArray(dash.recent) ? dash.recent : [];

  const wantRecord = /\b(record|win|wins|loss|losses|roi|units|accuracy|doing|performing|performance|grade|graded|history|track)\b/.test(qNorm);
  const wantProps = /\b(prop|props|player|points|pts|rebound|rebounds|reb|assist|assists|ast|shots|sog|threes|3s|pra|yards)\b/.test(qNorm);
  const wantPlays = /\b(play|plays|best|top|pick|picks|edge|value|tonight|today|strong|strongest|lean|leans)\b/.test(qNorm);

  const entities: MatchedEntity = { games: [], teams: [], players: [] };
  const seenGames = new Set<string>();
  const seenTeams = new Set<string>();
  const seenPlayers = new Set<string>();

  const addGameEntity = (g: any) => {
    const gid = `${g.sport}:${g.event_id}`;
    if (seenGames.has(gid)) return;
    seenGames.add(gid);
    entities.games.push({
      game_id: gid,
      sport: g.sport,
      away_abbr: g.away?.abbr || "",
      away_name: g.away?.name || g.away?.abbr || "",
      home_abbr: g.home?.abbr || "",
      home_name: g.home?.name || g.home?.abbr || "",
      start_time_et: g.start_time_et
    });
    for (const t of [g.away, g.home]) {
      if (!t?.abbr) continue;
      const tk = `${g.sport}:${t.abbr}`;
      if (!seenTeams.has(tk)) {
        seenTeams.add(tk);
        entities.teams.push({ sport: g.sport, abbr: t.abbr, name: t.name || t.abbr });
      }
    }
  };

  const addPlayerEntity = (sport: string, team: string, name: string) => {
    const pk = `${sport}:${name}`;
    if (seenPlayers.has(pk)) return;
    seenPlayers.add(pk);
    entities.players.push({ sport, team, name });
  };

  const sections: string[] = [];
  if (dash.meta?.generated_at_et) {
    sections.push(`SNAPSHOT: Date ${dash.meta.date || ""} | Generated ${dash.meta.generated_at_et} | Slate games: ${slate.length}`);
  }

  // 1. Matched games on today's slate (and recent finals if asked)
  const scoredSlate = slate
    .map((g: any) => ({ g, score: matchGameScore(g, qNorm, tokens) }))
    .filter((x: any) => x.score > 0)
    .sort((a: any, b: any) => b.score - a.score);

  let selectedGames = scoredSlate.slice(0, 6).map((x: any) => x.g);
  if (!selectedGames.length && sports.length) {
    selectedGames = slate.filter((g: any) => sports.includes(g.sport)).slice(0, 6);
  }
  if (!selectedGames.length && wantPlays) {
    selectedGames = slate.slice(0, 5);
  }

  if (selectedGames.length) {
    selectedGames.forEach(addGameEntity);
    sections.push("MATCHUPS:\n" + selectedGames.map((g: any) => "- " + summarizeGame(g)).join("\n"));
  }

  // If no slate match, check recent finals for a named team
  if (!scoredSlate.length) {
    const scoredRecent = recent
      .map((g: any) => ({ g, score: matchGameScore(g, qNorm, tokens) }))
      .filter((x: any) => x.score > 0)
      .sort((a: any, b: any) => b.score - a.score)
      .slice(0, 3)
      .map((x: any) => x.g);
    if (scoredRecent.length) {
      scoredRecent.forEach(addGameEntity);
      sections.push("RECENT FINALS:\n" + scoredRecent.map((g: any) => "- " + summarizeGame(g)).join("\n"));
    }
  }

  // 2. Matched players in props.json
  const playerHits = matchPlayers(propsData, qNorm, tokens);
  if (playerHits.length) {
    const lines: string[] = [];
    for (const p of playerHits) {
      addPlayerEntity(p.sport, p.team, p.player);
      const statBits: string[] = [];
      for (const [sk, st] of Object.entries((p.stats as Record<string, any>) || {})) {
        const bestOver = (st.books || []).reduce((best: any, b: any) => (!best || (Number(b.over) > Number(best.over))) ? b : best, null);
        const bestUnder = (st.books || []).reduce((best: any, b: any) => (!best || (Number(b.under) > Number(best.under))) ? b : best, null);
        const proj = Number.isFinite(Number(st.proj)) ? Number(st.proj).toFixed(2) : "n/a";
        const pOver = Number.isFinite(Number(st.p_over)) ? fmtPct(st.p_over) : "";
        statBits.push(`${STAT_LABELS[sk] || sk} line ${st.line} (Russdex proj ${proj}${pOver ? `, Over ${pOver}` : ""}${bestOver ? `, best Over ${fmtPrice(bestOver.over)} ${bestOver.book}` : ""}${bestUnder ? `, best Under ${fmtPrice(bestUnder.under)} ${bestUnder.book}` : ""})`);
      }
      lines.push(`- ${p.player} (${p.sport.toUpperCase()}, ${p.team}, ${p.matchup}): ${statBits.join("; ")}`);
    }
    sections.push("PLAYER PROPS:\n" + lines.join("\n"));
  }

  // 3. Top props tonight
  if (wantProps || wantPlays || !selectedGames.length) {
    const topProps = collectTopProps(propsData, sports).slice(0, 8);
    if (topProps.length) {
      topProps.slice(0, 5).forEach((p) => addPlayerEntity(p.sport, p.team, p.player));
      sections.push("TOP PROPS TODAY:\n" + topProps.map((p) => {
        const tag = p.official ? "Official play" : "Watchlist";
        return `- [${tag}] ${p.player} (${p.sport.toUpperCase()} ${p.team}, ${p.matchup}): ${p.side} ${p.line} ${STAT_LABELS[p.stat] || p.stat} at ${fmtPrice(p.price)} (${p.book}) | Russdex proj ${Number(p.proj).toFixed(2)}, Russdex ${fmtPct(p.ours)} vs market ${fmtPct(p.market)} (edge +${(Number(p.gap) * 100).toFixed(1)}%)`;
      }).join("\n"));
    }
  }

  // 4. Records by sport & market (dashboard.performance + prop_results + forecast_tracker + price_watch)
  if (wantRecord || wantPlays || (!scoredSlate.length && !playerHits.length)) {
    const recLines: string[] = [];
    const perfSports = dash.performance?.sports || {};
    for (const [sp, row] of Object.entries(perfSports)) {
      if (sports.length && !sports.includes(sp)) continue;
      const r: any = (row as any)?.last || (row as any)?.first || row;
      const bits: string[] = [];
      for (const mk of ["winner", "moneyline", "spread", "total", "overall"]) {
        const m = r?.[mk];
        if (m && (Number(m.w) || Number(m.l))) {
          const u = Number.isFinite(Number(m.units)) ? ` (${Number(m.units) >= 0 ? "+" : ""}${Number(m.units).toFixed(2)}u)` : "";
          bits.push(`${mk} ${m.w}-${m.l}${m.p ? "-" + m.p : ""}${u}`);
        }
      }
      if (bits.length) recLines.push(`- ${sp.toUpperCase()}: ${bits.join(", ")}`);
    }
    if (propResults.record && (Number(propResults.record.w) || Number(propResults.record.l))) {
      const r = propResults.record;
      const by = Object.entries(r.by_sport || {}).map(([sp, v]: [string, any]) => `${sp.toUpperCase()} ${v.w}-${v.l} (${Number(v.units) >= 0 ? "+" : ""}${Number(v.units).toFixed(2)}u)`).join(", ");
      recLines.push(`- Props overall (since ${String(r.since || "").slice(0, 10)}): ${r.w}-${r.l} (${Number(r.units) >= 0 ? "+" : ""}${Number(r.units).toFixed(2)}u)${by ? " | " + by : ""}`);
    }
    if (propResults.official_record) {
      const off = Object.entries(propResults.official_record).map(([sp, v]: [string, any]) => `${sp.toUpperCase()} ${v.w}-${v.l} (${Number(v.units) >= 0 ? "+" : ""}${Number(v.units).toFixed(2)}u)`).join(", ");
      if (off) recLines.push(`- Official prop plays: ${off}`);
    }
    if (recLines.length) sections.push("RUSSDEX RECORDS:\n" + recLines.join("\n"));
  }

  // 5. Price watch latest plays if present
  const pwLatest = Array.isArray(dash.price_watch?.latest) ? dash.price_watch.latest : [];
  if ((wantPlays || wantRecord) && pwLatest.length) {
    const filtered = sports.length ? pwLatest.filter((x: any) => sports.includes(x.sport)) : pwLatest;
    if (filtered.length) {
      sections.push("PRICE WATCH PLAYS:\n" + filtered.slice(0, 5).map((x: any) =>
        `- ${String(x.sport || "").toUpperCase()} ${x.matchup || x.game_id}: ${x.side || x.pick || ""} ${x.line != null ? x.line : ""} (${fmtPrice(x.price)} ${x.book || ""})`
      ).join("\n"));
    }
  }

  // 6. Community pick & parlay aggregates on matched games
  if (Array.isArray(bundle.community) && bundle.community.length) {
    sections.push("COMMUNITY AGGREGATES:\n" + bundle.community.map((c) => {
      const sides = c.top_sides.map((s) => `${s.market} ${s.side}: ${s.picks} picks (${s.units.toFixed(1)}u)`).join(", ");
      return `- ${c.game_id}: ${c.picks} community picks, ${c.parlay_legs} parlay legs${sides ? " | " + sides : ""}`;
    }).join("\n"));
  }

  // Keep context safely within ~5,500 chars (~1,400 tokens)
  const rawContext = sections.join("\n\n");
  const context = rawContext.length > 5500 ? rawContext.slice(0, 5500) + "\n[truncated]" : rawContext;
  return { context, entities, matchedGameIds: [...seenGames] };
}
