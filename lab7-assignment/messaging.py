import json
import os
import pika

RABBITMQ_HOST = os.getenv("RABBITMQ_HOST", "127.0.0.1")
RABBITMQ_PORT = int(os.getenv("RABBITMQ_PORT", "5672"))
RABBITMQ_USER = os.getenv("RABBITMQ_USER", "guest")
RABBITMQ_PASS = os.getenv("RABBITMQ_PASS", "guest")

EVENTS_EXCHANGE = "exams.events"
DLX_EXCHANGE = "exams.dlx"
NOTIFICATIONS_QUEUE = "notifications"
DEAD_QUEUE = "notifications.dead"
ROUTING_KEY_ALL = "exam.#"


def get_connection() -> pika.BlockingConnection:
    credentials = pika.PlainCredentials(RABBITMQ_USER, RABBITMQ_PASS)
    params = pika.ConnectionParameters(
        host=RABBITMQ_HOST,
        port=RABBITMQ_PORT,
        credentials=credentials,
        heartbeat=60,
        blocked_connection_timeout=30,
    )
    return pika.BlockingConnection(params)


def declare_topology(channel) -> None:
    channel.exchange_declare(exchange=EVENTS_EXCHANGE, exchange_type="topic", durable=True)
    channel.exchange_declare(exchange=DLX_EXCHANGE, exchange_type="direct", durable=True)

    channel.queue_declare(queue=DEAD_QUEUE, durable=True)
    channel.queue_bind(queue=DEAD_QUEUE, exchange=DLX_EXCHANGE, routing_key=DEAD_QUEUE)

    channel.queue_declare(
        queue=NOTIFICATIONS_QUEUE,
        durable=True,
        arguments={
            "x-dead-letter-exchange": DLX_EXCHANGE,
            "x-dead-letter-routing-key": DEAD_QUEUE,
        },
    )
    channel.queue_bind(
        queue=NOTIFICATIONS_QUEUE,
        exchange=EVENTS_EXCHANGE,
        routing_key=ROUTING_KEY_ALL,
    )


def publish_event(routing_key: str, payload: dict) -> None:
    conn = get_connection()
    try:
        ch = conn.channel()
        ch.confirm_delivery()
        declare_topology(ch)

        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        props = pika.BasicProperties(
            content_type="application/json",
            delivery_mode=2,
        )
        ch.basic_publish(
            exchange=EVENTS_EXCHANGE,
            routing_key=routing_key,
            body=body,
            properties=props,
            mandatory=True,
        )
    finally:
        if conn.is_open:
            conn.close()
