# College basketball: learning from the books while we have them

**Status: silent test. It changes no published number, makes no plays and is not proven.**

The books' earlier lines (`model/past_lines.py`) help our college basketball spreads, but they need a steady supply of new lines. This asks whether past closing lines can teach the model something it keeps. A small linear model learns the gap between our own number and the midpoint of the closing line and the final margin, from 41 inputs known that morning: ratings, last season, rosters, who sat, rest, pace, shooting and similar. Tonight's line is never an input.

## What the replay showed

Every game was replayed with only earlier games known. Each season from 2019 to 2023 was forecast by a model trained on the seasons before it, 23,778 games in all. This season was held out. Miss is the typical error (RMSE) on the final margin.

| | 2019-23 | 2026-27 through Dec 30 (2,146 games) |
|---|---:|---:|
| Our own number | 11.235 | 12.059 |
| Adjusted, no books | 11.210 | 12.058 |
| Live method (past lines) | 11.172 | 11.959 |
| Adjusted + past lines | 11.157 | 11.935 |
| Closing line | 11.129 | 11.649 |

- With past lines on, squared error fell by 0.33 against the live method in 2019-23 (90% range 0.15 to 0.50) and by 0.59 this season (-0.25 to 1.48). This season's range includes zero.
- Without any lines the gain almost vanished this season. It does not replace the books.
- It is still behind the closing line. Nothing here is a betting edge.

## Limits

- Lines are the spreads inside ESPN play-by-play files. Seasons 2024 to 2026 have none, and there are no totals. 431 games were dropped because the favorite and underdog looked swapped; the rule never reads the score.
- The replay has no injury reports, and the base model's own weights were fitted partly on 2021-22 and 2022-23.
- Two kinds of model and three targets (line, result, midpoint) were compared on 2019-23. An average of a linear and a tree model was chosen there. The linear half was then used alone because it needs no new package and did about as well; that choice came after this season's average had been seen.

## The live record

`.github/workflows/cbb-line-teacher.yml` runs up to seven times a day from November to April. It reads the published dashboard and writes only to the `cbb-test-data` branch. The first forecast for each game is locked before tip, the last one before tip is kept beside it, and only an exact match on game and both teams settles it. The weights are frozen. Games between the end of the replay and the first run have no saved adjustment, so they are left out of the test's past lines.

Nothing is judged before 400 graded games over 30 game days. The main measure is squared error against the live number on the first forecast. A result whose 90% range is above zero is ready for a person to review. Nothing is promoted automatically.

Reproduce from `model/`: `python -m research.cbb_line_teacher_study --data DIR`.
