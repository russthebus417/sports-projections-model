# Opening lines study, early_v3

**Changed Dec 30, 2026, before any new line had been counted.** The study line is now the nearest one a book really offers. Before, two books at 220 and 221 were saved as 220.5, which nobody could bet, so the game could never count (about a third of NBA totals when checked). Ties go to the line more books have, then to the one closer to our number, which never flatters us. Nothing else in the rules changed; the old state is in `early_lines_v2.json`. The observation log now holds changes only, and finished days are compressed.

**Checks sped up Dec 31, 2026, before any line we saw go up had been graded.** Coming days were checked about every 29 minutes. From 3 to 10 PM Eastern, tomorrow's NBA and college basketball games are now also checked in between, about every 10 minutes. No rule, cutoff or sample size changed. Lines first seen before the change were seen up to about 20 minutes later than they would be now, and the median wait to the next check will fall. On the first day, 5 of 8 NBA totals and 12 of 36 college totals had already moved off the feed's listed opener when we first saw them.

This is a prospective test. A quote in a free feed does not guarantee a sportsbook would accept a bet. All observations use the site's refresh schedule (see the Dec 31 note). No alerts, model changes or real bets come from this study.

## Which lines count?

| Market | Minimum gap from our first projection |
| --- | ---: |
| NBA total | 5 points |
| College basketball total | 3 points after both teams have played at least five games |
| College football spread | 3 points |
| College football total | 3 points |

We need a successful earlier check of the same game, provider event and market within three hours that showed no line. A missing event, failed request or rejected quote cannot establish that. The first line we can compare to our number is locked. If a published opener is known, we exclude moves greater than half a point. We require two-sided odds at the exact consensus number, at −115 or better on our side. The best qualifying price wins. Missing prices remain in the observation history and earn no profit or loss. Unknown opening times get a separate record.

The older price watch in `model/price_watch.py` continues independently with its original NBA and college basketball cutoffs of 3.65 and 5. It never feeds this study.

## What happens on the next check?

Keep the original side even if our projection changes. At the next usable check, shop the same number across the tracked books and record its best price, whether it still meets −115 and whether it matches or improves on the first price. Grade that opportunity separately at its own price. An explicit empty market counts as unavailable. Missing checks stay unknown. Track the elapsed minutes to each observation, including the first failure and the last success. Prices can disappear and return between observations. We cannot infer continuous availability.

## What counts as a promising result?

The primary measure is the average closing value of confirmed openers. Use the last strictly later two-book comparison at the same consensus number within the final hour before the scheduled start. Remove the vig from each book with the existing power method and average in log odds. When the line moves, use the existing `clv_gate.game_value` point-distribution approximation to price the original side and number. Closing value equals the estimated fair closing probability at our number times our decimal odds, minus one. Missing closes are excluded from this measure only. Actual return uses one unit per graded entry, pushes included at zero. The next-check record measures how reproducible the original opportunity was.

Each market has its own initial sample of at least 100 closing comparisons across at least 20 Eastern game days. Use a standard error clustered by game day. If the variance estimate is zero, keep collecting. Freeze a new sample size using the pilot variance, a 1.5% target effect against zero, 80% design power and a one-sided 5% family error rate divided across four markets. The normal approximation gives

```
required = max(100, ceil(pilot_n × (pilot_SE × (z_0.9875 + z_0.80) / 0.015)²))
```

Only later game days with entry times after the lock qualify. Freeze the result at the first update with the required closing comparisons and at least 60 new game days. The label “Promising” requires a mean of at least +1.5% and a positive adjusted lower bound. Power refers to the test against zero alone. The extra magnitude requirement makes the label harder to earn. A positive closing value does not establish profitable returns. There is no automatic promotion to “Validated” or to a play.

## Public files on model-data

- `early_lines_v1.json` archives the pre-study ledger. The one-time migration leaves the other records untouched.
- `early_lines.json` contains the start time, frozen rules, active observations, permanent graded rows and test plans. Full game cards expire after ten days. `early_watch.json` is the smaller summary for Today.
- `early_observations/YYYY-MM-DD.jsonl` retains each new feed check by UTC recording date. The quote arrays hold book, home margin or total, high-side price, low-side price, capture time and provider update time when known. The high side is home or over. The scheduled snapshots are the first observations at or inside each time window.
- `teammate_watch/SPORT-ID.json` records NBA, NFL and NHL player prices and projections. Each observation maps a player to an index in that player's history. Missing players stay missing. Each news event references the last prop observation before and the first at or after the news when available. The first report is a baseline. An observed status change may have been publicly known earlier. Confirmed NBA starters, injury reports, teammates and final box scores come from existing feeds. Exclude absent quotes and incomplete provider checks when researching delays. No change to a teammate's prop is attributed to news automatically.
