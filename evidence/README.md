# Manual test evidence — 13 December 2026

PC virtual device screenshots (not Wokwi):
- `pc_tank_low.png`: E3 warning and earlier 35 ml watering event.
- `pc_tank_recovery.png`: E3 cleared after refill.
- `pc_e5_fault.png`: E5 after three unsuccessful doses.
- `pc_restart_safety.png`: E5 lock retained after virtual restart.
- `pc_offline_detection.png`: dashboard offline warning only; extended offline watering and replay not manually verified.
- `pc_profile_switch.png`: Fern profile applied and watering event.
- `pc_advisor.png`: rule-based recommendation with reason and acknowledgment/dismissal options; not LLM evaluation.

Wokwi screenshots:
- `wokwi_simulation.png`: running circuit, Wi-Fi and MQTT serial messages (before broker change); Figure 8 candidate.
- `wokwi_oled.png`: local display, online (not offline or refresh timing verification).
- `wokwi_dashboard_connected.png`: successful inbound telemetry after switching public broker and adding local bridge credentials. Not proof of reverse commands.

Report placement: Figure 8 in Section 6.2; selected verification screenshots in Section 7.3. No physical hardware was tested.
