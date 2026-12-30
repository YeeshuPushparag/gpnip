"""Live fraud rules: an alarm while an attack is still going on.

A rule sees only fast attacks, with several payments of one card within minutes. The quiet ones,
with one large payment, are found by the fraud model at night.
"""
import pandas as pd
from pyspark import pipelines as dp
from pyspark.sql import functions as F
from pyspark.sql.streaming import StatefulProcessor

BROKERS = spark.conf.get("gpnip.kafka_brokers")

PURCHASE = """
    transaction_id STRING, transaction_timestamp TIMESTAMP, customer_id STRING, card_id STRING,
    merchant_id STRING, merchant_category STRING, merchant_country_code STRING, channel STRING,
    amount_minor BIGINT, currency_exponent INT, currency_code STRING, is_cross_border BOOLEAN
"""


@dp.table(
    name="gpnip.realtime.purchases",
    comment="Live purchases from Kafka with their card, each one once",
)
@dp.expect_all_or_drop({
    "has_transaction_id": "transaction_id IS NOT NULL",
    "has_card_id": "card_id IS NOT NULL",
    "has_time": "transaction_timestamp IS NOT NULL",
    "has_amount": "amount > 0",
})
def purchases():
    return (
        spark.readStream.format("kafka")
        .option("kafka.bootstrap.servers", BROKERS)
        .option("databricks.serviceCredential", "gpnip_kafka")
        .option("subscribe", "payment.transactions")
        .option("startingOffsets", "latest")
        .load()
        .select(
            F.from_json(F.col("value").cast("string"), PURCHASE).alias("purchase"),
            F.col("timestamp").alias("published_at"),
            F.current_timestamp().alias("_ingested_at"),
        )
        .select("purchase.*", "published_at", "_ingested_at")
        .withColumn("amount", F.expr("amount_minor / power(10, currency_exponent)"))
        .drop("amount_minor", "currency_exponent")
        .withWatermark("published_at", "10 minutes")
        .dropDuplicatesWithinWatermark(["transaction_id"])
    )


class CardWatcher(StatefulProcessor):
    """Remembers the last payments of one card and raises one alarm for each attack."""

    WINDOW_MS = 10 * 60 * 1000   # how far back a rule looks
    QUIET_MS = 60 * 60 * 1000    # after an alarm no second one; and when to forget a quiet card
    MANY = 5                     # payments of one card, in any shops
    TINY_MANY = 3                # tiny payments of one card in one shop: a thief tests the card
    TINY = 5.0                   # in the currency of the shop

    @classmethod
    def judge(cls, recent, alarm_ms, payment):
        """(payments to remember, the rule that is broken or None) after a new payment.

        A payment is (time in milliseconds, shop, amount).
        """
        now, shop, _ = payment
        recent = [p for p in recent if p[0] > now - cls.WINDOW_MS] + [payment]

        if alarm_ms is not None and now <= alarm_ms + cls.QUIET_MS:
            return recent, None

        if sum(p[1] == shop and p[2] <= cls.TINY for p in recent) >= cls.TINY_MANY:
            return recent, "CARD_TESTING"

        return recent, "MANY_PAYMENTS" if len(recent) >= cls.MANY else None

    def init(self, handle):
        self.handle = handle
        self.recent = handle.getListState("recent", "paid_ms LONG, merchant_id STRING, amount DOUBLE")
        self.alarm = handle.getValueState("alarm", "alarm_ms LONG")

    def handleInputRows(self, key, rows, timerValues):
        recent = [tuple(row) for row in self.recent.get()]
        alarm_ms = self.alarm.get()[0] if self.alarm.exists() else None
        found = []

        for row in pd.concat(rows).sort_values("paid_ms").itertuples():
            recent, rule = self.judge(recent, alarm_ms, (int(row.paid_ms), row.merchant_id, float(row.amount)))

            if rule:
                alarm_ms = int(row.paid_ms)
                found.append({
                    "card_id": key[0], "rule": rule, "transaction_id": row.transaction_id,
                    "alarm_ms": alarm_ms, "published_at": row.published_at, "payments": len(recent),
                    "shops": len({p[1] for p in recent}), "smallest": min(p[2] for p in recent),
                    "largest": max(p[2] for p in recent),
                })

        self.recent.put(recent)

        if alarm_ms is not None:
            self.alarm.update((alarm_ms,))

        for timer in list(self.handle.listTimers()):
            self.handle.deleteTimer(timer)

        self.handle.registerTimer(recent[-1][0] + self.QUIET_MS)

        if found:
            yield pd.DataFrame(found)

    def handleExpiredTimer(self, key, timerValues, expiredTimerInfo):
        """The card was quiet for an hour: forget it, or the memory would grow without an end."""
        self.recent.clear()
        self.alarm.clear()
        return iter(())

    def close(self):
        pass


@dp.table(
    name="gpnip.realtime.fraud_alerts",
    comment="Live alarms: one for each attack, at the payment that broke a rule",
)
def fraud_alerts():
    return (
        spark.readStream.table("gpnip.realtime.purchases")
        .select(
            "card_id", "transaction_id", "merchant_id", F.col("amount").cast("double").alias("amount"),
            "transaction_timestamp", F.unix_millis("transaction_timestamp").alias("paid_ms"), "published_at",
        )
        .withWatermark("transaction_timestamp", "2 minutes")
        .groupBy("card_id")
        .transformWithStateInPandas(
            CardWatcher(),
            outputStructType="card_id STRING, rule STRING, transaction_id STRING, alarm_ms LONG, "
                             "published_at TIMESTAMP, payments INT, shops INT, smallest DOUBLE, largest DOUBLE",
            outputMode="Append",
            timeMode="EventTime",
        )
        .withColumn("alarm_at", F.expr("timestamp_millis(alarm_ms)"))
        .withColumn("found_at", F.current_timestamp())
        .drop("alarm_ms")
    )
