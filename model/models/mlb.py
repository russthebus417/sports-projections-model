"""MLB Projection Engine.

Blueprint (research-brief.md + quant_spec.md):
  - 3-component decomposition:
      1. Starting Pitcher (~40%): regressed FIP/xFIP shrunk with k=300 BF
      2. Lineup Offense (~40%): team runs/OPS shrunk with k=500 PA
      3. Bullpen (~20%): team relief ERA/FIP proxy
  - 3-year Statcast Park Factors + Open-Meteo temp & wind vector (blowing out vs in along CF azimuth)
  - HFA (+0.16 runs)
  - Negative Binomial 9-inning convolution + Manfred runner extra-innings resolution
"""
from __future__ import annotations

from typing import Any

import config
from data import http, mlb as mlb_api
from data.quality import DataProvenance
from data.types import Game
from models.adjustments import mlb_weather_and_park_delta
from models.mlb_context import research_inputs
from models.base import GameContext, Projection, ProjectionEngine
from models.distributions import load_quant_defaults, mlb_game_distribution, shrinkage, total_shift, total_slope

LG_RUNS_TEAM = 4.45
LG_FIP = 4.10


class MLBEngine(ProjectionEngine):
    name = "mlb_3comp_v2"

    def __init__(self, season: int | None = None, adjustments=None):
        super().__init__("mlb", adjustments)
        self.season = int(season) if season is not None else int(config.resolve_season("mlb"))
        self._team_stats: dict[str, dict[str, float]] | None = None
        self._pitcher_fips: dict[int, dict] | None = None
        self._team_splits: dict[int, dict[str, float]] | None = None

    def _load_team_stats(self) -> dict[str, dict[str, float]]:
        """Pull season team hitting & pitching stats from MLB Stats API (no key)."""
        if self._team_stats is not None:
            return self._team_stats
        qd = load_quant_defaults()
        k_pa = qd["weighting"]["shrinkage_k"]["MLB_team"]["k"]
        out: dict[str, dict[str, float]] = {}
        # Part of last season keeps counting, which matters most in the first weeks.
        w = load_quant_defaults()["calibration"]["mlb_last_season_weight"]["team"]
        last: dict[str, tuple[float, float, float]] = {}
        try:
            for blk in mlb_api.standings(self.season - 1).get("records") or []:
                for tr in blk.get("teamRecords") or []:
                    last[str(tr.get("team", {}).get("id"))] = (float(tr.get("runsScored") or 0), float(tr.get("runsAllowed") or 0), float(tr.get("gamesPlayed") or 0))
        except Exception as e:
            print(f"WARNING: last season's MLB standings unavailable: {e!r}")
        try:
            st = mlb_api.standings(self.season)
            for rec_blk in st.get("records") or []:
                for tr in rec_blk.get("teamRecords") or []:
                    tid = tr.get("team", {}).get("id")
                    rs = float(tr.get("runsScored") or 0)
                    ra = float(tr.get("runsAllowed") or 0)
                    gp0 = float(tr.get("gamesPlayed") or 0)
                    gp = max(gp0, 1.0)
                    p_rs, p_ra, p_gp = last.get(str(tid), (0.0, 0.0, 0.0))
                    n = gp0 + w * p_gp
                    pa = n * 38.0
                    # Lookup abbr via team endpoint or map
                    out[str(tid)] = {
                        "name": tr.get("team", {}).get("name", ""),
                        "rs_g": shrinkage((rs + w * p_rs) / max(n, 1.0), pa, LG_RUNS_TEAM, k_pa),
                        "ra_g": shrinkage((ra + w * p_ra) / max(n, 1.0), pa, LG_RUNS_TEAM, k_pa),
                        "games": gp,
                        "team_id": int(tid) if tid else None,
                    }
            # Also map abbreviations via MLB teams endpoint
            tj = http.get(f"{mlb_api.BASE}/teams", params={"sportId": 1, "season": self.season}, cache_seconds=86400)
            for t in tj.get("teams") or []:
                tid = str(t.get("id"))
                ab = config.norm_mlb(t.get("abbreviation") or "")
                if tid in out and ab:
                    out[ab] = out[tid]
        except Exception:
            pass
        self._team_stats = out
        return out

    def _pitcher_fip(self, pitcher_id: int | None) -> tuple[float, str]:
        """Fetch pitcher season FIP from bulk statsapi cache (with per-pitcher fallback), shrunk k=60 IP."""
        if not pitcher_id:
            return LG_FIP, "TBD"
        if self._pitcher_fips is None:
            now = mlb_api.pitcher_season_fip(self.season, k_shrink_ip=60.0, lg_fip=LG_FIP)
            last = mlb_api.pitcher_season_fip(self.season - 1, k_shrink_ip=60.0, lg_fip=LG_FIP)
            w = load_quant_defaults()["calibration"]["mlb_last_season_weight"]["pitcher"]
            self._pitcher_fips = {}
            for pid in {*now, *last}:
                a, b = now.get(pid) or {"ip": 0.0, "raw_fip": 0.0}, last.get(pid) or {"ip": 0.0, "raw_fip": 0.0}
                ip = a["ip"] + w * b["ip"]
                fip = (a["ip"] * a["raw_fip"] + w * b["ip"] * b["raw_fip"] + 60.0 * LG_FIP) / (ip + 60.0)
                self._pitcher_fips[pid] = {"name": a.get("name") or b.get("name"), "fip": round(fip, 3)}
        bulk = self._pitcher_fips.get(int(pitcher_id))
        if bulk:
            return float(bulk["fip"]), str(bulk.get("name") or "TBD")
        k_bf = load_quant_defaults()["weighting"]["shrinkage_k"]["MLB_starting_pitcher"]["k"]
        try:
            j = http.get(
                f"{mlb_api.BASE}/people/{pitcher_id}",
                params={"hydrate": f"stats(group=[pitching],type=[season],season={self.season})"},
                cache_seconds=3600,
            )
            person = (j.get("people") or [{}])[0]
            name = person.get("fullName", "TBD")
            stats_list = person.get("stats") or []
            for st in stats_list:
                splits = st.get("splits") or []
                if splits:
                    s = splits[0].get("stat") or {}
                    ip_str = str(s.get("inningsPitched") or "0")
                    parts = ip_str.split(".")
                    ip = int(parts[0]) + (int(parts[1]) / 3.0 if len(parts) > 1 else 0.0)
                    bf = float(s.get("battersFaced") or (ip * 4.2))
                    if ip >= 5.0:
                        hr = float(s.get("homeRuns") or 0)
                        bb = float(s.get("baseOnBalls") or 0)
                        hbp = float(s.get("hitBatsmen") or s.get("hitByPitch") or 0)
                        so = float(s.get("strikeOuts") or 0)
                        # Standard FIP constant ~3.15
                        raw_fip = (13.0 * hr + 3.0 * (bb + hbp) - 2.0 * so) / ip + 3.15
                        return shrinkage(raw_fip, bf, LG_FIP, k_bf), name
            return LG_FIP, name
        except Exception:
            return LG_FIP, "TBD"

    @staticmethod
    def _how(ts: dict, team: tuple, fip: tuple, name: tuple, platoon: tuple, tired: tuple, park: float, hfa: float, wp: dict) -> dict:
        """The steps in project_raw, one factor at a time, in runs. They multiply, so each is its average effect over every order."""
        import how
        L = LG_RUNS_TEAM; side = ("home", "away")
        def runs(on):
            v = lambda k, i, x, usual: x if f"{k}_{side[i]}" in on else usual
            allow = [.6 * v("starter", i, fip[i], LG_FIP) / LG_FIP * L + .4 * v("bullpen", i, team[i]["ra_g"], L) for i in (0, 1)]
            return [(v("attack", i, team[i]["rs_g"], L) * v("platoon", i, platoon[i], 1.) * allow[1 - i] / L + v("tiredpen", 1 - i, tired[1 - i], 0.)) * (park if "park" in on else 1.) for i in (0, 1)]
        keys = [f"{k}_{s}" for k in ("attack", "starter", "bullpen") for s in side] + [f"platoon_{side[i]}" for i in (0, 1) if platoon[i] != 1] + [f"tiredpen_{side[i]}" for i in (0, 1) if tired[i]] + ["park"]
        _, margin = how.fair(lambda on: (lambda r: r[0] - r[1])(runs(on)), keys); _, total = how.fair(lambda on: sum(runs(on)), keys)
        shift = total_shift("mlb", mlb_game_distribution(L, L)["mean_total"]); teams = {t["team_id"]: t for t in ts.values() if t.get("team_id")}; notes = {}
        for i, s in enumerate(side):
            t = team[i]; c = lambda k: {n: x[k] for n, x in teams.items()}; me = t.get("team_id")
            notes.update({f"attack_{s}": how.said(f"about {t['rs_g']:.1f} runs a game", how.place(c("rs_g"), me)), f"bullpen_{s}": how.said(f"team allows about {t['ra_g']:.1f} runs a game", how.place(c("ra_g"), me, False)),
                          f"starter_{s}": how.said("starter not named yet, so an average one" if name[i] == "TBD" else f"{name[i]}, {fip[i]:.2f} FIP against an average of {LG_FIP:.2f}"), f"platoon_{s}": how.said("how these hitters do against tonight's throwing hand"), f"tiredpen_{s}": how.said("heavy relief work over the last three days")})
        return {"pieces": margin + [("home", hfa)], "notes": {**notes, "park": how.said(f"this park raises or lowers scoring to {park:.0%} of normal"), "weather": how.said(str(wp.get("note") or "").rstrip("."))},
                "total": {"start": mlb_game_distribution(L + shift, L + shift)["mean_total"], "pieces": [(k, v * total_slope("mlb")) for k, v in total] + [("weather", wp["delta_runs"])]}}

    def project_raw(self, game: Game, ctx: GameContext) -> Projection:
        ts = self._load_team_stats()
        h_ab = config.norm_mlb(game.home.abbr)
        a_ab = config.norm_mlb(game.away.abbr)
        h_st = ts.get(h_ab) or ts.get(game.home.team_id) or {"rs_g": LG_RUNS_TEAM, "ra_g": LG_RUNS_TEAM, "games": 0}
        a_st = ts.get(a_ab) or ts.get(game.away.team_id) or {"rs_g": LG_RUNS_TEAM, "ra_g": LG_RUNS_TEAM, "games": 0}

        # Probable pitchers passed via ctx.extra (populated by run.py from MLB Stats API)
        hp_id = (ctx.extra or {}).get("home_pitcher_id")
        ap_id = (ctx.extra or {}).get("away_pitcher_id")
        h_fip, h_pname = self._pitcher_fip(hp_id)
        a_fip, a_pname = self._pitcher_fip(ap_id)
        if not hp_id:
            ctx.data_quality.mark_fallback("mlb_home_pitcher_tbd", 0.88)
        if not ap_id:
            ctx.data_quality.mark_fallback("mlb_away_pitcher_tbd", 0.88)
        ctx.data_quality.record_provenance(DataProvenance(
            source="mlb_stats_api",
            game_id=game.event_id,
            player_id=f"mlb:{hp_id}" if hp_id else None,
            confirmation_status="expected" if hp_id else "unconfirmed",
            fallback_status="none" if hp_id else "fallback_used",
            notes=[f"home_sp={h_pname}", f"away_sp={a_pname}"],
        ))

        # 3-component expected runs:
        # Offense (team RS/G) vs (Starter FIP ~60% of innings + Bullpen RA/G ~40% of innings)
        h_pitch_allow = 0.60 * (h_fip / LG_FIP) * LG_RUNS_TEAM + 0.40 * h_st["ra_g"]
        a_pitch_allow = 0.60 * (a_fip / LG_FIP) * LG_RUNS_TEAM + 0.40 * a_st["ra_g"]

        # Starter handedness vs team hitting splits (vl / vr OPS, damped 50%)
        if self._team_splits is None:
            self._team_splits = mlb_api.team_hitting_splits(self.season)
        h_platoon = 1.0
        a_platoon = 1.0
        if ap_id and h_st.get("team_id") in self._team_splits:
            ahand = mlb_api.pitcher_handedness(ap_id)
            sp = self._team_splits[h_st["team_id"]]
            if ahand in ("L", "R") and "vl" in sp and "vr" in sp:
                avg_ops = 0.28 * sp["vl"] + 0.72 * sp["vr"]
                key = "vl" if ahand == "L" else "vr"
                h_platoon = max(0.92, min(1.08, 1.0 + 0.50 * (sp[key] / max(avg_ops, 0.5) - 1.0)))
        if hp_id and a_st.get("team_id") in self._team_splits:
            hhand = mlb_api.pitcher_handedness(hp_id)
            sp = self._team_splits[a_st["team_id"]]
            if hhand in ("L", "R") and "vl" in sp and "vr" in sp:
                avg_ops = 0.28 * sp["vl"] + 0.72 * sp["vr"]
                key = "vl" if hhand == "L" else "vr"
                a_platoon = max(0.92, min(1.08, 1.0 + 0.50 * (sp[key] / max(avg_ops, 0.5) - 1.0)))

        # 1-3 day bullpen pitch-count fatigue (>120 relief pitches in prior 3 days penalizes defense)
        h_bp_p = float((ctx.extra or {}).get("home_bullpen_pitches_3d") or 0.0)
        a_bp_p = float((ctx.extra or {}).get("away_bullpen_pitches_3d") or 0.0)
        h_bp_pen = max(0.0, min(0.35, (h_bp_p - 120.0) * 0.0025)) if h_bp_p > 120.0 else 0.0
        a_bp_pen = max(0.0, min(0.35, (a_bp_p - 120.0) * 0.0025)) if a_bp_p > 120.0 else 0.0

        mu_h = LG_RUNS_TEAM * (h_st["rs_g"] / LG_RUNS_TEAM) * h_platoon * (a_pitch_allow / LG_RUNS_TEAM) + a_bp_pen
        mu_a = LG_RUNS_TEAM * (a_st["rs_g"] / LG_RUNS_TEAM) * a_platoon * (h_pitch_allow / LG_RUNS_TEAM) + h_bp_pen

        # Park Factor + Open-Meteo temp & wind vector
        wp = mlb_weather_and_park_delta(h_ab, ctx.weather)
        pf = wp["park_factor"]
        mu_h *= pf
        mu_a *= pf

        # HFA (+0.16 runs)
        hfa = 0.0 if game.neutral_site else config.SPORTS["mlb"].home_adv_pts
        mu_h += 0.5 * hfa
        mu_a -= 0.5 * hfa

        # Calibrate the total before weather, which the calibration games didn't include.
        shift = total_shift("mlb", mlb_game_distribution(max(1.8, min(9.5, mu_h)), max(1.8, min(9.5, mu_a)))["mean_total"])
        mu_h = max(1.8, min(9.5, mu_h + shift + 0.5 * wp["delta_runs"]))
        mu_a = max(1.8, min(9.5, mu_a + shift + 0.5 * wp["delta_runs"]))

        dist = mlb_game_distribution(mu_h, mu_a)
        try:
            research = research_inputs(game, ctx, self.season, h_st, a_st, mu_h, mu_a, h_bp_pen, a_bp_pen, pf, self._pitcher_fips or {})
        except Exception:
            research = {}
        if research.get("home_lineup") and research.get("away_lineup"):
            try:
                h, a = research["home_lineup"]["delta"], research["away_lineup"]["delta"]
                trial = mlb_game_distribution(max(1.8,min(9.5,mu_h+h)),max(1.8,min(9.5,mu_a+a)))
                research["confirmed_order_test"] = {"margin_delta":round(trial["mean_margin"]-dist["mean_margin"],5),
                                                    "total_delta":round(trial["mean_total"]-dist["mean_total"],5)}
            except Exception:
                pass
        breakdown = None
        try:      # an explanation must never cost us the projection
            breakdown = self._how(ts, (h_st, a_st), (h_fip, a_fip), (h_pname, a_pname), (h_platoon, a_platoon), (h_bp_pen, a_bp_pen), pf, hfa, wp)
        except Exception as e:
            print(f"MLB breakdown skipped: {type(e).__name__}")
        notes = [f"SP: {game.home.abbr} {h_pname} (FIP {h_fip:.2f}) vs {game.away.abbr} {a_pname} (FIP {a_fip:.2f})",
                 wp["note"]]

        return Projection(
            sport=game.sport,
            event_id=game.event_id,
            model_name=self.name,
            proj_margin_home=round(dist["mean_margin"], 3),
            proj_total=round(dist["mean_total"], 3),
            home_win_prob=round(dist["ml_home"], 4),
            proj_home_score=round(mu_h, 3),
            proj_away_score=round(mu_a, 3),
            sigma_total_mult=wp["sigma_total_mult"],
            confidence=round((min(1.0, min(h_st["games"], a_st["games"]) / 30.0) if h_st["games"] else 0.3) * ctx.data_quality.confidence_multiplier, 3),
            adjustments={
                "mlb_research": research,
                "how": breakdown,
                "pitching": {
                    game.home.abbr: {"pitcher": h_pname, "fip": round(h_fip, 2)},
                    game.away.abbr: {"pitcher": a_pname, "fip": round(a_fip, 2)},
                },
                "park_weather": wp,
                "shared_total": {"key": "weather", "delta": wp["delta_runs"]},      # final scores can't know today's weather, so the Elo half gets it too
                "hfa": hfa,
            },
            notes=notes,
            data_quality=ctx.data_quality.to_dict(),
        )
