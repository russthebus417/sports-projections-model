"""Strict Walk-Forward No-Leakage Guards (V2.1 — v2_quant_spec.md §1.1, V2_DIRECTIVE.md §13).

Enforces:
  1. Dual-timestamp check: max(source_timestamp, retrieval_timestamp) <= t_pred
  2. Completed-games-only training check: t_end(train_game) < t_pred
  3. Closing-line isolation: closing odds are benchmark/CLV-only, never model/anchoring input
  4. Chronological splits: max(train) < min(val) and max(val) < min(test)
  5. Independent reference book: never use the evaluated book's own price as market reference
  6. Explicit tracking of historical inputs that cannot be reconstructed
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Iterable, Mapping, Sequence


class LeakageError(ValueError):
    """Raised when a walk-forward information-set violation is detected."""


CLOSING_FORBIDDEN_TOKENS = (
    "close",
    "closing",
    "final_line",
    "final_odds",
    "close_proxy",
    "closing_proxy",
    "postgame",
    "observed_weather",
)


def _to_utc(ts: datetime | str | None) -> datetime | None:
    if ts is None:
        return None
    if isinstance(ts, datetime):
        return ts.astimezone(timezone.utc) if ts.tzinfo else ts.replace(tzinfo=timezone.utc)
    s = str(ts).strip()
    if not s:
        return None
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    dt = datetime.fromisoformat(s)
    return dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def validate_record_as_of(
    source_ts: datetime | str | None,
    retrieval_ts: datetime | str | None,
    t_pred: datetime | str,
    *,
    label: str = "record",
    strict: bool = True,
) -> bool:
    """Enforce available_at = max(source_timestamp, retrieval_timestamp) <= t_pred."""
    tp = _to_utc(t_pred)
    if tp is None:
        raise LeakageError(f"{label}: t_pred is missing or unparseable")
    st = _to_utc(source_ts)
    rt = _to_utc(retrieval_ts)
    if st is None or rt is None:
        if strict:
            raise LeakageError(f"{label}: missing source_timestamp or retrieval_timestamp")
        return False
    avail = max(st, rt)
    if avail > tp:
        raise LeakageError(
            f"{label}: future leakage detected (available_at={avail.isoformat()} > t_pred={tp.isoformat()})"
        )
    return True


def assert_completed_games_only(
    train_end_times: Iterable[datetime | str],
    t_pred: datetime | str,
    *,
    label: str = "training_set",
) -> int:
    """Verify every training game finished strictly before t_pred (t_end < t_pred)."""
    tp = _to_utc(t_pred)
    if tp is None:
        raise LeakageError(f"{label}: t_pred is missing")
    count = 0
    for idx, te_raw in enumerate(train_end_times):
        te = _to_utc(te_raw)
        if te is None:
            raise LeakageError(f"{label}[{idx}]: missing game completion timestamp")
        if te >= tp:
            raise LeakageError(
                f"{label}[{idx}]: incomplete or future game in training set "
                f"(t_end={te.isoformat()} >= t_pred={tp.isoformat()})"
            )
        count += 1
    return count


def assert_no_closing_line_as_input(
    input_keys_or_sources: Iterable[str] | Mapping[str, object],
    *,
    label: str = "model_inputs",
) -> None:
    """Verify no closing-line or post-game observed field is fed into model inputs."""
    items: list[str] = []
    if isinstance(input_keys_or_sources, Mapping):
        for k, v in input_keys_or_sources.items():
            items.append(str(k))
            if isinstance(v, str):
                items.append(v)
    else:
        items = [str(x) for x in input_keys_or_sources]

    for item in items:
        low = item.lower()
        for tok in CLOSING_FORBIDDEN_TOKENS:
            if tok in low:
                raise LeakageError(
                    f"{label}: forbidden closing/post-game field or source '{item}' (matched '{tok}')"
                )


def assert_chronological_splits(
    train_dates: Sequence[datetime | str],
    val_dates: Sequence[datetime | str],
    test_dates: Sequence[datetime | str] | None = None,
) -> None:
    """Verify strict chronological ordering: max(train) < min(val) < max(val) < min(test)."""
    tr = [_to_utc(d) for d in train_dates]
    va = [_to_utc(d) for d in val_dates]
    if not tr or not va:
        raise LeakageError("train_dates and val_dates must be non-empty")
    if any(x is None for x in tr) or any(x is None for x in va):
        raise LeakageError("unparseable date in train/val splits")
    if max(tr) >= min(va):  # type: ignore[type-var]
        raise LeakageError(f"train/val overlap: max(train)={max(tr)} >= min(val)={min(va)}")
    if test_dates:
        te = [_to_utc(d) for d in test_dates]
        if any(x is None for x in te):
            raise LeakageError("unparseable date in test split")
        if max(va) >= min(te):  # type: ignore[type-var]
            raise LeakageError(f"val/test overlap: max(val)={max(va)} >= min(test)={min(te)}")


def assert_independent_reference_book(eval_book: str, ref_books: Iterable[str]) -> None:
    """Ensure the evaluated sportsbook is excluded from the market reference consensus."""
    eb = eval_book.strip().lower()
    refs = {b.strip().lower() for b in ref_books}
    if eb and eb in refs:
        raise LeakageError(
            f"evaluated book '{eval_book}' cannot also appear in market reference books {sorted(refs)}"
        )


@dataclass
class WalkForwardGuard:
    """Stateful walk-forward audit tracker for a backtest run."""

    sport: str
    checks_passed: int = 0
    violations: list[str] = field(default_factory=list)
    unreconstructed_inputs: dict[str, str] = field(default_factory=dict)

    def note_unreconstructed(self, name: str, reason: str) -> None:
        self.unreconstructed_inputs[name] = reason

    def check_record(
        self,
        source_ts: datetime | str | None,
        retrieval_ts: datetime | str | None,
        t_pred: datetime | str,
        label: str = "record",
    ) -> None:
        try:
            validate_record_as_of(source_ts, retrieval_ts, t_pred, label=label, strict=True)
            self.checks_passed += 1
        except LeakageError as exc:
            self.violations.append(str(exc))
            raise

    def check_training_completed(
        self,
        train_end_times: Iterable[datetime | str],
        t_pred: datetime | str,
        label: str = "training_set",
    ) -> None:
        try:
            assert_completed_games_only(train_end_times, t_pred, label=label)
            self.checks_passed += 1
        except LeakageError as exc:
            self.violations.append(str(exc))
            raise

    def check_no_closing_input(
        self,
        inputs: Iterable[str] | Mapping[str, object],
        label: str = "model_inputs",
    ) -> None:
        try:
            assert_no_closing_line_as_input(inputs, label=label)
            self.checks_passed += 1
        except LeakageError as exc:
            self.violations.append(str(exc))
            raise

    def summary(self) -> dict:
        return {
            "sport": self.sport,
            "leak_checks_passed": self.checks_passed,
            "violations": list(self.violations),
            "leak_free": len(self.violations) == 0,
            "cannot_be_reconstructed": dict(self.unreconstructed_inputs),
        }


# --- V2.5 Priority 4: Game-specific UTC prediction horizons & strict timestamp validation ---
PREDICTION_HORIZONS_MINUTES: dict[str, int] = {
    "T-24h": 24 * 60,
    "T-6h": 6 * 60,
    "T-1h": 60,
    "T-15m": 15,
}


def prediction_time_for_game(
    game_start_utc: datetime | str,
    horizon: str = "T-1h",
    *,
    scheduled_start_utc: datetime | str | None = None,
) -> datetime:
    """Compute exact game-specific UTC prediction timestamp t_pred = anchor_start - horizon.

    For delayed starts (actual_start > scheduled_start), anchors to min(scheduled, actual)
    so a delay never leaks late injury reports past the original prediction horizon.
    """
    from datetime import timedelta
    if horizon not in PREDICTION_HORIZONS_MINUTES:
        raise LeakageError(f"Unknown prediction horizon '{horizon}' (expected one of {list(PREDICTION_HORIZONS_MINUTES)})")
    start = _to_utc(game_start_utc)
    if start is None:
        raise LeakageError("game_start_utc is required for game-specific timestamp validation")
    if scheduled_start_utc is not None:
        sched = _to_utc(scheduled_start_utc)
        if sched is None:
            raise LeakageError("scheduled_start_utc is unparseable")
        anchor = min(start, sched)
    else:
        anchor = start
    return anchor - timedelta(minutes=PREDICTION_HORIZONS_MINUTES[horizon])


def validate_feature_as_of(
    feature_name: str,
    source_ts: datetime | str | None,
    retrieval_ts: datetime | str | None,
    t_pred: datetime | str,
    *,
    allow_unreconstructed: bool = False,
) -> str:
    """Validate an individual feature against t_pred.

    Returns 'verified' if both timestamps exist and max(source_ts, retrieval_ts) <= t_pred.
    Raises LeakageError if any available timestamp is strictly after t_pred.
    Returns 'unreconstructed' if timestamps are missing and allow_unreconstructed=True.
    """
    tp = _to_utc(t_pred)
    if tp is None:
        raise LeakageError(f"{feature_name}: t_pred is missing")
    st = _to_utc(source_ts)
    rt = _to_utc(retrieval_ts)
    if st is not None and st > tp:
        raise LeakageError(f"{feature_name}: source_timestamp {st.isoformat()} > t_pred {tp.isoformat()}")
    if rt is not None and rt > tp:
        raise LeakageError(f"{feature_name}: retrieval_timestamp {rt.isoformat()} > t_pred {tp.isoformat()}")
    if st is None or rt is None:
        if allow_unreconstructed:
            return "unreconstructed"
        raise LeakageError(f"{feature_name}: missing source_timestamp or retrieval_timestamp")
    return "verified"


def filter_injuries_as_of(
    records: Sequence[Mapping[str, object]],
    game_start_utc: datetime | str,
    *,
    horizon: str = "T-1h",
    scheduled_start_utc: datetime | str | None = None,
    ts_key: str = "report_datetime",
    player_key: str = "person_id",
) -> list[dict]:
    """Filter injury report rows strictly <= game-specific t_pred (replaces fixed 22:00 UTC daily cutoff).

    Handles afternoon games, UTC timezone boundary crossings, same-day games, and delayed starts.
    Returns the latest pre-horizon record per player_key.
    """
    t_pred = prediction_time_for_game(game_start_utc, horizon, scheduled_start_utc=scheduled_start_utc)
    latest: dict[object, tuple[datetime, dict]] = {}
    for rec in records:
        ts = _to_utc(rec.get(ts_key))
        if ts is None or ts > t_pred:
            continue
        pid = rec.get(player_key)
        prev = latest.get(pid)
        if prev is None or ts >= prev[0]:
            latest[pid] = (ts, dict(rec))
    return [pair[1] for pair in latest.values()]
