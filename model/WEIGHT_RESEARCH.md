# Internal weighting and park-factor research

The production ensemble combines the detailed sport-specific model (A) with
the scores-only Elo model (B). This is separate from the market-anchored
published forecast. Margin uses the moneyline model weights; total uses its
own weights. The research ledger freezes the actual component predictions and
weights from the first complete, non-carried pregame snapshot, comparing fixed
A weights of 0%, 25%, 50%, 65%, 80%, and 100% with the incumbent and the same-time
consensus. All alternatives are research only; no automatic promotion or change
to staking, model weights, or pick selection. Margin/total use mean absolute
error; winner uses Brier score and excludes ties.

A separate NFL comparison restores only the part of a recognized quarterback
availability adjustment that the existing blend attenuates, capped at three
points. It preserves the incumbent team-strength weights and never adds the
entire injury adjustment twice.

## Historical NFL replay

The committed `data/nfl_weight_audit.json` was generated against the public
nflverse/nfldata games.csv at the pinned source commit noted in the report.
The 2024 score-only proxy is used to select candidate weights, 2025 to validate,
and completed 2026 games through December 26 to assess retrospectively. All
same-day games are predicted before any final scores from that day update
ratings. The separate QB-margin replay uses frozen 2025 QB skill values and
previous-week starter inference, not actual future starter IDs or injury
reports. It is not a replay of the live play-by-play or injury model.

Run from model/ with a local copy of the pinned public CSV:
`python -m research.nfl_weight_audit --games games.csv --source SOURCE --out ../data/nfl_weight_audit.json`

## MLB park-factor audit

The current park factor is applied to each independent component separately;
a weighted average is not a second multiplication by the factor. Both
components can, however, learn venue-influenced historical scoring. The
park-neutral Elo challenger divides scoring-state inputs by the verified
historical home park factor, retaining ordinary Elo winner and margin updates
and applying the current park factor once during prediction. Unknown venue
games are left unnormalized; each team needs at least 10 historical games
and 90% verified venue coverage. The detailed MLB component is unchanged.

A separate GitHub Action runs a chronological 2024–2026 Elo-only park sensitivity
replay on the public MLB Stats API schedule and uploads a JSON artifact.
The static configured park factors are not point-in-time historical estimates,
so the retrospective check is a sensitivity analysis, not proof of improvement.
