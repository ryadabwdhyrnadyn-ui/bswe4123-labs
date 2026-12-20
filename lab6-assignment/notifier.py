import json
import time
import pika
from messaging import NOTIFICATIONS_QUEUE, declare_topology, get_connection

MAX_RETRIES = 3


class TemporaryError(Exception):
    pass


def handle_event(event: dict) -> None:
    if event.get("force_fail") == "permanent":
        raise ValueError("Permanent event failure")
    if event.get("force_fail") == "temp":
        raise TemporaryError("Temporary notification provider failure")

    exam_id = event.get("exam_id", "unknown")
    event_type = event.get("event_type", "exam.scheduled")
    print(f"[NOTIFIER] {event_type} -> exam_id={exam_id} room={event.get('room')}")


def on_message(ch, method, properties, body: bytes) -> None:
    headers = dict(properties.headers or {}) if properties and properties.headers else {}
    retry_count = int(headers.get("x-retry-count", 0))

    try:
        event = json.loads(body.decode("utf-8"))
        if not isinstance(event, dict):
            raise ValueError("Payload must be a JSON object")
        handle_event(event)
        ch.basic_ack(delivery_tag=method.delivery_tag)
    except TemporaryError as exc:
        if retry_count < MAX_RETRIES:
            next_retry = retry_count + 1
            delay = min(2 ** retry_count, 8)
            print(f"[RETRY {next_retry}/{MAX_RETRIES}] in {delay}s: {exc}")
            time.sleep(delay)
            next_headers = dict(headers)
            next_headers["x-retry-count"] = next_retry
            new_props = pika.BasicProperties(
                content_type="application/json",
                delivery_mode=2,
                headers=next_headers,
            )
            ch.basic_publish(
                exchange="",
                routing_key=NOTIFICATIONS_QUEUE,
                body=body,
                properties=new_props,
            )
            ch.basic_ack(delivery_tag=method.delivery_tag)
        else:
            print("[DLQ] Max retries exceeded -> sending to dead queue")
            ch.basic_nack(delivery_tag=method.delivery_tag, requeue=False)
    except Exception as exc:
        print(f"[DLQ] Malformed/permanent failure -> {exc}")
        ch.basic_nack(delivery_tag=method.delivery_tag, requeue=False)


def main() -> None:
    conn = get_connection()
    ch = conn.channel()
    declare_topology(ch)
    ch.basic_qos(prefetch_count=1)
    ch.basic_consume(queue=NOTIFICATIONS_QUEUE, on_message_callback=on_message, auto_ack=False)
    print(f"[*] Waiting for messages on '{NOTIFICATIONS_QUEUE}'. Press CTRL+C to exit.")
    try:
        ch.start_consuming()
    except KeyboardInterrupt:
        ch.stop_consuming()
    finally:
        if conn.is_open:
            conn.close()


if __name__ == "__main__":
    main()
