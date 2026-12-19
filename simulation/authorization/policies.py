
from dataclasses import dataclass


@dataclass(frozen=True)
class IssuerPolicy:
    issuer_id: str
    max_transaction_amount_minor: int
    allow_cross_border: bool


ISSUER_POLICIES = {
    "iss-001": IssuerPolicy(
        issuer_id="iss-001",
        max_transaction_amount_minor=5_000_000,
        allow_cross_border=True,
    ),
    "iss-002": IssuerPolicy(
        issuer_id="iss-002",
        max_transaction_amount_minor=3_000_000,
        allow_cross_border=True,
    ),
    "iss-003": IssuerPolicy(
        issuer_id="iss-003",
        max_transaction_amount_minor=2_000_000,
        allow_cross_border=True,
    ),
    "iss-004": IssuerPolicy(
        issuer_id="iss-004",
        max_transaction_amount_minor=4_000_000,
        allow_cross_border=False,
    ),
    "iss-005": IssuerPolicy(
        issuer_id="iss-005",
        max_transaction_amount_minor=2_500_000,
        allow_cross_border=True,
    ),
}
