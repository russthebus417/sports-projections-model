# Same-game parlay estimates

Same-game parlay (SGP) odds are a free estimate, not a sportsbook quote. Books may price the same combination differently.

## Calculation

Each pair of legs from the same game is modeled with a Gaussian copula. Leg probabilities are converted to normal thresholds, and the increase or decrease in joint probability is calculated by integrating the bivariate normal density with respect to correlation, using 16-step Simpson integration.

Within a game with n legs, the natural logarithms of all pair ratios (joint probability divided by independent probability) are summed and multiplied by 2/n. There are n(n-1)/2 pairs, so the total weight is n-1. For two legs this is the exact Gaussian-copula pair probability. For more legs it is an approximation. Different games remain independent.

- **Price:** uses probabilities implied by the server's leg prices. Only pair ratios of at least 1 affect the price, so negative correlation never lengthens the payout. The combined decimal odds are then reduced by 3%, with a minimum of 1.000001 and a cap at the plain product.
- **Chance:** uses the model's or the chance bar's leg probabilities and includes both positive and negative correlations. No hold is applied. The result is capped at the smallest individual remaining probability.
- **Posting:** public.post_parlay calculates the price from server-stored legs and saves the coefficients in public.parlays.sgp_pricing. parlays.js mirrors the calculation for the slip preview.
- **Settlement:** pushed and voided legs are removed. The remaining winning legs are repriced with the saved coefficients. If no same-game pair remains, the result is the plain product without the additional SGP hold. If every leg is pushed or voided, the original units are returned.
- **Blocked combinations:** duplicate or opposite selections in the same market, a player's PRA combined with that player's points, rebounds, or assists, and any two moneyline/spread selections from the same game.
- **Suggestions:** +EV suggestions remain limited to one leg per game.

The correlation sign is reversed for each under in the pair. Team abbreviations are normalized before identifying teammates and opponents.

## Data

Most player-to-player correlations use the published teams/history/nba.json, nfl.json, and nhl.json season histories. Each player's stat is standardized against that player's own season, and at most 60 pairs per category per game are sampled. Season-history estimates weight the observation by games / (games + 100), with the remainder assigned to the prior.

Correlations between player props and game markets use prop_results.json matched against recent scores in dashboard.json. Props are measured against closing lines, totals against the stored total or projection, and team performance against projected margin. Binary correlations are converted to an approximate latent correlation with sin(pi * r / 2). These estimates weight the observation by games / (games + 30).

A category must have at least 20 games and 100 pairs to use data. Otherwise it keeps its prior. Player-correlation pairs within a game are not independent, which is why shrinkage is based on the number of games. These coefficients are a fixed snapshot and do not update automatically.

## Coefficients

| Relationship | Coefficient | Prior | Observed | Games | Source |
|---|---:|---:|---:|---:|---|
| NBA same player: points and rebounds | 0.186 | 0.10 | 0.204 | 481 | Season team history |
| NBA same player: points and assists | 0.111 | 0.10 | 0.113 | 481 | Season team history |
| NBA same player: points and threes | 0.620 | 0.45 | 0.656 | 481 | Season team history |
| NBA same player: rebounds and assists | 0.141 | 0.05 | 0.160 | 481 | Season team history |
| NBA same player: rebounds and threes | 0.067 | 0.03 | 0.074 | 481 | Season team history |
| NBA same player: assists and threes | 0.061 | 0.05 | 0.064 | 481 | Season team history |
| Other same-player stats | 0.299 | 0.15 | 0.320 | 721 | Season team history |
| NBA teammates | 0.007 | 0.03 | 0.002 | 481 | Season team history |
| NBA teammate assists and scoring | 0.066 | 0.12 | 0.054 | 481 | Season team history |
| NBA opponents | 0.008 | 0.08 | -0.006 | 481 | Season team history |
| NFL quarterback and teammate receiver | 0.215 | 0.40 | 0.134 | 228 | Season team history |
| NFL teammates | 0.009 | 0.03 | 0.000 | 240 | Season team history |
| NFL opponents | 0.023 | 0.05 | 0.012 | 240 | Season team history |
| NHL same player | 0.239 | 0.35 | 0.222 | 636 | Season team history |
| NHL teammates | 0.035 | 0.08 | 0.028 | 636 | Season team history |
| NHL opponents | 0.000 | 0.05 | -0.007 | 636 | Season team history |
| Other teammates | 0.050 | 0.05 | — | 0 | Prior |
| Other opponents | 0.030 | 0.03 | — | 0 | Prior |
| Player prop and game total | 0.152 | 0.20 | 0.086 | 81 | prop_results.json + recent scores |
| Secondary player prop and game total | 0.090 | 0.08 | 0.060 | 69 | prop_results.json + recent scores |
| Player prop and own team | 0.172 | 0.15 | 0.115 | 81 | prop_results.json + recent scores |
| Player prop and opposing team | -0.139 | -0.05 | -0.110 | 81 | prop_results.json + recent scores |
| Game result and game total | 0.030 | 0.03 | -0.017 | 81 | Prior |

