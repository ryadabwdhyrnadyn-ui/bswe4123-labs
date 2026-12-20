import pika
from messaging import DEAD_QUEUE, declare_topology, get_connection


def main(limit: int = 10) -> None:
    conn = get_connection()
    try:
        ch = conn.channel()
        declare_topology(ch)
        pulled = 0
        while pulled < limit:
            method, props, body = ch.basic_get(queue=DEAD_QUEUE, auto_ack=False)
            if method is None:
                break
            print(f"[{pulled + 1}] headers={props.headers} body={body.decode('utf-8', errors='replace')}")
            ch.basic_nack(delivery_tag=method.delivery_tag, requeue=True)
            pulled += 1
        if pulled == 0:
            print("Dead queue is empty.")
    finally:
        if conn.is_open:
            conn.close()


if __name__ == "__main__":
    main()
