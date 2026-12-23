import re
from pathlib import Path

import pandas as pd


ROOT = Path(__file__).resolve().parents[1]
LOG_DIR = ROOT / "logs"
RESULTS_DIR = ROOT / "results"
SRC_FILE = ROOT / "src" / "sketch.ino"

CSV_HEADER = (
    "task,job,msg_id,class,event_us,release_us,start_us,finish_us,"
    "start_delay_us,response_us,deadline_us,miss"
)

COLUMNS = [
    "task",
    "job",
    "msg_id",
    "class",
    "event_us",
    "release_us",
    "start_us",
    "finish_us",
    "start_delay_us",
    "response_us",
    "deadline_us",
    "miss",
]

TASK_NAMES = [
    "T1_GateControl",
    "T2_TrackMonitor",
    "T3_LinkManager",
    "T4_DiagLogger",
]

SOURCE_DEADLINES_US = {
    "T1_GateControl": 15_000,
    "T2_TrackMonitor": 20_000,
    "T3_LinkManager": 0,
    "T4_DiagLogger": 50_000,
}


def extract_metadata(lines):
    metadata = {}
    mode_match = None
    config_match = None
    measured_match = None

    for line in lines:
        if line.startswith("MODE="):
            mode_match = line
            metadata["mode_line"] = line
            values = re.findall(r"(\w+)=(\S+)", line)
            for key, value in values:
                metadata[key] = value
        elif line.startswith("CONFIG "):
            config_match = line
            metadata["config_line"] = line
            values = re.findall(r"(\w+)=(\d+)", line)
            for key, value in values:
                metadata[key] = int(value)
        elif line.startswith("busyWork(3000) measured"):
            measured_match = line
            metadata["busyWork_line"] = line
            match = re.search(r"measured\s+(\d+)\s+us", line)
            if match:
                metadata["busyWork_3000_us"] = int(match.group(1))

    if mode_match is None:
        raise ValueError("Missing MODE= metadata")
    if config_match is None:
        raise ValueError("Missing CONFIG metadata")
    if measured_match is None:
        raise ValueError("Missing busyWork(3000) measured metadata")

    return metadata


def parse_summary(lines):
    summary = {}
    in_summary = False

    for line in lines:
        if line == "--- SUMMARY ---":
            in_summary = True
            continue
        if line == "--- END ---":
            break
        if not in_summary:
            continue

        match = re.match(
            r"(T1_GateControl|T2_TrackMonitor|T3_LinkManager|T4_DiagLogger)"
            r"\s+jobs=(\d+)\s+worst_response_us=(-?\d+)\s+misses=(\d+)",
            line,
        )
        if match:
            task, jobs, worst, misses = match.groups()
            summary[task] = {
                "jobs": int(jobs),
                "worst_response_us": int(worst),
                "misses": int(misses),
            }

        match = re.match(
            r"alerts=(\d+)\s+gate=(CLOSED|OPEN)\s+dropped=(\d+)\s+trace_lost=(\d+)",
            line,
        )
        if match:
            summary["alerts"] = int(match.group(1))
            summary["gate"] = match.group(2)
            summary["dropped"] = int(match.group(3))
            summary["trace_lost"] = int(match.group(4))

    for task in TASK_NAMES:
        if task not in summary:
            raise ValueError(f"Missing firmware summary line for {task}")
    for key in ("alerts", "gate", "dropped", "trace_lost"):
        if key not in summary:
            raise ValueError(f"Missing firmware summary field: {key}")

    return summary


def parse_log(path):
    lines = [line.strip() for line in path.read_text(encoding="utf-8").splitlines()]
    metadata = extract_metadata(lines)
    summary = parse_summary(lines)

    header_index = lines.index(CSV_HEADER)
    summary_index = lines.index("--- SUMMARY ---")
    row_lines = lines[header_index + 1:summary_index]

    rows = []
    for line in row_lines:
        if not line:
            continue
        parts = line.split(",")
        if len(parts) != 12:
            raise ValueError(f"Malformed CSV row in {path.name}: {line}")
        rows.append([
            parts[0],
            int(parts[1]),
            int(parts[2]),
            parts[3],
            int(parts[4]),
            int(parts[5]),
            int(parts[6]),
            int(parts[7]),
            int(parts[8]),
            int(parts[9]),
            int(parts[10]),
            int(parts[11]),
        ])

    if not rows:
        raise ValueError(f"No trace rows found in {path}")

    frame = pd.DataFrame(rows, columns=COLUMNS)
    frame["e2e_us"] = frame["finish_us"] - frame["event_us"]
    frame["e2e_miss_20ms"] = pd.NA
    t1_mask = frame["task"] == "T1_GateControl"
    frame.loc[t1_mask, "e2e_miss_20ms"] = (
        frame.loc[t1_mask, "e2e_us"] > 20_000
    )
    frame["t3_link_queue_wait_us"] = (
        frame["start_us"] - frame["release_us"]
    ).where(frame["task"] == "T3_LinkManager", 0)
    frame["mode"] = metadata["MODE"]

    return frame, metadata, summary


def run_checks(frame, summary, metadata, source_text):
    checks = []

    duplicate_count = int(frame.duplicated(["task", "job"]).sum())
    checks.append({
        "check": "no_duplicate_task_job",
        "result": "PASS" if duplicate_count == 0 else "FAIL",
        "details": f"duplicate_rows={duplicate_count}",
    })

    negative_start = int((frame["start_delay_us"] < 0).sum())
    checks.append({
        "check": "no_negative_start_delay_us",
        "result": "PASS" if negative_start == 0 else "FAIL",
        "details": f"negative_rows={negative_start}",
    })

    negative_response = int((frame["response_us"] < 0).sum())
    checks.append({
        "check": "no_negative_response_us",
        "result": "PASS" if negative_response == 0 else "FAIL",
        "details": f"negative_rows={negative_response}",
    })

    response_identity = (frame["finish_us"] - frame["release_us"]) == frame["response_us"]
    checks.append({
        "check": "finish_minus_release_equals_response_us",
        "result": "PASS" if bool(response_identity.all()) else "FAIL",
        "details": f"identity_failures={int((~response_identity).sum())}",
    })

    start_identity = (frame["start_us"] - frame["release_us"]) == frame["start_delay_us"]
    checks.append({
        "check": "start_minus_release_equals_start_delay_us",
        "result": "PASS" if bool(start_identity.all()) else "FAIL",
        "details": f"identity_failures={int((~start_identity).sum())}",
    })

    deadline_errors = []
    for task in TASK_NAMES:
        actual = frame.loc[frame["task"] == task, "deadline_us"]
        if not actual.empty:
            mismatch = int((actual != SOURCE_DEADLINES_US[task]).sum())
            if mismatch:
                deadline_errors.append(f"{task}={mismatch}")
    checks.append({
        "check": "deadline_us_matches_src_sketch_ino",
        "result": "PASS" if not deadline_errors else "FAIL",
        "details": "mismatches=" + (", ".join(deadline_errors) if deadline_errors else "0"),
    })

    if "const int64_t deadlineUs[] = { 0, 15000, 20000, 0, 50000 };" not in source_text:
        raise ValueError("Expected firmware deadline array was not found in src/sketch.ino")

    for task in TASK_NAMES:
        task_frame = frame[frame["task"] == task]
        actual_jobs = len(task_frame)
        actual_worst = int(task_frame["response_us"].max()) if not task_frame.empty else 0
        actual_misses = int(task_frame["miss"].sum())
        firmware = summary[task]

        same_jobs = actual_jobs == firmware["jobs"]
        same_worst = actual_worst == firmware["worst_response_us"]
        same_misses = actual_misses == firmware["misses"]
        passed = same_jobs and same_worst and same_misses
        checks.append({
            "check": f"firmware_summary_matches_{task}",
            "result": "PASS" if passed else "FAIL",
            "details": (
                f"jobs python={actual_jobs}/firmware={firmware['jobs']}; "
                f"worst_response_us python={actual_worst}/firmware={firmware['worst_response_us']}; "
                f"misses python={actual_misses}/firmware={firmware['misses']}"
            ),
        })

    return checks


def measured_cpu_utilization(frame, metadata):
    run_ms = metadata["run_ms"]
    job_counts = frame.groupby("task").size().to_dict()

    measured_cpu_us = (
        job_counts.get("T1_GateControl", 0) * metadata["t1_load_us"]
        + job_counts.get("T2_TrackMonitor", 0) * metadata["t2_load_us"]
        + job_counts.get("T4_DiagLogger", 0) * metadata["t4_load_us"]
    )
    return measured_cpu_us / (run_ms * 1000.0)


def build_task_comparison(frame, metadata, mode_name):
    rows = []
    for task in TASK_NAMES:
        task_frame = frame[frame["task"] == task]
        if task_frame.empty:
            continue

        local_misses = int(task_frame["miss"].sum())
        jobs = len(task_frame)
        row = {
            "mode": mode_name,
            "task": task,
            "jobs": jobs,
            "min_start_delay_ms": task_frame["start_delay_us"].min() / 1000.0,
            "avg_start_delay_ms": task_frame["start_delay_us"].mean() / 1000.0,
            "max_start_delay_ms": task_frame["start_delay_us"].max() / 1000.0,
            "min_response_ms": task_frame["response_us"].min() / 1000.0,
            "avg_response_ms": task_frame["response_us"].mean() / 1000.0,
            "max_response_ms": task_frame["response_us"].max() / 1000.0,
            "local_misses": local_misses,
            "local_miss_pct": 100.0 * local_misses / jobs,
            "t3_queue_wait_min_ms": pd.NA,
            "t3_queue_wait_avg_ms": pd.NA,
            "t3_queue_wait_max_ms": pd.NA,
            "t1_urgent_e2e_jobs": pd.NA,
            "t1_urgent_e2e_min_ms": pd.NA,
            "t1_urgent_e2e_avg_ms": pd.NA,
            "t1_urgent_e2e_max_ms": pd.NA,
            "t1_urgent_e2e_misses": pd.NA,
            "t1_urgent_e2e_miss_pct": pd.NA,
            "t1_routine_e2e_jobs": pd.NA,
            "t1_routine_e2e_min_ms": pd.NA,
            "t1_routine_e2e_avg_ms": pd.NA,
            "t1_routine_e2e_max_ms": pd.NA,
            "t1_routine_e2e_misses": pd.NA,
            "t1_routine_e2e_miss_pct": pd.NA,
        }

        if task == "T3_LinkManager":
            waits = task_frame["t3_link_queue_wait_us"]
            row["local_misses"] = "N/A"
            row["local_miss_pct"] = "N/A"
            row["t3_queue_wait_min_ms"] = waits.min() / 1000.0
            row["t3_queue_wait_avg_ms"] = waits.mean() / 1000.0
            row["t3_queue_wait_max_ms"] = waits.max() / 1000.0

        if task == "T1_GateControl":
            for message_class in ("URGENT", "ROUTINE"):
                subset = task_frame[task_frame["class"] == message_class]
                miss_count = int(subset["e2e_miss_20ms"].sum())
                job_count = len(subset)
                prefix = "t1_urgent" if message_class == "URGENT" else "t1_routine"
                row[f"{prefix}_e2e_jobs"] = job_count
                row[f"{prefix}_e2e_min_ms"] = subset["e2e_us"].min() / 1000.0 if job_count else pd.NA
                row[f"{prefix}_e2e_avg_ms"] = subset["e2e_us"].mean() / 1000.0 if job_count else pd.NA
                row[f"{prefix}_e2e_max_ms"] = subset["e2e_us"].max() / 1000.0 if job_count else pd.NA
                row[f"{prefix}_e2e_misses"] = miss_count
                row[f"{prefix}_e2e_miss_pct"] = 100.0 * miss_count / job_count if job_count else pd.NA

        rows.append(row)

    task_comparison = pd.DataFrame(rows)
    task_comparison["config_offered_cpu_load_pct"] = (
        measured_cpu_utilization(frame, metadata) * 100.0
    )
    calibration_factor = metadata["busyWork_3000_us"] / 3000.0
    task_comparison["busywork_scaled_offered_cpu_load_pct"] = (
        measured_cpu_utilization(frame, metadata) * calibration_factor * 100.0
    )
    return task_comparison


def print_checks(mode_name, checks):
    print(f"\nSanity and firmware summary checks - {mode_name}")
    for check in checks:
        print(f"{check['result']}  {check['check']}: {check['details']}")


def main():
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)

    source_text = SRC_FILE.read_text(encoding="utf-8")
    modes = {}
    all_checks = {}

    for mode_name, log_name in (
        ("Normal", "normal.txt"),
        ("Stress", "stress.txt"),
    ):
        frame, metadata, firmware_summary = parse_log(LOG_DIR / log_name)
        modes[mode_name] = (frame, metadata, firmware_summary)

        checks = run_checks(frame, firmware_summary, metadata, source_text)
        all_checks[mode_name] = checks
        print_checks(mode_name, checks)

        metrics_name = f"{mode_name.lower()}_metrics.csv"
        frame.to_csv(RESULTS_DIR / metrics_name, index=False)
        print(f"\nSaved: {RESULTS_DIR / metrics_name}")

        print(f"{mode_name} metadata:")
        print(metadata["mode_line"])
        print(metadata["config_line"])
        print(metadata["busyWork_line"])
        print(
            "Firmware totals:",
            "alerts=" + str(firmware_summary["alerts"]),
            "gate=" + firmware_summary["gate"],
            "dropped=" + str(firmware_summary["dropped"]),
            "trace_lost=" + str(firmware_summary["trace_lost"]),
        )

    comparison_frames = []
    for mode_name in ("Normal", "Stress"):
        frame, metadata, _ = modes[mode_name]
        comparison_frames.append(build_task_comparison(frame, metadata, mode_name))

    comparison = pd.concat(comparison_frames, ignore_index=True)
    comparison = comparison.sort_values(["task", "mode"], ascending=[True, True])
    comparison.to_csv(RESULTS_DIR / "summary_comparison.csv", index=False)
    print(f"\nSaved: {RESULTS_DIR / 'summary_comparison.csv'}")
    print("\nsummary_comparison.csv")
    print(comparison.to_string(index=False))


if __name__ == "__main__":
    main()
