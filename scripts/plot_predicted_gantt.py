from collections import deque
from pathlib import Path

import matplotlib.pyplot as plt
from matplotlib.patches import Patch


HYPERPERIOD_US = 100_000
T1_LOAD_US = 3000
T2_PERIOD_US = 20_000
T2_DEADLINE_US = 20_000
T3_LINK_DELAY_US = 10_000
T4_PERIOD_US = 50_000
T4_LOAD_US = 6000
T4_DEADLINE_US = 50_000
T1_DEADLINE_US = 15_000

TASK_COLORS = {
    "T1": "#2563eb",
    "T2": "#f97316",
    "T3": "#94a3b8",
    "T4": "#16a34a",
}

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "results"
RESULTS.mkdir(parents=True, exist_ok=True)


class Job:
    def __init__(self, task, release, remaining, job_id, urgent=False, message_id=None, event=None):
        self.task = task
        self.release = release
        self.remaining = remaining
        self.duration = remaining
        self.job_id = job_id
        self.urgent = urgent
        self.message_id = message_id
        self.event = event
        self.start = None
        self.finish = None

    @property
    def response(self):
        if self.finish is None:
            return None
        return self.finish - self.release

    @property
    def start_delay(self):
        if self.start is None:
            return None
        return self.start - self.release


def add_segment(segments, task, job_id, start_us, end_us, urgent=False):
    if end_us <= start_us:
        return
    if (
        segments
        and segments[-1]["task"] == task
        and segments[-1]["job_id"] == job_id
        and segments[-1]["end_us"] == start_us
    ):
        segments[-1]["end_us"] = end_us
        segments[-1]["urgent"] = segments[-1]["urgent"] or urgent
    else:
        segments.append({
            "task": task,
            "job_id": job_id,
            "start_us": start_us,
            "end_us": end_us,
            "urgent": urgent,
        })


def draw_urgent_pill(ax, start_ms, end_ms, y_center, zorder=5):
    width = end_ms - start_ms
    if width <= 0:
        return
    label = "URGENT" if width >= 6.0 else "U"
    ax.text(
        (start_ms + end_ms) / 2.0,
        y_center,
        label,
        ha="center",
        va="center",
        fontsize=7 if label == "URGENT" else 6.5,
        fontweight="bold",
        color="#991b1b",
        bbox={
            "boxstyle": "round,pad=0.18",
            "facecolor": "white",
            "edgecolor": "none",
            "alpha": 0.82,
        },
        zorder=zorder,
    )


def simulate(t2_c_ms, hyperperiod_ms=100.0):
    """Exact integer-microsecond single-core FreeRTOS simulator.

    Matches src/sketch.ino task loop timing:
    - After T3's vTaskDelay(10 ms) expires, T3 calls trace() and then
      xQueueSend(gateQueue, &m, portMAX_DELAY). T1 (priority 3) preempts
      immediately BEFORE T3 loops back to linkGet() for the next message.
    - When T1 finishes and blocks, T3 (created before T2 at priority 2 and
      resuming directly after xQueueSend) is assumed to run first in this
      zero-overhead ideal model: it dequeues the next waiting message (if any)
      and immediately calls vTaskDelay(10 ms), consuming 0 us of CPU.
    - FIFO ordering is enforced strictly on linkQueue (no urgent-first code).
    """
    time_us = 0
    release_window_us = int(round(hyperperiod_ms * 1000.0))
    t2_c_us = int(round(t2_c_ms * 1000.0))

    cpu_segments = []
    link_wait_segments = []
    releases = {"T1": [], "T2": [], "T3": [], "T4": []}
    deadlines = {"T1": [], "T2": [], "T3": [], "T4": []}
    urgent_releases = {"T1": set(), "T2": set(), "T3": set()}
    preemptions = []

    t1_jobs = []
    t2_jobs = []
    t4_jobs = []

    link_queue = deque()
    gate_queue = deque()
    t3_wait_end = None
    t3_wait_start = None
    t3_wait_urgent = False
    t3_wait_item = None
    t3_pending_loop = False
    t3_responses = []

    t1_running = None
    t2_ready = deque()
    t4_ready = deque()
    previous_cpu_task = None
    message_id = 1
    next_t2_release_us = 0
    next_t4_release_us = 0
    priorities = {"T1": 3, "T2": 2, "T4": 1}

    def release_link_item(item, forward_us):
        item["link_release"] = forward_us
        gate_queue.append(item)

    def try_start_t3_wait():
        nonlocal t3_wait_end, t3_wait_start, t3_wait_urgent, t3_wait_item
        if t3_wait_end is not None or not link_queue:
            return
        item = link_queue.popleft()
        t3_wait_start = time_us
        t3_wait_item = item
        t3_wait_urgent = item["urgent"]
        t3_wait_end = time_us + T3_LINK_DELAY_US
        if item["urgent"]:
            urgent_releases["T3"].add(item["enqueue"])

    def complete_t3_wait():
        nonlocal t3_wait_end, t3_wait_start, t3_wait_urgent, t3_wait_item, t3_pending_loop
        if t3_wait_end is None or time_us < t3_wait_end:
            return
        item = t3_wait_item
        link_wait_segments.append({
            "message_id": item["message_id"],
            "start_us": t3_wait_start,
            "end_us": t3_wait_end,
            "urgent": t3_wait_urgent,
            "enqueue_us": item["enqueue"],
        })
        t3_responses.append(t3_wait_end - item["enqueue"])
        release_link_item(item, t3_wait_end)
        t3_wait_end = None
        t3_wait_start = None
        t3_wait_urgent = False
        t3_wait_item = None
        # T3 called xQueueSend(gateQueue, ...), so T1 (prio 3) preempts BEFORE
        # T3 loops back to linkGet() to start the next 10 ms link wait.
        t3_pending_loop = True

    def spawn_t1_if_ready():
        nonlocal t1_running
        if t1_running is None and gate_queue:
            item = gate_queue.popleft()
            job = Job(
                "T1",
                item["link_release"],
                T1_LOAD_US,
                len(t1_jobs),
                urgent=item["urgent"],
                message_id=item["message_id"],
                event=item["event"],
            )
            t1_jobs.append(job)
            releases["T1"].append(item["link_release"])
            deadlines["T1"].append(item["link_release"] + T1_DEADLINE_US)
            if item["urgent"]:
                urgent_releases["T1"].add(item["link_release"])
            t1_running = job

    while (
        time_us < release_window_us
        or t1_running is not None
        or bool(t2_ready)
        or bool(t4_ready)
        or bool(link_queue)
        or bool(gate_queue)
        or t3_wait_end is not None
        or t3_pending_loop
    ):
        while next_t2_release_us <= time_us and next_t2_release_us < release_window_us:
            job_number = next_t2_release_us // T2_PERIOD_US
            job = Job(
                "T2",
                next_t2_release_us,
                t2_c_us,
                job_number,
                urgent=(job_number % 5 == 0),
            )
            t2_jobs.append(job)
            t2_ready.append(job)
            releases["T2"].append(next_t2_release_us)
            deadlines["T2"].append(next_t2_release_us + T2_DEADLINE_US)
            if job.urgent:
                urgent_releases["T2"].add(next_t2_release_us)
            next_t2_release_us += T2_PERIOD_US

        while next_t4_release_us <= time_us and next_t4_release_us < release_window_us:
            job_number = next_t4_release_us // T4_PERIOD_US
            job = Job("T4", next_t4_release_us, T4_LOAD_US, job_number)
            t4_jobs.append(job)
            t4_ready.append(job)
            releases["T4"].append(next_t4_release_us)
            deadlines["T4"].append(next_t4_release_us + T4_DEADLINE_US)
            next_t4_release_us += T4_PERIOD_US

        complete_t3_wait()
        spawn_t1_if_ready()

        # Once T1 is not running, T3 regains CPU after xQueueSend, loops back
        # to linkGet(), dequeues next FIFO message (if any), and calls vTaskDelay.
        if t3_pending_loop and t1_running is None:
            try_start_t3_wait()
            t3_pending_loop = False

        if t1_running is not None:
            cpu_task = "T1"
            job = t1_running
        elif t2_ready:
            cpu_task = "T2"
            job = t2_ready[0]
        elif t4_ready:
            cpu_task = "T4"
            job = t4_ready[0]
        else:
            cpu_task = None
            job = None

        if cpu_task != previous_cpu_task:
            if (
                previous_cpu_task is not None
                and cpu_task is not None
                and priorities[cpu_task] > priorities[previous_cpu_task]
            ):
                interrupted_job = None
                if previous_cpu_task == "T2" and t2_ready:
                    interrupted_job = t2_ready[0]
                elif previous_cpu_task == "T4" and t4_ready:
                    interrupted_job = t4_ready[0]
                if interrupted_job is not None and interrupted_job.remaining > 0:
                    preemptions.append(time_us)
            previous_cpu_task = cpu_task

        if job is not None and job.start is None:
            job.start = time_us

        events = []
        if time_us < release_window_us:
            if next_t2_release_us < release_window_us:
                events.append(next_t2_release_us)
            if next_t4_release_us < release_window_us:
                events.append(next_t4_release_us)
        if t3_wait_end is not None:
            events.append(t3_wait_end)
        if job is not None:
            events.append(time_us + job.remaining)

        if not events:
            break

        next_event_us = min(events)
        if next_event_us <= time_us:
            break

        if job is not None:
            add_segment(cpu_segments, job.task, job.job_id, time_us, next_event_us, urgent=job.urgent)
            job.remaining -= next_event_us - time_us
        time_us = next_event_us

        if job is not None and job.remaining == 0:
            job.finish = time_us
            if job.task == "T1":
                t1_running = None
            elif job.task == "T2":
                t2_ready.popleft()
                item = {
                    "enqueue": time_us,
                    "urgent": job.urgent,
                    "message_id": message_id,
                    "link_release": None,
                    "event": job.release,
                }
                message_id += 1
                link_queue.append(item)
                releases["T3"].append(time_us)
                if not t3_pending_loop:
                    try_start_t3_wait()
            elif job.task == "T4":
                t4_ready.popleft()
                item = {
                    "enqueue": time_us,
                    "urgent": False,
                    "message_id": message_id,
                    "link_release": None,
                    "event": job.release,
                }
                message_id += 1
                link_queue.append(item)
                releases["T3"].append(time_us)
                if not t3_pending_loop:
                    try_start_t3_wait()

    complete_t3_wait()
    return {
        "cpu_segments": cpu_segments,
        "link_wait_segments": link_wait_segments,
        "releases": releases,
        "deadlines": deadlines,
        "urgent_releases": urgent_releases,
        "preemptions": preemptions,
        "t1_jobs": t1_jobs,
        "t2_jobs": t2_jobs,
        "t4_jobs": t4_jobs,
        "t3_responses": t3_responses,
    }


def table_metrics(sim):
    rows = []

    t1_finished = [j for j in sim["t1_jobs"] if j.finish is not None]
    t1_delays = [j.start_delay / 1000.0 for j in t1_finished]
    t1_responses = [j.response / 1000.0 for j in t1_finished]
    t1_misses = sum(j.response > T1_DEADLINE_US for j in t1_finished)
    rows.append([
        "T1_GateControl",
        len(t1_finished),
        f"{max(t1_delays, default=0.0):.1f}",
        f"{max(t1_responses, default=0.0):.1f}",
        str(t1_misses),
    ])

    t2_finished = [j for j in sim["t2_jobs"] if j.finish is not None]
    t2_delays = [j.start_delay / 1000.0 for j in t2_finished]
    t2_responses = [j.response / 1000.0 for j in t2_finished]
    t2_misses = sum(j.response > T2_DEADLINE_US for j in t2_finished)
    rows.append([
        "T2_TrackMonitor",
        len(t2_finished),
        f"{max(t2_delays, default=0.0):.1f}",
        f"{max(t2_responses, default=0.0):.1f}",
        str(t2_misses),
    ])

    wait_segments = sim["link_wait_segments"]
    t3_qwaits = [(w["start_us"] - w["enqueue_us"]) / 1000.0 for w in wait_segments]
    t3_responses = [(w["end_us"] - w["enqueue_us"]) / 1000.0 for w in wait_segments]
    rows.append([
        "T3_LinkManager",
        len(wait_segments),
        f"{max(t3_qwaits, default=0.0):.1f}",
        f"{max(t3_responses, default=0.0):.1f}",
        "N/A",
    ])

    t4_finished = [j for j in sim["t4_jobs"] if j.finish is not None]
    t4_delays = [j.start_delay / 1000.0 for j in t4_finished]
    t4_responses = [j.response / 1000.0 for j in t4_finished]
    t4_misses = sum(j.response > T4_DEADLINE_US for j in t4_finished)
    rows.append([
        "T4_DiagLogger",
        len(t4_finished),
        f"{max(t4_delays, default=0.0):.1f}",
        f"{max(t4_responses, default=0.0):.1f}",
        str(t4_misses),
    ])
    return rows


def draw_arrow(ax, y, x_ms, urgent=False):
    ax.annotate(
        "!" if urgent else "",
        xy=(x_ms, y),
        xytext=(x_ms, y + 0.30),
        ha="center",
        va="bottom",
        fontsize=8,
        fontweight="bold",
        color="#dc2626" if urgent else "#111827",
        arrowprops={
            "arrowstyle": "-|>",
            "color": "#dc2626" if urgent else "#111827",
            "linewidth": 0.9,
        },
    )


def plot_gantt(sim, mode_name, t2_c_ms, output_path):
    window_ms = 100.0
    fig, ax = plt.subplots(figsize=(12, 7.5))
    lanes = {"T1": 4.0, "T2": 3.0, "T3": 2.0, "T4": 1.0}
    lane_height = 0.58

    for task, y in lanes.items():
        ax.axhspan(y - 0.38, y + 0.38, color="#f8fafc", zorder=0)
        ax.text(-2.2, y, task, ha="right", va="center", fontsize=11, fontweight="bold")

    for segment in sim["cpu_segments"]:
        start_ms = segment["start_us"] / 1000.0
        end_ms = segment["end_us"] / 1000.0
        if end_ms <= 0.0 or start_ms >= window_ms:
            continue
        draw_start = max(0.0, start_ms)
        draw_end = min(window_ms, end_ms)
        task = segment["task"]
        y = lanes[task]
        urgent = segment["urgent"]
        ax.barh(
            y,
            draw_end - draw_start,
            left=draw_start,
            height=lane_height,
            color=TASK_COLORS[task],
            edgecolor="#d97706" if urgent else "#0f172a",
            linewidth=1.5 if urgent else 0.7,
            zorder=3,
        )
        if task == "T2" and urgent:
            draw_urgent_pill(ax, draw_start, draw_end, y, zorder=5)

    for wait in sim["link_wait_segments"]:
        y = lanes["T3"]
        wstart_ms = wait["start_us"] / 1000.0
        wend_ms = wait["end_us"] / 1000.0
        qstart_ms = wait["enqueue_us"] / 1000.0

        if wend_ms > 0.0 and wstart_ms < window_ms:
            draw_wstart = max(0.0, wstart_ms)
            draw_wend = min(window_ms, wend_ms)
            ax.barh(
                y + 0.18,
                draw_wend - draw_wstart,
                left=draw_wstart,
                height=0.24,
                color="#e2e8f0",
                edgecolor="#d97706" if wait["urgent"] else "#334155",
                linewidth=1.5 if wait["urgent"] else 1.0,
                hatch="////",
                zorder=3,
            )
            if wait["urgent"]:
                draw_urgent_pill(ax, draw_wstart, draw_wend, y + 0.18, zorder=5)
            if wend_ms > window_ms:
                ax.annotate(
                    f"→ {wend_ms:.0f} ms",
                    xy=(window_ms, y + 0.18),
                    xytext=(window_ms - 3.0, y - 0.42),
                    ha="right",
                    va="center",
                    fontsize=7,
                    color="#334155",
                    bbox={
                        "boxstyle": "round,pad=0.20",
                        "facecolor": "white",
                        "edgecolor": "none",
                        "alpha": 0.85,
                    },
                    arrowprops={"arrowstyle": "-|>", "color": "#334155", "linewidth": 0.8},
                    zorder=7,
                )

        if wstart_ms > qstart_ms and wstart_ms > 0.0 and qstart_ms < window_ms:
            draw_qstart = max(0.0, qstart_ms)
            draw_qend = min(window_ms, wstart_ms)
            if draw_qend > draw_qstart:
                ax.barh(
                    y - 0.18,
                    draw_qend - draw_qstart,
                    left=draw_qstart,
                    height=0.24,
                    color="#f1f5f9",
                    edgecolor="#d97706" if wait["urgent"] else "#334155",
                    linewidth=1.2,
                    hatch="...",
                    zorder=3,
                )

    for task in ("T1", "T2", "T3", "T4"):
        y = lanes[task]
        urgent_set = sim["urgent_releases"].get(task, set())
        for release_us in sim["releases"][task]:
            if 0 <= release_us <= window_ms * 1000:
                draw_arrow(ax, y + 0.34, release_us / 1000.0, urgent=(release_us in urgent_set))
        for deadline_us in sim["deadlines"][task]:
            if 0 <= deadline_us <= window_ms * 1000:
                d_ms = deadline_us / 1000.0
                ax.plot(
                    [d_ms, d_ms],
                    [y - 0.34, y + 0.34],
                    linestyle=(0, (4, 3)),
                    linewidth=1.0,
                    color="#7c3aed",
                    zorder=2,
                )

    for preemption_us in sim["preemptions"]:
        if 0 <= preemption_us <= window_ms * 1000:
            p_ms = preemption_us / 1000.0
            ax.plot(
                [p_ms, p_ms],
                [0.55, 4.42],
                linestyle=(0, (1, 2)),
                linewidth=0.8,
                color="#ef4444",
                alpha=0.65,
                zorder=6,
            )

    ax.set_xlim(-2, 102)
    ax.set_ylim(0.45, 4.55)
    ax.set_xlabel("Time (ms)", fontsize=11)
    ax.set_xticks(range(0, 101, 10))
    ax.set_yticks([])
    ax.grid(axis="x", color="#cbd5e1", linewidth=0.5, linestyle=":")
    ax.set_title(
        f"Predicted Ideal Single-Core FreeRTOS Schedule - {mode_name} [0, 100] ms\n"
        f"T2 C={t2_c_ms:.0f} ms | Hyperperiod=100 ms",
        fontsize=14,
        fontweight="bold",
        pad=12,
    )

    legend_items = [
        Patch(facecolor=TASK_COLORS["T1"], edgecolor="#0f172a", label="T1 CPU"),
        Patch(facecolor=TASK_COLORS["T2"], edgecolor="#0f172a", label="T2 CPU"),
        Patch(facecolor="#e2e8f0", edgecolor="#334155", hatch="////", label="T3 link wait"),
        Patch(facecolor="#f1f5f9", edgecolor="#334155", hatch="...", label="T3 queue wait"),
        Patch(facecolor=TASK_COLORS["T4"], edgecolor="#0f172a", label="T4 CPU"),
        Patch(facecolor="white", edgecolor="#7c3aed", linestyle=(0, (4, 3)), label="Deadline"),
        Patch(facecolor="white", edgecolor="#ef4444", linestyle=(0, (1, 2)), label="Preemption"),
        Patch(facecolor="white", edgecolor="#d97706", linewidth=2, label="URGENT"),
    ]
    ax.legend(
        handles=legend_items,
        loc="upper center",
        bbox_to_anchor=(0.5, -0.13),
        ncol=8,
        frameon=False,
        fontsize=9,
    )

    fig.text(
        0.01,
        0.01,
        "Arrow/tick=release; dashed=deadline; orange-bordered bar/!/URGENT pill = URGENT; CPU segments are exact busy time.",
        fontsize=9,
    )
    fig.subplots_adjust(left=0.12, right=0.98, top=0.86, bottom=0.18)
    fig.savefig(output_path, dpi=300, bbox_inches="tight")
    plt.close(fig)


def print_table(mode_name, rows):
    print(f"\nPredicted metrics - {mode_name} [0, 100] ms hyperperiod")
    print(f"{'Task':23} {'Jobs':>6} {'Max Start Delay (ms)':>22} {'Max Response (ms)':>19} {'Deadline misses':>16}")
    print("-" * 90)
    for row in rows:
        print(f"{row[0]:23} {row[1]:6d} {row[2]:>22} {row[3]:>19} {row[4]:>16}")


def assert_exact_job_durations(sim, mode_name):
    for task_short, key in (("T1", "t1_jobs"), ("T2", "t2_jobs"), ("T4", "t4_jobs")):
        for job in sim[key]:
            if job.finish is None:
                continue
            seg_sum = sum(
                seg["end_us"] - seg["start_us"]
                for seg in sim["cpu_segments"]
                if seg["task"] == task_short and seg["job_id"] == job.job_id
            )
            assert seg_sum == job.duration, (
                f"{mode_name} {task_short} job {job.job_id}: "
                f"plotted={seg_sum} us != C={job.duration} us"
            )


def main():
    modes = [
        ("Normal", 2.0, RESULTS / "predicted_gantt_normal.png"),
        ("Stress", 14.0, RESULTS / "predicted_gantt_stress.png"),
    ]

    for mode_name, t2_c_ms, output_path in modes:
        sim = simulate(t2_c_ms, 100.0)
        assert_exact_job_durations(sim, mode_name)
        plot_gantt(sim, mode_name, t2_c_ms, output_path)
        print_table(mode_name, table_metrics(sim))
        print(f"Saved: {output_path}")

    normal = simulate(2.0, 100.0)
    stress = simulate(14.0, 100.0)

    normal_t1 = [j for j in normal["t1_jobs"] if j.finish is not None]
    normal_urgent = [j for j in normal_t1 if j.urgent and j.event is not None]
    normal_t2 = [j for j in normal["t2_jobs"] if j.finish is not None]
    normal_t4 = [j for j in normal["t4_jobs"] if j.finish is not None]

    # Exact assertions under corrected post-xQueueSend T3 wakeup timing
    assert normal_urgent and (normal_urgent[0].finish - normal_urgent[0].event) == 15_000
    assert max(j.start_delay for j in normal_t2) == 1_000
    assert max(j.response for j in normal_t2) == 3_000
    assert max(w["start_us"] - w["enqueue_us"] for w in normal["link_wait_segments"]) == 10_000
    assert max(w["end_us"] - w["enqueue_us"] for w in normal["link_wait_segments"]) == 20_000
    assert max(j.response for j in normal_t4) == 9_000

    stress_t1 = [j for j in stress["t1_jobs"] if j.finish is not None]
    stress_urgent = [j for j in stress_t1 if j.urgent and j.event is not None]
    assert stress_urgent and (stress_urgent[0].finish - stress_urgent[0].event) == 27_000


if __name__ == "__main__":
    main()
