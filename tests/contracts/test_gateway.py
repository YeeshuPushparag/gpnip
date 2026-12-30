"""The gateway: payments get the present time, in the right order, and none is lost.

S3 is a stand-in (moto); Kafka is the mock cluster of the real client. The clock is moved
by hand, so hours pass in seconds.
"""
import json
import random
import threading
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

import boto3
import pytest
from confluent_kafka import Consumer, Producer, TopicPartition
from moto import mock_aws

from producers import gateway as gateway_module
from producers.gateway import Gateway, Kafka, Pace, taken_key
from simulation.driver.domains import DOMAINS, topic_of
from simulation.driver.validation import validate_run
from simulation.driver.world import WorldConfig, generate_world
from simulation.pool.builder import PoolConfig, build_pool
from simulation.pool.files import write_pool
from simulation.upload.s3 import upload_items

BUCKET = "gpnip-gateway-test"
EVENING = datetime(2027, 1, 5, 14, 30, tzinfo=timezone.utc)  # 20:00 in India
SECOND = timedelta(seconds=1)


class Clock:
    def __init__(self, now=EVENING):
        self.now = now

    def __call__(self):
        return self.now


class Memory:
    """In place of Kafka: remembers what was sent, and when."""

    def __init__(self, clock):
        self.clock, self.sent, self.purchases, self.broken = clock, [], [], False

    def send(self, items):
        if self.broken:
            raise ValueError("Kafka did not confirm every event")

        self.sent += [(self.clock(), item.record) for item in items if item.domain != "transactions"]
        self.purchases += [item.record for item in items if item.domain == "transactions"]


@pytest.fixture(scope="module")
def pools():
    world = generate_world(WorldConfig(customers=2000, cards=3000, merchants=300))
    return [build_pool(world, PoolConfig(number=n, payments=1500, fraud_share=0.1)) for n in (1001, 1002)]


@pytest.fixture
def s3(pools, tmp_path, monkeypatch):
    for name in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"):
        monkeypatch.setenv(name, "test")

    with mock_aws():
        client = boto3.client("s3", region_name="us-east-1")
        client.create_bucket(Bucket=BUCKET)

        for pool in pools:
            upload_items(client, BUCKET, write_pool(pool, tmp_path / "pools"))

        yield client


@pytest.fixture
def start(s3, tmp_path):
    def new(clock, folder="state", payments=(60, 90), kafka=None, **options):
        return Gateway(s3, BUCKET, tmp_path / folder, payments, clock=clock, kafka=kafka,
                       rng=random.Random(1), say=options.pop("say", lambda _: None), **options)

    return new


def go(gateway, clock, **time):
    end = clock.now + timedelta(**time)

    while clock.now < end:
        gateway.tick()
        clock.now += SECOND


def saved(s3, folder):
    """Every line in this folder of the bucket, with the key of its file."""
    pages = s3.get_paginator("list_objects_v2").paginate(Bucket=BUCKET, Prefix=folder)
    return [(item["Key"], json.loads(line)) for page in pages for item in page.get("Contents", [])
            for line in s3.get_object(Bucket=BUCKET, Key=item["Key"])["Body"].read().splitlines()]


def payments_in(s3):
    return [record for _, record in saved(s3, "historical/transactions/")]


def test_a_payment_gets_the_present_time_and_is_sent_within_two_seconds(start, s3):
    clock = Clock()
    kafka = Memory(clock)
    gateway = start(clock, kafka=kafka)
    go(gateway, clock, minutes=10)
    gateway.close()

    delays = [(sent - datetime.fromisoformat(r["event_timestamp"])).total_seconds() for sent, r in kafka.sent]
    assert len(delays) > 500 and min(delays) >= 0 and max(delays) <= 2
    assert all(EVENING <= datetime.fromisoformat(p["transaction_timestamp"]) < clock.now for p in payments_in(s3))


def test_a_minute_has_the_payments_asked_for(start, s3):
    clock = Clock()
    gateway = start(clock)
    go(gateway, clock, minutes=20)
    gateway.close()
    found = Counter(p["transaction_timestamp"][:16] for p in payments_in(s3))

    assert len(found) == 20
    assert all(55 <= n <= 95 for n in found.values()), found
    assert len(set(found.values())) > 5, "minutes differ"


def test_an_attack_keeps_its_gaps_while_others_pay_in_between(start, s3, pools):
    clock = Clock()
    kafka = Memory(clock)
    gateway = start(clock, kafka=kafka, payments=(12, 18))
    go(gateway, clock, minutes=100)
    gateway.close()

    at = {p["transaction_id"]: datetime.fromisoformat(p["transaction_timestamp"]) for p in payments_in(s3)}
    order = [r["transaction_id"] for _, r in kafka.sent if r["event_type"].startswith("AUTHORIZATION")]
    checked = mixed = 0

    for case in pools[0]["cases"]:
        wanted = {r["transaction_id"]: after for after, domain, r in case["records"] if domain == "transactions"}

        if len(wanted) < 4 or not set(wanted) <= set(at):
            continue

        first = min(at[i] for i in wanted)
        assert {i: (at[i] - first).total_seconds() for i in wanted} == pytest.approx(wanted)
        places = sorted(order.index(i) for i in wanted)
        mixed += places[-1] - places[0] >= len(wanted)
        checked += 1

    assert checked > 15 and mixed / checked > 0.8


def test_payments_go_to_history_and_the_rest_waits_for_its_day(start, s3):
    clock = Clock()
    kafka = Memory(clock)
    gateway = start(clock, kafka=kafka)
    go(gateway, clock, minutes=20)
    gateway.close()

    assert {key.split("/")[1] for key, _ in saved(s3, "historical/")} == {"transactions", "authorizations"}
    # Two pools can overlap for a while, and S3 has a file for each: so in the order of the ids.
    def by_id(payments):
        return sorted(payments, key=lambda p: p["transaction_id"])

    assert by_id(payments_in(s3)) == by_id(kafka.purchases), "Kafka gets the purchase too: only it knows the card"
    approvals = [r for _, r in saved(s3, "historical/authorizations/")]
    assert Counter(r["event_id"] for r in approvals) == Counter(r["event_id"] for _, r in kafka.sent)

    waiting = saved(s3, "waiting/")
    assert {w["domain"] for _, w in waiting} == {"clearing", "settlements", "refunds", "disputes"}
    india = timezone(timedelta(hours=5, minutes=30))

    for key, line in waiting:
        assert line["due"] == line["record"]["event_timestamp"]
        assert key.split("/")[1] == str(datetime.fromisoformat(line["due"]).astimezone(india).date())

    sent = {p["transaction_id"] for p in payments_in(s3)}
    assert {w["record"]["payload"].get("original_transaction_id", w["record"]["transaction_id"])
            for _, w in waiting} <= sent, "nothing is settled that was never paid"

    # Together they are complete, correct payment lives. Payments that still wait for their
    # OTP have no approval yet, so only finished ones are judged.
    done = {r["transaction_id"] for r in approvals if r["event_type"].startswith("AUTHORIZATION")}
    validate_run([r for r in approvals if r["transaction_id"] in done] + [w["record"] for _, w in waiting])


def test_no_file_says_what_is_fraud(start, s3):
    clock = Clock()
    gateway = start(clock)
    go(gateway, clock, minutes=5)
    gateway.close()
    text = json.dumps(saved(s3, "historical/"))
    assert "fraud_" not in text and "FRAUD_SIGNAL" not in text and "CARD_TESTING" not in text


def test_a_file_comes_every_quarter_of_an_hour_and_keeps_the_pool_in_its_name(start, s3):
    clock = Clock()
    gateway = start(clock)
    go(gateway, clock, minutes=16)

    while gateway.uploads:
        gateway.tick()

    names = {key for key, _ in saved(s3, "historical/transactions/")}
    assert len(names) == 1 and names.pop().startswith("historical/transactions/batch-1001-20270105T")
    gateway.close()
    assert len({key for key, _ in saved(s3, "historical/transactions/")}) == 2


@pytest.mark.parametrize("moment", ["before Kafka", "after Kafka"])
def test_after_a_crash_nothing_is_lost_and_no_payment_changes(start, s3, monkeypatch, moment):
    clock = Clock()
    kafka = Memory(clock)
    crashed = start(clock, kafka=kafka)
    go(crashed, clock, minutes=5)

    if moment == "before Kafka":
        kafka.broken = True
    else:
        monkeypatch.setattr(crashed.ledger, "done", lambda _: 1 / 0)

    with pytest.raises((ValueError, ZeroDivisionError)):
        go(crashed, clock, minutes=1)

    # No goodbye: this saves nothing, it only lets go of the files, as the end of a program does.
    crashed.ledger.close()
    crashed.pools.close()
    kafka.broken = False
    clock.now += timedelta(minutes=10)

    again = start(clock, kafka=kafka)
    go(again, clock, minutes=30)
    again.close()

    copies = defaultdict(set)
    for _, record in kafka.sent:
        copies[record["event_id"]].add(json.dumps(record, sort_keys=True))

    assert all(len(versions) == 1 for versions in copies.values()), "a copy is the same event"
    twice = len(kafka.sent) - len(copies)
    assert (twice > 0) == (moment == "after Kafka")

    paid = [p["transaction_id"] for p in payments_in(s3)]
    assert len(paid) == len(set(paid)), "S3 has every payment once"
    assert {r["event_id"] for _, r in saved(s3, "historical/authorizations/")} == set(copies)

    late = [sent - datetime.fromisoformat(r["event_timestamp"]) for sent, r in kafka.sent]
    assert max(late) > timedelta(minutes=9), "missed ones come late with their original time"


def test_pools_follow_each_other_and_every_payment_is_sent_once(start, s3, pools):
    clock, said = Clock(), []
    gateway = start(clock, payments=(900, 1000), say=said.append)
    go(gateway, clock, hours=5)
    held = len(list(gateway.ledger.db.execute("SELECT 1 FROM shelf")))
    gateway.close()

    paid = [p["transaction_id"] for p in payments_in(s3)]
    night = sum(1 for pool in pools for case in pool["cases"] if case["utc_hours"])
    assert len(paid) == len(set(paid)) == 3000 - night and held == night > 0
    assert any("pool is empty" in text for text in said)


def test_large_purchases_at_night_come_at_night_one_a_minute(start, s3, pools):
    clock = Clock()
    gateway = start(clock, payments=(900, 1000))
    go(gateway, clock, minutes=10)
    clock.now = datetime(2027, 1, 6, 1, 0, tzinfo=timezone.utc)
    go(gateway, clock, minutes=30)
    gateway.close()

    night = {r["transaction_id"] for pool in pools for case in pool["cases"] if case["utc_hours"]
             for _, domain, r in case["records"] if domain == "transactions"}
    times = [p["transaction_timestamp"] for p in payments_in(s3) if p["transaction_id"] in night]
    assert len(times) == len(night)
    assert all(t.startswith("2027-01-06T01:") for t in times)
    assert len({t[:16] for t in times}) == len(times)


def test_a_new_server_never_uses_the_pool_of_the_old_one(start, s3):
    clock = Clock()
    old = start(clock)
    go(old, clock, minutes=2)
    old.close()
    new = start(clock, folder="new server")
    go(new, clock, minutes=2)
    new.close()

    keys = {key.split("/")[2][:10] for key, _ in saved(s3, "historical/transactions/")}
    assert keys == {"batch-1001", "batch-1002"}
    assert json.loads(s3.get_object(Bucket=BUCKET, Key=taken_key(1001))["Body"].read()) != \
        json.loads(s3.get_object(Bucket=BUCKET, Key=taken_key(1002))["Body"].read())


def test_an_upload_that_failed_is_tried_again(start, s3, monkeypatch):
    clock, said = Clock(), []
    gateway = start(clock, say=said.append, file_every=timedelta(minutes=2))
    real, calls = gateway_module.upload_items, []

    def sometimes(*args):
        calls.append(1)
        if len(calls) == 1:
            raise OSError("no network")
        return real(*args)

    monkeypatch.setattr(gateway_module, "upload_items", sometimes)
    go(gateway, clock, minutes=5)
    gateway.close()
    assert any("no network" in text for text in said)
    times = sorted(p["transaction_timestamp"] for p in payments_in(s3))
    assert times[0] < (EVENING + timedelta(minutes=1)).isoformat() and len(times) > 250


def test_a_start_in_the_middle_of_a_minute_does_not_catch_up():
    pace = Pace((600, 600), random.Random(1))
    assert pace.room(EVENING + 40 * SECOND) == 0
    assert 0 < pace.room(EVENING + 50 * SECOND) < 200
    pace.sent += pace.room(EVENING + 59 * SECOND)
    assert pace.room(EVENING + 60 * SECOND) <= 2


def test_events_reach_the_real_client_with_their_key_and_headers(start):
    cluster = Producer({"bootstrap.servers": "mock", "test.mock.num.brokers": 2})
    for domain in DOMAINS:
        cluster.list_topics(topic_of(domain), timeout=10)

    servers = ",".join(f"{b.host}:{b.port}" for b in cluster.list_topics(timeout=10).brokers.values())
    clock = Clock()
    gateway = start(clock, kafka=Kafka({"bootstrap.servers": servers}))
    go(gateway, clock, seconds=20)
    events, payments = gateway.events, gateway.payments
    gateway.close()

    def read(domain, count):
        topic = topic_of(domain)
        consumer = Consumer({"bootstrap.servers": servers, "group.id": "test"})
        parts = consumer.list_topics(topic, timeout=10).topics[topic].partitions
        consumer.assign([TopicPartition(topic, p, 0) for p in parts])
        messages = [consumer.poll(10) for _ in range(count)]
        consumer.close()
        return [(m.key().decode(), dict(m.headers()), json.loads(m.value())) for m in messages]

    assert events > 5 and payments > 5

    for key, headers, record in read("authorizations", events):
        assert key == record["transaction_id"]
        assert headers == {"batch": b"1001", "event_type": record["event_type"].encode()}

    for key, headers, record in read("transactions", payments):
        assert key == record["card_id"] and "transaction_timestamp" in record
        assert headers == {"batch": b"1001", "event_type": b"PURCHASE"}


@pytest.mark.parametrize("options, kafka", [([], True), (["--no-kafka", "--payments", "90", "60"], False)])
def test_the_command_runs_until_it_is_stopped(s3, tmp_path, monkeypatch, capsys, options, kafka):
    asked = []
    monkeypatch.setattr(gateway_module, "s3_client", lambda _: s3)
    monkeypatch.setattr(gateway_module, "kafka_settings", lambda _: asked.append(1))
    monkeypatch.setattr(gateway_module, "Kafka", lambda _: Memory(lambda: None))
    monkeypatch.setattr(gateway_module.signal, "signal", lambda *_: None)

    def one_second(self, stop):
        threading.Timer(1.5, stop.set).start()
        real_run(self, stop)

    real_run = Gateway.run
    monkeypatch.setattr(Gateway, "run", one_second)
    code = gateway_module.main(["--bucket", BUCKET, "--state", str(tmp_path / "s"), *options])
    said = capsys.readouterr().out

    assert code == 0 and bool(asked) is kafka
    assert ("Kafka and S3" in said) is kafka and "stopped:" in said


def test_without_a_kafka_cluster_the_command_ends_with_an_error(tmp_path, monkeypatch, capsys):
    def none(_):
        raise ValueError("There is no Kafka cluster")

    monkeypatch.setattr(gateway_module, "kafka_settings", none)
    monkeypatch.setattr(gateway_module.signal, "signal", lambda *_: None)
    assert gateway_module.main(["--bucket", BUCKET, "--state", str(tmp_path)]) == 1
    assert "no Kafka cluster" in capsys.readouterr().err

    for payments in (["0", "10"], ["10", "5001"], ["10"]):
        with pytest.raises(SystemExit):
            gateway_module.main(["--bucket", BUCKET, "--state", "x", "--payments", *payments])
