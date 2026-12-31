"""UFC pregame projections, free odds ingestion, bout grading, and fighter pages.

Uses free public feeds only:
- ESPN MMA UFC scoreboard (upcoming lookahead + recent completed cards)
- ESPN Core UFC event/competition odds (DraftKings/ESPN lines & round totals)
- ESPN Core MMA athlete profiles & career statistics
- Action Network UFC scoreboard (multi-book moneylines & round totals + fallback headshots)

Follows the same isolated merge pattern as college.py so an off-week or feed blip
never blocks pro or college projections.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
import json
import math
from pathlib import Path
import re
import statistics
import unicodedata
from zoneinfo import ZoneInfo

import config
import dashboard
import how
import pregame
from data import espn, http, multibook_free
from data.types import MarketLine
from markets import odds as market_odds

ET = ZoneInfo(config.LOCAL_TZ)
SPORT = "ufc"
MODEL_VERSION = "ufc_fighter_v1"
UFC_WEIGHT = 0.15
MAX_AGE = 240.0
LOOKBACK_DAYS = 21
LOOKAHEAD_DAYS = 35
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36"
    )
}
ESPN_SCOREBOARD = f"{espn.SITE}/mma/ufc/scoreboard"
ESPN_CORE_BASE = "https://sports.core.api.espn.com/v2/sports/mma"
ACTION_UFC_URL = "https://api.actionnetwork.com/web/v2/scoreboard/ufc"
ACTION_BOOK_IDS = "15,30,68,69,71,75,79,123"
ESPN_HEADSHOT_TMPL = "https://a.espncdn.com/i/headshots/mma/players/full/{id}.png"

# Baseline expected elapsed rounds by weight class for a 3-round bout (5-rounders scale up).
WEIGHT_CLASS_ROUNDS_3 = {
    "heavyweight": 1.85,
    "light heavyweight": 2.05,
    "middleweight": 2.20,
    "welterweight": 2.30,
    "lightweight": 2.32,
    "featherweight": 2.40,
    "bantamweight": 2.45,
    "flyweight": 2.52,
    "women's bantamweight": 2.55,
    "women's flyweight": 2.60,
    "women's strawweight": 2.65,
}


def when(raw: str | None) -> datetime:
    if not raw:
        return datetime.now(timezone.utc)
    return datetime.fromisoformat(str(raw).replace("Z", "+00:00")).astimezone(timezone.utc)


def finite(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def norm_name(name: str | None) -> str:
    s = re.sub(r"[^a-z0-9]+", " ", str(name or "").lower()).strip()
    return re.sub(r"\s+", " ", s)


def fighter_abbr(full_name: str, taken: set[str] | None = None) -> str:
    """Short readable fighter label (uppercase surname, disambiguated if needed)."""
    ascii_name = unicodedata.normalize("NFKD", str(full_name or "")).encode("ascii", "ignore").decode("ascii")
    parts = [p for p in re.split(r"\s+", ascii_name.strip()) if p]
    if not parts:
        return "TBD"
    last = re.sub(r"[^A-Za-z0-9'-]", "", parts[-1]).upper()
    if len(parts) >= 2 and last in ("JR", "JR.", "SR", "SR.", "II", "III", "IV"):
        last = re.sub(r"[^A-Za-z0-9'-]", "", parts[-2]).upper()
    base = last[:10] or "TBD"
    if taken is None or base not in taken:
        if taken is not None:
            taken.add(base)
        return base
    first_init = re.sub(r"[^A-Za-z0-9]", "", parts[0])[:1].upper()
    cand = f"{first_init}.{base}"[:10] if first_init else f"{base}2"[:10]
    i = 2
    while cand in taken:
        cand = f"{base[:8]}{i}"
        i += 1
    taken.add(cand)
    return cand


def parse_record(rec: str | None) -> tuple[int, int, int]:
    """Parse W-L-D record string such as '19-5-0' or '29-8'."""
    m = re.match(r"^\s*(\d+)\s*-\s*(\d+)(?:\s*-\s*(\d+))?", str(rec or ""))
    if not m:
        return 0, 0, 0
    return int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)


def parse_clock_seconds(clock: str | None) -> int:
    m = re.match(r"^\s*(\d+):(\d{1,2})\s*$", str(clock or ""))
    if not m:
        return 0
    return int(m.group(1)) * 60 + int(m.group(2))


def elapsed_rounds(period: int | None, clock: str | None, scheduled_rounds: int = 3) -> float | None:
    """Compute elapsed rounds for round-total grading (each MMA round = 5:00 = 300s).

    Example: Round 1 at 0:58 -> 0.19 rounds (Under 1.5 / 2.5).
    Round 3 at 3:00 -> 2.60 rounds (Over 2.5).
    Full 3-round decision (period=3, clock=5:00) -> 3.00 rounds.
    """
    if not isinstance(period, int) or period <= 0:
        return None
    sec = parse_clock_seconds(clock)
    if sec <= 0:
        # ESPN sometimes reports clock 0 or 5:00 on decisions; cap at full round when period == scheduled
        if period >= scheduled_rounds:
            return float(scheduled_rounds)
        return round(float(period) - 0.5, 2)
    sec = min(sec, 300)
    return round((period - 1) + sec / 300.0, 2)


def parse_american(val) -> int | None:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)) and math.isfinite(val):
        iv = int(round(val))
        return iv if abs(iv) >= 100 else None
    s = str(val).strip().upper()
    if s in ("EVEN", "EV", "PK", "PICK"):
        return 100
    m = re.match(r"^([+-]?\d+)", s)
    if not m:
        return None
    iv = int(m.group(1))
    return iv if abs(iv) >= 100 else None


def american_to_prob(price: int | None) -> float | None:
    if price is None or abs(price) < 100:
        return None
    return (-price / (-price + 100.0)) if price < 0 else (100.0 / (price + 100.0))


def logit_mean(probs: list[float]) -> float | None:
    valid = [min(1 - 1e-5, max(1e-5, p)) for p in probs if finite(p) and 0 < p < 1]
    if not valid:
        return None
    mean_l = sum(math.log(p / (1.0 - p)) for p in valid) / len(valid)
    return 1.0 / (1.0 + math.exp(-mean_l))


def two_sided(books: list[dict]) -> list[tuple[str, float | None, float]]:
    """Extract (book_name, line, no_vig_prob_a) from dashboard._book_quotes rows."""
    out = []
    for b in books:
        qa = b.get("a") or {}
        qb = b.get("b") or {}
        pa = american_to_prob(qa.get("price") if isinstance(qa, dict) else b.get("price_a"))
        pb = american_to_prob(qb.get("price") if isinstance(qb, dict) else b.get("price_b"))
        if pa is None or pb is None or (pa + pb) <= 0:
            continue
        line = qa.get("line") if isinstance(qa, dict) else b.get("line")
        out.append((b.get("book") or b.get("book_display") or "book", line, pa / (pa + pb)))
    return out


# ---------- Free Feed Fetchers ----------
def fetch_scoreboard(start_day: date, end_day: date) -> list[dict]:
    """Fetch UFC events and bouts from ESPN MMA scoreboard for a date range."""
    date_param = f"{start_day.strftime('%Y%m%d')}-{end_day.strftime('%Y%m%d')}"
    raw = http.get(
        ESPN_SCOREBOARD,
        params={"dates": date_param},
        headers=HEADERS,
        timeout=12,
        cache_seconds=300,
    )
    return parse_espn_scoreboard(raw)


def parse_espn_scoreboard(raw: dict) -> list[dict]:
    """Parse ESPN MMA scoreboard JSON into normalized bout dicts."""
    bouts = []
    for ev in (raw or {}).get("events") or []:
        ev_id = str(ev.get("id") or "")
        ev_name = str(ev.get("name") or ev.get("shortName") or "UFC Event")
        comps = ev.get("competitions") or []
        total_comps = len(comps)
        for idx, comp in enumerate(comps):
            competitors = comp.get("competitors") or []
            if len(competitors) != 2:
                continue
            # Sort deterministically by order (1 = first listed / red corner, 2 = blue corner)
            ordered = sorted(competitors, key=lambda c: c.get("order") or 99)
            c_away, c_home = ordered[0], ordered[1]
            # Segment billing: ESPN orders prelims -> main card -> co-main -> main event
            from_top = total_comps - 1 - idx
            if from_top == 0:
                segment = "Main Event"
            elif from_top == 1:
                segment = "Co-Main Event"
            elif from_top < 5:
                segment = "Main Card"
            else:
                segment = "Prelims"

            desc = str(comp.get("description") or "")
            fmt_periods = ((comp.get("format") or {}).get("regulation") or {}).get("periods")
            is_title = "title" in desc.lower() or "championship" in ev_name.lower() and from_top == 0
            if isinstance(fmt_periods, int) and fmt_periods in (3, 5):
                sched_rounds = fmt_periods
            elif "5 rnd" in desc.lower() or from_top == 0:
                sched_rounds = 5
            else:
                sched_rounds = 3

            status_obj = comp.get("status") or {}
            st_type = status_obj.get("type") or {}
            status_name = str(st_type.get("name") or "STATUS_SCHEDULED")
            completed = bool(st_type.get("completed"))
            weight_class = str((comp.get("type") or {}).get("abbreviation") or (comp.get("type") or {}).get("text") or "MMA")
            venue_obj = comp.get("venue") or {}
            addr = venue_obj.get("address") or {}
            venue = ", ".join(p for p in (venue_obj.get("fullName"), addr.get("city"), addr.get("state") or addr.get("country")) if p)
            broadcasts = [n for b in (comp.get("broadcasts") or []) for n in (b.get("names") or []) if n]

            def parse_fighter(c: dict) -> dict:
                ath = c.get("athlete") or {}
                aid = str(c.get("id") or ath.get("id") or "")
                full = str(ath.get("fullName") or ath.get("displayName") or "TBD")
                rec_str = ""
                for r in c.get("records") or []:
                    if r.get("summary"):
                        rec_str = str(r["summary"])
                        break
                flag = ath.get("flag") or {}
                headshot = (ath.get("headshot") or {}).get("href") or (ESPN_HEADSHOT_TMPL.format(id=aid) if aid.isdigit() else None)
                return {
                    "id": aid,
                    "name": full,
                    "short_name": str(ath.get("shortName") or full),
                    "record": rec_str,
                    "winner": bool(c.get("winner")),
                    "headshot": headshot,
                    "flag": flag.get("href"),
                    "country": flag.get("alt") or "",
                }

            away = parse_fighter(c_away)
            home = parse_fighter(c_home)
            period = status_obj.get("period")
            clock = status_obj.get("displayClock")
            result = None
            if completed:
                if home["winner"] and not away["winner"]:
                    hs, as_, wside = 1, 0, "home"
                elif away["winner"] and not home["winner"]:
                    hs, as_, wside = 0, 1, "away"
                else:
                    hs, as_, wside = 0, 0, "draw"
                er = elapsed_rounds(period if isinstance(period, int) else None, clock, sched_rounds)
                result = {
                    "home_score": hs,
                    "away_score": as_,
                    "winner_side": wside,
                    "round": period if isinstance(period, int) and period > 0 else None,
                    "clock": clock if clock and clock != "-" else None,
                    "total_rounds": er,
                    "method": str(st_type.get("shortDetail") or st_type.get("detail") or "Final"),
                }

            bouts.append({
                "event_id": str(comp.get("id") or ""),
                "card_event_id": ev_id,
                "event_name": ev_name,
                "start": when(comp.get("date") or ev.get("date")),
                "status": status_name,
                "completed": completed,
                "weight_class": weight_class,
                "scheduled_rounds": sched_rounds,
                "card_segment": segment,
                "card_order": from_top,
                "is_title_fight": is_title,
                "venue": venue,
                "broadcast": ", ".join(dict.fromkeys(broadcasts)),
                "away": away,
                "home": home,
                "result": result,
            })
    return bouts


def fetch_espn_comp_odds(card_event_id: str, comp_id: str, away_id: str, home_id: str, now: datetime) -> list[MarketLine]:
    """Fetch DraftKings / ESPN Core odds for a single UFC competition."""
    if not card_event_id or not comp_id:
        return []
    url = f"{ESPN_CORE_BASE}/leagues/ufc/events/{card_event_id}/competitions/{comp_id}/odds"
    try:
        raw = http.get(url, headers=HEADERS, timeout=8, cache_seconds=300)
    except Exception:
        return []
    return parse_espn_comp_odds(raw, comp_id, away_id, home_id, now)


def parse_espn_comp_odds(raw: dict, comp_id: str, away_id: str, home_id: str, now: datetime) -> list[MarketLine]:
    lines: list[MarketLine] = []
    now_iso = now.isoformat(timespec="seconds")
    for item in (raw or {}).get("items") or []:
        prov = item.get("provider") or {}
        book_name = str(prov.get("name") or "DraftKings")
        book_key = re.sub(r"[^a-z0-9]+", "_", book_name.lower()).strip("_") or "draftkings"
        # Scoreboard corner order and Core's home/away labels can disagree.
        # Join by athlete identity, never by the source's side labels.
        by_id = {}
        for key in ("awayAthleteOdds", "homeAthleteOdds"):
            quote = item.get(key) or {}
            athlete = quote.get("athlete") or {}
            ref = re.search(r"/athletes/(\d+)(?:[/?#]|$)", str(athlete.get("$ref") or ""))
            explicit_id = str(athlete.get("id") or "")
            ref_id = ref.group(1) if ref else ""
            if explicit_id and ref_id and explicit_id != ref_id:
                continue
            athlete_id = explicit_id or ref_id
            if athlete_id:
                if athlete_id in by_id:
                    # Ambiguous feed: never silently select one quote.
                    by_id.clear()
                    break
                by_id[athlete_id] = quote
        expected = {str(away_id), str(home_id)}
        if len(expected) == 2 and all(x.isdigit() for x in expected) and set(by_id) == expected:
            away_odds = by_id[str(away_id)]
            home_odds = by_id[str(home_id)]
        else:
            # Unverified moneylines cannot be used; round totals are independent.
            away_odds, home_odds = {}, {}
        ml_a = parse_american(away_odds.get("moneyLine") or ((away_odds.get("current") or {}).get("moneyLine") or {}).get("american"))
        ml_b = parse_american(home_odds.get("moneyLine") or ((home_odds.get("current") or {}).get("moneyLine") or {}).get("american"))
        open_ml_a = parse_american(((away_odds.get("open") or {}).get("moneyLine") or {}).get("american"))
        open_ml_b = parse_american(((home_odds.get("open") or {}).get("moneyLine") or {}).get("american"))
        ou = item.get("overUnder")
        over_p = parse_american(item.get("overOdds"))
        under_p = parse_american(item.get("underOdds"))
        has_ml = ml_a is not None and ml_b is not None
        has_tot = finite(ou) and over_p is not None and under_p is not None
        if has_ml or has_tot:
            lines.append(MarketLine(
                book=book_key,
                ml_away=ml_a if has_ml else None,
                ml_home=ml_b if has_ml else None,
                open_ml_away=open_ml_a,
                open_ml_home=open_ml_b,
                total=float(ou) if has_tot else None,
                over_price=over_p if has_tot else None,
                under_price=under_p if has_tot else None,
                source="espn_core",
                captured_utc=now_iso,
                source_updated_utc=now_iso,
            ))
    return lines


def fetch_action_ufc(day: date) -> list[dict]:
    """Fetch Action Network UFC competitions & multi-book odds for a date."""
    try:
        raw = http.get(
            ACTION_UFC_URL,
            params={"date": day.strftime("%Y%m%d"), "bookIds": ACTION_BOOK_IDS},
            headers=HEADERS,
            timeout=10,
            cache_seconds=300,
        )
    except Exception:
        return []
    return list((raw or {}).get("competitions") or [])


def match_action_odds(bout: dict, action_comps: list[dict], now: datetime) -> tuple[list[MarketLine], dict]:
    """Match an ESPN bout to Action Network competition for multi-book odds + fallback bio."""
    a_key = norm_name(bout["away"]["name"])
    h_key = norm_name(bout["home"]["name"])
    matched = None
    flipped = False
    for comp in action_comps:
        cs = comp.get("competitors") or []
        if len(cs) != 2:
            continue
        names = [norm_name((c.get("player") or {}).get("full_name")) for c in cs]
        if set(names) == {a_key, h_key}:
            matched = comp
            flipped = names[0] == h_key
            break
    if not matched:
        return [], {}

    cs = matched.get("competitors") or []
    away_c, home_c = (cs[1], cs[0]) if flipped else (cs[0], cs[1])
    away_cid, home_cid = away_c.get("id"), home_c.get("id")
    meta_extra = {
        "away": (away_c.get("player") or {}),
        "home": (home_c.get("player") or {}),
    }

    lines: list[MarketLine] = []
    now_iso = now.isoformat(timespec="seconds")
    book_map = getattr(multibook_free, "ACTION_BOOKS", {
        "15": "consensus", "30": "open", "68": "draftkings", "69": "fanduel",
        "71": "betrivers", "75": "betmgm", "79": "bet365", "123": "williamhill_us",
    })
    for bid, mobj in (matched.get("markets") or {}).items():
        bname = book_map.get(str(bid))
        if not bname or bname in ("consensus", "open"):
            continue
        ev_m = (mobj or {}).get("event") or {}
        ml_by_side = {}
        for o in ev_m.get("moneyline") or []:
            p = parse_american(o.get("odds"))
            cid = o.get("competitor_id")
            if p is not None and cid in (away_cid, home_cid):
                ml_by_side["away" if cid == away_cid else "home"] = p
        tot_by_side = {}
        tot_line = None
        for o in ev_m.get("total") or []:
            p = parse_american(o.get("odds"))
            val = o.get("value")
            side = str(o.get("side") or "").lower()
            if p is not None and finite(val) and side in ("over", "under"):
                tot_by_side[side] = p
                tot_line = float(val)
        has_ml = "away" in ml_by_side and "home" in ml_by_side
        has_tot = "over" in tot_by_side and "under" in tot_by_side and tot_line is not None
        if has_ml or has_tot:
            lines.append(MarketLine(
                book=bname,
                ml_away=ml_by_side.get("away") if has_ml else None,
                ml_home=ml_by_side.get("home") if has_ml else None,
                total=tot_line if has_tot else None,
                over_price=tot_by_side.get("over") if has_tot else None,
                under_price=tot_by_side.get("under") if has_tot else None,
                source="actionnetwork",
                captured_utc=now_iso,
                source_updated_utc=now_iso,
            ))
    return lines, meta_extra


def fetch_athlete_profile(athlete_id: str) -> dict:
    """Fetch fighter bio + career statistics from ESPN Core MMA endpoints (7-day cache)."""
    if not athlete_id or not str(athlete_id).isdigit():
        return {}
    profile = {}
    try:
        bio = http.get(
            f"{ESPN_CORE_BASE}/athletes/{athlete_id}",
            params={"lang": "en", "region": "us"},
            headers=HEADERS,
            timeout=6,
            cache_seconds=7 * 86400,
        )
        profile = {
            "nickname": bio.get("nickname") or "",
            "age": bio.get("age"),
            "height": bio.get("displayHeight") or "",
            "height_in": bio.get("height"),
            "weight": bio.get("displayWeight") or "",
            "reach": bio.get("displayReach") or "",
            "reach_in": bio.get("reach"),
            "stance": (bio.get("stance") or {}).get("text") or "",
            "weight_class": (bio.get("weightClass") or {}).get("text") or "",
            "headshot": (bio.get("headshot") or {}).get("href") or ESPN_HEADSHOT_TMPL.format(id=athlete_id),
        }
    except Exception:
        profile = {}
    stats = {}
    try:
        st_raw = http.get(
            f"{ESPN_CORE_BASE}/athletes/{athlete_id}/statistics",
            params={"lang": "en", "region": "us"},
            headers=HEADERS,
            timeout=6,
            cache_seconds=7 * 86400,
        )
        for cat in ((st_raw.get("splits") or {}).get("categories") or []):
            for s in (cat.get("stats") or []):
                name = s.get("name")
                val = s.get("value")
                if name and finite(val):
                    stats[name] = round(float(val), 2)
    except Exception:
        pass
    if stats:
        profile["stats"] = stats
    return profile


# ---------- Independent Fighter Rating & Projection Model ----------
def fighter_rating(fighter: dict) -> tuple[float, list[str]]:
    """Compute an independent MMA fighter rating from real record, striking, grappling, & physicals."""
    score, notes, _ = rate_fighter(fighter)
    return score, notes


def rate_fighter(fighter: dict) -> tuple[float, list[str], dict[str, float]]:
    """fighter_rating(), plus what each part of it added."""
    w, l, d = parse_record(fighter.get("record"))
    fights = w + l + d
    # Laplace-smoothed win rate centered around 0.65 (typical UFC roster win rate)
    smooth_wr = (w + 2.5) / (w + l + 5.0)
    score = (smooth_wr - 0.65) * 3.2
    # Experience bonus (capped so veterans aren't over-weighted)
    part = {"record": score, "experience": min(0.45, math.log1p(fights) * 0.14) - 0.30}
    score += part["experience"]

    notes = []
    if fights > 0:
        notes.append(f"{w}-{l}" + (f"-{d}" if d else ""))

    st = fighter.get("stats") or {}
    slpm = st.get("strikeLPM")
    sacc = st.get("strikeAccuracy")
    tdacc = st.get("takedownAccuracy")
    tdavg = st.get("takedownAvg")
    subavg = st.get("submissionAvg")

    if finite(slpm):
        part["striking"] = max(-0.45, min(0.45, (slpm - 3.8) * 0.14)); score += part["striking"]
        notes.append(f"{slpm:.2f} SLpM")
    if finite(sacc):
        part["accuracy"] = max(-0.25, min(0.25, (sacc - 46.0) * 0.012)); score += part["accuracy"]
    if finite(tdacc) and finite(tdavg):
        part["takedowns"] = max(-0.25, min(0.30, (tdavg - 1.2) * 0.10 + (tdacc - 38.0) * 0.005)); score += part["takedowns"]
    if finite(subavg):
        part["submissions"] = max(-0.10, min(0.20, (subavg - 0.5) * 0.12)); score += part["submissions"]

    age = fighter.get("age")
    if finite(age) and age > 18:
        # Mild prime-age curve: peak 28-31, small decline past 35
        part["age"] = -min(0.40, (age - 35) * 0.06) if age > 35 else -min(0.15, (25 - age) * 0.03) if age < 25 else 0.0
        score += part["age"]

    return round(score, 4), notes, part


def explain(away: dict, home: dict, p_home: float, rounds: tuple[float, list, float] | None = None) -> dict | None:
    """What moves our win chance off 50-50, in percentage points toward the home-listed fighter. Adds up to p_home."""
    try:
        a, h = rate_fighter(away)[2], rate_fighter(home)[2]; gap = {k: h.get(k, 0.0) - a.get(k, 0.0) for k in {**a, **h}}; ra, rh = away.get("reach_in"), home.get("reach_in")
        if finite(ra) and finite(rh): gap["reach"] = max(-0.15, min(0.15, (rh - ra) * 0.025))
        keys = [k for k, v in gap.items() if abs(v) > 1e-9]; _, pieces = how.fair(lambda on: 100 / (1 + math.exp(-sum(gap[k] for k in on))) - 50, keys)
        def pair(name, show, stat=True):
            x, y = (((f.get("stats") or {}) if stat else f).get(name) for f in (away, home))
            return how.said(f"{away['name']} {show.format(x)}", f"{home['name']} {show.format(y)}") if all(v is not None and v != "" for v in (x, y)) else {}
        notes = {"record": pair("record", "{}", False), "striking": pair("strikeLPM", "{:.1f} strikes landed a minute"), "accuracy": pair("strikeAccuracy", "lands {:.0f}% of strikes"), "takedowns": pair("takedownAvg", "{:.1f} takedowns per 15 minutes"),
                 "submissions": pair("submissionAvg", "{:.1f} submission tries per 15 minutes"), "age": pair("age", "is {}", False), "reach": pair("reach_in", "{:.0f}-inch reach", False),
                 "experience": how.said(*(f"{f['name']} {sum(parse_record(f.get('record')))} fights" for f in (away, home)))}
        out = how.finish(pieces, round(100 * p_home - 50, 2), {k: v for k, v in notes.items() if v and k in keys})
        if rounds:
            out["total"] = how.finish_total(*rounds); pace, ko = pair("strikeLPM", "{:.1f} strikes landed a minute"), []
            for f in (away, home):
                st = f.get("stats") or {}; share = (st.get("koPercentage") or 0) + (st.get("tkoPercentage") or 0)
                if share: ko.append(f"{f['name']} {share:.0f}% of wins by knockout")
            out["notes"].update({k: v for k, v in (("strikepace", pace), ("knockouts", how.said(*ko))) if v})
        return {"kind": "win", **out}
    except Exception as e:      # an extra, never a reason to lose the bout
        print(f"WARNING: no UFC breakdown: {e!r}"); return None


def project_bout(away: dict, home: dict, weight_class: str, scheduled_rounds: int) -> dict:
    """Produce independent win probability and expected elapsed rounds for a UFC bout."""
    ra, notes_a = fighter_rating(away)
    rh, notes_h = fighter_rating(home)
    diff = rh - ra

    # Reach differential (inches): modest +0.025 log-odds per inch, capped at +/- 0.15
    reach_a, reach_h = away.get("reach_in"), home.get("reach_in")
    if finite(reach_a) and finite(reach_h):
        diff += max(-0.15, min(0.15, (reach_h - reach_a) * 0.025))

    p_home = 1.0 / (1.0 + math.exp(-diff))
    p_home = round(max(0.12, min(0.88, p_home)), 4)

    # Round total projection
    base3 = WEIGHT_CLASS_ROUNDS_3.get(str(weight_class or "").lower(), 2.35)
    base = base3 * (1.55 if scheduled_rounds >= 5 else 1.0)
    start, moved = base, []
    # Adjust slightly for combined striking pace and KO/TKO rates if available
    pace_vals = [f.get("stats", {}).get("strikeLPM") for f in (away, home) if finite((f.get("stats") or {}).get("strikeLPM"))]
    if pace_vals:
        avg_pace = sum(pace_vals) / len(pace_vals)
        moved.append(("strikepace", -max(-0.22, min(0.28, (avg_pace - 4.0) * 0.08)))); base += moved[-1][1]
    ko_vals = [
        ((f.get("stats") or {}).get("koPercentage") or 0) + ((f.get("stats") or {}).get("tkoPercentage") or 0)
        for f in (away, home)
        if finite((f.get("stats") or {}).get("koPercentage")) or finite((f.get("stats") or {}).get("tkoPercentage"))
    ]
    if ko_vals:
        avg_ko = sum(ko_vals) / len(ko_vals)
        moved.append(("knockouts", -max(-0.20, min(0.25, (avg_ko - 35.0) * 0.005)))); base += moved[-1][1]

    proj_rounds = round(max(1.15, min(float(scheduled_rounds) - 0.10, base)), 2)
    round_sd = 1.25 if scheduled_rounds >= 5 else 0.90

    fav = home if p_home >= 0.5 else away
    dog = away if p_home >= 0.5 else home
    fav_p = max(p_home, 1.0 - p_home)
    drivers = [
        f"Fighter rating leans {fav['name']} ({fav_p * 100:.0f}% win chance vs {dog['name']}).",
        f"{away['name']}: {', '.join(notes_a) or 'record pending'} | {home['name']}: {', '.join(notes_h) or 'record pending'}.",
        f"Scheduled {scheduled_rounds}-round {weight_class} bout; projected duration ~{proj_rounds:.2f} rounds.",
    ]
    if finite(reach_a) and finite(reach_h) and abs(reach_h - reach_a) >= 2:
        longer = home if reach_h > reach_a else away
        drivers.append(f"Reach edge: {longer['name']} holds a {abs(reach_h - reach_a):.0f}-inch reach advantage.")

    return {
        "home_win_prob": p_home,
        "away_win_prob": round(1.0 - p_home, 4),
        "proj_rounds": proj_rounds,
        "round_sd": round_sd,
        "rating_home": rh,
        "rating_away": ra,
        "drivers": drivers,
        "how": explain(away, home, p_home, (start, moved, proj_rounds)),
    }


def _phi(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def build_markets(lines: list[MarketLine], away_abbr: str, home_abbr: str, proj: dict, now: datetime) -> list[dict]:
    """Build moneyline (and round total when available) market dicts with no spread market."""
    out = []
    # 1. Moneyline (always present)
    ml_books = dashboard._book_quotes(lines, "moneyline", home_abbr, now, MAX_AGE)
    ml_rs = two_sided(ml_books)
    ml_fair_a = logit_mean([r[2] for r in ml_rs]) if ml_rs else None
    pa = proj["away_win_prob"]
    pb = proj["home_win_prob"]
    out.append({
        "market": "moneyline",
        "side_labels": {"a": away_abbr, "b": home_abbr},
        "model": {"line": None, "prob_a": pa, "prob_b": pb, "proj_value": pb},
        "market_informed": None,
        "consensus": {
            "line": None,
            "fair_prob_a": None if ml_fair_a is None else round(ml_fair_a, 4),
            "fair_prob_b": None if ml_fair_a is None else round(1.0 - ml_fair_a, 4),
            "n_books": len(ml_rs),
            "books": [r[0] for r in ml_rs],
        },
        "best": dashboard._best_quotes(lines, "moneyline", away_abbr, home_abbr, home_abbr, away_abbr, now, MAX_AGE),
        "books": ml_books,
    })

    # 2. Round Total (present when sportsbooks post a total OR as model-only round projection)
    tot_books = dashboard._book_quotes(lines, "total", home_abbr, now, MAX_AGE)
    tot_rs = two_sided(tot_books)
    tot_line = None
    tot_fair_over = None
    if tot_rs:
        at = [r[1] for r in tot_rs if finite(r[1])]
        if at:
            mid = statistics.median(at)
            tot_line = min(set(at), key=lambda x: (-at.count(x), abs(x - mid), x))
            tot_fair_over = logit_mean([r[2] for r in tot_rs if r[1] == tot_line])
    if tot_line is not None:
        over_p = round(max(0.05, min(0.95, 1.0 - _phi((tot_line - proj["proj_rounds"]) / proj["round_sd"]))), 4)
        out.append({
            "market": "total",
            "total_probability_order": "over_under",
            "side_labels": {"a": "over", "b": "under"},
            "model": {"line": proj["proj_rounds"], "prob_a": over_p, "prob_b": round(1.0 - over_p, 4), "proj_value": proj["proj_rounds"]},
            "market_informed": None,
            "consensus": {
                "line": tot_line,
                "fair_prob_a": None if tot_fair_over is None else round(tot_fair_over, 4),
                "fair_prob_b": None if tot_fair_over is None else round(1.0 - tot_fair_over, 4),
                "n_books": len(tot_rs),
                "books": [r[0] for r in tot_rs],
            },
            "best": dashboard._best_quotes(lines, "total", "over", "under", home_abbr, away_abbr, now, MAX_AGE),
            "books": tot_books,
        })
    return out


def build_card(bout: dict, lines: list[MarketLine], now: datetime) -> dict:
    """Build a dashboard-compatible UFC bout card."""
    away, home = bout["away"], bout["home"]
    proj = project_bout(away, home, bout["weight_class"], bout["scheduled_rounds"])
    mkts = build_markets(lines, away["abbr"], home["abbr"], proj, now)
    has_odds = bool(mkts[0]["books"])
    dq = "good" if has_odds else "missing_odds"

    def fighter_side(f: dict) -> dict:
        return {
            "abbr": f["abbr"],
            "name": f["name"],
            "record": f.get("record") or "",
            "athlete_id": f.get("id") or "",
            "headshot": f.get("headshot") or "",
            "flag": f.get("flag") or "",
            "country": f.get("country") or "",
            "nickname": f.get("nickname") or "",
            "age": f.get("age"),
            "height": f.get("height") or "",
            "weight": f.get("weight") or "",
            "reach": f.get("reach") or "",
            "stance": f.get("stance") or "",
            "stats": f.get("stats") or {},
        }

    return {
        "sport": SPORT,
        "event_id": bout["event_id"],
        "snapshot_id": f"ufc_{bout['event_id']}_{int(now.timestamp())}",
        "snapshot_captured_at": now.isoformat(timespec="seconds"),
        "model_version": MODEL_VERSION,
        "total_probability_order": "over_under",
        "away": fighter_side(away),
        "home": fighter_side(home),
        "start_time_et": dashboard._fmt_start(bout["start"].isoformat()),
        "start_utc": bout["start"].isoformat(timespec="seconds"),
        "status": bout["status"],
        "result": bout["result"],
        "data_quality_badge": dq,
        "top_tier": "none",
        "model_weight": {"moneyline": UFC_WEIGHT, "total": UFC_WEIGHT},
        "proj": {
            "home_score": None,
            "away_score": None,
            "margin_home": None,
            "total": proj["proj_rounds"],
            "home_win_prob": proj["home_win_prob"],
        },
        "ufc": {
            "event_name": bout["event_name"],
            "card_event_id": bout["card_event_id"],
            "weight_class": bout["weight_class"],
            "scheduled_rounds": bout["scheduled_rounds"],
            "card_segment": bout["card_segment"],
            "card_order": bout["card_order"],
            "is_title_fight": bout["is_title_fight"],
            "venue": bout["venue"],
            "broadcast": bout["broadcast"],
        },
        "markets": mkts,
        **({"how": proj["how"]} if proj.get("how") else {}),
        "drivers": proj["drivers"],
        "context_chips": [
            {"kind": "info", "text": f"{bout['card_segment']} · {bout['weight_class']} ({bout['scheduled_rounds']} Rnd)"},
            *([{"kind": "info", "text": bout["venue"]}] if bout.get("venue") else []),
        ],
        "alerts": [],
        "suspects": [],
    }


def enrich_bouts(bouts: list[dict], now: datetime, fetch_profiles: bool = True) -> list[dict]:
    """Assign fighter abbreviations, fetch ESPN athlete profiles, and gather free odds."""
    taken: set[str] = set()
    for b in bouts:
        b["away"]["abbr"] = fighter_abbr(b["away"]["name"], taken)
        b["home"]["abbr"] = fighter_abbr(b["home"]["name"], taken)

    # Fetch Action Network competitions by unique ET dates
    event_dates = sorted({b["start"].astimezone(ET).date() for b in bouts})
    action_by_date: dict[date, list[dict]] = {}
    if not config.standalone_predictions():
        with ThreadPoolExecutor(max_workers=4) as pool:
            for d, comps in zip(event_dates, pool.map(fetch_action_ufc, event_dates)):
                action_by_date[d] = comps

    # Fetch ESPN athlete profiles in parallel (cached for 7 days)
    if fetch_profiles:
        aids = sorted({
            b[side]["id"]
            for b in bouts
            for side in ("away", "home")
            if b[side].get("id") and str(b[side]["id"]).isdigit()
        })
        with ThreadPoolExecutor(max_workers=8) as pool:
            profiles = dict(zip(aids, pool.map(fetch_athlete_profile, aids)))
        for b in bouts:
            for side in ("away", "home"):
                prof = profiles.get(b[side]["id"]) or {}
                for k, v in prof.items():
                    if v not in (None, "", {}):
                        b[side][k] = v

    if config.standalone_predictions():
        return [build_card(b, [], now) for b in bouts]

    # Fetch ESPN Core odds in parallel
    def _odds_for(b: dict) -> tuple[str, list[MarketLine]]:
        espn_lines = fetch_espn_comp_odds(
            b["card_event_id"], b["event_id"], b["away"]["id"], b["home"]["id"], now
        )
        et_day = b["start"].astimezone(ET).date()
        act_comps = action_by_date.get(et_day, []) + action_by_date.get(et_day + timedelta(days=1), [])
        act_lines, extra = match_action_odds(b, act_comps, now)
        # Apply fallback Action Network headshot / reach / nickname if ESPN lacked them
        for side in ("away", "home"):
            p = extra.get(side) or {}
            if not b[side].get("headshot") and p.get("image"):
                b[side]["headshot"] = p["image"]
            hand = p.get("handedness") or {}
            if not b[side].get("nickname") and hand.get("nickname"):
                b[side]["nickname"] = hand["nickname"]
        # Deduplicate by book preferring Action Network then ESPN
        seen = set()
        merged: list[MarketLine] = []
        for ln in act_lines + espn_lines:
            if ln.book not in seen:
                seen.add(ln.book)
                merged.append(ln)
        return b["event_id"], merged

    with ThreadPoolExecutor(max_workers=8) as pool:
        odds_map = dict(pool.map(_odds_for, bouts))

    return [build_card(b, odds_map.get(b["event_id"], []), now) for b in bouts]


# ---------- Fighter Profile Pages (teams/ufc.json & teams.json) ----------
def build_fighter_pages(cards: list[dict], now: datetime) -> tuple[list[dict], dict]:
    """Build teams.json['sports']['ufc']['teams'] and teams/ufc.json for clickable fighter profiles."""
    fighters: dict[str, dict] = {}
    for c in cards:
        day = when(c.get("start_utc")).astimezone(ET).date().isoformat()
        res = c.get("result")
        ufc_meta = c.get("ufc") or {}
        for side, opp_side in (("away", "home"), ("home", "away")):
            f = c.get(side) or {}
            opp = c.get(opp_side) or {}
            abbr = f.get("abbr")
            if not abbr:
                continue
            entry = fighters.setdefault(abbr, {
                "abbr": abbr,
                "name": f.get("name") or abbr,
                "short": f.get("name") or abbr,
                "record": f.get("record") or "",
                "athlete_id": f.get("athlete_id") or "",
                "headshot": f.get("headshot") or "",
                "flag": f.get("flag") or "",
                "country": f.get("country") or "",
                "nickname": f.get("nickname") or "",
                "age": f.get("age"),
                "height": f.get("height") or "",
                "weight": f.get("weight") or "",
                "reach": f.get("reach") or "",
                "stance": f.get("stance") or "",
                "weight_class": ufc_meta.get("weight_class") or "",
                "stats": f.get("stats") or {},
                "games": [],
                "players": [],
            })
            # Update richer fields if missing
            for k in ("headshot", "record", "nickname", "height", "weight", "reach", "stance"):
                if not entry.get(k) and f.get(k):
                    entry[k] = f[k]
            if not entry["stats"] and f.get("stats"):
                entry["stats"] = f["stats"]
            if res and finite(res.get("home_score")) and finite(res.get("away_score")):
                my_s = res["home_score"] if side == "home" else res["away_score"]
                op_s = res["away_score"] if side == "home" else res["home_score"]
                entry["games"].append([
                    day,
                    opp.get("abbr") or opp.get("name") or "OPP",
                    1 if side == "home" else 0,
                    my_s,
                    op_s,
                    res.get("method") or "Final",
                    res.get("round"),
                    res.get("clock"),
                ])

    summary_list = []
    pages_by_abbr = {}
    for abbr in sorted(fighters):
        e = fighters[abbr]
        w, l, d = parse_record(e["record"])
        e["games"].sort(key=lambda x: x[0])
        st = e["stats"] or {}
        summary_list.append({
            "abbr": abbr,
            "name": e["name"],
            "short": e["name"],
            "record": e["record"],
            "w": w,
            "l": l,
            "headshot": e["headshot"],
            "weight_class": e["weight_class"],
            "stance": e["stance"],
            "reach": e["reach"],
            "height": e["height"],
            "age": e["age"],
            "slpm": st.get("strikeLPM"),
            "sacc": st.get("strikeAccuracy"),
            "tdacc": st.get("takedownAccuracy"),
        })
        pages_by_abbr[abbr] = e

    return summary_list, {
        "sport": SPORT,
        "generated_at": now.isoformat(timespec="seconds"),
        "teams": pages_by_abbr,
    }


def write_json(path: Path, obj: dict, indent=None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, allow_nan=False, indent=indent) + "\n")
    tmp.replace(path)


def merge(dash: dict, slate_cards: list[dict], recent_cards: list[dict], upcoming_list: list[dict]) -> dict:
    """Merge UFC slate, recent completed bouts, and upcoming events into dashboard.json."""
    dash["slate"] = sorted(
        [g for g in (dash.get("slate") or []) if g.get("sport") != SPORT] + list(slate_cards),
        key=lambda g: (g.get("start_utc") or "", (g.get("ufc") or {}).get("card_order", 99)),
    )
    dash["recent"] = sorted(
        [g for g in (dash.get("recent") or []) if g.get("sport") != SPORT] + list(recent_cards),
        key=lambda g: g.get("start_utc") or "",
        reverse=True,
    )
    dash["upcoming"] = [u for u in (dash.get("upcoming") or []) if u.get("sport") != SPORT] + list(upcoming_list)
    sports = list((dash.get("meta") or {}).get("sports") or [])
    if SPORT not in sports:
        sports.append(SPORT)
    dash.setdefault("meta", {})["sports"] = sports
    dash["meta"].setdefault("model_versions", {})[SPORT] = {
        "champion": MODEL_VERSION,
        "challengers": [],
    }
    return dash


def run_update(dash: dict, state: dict, today: date, now: datetime) -> tuple[dict, dict]:
    """Fetch upcoming & recent UFC cards, update persisted UFC state, and merge into dashboard."""
    all_bouts = fetch_scoreboard(today - timedelta(days=LOOKBACK_DAYS), today + timedelta(days=LOOKAHEAD_DAYS))

    # Separate upcoming/live bouts from completed bouts
    upcoming_bouts = [b for b in all_bouts if not b["completed"]]
    completed_bouts = [b for b in all_bouts if b["completed"]]

    # Put the next upcoming UFC event's full fight card on the slate (handles off-weeks cleanly!)
    slate_bouts: list[dict] = []
    later_upcoming: list[dict] = []
    if upcoming_bouts:
        upcoming_bouts.sort(key=lambda b: (b["start"], b["card_order"]))
        next_ev_id = upcoming_bouts[0]["card_event_id"]
        slate_bouts = [b for b in upcoming_bouts if b["card_event_id"] == next_ev_id]
        # Order Main Event first on the card
        slate_bouts.sort(key=lambda b: b["card_order"])
        seen_evs = {next_ev_id}
        for b in upcoming_bouts:
            if b["card_event_id"] not in seen_evs and b["card_order"] == 0:
                seen_evs.add(b["card_event_id"])
                later_upcoming.append({
                    "sport": SPORT,
                    "event_id": b["event_id"],
                    "matchup": f"{b['away']['name']} vs {b['home']['name']} ({b['event_name']})",
                    "start_time_et": dashboard._fmt_start(b["start"].isoformat()),
                })

    # Keep the most recent completed UFC event (up to 15 bouts) for Results
    recent_bouts: list[dict] = []
    if completed_bouts:
        completed_bouts.sort(key=lambda b: (b["start"], -b["card_order"]), reverse=True)
        latest_done_ev = completed_bouts[0]["card_event_id"]
        recent_bouts = [b for b in completed_bouts if b["card_event_id"] == latest_done_ev]
        recent_bouts.sort(key=lambda b: b["card_order"])

    slate_cards = enrich_bouts(slate_bouts, now, fetch_profiles=True) if slate_bouts else []
    recent_cards = enrich_bouts(recent_bouts, now, fetch_profiles=False) if recent_bouts else []

    # Once a bout starts, keep the last card made before it
    prior_by_id = {c["event_id"]: c for c in (state.get("cards") or []) + (state.get("recent") or []) if c.get("event_id")}
    slate_cards = [pregame.lock(c, prior_by_id.get(c["event_id"]), now) for c in slate_cards]
    merged_recent = [pregame.lock(c, prior_by_id.get(c["event_id"]), now) for c in recent_cards]

    new_state = {
        "updated_at": now.isoformat(timespec="seconds"),
        "date": today.isoformat(),
        "cards": slate_cards,
        "recent": merged_recent,
        "upcoming": later_upcoming,
    }
    merge(dash, slate_cards, merged_recent, later_upcoming)
    return dash, new_state


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dashboard", type=Path, required=True)
    ap.add_argument("--data-dir", type=Path, required=True)
    ap.add_argument("--teams", action="store_true", help="write UFC fighter list and profile pages")
    args = ap.parse_args(argv)

    dash = json.loads(args.dashboard.read_text())
    state_path = args.data_dir / "ufc.json"
    state = json.loads(state_path.read_text()) if state_path.exists() else {}
    now = datetime.now(timezone.utc)
    today = date.fromisoformat(dash["meta"]["date"])

    if args.teams:
        cards = [c for c in (dash.get("slate") or []) + (dash.get("recent") or []) if c.get("sport") == SPORT]
        if not cards:
            cards = (state.get("cards") or []) + (state.get("recent") or [])
        fighters, page = build_fighter_pages(cards, now)
        if fighters:
            write_json(args.data_dir / "teams" / f"{SPORT}.json", page)
            tf = args.data_dir / "teams.json"
            every = json.loads(tf.read_text()) if tf.exists() else {"sports": {}}
            every.setdefault("sports", {})[SPORT] = {
                "updated_at": now.isoformat(timespec="seconds"),
                "teams": fighters,
            }
            write_json(tf, every)
        print(f"UFC fighters: {len(fighters)}")
        return

    dash, new_state = run_update(dash, state, today, now)
    write_json(state_path, new_state)
    write_json(args.dashboard, dash, indent=2)
    with_odds = sum(1 for c in new_state["cards"] if c["markets"] and c["markets"][0]["books"])
    print(f"UFC: {len(new_state['cards'])} upcoming bouts ({with_odds} with odds), {len(new_state['recent'])} recent bouts")


if __name__ == "__main__":
    main()
