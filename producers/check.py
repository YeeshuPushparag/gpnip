"""Check that every event of a batch is in Kafka.

    python -m producers.check --bucket gpnip-data-<account id> --batch 3

Reads the topics from the beginning and compares them, event by event, with the
batch in S3. It changes nothing: no consumer position is saved. The command fails if
an event is missing or changed. Repeated events are reported but are not a failure
(the batch was published more than once).
"""
import hashlib
import tempfile
from collections import Counter
from dataclasses import dataclass

from confluent_kafka import Consumer, KafkaException, TopicPartition

from producers.batch import Batch, events_in_time_order, fetch_batch
from producers.connection import require_topics
from producers.options import ERRORS, build_parser, fail, kafka_settings, s3_client

READING = {
    "client.id": "gpnip-check",
    "group.id": "gpnip-check",
    "enable.auto.commit": False,
}
IDLE_SECONDS = 60


@dataclass(frozen=True)
class Result:
    topic: str
    expected: int
    found: int      # different events of this batch
    repeated: int   # extra copies of them
    missing: int
    changed: int    # in Kafka with different content, or not in the batch at all

    @property
    def ok(self) -> bool:
        return not self.missing and not self.changed


def _digest(value: bytes) -> bytes:
    return hashlib.blake2b(value, digest_size=16).digest()


def read_batch(settings: dict, number: int, topics, idle_seconds: float = IDLE_SECONDS):
    """Yield (topic, value) for every message of one batch now in the topics."""
    consumer = Consumer({**settings, **READING})

    try:
        partitions = require_topics(consumer, topics)
        ends, start = {}, []

        for topic in topics:
            for partition in partitions[topic]:
                low, high = consumer.get_watermark_offsets(
                    TopicPartition(topic, partition), timeout=30)

                if high > low:
                    ends[topic, partition] = high
                    start.append(TopicPartition(topic, partition, low))

        if start:
            consumer.assign(start)

        wanted = str(number).encode()

        while ends:
            message = consumer.poll(idle_seconds)

            if message is None:
                raise ValueError(f"Kafka sent nothing for {idle_seconds:g} seconds.")

            if message.error():
                raise KafkaException(message.error())

            place = message.topic(), message.partition()

            # Messages that arrive while this runs are left out.
            if place not in ends:
                continue

            if dict(message.headers() or []).get("batch") == wanted:
                yield message.topic(), message.value()

            if message.offset() >= ends[place] - 1:
                del ends[place]
    finally:
        consumer.close()


def check(batch: Batch, settings: dict, idle_seconds: float = IDLE_SECONDS) -> list[Result]:
    expected = {topic: Counter() for topic in batch.counts}

    for event in events_in_time_order(batch):
        expected[event.topic][_digest(event.value)] += 1

    found = {topic: Counter() for topic in batch.counts}

    for topic, value in read_batch(settings, batch.number, sorted(batch.counts), idle_seconds):
        found[topic][_digest(value)] += 1

    return [
        Result(
            topic=topic,
            expected=len(expected[topic]),
            found=len(found[topic].keys() & expected[topic].keys()),
            repeated=sum(n - 1 for d, n in found[topic].items() if d in expected[topic]),
            missing=len(expected[topic].keys() - found[topic].keys()),
            changed=len(found[topic].keys() - expected[topic].keys()),
        )
        for topic in sorted(batch.counts)
    ]


def main(argv=None) -> int:
    args = build_parser(
        "producers.check", "Compare one batch in Kafka with the batch in S3.").parse_args(argv)

    try:
        with tempfile.TemporaryDirectory() as folder:
            batch = fetch_batch(s3_client(args), args.bucket, args.batch, folder, args.prefix)
            results = check(batch, kafka_settings(args))
    except ERRORS as error:
        return fail(error)

    columns = ("expected", "found", "repeated", "missing", "changed")
    print(f"{'topic':<24}" + "".join(f"{c:>10}" for c in columns))

    for result in results:
        print(f"{result.topic:<24}" + "".join(f"{getattr(result, c):>10}" for c in columns))

    if not all(result.ok for result in results):
        return fail(f"batch {args.batch} is not complete in Kafka.")

    print(f"Batch {args.batch} is complete in Kafka: {batch.total} events.")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
