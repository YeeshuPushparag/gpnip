"""Names that belong to the six event topics."""

DOMAINS = ["authorizations", "clearing", "settlements", "refunds", "disputes", "fraud-signals"]


def bronze_table(domain):
    """The Bronze table of a topic: fraud-signals -> gpnip.bronze.fraud_signals_raw."""
    return f"gpnip.bronze.{domain.replace('-', '_')}_raw"


def cluster_id(brokers):
    """The part of the broker address that is different for every Kafka cluster."""
    parts = brokers.split(",")[0].split(".")

    if len(parts) < 4 or parts[1] != "gpnipkafka":
        raise ValueError(f"Not an address of the GPNIP Kafka cluster: {brokers!r}")

    return parts[2]
