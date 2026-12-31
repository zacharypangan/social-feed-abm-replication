"""PILOT (judges nothing): Tables 4/5/7 scorecard for per-view reshares with all four feeds on the
whole network (block A's pool), at two hand-picked settings that the fast per-view pilot put near the
panels' levels. Not the declared test and not a fit: no panel likelihood is computed, spread ratios
are block B's, seed 7901 and 30 runs are pilot-only. Reuses the evaluation script's block B code
path with replaced settings."""
import copy, json, sys
from pathlib import Path
sys.path.insert(0, "scripts")
import evaluate_paper2022_whole_network_feed as ev
from social_feed_abm.paper2022.best_reading import BestReadingConfig

def main():
    base = BestReadingConfig.from_dict(json.loads(Path(ev.BASE_CONFIG).read_text()))
    out = {"label": "PILOT", "git": sys.argv[1], "runs": 30, "seed": 7901, "settings": []}
    for window, q in ((2, 0.25), (None, 0.03)):
        settings = copy.deepcopy(ev.BLOCK_B)
        settings["fixed_overrides"]["feed_pool"] = "whole_network"
        settings["mechanism"].update(reshare_unit="per_view", feed_window=window, post_probability=q)
        ev.BLOCK_B = settings
        result = ev.run_block_b(base, 30, 7901, 4)
        v = result["verdicts"]
        row = {"mechanism": settings["mechanism"], "feed_pool": "whole_network",
               "held_out_verdict": v["held_out"]["verdict"], "scorecard": v["held_out"]["scorecard"],
               "table_error": v["table_error"],
               "phi_avg_change": {s["case"]: {f: ev._phi_avg_change(s, f) for f in ("popularity", "random", "belief")}
                                  for s in result["summaries"]},
               "summaries": result["summaries"]}
        out["settings"].append(row)
        print(json.dumps({k: row[k] for k in ("mechanism", "held_out_verdict", "table_error", "phi_avg_change")}), flush=True)
    Path(sys.argv[2]).write_text(json.dumps(out, indent=1, default=str) + "\n")

if __name__ == "__main__":
    main()
