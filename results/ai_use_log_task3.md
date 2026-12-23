# AI Use Log: Role 3 Timing and Stress-Test Analysis

## GitHub Copilot (VS Code)

- Repository inventory and source/trace inspection.
- Python analysis scripts for raw-log parsing and metric extraction.
- Drafting and revision of the Role 3 timing assumptions and trace analysis.
- Read-only audit of rubric coverage, source constants, CSV math, plots, and handoff readiness.

## Gemini

- Prompt design for the strict read-only Role 3 audit.
- Visual and mathematical review of predicted-versus-observed plots.
- Detection of `DT_MS=0.1` float residuals in the Gantt model.
- Verification of the Stress T3 queue-wait split: `36.286 ms` ROUTINE versus `7.741 ms` URGENT.
- Verification of the Stress T2 double-preemption response comparison.

## Antigravity

- Full independent audit and repair of Role 3 scripts, plots, CSV tables, and Markdown docs while enforcing read-only SHA-256 guards on `src/sketch.ino`, `docs/`, and `logs/`.
- Caught and fixed `add_segment()` in `scripts/plot_predicted_gantt.py` failing to update float `"end"` when merging contiguous segments (which dropped Normal `T1` job 5 `80->82 ms` and Stress `T2` job 2 `40->50 ms` from rendered plots) and merging across distinct `job_id`s.
- Caught and fixed `T3_LinkManager` loop timing in `scripts/plot_predicted_gantt.py` to model `T1` (priority 3) preempting immediately on `xQueueSend(gateQueue, ...)` before `T3` loops back to `linkGet()`, removing the stale hardcoded `"7.0"` in `table_metrics()`, and documenting the equal-priority `T2` vs `T3` tie-breaking assumption.
- Caught and fixed `scripts/plot_trace_comparison.py` simulating only `[0, 100] ms` for Stress instead of cropping a full `[0, 1000] ms` simulation to `[-2, 142] ms`, added `URGENT` / `U` white semi-transparent pill labels inside orange `URGENT` `T2` bars, derived all analysis figures dynamically, and separated `T3` `36.286 ms` ROUTINE max wait from `7.741 ms` URGENT wait causing `T1` job 13's `38.095 ms` e2e latency.
- Caught and fixed `T3_LinkManager` `local_misses` / `local_miss_pct` in `summary_comparison.csv` to report `N/A` instead of `0` / `0.0`.

## Deterministic Verification

1. Record and re-verify unchanged SHA-256 hashes for `src/sketch.ino`, `docs/part_1_architecture_and_task_design.md`, `logs/normal.txt`, and `logs/stress.txt`.
2. Re-parse every raw log row (210 Normal, 210 Stress) and compare job counts, worst response, local misses, alerts, gate state, dropped messages, and trace-loss totals exactly with firmware `--- SUMMARY ---` lines.
3. Confirm zero negative start delays, zero negative response times, zero duplicate `(task, job)` keys, `NaN`/`N/A` for non-T1 `e2e_miss_20ms`, and `N/A` for `T3` deadline misses across all summary tables.
4. Assert exact integer equality `sum(plotted_segment_durations_us) == job.duration` for every completed `T1`, `T2`, and `T4` CPU job in both `[0, 100] ms` and `[0, 1000] ms` simulations.
5. Verify every `T1/T2/T3/T4` metric in `trace_vs_prediction_table.csv` matches the repaired simulator and `summary_comparison.csv`, with zero occurrences of `103%` labeled as wall-clock utilization.
6. Verify all 4 PNGs exist, are 300 DPI, and are newer than their generator scripts.
7. Manual spot-check T4 job 1: release `50.000 ms`, deadline `100.000 ms`, finish `118.917 ms`; T1 URGENT job 0: event `0 us`, release `24000 us`, finish `27095 us`, end-to-end `27095 us` in Stress; T1 URGENT job 13 (`msg_id=14`): event `200000 us`, release `235000 us`, finish `238095 us`, end-to-end `38095 us`.
