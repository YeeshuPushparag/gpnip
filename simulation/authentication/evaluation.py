"""Summarise how much friction authentication created.

Labels, when given, are used only to *grade* the decisions after the fact: how
much fraud met friction, and how much genuine spending did.
"""
from simulation.authentication.config import (
    ACTIONS,
    CHALLENGE_OUTCOMES,
)


def _ratio(numerator: int, denominator: int):
    if denominator == 0:
        return None

    return round(numerator / denominator, 4)


def summarize_authentication(
    decisions: list[dict],
    labels: list[dict] | None = None,
) -> dict:
    """
    Returns:
        transactions, actions (count per action), challenge_rate,
        frictionless_rate, decline_rate, exemptions (count per exemption),
        reasons (count per reason), outcomes (count per challenge outcome),
        challenge_success_rate.
    With labels, also ``fraud``: fraud and genuine transactions that met a
        challenge or decline (``fraud_friction_rate``, ``genuine_friction_rate``)
        and ``fraud_frictionless`` (fraud that passed without friction).
    """
    if not isinstance(decisions, list):
        raise ValueError("decisions must be a list.")

    ids = [d["transaction_id"] for d in decisions]

    if len(set(ids)) != len(ids):
        raise ValueError("Duplicate transaction_id in decisions.")

    total = len(decisions)

    actions = {action: 0 for action in ACTIONS}
    outcomes = {outcome: 0 for outcome in CHALLENGE_OUTCOMES}
    exemptions: dict[str, int] = {}
    reasons: dict[str, int] = {}

    for decision in decisions:
        actions[decision["action"]] += 1
        reasons[decision["reason"]] = reasons.get(decision["reason"], 0) + 1

        if decision["exemption"]:
            exemptions[decision["exemption"]] = (
                exemptions.get(decision["exemption"], 0) + 1
            )

        if decision["challenge_outcome"]:
            outcomes[decision["challenge_outcome"]] += 1

    summary = {
        "transactions": total,
        "actions": actions,
        "challenge_rate": _ratio(actions["CHALLENGE"], total),
        "frictionless_rate": _ratio(actions["FRICTIONLESS"], total),
        "decline_rate": _ratio(actions["DECLINE"], total),
        "exemptions": dict(sorted(exemptions.items())),
        "reasons": dict(sorted(reasons.items())),
        "outcomes": outcomes,
        "challenge_success_rate": _ratio(
            outcomes["SUCCEEDED"], actions["CHALLENGE"]
        ),
    }

    if labels is not None:
        if not isinstance(labels, list):
            raise ValueError("labels must be a list.")

        labelled = {l["transaction_id"]: l["is_fraud"] for l in labels}

        if len(labelled) != len(labels):
            raise ValueError("Duplicate transaction_id in labels.")

        if labelled.keys() != set(ids):
            raise ValueError("Decisions and labels must cover the same transactions.")

        fraud = [d for d in decisions if labelled[d["transaction_id"]]]
        genuine = [d for d in decisions if not labelled[d["transaction_id"]]]

        def friction(group):
            return sum(1 for d in group if d["action"] != "FRICTIONLESS")

        summary["fraud"] = {
            "fraud_transactions": len(fraud),
            "fraud_friction_rate": _ratio(friction(fraud), len(fraud)),
            "fraud_frictionless": len(fraud) - friction(fraud),
            "genuine_transactions": len(genuine),
            "genuine_friction_rate": _ratio(friction(genuine), len(genuine)),
        }

    return summary
