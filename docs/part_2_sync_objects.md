# Part 2.1: FreeRTOS Synchronisation Objects

All objects are created in `setup()` in `src/sketch.ino`, before any task starts.

| Object | Type | Used by | Purpose |
| :--- | :--- | :--- | :--- |
| `linkQueue` | Queue, 16 messages | `T2`, `T4` to `T3` | Holds messages waiting for the link in arrival order. `T3` blocks on it and uses no CPU while it is empty. |
| `gateQueue` | Queue, 8 messages | `T3` to `T1` | Passes a delivered message to the receiver and releases a `T1` job. `T1` has a higher priority, so it preempts as soon as the message arrives. |
| `gateMutex` | Mutex | `T1`, `T4` | Protects `gateClosed` and `alertCount`. `T1` updates them and `T4` reads both together, so `T4` never sees a half-finished update. |
| `sendersDone` | Counting semaphore, max 2 | `T2`, `T4` to `setup()` | Each sender gives it once after its last job. `setup()` takes it twice, waits for the remaining messages, then prints the log. |
| `traceMux` | Critical section lock (`portMUX_TYPE`) | All tasks | Protects the trace buffer and the message ID counter. |

**Why a mutex for the gate state.** A FreeRTOS mutex has priority inheritance. If `T4` (low) holds `gateMutex` when `T1` (high) needs it, `T4` temporarily runs at `T1`'s priority, so `T2` cannot delay `T1` further. `T4` holds the mutex only to copy two variables, and it does its 6 ms of work after releasing it.

**Why a critical section for the trace.** `traceMux` is not a mutex. It briefly disables interrupts on the single core, so no other task can run while one row is written. This suits a copy that is very short and is needed by every task. It is not used for the gate state because longer work with interrupts disabled would delay the whole system.

**Evidence.** In both Part 2 logs all 70 messages reached `T1`, with `dropped=0` and `trace_lost=0`. `T1` started within 0.064 ms of its release in Normal and Stress.

Part 3 adds `urgentQueue` and the counting semaphore `linkItems` for the Urgent-first policy. They are described in `part_3_communication_design.md`.
