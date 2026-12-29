"""The live pipeline: Kafka events by the second, and the history of every customer."""
from pyspark import pipelines as dp
from pyspark.sql import functions as F

# Set in databricks.yml and passed on by resources/pipeline.yml.
BROKERS = spark.conf.get("gpnip.kafka_brokers")

TOPICS = ",".join([
    "payment.authorizations", "payment.clearing", "payment.settlements",
    "payment.refunds", "payment.disputes", "payment.fraud-signals",
])


@dp.table(
    name="gpnip.realtime.events_raw",
    comment="Live events from Kafka, exactly as they arrived",
)
def events_raw():
    return (
        spark.readStream.format("kafka")
        .option("kafka.bootstrap.servers", BROKERS)
        .option("databricks.serviceCredential", "gpnip_kafka")
        .option("subscribe", TOPICS)
        .option("startingOffsets", "latest")
        .load()
        .select(
            F.col("key").cast("string").alias("key"),
            F.col("value").cast("string").alias("value"),
            "topic", "partition", "offset",
            F.col("timestamp").alias("published_at"),
            F.current_timestamp().alias("_ingested_at"),
        )
    )


MUST_HAVE = {
    "has_event_id": "event_id IS NOT NULL",
    "has_transaction_id": "transaction_id IS NOT NULL",
    "has_event_type": "event_type IS NOT NULL",
    "has_event_time": "event_timestamp IS NOT NULL",
    "has_payload": "payload IS NOT NULL",
}


@dp.temporary_view(name="events_opened")
@dp.expect_all_or_drop(MUST_HAVE)
@dp.expect("known_schema_version", "schema_version IN ('1.0', '1.1')")
def events_opened():
    event = F.expr("try_parse_json(value)")
    return (
        spark.readStream.table("gpnip.realtime.events_raw")
        .withColumn("event", event)
        .select(
            F.expr("try_variant_get(event, '$.event_id', 'string')").alias("event_id"),
            F.expr("try_variant_get(event, '$.transaction_id', 'string')").alias("transaction_id"),
            F.expr("try_variant_get(event, '$.event_type', 'string')").alias("event_type"),
            F.expr("try_variant_get(event, '$.event_timestamp', 'timestamp')").alias("event_timestamp"),
            F.expr("try_variant_get(event, '$.schema_version', 'string')").alias("schema_version"),
            F.expr("try_variant_get(event, '$.payload', 'variant')").alias("payload"),
            "published_at", "_ingested_at",
        )
    )


# The dead-letter table: what the rules above drop is kept here with the reason.
@dp.table(
    name="gpnip.realtime.events_broken",
    comment="Live events that break a rule, with the original text and the reason",
)
def events_broken():
    opened = spark.readStream.table("gpnip.realtime.events_raw").withColumn("event", F.expr("try_parse_json(value)"))

    return (
        opened
        .withColumn("problem", F.expr("""
            CASE
              WHEN event IS NULL                                                       THEN 'not valid JSON'
              WHEN try_variant_get(event, '$.event_id', 'string') IS NULL              THEN 'no event_id'
              WHEN try_variant_get(event, '$.transaction_id', 'string') IS NULL        THEN 'no transaction_id'
              WHEN try_variant_get(event, '$.event_type', 'string') IS NULL            THEN 'no event_type'
              WHEN try_variant_get(event, '$.event_timestamp', 'timestamp') IS NULL    THEN 'bad event_timestamp'
              WHEN try_variant_get(event, '$.payload', 'variant') IS NULL              THEN 'no payload'
            END
        """))
        .where("problem IS NOT NULL")
        .select("problem", "key", "value", "topic", "partition", "offset", "published_at", "_ingested_at")
    )


@dp.table(
    name="gpnip.realtime.events",
    comment="Good live events, each one once",
)
def events():
    return (
        spark.readStream.table("events_opened")
        .withWatermark("published_at", "10 minutes")
        .dropDuplicatesWithinWatermark(["event_id"])
    )


@dp.materialized_view(
    name="gpnip.realtime.payments_per_minute",
    comment="Live results, one row per minute",
    spark_conf={"pipelines.trigger.interval": "30 seconds"},
)
def payments_per_minute():
    return spark.sql("""
        SELECT
          date_trunc('minute', e.published_at)                    AS minute,
          count(*)                                                AS events,
          count_if(e.event_type = 'AUTHORIZATION_APPROVED')       AS approved,
          count_if(e.event_type = 'AUTHORIZATION_DECLINED')       AS declined,
          count_if(e.event_type = 'FRAUD_SIGNAL_RAISED')          AS fraud_signals,
          round(sum(
            CASE WHEN e.event_type = 'AUTHORIZATION_APPROVED'
                 THEN e.payload:requested_amount::DECIMAL(18,3) * c.usd_rate
            END), 2)                                              AS approved_usd,
          round(avg(unix_millis(e._ingested_at)
                  - unix_millis(e.published_at)) / 1000, 1)       AS average_delay_seconds
        FROM gpnip.realtime.events AS e
        LEFT JOIN gpnip.reference.currencies AS c
          ON e.payload:currency_code::STRING = c.currency_code
        GROUP BY date_trunc('minute', e.published_at)
    """)


@dp.temporary_view(name="customer_changes")
def customer_changes():
    return (
        spark.readStream
        .option("skipChangeCommits", "true")
        .table("gpnip.bronze.customer_changes")
    )


dp.create_streaming_table(
    name="gpnip.silver.customer_history",
    comment="Every version of every customer (SCD type 2)",
)

dp.create_auto_cdc_flow(
    target="gpnip.silver.customer_history",
    source="customer_changes",
    keys=["customer_id"],
    sequence_by=F.col("changed_at"),
    apply_as_deletes=F.expr("operation = 'DELETE'"),
    except_column_list=["operation", "changed_at"],
    stored_as_scd_type=2,
)
