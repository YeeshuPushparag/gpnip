"""Publish one batch of payment events from S3 to Kafka.

    python -m producers.publish --bucket gpnip-data-<account id> --batch 3
    python -m producers.publish --bucket ... --batch 3 --rate 500
    python -m producers.publish --bucket ... --batch 3 --dry-run
    python -m producers.publish --bucket ... --batch 3 --damage 8    test: break 8 events

Events are sent oldest first, each to the topic of its domain, keyed by
transaction_id. The command succeeds only if Kafka confirmed every event.

Publishing a batch twice puts its events in Kafka twice, with the same event_id.
That is allowed on purpose (replay); consumers deduplicate on event_id.
"""
import tempfile
import time
from collections import Counter

from confluent_kafka import Producer

from producers.batch import Batch, events_in_time_order, fetch_batch
from producers.connection import require_topics
from producers.damage import damage
from producers.options import ERRORS, build_parser, fail, kafka_settings, s3_client

DELIVERY = {
    "client.id": "gpnip-publish",
    # Confirmed only when every in-sync copy has it.
    "acks": "all",
    # A retry after a network error can neither duplicate nor reorder events.
    "enable.idempotence": True,
    "delivery.timeout.ms": 120_000,
    "compression.type": "lz4",
    "linger.ms": 20,
}
FLUSH_SECONDS = 150  # longer than delivery.timeout.ms, so every event gets an answer
PROGRESS_SECONDS = 10


def publish(batch: Batch, settings: dict, rate: float = 0, say=print, broken: int = 0) -> Counter:
    """Send the batch and wait for every confirmation. Returns events per topic.

    rate: events per second; 0 sends as fast as Kafka accepts them.
    broken: how many settlement events to damage on purpose (producers.damage).
    """
    producer = Producer({**settings, **DELIVERY})
    require_topics(producer, batch.counts)
    confirmed, failures = Counter(), []

    def on_delivery(error, message):
        if error is None:
            confirmed[message.topic()] += 1
        else:
            failures.append(f"{message.topic()}: {error.str()}")

    batch_header = ("batch", str(batch.number).encode())
    started = last_report = time.monotonic()
    sent = 0

    for event in damage(events_in_time_order(batch), batch, broken):
        if failures:
            break

        if rate:
            while (wait := started + sent / rate - time.monotonic()) > 0:
                producer.poll(min(wait, 0.5))

        # No Kafka timestamp is set: Kafka deletes by that time after 7 days, and
        # events of the past would be deleted at once. The event's own time is in
        # its value.
        message = {
            "topic": event.topic, "key": event.key, "value": event.value,
            "headers": [batch_header, ("event_type", event.event_type.encode())],
            "on_delivery": on_delivery,
        }

        while True:
            try:
                producer.produce(**message)
                break
            except BufferError:  # the local queue is full: let Kafka catch up
                producer.poll(0.5)

        producer.poll(0)
        sent += 1

        if time.monotonic() - last_report >= PROGRESS_SECONDS:
            last_report = time.monotonic()
            say(f"  {sent} of {batch.total} sent, {confirmed.total()} confirmed")

    unanswered = producer.flush(FLUSH_SECONDS)

    if failures or unanswered or confirmed != Counter(batch.counts):
        reason = failures[0] if failures else "no answer from Kafka"
        raise ValueError(
            f"only {confirmed.total()} of {batch.total} events were confirmed ({reason}). "
            "It is safe to publish the batch again: repeated events keep their event_id."
        )

    return confirmed


def show(counts: dict, say=print) -> None:
    for topic, count in sorted(counts.items()):
        say(f"  {topic:<24}{count:>10}")

    say(f"  {'total':<24}{sum(counts.values()):>10}")


def rate_value(text: str) -> float:
    value = float(text)

    if not 0 <= value < float("inf"):
        raise ValueError(text)

    return value


def main(argv=None) -> int:
    parser = build_parser("producers.publish", "Publish one batch from S3 to Kafka.")
    parser.add_argument("--rate", type=rate_value, default=50,
                        help="events per second (default 50; 0 = as fast as possible)")
    parser.add_argument("--dry-run", action="store_true",
                        help="read the batch and show the counts; do not connect to Kafka")
    parser.add_argument("--damage", type=int, choices=range(0, 1001), default=0, metavar="N",
                        help="test only: damage N settlement events (default 0)")
    args = parser.parse_args(argv)

    try:
        with tempfile.TemporaryDirectory() as folder:
            batch = fetch_batch(s3_client(args), args.bucket, args.batch, folder, args.prefix)

            if args.dry_run:
                print(f"Batch {args.batch} would publish:")
                show(batch.counts)
                return 0

            settings = kafka_settings(args)
            speed = f"{args.rate:g} events a second" if args.rate else "full speed"
            print(f"Publishing batch {args.batch}: {batch.total} events at {speed}", flush=True)
            started = time.monotonic()
            confirmed = publish(
                batch, settings, args.rate, lambda text: print(text, flush=True), args.damage)
    except ERRORS as error:
        return fail(error)

    print(f"Kafka confirmed every event in {time.monotonic() - started:.0f} s:")
    show(confirmed)

    if args.damage:
        print(f"{args.damage} of the settlement events were damaged on purpose.")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
