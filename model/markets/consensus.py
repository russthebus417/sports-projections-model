"""Multi-book consensus and per-market quote screening (V2.5).

Consensus is built in "fair line" space for spreads and totals: each book's
devigged price at its own line is inverted through the sport's discrete scoring
distribution to the mean margin/total that reproduces it. Books quoting
different numbers (e.g. -3 vs -3.5) therefore contribute to one consensus fair
line, which is then priced at whatever line a shopped book offers.

Moneylines are aggregated directly in logit (log-odds) space.

V2.5 enhancements (Priority 5):
  * Leave-one-book-out independent reference consensus (excludes evaluated book when >= 2 other books exist).
  * Effective number of independent books: n_eff = (sum w_i)^2 / sum(w_i^2).
  * Strict per-line validation: valid American odds ranges, opposing-price overround consistency,
    and cross-market ML vs spread consistency with market-level quarantine.
  * Explicit tracking of source_updated_utc vs captured_utc and unknown_source_timestamp flags.
"""
from __future__ import annotations

import copy
import statistics
from dataclasses import dataclass, field
from datetime import datetime, timezone

from data.books import book_weight, canonical_book
from data.multibook_free import (
    PROVIDER_BASE_QUALITY,
    _cross_market_consistent,
    is_valid_american_odds,
    opposing_prices_consistent,
)
from data.quality import parse_iso_utc, quote_age_minutes
from data.types import MarketLine
from markets.odds import devig_with_crosscheck
from models.distributions import (
    bisect,
    clip_prob,
    conditional_win_prob,
    expit,
    game_pmfs,
    load_quant_defaults,
    logit,
    settle_spread,
    settle_total,
)

# Max distance from the cross-book median before a quote is treated as stale/bad.
LINE_OUTLIER = {
    "nfl": {"spread": 3.0, "total": 4.0},
    "nba": {"spread": 4.0, "total": 8.0},
    "nhl": {"spread": 1.0, "total": 1.5},
    "mlb": {"spread": 1.0, "total": 2.0},
}
ML_OUTLIER_LOGIT = 0.35  # V2.2: tightened from 0.60 after V2.1 5,836-quote validation


def _median(xs):
    return statistics.median(xs) if xs else None


def effective_n_books(weights: list[float]) -> float:
    """Effective number of independent books: (sum w_i)^2 / sum(w_i^2)."""
    ws = [float(w) for w in weights if w > 0]
    if not ws:
        return 0.0
    s1 = sum(ws)
    s2 = sum(w * w for w in ws)
    return round((s1 * s1) / s2, 3) if s2 > 0 else 0.0


def validate_market_line(ln: MarketLine, sport: str) -> MarketLine:
    """Return a validated copy of MarketLine, quarantining any inconsistent markets."""
    out = copy.copy(ln)
    out.quarantined_markets = list(getattr(ln, "quarantined_markets", None) or [])
    out.validation_warnings = list(getattr(ln, "validation_warnings", None) or [])
    out.market_timestamps = dict(getattr(ln, "market_timestamps", None) or {})

    # Source timestamp vs retrieval timestamp clarity
    src_ts = getattr(out, "source_updated_utc", None) or out.last_update
    if src_ts and parse_iso_utc(src_ts) is not None:
        out.source_updated_utc = parse_iso_utc(src_ts).isoformat(timespec="seconds")
        out.last_update = out.source_updated_utc
        out.unknown_source_timestamp = False
        out.timestamp_source = "source_timestamp"
    else:
        out.unknown_source_timestamp = True
        if out.timestamp_source == "source_timestamp":
            out.timestamp_source = "retrieval_fallback"

    # 1. Spread price range & opposing-price consistency
    if out.spread_home is not None or out.spread_home_price is not None or out.spread_away_price is not None:
        if out.spread_home is None or not opposing_prices_consistent(out.spread_home_price, out.spread_away_price):
            out.spread_home = out.spread_home_price = out.spread_away_price = None
            if "spread" not in out.quarantined_markets:
                out.quarantined_markets.append("spread")
            out.validation_warnings.append("spread_invalid_or_inconsistent_prices")

    # 2. Total price range & opposing-price consistency
    if out.total is not None or out.over_price is not None or out.under_price is not None:
        if out.total is None or out.total <= 0 or not opposing_prices_consistent(out.over_price, out.under_price):
            out.total = out.over_price = out.under_price = None
            if "total" not in out.quarantined_markets:
                out.quarantined_markets.append("total")
            out.validation_warnings.append("total_invalid_or_inconsistent_prices")

    # 3. Moneyline price range & opposing-price consistency
    if out.ml_home is not None or out.ml_away is not None:
        if not opposing_prices_consistent(out.ml_home, out.ml_away):
            out.ml_home = out.ml_away = None
            if "moneyline" not in out.quarantined_markets:
                out.quarantined_markets.append("moneyline")
            out.validation_warnings.append("ml_invalid_or_inconsistent_prices")

    # 4. Cross-market ML vs spread consistency
    if not _cross_market_consistent(out.spread_home, out.ml_home, out.ml_away, sport=sport):
        out.spread_home = out.spread_home_price = out.spread_away_price = None
        out.ml_home = out.ml_away = None
        for m in ("spread", "moneyline"):
            if m not in out.quarantined_markets:
                out.quarantined_markets.append(m)
        out.validation_warnings.append("cross_market_ml_spread_contradiction")

    base_q = PROVIDER_BASE_QUALITY.get(canonical_book(out.book), 0.90)
    out.provider_quality_score = round(
        max(0.30, base_q - 0.15 * len(out.quarantined_markets) - (0.05 if out.unknown_source_timestamp else 0.0)),
        3,
    )
    return out


def _staleness_params(now_utc: datetime, game_start_utc: datetime | None) -> tuple[float, float]:
    """Return (half_life_minutes, max_age_minutes) from quant_defaults.json."""
    c = load_quant_defaults()["consensus"]
    within_2h = False
    if game_start_utc is not None:
        start = parse_iso_utc(game_start_utc)
        if start is not None:
            secs = (start - now_utc).total_seconds()
            within_2h = 0.0 <= secs <= 7200.0
    key = "within_2h_of_start" if within_2h else "pregame"
    return float(c["staleness_half_life_minutes"][key]), float(c["max_age_minutes"][key])


def _effective_weight(ln: MarketLine, age_minutes: float, half_life: float) -> float:
    base_w = book_weight(ln.book)
    decay = 0.5 ** (max(0.0, age_minutes) / max(half_life, 1e-6))
    return base_w * decay


def dedupe_lines(lines: list[MarketLine], now_utc: datetime | None = None) -> list[MarketLine]:
    """Deduplicate quotes for the same canonical book, keeping the freshest snapshot."""
    ref = parse_iso_utc(now_utc) or datetime.now(timezone.utc)
    best_by_book: dict[str, tuple[float, MarketLine]] = {}
    for ln in lines:
        age, _ = quote_age_minutes(ln.last_update, ln.captured_utc, ref)
        prev = best_by_book.get(ln.book)
        if prev is None or age < prev[0]:
            best_by_book[ln.book] = (age, ln)
    return [pair[1] for pair in best_by_book.values()]


@dataclass
class MarketConsensus:
    market: str
    fair_value: float | None          # fair home margin / fair total / consensus home ML prob
    books: list[str] = field(default_factory=list)
    dropped: list[str] = field(default_factory=list)
    method_sensitive: bool = False
    pinnacle: bool = False
    stale_books: list[str] = field(default_factory=list)
    max_quote_age_minutes: float = 0.0
    n_eff_books: float = 0.0
    leave_one_out: bool = False
    excluded_book: str | None = None
    quarantined_books: list[str] = field(default_factory=list)
    unknown_source_timestamp_books: list[str] = field(default_factory=list)

    @property
    def n_books(self) -> int:
        return len(self.books)

    @property
    def low_quality(self) -> bool:
        """Demote ([1-BOOK]/low consensus) unless >= 3 books (or >= 2 in leave-one-out) or Pinnacle is present."""
        if self.pinnacle:
            return False
        min_req = 2 if self.leave_one_out else 3
        return self.n_books < min_req


def _ml_quotes(lines: list[MarketLine]) -> tuple[list[dict], bool]:
    out, msens = [], False
    for ln in lines:
        if ln.ml_home is None or ln.ml_away is None:
            continue
        dv = devig_with_crosscheck(ln.ml_home, ln.ml_away)
        msens = msens or dv["method_sensitive"]
        out.append({"book": ln.book, "prob": dv["p_a"], "line": ln})
    return out, msens


def screen_lines(
    lines: list[MarketLine],
    sport: str,
    *,
    now_utc: datetime | None = None,
    game_start_utc: datetime | None = None,
) -> tuple[dict[str, list[MarketLine]], dict[str, list[str]]]:
    """Return per-market lists of usable book lines and the dropped book names.

    Validates each line (odds ranges, opposing-price consistency, cross-market ML/spread),
    screens out stale quotes (age > max_age_minutes), then screens per-market price/line
    outliers against the cross-book median (needs >= 3 fresh quotes).
    """
    ref = parse_iso_utc(now_utc) or datetime.now(timezone.utc)
    _, max_age = _staleness_params(ref, game_start_utc)
    validated = [validate_market_line(ln, sport) for ln in dedupe_lines(lines, ref)]

    fresh_lines: list[MarketLine] = []
    stale_books: list[str] = []
    for ln in validated:
        age, _ = quote_age_minutes(ln.last_update, ln.captured_utc, ref)
        if age > max_age:
            stale_books.append(ln.book)
        else:
            fresh_lines.append(ln)

    thr = LINE_OUTLIER.get(sport.lower(), LINE_OUTLIER["nfl"])
    kept: dict[str, list[MarketLine]] = {"spread": [], "total": [], "moneyline": []}
    dropped: dict[str, list[str]] = {
        "spread": list(stale_books),
        "total": list(stale_books),
        "moneyline": list(stale_books),
    }

    for ln in fresh_lines:
        for m in ln.quarantined_markets:
            if m in dropped and ln.book not in dropped[m]:
                dropped[m].append(ln.book)

    sp = [ln for ln in fresh_lines if ln.spread_home is not None and ln.spread_home_price is not None
          and ln.spread_away_price is not None]
    med = _median([ln.spread_home for ln in sp])
    for ln in sp:
        if len(sp) >= 3 and abs(ln.spread_home - med) > thr["spread"]:
            dropped["spread"].append(ln.book)
        else:
            kept["spread"].append(ln)

    tt = [ln for ln in fresh_lines if ln.total is not None and ln.over_price is not None and ln.under_price is not None]
    med = _median([ln.total for ln in tt])
    for ln in tt:
        if len(tt) >= 3 and abs(ln.total - med) > thr["total"]:
            dropped["total"].append(ln.book)
        else:
            kept["total"].append(ln)

    mlq, _ = _ml_quotes(fresh_lines)
    med = _median([logit(q["prob"]) for q in mlq])
    by_book = {ln.book: ln for ln in fresh_lines}
    for q in mlq:
        if len(mlq) >= 3 and abs(logit(q["prob"]) - med) > ML_OUTLIER_LOGIT:
            dropped["moneyline"].append(q["book"])
        else:
            kept["moneyline"].append(by_book[q["book"]])
    return kept, dropped


def _margin_pmf_at(sport: str, mu: float, total_anchor: float, sigma_mult: float = 1.0):
    return game_pmfs(sport, mu, total_anchor, sigma_margin_mult=sigma_mult)["margin_pmf"]


def _total_pmf_at(sport: str, t: float, margin_anchor: float, sigma_mult: float = 1.0):
    return game_pmfs(sport, margin_anchor, t, sigma_total_mult=sigma_mult)["total_pmf"]


def home_cover_cond(margin_pmf, spread_home: float) -> tuple[float, float]:
    w, p, l = settle_spread(margin_pmf, spread_home)
    return conditional_win_prob(w, l), p


def over_cond(total_pmf, line: float) -> tuple[float, float]:
    o, p, u = settle_total(total_pmf, line)
    return conditional_win_prob(o, u), p


def implied_margin(sport: str, spread_home: float, p_home_cover: float, total_anchor: float) -> float:
    """Mean home margin whose distribution reproduces the book's devigged cover prob."""
    def f(mu):
        c, _ = home_cover_cond(_margin_pmf_at(sport, mu, total_anchor), spread_home)
        return c - p_home_cover
    flo, fhi = f(-70.0), f(70.0)
    if flo > 0 or fhi < 0:
        return -spread_home
    return bisect(f, -70.0, 70.0, tol=1e-7)


def implied_total(sport: str, line: float, p_over: float, margin_anchor: float) -> float:
    def f(t):
        c, _ = over_cond(_total_pmf_at(sport, t, margin_anchor), line)
        return c - p_over
    lo = 0.5 if sport in ("nhl", "mlb") else 1.0
    flo, fhi = f(lo), f(lo + 400.0)
    if flo > 0 or fhi < 0:
        return line
    return bisect(f, lo, lo + 400.0, tol=1e-7)


def _wavg(pairs: list[tuple[float, float]]) -> float:
    tw = sum(w for _, w in pairs)
    return sum(v * w for v, w in pairs) / tw


def _aggregate_market_consensus(
    market: str,
    pool: list[MarketLine],
    dropped_books: list[str],
    stale_books: list[str],
    sport: str,
    *,
    total_anchor: float,
    margin_anchor: float,
    ref: datetime,
    half_life: float,
    leave_one_out: bool = False,
    excluded_book: str | None = None,
) -> MarketConsensus:
    unknown_ts = [ln.book for ln in pool if getattr(ln, "unknown_source_timestamp", True)]
    quarantined = [ln.book for ln in pool if market in (getattr(ln, "quarantined_markets", None) or [])]

    if market == "spread":
        vals, ages, ws = [], [], []
        msens = False
        for ln in pool:
            dv = devig_with_crosscheck(ln.spread_home_price, ln.spread_away_price)
            msens = msens or dv["method_sensitive"]
            mu = implied_margin(sport, ln.spread_home, dv["p_a"], total_anchor)
            age, _ = quote_age_minutes(ln.last_update, ln.captured_utc, ref)
            w = _effective_weight(ln, age, half_life)
            ages.append(age)
            ws.append(w)
            vals.append((mu, w))
        books = [ln.book for ln in pool]
        return MarketConsensus(
            "spread", _wavg(vals) if vals else None, books, dropped_books, msens,
            "pinnacle" in books, stale_books, round(max(ages) if ages else 0.0, 2),
            n_eff_books=effective_n_books(ws), leave_one_out=leave_one_out,
            excluded_book=excluded_book, quarantined_books=quarantined,
            unknown_source_timestamp_books=unknown_ts,
        )

    if market == "total":
        vals, ages, ws = [], [], []
        msens = False
        for ln in pool:
            dv = devig_with_crosscheck(ln.over_price, ln.under_price)
            msens = msens or dv["method_sensitive"]
            t = implied_total(sport, ln.total, dv["p_a"], margin_anchor)
            age, _ = quote_age_minutes(ln.last_update, ln.captured_utc, ref)
            w = _effective_weight(ln, age, half_life)
            ages.append(age)
            ws.append(w)
            vals.append((t, w))
        books = [ln.book for ln in pool]
        return MarketConsensus(
            "total", _wavg(vals) if vals else None, books, dropped_books, msens,
            "pinnacle" in books, stale_books, round(max(ages) if ages else 0.0, 2),
            n_eff_books=effective_n_books(ws), leave_one_out=leave_one_out,
            excluded_book=excluded_book, quarantined_books=quarantined,
            unknown_source_timestamp_books=unknown_ts,
        )

    mlq, msens = _ml_quotes(pool)
    books = [q["book"] for q in mlq]
    ages, ws = [], []
    if mlq:
        ml_pairs = []
        for q in mlq:
            age, _ = quote_age_minutes(q["line"].last_update, q["line"].captured_utc, ref)
            w = _effective_weight(q["line"], age, half_life)
            ages.append(age)
            ws.append(w)
            ml_pairs.append((logit(clip_prob(q["prob"])), w))
        p = expit(_wavg(ml_pairs))
    else:
        p = None
    return MarketConsensus(
        "moneyline", p, books, dropped_books, msens,
        "pinnacle" in books, stale_books, round(max(ages) if ages else 0.0, 2),
        n_eff_books=effective_n_books(ws), leave_one_out=leave_one_out,
        excluded_book=excluded_book, quarantined_books=quarantined,
        unknown_source_timestamp_books=unknown_ts,
    )


def build_consensus(
    lines: list[MarketLine],
    sport: str,
    *,
    proj_margin_home: float | None,
    proj_total: float | None,
    now_utc: datetime | None = None,
    game_start_utc: datetime | None = None,
) -> tuple[dict[str, MarketConsensus], dict[str, list[MarketLine]]]:
    ref = parse_iso_utc(now_utc) or datetime.now(timezone.utc)
    half_life, max_age = _staleness_params(ref, game_start_utc)
    stale_set = sorted({
        ln.book for ln in dedupe_lines(lines, ref)
        if quote_age_minutes(ln.last_update, ln.captured_utc, ref)[0] > max_age
    })
    kept, dropped = screen_lines(lines, sport, now_utc=ref, game_start_utc=game_start_utc)
    total_anchor = proj_total if proj_total is not None else {"nhl": 6.0, "mlb": 8.5, "nba": 225.0}.get(sport, 44.0)
    margin_anchor = proj_margin_home if proj_margin_home is not None else 0.0
    res: dict[str, MarketConsensus] = {}
    for mkt in ("spread", "total", "moneyline"):
        res[mkt] = _aggregate_market_consensus(
            mkt, kept[mkt], dropped[mkt], stale_set, sport,
            total_anchor=total_anchor, margin_anchor=margin_anchor,
            ref=ref, half_life=half_life,
        )
    return res, kept


def build_consensus_excluding(
    kept_market_lines: list[MarketLine],
    market: str,
    sport: str,
    exclude_book: str,
    *,
    full_consensus: MarketConsensus,
    proj_margin_home: float | None,
    proj_total: float | None,
    now_utc: datetime | None = None,
    game_start_utc: datetime | None = None,
) -> MarketConsensus:
    """Leave-one-book-out reference consensus (Priority 5).

    Excludes exclude_book whenever >= 2 other independent books remain in kept_market_lines.
    Otherwise falls back to full_consensus with leave_one_out=False.
    """
    ex_cb = canonical_book(exclude_book)
    others = [ln for ln in kept_market_lines if canonical_book(ln.book) != ex_cb]
    if len(others) < 2:
        return full_consensus
    ref = parse_iso_utc(now_utc) or datetime.now(timezone.utc)
    half_life, _ = _staleness_params(ref, game_start_utc)
    total_anchor = proj_total if proj_total is not None else {"nhl": 6.0, "mlb": 8.5, "nba": 225.0}.get(sport, 44.0)
    margin_anchor = proj_margin_home if proj_margin_home is not None else 0.0
    return _aggregate_market_consensus(
        market, others, list(full_consensus.dropped), list(full_consensus.stale_books), sport,
        total_anchor=total_anchor, margin_anchor=margin_anchor,
        ref=ref, half_life=half_life,
        leave_one_out=True, excluded_book=ex_cb,
    )


def market_margin_pmf(sport: str, fair_margin: float, total_anchor: float):
    return _margin_pmf_at(sport, fair_margin, total_anchor)


def market_total_pmf(sport: str, fair_total: float, margin_anchor: float):
    return _total_pmf_at(sport, fair_total, margin_anchor)


def canonical_lines(lines: list[MarketLine]) -> list[MarketLine]:
    for ln in lines:
        ln.book = canonical_book(ln.book) if ln.book != "espn_draftkings" else ln.book
    return lines
