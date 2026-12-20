from messaging import DEAD_QUEUE, NOTIFICATIONS_QUEUE, declare_topology, get_connection


def main() -> None:
    conn = get_connection()
    try:
        ch = conn.channel()
        declare_topology(ch)
        for q in (NOTIFICATIONS_QUEUE, DEAD_QUEUE):
            res = ch.queue_declare(queue=q, passive=True)
            print(f"{q}: messages={res.method.message_count}, consumers={res.method.consumer_count}")
    finally:
        if conn.is_open:
            conn.close()


if __name__ == "__main__":
    main()
