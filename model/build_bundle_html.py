#!/usr/bin/env python3
"""Build self-contained HTML bundle (/workspace/sports-model/sports-model-bundle.html)
with Copy All, Download .md, and per-section Copy buttons for ChatGPT/Claude review.
"""
from __future__ import annotations

import html
import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
ET = ZoneInfo("America/New_York")
BT = chr(96)
FENCE = BT * 3

CORE_FILES = [
    # Entry points, config & reproducibility
    ("run.py", "CLI entry point (scan, slate, evaluate, dashboard, test-offline)"),
    ("config.py", "Central configuration, venues, park factors, and dynamic resolve_season()"),
    ("requirements.txt", "Exact pinned Python runtime dependencies (offline reproducible)"),
    ("scripts/run_offline_tests.sh", "Single reproducible offline test runner (zero external network calls)"),
    ("DEVELOPMENT_STATUS.md", "V2.0–V2.5 Wave 1 development status and before/after audit log"),
    # Core unified pipeline, models & simulator
    ("models/pipeline.py", "V2.5 authoritative unified prediction, capping & evaluation pipeline"),
    ("models/simulator.py", "V2.5 joint game simulator, weighted scenario mixture & uncertainty Kelly"),
    ("v23_sim_prototype.py", "Simulation compatibility & verification prototype module"),
    ("models/base.py", "Projection, GameContext, and ProjectionEngine base interfaces"),
    ("models/distributions.py", "Discrete scoring distributions, push settlement & logit market anchoring"),
    ("models/elo.py", "Walk-forward Elo / state-space rating engine (Model B)"),
    ("models/ensemble.py", "Simplex stacking ensemble, disagreement demotion & sizing haircut"),
    ("models/challengers.py", "V2.5 Wave 2 pure-NumPy ML challengers (C1/C2/C3a/C3b), nested CV & promotion gate"),
    ("models/adjustments.py", "Injury miss probabilities & rest/travel adjustments"),
    ("models/registry.py", "Sport model engine registry"),
    ("models/nfl.py", "NFL EPA/QB/injury projection engine"),
    ("models/nba.py", "NBA NetRtg/player-impact projection engine"),
    ("models/nhl.py", "NHL xG/GSAx/goalie projection engine"),
    ("models/mlb.py", "MLB 3-component pitcher/bullpen/park projection engine"),
    # Markets & sportsbook validation
    ("markets/odds.py", "American/decimal conversion & Power/Shin devigging"),
    ("markets/consensus.py", "V2.5 leave-one-book-out consensus, n_eff_books & market quarantine"),
    ("markets/discrepancy.py", "Discrepancy evaluation, drift safeguards & exact evaluated_markets export"),
    ("markets/kelly.py", "Push-aware fractional & uncertainty Kelly with 1.0%/1.5%/5.0% caps"),
    # Data infrastructure & sport feeds
    ("data/quality.py", "Timestamped data provenance, DataQuality & degraded_reasons tracking"),
    ("data/http.py", "Cached HTTP fetcher with retry/backoff"),
    ("data/types.py", "Normalized Game, TeamSide, and V2.5 MarketLine schemas"),
    ("data/books.py", "Canonical sportsbook aliases, weights & retail classification"),
    ("data/espn.py", "ESPN scoreboard, odds, injuries & persistent athlete IDs"),
    ("data/multibook_free.py", "V2.5 hardened Action Network multi-book parser with main-vs-alt & quarantine"),
    ("data/odds_api.py", "Optional The Odds API client (env var ODDS_API_KEY only, no secrets)"),
    ("data/odds_sources.py", "Multi-book odds orchestrator"),
    ("data/advanced.py", "nflverse, pbpstats, MoneyPuck & NBA archive loaders"),
    ("data/nhl.py", "NHL official API & Daily Faceoff starting goalies"),
    ("data/mlb.py", "MLB StatsAPI probable pitchers & bullpen data"),
    ("data/weather.py", "Open-Meteo stadium weather forecasts"),
    # Storage, grading, dashboard & backtesting
    ("storage/schema.sql", "Base SQLite schema"),
    ("storage/db.py", "SQLite persistence & Migrations v2/v3/v4 (immutable paper_positions & evaluated_markets)"),
    ("storage/ensemble_weights.json", "Versioned trained stacking ensemble weights"),
    ("evaluate.py", "V2.5 automated grading, exact stored prob scoring, CLV, drift & champion/challenger"),
    ("dashboard.py", "Offline single-file mobile dashboard generator (<150 KB)"),
    ("backtest/guards.py", "V2.5 strict walk-forward no-leakage guards & game-specific UTC horizons"),
    ("backtest/historical_data.py", "Multi-sport historical data & odds loaders"),
    ("backtest/metrics.py", "Brier, Log-Loss, ECE, calibration slope & cluster bootstrap CIs"),
    ("backtest/runner.py", "V2.1 walk-forward backtest runner"),
    ("backtest/runner_v22.py", "V2.2 4-sport walk-forward backtest runner"),
    ("backtest/runner_v25.py", "V2.5 Wave 2 multi-season untouched validation, challengers & proportional UK runner"),
    ("backtest/runner_v23.py", "V2.3 joint simulation & interval coverage backtest runner"),
    # Tests, offline fixtures, verification scripts & historical reports
    ("tests/fixtures/v25_offline_fixture.json", "Self-contained offline fixture for V2.5 integrity & parity tests"),
    ("tests/test_v25_wave2.py", "V2.5 Wave 2 offline regression & verification tests (Priorities 7-12)"),
    ("tests/test_v25_integrity.py", "V2.5 Wave 1 core integrity & reproducibility regression suite"),
    ("tests/test_v24_grading_dashboard.py", "V2.4 grading, CLV, drift & dashboard test suite"),
    ("tests/test_v23_integration.py", "V2.3 joint simulator integration test suite"),
    ("tests/test_v23_sim_prototype.py", "V2.3 simulator math & variance-reduction test suite"),
    ("tests/test_v22_modeling.py", "V2.2 Elo, stacking & sport-upgrade test suite"),
    ("tests/test_v21_backtest.py", "V2.1 walk-forward guards & metrics test suite"),
    ("tests/test_v2_regression.py", "V2.0 regression & migration test suite"),
    ("tests/test_markets.py", "Core odds, distributions, Kelly & discrepancy tests"),
    ("tests/test_multibook.py", "Multi-book screening, consensus & Action Network tests"),
    ("verify_spec.py", "V1 quantitative formula verification script (71 checks)"),
    ("verify_v2_spec.py", "V2 quantitative formula verification script (95 checks)"),
    ("output/backtest_v21_report.json", "V2.1 walk-forward historical backtest report"),
    ("output/backtest_v22_report.json", "V2.2 walk-forward historical backtest report"),
    ("output/backtest_v25_report.json", "V2.5 Wave 2 strictly untouched multi-season backtest & challenger report"),
    ("v25_quant_wave2_spec.md", "V2.5 Wave 2 quantitative diagnosis & pure-NumPy ML challenger spec"),
    ("v25_multiseason_data_spec.md", "V2.5 Wave 2 multi-season splits & game-start timestamp spec"),
    ("output/backtest_v23_report.json", "V2.3 joint-simulation historical backtest report"),
]

def run_cmd(args: list[str]) -> str:
    p = subprocess.run(args, cwd=ROOT, capture_output=True, text=True, check=False)
    out = p.stdout.strip()
    if p.stderr.strip() and p.returncode != 0:
        out += "\n[stderr]\n" + p.stderr.strip()
    return out

def build() -> None:
    now_str = datetime.now(ET).strftime("%a %b %d, %Y %I:%M %p ET")
    verify_out = run_cmd([sys.executable, "verify_spec.py"])
    verify_tail = "\n".join(verify_out.splitlines()[-8:])
    unit_out = run_cmd([sys.executable, "-m", "tests.test_markets"])
    multi_out = run_cmd([sys.executable, "-m", "tests.test_multibook"])
    bt_out = run_cmd([sys.executable, "backtest_nfl.py"])
    scan_25 = run_cmd([sys.executable, "run.py", "scan", "--date", "2026-12-25", "--sports", "nfl,nba", "--min-tier", "watch", "--no-store"])
    scan_26 = run_cmd([sys.executable, "run.py", "scan", "--date", "2026-12-26", "--sports", "nhl", "--min-tier", "watch", "--no-store"])

    arch_md = "\n".join([
        "# Sports Projections & Line-Discrepancy Model (v1, Phase 3 multi-book)",
        f"Generated: {now_str}",
        "",
        "## Architecture Overview",
        "- **Goal:** Professional-scale projections & line-discrepancy alerting for NFL, NBA, NHL, and MLB (Spreads, Totals/O-U, and Moneylines; no player props).",
        "- **Live Free Data Stack (no API keys required):**",
        "  - **Odds & Schedules:** Multi-book: The Odds API when ODDS_API_KEY is set (DraftKings, FanDuel, BetMGM, Caesars, BetOnline, Pinnacle; 3 credits per sport call via bookmakers=), otherwise the free Action Network public JSON (DraftKings, FanDuel, BetMGM, Caesars; live Dec 25, 2026), otherwise ESPN DraftKings. Schedules from the ESPN public scoreboard.",
        "  - **Consensus & line shopping:** per-market stale-quote screening, fair-line inversion of each book's devigged spread/total, sharp-weighted consensus (Pinnacle 3.0, BetOnline 2.0, DK/FD 1.5, BetMGM/Caesars 1.0), best retail book + line + price per side with runner-ups.",
        "  - **NFL:** nflverse 2026 play-by-play (EPA, Success Rate, WP, fumbles) & games.csv (rest days, closing lines).",
        "  - **NBA:** pbpstats 2026-27 team possessions/ORtg/DRtg/Pace + ESPN 14-day schedule for recency & B2B/3-in-4 detection.",
        "  - **NHL:** MoneyPuck 2026 teams.csv (5v5 flurry/score/venue-adjusted xG, PP/PK) + goalies.csv (GSAx/60) + official NHL Web API schedule for B2B.",
        "  - **MLB:** Official MLB Stats API (schedules, standings, probable pitchers) + 3-year Statcast Park Factors & CF azimuths.",
        "  - **Weather:** Open-Meteo hourly stadium forecasts (temp, wind speed/direction, precip, snow) for outdoor NFL & MLB venues.",
        "- **Alert CLI:**",
        f"{FENCE}bash",
        "python3 run.py scan --sports nfl,nba,nhl --min-tier watch --dedupe",
        FENCE,
    ])

    quant_md = "\n".join([
        "## Quantitative Spec Summary",
        "- **Discrete Push-Aware Scoring Distributions (models/distributions.py):**",
        "  - **NFL:** Continuity-corrected Discrete Normal reweighted at key numbers (3, 7, 6, 10, 14, etc.), leftover mass redistributed over non-key margins, mean restored via exponential tilting. Exact win/push/loss splits.",
        "  - **NBA:** Discrete Normal with zero-margin mass removed & redistributed proportionally, mean restored via exponential tilting.",
        "  - **NHL:** Negative Binomial team-goal convolution (alpha=25) + empty-net goal shift on 1-goal regulation leads + 3-on-3 OT/SO tie-break (home base 0.52 adjusted by strength, +1 goal to winner).",
        "  - **MLB:** Negative Binomial team-run convolution (alpha=4) + Manfred runner extra-innings resolution & extra-runs PMF (mean ~2.15 runs).",
        "- **Devigging & Consensus (markets/odds.py):**",
        "  - Power method primary (handles favorite-longshot bias), Multiplicative available, Shin cross-check (flags method_sensitive and demotes tier by 1 if |Power - Shin| > 1.0 pp).",
        "  - Logit-space multi-book consensus weighted by book sharpness & staleness, with outlier filtering and single-book low_consensus_quality demotion.",
        "- **Weighting & Market-Prior Anchoring:**",
        "  - Exponential recency decay (half-life: 6 NFL, 15 NBA/NHL, 25 MLB games) + Empirical Bayes shrinkage (k=250 plays NFL EPA, 1500 poss NBA, 600 min NHL 5v5, 900 shots NHL goalie GSAx, 500 PA MLB team, 300 BF MLB starter).",
        "  - Logit-space blend with prediction-time market consensus (w=0.25 NFL/NBA, 0.30 NHL/MLB, scaled by 0.6x on single-book consensus, capped at 0.50).",
        "- **Alert Tiers, Sanity Cap & Kelly Staking (markets/kelly.py, markets/discrepancy.py):**",
        "  - Tiers: Watch (>=1.5% EV & edge), Actionable (>=3.0% EV, >=2.5% edge), Strong (>=5.0% EV, >=4.0% edge) plus sport-specific point/goal/run gap minimums.",
        "  - Crossing NFL key numbers 3 or 7 promotes one tier. Single-book consensus or devig sensitivity demotes one tier.",
        "  - Sanity Cap: EV > 12% (spread/total) or > 15% (ML) is quarantined as suspect (0% stake, no blind alert).",
        "  - Sizing: Push-aware Quarter-Kelly (0.25x), capped at 1.0% per bet, 1.5% per game (correlated), and 5.0% per slate.",
    ])

    quant_defaults_text = (ROOT / "quant_defaults.json").read_text(encoding="utf-8")

    verif_md = "\n".join([
        "## Verification & 2026 NFL Walk-Forward Backtest",
        "",
        "### Formula Verification (python3 verify_spec.py — 71 checks)",
        f"{FENCE}text", verify_tail, FENCE, "",
        "### Unit Tests (python3 -m tests.test_markets)",
        f"{FENCE}text", unit_out, FENCE, "",
        "### Multi-book Unit Tests (python3 -m tests.test_multibook)",
        f"{FENCE}text", multi_out, FENCE, "",
        "### 2026 NFL Walk-Forward Backtest (python3 backtest_nfl.py, Weeks 5-15 strictly out-of-sample)",
        f"{FENCE}text", bt_out, FENCE,
    ])

    live_md = "\n".join([
        "## Live Discrepancy Scan Output (Dec 25 NFL/NBA & Dec 26 NHL)",
        "",
        "### Dec 25, 2026 — NFL & NBA",
        f"{FENCE}text", scan_25, FENCE, "",
        "### Dec 26, 2026 — NHL",
        f"{FENCE}text", scan_26, FENCE,
    ])

    sections = [
        {"id": "overview", "title": "1. Architecture & Quantitative Spec", "md": arch_md + "\n\n" + quant_md},
        {"id": "verification", "title": "2. Verification & 2026 NFL Walk-Forward Backtest", "md": verif_md},
        {"id": "live-scan", "title": "3. Live Scan Output (Dec 25 NFL/NBA & Dec 26 NHL)", "md": live_md},
        {"id": "quant-defaults", "title": "4. quant_defaults.json (Starting Priors & Thresholds)",
         "md": f"## quant_defaults.json\n{FENCE}json\n{quant_defaults_text.strip()}\n{FENCE}\n"},
    ]

    for rel, desc in CORE_FILES:
        p = ROOT / rel
        if not p.exists():
            continue
        code = p.read_text(encoding="utf-8")
        lang = "sql" if rel.endswith(".sql") else "json" if rel.endswith(".json") else "bash" if rel.endswith(".sh") else "markdown" if rel.endswith(".md") else "text" if rel.endswith(".txt") else "python"
        sec_id = "file-" + rel.replace("/", "-").replace(".", "-")
        sections.append({
            "id": sec_id,
            "title": f"{rel} — {desc}",
            "md": f"## {rel}\n_{desc}_\n\n{FENCE}{lang}\n{code.rstrip()}\n{FENCE}\n",
        })

    full_md = "\n\n---\n\n".join(s["md"].strip() for s in sections) + "\n"
    total_lines = full_md.count("\n") + 1
    size_kb = len(full_md.encode("utf-8")) / 1024.0

    toc_items = "\n".join(
        f'<li><a href="#{html.escape(s["id"])}">{html.escape(s["title"])}</a></li>'
        for s in sections
    )

    sec_blocks = []
    for idx, s in enumerate(sections):
        open_attr = " open" if idx < 3 else ""
        sec_blocks.append(
            f'<section class="card" id="{html.escape(s["id"])}">'
            f'<details{open_attr}><summary>'
            f'<span class="sec-title">{html.escape(s["title"])}</span>'
            f'<button type="button" class="btn btn-sm" onclick="event.preventDefault(); copySection({idx}, this)">Copy section</button>'
            f'</summary><pre class="code-box">{html.escape(s["md"])}</pre></details></section>'
        )

    sections_json = json.dumps([s["md"] for s in sections]).replace("</", "<\\/")
    full_md_json = json.dumps(full_md).replace("</", "<\\/")

    page_html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Sports Projections Model V2.5 — Complete Reproducible Bundle</title>
<style>
  :root {{ --bg:#0d1117; --card:#161b22; --border:#30363d; --text:#e6edf3; --muted:#8b949e; --accent:#58a6ff; --green:#2ea043; --green-hover:#3fb950; }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif; background:var(--bg); color:var(--text); line-height:1.5; padding:24px 16px 64px; }}
  .wrap {{ max-width:1080px; margin:0 auto; }}
  header {{ background:var(--card); border:1px solid var(--border); border-radius:12px; padding:20px 24px; margin-bottom:18px; }}
  h1 {{ margin:0 0 6px; font-size:1.45rem; }}
  .meta {{ color:var(--muted); font-size:0.9rem; margin-bottom:16px; }}
  .actions {{ display:flex; flex-wrap:wrap; gap:10px; align-items:center; }}
  .btn {{ appearance:none; border:1px solid var(--border); background:#21262d; color:var(--text); padding:10px 16px; border-radius:8px; font-weight:600; font-size:0.92rem; cursor:pointer; }}
  .btn:hover {{ background:#30363d; border-color:#8b949e; }}
  .btn-primary {{ background:var(--green); border-color:var(--green); color:#fff; }}
  .btn-primary:hover {{ background:var(--green-hover); border-color:var(--green-hover); }}
  .btn-sm {{ padding:5px 10px; font-size:0.8rem; margin-left:auto; }}
  .status {{ color:#7ee787; font-size:0.88rem; font-weight:600; }}
  .toc {{ background:var(--card); border:1px solid var(--border); border-radius:12px; padding:14px 20px; margin-bottom:18px; }}
  .toc h2 {{ margin:0 0 8px; font-size:1rem; color:var(--muted); }}
  .toc ul {{ margin:0; padding-left:18px; columns:2; column-gap:24px; font-size:0.88rem; }}
  .toc a {{ color:var(--accent); text-decoration:none; }}
  .toc a:hover {{ text-decoration:underline; }}
  .card {{ background:var(--card); border:1px solid var(--border); border-radius:10px; margin-bottom:12px; overflow:hidden; }}
  summary {{ display:flex; align-items:center; gap:12px; padding:12px 16px; cursor:pointer; list-style:none; font-weight:600; font-size:0.95rem; user-select:none; }}
  summary::-webkit-details-marker {{ display:none; }}
  summary::before {{ content:"\25B8"; color:var(--muted); font-size:0.85rem; }}
  details[open] summary::before {{ content:"\25BE"; }}
  .sec-title {{ flex:1; }}
  .code-box {{ margin:0; padding:14px 16px; border-top:1px solid var(--border); background:#0b0f14; color:#d0d7de; font-family:ui-monospace,SFMono-Regular,Menlo,monospace; font-size:0.8rem; line-height:1.45; overflow-x:auto; max-height:520px; white-space:pre; }}
  @media (max-width:720px) {{ .toc ul {{ columns:1; }} }}
</style>
</head>
<body>
<div class="wrap">
  <header>
    <h1>Sports Projections &amp; Line-Discrepancy Model (V2.5 Wave 1) — Complete Reproducible Bundle</h1>
    <div class="meta">Generated {html.escape(now_str)} &bull; {len(sections)} sections ({len(CORE_FILES)} core files) &bull; {total_lines:,} lines &bull; {size_kb:.1f} KB</div>
    <div class="actions">
      <button type="button" class="btn btn-primary" onclick="copyAll(this)">Copy all for ChatGPT / Claude</button>
      <button type="button" class="btn" onclick="downloadMd()">Download .md</button>
      <button type="button" class="btn" onclick="toggleAll(true)">Expand all</button>
      <button type="button" class="btn" onclick="toggleAll(false)">Collapse all</button>
      <span id="status" class="status"></span>
    </div>
  </header>
  <nav class="toc"><h2>Sections</h2><ul>{toc_items}</ul></nav>
  {"".join(sec_blocks)}
</div>
<script>
const FULL_MD = {full_md_json};
const SECTIONS = {sections_json};
async function copyText(text) {{
  if (navigator.clipboard && window.isSecureContext) {{
    try {{ await navigator.clipboard.writeText(text); return true; }} catch (e) {{}}
  }}
  const ta = document.createElement("textarea");
  ta.value = text; ta.style.position = "fixed"; ta.style.left = "-9999px";
  document.body.appendChild(ta); ta.select();
  const ok = document.execCommand("copy");
  document.body.removeChild(ta); return ok;
}}
async function copyAll(btn) {{
  const ok = await copyText(FULL_MD);
  const st = document.getElementById("status");
  if (ok) {{
    const orig = btn.textContent; btn.textContent = "Copied!";
    st.textContent = "Full Markdown bundle copied (" + FULL_MD.length.toLocaleString() + " chars).";
    setTimeout(() => {{ btn.textContent = orig; }}, 2200);
  }} else {{ st.textContent = "Copy blocked — use Download .md instead."; }}
}}
async function copySection(idx, btn) {{
  const ok = await copyText(SECTIONS[idx]);
  if (ok) {{
    const orig = btn.textContent; btn.textContent = "Copied!";
    setTimeout(() => {{ btn.textContent = orig; }}, 1800);
  }}
}}
function downloadMd() {{
  const blob = new Blob([FULL_MD], {{ type: "text/markdown;charset=utf-8" }});
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a"); a.href = url; a.download = "sports-model-v1-bundle.md";
  document.body.appendChild(a); a.click(); document.body.removeChild(a); URL.revokeObjectURL(url);
  document.getElementById("status").textContent = "Downloaded sports-model-v1-bundle.md";
}}
function toggleAll(open) {{ document.querySelectorAll("details").forEach(d => {{ d.open = open; }}); }}
</script>
</body>
</html>
"""

    out_path = ROOT / "sports-model-bundle.html"
    out_path.write_text(page_html, encoding="utf-8")
    print(f"Wrote {out_path} ({len(page_html):,} bytes, {len(sections)} sections, {total_lines} md lines)")

if __name__ == "__main__":
    build()
