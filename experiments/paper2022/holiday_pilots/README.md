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
