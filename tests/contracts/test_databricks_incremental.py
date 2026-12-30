"""Calculating only what is new gives the same as calculating everything at once.

Plain Spark has no MERGE and not Databricks' short way to write payload:field::TYPE, so the queries
are taken from the notebooks, that way is translated, and the merge is done by hand.
"""
import os
import re
import shutil
import sys
from pathlib import Path

import pytest

# Older versions of Spark have no VARIANT.
pytest.importorskip("pyspark", minversion="4.0", reason="needs requirements/spark.txt and Java")

if not (shutil.which("java") or os.environ.get("JAVA_HOME")):
    pytest.skip("needs Java 17 or 21", allow_module_level=True)

from pyspark.sql import SparkSession  # noqa: E402
from pyspark.sql import functions as F  # noqa: E402

from simulation.run import main as generate  # noqa: E402

BUNDLE = Path(__file__).resolve().parents[2] / "databricks"
sys.path.insert(0, str(BUNDLE / "src"))
from lakehouse.events import parse_events  # noqa: E402
from lakehouse.topics import DOMAINS  # noqa: E402


@pytest.fixture(scope="module")
def spark(tmp_path_factory):
    session = (
        SparkSession.builder.master("local[2]")
        .config("spark.ui.enabled", "false")
        .config("spark.sql.shuffle.partitions", "4")
        .config("spark.sql.session.timeZone", "UTC")
        .config("spark.sql.warehouse.dir", str(tmp_path_factory.mktemp("warehouse")))
        .getOrCreate()
    )
    yield session
    session.stop()


@pytest.fixture(scope="module")
def data(spark, tmp_path_factory):
    out = tmp_path_factory.mktemp("data")
    generate(["--transactions", "4000", "--customers", "300", "--cards", "400", "--fraud-rate", "0.1", "--out", str(out)])
    (spark.read.json(str(out / "historical/transactions"))
     .withColumn("amount", F.expr("CAST(amount_minor / 100 AS DECIMAL(18,3))"))
     .withColumn("transaction_timestamp", F.to_timestamp("transaction_timestamp"))
     .cache().createOrReplaceTempView("transactions"))
    files = [str(out / "historical" / domain) for domain in DOMAINS]
    raw = spark.read.text(files).withColumn("key", F.get_json_object("value", "$.transaction_id"))
    parse_events(raw).cache().createOrReplaceTempView("all_events")


def notebook(name):
    lines = (BUNDLE / "notebooks" / f"{name}.py").read_text(encoding="utf-8").split("\n")
    return "\n".join(re.sub(r"^# MAGIC ?", "", line) for line in lines)


def merge(spark, new, old):
    """What MERGE by transaction_id does: replace the known rows, add the others."""
    rest = old.join(new.select("transaction_id"), "transaction_id", "left_anti")
    return new.unionByName(rest)


def same(a, b):
    assert a.count() == b.count() > 0
    assert a.select(b.columns).exceptAll(b).count() == b.exceptAll(a.select(b.columns)).count() == 0


@pytest.mark.parametrize("known", [
    # The newest are new, as every night; and a tenth arrives late, between older ones.
    "transaction_timestamp < (SELECT percentile_approx(transaction_timestamp, 0.95) FROM transactions)",
    "abs(hash(transaction_id)) % 10 <> 0",
])
def test_the_clues(spark, data, known):
    query = notebook("fraud/02_features").split("TEMP VIEW new_clues AS\n")[1].split(";")[0]

    def clues(payments, table):
        text = query.replace("gpnip.silver.transactions", payments).replace("gpnip.ml.payment_features", table)
        return spark.sql(text).localCheckpoint()

    spark.createDataFrame([], "transaction_id STRING").createOrReplaceTempView("nothing")
    everything = clues("transactions", "nothing")
    spark.sql(f"SELECT * FROM transactions WHERE {known}").createOrReplaceTempView("known")
    before = clues("known", "nothing")
    before.createOrReplaceTempView("before")
    new = clues("transactions", "before")

    assert new.count() < everything.count()
    same(merge(spark, new, before), everything)


def test_the_payments(spark, data):
    text = notebook("silver/04_payments")
    query = text.split("USING (\n")[1].split(") AS s\n    ON t.transaction_id")[0]
    query = re.sub(r"payload:(\w+)::(\w+(?:\(\d+,\d+\))?)", r"try_variant_get(payload, '$.\1', '\2')", query)
    payment = "coalesce(try_variant_get(payload, '$.original_transaction_id', 'string'), transaction_id) AS payment_id"

    def payments(events, changed):
        spark.sql(changed).createOrReplaceTempView("changed")
        full = query.replace("gpnip.silver.events", events).replace("gpnip.silver.transactions", "transactions")
        return spark.sql(full).localCheckpoint()

    # The first half of all events, and then the rest: settlements, refunds and disputes of known payments.
    middle = "(SELECT percentile_approx(event_timestamp, 0.5) FROM all_events)"
    spark.sql(f"SELECT * FROM all_events WHERE event_timestamp < {middle}").cache().createOrReplaceTempView("first_events")
    every = "SELECT transaction_id AS payment_id FROM transactions"
    before = payments("first_events", every)
    new = payments("all_events", f"SELECT {payment} FROM all_events WHERE event_timestamp >= {middle}")
    everything = payments("all_events", every)

    assert {"SETTLED", "DECLINED", "NO_EVENTS"} <= {r[0] for r in before.select("payment_status").distinct().collect()}
    assert everything.where("payment_status = 'NO_EVENTS'").count() == 0
    same(merge(spark, new, before), everything)
