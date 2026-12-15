# Reproducibility

Use this guide to make research results repeatable without over-engineering.

## Configs

- Put run-changing parameters in `configs/` or an experiment manifest.
- Prefer explicit config files over hidden constants.
- Save the config used for important runs.
- Record config path in experiment notes and output folders.

## Seeds

- Set seeds for random steps when supported.
- Record the seed in logs or run records.
- Document nondeterministic components that cannot be fully controlled.
- Do not imply exact reproducibility when external services or models can change.

## Data Lineage

Record how each output dataset or result was produced:

- Source dataset and version/snapshot.
- Raw input path.
- Processing script.
- Config and parameters.
- Command used.
- Output path.
- Row counts before and after processing.
- Filters, exclusions, joins, and label transformations.

## Observed Cascade Records

Phase 2 is a legacy exploratory reconstruction. Its fixed `n_agents=1000`
denominator is not the paper's empirical population proxy and must not be used
for strict validation. For legacy replay, record:

- Config path, especially `time_bin_minutes`, selected cases, and `Phi`
  denominator.
- Raw ACL2017 dataset path and dataset split.
- Whether `ROOT -> source` events are counted in `Phi`.
- Event table output path.
- `Phi` time-series output path.
- Horizon/padding rule for each case.
- The explicit deviation from the paper: use of `n_agents=1000` as the
  observed `Phi` denominator.

## Phase 3 Simulation Records

For Phase 3 model-fidelity runs, record:

- Config path and full `model_fidelity` block.
- Selected case ID, label, and simulated horizon.
- Feed objective.
- Seed and run index.
- Synthetic network summary, including average followees/followers and max
  followers.
- Per-timestep `Phi`, belief purity, event counts, and state counts.
- Whether popularity feedback was enabled.
- Assumption that ACL2017 cascades select cases but do not calibrate the
  synthetic network yet.

## Phase 4 Calibration Records

For Phase 4 chronological calibration runs, record:

- Config path and candidate multiplier grid.
- Observed Phase 2 `Phi` target path for each case.
- Feed objective, currently chronological only.
- Candidate probabilities for `p_online`, `p_reshare`, and `p_reject`.
- Seed and number of simulations per candidate.
- Averaged simulated `Phi` series.
- RMSE and NRMSE for each candidate.
- Best-candidate selection rule.
- Assumption that this is a lightweight executable grid, not a final
  calibration search.

## Phase 5 Counterfactual Records

For Phase 5 case-study counterfactual runs, record:

- Config path and Phase 4 calibration output path.
- Case ID, calibrated probabilities, feed objective, seed, and run index.
- Number of simulations per feed condition.
- Per-feed `Phi_avg`, `Phi_max`, belief purity, and event summaries.
- Paper-style relative changes against chronological baseline.
- FakeNewsNet audit summaries as parameter context only.
- Assumption that full-dataset average propagation analysis is a later
  robustness phase, not the faithful paper replication target.

## Phase 6 Fidelity Repair Records

For Phase 6 replication-fidelity repair runs, record:

- Config path and paper-probability source for each case.
- Synthetic network model, target average followees, seed, and network summary.
- Whether probability sampling, sampled `Nposts`, Bayesian-style belief update,
  background posts, verified influence, and popularity feedback were enabled.
- Per-feed `Phi_avg`, `Phi_max`, belief purity, event summaries, and relative
  changes against chronological baseline.
- Target-verdict rows, including `blocked` rows where exact paper target values
  have not yet been transcribed.
- Sanitized synthetic network snapshot path and observed cascade snapshot path.
- Assumption that the observed ACL2017 propagation tree is not the underlying
  follower network.

Phase 6 remains available only as the `legacy_phase6` exploratory profile. Its
configured probabilities, assumed standard-deviation fraction, Bayesian-style
update, verified-user defaults, feed-history cap, and popularity rule are not
evidence of paper fidelity.

## Strict Paper-2022 Records

The `paper_literal` workflow is governed by
`experiments/paper2022/fidelity_ledger.json`. A run is evidence-eligible only
when every required model-defining ledger/config item is `paper_reported`,
`derived`, or `author_confirmed`. Required `assumed` or `unresolved` values make
the run `blocked`; they must never be replaced silently.

Each strict CLI run directory records:

- The exact command and UTC creation time.
- Config snapshot, config hash, profile, workflow, and fidelity-ledger path.
- Git SHA and dirty state.
- Python, platform, and dependency versions.
- Checksums for referenced input files that can be resolved from the config.
- Assumption/evidence IDs and active blockers.
- Result, table, figure-data, runtime, and other pre-manifest artifact hashes.

An eligible execution additionally records all partitioned seeds, every
initialized world hash, per-run values, timestep-wise means and sample standard
deviations, and run-level aggregate metrics. A blocked run records no invented
seeds or world state. Case summaries distinguish `requested_n_sims` from
`completed_n_sims`; a pre-execution blocker therefore records five requested
paper runs and zero completed runs.

Table 4, 5, and 7 artifacts always include `status` and `blocked_reason`.
Missing workflow cases, incomplete row sets, undefined effects, or blocked
outcomes remain explicit blocked table artifacts rather than empty files that
could be mistaken for successful reproduction. Figure artifacts use the same
availability convention.

The strict observed-data bridge reads one configured ACL2017 tree and writes a
new directory containing `sanitized_events.json`, `observed_phi.json`, and
`manifest.json`:

```bash
python3 scripts/prepare_paper2022_observed.py \
  --config configs/paper2022_strict.json \
  --case false_tupac_hiding \
  --output-dir outputs/paper2022/observed/NEW_RUN_ID
```

The directory is create-only. Its manifest records exact config and named raw
input checksums, before/after counts, duplicate-source accounting, and every
horizon exclusion. Output events use local sequence labels and omit raw tweet
and user identifiers and source text. Missing case follower metadata still
writes an evidence-blocked artifact and returns status code `2`.

One initialized world is cloned across chronological, popularity, belief, and
random feeds for each case/run. An eligible paper replay has exactly five runs
per feed/case. The optional `--robustness-50` path writes a distinct analysis
artifact with a disjoint seed namespace and cannot replace or mutate the
five-run result.

Input provenance such as a Table 3 probability is
`configured_from_paper`. Outcome gates use only `blocked`, `mechanism_pass`,
`direction_pass`, `magnitude_compatible`, and
`empirical_validation_pass`.

Strict observed hourly `Phi` uses the case-specific proxy
`(1000 / 100) × mean real followers`, counts the source once, and reports every
event outside the 80/40-hour case horizon. A positive follower mean is not
eligible by itself: its case entry must also carry a nonempty source and an
eligible provenance status. Missing or unattributed mean-follower metadata
keeps the empirical-validation gate blocked. Digitized figure points may be
stored with digitization uncertainty as secondary regression evidence, not as
independent validation.

Strict validation RMSE requires equal, non-empty finite observed and simulated
series. Equation 7 NRMSE divides that RMSE by the simulated `Phi` range; a
constant simulated series is reported as undefined instead of receiving a
manufactured zero score.

Figure 7 remains a structured blocked artifact. Appendix A reports three
repeats for each `N_sims` value from 2 through 10, but it does not identify the
reference curve used for its simulation-output MSE or publish the sensitivity
seeds. The strict workflow does not choose an unstated MSE interpretation.

After follower evidence makes a generated `observed_phi.json` artifact
`ready`, reference it explicitly under the empirical gate:

```json
{
  "observed_data": {
    "empirical_validation": {
      "observed_phi_artifacts": {
        "false_tupac_hiding": {
          "path": "outputs/paper2022/observed/RUN_ID/observed_phi.json",
          "status": "derived",
          "source": "strict ACL2017 preprocessing manifest",
          "sha256": "OPTIONAL_RAW_FILE_SHA256"
        }
      }
    }
  }
}
```

Each main case may reference its own artifact. A path may be absolute or
repository-relative. Eligible provenance is
`paper_reported`, `derived`, or `author_confirmed`; `assumed` and `unresolved`
artifacts fail closed. A supplied `sha256` validates exact file bytes, while
`canonical_json_sha256` may instead validate the preprocessing manifest's
canonical JSON digest. The gate also requires a ready, case-matched artifact,
eligible `mean_real_followers_by_case` evidence matching the artifact, the
exact configured horizon, contiguous non-null hourly `Phi`, and exactly five
chronological runs. It records per-run RMSE/NRMSE and deterministic bootstrap
95% intervals of their means. For `false_tupac_hiding`,
`empirical_validation_pass` additionally requires the paper's RMSE `0.18` and
NRMSE `0.25` to fall within their respective intervals.

The experiment modes have distinct purposes:

- `published_parameter_replay`: use the paper's Table 3 and Table 6 means; do
  not call this recalibration.
- `independent_recalibration`: pass exactly the Tupac and Bieber chronological
  objectives to `run_independent_recalibration`. The workflow hash-derives a
  disjoint seed for each case, runs two isolated six-parameter searches (means
  and standard deviations of all three probabilities), and serializes each
  complete evaluation log and best parameter vector separately. The
  lower-level `run_calibration_search` utility performs one such case search.
- `appendix_confirmation`: evaluate Helric with Table 6 values without fitting
  it as a third main case.

### Executable independent recalibration

Create a dedicated config from `configs/paper2022_strict.json`; do not alter
the checked-in published-replay profile in place. Keep
`"profile": "paper_literal"` and `"strict": true`, change only
`"workflow"` to `"independent_recalibration"`, configure eligible
case-keyed `observed_phi_artifacts` as shown above, and add this complete
top-level block:

```json
{
  "recalibration": {
    "seed": 2022,
    "bounds": {
      "p_online_mean": [0.0, 1.0],
      "p_online_standard_deviation": [0.0, 1.0],
      "p_reshare_mean": [0.0, 1.0],
      "p_reshare_standard_deviation": [0.0, 1.0],
      "p_reject_mean": [0.0, 1.0],
      "p_reject_standard_deviation": [0.0, 1.0]
    },
    "initial_design_size": 12,
    "surrogate_iterations": 24,
    "candidate_pool_size": 128,
    "exploration_weight": 0.15,
    "objective_runs": 5,
    "objective_metric": "mse_timestep_mean_chronological_phi",
    "provenance": {
      "status": "derived",
      "source": "Repository-defined transparent surrogate search; the paper does not report its optimizer settings or ranges."
    }
  }
}
```

For an eligible run, replace each unresolved model-evidence value only from a
documented eligible source. Copy the fidelity ledger to a new run-specific
source-controlled artifact, update only entries genuinely resolved by that
evidence (with citations), and point `fidelity_ledger_path` at the copy. Never
relabel an omitted value merely to pass the gate.

The bounds and search settings above are explicit repository choices, not
paper-reported values; change them only in a new recorded config. The command
is:

```bash
python3 scripts/run_paper2022_recalibration.py \
  --config /path/to/paper2022_recalibration.json
```

All gates run before the first objective evaluation. The command exits `2`
with zero completed evaluations if the profile is not `paper_literal`, strict
model evidence other than the candidate-supplied probability SDs or required
workflow ledger evidence remains assumed/unresolved, either main case is
missing, or either ready follower-scaled observed artifact is ineligible. The
ledger's published-SD item remains truthfully `unresolved`: recalibration
supplies candidate values for fitting, while published replay and appendix
confirmation continue to block on the omitted paper values. Recalibration
locks the paper's complete non-calibrated setup: population `1000`, average
degree `100`, posts-seen mean/SD `40/20`, five runs, hourly bins, and the exact
four-feed order; it also locks both main stories' IDs, labels, infected
fractions (`0.7`/`0.5`), and horizons (`80`/`40`). Only the three behavioral
probability means and their three standard deviations may vary.

An eligible candidate is evaluated with exactly five chronological runs.
Objective base seeds depend on recalibration seed, case, and run index—but not
candidate parameters—so topology, initial state, and random variates are
common across candidates. Every evaluation records its proposal seed,
objective seeds, partitioned world seeds, world hashes, run-level metrics,
simulated curves, observed curve checksum, timestep errors, and MSE score.

The create-only run directory contains the resolved command and config
snapshot, full result, separate case logs, best vectors, runtime/dependency
versions, Git state, input checksums, assumption IDs, and output hashes.
Status `0` means this independent calibration completed; it is explicitly
labelled `calibration_completed_not_replication_claim` because the authors'
surrogate type, ranges, and stopping rule remain unpublished. Status `1`
means execution/configuration error.

## Proxy-Compatible Parameter Estimation Records

The `paper_proxy` workflow is isolated from `paper_literal`. It may conclude
that one or more omitted parameters are `non_identifiable` and still complete
successfully. Its only claim classes are `proxy_exploration` and
`target_conditioned_reconstruction`; it cannot emit strict outcome statuses.

```bash
python3 scripts/prepare_paper2022_proxy_data.py \
  --config configs/paper2022_proxy.json

python3 scripts/estimate_paper2022_proxy_parameters.py \
  --config configs/paper2022_proxy.json \
  --dataset /path/to/proxy_dataset.json

python3 scripts/evaluate_paper2022_proxy_holdout.py \
  --config configs/paper2022_proxy.json \
  --estimate /path/to/proxy_estimate.json \
  --dataset /path/to/proxy_dataset.json

python3 scripts/run_paper2022_proxy_sensitivity.py \
  --config configs/paper2022_proxy.json \
  --estimate /path/to/proxy_estimate.json
```

Each command checkpoints beneath an incomplete working directory; estimation
records every Stage-1 candidate and completed SMC population with its discrete
mechanism ID. Completed
records are atomically renamed to a create-only final directory. Every
artifact records its track, kind, source lineage, calibration/holdout role,
estimator, assumptions, uncertainty, split, seeds, hashes, and claim class.
Exit `0` includes a valid non-identifiability conclusion, exit `2` means an
evidence, dependency, leakage, or circularity blocker, and exit `1` means an
execution/configuration error.

The canonical search settings are repository choices: 256 seeded
Latin-hypercube configurations with three common-random-number runs, a retained
10% ensemble and finite-difference/Morris screening, then 256 SMC-ABC
particles, four tolerance populations, and five runs per particle for
observable blocks. Identifiability requires a 90% interval no wider than 60%
of its prior, no boundary pinning within 2.5% of prior width, and successful
synthetic recovery.

Repository-only fitting jointly uses the first 75% conditional hourly
proportions and tree morphology from Tupac and Bieber before applying either
follower scenario. The untouched final 25% of both cases is a temporal
forecast target. Evaluation also reports a privacy-safe covariate-shift
diagnostic against summary distributions from all 818 Twitter16 cascades;
that diagnostic is explicitly not empirical validation. Target-conditioned
fitting additionally evaluates all four
feeds on paired cloned worlds and may estimate the effective belief kernel,
popularity mechanism, and verified-influence composite against Tables 4 and
5. It also performs separate Table 4-to-5 and Table 5-to-4 fits/evaluations,
with the destination table excluded from each fit. Table 7 and Figures 8–9
remain held out for Helric. The paper's reported
false-case RMSE and NRMSE are never optimization targets.

Final predictive checks use 50 independent seed sets. Counterfactual
sensitivity uses 100 posterior draws, five paired worlds per draw, and all
four feeds. Report medians and 95% intervals across parameters, mechanisms,
seeds, and follower scenarios. Keep equivalence classes—especially
`q_verified × (multiplier - 1)`—instead of reporting separately identified
verified components.

The effective-participant scenario uses aggregate distinct users counted in
memory, including the source exactly once. The locked local values are 298
for Tupac and 2,261 for Bieber within their horizons; they are exposure
denominators, not reconstructed historical follower metadata. A
`paper_figure_inverse` scenario is emitted only when a digitized point file
with point-level standard deviations is configured in
`paper_target_conditioned` mode. Each JSON point contains `event_count`,
`phi`, and at least one positive Phi-scale uncertainty field:
`digitization_standard_deviation`, `event_ambiguity_standard_deviation`, or
`time_alignment_standard_deviation`. The three components are combined in
quadrature, transformed through `D=count/Phi`, and sampled in the deterministic
bootstrap rather than used only as weights.

Strict isolation is enforced in both directions: proxy schemas alone admit
`proxy_estimated`, and strict empirical loading requires
`track=paper_literal` plus `artifact_kind=strict_observed_phi`. A numerically
well-formed proxy artifact is therefore still ineligible for strict
validation.

## Best-Reading Records

`paper_best_reading` is separate from `paper_literal` and never changes the
fidelity ledger or its checksum.

```bash
python3 scripts/run_paper2022_best_reading.py --config configs/paper2022_best_reading.json
```

- Inputs: `configs/paper2022_best_reading.json` (readings, grid, selection
  rule, robustness variants, cases) and
  `experiments/paper2022/best_reading_evidence.json` (source, status and
  alternatives for every reading, including the digitised Fig. 2 markers and
  a dated design history). The observed-fit columns also read the local,
  ignored ACL2017 Twitter15 tree files for the three cases; without them the
  fit is reported as `observed_data_unavailable`.
- Seeds: base seed `3546915`. World and dynamics seeds are derived with
  SHA-256 from the base seed, case, run index and feed, so every reading uses
  common random numbers and the four feeds share each run's world.
- Stage 1 runs every mechanism-grid reading (network x reshare unit x feed
  unit) for five paired runs per case. A reading is consistent with Fig. 2
  when its mean chronological Phi at the 30 non-seed marker steps is within a
  factor of 2 of the paper's; the consistent reading with the lowest RMSE is
  selected. Tables 4, 5 and 7 are never used for selection.
- Stage 2 runs the configured robustness variants of the selected reading
  (five runs) and a 50-run Monte Carlo check.
- Stage 3 runs the config's separately declared `exploratory_readings` block
  (currently `deny_on_exposure`). It applies the same Fig. 2 test within the
  block only, then the robustness variants and the 50-run check to the
  block's pick. It never changes the stage-1 selection.
- Run directory: `outputs/paper2022_best_reading/<UTC timestamp>_<config
  hash>/` with `config_snapshot.json`, `run_record.json` (command, git state,
  runtime, input checksums, seed scheme), `selection.json`,
  `exploratory_selection.json` (stage 3), `variants/<reading>.json` (per-run
  Phi, purity, story-tweet, believer and denier series for every feed and
  case), `comparison.json`, `comparison.md` and `manifest.json` (artifact
  checksums and claim eligibility).
- Runtime: about three minutes on 10 cores (`--workers` sets the process
  count; `--workers 1` runs serially). `--n-sims` labels a run as a smoke
  run, `--skip-stage-2` skips the robustness and Monte Carlo checks, and
  `--skip-exploratory` skips stage 3.
- Dashboard: copy a finished full run into the dashboard data, then check it:

  ```bash
  python3 scripts/export_paper2022_best_reading_dashboard.py --run-dir outputs/paper2022_best_reading/<run directory>
  (cd outputs/replication-dashboard && npm run check)
  ```

  The export writes only summary statistics, the digitised Fig. 2 markers and
  mean simulated series, with repository-relative paths. It stops if the
  evidence file changed after the run. Pushing the result to `main` publishes
  it at https://replication-dashboard.vercel.app (see the dashboard README).

## Mechanism-Estimation Records

`paper_best_reading_estimation` estimates mechanism details the paper does
not report, on the best-reading model. Published values (Tables 2, 3 and 6,
N_agents, N_followers, N_posts) stay fixed.

```bash
python3 scripts/run_paper2022_estimation.py --config configs/paper2022_estimation.json
```

- Inputs: `configs/paper2022_estimation.json` (parameter space, budgets,
  stage definitions; declared 2026-12-11 before the full run), the
  best-reading config it names as `base_config` (cases, simulation settings,
  base readings), the evidence file (Fig. 2 markers) and, for the observed
  fit, the local ignored Tupac tree file.
- Parameters: `reshare_attention`, `deny_probability`, `post_probability`,
  `feed_window`, `story_posting` and four categorical best-reading factors.
  Their defaults in `Readings` reproduce every earlier best-reading run bit
  for bit (tested against recorded hashes).
- Seeds: base seed `3546915`. The design and the E1/E3 searches use the
  best-reading run seeds (common random numbers); E2 draw `k` and E4 use
  derived fresh seeds; SMC proposals use seeds derived from the stage,
  population and batch. Results do not depend on `--workers`.
- Stages: design (Latin hypercube, 256 points, Tupac and Bieber, five runs);
  E1 ABC-SMC on the Fig. 2 distance |ln ratio| down to ln 2 (Tables never
  read); E2 posterior predictive (40 draws, five fresh-seed runs each, all
  three cases); E3 target-conditioned ABC-SMC on Tables 4 and 5 under the
  Fig. 2 constraint (Table 7 held out); E4 finalists (20 fresh-seed runs,
  paired bootstrap 95% intervals and five-run 90% intervals).
- Run directory: `outputs/paper2022_estimation/<UTC timestamp>_<config
  hash>/` with `config_snapshot.json`, `run_record.json`, `design.json`,
  `calibration.json`, `posterior_predictive.json`, `target_search.json`,
  `finalists.json`, `screening.json`, `report.md` and `manifest.json`.
- `--budget smoke` shrinks every stage for an execution check (about 35
  seconds on 10 cores) and labels the run `smoke`.
- The full budget simulates about 50,000 feed runs. In the recorded run
  (`20261210T174042612849Z_507ceff9af1b`), the design through E3 took 1 h 27
  min on 10 cores. E4 then took 8 h 25 min because the machine slept, so that
  wall time is not representative. Results and interpretation:
  `experiments/paper2022/ESTIMATION_RESULTS.md`.

## Parameter-Recovery Records

`paper_best_reading_recovery` repeats the paper's calibration on the
best-reading model with each mechanism reading held fixed, and tests whether
the published probabilities are a good fit. It is separate from the strict
recalibration workflow (`run_paper2022_recalibration.py`).

```bash
python3 scripts/run_paper2022_recovery.py --config configs/paper2022_recovery.json
```

- Inputs: `configs/paper2022_recovery.json` (readings, budgets, statistics
  and verdict rules; declared 2026-12-14 before the full run), the
  best-reading config it names as `base_config`,
  `experiments/paper2022/calibration_evidence.json` (search design, Fig. A.1,
  decoded chronological panels) and the three local ignored cascade trees.
  All three are required, because they are the calibration target.
- Calibration error: mean squared error between the mean Phi of five
  chronological runs and observed Phi, at observed hours only, seed step
  included. With more runs of a candidate, the expected five-run error is
  estimated without bias.
- Simulator: `paper2022/chronological.py` gives the chronological story
  counts of the best-reading model roughly 10 to 40 times faster than
  `simulate_feed`. It is equal in distribution, not draw for draw; the tests
  compare the two. R6 uses the full simulator.
- New `Readings` options: `p_online_sd`, `p_reshare_sd`, `p_reject_sd` and
  `probability_draw`. Their defaults reproduce every earlier run bit for bit.
- Seeds: base seed `20221214`. Every candidate and sub-stage gets its own
  derived seed, so no point is judged on the runs that selected it. Networks
  come from a seeded bank of 200. Results do not depend on `--workers`.
- Stages: R1 published values against the paper's panels; R2 recovery over
  the authors' Sobol design (Tupac and Bieber); R3 the repository's surrogate
  search with means and standard deviations free; R4 error map over P_online
  and P_reshare; R5 R2 under other spreads; R6 Tables 4, 5 and 7 at the
  published values and at the best-fitting R2 points (nothing is tuned on
  them).
- Run directory: `outputs/paper2022_recovery/<UTC timestamp>_<config hash>/`
  with `config_snapshot.json`, `run_record.json`, `cells/<stage>__*.json`
  (written as each cell finishes), `results.json`, `report.md` and
  `manifest.json`.
- `--budget smoke` shrinks every stage for an execution check (about two
  minutes on four cores) and labels the run `smoke`.
- The full budget simulates 143,600 runs and took 8 minutes on 10 cores
  (`20261214T054620458454Z_36cce55968de`). Results and interpretation:
  `experiments/paper2022/RECOVERY_RESULTS.md`.

## Panel-Fit Records

`paper_best_reading_panel_fit` keeps Table 3's probabilities and fits the
mechanism rules the paper does not report to the paper's own chronological
runs. Tables 4, 5 and 7 are held out.

```bash
python3 scripts/run_paper2022_panel_fit.py --config configs/paper2022_panel_fit.json
```

- Inputs: `configs/paper2022_panel_fit.json` (grid, objective, budgets,
  verdict rules and predictions; declared 2026-12-16 before the full run), the
  best-reading config it names as `base_config`,
  `experiments/paper2022/calibration_evidence.json` (the decoded panels) and
  the three local ignored cascade trees, which F3 and F4 use.
- Fitted: reshare unit (per item or per view), feed window (1, 2, 3, 4 or 8
  steps, or each neighbour's latest post), posting rule (posting probability
  0.05 to 1, or the story tweeted once), and each case's spread ratio (0 to 2
  times Table 3's means). Helric runs with 2,000 agents so that one tweet is
  worth 0.05 Phi, as in its panel; the runner refuses a scale that does not
  match a panel.
- Objective: a composite log-likelihood of the panels' five-run totals of
  story tweets, step by step (negative binomial with the simulated mean and
  variance, Poisson when not over-dispersed; each mean at least 0.5 tweets
  over all simulated runs). Each case keeps its own best spread ratio.
- Stages: F1 screens every setting; F2 re-scores the 12 best mechanisms and
  the two reference settings with fresh runs; F3 draws five-run panels from
  fresh runs of the best fit to set how far below it a mechanism can fall and
  still fit as well, and to test whether the paper's panels are typical of it;
  F4 checks Helric at 1,000 agents and 50 followers, Bieber with the design
  P_reject, and the R2 recovery test under the fitted mechanism; F5 predicts
  Tables 4, 5 and 7 with the full simulator.
- Simulator: F1 to F4 use `paper2022/chronological.py`, which now also covers
  posting probabilities below 1 (an agent that did not post is renewed by any
  retweet). Tests compare it with `simulate_feed` and fail when any of six
  deliberately planted renewal and posting slips is present.
- Seeds: base seed `20221216`; every job gets its own derived seed (see
  `run_record.json`), so no setting is judged on the runs that selected it.
  Results do not depend on `--workers`.
- Run directory: `outputs/paper2022_panel_fit/<UTC timestamp>_<config hash>/`
  with `config_snapshot.json`, `run_record.json`, `cells/<stage>__*.json`
  (written as each cell finishes), `results.json`, `report.md` and
  `manifest.json`.
- `--budget smoke` shrinks every stage for an execution check (under two
  minutes on 10 cores at full scale) and labels the run `smoke`.
- The full budget simulates 353,680 runs and took 31 minutes on 10 cores
  (`20261215T184746343707Z_200936f7fd92`). Results and interpretation:
  `experiments/paper2022/PANEL_FIT_RESULTS.md`.
- Post-hoc checks, chosen after that run, are kept apart from it:

  ```bash
  python3 scripts/posthoc_paper2022_panel_fit.py outputs/paper2022_panel_fit/<run id>
  ```

  The script rebuilds the study from the run's config snapshot. It refuses
  to run if an input the run recorded has changed, and it must reproduce the
  run's F3 numbers exactly before computing anything else. It re-runs the
  fit test with every drawn panel re-fitted, measures Phi_avg changes with
  300 fresh full-simulator runs, and counts how many tweets a feed holds
  against how many are read. Output goes to `<run id>_posthoc.json` beside
  the run directory, which it never overwrites. About 3 minutes on 10 cores.

## Outputs

- Write generated artifacts under `outputs/`.
- Use run IDs or dated folders for experiments.
- Save metrics, result tables, logs, and figures in predictable locations.
- Avoid overwriting important results unless intentional.
- Do not commit large outputs unless there is a clear reason.

## Environment Files

- Use `.env.example` to document required environment variables.
- Keep real `.env` files local and ignored.
- Document runtime versions and package managers.
- Add lockfiles only when the project actually uses dependency management.
- Ask before installing or upgrading dependencies.

## Minimum Run Record

```text
Command:
Config:
Seed:
Data input:
Code version:
Output folder:
Metrics:
Notes:
```
