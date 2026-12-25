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

The Part 2 workloads cannot compare the policies, because the link never has a choice to make. In `logs/normal.txt` and `logs/stress.txt`, an urgent and a routine message are never both waiting when the link picks its next message (0 of 70 times in each log). Running both workloads with `URGENT_FIRST 1` gave the same end-to-end urgent misses as FIFO: 0 of 10 in Normal and 10 of 10 in Stress.

Part 3 therefore uses its own list of 36 messages (13 urgent, 23 routine) in 12 rounds that start 100 ms apart.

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

## 3.5 Check Against the Trace

Logs: `logs/fifo.txt` and `logs/urgent_first.txt`. All 13 alerts in the prediction table met or missed the deadline as predicted under both policies, and every end-to-end time is within 0.01 ms of the prediction. No message was lost.

| | FIFO | Urgent-first |
| :--- | :--- | :--- |
| Urgent deadline misses | 12 of 13 | 5 of 13 |
| Urgent end-to-end time, average / worst | 33.1 / 56.1 ms | 19.1 / 30.1 ms |
| Routine end-to-end time, average / worst | 19.3 / 35.1 ms | 27.2 / 61.1 ms |
| All 36 messages, average | 24.3 ms | 24.3 ms |

**Round 2, the brief's example.** Times are ms from the start of the round. After the first transmission, FIFO picks message 6 and Urgent-first picks message 7, as predicted.

| Policy | Delivery | Message | Event | Picked by link | Finished | End-to-end |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| FIFO | 1st | 5, routine | 0 | 0.1 | 13.1 | 13.1 |
| | 2nd | 6, routine | 2 | 13.2 | 26.1 | 24.1 |
| | 3rd | 7, urgent | 4 | 26.2 | 39.1 | 35.1, miss |
| Urgent-first | 1st | 5, routine | 0 | 0.1 | 13.1 | 13.1 |
| | 2nd | 7, urgent | 4 | 13.2 | 26.1 | 22.1, miss |
| | 3rd | 6, routine | 2 | 26.2 | 39.1 | 37.1 |

**Order inside each class.** In round 11, FIFO delivers messages 32, 33, 34, 35, 36. Urgent-first delivers 32, 35, 36, 33, 34, so the alerts (35, 36) and the waiting routine messages (33, 34) both stay in arrival order.

**What the runs show**

* **Urgent-first removes the wait behind other waiting messages.** An alert saves 13 ms for each routine message it overtakes. Of FIFO's 12 misses, 7 become met deadlines.
* **It does not remove the wait for the message already being handled.** Once the link is free, an alert still needs 13 ms (10 ms on the link and 3 ms in `T1`), so the link must be free within 7 ms of the event. In rounds 1–4 that takes 7.1 to 10.1 ms. In round 11 the second alert has to wait behind the first one. By the same arithmetic, a single alert that arrives just after a routine message has started needs about 26 ms, so Urgent-first alone cannot guarantee the 20 ms deadline.
* **The waiting time moves to the routine messages.** The average over all messages is the same under both policies. The slowest routine message goes from 35.1 ms to 61.1 ms.
* **With an idle link the policy makes no difference.** The alert in round 0 takes 13.1 ms in both runs.

**Link delay.** The measured link time is 9.7–9.9 ms in both runs, because `vTaskDelay(10)` ends on the tenth tick after the call and the call is made just after a tick.

## 3.6 How to Repeat the Runs

Set the three switches at the top of `src/sketch.ino`, start the simulation in Wokwi (ESP32-C3), wait for `--- END ---`, and copy the Serial Monitor text.

| Log | `STRESS` | `COMMS_TEST` | `URGENT_FIRST` |
| :--- | :--- | :--- | :--- |
| `logs/normal.txt` | 0 | 0 | 0 |
| `logs/stress.txt` | 1 | 0 | 0 |
| `logs/fifo.txt` | 0 | 1 | 0 |
| `logs/urgent_first.txt` | 0 | 1 | 1 |

Running the same Part 3 sketch twice gave identical logs. After any change to the sketch, single timestamps can shift by 1 µs. The Part 2 logs were recorded before the Part 3 code was added. Running Normal and Stress again on the new sketch gave the same job order and the same deadline misses, with every time within 1 µs.

**Log format.** The trace rows have the same columns as in Part 2. The `--- MESSAGES ---` table below them has one row per message, in delivery order:

* `event_us`: event time at the sender
* `queued_us`: the message entered the link queue
* `selected_us`: the link picked the message
* `forwarded_us`: the transmission ended
* `finish_us`: the receiver finished
* `e2e_us`: `finish_us` minus `event_us`
* `miss`: 1 if an urgent message took longer than 20 ms
