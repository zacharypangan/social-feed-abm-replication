# Social Feed ABM Replication

Independent replication and extension workspace for an agent-based model of
algorithmic newsfeed curation on social media.

This project aims to reproduce the core findings of Gausen, Luk, and Guo's
study on how feed-ranking objectives affect information spread, misinformation
diffusion, and belief purity in a Twitter-like social network. The first target
is a synthetic, reproducible Python ABM.

Phases 1–6 are retained as an **exploratory scaffold, not a successful
replication**. They are useful for replaying the repository's development, but
their state machine and most reported intervention effects do not match the
paper. The isolated `paper2022` workflow is the only strict replication path.

## Original Study

This repository is an independent replication and is not the original authors'
code.

Reference:

Gausen, A., Luk, W., and Guo, C. (2022). "Using Agent-Based Modelling to
Evaluate the Impact of Algorithmic Curation on Social Media." Journal of Data
and Information Quality, 15(1), Article 2.
https://doi.org/10.1145/3546915

The author-manuscript citation, retrieval checksum, artifact-search note, and
non-redistribution boundary are recorded in
`experiments/paper2022/ACQUISITION_NOTES.md`; the PDF itself is not committed.

## Research Questions

The original paper uses five related-work questions to identify the model gap it
addresses. In this replication, those become design criteria for deciding
whether the implementation is faithful enough:

1. Does the replication model false and non-false story diffusion in a way
   comparable to the original study's misinformation setup?
2. Does the replication represent a Twitter-like social media network with
   agents and follower/followee structure?
3. Can the replication use real social media cascade data for calibration and
   validation when those data are legally obtainable?
4. Does the replication model agent beliefs and belief updating well enough to
   compute belief purity?
5. Does the replication implement newsfeed curation algorithms, especially the
   chronological, belief-based, popularity-based, and random objectives?

The empirical replication questions for this repository are:

1. Can a Python ABM reproduce the qualitative effects reported for
   chronological, belief-based, popularity-based, and random feed curation?
2. How do those curation objectives affect information spread and belief purity?
3. Can a chronological-feed baseline be calibrated and validated against
   available cascade data using RMSE and NRMSE?
4. Which assumptions remain stable under sensitivity checks and future
   NLP/SNA/recommender-system extensions?

## Model Scope

The replication baseline will model:

- A Twitter-like social network with a Barabasi-Albert topology.
- Agents with story states: `susceptible`, `believe`, `deny`, and `cured`.
- Four feed objectives: chronological, belief-based, popularity-based, and
  random.
- Information spread measured as the proportion of story-related tweets per
  timestep, `Phi`.
- Belief purity as a proxy for feed homogeneity and potential echo chamber
  formation.
- Chronological-baseline validation with RMSE and NRMSE when suitable cascade
  data is available.

Extensions such as semantic belief vectors, empirical networks, diversity-aware
ranking, and LLM-agent behavior are planned only after the faithful synthetic
replication path is working.

## Current Status

The strict workflow lives under `src/social_feed_abm/paper2022/`. It provides a
machine-readable fidelity ledger, typed configuration and result records, a
paper-ordered state/event loop, deterministic partitioned random streams,
same-world comparisons across the four feed objectives, strict observed-data
scaling/accounting helpers, five-run aggregation, evidence-aware verdicts, and
create-only run manifests.

The checked-in `paper_literal` profile is intentionally **blocked**. The article
does not report several model-defining values, including the probability
distribution family and published-replay standard deviations, Bayesian belief
parameters and state thresholds, verified-user effects, the popularity score
combination, exact network construction, scheduler visibility, and seeds.
Independent recalibration may estimate the three probability standard
deviations as logged candidate parameters, but that does not resolve their
paper provenance or make published replay eligible. Local cascade files also
lack the sourced follower metadata needed for the paper's observed-population
scaling. Strict execution never replaces those gaps with silent assumptions.

Seven explicitly labelled tracks are available:

- `paper_literal`: fail-closed published-parameter replay. It exits with status
  code `2` while required evidence is unresolved.
- `paper_proxy`: compatibility estimation using privacy-safe cascade summaries,
  or a separately labelled paper-target-conditioned reconstruction. It never
  resolves the strict fidelity ledger or emits a strict replication status.
- `legacy_phase6`: replay of the old assumptions for traceability only. It
  cannot produce a strict replication or empirical-validation claim.
- `paper_best_reading`: a documented best reading of the paper that runs
  end to end. Each reading is sourced in
  `experiments/paper2022/best_reading_evidence.json` as paper text, figure
  digitisation, text reading or labelled assumption. A pre-declared rule
  selects among mechanism readings using only the paper's published
  chronological run (Fig. 2); Tables 4, 5 and 7 are held out for comparison.
  A separately declared exploratory block (currently a deny-on-exposure
  rule) is tested the same way without changing that selection.
  Results are best-reading comparisons, never literal or author-confirmed
  replication, and the strict ledger is unchanged. See
  `experiments/paper2022/BEST_READING_RESULTS.md`. The dashboard's
  Replication Status tab shows the latest full run, copied in with
  `scripts/export_paper2022_best_reading_dashboard.py`.
- `paper_best_reading_estimation`: simulation-based estimation of the
  mechanism details the paper does not report (how many viewed tweets get a
  reshare decision, entry into deny, the posting probability, feed
  visibility, repeat story tweets), on the best-reading model with every
  published value fixed. E1 calibrates them with ABC-SMC against Fig. 2 only;
  E2 propagates that posterior to Tables 4, 5 and 7 (held out) with fresh
  seeds; E3 is a separately labelled, target-conditioned search on Tables 4
  and 5 with Table 7 held out; E4 re-runs the best points with more runs and
  bootstrap intervals. See `experiments/paper2022/ESTIMATION_RESULTS.md`.
- `paper_best_reading_recovery`: repeats the paper's calibration on the
  best-reading model with each mechanism reading held fixed, and asks whether
  the published probabilities come out as a good fit. It uses the authors' own
  search ranges, recovered from the printed digits of Table 3, and compares
  each reading with the paper's published chronological runs. Tables 4, 5 and
  7 are predicted only at the end and tune nothing. See
  `experiments/paper2022/RECOVERY_RESULTS.md`.
- `paper_best_reading_panel_fit`: keeps Table 3's probabilities and fits the
  rules the paper leaves out (posting probability, how long posts stay in a
  feed, reshare unit, and each case's probability spread) to the paper's own
  chronological runs (Figs. 3(a), 5(a) and B.1(a)), with a calibrated test of
  which settings fit as well as the best. Tables 4, 5 and 7 are held out and
  predicted only at the end. See `experiments/paper2022/PANEL_FIT_RESULTS.md`.

Inputs transcribed from the paper are recorded as `configured_from_paper`, not
as outcome matches. Eligible outcomes use only `blocked`, `mechanism_pass`,
`direction_pass`, `magnitude_compatible`, and `empirical_validation_pass`.

Current validation command:

```bash
python3 scripts/check_repo.py
python3 -m unittest discover
python3 scripts/prepare_acl2017_cases.py --config configs/phase1_acl2017_cases.json
python3 scripts/run_phase1_mvp.py --config configs/phase1_acl2017_cases.json
python3 scripts/prepare_observed_cascades.py --config configs/phase2_observed_cascades.json
python3 scripts/run_phase3_model_fidelity.py --config configs/phase3_model_fidelity.json
python3 scripts/run_phase4_calibration.py --config configs/phase4_calibration_validation.json
python3 scripts/run_phase5_counterfactuals.py --config configs/phase5_case_study_counterfactuals.json
python3 scripts/run_phase6_replication_fidelity.py --config configs/phase6_replication_fidelity_repair.json
python3 scripts/prepare_paper2022_observed.py --config configs/paper2022_strict.json --case false_tupac_hiding --output-dir outputs/paper2022/observed/NEW_RUN_ID
python3 scripts/run_paper2022_replication.py --config configs/paper2022_strict.json
python3 scripts/run_paper2022_recalibration.py --config /path/to/paper2022_recalibration.json
python3 scripts/prepare_paper2022_proxy_data.py --config configs/paper2022_proxy.json
python3 scripts/estimate_paper2022_proxy_parameters.py --config configs/paper2022_proxy.json --dataset /path/to/proxy_dataset.json
python3 scripts/evaluate_paper2022_proxy_holdout.py --config configs/paper2022_proxy.json --estimate /path/to/proxy_estimate.json --dataset /path/to/proxy_dataset.json
python3 scripts/run_paper2022_proxy_sensitivity.py --config configs/paper2022_proxy.json --estimate /path/to/proxy_estimate.json
python3 scripts/run_paper2022_best_reading.py --config configs/paper2022_best_reading.json
python3 scripts/run_paper2022_estimation.py --config configs/paper2022_estimation.json
python3 scripts/run_paper2022_recovery.py --config configs/paper2022_recovery.json
python3 scripts/run_paper2022_panel_fit.py --config configs/paper2022_panel_fit.json
python3 scripts/posthoc_paper2022_panel_fit.py outputs/paper2022_panel_fit/RUN_ID
```

The checked-in strict observed-data and replay commands currently return `2`
after writing blocker-aware, create-only records. The recalibration command
also returns `2` until its paper-literal config resolves the model ledger and
references ready observed artifacts for both main cases. Return code `0` is
reserved for an evidence-eligible completed run and `1` indicates an execution
error. The best-reading runner returns `0` after writing its labelled record
and `1` on an execution error; it has no blocked state because every reading
it uses is declared and sourced. The estimation, recovery and panel-fit runners
behave the same way.

### Proxy-compatible estimation

The local ACL2017 data can inform scale-free timing and diffusion morphology,
but it cannot reveal historical follower counts, the follower graph,
verification, beliefs, exposures, rejection events, or the authors' random
seeds. The isolated proxy workflow therefore estimates compatibility
distributions and reports non-identifiability instead of filling those gaps
with a best-vector claim.

`repository_only` fits cascade-shape evidence and treats distinct in-horizon
participants as an exposure-denominator scenario—not a follower estimate.
The locked local snapshot contains 298 such participants for Tupac and 2,261
for Bieber after horizon filtering; these aggregate counts are computed before
raw identifiers are discarded. Both cases share one compatibility parameter
vector, while their final 25% time windows remain untouched for a 50-seed
forecast check. All 818 Twitter16 cascades contribute to a separate
covariate-shift diagnostic, not to fitting or strict validation.
`paper_target_conditioned` may additionally use digitized figure points and
Tables 4/5 through paired four-feed simulations, but its outputs are labelled
`target_conditioned_reconstruction`; evidence used to infer a scale is blocked
from later evaluation. Separate Table 4→5 and Table 5→4 transfer checks exclude
the destination table during each fit. Table 7 remains conditional Helric
evidence. The
inverse figure scenario reports `D = 10F`
separately from the effective-participant scenario, with uncertainty, and
never averages the two.

The proxy dataset uses local sequential identifiers only. It deduplicates
exact child `(user, tweet, delay)` records in memory, reports parent
ambiguities, excludes negative-delay events from primary summaries, and
creates a separate time-shift sensitivity. FakeNewsNet contributes only
class-conditioned article sharing-volume priors. Proxy records live under
`outputs/paper2022_proxy/` in atomically finalized, create-only directories
and cannot update strict tables, figures, or dashboard gates.

## Strict Workflow

1. Resolve every model-defining item in the fidelity ledger from author code,
   artifacts, or documented author clarification.
2. Run `published_parameter_replay` with exactly five cloned-world runs per
   case/feed and generate Tables 4, 5, and 7 plus figure-specific JSON
   data/spec artifacts mapped to Figures 2–9 from one result record. These are
   auditable plotting inputs, not rendered publication figures.
3. Restore follower metadata and reconstruct observed hourly `Phi` using the
   paper's case-specific population proxy.
4. Run `run_independent_recalibration` with an exact objective mapping for the
   Tupac and Bieber cases. It derives disjoint case seeds and returns two
   independently logged six-parameter fits; no parameter vector or surrogate
   state is shared. The executable wrapper uses common random numbers across
   candidates within each case, records every chronological objective run, and
   locks all non-calibrated Table 2 and case-identity values. Keep Helric as an
   appendix confirmation. See
   `docs/REPRODUCIBILITY.md` for the complete fail-closed config
   transformation.
5. Run the separate 50-run robustness analysis without changing the five-run
   paper result.

## Data

Raw Twitter-derived cascade data is not redistributed in this repository. Data
work will start with synthetic fixtures and schema documentation. If historical
cascade data such as the Ma et al. Twitter rumor dataset is used, it must remain
local unless redistribution rights are explicit and documented.

See `data/README.md` for the project data policy, planned data layout, expected
schemas, and lineage requirements.

## Repository Structure

```text
.
├── AGENTS.md
├── README.md
├── .agent/
├── configs/
├── data/
├── docs/
├── experiments/
├── notebooks/
├── outputs/
├── scripts/
├── src/
└── tests/
```

Key folders:

- `.agent/`: durable project context, workflow notes, and task log for coding
  agents.
- `configs/`: future simulation, calibration, and sensitivity parameters.
- `data/`: local data documentation and non-restricted fixtures.
- `experiments/`: experiment plans, run notes, and comparisons.
- `outputs/`: generated logs, metrics, plots, and tables.
- `scripts/`: reproducible command-line entry points.
- `src/`: reusable implementation code after the setup phase.
- `tests/`: automated tests for reusable logic and workflows.

## Reproducibility Expectations

Important runs should record:

- Command.
- Config path and saved config contents.
- Seed.
- Data input and version.
- Code version.
- Output folder.
- Metrics.
- Assumptions and deviations from the original study.

Do not add dependencies or upload raw restricted data without explicit approval.

The simulator uses the Python standard library. An optional, exactly pinned
research stack is declared in `pyproject.toml` for calibration and plotting:

```bash
python3 -m pip install '.[research]'
```

Installing it is optional and is not required to inspect the strict blockers or
run the unit tests.

## License And Citation

Licensing and software citation metadata are not finalized yet. When this
repository is used in research, cite both this software repository and the
original Gausen, Luk, and Guo study.
