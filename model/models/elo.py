"""Independent Walk-Forward Elo / MOV State-Space Rating Engine (Model B).

Genuinely independent of Model A's efficiency/EPA/xG/NetRtg ratings:
  - Uses ONLY completed game final scores, dates, and home/away site.
  - Updates strictly walk-forward (predict before game, update only after game finishes).
  - Includes FiveThirtyEight-style diminishing-returns MOV multiplier with
    autocorrelation damping, sport-specific HFA, and season regression to 1500.
  - Also maintains an independent exponentially-weighted scoring total state-space
    (off_pts, def_pts, lg_avg_pts) purely from final scores so Model B produces
    independent ML, spread, and total probabilities for all 4 sports.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from models.distributions import (
    clip_prob,
    game_pmfs,
    mlb_game_distribution,
    nhl_game_distribution,
)


@dataclass(frozen=True)
class EloConfig:
    sport: str
    k_factor: float
    hfa_elo: float
    elo_per_unit: float       # Elo points per 1 margin unit (pt / goal / run)
    season_regress: float     # fraction regressed toward 1500 between seasons
    total_alpha: float        # EWMA decay for scoring total state-space
    lg_team_score_prior: float
    mov_denom_base: float
    mov_denom_slope: float


ELO_CONFIGS: dict[str, EloConfig] = {
    "nfl": EloConfig(
        sport="nfl", k_factor=20.0, hfa_elo=45.0, elo_per_unit=25.0,
        season_regress=0.33, total_alpha=0.14, lg_team_score_prior=22.5,
        mov_denom_base=2.2, mov_denom_slope=0.001,
    ),
    "nba": EloConfig(
        sport="nba", k_factor=20.0, hfa_elo=42.0, elo_per_unit=28.0,
        season_regress=0.25, total_alpha=0.09, lg_team_score_prior=115.0,
        mov_denom_base=7.5, mov_denom_slope=0.006,
    ),
    "nhl": EloConfig(
        sport="nhl", k_factor=6.0, hfa_elo=20.0, elo_per_unit=210.0,
        season_regress=0.33, total_alpha=0.06, lg_team_score_prior=3.05,
        mov_denom_base=1.8, mov_denom_slope=0.0015,
    ),
    "mlb": EloConfig(
        sport="mlb", k_factor=4.0, hfa_elo=18.0, elo_per_unit=155.0,
        season_regress=0.33, total_alpha=0.04, lg_team_score_prior=4.42,
        mov_denom_base=2.2, mov_denom_slope=0.0015,
    ),
}


class EloRatingEngine:
    """Strictly walk-forward Elo + scoring-total state-space model (Model B)."""

    def __init__(self, sport: str, cfg: EloConfig | None = None):
        sp = sport.lower()
        if sp not in ELO_CONFIGS and cfg is None:
            raise ValueError(f"Unsupported Elo sport: {sport}")
        self.sport = sp
        self.cfg = cfg or ELO_CONFIGS[sp]
        self.ratings: dict[str, float] = {}
        self.games_played: dict[str, int] = {}
        # Independent total state-space (team offensive & defensive scoring deviations)
        self.off_dev: dict[str, float] = {}
        self.def_dev: dict[str, float] = {}
        self.lg_team_score: float = self.cfg.lg_team_score_prior
        self.n_league_games: int = 0
        self.last_season: int | None = None

    def get_rating(self, team: str) -> float:
        return self.ratings.get(team, 1500.0)

    def regress_for_new_season(self, season: int) -> None:
        """Apply offseason regression toward 1500 when season advances."""
        if self.last_season is not None and season > self.last_season:
            r = self.cfg.season_regress
            for t in list(self.ratings.keys()):
                self.ratings[t] = (1.0 - r) * self.ratings[t] + r * 1500.0
                self.off_dev[t] = (1.0 - 0.5) * self.off_dev.get(t, 0.0)
                self.def_dev[t] = (1.0 - 0.5) * self.def_dev.get(t, 0.0)
        self.last_season = season

    def predict(
        self,
        home: str,
        away: str,
        *,
        neutral: bool = False,
        player_margin_delta: float = 0.0,
        player_total_delta: float = 0.0,
        park_factor: float = 1.0,
    ) -> dict[str, Any]:
        """Predict game margin, total, win prob, and discrete PMFs strictly from prior state."""
        rh = self.get_rating(home)
        ra = self.get_rating(away)
        hfa = 0.0 if neutral else self.cfg.hfa_elo
        elo_diff = (rh - ra) + hfa

        # Pure Elo win prob + margin
        elo_margin = elo_diff / self.cfg.elo_per_unit + player_margin_delta
        # Independent total state-space
        base_lg = self.lg_team_score
        h_off = self.off_dev.get(home, 0.0)
        h_def = self.def_dev.get(home, 0.0)
        a_off = self.off_dev.get(away, 0.0)
        a_def = self.def_dev.get(away, 0.0)
        # Regress deviations slightly toward 0 for out-of-sample stability
        proj_h_score = (base_lg + 0.65 * (h_off + a_def)) * park_factor + 0.5 * player_total_delta
        proj_a_score = (base_lg + 0.65 * (a_off + h_def)) * park_factor + 0.5 * player_total_delta
        proj_total = proj_h_score + proj_a_score
        total_parts = {"start": 2 * base_lg, "pieces": [("attack_home", 0.65 * h_off), ("attack_away", 0.65 * a_off), ("defense_home", 0.65 * h_def), ("defense_away", 0.65 * a_def),
                                                       ("park", (park_factor - 1.0) * (2 * base_lg + 0.65 * (h_off + h_def + a_off + a_def)))]}      # for the breakdown on the site

        if self.sport == "nhl":
            # Split total into regulation team rates consistent with elo_margin
            # Regulation total is ~0.35 goals less than final (OT/SO + EN adds ~0.35)
            reg_tot = max(3.6, min(8.2, proj_total - 0.35)); usual = 0.5 * (2 * base_lg - 0.35)
            total_parts["start"] = nhl_game_distribution(usual, usual)["mean_total"]
            mu_h = max(1.1, min(4.8, 0.5 * (reg_tot + elo_margin)))
            mu_a = max(1.1, min(4.8, 0.5 * (reg_tot - elo_margin)))
            dist = nhl_game_distribution(mu_h, mu_a)
            p_elo = 1.0 / (1.0 + 10.0 ** (-(elo_diff + player_margin_delta * self.cfg.elo_per_unit) / 400.0))
            p_hw = clip_prob(0.5 * dist["ml_home"] + 0.5 * p_elo)
            return {
                "proj_margin": dist["mean_margin"],
                "proj_total": dist["mean_total"],
                "home_win_prob": p_hw,
                "margin_pmf": dist["margin_pmf"],
                "total_pmf": dist["total_pmf"],
                "elo_home": rh,
                "elo_away": ra,
                "elo_diff": elo_diff,
                "total_parts": total_parts,
            }

        if self.sport == "mlb":
            # Extra innings adds ~0.18 runs to total on average
            reg_tot = max(5.5, min(14.5, proj_total - 0.18)); usual = 0.5 * (2 * base_lg - 0.18)
            total_parts["start"] = mlb_game_distribution(usual, usual)["mean_total"]
            mu_h = max(1.6, min(8.0, 0.5 * (reg_tot + elo_margin)))
            mu_a = max(1.6, min(8.0, 0.5 * (reg_tot - elo_margin)))
            dist = mlb_game_distribution(mu_h, mu_a)
            p_elo = 1.0 / (1.0 + 10.0 ** (-(elo_diff + player_margin_delta * self.cfg.elo_per_unit) / 400.0))
            p_hw = clip_prob(0.5 * dist["ml_home"] + 0.5 * p_elo)
            return {
                "proj_margin": dist["mean_margin"],
                "proj_total": dist["mean_total"],
                "home_win_prob": p_hw,
                "margin_pmf": dist["margin_pmf"],
                "total_pmf": dist["total_pmf"],
                "elo_home": rh,
                "elo_away": ra,
                "elo_diff": elo_diff,
                "total_parts": total_parts,
            }

        # NFL & NBA: discrete normal PMFs + pure Elo ML blend
        if self.sport == "nfl":
            proj_total = max(30.0, min(65.0, proj_total))
        elif self.sport == "nba":
            proj_total = max(195.0, min(260.0, proj_total))

        pmfs = game_pmfs(self.sport, elo_margin, proj_total)
        p_elo = 1.0 / (1.0 + 10.0 ** (-(elo_diff + player_margin_delta * self.cfg.elo_per_unit) / 400.0))
        p_hw = clip_prob(0.5 * pmfs["ml_home"] + 0.5 * p_elo)
        return {
            "proj_margin": elo_margin,
            "proj_total": proj_total,
            "home_win_prob": p_hw,
            "margin_pmf": pmfs["margin_pmf"],
            "total_pmf": pmfs["total_pmf"],
            "elo_home": rh,
            "elo_away": ra,
            "elo_diff": elo_diff,
            "total_parts": total_parts,
        }

    def update(
        self,
        home: str,
        away: str,
        home_score: float,
        away_score: float,
        *,
        neutral: bool = False,
        season: int | None = None,
        scoring_park_factor: float = 1.0,
    ) -> None:
        """Ingest one completed game into Elo + total state-space (strictly post-game)."""
        if not math.isfinite(scoring_park_factor) or not 0.5 <= scoring_park_factor <= 1.5:
            raise ValueError("invalid scoring park factor")
        if season is not None:
            self.regress_for_new_season(season)

        rh = self.get_rating(home)
        ra = self.get_rating(away)
        hfa = 0.0 if neutral else self.cfg.hfa_elo
        elo_diff = (rh - ra) + hfa
        exp_h = 1.0 / (1.0 + 10.0 ** (-elo_diff / 400.0))

        margin = float(home_score) - float(away_score)
        if margin > 0:
            s_h = 1.0
            win_diff = elo_diff
        elif margin < 0:
            s_h = 0.0
            win_diff = -elo_diff
        else:
            s_h = 0.5
            win_diff = 0.0

        # FiveThirtyEight MOV multiplier with autocorrelation damping
        mov_mult = math.log(abs(margin) + 1.0) * (
            self.cfg.mov_denom_base / (max(0.5, win_diff * self.cfg.mov_denom_slope + self.cfg.mov_denom_base))
        )
        if margin == 0:
            mov_mult = 1.0
        delta = self.cfg.k_factor * mov_mult * (s_h - exp_h)

        self.ratings[home] = rh + delta
        self.ratings[away] = ra - delta
        self.games_played[home] = self.games_played.get(home, 0) + 1
        self.games_played[away] = self.games_played.get(away, 0) + 1

        # Update independent total state-space
        self.n_league_games += 1
        alpha_lg = min(0.05, 1.0 / (self.n_league_games + 20.0))
        # Only the scoring EWMA is park-neutralized; actual winners and Elo MOV stay intact.
        neutral_h = float(home_score) / scoring_park_factor
        neutral_a = float(away_score) / scoring_park_factor
        game_team_avg = 0.5 * (neutral_h + neutral_a)
        self.lg_team_score = (1.0 - alpha_lg) * self.lg_team_score + alpha_lg * game_team_avg

        a = self.cfg.total_alpha
        h_off = self.off_dev.get(home, 0.0)
        h_def = self.def_dev.get(home, 0.0)
        a_off = self.off_dev.get(away, 0.0)
        a_def = self.def_dev.get(away, 0.0)

        exp_hs = self.lg_team_score + 0.65 * (h_off + a_def)
        exp_as = self.lg_team_score + 0.65 * (a_off + h_def)
        err_h = neutral_h - exp_hs
        err_a = neutral_a - exp_as

        self.off_dev[home] = h_off + a * err_h
        self.def_dev[away] = a_def + a * err_h
        self.off_dev[away] = a_off + a * err_a
        self.def_dev[home] = h_def + a * err_a
