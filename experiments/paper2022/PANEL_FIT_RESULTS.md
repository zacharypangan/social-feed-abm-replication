# Panel-Fit Results

Profile `paper_best_reading_panel_fit`. This is a test of the best-reading
model of Gausen, Luk and Guo (2022), not a literal or author-confirmed
replication. The strict ledger is unchanged.

- Config: `configs/paper2022_panel_fit.json`, declared before the full run.
- Full run: `outputs/paper2022_panel_fit/20261215T184746343707Z_200936f7fd92/`
  (ignored by git). 353,680 simulated runs in 31 minutes on 10 cores, from
  18:47 to 19:19 UTC on 2026-12-15 (2026-12-16 local time).
- Post-hoc checks: `20261215T184746343707Z_200936f7fd92_posthoc.json` beside
  the run, from `scripts/posthoc_paper2022_panel_fit.py`. They were chosen
  after the run finished and change none of its verdicts.

## Question

Table 3's probabilities stay fixed. Can the rules the paper leaves out be
fitted to its own chronological runs (Figs. 3(a), 5(a) and B.1(a), decoded in
`calibration_evidence.json`)? The fitted rules are:

- the reshare unit: a decision per viewed tweet (per item) or one per feed
  view (per view);
- the feed window: tweets from the last 1, 2, 3, 4 or 8 steps, or each
  neighbour's latest tweet however old;
- the posting rule: an online agent tweets with probability 0.05 to 1, or
  believers tweet the story only once;
- each case's probability spread: standard deviations of 0 to 2 times
  Table 3's means.

Tables 4, 5 and 7 are then predicted at the fit and tune nothing.

## Short answer

- **The chronological runs are reproduced.** Per item, a two-step window and
  a posting probability of 0.25 reproduce all three panels within five-run
  noise. The fit test gives p = 0.81 (Tupac), 0.46 (Bieber) and 0.82
  (Helric), and 0.81 together. Posting probabilities 0.2 and 0.3 fit as well.
  Every other setting is at least 24.8 log-likelihood units below the best,
  against a threshold of 10.3.
- **Tables 4, 5 and 7 are not reproduced.** The held-out test fails. Only 7
  of 24 cells match the paper's direction. Popularity gives the highest
  Phi_avg in only one case of three. At the fit, every Phi_avg change lies
  between -0.10 and +0.04 (300 runs). The paper's popularity changes are
  +6.04, +6.15 and +1.23.
- **Why: the feeds have nothing to choose from.** At the fit, a feed holds 4
  to 5 tweets, while agents read N_posts ~ Normal(40, 20) (Section 3.3). In
  98.5% to 98.8% of views the agent reads the whole feed, so all four feeds
  show the same tweets.
- **Bieber needs a boost.** Its fit takes the largest spread on the grid, 2
  times the means. Probabilities are clipped at 0, so this spread raises
  Bieber's mean probabilities 1.40 times. With no spread, Bieber's level is
  0.042 against the paper's 0.196.

## Design

The declaration fixed the grid, objective, stages, budgets, verdict rules and
four predictions before the full run.

| Stage | What | Runs per setting |
| --- | --- | ---: |
| F1 | Score all 132 mechanisms at 6 spread ratios | 100 |
| F2 | Re-score the 12 best and both reference settings on fresh runs | 400 |
| F3 | Draw 2,000 five-run panels from fresh runs of the best fit: the threshold for "fits as well", and the fit test | 2,000 |
| F4 | Helric at 1,000 agents and 50 followers; Bieber with the design's P_reject; the R2 recovery test under the fitted mechanism | 400 |
| F5 | Tables 4, 5 and 7 with the full simulator, at the best fit and the two other settings that fit as well | 60 and 30 |

- Objective: each panel step's five-run total of story tweets is scored as
  negative binomial with the simulated mean and variance, or Poisson when
  the counts are not over-dispersed, and summed over steps. Each case keeps
  its own best spread ratio.
- Fixed: Table 3, the directed-follow network, each neighbour's latest tweet
  as the feed source, and N_posts ~ Normal(40, 20). Helric runs with 2,000
  agents so that one tweet is worth 0.05 Phi, as in its panel.
- Seen before the declaration (listed in the config):
  - the recovery run;
  - an exploratory scan of 40 settings. Its lead was per item, a two-step
    window and posting probability 0.2, with levels of 0.062, 0.038 and
    0.029 against the paper's 0.059, 0.196 and 0.030;
  - timing runs, fast-versus-full comparisons and smoke runs.

  No feed table had been simulated with a posting probability below 1.
- After the declaration, a full-scale smoke run (4 to 6 runs per setting)
  checked execution and timing. Nothing changed after it.

So the per-item, two-step region was known before the declaration. This run
confirms it with fresh runs, the whole grid and fitted spreads. It is not an
independent discovery.

## F1 and F2: which settings fit

Best F1 log-likelihood for each value, as a gap below the overall best:

- Reshare unit: per item 0; per view 64.4.
- Feed window: 2 steps 0; 3 steps 41.0; latest tweet 64.4; 1 step 64.5;
  8 steps 82.0; 4 steps 87.9.
- Posting probability: 0.25 0; 0.3 6.5; 0.2 14.6; 0.4 27.5; 0.15 30.5;
  0.1 52.8; 0.7 64.5; 0.5 68.5; 0.05 71.6; 1 103.8. Believers tweeting the
  story once: 232.2.

F2 re-scores 13 settings on 400 fresh runs. Seven are shown:

| Setting | Log-likelihood | Gap | Spread ratios (Tupac, Bieber, Helric) | Fits as well |
| --- | ---: | ---: | --- | --- |
| Per item, 2 steps, posting 0.25 | -220.2 | 0 | 0, 2, 0.5 | yes |
| Per item, 2 steps, posting 0.3 | -223.4 | 3.2 | 0, 2, 0 | yes |
| Per item, 2 steps, posting 0.2 | -226.8 | 6.5 | 0, 2, 0.5 | yes |
| Per item, 2 steps, posting 0.15 | -245.0 | 24.8 | 1, 2, 1 | no |
| Per item, 2 steps, posting 0.4 | -249.4 | 29.2 | 0.25, 1.5, 0 | no |
| Per item, 3 steps, posting 0.15 | -264.1 | 43.9 | 0.25, 1.5, 0.25 | no |
| Per view, latest tweet, posting 1 (current selection) | -317.7 | 97.5 | 0.25, 2, 0 | no |

- The current selection is 97.5 below the best with fitted spreads, and
  285.3 below at the declared spread ratio of 0.5.
- The exploratory lead (posting 0.2) fits as well once each case has its own
  spread: 6.5 below, against 128.6 at ratio 0.5.

## F3: calibration and the fit test

- **Threshold.** A setting fits as well as the best if it is within 10.32
  units of it. That is the 95% point of how far the best re-fit beats the
  true setting, over 2,000 panels drawn from the best fit. The true setting
  re-fits best in only 37% of drawn panels. Five runs per step cannot
  separate posting probabilities 0.2 to 0.3.
- **Fit test.** The p-value is the share of drawn panels that are at most as
  likely as the paper's.
  - Declared values: 0.81, 0.46 and 0.82, and 0.81 together (0.05 needed).
  - These score the paper's panels at their own best fit, but the drawn
    panels at a fixed fit. That favours the paper slightly.
  - Re-fitting every drawn panel the same way (post hoc) gives 0.78, 0.40
    and 0.78, and 0.58 together.

Panel statistics, as mean Phi. None is outside the best fit's 95% range for
five-run panels.

| Case | Statistic | Paper | Best fit |
| --- | --- | ---: | ---: |
| Tupac | Step 1 | 0.160 | 0.293 |
| Tupac | Steps 2 to 8 | 0.023 | 0.062 |
| Tupac | Last third | 0.083 | 0.088 |
| Tupac | All steps | 0.059 | 0.078 |
| Bieber | Step 1 | 0.660 | 0.591 |
| Bieber | Steps 2 to 8 | 0.069 | 0.201 |
| Bieber | Last third | 0.300 | 0.194 |
| Bieber | All steps | 0.196 | 0.193 |
| Helric | Step 1 | 0.100 | 0.140 |
| Helric | Steps 2 to 8 | 0.018 | 0.032 |
| Helric | Last third | 0.038 | 0.037 |
| Helric | All steps | 0.030 | 0.037 |

The fit overshoots Tupac's first step. It is also flatter than Bieber's early
dip and late rise. Five-run panels are too noisy to reject either.

Log-likelihood and mean Phi at each spread ratio, for the best setting:

| Ratio | Tupac | Bieber | Helric |
| ---: | --- | --- | --- |
| 0 | -50.7 (0.080) | -221.9 (0.042) | -58.0 (0.035) |
| 0.25 | -50.9 (0.080) | -225.0 (0.042) | -57.7 (0.035) |
| 0.5 | -51.5 (0.084) | -234.5 (0.040) | -56.7 (0.035) |
| 1 | -66.6 (0.141) | -182.0 (0.061) | -66.4 (0.054) |
| 1.5 | -94.0 (0.236) | -128.8 (0.118) | -94.5 (0.089) |
| 2 | -159.2 (0.436) | -112.8 (0.192) | -143.8 (0.157) |

The paper's levels are 0.059, 0.196 and 0.030. Larger spreads raise the level
because clipping at 0 lifts the mean probabilities: ratio 2 lifts them 1.40
times. Bieber needs that lift and the other two cases do not.

Root error against the observed cascades (five-run mean, all observed hours):
Tupac 0.174, Bieber 0.391, Helric 0.086.

## F4: checks

- **Helric at another scale.** With 1,000 agents and 50 followers instead of
  2,000 and 100, the log-likelihood is -55.5 (spread ratio 1) against -56.7.
  The choice of scale makes no real difference.
- **Bieber with the design's P_reject** (0.0206 instead of the printed
  0.0634). The log-likelihood is -111.0 against -112.8, again at ratio 2,
  with a level of 0.225. That is slightly better, and it still needs the
  boost.
- **Recovery (R2) under the fitted mechanism.**
  - Tupac's Table 3 values are recovered: 0.52 noise units from the best
    fit, with 22% of search points fitting as well. No earlier reading
    recovered them.
  - Bieber's are not: 1.60 units from the best, and 59% of search points fit
    better.

## F5: Tables 4, 5 and 7 (held out)

Verdict: **fails.** Passing needed at least two thirds of the scored cells to
match the paper's direction, and popularity to give the highest Phi_avg in
all three cases. Only 7 of 24 cells match. Popularity gives the highest
Phi_avg only for Helric, by +0.08 in F5 and +0.04 at 300 runs.

Relative change in Phi_avg against the chronological feed:

| Case | Feed | Paper | F5 (60 runs) | Post hoc (300 runs) [95% interval] |
| --- | --- | ---: | ---: | --- |
| Tupac | popularity | +6.04 | -0.07 | -0.06 [-0.13, +0.03] |
| Tupac | belief | +1.42 | -0.04 | +0.02 [-0.06, +0.10] |
| Tupac | random | -0.04 | +0.05 | -0.06 [-0.13, +0.02] |
| Bieber | popularity | +6.15 | -0.23 | -0.10 [-0.18, -0.00] |
| Bieber | belief | +0.63 | -0.13 | -0.05 [-0.16, +0.07] |
| Bieber | random | -0.37 | -0.09 | -0.04 [-0.14, +0.07] |
| Helric | popularity | +1.23 | +0.08 | +0.04 [-0.01, +0.10] |
| Helric | belief | +0.52 | +0.01 | +0.00 [-0.05, +0.06] |
| Helric | random | -0.43 | +0.00 | -0.04 [-0.09, +0.02] |

- At the best fit, Phi_max changes are at most 0.13 in size (paper: up to
  +2.44), and belief purity changes are at most 0.02 (paper: -0.35 to
  +0.94). Under the
  current selection, the belief feed raised purity by 0.18 to 0.25
  (`RECOVERY_RESULTS.md`, R6). At this fit that effect is gone too.

## Why the feeds make no difference

This was measured post hoc, with 10 full-simulator runs per case and feed at
the best fit:

| Case | Tweets in a feed | Tweets read | Views that read the whole feed |
| --- | ---: | ---: | ---: |
| Tupac | 4.8 | 41.2 to 41.3 | 98.5% |
| Bieber | 4.5 to 4.7 | 41.0 to 41.1 | 98.6% |
| Helric | 4.2 to 4.3 | 41.1 to 41.3 | 98.8% |

The arithmetic: each agent follows about 100 accounts. With P_online about
0.1, posting probability 0.25 and a two-step window, that gives
100 x 0.1 x 0.25 x 2 = 5 tweets. A feed can rank tweets only when it holds
more than the agent reads. That happens in the few views where an agent
draws a small N_posts, and those views give the small changes above.

## Declared predictions

| | Prediction | Outcome |
| --- | --- | --- |
| P1 | The best fit has a posting probability below 1. | Held (0.25). |
| P2 | Bieber's best spread ratio is larger than Tupac's and Helric's. | Held (2 against 0 and 0.5). |
| P3 | With a window of at most two steps and a posting probability of at most 0.3: feeds hold fewer tweets than agents read, all four feeds show the same tweets, every Phi_avg change is within plus or minus 0.10, and the held-out test fails. | Did not hold as declared. The condition was met, the feeds were nearly identical and the test failed. But at 60 runs, Bieber's popularity and belief changes were -0.23 and -0.13. At 300 runs (post hoc), all changes were within 0.10. |
| P4 | Under the fitted mechanism, Table 3 still fits but is not identified. | Did not hold. Tupac's values are recovered and Bieber's are not. |

## What this means for the replication

- **Closer on the chronological runs.** For the first time, a declared and
  calibrated fit reproduces all three panels with Table 3's probabilities.
  Bieber, though, needs its spread to lift its probabilities 1.4 times.
- **No closer on the feed effects.** In this model family, the panels and the
  tables pull in opposite directions. The panels need sparse feeds. The
  paper's feed effects need feeds that hold more than the 40 or so tweets an
  agent reads. Settings that keep tweets visible longer (each neighbour's
  latest tweet, or windows of 4 or 8 steps) are all at least 64 units below
  the best. So are posting probabilities of 0.5 or more.
- **So the feed pool probably differs from our reading.** The paper states
  N_posts, so N_posts is not free. Suppose feeds drew on the whole network
  instead. At this fit they would then hold about 54 (Tupac), 44 (Bieber)
  and 100 (Helric) tweets per two steps, enough for ranking to matter.
  - If all four feeds drew on the whole network, the panels could test that,
    as this run did.
  - If only the popularity and random feeds did, only the tables could test
    it, and that run would be target-conditioned.

## Limitations

- Five runs per panel step. The fit test has limited power, and posting
  probabilities 0.2 to 0.3 cannot be told apart.
- Bieber's spread ratio is at the edge of the grid, so a wider grid might fit
  it better. Its spread partly stands in for higher means.
- The leading region was found by an exploratory scan before the
  declaration.
- F5 used 60 runs at the best fit. An earlier, unrecorded version of the
  post-hoc table check used 300 runs on other seeds. It also had a rounding
  difference in two belief-spread settings. It gave changes from -0.16 to
  +0.02. So changes of 0.1 to 0.15 are within run-to-run spread, and none
  comes near the paper's.
- The panel totals were read from figure pixels. At a few steps they could
  be off by one tweet.
- F1 to F4 use the fast simulator. The tests compare it with the full one and
  catch six planted mistakes in the new posting rule. Full-scale comparisons
  also agree. F5 and the post-hoc table check use the full simulator.
- The whole run uses one network type (directed follow) and one feed source
  (each neighbour's latest tweet).

## Next steps

- Test whole-network feeds, declared before running. There are two options:
  - all four feeds draw on the whole network, fitted to the panels as here,
    with Tables 4, 5 and 7 held out;
  - only the popularity and random feeds do, at this fit. This run would be
    labelled target-conditioned.
- Add to the author questions:
  - Do feeds draw only on followed accounts?
  - What spreads were calibrated?
