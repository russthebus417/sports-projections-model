# Sports Projections

Interactive, mobile-first dashboard for the Bertino sports projection model. It is a static site: plain HTML, CSS, and JavaScript, with no build step and no external CDNs.

**Paper-tracking mode.** Every projection, probability, stake, and backtest number is read from the published JSON. Nothing on this site places a bet.

Live site: https://russthebus417.github.io/sports-projections-model/

## Views

- **Slate** — sport filters, team search, and sorting by start time, top EV, top stake, or closest spread (smallest gap between the model spread and the consensus spread). Each card shows the projected final score, fair spread and total, market-independent vs market-informed probabilities, consensus lines, best-book prices, quote age, and degraded/stale warnings. Open a game for Questionable/Day-To-Day scenario toggles (Weighted Mix / Star Plays / Star Out), simulation quantile charts, open-to-current line movement, and projection drivers.
- **Signals** — consolidated discrepancies across sports and markets, filterable by sport, market, tier, and paper positions vs all research signals. Stakes are the stored exposure-capped paper fractions (1.0% per bet, 1.5% per game, 5.0% per slate).
- **Calculator** — bankroll saved in the browser (default $1,000), slate exposure meter, custom American-odds EV and quarter-Kelly, and a two-way proportional devig.
- **Performance** — live prospective paper-tracking. When no completed games have been graded, this view says so and shows zero graded games.
- **Audit** — historical backtest and challenger audit, kept separate from live paper-tracking. Includes untouched-test game counts, odds-covered counts, Brier scores versus the close, NHL randomized-PIT coverage, and the shadow-only challengers.

## Data

- `data/dashboard.json` — slate, signals, live performance, and the historical audit summary.
- `data/backtest_v25_report.json` — V2.5 backtest report, used for odds-covered test counts.

The page fetches both files with a cache-busting timestamp on load and when Refresh is tapped. "Last updated" is the dashboard generation time in Eastern Time.

## Add to Home Screen

`manifest.json`, `icon.svg`, and PNG icons let iOS and Android install the site as a home-screen app.

## Local preview

```bash
python3 -m http.server 8765
```

Then open http://127.0.0.1:8765/.
