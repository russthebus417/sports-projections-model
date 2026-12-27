"""Open-Meteo hourly forecasts (no key) at stadium coordinates."""
from __future__ import annotations

from datetime import datetime, timezone

import config
from data import http

URL = "https://api.open-meteo.com/v1/forecast"
HOURLY = ["temperature_2m", "apparent_temperature", "precipitation_probability", "precipitation",
          "snowfall", "wind_speed_10m", "wind_gusts_10m", "wind_direction_10m", "relative_humidity_2m"]


def forecast(lat: float, lon: float, days: int = 7) -> dict:
    return http.get(URL, params={
        "latitude": lat, "longitude": lon, "hourly": ",".join(HOURLY),
        "temperature_unit": "fahrenheit", "wind_speed_unit": "mph", "precipitation_unit": "inch",
        "timezone": "UTC", "forecast_days": days,
    }, cache_seconds=1800)


def at_time(fc: dict, when_utc: datetime) -> dict | None:
    """Hourly values nearest to kickoff (UTC)."""
    h = fc.get("hourly") or {}
    times = h.get("time") or []
    if not times:
        return None
    target = when_utc.astimezone(timezone.utc).replace(tzinfo=None)
    best, best_d = None, None
    for i, t in enumerate(times):
        d = abs((datetime.fromisoformat(t) - target).total_seconds())
        if best_d is None or d < best_d:
            best, best_d = i, d
    if best is None or best_d > 3 * 3600:
        return None   # outside forecast horizon
    out = {"time_utc": times[best]}
    for k in HOURLY:
        vals = h.get(k) or []
        out[k] = vals[best] if best < len(vals) else None
    rain = [x for x in (h.get("precipitation") or [])[best:best + 4] if x is not None]
    out["precipitation_4h"] = round(sum(rain), 3) if rain else None      # kickoff to the final whistle
    return out


def game_weather(sport: str, home_abbr: str, when_utc: datetime, neutral_site: bool = False) -> dict | None:
    """Weather at the home venue for outdoor sports. Returns None for domes / unknown venues."""
    venues = config.STADIUMS.get(sport)
    if not venues or neutral_site:
        return None
    v = venues.get(home_abbr)
    if v is None:
        return None
    if v.roof == "dome":
        return {"venue": v.name, "roof": v.roof, "indoor": True}
    w = at_time(forecast(v.lat, v.lon), when_utc)
    if w is None:
        return {"venue": v.name, "roof": v.roof, "indoor": False, "note": "outside forecast horizon"}
    w.update(venue=v.name, roof=v.roof, indoor=False)
    return w
