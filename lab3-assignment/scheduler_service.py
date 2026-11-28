import os
import time
import httpx
from fastapi import FastAPI, HTTPException, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

app = FastAPI(title="Exam Scheduler Service")

ROOM_BOOKING_URL = os.getenv("ROOM_BOOKING_URL", "http://127.0.0.1:8001").rstrip("/")
REQUEST_TIMEOUT = float(os.getenv("REQUEST_TIMEOUT", "1.5"))
MAX_RETRIES = int(os.getenv("MAX_RETRIES", "3"))


class ExamRequest(BaseModel):
    id: str = Field(..., min_length=1)
    course_code: str = Field(..., min_length=1)
    day: str = Field(..., min_length=1)
    start_hour: float = Field(..., ge=0, le=24)
    end_hour: float = Field(..., ge=0, le=24)
    num_students: int = Field(..., gt=0)


def call_with_backoff(method: str, path: str, **kwargs) -> httpx.Response:
    url = f"{ROOM_BOOKING_URL}{path}"
    last_error = "Unknown error"

    for attempt in range(MAX_RETRIES + 1):
        try:
            with httpx.Client(timeout=REQUEST_TIMEOUT) as client:
                response = client.request(method, url, **kwargs)

            # عدم إعادة المحاولة مطلقاً على 404 أو 409
            if response.status_code in (404, 409):
                return response

            # إعادة المحاولة عند أخطاء الخادم 5xx
            if response.status_code >= 500:
                last_error = f"HTTP {response.status_code}"
            else:
                return response

        except (httpx.TimeoutException, httpx.ConnectError, httpx.RequestError) as exc:
            last_error = f"{type(exc).__name__}: {exc}"

        if attempt < MAX_RETRIES:
            backoff_seconds = 0.5 * (2 ** attempt)  # 0.5, 1.0, 2.0 ...
            print(
                f"[RETRY] attempt={attempt + 1}/{MAX_RETRIES} "
                f"method={method} path={path} reason={last_error} backoff={backoff_seconds}s"
            )
            time.sleep(backoff_seconds)

    raise ConnectionError(
        f"Room Booking Service could not be reached after {MAX_RETRIES} retries ({last_error})"
    )


@app.get("/config")
def get_config():
    return {
        "room_booking_url": ROOM_BOOKING_URL,
        "timeout": REQUEST_TIMEOUT,
        "max_retries": MAX_RETRIES,
    }


@app.post("/exams")
def post_exams(exam: ExamRequest):
    if exam.end_hour <= exam.start_hour:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="end_hour must be greater than start_hour",
        )

    # 1. الاستعلام عن القاعات المتاحة والشاغرة بسعة تكفي عدد الطلاب
    try:
        rooms_response = call_with_backoff(
            "GET",
            "/rooms",
            params={
                "day": exam.day,
                "start_hour": exam.start_hour,
                "end_hour": exam.end_hour,
                "min_capacity": exam.num_students,
            },
        )
    except ConnectionError as exc:
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"detail": str(exc)},
        )

    if rooms_response.status_code == 409:
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={"detail": "No free room is large enough for this exam"},
        )

    if rooms_response.status_code != 200:
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"detail": f"Unexpected response from Room Booking Service: {rooms_response.status_code}"},
        )

    rooms = rooms_response.json().get("rooms", [])
    free_large_enough_rooms = [r for r in rooms if r.get("capacity", 0) >= exam.num_students]

    if not free_large_enough_rooms:
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={"detail": "No free room is large enough for this exam"},
        )

    # 2. اختيار أصغر قاعة مناسبة وشاغرة
    smallest_room = min(free_large_enough_rooms, key=lambda r: r["capacity"])

    # 3. حجز القاعة عبر Room Booking Service
    try:
        booking_response = call_with_backoff(
            "POST",
            "/bookings",
            json={
                "exam_id": exam.id,
                "course_code": exam.course_code,
                "room_id": smallest_room["id"],
                "day": exam.day,
                "start_hour": exam.start_hour,
                "end_hour": exam.end_hour,
            },
        )
    except ConnectionError as exc:
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"detail": str(exc)},
        )

    if booking_response.status_code == 409:
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={"detail": "No free room is large enough or room is already booked"},
        )

    if booking_response.status_code not in (200, 201):
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"detail": f"Booking failed with status {booking_response.status_code}"},
        )

    return JSONResponse(
        status_code=status.HTTP_201_CREATED,
        content={
            "exam_id": exam.id,
            "course_code": exam.course_code,
            "booked_room": booking_response.json(),
        },
    )