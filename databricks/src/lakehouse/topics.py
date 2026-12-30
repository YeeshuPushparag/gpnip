"""Names that belong to the six kinds of events: a folder in S3, a topic in Kafka."""

DOMAINS = ["authorizations", "clearing", "settlements", "refunds", "disputes", "fraud-signals"]


def bronze_table(domain):
    """The Bronze table of a topic: fraud-signals -> gpnip.bronze.fraud_signals_raw."""
    return f"gpnip.bronze.{domain.replace('-', '_')}_raw"
