"""AI advisor - rule layer (F9). Owner of the rule table: M. Turkistani.

Two jobs:
 1. validate(): every suggestion (from the language model or from the rules)
    is checked against the plant-profile rule table BEFORE the panel may show
    it. Non-conforming suggestions are dropped (R9).
 2. generate(): rule-only advisor used when no language-model access exists
    (RSK10). Every suggestion carries a rationale with measured values (R8).
The advisor never talks to the pump: its MQTT account can only write
saksi/{id}/oneri (broker ACL, R8)."""
import re

# Rule table. Threshold limits keep the band inside what the profile allows;
# climate limits are team assumptions [VARSAYIM] to be checked in interviews.
RULE_TABLE = {
    "succulent": dict(lower=(10, 25), upper=(40, 60), min_width=20, light_min=1000,
                      temp=(15, 32), rh=(20, 60), kc=0.5),
    "pothos":    dict(lower=(30, 45), upper=(65, 80), min_width=20, light_min=300,
                      temp=(15, 30), rh=(30, 80), kc=1.0),
    "fern":      dict(lower=(50, 62), upper=(82, 92), min_width=20, light_min=200,
                      temp=(15, 26), rh=(40, 90), kc=1.2),
}
TYPES = {"threshold_change", "relocate_light", "relocate_temp", "humidity", "check_setup"}
DIAGNOSIS_TERMS = [
    "root rot", "rotting", "rotten", "disease", "fung", "infection", "infected", "pest", "virus",
    "bacteria", "diagnos", "deficien", "mould", "mold",
    "kök çürü", "çürü", "hastal", "mantar", "enfeksiyon", "zararlı", "teşhis", "virüs",
]
ACTUATOR_TERMS = ["run the pump", "start the pump", "pump now", "pompayı çalıştır", "water now",
                  "dose now", "şimdi sula"]
TYPICAL_ML_PER_DAY = 60.0   # normal room, kc = 1 (A2 Table 6.1)


def validate(s, profile):
    """Return (ok, reasons). s is a suggestion dict."""
    r = RULE_TABLE[profile]
    reasons = []
    text = (s.get("text", "") + " " + s.get("rationale", "")).lower()
    if s.get("type") not in TYPES:
        reasons.append("V6 unknown suggestion type")
    rat = s.get("rationale", "") or ""
    if len(rat.strip()) < 15 or not re.search(r"\d", rat):
        reasons.append("V1 no rationale with measured values")
    if any(t in text for t in DIAGNOSIS_TERMS):
        reasons.append("V3 diagnosis wording")
    if s.get("actuator_command") or any(t in text for t in ACTUATOR_TERMS):
        reasons.append("V4 actuator command")
    if s.get("requires_approval") is not True:
        reasons.append("V5 not marked for user approval")
    if s.get("type") == "threshold_change":
        lo, up = s.get("params", {}).get("lower"), s.get("params", {}).get("upper")
        if lo is None or up is None:
            reasons.append("V2 thresholds missing")
        else:
            if not (r["lower"][0] <= lo <= r["lower"][1]):
                reasons.append(f"V2 lower {lo} outside {r['lower']}")
            if not (r["upper"][0] <= up <= r["upper"][1]):
                reasons.append(f"V2 upper {up} outside {r['upper']}")
            if up - lo < r["min_width"]:
                reasons.append(f"V2 band narrower than {r['min_width']}")
    return (len(reasons) == 0, reasons)


def generate(profile, summary):
    """Rule-only suggestions from a 7-day summary:
    summary = dict(days, lux_day_mean, temp_mean, rh_mean, pumped_ml, doses)"""
    r = RULE_TABLE[profile]
    out = []
    if summary["lux_day_mean"] < r["light_min"]:
        out.append(dict(
            type="relocate_light", requires_approval=True, actuator_command=None,
            text="Move the plant to a brighter spot (for example near an east or west window).",
            rationale=(f"Mean daytime light over the last {summary['days']} days was "
                       f"{summary['lux_day_mean']:.0f} lux; the {profile} profile asks for at least "
                       f"{r['light_min']} lux.")))
    if summary["rh_mean"] < r["rh"][0]:
        out.append(dict(
            type="humidity", requires_approval=True, actuator_command=None,
            text="Raise the air humidity around the plant, e.g. a pebble tray with water or grouping plants.",
            rationale=(f"Mean air humidity was {summary['rh_mean']:.0f} %; the {profile} profile "
                       f"range is {r['rh'][0]}-{r['rh'][1]} %.")))
    if not (r["temp"][0] <= summary["temp_mean"] <= r["temp"][1]):
        out.append(dict(
            type="relocate_temp", requires_approval=True, actuator_command=None,
            text="Move the plant away from heat sources or cold drafts.",
            rationale=(f"Mean temperature was {summary['temp_mean']:.1f} °C; the {profile} profile "
                       f"range is {r['temp'][0]}-{r['temp'][1]} °C.")))
    typical = TYPICAL_ML_PER_DAY * r["kc"] * summary["days"]
    ratio = summary["pumped_ml"] / typical if typical else 0
    hot_dry = summary["temp_mean"] > 27 or summary["rh_mean"] < 35
    if ratio > 1.5 and not hot_dry:
        out.append(dict(
            type="check_setup", requires_approval=True, actuator_command=None,
            text="Check that the probe is at the marked depth and that the pot drains freely.",
            rationale=(f"The pot used {summary['pumped_ml']:.0f} ml in {summary['days']} days, "
                       f"{ratio:.1f}x the typical {typical:.0f} ml for this profile, "
                       f"although the room is not hot or dry.")))
    return out
