"""The daily files: every later step of a payment is delivered once, on or after its day."""
import json
import random
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import boto3
import pytest
from moto import mock_aws

from producers import daily
from producers.gateway import Gateway
from simulation.driver.domains import domain_of
from simulation.driver.validation import validate_run
from simulation.driver.world import WorldConfig, generate_world
from simulation.pool.builder import PoolConfig, build_pool
from simulation.pool.files import write_pool
from simulation.run import main as generate
from simulation.upload.s3 import plan_upload, upload_items

BUCKET = "gpnip-daily-test"
INDIA = ZoneInfo("Asia/Kolkata")
EVENING = datetime(2026, 11, 2, 14, 30, tzinfo=timezone.utc)
FIRST = date(2026, 11, 2)
DAY = timedelta(days=1)


@pytest.fixture(scope="module")
def pool():
    world = generate_world(WorldConfig(customers=1000, cards=1500, merchants=200))
    return build_pool(world, PoolConfig(payments=2000, fraud_share=0.05))


@pytest.fixture
def s3(pool, tmp_path, monkeypatch):
    for name in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"):
        monkeypatch.setenv(name, "test")

    with mock_aws():
        client = boto3.client("s3", region_name="us-east-1")
        client.create_bucket(Bucket=BUCKET)
        upload_items(client, BUCKET, write_pool(pool, tmp_path / "pool"))
        yield client


def pay(s3, folder, start=EVENING, minutes=10):
    """An evening of the gateway."""
    now = [start]
    gateway = Gateway(s3, BUCKET, folder, (60, 90), clock=lambda: now[0], rng=random.Random(1), say=lambda _: None)

    while now[0] < start + timedelta(minutes=minutes):
        gateway.tick()
        now[0] += timedelta(seconds=1)

    gateway.close()


def read(s3, prefix):
    pages = s3.get_paginator("list_objects_v2").paginate(Bucket=BUCKET, Prefix=prefix)
    return {item["Key"]: [json.loads(line) for line in
                          s3.get_object(Bucket=BUCKET, Key=item["Key"])["Body"].read().splitlines()]
            for page in pages for item in page.get("Contents", []) if item["Key"].endswith(".jsonl")}


def delivered(s3):
    return {key: rows for key, rows in read(s3, "historical/").items() if "/daily-" in key}


def ids(files):
    return Counter(row["event_id"] for rows in files.values() for row in rows)


def waiting_until(s3, day):
    return Counter(row["record"]["event_id"] for key, rows in read(s3, "waiting/").items()
                   if date.fromisoformat(key.split("/")[1]) <= day for row in rows)


def test_a_day_brings_exactly_what_was_due_until_its_end(s3, tmp_path):
    pay(s3, tmp_path / "g")
    daily.deliver(s3, BUCKET, FIRST)
    daily.deliver(s3, BUCKET, FIRST + DAY)

    for key, rows in delivered(s3).items():
        day = date.fromisoformat(key[-16:-6])
        times = [datetime.fromisoformat(r["event_timestamp"]) for r in rows]
        assert times == sorted(times)
        assert {t.astimezone(INDIA).date() for t in times} == {day}
        assert {domain_of(r["event_type"]) for r in rows} == {key.split("/")[1]}

    assert ids(delivered(s3)) == waiting_until(s3, FIRST + DAY) and ids(delivered(s3))


def test_after_all_days_every_payment_has_its_whole_life(s3, tmp_path):
    pay(s3, tmp_path / "g")

    for number in range(150):
        daily.deliver(s3, BUCKET, FIRST + number * DAY)

    assert ids(delivered(s3)) == waiting_until(s3, date.max)
    assert set(ids(delivered(s3)).values()) == {1}
    events = [r for key, rows in read(s3, "historical/").items() if "/transactions/" not in key for r in rows]
    finished = {e["transaction_id"] for e in events if e["event_type"].startswith("AUTHORIZATION")}
    validate_run([e for e in events if not e["event_type"].startswith("AUTHENTICATION")
                  or e["transaction_id"] in finished])


def test_the_history_is_delivered_like_the_payments_of_the_gateway(s3, tmp_path):
    until = datetime(2026, 11, 2, 8, 0, tzinfo=timezone.utc)
    assert generate(["--transactions", "300", "--until", until.isoformat(), "--out", str(tmp_path / "h")]) == 0
    upload_items(s3, BUCKET, plan_upload(tmp_path / "h"))
    waiting = waiting_until(s3, FIRST + DAY)

    daily.deliver(s3, BUCKET, FIRST)
    daily.deliver(s3, BUCKET, FIRST + DAY)
    assert waiting and ids(delivered(s3)) == waiting


def test_a_missed_night_is_made_up_for(s3, tmp_path):
    pay(s3, tmp_path / "g")
    daily.deliver(s3, BUCKET, FIRST)
    daily.deliver(s3, BUCKET, FIRST + 5 * DAY)
    assert ids(delivered(s3)) == waiting_until(s3, FIRST + 5 * DAY)


def test_steps_that_come_after_their_day_was_delivered_are_not_lost(s3, tmp_path):
    pay(s3, tmp_path / "g", minutes=5)
    daily.deliver(s3, BUCKET, FIRST + 3 * DAY)
    before = ids(delivered(s3))
    # The rest of the waiting list is sent late, with times that are already over.
    pay(s3, tmp_path / "g", start=EVENING + 4 * DAY, minutes=5)
    assert waiting_until(s3, FIRST + 3 * DAY) > before

    daily.deliver(s3, BUCKET, FIRST + 4 * DAY)
    assert ids(delivered(s3)) == waiting_until(s3, FIRST + 4 * DAY)


def test_a_second_delivery_of_the_same_day_changes_nothing(s3, tmp_path):
    pay(s3, tmp_path / "g")
    assert daily.deliver(s3, BUCKET, FIRST)["files"]
    before = delivered(s3)
    assert daily.deliver(s3, BUCKET, FIRST) is None
    assert delivered(s3) == before


def test_after_a_crash_the_same_files_are_delivered(s3, tmp_path, monkeypatch):
    pay(s3, tmp_path / "g")
    real = daily.upload_items

    def half(client, bucket, items):
        real(client, bucket, items[:1])
        raise OSError("the server went off")

    monkeypatch.setattr(daily, "upload_items", half)
    with pytest.raises(OSError):
        daily.deliver(s3, BUCKET, FIRST + DAY)

    # More arrives for the same day before the second try: it belongs to the next delivery.
    pay(s3, tmp_path / "g", start=EVENING + timedelta(hours=1), minutes=3)
    monkeypatch.setattr(daily, "upload_items", real)
    assert daily.deliver(s3, BUCKET, FIRST + DAY)["files"]
    daily.deliver(s3, BUCKET, FIRST + 2 * DAY)
    assert ids(delivered(s3)) == waiting_until(s3, FIRST + 2 * DAY)


def test_a_day_without_anything_is_a_complete_delivery_too(s3):
    assert daily.deliver(s3, BUCKET, FIRST) == {"date": "2026-11-02", "waiting_files": 0, "files": {}}
    assert daily.deliver(s3, BUCKET, FIRST) is None


def test_the_command_delivers_yesterday_and_refuses_a_day_that_is_not_over(s3, capsys):
    today = datetime.now(INDIA).date()
    command = ["--bucket", BUCKET]

    assert daily.main(command, client=s3) == 0
    assert f"Delivery of {today - DAY}" in capsys.readouterr().out
    assert daily.main(command, client=s3) == 0
    assert "made before" in capsys.readouterr().out
    assert daily.main([*command, "--date", str(today)], client=s3) == 1
    assert "not over yet" in capsys.readouterr().err
