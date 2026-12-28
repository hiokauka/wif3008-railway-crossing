# WIF3008 Real-Time Systems: Railway Crossing Simulation

Single-board **ESP32-C3 (Arduino + FreeRTOS)** simulation of an automated railway crossing control system on Wokwi, covering architecture & task design (Part 1), CPU scheduling & timing verification under Normal vs. Stress loads (Part 2), and FIFO vs. Urgent-first communication policy verification (Part 3).

## Team Members

1. **Abdul Rauf Hazim Bin Harisi** — Team Lead & System Architect
2. **Muhammad Aliff Huzaiman Bin Kamal Azwan** — Timing & Stress-Test Analyst
3. **Muhammad Ameer Muadz Bin Harun** — Real-Time Comms Engineer
4. **Shahir Izzat Danial** — Scheduling & Kernel Engineer
5. **Qamarul Anuar Hasrin** — Tech Editor, Media & Verification Lead

## Quick Links

* **Runnable Wokwi Simulation:** https://wokwi.com/projects/483845830677080065
* **Submitted Version / Commit:** `[Tag v1.0-submission / commit SHA — fill at final Week 12 freeze]`

---

## Repository Structure

* `/src` — ESP32-C3 Wokwi project files:
  * `sketch.ino` — FreeRTOS tasks (`T1_GateControl`, `T2_TrackMonitor`, `T3_LinkManager`, `T4_DiagLogger`), sync primitives, calibrated busy-wait load, RAM trace logger, and Part 3 collision workload (`FIFO` / `Urgent-first`).
  * `diagram.json` — Wokwi ESP32-C3 board wiring (`board-esp32-c3-devkitm-1` + Serial Monitor).
* `/logs` — Raw Wokwi Serial Monitor traces:
  * `normal.txt` — Part 2 Normal workload (`T2` load = `2 ms`)
  * `stress.txt` — Part 2 Stress workload (`T2` load = `14 ms`)
  * `fifo.txt` — Part 3 collision workload under `FIFO` link policy
  * `urgent_first.txt` — Part 3 collision workload under `URGENT_FIRST` link policy
* `/docs` — Design & communication documentation:
  * `part_1_architecture_and_task_design.md` — Timing requirements, task table, architecture diagram, message path, and scheduling predictions.
  * `part_3_communication_design.md` — Policy design, 36-message collision workload, predictions, trace verification, and trade-off analysis.
* `/scripts` — Python analysis & plotting scripts:
  * `analyze_timing.py` — Parses raw Part 2 logs and generates per-job & summary CSV metrics.
  * `plot_predicted_gantt.py` — Simulates ideal single-core FreeRTOS schedules and plots `[0, 100] ms` predicted Gantt charts.
  * `plot_trace_comparison.py` — Plots predicted vs. observed trace comparisons and generates `trace_vs_prediction_table.csv` + `trace_vs_prediction_analysis.md`.
* `/results` — Generated CSV tables, 300 DPI Gantt/comparison plots (`*.png`), timing assumptions (`task3_assumptions.md`), trace analysis (`trace_vs_prediction_analysis.md`), and Role 3 AI use log (`ai_use_log_task3.md`).

---

## Simulation Environment & Clock Configuration

* **Board:** ESP32-C3 (`board-esp32-c3-devkitm-1`, Wokwi Arduino template)
* **FreeRTOS Tick Rate:** `1000 Hz` (`portTICK_PERIOD_MS = 1`; tick-to-millisecond conversion: `ms = ticks * portTICK_PERIOD_MS`)
* **Common Timestamp Clock:** `esp_timer_get_time()` in microseconds (`ms = us / 1000`), aligned with `epochTick` at `t = 0` (`50 ms` after setup calibration)
* **Hard Deadlines:** `15 ms` local (`T1_GateControl`), `20 ms` end-to-end (`URGENT` train alert), `20 ms` (`T2_TrackMonitor`), `50 ms` (`T4_DiagLogger`)
* **Busy-Wait Calibration:** Calibrated once at boot against `esp_timer_get_time()` (`loops_per_us = 3.865`, `busyWork(3000) measured 3014 us`)

---

## How to Reproduce

### 1. Run Wokwi Simulations (Generate Raw Logs)

1. Open the [Wokwi project](https://wokwi.com/projects/483845830677080065) (or load `src/sketch.ino` and `src/diagram.json` into a Wokwi ESP32-C3 Arduino template).
2. Set the three compile-time flags at the top of `src/sketch.ino` according to the table below:

| Target Log | `STRESS` | `COMMS_TEST` | `URGENT_FIRST` | Workload Summary |
| :--- | :---: | :---: | :---: | :--- |
| `logs/normal.txt` | `0` | `0` | `0` | Part 2 Normal: `RUN_MS = 1000`, `T2` load = `2 ms`, `T4` = `6 ms`, `T1` = `3 ms`, link = `10 ms`, FIFO |
| `logs/stress.txt` | `1` | `0` | `0` | Part 2 Stress: changes **one parameter only** (`T2` load = `14 ms`), FIFO |
| `logs/fifo.txt` | `0` | `1` | `0` | Part 3 Comms: 36 fixed messages (13 urgent, 23 routine) in 12 rounds (`100 ms` apart), FIFO |
| `logs/urgent_first.txt` | `0` | `1` | `1` | Part 3 Comms: identical 36-message workload, Urgent-first (FIFO within each class) |

3. Start the simulation, wait until `--- END ---` appears in the Serial Monitor, and copy the full trace output.

### 2. Re-run Python Analysis & Plots

Requires Python 3 with `pandas` and `matplotlib`:

```bash
pip install pandas matplotlib
python scripts/analyze_timing.py
python scripts/plot_predicted_gantt.py
python scripts/plot_trace_comparison.py
```

Outputs are written to `/results` (`normal_metrics.csv`, `stress_metrics.csv`, `summary_comparison.csv`, `trace_vs_prediction_table.csv`, `trace_vs_prediction_analysis.md`, and the four `*.png` Gantt/comparison charts).

---

## Key Verified Results

### Part 2 — Scheduling & Timing Verification (`logs/normal.txt` vs. `logs/stress.txt`)

| Metric | Normal (`T2 = 2 ms`) | Stress (`T2 = 14 ms`) |
| :--- | :---: | :---: |
| `T1_GateControl` local worst response / misses (`D = 15 ms`) | `3.099 ms` / `0 of 70` | `3.099 ms` / `0 of 70` |
| `T1_GateControl` urgent E2E worst / misses (`D = 20 ms`) | `15.095 ms` / `0 of 10` | `38.095 ms` / `10 of 10` |
| `T2_TrackMonitor` worst response / misses (`D = 20 ms`) | `5.221 ms` / `0 of 50` | `20.549 ms` / `13 of 50` |
| `T4_DiagLogger` worst response / misses (`D = 50 ms`) | `9.393 ms` / `0 of 20` | `329.858 ms` / `19 of 20` |
| Dropped messages / lost trace rows | `0` / `0` | `0` / `0` |

### Part 3 — Real-Time Communication Policy (`logs/fifo.txt` vs. `logs/urgent_first.txt`)

| Metric (36 Messages: 13 Urgent, 23 Routine; `D = 20 ms`) | FIFO | Urgent-First |
| :--- | :---: | :---: |
| Urgent deadline misses | `12 of 13` | `5 of 13` |
| Urgent E2E response (avg / worst) | `33.1 ms` / `56.1 ms` | `19.1 ms` / `30.1 ms` |
| Routine E2E response (avg / worst) | `19.3 ms` / `35.1 ms` | `27.2 ms` / `61.1 ms` |
| Overall mean E2E (all 36 messages) | `24.3 ms` | `24.3 ms` |
