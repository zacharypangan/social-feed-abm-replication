# Best-Reading Results (`paper_best_reading`)

Status: a best-reading comparison with Gausen, Luk and Guo (2022). It is not
a literal or author-confirmed replication. The strict `paper_literal` gate and
the fidelity ledger are unchanged.

## Run record

- Command: `python3 scripts/run_paper2022_best_reading.py --config configs/paper2022_best_reading.json`
- Run directory (ignored by git):
  `outputs/paper2022_best_reading/20261210T041849568064Z_6771fd0617a5/`
- Config hash prefix `6771fd0617a5`; base seed `3546915`. Each reading gets
  five paired runs per case and feed, and the stage-1 selection and the
  stage-3 pick each get a 50-run check. The run took about 3 minutes on 10
  cores.
- Its `run_record.json` checksums match the current config and evidence
  files.
- Readings, sources and statuses:
  `experiments/paper2022/best_reading_evidence.json`, including a dated design
  history.
- Git state: uncommitted working tree, recorded in `run_record.json`.
- Earlier runs, all superseded:
  - `20261210T033952329407Z_6771fd0617a5` and
    `20261210T033602421074Z_6771fd0617a5`: byte-identical results. Their
    reports also listed the four stage-3 readings in the stage-1 table and in
    the stage-1 record of `comparison.json`. The runner now keeps them apart;
    `selection.json` was correct in every run. The earlier of the two also
    recorded the evidence file before its post-run design-history entry.
  - `20261209T230432305596Z_e6ad71d0d5b8` and
    `20261209T230049198202Z_e6ad71d0d5b8`: stages 1 and 2 only. All 51
    stage-1 and stage-2 case summaries match the current run.

## What the figures settled

Digitising the paper's own figures fixed several values the text leaves open:

- Simulated Phi divides story tweets by N_agents / N_followers = 10. This is
  the same as Phi in percent of agents, the convention of [17].
- Table 2's initially infected values are seed-step Phi. Tupac, Bieber and
  Helric start with 7, 5 and 6 sharers, and the seed step is counted.
- Observed Phi is raw hourly tree records divided by 99.0, 373.9 and 92.1.
- The paper's fit compares simulated step k with observed hour k at observed
  hours only. Recomputing it from the paper's own Fig. 2 points gives RMSE
  0.184 to 0.192, against the reported 0.18.

## Stage 1: mechanism readings against the paper's chronological run

Tupac case. "Ratio" is simulated mean chronological Phi at the Fig. 2 marker
steps divided by the paper's 0.087. Final believers are out of 1,000 agents.

| Feed unit | Network | Reshare unit | Ratio | Final believers | RMSE vs observed | NRMSE vs observed |
| --- | --- | --- | ---: | ---: | ---: | ---: |
| neighbour latest post | undirected | per item (declared primary) | 61.6 | 802 | 6.22 | 0.52 |
| neighbour latest post | undirected | per view | 1.59 | 12 | 0.22 | 0.31 |
| neighbour latest post | directed follow | per item | 29.7 | 518 | 3.38 | 0.41 |
| neighbour latest post | directed follow | per view (selected) | 1.24 | 10 | 0.20 | 0.29 |
| post | undirected | per item | 53.5 | 789 | 5.61 | 0.48 |
| post | undirected | per view | 0.98 | 10 | 0.19 | 0.27 |
| post | directed follow | per item | 22.8 | 376 | 2.47 | 0.41 |
| post | directed follow | per view | 1.30 | 8 | 0.20 | 0.29 |

The paper reports RMSE 0.18 and NRMSE 0.25 for this fit.

The paper's two descriptions of resharing conflict. Fig. 1 makes the reshare
decision for each viewed tweet. Under that reading the story reaches 15% to
80% of agents in every case, and Tupac's chronological Phi is 23 to 62 times
the paper's level. Only the per-view readings match Fig. 2's level and the
reported fit, and they contradict Fig. 1. No tested reading matches both.

## Stage 2: Tables 4, 5 and 7

Selected reading, 50 paired runs, relative change against chronological with
a paired bootstrap 95% interval.

| Case | Feed | Metric | Paper | Best reading |
| --- | --- | --- | ---: | ---: |
| Tupac (Table 4) | popularity | Phi_avg | 6.04 | -0.04 [-0.11, 0.05] |
| Tupac | popularity | Phi_max | 1.11 | 0.00 [0.00, 0.01] |
| Tupac | belief | Phi_avg | 1.42 | 0.06 [-0.04, 0.15] |
| Tupac | random | Phi_avg | -0.04 | -0.07 [-0.14, 0.00] |
| Tupac | belief | purity | 0.32 | 0.25 [0.25, 0.26] |
| Tupac | popularity | purity | -0.10 | 0.00 [-0.00, 0.00] |
| Bieber (Table 5) | popularity | Phi_avg | 6.15 | 0.17 [0.05, 0.31] |
| Bieber | popularity | Phi_max | 2.44 | 0.00 [0.00, 0.00] |
| Bieber | belief | Phi_avg | 0.63 | 0.15 [0.01, 0.31] |
| Bieber | random | Phi_avg | -0.37 | 0.22 [0.06, 0.39] |
| Bieber | belief | purity | 0.58 | 0.17 [0.17, 0.17] |
| Helric (Table 7) | popularity | Phi_avg | 1.23 | 0.09 [-0.00, 0.18] |
| Helric | belief | Phi_avg | 0.52 | 0.05 [-0.03, 0.14] |
| Helric | random | Phi_avg | -0.43 | 0.03 [-0.05, 0.11] |

Across all 16 readings and the 50-run check:

- The largest popularity change in Phi_avg is +0.15 for Tupac (paper +6.04)
  and +1.28 for Bieber (paper +6.15).
- Scored cells matched at most 12 of 24 for direction and 7 of 24 for
  magnitude.
- Popularity was the top Phi_avg feed in at most 1 of 3 cases, and no
  reading matched the full Phi_avg order in any case.
- Belief-based curation raised belief purity in every reading, by +0.14 to
  +0.41 (paper +0.32 for Tupac and +0.58 for Bieber).

## Stage 3: deny on exposure (exploratory)

This block was declared on 2026-12-10, after the predecessor paper was read
and before any run with the rule. The declaration is in the config's
`exploratory_readings` block and the evidence file's design history.

- **Rule:** a susceptible agent that views a story tweet and does not retweet
  it becomes a denier, and deniers never retweet the story. This is the
  strongest reading of Section 3.1's definition of deny.
- **Readings:** the block keeps Fig. 1's per-item rule and varies the network
  and feed unit.
- **Test:** the stage-1 Fig. 2 test, applied within the block only. The
  stage-1 selection was not revisited.

Tupac case, five paired runs. The ratio is defined as in stage 1. Final
believers and deniers are out of 1,000 agents.

| Feed unit | Network | Ratio | Final believers | Final deniers | RMSE vs observed | NRMSE vs observed |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| neighbour latest post | undirected | 4.71 | 38 | 852 | 0.41 | 0.45 |
| neighbour latest post | directed follow (pick, flagged) | 3.24 | 26 | 654 | 0.30 | 0.39 |
| post | undirected | 3.68 | 33 | 799 | 0.36 | 0.42 |
| post | directed follow | 3.37 | 28 | 620 | 0.31 | 0.40 |

**Fig. 2 test: no reading in the block is consistent.**
- As predicted before the run, the rule caps spread. Per-item Phi falls from
  23 to 62 times the paper's chronological level to 3.2 to 4.7 times. That is
  still outside the factor-of-2 band.
- Most agents see the story and deny it: 620 to 852 of 1,000 in Tupac.
- About 3.7% of exposed agents convert (P_reshare), which gives 26 to 38
  believers. Fig. 2's level allows only about 8 on average
  (0.087 x 10 / P_online).

**Tables 4, 5 and 7: no popularity amplification.** These figures are for the
block's pick with 50 paired runs; the paper's values are in brackets.
- Popularity's Phi_avg change: -0.04 for Tupac (+6.04), -0.08 for Bieber
  (+6.15) and +0.02 for Helric (+1.23).
- Belief-based curation still raises purity: +0.20 for Tupac (+0.32), +0.18
  for Bieber (+0.58) and +0.23 for Helric (unscored).
- Scored cells: direction 8 of 24, magnitude 7 of 24.
- The pick's eight robustness variants matched 8 to 12 of 24 cells for
  direction and 5 to 8 for magnitude. Only the strict-scale variant (700
  seed believers) matched the full Phi_avg order, in one case of three.

## Interpretation

- With the Table 3 probabilities, the documented mechanism is either
  supercritical or subcritical.
  - Per-item resharing with persistent believers saturates under every feed,
    so curation has little room to change spread.
  - Per-view resharing barely spreads at all, so curation again changes
    little.
  - Per-item resharing with deny on exposure (stage 3) is bounded at 3 to 5
    times Fig. 2's level, and curation still changes little.
  - The paper's pattern needs a regime between these: flat chronological
    runs, with popularity curation raising Phi_avg about sevenfold. None of
    the readings tested produce it.
- Replicated in direction across readings: belief-based curation increases
  newsfeed belief purity. This is the paper's echo-chamber result.
- Not replicated: popularity amplification (Tables 4, 5 and 7) and the
  random-feed decreases for Bieber and Helric.
- The gap most likely comes from implementation details the paper does not
  report. Candidates are:
  - the posting probability Section 3.1 mentions but never names;
  - which tweets stay visible in a feed;
  - the network construction;
  - the state-update rule.
- The 2021 predecessor paper (reference [17]) has since been obtained. It
  changes no number above.
  - It supports reading Phi and the seed values as percentages of agents,
    which gives the scale and seed counts already used.
  - Its contagion tests every exposure, as the per-item rule does. It has no
    newsfeed, so it cannot explain the per-view fit to Fig. 2.
  - It limits spread through a deny pathway: exposed agents can become
    deniers. In stages 1 and 2 deny is unreachable. Stage 3 tested the
    strongest version of that pathway. It explains most of the per-item
    overshoot, but not all of it, and none of the Table 4, 5 or 7 effects.

## Limitations

- Stage 1 and the robustness variants use five runs each; only the selected
  reading has the 50-run check.
- The grid and selection rule were declared after a smoke run of the primary
  reading showed explosive spread. The per-view alternative entered the grid
  on a misreading of Fig. 1, and that reading was corrected before results
  were interpreted (see the evidence file's design history). The rule itself
  was not changed after results were seen.
- Chronological belief purity is about 0.65 here, against about 0.45 to 0.55
  in the paper's figures; this is unexplained.
- Helric's 80-step horizon is assumed. Its purity targets are not scored,
  because Fig. 9(a)'s chronological baseline covers only about 12 steps.
- Stage 3 is exploratory. It was declared after stages 1 and 2 had shown
  the per-item overshoot, and it tests one rule (deny on every unshared
  story view) with no free parameter. A weaker deny probability, as in [17],
  was not tried because the 2022 paper gives no value for it.

## Next steps

- Ask the authors about the posting rule, feed visibility, network
  construction and how agents enter the deny state.
- Treat any further mechanism variants as exploratory. Declare them before
  running, and never select them with Tables 4, 5 or 7.
