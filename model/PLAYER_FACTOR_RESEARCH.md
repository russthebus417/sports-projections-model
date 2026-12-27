# Player-specific NBA and NHL research

The published structural model, Elo weights, market blend and play selection
are unchanged. The existing NBA and NHL research ledgers freeze the first
eligible pregame comparison per game, variant and market, then grade against
the same games and contemporaneous market lines. No automatic promotion.

* NBA player injury split: replace the generic 70/30 offense/defense split
  with separately rated player components wherever verified, respecting the
  existing injury cap and leaving unidentified players' baseline treatment
  unchanged. The lineup split compares expected minutes with the 75% season /
  25% recent rotation population, using dated player impacts from strictly
  before the game date and requiring at least 85% rated minutes. It changes
  totals only; the NBA lineup margin already includes player net impact.
  The lineup split and individual injury split are alternative, overlapping
  comparisons, not stacked with the existing rotation scoring challenger.
* NHL skater availability: match reported absent/uncertain skaters to their
  team and name, use five-on-five on/off expected-goal differences, shrink
  heavily for small ice-time samples, scale by expected availability and
  attendance already reflected in season ratings. No goalie or power-play
  adjustment is added by this variant. An unmatched player is not treated
  as healthy.
* NHL recent form: compare opponent-adjusted last eight available five-on-five
  games to the same prior-date season history, with recency decay, minimum
  sample and coverage checks, and caps. The comparison uses season-to-date
  opponent ratings at forecast time; it is not a historical causal estimate.
  No additional rest, goalies, or special-teams effects are inferred.
* Both sports' new component deltas respect the actual internal Model A share
  separately for margin and total, or use full A when no ensemble exists.

NHL expected-goals data: [MoneyPuck.com](https://moneypuck.com/data.htm),
downloadable data for non-commercial use. On/off effects are observational,
not causal; these priors require out-of-sample validation. The NBA data is
from the existing sportsdataverse current-impact and game-log feeds.
The read-only live-factor workflow checks source availability separately
from the fixture-based regression tests.

The earlier 2024–2026 MLB park sensitivity result is committed as
`data/mlb_park_audit.json`. It compares the Elo scoring submodel alone
using configured (not contemporaneous historical) park factors, not the
full live MLB model.
