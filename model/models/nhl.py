"""NHL Projection Engine.

Blueprint (research-brief.md + quant_spec.md):
  - MoneyPuck 2026 5v5 score/venue/flurry-adjusted xGF/60 & xGA/60 + PP/PK special teams
  - Heavy finishing regression (25% of actual goals above xG)
  - Bayesian shrinkage (k=600 min 5v5, k=900 shots faced for goalie GSAx/60)
  - Goalie GSAx/60 from MoneyPuck goalies.csv with goalie_status: confirmed | expected | unconfirmed
  - HFA (+0.20 goals) & B2B/travel fatigue from NHL official schedule API
  - Negative Binomial regulation convolution + empty-net shift + 3v3 OT/SO tie-break
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from typing import Any

import math

import config
from data import advanced, nhl as nhl_api
from data.types import Game
from models.adjustments import injury_miss_prob
from models.ice_diamond_context import name_key, valid, special_teams
from models.player_factor_context import hockey_skater_rows, hockey_skater_losses, cap
from models.nhl_form import recent_form, recent_score_deltas
from models.base import GameContext, Projection, ProjectionEngine
from models.distributions import load_quant_defaults, nhl_game_distribution, shrinkage, total_shift, total_slope


EXPECTED = .8      # a goalie two sources expect starts about this often. An assumption, not fitted: nobody keeps the old expected lists


# Goals of margin for playing last night. They were .12 at home and .25 away, half of which reaches the published number; closing lines and results
# since 2024 wanted about .2 more each (model/research/fixes.py).
TIRED = {"home": .32, "away": .45}


class NHLEngine(ProjectionEngine):
    name = "nhl_xg_gsax_v1"

    def __init__(self, season: int | None = None, adjustments=None):
        super().__init__("nhl", adjustments)
        self.season = int(season) if season is not None else int(config.resolve_season("nhl"))
        self._team_ratings: dict[str, Any] | None = None
        self._goalies: dict[str, list[dict]] | None = None
        self._df_goalies_cache: dict[str, dict[str, dict]] = {}
        self._played_dates: dict[str, set[str]] = {}
        self._skater_research: dict | None = None
        self._form_research: dict = {}

    def _load_teams(self) -> dict[str, Any]:
        if self._team_ratings is not None:
            return self._team_ratings
        qd = load_quant_defaults()
        k_min = qd["weighting"]["shrinkage_k"]["NHL_5v5_xgf_share"]["k"]

        df = advanced.moneypuck_teams(self.season)
        if df.empty:
            self._team_ratings = {"teams": {}, "lg_xgf60": 2.45, "lg_pp_xgf60": 7.5, "lg_pk_xga60": 7.5}
            return self._team_ratings

        ev = df[df["situation"] == "5on5"].copy()
        pp = df[df["situation"] == "5on4"].set_index("team")
        pk = df[df["situation"] == "4on5"].set_index("team")
        al = df[df["situation"] == "all"].set_index("team")

        # Use flurryScoreVenueAdjustedxGoals if present
        xgf_col = "flurryScoreVenueAdjustedxGoalsFor" if "flurryScoreVenueAdjustedxGoalsFor" in ev.columns else "xGoalsFor"
        xga_col = "flurryScoreVenueAdjustedxGoalsAgainst" if "flurryScoreVenueAdjustedxGoalsAgainst" in ev.columns else "xGoalsAgainst"

        ev["min5"] = ev["iceTime"] / 60.0
        ev["xgf60"] = ev[xgf_col] / (ev["iceTime"].clip(lower=1) / 3600.0)
        ev["xga60"] = ev[xga_col] / (ev["iceTime"].clip(lower=1) / 3600.0)
        lg_xgf60 = float(ev[xgf_col].sum() / max(ev["iceTime"].sum() / 3600.0, 1.0))

        # Special teams league averages
        lg_pp = float(pp["xGoalsFor"].sum() / max(pp["iceTime"].sum() / 3600.0, 1.0)) if len(pp) else 7.5
        lg_pk = float(pk["xGoalsAgainst"].sum() / max(pk["iceTime"].sum() / 3600.0, 1.0)) if len(pk) else 7.5

        teams = {}
        for _, r in ev.iterrows():
            t = str(r["team"]).upper()
            m5 = float(r["min5"])
            s_xgf = shrinkage(float(r["xgf60"]), m5, lg_xgf60, k_min)
            s_xga = shrinkage(float(r["xga60"]), m5, lg_xgf60, k_min)

            # PP / PK shrunk toward league avg
            pp_rate = lg_pp
            if t in pp.index:
                pr = pp.loc[t]
                p_min = float(pr["iceTime"]) / 60.0
                raw_pp = float(pr["xGoalsFor"]) / max(float(pr["iceTime"]) / 3600.0, 1e-3)
                pp_rate = shrinkage(raw_pp, p_min, lg_pp, 120.0)

            pk_rate = lg_pk
            if t in pk.index:
                kr = pk.loc[t]
                k_m = float(kr["iceTime"]) / 60.0
                raw_pk = float(kr["xGoalsAgainst"]) / max(float(kr["iceTime"]) / 3600.0, 1e-3)
                pk_rate = shrinkage(raw_pk, k_m, lg_pk, 120.0)

            # Heavy finishing regression (25% of goals above xG per game)
            fin_bonus = 0.0
            gp = max(float(r["games_played"]), 1.0)
            if t in al.index:
                ar = al.loc[t]
                fin_bonus = 0.20 * ((float(ar["goalsFor"]) - float(ar["xGoalsFor"])) / gp)
                fin_bonus = max(-0.25, min(0.25, fin_bonus))

            teams[t] = {
                "xgf60": s_xgf, "xga60": s_xga,
                "pp_xgf60": pp_rate, "pk_xga60": pk_rate,
                "finishing": fin_bonus, "games": gp,
                "danger_for": float(r.get("highDangerShotsFor") or math.nan) / gp, "danger_against": float(r.get("highDangerShotsAgainst") or math.nan) / gp,
                "real_pp": t in pp.index, "real_pk": t in pk.index,
                "pp_minutes": (p_min + 15*6.6)/(gp+15) if t in pp.index else None,
                "pk_minutes": (k_m + 15*6.6)/(gp+15) if t in pk.index else None,
            }

        self._team_ratings = {"teams": teams, "lg_xgf60": lg_xgf60, "lg_pp": lg_pp, "lg_pk": lg_pk}
        return self._team_ratings

    def _load_goalies(self) -> dict[str, list[dict]]:
        if self._goalies is not None:
            return self._goalies
        qd = load_quant_defaults()
        k_shots = qd["weighting"]["shrinkage_k"]["NHL_goalie_gsax"]["k"]

        df = advanced.moneypuck_goalies(self.season)
        out: dict[str, list[dict]] = {}
        if df.empty:
            self._goalies = out
            return out

        al = df[df["situation"] == "all"].copy()
        for _, r in al.iterrows():
            t = str(r["team"]).upper()
            ice_hrs = max(float(r["icetime"]) / 3600.0, 1e-3)
            shots = float(r.get("ongoal") or 0.0)
            raw_gsax60 = (float(r["xGoals"]) - float(r["goals"])) / ice_hrs
            shrunk_gsax60 = shrinkage(raw_gsax60, shots, 0.0, k_shots)
            out.setdefault(t, []).append({
                "name": str(r["name"]),
                "icetime": float(r["icetime"]),
                "games": int(r["games_played"]),
                "shots": shots,
                "gsax60": round(shrunk_gsax60, 4),
            })
        for t in out:
            out[t].sort(key=lambda x: x["icetime"], reverse=True)
        self._goalies = out
        return out

    def _is_b2b(self, team_mp: str, game_date_str: str) -> bool:
        yest = (datetime.fromisoformat(game_date_str) - timedelta(days=1)).strftime("%Y-%m-%d")
        if yest not in self._played_dates:
            played = set()
            try:
                for g in nhl_api.games_on(yest):
                    h = (g.get("homeTeam") or {}).get("abbrev")
                    a = (g.get("awayTeam") or {}).get("abbrev")
                    if h:
                        played.add(str(h).upper())
                    if a:
                        played.add(str(a).upper())
            except Exception:
                pass
            self._played_dates[yest] = played
        return team_mp in self._played_dates[yest]

    def _get_dailyfaceoff(self, date_str: str) -> dict[str, dict]:
        if date_str not in self._df_goalies_cache:
            self._df_goalies_cache[date_str] = nhl_api.starting_goalies(date_str)
        return self._df_goalies_cache[date_str]

    @staticmethod
    def _matchup(teams: dict, home: str, away: str, hg: dict, ag: dict) -> dict | None:
        import matchup
        try:
            c = lambda k: matchup.column(teams, k); m = matchup.build(home, away, [("Scoring chances, 5 on 5", c("xgf60"), c("xga60")), ("Dangerous shots, 5 on 5", c("danger_for"), c("danger_against")), ("Power play against penalty kill", {t: r["pp_xgf60"] for t, r in teams.items() if r["real_pp"]}, {t: r["pk_xga60"] for t, r in teams.items() if r["real_pk"]})],
                              [("Expected goals an hour, 5 on 5", c("xgf60"), True, lambda v: f"{v:.2f}"), ("Allowed an hour, 5 on 5", c("xga60"), False, lambda v: f"{v:.2f}"), ("Dangerous shots a game", c("danger_for"), True, lambda v: f"{v:.1f}")], "Chances are rated by how often shots like them go in.")
            if m and "league_avg" not in (hg["name"], ag["name"]): m["more"].insert(0, ["Goalie: goals saved above expected, per game", f"{ag['name']} {ag['gsax60']:+.2f}", None, f"{hg['name']} {hg['gsax60']:+.2f}", None])
            return m
        except Exception as e:      # an extra, never a reason to lose the projection
            print(f"NHL matchup skipped: {type(e).__name__}"); return None

    @staticmethod
    def _how(tr: dict, home: str, away: str, hg: dict, ag: dict, h_b2b: bool, a_b2b: bool, hfa: float) -> dict:
        """The steps in project_raw, one team and one skill at a time, in goals."""
        import how
        T, lg, pp, pk = tr["teams"], tr["lg_xgf60"], tr["lg_pp"], tr["lg_pk"]; margin, total, notes = [("home", hfa)], [], {}
        for s, sign, t, g, tired in (("home", 1, home, hg, h_b2b), ("away", -1, away, ag, a_b2b)):
            x = T[t]; c = lambda k, real=None: {n: r[k] for n, r in T.items() if real is None or r.get(real)}
            made = [("attack", (x["xgf60"] - lg) * .86), ("powerplay", (x["pp_xgf60"] - pp) * .11), ("finishing", x["finishing"])]
            allowed = [("defense", (x["xga60"] - lg) * .86), ("penaltykill", (x["pk_xga60"] - pk) * .11), ("goalie", -.85 * g["gsax60"])]
            margin += [(f"{k}_{s}", sign * v) for k, v in made] + [(f"{k}_{s}", -sign * v) for k, v in allowed]; total += [(f"{k}_{s}", v) for k, v in made + allowed]
            if tired: margin.append((f"tired_{s}", -TIRED["home"] if s == "home" else TIRED["away"]))
            goalie = "goalie not known yet, so an average one" if g["name"] == "league_avg" else f"{g['name']}{'' if g['status'] == 'confirmed' else ' (expected)' if g['status'] == 'expected' else ' (not confirmed)'}, {abs(g['gsax60']):.2f} goals a game {'better' if g['gsax60'] >= 0 else 'worse'} than average"
            notes.update({f"attack_{s}": how.said(f"makes {x['xgf60']:.2f} expected goals an hour at even strength", how.place(c("xgf60"), t)), f"defense_{s}": how.said(f"allows {x['xga60']:.2f} expected goals an hour at even strength", how.place(c("xga60"), t, False)),
                          f"powerplay_{s}": how.said("power play chances", how.place(c("pp_xgf60", "real_pp"), t)), f"penaltykill_{s}": how.said("chances allowed short-handed", how.place(c("pk_xga60", "real_pk"), t, False)),
                          f"finishing_{s}": how.said("goals scored against what their chances were worth", how.place(c("finishing"), t)), f"goalie_{s}": how.said(goalie), f"tired_{s}": how.said("played last night")})
        level = 0.5 * (2 * lg * .86 + 2 * pp * .11); shift = total_shift("nhl", nhl_game_distribution(level, level)["mean_total"])
        return {"pieces": margin, "notes": notes, "total": {"start": nhl_game_distribution(level + shift, level + shift)["mean_total"], "pieces": [(k, v * total_slope("nhl")) for k, v in total]}}

    @staticmethod
    def _game_goalie(info, opponent, side, date_str, kickoff, now):
        """A dated, matchup-specific pregame report; never use a past game's starter."""
        if not info or not kickoff or not kickoff.tzinfo or not now < kickoff or info.get("source") not in ("Daily Faceoff", "ESPN"):
            return None
        if (info.get("game_date"), info.get("opponent"), info.get("side")) != (date_str, opponent, side):
            return None
        stamp = info.get("reported_at")
        if stamp:
            try:
                t = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
                # The feed must provide a timezone for a timestamp to be usable.
                if not t.tzinfo or not now - timedelta(days=7) <= t <= now:
                    return None
            except (ValueError, TypeError):
                return None
        return info

    def _select_goalie(self, team_mp: str, inj_list: list[dict], is_b2b: bool,
                       df_info: dict | None = None) -> dict:
        glist = self._load_goalies().get(team_mp, [])
        out_names = {
            name_key(i.get("player") or "")
            for i in inj_list
            if injury_miss_prob(i.get("status")) >= 0.75
        }
        healthy = [g for g in glist if name_key(g["name"]) not in out_names and valid(g.get("gsax60"))]
        if not healthy:
            baseline = {"name": "league_avg", "gsax60": 0.0, "status": "unconfirmed"}
        elif is_b2b and len(healthy) >= 2:
            avg_gsax = 0.5 * healthy[0]["gsax60"] + 0.5 * healthy[1]["gsax60"]
            baseline = {"name": f"{healthy[0]['name']}/{healthy[1]['name']}", "gsax60": round(avg_gsax, 4), "status": "unconfirmed"}
        else:
            baseline = {"name": healthy[0]["name"], "gsax60": healthy[0]["gsax60"], "status": "expected"}
        baseline["source"] = "MoneyPuck goalie usage and reported availability"
        if not df_info or df_info.get("status") != "confirmed":
            if df_info and df_info.get("agreed"):      # two sources expect the same man: mostly him, partly whoever we would have guessed
                m = [g for g in healthy if name_key(g["name"]) == name_key(df_info.get("name") or "") and g.get("shots", 0) >= 100]
                if len(m) == 1: return {**baseline, "name": m[0]["name"], "gsax60": round(EXPECTED * m[0]["gsax60"] + (1 - EXPECTED) * baseline["gsax60"], 4), "status": "expected", "source": "Expected by Daily Faceoff and ESPN + MoneyPuck rating"}
            return baseline
        matches = [g for g in healthy if name_key(g["name"]) == name_key(df_info.get("name") or "") and g.get("shots", 0) >= 100]
        if len(matches) != 1:
            return {**baseline, "confirmation_issue": "Reported starter not uniquely matched to a rated, available goalie (minimum 100 shots).", "reported_name": df_info.get("name"), "source_url": df_info.get("source_url")}
        g = matches[0]
        return {"name": g["name"], "gsax60": g["gsax60"], "status": "confirmed",
                "source": f"{df_info.get('source', 'Daily Faceoff')} reported confirmation + MoneyPuck rating",
                "source_url": df_info.get("source_url"), "reported_at": df_info.get("reported_at"),
                "game_date": df_info.get("game_date"), "opponent": df_info.get("opponent"),
                "prior_name": baseline["name"], "prior_gsax60": baseline["gsax60"],
                "opponent_raw_goals_delta": round(-.85 * (g["gsax60"] - baseline["gsax60"]), 4)}

    def _research_skater_rows(self):
        if self._skater_research is None:
            self._skater_research = {}
            try:
                self._skater_research = hockey_skater_rows(advanced.moneypuck_skaters(self.season))
            except Exception:
                pass
        return self._skater_research

    def _skater_values(self) -> dict:
        if getattr(self, "_skater_all", None) is None:
            from models import nhl_skaters
            self._skater_all = nhl_skaters.rows(advanced.moneypuck_skaters(self.season))
        return self._skater_all

    def _research_form(self, team, tr, before):
        k=(team,before)
        if k not in self._form_research:
            try:
                self._form_research[k]=recent_form(advanced.moneypuck_team_games(self.season,team),team,tr["teams"],tr["lg_xgf60"],before)
            except Exception:
                self._form_research[k]=None
        return self._form_research[k]

    def project_raw(self, game: Game, ctx: GameContext) -> Projection:
        tr = self._load_teams()
        h_mp = config.norm_nhl(game.home.abbr)
        a_mp = config.norm_nhl(game.away.abbr)
        hr = tr["teams"].get(h_mp)
        ar = tr["teams"].get(a_mp)
        if not hr or not ar:
            return Projection(game.sport, game.event_id, self.name, notes=["missing MoneyPuck ratings"])

        lg_5 = tr["lg_xgf60"]
        lg_pp = tr["lg_pp"]
        lg_pk = tr["lg_pk"]

        # 5v5 ~48 min (0.80 hr) + special teams ~6 min (0.10 hr) per team
        h_5v5 = (lg_5 + (hr["xgf60"] - lg_5) + (ar["xga60"] - lg_5)) * 0.86
        a_5v5 = (lg_5 + (ar["xgf60"] - lg_5) + (hr["xga60"] - lg_5)) * 0.86

        h_st = (lg_pp + (hr["pp_xgf60"] - lg_pp) + (ar["pk_xga60"] - lg_pk)) * 0.11
        a_st = (lg_pp + (ar["pp_xgf60"] - lg_pp) + (hr["pk_xga60"] - lg_pk)) * 0.11

        mu_h = h_5v5 + h_st + hr["finishing"]
        mu_a = a_5v5 + a_st + ar["finishing"]

        # B2B fatigue
        gdate_str = (game.start_utc or datetime.now(timezone.utc)).astimezone(ZoneInfo(config.LOCAL_TZ)).strftime("%Y-%m-%d")
        h_b2b = self._is_b2b(h_mp, gdate_str)
        a_b2b = self._is_b2b(a_mp, gdate_str)
        if h_b2b:
            mu_h -= TIRED["home"] / 2
            mu_a += TIRED["home"] / 2
        if a_b2b:
            mu_a -= TIRED["away"] / 2
            mu_h += TIRED["away"] / 2

        # Goalie GSAx/60 with Daily Faceoff live starter confirmation
        df_map = self._get_dailyfaceoff(gdate_str)
        now = datetime.now(timezone.utc)
        h_report = self._game_goalie(df_map.get(h_mp), a_mp, "home", gdate_str, game.start_utc, now)
        a_report = self._game_goalie(df_map.get(a_mp), h_mp, "away", gdate_str, game.start_utc, now)
        hg = self._select_goalie(h_mp, ctx.injuries.get(game.home.abbr, []), h_b2b, h_report)
        ag = self._select_goalie(a_mp, ctx.injuries.get(game.away.abbr, []), a_b2b, a_report)
        if hg["status"] == "unconfirmed":
            ctx.data_quality.mark_fallback("nhl_home_goalie_unconfirmed", 0.94)
        if ag["status"] == "unconfirmed":
            ctx.data_quality.mark_fallback("nhl_away_goalie_unconfirmed", 0.94)
        mu_a -= hg["gsax60"] * 0.85
        mu_h -= ag["gsax60"] * 0.85

        # HFA (~0.20 goals)
        hfa = 0.0 if game.neutral_site else config.SPORTS["nhl"].home_adv_pts
        mu_h += 0.5 * hfa
        mu_a -= 0.5 * hfa

        # Missing skaters: his team scores less, and gives up more.
        hurt = {}
        try:
            from models import nhl_skaters
            men = self._skater_values()
            if men:
                for s, side, t, r in (("home", game.home, h_mp, hr), ("away", game.away, a_mp, ar)):
                    hurt[s] = nhl_skaters.price(men.get(t, {}), r["games"], ctx.injuries.get(side.abbr, []), injury_miss_prob)
                mu_h += -(hurt["home"]["margin"] + hurt["home"]["total"]) / 2 + (hurt["away"]["margin"] - hurt["away"]["total"]) / 2
                mu_a += -(hurt["away"]["margin"] + hurt["away"]["total"]) / 2 + (hurt["home"]["margin"] - hurt["home"]["total"]) / 2
        except Exception as e:
            hurt = {}; print(f"NHL skaters not priced: {type(e).__name__}: {e}")

        def score_distribution(h, a):
            h = max(1.4, min(4.8, h))
            a = max(1.4, min(4.8, a))
            shift = total_shift("nhl", nhl_game_distribution(h, a)["mean_total"])
            h, a = max(1., h + shift), max(1., a + shift)
            return h, a, nhl_game_distribution(h, a)

        raw_h, raw_a = mu_h, mu_a
        mu_h, mu_a, dist = score_distribution(raw_h, raw_a)
        research = {}
        try:
            if game.start_utc and datetime.now(timezone.utc) < game.start_utc:
                # Confirmed starter is now part of the live model; do not price it twice.
                research = {"goalie_confirmation_in_live": True, "special_teams": special_teams(hr, ar, lg_5, lg_pp, lg_pk)}
                if any(g.get("status") == "confirmed" for g in (hg, ag)):
                    _, _, old = score_distribution(
                        raw_h + .85 * (ag["gsax60"] - ag.get("prior_gsax60", ag["gsax60"])),
                        raw_a + .85 * (hg["gsax60"] - hg.get("prior_gsax60", hg["gsax60"])))
                    research["expected_goalie_baseline"] = {
                        "margin_delta": round(old["mean_margin"] - dist["mean_margin"], 5),
                        "total_delta": round(old["mean_total"] - dist["mean_total"], 5)}

        except Exception:
            research = {}
        # Separate research blocks: a failure in one must not block the other or today's forecast.
        if game.start_utc and game.start_utc.tzinfo and datetime.now(timezone.utc) < game.start_utc:
            def distribution_effect(dh, da):
                trial=nhl_game_distribution(max(1.,mu_h+dh),max(1.,mu_a+da))
                return {"margin_delta":round(trial["mean_margin"]-dist["mean_margin"],5),"total_delta":round(trial["mean_total"]-dist["mean_total"],5)}
            try:
                rosters=self._research_skater_rows()
                hc,ac={},{}
                hs=hockey_skater_losses(rosters.get(h_mp,{}) or {},ctx.injuries.get(game.home.abbr,[]),hr["games"],injury_miss_prob,hc)
                aas=hockey_skater_losses(rosters.get(a_mp,{}) or {},ctx.injuries.get(game.away.abbr,[]),ar["games"],injury_miss_prob,ac)
                research["skater_coverage"]={"home":hc,"away":ac}
                # A partially rated absence list cannot be described as a complete test.
                if not hurt and (hs or aas) and not (hc.get("unrated") or ac.get("unrated")):
                    home_delta=cap(-(hs or {}).get("offense_lost",0.)+(aas or {}).get("defense_lost",0.),.4)
                    away_delta=cap(-(aas or {}).get("offense_lost",0.)+(hs or {}).get("defense_lost",0.),.4)
                    research["skaters"]={"home":hs,"away":aas,**distribution_effect(home_delta,away_delta)}
            except Exception:
                pass
            try:
                hf=self._research_form(h_mp,tr,gdate_str)
                af=self._research_form(a_mp,tr,gdate_str)
                changes=recent_score_deltas(hf,af)
                if changes:
                    research["recent_form"]={"home":hf,"away":af,**distribution_effect(*changes)}
            except Exception:
                pass
        how_goals = None
        try:      # an explanation must never cost us the projection
            how_goals = self._how(tr, h_mp, a_mp, hg, ag, h_b2b, a_b2b, hfa)
            if hurt:
                import how
                for s, sign in (("home", 1), ("away", -1)):
                    how_goals["pieces"].append((f"missing_{s}", -sign * hurt[s]["margin"])); how_goals["total"]["pieces"].append((f"missing_{s}", -hurt[s]["total"] * total_slope("nhl")))
                    how_goals["notes"][f"missing_{s}"] = how.said(*how.names(hurt[s]["players"], least=.02))
        except Exception as e:
            print(f"NHL breakdown skipped: {type(e).__name__}")
        notes = [
            f"G: {game.home.abbr} {hg['name']} ({hg['status']}, GSAx60={hg['gsax60']:+.2f})",
            f"G: {game.away.abbr} {ag['name']} ({ag['status']}, GSAx60={ag['gsax60']:+.2f})",
        ]
        if h_b2b:
            notes.append(f"{game.home.abbr} B2B")
        if a_b2b:
            notes.append(f"{game.away.abbr} road B2B")

        return Projection(
            sport=game.sport,
            event_id=game.event_id,
            model_name=self.name,
            proj_margin_home=round(dist["mean_margin"], 3),
            proj_total=round(dist["mean_total"], 3),
            home_win_prob=round(dist["ml_home"], 4),
            proj_home_score=round(mu_h, 3),
            proj_away_score=round(mu_a, 3),
            confidence=round(min(1.0, min(hr["games"], ar["games"]) / 20.0) * ctx.data_quality.confidence_multiplier, 3),
            adjustments={
                "xg": {
                    game.home.abbr: {"xgf60": round(hr["xgf60"], 2), "xga60": round(hr["xga60"], 2)},
                    game.away.abbr: {"xgf60": round(ar["xgf60"], 2), "xga60": round(ar["xga60"], 2)},
                },
                "nhl_research": research,
                # The scores-only half can't see injuries, so it gets the same goals.
                **({"internal_weight_research": {"hurt_elo_margin": round(hurt["away"]["margin"] - hurt["home"]["margin"], 4), "hurt_elo_pieces": [("missing_home", -hurt["home"]["margin"]), ("missing_away", hurt["away"]["margin"])]},
                    "shared_total": {"pieces": [(f"missing_{s}", -hurt[s]["total"]) for s in hurt], "delta": -sum(v["total"] for v in hurt.values())},
                    "home_injury_details": hurt["home"]["players"], "away_injury_details": hurt["away"]["players"]} if hurt else {}),
                "how": how_goals,
                "matchup": self._matchup(tr["teams"], h_mp, a_mp, hg, ag),
                "goalies": {game.home.abbr: hg, game.away.abbr: ag},
                "b2b": {game.home.abbr: h_b2b, game.away.abbr: a_b2b},
                "hfa": hfa,
            },
            notes=notes,
            data_quality=ctx.data_quality.to_dict(),
        )
