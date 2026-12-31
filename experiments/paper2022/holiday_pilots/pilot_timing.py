"""PILOT (timing only): fast chronological runs and full-simulator runs at full scale.
Not the declared test. Seeds are pilot-only and differ from the declared ones."""
import json, sys, time, random
from dataclasses import replace
from pathlib import Path
sys.path.insert(0, "src")
from social_feed_abm.paper2022.best_reading import BestReadingConfig, run_case
from social_feed_abm.paper2022 import chronological
raw = json.loads(Path("configs/paper2022_best_reading.json").read_text())
base = BestReadingConfig.from_dict(raw)
cases = {c.case_name: c for c in base.cases}
out = {"label": "PILOT", "git": sys.argv[1], "fast": [], "full": []}
for pool in ("followed", "whole_network"):
    for q in (0.25, 0.03):
        for name, ratio in (("false_tupac_hiding", 0.0), ("nonrumor_justin_bieber_loving_himself", 2.0)):
            readings = base.readings.with_overrides(dict(network="directed_follow", feed_pool=pool, reshare_unit="per_item",
                                                         feed_window=2, post_probability=q, probability_sd_ratio=ratio))
            t = time.time()
            runs = chronological.chronological_runs((cases[name], base.simulation, readings, 777, 778, 0, 20))
            dt = time.time() - t
            out["fast"].append({"pool": pool, "q": q, "case": name, "ratio": ratio, "runs": 20, "seconds_per_run": dt / 20,
                                "mean_phi": sum(sum(r) / len(r) for r in runs) / len(runs)})
            print(out["fast"][-1], flush=True)
for pool in ("followed", "whole_network"):
    name = "false_tupac_hiding"
    readings = base.readings.with_overrides(dict(network="directed_follow", feed_pool=pool, reshare_unit="per_item",
                                                 feed_window=2, post_probability=0.25, probability_sd_ratio=0.0))
    settings = replace(base.simulation, n_sims=1)
    t = time.time()
    run_case(cases[name], settings, readings, 779)
    dt = time.time() - t
    out["full"].append({"pool": pool, "case": name, "runs_x_feeds": 4, "seconds_per_feed_run": dt / 4})
    print(out["full"][-1], flush=True)
Path(sys.argv[2]).write_text(json.dumps(out, indent=1))
