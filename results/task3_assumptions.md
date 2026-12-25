# Role 3 Timing and Stress-Test Assumptions

## System Assumptions

- Target: single-core ESP32-C3 running Arduino/FreeRTOS.
- FreeRTOS uses preemptive priority scheduling.
- Tick rate: `1000 Hz`; `tick_ms=1`; `portTICK_PERIOD_MS=1`.
- T2 and T3 have Priority 2. T3 is created before T2.
- Equal-priority T2 and T3 do not form a CPU preemption pair during link waits because T3 uses `vTaskDelay` and performs no CPU work while waiting on the link.
- After `vTaskDelay(10 ms)` expires, T3 calls `trace()` and `xQueueSend(gateQueue, &m, portMAX_DELAY)` — T1 (Priority 3) preempts immediately *before* T3 loops back to `linkGet()`. Therefore, T3 cannot begin the next message's 10 ms link wait until T1 blocks and T3 regains the CPU.
- Equal-priority tie-breaking assumption (T2 vs T3 when T1 blocks): in the zero-overhead ideal simulator, T3 (created before T2 and resuming immediately after `xQueueSend`) runs first, consumes 0 µs to dequeue the next FIFO message from `linkQueue`, and immediately blocks in `vTaskDelay(10 ms)`, returning the CPU to T2. On real ESP32-C3 FreeRTOS with `configUSE_TIME_SLICING=1`, a runnable T2 finishes the current 1 ms tick before T3 runs on the next tick boundary (observed in Stress, e.g., `T3` job 2 starts at `51.007 ms` after `T1` job 1 finishes at `50.099 ms`).
- In Stress at `t = 20 ms`, zero-overhead `T4` job 0 finishes exactly at `20.000 ms` and enqueues before `T2` job 1 runs; in the real trace, `+0.147 ms` overhead leaves `T4` job 0 unfinished at `20.000 ms`, so `T2` job 1 preempts it and enqueues `msg_id=2` before `T4` job 0 enqueues `msg_id=3`.
- `xQueueSend` from T2 does not immediately preempt T2.
- Initial phase is `t=0`, aligned at `epochTick`.
- Context-switch overhead, Serial-print overhead, and other scheduler overhead are zero in the ideal model.
- `gateMutex` hold time is negligible. Priority inheritance is assumed not to add measurable delay.
- All times are ideal mathematical times in milliseconds.

## Task Parameters

| Task | Type | Priority | `T` | `C` | `D` | Trigger or deadline rule |
|---|---|---:|---:|---:|---:|---|
| T1_GateControl | Event-driven | 3 | NOT FOUND | 3 ms | 15 ms local / 20 ms e2e | Released by T3 after forwarding a link message |
| T2_TrackMonitor | Periodic | 2 | 20 ms | 2 ms Normal / 14 ms Stress | 20 ms | Every 5th T2 job is urgent |
| T3_LinkManager | Event-driven | 2 | NOT FOUND | 10 ms link wait | No local deadline | `URGENT_FIRST=0`: `xQueueReceive(linkQueue)` FIFO; `URGENT_FIRST=1`: urgent queue first; `vTaskDelay(10 ms)` |
| T4_DiagLogger | Periodic | 1 | 50 ms | 6 ms | 50 ms | Periodic routine message |

## Hyperperiod and Utilization

- T2 period: 20 ms.
- T4 period: 50 ms.
- Hyperperiod: `LCM(20, 50) = 100 ms`.
- Urgent T2 period: `5 × 20 ms = 100 ms`.
- Normal T2 load: `2 ms / 20 ms = 10%`.
- Stress T2 load: `14 ms / 20 ms = 70%`.
- T1 ideal load: `7 jobs × 3 ms / 100 ms = 21%` because T2 sends 5 messages and T4 sends 2 messages.
- T4 load: `2 × 6 ms / 100 ms = 12%`.
- Normal offered CPU load over the `1.000 s` release window: `10% + 21% + 12% = 43.0%` config load, or `43.201%` with the `3014/3000` busy-work scaling.
- Stress offered CPU load over the `1.000 s` release window: `70% + 21% + 12% = 103.0%` config load, or `103.481%` with the `3014/3000` busy-work scaling.
- These percentages are offered load over the release window, not wall-clock CPU utilization. Wall-clock utilization may differ while the Stress backlog drains after `1000 ms`.
- Link utilization: `7 messages × 10 ms / 100 ms = 70%`, assuming no queue drops.

## Queue Policy

Role 4 implements urgent-first queueing in `src/sketch.ino` with the compile-time macro `URGENT_FIRST`. The default is `URGENT_FIRST 0`, which uses FIFO: T3 calls `xQueueReceive(linkQueue, &m, portMAX_DELAY)`. Setting `URGENT_FIRST 1` sends urgent messages to `urgentQueue`, gives T3 a counting semaphore for queued messages, and makes T3 receive from `urgentQueue` before `linkQueue`.

Role 3's predicted Gantt charts, `logs/normal.txt`, `logs/stress.txt`, Normal/Stress CSVs, and metrics specifically evaluate the FIFO baseline configuration. Those Role 3 results are unchanged. Role 4's separate `logs/fifo.txt` and `logs/urgent_first.txt` test the collision workload in the two queue-policy modes.

The standalone predicted Gantt charts use `[0, 100] ms` and `xlim(-2, 102)`. `compare_stress_trace.png` simulates the full `[0, 1000] ms` release window and crops the viewport to `[-2, 142] ms` so both Predicted and Observed Stress views show jobs through `140 ms`, including observed T4 job 1 finishing at `118.917 ms` and T2 job 3 finishing at `80.548 ms`.
