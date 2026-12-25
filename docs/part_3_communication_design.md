# Part 3: Real-Time Communication Design (Railway Crossing)

**Question:** when routine messages are already waiting, does sending urgent messages first help a train alert meet its 20 ms end-to-end deadline?

---

## 3.1 Message Path

| Role | Task | Priority | What it does in this test |
| :--- | :--- | :--- | :--- |
| Sender | `T2` | 2 | Releases messages from a fixed list. Each message gets a unique ID and the time of its event, then goes into the link queue. |
| Link | `T3_LinkManager` | 2 | Picks one waiting message using the active policy, waits 10 ms, forwards it, and only then picks the next one. |
| Receiver | `T1_GateControl` | 3 | Works for 3 ms, closes the gate if the message is urgent, and records the finish time. |

`T1` and `T3` run the same task code as in Part 2. The sender does no busy work in this test, so the waiting time comes from the link and not from the sender. `T4_DiagLogger` is not started, because it queues its message only after 6 ms of low-priority work and its messages would not arrive at fixed times.

## 3.2 The Two Policies

* **FIFO** (`URGENT_FIRST 0`): all messages share one queue, and `T3` takes the oldest.
* **Urgent-first** (`URGENT_FIRST 1`): urgent messages wait in their own queue, and `T3` looks there before it looks at the routine queue. Both queues are FIFO, so messages keep their arrival order inside each class. A counting semaphore holds the number of waiting messages, so `T3` can sleep until either queue has one.

One shared queue with `xQueueSendToFront()` for urgent messages would be shorter to write, but two waiting alerts would then be sent in reverse order.

The policy only decides which message goes next. It never interrupts a transmission, and the task priorities are the same in both runs.

## 3.3 Workload

The Part 2 workloads cannot show a difference between the policies. In `logs/normal.txt` and `logs/stress.txt`, an urgent and a routine message are never both waiting when the link picks its next message (0 of 70 times in each log). Part 3 therefore uses its own list of 36 messages (13 urgent, 23 routine) in 12 rounds that start 100 ms apart.

| Round | Messages (ms from the start of the round) | Purpose |
| :--- | :--- | :--- |
| 0 | Urgent at 0 | Control: nothing else is waiting |
| 1–10 | Routine at 0 and 2, urgent at 3, 4, … 12 | The alert arrives 1 ms later each round, while the first routine message is being handled and the second is waiting. Round 2 is the 0/2/4 ms example from the project brief. |
| 11 | Routine at 0, 2 and 4, urgent at 7 and 9 | Shows the order inside each class |

**Same in both runs:** message times and classes, 10 ms link delay, 3 ms receiver work, 20 ms urgent deadline (set in Part 1), task priorities, 1000 Hz tick. Only `URGENT_FIRST` changes.

## 3.4 Prediction (written before the runs)

A busy link handles one message every 13 ms: 10 ms on the link, then 3 ms in `T1`, which has a higher priority and keeps `T3` from picking the next message. Part 2 measured 3.1 ms from forwarding to finish, so the messages of a round should finish 13.1, 26.1, 39.1, … ms after the round starts. The extra 0.1 ms does not add up, because every link delay ends on a tick.

After the first transmission, both the second routine message and the alert are waiting:

* **FIFO** picks the routine message. The alert goes third and finishes at 39.1 ms.
* **Urgent-first** picks the alert. It goes second and finishes at 26.1 ms.

End-to-end time is the finish time minus the event time:

| Round | Urgent event at | FIFO | Urgent-first |
| :--- | :--- | :--- | :--- |
| 0 | 0 ms | 13.1 ms, met | 13.1 ms, met |
| 1 | 3 ms | 36.1 ms, miss | 23.1 ms, miss |
| 2 (brief's example) | 4 ms | 35.1 ms, miss | 22.1 ms, miss |
| 3 | 5 ms | 34.1 ms, miss | 21.1 ms, miss |
| 4 | 6 ms | 33.1 ms, miss | 20.1 ms, miss |
| 5 | 7 ms | 32.1 ms, miss | 19.1 ms, met |
| 6 | 8 ms | 31.1 ms, miss | 18.1 ms, met |
| 7 | 9 ms | 30.1 ms, miss | 17.1 ms, met |
| 8 | 10 ms | 29.1 ms, miss | 16.1 ms, met |
| 9 | 11 ms | 28.1 ms, miss | 15.1 ms, met |
| 10 | 12 ms | 27.1 ms, miss | 14.1 ms, met |
| 11, first alert | 7 ms | 45.1 ms, miss | 19.1 ms, met |
| 11, second alert | 9 ms | 56.1 ms, miss | 30.1 ms, miss |
| **Urgent misses** | | **12 of 13** | **5 of 13** |

The second routine message in rounds 1–10 should go from 24.1 ms under FIFO to 37.1 ms under Urgent-first. The slowest routine message, in round 11, should go from 35.1 ms to 61.1 ms.

**Assumptions**

* Round 4 is the closest case. Without overhead it would finish exactly on the deadline (26 − 6 = 20 ms), and the measured 0.1 ms makes it a miss.
* In rounds 8–10 the alert is released while `T1` is using the CPU, so `T2` cannot queue it straight away. `T2` and `T3` have equal priority and `T3` ran last, so FreeRTOS should run `T2` first when `T1` blocks. The alert then reaches the queue just before `T3` picks the next message.
