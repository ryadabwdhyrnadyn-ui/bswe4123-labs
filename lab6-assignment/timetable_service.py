import json
import os
import threading
import time
from pathlib import Path

from messaging import (
    DEAD_QUEUE,
    DLX_EXCHANGE,
    EVENTS_EXCHANGE,
    NOTIFICATIONS_QUEUE,
    declare_topology,
    get_connection,
)
EXCHANGE = EVENTS_EXCHANGE
QUEUE = NOTIFICATIONS_QUEUE

TIMETABLE_QUEUE = os.getenv("TIMETABLE_QUEUE", "timetable.events")

TIMETABLE_FILE = Path(os.getenv("TIMETABLE_FILE", "timetable_by_day.json"))
SEEN_FILE = Path(os.getenv("TIMETABLE_SEEN_FILE", "timetable_seen_ids.json"))
MAX_RETRIES = int(os.getenv("MAX_RETRIES", "3"))
FILE_LOCK = threading.Lock()


def load_json(path: Path, default):
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def save_json_atomic(path: Path, data) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def record_exam(event: dict) -> bool:
    msg_id = str(event.get("message_id") or event.get("exam_id") or "").strip()
    exam_id = str(event.get("exam_id") or "").strip()
    day = str(event.get("day") or "undated").strip()
    if not msg_id or not exam_id:
        raise ValueError("Malformed event: missing message_id or exam_id")

    with FILE_LOCK:
        seen = set(load_json(SEEN_FILE, []))
        if msg_id in seen:
            return False

        board = load_json(TIMETABLE_FILE, {})
        day_list = board.setdefault(day, [])
        if not any(item.get("exam_id") == exam_id for item in day_list):
            day_list.append({
                "exam_id": exam_id,
                "course_code": event.get("course_code"),
                "start_hour": event.get("start_hour"),
                "end_hour": event.get("end_hour"),
                "students": event.get("students"),
                "room": event.get("room"),
                "message_id": msg_id,
            })

        seen.add(msg_id)
        save_json_atomic(TIMETABLE_FILE, board)
        save_json_atomic(SEEN_FILE, sorted(seen))
        return True


def main() -> None:
    conn = get_connection()
    ch = conn.channel()
    declare_topology(ch)
    ch.queue_declare(
        queue=TIMETABLE_QUEUE,
        durable=True,
        arguments={"x-dead-letter-exchange": "exams.dlx"},
    )
    ch.queue_bind(queue=TIMETABLE_QUEUE, exchange=EXCHANGE, routing_key="exam.#")
    ch.basic_qos(prefetch_count=1)

    def callback(ch_ref, method, props, body):
        headers = dict(props.headers or {})
        attempt = int(headers.get("x-retry-count", 0))
        try:
            event = json.loads(body.decode("utf-8"))
            if not isinstance(event, dict) or not event.get("exam_id"):
                raise ValueError("Malformed exam event")

            inserted = record_exam(event)
            status = "ADDED" if inserted else "DUPLICATE_SKIPPED"
            print(f"[TIMETABLE] {status} exam_id={event.get('exam_id')} msg_id={event.get('message_id')}")
            ch_ref.basic_ack(delivery_tag=method.delivery_tag)
        except ValueError as exc:
            print(f"[TIMETABLE][DLQ-MALFORMED] {exc}")
            ch_ref.basic_nack(delivery_tag=method.delivery_tag, requeue=False)
        except Exception as exc:
            attempt += 1
            if attempt >= MAX_RETRIES:
                print(f"[TIMETABLE][DLQ-EXHAUSTED] attempt={attempt} err={exc}")
                ch_ref.basic_nack(delivery_tag=method.delivery_tag, requeue=False)
            else:
                delay = 0.5 * (2 ** (attempt - 1))
                print(f"[TIMETABLE][RETRY] attempt={attempt}/{MAX_RETRIES} sleep={delay}s err={exc}")
                time.sleep(delay)
                new_headers = dict(headers)
                new_headers["x-retry-count"] = attempt
                ch_ref.basic_publish(
                    exchange="",
                    routing_key=TIMETABLE_QUEUE,
                    body=body,
                    properties=ch_ref._impl.spec.BasicProperties(
                        delivery_mode=2,
                        headers=new_headers,
                    ) if hasattr(ch_ref, "_impl") else None,
                )
                ch_ref.basic_ack(delivery_tag=method.delivery_tag)

    print(f"[TIMETABLE] Listening on {TIMETABLE_QUEUE}...")
    ch.basic_consume(queue=TIMETABLE_QUEUE, on_message_callback=callback, auto_ack=False)
    try:
        ch.start_consuming()
    except KeyboardInterrupt:
        ch.stop_consuming()
    finally:
        conn.close()


if __name__ == "__main__":
    main()
