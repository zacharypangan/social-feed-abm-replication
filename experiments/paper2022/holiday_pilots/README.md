# Holiday pilots (PILOT, not the declared test)

Small timing pilots for the whole-network feed test
(`../WHOLE_NETWORK_FEED_DECLARATION.md`). They judge nothing. They use
pilot-only seeds, a few runs per setting, and were run on commit `c09785c`
in a 4-core sandbox. Run from the repository root:

```bash
python3 experiments/paper2022/holiday_pilots/pilot_timing.py c09785c PILOT_timing.json
python3 experiments/paper2022/holiday_pilots/pilot_worst.py c09785c PILOT_worst_case.json
```

The first argument is only written into the output as a label.

`PILOT_20261221_block_b.json` (commit `441c0d4`, 4-core sandbox, about 3.5
CPU-minutes) is block B with 60 runs per case and feed and the pilot-only
seed 7701, so it previews none of the declared block B runs:

```bash
python3 scripts/evaluate_paper2022_whole_network_feed.py --block-b --block-b-runs 60 --block-b-seed 7701 --workers 4 --output-root experiments/paper2022/holiday_pilots
```

The script names its output `PILOT_evaluation_<UTC time>.json`; the file was
renamed afterwards.

Per-view pilots (2026-12-23, 4-core sandbox, scripts run from the working
tree on top of commit `a5fdbc2`, which is the `git` label in both files):

```bash
python3 experiments/paper2022/holiday_pilots/pilot_per_view.py a5fdbc2 PILOT_per_view.json
python3 experiments/paper2022/holiday_pilots/pilot_per_view_tables.py a5fdbc2 PILOT_per_view_tables.json
```

`PILOT_20261223_per_view.json` (about 20 CPU-seconds): fast chronological
spread under per-view reshares, followed and whole-network pools, windows 1,
2 and latest, posting 0.03, 0.25 and 1, Tupac and Bieber, 40 runs each, seeds
7801/7802. `PILOT_20261223_per_view_tables.json` (about 19 CPU-minutes): the
Tables 4/5/7 scorecard with all four feeds on the whole network, per view, at
two hand-picked settings (window 2 with posting 0.25; latest post with
posting 0.03), block B's spread ratios, 30 runs, seed 7901. Neither is a fit:
no panel likelihood is computed, and the settings were chosen by eye from the
first pilot.
