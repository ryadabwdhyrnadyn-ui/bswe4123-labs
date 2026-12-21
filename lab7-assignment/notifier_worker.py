import json
import os
import random
import threading
import time
from pathlib import Path
from pika import BasicProperties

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

WORKER_ID = os.getenv("WORKER_ID", "notifier-1")

FAIL_RATE = float(os.getenv("FAIL_RATE", "0.30"))
MAX_RETRIES = int(os.getenv("MAX_RETRIES", "3"))
OUTBOX_FILE = Path(os.getenv("OUTBOX_FILE", "outbox_emails.txt"))
SEEN_FILE = Path(os.getenv("NOTIFIER_SEEN_FILE", "notifier_seen_ids.json"))
METRICS_FILE = Path(os.getenv("METRICS_FILE", f"metrics_{WORKER_ID}.json"))
LOCK = threading.Lock()


def load_seen() -> set:
    if not SEEN_FILE.exists():
        return set()
    try:
        return set(json.loads(SEEN_FILE.read_text(encoding="utf-8")))
    except Exception:
        return set()


def save_metrics(metrics: dict) -> None:
    tmp = METRICS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    os.replace(tmp, METRICS_FILE)


def append_outbox_idempotent(event: dict) -> bool:
    msg_id = str(event.get("message_id") or event.get("exam_id") or "").strip()
    if not msg_id:
        raise ValueError("Malformed event: missing message_id")
    with LOCK:
        seen = load_seen()
        if msg_id in seen:
            return False
        line = (
            f"worker={WORKER_ID} message_id={msg_id} exam_id={event.get('exam_id')} "
            f"course={event.get('course_code')} day={event.get('day')} "
            f"time={event.get('start_hour')}-{event.get('end_hour')}\n"
        )
        with OUTBOX_FILE.open("a", encoding="utf-8") as f:
            f.write(line)
        seen.add(msg_id)
        SEEN_FILE.write_text(json.dumps(sorted(seen), indent=2), encoding="utf-8")
        return True


def main() -> None:
    rng = random.Random(f"{WORKER_ID}-{os.getpid()}")
    metrics = {"worker_id": WORKER_ID, "sent": 0, "duplicates": 0, "retries": 0, "dlq": 0}
    save_metrics(metrics)

    conn = get_connection()
    ch = conn.channel()
    declare_topology(ch)
    ch.basic_qos(prefetch_count=1)

    def callback(ch_ref, method, props, body):
        headers = dict(props.headers or {})
        attempt = int(headers.get("x-retry-count", 0))
        try:
            event = json.loads(body.decode("utf-8"))
            if not isinstance(event, dict) or not event.get("exam_id"):
                raise ValueError("Malformed payload")

            if event.get("force_fail") == "permanent":
                metrics["dlq"] += 1
                save_metrics(metrics)
                print(f"[{WORKER_ID}][DLQ-PERMANENT] exam_id={event.get('exam_id')}")
                ch_ref.basic_nack(delivery_tag=method.delivery_tag, requeue=False)
                return

            should_fail = event.get("force_fail") == "temp" or (rng.random() < FAIL_RATE)
            if should_fail:
                attempt += 1
                metrics["retries"] += 1
                if attempt >= MAX_RETRIES:
                    metrics["dlq"] += 1
                    save_metrics(metrics)
                    print(f"[{WORKER_ID}][DLQ-EXHAUSTED] exam_id={event.get('exam_id')} attempts={attempt}")
                    ch_ref.basic_nack(delivery_tag=method.delivery_tag, requeue=False)
                    return

                delay = 0.4 * (2 ** (attempt - 1))
                save_metrics(metrics)
                print(f"[{WORKER_ID}][RETRY] exam_id={event.get('exam_id')} attempt={attempt}/{MAX_RETRIES} sleep={delay}s")
                time.sleep(delay)
                new_headers = dict(headers)
                new_headers["x-retry-count"] = attempt
                ch_ref.basic_publish(
                    exchange="",
                    routing_key=QUEUE,
                    body=body,
                    properties=BasicProperties(delivery_mode=2, headers=new_headers),
                )
                ch_ref.basic_ack(delivery_tag=method.delivery_tag)
                return

            wrote = append_outbox_idempotent(event)
            if wrote:
                metrics["sent"] += 1
                print(f"[{WORKER_ID}][SENT] exam_id={event.get('exam_id')} msg_id={event.get('message_id')}")
            else:
                metrics["duplicates"] += 1
                print(f"[{WORKER_ID}][DUP_SKIP] exam_id={event.get('exam_id')} msg_id={event.get('message_id')}")
            save_metrics(metrics)
            ch_ref.basic_ack(delivery_tag=method.delivery_tag)
        except ValueError as exc:
            metrics["dlq"] += 1
            save_metrics(metrics)
            print(f"[{WORKER_ID}][DLQ-MALFORMED] {exc}")
            ch_ref.basic_nack(delivery_tag=method.delivery_tag, requeue=False)

    print(f"[{WORKER_ID}] Consuming {QUEUE} (fail_rate={FAIL_RATE})...")
    ch.basic_consume(queue=QUEUE, on_message_callback=callback, auto_ack=False)
    try:
        ch.start_consuming()
    except KeyboardInterrupt:
        ch.stop_consuming()
    finally:
        save_metrics(metrics)
        conn.close()


if __name__ == "__main__":
    main()
