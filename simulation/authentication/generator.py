"""Run risk-based authentication over a batch of transactions."""
from simulation.authentication.config import (
    DEFAULT_AUTH_CONFIG,
    AuthenticationConfig,
)
from simulation.authentication.engine import (
    create_authentication_events,
    decide_authentication,
)
from simulation.transactions.timing import (
    DEFAULT_TIMING,
    LifecycleTiming,
    sample_delay,
)


def generate_authentication(
    transactions: list[dict],
    assessments: list[dict],
    seed: int = 0,
    config: AuthenticationConfig = DEFAULT_AUTH_CONFIG,
    timing: LifecycleTiming = DEFAULT_TIMING,
) -> tuple[list[dict], dict[str, list[dict]]]:
    """
    Decide authentication for every transaction.

    assessments:
        Output of ``score_transactions``; every transaction needs one.

    Returns ``(decisions, events)``. ``decisions`` has one entry per
    transaction, in input order. ``events`` maps ``transaction_id`` to its
    pre-authorization events, and holds only transactions that were challenged,
    so ``events.get(transaction_id)`` can be passed straight to
    ``authorize_transaction(pre_authorization_events=...)``.
    """
    if not isinstance(transactions, list):
        raise ValueError("transactions must be a list.")

    if not isinstance(assessments, list):
        raise ValueError("assessments must be a list.")

    by_transaction = {a["transaction_id"]: a for a in assessments}

    decisions = []
    events = {}

    for transaction in transactions:
        transaction_id = transaction["transaction_id"]
        assessment = by_transaction.get(transaction_id)

        if assessment is None:
            raise ValueError(f"No assessment for transaction {transaction_id}.")

        decision = decide_authentication(
            transaction, assessment, seed, config
        )
        decisions.append(decision)

        if decision["action"] == "CHALLENGE":
            events[transaction_id] = create_authentication_events(
                transaction,
                decision,
                delay=sample_delay(
                    transaction_id, "authentication", seed, timing
                ),
                config=config,
            )

    return decisions, events
