"""Broker-level tests on a real Mosquitto 2.0 instance (localhost):
  T-ACL  (R8): the AI account cannot publish to saksi/{id}/ayar or /komut
  T-CMD       : retained settings are re-sent on reconnect; commands are not
  T-LWT  (R4): device loss is announced on saksi/{id}/durum within 30 s
  T-LAT  (R6, broker leg): device -> backend delivery latency
Run from the project root: python3 broker/mqtt_tests.py
Writes results/mqtt_tests.json."""
import json
import os
import signal
import subprocess
import sys
import threading
import time

import paho.mqtt.client as mqtt

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORT = 18830
DEV_ID = "x7k2q9"          # random prefix (H5)
PW = {u: f"test-{u}-pw" for u in ("device", "panel", "ai", "sim")}


def client(user, cid, keepalive=60, will=None):
    c = mqtt.Client(callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
                    client_id=cid, protocol=mqtt.MQTTv5)
    c.username_pw_set(user, PW[user])
    if will:
        c.will_set(*will)
    c.connect("127.0.0.1", PORT, keepalive=keepalive)
    c.loop_start()
    time.sleep(0.3)
    return c


def test_acl():
    got = {"ayar_from_ai": 0, "ayar_from_panel": 0, "oneri": 0}
    dev = client("device", "dev1")

    def on_dev(c, u, m):
        p = json.loads(m.payload)
        got["ayar_from_" + p["by"]] += 1
    dev.on_message = on_dev
    dev.subscribe(f"saksi/{DEV_ID}/ayar", qos=1)
    pan = client("panel", "panel1")

    def on_pan(c, u, m):
        got["oneri"] += 1
    pan.on_message = on_pan
    pan.subscribe(f"saksi/{DEV_ID}/oneri", qos=1)
    ai = client("ai", "ai1")
    codes = []
    ai.on_publish = lambda c, u, mid, rc, props: codes.append(int(rc.value) if hasattr(rc, "value") else int(rc))
    time.sleep(0.5)
    for i in range(10):
        ai.publish(f"saksi/{DEV_ID}/ayar", json.dumps({"by": "ai", "lower": 99}), qos=1).wait_for_publish(5)
        pan.publish(f"saksi/{DEV_ID}/ayar", json.dumps({"by": "panel", "lower": 35}), qos=1).wait_for_publish(5)
        ai.publish(f"saksi/{DEV_ID}/oneri", json.dumps({"by": "ai", "text": "t"}), qos=1).wait_for_publish(5)
    time.sleep(1.0)
    for c in (dev, pan, ai):
        c.loop_stop()
        c.disconnect()
    ayar_codes = codes[0::2]
    oneri_codes = codes[1::2]
    return dict(attempts=10, ai_to_ayar_received_by_device=got["ayar_from_ai"],
                panel_to_ayar_received_by_device=got["ayar_from_panel"],
                ai_to_oneri_received_by_panel=got["oneri"],
                puback_reason_ai_ayar=sorted(set(ayar_codes)),
                puback_reason_ai_oneri=sorted(set(oneri_codes)))


DEVICE_CHILD = r'''
import sys, time, json, paho.mqtt.client as mqtt
c = mqtt.Client(callback_api_version=mqtt.CallbackAPIVersion.VERSION2, client_id="devlwt", protocol=mqtt.MQTTv5)
c.username_pw_set("device", "test-device-pw")
c.will_set("saksi/%s/durum", json.dumps({"state": "offline"}), qos=1, retain=True)
c.connect("127.0.0.1", %d, keepalive=15)
c.loop_start()
time.sleep(0.5)
c.publish("saksi/%s/durum", json.dumps({"state": "online"}), qos=1, retain=True).wait_for_publish(5)
time.sleep(1.0)
c.publish("saksi/%s/telemetri", json.dumps({"w": 50}), qos=1).wait_for_publish(5)
print("SENT", repr(time.time()), flush=True)
time.sleep(1000)
''' % (DEV_ID, PORT, DEV_ID, DEV_ID)


def freeze(pid):
    """Stop the device process without closing its socket, like a hung ESP32.
    Linux/macOS: SIGSTOP. Windows has no SIGSTOP, so the process is suspended with NtSuspendProcess."""
    if sys.platform == "win32":
        import ctypes
        k32 = ctypes.windll.kernel32
        h = k32.OpenProcess(0x0800, False, pid)          # PROCESS_SUSPEND_RESUME
        if not h:
            raise OSError("could not open the device process")
        ctypes.windll.ntdll.NtSuspendProcess(h)
        k32.CloseHandle(h)
    else:
        os.kill(pid, signal.SIGSTOP)


def test_lwt(trials=4):
    out = []
    for k in range(trials):
        ev = threading.Event()
        rec = {}
        pan = client("panel", f"panlwt{k}")

        def on_msg(c, u, m):
            if json.loads(m.payload).get("state") == "offline" and not m.retain:
                rec["t"] = time.time()
                ev.set()
        pan.on_message = on_msg
        pan.subscribe(f"saksi/{DEV_ID}/durum", qos=1)
        time.sleep(0.5)
        child = subprocess.Popen([sys.executable, "-I", "-c", DEVICE_CHILD], stdout=subprocess.PIPE, text=True)
        line = child.stdout.readline().split()
        t_last = float(line[1])
        freeze(child.pid)                         # device frozen: no more packets
        t_stop = time.time()
        ok = ev.wait(60)
        dt = rec["t"] - t_last if ok else None
        out.append(dict(trial=k + 1, detected=ok, seconds_from_last_packet=dt,
                        stop_delay_s=t_stop - t_last))
        child.kill()
        child.wait()
        pan.loop_stop()
        pan.disconnect()
        time.sleep(1.0)
    return out


def test_commands():
    """Why reset_lock must not travel on the retained settings topic."""
    res = {}
    # 1. a retained settings message is re-delivered every time the device (re)connects
    pan = client("panel", "panret")
    pan.publish(f"saksi/{DEV_ID}/ayar", json.dumps({"by": "panel", "lower": 35}), qos=1, retain=True).wait_for_publish(5)
    got = []
    dev = client("device", "devret")
    dev.on_message = lambda c, u, m: got.append(bool(m.retain))
    dev.subscribe(f"saksi/{DEV_ID}/ayar", qos=1)
    time.sleep(1.0)
    res["ayar_retained_redelivered_on_connect"] = sum(got)
    dev.loop_stop(); dev.disconnect()
    # 2. a non-retained command arrives once and is not replayed after a reconnect (clean start)
    cmd = []
    dev = client("device", "devcmd")
    dev.on_message = lambda c, u, m: cmd.append(json.loads(m.payload).get("cmd"))
    dev.subscribe(f"saksi/{DEV_ID}/komut", qos=1)
    time.sleep(0.5)
    pan.publish(f"saksi/{DEV_ID}/komut", json.dumps({"cmd": "reset_lock"}), qos=1, retain=False).wait_for_publish(5)
    time.sleep(1.0)
    res["komut_received_while_connected"] = len(cmd)
    dev.loop_stop(); dev.disconnect()
    time.sleep(0.5)
    cmd.clear()
    dev = client("device", "devcmd")
    dev.on_message = lambda c, u, m: cmd.append(json.loads(m.payload).get("cmd"))
    dev.subscribe(f"saksi/{DEV_ID}/komut", qos=1)
    time.sleep(1.5)
    res["komut_replayed_after_reconnect"] = len(cmd)
    # 3. the AI account cannot send commands
    codes = []
    ai = client("ai", "aicmd")
    ai.on_publish = lambda c, u, mid, rc, props: codes.append(int(rc.value) if hasattr(rc, "value") else int(rc))
    cmd.clear()
    for _ in range(10):
        ai.publish(f"saksi/{DEV_ID}/komut", json.dumps({"cmd": "reset_lock"}), qos=1).wait_for_publish(5)
    time.sleep(1.0)
    res["ai_komut_attempts"] = 10
    res["ai_komut_received_by_device"] = len(cmd)
    res["ai_komut_reason_codes"] = sorted(set(codes))
    # clear the retained settings message again
    pan.publish(f"saksi/{DEV_ID}/ayar", b"", qos=1, retain=True).wait_for_publish(5)
    for c in (dev, pan, ai):
        c.loop_stop(); c.disconnect()
    return res


def test_latency(n=100, period=0.2):
    lat = []
    done = threading.Event()
    be = client("panel", "backend1")

    def on_msg(c, u, m):
        p = json.loads(m.payload)
        lat.append(time.time() - p["t_send"])
        if len(lat) >= n:
            done.set()
    be.on_message = on_msg
    be.subscribe(f"saksi/{DEV_ID}/telemetri", qos=1)
    dev = client("device", "devlat")
    time.sleep(0.5)
    for i in range(n):
        payload = {"t_send": time.time(), "seq": i, "w": 54.2, "temp": 22.1, "rh": 48.0,
                   "light": 870, "tank": 1, "pump": 0}
        dev.publish(f"saksi/{DEV_ID}/telemetri", json.dumps(payload), qos=1)
        time.sleep(period)
    done.wait(10)
    for c in (be, dev):
        c.loop_stop()
        c.disconnect()
    s = sorted(lat)
    return dict(n=len(s), p50_ms=1000 * s[len(s) // 2], p95_ms=1000 * s[int(0.95 * len(s)) - 1],
                max_ms=1000 * s[-1], payload_bytes=len(json.dumps(payload)))


def find_mosquitto():
    """mosquitto on PATH, or the default Windows / Homebrew install folders."""
    import shutil
    for cand in (os.environ.get("MOSQUITTO"), shutil.which("mosquitto"),
                 r"C:\Program Files\mosquitto\mosquitto.exe",
                 r"C:\Program Files (x86)\mosquitto\mosquitto.exe",
                 "/opt/homebrew/sbin/mosquitto", "/usr/local/sbin/mosquitto", "/usr/sbin/mosquitto"):
        if cand and os.path.exists(cand):
            return cand
    return None


def main():
    os.chdir(ROOT)
    exe = find_mosquitto()
    if exe is None:
        sys.exit("Mosquitto not found. Install it (mosquitto.org/download) or set MOSQUITTO to mosquitto.exe")
    broker = subprocess.Popen([exe, "-c", "broker/mosquitto.conf"],
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    time.sleep(1.0)
    try:
        res = {"broker": subprocess.run([exe, "-h"], capture_output=True, text=True).stdout.splitlines()[0]}
        res["acl"] = test_acl()
        print("ACL", res["acl"], flush=True)
        res["commands"] = test_commands()
        print("CMD", res["commands"], flush=True)
        res["latency"] = test_latency()
        print("LAT", res["latency"], flush=True)
        res["lwt"] = test_lwt()
        print("LWT", res["lwt"], flush=True)
    finally:
        broker.terminate()
        broker.wait()
    json.dump(res, open(os.path.join(ROOT, "results", "mqtt_tests.json"), "w"), indent=1)


if __name__ == "__main__":
    main()
