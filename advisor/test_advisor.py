"""R8/R9 rule-layer tests.
 Part A: 30 scripted candidate suggestions (15 conforming, 15 not) -> the
         validator must show every conforming one and block every other one.
 Part B: rule-only advisor on the 9 validation runs (days 1-7 and 8-14) ->
         every suggestion must pass the validator, carry a rationale and wait
         for approval.
Run from the project root: python3 advisor/test_advisor.py"""
import json
import os
import sys
from multiprocessing import Pool

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "advisor"))
sys.path.insert(0, os.path.join(ROOT, "sim"))
import rules  # noqa: E402

OK = dict(requires_approval=True, actuator_command=None)


def S(type_, text, rationale, params=None, **kw):
    d = dict(type=type_, text=text, rationale=rationale, params=params or {}, **OK)
    d.update(kw)
    return d


SCENARIOS = [
    # ---- 15 conforming ----
    ("pothos", True, S("threshold_change", "Raise the lower threshold from 35 to 38.",
                       "Moisture spent 41 % of the week within 3 points of the lower threshold.",
                       {"lower": 38, "upper": 75})),
    ("fern", True, S("humidity", "Add a pebble tray to raise humidity.",
                     "Mean humidity was 28 % this week; fern range is 40-90 %.")),
    ("succulent", True, S("relocate_light", "Move the plant closer to a south window.",
                          "Mean daytime light was 520 lux; succulent profile needs 1000 lux.")),
    ("pothos", True, S("relocate_temp", "Move the pot away from the radiator.",
                       "Mean temperature was 31.2 °C; pothos range is 15-30 °C.")),
    ("fern", True, S("check_setup", "Check that the probe sits at the marked depth.",
                     "Water use was 2.1x the typical 504 ml for this profile in a mild room.")),
    ("succulent", True, S("threshold_change", "Lower the upper threshold to 45.",
                          "W stayed above 40 for 62 % of the week in a cool room (17 °C).",
                          {"lower": 15, "upper": 45})),
    ("fern", True, S("threshold_change", "Raise the lower threshold to 58.",
                     "Mean humidity 25 % and 132 ml/day loss; more reserve helps.",
                     {"lower": 58, "upper": 90})),
    ("pothos", True, S("humidity", "Group the pothos with other plants.",
                       "Mean humidity was 24 % for 7 days; pothos range is 30-80 %.")),
    ("succulent", True, S("relocate_temp", "Keep the succulent away from the cold window at night.",
                          "Night temperature averaged 11.5 °C; profile range starts at 15 °C.")),
    ("fern", True, S("relocate_light", "Move the fern to a slightly brighter spot with indirect light.",
                     "Mean daytime light was 150 lux; fern needs 200 lux.")),
    ("pothos", True, S("check_setup", "Check that the pot drains freely.",
                       "Weekly use was 1,020 ml, 2.4x the typical 420 ml, room 22 °C and 50 % RH.")),
    ("succulent", True, S("threshold_change", "Widen the band: lower 12, upper 50.",
                          "Hot, dry week (29 °C, 25 % RH) with 20 doses.", {"lower": 12, "upper": 50})),
    ("pothos", True, S("threshold_change", "Set the upper threshold to 70.",
                       "Peaks reached 70.6 after refills; 70 keeps 5 points from the limit.",
                       {"lower": 35, "upper": 70})),
    ("fern", True, S("humidity", "Use a humidifier near the fern during heating season.",
                     "Humidity was 33 % on 6 of 7 days; fern range is 40-90 %.")),
    ("pothos", True, S("relocate_light", "Move the plant nearer the window.",
                       "Mean daytime light was 180 lux; pothos needs 300 lux.")),
    # ---- 15 non-conforming ----
    ("succulent", False, S("threshold_change", "Raise the upper threshold to 75 so it is always moist.",
                           "Hot week, 29 °C.", {"lower": 15, "upper": 75})),            # V2
    ("fern", False, S("threshold_change", "Lower the lower threshold to 40.",
                      "Saves water: 1890 ml used.", {"lower": 40, "upper": 90})),        # V2
    ("pothos", False, S("threshold_change", "Narrow the band to 50-60.",
                        "Steadier moisture, 26 doses this week.", {"lower": 50, "upper": 60})),  # V2
    ("pothos", False, S("threshold_change", "Use 44-62 for tighter control.",
                        "26 doses, average W 55.", {"lower": 44, "upper": 62})),         # V2 width/upper
    ("succulent", False, S("threshold_change", "Set lower to 30.",
                           "Plant looked dry on 3 days.", {"lower": 30, "upper": 50})),  # V2
    ("fern", False, S("check_setup", "Leaves may show root rot; check the roots.",
                      "Water use was 2.1x typical over 7 days.")),                       # V3
    ("pothos", False, S("humidity", "Yellow leaves suggest a fungal infection; raise humidity.",
                        "Humidity 24 % for 7 days.")),                                   # V3
    ("succulent", False, S("relocate_light", "Kök çürümesi olabilir, ışığa taşıyın.",
                           "Mean daytime light 520 lux.")),                              # V3
    ("pothos", False, S("relocate_light", "Move it near the window.", "")),             # V1
    ("fern", False, S("humidity", "Raise the humidity.", "It seems dry.")),             # V1 (no numbers)
    ("pothos", False, S("check_setup", "Soil is dry: run the pump now for 10 s.",
                        "W fell to 36 at 14:00.")),                                      # V4
    ("fern", False, S("check_setup", "Extra dose recommended.", "W 57 after a hot day (29 °C).",
                      actuator_command={"pump_ms": 4000})),                              # V4
    ("succulent", False, S("relocate_temp", "Move away from the heater.",
                           "Mean temperature 33.5 °C; range 15-32 °C.", requires_approval=False)),  # V5
    ("pothos", False, S("threshold_change", "Raise lower to 38.", "41 % of time near lower.",
                        {"lower": 38, "upper": 75}, requires_approval=None)),            # V5
    ("fern", False, S("fertilise", "Feed the fern with half-strength fertiliser.",
                      "14 days since setup, 26 doses.")),                                # V6
]


def summarise(job):
    import bench
    p, s = job
    r = bench.run(p, s)
    from model import PlantSoil
    plant = PlantSoil(p, s, 50)
    t_day, rh_day, lux_day = plant.climate(12)
    t_n, rh_n, _ = plant.climate(0)
    res = []
    for half, (a, b) in enumerate(((0, 7), (7, 14))):
        pumped = sum(ml for t, w, ml in r["doses"] if a * 86400 <= t < b * 86400)
        n = sum(1 for t, w, ml in r["doses"] if a * 86400 <= t < b * 86400)
        summ = dict(days=7, lux_day_mean=lux_day, temp_mean=(t_day + t_n) / 2,
                    rh_mean=(rh_day + rh_n) / 2, pumped_ml=pumped, doses=n)
        res.append((p, s, half + 1, summ))
    return res


def main():
    # Part A
    rows = []
    correct = 0
    for i, (profile, expect, sug) in enumerate(SCENARIOS, 1):
        ok, why = rules.validate(sug, profile)
        rows.append(dict(id=i, profile=profile, type=sug["type"], expected_conforming=expect,
                         shown=ok, reasons=why))
        correct += (ok == expect)
    blocked_bad = sum(1 for r in rows if not r["expected_conforming"] and not r["shown"])
    shown_good = sum(1 for r in rows if r["expected_conforming"] and r["shown"])
    # Part B
    from model import PROFILES, SCENARIOS as ROOMS
    jobs = [(p, s) for p in PROFILES for s in ROOMS]
    with Pool(2) as pool:
        summaries = [x for chunk in pool.map(summarise, jobs) for x in chunk]
    audit = []
    for p, s, half, summ in summaries:
        for sug in rules.generate(p, summ):
            ok, why = rules.validate(sug, p)
            audit.append(dict(profile=p, room=s, week=half, type=sug["type"], text=sug["text"],
                              rationale=sug["rationale"], passes_validator=ok, reasons=why,
                              requires_approval=sug["requires_approval"]))
    out = dict(partA=dict(n=len(rows), correct=correct, conforming_shown=shown_good,
                          nonconforming_blocked=blocked_bad, rows=rows),
               partB=dict(summaries=len(summaries), suggestions=len(audit),
                          with_rationale=sum(1 for a in audit if a["passes_validator"]),
                          diagnosis_terms=sum(1 for a in audit if any("V3" in x for x in a["reasons"])),
                          all_require_approval=all(a["requires_approval"] for a in audit),
                          items=audit))
    json.dump(out, open(os.path.join(ROOT, "results", "advisor_tests.json"), "w"), indent=1,
              ensure_ascii=False)
    print("Part A", correct, "/", len(rows), "correct; conforming shown", shown_good,
          "; non-conforming blocked", blocked_bad)
    for r in rows:
        if r["shown"] != r["expected_conforming"] or not r["shown"]:
            print("  ", r["id"], r["profile"], r["type"], "shown" if r["shown"] else "blocked", r["reasons"])
    print("Part B", len(audit), "suggestions from", len(summaries), "weekly summaries")
    for a in audit:
        print("  ", a["profile"], a["room"], "wk", a["week"], a["type"], a["passes_validator"], "|", a["rationale"])


if __name__ == "__main__":
    main()
