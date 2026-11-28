# Lab Assignment 3: The Exam Scheduler Service

## Overview
This project implements the **Exam Scheduler Service** (`port 8002`) which communicates with the **Room Booking Service** (`port 8001`) to schedule exams into the smallest available room with sufficient capacity.

### Key Behaviors
- **Room Selection & Capacity:** Queries available rooms for the requested `day`, `start_hour`, `end_hour`, and `num_students` (`min_capacity`), picks the smallest room whose `capacity >= num_students`, and creates the booking.
- **Status Codes (`POST /exams`):**
  - `201 Created`: Room is allocated and booked successfully; returns the booked room details.
  - `409 Conflict`: No free room is available with enough capacity for the exam.
  - `503 Service Unavailable`: `Room Booking Service` cannot be reached or fails after retries.
- **Configuration Endpoint (`GET /config`):** Exposes active environment settings (`room_booking_url`, `timeout`, `max_retries`).
- **Retry & Backoff:** Retries on `timeout`, connection errors, and `5xx` responses using exponential backoff (`0.5s`, `1.0s`, `2.0s`), while never retrying on `404` or `409`.
- **Idempotency (`exam_id`):** `Room Booking Service` stores bookings keyed by `exam_id` so retried requests do not create duplicate bookings.

---

## Running the Services

### 1. Install Dependencies
```powershell
cd "C:\Users\awadallah\Desktop\lab3-scheduler-work"
py -m pip install -r requirements.txt