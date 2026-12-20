import csv
import json
import os
import urllib.error
import urllib.request
from messaging import publish_event

CSV_PATH = "exams_batch.csv"
SCHEDULER_URL = os.getenv("SCHEDULER_URL", "http://127.0.0.1:8000/schedule")
USE_HTTP = os.getenv("USE_HTTP", "0") == "1"


def main() -> None:
    sent = 0
    failed = 0
    with open(CSV_PATH, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        for idx, raw_row in enumerate(reader, start=1):
            row = {
                (k or "").strip().lstrip("\ufeff"): (v or "").strip()
                for k, v in raw_row.items()
            }
            payload = {
                "event_type": "exam.scheduled",
                "exam_id": row["exam_id"],
                "course_code": row["course_code"],
                "day": row["day"],
                "start_hour": int(row["start_hour"]),
                "end_hour": int(row["end_hour"]),
                "students": int(row["students"]),
            }
            if idx == 29:
                payload["force_fail"] = "temp"
            elif idx == 30:
                payload["force_fail"] = "permanent"

            try:
                if USE_HTTP:
                    req = urllib.request.Request(
                        SCHEDULER_URL,
                        data=json.dumps(payload).encode("utf-8"),
                        headers={
                            "Content-Type": "application/json",
                            "Idempotency-Key": f"lab6-{payload['exam_id']}",
                        },
                        method="POST",
                    )
                    with urllib.request.urlopen(req, timeout=10) as resp:
                        if resp.status not in (200, 201):
                            raise RuntimeError(f"HTTP {resp.status}")
                else:
                    rk = f"exam.scheduled.{payload['course_code'].lower()}"
                    publish_event(rk, payload)
                sent += 1
            except (urllib.error.URLError, RuntimeError, Exception) as exc:
                failed += 1
                print(f"[ERR] row={idx} exam_id={payload.get('exam_id')}: {exc}")

    print(f"Batch complete: published={sent}, failed={failed}")


if __name__ == "__main__":
    main()
