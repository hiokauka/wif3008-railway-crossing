# AI Use Log: Role 2 Scheduling and Kernel (Part 2)

- **Tool:** Claude (Anthropic, Claude Opus 5.6)
- **Helped with:** writing the first version of `src/sketch.ino` (four tasks, queues, mutex, semaphore, calibrated busy-wait load and timestamp trace), checking it against the project brief, reading the Normal and Stress logs, and drafting the synchronisation note for Part 2.1.
- **How the output was used:** the code was committed to our repository with my two logs (commit `9e1299f`). The synchronisation note is in `docs/part_2_sync_objects.md` and is used in Part 2.1 of the report.
- **What was corrected:** the first Stress version changed two workload parameters. The brief allows only one, so it was changed to vary only the computation per `T2` job (2 ms to 14 ms).
- **How it was verified:** I ran Normal and Stress in Wokwi myself and saved the raw logs. Job counts, worst response times and deadline misses were compared with the firmware summary and with an earlier test run by Claude, and the summary figures matched to within 20 microseconds, with the same misses.
