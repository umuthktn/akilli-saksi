"""Collect every number quoted in the final report from results/*.json into
results/report_numbers.json, so the report and the data cannot disagree."""
import json
import math
import os
from collections import defaultdict

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
R = os.path.join(ROOT, "results")
S = json.load(open(os.path.join(R, "validation_summary.json")))
F = json.load(open(os.path.join(R, "faults.json")))
O = json.load(open(os.path.join(R, "outages.json")))
M = json.load(open(os.path.join(R, "mqtt_tests.json")))
A = json.load(open(os.path.join(R, "advisor_tests.json")))

by = defaultdict(list)
for r in S:
    by[r["set"]].append(r)
PROF = ["succulent", "pothos", "fern"]
ROOMS = ["normal", "hot_dry", "cool_humid"]


def get(name, p, s, rep=0):
    return next(r for r in by[name] if r["profile"] == p and r["scenario"] == s and r["rep"] == rep)


def setsum(name):
    rs = by[name]
    return dict(
        n=len(rs),
        inband_min=100 * min(r["in_band"] for r in rs),
        inband_mean=100 * sum(r["in_band"] for r in rs) / len(rs),
        above_max_h=max(r["longest_above_h"] for r in rs),
        locks=sum(len(r["locks"]) for r in rs),
        runs_with_lock=sum(1 for r in rs if r["locks"]),
        pass_r1r2=sum(1 for r in rs if r["in_band"] >= 0.95 and r["longest_above_h"] <= 1.0),
        fail_r1=sum(1 for r in rs if r["in_band"] < 0.95),
        total_l=sum(r["delivered_ml"] for r in rs) / 1000,
        max_run_ml=max(r["delivered_ml"] for r in rs),
        max_day_ml=max(r["max_day_ml"] for r in rs),
        drained_ml=sum(r["drained_ml"] for r in rs),
        at_upper_ml=sum(r["delivered_at_upper_ml"] for r in rs),
        doses_at_upper=sum(r["doses_at_upper"] for r in rs),
        wasted_ml=sum(r["wasted_ml"] for r in rs),
        cap_warning_h=sum(r.get("cap_warning_h", 0) for r in rs),
        w_min_below_lower=min(r["w_min"] - {"succulent": 15, "pothos": 35, "fern": 55}[r["profile"]] for r in rs),
    )


N = {"sets": {k: setsum(k) for k in by}}
N["runs"] = {}
for name in ("final", "schedule"):
    for p in PROF:
        for s in ROOMS:
            r = get(name, p, s)
            N["runs"][f"{name}|{p}|{s}"] = dict(
                in_band=100 * r["in_band"], below=100 * r["below_frac"], above_h=r["longest_above_h"],
                doses=r["n_doses"], ml=r["delivered_ml"], drained=r["drained_ml"],
                at_upper=r["delivered_at_upper_ml"], wasted=r["wasted_ml"], w_min=r["w_min"],
                w_max=r["w_max"], offset=r["calib_offset"], max_day=r["max_day_ml"],
                display_gap=r.get("display_gap_max"))
# R5 savings in cool-humid rooms
N["r5"] = {}
for p in PROF:
    c = get("final", p, "cool_humid")["delivered_ml"]
    s = get("schedule", p, "cool_humid")["delivered_ml"]
    N["r5"][p] = dict(c1=c, sched=s, saving_pct=100 * (s - c) / s)
# worst-case corners: per-run detail
for name in ("wc_plus3_guard0", "wc_plus3_guard3", "wc_plus5_guard3", "wc_minus5_flow1.5", "flow_x0.5", "loss_x1.5"):
    N.setdefault("corner_runs", {})[name] = [
        dict(p=r["profile"], s=r["scenario"], in_band=100 * r["in_band"], above_h=r["longest_above_h"],
             w_max=r["w_max"], w_min=r["w_min"], ml=r["delivered_ml"], cap_h=r.get("cap_warning_h", 0))
        for r in by[name]]
# A2 sensing false locks
a2 = by["a2_sensing"]
N["a2_locks"] = [dict(rep=r["rep"], p=r["profile"], s=r["scenario"], t_h=r["locks"][0][0] / 3600,
                      in_band=100 * r["in_band"]) for r in a2 if r["locks"]]
# analytic false-alarm estimate for the stuck rule
cpp = (2978 - 1365) * 0.35 / 100.0          # ADC counts per W point
sig = 1.5 * cpp


def pfa(n):
    return (2 * math.pi * sig ** 2) ** (-(n - 1) / 2) / math.sqrt(n)


N["stuck"] = dict(counts_per_point=cpp, sigma_counts=sig,
                  pfa5=pfa(5), per_run5=pfa(5) * 14 * 86400 / 10, expected45_5=45 * pfa(5) * 14 * 86400 / 10,
                  pfa10=pfa(10), per_run10=pfa(10) * 14 * 86400 / 2)
# faults
fk = defaultdict(list)
for f in F:
    fk[f["kind"]].append(f)
N["faults"] = {k: dict(n=len(v), detected=sum(x["detected"] for x in v),
                       t_min=min(x["detection_s"] for x in v), t_max=max(x["detection_s"] for x in v),
                       doses_after_lock=sum(x["doses_after_lock"] for x in v),
                       excess_max=max(x["excess_ml_before_lock"] for x in v),
                       drained=sum(x["drained_ml"] for x in v)) for k, v in fk.items()}
N["faults_rows"] = F
N["outages"] = O
N["mqtt"] = M
lw = [t["seconds_from_last_packet"] for t in M["lwt"]]
N["lwt"] = dict(min=min(lw), max=max(lw), mean=sum(lw) / len(lw), n=len(lw))
N["advisor"] = dict(partA=dict((k, v) for k, v in A["partA"].items() if k != "rows"),
                    partB=dict((k, v) for k, v in A["partB"].items() if k != "items"),
                    partB_items=[dict(p=i["profile"], room=i["room"], wk=i["week"], type=i["type"]) for i in A["partB"]["items"]])
RB = json.load(open(os.path.join(R, "reboot.json")))
N["reboot"] = {}
for persist in (False, True):
    rs = [r for r in RB if r["persist"] == persist]
    N["reboot"]["saved" if persist else "not_saved"] = dict(
        n=len(rs), runs_with_doses=sum(1 for r in rs if r["doses_after_reboot"]),
        doses=sum(r["doses_after_reboot"] for r in rs), ml=sum(r["ml_after_reboot"] for r in rs),
        max_ml=max(r["ml_after_reboot"] for r in rs))
N["commands"] = M["commands"]
RL = json.load(open(os.path.join(R, "realism.json")))
rr = RL["runs"]
N["realism"] = dict(
    conditions=RL["conditions"], runs=rr, n=len(rr),
    pass_r1r2=sum(1 for r in rr if r["in_band"] >= 95 and r["above_h"] <= 1.0),
    inband_min=min(r["in_band"] for r in rr), above_max_h=max(r["above_h"] for r in rr),
    max_ml=max(r["ml"] for r in rr), wasted=sum(r["wasted"] for r in rr),
    locks=sum(len(r["locks"]) for r in rr), below_max=max(r["below"] for r in rr),
    runs_below=sum(1 for r in rr if r["below"] > 0))
N["counts"] = dict(validation=len(S), sensitivity_c1=sum(len(by[k]) for k in (
    "flow_x0.5", "flow_x1.5", "loss_x0.5", "loss_x1.5", "calib_5", "wc_plus3_guard0", "wc_plus3_guard3",
    "wc_plus5_guard3", "wc_minus5_flow1.5")), sensitivity_sched=len(by["sched_loss_x0.5"]) + len(by["sched_loss_x1.5"]))
# integrated system on one PC (T6 panel delay, T16 end-to-end), if those tests were run
if os.path.exists(os.path.join(R, "e2e.json")):
    E = json.load(open(os.path.join(R, "e2e.json")))
    ch = E["checks"]
    N["e2e"] = dict(passed=E["passed"], total=E["total"], speed=E["speed"],
                    offline_s=ch["offline_shown_within_30s"].get("seconds"),
                    replayed=ch["buffer_replayed_no_gap"].get("replayed"),
                    broker=dict((k, ch["broker_latency_under_3s"].get(k)) for k in ("n", "p50_ms", "p95_ms", "max_ms")),
                    history_days=ch["history_14_days"].get("days_returned"),
                    advisor_types=ch["advisor_suggestion"].get("types"),
                    failed=[k for k, v in ch.items() if not v["ok"]])
if os.path.exists(os.path.join(R, "panel_latency.json")):
    PL = json.load(open(os.path.join(R, "panel_latency.json")))
    N["panel_lat"] = dict(PL["panel"], speed=PL["conditions"]["speed"])
json.dump(N, open(os.path.join(R, "report_numbers.json"), "w"), indent=1, default=float)

s = N["sets"]
print("realism", {k: v for k, v in N["realism"].items() if k != "runs"}, "counts", N["counts"])
print("final", s["final"])
print("schedule", s["schedule"])
print("a2", s["a2_sensing"], "final_reps", s["final_reps"]["locks"])
print("r5", N["r5"])
print("stuck", N["stuck"])
print("faults", N["faults"])
print("lwt", N["lwt"], "lat", M["latency"], "acl", M["acl"])
for k in ("flow_x0.5", "flow_x1.5", "loss_x0.5", "loss_x1.5", "calib_5", "wc_plus3_guard0", "wc_plus3_guard3",
          "wc_plus5_guard3", "wc_minus5_flow1.5", "sched_loss_x0.5", "sched_loss_x1.5"):
    x = s[k]
    print(f"{k:18s} pass {x['pass_r1r2']}/{x['n']} inband_min {x['inband_min']:.2f} above {x['above_max_h']:.2f} "
          f"locks {x['locks']} L {x['total_l']:.2f} maxrun {x['max_run_ml']:.0f} maxday {x['max_day_ml']:.0f} capw {x['cap_warning_h']:.1f} wasted {x['wasted_ml']:.0f}")
