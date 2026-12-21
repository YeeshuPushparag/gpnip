"""Measure the detector against ground-truth labels.

Labels come from ``inject_fraud`` and are used here only to *grade* the
detector, after the fact. The detector itself never receives them.
"""
from simulation.fraud.config import RISK_LEVELS


def _ratio(numerator: int, denominator: int):
    if denominator == 0:
        return None

    return round(numerator / denominator, 4)


def evaluate_detector(
    assessments: list[dict],
    labels: list[dict],
    min_level: str = "MEDIUM",
) -> dict:
    """
    Compare assessments with ground truth.

    A transaction counts as *flagged* when its level is ``min_level`` or higher.

    Returns:
        flagged, fraud, true_positives, false_positives, false_negatives,
        true_negatives, precision, recall, f1, false_positive_rate
            Transaction-level confusion counts and rates (None when undefined).
        by_scenario
            Per scenario: transactions, flagged and recall.
        cases
            cases, detected and case_recall. A case is detected when any of its
            transactions is flagged, which is what matters to an analyst.
    """
    if min_level not in RISK_LEVELS:
        raise ValueError(f"min_level must be one of {list(RISK_LEVELS)}.")

    if not isinstance(assessments, list) or not isinstance(labels, list):
        raise ValueError("assessments and labels must be lists.")

    assessed = {a["transaction_id"]: a for a in assessments}
    labelled = {l["transaction_id"]: l for l in labels}

    if len(assessed) != len(assessments) or len(labelled) != len(labels):
        raise ValueError("Duplicate transaction_id in assessments or labels.")

    if assessed.keys() != labelled.keys():
        raise ValueError(
            "Assessments and labels must cover the same transactions."
        )

    threshold = RISK_LEVELS.index(min_level)

    def flagged(transaction_id: str) -> bool:
        return (
            RISK_LEVELS.index(assessed[transaction_id]["risk_level"])
            >= threshold
        )

    tp = fp = fn = tn = 0
    scenarios: dict[str, dict] = {}
    cases: dict[str, bool] = {}

    for transaction_id, label in labelled.items():
        is_flagged = flagged(transaction_id)

        if label["is_fraud"]:
            tp += is_flagged
            fn += not is_flagged

            bucket = scenarios.setdefault(
                label["fraud_scenario"], {"transactions": 0, "flagged": 0}
            )
            bucket["transactions"] += 1
            bucket["flagged"] += is_flagged

            cases[label["fraud_case_id"]] = (
                cases.get(label["fraud_case_id"], False) or is_flagged
            )
        else:
            fp += is_flagged
            tn += not is_flagged

    precision = _ratio(tp, tp + fp)
    recall = _ratio(tp, tp + fn)

    f1 = (
        None
        if precision is None or recall is None or precision + recall == 0
        else round(2 * precision * recall / (precision + recall), 4)
    )

    for bucket in scenarios.values():
        bucket["recall"] = _ratio(bucket["flagged"], bucket["transactions"])

    detected = sum(cases.values())

    return {
        "min_level": min_level,
        "flagged": tp + fp,
        "fraud": tp + fn,
        "true_positives": tp,
        "false_positives": fp,
        "false_negatives": fn,
        "true_negatives": tn,
        "precision": precision,
        "recall": recall,
        "f1": f1,
        "false_positive_rate": _ratio(fp, fp + tn),
        "by_scenario": dict(sorted(scenarios.items())),
        "cases": {
            "cases": len(cases),
            "detected": detected,
            "case_recall": _ratio(detected, len(cases)),
        },
    }
