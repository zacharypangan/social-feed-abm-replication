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
