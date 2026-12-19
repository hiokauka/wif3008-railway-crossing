# WIF3008 Real-Time Systems: Railway Crossing Simulation

## Team Members
1. Abdul Rauf Hazim Bin Harisi (Team Lead & System Architect)
2. Muhammad Aliff Huzaiman Bin Kamal Azwan (Timing & Stress-Test Analyst )
3. Muhammad Ameer Muadz Bin Harun (Real-Time Comms Engineer)
4. Shahir Izzat Danial (Scheduling & Kernel Engineer )
5. Qamarul Anuar Hasrin (Tech Editor, Media & Verification Lead)

## Quick Links
- **Wokwi Simulation:** https://wokwi.com/projects/483845830677080065
- **Final Submitted Commit:** `[Fill in Week 12]`

## Folder Structure
- `/src` — ESP32-C3 Arduino/FreeRTOS source code (`sketch.ino`, `diagram.json`)
- `/logs` — Raw Serial Monitor traces (Normal, Stress, FIFO, Urgent-first)
- `/docs` — Group contract, architecture diagrams, and scheduling predictions

## How to Reproduce (Week 12)
- Board: ESP32-C3 (Wokwi Arduino template)
- FreeRTOS Tick Rate: `1000 Hz` (1 tick = 1 ms) — verify with `portTICK_PERIOD_MS`
- Clock Source: `esp_timer_get_time()` / `millis()`