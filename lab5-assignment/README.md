# Lab Assignment 5 — Idempotency, Retries & Observability

## Architecture Overview
- **room_booking_service.py (FastAPI / Uvicorn):** Manages room inventory (R-101, R-201, R-301, AUD-1), overlap detection, capacity checks, transient failure simulation (FAILURE_RATE), and structured JSON logging (booking.log).
- **scheduler_service.py (FastAPI / Uvicorn):** Orchestrates exam scheduling against room_booking_service, validates payloads (validation.py), enforces Idempotency-Key replay and payload-mismatch conflict rejection (422), retries transient upstream errors, and supports DROP_FIRST_REPLY simulation (scheduler.log).
- **exams.py (CLI Client using httpx):** Supports rooms, show, schedule, and schedule-batch with Idempotency-Key generation, bounded retries, outcome reporting (new, replayed, rejected, unknown), latency percentiles (p50, p95), and client event logging (client.log).
- **run_lab5_experiment.py:** Automates end-to-end experiments covering partial batch execution (--stop-after 15), full batch replay, idempotency conflict detection, dropped-reply recovery (DROP_FIRST_REPLY=1), and latency/trace aggregation.

## Running the Services & CLI
```
C:\Users\awadallah\AppData\Local\Python\pythoncore-3.14-64\python.exe = "C:\Users\awadallah\AppData\Local\Python\pythoncore-3.14-64\python.exe"
& C:\Users\awadallah\AppData\Local\Python\pythoncore-3.14-64\python.exe -m uvicorn room_booking_service:app --host 127.0.0.1 --port 8001
& C:\Users\awadallah\AppData\Local\Python\pythoncore-3.14-64\python.exe -m uvicorn scheduler_service:app --host 127.0.0.1 --port 8000
& C:\Users\awadallah\AppData\Local\Python\pythoncore-3.14-64\python.exe .\exams.py rooms
& C:\Users\awadallah\AppData\Local\Python\pythoncore-3.14-64\python.exe .\exams.py schedule-batch --csv-file .\exams_batch.csv
& C:\Users\awadallah\AppData\Local\Python\pythoncore-3.14-64\python.exe .\run_lab5_experiment.py
```

## Key Reliability & Observability Findings
- **Idempotent Batch Recovery:** Re-running schedule-batch or retrying after a dropped first reply (DROP_FIRST_REPLY=1) replays the stored 201 response via Idempotency-Key without creating duplicate room bookings (duplicates=0).
- **Payload Mismatch Protection:** Reusing an existing Idempotency-Key with a modified payload is rejected (422) rather than silently overwriting or double-booking.
- **End-to-End Tracing:** Correlating request_id, idempotency_key, and exam_id across client.log, scheduler.log, and booking.log makes retries, dropped replies, and service latencies transparent.
