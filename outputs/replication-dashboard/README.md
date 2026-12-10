# Replication Dashboard

Static dashboard for tracking strict Paper-2022 eligibility, blockers,
provenance, and the preserved exploratory scaffold.

Production: https://replication-dashboard.vercel.app

## Deploying

Pushes to `main` deploy this folder to production through Vercel's GitHub
integration, and the repository-root `vercel.json` points Vercel at it. Pushes
to other branches get preview deployments, which need a Vercel login to view.
A manual `vercel deploy --prod` from this folder still works, but the next
push to `main` replaces it.

## Commands

```bash
npm run check
npm run dev
```

Docker:

```bash
docker build -t social-feed-abm-dashboard .
docker run --rm -p 4173:4173 social-feed-abm-dashboard
```

The dashboard uses sanitized summary data in `data/replication-data.json`; it
does not include raw ACL2017 or FakeNewsNet files.

The `paper2022_best_reading` block comes from one finished best-reading run.
To refresh it after a new run, from the repository root:

```bash
python3 scripts/export_paper2022_best_reading_dashboard.py --run-dir outputs/paper2022_best_reading/<run directory>
```

The script replaces only that block, three provenance entries and the
`project.updated` date. It refuses a run whose evidence file has changed since
the run, and a run labelled as a literal or author-confirmed replication.

## Current Views

- Concepts tab explaining the paper's SNA, diffusion, ABM, feed-curation,
  belief-purity, and calibration logic with animated visual summaries.
- Research Proposal tab explaining the exposure-aware semantic network
  simulation proposal, including framework layers, RQs, work packages,
  prototype scope, and contribution map.
- Strict paper-literal gates and unresolved evidence blockers.
- Gate-specific passing criteria: direction may advance at
  `direction_pass`/`magnitude_compatible`, magnitude requires
  `magnitude_compatible`, and empirical validation requires
  `empirical_validation_pass`.
- Best-reading profile, labelled as not a replication:
  - the Fig. 2 test, comparing each reading's chronological `Phi` with the
    paper's run, as a line chart with a hover readout and a value table;
  - a log-scale ratio plot and a table covering every stage-1 reading and
    the exploratory stage-3 block;
  - simulated vs paper feed effects for both 50-run checks;
  - the run's provenance.
- Legacy Phase 1–6 cards labelled exploratory/not replicated.
- Observed-vs-calibrated `Phi` curves.
- Legacy-vs-paper curation intervention bars for Tables 4, 5, and 7.
- Hub-focused synthetic agent-network snapshots with degree strips.
- Observed ACL2017 propagation cascade snapshots.
- Legacy Phase 6 outcome diagnostics and separate configured-input provenance.

Dashboard completion is derived from the strict gates in
`data/replication-data.json`. Legacy stage completion is never used as a proxy
for replication success.
