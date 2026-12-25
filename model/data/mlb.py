"""Official MLB Stats API (statsapi.mlb.com), no key."""
from __future__ import annotations

from data import http

BASE = "https://statsapi.mlb.com/api/v1"


def schedule(date: str | None = None, start: str | None = None, end: str | None = None,
             hydrate: str = "probablePitcher,venue,weather") -> dict:
    params: dict = {"sportId": 1, "hydrate": hydrate}
    if date:
        params["date"] = date
    if start and end:
        params.update(startDate=start, endDate=end)
    return http.get(f"{BASE}/schedule", params=params)


def games_on(date: str) -> list[dict]:
    j = schedule(date)
    return [g for d in j.get("dates", []) for g in d.get("games", [])]


def next_game_date(start: str, end: str) -> str | None:
    j = schedule(start=start, end=end, hydrate="venue")
    ds = [d["date"] for d in j.get("dates", []) if d.get("games")]
    return ds[0] if ds else None


def standings(season: int) -> dict:
    return http.get(f"{BASE}/standings", params={"leagueId": "103,104", "season": season})


def compute_fip(hr: float, bb: float, hbp: float, k: float, ip: float, constant: float = 3.15) -> float:
    """Standard Fielding Independent Pitching: ((13*HR + 3*(BB+HBP) - 2*K) / IP) + C."""
    if ip <= 0.1:
        return 4.15
    return ((13.0 * hr + 3.0 * (bb + hbp) - 2.0 * k) / ip) + constant


def parse_ip(ip_val) -> float:
    """Convert MLB innings-pitched string like '6.2' (6 and 2/3) to float 6.6667."""
    if ip_val is None:
        return 0.0
    s = str(ip_val).strip()
    if not s:
        return 0.0
    try:
        if "." in s:
            whole, frac = s.split(".", 1)
            outs = int(frac[0]) if frac and frac[0].isdigit() else 0
            return float(int(whole)) + outs / 3.0
        return float(s)
    except ValueError:
        return 0.0


def pitcher_season_fip(season: int, *, k_shrink_ip: float = 60.0, lg_fip: float = 4.15) -> dict[int, dict]:
    """Fetch MLB Stats API season pitching stats and compute shrunk FIP per pitcher_id."""
    try:
        j = http.get(
            f"{BASE}/stats",
            params={
                "stats": "season",
                "group": "pitching",
                "season": season,
                "sportIds": 1,
                "playerPool": "ALL",
                "limit": 1500,
            },
            cache_seconds=3600,
        )
    except Exception:
        return {}
    out: dict[int, dict] = {}
    for st in j.get("stats", []):
        for sp in st.get("splits", []):
            pid = (sp.get("player") or {}).get("id")
            if not pid:
                continue
            s = sp.get("stat") or {}
            ip = parse_ip(s.get("inningsPitched"))
            hr = float(s.get("homeRuns") or 0.0)
            bb = float(s.get("baseOnBalls") or 0.0)
            hbp = float(s.get("hitBatsmen") or 0.0)
            k = float(s.get("strikeOuts") or 0.0)
            raw_fip = compute_fip(hr, bb, hbp, k, ip)
            shrunk_fip = (ip * raw_fip + k_shrink_ip * lg_fip) / (ip + k_shrink_ip)
            out[int(pid)] = {
                "name": (sp.get("player") or {}).get("fullName", ""),
                "ip": round(ip, 2),
                "raw_fip": round(raw_fip, 3),
                "fip": round(shrunk_fip, 3),
                "gs": int(s.get("gamesStarted") or 0),
                "k9": round(9.0 * k / max(ip, 1.0), 2),
                "bb9": round(9.0 * bb / max(ip, 1.0), 2),
            }
    return out


def pitcher_handedness(pitcher_id: int) -> str | None:
    """Return 'L' or 'R' for a pitcher via MLB Stats API people endpoint (cached)."""
    try:
        j = http.get(f"{BASE}/people/{int(pitcher_id)}", cache_seconds=86400)
        people = j.get("people") or []
        if people:
            return (people[0].get("pitchHand") or {}).get("code")
    except Exception:
        return None
    return None


def team_hitting_splits(season: int) -> dict[int, dict[str, float]]:
    """Return team hitting OPS vs LHP ('vl') and RHP ('vr') keyed by MLB team_id."""
    out: dict[int, dict[str, float]] = {}
    for code in ("vl", "vr"):
        try:
            j = http.get(
                f"{BASE}/teams/stats",
                params={"stats": "statSplits", "group": "hitting", "season": season, "sportIds": 1, "sitCodes": code},
                cache_seconds=3600,
            )
            for st in j.get("stats", []):
                for sp in st.get("splits", []):
                    tid = (sp.get("team") or {}).get("id")
                    ops = float((sp.get("stat") or {}).get("ops") or 0.720)
                    if tid:
                        out.setdefault(int(tid), {})[code] = ops
        except Exception:
            continue
    return out


def boxscore(game_pk: int) -> dict:
    """Fetch MLB Stats API game boxscore (cached 24h for completed games)."""
    return http.get(f"{BASE}/game/{int(game_pk)}/boxscore", cache_seconds=86400)
