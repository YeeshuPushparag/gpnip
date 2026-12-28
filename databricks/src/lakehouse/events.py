"""Open and check the JSON of payment events."""
from pyspark.sql import functions as F

FIELDS = {
    "event_id": "string", "transaction_id": "string", "correlation_id": "string",
    "event_type": "string", "event_timestamp": "timestamp", "event_sequence": "int",
    "schema_version": "string", "source_system": "string", "payload": "variant",
}


def parse_events(bronze):
    """Open the JSON of Bronze events and name the problem of every broken one."""
    opened = bronze.withColumn("event", F.expr("try_parse_json(value)"))

    for name, kind in FIELDS.items():
        opened = opened.withColumn(name, F.expr(f"try_variant_get(event, '$.{name}', '{kind}')"))

    return opened.withColumn("problem", F.expr("""
        CASE
          WHEN event IS NULL           THEN 'not valid JSON'
          WHEN event_id IS NULL        THEN 'no event_id'
          WHEN transaction_id IS NULL  THEN 'no transaction_id'
          WHEN transaction_id <> key   THEN 'key is not the transaction_id'
          WHEN event_type IS NULL      THEN 'no event_type'
          WHEN event_timestamp IS NULL THEN 'bad event_timestamp'
          WHEN event_sequence IS NULL OR event_sequence < 1 THEN 'bad event_sequence'
          WHEN payload IS NULL         THEN 'no payload'
        END
    """)).drop("event")
