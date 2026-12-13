"""Week-12 validation runs (R1, R2, R3 false locks, R5, R12) + sensitivity.
Writes results/validation_summary.json and results/traces.npz.
Usage: python3 run_validation.py"""
import json
import os
from multiprocessing import Pool

import numpy as np

import bench
from model import PROFILES, SCENARIOS

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "results")
os.makedirs(OUT, exist_ok=True)

SETS = {
    #  name: (controller, cfg, kwargs, reps)
    "final":        ("c1", bench.FINAL_CFG, {}, [0]),
    "schedule":     ("schedule", bench.FINAL_CFG, {}, [0]),
    "a2_sensing":   ("c1", bench.A2_CFG, {}, [0, 1, 2, 3, 4]),
    "final_reps":   ("c1", bench.FINAL_CFG, {}, [1, 2, 3, 4]),
    "flow_x0.5":    ("c1", bench.FINAL_CFG, {"flow_mult": 0.5}, [0]),
    "flow_x1.5":    ("c1", bench.FINAL_CFG, {"flow_mult": 1.5}, [0]),
    "loss_x0.5":    ("c1", bench.FINAL_CFG, {"loss_mult": 0.5}, [0]),
    "loss_x1.5":    ("c1", bench.FINAL_CFG, {"loss_mult": 1.5}, [0]),
    "calib_5":      ("c1", bench.FINAL_CFG, {"calib_max": 5.0}, [0]),
    "wc_plus3_guard0":  ("c1", dict(bench.FINAL_CFG, guard=0.0), {"calib_fixed": 3.0}, [0]),
    "wc_plus3_guard3":  ("c1", bench.FINAL_CFG, {"calib_fixed": 3.0}, [0]),
    "wc_plus5_guard3":  ("c1", bench.FINAL_CFG, {"calib_fixed": 5.0}, [0]),
    "wc_minus5_flow1.5": ("c1", bench.FINAL_CFG, {"calib_fixed": -5.0, "flow_mult": 1.5}, [0]),
    "sched_loss_x0.5": ("schedule", bench.FINAL_CFG, {"loss_mult": 0.5}, [0]),
    "sched_loss_x1.5": ("schedule", bench.FINAL_CFG, {"loss_mult": 1.5}, [0]),
}


def job(args):
    set_name, ctrl, cfg, kw, rep, p, s = args
    seed = bench.run_seed(p, s, rep)
    r = bench.run(p, s, seed=seed, controller=ctrl, cfg=cfg, **kw)
    keep = {k: v for k, v in r.items() if k not in ("log_t", "log_w", "log_wm", "doses")}
    keep["locks"] = [(float(t), int(c)) for t, c in r["locks"]]
    keep = {k: (float(v) if isinstance(v, (np.floating, np.integer)) else v) for k, v in keep.items()}
    keep["set"] = set_name
    keep["rep"] = rep
    # max pumped in any 14-day window = whole run here; per-day maximum for the cap
    per_day = np.zeros(15)
    for t, _, ml in r["doses"]:
        per_day[int(t // 86400)] += ml
    keep["max_day_ml"] = float(per_day.max())
    trace = None
    if set_name in ("final", "schedule") or (set_name == "a2_sensing" and r["locks"]):
        trace = (r["log_t"], r["log_w"])
    return keep, trace


def main():
    jobs = []
    for name, (ctrl, cfg, kw, reps) in SETS.items():
        for rep in reps:
            for p in PROFILES:
                for s in SCENARIOS:
                    jobs.append((name, ctrl, cfg, kw, rep, p, s))
    print(len(jobs), "runs")
    with Pool(2) as pool:
        res = pool.map(job, jobs, chunksize=1)
    summary = [r for r, _ in res]
    traces = {}
    for (r, tr) in res:
        if tr is not None:
            key = f"{r['set']}|{r['rep']}|{r['profile']}|{r['scenario']}"
            traces[key + "|t"] = tr[0]
            traces[key + "|w"] = tr[1]
    with open(os.path.join(OUT, "validation_summary.json"), "w") as f:
        json.dump(summary, f, indent=1)
    np.savez_compressed(os.path.join(OUT, "traces.npz"), **traces)
    print("saved", len(summary), "runs")


if __name__ == "__main__":
    main()
