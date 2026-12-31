# Whole-Network Feed Test: Declaration

Declared 2026-12-19, before any simulation with whole-network feeds. This is a
test of the best-reading model of Gausen, Luk and Guo (2022), not a literal or
author-confirmed replication. The strict ledger is unchanged.

After the commit that adds this file, only the "How to run" section may
change (to record commands and resources once a pilot has timed them). Any
other change is a deviation and must be listed under "Deviations" with its
date and reason.

## Hypothesis

The panel fit (`PANEL_FIT_RESULTS.md`, run
`20261215T184746343707Z_200936f7fd92`) reproduces all three chronological
panels with Table 3's probabilities, but the held-out Tables 4, 5 and 7 fail.
At that fit a feed holds 4 to 5 posts while agents read about 40
(N_posts ~ Normal(40, 20)), so every feed shows the same posts.

H: the paper's feeds draw candidate posts from the whole network, not only
from followed accounts. If H is right, then with Table 3 fixed:

1. a whole-network setting reproduces the three chronological panels
   (Figs. 3(a), 5(a) and B.1(a)); and
2. at that fit, Tables 4, 5 and 7 pass the held-out rule used for the panel
   fit (below).

## Reasoning behind the predictions (inference, not evidence)

Under per-item reshares, the chance that a view produces a story retweet
grows with the number of story posts read, roughly
min(feed size, N_posts) x the share of posts that are story posts. The
panels pin that reach down. With followed-account feeds the fit reached it
with feeds of about 5 posts. With whole-network feeds of 44 to 100 posts an
agent reads about 8 times as many posts, so at the same posting rule the
story should spread far faster than the panels allow. A per-item fit can
undo that only by shrinking the pool again (a lower posting probability or a
one-step window), which would bring back feeds that hold fewer posts than
agents read. Under per-view reshares one viewed post gets the decision
whatever the feed size, so a per-view fit could keep large feeds; per view
was 64.4 log-likelihood units below the best under followed-account feeds.

## Block A: the declared test (all four feeds on the whole network)

Identical to the panel fit (`configs/paper2022_panel_fit.json`) except:

- `fixed_overrides.feed_pool = "whole_network"`: every feed's candidates are
  the posts of every other agent, within the same feed window. The
  directed-follow network is still built and still sets follower counts
  (used by the popularity score) and the Phi scale (N_agents / N_followers).
  Nothing else in the model changes.
- The posting grid adds probabilities 0.01, 0.02, 0.03, 0.05 and 0.075
  (180 mechanisms instead of 132), because whole-network feeds reach far more
  posts per view.
- New seed (20221219) and output root (`outputs/paper2022_whole_network_feed`).
- The second reference setting is the followed-pool panel fit's mechanism
  (per item, two-step window, posting probability 0.25), run here with
  whole-network feeds. The current selection stays the first.
- Stages F1 to F5, budgets, objective, spread ratios (0 to 2), case
  settings (Helric at 2,000 agents), the F3 threshold and fit test, the F4
  checks and the F5 verdict rule are unchanged.

The exact config, to be saved byte for byte as
`configs/paper2022_whole_network_feed.json` (the runner may not change it):

```json
{
  "schema_version": "1.0",
  "profile": "paper_best_reading_panel_fit",
  "declared": "2026-12-19",
  "declaration": "experiments/paper2022/WHOLE_NETWORK_FEED_DECLARATION.md",
  "description": "Whole-network feed test (block A) of the best-reading model of Gausen, Luk and Guo (2022). Identical to configs/paper2022_panel_fit.json except that every feed draws candidate posts from every other agent (feed_pool whole_network), the posting grid is extended downwards, the seed and output root are new, and the second reference setting is the followed-pool panel fit. Table 3's probabilities stay fixed. Tables 4, 5 and 7 are held out: they are simulated only in F5, after the fit is final, and tune nothing. Results are a test of the best-reading model, not a literal or author-confirmed replication.",
  "base_config": "configs/paper2022_best_reading.json",
  "calibration_evidence": "experiments/paper2022/calibration_evidence.json",
  "seed": 20221219,
  "seen_before_declaration": [
    "Everything in the panel-fit run 20261215T184746343707Z_200936f7fd92, its post-hoc file and experiments/paper2022/PANEL_FIT_RESULTS.md, including the arithmetic that whole-network feeds would hold about 54 (Tupac), 44 (Bieber) and 100 (Helric) posts per two steps at its best fit.",
    "Everything in the recovery and estimation runs and their results files.",
    "Tables 4, 5 and 7 as published.",
    "No simulation of any kind with whole-network feeds has been run."
  ],
  "predictions": [
    "W1: some whole-network setting reproduces all three panels (F3 fit test p of at least 0.05 in total).",
    "W2: the best fit is per item with a posting probability of at most 0.05 or a one-step feed window, so that a feed again holds only a few posts.",
    "W3: at the best fit, agents read the whole feed in at least 90% of views and the held-out test fails.",
    "W4: if the best fit is per view instead, feeds hold more posts than agents read in most views, and the popularity feed gives the highest Phi_avg in at least two of the three cases."
  ],
  "fixed_overrides": {
    "network": "directed_follow",
    "feed_pool": "whole_network"
  },
  "case_settings": {
    "false_helric_fredou": {
      "simulation": {
        "n_agents": 2000
      },
      "basis": "The Helric panel counts tweets at 0.05 Phi (calibration_evidence.json item chronological_panels). 2,000 agents with 100 followers keeps the other cases' follower count; 1,000 agents with 50 followers is checked in F4."
    }
  },
  "mechanism_grid": {
    "reshare_unit": [
      "per_item",
      "per_view"
    ],
    "feed_window": [
      1,
      2,
      3,
      4,
      8,
      null
    ],
    "posting": [
      {
        "story_posting": "every_online_step",
        "post_probability": 0.01
      },
      {
        "story_posting": "every_online_step",
        "post_probability": 0.02
      },
      {
        "story_posting": "every_online_step",
        "post_probability": 0.03
      },
      {
        "story_posting": "every_online_step",
        "post_probability": 0.05
      },
      {
        "story_posting": "every_online_step",
        "post_probability": 0.075
      },
      {
        "story_posting": "every_online_step",
        "post_probability": 0.1
      },
      {
        "story_posting": "every_online_step",
        "post_probability": 0.15
      },
      {
        "story_posting": "every_online_step",
        "post_probability": 0.2
      },
      {
        "story_posting": "every_online_step",
        "post_probability": 0.25
      },
      {
        "story_posting": "every_online_step",
        "post_probability": 0.3
      },
      {
        "story_posting": "every_online_step",
        "post_probability": 0.4
      },
      {
        "story_posting": "every_online_step",
        "post_probability": 0.5
      },
      {
        "story_posting": "every_online_step",
        "post_probability": 0.7
      },
      {
        "story_posting": "every_online_step",
        "post_probability": 1.0
      },
      {
        "story_posting": "once",
        "post_probability": 1.0
      }
    ],
    "note": "feed_window null shows every agent's latest post whatever its age. story_posting once lets a believer tweet the story only once. Posting probabilities 0.01 to 0.075 are added because whole-network feeds reach far more posts per view."
  },
  "spread_ratios": [
    0.0,
    0.25,
    0.5,
    1.0,
    1.5,
    2.0
  ],
  "spread_note": "Per case, the standard deviations of P_online, P_reshare and P_reject are the ratio times Table 3's means (probability_sd_ratio), drawn once per agent from a normal distribution clipped to [0, 1]. The paper calibrates them but does not print them.",
  "objective": {
    "name": "panel log-likelihood",
    "definition": "For each panel step k (seed step excluded), the five runs' total story tweets T_k is scored as a sum of five independent per-run counts with the simulated mean m_k and variance v_k at that step: negative binomial with size 5 m_k^2 / (v_k - m_k) and mean 5 m_k when v_k > m_k, otherwise Poisson with mean 5 m_k. A case's log-likelihood is the sum over its panel steps of log P(T_k). Steps are treated as independent (a composite likelihood); F3 calibrates for that.",
    "mean_floor_tweets": 0.5,
    "mean_floor_note": "m_k is at least 0.5 tweets over all simulated runs of the cell, so a step no run reaches is penalised, not impossible.",
    "spreads": "Each case keeps its own best spread ratio for each mechanism (profile log-likelihood). A mechanism's log-likelihood is the sum of its three profiled cases."
  },
  "screen": {
    "id": "F1",
    "purpose": "Score every mechanism and spread ratio on the three panels.",
    "runs": 100
  },
  "confirm": {
    "id": "F2",
    "purpose": "Re-score the leading mechanisms with fresh runs, so the best fit is not chosen and judged on the same runs.",
    "mechanisms": 12,
    "runs": 400,
    "always_include": [
      "current_selection",
      "followed_pool_fit"
    ]
  },
  "calibrate": {
    "id": "F3",
    "purpose": "How far below the best can a mechanism fall and still fit as well, and does the best fit reproduce the panels at all?",
    "runs": 2000,
    "bootstrap_panels": 2000,
    "coverage": 0.95,
    "rule": "Draw five-run panels from fresh runs of the best fit. For each, re-fit every confirmed mechanism and spread with the F2 moments and record how far the best of them beats the true one. A confirmed mechanism fits as well as the best if its F2 log-likelihood is within the 95% point of that gap. Goodness of fit: the share of drawn panels whose log-likelihood under the best fit is at most the paper's, per case and in total.",
    "reproduced_p_value": 0.05,
    "panel_check": {
      "groups": 4000,
      "tail_share": 0.05,
      "note": "The R1 statistics (step 1, steps 2 to 8, last third, all steps) at the best fit, for comparison with RECOVERY_RESULTS.md."
    }
  },
  "checks": {
    "id": "F4",
    "purpose": "Does the fit survive the open choices of scale and the Bieber misprint, and would a calibration on the cascades still choose Table 3 under the fitted mechanism?",
    "runs": 400,
    "case_variants": {
      "helric_50_followers": {
        "case": "false_helric_fredou",
        "label": "Helric with 1,000 agents and 50 followers",
        "simulation": {
          "n_agents": 1000,
          "n_followers": 50
        }
      },
      "bieber_design_p_reject": {
        "case": "nonrumor_justin_bieber_loving_himself",
        "label": "Bieber with the search design's P_reject",
        "parameters": {
          "p_reject": 0.0205908203125
        }
      }
    },
    "recovery": {
      "cases": [
        "false_tupac_hiding",
        "nonrumor_justin_bieber_loving_himself"
      ],
      "pool_size": 256,
      "block_size": 32,
      "reference_points": 64,
      "evaluation_runs": 40,
      "finalists": 4,
      "confirmation_runs": 200,
      "near_best_noise_sds": 1.0,
      "identified_share": 0.25,
      "averaged_runs": 5,
      "note": "The R2 test of RECOVERY_RESULTS.md, repeated with the fitted mechanism and each case's fitted spread."
    }
  },
  "table_predictions": {
    "id": "F5",
    "purpose": "Held-out test: Tables 4, 5 and 7 at the best fit and at up to three other mechanisms that fit as well. Nothing is tuned on them.",
    "best_runs": 60,
    "near_best_mechanisms": 3,
    "near_best_runs": 30,
    "verdict": "Passes if, at the best fit, at least two thirds of the scored cells match the paper's direction and the popularity feed raises Phi_avg most in all three cases. Partial if one of the two holds. Fails otherwise."
  },
  "reference_settings": {
    "current_selection": {
      "label": "Current selection (per view, latest posts, tweets at every online step)",
      "mechanism": {
        "reshare_unit": "per_view",
        "feed_window": null,
        "story_posting": "every_online_step",
        "post_probability": 1.0
      },
      "spread_ratio": 0.5
    },
    "followed_pool_fit": {
      "label": "Followed-pool panel fit (per item, two-step feed, posting probability 0.25), here with whole-network feeds",
      "mechanism": {
        "reshare_unit": "per_item",
        "feed_window": 2,
        "story_posting": "every_online_step",
        "post_probability": 0.25
      },
      "spread_ratio": 0.5
    }
  },
  "reporting": {
    "output_root": "outputs/paper2022_whole_network_feed"
  }
}
```

The runner prints the panel fit's own predictions P1 to P4. They belong to
the earlier declaration and are not part of this test. This test's
predictions and verdicts are W1 to W4 and WB1 to WB2 below.

## Block B: target-conditioned check (popularity and random feeds only)

Labelled **target-conditioned**: it was chosen after Tables 4, 5 and 7 were
seen, and the panels cannot test it, because the chronological feed is
unchanged. A pass here is not replication evidence.

- `feed_pool = "whole_network_popularity_random"`: popularity and random
  feeds draw on every other agent; chronological and belief feeds keep
  followed accounts.
- Mechanism fixed at the followed-pool panel fit: per item, two-step
  window, posting probability 0.25, story at every online step; spread
  ratios 0 (Tupac), 2 (Bieber) and 0.5 (Helric); directed-follow network;
  Helric at 2,000 agents; everything else from
  `configs/paper2022_best_reading.json`.
- 300 full-simulator runs per case and feed, seed 20221220, paired worlds
  across feeds as in the best-reading runs.
- Nothing is fitted.

## Predictions

| | Prediction |
| --- | --- |
| W1 | Some whole-network setting reproduces all three panels: F3 fit test p of at least 0.05 in total. |
| W2 | The best fit is per item with a posting probability of at most 0.05 or a one-step feed window, so a feed again holds only a few posts. |
| W3 | At the best fit, agents read the whole feed in at least 90% of views, and the held-out test fails. |
| W4 | If the best fit is per view instead, feeds hold more posts than agents read in most views, and popularity gives the highest Phi_avg in at least two of the three cases. |
| WB1 | Block B: the random feed raises Phi_avg by more than +1 against the chronological feed in all three cases, against the paper's -0.04, -0.37 and -0.43. |
| WB2 | Block B: the popularity feed raises Phi_avg in all three cases, but block B still fails the held-out rule because of the random cells. |

## Pass and fail criteria

All verdicts use the relative change of each metric against the chronological
feed, as in the panel fit. Scored cells are Phi_avg, Phi_max and belief
purity for Tables 4 and 5, and Phi_avg and Phi_max for Table 7 (24 cells),
for the popularity, belief and random feeds.

1. **Panels gate (block A only).** If the F3 total fit-test p is below 0.05,
   the outcome is "whole-network feeds rejected by the panels", whatever the
   tables show.
2. **Held-out rule (primary; blocks A and B).** Unchanged from the panel fit:
   - *Passes* if at least two thirds of the scored cells (16 of 24) match the
     paper's direction (increase, decrease, or within plus or minus 0.05)
     **and** the popularity feed gives the highest Phi_avg in all three
     cases.
   - *Partial* if exactly one of the two holds.
   - *Fails* otherwise.
   Block A is judged at the best fit with the F5 run counts (60 runs; 30 at
   up to three near-best settings). Block B is judged on its 300 runs.
3. **Magnitude (secondary).** Table error = root mean square of
   ln(1 + simulated) - ln(1 + paper) over the scored cells (as in
   `ESTIMATION_RESULTS.md`). It must be below the no-effect model's error
   (every change 0). Reported; it does not change the primary verdict.
4. **Feed fill (measured, decides W3 and W4).** At the best fit, 10
   full-simulator runs per case and feed: mean posts available in a feed,
   mean posts read, and the share of views in which the agent reads the
   whole feed (the `feed_fill` measure of
   `scripts/posthoc_paper2022_panel_fit.py`, declared here, so not post hoc
   for this test).
5. **Table changes at 300 runs (measured).** The `table_changes` measure of
   the same script at the best fit, with paired bootstrap intervals.
   Reported beside the 60-run F5 verdict; it does not replace it.

Comparison with the followed-pool fit: the two runs use different seeds and
grids, so log-likelihoods are compared only as an indication. A
whole-network best fit more than 10.3 units (the panel fit's threshold)
below -220.2 is reported as fitting worse.

## Pilots

Pilots with reduced settings (fewer agents, runs or mechanisms) may be run
to check execution and timing. They are labelled PILOT, recorded in
`HOLIDAY_LOG.md`, and judge nothing. Nothing in this declaration except "How
to run" may change after a pilot.

## How to run

Filled in on 2026-12-19 after the implementation (commit `c09785c`) and two
timing pilots (`HOLIDAY_LOG.md`). Run from the repository root on a clean
checkout of the branch, with the cascade trees named in
`configs/paper2022_best_reading.json` in place. Every step only creates new
files.

1. **Block A** (the declared test):

   ```bash
   python3 scripts/run_paper2022_panel_fit.py --config configs/paper2022_whole_network_feed.json --workers 16
   ```

   It prints `run directory: outputs/paper2022_whole_network_feed/<RUN_ID>`.
   Results do not depend on `--workers`.

2. **Feed fill and 300-run table changes** at block A's best fit (criteria 4
   and 5), with the script's default settings (10 fill runs, 300 table runs):

   ```bash
   python3 scripts/posthoc_paper2022_panel_fit.py outputs/paper2022_whole_network_feed/<RUN_ID> --workers 16
   ```

   The script calls these checks post hoc because it was written for the
   panel fit. For this test they are declared measures.

3. **W verdicts and block B** (added 2026-12-21, commit `65a6c7e`). The
   script reads block A's `results.json` and `<RUN_ID>_posthoc.json`, and
   simulates block B with the settings above (300 runs, seed 20221220):

   ```bash
   python3 scripts/evaluate_paper2022_whole_network_feed.py --block-a outputs/paper2022_whole_network_feed/<RUN_ID> --block-b --workers 16
   ```

   It writes `outputs/paper2022_whole_network_feed/evaluation_<UTC time>.json`
   and prints the outcome, W1 to W4, and block B's held-out verdict, WB1 and
   WB2. Its docstring writes down how it reads three phrases of the rules
   above (pooled views for W3 and W4; W4 not applicable to a per-item fit;
   "because of the random cells" in WB2). Block B takes about 18 CPU-minutes
   (a 60-run pilot took 3.5 CPU-minutes). Any other run count or seed is
   labelled PILOT.

Resources, estimated from the pilots (fast simulator about 0.1 s per run
at 1,000 agents and 0.4 to 0.5 s at Helric's 2,000; full simulator up to
0.7 s per feed run at 1,000 agents and 4.4 s at 2,000 with the latest-post
window). Block A needs about 30 to 40 CPU-hours, mostly F1 on Helric, so
about 2 to 3 hours on 16 cores. Step 2 needs about 3 CPU-hours. The code
is pure Python with no GPU use. Memory was not measured; the request below
leaves a wide margin. A Slurm job:

```bash
#!/bin/bash
#SBATCH --job-name=wn-feed-block-a
#SBATCH --cpus-per-task=16
#SBATCH --mem=16G
#SBATCH --time=12:00:00
#SBATCH --output=wn-feed-%j.log
set -euo pipefail
cd "$SLURM_SUBMIT_DIR"
python3 -m unittest discover -s tests
python3 scripts/run_paper2022_panel_fit.py --config configs/paper2022_whole_network_feed.json --workers "$SLURM_CPUS_PER_TASK" | tee block_a.txt
RUN_DIR=$(sed -n 's/^run directory: //p' block_a.txt)
python3 scripts/posthoc_paper2022_panel_fit.py "$RUN_DIR" --workers "$SLURM_CPUS_PER_TASK"
python3 scripts/evaluate_paper2022_whole_network_feed.py --block-a "$RUN_DIR" --block-b --workers "$SLURM_CPUS_PER_TASK"
```

Two existing tests (`test_paper2022_estimation` default hashes and
`test_paper2022_proxy_golden`) already failed in the pilot sandbox on the
unchanged code (see `HOLIDAY_LOG.md`). If they fail on the workstation too,
drop the `unittest` line or run the paper2022 tests one by one, and record
which tests failed.

## Deviations

None yet.
