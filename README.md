# Sports Projections

Interactive, mobile-first dashboard for the Bertino sports projection model. It is a static site: plain HTML, CSS, and JavaScript, with no build step and no external CDNs.

**Paper-tracking mode.** Every projection, probability, stake, and backtest number is read from the published JSON. Nothing on this site places a bet.

Live site: https://russthebus417.github.io/sports-projections-model/

## Views

- **Game day** — a compact cheat sheet for the published slate: projected team scores, win probabilities, best stored moneyline quotes, model vs market spread/total, and stored research signals. Filter by sport, team, signal presence, or saved matchups. Saved games are kept on this device and separated by sport and event ID. Expand a card for exact-line probabilities, quotes, scenario toggles, simulation quantile charts, line movement, and projection drivers.
- **Signals** — consolidated discrepancies across sports and markets, filterable by sport, market, tier, and paper positions vs all research signals. Stakes are the stored exposure-capped paper fractions (1.0% per bet, 1.5% per game, 5.0% per slate).
- **Calculator** — bankroll saved in the browser (default $1,000), slate exposure meter, custom American-odds EV and quarter-Kelly, and a two-way proportional devig.
- **Performance** — live prospective paper-tracking. When no completed games have been graded, this view says so and shows zero graded games.
- **Audit** — historical backtest and challenger audit, kept separate from live paper-tracking. Includes untouched-test game counts, odds-covered counts, Brier scores versus the close, NHL randomized-PIT coverage, and the shadow-only challengers.

## Data

- `data/dashboard.json` — slate, signals, live performance, and the historical audit summary.
- `data/backtest_v25_report.json` — V2.5 backtest report, used for odds-covered test counts.

The page checks both published JSON files on load, when Refresh is tapped, and approximately every minute while visible and not editing a field. Refresh does **not** trigger the projection engine. The header shows the original dashboard publication timestamp in Eastern Time. A snapshot older than 30 minutes, an invalid timestamp, or a failed subsequent refresh produces a visible warning; the last successfully loaded slate is retained in memory on refresh failure. Quote age refers to the age recorded at snapshot generation, not the current age.

### Total-probability compatibility

The V2.4 exporter used under/over ordering for the total probability pairs despite labels claiming over/under. The frontend corrects this for the known V2.4 / V2.5-wave2 snapshot format without changing the published JSON, signals, stakes, or history. For future exports, set `meta.total_probability_order` to `"over_under"` after correcting the exporter (or `"under_over"` for legacy ordering). Unrecognized formats do not display unverified total-side probabilities. Projected lines and the actual consensus thresholds used to evaluate probabilities are distinct; market-informed probabilities are shown at the exact stored signal quote only.

## Add to Home Screen

`manifest.json`, `icon.svg`, and PNG icons let iOS and Android install the site as a home-screen app.

## Local preview

```bash
python3 -m http.server 8765
```

Then open http://127.0.0.1:8765/.

## Offline smoke tests

Run `node tests/companion.test.js` to test rendering, probability mapping, exact line formatting, saved games, refresh failure, and tab navigation without external dependencies.

## Live connection (prepared; model hosting pending)

The website can receive validated snapshots through real-time Server-Sent Events from the optional Python gateway in `live_backend/`. The live endpoint is disabled by default in `data/live-config.json`; the existing published JSON remains the source until a real model service is connected. See [the live service setup](live_backend/README.md). No credentials belong in this public repository.

## Zero-budget automatic model refresh

The V2.5 engine is in `model/`. The workflow `.github/workflows/free-projections.yml` uses public standard GitHub runners and the model's free feed routes only. It runs on a half-hour schedule (and can be dispatched manually); schedules may be late. It gathers pregame data, performs the actual model pipeline, attempts periodic grading, and publishes **only the validated public dashboard JSON** to the separate `model-data` branch. The web app reads that branch and falls back to the existing published JSON. A failed or empty update cannot erase the last successful dashboard. No paid odds key is used.

A Render gateway is optional: configure the free gateway with a private writer token, put `LIVE_BASE_URL` and `PUBLISH_TOKEN` in GitHub Actions secrets, then configure its URL in `data/live-config.json`. Until then the app reads the automatically generated branch. Render free hosting may sleep, so it is a delivery option, not a guaranteed always-on engine. It does not make the underlying free upstream feeds instant.

**History:** the source ZIP did not include the prior SQLite database or the V2.3 backtest report. The new prospective model records are started cleanly and cached in GitHub Actions for best-effort persistence; cache eviction can interrupt historical continuity. Caches and data branches contain only public sports data, never credentials. The existing V2.5 historical audit report remains separate. The offline test suite has two artifact-dependent tests that require the missing source artifacts; all other supplied suites passed in the local compatibility environment.
