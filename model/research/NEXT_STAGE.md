# Next-stage research — December 27, 2026

Research only. No changes to live projection weights, staking, selection gates or college basketball.

## Results through December 26

- **UFC:** 3,979 exact date + normalized fighter-name pairs with closing moneylines; 3,705 had adequate defensive history. No-vig closing probabilities had Brier 0.425123 and favorite accuracy 66.29%, versus 0.478222 and 58.52% for record + defense + layoff, and 0.482959 / 58.19% for record only. The improvement is a modest retrospective reduction in probability error, but the model is materially behind closing prices. Closing archive ends March 28, 2026 and has no per-book capture timestamps; the archive maintainer crosschecked against BestFightOdds. Exact joining excludes ambiguous and unpriced fights. This does not establish betting profitability.
- **Soccer:** XG Mind's free historical provider-reported xG data has a 30-day release lag, enforced in replay. The tandem of goals and delayed xG improved Brier in four of five leagues overall, but was slightly worse than goals alone in the partial 2026/27 sample (487 matches, 0.57374 vs 0.572907). The separate current open-matchday feed's actual paired xG coverage was only 0–6% across the five leagues when checked. Do not label either as a comprehensive fresh shot-based xG feed. The archive includes only fixtures with xG coverage; this is not a market comparison, and provider xG methodology has not been independently validated.
- **NCAAF:** 1,675 QB-ready games in the paired train/validation/holdout cohorts; 384 in 2026. Previous game's competitive passing leader as an inferred starter, prior player-ID EPA relative to team adjusted passing efficiency, no same-day results. The addition of QB-specific information improved margin MAE from 12.7099 (team efficiency) to 12.7044, but total MAE was worse than score-only. Both trail the sportsbook closing comparator. Does not reconstruct time-stamped injuries, confirmed starters, or QB rushing EPA; the preexisting injury adjustment remains untouched.

Machine-readable results: [UFC](results/next-stage-2026-12-26/ufc_market.json), [soccer](results/next-stage-2026-12-26/soccer_lag.json), [college football](results/next-stage-2026-12-26/ncaaf_qb.json).

## Forward shadow tracking

The new independent workflow reads the live dashboard every six hours, fetches UFCStats and the delayed xG archive and freezes the first eligible pregame candidate and current model probability using stable matchup IDs. First complete market comparisons are frozen separately with contemporary quotes (never attach later market odds to the earlier prediction). It grades once the official dashboard has a final score. UFC requires sufficient prior UFC fight and defense history. Soccer requires exact normalized club names, adequate archived xG history and a bounded source age. The ledger lives on the separate `extended-research-data` branch; it is never merged into live game numbers. Missing feed, names, market or history results in fewer observations, not made-up inputs. The soccer current goals component uses the same delayed archive, so prospective forecasts should be understood as a delayed-data challenger, not the historical replay's unavailable current-day goal history.

## Sources and reproducibility
- UFCStats historical CSV data: https://github.com/Greco1899/scrape_ufc_stats
- UFC closing archive: https://github.com/AnthonyOlakangil/fightline-ml/tree/main/data/raw/odds_snapshot_2026-10-09
- XG Mind, CC-BY-4.0, 30-day lag: https://github.com/ddzyx/xgmind-football-xg-dataset (derived aggregate metrics only; attribution to XG Mind).
- Current free non-commercial soccer research feed: https://github.com/oladeeayo/open-matchday
- College football play-by-play: https://github.com/sportsdataverse/sportsdataverse-data/releases/tag/espn_cfb_pbp

From `model/` run:
```
python -m unittest discover -s tests -p test_next_stage.py
python -m research.next_stage --sport ufc_market --through 2026-12-26 --output research/output/ufc_market.json
python -m research.next_stage --sport soccer_lag --through 2026-12-26 --output research/output/soccer_lag.json
python -m research.next_stage --sport ncaaf_qb --through 2026-12-26 --output research/output/ncaaf_qb.json
```
Historical sources may be revised; the committed initial reports preserve the observed audit. For the next live phase, keep models separate and collect a fresh matched slate before changing weights.
