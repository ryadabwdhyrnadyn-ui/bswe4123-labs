from messaging import publish_event
import asyncio
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

import httpx
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from observability import (
    RequestObservabilityMiddleware,
    error_response,
    get_or_create_request_id,
    log_retry,
)
from validation import validate_exam_payload

SERVICE_NAME = "scheduler_service"
LOG_FILE = "scheduler.log"
BOOKING_BASE_URL = os.getenv("BOOKING_BASE_URL", "http://127.0.0.1:8001")
BOOKING_SERVICE_URL = os.getenv("BOOKING_SERVICE_URL", f"{BOOKING_BASE_URL}/bookings")
MAX_RETRIES = int(os.getenv("MAX_RETRIES", "3"))
RETRY_DELAY_SECONDS = float(os.getenv("RETRY_DELAY_SECONDS", "0.1"))
REQUEST_TIMEOUT_SECONDS = float(os.getenv("REQUEST_TIMEOUT_SECONDS", "2.0"))
DROP_FIRST_REPLY = os.getenv("DROP_FIRST_REPLY", "0") == "1"

RETRYABLE_STATUS_CODES = {500, 502, 503}
SCHEDULED_EXAMS: Dict[str, Dict[str, Any]] = {}
IDEMPOTENCY_STORE: Dict[str, Dict[str, Any]] = {}
DROPPED_KEYS: set[str] = set()

app = FastAPI(title="Exam Scheduler Service")
app.add_middleware(
    RequestObservabilityMiddleware,
    service_name=SERVICE_NAME,
    log_file=LOG_FILE,
)


def _write_event(payload: Dict[str, Any]) -> None:
    record = {"timestamp": datetime.now(timezone.utc).isoformat(), **payload}
    with Path(LOG_FILE).open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def _canonical_body_hash(payload: Dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@app.exception_handler(RequestValidationError)
async def request_validation_handler(request: Request, exc: RequestValidationError):
    request_id = getattr(request.state, "request_id", None) or get_or_create_request_id(request)
    details = [
        f"{'.'.join(str(loc) for loc in err.get('loc', []) if loc != 'body')}: {err.get('msg')}"
        for err in exc.errors()
    ]
    return error_response(
        status_code=422,
        request_id=request_id,
        error_code="VALIDATION_ERROR",
        message="Invalid request payload",
        details=details,
    )


@app.get("/health/live")
def health_live():
    return {"status": "ok"}

@app.get("/health/ready")
def health_ready():
    return {"status": "ready"}

@app.get("/rooms")
async def get_rooms(request: Request):
    request_id = request.state.request_id
    try:
        async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT_SECONDS) as client:
            resp = await client.get(f"{BOOKING_BASE_URL}/rooms", headers={"X-Request-ID": request_id})
        return JSONResponse(
            status_code=resp.status_code,
            content=resp.json(),
            headers={"X-Request-ID": request_id},
        )
    except httpx.ConnectError as exc:
        return error_response(
            status_code=503,
            request_id=request_id,
            error_code="BOOKING_SERVICE_UNAVAILABLE",
            message="Room booking service is unreachable",
            details=[str(exc)],
        )
    except httpx.TimeoutException as exc:
        return error_response(
            status_code=504,
            request_id=request_id,
            error_code="BOOKING_SERVICE_TIMEOUT",
            message="Room booking service timed out",
            details=[str(exc)],
        )


@app.get("/exams/{exam_id}")
async def get_exam(exam_id: str, request: Request):
    request_id = request.state.request_id
    clean_id = exam_id.strip()
    if clean_id in SCHEDULED_EXAMS:
        return JSONResponse(
            status_code=200,
            content={"exam": SCHEDULED_EXAMS[clean_id], "request_id": request_id},
            headers={"X-Request-ID": request_id},
        )
    try:
        async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT_SECONDS) as client:
            resp = await client.get(
                f"{BOOKING_BASE_URL}/bookings/{clean_id}",
                headers={"X-Request-ID": request_id},
            )
        if resp.status_code == 200:
            data = resp.json()
            return JSONResponse(
                status_code=200,
                content={"exam": data.get("booking", data), "request_id": request_id},
                headers={"X-Request-ID": request_id},
            )
    except Exception:
        pass

    return error_response(
        status_code=404,
        request_id=request_id,
        error_code="EXAM_NOT_FOUND",
        message=f"Exam {clean_id} not found",
        details=[f"No scheduled exam found with exam_id '{clean_id}'"],
    )


@app.post("/exams", status_code=201)
async def schedule_exam(request: Request):
    request_id = request.state.request_id
    idem_key = request.headers.get("Idempotency-Key")

    try:
        payload = await request.json()
        if not isinstance(payload, dict):
            raise ValueError("JSON body must be an object")
    except Exception as exc:
        return error_response(
            status_code=422,
            request_id=request_id,
            error_code="VALIDATION_ERROR",
            message="Invalid JSON body",
            details=[str(exc)],
        )

    validation_errors = validate_exam_payload(payload)
    if validation_errors:
        return error_response(
            status_code=422,
            request_id=request_id,
            error_code="VALIDATION_ERROR",
            message="Exam schedule validation failed",
            details=validation_errors,
        )

    body_hash = _canonical_body_hash(payload)

    if idem_key:
        stored = IDEMPOTENCY_STORE.get(idem_key)
        if stored is not None:
            if stored["body_hash"] != body_hash:
                return error_response(
                    status_code=422,
                    request_id=request_id,
                    error_code="IDEMPOTENCY_CONFLICT",
                    message="Idempotency-Key reused with a different request payload",
                    details=[f"Key '{idem_key}' was already used for a different payload"],
                )
            replay_content = dict(stored["content"])
            replay_content["idempotent_replay"] = True
            replay_content["request_id"] = request_id
            _write_event(
                {
                    "event": "idempotency_replay",
                    "service": SERVICE_NAME,
                    "request_id": request_id,
                    "idempotency_key": idem_key,
                    "exam_id": payload.get("exam_id"),
                }
            )
            return JSONResponse(
                status_code=stored["status_code"],
                content=replay_content,
                headers={"X-Request-ID": request_id, "X-Idempotent-Replay": "true"},
            )

    headers = {"X-Request-ID": request_id}
    last_reason = "Unknown error"

    async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT_SECONDS) as client:
        for attempt in range(1, MAX_RETRIES + 1):
            try:
                resp = await client.post(BOOKING_SERVICE_URL, json=payload, headers=headers)
            except httpx.ConnectError as exc:
                last_reason = f"ConnectError: {exc}"
                if attempt < MAX_RETRIES:
                    log_retry(LOG_FILE, SERVICE_NAME, request_id, attempt, last_reason)
                    await asyncio.sleep(RETRY_DELAY_SECONDS * attempt)
                    continue
                return error_response(
                    status_code=503,
                    request_id=request_id,
                    error_code="BOOKING_SERVICE_UNAVAILABLE",
                    message="Room booking service is unreachable",
                    details=[last_reason],
                )
            except httpx.TimeoutException as exc:
                last_reason = f"TimeoutException: {exc}"
                if attempt < MAX_RETRIES:
                    log_retry(LOG_FILE, SERVICE_NAME, request_id, attempt, last_reason)
                    await asyncio.sleep(RETRY_DELAY_SECONDS * attempt)
                    continue
                return error_response(
                    status_code=504,
                    request_id=request_id,
                    error_code="BOOKING_SERVICE_TIMEOUT",
                    message="Room booking service timed out",
                    details=[last_reason],
                )

            if resp.status_code == 201:
                booking_data = resp.json() if resp.content else {}
                exam_id = payload["exam_id"].strip()
                exam_record = {
                    "exam_id": exam_id,
                    "course_code": payload["course_code"].strip(),
                    "day": payload["day"].strip(),
                    "start_hour": payload["start_hour"],
                    "end_hour": payload["end_hour"],
                    "students": payload["students"],
                    "booking": booking_data,
                    "idempotent_replay": False,
                    "request_id": request_id,
                }
                SCHEDULED_EXAMS[exam_id] = exam_record

                if idem_key:
                    IDEMPOTENCY_STORE[idem_key] = {
                        "body_hash": body_hash,
                        "status_code": 201,
                        "content": dict(exam_record),
                    }
                    if DROP_FIRST_REPLY and idem_key not in DROPPED_KEYS:
                        DROPPED_KEYS.add(idem_key)
                        _write_event(
                            {
                                "event": "reply_dropped",
                                "service": SERVICE_NAME,
                                "request_id": request_id,
                                "idempotency_key": idem_key,
                                "exam_id": exam_id,
                            }
                        )
                        return JSONResponse(
                            status_code=502,
                            content={
                                "request_id": request_id,
                                "error_code": "REPLY_LOST",
                                "message": "First reply lost after processing request",
                                "details": [f"Simulated dropped reply for key {idem_key}"],
                            },
                            headers={"X-Request-ID": request_id},
                        )

                return JSONResponse(
                    status_code=201,
                    content=exam_record,
                    headers={"X-Request-ID": request_id},
                )

            if resp.status_code == 409:
                remote_details: List[str] = []
                try:
                    remote_body = resp.json()
                    remote_details = remote_body.get("details") or [remote_body.get("message", "Conflict")]
                except Exception:
                    remote_details = [resp.text or "Room conflict"]
                return error_response(
                    status_code=409,
                    request_id=request_id,
                    error_code="ROOM_CONFLICT",
                    message="No room available for the requested exam slot",
                    details=remote_details,
                )

            if resp.status_code == 422:
                remote_details = []
                try:
                    remote_body = resp.json()
                    remote_details = remote_body.get("details") or [remote_body.get("message", "Validation failed")]
                except Exception:
                    remote_details = [resp.text or "Validation failed"]
                return error_response(
                    status_code=422,
                    request_id=request_id,
                    error_code="VALIDATION_ERROR",
                    message="Booking service rejected payload as invalid",
                    details=remote_details,
                )

            if resp.status_code in RETRYABLE_STATUS_CODES:
                last_reason = f"HTTP {resp.status_code} from booking service"
                if attempt < MAX_RETRIES:
                    log_retry(LOG_FILE, SERVICE_NAME, request_id, attempt, last_reason)
                    await asyncio.sleep(RETRY_DELAY_SECONDS * attempt)
                    continue
                return error_response(
                    status_code=502,
                    request_id=request_id,
                    error_code="BAD_GATEWAY_BOOKING_FAILURE",
                    message="Room booking service failed after retry attempts",
                    details=[last_reason],
                )

            return error_response(
                status_code=502,
                request_id=request_id,
                error_code="UNEXPECTED_BOOKING_RESPONSE",
                message=f"Unexpected status {resp.status_code} from booking service",
                details=[resp.text],
            )

    return error_response(
        status_code=502,
        request_id=request_id,
        error_code="BAD_GATEWAY_BOOKING_FAILURE",
        message="Room booking service failed after retries",
        details=[last_reason],
    )
