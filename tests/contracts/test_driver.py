import hashlib
import json
from copy import deepcopy
from datetime import datetime, timedelta, timezone

import pytest

from simulation.driver.config import RunConfig
from simulation.driver.pipeline import renumber, run_pipeline
from simulation.driver.validation import validate_run
from simulation.driver.world import (
    WorldConfig,
    generate_world,
    load_or_create_world,
    load_world,
    save_world,
    world_exists,
)
from simulation.driver.writer import write_run
from simulation.run import main
from simulation.transactions.common import parse_timestamp

SMALL_WORLD = WorldConfig(customers=60, cards=90, merchants=20)
SMALL_RUN = RunConfig(transactions=500, seed=11)


@pytest.fixture(scope="module")
def world():
    return generate_world(SMALL_WORLD)


@pytest.fixture(scope="module")
def result(world):
    return run_pipeline(world, SMALL_RUN)


# ---------------------------------- world ----------------------------------

def test_world_is_deterministic_and_seed_dependent():
    assert generate_world(SMALL_WORLD) == generate_world(SMALL_WORLD)
    assert generate_world(SMALL_WORLD) != generate_world(
        WorldConfig(world_seed=2, customers=60, cards=90, merchants=20)
    )


def test_world_has_the_requested_size(world):
    assert len(world["customers"]) == 60
    assert len(world["cards"]) == 90
    assert len(world["merchants"]) == 20
    assert world["terminals"]


def test_world_round_trips_through_files(world, tmp_path):
    save_world(world, SMALL_WORLD, tmp_path)

    loaded, manifest = load_world(tmp_path)

    assert loaded == world
    assert manifest["counts"]["customers"] == 60
    assert manifest["config"] == SMALL_WORLD.to_dict()


def test_world_is_created_once_then_reused(world, tmp_path, monkeypatch):
    first, created = load_or_create_world(tmp_path, SMALL_WORLD)

    assert created and world_exists(tmp_path)

    # A second call must not generate anything.
    monkeypatch.setattr(
        "simulation.driver.world.generate_world",
        lambda config: pytest.fail("the world was regenerated"),
    )

    second, created = load_or_create_world(tmp_path, SMALL_WORLD)

    assert not created
    assert second == first


def test_different_settings_need_an_explicit_regenerate(tmp_path):
    load_or_create_world(tmp_path, SMALL_WORLD)
    other = WorldConfig(world_seed=9, customers=60, cards=90, merchants=20)

    with pytest.raises(ValueError, match="regenerate"):
        load_or_create_world(tmp_path, other)

    replaced, created = load_or_create_world(tmp_path, other, regenerate=True)

    assert created
    assert load_world(tmp_path)[1]["config"] == other.to_dict()
    assert replaced == generate_world(other)


def test_damaged_worlds_are_rejected(world, tmp_path):
    with pytest.raises(ValueError, match="No world"):
        load_world(tmp_path)

    save_world(world, SMALL_WORLD, tmp_path)
    (tmp_path / "cards.jsonl").unlink()

    with pytest.raises(ValueError, match="missing"):
        load_world(tmp_path)

    save_world(world, SMALL_WORLD, tmp_path)
    path = tmp_path / "customers.jsonl"
    lines = path.read_text().splitlines()
    path.write_text("\n".join(lines[:-1]) + "\n")

    with pytest.raises(ValueError, match="manifest"):
        load_world(tmp_path)


@pytest.mark.parametrize("overrides", [
    {"customers": 0}, {"cards": 10, "customers": 50}, {"merchants": -1},
    {"world_seed": 1.5}, {"customers": True},
    {"as_of": datetime(2026, 1, 1)}, {"as_of": "2026-01-01"},
])
def test_invalid_world_config(overrides):
    with pytest.raises(ValueError):
        WorldConfig(**overrides)


@pytest.mark.parametrize("overrides", [
    {"transactions": 0}, {"batch": 0}, {"batch": 1000}, {"seed": 1.5},
    {"as_of": datetime(2026, 1, 1)}, {"fraud_rate": 1.5},
    {"uncaptured_probability": 0.7, "partial_capture_probability": 0.5},
    {"fraud": {}}, {"authentication": None}, {"timing": 5},
])
def test_invalid_run_config(overrides):
    with pytest.raises(ValueError):
        RunConfig(**overrides)


# --------------------------------- numbering --------------------------------

def test_renumbering_keeps_labels_aligned_and_batches_apart():
    transactions = [{"transaction_id": f"txn-{i:012d}"} for i in (1, 2, 3)]
    labels = [
        {"transaction_id": "txn-000000000001", "is_fraud": False,
         "fraud_scenario": None, "fraud_case_id": None},
        {"transaction_id": "txn-000000000002", "is_fraud": True,
         "fraud_scenario": "CARD_TESTING", "fraud_case_id": "fraud-case-00001"},
        {"transaction_id": "txn-000000000003", "is_fraud": True,
         "fraud_scenario": "CARD_TESTING", "fraud_case_id": "fraud-case-00001"},
    ]

    one_t, one_l = renumber(transactions, labels, 1)
    two_t, two_l = renumber(transactions, labels, 2)

    assert [t["transaction_id"] for t in one_t] == [
        "txn-b001-000000001", "txn-b001-000000002", "txn-b001-000000003"
    ]
    assert [l["transaction_id"] for l in one_l] == [
        t["transaction_id"] for t in one_t
    ]
    assert one_l[0]["fraud_case_id"] is None
    assert one_l[1]["fraud_case_id"] == "fraud-case-b001-00001"
    assert {t["transaction_id"] for t in one_t}.isdisjoint(
        {t["transaction_id"] for t in two_t}
    )
    assert one_l[1]["fraud_case_id"] != two_l[1]["fraud_case_id"]


# --------------------------------- pipeline ---------------------------------

def test_pipeline_is_deterministic(world, result):
    assert run_pipeline(world, SMALL_RUN)["events"] == result["events"]


def test_a_different_seed_gives_different_events_in_the_same_world(world, result):
    other = run_pipeline(world, RunConfig(transactions=500, seed=12))

    assert other["events"] != result["events"]


def test_pipeline_does_not_modify_the_world(world):
    before = deepcopy(world)

    run_pipeline(world, SMALL_RUN)

    assert world == before


def test_batches_share_the_world_but_not_ids(world, result):
    second = run_pipeline(
        world,
        RunConfig(
            transactions=500, seed=12, batch=2,
            as_of=datetime(2027, 1, 20, tzinfo=timezone.utc),
        ),
    )

    first_ids = {e["transaction_id"] for e in result["events"]}
    second_ids = {e["transaction_id"] for e in second["events"]}
    first_events = {e["event_id"] for e in result["events"]}
    second_events = {e["event_id"] for e in second["events"]}

    assert first_ids.isdisjoint(second_ids)
    assert first_events.isdisjoint(second_events)
    assert {t["card_id"] for t in second["transactions"]} <= {
        c["card_id"] for c in world["cards"]
    }


def test_the_run_is_valid(result):
    summary = validate_run(result["events"])

    assert summary["events"] == len(result["events"])
    assert summary["purchases"] == len(result["transactions"])


def test_events_are_in_time_order(result):
    keys = [
        (parse_timestamp(e["event_timestamp"], "t"), e["transaction_id"],
         e["event_sequence"])
        for e in result["events"]
    ]

    assert keys == sorted(keys)


def test_every_stage_appears(result):
    types = {e["event_type"] for e in result["events"]}

    for expected in (
        "AUTHORIZATION_APPROVED", "AUTHORIZATION_DECLINED",
        "CAPTURE_COMPLETED", "CLEARING_ACCEPTED", "SETTLEMENT_COMPLETED",
        "REFUND_REQUESTED", "REVERSAL_REQUESTED", "FRAUD_SIGNAL_RAISED",
        "AUTHENTICATION_CHALLENGE_REQUESTED",
    ):
        assert expected in types, expected


def test_labels_never_leak_into_events(result):
    text = json.dumps(result["events"])

    for forbidden in (
        "is_fraud", "fraud_scenario", "fraud_case", "CARD_TESTING",
        "VELOCITY_BURST", "FOREIGN_HIGH_VALUE", "HIGH_VALUE_ANOMALY",
    ):
        assert forbidden not in text

    assert len(result["labels"]) == len(result["transactions"])
    assert any(l["is_fraud"] for l in result["labels"])


def test_partial_and_missing_captures_happen(result):
    captured = {
        e["transaction_id"] for e in result["events"]
        if e["event_type"] == "CAPTURE_COMPLETED"
    }
    approved = {
        e["transaction_id"] for e in result["events"]
        if e["event_type"] == "AUTHORIZATION_APPROVED"
    }
    reversed_ = {
        e["payload"]["original_transaction_id"] for e in result["events"]
        if e["event_type"] == "REVERSAL_REQUESTED"
    }

    assert approved - captured
    assert reversed_


def test_pipeline_never_uses_the_clock(world):
    as_of = datetime(2025, 3, 1, tzinfo=timezone.utc)
    run = run_pipeline(world, RunConfig(transactions=200, seed=5, as_of=as_of))

    first = min(parse_timestamp(t["transaction_timestamp"], "t")
                for t in run["transactions"])

    assert as_of - timedelta(days=90) <= first <= as_of


# --------------------------------- validation -------------------------------

def test_validation_rejects_a_schema_violation(result):
    events = deepcopy(result["events"])
    events[0]["payload"]["otp_code"] = "123456"

    with pytest.raises(ValueError, match="schema"):
        validate_run(events)


def test_validation_rejects_duplicate_event_ids(result):
    events = deepcopy(result["events"])
    events[1]["event_id"] = events[0]["event_id"]

    with pytest.raises(ValueError, match="Duplicate"):
        validate_run(events)


def test_validation_rejects_a_broken_lifecycle(result):
    events = [
        e for e in result["events"]
        if e["event_type"] != "CLEARING_ACCEPTED"
    ]

    with pytest.raises(ValueError):
        validate_run(events)


def test_validation_rejects_an_orphaned_linked_transaction(result):
    refund = next(
        e for e in result["events"] if e["event_type"] == "REFUND_REQUESTED"
    )
    gone = refund["payload"]["original_transaction_id"]
    events = [e for e in result["events"] if e["transaction_id"] != gone]

    with pytest.raises(ValueError):
        validate_run(events)


# ---------------------------------- writer ----------------------------------

def test_writer_produces_the_dataset(result, tmp_path):
    summary = write_run(result, SMALL_RUN, tmp_path)
    batch = tmp_path / "batch-001"

    for name in ("events.jsonl", "transactions.jsonl", "labels.jsonl",
                 "run_summary.json"):
        assert (batch / name).is_file()

    events = [json.loads(l) for l in (batch / "events.jsonl").read_text().splitlines()]

    assert events == result["events"]
    assert summary["events_sha256"] == hashlib.sha256(
        (batch / "events.jsonl").read_bytes()
    ).hexdigest()

    saved = json.loads((batch / "run_summary.json").read_text())

    assert saved == summary
    assert saved["settings"]["seed"] == 11
    assert saved["authentication"]["challenge_rate"] is not None
    assert saved["fraud_detection"]["precision"] is not None
    assert saved["validation"]["events"] == len(events)


def test_labels_are_in_their_own_file(result, tmp_path):
    write_run(result, SMALL_RUN, tmp_path)
    batch = tmp_path / "batch-001"

    assert "is_fraud" not in (batch / "events.jsonl").read_text()
    assert "is_fraud" not in (batch / "transactions.jsonl").read_text()
    assert "is_fraud" in (batch / "labels.jsonl").read_text()


def test_output_is_byte_identical_between_runs(world, result, tmp_path):
    again = run_pipeline(world, SMALL_RUN)

    write_run(result, SMALL_RUN, tmp_path / "a")
    write_run(again, SMALL_RUN, tmp_path / "b")

    for name in ("events.jsonl", "labels.jsonl", "transactions.jsonl",
                 "run_summary.json"):
        assert (
            (tmp_path / "a" / "batch-001" / name).read_bytes()
            == (tmp_path / "b" / "batch-001" / name).read_bytes()
        )


def test_an_invalid_run_writes_nothing(result, tmp_path):
    broken = {**result, "events": [e for e in result["events"]
                                   if e["event_type"] != "SETTLEMENT_COMPLETED"]}

    with pytest.raises(ValueError):
        write_run(broken, SMALL_RUN, tmp_path)

    assert not (tmp_path / "batch-001").exists()


# ------------------------------------ CLI -----------------------------------

ARGS = ["--customers", "60", "--cards", "90", "--merchants", "20",
        "--transactions", "300"]


def test_cli_runs_and_reuses_the_world(tmp_path, capsys):
    assert main(["--out", str(tmp_path), *ARGS]) == 0
    assert "World created" in capsys.readouterr().out

    assert main(["--out", str(tmp_path), *ARGS, "--batch", "2", "--seed", "9"]) == 0
    assert "World reused" in capsys.readouterr().out

    assert (tmp_path / "batch-001" / "events.jsonl").is_file()
    assert (tmp_path / "batch-002" / "events.jsonl").is_file()
    assert (tmp_path / "world" / "manifest.json").is_file()


def test_cli_never_overwrites_a_batch(tmp_path, capsys):
    main(["--out", str(tmp_path), *ARGS])
    before = (tmp_path / "batch-001" / "events.jsonl").read_bytes()
    capsys.readouterr()

    assert main(["--out", str(tmp_path), *ARGS, "--seed", "99"]) == 1
    assert "already exists" in capsys.readouterr().out
    assert (tmp_path / "batch-001" / "events.jsonl").read_bytes() == before


def test_cli_refuses_a_different_world_without_regenerate(tmp_path, capsys):
    main(["--out", str(tmp_path), *ARGS])
    capsys.readouterr()

    different = ["--customers", "70", "--cards", "90", "--merchants", "20",
                 "--transactions", "300", "--batch", "2"]

    assert main(["--out", str(tmp_path), *different]) == 1
    assert "regenerate" in capsys.readouterr().out
    assert not (tmp_path / "batch-002").exists()

    assert main(["--out", str(tmp_path), *different, "--regenerate-world"]) == 0


def test_cli_reports_bad_settings(tmp_path, capsys):
    assert main(["--out", str(tmp_path), *ARGS, "--fraud-rate", "2"]) == 1
    assert "error" in capsys.readouterr().out


def test_cli_accepts_an_as_of_time(tmp_path):
    assert main([
        "--out", str(tmp_path), *ARGS, "--as-of", "2027-02-01T00:00:00Z",
    ]) == 0

    summary = json.loads(
        (tmp_path / "batch-001" / "run_summary.json").read_text()
    )

    assert summary["settings"]["as_of"].startswith("2027-02-01")


# ------------------------- reproducibility details --------------------------

def test_merchants_with_as_of_do_not_depend_on_the_clock():
    from simulation.merchants.generator import generate_merchants

    as_of = datetime(2026, 12, 1, tzinfo=timezone.utc)
    merchants = generate_merchants(30, seed=3, as_of=as_of)

    assert merchants == generate_merchants(30, seed=3, as_of=as_of)
    assert all(
        as_of - timedelta(days=8 * 365)
        <= datetime.fromisoformat(m["created_at"]) <= as_of
        for m in merchants
    )

    with pytest.raises(ValueError, match="timezone"):
        generate_merchants(5, seed=3, as_of=datetime(2026, 12, 1))


def test_validation_rejects_an_unknown_event_type(result):
    events = deepcopy(result["events"])
    events[0]["event_type"] = "PAYMENT_TELEPORTED"

    with pytest.raises(ValueError, match="unknown event_type"):
        validate_run(events)


def test_validation_rejects_a_payload_for_the_wrong_event_type(result):
    events = deepcopy(result["events"])
    refund = next(e for e in events if e["event_type"] == "REFUND_REQUESTED")
    refund["event_type"] = "REVERSAL_REQUESTED"

    with pytest.raises(ValueError):
        validate_run(events)
