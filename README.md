# Akıllı Saksı — Team 21 (Interdisciplinary Design Project, Fall 2026)

Simulation-based smart indoor plant pot: closed-loop watering from a capacitive soil-moisture probe,
MQTT interface with per-account access control, web panel and an advisory-only AI.
Product type: software-only (hardware represented virtually in Wokwi).

## See it working (one command)

```sh
pip install -r requirements.txt
python run.py system          # broker + backend + advisor + virtual device; the panel opens at http://localhost:8080
```

The virtual device runs the same device code as the ESP32 at 60x speed (a day takes 24 minutes).
Use the **Demo controls** at the bottom of the panel: make the soil dry faster, pull the probe out,
empty the tank, cut the Wi-Fi or restart the device, and watch the device react. `--fresh` starts
with an empty history; `--profile fern --room hot_dry` changes the start conditions.
For the ESP32 in Wokwi, see [wokwi/README.md](wokwi/README.md) (`python run.py system --wokwi`).

## Folder structure

| Path | Content |
|---|---|
| `firmware/src/core/` | Portable control core (`controller.h/.cpp`): state machine, fault detection, 24 h buffer. Same source for the ESP32 and the PC test bench. |
| `firmware/src/app/` | Device application layer (`device_app.h/.cpp`): topics and JSON messages, events, settings from the panel, lock saved in flash, OLED text. Same source for the ESP32 and the PC virtual device. |
| `firmware/native/` | C wrappers and `build.py` for the PC library (`saksi.dll` / `libsaksi.so`) |
| `wokwi/` | ESP32 sketch, circuit (`diagram.json`), soil-and-tank custom chip, libraries, guide |
| `device/virtual_device.py` | PC virtual device: device code + plant model, connected with the `device` account |
| `backend/server.py` | Backend: MQTT client (`panel` account), SQLite 14-day history, REST API, live push |
| `web/index.html` | Web panel (one file, no build step) |
| `advisor/service.py` | Advisor service (`ai` account): weekly summary → rule layer → `oneri` |
| `tests/e2e.py` | End-to-end test of the integrated system (T16) |
| `sim/model.py` | Plant–soil water balance (FAO-56) and capacitive probe / ADC model |
| `sim/bench.py` | Software-in-the-loop bench: drives the compiled core every 2 s of simulated time |
| `sim/run_validation.py` | 198 runs: R1, R2, R5, R12, false locks, sensitivity, worst-case corners |
| `sim/run_faults.py` | 20 fault injections (R3) and 4 Wi-Fi outages (R4) |
| `sim/run_realism.py` | 9 runs under harsher conditions (probe drift, slower soaking, higher water loss) |
| `sim/run_reboot.py` | Restart 1 h after each fault locked: without / with the lock restored from flash (T14) |
| `sim/report_numbers.py` | Collects every number quoted in the final report into `results/report_numbers.json` |
| `broker/` | Mosquitto config, ACL, test accounts and `mqtt_tests.py` (ACL, commands, last-will timing, latency) |
| `advisor/` | Rule table + validator + rule-only advisor (`rules.py`) and tests (`test_advisor.py`) |
| `figures/` | Scripts for all figures, diagrams and the schematic |
| `results/` | Raw results (JSON) of every test |

## Run it on your PC (Windows, macOS or Linux)

You need Python 3.10+ and a C++ compiler; Mosquitto only for the broker tests.

```sh
pip install -r requirements.txt
python run.py build                  # compiles the firmware core (saksi.dll / libsaksi.dylib / libsaksi.so)
python run.py quick                  # ~1 min: 18 main runs, compared with the report's numbers
python run.py demo pothos hot_dry    # one 14-day run as a chart (also saved as demo_*.png)
python run.py faults                 # the 20 injected faults and how fast each is caught
python run.py broker                 # ACL, command, latency and last-will tests on a real Mosquitto
python run.py full                   # everything (~8 min), then compares every report number
python run.py system                 # the whole product with the virtual device (see above)
python tests/e2e.py                  # end-to-end test of broker + backend + advisor + device (~7 min)
```

`quick`, `demo` and `faults` do not touch `results/`. `full` and `broker` overwrite it after copying the
originals to `results_saved/`. The simulation is seeded, so every simulation number should come out
identical; broker latency and last-will times depend on the PC and change slightly.

Compiler on Windows: MSYS2 (`pacman -S mingw-w64-ucrt-x86_64-gcc`, then add `C:\msys64\ucrt64\bin` to PATH),
or run from a Visual Studio "Developer PowerShell" (cl.exe). Mosquitto on Windows: install from
mosquitto.org; `run.py` finds it in `C:\Program Files\mosquitto` (or set the `MOSQUITTO` variable).
On Linux the passwd/acl files must be readable by the mosquitto user.

The individual scripts (`sim/run_validation.py`, `sim/run_faults.py`, ...) still work on their own.

## Key parameters (final design)

ADC every 2 s · moisture value = mean of 5 readings every 10 s · watering starts at lower + 3 ·
35 ml dose (relay 2.1 s) · 20 min soak · stop at fill target = upper − 12 · stuck sensor = 10 identical raw readings ·
no-response lock after 3 doses with rise < 3.75 points · 420 ml / 24 h cap pauses dosing (warning) ·
telemetry every 60 s, 1,440-record (24 h) buffer · MQTT keep-alive 15 s ·
`reset_lock` only on the non-retained `saksi/{id}/komut` topic · the ESP32 code must save the fault code in
NVS when a lock starts and call `restore_lock()` at start-up · the relay is switched off by a one-shot timer
(2.1 s), not by the 2 s loop.
