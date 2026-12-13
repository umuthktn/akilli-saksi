# Akıllı Saksı in Wokwi (ESP32)

The Wokwi project is the virtual hardware of the report (Figure "schematic", Appendix C):
ESP32 DevKit-C, capacitive probe, DHT22, LDR, float switch, relay + pump, 0.96" OLED.
The probe, the soil and the tank are one **custom chip, `soil-pot`**: it runs the same
plant–soil model as the test bench (`sim/model.py`), so the pot dries out, takes up the
35 ml doses and empties the tank like the simulated one.

The watering logic is not in `sketch.ino`. It is `controller.cpp` (the tested control core)
and `device_app.cpp` (messages, settings, saved lock), the same files the PC virtual device
uses. `python run.py build` copies them here from `firmware/src/`, so never edit the copies.

## 1. Create the project on wokwi.com (free account)

1. Open <https://wokwi.com>, sign in, **New Project → ESP32** (Arduino).
2. Replace the content of `sketch.ino` and `diagram.json` with the files in this folder.
3. Add the other files with the same names: click the small **▾** next to the file tabs →
   **New file…** (or **Upload file(s)…**), then paste the content:
   - `controller.h`, `controller.cpp`, `device_app.h`, `device_app.cpp`
   - `soil-pot.chip.json`, `soil-pot.chip.c` (Wokwi compiles the custom chip by itself)
   - `libraries.txt` (PubSubClient, Adafruit SSD1306, Adafruit GFX, DHT sensor library for ESPx)
4. **Save** (Ctrl+S). Copy the project link: it goes into the report (Appendix A step 10, Appendix B).

## 2. Connect it to your PC

The free Wokwi plan lets the simulated ESP32 reach the internet, but not your PC (that
needs the paid "Private Gateway"). So the device talks to the public broker
`test.mosquitto.org`, and your local Mosquitto **bridges** only this device's topics to the
secured local broker that the backend, panel and advisor use. The bridge uses the existing
local demo device account for its local topic permissions:

```
python run.py system --wokwi
```

This starts Mosquitto (with the bridge), the backend and the advisor, and opens the panel at
<http://localhost:8080>. Then press the green **Start** button in Wokwi.
The serial monitor should show `MQTT connected`, and the panel shows device `t21-mt7q4x`.

> The public broker is shared by everyone. Only data without personal information is sent
> (report 4.3), and anyone who knows the device id could send it settings. This is acceptable
> for the demo only; the product uses its own broker with accounts and TLS.

## 3. What to try

Click the **soil-pot** chip while the simulation runs to open its sliders.

| Try | Do | You should see |
|---|---|---|
| Watering | Drying speed **20** | soil dries; at 38 % the blue **Pump** LED flashes, OLED shows `Soaking`, panel shows `Watered 35 ml`; stops at 63 % (pothos) |
| Probe pulled out (E5) | Probe **1** (air) | 3 doses without a rise, then `LOCK E5`; panel alert with **Reset** |
| Release the lock | Probe back to **0**, press **Reset** on the panel | `Lock released from the panel` |
| Lock survives a restart | Wokwi starts every simulation with empty flash, so show this with the virtual device (`python run.py system`, demo box → *Restart*); it runs the same `device_app.cpp` | `Device started; lock E5 kept from flash` |
| Tank low (E3) | set `"tankMl": "300"` on the chip in `diagram.json`, restart | after a few doses `LOCK E3`; press **Refill tank** button → resumes by itself |
| Room climate / advisor | click the **DHT22**, set humidity to 20 % | after one device day (24 min at speed 60) the panel shows a humidity suggestion |
| Calibration | panel → *Calibrate probe…*: Probe **1** → Capture, Probe **2** → Capture, then back to **0** | `Settings applied` event with the new air/water readings |

`DEMO_SPEED 60` in `sketch.ino` and `"speed": "60"` on the chip make one real second one
device minute. Set both to `1` for real time (the product).

## 4. If something does not work

- **The moisture value is wrong** (for example below 0 % or above 100 % with the probe in
  the soil): Wokwi's virtual ADC may use a different full-scale voltage. Set `"adcRef": "3.3"`
  on the soil chip in `diagram.json`, or run the calibration wizard (above).
- **`MQTT connect failed`**: the public broker may be down or blocked. Use another one in
  both places: `MQTT_HOST` in `sketch.ino` and `python run.py system --wokwi --public-broker broker.hivemq.com` (set `MQTT_HOST` to the same host).
- **Two people use the same project**: change `DEVICE_ID` in `sketch.ino` and start with
  `python run.py system --wokwi --id <the new id>`.
- **Nothing on the panel, but MQTT connected**: the PC must be able to reach the public broker
  on port 1883 (some university networks block it; try a phone hotspot).
- The simulation may run slower than real time on the free plan. The device clock follows the
  simulated time, so nothing breaks; it only takes longer.

## 5. Manual verification (13 December 2026)

The Wokwi firmware compiled and ran, the OLED displayed the sensor readings, and the local panel received telemetry for `t21-mt7q4x` after switching to `test.mosquitto.org` with the local bridge credentials configured. The readings matched (41% moisture, 22 °C, 50% RH, 899 lux). See `../evidence/`. The two changes were not isolated experimentally. This verifies inbound telemetry, not full bidirectional or offline Wokwi operation.
