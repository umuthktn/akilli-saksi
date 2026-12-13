"""Does a lock survive a device restart? For each of the 20 fault cases of
run_faults.py the device is restarted 1 h after it locked: once without and
once with the lock restored from flash (restore_lock). Writes results/reboot.json."""
import json
import os
from multiprocessing import Pool

import numpy as np

import bench
from run_faults import FAULT_CASES

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "results")


def job(args):
    idx, persist = args
    kind, profile, scenario, fargs, kw = FAULT_CASES[idx]
    rng = np.random.default_rng(5000 + idx)
    t_inj = float(int(rng.uniform(2 * 86400, 4 * 86400)))
    r = bench.run(profile, scenario, seed=5000 + idx, faults=[dict(type=kind, t=t_inj, **fargs)], days=8,
                  reboot_after_lock_s=3600, persist_lock=persist, stop_after_lock_s=2 * 3600, **kw)
    rb = r["rebooted_at"]
    after = [(t, ml) for t, w, ml in r["doses"] if rb is not None and t >= rb]
    relock = [t - rb for t, c in r["locks"] if rb is not None and t >= rb]
    return dict(idx=idx + 1, kind=kind, profile=profile, scenario=scenario, persist=persist,
                rebooted=rb is not None, doses_after_reboot=len(after),
                ml_after_reboot=sum(ml for _, ml in after),
                relock_s=relock[0] if relock else (0.0 if persist else None))


if __name__ == "__main__":
    jobs = [(i, p) for p in (False, True) for i in range(len(FAULT_CASES))]
    with Pool(2) as pool:
        res = pool.map(job, jobs, chunksize=1)
    json.dump(res, open(os.path.join(OUT, "reboot.json"), "w"), indent=1, default=float)
    for persist in (False, True):
        rs = [r for r in res if r["persist"] == persist]
        print("persist" if persist else "no persist", "| rebooted", sum(r["rebooted"] for r in rs),
              "| runs with doses after reboot", sum(1 for r in rs if r["doses_after_reboot"]),
              "| total doses", sum(r["doses_after_reboot"] for r in rs),
              "| total ml", round(sum(r["ml_after_reboot"] for r in rs), 1))
        for r in rs:
            if r["doses_after_reboot"]:
                print("   ", r["idx"], r["kind"], r["profile"], r["scenario"], r["doses_after_reboot"],
                      round(r["ml_after_reboot"], 1), "relock s", r["relock_s"])
