/*
 * WIF3008 Real-Time Systems - Railway Crossing (ESP32-C3, FreeRTOS)
 * Scheduling & kernel part: tasks, priorities, sync, CPU load, trace.
 * Communication part: FIFO / Urgent-first link policy, collision workload.
 *
 *  Task             Type      Trigger              Prio  Deadline
 *  T1_GateControl   event     message from T3       3    15 ms
 *  T2_TrackMonitor  periodic  every 20 ms           2    20 ms
 *  T3_LinkManager   event     message in link queue 2    -
 *  T4_DiagLogger    periodic  every 50 ms           1    50 ms
 *
 *  T2/T4 --linkQueue--> T3 (10 ms link delay) --gateQueue--> T1
 */
#include <Arduino.h>
#include "esp_timer.h"

// ---------------- Test settings ----------------
// Stress changes ONE parameter only: the computation per T2 job.
#define STRESS 0                // 0 = Normal, 1 = Stress

// Part 3 runs the collision workload twice and changes ONLY URGENT_FIRST.
// STRESS has no effect while COMMS_TEST is 1.
#define COMMS_TEST 0            // 0 = Part 2 tasks, 1 = collision workload
#define URGENT_FIRST 0          // link policy: 0 = FIFO, 1 = Urgent-first

const uint32_t RUN_MS = 1000;   // jobs are released during this window
const uint32_t T2_PERIOD_MS = 20;
const uint32_t T4_PERIOD_MS = 50;
const uint32_t LINK_DELAY_MS = 10;
const uint32_t URGENT_EVERY = 5; // every 5th T2 job is a train alert

const uint32_t T1_LOAD_US = 3000;
const uint32_t T2_LOAD_US = STRESS ? 14000 : 2000;
const uint32_t T4_LOAD_US = 6000;

// ---------------- Shared types and objects ----------------
enum MsgClass : uint8_t { ROUTINE, URGENT };

struct Message {
  uint32_t id;
  MsgClass cls;
  int64_t eventUs;    // sender event (release of the sending job)
  int64_t enqueueUs;  // entered the link queue
  int64_t forwardUs;  // left the link = release of the T1 job
};

struct TraceRow {
  uint8_t task;       // 1..4
  uint32_t job;
  uint32_t msgId;
  MsgClass cls;
  int64_t eventUs, releaseUs, startUs, finishUs;
};

QueueHandle_t linkQueue;          // T2, T4 -> T3
QueueHandle_t urgentQueue;        // T2 -> T3, urgent class (Urgent-first only)
SemaphoreHandle_t linkItems;      // counting: waiting messages (Urgent-first only)
QueueHandle_t gateQueue;          // T3 -> T1
SemaphoreHandle_t gateMutex;      // protects gateClosed + alertCount
SemaphoreHandle_t sendersDone;    // counting: T2 and T4 give once at the end

bool gateClosed = false;
uint32_t alertCount = 0;

const int TRACE_MAX = 400;
TraceRow traceBuf[TRACE_MAX];
volatile int traceCount = 0;
volatile uint32_t traceLost = 0, msgDropped = 0, nextMsgId = 1;
portMUX_TYPE traceMux = portMUX_INITIALIZER_UNLOCKED;

TickType_t epochTick;             // common time zero, in ticks
int64_t epochUs;                  // the same moment, in microseconds
float loopsPerUs;

// ---------------- Busy-wait CPU load ----------------
// Counts loop iterations, not clock time. If it waited on the clock, time
// spent preempted would be counted as work and the load would be too short.
void IRAM_ATTR __attribute__((noinline)) spin(uint32_t loops) {
  for (uint32_t i = 0; i < loops; i++) __asm__ __volatile__("nop");
}

void busyWork(uint32_t us) { spin((uint32_t)(us * loopsPerUs)); }

void calibrate() {
  const uint32_t N = 200000;
  vTaskPrioritySet(NULL, configMAX_PRIORITIES - 1);  // no preemption here
  spin(1000);
  int64_t t = esp_timer_get_time();
  spin(N);
  loopsPerUs = (float)N / (float)(esp_timer_get_time() - t);
  vTaskPrioritySet(NULL, 1);
}

// ---------------- Trace (RAM only, printed after the run) ----------------
// Serial is slow (about 5 ms per line), so printing inside a task would
// change the timing we are trying to measure.
void trace(uint8_t task, uint32_t job, const Message &m,
           int64_t rel, int64_t start, int64_t fin) {
  portENTER_CRITICAL(&traceMux);
  if (traceCount < TRACE_MAX) {
    traceBuf[traceCount] = { task, job, m.id, m.cls, m.eventUs, rel, start, fin };
    traceCount = traceCount + 1;
  } else {
    traceLost = traceLost + 1;
  }
  portEXIT_CRITICAL(&traceMux);
}

// ---------------- Link queue and policy ----------------
// FIFO:         one queue for all messages, T3 takes the oldest.
// Urgent-first: urgent messages wait in their own queue and T3 looks there
//               first. Both queues are FIFO, so arrival order is kept inside
//               each class. (xQueueSendToFront on one queue would not do that:
//               two waiting urgent messages would come out in reverse.)
// The policy only picks the next message. It never interrupts a transmission
// and it does not change any task priority.
void linkPut(MsgClass cls, int64_t eventUs, Message &m) {
  portENTER_CRITICAL(&traceMux);
  m.id = nextMsgId;
  nextMsgId = nextMsgId + 1;
  portEXIT_CRITICAL(&traceMux);
  m.cls = cls;
  m.eventUs = eventUs;
  m.enqueueUs = esp_timer_get_time();
  m.forwardUs = 0;
  QueueHandle_t q = (URGENT_FIRST && cls == URGENT) ? urgentQueue : linkQueue;
  if (xQueueSend(q, &m, 0) != pdTRUE) msgDropped = msgDropped + 1;
  else if (URGENT_FIRST) xSemaphoreGive(linkItems);
}

void linkGet(Message &m) {
  if (!URGENT_FIRST) {
    xQueueReceive(linkQueue, &m, portMAX_DELAY);
    return;
  }
  // T3 sleeps on the count. If it slept on one of the queues, a message
  // arriving in the other one would not wake it.
  xSemaphoreTake(linkItems, portMAX_DELAY);
  if (xQueueReceive(urgentQueue, &m, 0) != pdTRUE)
    xQueueReceive(linkQueue, &m, 0);
}

// ---------------- Part 3 workload ----------------
// Both policies run this same list. Times are ms from the start of a round.
//   round 0      U at 0                    control: nothing else is waiting
//   rounds 1-10  R at 0, R at 2, U at 3..12 (1 ms later each round;
//                round 2 is the 0/2/4 ms example from the brief)
//   round 11     R at 0, 2, 4, U at 7, 9   order inside each class
// Rounds start 100 ms apart, so the link is idle again before the next one.
const int64_t URGENT_E2E_US = 20000;   // deadline: sender event to T1 finish
const uint32_t ROUND_MS = 100;
const int WORKLOAD_MAX = 40;

struct Planned { uint8_t round; uint32_t atMs; MsgClass cls; };
Planned workload[WORKLOAD_MAX];        // message ID = index + 1
int workloadCount = 0;

void plan(uint8_t round, uint32_t ms, MsgClass cls) {
  configASSERT(workloadCount < WORKLOAD_MAX);
  workload[workloadCount++] = { round, round * ROUND_MS + ms, cls };
}

void planWorkload() {
  plan(0, 0, URGENT);
  for (uint8_t r = 1; r <= 10; r++) {
    plan(r, 0, ROUTINE);
    plan(r, 2, ROUTINE);
    plan(r, 2 + r, URGENT);
  }
  plan(11, 0, ROUTINE);
  plan(11, 2, ROUTINE);
  plan(11, 4, ROUTINE);
  plan(11, 7, URGENT);
  plan(11, 9, URGENT);
}

// ---------------- Tasks ----------------
void T1_GateControl(void *) {
  Message m;
  for (uint32_t job = 0;; job++) {
    xQueueReceive(gateQueue, &m, portMAX_DELAY);
    int64_t start = esp_timer_get_time();
    busyWork(T1_LOAD_US);                       // validation + actuation
    xSemaphoreTake(gateMutex, portMAX_DELAY);
    if (m.cls == URGENT) {
      gateClosed = true;                        // lights, siren, gate CLOSED
      alertCount++;
    }
    xSemaphoreGive(gateMutex);
    trace(1, job, m, m.forwardUs, start, esp_timer_get_time());
  }
}

// Release time is the planned one (epoch + k * period), so if a job starts
// late, that lateness shows up in the trace.
void T2_TrackMonitor(void *) {
  TickType_t wake = epochTick;
  for (uint32_t job = 0; job < RUN_MS / T2_PERIOD_MS; job++) {
    if (job == 0) vTaskDelay(epochTick - xTaskGetTickCount());
    else vTaskDelayUntil(&wake, pdMS_TO_TICKS(T2_PERIOD_MS));
    int64_t start = esp_timer_get_time();
    int64_t rel = epochUs + (int64_t)job * T2_PERIOD_MS * 1000;
    Message m;
    busyWork(T2_LOAD_US);                       // sensor poll + packet format
    linkPut(job % URGENT_EVERY == 0 ? URGENT : ROUTINE, rel, m);
    trace(2, job, m, rel, start, esp_timer_get_time());
  }
  xSemaphoreGive(sendersDone);
  vTaskDelete(NULL);
}

// Part 3 sender, used instead of T2_TrackMonitor. It does no busy work, so the
// waiting time in the results comes from the link and not from the sender.
void T2_CollisionSender(void *) {
  TickType_t wake = xTaskGetTickCount();
  for (int i = 0; i < workloadCount; i++) {
    TickType_t due = epochTick + pdMS_TO_TICKS(workload[i].atMs);
    vTaskDelayUntil(&wake, due - wake);
    int64_t start = esp_timer_get_time();
    int64_t rel = epochUs + (int64_t)workload[i].atMs * 1000;
    Message m;
    linkPut(workload[i].cls, rel, m);
    trace(2, i, m, rel, start, esp_timer_get_time());
  }
  xSemaphoreGive(sendersDone);
  vTaskDelete(NULL);
}

void T3_LinkManager(void *) {
  Message m;
  for (uint32_t job = 0;; job++) {
    linkGet(m);
    int64_t start = esp_timer_get_time();
    vTaskDelay(pdMS_TO_TICKS(LINK_DELAY_MS));   // link is busy, CPU is free
    m.forwardUs = esp_timer_get_time();
    trace(3, job, m, m.enqueueUs, start, m.forwardUs);
    xQueueSend(gateQueue, &m, portMAX_DELAY);   // T1 preempts here
  }
}

void T4_DiagLogger(void *) {
  TickType_t wake = epochTick;
  for (uint32_t job = 0; job < RUN_MS / T4_PERIOD_MS; job++) {
    if (job == 0) vTaskDelay(epochTick - xTaskGetTickCount());
    else vTaskDelayUntil(&wake, pdMS_TO_TICKS(T4_PERIOD_MS));
    int64_t start = esp_timer_get_time();
    int64_t rel = epochUs + (int64_t)job * T4_PERIOD_MS * 1000;
    Message m;
    xSemaphoreTake(gateMutex, portMAX_DELAY);   // short, consistent snapshot
    volatile bool closed = gateClosed;
    volatile uint32_t alerts = alertCount;
    (void)closed; (void)alerts;
    xSemaphoreGive(gateMutex);
    busyWork(T4_LOAD_US);                       // health check + telemetry
    linkPut(ROUTINE, rel, m);
    trace(4, job, m, rel, start, esp_timer_get_time());
  }
  xSemaphoreGive(sendersDone);
  vTaskDelete(NULL);
}

// ---------------- Print results ----------------
// Part 3: one row per message, in delivery order. The T3 and T1 trace rows are
// matched by message ID. An urgent message that never finished is a miss too.
void printMessages() {
  int sent[2] = {0}, done[2] = {0}, miss = 0, order = 0;
  int64_t worst[2] = {0}, total[2] = {0};
  const TraceRow *link[WORKLOAD_MAX + 1] = { nullptr };
  for (int i = 0; i < workloadCount; i++) sent[workload[i].cls]++;

  Serial.println("--- MESSAGES ---");
  Serial.println("order,round,msg_id,class,event_us,queued_us,selected_us,"
                 "forwarded_us,finish_us,e2e_us,deadline_us,miss");
  for (int i = 0; i < traceCount; i++) {
    const TraceRow &r = traceBuf[i];
    if (r.task == 3) link[r.msgId] = &r;      // always traced before the T1 row
    if (r.task != 1) continue;
    int64_t e2e = r.finishUs - r.eventUs;
    bool late = r.cls == URGENT && e2e > URGENT_E2E_US;
    done[r.cls]++;
    miss += late;
    total[r.cls] += e2e;
    if (e2e > worst[r.cls]) worst[r.cls] = e2e;
    Serial.printf("%d,%d,%lu,%s,%lld,%lld,%lld,%lld,%lld,%lld,%lld,%d\n",
                  ++order, workload[r.msgId - 1].round, (unsigned long)r.msgId,
                  r.cls == URGENT ? "URGENT" : "ROUTINE",
                  r.eventUs - epochUs, link[r.msgId]->releaseUs - epochUs,
                  link[r.msgId]->startUs - epochUs, r.releaseUs - epochUs,
                  r.finishUs - epochUs, e2e,
                  r.cls == URGENT ? URGENT_E2E_US : 0LL, late ? 1 : 0);
  }
  miss += sent[URGENT] - done[URGENT];

  Serial.println("--- SUMMARY ---");
  Serial.printf("URGENT sent=%d completed=%d avg_e2e_us=%lld worst_e2e_us=%lld misses=%d\n",
                sent[URGENT], done[URGENT], total[URGENT] / max(done[URGENT], 1),
                worst[URGENT], miss);
  Serial.printf("ROUTINE sent=%d completed=%d avg_e2e_us=%lld worst_e2e_us=%lld\n",
                sent[ROUTINE], done[ROUTINE], total[ROUTINE] / max(done[ROUTINE], 1),
                worst[ROUTINE]);
}

void printTrace() {
  const char *names[] = { "", "T1_GateControl", "T2_TrackMonitor",
                          "T3_LinkManager", "T4_DiagLogger" };
  const int64_t deadlineUs[] = { 0, 15000, 20000, 0, 50000 };
  int jobs[5] = {0}, miss[5] = {0};
  int64_t worst[5] = {0};

  Serial.println("task,job,msg_id,class,event_us,release_us,start_us,finish_us,"
                 "start_delay_us,response_us,deadline_us,miss");
  for (int i = 0; i < traceCount; i++) {
    const TraceRow &r = traceBuf[i];
    int64_t resp = r.finishUs - r.releaseUs;
    int64_t dl = deadlineUs[r.task];
    bool late = dl > 0 && resp > dl;
    jobs[r.task]++;
    miss[r.task] += late;
    if (resp > worst[r.task]) worst[r.task] = resp;
    Serial.printf("%s,%lu,%lu,%s,%lld,%lld,%lld,%lld,%lld,%lld,%lld,%d\n",
                  names[r.task], (unsigned long)r.job, (unsigned long)r.msgId,
                  r.cls == URGENT ? "URGENT" : "ROUTINE",
                  r.eventUs - epochUs, r.releaseUs - epochUs,
                  r.startUs - epochUs, r.finishUs - epochUs,
                  r.startUs - r.releaseUs, resp, dl, late ? 1 : 0);
  }
  if (COMMS_TEST) {
    printMessages();
  } else {
    Serial.println("--- SUMMARY ---");
    for (int t = 1; t <= 4; t++)
      Serial.printf("%s jobs=%d worst_response_us=%lld misses=%d\n",
                    names[t], jobs[t], worst[t], miss[t]);
  }
  Serial.printf("alerts=%lu gate=%s dropped=%lu trace_lost=%lu\n",
                (unsigned long)alertCount, gateClosed ? "CLOSED" : "OPEN",
                (unsigned long)msgDropped, (unsigned long)traceLost);
  Serial.println("--- END ---");
}

void setup() {
  Serial.begin(115200);
  delay(500);
  calibrate();
  Serial.printf("MODE=%s tick_ms=%lu loops_per_us=%.3f\n",
                COMMS_TEST ? "COMMS" : STRESS ? "STRESS" : "NORMAL",
                (unsigned long)portTICK_PERIOD_MS, loopsPerUs);
  if (COMMS_TEST || URGENT_FIRST)
    Serial.printf("POLICY=%s\n", URGENT_FIRST ? "URGENT_FIRST" : "FIFO");
  if (COMMS_TEST) {
    planWorkload();
    Serial.printf("CONFIG messages=%d round_ms=%lu link_ms=%lu t1_load_us=%lu "
                  "urgent_e2e_deadline_us=%lld\n",
                  workloadCount, (unsigned long)ROUND_MS,
                  (unsigned long)LINK_DELAY_MS, (unsigned long)T1_LOAD_US,
                  URGENT_E2E_US);
  } else {
    Serial.printf("CONFIG run_ms=%lu t2_period_ms=%lu t4_period_ms=%lu link_ms=%lu "
                  "t1_load_us=%lu t2_load_us=%lu t4_load_us=%lu urgent_every=%lu\n",
                  (unsigned long)RUN_MS, (unsigned long)T2_PERIOD_MS,
                  (unsigned long)T4_PERIOD_MS, (unsigned long)LINK_DELAY_MS,
                  (unsigned long)T1_LOAD_US, (unsigned long)T2_LOAD_US,
                  (unsigned long)T4_LOAD_US, (unsigned long)URGENT_EVERY);
  }
  int64_t c = esp_timer_get_time();
  busyWork(3000);
  Serial.printf("busyWork(3000) measured %lld us\n", esp_timer_get_time() - c);
  Serial.flush();

  linkQueue = xQueueCreate(16, sizeof(Message));
  urgentQueue = xQueueCreate(16, sizeof(Message));
  linkItems = xSemaphoreCreateCounting(32, 0);   // one per slot in both queues
  gateQueue = xQueueCreate(8, sizeof(Message));
  gateMutex = xSemaphoreCreateMutex();
  sendersDone = xSemaphoreCreateCounting(2, 0);
  if (!linkQueue || !urgentQueue || !linkItems || !gateQueue || !gateMutex ||
      !sendersDone) {
    Serial.println("ERROR: could not create kernel objects");
    return;
  }

  // Line up the tick count with the microsecond clock, 50 ms from now
  vTaskDelay(1);
  epochUs = esp_timer_get_time() + 50000;
  epochTick = xTaskGetTickCount() + pdMS_TO_TICKS(50);

  BaseType_t ok = pdPASS;
  ok &= xTaskCreate(T1_GateControl, "T1_Gate", 4096, NULL, 3, NULL);
  ok &= xTaskCreate(T3_LinkManager, "T3_Link", 4096, NULL, 2, NULL);
  if (COMMS_TEST) {
    // T4 is left out: it queues its message only after 6 ms of low-priority
    // work, so its messages would not arrive at fixed times.
    ok &= xTaskCreate(T2_CollisionSender, "T2_Track", 4096, NULL, 2, NULL);
  } else {
    ok &= xTaskCreate(T2_TrackMonitor, "T2_Track", 4096, NULL, 2, NULL);
    ok &= xTaskCreate(T4_DiagLogger, "T4_Diag", 4096, NULL, 1, NULL);
  }
  if (ok != pdPASS) { Serial.println("ERROR: task creation failed"); return; }

  // Wait (blocked, no CPU use) until all jobs and messages are finished
  xSemaphoreTake(sendersDone, portMAX_DELAY);
  if (!COMMS_TEST) xSemaphoreTake(sendersDone, portMAX_DELAY);
  while (uxQueueMessagesWaiting(linkQueue) > 0 ||
         uxQueueMessagesWaiting(urgentQueue) > 0) vTaskDelay(pdMS_TO_TICKS(20));
  vTaskDelay(pdMS_TO_TICKS(100));
  printTrace();
}

void loop() { vTaskDelay(portMAX_DELAY); }
