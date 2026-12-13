"""Print a summary of results/validation_summary.json (used for the report)."""
import json, os
from collections import defaultdict
S = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "results", "validation_summary.json")))
by = defaultdict(list)
for r in S:
    by[r["set"]].append(r)
for name, rs in by.items():
    ib = [r["in_band"] for r in rs]; la = [r["longest_above_h"] for r in rs]
    locks = sum(len(r["locks"]) for r in rs)
    passed = sum(1 for r in rs if r["in_band"] >= 0.95 and r["longest_above_h"] <= 1.0)
    print(f"{name:18s} n={len(rs):2d} inband min {min(ib)*100:6.2f} mean {sum(ib)/len(ib)*100:6.2f} | above max {max(la):6.2f} h "
          f"| locks {locks:2d} | pass {passed}/{len(rs)} | L {sum(r['delivered_ml'] for r in rs)/1000:.2f} | drained {sum(r['drained_ml'] for r in rs):.0f} "
          f"| doses@upper {sum(r['doses_at_upper'] for r in rs)} | max run {max(r['delivered_ml'] for r in rs):.0f} | max day {max(r['max_day_ml'] for r in rs):.0f} "
          f"| cap warn h {sum(r.get('cap_warning_h',0) for r in rs):.1f} | wmin {min(r['w_min'] for r in rs):.1f}")
for name in ("final", "schedule"):
    print("\n", name)
    for r in by[name]:
        print(f"  {r['profile']:9s} {r['scenario']:10s} inband {r['in_band']*100:6.2f} below {r['below_frac']*100:5.2f} above_h {r['longest_above_h']:6.2f} "
              f"doses {r['n_doses']:3d} ml {r['delivered_ml']:7.1f} drained {r['drained_ml']:6.1f} at_upper {r['delivered_at_upper_ml']:5.0f} "
              f"wmin {r['w_min']:5.1f} wmax {r['w_max']:5.1f} off {r['calib_offset']:+.2f} maxday {r['max_day_ml']:.0f}")
for name in ("wc_plus3_guard0", "wc_plus3_guard3", "wc_plus5_guard3", "wc_minus5_flow1.5", "flow_x0.5", "calib_5", "loss_x1.5"):
    print("\n", name)
    for r in by[name]:
        print(f"  {r['profile']:9s} {r['scenario']:10s} inband {r['in_band']*100:7.3f} below {r['below_frac']*100:6.3f} above_h {r['longest_above_h']:5.2f} "
              f"wmin {r['w_min']:5.1f} wmax {r['w_max']:5.1f} locks {r['locks']} capwarn_h {r.get('cap_warning_h',0):.1f} maxday {r['max_day_ml']:.0f} ml {r['delivered_ml']:.0f}")
a2 = by["a2_sensing"]
print("\nA2 sensing locks:", sum(len(r["locks"]) for r in a2), "in", len(a2), "runs; runs failing R1:", sum(1 for r in a2 if r["in_band"] < 0.95))
for r in a2:
    if r["locks"]:
        print("   rep", r["rep"], r["profile"], r["scenario"], [(round(t/3600,1), c) for t, c in r["locks"]], f"{r['in_band']*100:.2f}")
