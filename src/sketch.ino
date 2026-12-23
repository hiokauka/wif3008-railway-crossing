/*
 * WIF3008 Real-Time Systems - Railway Crossing (ESP32-C3, FreeRTOS)
 * Scheduling & kernel part: tasks, priorities, sync, CPU load, trace.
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

// ---------------- Link queue (Part 3: change the policy here) ----------------
void linkPut(MsgClass cls, int64_t eventUs, Message &m) {
  portENTER_CRITICAL(&traceMux);
  m.id = nextMsgId;
  nextMsgId = nextMsgId + 1;
  portEXIT_CRITICAL(&traceMux);
  m.cls = cls;
  m.eventUs = eventUs;
  m.enqueueUs = esp_timer_get_time();
  m.forwardUs = 0;
  if (xQueueSend(linkQueue, &m, 0) != pdTRUE) msgDropped = msgDropped + 1;
}

void linkGet(Message &m) { xQueueReceive(linkQueue, &m, portMAX_DELAY); }  // FIFO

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
  Serial.println("--- SUMMARY ---");
  for (int t = 1; t <= 4; t++)
    Serial.printf("%s jobs=%d worst_response_us=%lld misses=%d\n",
                  names[t], jobs[t], worst[t], miss[t]);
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
                STRESS ? "STRESS" : "NORMAL",
                (unsigned long)portTICK_PERIOD_MS, loopsPerUs);
  Serial.printf("CONFIG run_ms=%lu t2_period_ms=%lu t4_period_ms=%lu link_ms=%lu "
                "t1_load_us=%lu t2_load_us=%lu t4_load_us=%lu urgent_every=%lu\n",
                (unsigned long)RUN_MS, (unsigned long)T2_PERIOD_MS,
                (unsigned long)T4_PERIOD_MS, (unsigned long)LINK_DELAY_MS,
                (unsigned long)T1_LOAD_US, (unsigned long)T2_LOAD_US,
                (unsigned long)T4_LOAD_US, (unsigned long)URGENT_EVERY);
  int64_t c = esp_timer_get_time();
  busyWork(3000);
  Serial.printf("busyWork(3000) measured %lld us\n", esp_timer_get_time() - c);
  Serial.flush();

  linkQueue = xQueueCreate(16, sizeof(Message));
  gateQueue = xQueueCreate(8, sizeof(Message));
  gateMutex = xSemaphoreCreateMutex();
  sendersDone = xSemaphoreCreateCounting(2, 0);
  if (!linkQueue || !gateQueue || !gateMutex || !sendersDone) {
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
  ok &= xTaskCreate(T2_TrackMonitor, "T2_Track", 4096, NULL, 2, NULL);
  ok &= xTaskCreate(T4_DiagLogger, "T4_Diag", 4096, NULL, 1, NULL);
  if (ok != pdPASS) { Serial.println("ERROR: task creation failed"); return; }

  // Wait (blocked, no CPU use) until all jobs and messages are finished
  xSemaphoreTake(sendersDone, portMAX_DELAY);
  xSemaphoreTake(sendersDone, portMAX_DELAY);
  while (uxQueueMessagesWaiting(linkQueue) > 0) vTaskDelay(pdMS_TO_TICKS(20));
  vTaskDelay(pdMS_TO_TICKS(100));
  printTrace();
}

void loop() { vTaskDelay(portMAX_DELAY); }
