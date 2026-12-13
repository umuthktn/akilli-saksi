"""One entry point for the Akilli Saksi project.

  python run.py build                  compile the firmware core for this PC
  python run.py quick                  ~1 min: re-run the 18 main runs and compare with the saved results
  python run.py demo pothos hot_dry    one 14-day run, shown as a chart (plants: succulent pothos fern;
                                       rooms: normal hot_dry cool_humid)
  python run.py faults                 the 20 injected faults: is each one caught, and how fast
  python run.py broker                 MQTT tests on a real Mosquitto broker (needs Mosquitto installed)
  python run.py full                   everything (~5-10 min), then compare every report number with the saved ones

  python run.py system                 the whole product on this PC: broker + backend + advisor + virtual
                                       device, and the web panel opens at http://localhost:8080
      options: --profile pothos --room normal --speed 60 --fresh (start with an empty history)
  python run.py system --wokwi         broker (bridged to the public broker Wokwi uses) + backend + advisor;
                                       then press Start in the Wokwi project (see wokwi/README.md)

'quick', 'demo' and 'faults' never overwrite results/. 'full' and 'broker' do, after copying the
old files to results_saved/.
"""
import json
import os
import shutil
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.abspath(__file__))
RES = os.path.join(ROOT, "results")
sys.path.insert(0, os.path.join(ROOT, "sim"))
sys.path.insert(0, os.path.join(ROOT, "firmware", "native"))

PLANTS = ["succulent", "pothos", "fern"]
ROOMS = ["normal", "hot_dry", "cool_humid"]


def ensure_built():
    """Build the core if it is missing or cannot be loaded by this Python (e.g. a 32-bit DLL)."""
    import ctypes
    import build
    if os.path.exists(build.OUT):
        try:
            ctypes.CDLL(os.path.abspath(build.OUT))
            return
        except OSError:
            print("The existing %s cannot be loaded by this Python; rebuilding it." % os.path.basename(build.OUT))
    build.build()


def _job(args):
    import bench
    set_name, p, s = args
    r = bench.run(p, s, seed=bench.run_seed(p, s, 0),
                  controller="c1" if set_name == "final" else "schedule", cfg=bench.FINAL_CFG)
    return set_name, p, s, 100 * r["in_band"], r["longest_above_h"], r["delivered_ml"], r["wasted_ml"], len(r["locks"])


def quick():
    from multiprocessing import Pool
    ensure_built()
    saved = {(r["set"], r["profile"], r["scenario"]): r
             for r in json.load(open(os.path.join(RES, "validation_summary.json")))
             if r["set"] in ("final", "schedule") and r["rep"] == 0}
    jobs = [(st, p, s) for st in ("final", "schedule") for p in PLANTS for s in ROOMS]
    t0 = time.time()
    with Pool() as pool:
        rows = pool.map(_job, jobs)
    print("\n%-9s %-10s %-11s %9s %9s %9s %9s %6s  %s" % (
        "design", "plant", "room", "in band%", "above h", "water ml", "wasted", "locks", "same as report?"))
    same = 0
    for st, p, s, inb, above, water, wasted, locks in rows:
        sv = saved.get((st, p, s))
        ok = sv is not None and abs(inb - 100 * sv["in_band"]) < 0.01 and abs(water - sv["delivered_ml"]) < 0.5 \
            and abs(wasted - sv["wasted_ml"]) < 0.5 and abs(above - sv["longest_above_h"]) < 0.01
        same += ok
        print("%-9s %-10s %-11s %9.2f %9.2f %9.0f %9.1f %6d  %s" % (
            st, p, s, inb, above, water, wasted, locks,
            "yes" if ok else "NO (saved: %.2f%%, %.0f ml)" % (100 * sv["in_band"], sv["delivered_ml"]) if sv else "?"))
    print("\n%d of %d runs give the same numbers as the report (%.0f s)." % (same, len(rows), time.time() - t0))
    if same < len(rows):
        print("Small differences can come from a different compiler or NumPy version; large ones mean the code changed.")


def demo(plant="pothos", room="hot_dry"):
    ensure_built()
    import bench
    from model import PROFILES
    import matplotlib.pyplot as plt
    if plant not in PLANTS or room not in ROOMS:
        sys.exit("plant must be one of %s, room one of %s" % (PLANTS, ROOMS))
    print("Running 14 simulated days for %s in a %s room ..." % (plant, room))
    r = bench.run(plant, room, seed=bench.run_seed(plant, room, 0), cfg=bench.FINAL_CFG)
    s = bench.run(plant, room, seed=bench.run_seed(plant, room, 0), controller="schedule", cfg=bench.FINAL_CFG)
    pr = PROFILES[plant]
    fig, ax = plt.subplots(figsize=(11, 4.8))
    ax.axhspan(pr["lower"], pr["upper"], color="#2e7d32", alpha=0.10, label="target band")
    ax.plot(s["log_t"] / 86400, s["log_w"], color="#9e9e9e", lw=1.2, label="fixed schedule (baseline)")
    ax.plot(r["log_t"] / 86400, r["log_w"], color="#1565c0", lw=1.6, label="our controller")
    for t, _, _ in r["doses"]:
        ax.axvline(t / 86400, ymin=0, ymax=0.03, color="#1565c0", lw=0.8)
    ax.set_xlabel("day")
    ax.set_ylabel("usable soil water W (%)")
    ax.set_xlim(0, 14)
    ax.set_title("%s, %s room: controller %.1f%% in band, %d doses, %.2f L  |  schedule %.1f%% in band, %.0f ml wasted"
                 % (plant, room, 100 * r["in_band"], len(r["doses"]), r["delivered_ml"] / 1000,
                    100 * s["in_band"], s["wasted_ml"]), fontsize=10)
    ax.legend(loc="lower left", fontsize=9)
    fig.tight_layout()
    out = os.path.join(ROOT, "demo_%s_%s.png" % (plant, room))
    fig.savefig(out, dpi=130)
    print("Saved", out)
    plt.show()


def faults():
    ensure_built()
    import run_faults
    from multiprocessing import Pool
    with Pool() as pool:
        res = pool.map(run_faults.fault_job, list(enumerate(run_faults.FAULT_CASES)), chunksize=1)
    print("\n%-3s %-14s %-10s %-11s %-8s %-12s %s" % ("#", "fault", "plant", "room", "caught?", "caught after",
                                                        "doses given before the lock"))
    for i, f in enumerate(res, 1):
        d = f["detection_s"]
        after = "-" if d is None else ("%.0f s" % d if d < 120 else "%.0f min" % (d / 60))
        print("%-3d %-14s %-10s %-11s %-8s %-12s %d" % (
            i, f["kind"], f["profile"], f["scenario"], "yes" if f["detected"] else "NO", after, f["doses_before_lock"]))
    print("\n%d of %d faults caught." % (sum(bool(f["detected"]) for f in res), len(res)))


def _backup():
    dst = os.path.join(ROOT, "results_saved")
    if not os.path.exists(dst):
        shutil.copytree(RES, dst)
        print("Saved the original results to results_saved/")
    return dst


def _py(script):
    print("\n=== %s ===" % script, flush=True)
    t0 = time.time()
    subprocess.run([sys.executable, os.path.join(ROOT, script)], check=True, cwd=ROOT)
    print("(%.0f s)" % (time.time() - t0))


def _compare(a, b, path=""):
    """Numbers that differ between two report_numbers.json trees."""
    out = []
    if isinstance(a, dict) and isinstance(b, dict):
        for k in sorted(set(a) | set(b), key=str):
            out += _compare(a.get(k), b.get(k), "%s.%s" % (path, k) if path else str(k))
    elif isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        for i, (x, y) in enumerate(zip(a, b)):
            out += _compare(x, y, "%s[%d]" % (path, i))
    elif isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool):
        if abs(a - b) > 1e-6 * max(1.0, abs(a), abs(b)):
            out.append((path, a, b))
    elif a != b:
        out.append((path, a, b))
    return out


def broker():
    _backup()
    _py("broker/mqtt_tests.py")


def full():
    ensure_built()
    saved = _backup()
    for s in ("sim/run_validation.py", "sim/run_faults.py", "sim/run_realism.py", "sim/run_reboot.py",
              "advisor/test_advisor.py"):
        _py(s)
    try:
        _py("broker/mqtt_tests.py")
    except (subprocess.CalledProcessError, SystemExit):
        print("Broker tests skipped (Mosquitto not available); the saved broker results are kept.")
    _py("sim/report_numbers.py")
    _py("figures/make_plots.py")
    diffs = _compare(json.load(open(os.path.join(saved, "report_numbers.json"))),
                     json.load(open(os.path.join(RES, "report_numbers.json"))))
    timing = [d for d in diffs if d[0].startswith(("mqtt", "lwt", "commands"))]
    other = [d for d in diffs if d not in timing]
    print("\n=== Comparison with the numbers in the report ===")
    print("Simulation, fault, reboot and advisor numbers: %s" % (
        "all identical" if not other else "%d differ" % len(other)))
    for p, a, b in other[:40]:
        print("   %-55s report %s  now %s" % (p, a, b))
    print("Broker timing numbers that changed: %d (latency and last-will times depend on the PC, "
          "so these are expected to change slightly)" % len(timing))


WOKWI_ID = "t21-mt7q4x"          # must match DEVICE_ID in wokwi/sketch.ino
PUBLIC_BROKER = "test.mosquitto.org"


def _port_open(port, host="127.0.0.1"):
    import socket
    with socket.socket() as s:
        s.settimeout(0.3)
        return s.connect_ex((host, port)) == 0


def system(argv):
    import argparse
    import webbrowser
    ap = argparse.ArgumentParser(prog="run.py system")
    ap.add_argument("--wokwi", action="store_true", help="use the Wokwi device instead of the virtual one")
    ap.add_argument("--id", default=None)
    ap.add_argument("--profile", default="pothos", choices=PLANTS)
    ap.add_argument("--room", default="normal", choices=ROOMS)
    ap.add_argument("--speed", type=int, default=60)
    ap.add_argument("--fresh", action="store_true", help="delete the stored history and device flash first")
    ap.add_argument("--public-broker", default=PUBLIC_BROKER)
    ap.add_argument("--public-port", type=int, default=1883)
    ap.add_argument("--no-browser", action="store_true")
    a = ap.parse_args(argv)
    dev = a.id or (WOKWI_ID if a.wokwi else "pot1")
    if not a.wokwi:
        ensure_built()
    sys.path.insert(0, os.path.join(ROOT, "broker"))
    from mqtt_tests import find_mosquitto
    exe = find_mosquitto()
    if exe is None:
        sys.exit("Mosquitto not found. Install it from mosquitto.org/download (or set MOSQUITTO).")
    if _port_open(18830):
        sys.exit("Port 18830 is busy: is the system already running in another window?")
    if a.fresh:
        for f in [os.path.join(ROOT, "backend", "saksi.db")] + [
                os.path.join(ROOT, "device", n) for n in os.listdir(os.path.join(ROOT, "device"))
                if n.startswith(("nvs_", "clock_"))]:
            if os.path.exists(f):
                os.remove(f)
        print("Fresh start: history and device flash deleted.")
    conf = "broker/mosquitto.conf"
    if a.wokwi:
        conf = "broker/mosquitto-wokwi.conf"
        base = open(os.path.join(ROOT, "broker", "mosquitto.conf")).read()
        with open(os.path.join(ROOT, conf), "w") as f:
            f.write(base + """
# ---- Bridge to the public broker that the Wokwi ESP32 can reach (generated by run.py) ----
# The free Wokwi plan only lets the simulated ESP32 reach the internet, not this PC.
# Only this device's topics are forwarded; settings and commands go out, data comes in.
connection wokwi-bridge

local_username device

local_password test-device-pw

address %s:%d

remote_clientid akilli-saksi-bridge-%s
cleansession true
try_private false
topic saksi/%s/telemetri in 0
topic saksi/%s/olay in 1
topic saksi/%s/durum in 1
topic saksi/%s/ayar out 1
topic saksi/%s/komut out 1
""" % (a.public_broker, a.public_port, dev, dev, dev, dev, dev, dev))
    procs = []
    py = sys.executable
    import signal

    def _stop(*_):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, _stop)      # also stop the children when this window is closed or killed
    try:
        log = open(os.path.join(ROOT, "broker", "mosquitto.log"), "w")
        procs.append(("broker", subprocess.Popen([exe, "-c", conf], cwd=ROOT, stdout=log, stderr=subprocess.STDOUT)))
        for _ in range(50):
            if _port_open(18830):
                break
            time.sleep(0.1)
        else:
            raise SystemExit("The broker did not start (see its messages above).")
        procs.append(("backend", subprocess.Popen([py, "backend/server.py"], cwd=ROOT)))
        every = "24" if a.speed > 1 else "168"
        procs.append(("advisor", subprocess.Popen([py, "advisor/service.py", "--every", every], cwd=ROOT)))
        if not a.wokwi:
            procs.append(("device", subprocess.Popen([py, "device/virtual_device.py", "--id", dev, "--profile",
                                                      a.profile, "--room", a.room, "--speed", str(a.speed)],
                                                     cwd=ROOT)))
        for _ in range(50):
            if _port_open(8080):
                break
            time.sleep(0.1)
        print("\n=== Akilli Saksi is running. Panel: http://localhost:8080   (Ctrl+C stops everything) ===")
        if a.wokwi:
            print("Now open the Wokwi project and press Start. Device id: %s (bridge to %s)" % (dev,
                                                                                         a.public_broker))
        print(flush=True)
        if not a.no_browser:
            webbrowser.open("http://localhost:8080")
        while all(p.poll() is None for _, p in procs):
            time.sleep(0.5)
        for name, p in procs:
            if p.poll() is not None:
                print("%s stopped (exit code %s); stopping the rest." % (name, p.returncode))
    except KeyboardInterrupt:
        print("\nStopping ...")
    finally:
        for _, p in reversed(procs):
            if p.poll() is None:
                p.terminate()
        for _, p in procs:
            try:
                p.wait(5)
            except subprocess.TimeoutExpired:
                p.kill()


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "help"
    if cmd == "build":
        import build
        build.build()
    elif cmd == "quick":
        quick()
    elif cmd == "demo":
        demo(*sys.argv[2:4])
    elif cmd == "faults":
        faults()
    elif cmd == "broker":
        broker()
    elif cmd == "full":
        full()
    elif cmd == "system":
        system(sys.argv[2:])
    else:
        print(__doc__)
