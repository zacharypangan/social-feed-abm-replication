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
