# Holiday Log: Whole-Network Feed Test

Unattended runs on branch `claude/holiday-whole-network-feed` (based on the
head of `claude/parameter-estimation-bootstrapping-27553c`, PR #2). Every
entry is for later review. Nothing here changes an earlier result.

## 2026-12-19 (run 1)

### Done

- **Stage 1, declaration.** `WHOLE_NETWORK_FEED_DECLARATION.md`, committed
  on its own (`bbcc5af`) before any whole-network simulation. Block A (the
  test): the panel fit re-run with every feed drawing on the whole network,
  with the posting grid extended down to 0.01 (180 mechanisms) and Tables
  4, 5 and 7 held out under the panel fit's F5 rule. Block B
  (target-conditioned): only popularity and random feeds on the whole
  network, at the followed-pool fit, 300 runs. Predictions W1 to W4 and WB1
  to WB2.
- **Stage 2, implementation** (`c09785c`).
  - `Readings.feed_pool`: `followed` (default), `whole_network` and
    `whole_network_popularity_random`.
  - The candidate rule moved into `feed_sources` and `feed_candidates`. The
    fast chronological simulator uses all-other-agent masks when the
    chronological feed is whole-network.
  - `configs/paper2022_whole_network_feed.json` matches the declared text
    byte for byte, and a test checks this.
  - Tests: default runs equal the pre-change code (integer digests,
    identical under Python 3.11, 3.12 and 3.13); feed sources per pool and
    feed; fast and full simulators agree under whole-network feeds (a
    planted slip, ignoring the pool in the fast simulator, fails 2 of 2
    tests); a smoke run of the runner and the feed-fill measure.
  - No hashed config or evidence file changed (`git diff 096c7e8 --
    configs experiments data tests/fixtures` shows only new files).
- **Fix that the declaration depends on.** `posthoc_paper2022_panel_fit.py`
  counted feed candidates with its own copy of the followed-pool rule, so
  its `feed_fill` measure would have been wrong under whole-network feeds.
  It now uses the model's `feed_candidates`. Followed-pool numbers are
  unchanged.
- **Stage 3, timing pilots (PILOT)**, in `holiday_pilots/`, plus the "How to
  run" section of the declaration (the only section allowed to change).

### PILOT results (not the declared test; 5 to 20 runs per setting)

Mean Phi over all steps, chronological feed, fast simulator, per item:

| Pool | Window | Posting | Tupac | Bieber (spread 2) |
| --- | --- | ---: | ---: | ---: |
| followed | 2 | 0.25 | 0.083 | 0.222 |
| followed | 2 | 0.03 | 0.018 | 0.065 |
| whole network | 2 | 0.25 | 4.06 | 4.57 |
| whole network | 2 | 0.03 | 2.23 | 4.00 |
| whole network | latest | 1 | 9.21 | |
| whole network | 8 | 0.5 | 5.55 | |

The paper's levels are 0.059 (Tupac) and 0.196 (Bieber). Helric (2,000
agents): 6.35 (latest, posting 1) and 3.97 (8 steps, posting 0.5), against
0.030.

Timing: the fast simulator takes about 0.1 s per run at 1,000 agents and
0.4 to 0.5 s at 2,000. The full simulator takes 0.16 s (followed) and 0.27 s
(whole network) per feed run for Tupac at the followed-pool fit, and up to
4.4 s for Helric with the latest-post window. Block A is estimated at 30 to
40 CPU-hours.

### Inference from the pilot (not evidence; the declared run decides)

- Under per-item reshares, whole-network feeds look far too contagious for
  the panels at every posting rule tried. Spread is about 20 to 210 times the
  paper's level. Lowering the posting probability shrinks each feed but
  does not cut how many agents see each post. Every online agent with room
  in its feed sees it, about N_agents / N_followers = 10 times as many as
  with followed accounts.
- This contradicts the reasoning given for prediction W2 (that a per-item
  fit would shrink the pool). The reasoning section was wrong on this point.
  The predictions stay as committed, and W1 and W2 now look likely to fail.
  The per-view settings were not piloted. If block A's panel gate rejects
  whole-network feeds, the outcome is "whole-network feeds rejected by the
  panels", as declared.

### Checks

- `python3 scripts/check_repo.py`: passes.
- `python3 -m unittest discover -s tests`: 313 tests, **2 failures, both
  pre-existing and unrelated to this branch**:
  - `test_paper2022_estimation ... test_defaults_reproduce_recorded_runs`
    fails here at every commit tried (`960fab0`, where it was added; `main`;
    and the PR #2 head), under Python 3.11, 3.12 and 3.13. It is probably a
    platform difference in floating-point maths. The golden hashes were
    recorded on another machine.
  - `test_paper2022_proxy_golden ...` passes under Python 3.11 and fails
    under 3.12 and 3.13, on `main` and the PR #2 head alike.
  - I pushed anyway, because otherwise the declaration would not be on
    record before any run. Neither golden value was edited.

### Unsure / for review

- The task description mentions `experiments/paper2022/AUTHOR_QUERY.md`.
  That file does not exist on the PR #2 branch or on `main`. The author
  questions are listed in `.agent/TASK_LOG.md` and at the end of
  `PANEL_FIT_RESULTS.md`.
- The declaration's reasoning on W2 now looks wrong (see above). Because the
  predictions were committed first, it is left as a recorded miss rather
  than edited.
- Block B and the W-verdict evaluation script are not written yet.
- `.gitignore` ignores `__pycache__/`, but its later `!src/**` and
  `!tests/**` lines re-include bytecode caches, so they show as untracked
  after a test run. I deleted the caches and did not change `.gitignore`.
  Adding `src/**/__pycache__/` and `tests/**/__pycache__/` after those
  lines would fix it.

### Next

- Write `scripts/evaluate_paper2022_whole_network_feed.py`: W1 to W4 from a
  block A run directory; block B (300 runs); table error against the
  no-effect model. Add its command to "How to run", with tests.
- Then stage 4: more tests, and the `python3 -m unittest discover` import
  error for `src/social_feed_abm/paper2022/proxy` if it is safe to fix.

## 2026-12-21 (run 2)

### Done

- **Evaluation script** (`65a6c7e`):
  `scripts/evaluate_paper2022_whole_network_feed.py`. From a block A run
  directory and its post-hoc file it judges the panels gate, the held-out
  rule, the table error against the no-effect model, and W1 to W4. With
  `--block-b` it simulates block B as declared (300 runs, seed 20221220)
  and judges the held-out rule, WB1 and WB2. Any other run count or seed is
  labelled PILOT. It refuses a block A run whose stored F5 verdict differs
  from the one it re-derives.
- **Tests**: `tests/test_paper2022_whole_network_evaluation.py` (16 tests,
  synthetic summaries with exact relative changes, plus a one-run PILOT
  command check). Three planted slips (W3 threshold 0.85; WB2 without the
  "random cells" condition; random cells kept in that condition) each fail
  one test.
- **"How to run" step 3** of the declaration now gives the command, and
  the Slurm job calls the script. No other section changed.
- **Stage 4, import error** (`441c0d4`): `python3 -m unittest discover` from
  the repository root imports `src.social_feed_abm.paper2022.proxy` (because
  `src/__init__.py` exists), where `proxy/data.py`'s absolute
  `from social_feed_abm.acl2017 import ...` failed. It is now a relative
  import, which resolves to the same module in normal use. A new test
  (`tests/test_discovery_imports.py`) fails without the fix and passes with
  it.

### PILOT: block B, 60 runs, pilot-only seed 7701 (not the declared run)

`holiday_pilots/PILOT_20261221_block_b.json`. Phi_avg change against the
chronological feed (paper in brackets):

| Case | Popularity | Random | Belief |
| --- | ---: | ---: | ---: |
| Tupac | +40.0 (+6.04) | +39.9 (-0.04) | +0.12 (+1.42) |
| Bieber | +17.8 (+6.15) | +17.7 (-0.37) | -0.15 (+0.63) |
| Helric | +66.4 (+1.23) | +67.0 (-0.43) | +0.12 (+0.52) |

Held-out rule: fails (10 of 24 cells match in direction; popularity tops
Phi_avg in 2 of 3 cases). Table error 2.04 against 0.73 for the no-effect
model. WB1 holds; WB2 does not (even without the random feed, the rule
fails on direction).

### Inference from the pilot (not evidence; the declared runs decide)

- Popularity and random feeds give almost the same spread when both draw on
  the whole network. A whole-network feed at the followed-pool fit holds
  about 44 to 100 posts and agents read about 40, so both rankings show
  most of the same posts, and nearly every online agent sees the story.
  Ranking still changes little; the pool size alone drives the rise.
- The paper's random feed is close to the chronological one (-0.04 to
  -0.43), while its popularity feed is far above. That pattern fits a
  random feed drawing on the same pool as the chronological feed, and a
  popularity feed that is either larger or ranked over a pool much bigger
  than agents read. Block B, as declared, cannot produce it.
- Together with run 1's pilot (block A's chronological spread at 20 to 210
  times the paper's level), whole-network feeds look unlikely to explain
  the tables under per-item reshares. Per-view settings are still untried.

### Checks

- `python3 scripts/check_repo.py`: passes.
- `python3 -m unittest discover -s tests`: 330 tests, the same 2
  pre-existing golden-hash failures as in run 1, nothing new. Top-level
  `python3 -m unittest discover` now gives the same result, with no import
  error.
- `git diff 096c7e8 -- configs data tests/fixtures` shows only the new
  whole-network config; no hashed config or evidence file changed.

### Unsure / for review

- The script's docstring records how it reads three phrases of the
  declared rules (pooled views for W3 and W4, W4 only for a per-view fit,
  and "because of the random cells" for WB2). They were fixed before any
  block A or block B run, but they are my readings of the text.
- Block B seeds each case with `derive_seed(20221220, "block_b", case)`.
  The declaration gives the seed but not the derivation.
- The resource line for block B (about 18 CPU-minutes) is scaled from the
  60-run pilot.

### Next

- Stages 1 to 4 are done. Possible small follow-ups: a per-view timing or
  spread pilot (reduced, PILOT-labelled) to show whether W4's branch is
  plausible, and the `.gitignore` bytecode-cache gap noted in run 1 (left
  for review, since it changes a repository-wide file).

## 2026-12-23 (run 3)

### Done

- Stages 1 to 4 were already complete. This run did the optional follow-up
  named in run 2: two reduced per-view pilots, labelled PILOT, in
  `holiday_pilots/` (`pilot_per_view.py`, `pilot_per_view_tables.py`, their
  JSON outputs, and commands in `holiday_pilots/README.md`). No source,
  test, config or declaration file changed.

### PILOT 1: per-view chronological spread (40 runs per setting)

Mean Phi over all steps, fast simulator. Paper levels: Tupac 0.059, Bieber
0.196.

| Pool | Window | Posting | Tupac | Bieber (spread 2) |
| --- | --- | ---: | ---: | ---: |
| followed | 2 | 0.25 | 0.036 | 0.042 |
| followed | latest | 0.03 | 0.068 | 0.191 |
| whole network | 1 | 0.25 | 0.033 | 0.033 |
| whole network | 2 | 0.03 | 0.027 | 0.137 |
| whole network | 2 | 0.25 | 0.039 | 0.081 |
| whole network | 2 | 1 | 0.103 | 0.125 |
| whole network | latest | 0.03 | 0.056 | 0.255 |
| whole network | latest | 1 | 0.103 | 0.119 |

(Full grid in `PILOT_20261223_per_view.json`.) Unlike per item (run 1:
20 to 210 times the paper's level), per-view spread on the whole network
stays at the paper's order of magnitude, and is close to the followed-pool
per-view values.

### PILOT 2: Tables 4/5/7 under per-view, whole-network feeds (30 runs)

| Setting | Direction matches | Popularity top (cases) | Table error (no-effect 0.73) | Held-out rule |
| --- | ---: | ---: | ---: | --- |
| window 2, posting 0.25 | 12 of 24 | 0 of 3 | 0.71 | fails |
| latest post, posting 0.03 | 13 of 24 | 1 of 3 | 0.65 | fails |

Phi_avg changes against the chronological feed: at window 2 all feeds are
within -4% to +36% of chronological; at the latest-post window popularity,
random and belief all rise by +54% to +132% together, so the three
non-chronological feeds still barely differ from each other.

### Inference from the pilots (not evidence; the declared runs decide)

- Block A's search may well land on a per-view mechanism, since per-item
  whole-network settings looked far too contagious in run 1 while per view
  reaches the panels' levels. If so, W2 and W3 would not apply in the way
  written and W4 decides. In these two hand-picked settings popularity tops
  Phi_avg in at most one case, so W4 looks unlikely to hold, but neither
  setting is a fitted one.
- Neither setting passes the held-out rule, though both beat the no-effect
  model slightly on table error. Ranking still separates the
  non-chronological feeds very little; at the latest-post window the gap is
  between chronological and everything else, which suggests the
  chronological feed's own rule (latest post per agent) differs from how
  the other feeds pick candidates there, not that ranking matters. I did
  not check this in the code.
- Overall the pilots point the same way as runs 1 and 2: a whole-network
  pool alone does not seem to produce the paper's popularity-led pattern.

### Checks

- `python3 scripts/check_repo.py`: passes.
- `python3 -m unittest discover -s tests`: 330 tests, the same 2
  pre-existing golden-hash failures as runs 1 and 2
  (`test_defaults_reproduce_recorded_runs`,
  `test_paper2022_proxy_golden`), nothing new. Pushed on the same basis as
  before; neither golden value was edited.
- No hashed config or evidence file changed.

### Unsure / for review

- `pilot_per_view_tables.py` reuses the evaluation script by replacing its
  module-level `BLOCK_B` settings at run time. That is fine for a pilot but
  is not how the declared run is invoked.
- Block B's spread ratios were reused for the per-view table pilot; a real
  per-view fit would pick its own.

### Next

- Nothing substantive is left that fits this sandbox: the declared block A
  and block B runs need the workstation. Later runs should only re-check
  the branch and log that nothing is left, unless review feedback appears.

## 2026-12-25 (run 4)

### Done

- Checked the branch, PR #3 and PR #2: no review comments, and the PR #2
  base has not moved (`096c7e8`). No source, test, config or declaration
  file changed in this run.
- Followed up the code question that run 3 left open (read-only check of
  `best_reading.py`, `feed_candidates` and `_curate`). Run 3 guessed that the
  chronological feed picks candidates by its own rule at the latest-post
  window. **That guess was wrong.** Every feed takes its candidates from
  the same `feed_candidates` call. With no window, those are all posts (per
  item) or each source's latest post (`neighbour_latest_post`), whatever
  their age. Only the chronological feed then sorts by time. Popularity,
  random and belief ignore age, so they can show posts from many steps
  back. The gap run 3 saw between chronological and every other feed is
  therefore a difference in ranking: recency against rankings that ignore
  age, over a pool that holds old posts. It is not a difference in the
  candidate rule. This is inference from reading the code and was not
  tested by a new run.

### Checks

- `python3 scripts/check_repo.py`: passes.
- `python3 -m unittest discover -s tests`: 330 tests, the same 2
  pre-existing golden-hash failures as runs 1 to 3
  (`test_defaults_reproduce_recorded_runs`,
  `test_preprocess_fit_forecast_and_four_feed_sensitivity`), nothing new.
  Neither golden value was edited.

### Next

- Nothing substantive is left that fits this sandbox. The declared block A
  and block B runs need the workstation.

## 2026-12-27 (run 5)

- Nothing useful left to do in this sandbox: no review comments on PR #3, PR #2 base unchanged (`096c7e8`), checks as in run 4 (`check_repo.py` passes; 330 tests, the same 2 pre-existing golden-hash failures); the declared block A and block B runs still need the workstation.

## 2026-12-29 (run 6)

- Nothing useful left to do in this sandbox: no review comments on PR #3 or PR #2 (only deployment-bot comments), PR #2 base unchanged (`096c7e8`), checks as in runs 4 and 5 (`check_repo.py` passes; 330 tests, the same 2 pre-existing golden-hash failures); the declared block A and block B runs still need the workstation.

## 2026-12-31 (run 7)

- Nothing useful left to do in this sandbox: no review comments on PR #3 or PR #2 (only deployment-bot comments), PR #2 base unchanged (`096c7e8`), checks as in runs 4 to 6 (`check_repo.py` passes; 330 tests, the same 2 pre-existing golden-hash failures); the declared block A and block B runs still need the workstation.

## 2027-01-01 (run 8)

- Nothing useful left to do in this sandbox: no review comments on PR #3 or PR #2 (only deployment-bot comments), PR #2 base unchanged (`096c7e8`), checks as in runs 4 to 7 (`check_repo.py` passes; 330 tests, the same 2 pre-existing golden-hash failures); the declared block A and block B runs still need the workstation.
