"""Advisor service (F9): reads telemetry and events with the 'ai' account, builds a
7-day summary per device, and publishes rule-based suggestions on saksi/{id}/oneri.

It cannot command anything: the broker lets the 'ai' account write only the oneri
topic (R8), and every suggestion is checked by rules.validate() before it is sent
(the backend checks it again before the panel may show it, R9).

  python advisor/service.py                 # weekly, as in the product
  python advisor/service.py --every 24      # every device day (demo)
"""
import argparse
import json
import os
import sys
import threading
import time
from collections import defaultdict, deque

import paho.mqtt.client as mqtt

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rules  # noqa: E402

DAY_H = (7, 19)     # daylight hours for the light average (local time, UTC+3)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=18830)
    ap.add_argument("--password", default="test-ai-pw")
    ap.add_argument("--every", type=float, default=168.0, help="device hours between reviews (168 = weekly)")
    ap.add_argument("--min-days", type=float, default=1.0, help="device days of data needed for a review")
    a = ap.parse_args()

    lock = threading.Lock()
    tel = defaultdict(lambda: deque(maxlen=20000))       # dev -> (t, temp, rh, light, profile)
    doses = defaultdict(lambda: deque(maxlen=2000))      # dev -> t
    last_review = {}
    last_sent = defaultdict(dict)                        # dev -> type -> t

    def on_message(c, u, m):
        parts = m.topic.split("/")
        try:
            d = json.loads(m.payload.decode())
        except ValueError:
            return
        dev = parts[1]
        with lock:
            if parts[2] == "telemetri" and d.get("t"):
                tel[dev].append((d["t"], d.get("temp"), d.get("rh"), d.get("light"), d.get("profile", "pothos")))
            elif parts[2] == "olay" and d.get("type") == "dose":
                doses[dev].append(d["t"])

    c = mqtt.Client(callback_api_version=mqtt.CallbackAPIVersion.VERSION2, client_id="advisor",
                    protocol=mqtt.MQTTv5)
    c.username_pw_set("ai", a.password)
    c.on_message = on_message
    c.on_connect = lambda cl, u, f, rc, p=None: cl.subscribe([("saksi/+/telemetri", 0), ("saksi/+/olay", 1)])
    c.reconnect_delay_set(1, 10)
    c.connect_async(a.host, a.port, keepalive=30)
    c.loop_start()
    print("Advisor running: review every %.0f device hours (rule layer, account 'ai')" % a.every, flush=True)

    try:
        while True:
            time.sleep(1.0)
            with lock:
                devs = list(tel)
            for dev in devs:
                with lock:
                    rows = list(tel[dev])
                    dose_t = list(doses[dev])
                if not rows:
                    continue
                t_end = rows[-1][0]
                t_first = rows[0][0]
                if t_end - t_first < a.min_days * 86400:
                    continue
                if dev in last_review and t_end - last_review[dev] < a.every * 3600:
                    continue
                last_review[dev] = t_end
                t0 = max(t_first, t_end - 7 * 86400)
                week = [r for r in rows if r[0] >= t0 and r[1] is not None]
                days = (t_end - t0) / 86400.0
                day_light = [r[3] for r in week if DAY_H[0] <= ((r[0] + 3 * 3600) % 86400) / 3600 < DAY_H[1]]
                summary = dict(days=round(days, 1),
                               lux_day_mean=sum(day_light) / len(day_light) if day_light else 0.0,
                               temp_mean=sum(r[1] for r in week) / len(week),
                               rh_mean=sum(r[2] for r in week) / len(week),
                               pumped_ml=35.0 * sum(1 for t in dose_t if t >= t0),
                               doses=sum(1 for t in dose_t if t >= t0))
                profile = week[-1][4] if week[-1][4] in rules.RULE_TABLE else "pothos"
                sent = 0
                for s in rules.generate(profile, summary):
                    ok, reasons = rules.validate(s, profile)
                    if not ok:
                        print("blocked by the rule layer:", s["type"], reasons, flush=True)
                        continue
                    if t_end - last_sent[dev].get(s["type"], -1e12) < 7 * 86400:
                        continue      # same advice at most once a week
                    last_sent[dev][s["type"]] = t_end
                    s = dict(s, t=t_end, source="rules", summary=summary)
                    c.publish("saksi/%s/oneri" % dev, json.dumps(s), qos=1)
                    sent += 1
                print("review %s (%s, %.1f days): %d suggestion(s)" % (dev, profile, days, sent), flush=True)
    except KeyboardInterrupt:
        pass
    finally:
        c.loop_stop()


if __name__ == "__main__":
    main()
