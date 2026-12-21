import csv
import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path
from messaging import DEAD_QUEUE, declare_topology, get_connection, publish_event

CSV_PATH = Path("exams_batch.csv")
PYTHON = sys.executable


def spawn_worker(worker_id: str, fail_rate: str = "0.30"):
    env = os.environ.copy()
    env["WORKER_ID"] = worker_id
    env["FAIL_RATE"] = fail_rate
    return subprocess.Popen([PYTHON, "notifier_worker.py"], env=env)


def main() -> None:
    timetable_proc = subprocess.Popen([PYTHON, "timetable_service.py"])
    w1 = spawn_worker("notifier-1", "0.30")
    w2 = spawn_worker("notifier-2", "0.30")
    time.sleep(2)

    rows = []
    with CSV_PATH.open("r", encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            rows.append({(k or "").strip(): (v or "").strip() for k, v in r.items()})

    half = len(rows) // 2
    published = 0
    for idx, row in enumerate(rows, start=1):
        if idx == half + 1 and w2.poll() is None:
            print(f"[SIM] Stopping notifier-2 mid-batch at exam {idx}/{len(rows)}...")
            w2.terminate()
            w2.wait(timeout=10)

        payload = {
            "event_type": "exam.scheduled",
            "message_id": str(uuid.uuid4()),
            "exam_id": row["exam_id"],
            "course_code": row["course_code"],
            "day": row["day"],
            "start_hour": int(row["start_hour"]),
            "end_hour": int(row["end_hour"]),
            "students": int(row["students"]),
        }
        publish_event(f"exam.scheduled.{payload['course_code'].lower()}", payload)
        published += 1
        time.sleep(0.05)

    print(f"[SIM] Published {published} events. Waiting for queues to drain...")
    time.sleep(10)

    for p in (w1, w2, timetable_proc):
        if p.poll() is None:
            p.terminate()
            p.wait(timeout=10)

    # Verify timetable uniqueness
    board = json.loads(Path("timetable_by_day.json").read_text(encoding="utf-8")) if Path("timetable_by_day.json").exists() else {}
    all_ids = [item["exam_id"] for items in board.values() for item in items]
    unique_ids = set(all_ids)

    # Metrics summary
    metrics = {}
    for wid in ("notifier-1", "notifier-2"):
        mp = Path(f"metrics_{wid}.json")
        if mp.exists():
            metrics[wid] = json.loads(mp.read_text(encoding="utf-8"))

    conn = get_connection()
    ch = conn.channel()
    declare_topology(ch)
    q_dead = ch.queue_declare(queue=DEAD_QUEUE, passive=True)
    dead_count = q_dead.method.message_count
    conn.close()

    print("=== STEP 4 SUMMARY ===")
    print(f"published={published}, timetable_total={len(all_ids)}, unique_exams={len(unique_ids)}, dead_count={dead_count}")
    print("workers=", json.dumps(metrics, indent=2))


if __name__ == "__main__":
    main()
