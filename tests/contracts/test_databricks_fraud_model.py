"""The fraud model of the Databricks bundle: limits, comparison, and no look into the future."""
import os
import re
import shutil
import sys
from pathlib import Path

import pytest

pytest.importorskip("sklearn", minversion="1.6", reason="needs requirements/ml.txt")
pytest.importorskip("pandas", minversion="2.2", reason="needs requirements/ml.txt")

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "databricks" / "src"))
from lakehouse.fraud import (  # noqa: E402
    FEATURES, NUMBERS, SETTINGS, answers, choose_limits, is_better, learned_already, measure, new_model, prepare, scores,
    split_by_source, split_by_time,
)

NOTEBOOK = (ROOT / "databricks" / "notebooks" / "fraud" / "02_features.py").read_text(encoding="utf-8")


def payments(count=3000, seed=1):
    """Small payments, where a card with many payments in an hour is a fraud."""
    rng = np.random.default_rng(seed)
    fraud = rng.random(count) < 0.1
    table = pd.DataFrame({name: rng.random(count) for name in NUMBERS})
    table["payments_1h"] = np.where(fraud, rng.integers(5, 9, count), rng.integers(1, 3, count))
    table["minutes_since_last"] = np.where(rng.random(count) < 0.2, np.nan, 50.0)
    table["merchant_category"] = rng.choice(["AIRLINES", "FUEL"], count)
    table["channel"] = rng.choice(["POS", "ECOMMERCE"], count)
    table["is_fraud"] = fraud
    table["transaction_timestamp"] = pd.Timestamp("2026-10-01") + pd.to_timedelta(np.arange(count), "min")
    return prepare(table)


def test_the_parts_follow_each_other_in_time_and_lose_nothing():
    table = payments()
    train, check, test, learned_until = split_by_time(table)
    when = "transaction_timestamp"

    assert len(train) + len(check) + len(test) == len(table)
    assert train[when].max() < check[when].min() <= check[when].max() < test[when].min()
    assert check[when].max() < learned_until <= test[when].min()


def test_live_payments_are_in_every_part():
    # The live payments are a few hours after 90 days of history: one split would put them all in the test.
    history, live = payments(3000), payments(500, seed=2)
    history["transaction_id"] = [f"txn-b020-{n:09d}" for n in range(len(history))]
    live["transaction_id"] = [f"txn-b1001-{n:09d}" for n in range(len(live))]
    live["transaction_timestamp"] += pd.Timedelta(days=90)

    *parts, learned_until = split_by_source(pd.concat([history, live]))

    shares = [part["transaction_id"].str.startswith("txn-b1001").sum() for part in parts]
    assert shares == [300, 100, 100] and sum(len(part) for part in parts) == 3500
    assert set(learned_until) == {"history", "live"} and learned_until["live"] > learned_until["history"]
    assert set(split_by_source(history)[3]) == {"history"}


def test_a_payment_knows_whether_the_model_learned_from_it():
    old = learned_already({"learned_until": "2026-12-12 00:00:00"})
    assert "THEN false ELSE f.transaction_timestamp < TIMESTAMP '2026-12-12 00:00:00'" in old
    new = learned_already({"learned_until_history": "2026-12-12 00:00:00", "learned_until_live": "2026-12-31 07:00:00"})
    assert "THEN f.transaction_timestamp < TIMESTAMP '2026-12-31 07:00:00' ELSE" in new


def test_the_model_learns_and_meets_an_unknown_category():
    train, _, test, _ = split_by_time(payments())
    model = new_model().fit(train[FEATURES], train["is_fraud"])

    found = scores(model, test.assign(merchant_category="NEVER_SEEN"))

    assert ((found >= 0.5) == test["is_fraud"]).mean() > 0.95


def test_the_model_learns_the_analysts_last_word():
    table = pd.DataFrame({
        "is_fraud": [True, True, False, False, True],
        "fraud_status": [None, "NOT_FRAUD", "FRAUD", "UNDER_REVIEW", "UNDER_REVIEW"],
    })
    answer, decided = answers(table)
    assert list(answer) == [True, False, True, False, True] and list(decided) == [False, True, True, False, False]


def test_the_training_uses_decisions_and_the_test_the_true_answers():
    text = (ROOT / "databricks" / "notebooks" / "fraud" / "03_train.py").read_text(encoding="utf-8")
    assert 'fit(train[FEATURES], train["answer"])' in text and 'choose_limits(check["answer"]' in text
    assert text.count('measure(\n        test["is_fraud"]') + text.count('measure(test["is_fraud"]') == 2
    assert 'test["answer"]' not in text


def test_the_same_payments_always_give_the_same_model():
    train, _, test, _ = split_by_time(payments(20000))
    one, two = (new_model(SETTINGS | {"random_state": seed}).fit(train[FEATURES], train["is_fraud"]) for seed in (1, 2))
    assert (scores(one, test) == scores(two, test)).all()


def test_the_model_sees_only_its_features():
    columns = set(re.findall(r"AS (\w+)", NOTEBOOK)) | {"merchant_category", "channel", "is_cross_border"}

    assert set(FEATURES) <= columns
    assert not {"is_fraud", "fraud_scenario", "flagged_by_rules", "fraud_score"} & set(FEATURES)


def test_the_limits():
    truth = np.array([0, 0, 0, 0, 1, 0, 0, 1, 1, 1, 1])
    score = np.array([0.01, 0.02, 0.03, 0.1, 0.2, 0.25, 0.3, 0.7, 0.8, 0.9, 0.95])

    block, challenge = choose_limits(truth, score, wanted_recall=0.95)

    assert (block, challenge) == (0.7, 0.2)
    found = measure(truth, score, block, challenge)
    assert (found["block_precision"], found["block_recall"], found["challenge_recall"]) == (1.0, 0.8, 1.0)


def test_challenge_never_starts_above_block():
    block, challenge = choose_limits(np.array([0, 1, 0, 1]), np.array([0.1, 0.2, 0.3, 0.9]), wanted_recall=0.4)
    assert challenge <= block


@pytest.mark.parametrize("new, champion, expected", [
    (0.90, None, True), (0.95, 0.90, True), (0.90, 0.90, False), (0.9005, 0.90, False), (0.80, 0.90, False),
])
def test_only_a_clearly_better_model_becomes_the_champion(new, champion, expected):
    old = None if champion is None else {"average_precision": champion}
    assert is_better({"average_precision": new}, old) is expected


# --- the features, run by a real Spark ----------------------------------------------

def feature_query():
    """The clues of the payments that have none yet; here that is every payment."""
    sql = "\n".join(line.removeprefix("# MAGIC").removeprefix(" ") for line in NOTEBOOK.split("\n"))
    query = sql.split("TEMP VIEW new_clues AS\n")[1].split(";")[0]
    return query.replace("gpnip.silver.transactions", "transactions").replace("gpnip.ml.payment_features", "no_clues")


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


def features(spark, *rows):
    (
        spark.createDataFrame(
            [(f"t{n}", *row) for n, row in enumerate(rows, 1)],
            "transaction_id string, time string, card_id string, merchant_id string, amount double, country string",
        ).selectExpr(
            "transaction_id", "CAST(time AS TIMESTAMP) AS transaction_timestamp", "card_id", "merchant_id",
            "CAST(amount AS DECIMAL(18,3)) AS amount", "country AS merchant_country_code",
            "'FUEL' AS merchant_category", "'POS' AS channel", "false AS is_cross_border",
        ).createOrReplaceTempView("transactions")
    )
    spark.createDataFrame([], "transaction_id string").createOrReplaceTempView("no_clues")
    return {row.transaction_id: row for row in spark.sql(feature_query()).collect()}


FIRST = ("2026-12-01 10:00:00", "card1", "shop1", 5.0, "IN")
SECOND = ("2026-12-01 10:10:00", "card1", "shop1", 3.0, "IN")
OTHER_CARD = ("2026-12-01 10:11:00", "card2", "shop1", 9.0, "IN")
ABROAD = ("2026-12-01 10:50:00", "card1", "shop2", 700.0, "DE")
LATER = ("2026-12-01 11:30:00", "card1", "shop3", 10.0, "DE")


def test_the_clues_of_a_card(spark):
    found = features(spark, FIRST, SECOND, OTHER_CARD, ABROAD, LATER)

    third = found["t4"]
    assert (third.payments_1h, third.merchants_1h, third.countries_2h, third.same_shop_15m) == (3, 2, 2, 1)
    assert (third.amount_1h, third.smallest_1h, third.minutes_since_last) == (708.0, 3.0, 40.0)
    assert found["t2"].same_shop_15m == 2
    assert (found["t3"].payments_1h, found["t3"].minutes_since_last) == (1, None)
    assert found["t5"].payments_1h == 2


def test_a_later_payment_never_changes_the_clues_of_an_earlier_one(spark):
    before = features(spark, FIRST, SECOND)
    after = features(spark, FIRST, SECOND, ABROAD, LATER)

    assert [after["t1"], after["t2"]] == [before["t1"], before["t2"]]
