"""The payment pool: cases without a time, and how they get one."""
import gzip
import json
import re
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

import boto3
import pytest
from moto import mock_aws

from simulation.driver.domains import domain_of
from simulation.driver.validation import validate_run
from simulation.driver.world import WorldConfig, generate_world, save_world
from simulation.pool import cli
from simulation.pool.builder import (
    FIRST_POOL,
    NIGHT_SCENARIO,
    PoolConfig,
    build_pool,
    may_start,
    stamp,
)
from simulation.pool.files import next_pool, read_cases, write_pool

NOW = datetime(2027, 1, 5, 14, 30, tzinfo=timezone.utc)
BUCKET = "gpnip-pool-test"
CONFIG = PoolConfig(payments=4000, fraud_share=0.05)
WORLD = WorldConfig(customers=2000, cards=3000, merchants=300)


@pytest.fixture(scope="module")
def world():
    return generate_world(WORLD)


@pytest.fixture(scope="module")
def pool(world):
    return build_pool(world, CONFIG, schema_sample_rate=1.0)


def payments_of(case):
    return [r for _, domain, r in case["records"] if domain == "transactions"]


def scenario_of(case, labels):
    return labels[payments_of(case)[0]["transaction_id"]]["fraud_scenario"]


@pytest.fixture(scope="module")
def labels(pool):
    return {label["transaction_id"]: label for label in pool["labels"]}


def test_the_pool_has_exactly_the_payments_asked_for(pool):
    ids = [p["transaction_id"] for c in pool["cases"] for p in payments_of(c)]

    assert len(ids) == len(set(ids)) == CONFIG.payments
    assert sorted(ids) == [label["transaction_id"] for label in pool["labels"]]
    assert all(i.startswith(f"txn-b{FIRST_POOL}-") for i in ids)


def test_fraud_has_its_share_and_its_split(pool):
    summary = pool["summary"]
    total = summary["fraud_payments"]
    found = summary["fraud_by_scenario"]

    assert 0.05 <= total / CONFIG.payments < 0.056
    assert found["CARD_TESTING"] / total == pytest.approx(0.46, abs=0.05)
    assert found["VELOCITY_BURST"] / total == pytest.approx(0.37, abs=0.05)
    assert found["FOREIGN_HIGH_VALUE"] / total == pytest.approx(0.13, abs=0.05)
    assert found["HIGH_VALUE_ANOMALY"] / total == pytest.approx(0.04, abs=0.02)


def test_an_attack_is_one_case_on_one_card_and_never_shares_it(pool, labels):
    cases = defaultdict(set)

    for number, case in enumerate(pool["cases"]):
        kinds = {labels[p["transaction_id"]]["fraud_case_id"]
                 for p in payments_of(case)}
        assert len(kinds) == 1
        assert len({p["card_id"] for p in payments_of(case)}) == 1

        if (kind := kinds.pop()) is not None:
            cases[kind].add(number)

    assert all(len(numbers) == 1 for numbers in cases.values())


def test_some_honest_customers_pay_several_times_close_together(pool, labels):
    honest = [c for c in pool["cases"] if scenario_of(c, labels) is None]
    sizes = Counter(len(payments_of(c)) for c in honest)
    in_trips = sum(size * n for size, n in sizes.items() if size > 1)

    assert set(sizes) == {1, 2, 3, 4, 5}
    assert in_trips / sum(size * n for size, n in sizes.items()) == \
        pytest.approx(CONFIG.trip_share, abs=0.01)

    for case in honest:
        offsets = [r["transaction_timestamp"]["$after"]
                   for r in payments_of(case)]
        assert offsets[0] == 0
        assert all(120 <= b - a <= 1200 for a, b in zip(offsets, offsets[1:]))


def test_no_case_carries_a_date_or_says_what_it_is(pool):
    text = json.dumps(pool["cases"])

    assert re.search(r"\d{4}-\d{2}-\d{2}T\d{2}", text) is None
    marks = [word for word in (
        "fraud_", "fraud-case", "fraud-signals", "FRAUD_SIGNAL",
        "CARD_TESTING", "VELOCITY_BURST", "HIGH_VALUE",
    ) if word in text]
    assert marks == []


def test_a_stamped_pool_keeps_every_rule_of_the_events(pool):
    events = []

    for case in pool["cases"]:
        if not may_start(case, NOW):
            continue

        rows = stamp(case, NOW)
        assert [due for due, _, _ in rows] == sorted(due for due, _, _ in rows)
        assert rows[0][0] == NOW
        assert rows[0][1] == "transactions"

        for due, domain, record in rows:
            if domain == "transactions":
                assert datetime.fromisoformat(
                    record["transaction_timestamp"]) == due
            else:
                assert datetime.fromisoformat(record["event_timestamp"]) == due
                assert domain_of(record["event_type"]) == domain
                events.append(record)

    # Schema, unique ids, lifecycle order and the money of every purchase.
    validate_run(events)


def test_a_case_stamped_twice_is_not_changed(pool):
    case = pool["cases"][0]
    before = json.dumps(case)
    first = stamp(case, NOW)
    later = stamp(case, NOW + timedelta(hours=1))

    assert json.dumps(case) == before
    assert later[-1][0] - first[-1][0] == timedelta(hours=1)


def test_night_attacks_start_only_at_night(pool, labels):
    night = [c for c in pool["cases"] if c["utc_hours"]]

    assert night
    assert {scenario_of(c, labels) for c in night} == {NIGHT_SCENARIO}
    assert all(not may_start(night[0], NOW.replace(hour=h)) for h in (0, 5, 14))
    assert all(may_start(night[0], NOW.replace(hour=h)) for h in (1, 2, 4))
    ist = timezone(timedelta(hours=5, minutes=30))
    assert may_start(night[0], datetime(2027, 1, 5, 7, 0, tzinfo=ist))
    assert not may_start(night[0], datetime(2027, 1, 5, 20, 0, tzinfo=ist))


def test_the_order_is_shuffled(pool, labels):
    """Attacks are built first, so they would all be in front."""
    where = [i for i, c in enumerate(pool["cases"]) if scenario_of(c, labels)]

    assert where[0] < len(pool["cases"]) / 10
    assert where[-1] > len(pool["cases"]) * 9 / 10


def test_a_pool_can_be_built_again_and_the_next_one_differs(world, pool):
    again = build_pool(world, CONFIG)
    other = build_pool(world, PoolConfig(
        number=FIRST_POOL + 1, payments=500, fraud_share=0.05))

    assert again["cases"] == pool["cases"] and again["labels"] == pool["labels"]
    assert not {label["transaction_id"] for label in other["labels"]} & \
        {label["transaction_id"] for label in pool["labels"]}


def test_without_fraud_and_without_trips(world):
    plain = build_pool(world, PoolConfig(payments=300, fraud_share=0, trip_share=0))

    assert plain["summary"]["fraud_payments"] == 0
    assert plain["summary"]["cases"] == 300


@pytest.mark.parametrize("values", [
    {"number": 1000}, {"payments": 0}, {"payments": 1.5},
    {"fraud_share": 1}, {"trip_share": 1.5},
])
def test_wrong_settings_are_refused(values):
    with pytest.raises(ValueError):
        PoolConfig(**values)


def test_the_files_are_the_same_every_time(pool, tmp_path):
    first = write_pool(pool, tmp_path / "a")
    second = write_pool(pool, tmp_path / "b")

    assert [i.sha256 for i in first] == [i.sha256 for i in second]
    assert [i.key for i in first] == [
        "labels/batch-1001.jsonl", "pool/pool-1001.jsonl.gz",
        "pool/pool-1001.json",
    ], "the summary last: a pool that has one is complete"
    assert list(read_cases(tmp_path / "a" / "pool" / "pool-1001.jsonl.gz")) \
        == pool["cases"]


def test_each_run_adds_the_next_pool_to_the_bucket(world, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "test")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "test")
    save_world(world, WORLD, tmp_path / "world")

    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket=BUCKET)
        assert next_pool(s3, BUCKET) == FIRST_POOL
        command = ["--world", str(tmp_path / "world"), "--bucket", BUCKET,
                   "--payments", "300", "--fraud-share", "0.05"]

        assert cli.main(command, client=s3) == 0
        assert cli.main(command, client=s3) == 0

        keys = [o["Key"] for o in s3.list_objects_v2(Bucket=BUCKET)["Contents"]]
        assert keys == [
            "labels/batch-1001.jsonl", "labels/batch-1002.jsonl",
            "pool/pool-1001.json", "pool/pool-1001.jsonl.gz",
            "pool/pool-1002.json", "pool/pool-1002.jsonl.gz",
        ]
        body = s3.get_object(Bucket=BUCKET, Key="pool/pool-1002.jsonl.gz")["Body"]
        assert len(gzip.decompress(body.read()).splitlines()) > 100

        assert cli.main([*command, "--number", "1001", "--seed", "7"],
                        client=s3) == 1, "a pool is never overwritten"

    said = capsys.readouterr().out
    assert "Pool 1002: 300 payments" in said and "already exists" in said


def test_the_command_needs_a_place_for_the_files(capsys):
    with pytest.raises(SystemExit):
        cli.main(["--world", "x"])

    assert cli.main(["--world", "missing", "--out", "x"]) == 1
    assert "No world found" in capsys.readouterr().out
