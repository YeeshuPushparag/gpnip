"""parse_events, run by a real Spark on small examples."""
import json
import os
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

# Older versions of Spark have no VARIANT, so the checker cannot run there.
pytest.importorskip("pyspark", minversion="4.0", reason="needs requirements/spark.txt and Java")

if not (shutil.which("java") or os.environ.get("JAVA_HOME")):
    pytest.skip("needs Java 17 or 21", allow_module_level=True)

from pyspark.sql import SparkSession  # noqa: E402
from pyspark.testing import assertDataFrameEqual  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "databricks" / "src"))
from lakehouse.events import FIELDS, parse_events  # noqa: E402

GOOD = {
    "event_id": "e1", "transaction_id": "t1", "correlation_id": "c1",
    "event_type": "AUTHORIZATION_APPROVED", "event_timestamp": "2026-12-01T10:00:00+00:00",
    "event_sequence": 1, "schema_version": "1.0", "source_system": "payment_switch",
    "payload": {"requested_amount": "125.50", "currency_code": "USD"},
}


@pytest.fixture(scope="module")
def spark(tmp_path_factory):
    session = (
        SparkSession.builder.master("local[1]")
        .config("spark.ui.enabled", "false")
        .config("spark.sql.shuffle.partitions", "1")
        .config("spark.sql.session.timeZone", "UTC")
        .config("spark.sql.warehouse.dir", str(tmp_path_factory.mktemp("warehouse")))
        .getOrCreate()
    )
    yield session
    session.stop()


def bronze(spark, *rows):
    return spark.createDataFrame(list(rows), "key string, value string")


def changed(**changes):
    event = {**GOOD, **changes}
    return json.dumps({name: value for name, value in event.items() if value is not None})


def test_a_good_event_gets_its_columns(spark):
    found = parse_events(bronze(spark, ("t1", changed()))).selectExpr(
        "event_id", "transaction_id", "event_type", "event_timestamp", "event_sequence",
        "variant_get(payload, '$.requested_amount', 'string') AS amount", "problem",
    )
    expected = spark.createDataFrame(
        [("e1", "t1", "AUTHORIZATION_APPROVED", datetime(2026, 12, 1, 10, tzinfo=timezone.utc), 1, "125.50", None)],
        "event_id string, transaction_id string, event_type string, event_timestamp timestamp, "
        "event_sequence int, amount string, problem string",
    )
    assertDataFrameEqual(found, expected)


@pytest.mark.parametrize("key, value, problem", [
    ("t1", "{broken", "not valid JSON"),
    ("t1", None, "not valid JSON"),
    ("t1", changed(event_id=None), "no event_id"),
    ("t1", changed(transaction_id=None), "no transaction_id"),
    ("t2", changed(), "key is not the transaction_id"),
    ("t1", changed(event_type=None), "no event_type"),
    ("t1", changed(event_timestamp="yesterday"), "bad event_timestamp"),
    ("t1", changed(event_sequence=0), "bad event_sequence"),
    ("t1", changed(event_sequence="one"), "bad event_sequence"),
    ("t1", changed(payload=None), "no payload"),
])
def test_a_broken_event_gets_the_name_of_its_problem(spark, key, value, problem):
    assert parse_events(bronze(spark, (key, value))).first().problem == problem


def test_no_event_is_dropped_and_the_original_text_stays(spark):
    rows = [("t1", changed()), ("t1", "{broken"), ("t2", changed())]
    found = parse_events(bronze(spark, *rows))
    assert [(r.key, r.value) for r in found.collect()] == rows
    assert found.columns == ["key", "value", *FIELDS, "problem"]


def test_every_example_event_is_good(spark):
    events = json.loads((ROOT / "schemas" / "events" / "payment-events.example.json").read_text(encoding="utf-8"))
    assert events
    rows = [(e["transaction_id"], json.dumps(e)) for e in events]
    assert parse_events(bronze(spark, *rows)).where("problem IS NOT NULL").count() == 0
