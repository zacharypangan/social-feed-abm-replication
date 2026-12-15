# Project Brief

Use this file to give future Codex sessions high-signal project context.

## Project Identity

- Project name: Social Feed ABM Replication
- Research area: agent-based modeling, social media simulation, social network
  analysis, misinformation diffusion, and recommender/newsfeed curation.
- Primary goal: independently reproduce and extend the core simulation logic of
  Gausen, Luk, and Guo's study on algorithmic newsfeed curation, measuring how
  chronological, belief-based, popularity-based, and random feed objectives
  affect information spread, belief purity, and validation fit.
- Current stage: strict Paper-2022 realignment. Phases 1–6 are preserved as an
  exploratory/not-replicated scaffold; the isolated `paper2022` workflow is
  fail-closed because the article and local data omit required evidence.
- Main stakeholders/users: the project owner, future research collaborators,
  reviewers of a public GitHub replication package, and readers of a future
  paper or technical report.

## Core Questions

- Paper-derived replication design criteria:
  - Does the replication model false and non-false story diffusion in a way
    comparable to the original study's misinformation setup?
  - Does the replication represent a Twitter-like social media network with
    agents and follower/followee structure?
  - Can the replication use real social media cascade data for calibration and
    validation when those data are legally obtainable?
  - Does the replication model agent beliefs and belief updating well enough to
    compute belief purity?
  - Does the replication implement newsfeed curation algorithms, especially the
    chronological, belief-based, popularity-based, and random objectives?
- Can a Python ABM reproduce the qualitative effects reported by the original
  study for four social-feed curation objectives?
- Can the chronological baseline be calibrated and validated against available
  cascade data using information spread, RMSE, and NRMSE?
- How do feed curation objectives change information spread, belief purity, and
  the possible formation of echo chambers?
- A useful result is a reproducible experiment package that can generate
  comparable tables, plots, and run records for synthetic and, if available,
  original-data replication cases.
- Assumptions to test include Barabasi-Albert network structure, scalar belief
  representation, initial infected proportion, average viewed posts, number of
  simulations, calibrated probability values, and the chronological-feed
  baseline assumption.

## System Shape

- Source code location: `src/`
- Scripts location: `scripts/`
- Configs location: `configs/`
- Tests location: `tests/`
- Data location: `data/`
- Outputs location: `outputs/`
- Notebooks location: `notebooks/`
- Experiment notes location: `experiments/`

## Known Commands

- Setup: no project-specific install command yet; do not add dependencies
  without approval.
- Test: `python3 scripts/check_repo.py` for template structure.
- Lint/typecheck: not defined yet.
- Run experiment: `python3 scripts/prepare_acl2017_cases.py --config
  configs/phase1_acl2017_cases.json`, then `python3 scripts/run_phase1_mvp.py
  --config configs/phase1_acl2017_cases.json`, then `python3
  scripts/prepare_observed_cascades.py --config
  configs/phase2_observed_cascades.json`, then `python3
  scripts/run_phase3_model_fidelity.py --config
  configs/phase3_model_fidelity.json`, then `python3
  scripts/run_phase4_calibration.py --config
  configs/phase4_calibration_validation.json`, then `python3
  scripts/run_phase5_counterfactuals.py --config
  configs/phase5_case_study_counterfactuals.json`, then `python3
  scripts/run_phase6_replication_fidelity.py --config
  configs/phase6_replication_fidelity_repair.json`. Strict replay: `python3
  scripts/run_paper2022_replication.py --config
  configs/paper2022_strict.json` (expected exit code `2` while evidence is
  blocked). Strict observed preprocessing and independent recalibration use
  `scripts/prepare_paper2022_observed.py` and
  `scripts/run_paper2022_recalibration.py`; both also fail closed until their
  documented evidence gates pass. Mechanism estimation: `python3
  scripts/run_paper2022_estimation.py --config configs/paper2022_estimation.json`
  (over an hour on 10 cores; `--budget smoke` takes about 35 seconds).
  Parameter recovery: `python3 scripts/run_paper2022_recovery.py --config
  configs/paper2022_recovery.json` (about 8 minutes on 10 cores).
  Panel fit: `python3 scripts/run_paper2022_panel_fit.py --config
  configs/paper2022_panel_fit.json`.
- Dashboard check: run `npm run check` from
  `outputs/replication-dashboard/`.

## Important Constraints

- Dependencies: keep the simulator standard-library-only. The user approved an
  optional, exactly pinned `research` group in `pyproject.toml` for NetworkX,
  NumPy, SciPy, scikit-learn, and Matplotlib. Do not install or upgrade it
  without a separate request.
- Data/privacy constraints: use synthetic data first. Do not commit restricted
  raw Twitter-derived cascade data. If using the Ma et al. Twitter rumor dataset,
  document access, license/usage constraints, acquisition date, schema, and
  preprocessing lineage.
- Performance constraints: start with the paper baseline of 1,000 agents and
  small simulation counts; scale only after the smoke workflow is reproducible.
- Reproducibility requirements: record seeds, configs, calibrated
  probabilities, command lines, data paths, code version, output folder, metrics,
  and assumptions for every important run.

## Current Priorities

- Run the canonical 256-design/256-particle proxy searches as recorded
  research jobs; the real-snapshot reduced-budget smoke completed and correctly
  concluded `non_identifiable`, but is not a scientific result.
- Resolve strict ledger blockers from original author artifacts or documented
  author clarification before numerical replay or tuning.
- Obtain lawful follower metadata needed for the paper's case-specific observed
  population proxy and empirical-validation gate.
- Keep `published_parameter_replay`, `independent_recalibration`, appendix
  confirmation, and 50-run robustness outputs separate.
- Generate Tables 4/5/7 and figure-specific JSON data/spec artifacts for
  Figures 2–9 only from one recorded eligible result; do not describe the JSON
  artifacts as rendered publication figures.
- Never promote a legacy Phase 1–6 result into a strict replication claim.
- Keep `paper_best_reading` labelled as a best reading: its evidence file
  records each reading's source, and its selection rule uses only Fig. 2.
  Current result: no reading reproduces the paper's Phi effects (see
  `experiments/paper2022/BEST_READING_RESULTS.md`).
- The 2021 predecessor paper [17] is obtained (DOI 10.36190/2021.63; see
  `experiments/paper2022/ACQUISITION_NOTES.md`). It supports the percentage
  reading of Phi and the per-item reshare rule but has no newsfeed. An
  exploratory deny-on-exposure reading (stage 3) cuts the per-item overshoot
  from 23-62x to 3-5x Fig. 2's level but does not remove it, and still shows
  no popularity amplification.
- Keep `paper_best_reading_estimation` results labelled by stage: E1 and E2
  use only Fig. 2, while E3 and the E4 rows it selects are target-conditioned.
  Current result: Fig. 2 cannot identify the curation details, and
  table-tuned settings still miss the random-feed and Phi_max patterns (see
  `experiments/paper2022/ESTIMATION_RESULTS.md`).
- Judge a mechanism reading by the paper's three chronological panels, not by
  its calibration error. `paper_best_reading_recovery` showed that the error
  barely depends on the probabilities, while the panels reject every current
  reading (see `experiments/paper2022/RECOVERY_RESULTS.md`).
- `paper_best_reading_panel_fit` reproduces all three chronological panels
  with Table 3 fixed: per item, a two-step feed window and a posting
  probability of 0.2 to 0.3, with Bieber's probabilities lifted 1.4 times by
  its spread. At that fit a feed holds about 5 tweets against N_posts of 40,
  so the four feeds show the same tweets and Tables 4, 5 and 7 fail. The
  feed pool (followed accounts or the whole network) is the likeliest
  remaining difference (see `experiments/paper2022/PANEL_FIT_RESULTS.md`).
