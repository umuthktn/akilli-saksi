"""R3 fault injection (5 types x 4 = 20) and R4 connection-loss tests (4).
Writes results/faults.json and results/outages.json."""
import json
import os
from multiprocessing import Pool

import numpy as np

import bench

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "results")
H = 3600.0

# (fault type, profile, scenario, extra fault args, run kwargs)
FAULT_CASES = [
    ("disconnect", "succulent", "normal", {}, {}),
    ("disconnect", "pothos", "hot_dry", {}, {}),
    ("disconnect", "fern", "cool_humid", {}, {}),
    ("disconnect", "pothos", "normal", {}, {}),
    ("out_of_range", "pothos", "normal", {"value": 4095}, {}),      # short to 3.3 V
    ("out_of_range", "fern", "hot_dry", {"value": 3600}, {}),
    ("out_of_range", "succulent", "cool_humid", {"value": 1000}, {}),
    ("out_of_range", "fern", "normal", {"value": 300}, {}),
    ("tank_low", "fern", "hot_dry", {}, {}),
    ("tank_low", "pothos", "hot_dry", {}, {}),
    ("tank_low", "succulent", "normal", {}, {}),
    ("tank_low", "pothos", "cool_humid", {}, {}),
    ("stuck", "succulent", "hot_dry", {}, {}),
    ("stuck", "pothos", "cool_humid", {}, {}),
    ("stuck", "fern", "normal", {}, {}),
    ("stuck", "fern", "hot_dry", {}, {}),
    ("displaced", "pothos", "normal", {}, {}),
    ("displaced", "fern", "hot_dry", {}, {}),
    ("displaced", "succulent", "normal", {}, {"flow_mult": 1.5}),
    ("displaced", "fern", "cool_humid", {}, {"flow_mult": 1.5}),
]


def fault_job(args):
    idx, (kind, profile, scenario, fargs, kw) = args
    rng = np.random.default_rng(5000 + idx)
    t_inj = float(int(rng.uniform(2 * 86400, 4 * 86400)))   # day 2-4, random second
    fault = dict(type=kind, t=t_inj, **fargs)
    # tank-low: keep running 3 days to show the pump never runs dry
    stop = 3 * 86400 if kind == "tank_low" else 2 * H
    r = bench.run(profile, scenario, seed=5000 + idx, faults=[fault], days=8,
                  stop_after_lock_s=stop, **kw)
    locks = [(t, c) for t, c in r["locks"] if t >= t_inj]
    false_before = [(t, c) for t, c in r["locks"] if t < t_inj]
    lock_t, code = (locks[0] if locks else (None, None))
    doses_after_inj = [(t, w, ml) for t, w, ml in r["doses"] if t >= t_inj]
    doses_after_lock = [d for d in doses_after_inj if lock_t is not None and d[0] >= lock_t]
    excess = sum(ml for t, w, ml in doses_after_inj if lock_t is None or t < lock_t)
    t = r["log_t"]
    w = r["log_w"]
    after = w[t >= t_inj]
    return dict(
        idx=idx + 1, kind=kind, profile=profile, scenario=scenario,
        flow_mult=kw.get("flow_mult", 1.0), fault_args=fargs, t_inject_s=t_inj,
        detected=lock_t is not None, fault_code=code,
        fault_name=bench.FAULT_NAMES.get(code, "-") if code is not None else "-",
        detection_s=(lock_t - t_inj) if lock_t is not None else None,
        doses_before_lock=len(doses_after_inj) - len(doses_after_lock),
        excess_ml_before_lock=excess, doses_after_lock=len(doses_after_lock),
        false_locks_before=len(false_before),
        w_at_inject=float(np.interp(t_inj, t, w)),
        w_max_after=float(after.max()) if len(after) else None,
        drained_ml=r["drained_ml"],
    )


# Wi-Fi / broker outages (R4): local control must continue, buffer must replay
OUTAGES = [
    ("10 min", "pothos", "hot_dry", 2 * 86400 + 5 * H, 10 * 60),
    ("2 h", "fern", "hot_dry", 3 * 86400 + 9 * H, 2 * H),
    ("12 h", "succulent", "hot_dry", 2 * 86400 + 20 * H, 12 * H),
    ("26 h", "fern", "hot_dry", 4 * 86400 + 6 * H, 26 * H),
]


def outage_job(args):
    idx, (name, profile, scenario, t0, dur) = args
    r = bench.run(profile, scenario, seed=7000 + idx, days=7, outages=[(t0, t0 + dur)])
    doses_in = [d for d in r["doses"] if t0 <= d[0] < t0 + dur]
    t, w = r["log_t"], r["log_w"]
    m = (t >= t0) & (t < t0 + dur)
    p = bench.PROFILES[profile]
    inband = float(np.mean((w[m] >= p["lower"]) & (w[m] <= p["upper"])))
    st = r["stats"]
    expected_records = int(dur // 60)
    return dict(
        idx=idx + 1, name=name, profile=profile, scenario=scenario, start_s=t0, dur_s=dur,
        doses_during=len(doses_in), in_band_during=inband,
        w_min_during=float(w[m].min()), w_max_during=float(w[m].max()),
        records_expected=expected_records, records_replayed=int(st["replayed"]),
        records_dropped=int(st["dropped"]), replay_span_h=st["replay_span_s"] / 3600.0,
        buffer_bytes=int(st["record_bytes"] * 1440), display_gap_max_s=r["display_gap_max"],
        locks=r["locks"],
    )


def main():
    with Pool(2) as pool:
        faults = pool.map(fault_job, list(enumerate(FAULT_CASES)), chunksize=1)
        outs = pool.map(outage_job, list(enumerate(OUTAGES)), chunksize=1)
    json.dump(faults, open(os.path.join(OUT, "faults.json"), "w"), indent=1, default=float)
    json.dump(outs, open(os.path.join(OUT, "outages.json"), "w"), indent=1, default=float)
    for f in faults:
        print(f["idx"], f["kind"], f["profile"], f["scenario"], "flow", f["flow_mult"],
              "detected", f["detected"], f["fault_name"], "t_det", f["detection_s"],
              "doses_before_lock", f["doses_before_lock"], "excess_ml", round(f["excess_ml_before_lock"], 1),
              "after_lock", f["doses_after_lock"], "false_before", f["false_locks_before"],
              "w_inj %.1f w_max_after %.1f drained %.1f" % (f["w_at_inject"], f["w_max_after"], f["drained_ml"]))
    for o in outs:
        print(o)


if __name__ == "__main__":
    main()
