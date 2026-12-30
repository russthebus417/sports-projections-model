# Daily Top 5 and prop calibration

The Daily Top 5 is a prospective test, starting with NBA props and NHL shots. The full posted record and first three per game continue separately. No historical picks enter the new record. The method does not place bets or send alerts.

## Selection

Each day in Eastern time, the first eligible update in the hour starting at 11 am can lock one pick. The window at 5:30 pm can add three. The window at 8:30 pm can fill the remaining places up to five. A missed window stays empty. A successful scan can lock zero picks. The actual time, sportsbook, line and price stay fixed even after a scratch or price change. The number is the order of publication.

Use existing unpaused prop candidates, a board collected since the window opened and at most 15 minutes old, and games starting in at least 30 minutes. Require the same half-point line at the selected book and at least two others. Skip known outs, doubtful players, players with at least a 25% modeled chance of sitting, and repeat players or games. Individual sportsbook filters leave the shared test record unchanged.

Remove the vig from each other book's paired prices and average in log odds. Start with that estimate and add a fraction of the independent model's difference from it. A candidate must have a higher model probability and at least 2% estimated return at the quoted price. Sort by adjusted probability times decimal odds minus one within each window. The limit is the worst whole American price meeting the same 2% estimate at the same line. Actual availability and profitability remain unproven.

Grade one unit at the locked price. Missing results or inactive players are void, including games without results after 14 days. Use the ordinary prop closing-value calculation with a strictly later two-book observation in the final hour. A missing close does not remove a graded result.

## Learning probabilities

Use the first forecast per game, player and stat with two or more books, whether selected or not. Score the over conditional on no push. Compare the market, existing production probability, independent probability, 25%, 50% and 75% blends, and the prospective fitted blend. The NHL production probability already uses the market, so the new blend uses the independent shots estimate. Calibration uses the full market. Pick selection excludes the offering book.

Start at 25% model weight for each sport and stat. After 100 graded observations and 20 earlier Eastern game days, fit a weight from prior days only. With model minus market as x and outcome minus market as y, use (0.25 + sum of xy) / (1 + sum of x squared), bounded to [0, 1]. This regularizes the fit toward 25% when the data tell us little. These thresholds and the prior are experimental design choices.

Results shows 5-point probability bands and Brier scores. Approximate 95% ranges use game-day clusters when at least 20 days contribute. Log loss and all comparison methods are in daily_five.json on model-data. The full picks, locks and pending forecasts are in daily_five_state.json. Settled first forecasts and box scores are in prop_calibration/. A favorable sample does not automatically change production rules.

## College availability

Use the public HD Intelligence conference reports for SEC, ACC and Big Ten football and men's basketball, College Football Playoff football, and Big East and Atlantic 10 men's basketball. Only a unique match on game date and both schools can change an injury list. Explicit player statuses override conflicting secondary rows, including an explicit return to availability. Missing names, exempt players and pending reports give no evidence of health. The existing college player valuation models set any scoring changes.

The report must be published before the check and within 36 hours for basketball or 96 hours for football. A failed request can reuse a successful check for less than 30 minutes. Game cards show report and check times. The conference_history/ folder stores changed versions by game date, including the time Russdex first saw each version. Coverage depends on what the conferences publish.
