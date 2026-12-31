#!/usr/bin/env python3
"""CLI entry point for the sports projections model.

  python3 run.py scan [--sports nfl,nba,nhl,mlb] [--min-tier watch|actionable|strong] [--date YYYY-MM-DD] [--days N] [--dedupe] [--json]
  python3 run.py slate [--date YYYY-MM-DD] [--sports nfl,nba,nhl,mlb] [--days N] [--no-store]
  python3 run.py audit
  python3 run.py closing
  python3 run.py clv
  python3 run.py evaluate [--sports nfl,nba,nhl,mlb] [--date YYYY-MM-DD] [--days N] [--json] [--no-store]
  python3 run.py dashboard [--date YYYY-MM-DD] [--sports nfl,nba,nhl,mlb] [--days N] [--out DIR] [--json]
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import config
import gap_reasons
import past_lines
from data import advanced, espn, mlb, nhl, odds_sources, weather
from data.books import display_book
from data.quality import DataProvenance
from data.http import FetchError
from markets import kelly
from markets.discrepancy import TIER_ORDER, find_discrepancies
from models.base import GameContext, Projection
from models.registry import get_engine
from models.pipeline import GamePipelineResult, finalize_slate, run_game_pipeline
from forecast_pilot import load_policy
from models.simulator import attach_simulation
from storage import db

ET = ZoneInfo(config.LOCAL_TZ)


def _fmt_et(dt: datetime) -> str:
    return dt.astimezone(ET).strftime("%a %b %d %I:%M %p ET")


def _ml(x) -> str:
    return "-" if x is None else (f"+{x}" if x > 0 else str(x))


def _sp(x) -> str:
    return "-" if x is None else f"{x:+g}"



def _mlb_probable_pitchers_by_matchup(day_iso: str) -> dict[tuple[str, str], list[dict]]:
    """Keep every pregame schedule entry, including doubleheaders."""
    out: dict[tuple[str, str], list[dict]] = {}
    games = mlb.games_on(day_iso)
    # Also map MLB team IDs to abbreviations via teams endpoint (cached 24h)
    from data import http
    id_to_abbr: dict[int, str] = {}
    try:
        tj = http.get(f"{mlb.BASE}/teams", params={"sportId": 1, "season": int(day_iso[:4])}, cache_seconds=86400)
        for t in tj.get("teams") or []:
            if t.get("id") and t.get("abbreviation"):
                id_to_abbr[int(t["id"])] = config.norm_mlb(t["abbreviation"])
    except Exception:
        pass
    for mg in games:
        teams = mg.get("teams") or {}
        h_blk = teams.get("home") or {}
        a_blk = teams.get("away") or {}
        h_tid = (h_blk.get("team") or {}).get("id")
        a_tid = (a_blk.get("team") or {}).get("id")
        h_ab = id_to_abbr.get(h_tid) if h_tid in id_to_abbr else config.norm_mlb((h_blk.get("team") or {}).get("abbreviation") or "")
        a_ab = id_to_abbr.get(a_tid) if a_tid in id_to_abbr else config.norm_mlb((a_blk.get("team") or {}).get("abbreviation") or "")
        if not h_ab or not a_ab:
            continue
        hp = h_blk.get("probablePitcher") or {}
        ap = a_blk.get("probablePitcher") or {}
        if (mg.get("status") or {}).get("abstractGameState") != "Preview" or not mg.get("gamePk"):
            continue
        out.setdefault((a_ab, h_ab), []).append({
            "mlb_start_utc": mg.get("gameDate"),
            "home_pitcher_id": hp.get("id"),
            "home_pitcher_name": hp.get("fullName"),
            "away_pitcher_id": ap.get("id"),
            "away_pitcher_name": ap.get("fullName"),
            "mlb_game_pk": mg.get("gamePk"),
        })
    return out


def _mlb_match_schedule(entries, kickoff):
    """Unique teams + scheduled kickoff; never attach game two to game one."""
    if not kickoff or not kickoff.tzinfo:
        return None
    matches=[]
    for x in entries:
        try:
            t=datetime.fromisoformat(x["mlb_start_utc"].replace("Z","+00:00"))
            if t.tzinfo and abs((t-kickoff).total_seconds())<=900:
                matches.append(x)
        except (KeyError,ValueError,TypeError,AttributeError):
            pass
    return matches[0] if len(matches)==1 else None



_LIVE_ELO_CACHE: dict[tuple[str, str], Any] = {}


def _get_live_elo(sport: str, as_of_day: date):
    """Build a strictly prior walk-forward EloRatingEngine (Model B) for live scans."""
    key = (sport, as_of_day.isoformat())
    if key in _LIVE_ELO_CACHE:
        return _LIVE_ELO_CACHE[key]
    from models.elo import EloRatingEngine
    elo = EloRatingEngine(sport)
    iso = as_of_day.isoformat()
    score_history = None
    try:
        if sport == "nfl":
            from data import advanced
            g = advanced.nflverse_games()
            g = g[(g["season"].isin([as_of_day.year - 1, as_of_day.year])) & (g["game_type"] == "REG") & g["home_score"].notna()].copy()
            g = g[g["gameday"].astype(str).str[:10] < iso].sort_values(["season", "week", "gameday"])
            for _, r in g.iterrows():
                elo.update(
                    config.norm_nfl(str(r["home_team"])), config.norm_nfl(str(r["away_team"])),
                    float(r["home_score"]), float(r["away_score"]),
                    neutral=str(r.get("location") or "").lower() == "neutral",
                    season=int(r["season"]),
                )
        elif sport == "nba":
            from backtest.historical_data import load_nba_historical
            sy = as_of_day.year + 1 if as_of_day.month >= 9 else as_of_day.year
            df = load_nba_historical((sy - 1, sy), neutral=True)
            df = df[df["game_date"] < iso].sort_values("game_date")
            score_history = df, sy
            for _, r in df.iterrows():
                elo.update(str(r["abbr_home"]), str(r["abbr_away"]), float(r["pts_home"]), float(r["pts_away"]), neutral=bool(r["neutral"]))
        elif sport == "nhl":
            from backtest.historical_data import load_nhl_historical
            sy = as_of_day.year + 1 if as_of_day.month >= 9 else as_of_day.year
            sched, _ = load_nhl_historical((sy,))
            sched = sched[sched["game_date"] < iso].sort_values("game_date")
            score_history = sched, sy
            for _, r in sched.iterrows():
                elo.update(str(r["home_abbr"]), str(r["away_abbr"]), float(r["home_score"]), float(r["away_score"]))
        elif sport == "mlb":
            from backtest.historical_data import load_mlb_historical
            df = load_mlb_historical((as_of_day.year,))
            df = df[df["game_date"] < iso].sort_values("game_date")
            score_history = df, as_of_day.year
            for _, r in df.iterrows():
                elo.update(str(r["home_abbr"]), str(r["away_abbr"]), float(r["home_score"]), float(r["away_score"]))
            # Independent MLB research: remove historical home park exposure from
            # the scoring EWMA before applying today's park factor once.
            try:
                from models.park_research import build_park_shadow
                elo.park_shadow, elo.park_coverage = build_park_shadow(df)
            except Exception:
                pass
    except Exception:
        pass
    if config.standalone_predictions() and score_history is not None:
        try:
            from research.standalone_team import fit_existing_scores, existing_score_frame
            frame, season = score_history
            elo.opponent_research = fit_existing_scores(sport, existing_score_frame(sport,frame,season),as_of_day)
        except Exception as exc:
            print(f"WARNING: {sport} opponent score research unavailable: {type(exc).__name__}")
    _LIVE_ELO_CACHE[key] = elo
    return elo


def _live_elo_pred(sport: str, g: Game, as_of_day: date, margin_delta: float = 0.0, shared: dict | None = None) -> tuple[dict | None, int, int]:
    """shared: a change to the total that final scores can't know about (weather, referees, a new quarterback), so Elo gets it in full too."""
    elo = _get_live_elo(sport, as_of_day)
    norm_fn = {"nfl": config.norm_nfl, "nba": config.norm_nba, "nhl": config.norm_nhl, "mlb": config.norm_mlb}[sport]
    h_ab, a_ab = norm_fn(g.home.abbr), norm_fn(g.away.abbr)
    gh = int(elo.games_played.get(h_ab, 0))
    ga = int(elo.games_played.get(a_ab, 0))
    pf = config.MLB_PARK_FACTORS.get(h_ab, (1.0, 0.0))[0] if sport == "mlb" else 1.0
    prediction = elo.predict(h_ab, a_ab, neutral=g.neutral_site, park_factor=pf, player_margin_delta=margin_delta, player_total_delta=float((shared or {}).get("delta") or 0.0))
    if config.standalone_predictions() and getattr(elo,"opponent_research",None):
        try:
            from research.standalone_team import VERSION
            opponent,counts,last = elo.opponent_research
            if min(counts.get(h_ab,0),counts.get(a_ab,0)) >= 10:
                # Pure score history benchmark. Preserve explicit versions and
                # do not mix current-player adjustments into either challenger.
                prior = elo.predict(h_ab,a_ab,neutral=g.neutral_site)
                base = {"margin":prior["proj_margin"],"total":prior["proj_total"],"win":prior["home_win_prob"]}
                candidate = opponent.predict(h_ab,a_ab,g.neutral_site)
                prediction["opponent_research"]={"version":VERSION+"_live_existing_history",
                    "last_history_date":last,"games":[counts[h_ab],counts[a_ab]],
                    "elo":base,"opponent":candidate,"blend":{k:(base[k]+candidate[k])*.5 for k in base}}
        except Exception as exc:
            print(f"WARNING: {sport} opponent forecast unavailable: {type(exc).__name__}")
    if shared and prediction.get("total_parts"):
        prediction["total_parts"]["pieces"] += [(k, float(v)) for k, v in shared.get("pieces") or [(shared["key"], shared["delta"])]]
    if sport == "mlb" and not g.neutral_site:
        try:
            from models.park_research import park_forecast
            alternative = park_forecast(elo.park_shadow, elo.park_coverage, h_ab, a_ab)
            if alternative:
                prediction["park_research"] = alternative
        except Exception:
            pass
    return prediction, gh, ga


def _persist_finalized_slate(con, game_results: list[GamePipelineResult], paper_positions: list) -> None:
    """Persist immutable predictions, evaluated_markets, discrepancies, and paper_positions AFTER capping (Priority 3)."""
    if con is None:
        return
    paper_ids = {id(p) for p in paper_positions}
    for gr in game_results:
        g, ctx, proj = gr.game, gr.ctx, gr.proj
        db.upsert_game(con, g)
        for line in g.lines:
            db.save_market_snapshot(con, g, line)
        db.save_projection(con, proj)
        db.save_context(con, g, ctx.injuries, ctx.weather, extra=ctx.extra, data_quality=proj.data_quality)
        sid = db.save_prediction_snapshot(con, g, ctx, proj, gr.alerts)
        if gr.evaluated_markets:
            db.save_evaluated_markets(con, sid, g.sport, g.event_id, gr.evaluated_markets)
        dq_status = "degraded" if proj.data_degraded else "clean"
        for a in gr.alerts:
            db.save_discrepancy(con, a)
            if id(a) in paper_ids:
                db.save_paper_position(con, sid, a, g, model_version=proj.model_name, data_quality_status=dq_status)
    con.commit()


def collect(
    sport: str,
    day: date,
    store: bool,
    con,
    *,
    fresh: bool = False,
    provider: str = "auto",
    defer_store: bool = False,
    drift_downgrade: bool = False,
    pregame_only: bool = False,
) -> dict:
    games = espn.scoreboard(sport, day.isoformat())
    standalone = config.standalone_predictions()
    if standalone:
        for g in games:
            g.lines = []
    if pregame_only:
        # Preserve the schedule/status without producing new post-start forecasts.
        if con is not None:
            for g in games:
                db.upsert_game(con, g)
        from datetime import timezone
        now_utc = datetime.now(timezone.utc)
        games = [g for g in games if g.start_utc > now_utc and
                 g.status.upper() not in {"STATUS_FINAL", "STATUS_IN_PROGRESS", "STATUS_CANCELED",
                                          "STATUS_CANCELLED", "STATUS_POSTPONED", "STATUS_SUSPENDED"}]
        if not games:
            return {"sport": sport, "date": day.isoformat(), "rows": [], "alerts": [],
                    "game_results": [], "errors": [], "odds": {"provider": "not_needed", "games": 0}}
    odds_status = ({"provider": "disabled_standalone", "games": len(games), "matched": 0}
                   if standalone else odds_sources.attach_multibook(sport, day.isoformat(), games, fresh=fresh, provider=provider))
    engine = get_engine(sport)
    try:
        league_inj = espn.league_injuries(sport)
    except FetchError as e:
        league_inj = {}
        errors = [f"league injuries: {e}"]
    else:
        errors = []
    nba_reports = {}
    if sport == "nba" and games and pregame_only:
        from data import nba_official
        try:
            nba_reports = nba_official.fetch(datetime.now(ET))
        except FetchError as e:
            errors.append(f"NBA official injury report: {e}")
        from data import nba_lineups
        nba_cards = nba_lineups.fetch(day.isoformat())
    mlb_pitchers: dict[tuple[str, str], list[dict]] = {}
    if sport == "mlb" and games:
        try:
            mlb_pitchers = _mlb_probable_pitchers_by_matchup(day.isoformat())
        except FetchError as e:
            errors.append(f"mlb probable pitchers: {e}")

    rows, alerts, game_results = [], [], []
    pilot_policy = load_policy()
    for g in games:
        ctx = GameContext()
        if league_inj:
            ctx.data_quality.record_provenance(DataProvenance(
                source="espn_league_injuries", effective_date=day.isoformat(), game_id=g.event_id,
            ))
        elif errors:
            ctx.data_quality.mark_missing("league_injuries", 0.88)
        for side in (g.away, g.home):
            if side.abbr in league_inj:
                ctx.injuries[side.abbr] = league_inj[side.abbr]
        if (not standalone and not g.lines) or len(ctx.injuries) < 2:
            try:
                s = espn.summary(sport, g.event_id)
                if not standalone and not g.lines:
                    g.lines = [espn.parse_odds(o) for o in (s.get("pickcenter") or []) if o]
                if len(ctx.injuries) < 2:
                    for k, v in espn.summary_injuries(sport, g.event_id, s).items():
                        ctx.injuries.setdefault(k, v)
            except FetchError as e:
                errors.append(f"summary {g.label}: {e}")
        if sport == "nba" and pregame_only:
            coverage = nba_official.merge_game(g, ctx.injuries, nba_reports)
            ctx.extra["nba_official_availability"] = coverage
            ctx.extra["nba_lineups"] = nba_lineups.merge_game(g, ctx.injuries, nba_cards)
            if all(v == "submitted" for v in coverage.values()):
                ctx.data_quality.record_provenance(DataProvenance(
                    source="nba_official_injury_report", effective_date=day.isoformat(), game_id=g.event_id,
                ))
            else:
                ctx.data_quality.mark_fallback("nba_official_injury_report_incomplete", 0.97)
        if sport == "mlb":
            key = (config.norm_mlb(g.away.abbr), config.norm_mlb(g.home.abbr))
            match = _mlb_match_schedule(mlb_pitchers.get(key, []), g.start_utc)
            if match:
                ctx.extra.update(match)
            else:
                ctx.data_quality.mark_fallback("mlb_schedule_match_missing", 0.88)
        if sport in config.STADIUMS and not g.neutral_site:
            try:
                ctx.weather = weather.game_weather(sport, g.home.abbr, g.start_utc, g.neutral_site)
                if ctx.weather:
                    ctx.data_quality.record_provenance(DataProvenance(
                        source="open_meteo", effective_date=day.isoformat(), game_id=g.event_id,
                    ))
            except FetchError as e:
                errors.append(f"weather {g.label}: {e}")
                ctx.data_quality.mark_missing("stadium_weather", 0.90)
        try:
            proj = engine.project(g, ctx)
        except FetchError as e:   # one feed outage must not stop the other games and sports
            print(f"WARNING: no projection for {g.label}: {e}")
            errors.append(f"projection {g.label}: {e}")
            ctx.data_quality.mark_missing(f"{sport}_ratings_unavailable", 0.5)
            proj = Projection(sport=sport, event_id=g.event_id, model_name=engine.name, data_quality=ctx.data_quality.to_dict())
        qb = ((proj.adjustments or {}).get("internal_weight_research") or {}).get("qb_elo_margin") if sport == "nfl" else None
        if sport in ("nfl", "nhl"): qb = (qb or 0.0) + (((proj.adjustments or {}).get("internal_weight_research") or {}).get("hurt_elo_margin") or 0.0)      # missing players
        elo_pred, gh, ga = _live_elo_pred(sport, g, day, qb or 0.0, (proj.adjustments or {}).get("shared_total"))
        if standalone and isinstance(elo_pred, dict) and elo_pred.get("opponent_research"):
            ctx.extra["opponent_score_research"] = elo_pred["opponent_research"]
        past = None
        try: past = past_lines.expect(sport, day.isoformat(), g.home.abbr, g.away.abbr, g.neutral_site) if pregame_only else None
        except Exception as e: print(f"WARNING: no past lines for {g.label}: {e!r}")
        shift, tell = 0.0, None
        if sport == "nba" and pregame_only and not standalone:
            try:
                from datetime import timezone
                shift, tell = gap_reasons.from_files(f"nba:{g.event_id}", g.home.abbr, g.away.abbr, datetime.now(timezone.utc))
            except Exception as e: print(f"WARNING: props not read for {g.label}: {e!r}")
        gr = run_game_pipeline(
            g, ctx, proj,
            elo_pred=elo_pred, elo_games_home=gh, elo_games_away=ga,
            drift_downgrade=drift_downgrade, pilot_policy=pilot_policy, past=past, live=pregame_only,
            use_market_anchor=not standalone,
            shift=shift, shift_note=gap_reasons.note(tell, shift, g.home.abbr, g.away.abbr),
        )
        game_results.append(gr)
        alerts.extend(gr.alerts)
        rows.append((g, ctx, gr.proj))

    if store and not defer_store and con is not None:
        fin = finalize_slate(game_results, min_tier="watch")
        _persist_finalized_slate(con, game_results, fin["paper_positions"])
    return {
        "sport": sport, "date": day.isoformat(), "rows": rows, "alerts": alerts,
        "game_results": game_results, "errors": errors, "odds": odds_status,
    }


def print_slate(res: dict) -> None:
    sport = res["sport"]
    rows = res["rows"]
    print(f"\n=== {config.SPORTS[sport].name} — {res['date']} — {len(rows)} game(s) ===")
    if not rows:
        print("  (no games)")
    for g, ctx, proj in rows:
        l = g.primary_line
        rec = f"({g.away.record or '?'}) @ ({g.home.record or '?'})"
        print(f"  {_fmt_et(g.start_utc):<24} {g.label:<12} {rec:<18} {g.status.replace('STATUS_', '')}")
        if l:
            for ln in g.lines:
                tag = "" if ln is l else ""
                print(f"      {display_book(ln.book):<18} {g.home.abbr} {_sp(ln.spread_home)} ({_ml(ln.spread_home_price)}/{_ml(ln.spread_away_price)})"
                      f" | O/U {ln.total if ln.total is not None else '-'} ({_ml(ln.over_price)}/{_ml(ln.under_price)})"
                      f" | ML {g.away.abbr} {_ml(ln.ml_away)} / {g.home.abbr} {_ml(ln.ml_home)}")
        else:
            print("      Market: odds not posted yet")
        if proj.is_ready:
            m_sp = -proj.proj_margin_home if proj.proj_margin_home is not None else None
            print(f"      Model  ({proj.model_name}): {g.home.abbr} {_sp(round(m_sp, 1) if m_sp is not None else None)}"
                  f" | O/U {proj.proj_total:.1f} | {g.home.abbr} Win {proj.home_win_prob:.1%}"
                  f" ({proj.proj_away_score:.1f}-{proj.proj_home_score:.1f})")
            if getattr(proj, "uncertainty", None):
                um = proj.uncertainty.get("margin_home") or {}
                ut = proj.uncertainty.get("total") or {}
                ci = proj.uncertainty.get("home_win_prob_ci80") or []
                if um and ut:
                    ci_txt = f" | Win 80% CI [{ci[0]:.1%}, {ci[1]:.1%}]" if len(ci) == 2 else ""
                    print(f"      Sim (25k, {proj.uncertainty.get('runtime_ms', 0):.1f}ms): "
                          f"Margin p10/p50/p90 {um.get('p10'):+.1f}/{um.get('p50'):+.1f}/{um.get('p90'):+.1f} | "
                          f"Total p10/p50/p90 {ut.get('p10'):.1f}/{ut.get('p50'):.1f}/{ut.get('p90'):.1f}{ci_txt}")
            if getattr(proj, "scenarios", None):
                for sc in proj.scenarios[:2]:
                    print(f"      Scenario ({sc['team']} {sc['player']} {sc['status']}, p_out={sc['p_out']:.0%}): "
                          f"plays {sc['plays']['proj_margin_home']:+.1f} ({sc['plays']['home_win_prob']:.1%}) vs "
                          f"out {sc['out']['proj_margin_home']:+.1f} ({sc['out']['home_win_prob']:.1%})")
            if proj.notes:
                print(f"      Notes: {'; '.join(proj.notes[:4])}")
        if ctx.weather and not ctx.weather.get("indoor") and ctx.weather.get("temperature_2m") is not None:
            w = ctx.weather
            print(f"      Weather ({w.get('venue')}, {w.get('roof')}): {w.get('temperature_2m')}F, "
                  f"wind {w.get('wind_speed_10m')} mph, precip {w.get('precipitation_probability')}%")
    o = res.get("odds") or {}
    if o:
        print(f"  Odds source: {o.get('provider')} | books: {', '.join(display_book(b) for b in o.get('books', [])) or '-'}"
              f" | multi-book matched {o.get('matched', 0)}/{o.get('games', 0)}"
              + (f" | {'; '.join(o['notes'])}" if o.get("notes") else ""))
    if res["errors"]:
        print("  Warnings:", "; ".join(res["errors"]))


def _active_drift_sports(con) -> set[str]:
    if con is None:
        return set()
    try:
        import evaluate as _ev
        return set(_ev.active_downgrades(con).keys())
    except Exception:
        return set()


def cmd_slate(args) -> int:
    start = date.fromisoformat(args.date) if args.date else datetime.now(ET).date()
    sports = [s.strip().lower() for s in args.sports.split(",") if s.strip()]
    con = None if args.no_store else db.connect()
    drift_sports = _active_drift_sports(con)
    all_res = []
    all_gr: list[GamePipelineResult] = []
    for i in range(args.days):
        d = start + timedelta(days=i)
        for sp in sports:
            r = collect(sp, d, False, con, fresh=args.fresh, provider=args.odds_provider,
                        defer_store=True, drift_downgrade=(sp in drift_sports))
            all_res.append(r)
            all_gr.extend(r["game_results"])
    fin = finalize_slate(all_gr, min_tier="watch")
    if not args.no_store and con is not None:
        _persist_finalized_slate(con, all_gr, fin["paper_positions"])
    if args.json:
        payload = [{
            "sport": r["sport"], "date": r["date"],
            "games": [{"game": g.label, "start_utc": g.start_utc.isoformat(),
                       "lines": [l.to_dict() for l in g.lines], "projection": p.to_dict()}
                      for g, _, p in r["rows"]],
            "alerts": [a.to_dict() for a in r["alerts"]],
            "errors": r["errors"],
        } for r in all_res]
        print(json.dumps(payload, indent=2, default=str))
    else:
        for r in all_res:
            print_slate(r)
    return 0


def cmd_scan(args) -> int:
    start = date.fromisoformat(args.date) if args.date else datetime.now(ET).date()
    sports = [s.strip().lower() for s in args.sports.split(",") if s.strip()]
    con = None if args.no_store else db.connect()
    drift_sports = _active_drift_sports(con)

    # Priority 3 Steps 1-3: generate predictions, discrepancies, and data-quality/drift safeguards
    all_res = []
    all_gr: list[GamePipelineResult] = []
    for i in range(args.days):
        d = start + timedelta(days=i)
        for sp in sports:
            r = collect(sp, d, False, con, fresh=args.fresh, provider=args.odds_provider,
                        defer_store=True, drift_downgrade=(sp in drift_sports))
            all_res.append(r)
            all_gr.extend(r["game_results"])

    # Priority 3 Steps 4-5: dedupe eligible signals & apply per-bet (1.0%), per-game (1.5%), slate (5.0%) caps
    def _dedupe(a):
        if con is None:
            return True
        if args.dedupe:
            return db.should_alert_and_record(con, a)
        db.should_alert_and_record(con, a)
        return True

    fin = finalize_slate(all_gr, min_tier=args.min_tier, dedupe_fn=_dedupe)
    active = fin["paper_positions"]
    suspects = fin["suspects"]

    # Priority 3 Step 6: persist final immutable prediction & paper-position ledger AFTER capping
    if not args.no_store and con is not None:
        _persist_finalized_slate(con, all_gr, active)

    # Priority 3 Step 7: publish identical capped values to CLI (matching dashboard)
    if args.json:
        payload = {
            "scanned_at": datetime.now(ET).isoformat(timespec="seconds"),
            "sports": sports,
            "min_tier": args.min_tier,
            "slates": [{
                "sport": r["sport"], "date": r["date"],
                "odds": r.get("odds"),
                "games": [{"game": g.label, "event_id": g.event_id, "start_et": _fmt_et(g.start_utc),
                           "status": g.status, "primary_line": g.primary_line.to_dict() if g.primary_line else None,
                           "lines": [l.to_dict() for l in g.lines],
                           "projection": p.to_dict()} for g, _, p in r["rows"]],
            } for r in all_res],
            "alerts": [a.to_dict() for a in active],
            "paper_positions": [a.to_dict() for a in active],
            "research_signals": [a.to_dict() for a in fin["research_signals"]],
            "suspects": [s.to_dict() for s in suspects],
        }
        print(json.dumps(payload, indent=2, default=str))
        return 0

    print(f"Sports Projections Scan — {datetime.now(ET).strftime('%a %b %d, %Y %I:%M %p ET')}")
    for r in all_res:
        if r["rows"]:
            print_slate(r)

    print(f"\n=== DISCREPANCY ALERTS (min tier: {args.min_tier.upper()}) — {len(active)} found ===")
    if not active:
        print("  No qualifying discrepancies right now.")
    for a in active:
        flags = []
        if a.nfl_key_cross:
            flags.append("KEY_3/7")
        if a.low_consensus_quality:
            flags.append(f"{a.n_books}-BOOK" if a.n_books else "LOW-CONSENSUS")
        if a.method_sensitive:
            flags.append("DEVIG_SENS")
        if getattr(a, "drift_downgraded", False):
            flags.append("DRIFT-DEMOTED")
        fstr = f" [{' '.join(flags)}]" if flags else ""
        print(f"  [{a.tier.upper():<10}] {a.sport.upper()} {a.game:<11} {a.market.upper():<9} {a.side:<6} "
              f"@ {display_book(a.book)} " + (f"mkt={a.market_value:.1%}" if a.market == "moneyline" else f"line={a.market_value:g}") + f" ({_ml(a.price)}) | EV={a.ev:+.1%} | Edge={a.prob_edge:+.1%} "
              f"| Stake={a.stake_fraction:.2%}{fstr}")
        print(f"               {a.reason}")

    if suspects:
        print(f"\n=== HELD-BACK SUSPECT EDGES (Sanity Cap) — {len(suspects)} quarantined ===")
        for s in suspects:
            print(f"  [SUSPECT   ] {s.sport.upper()} {s.game:<11} {s.market.upper():<9} {s.side:<6} "
                  f"@ {display_book(s.book)} ({_ml(s.price)}) | EV={s.ev:+.1%} | Stake=0.00%")
            print(f"               {s.quarantine_reason or s.reason}")
    return 0


def cmd_test_offline(args) -> int:
    """Single reproducible offline test command (Priority 13 — zero external network calls)."""
    import os
    import subprocess
    env = dict(os.environ)
    env["PYTHONPATH"] = str(config.ROOT)
    env["SPORTS_MODEL_OFFLINE"] = "1"
    test_files = sorted((config.ROOT / "tests").glob("test_*.py"))
    scripts = list(test_files) + [config.ROOT / "verify_spec.py", config.ROOT / "verify_v2_spec.py"]
    failed = []
    for sc in scripts:
        if not sc.exists():
            continue
        print(f"=== RUN {sc.relative_to(config.ROOT)} ===")
        proc = subprocess.run([sys.executable, str(sc)], cwd=str(config.ROOT), env=env)
        if proc.returncode != 0:
            failed.append(str(sc.relative_to(config.ROOT)))
    if failed:
        print(f"OFFLINE TEST SUITE FAILED ({len(failed)} failed): {', '.join(failed)}")
        return 1
    print(f"ALL {len(scripts)} OFFLINE TEST SUITES PASSED")
    return 0


def cmd_audit(args) -> int:
    from data import http
    results = {}
    for name, url in FEEDS.items():
        results[name] = http.probe(url, timeout=20)
        r = results[name]
        print(f"  {name:<26} {'OK ' if r['ok'] else 'FAIL'} status={r['status']} {r.get('error', '')} {r['secs']}s")
    config.OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    (config.OUTPUT_DIR / "feed_audit.json").write_text(json.dumps(
        {"checked_at": datetime.now(ET).isoformat(timespec="seconds"), "results": results}, indent=1))
    return 0


def cmd_closing(args) -> int:
    con = db.connect()
    n = db.update_closing_lines(con)
    con.commit()
    print(f"closing lines recorded/updated: {n}")
    return 0


def cmd_clv(args) -> int:
    con = db.connect()
    rows = db.clv_report(con)
    print(json.dumps(rows, indent=1, default=str) if rows else "No discrepancies with closing lines yet.")
    return 0



def cmd_backtest(args) -> int:
    sports = [s.strip().lower() for s in args.sports.split(",") if s.strip()]
    if getattr(args, "v21", False):
        from backtest.runner import format_summary_text, run_all_backtests
        report = run_all_backtests(sports=sports, n_boot=args.n_boot, save_report=not args.no_save)
        if args.json:
            print(json.dumps(report, indent=2, default=str))
        else:
            print(format_summary_text(report))
        return 0
    from backtest.runner_v22 import run_all_v22
    report = run_all_v22(sports=sports, n_boot=args.n_boot, save=not args.no_save)
    if args.json:
        print(json.dumps(report, indent=2, default=str))
    else:
        for sp, d in report["sports"].items():
            se = d["scoring_errors"]
            bp = d["betting_pipeline"]
            print(f"=== {sp.upper()} V2.2 ({d['period']}, n={d['n_games_total']}, leak_free={d['guard_audit']['leak_free']}) ===")
            print(f"  Margin bias={se['margin_bias']:+.2f} RMSE={se['margin_rmse']:.2f} | Total bias={se['total_bias']:+.2f} RMSE={se['total_rmse']:.2f}")
            for mk in ("ml", "spread", "total"):
                md = d["markets"][mk]
                print(f"  {mk:6s}: Brier={md['brier_model']:.4f} (close={md['brier_close']:.4f}) LL={md['logloss_model']:.4f} ECE={md['ece_10bin']:.4f}")
            print(f"  Bets: {bp['n_qualifying_bets']} qual ({bp['n_quarantined_suspect']} suspect) | Flat={bp['flat_stake']['yield']:+.2%} | QKelly={bp['quarter_kelly']['total_return']:+.2%}")
    return 0



def cmd_evaluate(args) -> int:
    import evaluate
    sports = [x.strip().lower() for x in args.sports.split(",") if x.strip()]
    summary = evaluate.run_evaluation(sports=sports, date_to=args.date, days=args.days, store=not args.no_store)
    if args.json:
        print(json.dumps(summary, indent=1, default=str))
    else:
        print(evaluate.format_summary(summary))
    return 0


def cmd_dashboard(args) -> int:
    import dashboard
    sports = [x.strip().lower() for x in args.sports.split(",") if x.strip()]
    dash = dashboard.build_dashboard(args.date, sports, args.days)
    jp, hp = dashboard.write_dashboard(dash, Path(args.out))
    if args.json:
        print(json.dumps(dash, indent=1, default=str))
    else:
        size = hp.stat().st_size
        print(f"dashboard written: {hp} ({size / 1024:.1f} KB), {jp}")
        print(f"slate games: {len(dash['slate'])} | grading: {dash['performance'].get('grading_status')} | "
              f"drift: {dash['meta']['drift_status']['level']}")
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Sports projections and line-discrepancy model")
    sub = p.add_subparsers(dest="cmd", required=True)

    sc = sub.add_parser("scan", help="run projections, detect discrepancies, persist alerts")
    sc.add_argument("--date", help="start date YYYY-MM-DD (default: today ET)")
    sc.add_argument("--sports", default="nfl,nba,nhl,mlb")
    sc.add_argument("--days", type=int, default=1)
    sc.add_argument("--min-tier", default="watch", choices=["watch", "actionable", "strong"])
    sc.add_argument("--dedupe", action="store_true", help="suppress already-sent alerts unless materially changed")
    sc.add_argument("--no-store", action="store_true")
    sc.add_argument("--json", action="store_true")
    sc.add_argument("--fresh", action="store_true", help="bypass the odds cache")
    sc.add_argument("--odds-provider", default="auto", choices=["auto", "oddsapi", "free", "espn"])
    sc.set_defaults(fn=cmd_scan)

    s = sub.add_parser("slate", help="pull slate, odds, injuries, weather; store snapshots")
    s.add_argument("--date")
    s.add_argument("--sports", default="nfl,nba,nhl,mlb")
    s.add_argument("--days", type=int, default=1)
    s.add_argument("--no-store", action="store_true")
    s.add_argument("--json", action="store_true")
    s.add_argument("--fresh", action="store_true", help="bypass the odds cache")
    s.add_argument("--odds-provider", default="auto", choices=["auto", "oddsapi", "free", "espn"])
    s.set_defaults(fn=cmd_slate)

    a = sub.add_parser("audit", help="probe all data feeds")
    a.set_defaults(fn=cmd_audit)
    c = sub.add_parser("closing", help="record closing lines")
    c.set_defaults(fn=cmd_closing)
    v = sub.add_parser("clv", help="closing-line value report")
    v.set_defaults(fn=cmd_clv)

    bt = sub.add_parser("backtest", help="run V2.1 strictly walk-forward historical backtests")
    bt.add_argument("--sports", default="nfl,nba,nhl,mlb", help="comma-separated sports (nfl,nba,nhl,mlb)")
    bt.add_argument("--n-boot", type=int, default=10000, help="cluster-bootstrap replicates")
    bt.add_argument("--no-save", action="store_true", help="skip writing backtest report JSON")
    bt.add_argument("--v21", action="store_true", help="run legacy V2.1 baseline backtest")
    bt.add_argument("--json", action="store_true", help="print full JSON report")
    bt.set_defaults(fn=cmd_backtest)

    ev = sub.add_parser("evaluate", help="V2.4 grade completed games, rolling metrics, drift, champion/challenger")
    ev.add_argument("--sports", default="nfl,nba,nhl,mlb")
    ev.add_argument("--date", help="last ET slate date to grade (default: yesterday ET)")
    ev.add_argument("--days", type=int, default=3, help="number of ET dates ending on --date")
    ev.add_argument("--json", action="store_true")
    ev.add_argument("--no-store", action="store_true", help="compute without writing grading tables")
    ev.set_defaults(fn=cmd_evaluate)

    dsh = sub.add_parser("dashboard", help="V2.4 mobile dashboard (dashboard.json + single-file dashboard.html)")
    dsh.add_argument("--date", help="ET slate date (default: today ET)")
    dsh.add_argument("--sports", default="nfl,nba,nhl,mlb")
    dsh.add_argument("--days", type=int, default=1)
    dsh.add_argument("--out", default="output/dashboard")
    dsh.add_argument("--json", action="store_true")
    dsh.set_defaults(fn=cmd_dashboard)

    to = sub.add_parser("test-offline", help="run all offline tests with zero external network calls")
    to.set_defaults(fn=cmd_test_offline)

    args = p.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())

