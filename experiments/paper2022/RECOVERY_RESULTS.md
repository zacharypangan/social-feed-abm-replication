# Parameter-Recovery Results (`paper_best_reading_recovery`)

Status: a test of the best-reading model against the calibration in Gausen,
Luk and Guo (2022). It is not a literal or author-confirmed replication. It
selects no mechanism reading and changes no earlier result. Tables 4, 5 and 7
were predicted only in the last stage, and nothing was tuned on them.

## Answer in brief

- **Recalibrating cannot recover the published probabilities, because the
  calibration target says little about them.** Under the per-view reading
  (the current selection), Table 3 fits about as well as the best point
  found. So do 81% (Tupac) and 38% (Bieber) of the points in the authors' own
  search ranges.
- **Fig. 1's per-item rule and the deny-on-exposure rule are rejected** at
  the published values. Their errors there are well above their best fits.
- **No reading reproduces the chronological runs the paper shows.** At the
  published values, the paper's mean Phi is outside the range of simulated
  five-run groups in all 33 checks.
- **The clearest mismatch is how often believers tweet the story.** At the
  published P_online, the initial sharers alone would post about 26 story
  tweets in Tupac's steps 2 to 8 and 30 in Helric's steps 2 to 6, summed over
  five runs. The paper's panels show 8 and 9.
- **Under per view, the gap to the tables does not come from the probability
  values.** Equally good calibrations all predict almost no effect of curation
  on spread.

Errors below are root-mean-square errors between the mean Phi of five
chronological runs and the observed cascade, at observed hours, with the seed
step included.

## Run record

- Command: `python3 scripts/run_paper2022_recovery.py --workers 10`
- Run directory (ignored by git):
  `outputs/paper2022_recovery/20261214T054620458454Z_36cce55968de/`
- Config hash prefix `36cce55968de`; base seed `20221214`; 143,600 simulated
  runs in 8 minutes on 10 cores.
- Its `run_record.json` checksums match the current configs, evidence and
  cascade-tree files.
- Git state: uncommitted working tree on commit `960fab0`, recorded in
  `run_record.json`.
- Results are byte-identical with 1, 3 and 7 workers (checked on a reduced
  configuration).

## What was tested

Each reading is held fixed on the directed-follow network while the three
probabilities vary.

| Reading | Rule |
| --- | --- |
| Per view (current selection) | One reshare decision per feed view. |
| Per item (Fig. 1) | One reshare decision per viewed tweet. |
| Per item, 1 in 40 considered | As per item, but only 2.5% of viewed tweets get a decision. |
| Per item, deny on exposure | As per item, but a story tweet seen and not shared sends the agent to deny. |

Two predictions were recorded before the run:

- Per view: Table 3 lies among the near-best fits. This held at the declared
  spread, though Bieber passed only just (R2), and mostly failed by a small
  margin at other spreads (R5).
- Per item: the fit needs a P_reshare about 40 times smaller. On the error
  map (R4, published P_online), the best multiplier is 1/64 for Tupac and
  Helric, the smallest tested, and 1/8 for Bieber.

## What the paper reveals about its calibration

Sources and methods are in `calibration_evidence.json`.

- **Search ranges.** The Tupac probabilities match point 2716 of a Sobol
  sequence to every printed digit, on ranges [0.01, 0.1] for P_reshare and
  P_reject and [0.1, 0.15] for P_online. About 0.07% of random triples on the
  same grid match any point this way. Bieber matches point 1622 on two of its
  three values, with P_online in [0.05, 0.1]. The paper's calibration
  reference [26] also samples with Sobol sequences. R2 therefore searches the
  authors' own design.
- **A probable misprint.** Bieber's P_reject in Table 3 repeats P_online digit
  for digit (0.06335449). The sequence gives 0.0206 instead.
- **Fig. A.1 shows root-mean-square error,** although its axis says MSE.
- **The chronological panels can be read as counts.** The grey bands in
  Figs. 3(a), 5(a) and B.1(a) give the five runs' total story tweets at 25, 38
  and 29 steps.
- **The target is weak.** Over the steps the panels show, the paper's own
  runs have errors of 0.202, 0.399 and 0.102 (Tupac, Bieber, Helric). A model
  in which the story never spreads has 0.226, 0.400 and 0.119.

## R1: the published values against the paper's chronological runs

Mean Phi over each panel's steps, 400 runs per cell. An asterisk means the
paper's value is outside what groups of five simulated runs give (two-sided
tail share below 5%).

| Reading | Tupac | Bieber | Helric |
| --- | ---: | ---: | ---: |
| **Paper** | **0.059** | **0.196** | **0.030** |
| Per view (current selection) | 0.100* | 0.050* | 0.070* |
| Per item (Fig. 1) | 2.41* | 1.91* | 0.891* |
| Per item, 1 in 40 considered | 0.084* | 0.037* | 0.063* |
| Per item, deny on exposure | 0.307* | 0.310* | 0.168* |

- In the paper, Bieber spreads most. Under per view it spreads least, so one
  overall correction to the level cannot fix this reading.
- The other 21 cells give the same answer: three other spreads, Bieber with
  P_reject 0.0206, and Helric with 2,000 agents or 50 followers. Of all 33,
  only the two Bieber cells under deny on exposure are close to the limit
  (tail shares of 4.2% and 4.6%).
- The errors do not reveal this. Per view has an error of 0.198 over Tupac's
  panel steps, against 0.202 for the paper's own runs.

The shape of each panel:

| Case | Series | Step 1 | Steps 2 to 8 | Last third |
| --- | --- | ---: | ---: | ---: |
| Tupac | Paper | 0.160 | 0.023 | 0.083 |
| | Per view | 0.138 | 0.094* | 0.104 |
| | Per item | 0.350 | 0.666* | 4.86* |
| Bieber | Paper | 0.660 | 0.069 | 0.300 |
| | Per view | 0.108* | 0.054 | 0.047* |
| | Per item | 0.276* | 0.672* | 2.90* |
| Helric | Paper | 0.100 | 0.018 | 0.038 |
| | Per view | 0.091 | 0.067* | 0.069* |
| | Per item | 0.172 | 0.248* | 1.60* |

Tupac and Helric drop sharply after step 1 in the paper, but not in the
model. A direct count after the run explains it. Every reading here lets
believers tweet the story each time they are online, so the initial sharers
alone exceed the paper's totals:

| Case | Steps | Paper, five runs | Initial sharers alone, expected | Chance of a total this low |
| --- | --- | ---: | ---: | ---: |
| Tupac | 2 to 8 | 8 | 26 | about 0.0001 or less |
| Helric (12 initial sharers) | 2 to 6 | 9 | 30 | below 0.0001 |

This does not depend on the reshare rule. Section 3.1 does say that online
agents "sample probabilities to determine whether they post a tweet", but it
names no such probability, and Fig. 1 draws a tweet on every branch.

## R2: would a calibration have chosen Table 3?

Each reading was recalibrated over the first 512 points of the authors'
design. A noise unit is the standard deviation of the five-run error at the
best fit. Table 3 is recovered if it is within one unit of the best fit and at
most 25% of the search points are.

| Reading | Case | Verdict | Error at Table 3 | Best error | Gap (noise units) | Search points that fit as well |
| --- | --- | --- | ---: | ---: | ---: | ---: |
| Per view (current selection) | Tupac | fits, not identified | 0.182 | 0.177 | 0.31 | 81% |
| Per view (current selection) | Bieber | fits, not identified | 0.383 | 0.377 | 0.99 | 38% |
| Per item (Fig. 1) | Tupac | not recovered | 3.375 | 0.453 | 97.9 | 0% |
| Per item (Fig. 1) | Bieber | not recovered | 2.051 | 0.379 | 656 | 6% |
| Per item, 1 in 40 considered | Tupac | not recovered | 0.188 | 0.180 | 1.35 | 48% |
| Per item, 1 in 40 considered | Bieber | fits, not identified | 0.388 | 0.382 | 0.99 | 52% |
| Per item, deny on exposure | Tupac | not recovered | 0.295 | 0.182 | 22.2 | 3% |
| Per item, deny on exposure | Bieber | not recovered | 0.407 | 0.373 | 3.98 | 41% |

- No reading recovers Table 3. Per view is the only one that fits both cases.
- Choosing a point is largely luck. Under per view, one noise unit (0.0058
  for Tupac and 0.0053 for Bieber, in squared error) is larger than the
  interquartile range of the expected error over the whole search space
  (0.0028 and 0.0033).
- Tupac's noise unit is inflated by rare large cascades at its best fit. With
  the 0.0023 typical elsewhere, the gap is 0.79 units and 64% of points fit as
  well, so the verdict is the same.
- Every reading wants a much higher Tupac P_reject. The 16 blocks of 32
  points have best points with a median P_reject 4.7 to 6.0 times the
  published value. Removing sharers faster offsets their constant tweeting.

## R3: a free search, and Helric (Table 6)

The repository's surrogate search, with three means and three standard
deviations free in [0, 0.2]. Values are the fitted probability (its mean after
clipping to [0, 1]) over the published one, for the best of five restarts.

| Reading | Case | Error | P_reshare | P_reject | P_online |
| --- | --- | ---: | ---: | ---: | ---: |
| Per view (current selection) | Tupac | 0.167 | 3.89 | 7.19 | 0.48 |
| Per view (current selection) | Bieber | 0.370 | 1.21 | 1.84 | 3.07 |
| Per view (current selection) | Helric | 0.078 | 0.21 | 21.65 | 1.52 |
| Per item (Fig. 1) | Tupac | 0.187 | 0.03 | 9.86 | 0.81 |
| Per item (Fig. 1) | Bieber | 0.371 | 0.11 | 2.37 | 1.36 |
| Per item (Fig. 1) | Helric | 0.082 | 0.00 | 15.75 | 0.91 |
| Per item, 1 in 40 considered | Tupac | 0.171 | 0.62 | 12.51 | 1.78 |
| Per item, 1 in 40 considered | Bieber | 0.374 | 2.60 | 1.32 | 1.55 |
| Per item, 1 in 40 considered | Helric | 0.079 | 2.05 | 20.49 | 1.37 |
| Per item, deny on exposure | Tupac | 0.183 | 0.81 | 11.76 | 0.42 |
| Per item, deny on exposure | Bieber | 0.374 | 0.76 | 1.25 | 0.60 |
| Per item, deny on exposure | Helric | 0.084 | 1.22 | 28.59 | 0.82 |

- The search does not return the published values for any case.
- Restarts with almost the same error land far apart. For per view on Tupac,
  five restarts with errors of 0.167 to 0.177 give P_reshare from 1.0 to 5.1
  times the published value.
- Helric agrees with Tupac: all 20 restarts want a P_reject 12 to 29 times the
  published one.

## R4: is there one best point?

The error over P_online (0.5, 1 and 2 times published) and P_reshare (1/64 to
4 times), with P_reject as published.

- **P_reshare is not identified under per view.** At the published P_online,
  cutting P_reshare to 1/64 barely moves the error: 0.185 against 0.183 for
  Tupac, 0.393 against 0.386 for Bieber and 0.086 against 0.088 for Helric.
  The target cannot tell whether the story was reshared at all.
- **The two probabilities trade off.** For Tupac, half the P_online with four
  times the P_reshare fits slightly better (0.175) than the published pair.
- **Per item rules out large values only.** The error is 3.60 for Tupac at the
  published P_reshare and falls to 0.184 at 1/64 of it.

## R5: other spreads

R2 for per view, with other standard deviations for the probabilities. The
paper calibrates them but does not print them.

| Spread | Case | Verdict | Gap (noise units) | Search points that fit as well |
| --- | --- | --- | ---: | ---: |
| None | Tupac | not recovered | 1.15 | 58% |
| None | Bieber | not recovered | 1.10 | 42% |
| Equal to the mean | Tupac | not recovered | 1.44 | 39% |
| Equal to the mean | Bieber | fits, not identified | 0.95 | 53% |
| Equal to the mean, redrawn at every decision | Tupac | not recovered | 1.49 | 30% |
| Equal to the mean, redrawn at every decision | Bieber | not recovered | 1.01 | 45% |

The per-view pass in R2 is therefore borderline: across the eight tests, the
gap runs from 0.31 to 1.49 against a limit of 1. That many search points fit as
well holds in all eight.

## R6: Tables 4, 5 and 7 at equally good calibrations

Per view, the only reading that fits both cases. Relative change against the
chronological feed, at the published values and at the four best-fitting R2
points. Helric has no known search range, so only its published values ran.

| Cell | Paper | At the published values | Range over the best fits |
| --- | ---: | ---: | --- |
| Tupac popularity Phi_avg | +6.04 | +0.08 | -0.20 to +0.21 |
| Tupac popularity Phi_max | +1.11 | +0.00 | -0.03 to +0.01 |
| Tupac belief Phi_avg | +1.42 | +0.05 | -0.09 to +0.19 |
| Tupac random Phi_avg | -0.04 | +0.09 | -0.19 to +0.19 |
| Tupac belief purity | +0.32 | +0.25 | +0.26 to +0.27 |
| Bieber popularity Phi_avg | +6.15 | -0.12 | +0.09 to +0.15 |
| Bieber popularity Phi_max | +2.44 | +0.00 | -0.04 to +0.04 |
| Bieber belief Phi_avg | +0.63 | +0.24 | -0.07 to +0.06 |
| Bieber random Phi_avg | -0.37 | +0.07 | -0.24 to +0.15 |
| Bieber belief purity | +0.58 | +0.18 | +0.20 to +0.21 |
| Helric popularity Phi_avg | +1.23 | +0.04 | n/a |
| Helric belief purity | +0.94 | +0.24 | n/a |

The paper's value is inside the range in 2 of 18 cells, both near zero. The
full table is in the run's `report.md`.

## An exploratory lead (not part of the declared run)

After the run, a scan asked which existing model options could follow the
three chronological panels at the published probabilities. It used only those
panels. It tried 40 combinations of reshare rule, feed window, posting
probability and story posting (30 runs each), then re-ran the best one and
seven neighbours with fresh seeds (100 runs each).

In the re-run, the closest option keeps Fig. 1's per-item rule, shows only
posts from the current and previous step, and lets an online agent post with
probability 0.2. Asterisks are as in R1:

| Case | Series | Step 1 | Steps 2 to 8 | Last third | All steps |
| --- | --- | ---: | ---: | ---: | ---: |
| Tupac | Paper | 0.160 | 0.023 | 0.083 | 0.059 |
| | Lead | 0.295 | 0.054 | 0.063 | 0.062 |
| Helric (2,000 agents) | Paper | 0.100 | 0.018 | 0.038 | 0.030 |
| | Lead | 0.121 | 0.021 | 0.030 | 0.029 |
| Bieber | Paper | 0.660 | 0.069 | 0.300 | 0.196 |
| | Lead | 0.302* | 0.041 | 0.028* | 0.038* |

- This is the first option here that keeps Fig. 1's per-item resharing and
  also matches the paper's level for two cases at the published probabilities.
- Bieber stays too low. Wide spreads help: with posting probability 0.3 and
  all three standard deviations at 0.1, its level is 0.148 and no statistic is
  outside. The same spreads make Tupac and Helric too high, so the spreads
  would have to differ by case.
- It is a hypothesis. It was picked after seeing the panels, and a few
  statistics on five published runs are a lenient test.
- Its predictions for Tables 4, 5 and 7 have deliberately not been computed,
  so the tables stay a clean test.

Scripts and output (ignored by git):
`outputs/paper2022_recovery_exploration/20261214_panel_scan/`.

## Design record

- The readings, ranges, statistics and verdict rules were declared in
  `configs/paper2022_recovery.json` on 2026-12-14, before the full run. Its
  `seen_before_declaration` list records what was already known, including two
  smoke runs.
- After the first smoke run only the run budgets changed. They grew for R1 to
  R5, which use the fast simulator, and shrank for R6, which uses the full
  one. R6 ran 20 times at the published values and 10 times per fitted point.
- Finished cells were read while later stages were still running. Nothing was
  changed or re-run.
- The comparison of noise with the error's interquartile range, and the count
  of tweets by initial sharers, were added after seeing the results.

## Checks on the fast simulator

R1 to R5 use `paper2022/chronological.py`, which is roughly 10 to 40 times
faster than the full simulator under the chronological feed.

- Tests compare the two on five readings and fail when any one of five rules
  is deliberately broken.
- It agrees with earlier recorded full-scale runs of the full simulator in 12
  comparisons (four readings, three cases; every gap below 1.4 standard
  errors).
- One configuration looked off in a first comparison (2.7 standard errors). A
  re-test with fresh seeds and 24,000 runs per simulator found differences of
  at most 0.5%, all below one standard error.

## Limitations

- R2 covers Tupac and Bieber only. No Sobol point matches all of Helric's
  printed values, so its search ranges are unknown.
- The Sobol match was found after looking at the printed digits. It is strong
  for Tupac and weak for Bieber alone.
- The panel totals were read from figure pixels. At a few steps they could be
  off by one tweet.
- The one-unit limit in R2 is a convention, and the per-view results sit close
  to it.
- All readings share one network type and a feed of each neighbour's latest
  post. In earlier runs the alternatives moved Tupac's chronological level by
  at most 2.7 times (`BEST_READING_RESULTS.md`), too little to close the gaps
  of 10 to 41 times under per item.

## Next steps

- Fit the posting probability, feed window and spreads to the three
  chronological panels, declared before running, with Tables 4, 5 and 7 held
  out as the final test. Done: see `PANEL_FIT_RESULTS.md`.
- Ask the authors:
  - What probability decides whether an online agent tweets? Do believers
    tweet the story every time?
  - Does a feed show only tweets from the current or previous step?
  - What standard deviations were calibrated, and over what ranges?
  - Is Bieber's P_reject in Table 3 a misprint?
  - Did the Helric case use 2,000 agents, or 50 followers?
  - Is the axis of Fig. A.1 RMSE rather than MSE?
