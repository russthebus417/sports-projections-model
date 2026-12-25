"""Shared injury status normalization, outdoor weather delta, and line-movement hooks."""
from __future__ import annotations

import math

import config
from data.types import Game
from models.base import Adjustment, GameContext, Projection
from models.distributions import load_quant_defaults


def injury_miss_prob(status: str | None) -> float:
    """Map ESPN/league injury status to missing probability (quant_defaults.json)."""
    if not status:
        return 0.0
    icfg = load_quant_defaults()["injuries"]
    s_raw = status.strip()
    mapped = icfg["scaffold_status_map"].get(s_raw, s_raw.lower().replace("-", "_").replace(" ", "_"))
    return float(icfg["missing_probability_by_status"].get(mapped, 0.0))


def nfl_weather_delta(weather: dict | None) -> dict:
    """Compute NFL outdoor weather total adjustment and total-sigma multiplier.

    Follows quant_spec Section 3.5 + research-brief.md wind thresholds (>15 / >20 mph).
    Returns {delta_total, sigma_total_mult, applied, note}.
    """
    if not weather or weather.get("indoor") or weather.get("roof") == "dome":
        return {"delta_total": 0.0, "sigma_total_mult": 1.0, "applied": False, "note": "indoor/dome"}
    roof = weather.get("roof", "open")
    if roof == "retractable":
        # Retractable roofs are typically closed in bad weather; treat as indoor unless explicitly open
        return {"delta_total": 0.0, "sigma_total_mult": 1.0, "applied": False, "note": "retractable (assumed closed)"}

    wcfg = load_quant_defaults()["weather"]
    ncfg = wcfg["NFL"]
    canopy = roof == "canopy"
    wind = float(weather.get("wind_speed_10m") or 0.0)
    if canopy:
        wind *= wcfg["canopy_wind_factor"]
    temp = weather.get("temperature_2m")
    precip_in = float(weather.get("precipitation") or 0.0)
    precip_prob = float(weather.get("precipitation_probability") or 0.0)
    snow = float(weather.get("snowfall") or 0.0)

    delta = 0.0
    notes = []
    # Wind above threshold (10 mph base, steeper >15 / >20 mph per research-brief)
    w_thr = ncfg["wind_threshold_mph"]
    if wind > w_thr:
        dw = (wind - w_thr) * ncfg["b_wind_per_mph"]
        if wind > 15.0:
            dw -= 0.15 * (wind - 15.0)
        if wind > 20.0:
            dw -= 0.20 * (wind - 20.0)
        delta += dw
        notes.append(f"wind {wind:.0f}mph ({dw:+.1f})")

    # Temperature relative to 60F (cold penalty < 20F extra)
    if temp is not None:
        t = float(temp)
        dt = (t - ncfg["temp_ref_f"]) * ncfg["b_temp_per_f"]
        if t < 20.0:
            dt -= 0.8
        delta += dt
        if abs(dt) >= 0.4:
            notes.append(f"temp {t:.0f}F ({dt:+.1f})")

    # Precipitation / snow (skip on canopy like SoFi)
    if not (canopy and wcfg["canopy_skip_precipitation"]):
        if snow > 0.05:
            delta += ncfg["b_snow"]
            notes.append(f"snow ({ncfg['b_snow']:+.1f})")
        elif precip_in > 0.02 or precip_prob >= 60.0:
            p_idx = min(3.0, max(1.0, precip_in * 10.0)) if precip_in > 0.02 else 1.0
            dp = p_idx * ncfg["b_precip_index"]
            delta += dp
            notes.append(f"rain ({dp:+.1f})")

    delta = max(-9.0, min(2.0, delta))
    sigma_mult = 1.0 + max(0.0, wind - w_thr) * ncfg["sigma_wind_growth"]
    return {
        "delta_total": round(delta, 2),
        "sigma_total_mult": round(sigma_mult, 4),
        "applied": True,
        "note": ", ".join(notes) if notes else "mild outdoor",
    }


def mlb_weather_and_park_delta(home_abbr: str, weather: dict | None) -> dict:
    """Compute MLB 3-year Statcast Park Factor + Open-Meteo temp & wind vector delta."""
    abbr = config.norm_mlb(home_abbr)
    pf, cf_az = config.MLB_PARK_FACTORS.get(abbr, (1.0, 45.0))
    if not weather or weather.get("indoor") or weather.get("roof") in ("dome", "retractable"):
        return {"park_factor": pf, "delta_runs": 0.0, "sigma_total_mult": 1.0,
                "note": f"PF={pf:.2f}, indoor/retractable"}

    mcfg = load_quant_defaults()["weather"]["MLB"]
    temp = weather.get("temperature_2m")
    wind = float(weather.get("wind_speed_10m") or 0.0)
    wind_dir = weather.get("wind_direction_10m")  # meteorological: direction wind blows FROM
    precip_in = float(weather.get("precipitation") or 0.0)

    delta = 0.0
    notes = [f"PF={pf:.2f}"]
    if temp is not None:
        dt = (float(temp) - mcfg["temp_ref_f"]) * mcfg["b_temp_per_f"]
        delta += dt
        if abs(dt) >= 0.15:
            notes.append(f"temp {float(temp):.0f}F ({dt:+.2f})")

    # Wind vector along CF azimuth: blowing FROM (cf_az + 180) means blowing STRAIGHT OUT to CF
    if wind > mcfg["wind_threshold_mph"] and wind_dir is not None:
        blowing_to = (float(wind_dir) + 180.0) % 360.0
        angle_rad = math.radians(blowing_to - cf_az)
        out_component = wind * math.cos(angle_rad)  # >0 blowing out, <0 blowing in
        eff = max(0.0, abs(out_component) - mcfg["wind_threshold_mph"])
        dw = eff * (mcfg["b_wind_out_per_mph"] if out_component >= 0 else mcfg["b_wind_in_per_mph"])
        delta += dw
        if abs(dw) >= 0.15:
            notes.append(f"wind {'out' if out_component >= 0 else 'in'} {abs(out_component):.0f}mph ({dw:+.2f})")

    if precip_in > 0.02:
        delta += mcfg["b_precip_index"]
        notes.append("rain")

    delta = max(-2.5, min(2.5, delta))
    sigma_mult = 1.0 + max(0.0, wind - mcfg["wind_threshold_mph"]) * mcfg["sigma_wind_growth"]
    return {
        "park_factor": pf,
        "delta_runs": round(delta, 3),
        "sigma_total_mult": round(sigma_mult, 4),
        "note": ", ".join(notes),
    }


class InjuryAdjustment(Adjustment):
    """Records structured injury summary on projection (sport engines apply pre-distribution deltas)."""
    name = "injuries"

    def apply(self, game: Game, ctx: GameContext, proj: Projection) -> Projection:
        if self.name in proj.adjustments:
            return proj
        summary = {}
        for abbr in (game.home.abbr, game.away.abbr):
            inj = ctx.injuries.get(abbr, [])
            summary[abbr] = {
                "listed": len(inj),
                "out": sum(1 for i in inj if injury_miss_prob(i.get("status")) >= 0.99),
                "doubtful": sum(1 for i in inj if 0.7 <= injury_miss_prob(i.get("status")) < 0.99),
                "questionable": sum(1 for i in inj if 0.4 <= injury_miss_prob(i.get("status")) < 0.7),
            }
        proj.adjustments[self.name] = summary
        return proj


class WeatherAdjustment(Adjustment):
    """Records structured weather summary on projection."""
    name = "weather"

    def apply(self, game: Game, ctx: GameContext, proj: Projection) -> Projection:
        if self.name in proj.adjustments:
            return proj
        if ctx.weather:
            proj.adjustments[self.name] = {k: ctx.weather.get(k) for k in
                ("venue", "roof", "temperature_2m", "wind_speed_10m", "wind_gusts_10m",
                 "precipitation_probability", "indoor")}
        return proj


class TrendAdjustment(Adjustment):
    """Records market line movement (open -> current) as a diagnostic trend signal."""
    name = "trends"

    def apply(self, game: Game, ctx: GameContext, proj: Projection) -> Projection:
        line = game.primary_line
        if line:
            sm = (None if line.spread_home is None or line.open_spread_home is None
                  else round(line.spread_home - line.open_spread_home, 2))
            tm = (None if line.total is None or line.open_total is None
                  else round(line.total - line.open_total, 2))
            proj.adjustments[self.name] = {
                "spread_move_from_open": sm,
                "total_move_from_open": tm,
            }
        return proj
