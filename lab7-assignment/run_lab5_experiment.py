import json
import math
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List

import httpx

PY = sys.executable
BASE_DIR = Path(__file__).resolve().parent
BOOK_PORT = 8201
SCHED_PORT = 8200
BOOK_URL = f"http://127.0.0.1:{BOOK_PORT}"
SCHED_URL = f"http://127.0.0.1:{SCHED_PORT}"


def percentile(values: List[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    k = (len(ordered) - 1) * (pct / 100.0)
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return round(ordered[int(k)], 2)
    return round(ordered[f] * (c - k) + ordered[c] * (k - f), 2)


def read_jsonl(path: Path) -> List[Dict[str, Any]]:
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            rows.append(json.loads(line))
    return rows


def wait_ready(url: str, timeout_s: float = 12.0) -> None:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            r = httpx.get(url, timeout=1.0)
            if r.status_code < 500:
                return
        except Exception:
            time.sleep(0.2)
    raise RuntimeError(f"Service at {url} did not become ready in time")


def start_services(drop_first_reply: bool = False) -> tuple[subprocess.Popen, subprocess.Popen]:
    for lf in ("booking.log", "scheduler.log", "client.log"):
        p = BASE_DIR / lf
        if p.exists():
            p.unlink()

    env_booking = os.environ.copy()
    env_booking["FAILURE_RATE"] = "0.0"

    env_sched = os.environ.copy()
    env_sched["DROP_FIRST_REPLY"] = "1" if drop_first_reply else "0"
    env_sched["BOOKING_BASE_URL"] = BOOK_URL
    env_sched["BOOKING_SERVICE_URL"] = f"{BOOK_URL}/bookings"

    p_book = subprocess.Popen(
        [PY, "-m", "uvicorn", "room_booking_service:app", "--host", "127.0.0.1", "--port", str(BOOK_PORT), "--log-level", "warning"],
        cwd=str(BASE_DIR),
        env=env_booking,
    )
    p_sched = subprocess.Popen(
        [PY, "-m", "uvicorn", "scheduler_service:app", "--host", "127.0.0.1", "--port", str(SCHED_PORT), "--log-level", "warning"],
        cwd=str(BASE_DIR),
        env=env_sched,
    )
    wait_ready(f"{BOOK_URL}/rooms")
    wait_ready(f"{SCHED_URL}/rooms")
    return p_book, p_sched


def stop_services(procs: tuple[subprocess.Popen, subprocess.Popen]) -> None:
    for p in procs:
        p.terminate()
    for p in procs:
        try:
            p.wait(timeout=5)
        except subprocess.TimeoutExpired:
            p.kill()


def run_cli(*args: str) -> str:
    res = subprocess.run(
        [PY, str(BASE_DIR / "exams.py"), "--base-url", SCHED_URL, *args],
        cwd=str(BASE_DIR),
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode != 0 and not res.stdout.strip():
        return f"[STDERR] {res.stderr.strip()}"
    return res.stdout.strip()


def extract_summary_line(output: str) -> str:
    for line in output.splitlines():
        if line.startswith("BATCH_SUMMARY"):
            return line
    return output


def main() -> None:
    procs = start_services(drop_first_reply=False)
    try:
        rooms_out = run_cli("rooms")
        part1_out = run_cli("schedule-batch", "--csv-file", "exams_batch.csv", "--stop-after", "15")
        part2_out = run_cli("schedule-batch", "--csv-file", "exams_batch.csv")
        show_out = run_cli("show", "--exam-id", "EX-2001")

        r_diff = httpx.post(
            f"{SCHED_URL}/exams",
            headers={"Idempotency-Key": "batch-exam-EX-2001"},
            json={
                "exam_id": "EX-2001",
                "course_code": "BSWE4123",
                "day": "2026-12-15",
                "start_hour": 9,
                "end_hour": 11,
                "students": 49,
            },
        )
        diff_body_status = r_diff.status_code
    finally:
        stop_services(procs)

    procs = start_services(drop_first_reply=True)
    try:
        drop_out = run_cli("schedule-batch", "--csv-file", "exams_batch.csv")
        client_logs = read_jsonl(BASE_DIR / "client.log")
        sched_logs = read_jsonl(BASE_DIR / "scheduler.log")
        book_logs = read_jsonl(BASE_DIR / "booking.log")
    finally:
        stop_services(procs)

    client_durs = [
        float(e["duration_ms"])
        for e in client_logs
        if e.get("event") == "request_completed" and e.get("command") == "schedule-batch"
    ]
    sched_durs = [
        float(e["duration_ms"])
        for e in sched_logs
        if e.get("event") == "request_completed" and e.get("path") == "/exams"
    ]
    book_durs = [
        float(e["duration_ms"])
        for e in book_logs
        if e.get("event") == "request_completed" and e.get("path") == "/bookings"
    ]

    dropped_event = next((e for e in sched_logs if e.get("event") == "reply_dropped"), None)
    sample_trail: List[Dict[str, Any]] = []
    sample_exam_id = None
    sample_request_id = None
    if dropped_event:
        sample_exam_id = dropped_event.get("exam_id")
        sample_request_id = dropped_event.get("request_id")
        all_events = client_logs + sched_logs + book_logs
        sample_trail = [
            e for e in all_events
            if e.get("request_id") == sample_request_id or e.get("exam_id") == sample_exam_id
        ]
        sample_trail.sort(key=lambda x: x.get("timestamp", ""))

    report = {
        "rooms_sample": rooms_out.splitlines(),
        "show_sample": show_out,
        "same_key_different_body_status": diff_body_status,
        "half_way_run_1_summary": extract_summary_line(part1_out),
        "half_way_run_2_full_summary": extract_summary_line(part2_out),
        "drop_first_reply_batch_summary": extract_summary_line(drop_out),
        "latencies_ms": {
            "client": {"count": len(client_durs), "p50": percentile(client_durs, 50), "p95": percentile(client_durs, 95)},
            "scheduler_service": {"count": len(sched_durs), "p50": percentile(sched_durs, 50), "p95": percentile(sched_durs, 95)},
            "room_booking_service": {"count": len(book_durs), "p50": percentile(book_durs, 50), "p95": percentile(book_durs, 95)},
        },
        "dropped_reply_sample_exam_id": sample_exam_id,
        "dropped_reply_sample_request_id": sample_request_id,
        "dropped_reply_trail": sample_trail,
    }
    print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
