import argparse
import asyncio
import csv
import argparse
import json
import math
import os
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx

from observability import log_retry

SERVICE_NAME = "exams_client"
LOG_FILE = os.getenv("CLIENT_LOG_FILE", "client.log")
DEFAULT_SCHEDULER_URL = os.getenv("SCHEDULER_URL", "http://127.0.0.1:8000")
DEFAULT_MAX_RETRIES = int(os.getenv("CLIENT_MAX_RETRIES", "3"))
DEFAULT_RETRY_DELAY = float(os.getenv("CLIENT_RETRY_DELAY", "0.1"))
DEFAULT_TIMEOUT = float(os.getenv("CLIENT_TIMEOUT", "3.0"))

RETRYABLE_STATUS_CODES = {500, 502, 503, 504}


def log_json_event(payload: Dict[str, Any]) -> None:
    record = {"timestamp": datetime.now(timezone.utc).isoformat(), **payload}
    with Path(LOG_FILE).open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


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


def derive_batch_key(exam_id: str) -> str:
    clean_id = (exam_id or "").strip()
    return f"batch-exam-{clean_id}" if clean_id else f"op-{uuid.uuid4()}"


async def call_rooms(base_url: str, timeout_s: float) -> int:
    request_id = str(uuid.uuid4())
    t0 = time.perf_counter()
    try:
        async with httpx.AsyncClient(timeout=timeout_s) as client:
            resp = await client.get(f"{base_url}/rooms", headers={"X-Request-ID": request_id})
        rid = resp.headers.get("X-Request-ID", request_id)
        duration_ms = round((time.perf_counter() - t0) * 1000, 2)
        log_json_event(
            {
                "event": "request_completed",
                "service": SERVICE_NAME,
                "request_id": rid,
                "command": "rooms",
                "status_code": resp.status_code,
                "duration_ms": duration_ms,
            }
        )
        if resp.status_code == 200:
            rooms = resp.json().get("rooms", [])
            print(f"[request_id={rid}] status=200 rooms_count={len(rooms)}")
            for r in rooms:
                print(f"  - room_id={r.get('room_id')} capacity={r.get('capacity')}")
            return 0
        print(f"[request_id={rid}] status={resp.status_code} result=unknown")
        return 1
    except Exception as exc:
        duration_ms = round((time.perf_counter() - t0) * 1000, 2)
        log_json_event(
            {
                "event": "request_error",
                "service": SERVICE_NAME,
                "request_id": request_id,
                "command": "rooms",
                "error": str(exc),
                "duration_ms": duration_ms,
            }
        )
        print(f"[request_id={request_id}] status=unknown error={exc}")
        return 1


async def call_show(base_url: str, exam_id: str, timeout_s: float) -> int:
    request_id = str(uuid.uuid4())
    t0 = time.perf_counter()
    try:
        async with httpx.AsyncClient(timeout=timeout_s) as client:
            resp = await client.get(f"{base_url}/exams/{exam_id}", headers={"X-Request-ID": request_id})
        rid = resp.headers.get("X-Request-ID", request_id)
        duration_ms = round((time.perf_counter() - t0) * 1000, 2)
        log_json_event(
            {
                "event": "request_completed",
                "service": SERVICE_NAME,
                "request_id": rid,
                "command": "show",
                "exam_id": exam_id,
                "status_code": resp.status_code,
                "duration_ms": duration_ms,
            }
        )
        if resp.status_code == 200:
            exam = resp.json().get("exam", {})
            booking = exam.get("booking", exam)
            room_id = booking.get("room_id", exam.get("room_id", "unknown"))
            day = exam.get("day", booking.get("day", "unknown"))
            start_h = exam.get("start_hour", booking.get("start_hour", "?"))
            end_h = exam.get("end_hour", booking.get("end_hour", "?"))
            print(
                f"[request_id={rid}] status=200 exam_id={exam_id} room_id={room_id} "
                f"day={day} slot={start_h}-{end_h}"
            )
            return 0
        if resp.status_code == 404:
            print(f"[request_id={rid}] status=404 exam_id={exam_id} booking=not_found")
            return 1
        print(f"[request_id={rid}] status={resp.status_code} exam_id={exam_id} result=unknown")
        return 1
    except Exception as exc:
        duration_ms = round((time.perf_counter() - t0) * 1000, 2)
        log_json_event(
            {
                "event": "request_error",
                "service": SERVICE_NAME,
                "request_id": request_id,
                "command": "show",
                "exam_id": exam_id,
                "error": str(exc),
                "duration_ms": duration_ms,
            }
        )
        print(f"[request_id={request_id}] exam_id={exam_id} status=unknown error={exc}")
        return 1


async def schedule_one(
    base_url: str,
    payload: Dict[str, Any],
    idempotency_key: Optional[str],
    max_retries: int,
    retry_delay: float,
    timeout_s: float,
    source_label: str = "schedule",
) -> Dict[str, Any]:
    request_id = str(uuid.uuid4())
    t0 = time.perf_counter()
    attempts_allowed = max_retries if idempotency_key else 1
    last_status: Optional[int] = None
    last_reason = "unknown"

    async with httpx.AsyncClient(timeout=timeout_s) as client:
        for attempt in range(1, attempts_allowed + 1):
            headers: Dict[str, str] = {"X-Request-ID": request_id}
            if idempotency_key:
                headers["Idempotency-Key"] = idempotency_key

            try:
                resp = await client.post(f"{base_url}/exams", json=payload, headers=headers)
            except (httpx.ConnectError, httpx.TimeoutException) as exc:
                last_reason = f"{type(exc).__name__}: {exc}"
                if idempotency_key and attempt < attempts_allowed:
                    log_retry(LOG_FILE, SERVICE_NAME, request_id, attempt, last_reason)
                    await asyncio.sleep(retry_delay * attempt)
                    continue
                duration_ms = round((time.perf_counter() - t0) * 1000, 2)
                log_json_event(
                    {
                        "event": "request_completed",
                        "service": SERVICE_NAME,
                        "request_id": request_id,
                        "command": source_label,
                        "exam_id": payload.get("exam_id"),
                        "idempotency_key": idempotency_key,
                        "outcome": "unknown",
                        "reason": last_reason,
                        "duration_ms": duration_ms,
                    }
                )
                return {
                    "request_id": request_id,
                    "outcome": "unknown",
                    "status_code": None,
                    "reason": last_reason,
                    "duration_ms": duration_ms,
                    "details": [last_reason],
                }

            rid = resp.headers.get("X-Request-ID", request_id)
            last_status = resp.status_code
            body: Dict[str, Any] = {}
            try:
                body = resp.json() if resp.content else {}
            except Exception:
                body = {}

            if resp.status_code == 201:
                replayed = bool(body.get("idempotent_replay", False)) or (
                    resp.headers.get("X-Idempotent-Replay", "").lower() == "true"
                )
                outcome = "replayed" if replayed else "new"
                duration_ms = round((time.perf_counter() - t0) * 1000, 2)
                log_json_event(
                    {
                        "event": "request_completed",
                        "service": SERVICE_NAME,
                        "request_id": rid,
                        "command": source_label,
                        "exam_id": payload.get("exam_id"),
                        "idempotency_key": idempotency_key,
                        "outcome": outcome,
                        "status_code": 201,
                        "duration_ms": duration_ms,
                    }
                )
                return {
                    "request_id": rid,
                    "outcome": outcome,
                    "status_code": 201,
                    "data": body,
                    "duration_ms": duration_ms,
                    "details": [],
                }

            if resp.status_code in (422, 409):
                details = body.get("details") or [body.get("message", "Request rejected")]
                duration_ms = round((time.perf_counter() - t0) * 1000, 2)
                log_json_event(
                    {
                        "event": "request_completed",
                        "service": SERVICE_NAME,
                        "request_id": rid,
                        "command": source_label,
                        "exam_id": payload.get("exam_id"),
                        "idempotency_key": idempotency_key,
                        "outcome": "rejected",
                        "status_code": resp.status_code,
                        "details": details,
                        "duration_ms": duration_ms,
                    }
                )
                return {
                    "request_id": rid,
                    "outcome": "rejected",
                    "status_code": resp.status_code,
                    "details": details,
                    "duration_ms": duration_ms,
                }

            if resp.status_code in RETRYABLE_STATUS_CODES:
                last_reason = f"HTTP {resp.status_code}: {body.get('message', 'transient/lost reply')}"
                if idempotency_key and attempt < attempts_allowed:
                    log_retry(LOG_FILE, SERVICE_NAME, rid, attempt, last_reason)
                    await asyncio.sleep(retry_delay * attempt)
                    continue
                duration_ms = round((time.perf_counter() - t0) * 1000, 2)
                log_json_event(
                    {
                        "event": "request_completed",
                        "service": SERVICE_NAME,
                        "request_id": rid,
                        "command": source_label,
                        "exam_id": payload.get("exam_id"),
                        "idempotency_key": idempotency_key,
                        "outcome": "unknown",
                        "status_code": resp.status_code,
                        "reason": last_reason,
                        "duration_ms": duration_ms,
                    }
                )
                return {
                    "request_id": rid,
                    "outcome": "unknown",
                    "status_code": resp.status_code,
                    "reason": last_reason,
                    "duration_ms": duration_ms,
                    "details": [last_reason],
                }

            duration_ms = round((time.perf_counter() - t0) * 1000, 2)
            log_json_event(
                {
                    "event": "request_completed",
                    "service": SERVICE_NAME,
                    "request_id": rid,
                    "command": source_label,
                    "exam_id": payload.get("exam_id"),
                    "idempotency_key": idempotency_key,
                    "outcome": "unknown",
                    "status_code": last_status,
                    "duration_ms": duration_ms,
                }
            )
            return {
                "request_id": rid,
                "outcome": "unknown",
                "status_code": last_status,
                "duration_ms": duration_ms,
                "details": [body.get("message", "unknown response")],
            }

    duration_ms = round((time.perf_counter() - t0) * 1000, 2)
    return {
        "request_id": request_id,
        "outcome": "unknown",
        "status_code": last_status,
        "duration_ms": duration_ms,
        "details": [last_reason],
    }


def _print_schedule_line(exam_id: str, res: Dict[str, Any]) -> None:
    rid = res["request_id"]
    outcome = res["outcome"]
    status = res.get("status_code")
    if outcome in ("new", "replayed"):
        booking = (res.get("data") or {}).get("booking", {})
        room_id = booking.get("room_id", "assigned")
        print(f"[request_id={rid}] exam_id={exam_id} outcome={outcome} status={status} room_id={room_id}")
    elif outcome == "rejected":
        details = res.get("details") or []
        joined = "; ".join(str(d) for d in details)
        print(f"[request_id={rid}] exam_id={exam_id} outcome=rejected status={status} problems=[{joined}]")
    else:
        print(f"[request_id={rid}] exam_id={exam_id} outcome=unknown status={status}")


def _parse_int_or_raw(val: Any) -> Any:
    s = str(val).strip()
    try:
        return int(s)
    except ValueError:
        return s


def load_exams_csv(csv_path: Path) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    with csv_path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for raw_row in reader:
            row = {(k or "").strip().lstrip("\ufeff"): (v or "").strip() for k, v in raw_row.items()}
            rows.append(
                {
                    "exam_id": row.get("exam_id", ""),
                    "course_code": row.get("course_code", ""),
                    "day": row.get("day", ""),
                    "start_hour": _parse_int_or_raw(row.get("start_hour", "")),
                    "end_hour": _parse_int_or_raw(row.get("end_hour", "")),
                    "students": _parse_int_or_raw(row.get("students", "")),
                }
            )
    return rows


async def run_batch(
    base_url: str,
    csv_file: Path,
    max_retries: int,
    retry_delay: float,
    timeout_s: float,
    stop_after: Optional[int] = None,
) -> int:
    exams = load_exams_csv(csv_file)
    counts = {"new": 0, "replayed": 0, "rejected": 0, "unknown": 0}
    durations: List[float] = []
    booked_exam_ids: List[str] = []

    processed = 0
    for payload in exams:
        if stop_after is not None and processed >= stop_after:
            print(f"[batch] stopped early after {processed} exams")
            break
        processed += 1
        exam_id = payload.get("exam_id", "")
        idem_key = derive_batch_key(exam_id)
        res = await schedule_one(
            base_url=base_url,
            payload=payload,
            idempotency_key=idem_key,
            max_retries=max_retries,
            retry_delay=retry_delay,
            timeout_s=timeout_s,
            source_label="schedule-batch",
        )
        _print_schedule_line(exam_id, res)
        outcome = res["outcome"]
        counts[outcome] = counts.get(outcome, 0) + 1
        durations.append(float(res["duration_ms"]))
        if outcome in ("new", "replayed") and exam_id:
            booked_exam_ids.append(exam_id)

    unique_booked = len(set(booked_exam_ids))
    duplicate_count = len(booked_exam_ids) - unique_booked
    p50 = percentile(durations, 50)
    p95 = percentile(durations, 95)

    print(
        f"BATCH_SUMMARY processed={processed} new={counts['new']} replayed={counts['replayed']} "
        f"rejected={counts['rejected']} unknown={counts['unknown']} "
        f"unique_booked={unique_booked} duplicates={duplicate_count} p50_ms={p50} p95_ms={p95}"
    )
    return 0 if duplicate_count == 0 else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Safe CLI client for the Exams Office")
    parser.add_argument("--base-url", default=DEFAULT_SCHEDULER_URL, help="Scheduler service URL")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT, help="Request timeout in seconds")
    parser.add_argument("--max-retries", type=int, default=DEFAULT_MAX_RETRIES, help="Max retry attempts")
    parser.add_argument("--retry-delay", type=float, default=DEFAULT_RETRY_DELAY, help="Base retry delay in seconds")

    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("rooms", help="List available rooms")

    p_show = sub.add_parser("show", help="Show booking for a single exam")
    p_show.add_argument("--exam-id", required=True, help="Exam ID")

    p_sched = sub.add_parser("schedule", help="Schedule a single exam")
    p_sched.add_argument("--exam-id", required=True)
    p_sched.add_argument("--course-code", required=True)
    p_sched.add_argument("--day", required=True)
    p_sched.add_argument("--start-hour", required=True, type=int)
    p_sched.add_argument("--end-hour", required=True, type=int)
    p_sched.add_argument("--students", required=True, type=int)
    p_sched.add_argument("--idempotency-key", default=None, help="Optional explicit idempotency key")
    p_sched.add_argument("--no-key", action="store_true", help="Send without Idempotency-Key (no retries)")

    p_batch = sub.add_parser("schedule-batch", help="Schedule exams from a CSV file")
    p_batch.add_argument("--csv-file", required=True, help="Path to CSV file")
    p_batch.add_argument("--stop-after", type=int, default=None, help="Stop after N exams to simulate partial run")

    return parser


async def main_async(args: argparse.Namespace) -> int:
    if args.command == "rooms":
        return await call_rooms(args.base_url, args.timeout)
    if args.command == "show":
        return await call_show(args.base_url, args.exam_id, args.timeout)
    if args.command == "schedule":
        payload = {
            "exam_id": args.exam_id,
            "course_code": args.course_code,
            "day": args.day,
            "start_hour": args.start_hour,
            "end_hour": args.end_hour,
            "students": args.students,
        }
        idem_key = None if args.no_key else (args.idempotency_key or f"single-{uuid.uuid4()}")
        res = await schedule_one(
            base_url=args.base_url,
            payload=payload,
            idempotency_key=idem_key,
            max_retries=args.max_retries,
            retry_delay=args.retry_delay,
            timeout_s=args.timeout,
            source_label="schedule",
        )
        _print_schedule_line(args.exam_id, res)
        return 0 if res["outcome"] in ("new", "replayed") else 1
    if args.command == "schedule-batch":
        return await run_batch(
            base_url=args.base_url,
            csv_file=Path(args.csv_file),
            max_retries=args.max_retries,
            retry_delay=args.retry_delay,
            timeout_s=args.timeout,
            stop_after=args.stop_after,
        )
    return 1


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    code = asyncio.run(main_async(args))
    sys.exit(code)


if __name__ == "__main__":
    main()


