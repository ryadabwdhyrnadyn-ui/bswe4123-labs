import os
import random
from typing import Any, Dict, List

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from observability import (
    RequestObservabilityMiddleware,
    error_response,
    get_or_create_request_id,
)
from validation import validate_exam_payload

SERVICE_NAME = "room_booking_service"
LOG_FILE = "booking.log"
FAILURE_RATE = float(os.getenv("FAILURE_RATE", "0.0"))

ROOMS: List[Dict[str, Any]] = [
    {"room_id": "R-101", "capacity": 50},
    {"room_id": "R-201", "capacity": 150},
    {"room_id": "R-301", "capacity": 300},
    {"room_id": "AUD-1", "capacity": 500},
]

BOOKINGS: List[Dict[str, Any]] = []

app = FastAPI(title="Room Booking Service")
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


def _overlaps(a_start: float, a_end: float, b_start: float, b_end: float) -> bool:
    return a_start < b_end and b_start < a_end


@app.get("/health/live")
def health_live():
    return {"status": "ok"}

@app.get("/health/ready")
def health_ready():
    return {"status": "ready"}

@app.get("/rooms")
async def list_rooms(request: Request):
    request_id = request.state.request_id
    return JSONResponse(
        status_code=200,
        content={"rooms": ROOMS, "request_id": request_id},
        headers={"X-Request-ID": request_id},
    )


@app.get("/bookings/{exam_id}")
async def get_booking_by_exam(exam_id: str, request: Request):
    request_id = request.state.request_id
    clean_id = exam_id.strip()
    for b in BOOKINGS:
        if b["exam_id"] == clean_id:
            return JSONResponse(
                status_code=200,
                content={"booking": b, "request_id": request_id},
                headers={"X-Request-ID": request_id},
            )
    return error_response(
        status_code=404,
        request_id=request_id,
        error_code="BOOKING_NOT_FOUND",
        message=f"No booking found for exam {clean_id}",
        details=[f"exam_id '{clean_id}' is not booked"],
    )


@app.post("/bookings", status_code=201)
async def create_booking(request: Request):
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
            message="Exam booking validation failed",
            details=validation_errors,
        )

    if random.random() < FAILURE_RATE:
        return error_response(
            status_code=500,
            request_id=request_id,
            error_code="BOOKING_TRANSIENT_FAILURE",
            message="Simulated transient failure in room booking service",
            details=[f"Triggered by FAILURE_RATE={FAILURE_RATE}"],
        )

    day = payload["day"].strip()
    start_hour = float(payload["start_hour"])
    end_hour = float(payload["end_hour"])
    students = int(payload["students"])
    exam_id = payload["exam_id"].strip()
    course_code = payload["course_code"].strip()

    for existing in BOOKINGS:
        if existing["exam_id"] == exam_id:
            return JSONResponse(
                status_code=201,
                content=existing,
                headers={"X-Request-ID": request_id},
            )

    for room in ROOMS:
        if room["capacity"] < students:
            continue

        conflict = any(
            b["room_id"] == room["room_id"]
            and b["day"] == day
            and _overlaps(start_hour, end_hour, b["start_hour"], b["end_hour"])
            for b in BOOKINGS
        )
        if not conflict:
            booking = {
                "booking_id": f"BK-{len(BOOKINGS) + 1:04d}",
                "exam_id": exam_id,
                "course_code": course_code,
                "room_id": room["room_id"],
                "day": day,
                "start_hour": start_hour,
                "end_hour": end_hour,
                "students": students,
                "request_id": request_id,
            }
            BOOKINGS.append(booking)
            return JSONResponse(
                status_code=201,
                content=booking,
                headers={"X-Request-ID": request_id},
            )

    return error_response(
        status_code=409,
        request_id=request_id,
        error_code="NO_ROOM_AVAILABLE",
        message="No free room available for the requested time and student count",
        details=[f"No room with capacity >= {students} is free on {day} ({start_hour}-{end_hour})"],
    )
