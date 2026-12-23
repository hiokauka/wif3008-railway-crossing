import importlib.util
from pathlib import Path

import matplotlib.pyplot as plt
import pandas as pd
from matplotlib.patches import Patch


ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "results"
SCRIPT = ROOT / "scripts" / "plot_predicted_gantt.py"

TASK_COLORS = {
    "T1": "#2563eb",
    "T2": "#f97316",
    "T3": "#94a3b8",
    "T4": "#16a34a",
}

LANES = {"T1": 4.0, "T2": 3.0, "T3": 2.0, "T4": 1.0}
LANE_HEIGHT = 0.58


def load_predicted_simulator():
    spec = importlib.util.spec_from_file_location("plot_predicted_gantt", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def clipped(start_us, finish_us, window_ms):
    start_ms = start_us / 1000.0
    finish_ms = finish_us / 1000.0
    if finish_ms <= 0.0 or start_ms >= window_ms:
        return None
    return max(0.0, start_ms), min(window_ms, finish_ms)


def draw_lane_background(ax, y):
    ax.axhspan(y - 0.38, y + 0.38, color="#f8fafc", zorder=0)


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


def add_arrow(ax, y, x_ms, urgent=False):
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


def draw_predicted(ax, sim, mode_name, window_ms):
    ax.set_xlim(-2, 142 if mode_name == "Stress" else 102)
    ax.set_ylim(0.45, 4.55)

    for task, y in LANES.items():
        draw_lane_background(ax, y)
        ax.text(-2.2, y, task, ha="right", va="center", fontsize=11, fontweight="bold")

    for segment in sim["cpu_segments"]:
        span = clipped(segment["start_us"], segment["end_us"], window_ms)
        if not span:
            continue
        start, end = span
        task = segment["task"]
        urgent = segment["urgent"]
        ax.barh(
            LANES[task],
            end - start,
            left=start,
            height=LANE_HEIGHT,
            color=TASK_COLORS[task],
            edgecolor="#d97706" if urgent else "#0f172a",
            linewidth=1.8 if urgent else 0.7,
            zorder=3,
        )
        if task == "T2" and urgent:
            draw_urgent_pill(ax, start, end, LANES[task], zorder=5)

    for wait in sim["link_wait_segments"]:
        link_span = clipped(wait["start_us"], wait["end_us"], window_ms)
        if link_span:
            start, end = link_span
            ax.barh(
                LANES["T3"] + 0.18,
                end - start,
                left=start,
                height=0.24,
                color="#e2e8f0",
                edgecolor="#d97706" if wait["urgent"] else "#334155",
                linewidth=1.5 if wait["urgent"] else 1.0,
                hatch="////",
                zorder=3,
            )
            if wait["urgent"]:
                draw_urgent_pill(ax, start, end, LANES["T3"] + 0.18, zorder=5)
            end_raw_ms = wait["end_us"] / 1000.0
            if end_raw_ms > window_ms:
                ax.annotate(
                    f"→ {end_raw_ms:.0f} ms",
                    xy=(window_ms - 0.3, LANES["T3"] + 0.18),
                    xytext=(window_ms - 2.0, LANES["T3"] - 0.22),
                    ha="right",
                    va="center",
                    fontsize=7,
                    color="#334155",
                    bbox={
                        "boxstyle": "round,pad=0.20",
                        "facecolor": "white",
                        "edgecolor": "none",
                        "alpha": 0.90,
                    },
                    arrowprops={"arrowstyle": "-|>", "color": "#334155", "linewidth": 0.9},
                    zorder=7,
                )

        if wait["start_us"] > wait["enqueue_us"]:
            qspan = clipped(wait["enqueue_us"], wait["start_us"], window_ms)
            if qspan:
                qstart, qend = qspan
                ax.barh(
                    LANES["T3"] - 0.18,
                    qend - qstart,
                    left=qstart,
                    height=0.24,
                    color="#f1f5f9",
                    edgecolor="#d97706" if wait["urgent"] else "#334155",
                    linewidth=1.2,
                    hatch="...",
                    zorder=3,
                )

    for task in ("T1", "T2", "T3", "T4"):
        y = LANES[task]
        urgent_set = sim["urgent_releases"].get(task, set())
        for release_us in sim["releases"][task]:
            if 0 <= release_us <= window_ms * 1000:
                add_arrow(ax, y + 0.34, release_us / 1000.0, urgent=(release_us in urgent_set))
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

    # Mark deadline misses on predicted panel strictly with red X (or arrow if past window)
    for task_short, key, dl_us in (("T1", "t1_jobs", 15_000), ("T2", "t2_jobs", 20_000), ("T4", "t4_jobs", 50_000)):
        for job in sim[key]:
            if job.finish is None or job.response <= dl_us:
                continue
            fin_ms = job.finish / 1000.0
            if 0.0 <= fin_ms <= window_ms:
                ax.scatter(
                    fin_ms,
                    LANES[task_short],
                    marker="x",
                    s=55,
                    linewidths=2.0,
                    color="#dc2626",
                    zorder=6,
                )
            elif job.start is not None and job.start / 1000.0 < window_ms < fin_ms:
                ax.annotate(
                    f"→ {fin_ms:.1f} ms",
                    xy=(window_ms - 0.5, LANES[task_short]),
                    xytext=(window_ms - 8.0, LANES[task_short]),
                    ha="right",
                    va="center",
                    fontsize=7,
                    color="#dc2626",
                    bbox={
                        "boxstyle": "round,pad=0.25",
                        "facecolor": "white",
                        "edgecolor": "none",
                        "alpha": 0.85,
                    },
                    arrowprops={"arrowstyle": "-|>", "color": "#dc2626", "linewidth": 1.2},
                    zorder=7,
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

    ax.set_xticks(range(0, int(window_ms) + 1, 10))
    ax.set_yticks([])
    ax.grid(axis="x", color="#cbd5e1", linewidth=0.5, linestyle=":")
    ax.set_title(
        f"Predicted {mode_name} - 0 to {int(window_ms)} ms"
        + (" (cropped from full [0, 1000] ms simulation)" if mode_name == "Stress" else ""),
        fontsize=12.5,
        fontweight="bold",
        loc="left",
        pad=22,
    )


def draw_actual(ax, frame, mode_name, window_ms):
    ax.set_xlim(-2, 142 if mode_name == "Stress" else 102)
    ax.set_ylim(0.45, 4.55)

    for task, y in LANES.items():
        draw_lane_background(ax, y)
        ax.text(-2.2, y, task, ha="right", va="center", fontsize=11, fontweight="bold")

    for _, row in frame.iterrows():
        task_short = {
            "T1_GateControl": "T1",
            "T2_TrackMonitor": "T2",
            "T3_LinkManager": "T3",
            "T4_DiagLogger": "T4",
        }[row["task"]]

        release_us = row["release_us"]
        start_us = row["start_us"]
        finish_us = row["finish_us"]
        urgent = row["class"] == "URGENT"
        missed = bool(row["miss"])

        if task_short == "T3":
            queue_span = clipped(release_us, start_us, window_ms)
            if queue_span:
                qstart, qend = queue_span
                ax.barh(
                    LANES["T3"] - 0.18,
                    qend - qstart,
                    left=qstart,
                    height=0.24,
                    color="#f1f5f9",
                    edgecolor="#d97706" if urgent else "#334155",
                    linewidth=1.2,
                    hatch="...",
                    zorder=3,
                )

            link_span = clipped(start_us, finish_us, window_ms)
            if link_span:
                lstart, lend = link_span
                ax.barh(
                    LANES["T3"] + 0.18,
                    lend - lstart,
                    left=lstart,
                    height=0.24,
                    color="#e2e8f0",
                    edgecolor="#d97706" if urgent else "#334155",
                    linewidth=1.2,
                    hatch="////",
                    zorder=3,
                )
                if urgent:
                    draw_urgent_pill(ax, lstart, lend, LANES["T3"] + 0.18, zorder=5)
        else:
            cpu_span = clipped(start_us, finish_us, window_ms)
            if cpu_span:
                start_ms, finish_ms = cpu_span
                ax.barh(
                    LANES[task_short],
                    finish_ms - start_ms,
                    left=start_ms,
                    height=LANE_HEIGHT,
                    color=TASK_COLORS[task_short],
                    edgecolor="#dc2626" if missed else ("#d97706" if urgent else "#0f172a"),
                    linewidth=2.2 if missed else (1.5 if urgent else 0.7),
                    zorder=3,
                )
                if task_short == "T2" and urgent:
                    draw_urgent_pill(ax, start_ms, finish_ms, LANES["T2"], zorder=5)
                if missed:
                    finish_raw_ms = finish_us / 1000.0
                    if finish_raw_ms <= window_ms:
                        ax.scatter(
                            finish_ms,
                            LANES[task_short],
                            marker="x",
                            s=55,
                            linewidths=2.0,
                            color="#dc2626",
                            zorder=6,
                        )
                    else:
                        ax.annotate(
                            f"→ {finish_raw_ms:.1f} ms",
                            xy=(window_ms - 0.5, LANES[task_short]),
                            xytext=(window_ms - 8, LANES[task_short]),
                            ha="right",
                            va="center",
                            fontsize=7,
                            color="#dc2626",
                            bbox={
                                "boxstyle": "round,pad=0.25",
                                "facecolor": "white",
                                "edgecolor": "none",
                                "alpha": 0.80,
                            },
                            arrowprops={"arrowstyle": "-|>", "color": "#dc2626", "linewidth": 1.2},
                            zorder=7,
                        )

        release_ms = release_us / 1000.0
        if 0 <= release_ms <= window_ms:
            urgent_release = urgent and task_short in ("T1", "T2")
            add_arrow(ax, LANES[task_short] + 0.34, release_ms, urgent=urgent_release)

        deadline_us = row["deadline_us"]
        if deadline_us > 0:
            deadline_ms = (release_us + deadline_us) / 1000.0
            if 0 <= deadline_ms <= window_ms:
                y = LANES[task_short]
                ax.plot(
                    [deadline_ms, deadline_ms],
                    [y - 0.34, y + 0.34],
                    linestyle=(0, (4, 3)),
                    linewidth=1.0,
                    color="#7c3aed",
                    zorder=2,
                )

    ax.set_xticks(range(0, int(window_ms) + 1, 10))
    ax.set_yticks([])
    ax.grid(axis="x", color="#cbd5e1", linewidth=0.5, linestyle=":")
    ax.set_xlabel("Time (ms)", fontsize=11)
    ax.set_title(
        f"Observed {mode_name} trace - 0 to {int(window_ms)} ms\n"
        "Observed T1/T2/T4 bars show start→finish response spans (may include preemption)",
        fontsize=12,
        fontweight="bold",
        loc="left",
        pad=20,
    )


def build_comparison_figure(sim_full, frame, mode_name, window_ms, output_path):
    fig, axes = plt.subplots(2, 1, figsize=(12, 8.2), sharex=True)
    draw_predicted(axes[0], sim_full, mode_name, window_ms)
    draw_actual(axes[1], frame, mode_name, window_ms)

    legend_items = [
        Patch(facecolor=TASK_COLORS["T1"], edgecolor="#0f172a", label="T1"),
        Patch(facecolor=TASK_COLORS["T2"], edgecolor="#0f172a", label="T2"),
        Patch(facecolor="#e2e8f0", edgecolor="#334155", hatch="////", label="T3 link wait"),
        Patch(facecolor="#f1f5f9", edgecolor="#334155", hatch="...", label="T3 queue wait"),
        Patch(facecolor=TASK_COLORS["T4"], edgecolor="#0f172a", label="T4"),
        Patch(facecolor="white", edgecolor="#7c3aed", linestyle=(0, (4, 3)), label="Deadline"),
        Patch(facecolor="white", edgecolor="#dc2626", linewidth=2, label="Miss"),
        Patch(facecolor="white", edgecolor="#d97706", linewidth=2, hatch="", label="URGENT"),
    ]
    fig.legend(
        handles=legend_items,
        loc="upper center",
        bbox_to_anchor=(0.5, 0.965),
        ncol=8,
        frameon=False,
        fontsize=9,
    )
    fig.text(
        0.01,
        0.01,
        "Arrows=release; ! / URGENT pill = URGENT; dashed=deadline; red X=deadline miss.",
        fontsize=9,
    )
    fig.suptitle(
        f"Predicted vs Observed {mode_name} Trace",
        fontsize=15,
        fontweight="bold",
        y=0.98,
    )
    fig.subplots_adjust(left=0.12, right=0.98, top=0.87, bottom=0.13, hspace=0.34)
    fig.savefig(output_path, dpi=300, bbox_inches="tight")
    plt.close(fig)


def first_actual_miss_window(frame):
    misses = frame[(frame["miss"] == 1) & (frame["deadline_us"] > 0)]
    if misses.empty:
        return None
    first = misses.sort_values(["release_us", "finish_us"], ascending=True).iloc[0]
    return (
        first["task"],
        int(first["job"]),
        float(first["finish_us"] / 1000.0),
        float(first["response_us"] / 1000.0),
        float(first["release_us"] / 1000.0),
    )


def build_comparison_table(normal, stress, predicted_normal, predicted_stress):
    def predicted_row(sim, task, deadline_us):
        if task == "T3_LinkManager":
            wait_segments = sim["link_wait_segments"]
            if not wait_segments:
                return [0, 0.0, 0.0, "N/A", "N/A"]
            queue_wait_us = [w["start_us"] - w["enqueue_us"] for w in wait_segments]
            responses_us = [w["end_us"] - w["enqueue_us"] for w in wait_segments]
            return [
                len(wait_segments),
                round(max(queue_wait_us) / 1000.0, 3),
                round(max(responses_us) / 1000.0, 3),
                "N/A",
                "N/A",
            ]

        jobs = {
            "T1_GateControl": sim["t1_jobs"],
            "T2_TrackMonitor": sim["t2_jobs"],
            "T4_DiagLogger": sim["t4_jobs"],
        }[task]
        finished = [j for j in jobs if j.finish is not None]
        if not finished:
            return [0, 0.0, 0.0, 0, "N/A"]

        max_sd_ms = round(max(j.start_delay for j in finished) / 1000.0, 3)
        max_resp_ms = round(max(j.response for j in finished) / 1000.0, 3)
        misses = sum(j.response > deadline_us for j in finished)
        urgent_value = "N/A"
        if task == "T1_GateControl":
            urgent = [j for j in finished if j.urgent and j.event is not None]
            urgent_e2e_us = [j.finish - j.event for j in urgent]
            urgent_e2e_max_ms = max(urgent_e2e_us) / 1000.0 if urgent_e2e_us else 0.0
            urgent_misses = sum(v > 20_000 for v in urgent_e2e_us)
            urgent_value = f"{urgent_e2e_max_ms:.3f}/{urgent_misses}"
        return [len(finished), max_sd_ms, max_resp_ms, misses, urgent_value]

    def observed_row(frame, task):
        subset = frame[frame["task"] == task]
        if subset.empty:
            return [0, 0.0, 0.0, "N/A" if task == "T3_LinkManager" else 0, "N/A"]

        urgent_value = "N/A"
        if task == "T1_GateControl":
            urgent_subset = subset[subset["class"] == "URGENT"]
            if urgent_subset.empty:
                urgent_value = "0.000/0"
            else:
                urgent_latency = urgent_subset["e2e_us"].max() / 1000.0
                urgent_misses = int(urgent_subset["e2e_miss_20ms"].sum())
                urgent_value = f"{urgent_latency:.3f}/{urgent_misses}"

        deadline_misses = "N/A" if task == "T3_LinkManager" else int(subset["miss"].sum())
        return [
            int(len(subset)),
            round(float(subset["start_delay_us"].max()) / 1000.0, 3),
            round(float(subset["response_us"].max()) / 1000.0, 3),
            deadline_misses,
            urgent_value,
        ]

    tasks = [
        ("T1_GateControl", 15_000),
        ("T2_TrackMonitor", 20_000),
        ("T3_LinkManager", 0),
        ("T4_DiagLogger", 50_000),
    ]

    metric_names = [
        "jobs",
        "max_start_delay_ms",
        "worst_response_ms",
        "deadline_misses",
        "t1_urgent_e2e_max_ms_misses",
    ]
    rows = []
    for task, deadline_us in tasks:
        pred_n = predicted_row(predicted_normal, task, deadline_us)
        pred_s = predicted_row(predicted_stress, task, deadline_us)
        obs_n = observed_row(normal, task)
        obs_s = observed_row(stress, task)
        for idx, metric in enumerate(metric_names):
            rows.append({
                "task": task,
                "metric_0_1000ms": metric,
                "predicted_normal": pred_n[idx],
                "observed_normal": obs_n[idx],
                "predicted_stress": pred_s[idx],
                "observed_stress": obs_s[idx],
            })

    table = pd.DataFrame(rows)
    table.to_csv(RESULTS / "trace_vs_prediction_table.csv", index=False)
    return table


def draft_analysis(normal, stress, predicted_normal, predicted_stress):
    normal_t1 = normal[normal["task"] == "T1_GateControl"]
    stress_t1 = stress[stress["task"] == "T1_GateControl"]
    normal_t2 = normal[normal["task"] == "T2_TrackMonitor"]
    stress_t2 = stress[stress["task"] == "T2_TrackMonitor"]
    normal_t3 = normal[normal["task"] == "T3_LinkManager"]
    stress_t3 = stress[stress["task"] == "T3_LinkManager"]
    normal_t4 = normal[normal["task"] == "T4_DiagLogger"]
    stress_t4 = stress[stress["task"] == "T4_DiagLogger"]

    normal_t1_urgent = normal_t1[normal_t1["class"] == "URGENT"]
    normal_t1_routine = normal_t1[normal_t1["class"] == "ROUTINE"]
    stress_t1_urgent = stress_t1[stress_t1["class"] == "URGENT"]
    stress_t1_routine = stress_t1[stress_t1["class"] == "ROUTINE"]

    stress_worst_t1_urgent = stress_t1_urgent.loc[stress_t1_urgent["e2e_us"].idxmax()]
    stress_worst_t3_urgent = stress_t3[stress_t3["class"] == "URGENT"].loc[
        stress_t3[stress_t3["class"] == "URGENT"]["t3_link_queue_wait_us"].idxmax()
    ]
    stress_worst_t3_routine = stress_t3[stress_t3["class"] == "ROUTINE"].loc[
        stress_t3[stress_t3["class"] == "ROUTINE"]["t3_link_queue_wait_us"].idxmax()
    ]
    normal_t3_urgent_wait_max = normal_t3[normal_t3["class"] == "URGENT"]["t3_link_queue_wait_us"].max() / 1000.0
    normal_t3_routine_wait_max = normal_t3[normal_t3["class"] == "ROUTINE"]["t3_link_queue_wait_us"].max() / 1000.0

    # Matching T2/T3 rows for Stress worst URGENT job (msg_id linkage)
    worst_u_msg = int(stress_worst_t1_urgent["msg_id"])
    w_t2 = stress_t2[stress_t2["msg_id"] == worst_u_msg].iloc[0]
    w_t3 = stress_t3[stress_t3["msg_id"] == worst_u_msg].iloc[0]
    w_t2_enq_ms = (int(w_t3["release_us"]) - int(stress_worst_t1_urgent["event_us"])) / 1000.0
    w_t2_dur = (int(w_t2["finish_us"]) - int(w_t2["event_us"])) / 1000.0
    w_t3_qwait = int(w_t3["t3_link_queue_wait_us"]) / 1000.0
    w_t3_link = (int(w_t3["finish_us"]) - int(w_t3["start_us"])) / 1000.0
    w_t1_span = (int(stress_worst_t1_urgent["finish_us"]) - int(stress_worst_t1_urgent["release_us"])) / 1000.0

    stress_t2_urgent_misses = sorted(
        int(j) for j in stress_t2[(stress_t2["miss"] == 1) & (stress_t2["class"] == "URGENT")]["job"]
    )
    stress_t4_j1 = stress_t4[stress_t4["job"] == 1].iloc[0]
    stress_t4_worst = stress_t4.loc[stress_t4["response_us"].idxmax()]
    stress_t4_last_finish_us = int(stress_t4["finish_us"].max())
    stress_last_finish_us = int(stress["finish_us"].max())

    summary_csv = pd.read_csv(RESULTS / "summary_comparison.csv", keep_default_na=False)
    normal_cfg_load = float(summary_csv.loc[summary_csv["mode"] == "Normal", "config_offered_cpu_load_pct"].iloc[0])
    stress_cfg_load = float(summary_csv.loc[summary_csv["mode"] == "Stress", "config_offered_cpu_load_pct"].iloc[0])
    normal_scaled_load = float(summary_csv.loc[summary_csv["mode"] == "Normal", "busywork_scaled_offered_cpu_load_pct"].iloc[0])
    stress_scaled_load = float(summary_csv.loc[summary_csv["mode"] == "Stress", "busywork_scaled_offered_cpu_load_pct"].iloc[0])

    # Derived ideal simulator metrics over [0, 1000] ms
    pn_t3_qw = max(w["start_us"] - w["enqueue_us"] for w in predicted_normal["link_wait_segments"]) / 1000.0
    pn_t3_r = max(w["end_us"] - w["enqueue_us"] for w in predicted_normal["link_wait_segments"]) / 1000.0
    ps_t1_u = [j.finish - j.event for j in predicted_stress["t1_jobs"] if j.urgent and j.finish is not None]
    ps_t2_r = max(j.response for j in predicted_stress["t2_jobs"] if j.finish is not None) / 1000.0
    ps_t2_m = sum(j.response > 20_000 for j in predicted_stress["t2_jobs"] if j.finish is not None)
    ps_t3_qw = max(w["start_us"] - w["enqueue_us"] for w in predicted_stress["link_wait_segments"]) / 1000.0
    ps_t3_r = max(w["end_us"] - w["enqueue_us"] for w in predicted_stress["link_wait_segments"]) / 1000.0
    ps_t4_r = max(j.response for j in predicted_stress["t4_jobs"] if j.finish is not None) / 1000.0
    ps_t4_m = sum(j.response > 50_000 for j in predicted_stress["t4_jobs"] if j.finish is not None)

    t1_sd_min = min(normal_t1["start_delay_us"].min(), stress_t1["start_delay_us"].min()) / 1000.0
    t1_sd_max = max(normal_t1["start_delay_us"].max(), stress_t1["start_delay_us"].max()) / 1000.0

    # Derive busyWork overhead from logs
    log_norm = (ROOT / "logs" / "normal.txt").read_text(encoding="utf-8")
    import re
    bw_us = int(re.search(r"busyWork\(3000\)\s+measured\s+(\d+)\s+us", log_norm).group(1))
    bw_pct = 100.0 * (bw_us - 3000) / 3000.0

    text = f"""# Trace vs Prediction Analysis

Normal T1 local response is {normal_t1["response_us"].max()/1000:.3f} ms maximum with {int(normal_t1["miss"].sum())} misses. Normal T1 URGENT end-to-end latency is {normal_t1_urgent["e2e_us"].max()/1000:.3f} ms with {int(normal_t1_urgent["e2e_miss_20ms"].sum())}/{len(normal_t1_urgent)} misses. Normal T1 ROUTINE latency reaches {normal_t1_routine["e2e_us"].max()/1000:.3f} ms, with {int(normal_t1_routine["e2e_miss_20ms"].sum())}/{len(normal_t1_routine)} misses of the 20 ms end-to-end rule; these routine results are non-critical telemetry. Stress T1 local response remains {stress_t1["response_us"].max()/1000:.3f} ms with {int(stress_t1["miss"].sum())} misses. Stress T1 URGENT jobs have {int(stress_t1_urgent["e2e_miss_20ms"].sum())}/{len(stress_t1_urgent)} misses and worst end-to-end latency {stress_t1_urgent["e2e_us"].max()/1000:.3f} ms (ideal `[0, 1000] ms` prediction: {min(ps_t1_u)/1000:.3f}–{max(ps_t1_u)/1000:.3f} ms, {sum(v > 20_000 for v in ps_t1_u)}/{len(ps_t1_u)} misses).

The Stress T1 worst URGENT job is job {int(stress_worst_t1_urgent["job"])} (`msg_id={worst_u_msg}`), `event_us={int(stress_worst_t1_urgent["event_us"])}`, `release_us={int(stress_worst_t1_urgent["release_us"])}`, `finish_us={int(stress_worst_t1_urgent["finish_us"])}`, end-to-end `{stress_worst_t1_urgent["e2e_us"]/1000:.3f} ms`. That `{stress_worst_t1_urgent["e2e_us"]/1000:.3f} ms` latency breaks down exactly as `{w_t2_enq_ms:.3f} ms` until `T3` enqueue (T2 `finish_us={int(w_t2["finish_us"])/1000:.3f} ms`, `{w_t2_dur:.3f} ms` after event, enqueued `{(int(w_t2["finish_us"])-int(w_t3["release_us"]))/1000:.3f} ms` earlier) + `{w_t3_qwait:.3f} ms` T3 FIFO queue wait (the worst URGENT wait, caused by an earlier queued ROUTINE message) + `{w_t3_link:.3f} ms` link transmission + `{w_t1_span:.3f} ms` T1 release-to-finish (`{stress_worst_t1_urgent["e2e_us"]/1000:.3f} ms` exact total). The Stress urgent baseline (job 0) is `{stress_t1_urgent["e2e_us"].min()/1000:.3f} ms` (`27.000 ms` ideal: T2=14 ms, link=10 ms, T1=3 ms, plus `0.095 ms` observed overhead). Separately, Stress T3 maximum FIFO queue wait is `{stress_worst_t3_urgent["t3_link_queue_wait_us"]/1000:.3f} ms` for URGENT messages (`T3` job {int(stress_worst_t3_urgent["job"])}, `msg_id={int(stress_worst_t3_urgent["msg_id"])}`) and `{stress_worst_t3_routine["t3_link_queue_wait_us"]/1000:.3f} ms` for ROUTINE messages (`T3` job {int(stress_worst_t3_routine["job"])}, `msg_id={int(stress_worst_t3_routine["msg_id"])}`, queued at the end of the T4 backlog). Normal T3 maximum queue wait is `{normal_t3_urgent_wait_max:.3f} ms` URGENT and `{normal_t3_routine_wait_max:.3f} ms` ROUTINE (ideal Normal after fixing post-`xQueueSend` T3 preemption: `{pn_t3_qw:.3f} ms` queue wait, `{pn_t3_r:.3f} ms` response; observed max response `{normal_t3["response_us"].max()/1000:.3f} ms`). Ideal Stress T3 over `[0, 1000] ms` predicts `{ps_t3_qw:.3f} ms` max queue wait and `{ps_t3_r:.3f} ms` max response (observed `{stress_t3["t3_link_queue_wait_us"].max()/1000:.3f} ms` and `{stress_t3["response_us"].max()/1000:.3f} ms`). `src/sketch.ino` implements FIFO queueing only and does not prioritize urgent messages.

Stress T2 has {int(stress_t2["miss"].sum())}/{len(stress_t2)} observed misses, with worst response `{stress_t2["response_us"].max()/1000:.3f} ms`; the exact ideal `{ps_t2_r:.3f} ms` double-preempted response has {ps_t2_m} misses. Observed T2 misses include URGENT jobs {stress_t2_urgent_misses}. T4 has {int(stress_t4["miss"].sum())}/{len(stress_t4)} observed misses (ideal: {ps_t4_m}/{len(stress_t4)}, worst response `{ps_t4_r:.3f} ms`). T4 job 1 is released at `{int(stress_t4_j1["release_us"])/1000:.3f} ms`, has deadline `{(int(stress_t4_j1["release_us"]) + int(stress_t4_j1["deadline_us"]))/1000:.3f} ms`, and finishes at `{int(stress_t4_j1["finish_us"])/1000:.3f} ms`. Worst observed T4 job {int(stress_t4_worst["job"])} response is `{stress_t4_worst["response_us"]/1000:.3f} ms`. The T4 backlog delays T1 ROUTINE jobs, whose maximum end-to-end latency is `{stress_t1_routine["e2e_us"].max()/1000:.3f} ms`. The T4 backlog finishes draining at `{stress_t4_last_finish_us/1000:.3f} ms`, and the final T1 trace event finishes at `{stress_last_finish_us/1000:.3f} ms`.

The ideal model differs from the real Stress trace in two ways: (1) on the ESP32-C3, `+0.147 ms` startup/RTOS overhead keeps `T4` job 0 running past `20.000 ms`, so `T2` job 1 preempts it and enqueues `msg_id=2` before `T4` job 0 enqueues `msg_id=3`, whereas the zero-overhead ideal model finishes `T4` job 0 exactly at `20.000 ms`; and (2) when `T1` blocks while both equal-priority `T2` and `T3` are ready, the ideal model resumes `T3` immediately (`0 us` CPU), whereas FreeRTOS `configUSE_TIME_SLICING=1` lets `T2` finish the current `1 ms` tick before `T3` runs on the next tick boundary (e.g., `T3` job 2 starts at `51.007 ms` after `T1` job 1 finishes at `50.099 ms`).

Tracing is RAM-buffered; `Serial.printf` runs after the test, not inside measured task execution. Firmware records `dropped=0` and `trace_lost=0`. One-ms tick quantization affects `vTaskDelayUntil` and `LINK_DELAY_MS=10`. T3 `trace()` and `xQueueSend(gateQueue, ...)` precede T1 start, while observed T1 start delay remains `{t1_sd_min:.3f}–{t1_sd_max:.3f} ms`.

The exact `1.000 s` offered CPU load is `{normal_cfg_load:.3f}%` normal and `{stress_cfg_load:.3f}%` stress from `CONFIG` counts; calibration-adjusted offered loads are `{normal_scaled_load:.6f}%` and `{stress_scaled_load:.6f}%`. These values describe offered load over the release window. They are not wall-clock CPU utilization while T4 drains past `1000 ms`.

Firmware reports `busyWork(3000) measured {bw_us} us`, which is `+{bw_pct:.2f}%` from the `3000 us` target. The remaining sub-millisecond gap reflects unmodeled RTOS, queue, context-switch, and tick overhead.
"""
    (RESULTS / "trace_vs_prediction_analysis.md").write_text(text, encoding="utf-8")


def main():
    RESULTS.mkdir(parents=True, exist_ok=True)
    predicted_module = load_predicted_simulator()

    normal = pd.read_csv(RESULTS / "normal_metrics.csv")
    stress = pd.read_csv(RESULTS / "stress_metrics.csv")

    predicted_normal = predicted_module.simulate(2.0, 1000.0)
    predicted_stress = predicted_module.simulate(14.0, 1000.0)
    predicted_module.assert_exact_job_durations(predicted_normal, "Normal [0,1000]")
    predicted_module.assert_exact_job_durations(predicted_stress, "Stress [0,1000]")

    build_comparison_figure(
        predicted_normal, normal, "Normal", 100.0, RESULTS / "compare_normal_trace.png"
    )
    build_comparison_figure(
        predicted_stress, stress, "Stress", 140.0, RESULTS / "compare_stress_trace.png"
    )

    table = build_comparison_table(normal, stress, predicted_normal, predicted_stress)
    print("\ntrace_vs_prediction_table.csv")
    print(table.to_string(index=False))

    first_normal = first_actual_miss_window(normal)
    first_stress = first_actual_miss_window(stress)

    if first_normal is None:
        print("\nNormal window: 0-100 ms; no deadline misses in the observed trace.")
    else:
        print(
            f"\nNormal window: 0-100 ms; first miss is {first_normal[0]} job {first_normal[1]} "
            f"at {first_normal[2]:.3f} ms."
        )
    if first_stress is None:
        print("Stress window: 0-140 ms; no deadline misses in the observed trace.")
    else:
        print(
            f"Stress window: 0-140 ms; first miss is {first_stress[0]} job {first_stress[1]} "
            f"at release {first_stress[4]:.3f} ms with response {first_stress[3]:.3f} ms."
        )

    draft_analysis(normal, stress, predicted_normal, predicted_stress)
    print(f"\nSaved: {RESULTS / 'compare_normal_trace.png'}")
    print(f"Saved: {RESULTS / 'compare_stress_trace.png'}")
    print(f"Saved: {RESULTS / 'trace_vs_prediction_table.csv'}")
    print(f"Saved: {RESULTS / 'trace_vs_prediction_analysis.md'}")


if __name__ == "__main__":
    main()
