"""PILOT (timing only): worst-case mechanism under whole-network feeds."""
import json, sys, time
from dataclasses import replace
from pathlib import Path
sys.path.insert(0, "src")
from social_feed_abm.paper2022.best_reading import BestReadingConfig, run_case
from social_feed_abm.paper2022 import chronological
base = BestReadingConfig.from_dict(json.loads(Path("configs/paper2022_best_reading.json").read_text()))
cases = {c.case_name: c for c in base.cases}
out = {"label": "PILOT", "git": sys.argv[1], "rows": []}
for name, n_agents in (("false_tupac_hiding", 1000), ("false_helric_fredou", 2000)):
    settings = replace(base.simulation, n_agents=n_agents, n_sims=1)
    for window, q in ((None, 1.0), (8, 0.5)):
        r = base.readings.with_overrides(dict(network="directed_follow", feed_pool="whole_network", reshare_unit="per_item",
                                              feed_window=window, post_probability=q, probability_sd_ratio=0.5))
        t = time.time(); runs = chronological.chronological_runs((cases[name], settings, r, 801, 802, 0, 5)); fast = (time.time() - t) / 5
        t = time.time(); run_case(cases[name], settings, r, 803); full = (time.time() - t) / 4
        row = {"case": name, "n_agents": n_agents, "window": window, "q": q, "fast_s_per_run": fast, "full_s_per_feed_run": full,
               "fast_mean_phi": sum(sum(x) / len(x) for x in runs) / len(runs)}
        out["rows"].append(row); print(row, flush=True)
Path(sys.argv[2]).write_text(json.dumps(out, indent=1))
