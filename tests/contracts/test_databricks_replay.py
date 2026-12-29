"""Broken events: repaired, sent through again, and every one of them accounted for.

Runs the real notebook 08_replay on a local Spark, with events that producers.damage broke.
"""
import json
import os
import re
import shutil
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "databricks" / "src"))
from lakehouse.replay import event_id_in, repair  # noqa: E402
from producers.batch import Batch, Event  # noqa: E402
from producers.damage import KINDS, TOPIC, damage  # noqa: E402

NOTEBOOKS = ROOT / "databricks" / "notebooks"


def settlements(count):
    for n in range(1, count + 1):
        time = datetime(2026, 12, 1, 10, n, 3, 0 if n % 2 else 123456, tzinfo=timezone.utc)
        body = {"event_id": f"e{n}", "transaction_id": f"t{n}", "correlation_id": f"c{n}",
                "event_type": "SETTLEMENT_COMPLETED", "event_timestamp": time.isoformat(), "event_sequence": 4,
                "schema_version": "1.0", "source_system": "settlement_service",
                "payload": {"settlement_amount": "10.00", "settlement_timestamp": time.isoformat()}}
        value = json.dumps(body, sort_keys=True, separators=(",", ":")).encode()
        yield Event(TOPIC, f"t{n}", value, f"e{n}", "SETTLEMENT_COMPLETED", time)


@pytest.mark.parametrize("number", range(1, 5))
def test_a_repaired_event_is_exactly_the_original_again(number):
    event = list(settlements(4))[number - 1]
    results = [repair(kind(event).key, kind(event).value.decode()) for kind in KINDS]

    assert results == [(event.key, event.value.decode())] * 3 + [None]
    assert repair(event.key, event.value.decode()) is None, "a good event needs no repair"


@pytest.mark.parametrize("value", [None, "", "{broken", "[]", "7", "{}"])
def test_what_cannot_be_repaired_is_left_alone(value):
    assert repair(None, value) is None


def test_a_cut_off_event_still_tells_its_id():
    event = next(settlements(1))
    assert event_id_in(KINDS[3](event).value.decode()) == "e1"
    assert event_id_in(None) is event_id_in("{}") is None


# --- the notebook, run by a real Spark ------------------------------------------------

@pytest.fixture(scope="module")
def spark(tmp_path_factory):
    pytest.importorskip("pyspark", minversion="4.0", reason="needs requirements/spark.txt and Java")

    if not (shutil.which("java") or os.environ.get("JAVA_HOME")):
        pytest.skip("needs Java 17 or 21")

    from pyspark.sql import SparkSession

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


class Local:
    """The session, but gpnip.silver.events is silver.events: a local Spark has no catalogs."""

    def __init__(self, session):
        self.session = session

    def __getattr__(self, name):
        return getattr(self.session, name)

    def table(self, name):
        return self.session.table(name.replace("gpnip.", ""))

    def sql(self, query):
        return self.session.sql(query.replace("gpnip.", ""))


def cells(name):
    text = (NOTEBOOKS / name).read_text(encoding="utf-8")
    return [c.strip() for c in text.split("# COMMAND ----------")]


def view():
    """The view monitoring.broken_events, as 02_events creates it."""
    sql = "\n".join(line.removeprefix("# MAGIC").removeprefix(" ")
                    for cell in cells("silver/02_events.py") for line in cell.split("\n") if line.startswith("# MAGIC"))
    return re.search(r"CREATE OR REPLACE VIEW gpnip\.monitoring\.broken_events.*?;", sql, re.S).group(0).rstrip(";")


def test_repair_and_replay_from_kafka_to_silver(spark, monkeypatch):
    from pyspark.sql import DataFrameWriter

    from lakehouse.events import parse_events
    from lakehouse.topics import DOMAINS, bronze_table

    local = Local(spark)
    save = DataFrameWriter.saveAsTable
    monkeypatch.setattr(DataFrameWriter, "saveAsTable",
                        lambda self, name, **options: save(self, name.replace("gpnip.", ""), **options))
    monkeypatch.chdir(NOTEBOOKS)

    for schema in ("bronze", "silver", "monitoring"):
        spark.sql(f"CREATE SCHEMA {schema}")

    for domain in DOMAINS:
        local.sql(f"""CREATE TABLE {bronze_table(domain)} (key STRING, value STRING, batch STRING, topic STRING,
                      partition INT, offset BIGINT, published_at TIMESTAMP, _ingested_at TIMESTAMP) USING parquet""")

    spark.sql("CREATE TABLE silver.events (event_id STRING) USING parquet")
    spark.sql("""CREATE TABLE silver.events_quarantine (problem STRING, key STRING, value STRING, batch STRING,
                 topic STRING, partition INT, offset BIGINT) USING parquet""")
    spark.sql("CREATE TABLE silver.events_replayed (value_hash STRING, how STRING, replayed_at TIMESTAMP) USING parquet")
    local.sql(view())

    def silver():
        """What 02_events does, without its MERGE."""
        rows = parse_events(spark.table("bronze.settlements_raw"))
        spark.createDataFrame(rows.where("problem IS NULL").select("event_id").distinct().collect(), "event_id string") \
            .write.mode("overwrite").insertInto("silver.events")
        broken = rows.where("problem IS NOT NULL").select("problem", "key", "value", "batch", "topic", "partition", "offset")
        spark.createDataFrame(broken.collect(), broken.schema).write.mode("overwrite").insertInto("silver.events_quarantine")

    def send(events, first_offset):
        rows = [(e.key, e.value.decode(), "13", e.topic, 0, first_offset + n) for n, e in enumerate(events)]
        spark.createDataFrame(rows, "key string, value string, batch string, topic string, partition int, offset bigint") \
            .selectExpr("*", "current_timestamp()", "current_timestamp()").write.insertInto("bronze.settlements_raw")
        silver()

    def replay():
        scope = {"spark": local}
        for cell in cells("08_replay.py"):
            if "# MAGIC" not in cell:
                exec(cell, scope)
        silver()

    def state():
        found = Counter(row.status for row in spark.table("monitoring.broken_events").collect())
        return spark.table("silver.events").count(), dict(found)

    def lost():
        """The check 'no event was lost', as 03_checks counts it."""
        distinct = "count(DISTINCT struct(key, value))"
        return spark.sql(f"""SELECT (SELECT {distinct} FROM bronze.settlements_raw)
            - (SELECT count(*) FROM silver.events) - (SELECT {distinct} FROM silver.events_quarantine)""").first()[0]

    batch = Batch(13, {TOPIC: 20}, {})
    send(damage(settlements(20), batch, 8), 0)
    assert (state(), lost()) == ((12, {"waiting": 8}), 0)

    replay()
    assert (state(), lost()) == ((18, {"repaired": 6, "waiting": 2}), 0)

    replay()
    assert (state(), lost()) == ((18, {"repaired": 6, "waiting": 2}), 0), "a second replay changes nothing"

    send(settlements(20), 20)
    replay()
    assert (state(), lost()) == ((20, {"repaired": 6, "published again": 2}), 0)
