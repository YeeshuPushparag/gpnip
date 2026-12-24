"""How to reach the MSK cluster: find its brokers and log in with IAM.

There are no passwords. The login token is signed with the credentials of the
machine this runs on (on EC2, the server's role) and renewed by itself.
"""
from aws_msk_iam_sasl_signer import MSKAuthTokenProvider


def find_brokers(client, cluster_name: str) -> str:
    """Broker addresses of a running cluster, looked up by name. Every new
    cluster has new addresses, so they are never written down anywhere."""
    pages = client.get_paginator("list_clusters_v2").paginate(ClusterNameFilter=cluster_name)
    found = [c for page in pages for c in page["ClusterInfoList"]
             if c["ClusterName"] == cluster_name]  # the filter matches prefixes too

    if not found:
        raise ValueError(
            f"There is no Kafka cluster called {cluster_name}. Create it with the "
            "Jenkins job gpnip-platform (ACTION = apply)."
        )

    if found[0]["State"] != "ACTIVE":
        raise ValueError(f"The Kafka cluster {cluster_name} is {found[0]['State']}, not ACTIVE.")

    brokers = client.get_bootstrap_brokers(ClusterArn=found[0]["ClusterArn"])

    return brokers["BootstrapBrokerStringSaslIam"]


def iam_settings(brokers: str, region: str) -> dict:
    """Client settings for TLS with IAM login."""

    def token(_):
        value, expires_ms = MSKAuthTokenProvider.generate_auth_token(region)

        return value, expires_ms / 1000

    return {
        "bootstrap.servers": brokers,
        "security.protocol": "SASL_SSL",
        "sasl.mechanisms": "OAUTHBEARER",
        "oauth_cb": token,
    }


def existing_topics(client, timeout: float = 30) -> dict:
    """Topic name -> partition numbers. Also proves that the login works."""
    # The login token is requested only while the client is being polled.
    client.poll(1)
    topics = client.list_topics(timeout=timeout).topics

    return {name: sorted(topic.partitions) for name, topic in topics.items()}


def require_topics(client, wanted) -> dict:
    topics = existing_topics(client)
    missing = sorted(set(wanted) - set(topics))

    if missing:
        raise ValueError(
            f"Kafka has no topic {', '.join(missing)}, or this server may not see it."
        )

    return topics
