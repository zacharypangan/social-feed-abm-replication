# Task Log

Use this file for durable continuity across coding-agent sessions. Keep entries short.

## Active Context

- Current objective: execute and audit the isolated `paper2022` strict and
  proxy workflows while keeping Phases 1–6 exploratory/not replicated.
- Current branch/status: `main`; strict realignment is implemented and remains
  uncommitted.
- Important open question: strict model-defining values and historical
  follower metadata remain unavailable; proxy scenarios cannot resolve them.
- Best-reading profile (2026-12-10): `paper_best_reading` runs end to end
  beside the blocked strict path. No mechanism reading reproduces the
  paper's Phi effects (see `experiments/paper2022/BEST_READING_RESULTS.md`);
  226 tests pass. The predecessor paper [17] is obtained and recorded in the
  evidence file; it changes no result. The exploratory deny-on-exposure block
  (stage 3) also fails the Fig. 2 test.
- Mechanism estimation (2026-12-11): `paper_best_reading_estimation` fits
  five unreported details. A Fig. 2-only fit predicts Tables 4/5/7 no better
  than no curation effect. Table-tuned settings (target-conditioned) cut the
  Tables 4/5 error from 0.79 to 0.60-0.63, but fail held-out Table 7, amplify
  under random feeds and leave Phi_max flat (see
  `experiments/paper2022/ESTIMATION_RESULTS.md`).
- Parameter recovery (2026-12-14): `paper_best_reading_recovery` recalibrates
  four fixed readings over the authors' own Sobol design. The target barely
  constrains the probabilities, and no reading reproduces the paper's
  chronological panels: believers in the model tweet the story too often. An
  exploratory lead (per item, two-step feed, posting probability 0.2) matches
  Tupac and Helric but not Bieber (see
  `experiments/paper2022/RECOVERY_RESULTS.md`).
- Panel fit (2026-12-16): `paper_best_reading_panel_fit` fits the unreported
  rules to all three chronological panels with Table 3 fixed. Per item, a
  two-step window and posting probability 0.25 reproduce them (fit test
  p = 0.81, 0.46, 0.82; 0.2 and 0.3 fit as well), with Bieber's spread
  lifting its probabilities 1.4 times. The held-out Tables 4, 5 and 7 fail:
  feeds hold about 5 tweets against N_posts of 40, so every feed shows the
  same tweets (see `experiments/paper2022/PANEL_FIT_RESULTS.md`).
- Earlier validation: 193 full tests passed after final proxy integration;
  complete ACL2017/FakeNewsNet preparation passed all snapshot locks. A
  real-data two-case reduced-budget LHS/SMC smoke completed as
  `non_identifiable`; target-conditioned and temporal-forecast evaluators also
  executed on the real snapshot. These are execution checks, not numerical
  replication results.

## Decisions

| Date | Decision | Reason |
| --- | --- | --- |
| 2026-12-10 | Add a separate `paper_best_reading` profile instead of relaxing `paper_literal`. | Gives an end-to-end, documented comparison with Tables 4/5/7 without changing the strict ledger or its fail-closed gate. |
| 2026-12-10 | Select mechanism readings only by the paper's published chronological run (Fig. 2); hold Tables 4/5/7 out. | Avoids tuning readings to the outcomes being compared. |
| 2026-12-11 | Estimate unreported mechanism details in a separate `paper_best_reading_estimation` profile: E1 fits Fig. 2 only, E2 predicts the tables, E3 is a labelled target-conditioned search on Tables 4/5 with Table 7 held out, E4 re-runs finalists on fresh seeds. | Keeps the Fig. 2-only rule for replication claims while measuring what the tables would require. |
| 2026-12-11 | Record the estimation declaration in `ESTIMATION_RESULTS.md`, not `best_reading_evidence.json`. | The best-reading run records that file's checksum and the dashboard export checks it. |
| 2026-12-16 | Fit the unreported rules to all three chronological panels in a separate `paper_best_reading_panel_fit` profile, with the "fits as well" threshold set by drawing five-run panels from the best fit, and keep post-hoc checks in their own script and record. | The panels, not the calibration error, separate the readings; post-hoc checks must not blur the declared verdicts. |
| 2026-06-05 | Use `Social Feed ABM Replication` as the project identity. | Matches the repository name and public GitHub framing. |
| 2026-06-05 | Start with a synthetic ABM replication before original cascade validation. | Avoids blocking on restricted data access and creates a reproducible MVP. |
| 2026-06-05 | Do not commit restricted raw Twitter-derived cascade data. | Protects data rights, privacy, and reproducibility expectations. |
| 2026-06-05 | Expected stack is Python ABM with NetworkX, NumPy/Pandas, SciPy or scikit-learn later, and Matplotlib/Seaborn. | Aligns with the replication plan while deferring dependency installation. |
| 2026-06-05 | Treat the paper's five related-work questions as replication design criteria. | They define required model capabilities, while the repo RQs remain outcome-oriented. |
| 2026-06-05 | Phase 1 uses ACL2017 Twitter15 cases and minimal dependencies. | The local dataset contains the paper's named cases, and the current environment lacks pandas, NetworkX, PyYAML, and matplotlib. |
| 2026-06-05 | Phase 2 reconstructs observed cascades with hourly bins and source events excluded from `Phi`. | Creates validation targets while preserving source events for lineage. |
| 2026-06-08 | Phase 3 keeps the network synthetic but records richer simulated mechanism traces. | This improves paper-facing model fidelity before adding calibration search or dependencies. |
| 2026-06-08 | Phase 4 uses a small deterministic grid around paper probabilities. | Keeps chronological calibration executable without adding SciPy/sklearn yet. |
| 2026-06-08 | Phase 5 remains case-study based rather than full-dataset based. | The paper calibrates/validates case-study ABMs; full-dataset average propagation is future robustness work. |
| 2026-06-08 | Phase 6 separates synthetic agent-network snapshots from observed cascade snapshots. | ACL2017 propagation trees are not follower-network edges and should not be visualized as the ABM social network. |
| 2026-06-08 | Keep unknown paper table targets blocked rather than guessed. | Target-verdict tracking should be auditable and avoid fabricated replication precision. |
| 2026-06-08 | Track curation interventions as actual-vs-paper paired effects. | The paper's central claim is about intervention effects of feed objectives relative to chronological curation. |
| 2026-07-23 | Reclassify Phases 1–6 as exploratory/not replicated. | The implementation differs from the paper state machine and 24 of 27 intervention outcomes diverge. |
| 2026-07-23 | Add an isolated `paper2022` path and keep legacy APIs unchanged. | Strict fidelity needs a clean state/event model without breaking traceable legacy replay. |
| 2026-07-23 | Make `paper_literal` fail closed on assumed or unresolved model-defining evidence. | The article omits parameters required for exact numerical replication; silent defaults would create false precision. |
| 2026-07-23 | Use case population `(1000 / 100) × mean real followers` for strict observed `Phi`. | This follows the paper's scaling; local tree-only data cannot supply mean follower counts. |
| 2026-07-23 | Declare a pinned optional `research` dependency group while keeping simulation dependency-light. | The user approved research/calibration tooling without making it mandatory for strict inspection or tests. |
| 2026-07-29 | Keep the five-run paper result separate from the optional 50-run robustness result. | A robustness analysis must not replace or mutate the paper-style result. |
| 2026-07-29 | Fit Tupac and Bieber independently in recalibration utilities. | The paper tunes its two main cases separately; shared optimizer state or a shared parameter vector would be a fidelity error. |
| 2026-07-29 | Leave Appendix Figure 7 blocked. | The article reports the repeat/count grid but does not identify the MSE reference curve or publish sensitivity seeds. |
| 2026-07-29 | Require gate-specific dashboard passing statuses. | A weaker mechanism or direction result must not satisfy magnitude or empirical-validation eligibility. |
| 2026-07-29 | Keep published probability SD provenance unresolved during independent recalibration. | Candidate SDs are fit parameters, not evidence that the paper's omitted SDs have been recovered; published replay and appendix confirmation remain blocked. |
| 2026-07-29 | Require sourced case follower means throughout strict preprocessing and validation. | An unattributed positive number must not produce a ready observed artifact or empirical-validation claim. |
| 2026-07-30 | Keep repository-only and paper-target-conditioned proxy evidence isolated from strict claims. | Local cascades can identify compatibility regions and exposure scenarios, but cannot reconstruct historical followers or omitted author mechanisms. |
| 2026-07-30 | Use in-memory distinct participants for the effective exposure denominator. | Event counts overstate participants when users post more than once; aggregate counts remain privacy-safe. |

## Recent Tasks

| Date | Task | Files touched | Validation | Notes |
| --- | --- | --- | --- | --- |
| 2026-06-05 | Added missing template continuity files. | `.agent/`, `.env.example`, `.gitignore` | `python3 scripts/check_repo.py` passed. | User copied these from the template repository. |
| 2026-06-05 | Planned preliminary documentation curation. | AGENTS and `.agent` docs | Planning only. | No code implementation requested for preliminaries. |
| 2026-06-05 | Rewrote public project overview and added data documentation. | `README.md`, `data/README.md` | `python3 scripts/check_repo.py` passed. | Documentation-only; no ABM code or dependencies added. |
| 2026-06-05 | Added paper-derived replication design criteria to docs. | `README.md`, `.agent/PROJECT_BRIEF.md`, `.agent/RESEARCH_PROJECT_GUIDE.md`, `.agent/TASK_LOG.md` | `python3 scripts/check_repo.py` passed. | Contextualizes the original paper's five questions for replication. |
| 2026-06-05 | Implemented Phase 1 data-assisted MVP scaffold. | `src/social_feed_abm/`, scripts, `configs/phase1_acl2017_cases.json`, tests, docs | `python3 scripts/check_repo.py`; `python3 -m unittest discover`; Phase 1 prep and run scripts passed. | Uses ACL2017 summaries and synthetic counterfactual feed runs; no new dependencies. |
| 2026-06-05 | Implemented Phase 2 observed cascade reconstruction. | `src/social_feed_abm/observed.py`, `scripts/prepare_observed_cascades.py`, `configs/phase2_observed_cascades.json`, tests, docs | `python3 scripts/check_repo.py`; `python3 -m unittest discover`; Phase 2 observed-cascade script passed. | Produces event tables, padded `Phi` series, combined summary, and manifest. |
| 2026-06-08 | Implemented Phase 3 model-fidelity upgrade. | `src/social_feed_abm/simulation.py`, `src/social_feed_abm/feed_algorithms.py`, `scripts/run_phase3_model_fidelity.py`, `configs/phase3_model_fidelity.json`, tests, docs, dashboard data | `python3 scripts/check_repo.py`; `python3 -m unittest discover`; Phase 3 model-fidelity script passed. | Adds event/state traces, scalar belief updates, source-post lineage, and popularity feedback. |
| 2026-06-08 | Implemented Phase 4 chronological calibration/validation. | `src/social_feed_abm/calibration.py`, `scripts/run_phase4_calibration.py`, `configs/phase4_calibration_validation.json`, tests, docs, dashboard data | `python3 scripts/check_repo.py`; `python3 -m unittest discover`; Phase 4 calibration script passed. | Writes candidate scores and best RMSE/NRMSE fits for the three selected cases. |
| 2026-06-08 | Implemented Phase 5 case-study counterfactuals and result visualizations. | `src/social_feed_abm/counterfactual.py`, `src/social_feed_abm/fakenewsnet.py`, `scripts/run_phase5_counterfactuals.py`, `configs/phase5_case_study_counterfactuals.json`, tests, docs, dashboard files | `python3 scripts/check_repo.py`; `python3 -m unittest discover`; Phase 5 script passed. | Produces paper-style relative-change rows, FakeNewsNet parameter audit, and dashboard charts. |
| 2026-06-08 | Implemented Phase 6 replication-fidelity repair and provenance visuals. | `src/social_feed_abm/simulation.py`, `src/social_feed_abm/observed.py`, `src/social_feed_abm/counterfactual.py`, `scripts/run_phase6_replication_fidelity.py`, `configs/phase6_replication_fidelity_repair.json`, tests, docs, dashboard files | `python3 scripts/check_repo.py`; `python3 -m unittest discover`; Phase 2 prep; Phase 6 script; dashboard data check; browser render verification passed. | Adds BA network repair, Bayesian-style belief updates, sampled `Nposts`, background posts, verified influence, target verdicts, and network/cascade SVG data. |
| 2026-06-08 | Added curation intervention and hub-network dashboard views. | `configs/phase6_replication_fidelity_repair.json`, `outputs/replication-dashboard/` | Phase 6 script; `python3 scripts/check_repo.py`; `python3 -m unittest discover`; `npm run check`; browser render verification passed. | Exact Table 4, 5, and 7 targets drive paired legacy-vs-paper intervention bars; network view emphasizes hubs, rings, and degree distribution. |
| 2026-06-25 | Added concepts tab to the replication dashboard. | `outputs/replication-dashboard/` | `npm run check`; `node --check assets/app.js`; browser tab-switch smoke test; 390px overflow check passed. | Explains SNA, information diffusion, ABM, feed curation, belief purity, calibration, and how the paper's questions map to the replication workflow. |
| 2026-06-25 | Added animated concept-card visualizations. | `outputs/replication-dashboard/` | `npm run check`; `node --check assets/app.js`; `python3 scripts/check_repo.py`; browser animation smoke test; 390px overflow check passed. | Each core concept card now has a dependency-free animated SVG teaching aid with reduced-motion fallbacks. |
| 2026-06-25 | Added research proposal dashboard tab. | `outputs/replication-dashboard/` | `npm run check`; `node --check assets/app.js`; `python3 scripts/check_repo.py`; browser tab smoke test; 390px overflow check passed. | New tab explains the exposure-aware semantic network simulation proposal with framework layers, RQs, work packages, prototype scope, and contribution map. |
| 2026-06-25 | Deployed replication dashboard to Vercel production. | `outputs/replication-dashboard/README.md`, `outputs/replication-dashboard/.gitignore` | `npm run check`; Vercel production deploy; live `curl` returned 200. | Production alias: `https://replication-dashboard.vercel.app`; Vercel project: `replication-dashboard`. |
| 2026-07-29 | Implemented strict Paper-2022 realignment. | `src/social_feed_abm/paper2022/`, strict configs/ledger/scripts/tests, docs, dashboard, legacy labels | 128 tests; repo/dashboard/JSON/compile/diff checks; replay, recalibration, and observed CLI smoke tests passed. | Canonical `paper_literal` remains evidence-blocked by design; no numerical replication claim is made. |
| 2026-07-29 | Recorded manuscript acquisition and public artifact search. | `experiments/paper2022/ACQUISITION_NOTES.md`, fidelity ledger | Retrieved-byte SHA-256 and length verified. | No public author code or supplemental parameter artifact was found; absence is not proof none exists. |
| 2026-07-30 | Implemented proxy-compatible parameter estimation. | `paper2022/proxy/`, proxy config/scripts/tests/docs | Full tests, restricted-snapshot preparation, repository-only estimator smoke, target-conditioned evaluator smoke, temporal forecast smoke. | Proxy outputs are immutable, privacy-safe, uncertainty-aware, and always strict-ineligible. |
| 2026-12-10 | Built and ran the `paper_best_reading` profile. | `paper2022/best_reading.py`, `configs/paper2022_best_reading.json`, `experiments/paper2022/best_reading_evidence.json`, `scripts/run_paper2022_best_reading.py`, tests, docs | 218 tests; `check_repo.py`; full run (8 grid readings, 8 robustness variants, 50-run check). | Figure-derived Phi scale, seeds and observed counts; Fig. 1-faithful per-item readings overshoot Fig. 2 by 23-62x, while Fig. 2-consistent per-view readings contradict Fig. 1; no reading reproduces the Tables 4/5/7 Phi effects; belief-feed purity gains replicate in direction. |
| 2026-12-10 | Obtained and read the predecessor paper [17] (DOI 10.36190/2021.63). | `experiments/paper2022/best_reading_evidence.json`, `ACQUISITION_NOTES.md`, `BEST_READING_RESULTS.md`, `.agent/` | Full tests; `check_repo.py`; evidence JSON parses. | [17] uses percentages of the population, which supports the Phi scale and seed counts already used; its per-exposure contagion matches per-item; it has no newsfeed; its deny pathway has no counterpart in the best reading. No run changed. |
| 2026-12-10 | Declared and ran the exploratory `deny_on_exposure` block (stage 3). | `paper2022/best_reading.py` (`exposure_rule`, `_view_feed`, denier series), `scripts/run_paper2022_best_reading.py` (stage 3), config, evidence, tests, docs | 225 tests; `check_repo.py`; stored runs recomputed bit-identically; full run with stages 1-2 identical to the earlier run. | Deny on unshared story views bounds per-item spread (3.2-4.7x Fig. 2, against 23-62x) but no reading meets the Fig. 2 band; the pick shows no popularity amplification. Stage-1 selection unchanged. |
| 2026-12-10 | Added the best-reading profile to the dashboard and fixed the stage-1 record. | `scripts/export_paper2022_best_reading_dashboard.py`, `outputs/replication-dashboard/` (data, app, styles, check, README), `scripts/run_paper2022_best_reading.py`, tests, docs | 226 tests; `npm run check`; `check_repo.py`; browser check at phone, laptop and wide widths; re-run byte-identical except the stage-1 candidate list. | Stage-3 readings no longer leak into `comparison.json`/`comparison.md` stage 1; final run `20261210T041849568064Z_6771fd0617a5`. |
| 2026-12-11 | Built and ran mechanism estimation (`paper_best_reading_estimation`). | `paper2022/best_reading.py` (five new reading options), `paper2022/estimation.py`, `scripts/run_paper2022_estimation.py`, `configs/paper2022_estimation.json`, `tests/test_paper2022_estimation.py`, README, REPRODUCIBILITY, `experiments/paper2022/ESTIMATION_RESULTS.md` | 253 tests; `check_repo.py`; recorded best-reading runs reproduce bit for bit; results independent of worker count; full run `20261210T174042612849Z_507ceff9af1b`. | Fig. 2 cannot identify the curation details; table-tuned settings put popularity first but also amplify under random feeds and never reproduce the Phi_max rise. Nothing committed. |
| 2026-12-14 | Built and ran parameter recovery (`paper_best_reading_recovery`). | `paper2022/recovery.py`, `paper2022/chronological.py` (fast chronological runs), `paper2022/best_reading.py` (probability-spread options), `scripts/run_paper2022_recovery.py`, `configs/paper2022_recovery.json`, `experiments/paper2022/calibration_evidence.json`, `tests/test_paper2022_recovery.py`, README, REPRODUCIBILITY, `experiments/paper2022/RECOVERY_RESULTS.md` | 283 tests; `check_repo.py`; results identical for 1, 3 and 7 workers; fast simulator matches the full one; full run `20261214T054620458454Z_36cce55968de`. | Table 3 is a Sobol point on round ranges. Per view fits it but 38-81% of the search space fits as well; per item and deny on exposure are rejected; the paper's panels reject all four readings. Nothing committed. |
| 2026-12-16 | Built and ran the panel fit (`paper_best_reading_panel_fit`). | `paper2022/panel_fit.py`, `paper2022/chronological.py` (posting probabilities below 1), `scripts/run_paper2022_panel_fit.py`, `scripts/posthoc_paper2022_panel_fit.py`, `configs/paper2022_panel_fit.json`, `tests/test_paper2022_panel_fit.py`, `tests/test_paper2022_recovery.py`, README, REPRODUCIBILITY, `experiments/paper2022/PANEL_FIT_RESULTS.md` | Full tests; `check_repo.py`; results identical for 1, 3 and 7 workers; six planted posting-rule slips caught; full run `20261215T184746343707Z_200936f7fd92`; post-hoc run reproduces its F3 numbers exactly. | Panels reproduced (per item, two-step window, posting 0.2-0.3); Tables 4, 5 and 7 fail because feeds hold about 5 tweets against N_posts of 40. P1 and P2 held, P3 and P4 did not. Nothing committed. |
| 2026-12-19 | Holiday run 1: declared the whole-network feed test, added `feed_pool`, ran timing pilots. | `experiments/paper2022/WHOLE_NETWORK_FEED_DECLARATION.md`, `HOLIDAY_LOG.md`, `holiday_pilots/`, `paper2022/best_reading.py`, `paper2022/chronological.py`, `scripts/posthoc_paper2022_panel_fit.py`, `configs/paper2022_whole_network_feed.json`, `tests/test_paper2022_whole_network_feed.py` | `check_repo.py`; full tests (2 pre-existing, environment-dependent failures); default runs identical to the earlier code. | PILOT only: whole-network per-item feeds spread about 20 to 210 times the panels' level. The declared run is pending, on branch `claude/holiday-whole-network-feed`. |

## Follow-Ups

- Test whole-network feeds at the panel fit, declared before running. If all
  four feeds draw on the whole network, fit it to the panels and hold out
  Tables 4, 5 and 7. If only popularity and random feeds do, the panels
  cannot test it and the run is target-conditioned. At the fit, followed
  accounts supply about 5 tweets per view; the whole network would supply 44
  to 100 (`PANEL_FIT_RESULTS.md`).
- Add to the author questions: the posting probability of Section 3.1, the
  feed's time window, the calibrated standard deviations and search ranges
  (the panel fit needs Bieber's spread to lift its probabilities 1.4 times),
  Bieber's P_reject in Table 3, Helric's agent or follower count, and the
  axis of Fig. A.1.
- Ask the authors how agents enter the deny state, and about the posting
  rule, feed visibility and network construction; the deny-on-exposure
  reading alone does not reconcile Fig. 1 with Fig. 2.
- Treat any further best-reading mechanism search (for example feeds limited
  to the current step, or believers sharing the story once) as exploratory,
  declared before running, and never selected with Tables 4/5/7.
- Ask the authors whether popularity and random feeds draw from followed
  accounts or the whole network, how retweet counts enter the popularity
  score, and whether believers tweet the story once. A whole-network feed
  option is the untested reading that could give the Table 4/5/7 pattern;
  Fig. 2 cannot test it, so any run of it is target-conditioned.

- Request original code/artifacts or author clarification for every unresolved
  fidelity-ledger item.
- Acquire follower metadata with documented redistribution/privacy rights.
- Run the five-run paper replay only after it becomes evidence-eligible.
- Supply eligible case objectives to the implemented independent recalibration
  utility only after strict mechanism and observed-data eligibility.
- Run the implemented separate 50-run robustness path only after the
  five-run paper result is eligible.
