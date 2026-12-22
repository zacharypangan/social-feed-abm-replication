"""PILOT (spread only): chronological spread under per-view reshares, followed vs whole-network feeds.
Not the declared test. Pilot-only seeds (7801, 7802), 40 runs per setting, spread ratio 0 (Tupac)
and 2 (Bieber), Tupac and Bieber at 1,000 agents only. It judges nothing."""
import json, sys, time
from pathlib import Path
sys.path.insert(0, "src")
from social_feed_abm.paper2022.best_reading import BestReadingConfig
from social_feed_abm.paper2022 import chronological
base = BestReadingConfig.from_dict(json.loads(Path("configs/paper2022_best_reading.json").read_text()))
cases = {c.case_name: c for c in base.cases}
out = {"label": "PILOT", "git": sys.argv[1], "runs_per_setting": 40, "rows": []}
for pool in ("followed", "whole_network"):
    for window in (1, 2, None):
        for q in (0.03, 0.25, 1.0):
            for name, ratio in (("false_tupac_hiding", 0.0), ("nonrumor_justin_bieber_loving_himself", 2.0)):
                r = base.readings.with_overrides(dict(network="directed_follow", feed_pool=pool, reshare_unit="per_view",
                                                      feed_window=window, post_probability=q, probability_sd_ratio=ratio))
                t = time.time()
                runs = chronological.chronological_runs((cases[name], base.simulation, r, 7801, 7802, 0, 40))
                row = {"pool": pool, "window": window, "q": q, "case": name, "ratio": ratio,
                       "seconds_per_run": round((time.time() - t) / 40, 3),
                       "mean_phi": sum(sum(x) / len(x) for x in runs) / len(runs),
                       "max_phi": max(max(x) for x in runs)}
                out["rows"].append(row); print(row, flush=True)
Path(sys.argv[2]).write_text(json.dumps(out, indent=1) + "\n")
