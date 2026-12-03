import asyncio
import os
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
BOOKING_SERVICE_URL = os.getenv("BOOKING_SERVICE_URL", "http://127.0.0.1:8001/bookings")
MAX_RETRIES = int(os.getenv("MAX_RETRIES", "3"))
RETRY_DELAY_SECONDS = float(os.getenv("RETRY_DELAY_SECONDS", "0.1"))
REQUEST_TIMEOUT_SECONDS = float(os.getenv("REQUEST_TIMEOUT_SECONDS", "2.0"))

RETRYABLE_STATUS_CODES = {500, 502, 503}
SCHEDULED_EXAMS: List[Dict[str, Any]] = []

app = FastAPI(title="Exam Scheduler Service")
app.add_middleware(
    RequestObservabilityMiddleware,
    service_name=SERVICE_NAME,
    log_file=LOG_FILE,
)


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


@app.post("/exams", status_code=201)
async def schedule_exam(request: Request):
    request_id = request.state.request_id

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
                exam_record = {
                    "exam_id": payload["exam_id"].strip(),
                    "course_code": payload["course_code"].strip(),
                    "day": payload["day"].strip(),
                    "start_hour": payload["start_hour"],
                    "end_hour": payload["end_hour"],
                    "students": payload["students"],
                    "booking": booking_data,
                    "request_id": request_id,
                }
                SCHEDULED_EXAMS.append(exam_record)
                return JSONResponse(
                    status_code=201,
                    content=exam_record,
                    headers={"X-Request-ID": request_id},
                )

            if resp.status_code == 409:
                remote_details = []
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
