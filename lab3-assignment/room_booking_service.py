import os
import time
from typing import Dict, Optional
from fastapi import FastAPI, HTTPException, status
from pydantic import BaseModel, Field

app = FastAPI(title="Room Booking Service")

ROOM_BOOKING_DELAY = float(os.getenv("ROOM_BOOKING_DELAY", "0.0"))

ROOMS = [
    {"id": "R101", "name": "Room 101", "capacity": 25},
    {"id": "R102", "name": "Room 102", "capacity": 50},
    {"id": "R201", "name": "Room 201", "capacity": 100},
    {"id": "R301", "name": "Room 301", "capacity": 200},
]

# تخزين الحجوزات حسب exam_id لضمان عدم حجز نفس الامتحان مرتين عند إعادة المحاولة
BOOKINGS_BY_EXAM: Dict[str, dict] = {}


class BookingRequest(BaseModel):
    exam_id: str = Field(..., min_length=1)
    course_code: str = Field(..., min_length=1)
    room_id: str = Field(..., min_length=1)
    day: str = Field(..., min_length=1)
    start_hour: float = Field(..., ge=0, le=24)
    end_hour: float = Field(..., ge=0, le=24)


def apply_delay() -> None:
    if ROOM_BOOKING_DELAY > 0:
        time.sleep(ROOM_BOOKING_DELAY)


def is_room_busy(room_id: str, day: str, start_hour: float, end_hour: float) -> bool:
    for booking in BOOKINGS_BY_EXAM.values():
        if booking["room_id"] == room_id and booking["day"].strip().lower() == day.strip().lower():
            if start_hour < booking["end_hour"] and end_hour > booking["start_hour"]:
                return True
    return False


@app.get("/health")
def health():
    apply_delay()
    return {"status": "ok", "delay": ROOM_BOOKING_DELAY}


@app.get("/rooms")
def list_rooms(
    day: Optional[str] = None,
    start_hour: Optional[float] = None,
    end_hour: Optional[float] = None,
    min_capacity: int = 0,
):
    apply_delay()
    available = []
    for room in ROOMS:
        if room["capacity"] < min_capacity:
            continue
        if day is not None and start_hour is not None and end_hour is not None:
            if is_room_busy(room["id"], day, start_hour, end_hour):
                continue
        available.append(room)
    return {"rooms": available}


@app.post("/bookings", status_code=status.HTTP_201_CREATED)
def create_booking(booking_req: BookingRequest):
    apply_delay()

    if booking_req.end_hour <= booking_req.start_hour:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="end_hour must be greater than start_hour",
        )

    # إعادة نفس الحجز إذا وصل نفس exam_id مسبقاً (حماية من الحجز المزدوج)
    if booking_req.exam_id in BOOKINGS_BY_EXAM:
        return BOOKINGS_BY_EXAM[booking_req.exam_id]

    room = next((r for r in ROOMS if r["id"] == booking_req.room_id), None)
    if not room:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Room '{booking_req.room_id}' not found",
        )

    if is_room_busy(booking_req.room_id, booking_req.day, booking_req.start_hour, booking_req.end_hour):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Room '{booking_req.room_id}' is not free during this time",
        )

    booking = {
        "exam_id": booking_req.exam_id,
        "course_code": booking_req.course_code,
        "room_id": room["id"],
        "room_name": room["name"],
        "capacity": room["capacity"],
        "day": booking_req.day,
        "start_hour": booking_req.start_hour,
        "end_hour": booking_req.end_hour,
    }
    BOOKINGS_BY_EXAM[booking_req.exam_id] = booking
    return booking


@app.get("/bookings")
def list_bookings():
    apply_delay()
    return {"bookings": list(BOOKINGS_BY_EXAM.values())}