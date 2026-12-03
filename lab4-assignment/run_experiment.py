import asyncio
import json
import math
import os
import subprocess
import sys
import time
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Dict, List

import httpx

BASE_DIR = Path(__file__).resolve().parent
SCHEDULER_LOG = BASE_DIR / "scheduler.log"
BOOKING_LOG = BASE_DIR / "booking.log"

SCHEDULER_PORT = 8000
BOOKING_PORT = 8001
SCHEDULER_URL = f"http://127.0.0.1:{SCHEDULER_PORT}/exams"
BOOKING_URL = f"http://127.0.0.1:{BOOKING_PORT}/bookings"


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


async def wait_for_service(url: str, timeout_s: float = 10.0) -> None:
    deadline = time.perf_counter() + timeout_s
    async with httpx.AsyncClient(timeout=1.0) as client:
        while time.perf_counter() < deadline:
            try:
                r = await client.post(url, json={})
                if r.status_code in (200, 201, 400, 404, 409, 422, 500, 502, 503):
                    return
            except Exception:
                await asyncio.sleep(0.15)
    raise RuntimeError(f"Service did not become ready at {url}")


def load_json_lines(path: Path) -> List[Dict[str, Any]]:
    if not path.exists():
        return []
    records: List[Dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                records.append(json.loads(line))
    return records


async def run_50_requests(total: int = 50) -> List[Dict[str, Any]]:
    results: List[Dict[str, Any]] = []
    # Distribute across slots so room conflicts (409) happen occasionally while most slots succeed (201)
    slots = [
        ((date.today() + timedelta(days=5)).isoformat(), 8, 10),
        ((date.today() + timedelta(days=5)).isoformat(), 10, 12),
        ((date.today() + timedelta(days=5)).isoformat(), 12, 14),
        ((date.today() + timedelta(days=6)).isoformat(), 8, 10),
        ((date.today() + timedelta(days=6)).isoformat(), 10, 12),
        ((date.today() + timedelta(days=6)).isoformat(), 12, 14),
        ((date.today() + timedelta(days=7)).isoformat(), 8, 10),
        ((date.today() + timedelta(days=7)).isoformat(), 10, 12),
        ((date.today() + timedelta(days=7)).isoformat(), 12, 14),
        ((date.today() + timedelta(days=8)).isoformat(), 9, 11),
    ]

    async with httpx.AsyncClient(timeout=10.0) as client:
        for i in range(1, total + 1):
            day_str, start_h, end_h = slots[(i - 1) % len(slots)]
            payload = {
                "exam_id": f"EX-{1000 + i}",
                "course_code": "BSWE4123",
                "day": day_str,
                "start_hour": start_h,
                "end_hour": end_h,
                "students": 40,
            }
            t0 = time.perf_counter()
            resp = await client.post(SCHEDULER_URL, json=payload)
            elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
            results.append(
                {
                    "index": i,
                    "status_code": resp.status_code,
                    "request_id": resp.headers.get("X-Request-ID"),
                    "client_ms": elapsed_ms,
                }
            )
    return results


def analyze_logs(results: List[Dict[str, Any]]) -> Dict[str, Any]:
    sched_entries = load_json_lines(SCHEDULER_LOG)
    book_entries = load_json_lines(BOOKING_LOG)

    retries_by_req: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    sched_completed_by_req: Dict[str, List[Dict[str, Any]]] = defaultdict(list)

    for entry in sched_entries:
        rid = entry.get("request_id")
        if not rid:
            continue
        if entry.get("event") == "retry":
            retries_by_req[rid].append(entry)
        elif (
            entry.get("event") == "request_completed"
            and entry.get("method") == "POST"
            and entry.get("path") == "/exams"
        ):
            sched_completed_by_req[rid].append(entry)

    status_201_after_retry_rids: List[str] = []
    durations_ms: List[float] = []

    for res in results:
        rid = res["request_id"]
        if res["status_code"] == 201 and len(retries_by_req.get(rid, [])) >= 1:
            status_201_after_retry_rids.append(rid)

        completed_list = sched_completed_by_req.get(rid, [])
        if completed_list and "duration_ms" in completed_list[-1]:
            durations_ms.append(float(completed_list[-1]["duration_ms"]))
        else:
            durations_ms.append(float(res["client_ms"]))

    p50 = percentile(durations_ms, 50)
    p95 = percentile(durations_ms, 95)

    sample_trail: List[Dict[str, Any]] = []
    if status_201_after_retry_rids:
        sample_rid = status_201_after_retry_rids[0]
        all_for_rid = [
            e for e in (sched_entries + book_entries) if e.get("request_id") == sample_rid
        ]
        all_for_rid.sort(key=lambda x: x.get("timestamp", ""))
        sample_trail = all_for_rid

    return {
        "total_requests": len(results),
        "status_201_count": sum(1 for r in results if r["status_code"] == 201),
        "status_201_after_retry_count": len(status_201_after_retry_rids),
        "p50_ms": p50,
        "p95_ms": p95,
        "sample_retry_success_request_id": status_201_after_retry_rids[0] if status_201_after_retry_rids else None,
        "sample_trail": sample_trail,
    }


async def main() -> None:
    for p in (SCHEDULER_LOG, BOOKING_LOG):
        if p.exists():
            p.unlink()

    env_booking = os.environ.copy()
    env_booking["FAILURE_RATE"] = os.getenv("FAILURE_RATE", "0.3")

    env_scheduler = os.environ.copy()
    env_scheduler["BOOKING_SERVICE_URL"] = BOOKING_URL
    env_scheduler["MAX_RETRIES"] = os.getenv("MAX_RETRIES", "3")
    env_scheduler["RETRY_DELAY_SECONDS"] = os.getenv("RETRY_DELAY_SECONDS", "0.05")

    py_exe = sys.executable
    booking_proc = subprocess.Popen(
        [py_exe, "-m", "uvicorn", "room_booking_service:app", "--host", "127.0.0.1", "--port", str(BOOKING_PORT)],
        cwd=str(BASE_DIR),
        env=env_booking,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    scheduler_proc = subprocess.Popen(
        [py_exe, "-m", "uvicorn", "scheduler_service:app", "--host", "127.0.0.1", "--port", str(SCHEDULER_PORT)],
        cwd=str(BASE_DIR),
        env=env_scheduler,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    try:
        await wait_for_service(BOOKING_URL)
        await wait_for_service(SCHEDULER_URL)
        results = await run_50_requests(total=50)
        summary = analyze_logs(results)
        print(json.dumps(summary, indent=2, ensure_ascii=False))
    finally:
        for proc in (scheduler_proc, booking_proc):
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()


if __name__ == "__main__":
    asyncio.run(main())
