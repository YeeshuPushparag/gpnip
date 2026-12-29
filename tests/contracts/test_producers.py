"""The Kafka producer and the check, against librdkafka's built-in mock cluster.

The real client sends real messages to two in-process mock brokers; nothing has to
be installed or running. S3 is a stand-in too (moto).
"""
import json
from collections import Counter, defaultdict

import boto3
import pytest
from confluent_kafka import Consumer, Producer, TopicPartition
from moto import mock_aws

from producers import check as check_module
from producers import publish as publish_module
from producers.batch import events_in_time_order, fetch_batch
from producers.check import check
from producers.connection import find_brokers, iam_settings
from producers.damage import TOPIC, damage
from producers.publish import DELIVERY, FLUSH_SECONDS, publish
from simulation.driver.domains import EVENT_DOMAINS, topic_of
from simulation.run import main as generate
from simulation.upload.s3 import plan_upload, upload_items

BUCKET = "gpnip-data-test"


@pytest.fixture(scope="module")
def dataset(tmp_path_factory):
    out = tmp_path_factory.mktemp("dataset")
    generate(["--transactions", "400", "--batches", "2", "--out", str(out)])

    return out


@pytest.fixture
def s3(dataset, monkeypatch):
    for name in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"):
        monkeypatch.setenv(name, "test")

    with mock_aws():
        client = boto3.client("s3", region_name="ap-south-1")
        client.create_bucket(Bucket=BUCKET,
                             CreateBucketConfiguration={"LocationConstraint": "ap-south-1"})
        upload_items(client, BUCKET, plan_upload(dataset))
        yield client


@pytest.fixture
def batch(s3, tmp_path):
    return fetch_batch(s3, BUCKET, 1, tmp_path)


@pytest.fixture
def kafka():
    """Client settings for a fresh mock cluster that has the six topics."""
    cluster = Producer({"bootstrap.servers": "mock", "test.mock.num.brokers": 2})

    for domain in EVENT_DOMAINS:
        cluster.list_topics(topic_of(domain), timeout=10)

    brokers = cluster.list_topics(timeout=10).brokers.values()

    yield {"bootstrap.servers": ",".join(f"{b.host}:{b.port}" for b in brokers)}


def read_all(settings) -> list:
    consumer = Consumer({**settings, "group.id": "test", "enable.auto.commit": False})
    messages, start, total = [], [], 0

    for name, topic in consumer.list_topics(timeout=10).topics.items():
        for partition in topic.partitions:
            low, high = consumer.get_watermark_offsets(TopicPartition(name, partition), timeout=10)
            total += high - low
            start.append(TopicPartition(name, partition, low))

    consumer.assign(start)

    while len(messages) < total:
        message = consumer.poll(10)
        assert message is not None and message.error() is None
        messages.append(message)

    consumer.close()

    return messages


def lines(dataset, folder: str, number: int) -> list[bytes]:
    path = dataset / folder / f"batch-{number:03d}.jsonl"

    return path.read_bytes().splitlines() if path.exists() else []


# ---- reading the batch ----

def test_events_come_out_oldest_first_and_complete(batch, dataset):
    events = list(events_in_time_order(batch))
    expected = [line for d in EVENT_DOMAINS for line in lines(dataset, f"historical/{d}", 1)]

    assert Counter(e.value for e in events) == Counter(expected)
    assert len(events) == batch.total
    assert all(a.timestamp <= b.timestamp for a, b in zip(events, events[1:]))


def test_labels_and_purchase_records_are_never_downloaded(s3, tmp_path, monkeypatch):
    asked = []
    original = s3.download_file
    monkeypatch.setattr(s3, "download_file",
                        lambda bucket, key, path: (asked.append(key), original(bucket, key, path)))
    fetch_batch(s3, BUCKET, 1, tmp_path)

    assert asked and all(key.startswith("historical/") for key in asked)
    assert not any("labels" in key or "historical/transactions/" in key for key in asked)


def test_a_batch_that_is_not_in_s3_is_a_clear_error(s3, tmp_path):
    with pytest.raises(ValueError, match="Batch 9 is not in s3"):
        fetch_batch(s3, BUCKET, 9, tmp_path)


def test_a_file_that_was_changed_is_refused(s3, tmp_path):
    s3.put_object(Bucket=BUCKET, Key="historical/clearing/batch-001.jsonl", Body=b"{}\n")

    with pytest.raises(ValueError, match="does not match the checksum"):
        fetch_batch(s3, BUCKET, 1, tmp_path)


# ---- publishing ----

def test_every_event_arrives_unchanged_in_the_topic_of_its_domain(batch, dataset, kafka):
    confirmed = publish(batch, kafka)
    messages = read_all(kafka)

    assert confirmed == Counter(batch.counts)

    for domain in EVENT_DOMAINS:
        got = Counter(m.value() for m in messages if m.topic() == topic_of(domain))
        assert got == Counter(lines(dataset, f"historical/{domain}", 1))


def test_messages_are_keyed_by_transaction_and_stay_in_order(batch, kafka):
    publish(batch, kafka)
    history = defaultdict(list)
    partitions = defaultdict(set)

    for message in read_all(kafka):
        event = json.loads(message.value())
        assert message.key().decode() == event["transaction_id"]
        assert dict(message.headers()) == {"batch": b"1", "event_type": event["event_type"].encode()}

        place = message.topic(), event["transaction_id"]
        partitions[place].add(message.partition())
        history[place].append((message.offset(), event["event_sequence"]))

    assert all(len(used) == 1 for used in partitions.values())
    assert any(len(steps) > 1 for steps in history.values())

    for steps in history.values():
        sequence = [s for _, s in sorted(steps)]
        assert sequence == sorted(sequence)


def test_the_kafka_timestamp_is_not_the_event_time(batch, kafka):
    # Retention deletes by this timestamp, so an old one would lose the event.
    publish(batch, kafka)
    message = read_all(kafka)[0]
    event = json.loads(message.value())
    published = message.timestamp()[1] / 1000

    from datetime import datetime
    assert abs(datetime.now().timestamp() - published) < 600
    assert datetime.fromisoformat(event["event_timestamp"]).timestamp() != published


def test_no_label_field_reaches_kafka(batch, kafka):
    publish(batch, kafka)
    text = b"".join(m.value() for m in read_all(kafka))

    for field in (b"is_fraud", b"fraud_scenario", b"fraud_case_id"):
        assert field not in text


def test_the_rate_limits_the_speed(batch, kafka, monkeypatch):
    clock = [0.0]

    class Slow(Producer):
        def poll(self, timeout=0):
            clock[0] += timeout
            return super().poll(0)

    monkeypatch.setattr(publish_module, "Producer", Slow)
    monkeypatch.setattr(publish_module.time, "monotonic", lambda: clock[0])
    clock_before = clock[0]
    publish(batch, kafka, rate=100)

    # the last event is due after (total - 1) / rate seconds; login polls for 1
    assert clock[0] - clock_before == pytest.approx((batch.total - 1) / 100 + 1, abs=0.1)


def test_damaged_events_are_settlements_and_the_rest_arrives_unchanged(batch, dataset, kafka):
    publish(batch, kafka, rate=0, broken=8)
    messages = read_all(kafka)
    original = {domain: Counter(lines(dataset, f"historical/{domain}", 1)) for domain in EVENT_DOMAINS}

    assert len(messages) == batch.total
    for domain in EVENT_DOMAINS:
        found = [m for m in messages if m.topic() == topic_of(domain)]
        other = Counter(m.value() for m in found) - original[domain]
        wrong_key = [m for m in found if m.key().startswith(b"wrong-")]
        assert (other.total(), len(wrong_key)) == ((6, 2) if topic_of(domain) == TOPIC else (0, 0)), domain


def test_the_same_batch_gets_the_same_damage(batch):
    first, second = (list(damage(events_in_time_order(batch), batch, 5)) for _ in range(2))
    assert first == second != list(events_in_time_order(batch))
    assert list(damage(events_in_time_order(batch), batch, 0)) == list(events_in_time_order(batch))


def test_more_damage_than_settlements_is_refused(batch):
    with pytest.raises(ValueError, match="settlements to damage"):
        list(damage(events_in_time_order(batch), batch, 100_000))


def test_a_missing_topic_stops_before_anything_is_sent(batch):
    empty = Producer({"bootstrap.servers": "mock", "test.mock.num.brokers": 1})
    (broker,) = empty.list_topics(timeout=10).brokers.values()

    with pytest.raises(ValueError, match="Kafka has no topic payment.authorizations"):
        publish(batch, {"bootstrap.servers": f"{broker.host}:{broker.port}"})


def test_an_event_kafka_does_not_confirm_fails_the_command(batch, kafka, monkeypatch):
    class Refusing(Producer):
        refused = False

        def produce(self, *args, on_delivery, **kwargs):
            if not Refusing.refused:
                Refusing.refused = True

                class Error:
                    def str(self):
                        return "message refused"

                class Message:
                    def topic(self):
                        return kwargs["topic"]

                on_delivery(Error(), Message())
                return

            super().produce(*args, on_delivery=on_delivery, **kwargs)

    monkeypatch.setattr(publish_module, "Producer", Refusing)

    with pytest.raises(ValueError, match="message refused"):
        publish(batch, kafka)


def test_the_delivery_settings_are_the_safe_ones():
    assert DELIVERY["acks"] == "all"
    assert DELIVERY["enable.idempotence"] is True
    assert FLUSH_SECONDS * 1000 > DELIVERY["delivery.timeout.ms"]


# ---- the check ----

def test_check_accepts_a_complete_batch_and_ignores_other_batches(s3, tmp_path, batch, kafka):
    other = tmp_path / "other"
    other.mkdir()
    publish(fetch_batch(s3, BUCKET, 2, other), kafka)
    publish(batch, kafka)
    results = check(batch, kafka, idle_seconds=10)

    assert {r.topic: r.found for r in results} == batch.counts
    assert all(r.ok and r.repeated == 0 for r in results)


def test_check_reports_a_batch_published_twice_but_accepts_it(batch, kafka):
    publish(batch, kafka)
    publish(batch, kafka)
    results = check(batch, kafka, idle_seconds=10)

    assert all(r.ok and r.repeated == r.expected for r in results)


def test_check_finds_missing_and_changed_events(batch, kafka):
    producer = Producer(kafka)
    first, second, *rest = events_in_time_order(batch)

    for event, value in [(second, second.value + b" "), *((e, e.value) for e in rest)]:
        producer.produce(event.topic, value, event.key, headers=[("batch", b"1")])

    producer.flush(30)
    results = check(batch, kafka, idle_seconds=10)

    assert sum(r.missing for r in results) == 2  # never sent, and sent changed
    assert sum(r.changed for r in results) == 1
    assert not all(r.ok for r in results)


def test_check_of_empty_topics_says_everything_is_missing(batch, kafka):
    assert all(r.missing == r.expected for r in check(batch, kafka, idle_seconds=10))


# ---- finding the cluster and logging in ----

class FakeMsk:
    def __init__(self, *clusters):
        self.clusters = clusters

    def get_paginator(self, name):
        assert name == "list_clusters_v2"
        return self

    def paginate(self, ClusterNameFilter):
        found = [c for c in self.clusters if c["ClusterName"].startswith(ClusterNameFilter)]
        return [{"ClusterInfoList": found}]

    def get_bootstrap_brokers(self, ClusterArn):
        return {"BootstrapBrokerStringSaslIam": f"{ClusterArn}:9098"}


def cluster(name, state="ACTIVE"):
    return {"ClusterName": name, "ClusterArn": f"arn-{name}", "State": state}


def test_brokers_are_found_by_the_exact_cluster_name():
    msk = FakeMsk(cluster("gpnip-kafka-old"), cluster("gpnip-kafka"))

    assert find_brokers(msk, "gpnip-kafka") == "arn-gpnip-kafka:9098"


def test_a_cluster_that_is_missing_or_not_ready_is_a_clear_error():
    with pytest.raises(ValueError, match="gpnip-platform"):
        find_brokers(FakeMsk(cluster("gpnip-kafka-old")), "gpnip-kafka")

    with pytest.raises(ValueError, match="CREATING, not ACTIVE"):
        find_brokers(FakeMsk(cluster("gpnip-kafka", "CREATING")), "gpnip-kafka")


def test_the_login_is_iam_over_tls_with_the_machines_own_credentials(monkeypatch):
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "test")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "test")
    settings = iam_settings("b-1:9098", "ap-south-1")
    token, expires = settings["oauth_cb"](None)

    assert settings["security.protocol"] == "SASL_SSL"
    assert settings["sasl.mechanisms"] == "OAUTHBEARER"
    assert token
    assert 0 < expires - __import__("time").time() <= 900  # seconds, not milliseconds


# ---- the commands ----

@pytest.fixture
def commands(s3, kafka, monkeypatch):
    for module in (publish_module, check_module):
        monkeypatch.setattr(module, "s3_client", lambda args: s3)
        monkeypatch.setattr(module, "kafka_settings", lambda args: kafka)

    monkeypatch.setattr(check_module, "IDLE_SECONDS", 10)


def test_publish_then_check_from_the_command_line(commands, batch, capsys):
    options = ["--bucket", BUCKET, "--batch", "1"]

    assert check_module.main(options) == 1
    assert publish_module.main([*options, "--rate", "0"]) == 0
    assert check_module.main(options) == 0

    output = capsys.readouterr().out
    assert "Kafka confirmed every event" in output
    assert f"complete in Kafka: {batch.total} events" in output


def test_dry_run_never_looks_for_kafka(s3, monkeypatch, capsys):
    monkeypatch.setattr(publish_module, "s3_client", lambda args: s3)
    monkeypatch.setattr(publish_module, "kafka_settings",
                        lambda args: pytest.fail("connected to Kafka"))

    assert publish_module.main(["--bucket", BUCKET, "--batch", "1", "--dry-run"]) == 0
    assert "payment.clearing" in capsys.readouterr().out


def test_errors_end_with_a_message_and_a_failing_exit_code(commands, capsys):
    assert publish_module.main(["--bucket", BUCKET, "--batch", "9"]) == 1
    assert "error: Batch 9 is not in s3" in capsys.readouterr().err

    for rate in ("-1", "inf", "nan", "fast"):
        with pytest.raises(SystemExit):
            publish_module.main(["--bucket", BUCKET, "--batch", "1", "--rate", rate])
