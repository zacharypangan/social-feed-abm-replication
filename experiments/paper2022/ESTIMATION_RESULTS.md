# Mechanism-Estimation Results (`paper_best_reading_estimation`)

Status: estimates of mechanism details that Gausen, Luk and Guo (2022) do not
report, on the best-reading model. It is not a literal or author-confirmed
replication. E3, and the E4 rows it selects, are tuned to Tables 4 and 5 and
are not replication evidence. The strict `paper_literal` gate, the fidelity
ledger and the best-reading selection are unchanged.

## Answer in brief

- Fitted to Fig. 2 alone (E1), the unreported details stay almost
  undetermined. The fitted model predicts Tables 4, 5 and 7 no better than a
  model in which curation changes nothing (E2).
- Tuned to Tables 4 and 5 (E3) and re-run with fresh seeds (E4), the best
  settings cut the table error from 0.79 (best reading) to 0.60 to 0.63. In
  two of them popularity raises spread the most in all three cases, as in the
  paper. But in those two:
  - the random feed also raises spread strongly, where the paper's leaves it
    flat or lowers it;
  - peak spread barely changes, against +1.11 and +2.44 in the paper;
  - the error on the held-out Table 7 is worse than the no-effect model's.
- The remaining gap looks like a missing mechanism, not a parameter value the
  search missed.

Table error is the root mean square of ln(1 + simulated) - ln(1 + paper) over
the scored cells, where each value is a relative change against the
chronological feed. An error of 0.6 means a typical cell is off by a factor of
about 1.8; 0.8 means about 2.2. The no-effect model sets every relative change
to zero.

## Run record

- Command: `python3 scripts/run_paper2022_estimation.py --config configs/paper2022_estimation.json --workers 10`
- Run directory (ignored by git):
  `outputs/paper2022_estimation/20261210T174042612849Z_507ceff9af1b/`
- Config hash prefix `507ceff9af1b`; base seed `3546915`; 50,240 simulated
  feed runs.
- Its `run_record.json` checksums match the current config, evidence and
  cascade-tree files.
- Git state: uncommitted working tree on commit `4093028`, recorded in
  `run_record.json`.
- Wall time 9 h 52 min, from 17:40 UTC on 2026-12-10 to 03:32 UTC on
  2026-12-11. The machine was asleep or power-limited for most of E4, which
  took 8 h 25 min. The earlier stages took 7 min (design), 2 min (E1), 2 min
  (E2) and 12, 12 and 52 min (E3 populations 2 to 4).
- Results do not depend on the number of workers; this was checked on a
  reduced budget with 1 and 4 workers.

## What was estimated

Published values stay fixed: Tables 2, 3 and 6, N_agents = 1,000,
N_followers = 100 and N_posts ~ Normal(40, 20). The search varies only
details the paper leaves out. Each new option defaults to the earlier best
reading, and recorded best-reading runs reproduce bit for bit.

| Parameter | Prior | What it controls |
| --- | --- | --- |
| `reshare_attention` | log-uniform [0.01, 1] | Share of viewed tweets that get a reshare decision. 1 is Fig. 1's per-item rule; about 0.025 matches the per-view diagnostic in expectation. |
| `deny_probability` | log-uniform [0.001, 1] | Chance that a considered, unshared story tweet sends a susceptible agent to deny ([17]'s pathway; 1 is stage 3). |
| `post_probability` | uniform [0.05, 1] | Chance that an online agent posts its own tweet (the unnamed posting probability of Section 3.1). |
| `feed_window` | log-uniform integer [1, 80] | Posts older than this many steps leave the feed (80 = no limit). |
| `story_posting` | every_online_step, once | Whether believers tweet the story every time they post, or once. |
| `network`, `feed_unit`, `popularity_score`, `retweet_count_scope` | two choices each | The best-reading grid and robustness factors. |

Fixed for the search: per-item resharing (Fig. 1) and the deny rule, whose
strength `deny_probability` sets.

## Design record

- Before the full run: the workflow and parameter space were declared in
  `configs/paper2022_estimation.json`, dated 2026-12-11 in local time
  (UTC+9); the run started at 02:40 local time that day. E1 uses only the
  Fig. 2 distance |ln ratio|, with target tolerance ln 2, the stage-1
  consistency band. E2 predicts Tables 4, 5 and 7 from the E1 posterior. E3
  is target-conditioned on Tables 4 and 5 under the Fig. 2 constraint, with
  Table 7 held out. E4 re-runs finalists with fresh seeds.
- Before the config was written, timing checks re-ran three existing
  best-reading readings (results already in `BEST_READING_RESULTS.md`) and
  four new parameter points, printing run times only for the new points.
- After the config was written, a 10-point, two-run smoke run (scratch
  directory, not kept) checked execution. No declared value changed after
  it.
- During the run, the design-stage results were read while E1 to E4 were
  still running. No setting, seed or stage was changed or re-run.
- The declaration is recorded here rather than in
  `best_reading_evidence.json`, so that file keeps the checksum the
  best-reading run recorded (the dashboard export checks it).

## E1: what Fig. 2 alone determines

- 72 of the 256 Latin-hypercube design points (28%) are consistent with
  Fig. 2, meaning a chronological ratio in [0.5, 2].
- ABC-SMC reached the target tolerance, ln 2, in its second population, with
  128 of 384 proposals accepted.
- The posterior barely narrows the prior. For every continuous parameter, the
  posterior 90% interval is at least 89% as wide as the prior's:

| Parameter | Posterior median | 90% interval | Prior |
| --- | ---: | --- | --- |
| `reshare_attention` | 0.086 | [0.014, 0.759] | [0.01, 1] |
| `deny_probability` | 0.040 | [0.001, 0.656] | [0.001, 1] |
| `post_probability` | 0.601 | [0.181, 0.939] | [0.05, 1] |
| `feed_window` | 9 | [1, 69] | [1, 80] |

- Of the categorical options, only `story_posting` moved: in 86% of the
  posterior, believers tweet the story every time they post. Posting it once
  keeps chronological spread far below Fig. 2 (mean log ratio -2.72 across the
  design, against 0.04).
- `popularity_score` and `retweet_count_scope` change only the popularity
  feed, and Fig. 2 shows only the chronological feed. Fig. 2 therefore cannot
  inform them, and their posterior shares stay near one half (0.40/0.60 and
  0.52/0.48). Choosing either one requires the tables.
- Across the design, `reshare_attention` drives Fig. 2's level most (Spearman
  rho 0.49 with the log ratio).
- Best Fig. 2 fit in the posterior: ratio 1.35, RMSE 0.098 against the Fig. 2
  markers.

## E2: held-out prediction from the Fig. 2 fit

This stage drew 40 settings from the E1 posterior and ran each five times on
fresh seeds for all three cases. Tables 4, 5 and 7 were not used. 37 of the
40 draws stay consistent with Fig. 2 on fresh seeds.

| Cell | Paper | Median | 90% predictive |
| --- | ---: | ---: | --- |
| Tupac popularity Phi_avg | 6.04 | 0.00 | [-0.29, 0.63] |
| Bieber popularity Phi_avg | 6.15 | 0.00 | [-0.32, 0.88] |
| Helric popularity Phi_avg | 1.23 | 0.03 | [-0.18, 0.97] |
| Tupac belief purity | 0.32 | 0.09 | [0.00, 0.35] |
| Bieber belief purity | 0.58 | 0.06 | [0.00, 0.23] |

- No draw reaches the paper's popularity effect for Tupac or Bieber.
- Popularity raises Phi_avg the most in 28% to 35% of draws, about what
  chance gives among three feeds.
- Per-draw table error has a median of 0.80 on Tables 4 and 5 and 0.45 on
  Table 7. The no-effect model scores 0.81 and 0.44.
- Per-draw scorecards over the 24 scored cells: direction 6 to 15 (median
  10), magnitude 5 to 9 (median 6.5). The no-effect model gets 6 and 6.

## E3: target-conditioned search

Tables 4 and 5 were the target. Every accepted setting had to stay
consistent with Fig. 2, and Table 7 was held out.

| Population | Tolerance | Accepted | Proposals |
| ---: | ---: | ---: | ---: |
| 1 (design points) | 0.788 | 36 | 256 |
| 2 | 0.749 | 59 | 640 |
| 3 | 0.710 | 36 | 640 |
| 4 | 0.667 | 23 | 640 |

- Populations 2 to 4 used their whole proposal budget, and each improved the
  tolerance by only about 0.04.
- The last population favours:
  - post-level feeds (95%);
  - the story tweeted once (77%);
  - an undirected network (74%);
  - retweets-first popularity (70%);
  - rare denial (median `deny_probability` 0.018).
- In the same population, `feed_window` has a median of 22 steps, and
  `reshare_attention` stays wide (median 0.57, 90% [0.08, 0.84]).
- Across the design, longer feed windows go with larger popularity effects
  (Spearman rho 0.38 for Tupac, 0.23 for Bieber) and smaller table error
  (rho -0.41).

## E4: finalists on fresh seeds

Each finalist was re-run 20 times per case and feed with seeds not used
before. The errors, scorecards and rankings below use those runs.

| Candidate | Tables 4-5 error, search | Tables 4-5 error, fresh | Table 7 error (held out) | Direction / magnitude (of 24) | Popularity first (of 3 cases) | Fig. 2 ratio [95%] |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| E3 #1 | 0.522 | 0.710 | 0.378 | 14 / 8 | 0 | 0.61 [0.47, 0.78] |
| E3 #2 | 0.526 | 0.750 | 0.390 | 14 / 7 | 0 | 1.01 [0.79, 1.23] |
| E3 #3 | 0.526 | 0.631 | 0.719 | 15 / 10 | 3 | 0.89 [0.68, 1.11] |
| E3 #4 | 0.548 | 0.597 | 0.475 | 15 / 10 | 3 | 0.67 [0.47, 0.88] |
| E1 best Fig. 2 fit | n/a | 0.804 | 0.484 | 7 / 7 | 1 | 0.76 [0.63, 0.91] |
| Best reading (stage 1) | n/a | 0.785 | 0.431 | 11 / 7 | 1 | 1.11 [0.97, 1.27] |
| No curation effect | n/a | 0.807 | 0.435 | 6 / 6 | n/a | n/a |

- Every search error rose on fresh seeds, from 0.52-0.55 to 0.60-0.75. Part
  of each E3 fit was luck in its five search runs.
- No candidate reproduces the paper's full Phi_avg ranking (popularity,
  belief, chronological, random) in any case.
- The 95% Fig. 2 intervals of finalists #1 and #4 reach below the band's
  lower edge of 0.5.

Selected cells, with bootstrap 95% intervals for the two finalists that put
popularity first:

| Cell | Paper | E3 #3 | E3 #4 | Best reading |
| --- | ---: | --- | --- | ---: |
| Tupac popularity Phi_avg | 6.04 | 3.85 [2.87, 5.09] | 2.24 [1.45, 3.11] | -0.03 |
| Bieber popularity Phi_avg | 6.15 | 1.20 [0.72, 1.86] | 0.98 [0.61, 1.41] | 0.10 |
| Helric popularity Phi_avg (held out) | 1.23 | 3.47 [2.31, 5.01] | 1.22 [0.47, 2.25] | -0.06 |
| Tupac random Phi_avg | -0.04 | 2.97 [2.07, 4.21] | 1.82 [1.23, 2.56] | 0.07 |
| Bieber random Phi_avg | -0.37 | 0.92 [0.51, 1.54] | 0.68 [0.36, 0.98] | 0.02 |
| Helric random Phi_avg (held out) | -0.43 | 1.68 [1.09, 2.53] | 0.75 [0.19, 1.58] | -0.11 |
| Tupac popularity Phi_max | 1.11 | 0.05 [0.01, 0.10] | 0.25 [0.09, 0.43] | 0.00 |
| Bieber popularity Phi_max | 2.44 | 0.21 [0.04, 0.42] | 0.17 [0.07, 0.29] | 0.01 |
| Tupac belief purity | 0.32 | 0.30 [0.29, 0.30] | 0.30 [0.29, 0.31] | 0.25 |
| Bieber belief purity | 0.58 | 0.22 [0.21, 0.23] | 0.24 [0.23, 0.25] | 0.17 |

The two settings share a post-level feed, retweets-first popularity, a
latest-post retweet count and the story tweeted once. They differ in:

| Setting | E3 #3 | E3 #4 |
| --- | ---: | ---: |
| `reshare_attention` | 0.505 | 0.791 |
| `deny_probability` | 0.018 | 0.015 |
| `post_probability` | 0.314 | 0.362 |
| `feed_window` | 54 | 22 |
| `network` | undirected | directed follow |

Full tables for all six candidates are in the run's `report.md`.

## Interpretation

- Fig. 2 cannot identify the curation mechanism. It shows only the
  chronological feed, so it constrains the shared spreading rules but says
  nothing about how the other feeds rank posts. A Fig. 2-only fit therefore
  predicts curation effects near zero. The tables are the only evidence for
  the curation details, and any choice made with them is target-conditioned.
- The tuned settings most likely amplify by resurfacing older posts, not by
  ranking popular ones.
  - In most of them, believers tweet the story once, and the median feed
    window is 22 steps.
  - A chronological feed shows only the newest posts, so the story soon drops
    out of view. Any other ordering can still show it, so it keeps being
    reshared.
  - 190 distinct settings consistent with Fig. 2 were scored on Tables 4 and 5
    (design and E3, five runs each). In 34, popularity raised Tupac's Phi_avg
    by +1 or more, and in every one of those the random feed raised it too
    (median +0.89, smallest +0.13).
  - Bieber shows the same coupling: 24 settings reach a popularity effect of
    +1, and only 1 of them has a random effect of +0.05 or less.
  - The paper's random effects are -0.04, -0.37 and -0.43.
- Peak spread does not move.
  - In 58 of the 72 Fig. 2-consistent design points, Tupac's chronological
    peak is the seeding step itself.
  - Across the 190 settings, the largest popularity Phi_max change is +0.97
    for Tupac and +0.93 for Bieber, and only 4 reach +0.5.
  - The paper's +1.11 and +2.44 mean that popularity feeds produce later peaks
    2.1 and 3.4 times the chronological peak.
- Taken together, these three patterns look like a mechanism this model
  lacks: amplification specific to popularity, random effects that are flat or
  negative, and a large later peak.
  - In the model, every feed draws candidate posts from followed accounts.
  - One untested reading would give all three patterns: popularity and random
    feeds that draw from the whole network. A global popularity ranking would
    show the same popular story post to everyone at once, producing a burst. A
    global random sample would dilute the story.
  - This is a hypothesis to put to the authors, not a finding.

## Limitations

- The design, E1, E2 and E3 use five runs per evaluation with common random
  numbers; only E4 uses 20 fresh-seed runs. The counts over 190 settings in
  the interpretation are five-run values.
- E3 ran out of proposals in three of its four populations. A larger budget
  might find closer fits, but each population improved the tolerance by only
  about 0.04.
- The search covers the declared space only. Per-item resharing with an
  attention share and the deny rule are fixed, and every feed draws from
  followed accounts.
- E4's fresh seeds remove the luck of the search runs but not the target
  conditioning, because its finalists were picked with Tables 4 and 5. Table 7
  is the only held-out check: one case and six scored cells.
- The no-effect model is a yardstick, not a model.

## Next steps

- Ask the authors three questions:
  - Do popularity and random feeds draw from followed accounts or from the
    whole network?
  - How do retweet counts enter the popularity score?
  - Do believers tweet the story once, or repeatedly?
- If a whole-network feed option is added, declare it before running. Fig. 2
  cannot test it, so report it as target-conditioned, with Table 7 held out.
  Keep the Fig. 2-only selection rule for anything presented as replication.
