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
    """What the weather adds to an NFL total, and how much wider the spread of results gets.

    Fitted on kickoff-hour wind and four-hour rain for 2006-19 (research/final_fit.py), then checked on 2020-26: it beat the older, gentler
    rule on games it had never seen, with measured weather and with the forecast. Cold and heat added nothing once wind and rain were in.
    "calm" is what a still, dry or indoor game gains, because average scoring already includes the windy ones.
    Returns {delta_total, sigma_total_mult, applied, note}.
    """
    cfg = load_quant_defaults()["weather"]["NFL"]; roof = (weather or {}).get("roof", "open")
    if not weather:
        return {"delta_total": 0.0, "sigma_total_mult": 1.0, "applied": False, "note": "no forecast"}
    if weather.get("indoor") or roof in ("dome", "retractable", "canopy"):
        return {"delta_total": cfg["calm"], "sigma_total_mult": 1.0, "applied": True, "note": "indoors, or the roof is likely closed" if roof == "retractable" else "indoors, so no wind or rain"}
    wind = weather.get("wind_speed_10m")
    if wind is None:
        return {"delta_total": 0.0, "sigma_total_mult": 1.0, "applied": False, "note": "no forecast"}
    wind = float(wind); rain = weather.get("precipitation_4h"); rain = min(cfg["rain_cap_in"], float(weather.get("precipitation") or 0.0) if rain is None else float(rain))
    delta = cfg["calm"] + cfg["b_wind_per_mph"] * max(0.0, wind - cfg["wind_threshold_mph"]) + cfg["b_rain_per_inch"] * rain
    note = f"{wind:.0f} mph wind" + (f" and {rain:.2f} inches of rain" if rain >= 0.01 else ", dry") + " in the forecast"
    return {"delta_total": round(max(cfg["largest"], delta), 2), "sigma_total_mult": round(1.0 + max(0.0, wind - cfg["sigma_from_mph"]) * cfg["sigma_wind_growth"], 4), "applied": True, "note": note}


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
