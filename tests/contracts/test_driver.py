import hashlib
import json
from copy import deepcopy
from datetime import datetime, timedelta, timezone

from pathlib import Path

import pytest

from simulation.driver.config import RunConfig
from simulation.driver.pipeline import renumber, run_pipeline
from simulation.driver.domains import (
    DOMAINS,
    EVENT_DOMAINS,
    domain_of,
    known_event_types,
    topic_of,
)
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
from simulation.run import batch_configs, main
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
    {"transactions": 0}, {"batch": 0}, {"batch": 1_000_000}, {"seed": 1.5},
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
    # The rules that fired are no secret, and one of them is called CARD_TESTING like the scenario.
    events = [
        {**e, "payload": {k: v for k, v in e["payload"].items() if k != "rules_triggered"}}
        for e in result["events"]
    ]
    text = json.dumps(events)

    for forbidden in (
        "is_fraud", "fraud_scenario", "fraud_case", "CARD_TESTING",
        "VELOCITY_BURST", "FOREIGN_HIGH_VALUE", "HIGH_VALUE_ANOMALY",
    ):
        found = forbidden in text  # not in the assert: pytest would compare megabytes of text
        assert not found, forbidden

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

def read_lines(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def test_writer_produces_the_dataset_in_the_s3_layout(result, tmp_path):
    summary = write_run(result, SMALL_RUN, tmp_path)

    for domain in DOMAINS:
        assert (tmp_path / "historical" / domain / "batch-001.jsonl").is_file()

    assert (tmp_path / "labels" / "batch-001.jsonl").is_file()
    assert (tmp_path / "runs" / "batch-001.json").is_file()
    assert not (tmp_path / "batch-001").exists()

    saved = json.loads((tmp_path / "runs" / "batch-001.json").read_text())

    assert saved == summary
    assert saved["settings"]["seed"] == 11
    assert saved["authentication"]["challenge_rate"] is not None
    assert saved["fraud_detection"]["precision"] is not None


def test_every_event_lands_in_exactly_one_domain_file(result, tmp_path):
    write_run(result, SMALL_RUN, tmp_path)

    written = []

    for domain in EVENT_DOMAINS:
        events = read_lines(tmp_path / "historical" / domain / "batch-001.jsonl")

        assert all(domain_of(e["event_type"]) == domain for e in events)

        keys = [
            (parse_timestamp(e["event_timestamp"], "t"), e["transaction_id"],
             e["event_sequence"])
            for e in events
        ]
        assert keys == sorted(keys)

        written.extend(events)

    assert sorted(e["event_id"] for e in written) == sorted(
        e["event_id"] for e in result["events"]
    )

    assert read_lines(
        tmp_path / "historical" / "transactions" / "batch-001.jsonl"
    ) == result["transactions"]


def test_summary_lists_every_file_with_a_matching_checksum(result, tmp_path):
    summary = write_run(result, SMALL_RUN, tmp_path)

    assert len(summary["files"]) == len(DOMAINS) + 1

    total = 0

    for relative, info in summary["files"].items():
        path = tmp_path / relative

        assert hashlib.sha256(path.read_bytes()).hexdigest() == info["sha256"]
        assert info["records"] == len(path.read_text().splitlines())

        if relative.startswith("historical/") and "transactions" not in relative:
            total += info["records"]

    assert total == len(result["events"])
    assert summary["validation"]["events"] == len(result["events"])


def test_labels_are_in_their_own_file(result, tmp_path):
    write_run(result, SMALL_RUN, tmp_path)

    for domain in DOMAINS:
        text = (tmp_path / "historical" / domain / "batch-001.jsonl").read_text()

        assert "is_fraud" not in text
        assert "fraud_scenario" not in text

    assert "is_fraud" in (tmp_path / "labels" / "batch-001.jsonl").read_text()


def test_empty_domains_get_no_file(result, tmp_path):
    only_auth = {
        **result,
        "events": [
            e for e in result["events"]
            if e["event_type"] == "AUTHORIZATION_DECLINED"
        ],
    }

    with pytest.raises(ValueError):
        write_run(only_auth, SMALL_RUN, tmp_path)  # fails validation, writes nothing

    assert not (tmp_path / "historical").exists()


def test_output_is_byte_identical_between_runs(world, result, tmp_path):
    again = run_pipeline(world, SMALL_RUN)

    write_run(result, SMALL_RUN, tmp_path / "a")
    write_run(again, SMALL_RUN, tmp_path / "b")

    files_a = sorted(p.relative_to(tmp_path / "a") for p in (tmp_path / "a").rglob("*") if p.is_file())
    files_b = sorted(p.relative_to(tmp_path / "b") for p in (tmp_path / "b").rglob("*") if p.is_file())

    assert files_a == files_b and files_a

    for relative in files_a:
        assert (
            (tmp_path / "a" / relative).read_bytes()
            == (tmp_path / "b" / relative).read_bytes()
        )


def test_an_invalid_run_writes_nothing(result, tmp_path):
    broken = {**result, "events": [e for e in result["events"]
                                   if e["event_type"] != "SETTLEMENT_COMPLETED"]}

    with pytest.raises(ValueError):
        write_run(broken, SMALL_RUN, tmp_path)

    assert list(tmp_path.iterdir()) == []


def test_sampled_schema_checking_is_recorded(result, tmp_path):
    full = write_run(result, SMALL_RUN, tmp_path / "full")
    sampled = write_run(result, SMALL_RUN, tmp_path / "sampled", 0.05)

    assert full["validation"]["schema_checked"] == len(result["events"])
    assert 0 < sampled["validation"]["schema_checked"] < len(result["events"])

    # The dataset itself does not depend on how it was checked.
    for relative, info in full["files"].items():
        assert sampled["files"][relative] == info


# ------------------------------- domains ----------------------------------

def test_every_schema_event_type_has_a_domain():
    schema = json.loads(
        (Path(__file__).resolve().parents[2]
         / "schemas" / "events" / "payment-event.schema.json").read_text()
    )
    event_types = {k for k in schema["$defs"] if k.isupper()}

    assert event_types == known_event_types()

    for event_type in event_types:
        assert domain_of(event_type) in EVENT_DOMAINS


def test_unknown_event_types_and_domains_are_rejected():
    with pytest.raises(ValueError, match="No domain"):
        domain_of("PAYMENT_TELEPORTED")

    with pytest.raises(ValueError):
        topic_of("nonsense")


def test_domains_match_the_specification():
    assert DOMAINS == (
        "transactions", "authorizations", "clearing", "settlements",
        "refunds", "disputes", "fraud-signals",
    )
    assert [topic_of(d) for d in DOMAINS] == [
        "payment.transactions",
        "payment.authorizations", "payment.clearing", "payment.settlements",
        "payment.refunds", "payment.disputes", "payment.fraud-signals",
    ]
    assert domain_of("AUTHENTICATION_FAILED") == "authorizations"
    assert domain_of("CAPTURE_COMPLETED") == "clearing"
    assert domain_of("REVERSAL_COMPLETED") == "refunds"
    assert domain_of("CHARGEBACK_REVERSED") == "disputes"


# ----------------------------- sampled validation ---------------------------

def test_sampled_validation_still_catches_early_and_late_problems(result):
    # Early events are always checked.
    early = deepcopy(result["events"])
    early[0]["payload"]["otp_code"] = "1"

    with pytest.raises(ValueError, match="schema"):
        validate_run(early, 0.01)

    # Lifecycle and linkage checks are never sampled.
    broken = [e for e in result["events"] if e["event_type"] != "CLEARING_ACCEPTED"]

    with pytest.raises(ValueError):
        validate_run(broken, 0.01)

    duplicate = deepcopy(result["events"])
    duplicate[-1]["event_id"] = duplicate[0]["event_id"]

    with pytest.raises(ValueError, match="Duplicate"):
        validate_run(duplicate, 0.01)


def test_sampled_validation_checks_fewer_events_deterministically(result):
    full = validate_run(result["events"])
    sampled = validate_run(result["events"], 0.1)

    assert full["schema_checked"] == len(result["events"])
    assert sampled["schema_checked"] < full["schema_checked"]
    assert validate_run(result["events"], 0.1) == sampled


@pytest.mark.parametrize("rate", [0, -0.1, 1.5, True, "1"])
def test_invalid_sample_rate(result, rate):
    with pytest.raises(ValueError, match="schema_sample_rate"):
        validate_run(result["events"], rate)


# ------------------------------------ CLI -----------------------------------

ARGS = ["--customers", "60", "--cards", "90", "--merchants", "20",
        "--transactions", "300"]


def test_cli_runs_and_reuses_the_world(tmp_path, capsys):
    assert main(["--out", str(tmp_path), *ARGS]) == 0
    assert "World created" in capsys.readouterr().out

    assert main(["--out", str(tmp_path), *ARGS, "--batch", "2", "--seed", "9"]) == 0
    assert "World reused" in capsys.readouterr().out

    for batch in ("001", "002"):
        assert (tmp_path / "historical" / "authorizations" / f"batch-{batch}.jsonl").is_file()
        assert (tmp_path / "runs" / f"batch-{batch}.json").is_file()

    assert (tmp_path / "world" / "manifest.json").is_file()


def test_cli_never_overwrites_a_batch(tmp_path, capsys):
    main(["--out", str(tmp_path), *ARGS])
    path = tmp_path / "historical" / "authorizations" / "batch-001.jsonl"
    before = path.read_bytes()
    capsys.readouterr()

    assert main(["--out", str(tmp_path), *ARGS, "--seed", "99"]) == 1
    assert "already exists" in capsys.readouterr().out
    assert path.read_bytes() == before


def test_an_unfinished_batch_can_be_rerun(tmp_path):
    main(["--out", str(tmp_path), *ARGS])
    (tmp_path / "runs" / "batch-001.json").unlink()  # as if it crashed before finishing

    assert main(["--out", str(tmp_path), *ARGS]) == 0


def test_cli_runs_several_batches_in_sequence(tmp_path, capsys):
    assert main(["--out", str(tmp_path), *ARGS, "--batches", "3"]) == 0
    out = capsys.readouterr().out

    assert out.count("batch 00") == 3

    summaries = [
        json.loads((tmp_path / "runs" / f"batch-00{n}.json").read_text())
        for n in (1, 2, 3)
    ]

    assert [s["settings"]["seed"] for s in summaries] == [42, 43, 44]
    assert [s["settings"]["batch"] for s in summaries] == [1, 2, 3]

    starts = [s["settings"]["as_of"] for s in summaries]

    assert starts == sorted(starts) and len(set(starts)) == 3


def test_batches_cover_consecutive_periods_with_distinct_ids(tmp_path):
    main(["--out", str(tmp_path), *ARGS, "--batches", "2"])

    one = read_lines(tmp_path / "historical" / "transactions" / "batch-001.jsonl")
    two = read_lines(tmp_path / "historical" / "transactions" / "batch-002.jsonl")

    assert {t["transaction_id"] for t in one}.isdisjoint(
        {t["transaction_id"] for t in two}
    )
    assert max(t["transaction_timestamp"] for t in one) < min(
        t["transaction_timestamp"] for t in two
    )


def test_a_batch_that_exists_stops_the_whole_command_before_any_work(tmp_path, capsys):
    main(["--out", str(tmp_path), *ARGS, "--batch", "2"])
    capsys.readouterr()

    assert main(["--out", str(tmp_path), *ARGS, "--batch", "1", "--batches", "3"]) == 1
    assert "batch 2 already exists" in capsys.readouterr().out
    assert not (tmp_path / "runs" / "batch-001.json").exists()
    assert not (tmp_path / "runs" / "batch-003.json").exists()


def test_batch_configs_step_seed_batch_and_window():
    base = RunConfig(transactions=10, seed=5, batch=4,
                     as_of=datetime(2027, 1, 1, tzinfo=timezone.utc))

    configs = batch_configs(base, 3)

    assert [c.batch for c in configs] == [4, 5, 6]
    assert [c.seed for c in configs] == [5, 6, 7]
    assert configs[1].as_of - configs[0].as_of == timedelta(days=90)
    assert batch_configs(base, 1) == [base]

    for bad in (0, -1, True, 1.5):
        with pytest.raises(ValueError):
            batch_configs(base, bad)

    with pytest.raises(ValueError, match="batch"):
        batch_configs(RunConfig(batch=999_998), 5)  # would pass batch 999999


def test_cli_schema_check_modes(tmp_path):
    assert main(["--out", str(tmp_path / "f"), *ARGS]) == 0
    assert main(["--out", str(tmp_path / "s"), *ARGS, "--schema-check", "sample"]) == 0

    full = json.loads((tmp_path / "f" / "runs" / "batch-001.json").read_text())
    sampled = json.loads((tmp_path / "s" / "runs" / "batch-001.json").read_text())

    assert full["validation"]["schema_checked"] == full["validation"]["events"]
    assert sampled["validation"]["schema_checked"] < full["validation"]["events"]
    assert full["files"] == sampled["files"]


def test_cli_refuses_a_different_world_without_regenerate(tmp_path, capsys):
    main(["--out", str(tmp_path), *ARGS])
    capsys.readouterr()

    different = ["--customers", "70", "--cards", "90", "--merchants", "20",
                 "--transactions", "300", "--batch", "2"]

    assert main(["--out", str(tmp_path), *different]) == 1
    assert "regenerate" in capsys.readouterr().out
    assert not (tmp_path / "runs" / "batch-002.json").exists()

    assert main(["--out", str(tmp_path), *different, "--regenerate-world"]) == 0


def test_batches_from_separate_commands_have_different_purchases(tmp_path):
    def purchases(batch):
        path = tmp_path / "historical" / "transactions" / f"batch-00{batch}.jsonl"
        rows = [json.loads(line) for line in path.read_text().splitlines()]
        return [(r["card_id"], r["amount_minor"], r["transaction_timestamp"]) for r in rows]

    for batch in ("1", "2"):
        assert main(["--out", str(tmp_path), *ARGS, "--batch", batch]) == 0

    assert not set(purchases(1)) & set(purchases(2))

    seeds = [json.loads((tmp_path / "runs" / f"batch-00{b}.json").read_text())["settings"]["seed"]
             for b in (1, 2)]
    assert seeds == [42, 43]


def test_cli_reuses_a_world_of_any_size_when_no_size_is_asked(tmp_path, capsys):
    # What the Airflow workflow runs: it knows the batch, not the world.
    assert main(["--out", str(tmp_path), *ARGS]) == 0
    capsys.readouterr()

    assert main(["--out", str(tmp_path), "--transactions", "300", "--batch", "2"]) == 0
    assert "World reused" in (out := capsys.readouterr().out) and "60 customers" in out


def test_cli_refuses_one_different_world_setting(tmp_path, capsys):
    main(["--out", str(tmp_path), *ARGS])
    capsys.readouterr()

    assert main(["--out", str(tmp_path), "--merchants", "21", "--transactions", "300",
                 "--batch", "2"]) == 1
    assert "regenerate" in capsys.readouterr().out


def test_cli_reports_a_damaged_world_manifest(tmp_path, capsys):
    main(["--out", str(tmp_path), *ARGS])
    (tmp_path / "world" / "manifest.json").write_text("{}")
    capsys.readouterr()

    assert main(["--out", str(tmp_path), "--transactions", "300", "--batch", "2"]) == 1
    assert "damaged" in capsys.readouterr().out


def test_cli_reports_bad_settings(tmp_path, capsys):
    assert main(["--out", str(tmp_path), *ARGS, "--fraud-rate", "2"]) == 1
    assert "error" in capsys.readouterr().out


def test_cli_accepts_an_as_of_time(tmp_path):
    assert main([
        "--out", str(tmp_path), *ARGS, "--as-of", "2027-02-01T00:00:00Z",
    ]) == 0

    summary = json.loads((tmp_path / "runs" / "batch-001.json").read_text())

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


def test_a_crash_while_writing_leaves_no_completion_marker(result, tmp_path, monkeypatch):
    import simulation.driver.writer as writer

    real = writer._write
    calls = {"n": 0}

    def flaky(path, records):
        calls["n"] += 1

        if calls["n"] == 4:
            raise OSError("disk full")

        return real(path, records)

    monkeypatch.setattr(writer, "_write", flaky)

    with pytest.raises(OSError):
        write_run(result, SMALL_RUN, tmp_path)

    assert not (tmp_path / "runs" / "batch-001.json").exists()

    monkeypatch.setattr(writer, "_write", real)

    # The partly written batch is simply written again.
    summary = write_run(result, SMALL_RUN, tmp_path)

    assert (tmp_path / "runs" / "batch-001.json").is_file()
    assert summary["files"]


def test_sampling_always_checks_the_first_events_of_each_type(result):
    events = deepcopy(result["events"])
    counts = {}
    target = None

    for index, event in enumerate(events):
        counts[event["event_type"]] = counts.get(event["event_type"], 0) + 1

        # A rare event type, late in the list and not on the sampling step.
        if (
            event["event_type"] in ("DISPUTE_OPENED", "REVERSAL_REQUESTED", "REFUND_REQUESTED")
            and counts[event["event_type"]] <= 5
            and index % 1000
        ):
            target = index

    assert target is not None

    events[target]["payload"]["otp_code"] = "1"

    with pytest.raises(ValueError, match="schema"):
        validate_run(events, 0.001)


# ---- a history that ends now ----

UNTIL = datetime(2026, 12, 31, 8, 0, tzinfo=timezone.utc)


@pytest.fixture(scope="module")
def history(tmp_path_factory):
    out = tmp_path_factory.mktemp("history")
    assert main(["--transactions", "300", "--batches", "2", "--until", UNTIL.isoformat(), "--out", str(out)]) == 0
    return out


def _rows(paths):
    return [json.loads(line) for path in paths for line in path.read_text(encoding="utf-8").splitlines()]


def test_all_batches_of_a_history_cover_the_same_days_before_its_end(history):
    for number in ("001", "002"):
        times = [datetime.fromisoformat(r["transaction_timestamp"])
                 for r in _rows([history / f"historical/transactions/batch-{number}.jsonl"])]
        assert UNTIL - timedelta(days=91) < min(times) < UNTIL - timedelta(days=80)
        assert UNTIL - timedelta(days=10) < max(times) <= UNTIL


def test_nothing_in_a_history_is_later_than_its_end_and_nothing_is_lost(history):
    known = [r for r in _rows((history / "historical").glob("*/batch-*.jsonl")) if "event_timestamp" in r]
    files = list((history / "waiting").glob("*/*.jsonl"))
    later = _rows(files)

    assert max(datetime.fromisoformat(r["event_timestamp"]) for r in known) <= UNTIL
    assert later and min(datetime.fromisoformat(r["due"]) for r in later) > UNTIL
    validate_run(known + [r["record"] for r in later])

    for path in files:
        for row in _rows([path]):
            india = datetime.fromisoformat(row["due"]) + timedelta(hours=5, minutes=30)
            assert path.parent.name == str(india.date())
            assert row["due"] == row["record"]["event_timestamp"]
            assert row["domain"] == domain_of(row["record"]["event_type"])


def test_the_waiting_files_belong_to_their_batch(history):
    listed = [key for path in (history / "runs").glob("*.json")
              for key in json.loads(path.read_text(encoding="utf-8"))["files"]]
    there = {p.relative_to(history).as_posix() for p in (history / "waiting").rglob("*.jsonl")}
    assert there == {key for key in listed if key.startswith("waiting/")}


def test_a_history_cannot_have_two_ends(tmp_path):
    with pytest.raises(SystemExit):
        main(["--until", "now", "--as-of", "2026-12-01", "--out", str(tmp_path)])
