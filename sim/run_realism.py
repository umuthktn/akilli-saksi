"""Harsher, more realistic conditions for the final design (answers "is 100 % too perfect?").
Probe drift 0.5 W points/day (random sign), soaking 20 min instead of 8 min,
water loss +25 % and day-to-day variation +/-30 % instead of +/-15 %.
Writes results/realism.json."""
import json
import os
from multiprocessing import Pool

import bench
from model import PROFILES, SCENARIOS

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "results")
KW = dict(drift_per_day=0.5, tau_min=20.0, loss_mult=1.25, day_var=0.30)


def job(ps):
    p, s = ps
    r = bench.run(p, s, seed=bench.run_seed(p, s, 7), **KW)
    lo = PROFILES[p]["lower"]
    return dict(profile=p, scenario=s, in_band=100 * r["in_band"], below=100 * r["below_frac"],
                above_h=r["longest_above_h"], w_min=r["w_min"], w_min_below_lower=r["w_min"] - lo,
                w_max=r["w_max"], ml=r["delivered_ml"], drained=r["drained_ml"], wasted=r["wasted_ml"],
                locks=[(float(t), int(c)) for t, c in r["locks"]], doses_at_upper=r["doses_at_upper"])


if __name__ == "__main__":
    with Pool(2) as pool:
        res = pool.map(job, [(p, s) for p in PROFILES for s in SCENARIOS])
    json.dump(dict(conditions=KW, runs=res), open(os.path.join(OUT, "realism.json"), "w"), indent=1, default=float)
    for r in res:
        print(f"{r['profile']:9s} {r['scenario']:10s} inband {r['in_band']:6.2f} below {r['below']:5.2f} above_h {r['above_h']:.2f} "
              f"wmin-lower {r['w_min_below_lower']:+.1f} wmax {r['w_max']:.1f} ml {r['ml']:.0f} wasted {r['wasted']:.0f} locks {r['locks']}")
