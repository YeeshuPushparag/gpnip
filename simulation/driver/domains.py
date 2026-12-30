"""Event domains: how a dataset is split for S3, Auto Loader and Kafka.

Each domain is one folder under ``historical/`` (the S3 layout in the project
specification, section 5) and one Kafka topic ``payment.<domain>`` (section 4.3).
Keys for Kafka are ``transaction_id``.

``transactions`` is the purchase record the events are built from. It is not an
event. The gateway sends it to ``payment.transactions``, keyed by ``card_id``,
because the live fraud rules need the card.
"""

DOMAINS = (
    "transactions",
    "authorizations",
    "clearing",
    "settlements",
    "refunds",
    "disputes",
    "fraud-signals",
)

EVENT_DOMAINS = tuple(d for d in DOMAINS if d != "transactions")

_DOMAIN_BY_EVENT_TYPE = {
    # Authentication is the pre-authorization step of the same decision.
    "AUTHENTICATION_CHALLENGE_REQUESTED": "authorizations",
    "AUTHENTICATION_SUCCEEDED": "authorizations",
    "AUTHENTICATION_FAILED": "authorizations",
    "AUTHENTICATION_EXPIRED": "authorizations",
    "AUTHORIZATION_APPROVED": "authorizations",
    "AUTHORIZATION_DECLINED": "authorizations",
    # Capture is the acquirer's presentment that leads into clearing.
    "CAPTURE_COMPLETED": "clearing",
    "CLEARING_ACCEPTED": "clearing",
    "SETTLEMENT_COMPLETED": "settlements",
    # A reversal returns authorized money like a refund returns captured money.
    "REFUND_REQUESTED": "refunds",
    "REFUND_COMPLETED": "refunds",
    "REFUND_FAILED": "refunds",
    "REVERSAL_REQUESTED": "refunds",
    "REVERSAL_COMPLETED": "refunds",
    "DISPUTE_OPENED": "disputes",
    "DISPUTE_UPDATED": "disputes",
    "CHARGEBACK_INITIATED": "disputes",
    "CHARGEBACK_COMPLETED": "disputes",
    "CHARGEBACK_REVERSED": "disputes",
    "FRAUD_SIGNAL_RAISED": "fraud-signals",
}


def domain_of(event_type: str) -> str:
    """The domain of an event type. Unknown types are an error, so a new event
    type cannot be written or published without choosing where it belongs."""
    try:
        return _DOMAIN_BY_EVENT_TYPE[event_type]
    except KeyError:
        raise ValueError(f"No domain for event type {event_type!r}.") from None


def topic_of(domain: str) -> str:
    """The Kafka topic of a domain. The purchase record has one too: only it knows the card."""
    if domain not in DOMAINS:
        raise ValueError(f"{domain!r} is not a domain.")

    return f"payment.{domain}"


def known_event_types() -> frozenset:
    return frozenset(_DOMAIN_BY_EVENT_TYPE)
