# Lab Assignment 4: Observability, Centralized Validation & Resilient Communication

This lab extends the Exam Scheduler and Room Booking microservices in `bswe4123-labs` with distributed request tracing (`X-Request-ID`), unified JSON logging, centralized payload validation (`422`), transient failure simulation (`FAILURE_RATE=0.3`), and resilient retry handling.

## Key Components

* **`observability.py`:** Reads or generates `X-Request-ID`, propagates it in response headers and error payloads, writes structured JSON logs to `scheduler.log` and `booking.log`, logs retry attempts (`attempt` and `reason`), and standardizes error responses (`request_id`, `error_code`, `message`, `details`).
* **`validation.py`:** Centralizes validation across both services and aggregates all errors into a single `422` response (`exam_id` and `course_code` regex patterns, `YYYY-MM-DD` date not in the past, `end_hour > start_hour` within valid day hours, and `students` as an integer between `1` and `500`).
* **`room_booking_service.py`:** Applies observability middleware and centralized `422` validation, simulates transient failures using `FAILURE_RATE` (default `0.3`), handles room capacity/slot conflicts (`409`), and creates bookings (`201`).
* **`scheduler_service.py`:** Validates requests upfront (`422`), forwards `X-Request-ID` to `room_booking_service`, retries transient failures (`500`, `502`, `503`, `ConnectError`, `TimeoutException`), avoids retrying non-retryable client/conflict errors (`422`, `409`), and maps outcomes cleanly (`201`, `409`, `422`, `502`, `503`, `504`).
* **`run_experiment.py`:** Starts both services (`FAILURE_RATE=0.3`), sends `50` `POST /exams` requests, computes `p50` and `p95` latencies, counts `201` responses achieved after retries, and prints a full cross-service request trail.

## Experiment Results (50 Requests, `FAILURE_RATE=0.3`)

* **Total Requests:** `50`
* **Successful Bookings (`201`):** `40`
* **Successful Bookings (`201`) After Retry:** `7`
* **Latency `p50`:** `254.49 ms`
* **Latency `p95`:** `426.09 ms`
* **Sample Retried Request ID (`201`):** `52053a20-8000-4dbc-a3c2-d009dfdf3fa6`

## Status Code Matrix

| Scenario | Expected Status from `scheduler_service` | Retry Triggered? |
|---|---|---|
| Valid exam payload and available room slot | `201 Created` | Only if an earlier attempt hit a transient error (`500`/`502`/`503`/`ConnectError`/`TimeoutException`) |
| Invalid input payload (bad pattern, past date, `end_hour <= start_hour`, or `students` outside `1..500`) | `422 Unprocessable Entity` (unified format) | No |
| Room capacity insufficient or time slot conflict | `409 Conflict` (unified format) | No |
| Booking service returns `500`/`502`/`503` and retries are exhausted | `502 Bad Gateway` (unified format) | Yes (up to `MAX_RETRIES`) |
| Booking service unreachable (`ConnectError`) | `503 Service Unavailable` (unified format) | Yes (up to `MAX_RETRIES`) |
| Booking service request times out (`TimeoutException`) | `504 Gateway Timeout` (unified format) | Yes (up to `MAX_RETRIES`) |
