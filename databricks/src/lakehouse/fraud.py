"""The fraud model: what it may see, how it is trained and when a new one is better."""
import pandas as pd
from sklearn.compose import make_column_transformer
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.metrics import average_precision_score, precision_recall_curve, precision_score, recall_score
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import OrdinalEncoder

MODEL = "gpnip.ml.fraud_model"
CHAMPION = "champion"

# Pools of live payments have the batch numbers from 1001, the history has lower ones.
LIVE_PAYMENT = "^txn-b[0-9]{4}"

# Only what is known at the moment of the payment (columns of gpnip.ml.payment_features).
TEXT = ["merchant_category", "channel"]
NUMBERS = [
    "amount", "is_cross_border", "hour_of_day", "payments_1h", "merchants_1h",
    "amount_1h", "smallest_1h", "same_shop_15m", "countries_2h", "minutes_since_last",
]
FEATURES = TEXT + NUMBERS

# Small steps and big leaves, so the result does not depend on luck. By default, a random part
# of the payments decides when to stop: the same payments then gave 0.92 to 0.95, now 0.96.
SETTINGS = {
    "max_iter": 200, "learning_rate": 0.05, "max_leaf_nodes": 31, "min_samples_leaf": 100,
    "l2_regularization": 5, "early_stopping": False, "random_state": 42,
}

# BLOCK and CHALLENGE together should find this share of the frauds.
WANTED_RECALL = 0.95

# A new model must beat the champion's average precision by at least this much.
MIN_GAIN = 0.001


def prepare(payments):
    """The numbers as decimals, so an empty value is allowed everywhere."""
    return payments.astype({name: "float" for name in NUMBERS})


def answers(payments):
    """What the model learns: the analyst's last word, or the true answer if nobody decided.

    A payment that is still under review counts as not decided.
    """
    decided = payments["fraud_status"].isin(["FRAUD", "NOT_FRAUD"])
    return payments["is_fraud"].where(~decided, payments["fraud_status"] == "FRAUD").astype(bool), decided


def split_by_time(payments, train=0.6, check=0.2):
    """Train on the oldest payments, choose the limits on the next, test on the newest."""
    when = payments["transaction_timestamp"]
    train_end, check_end = when.quantile(train), when.quantile(train + check)

    return (
        payments[when < train_end],
        payments[(when >= train_end) & (when < check_end)],
        payments[when >= check_end],
        check_end,
    )


def split_by_source(payments):
    """split_by_time for the history and for the live payments on their own, then put together.

    Live customers behave differently: some go from shop to shop, which nobody does in the history.
    All live payments are new, so one split over everything would leave them only in the test.
    """
    live = payments["transaction_id"].str.match(LIVE_PAYMENT)
    sources = {name: part for name, part in (("history", payments[~live]), ("live", payments[live])) if len(part)}
    splits = {name: split_by_time(part) for name, part in sources.items()}
    train, check, test = (pd.concat([split[n] for split in splits.values()]) for n in range(3))

    return train, check, test, {name: split[3] for name, split in splits.items()}


def learned_already(tags):
    """SQL: whether the model of these tags has learned from the payment f."""
    # Version 2 and older have one moment, and learned from the history only.
    history = tags.get("learned_until_history") or tags["learned_until"]
    live = tags.get("learned_until_live")
    until_live = f"f.transaction_timestamp < TIMESTAMP '{live}'" if live else "false"

    return (f"CASE WHEN f.transaction_id RLIKE '{LIVE_PAYMENT}' THEN {until_live} "
            f"ELSE f.transaction_timestamp < TIMESTAMP '{history}' END")


def new_model(settings=SETTINGS):
    return make_pipeline(
        make_column_transformer(
            (OrdinalEncoder(handle_unknown="use_encoded_value", unknown_value=-1), TEXT),
            ("passthrough", NUMBERS),
        ),
        HistGradientBoostingClassifier(**settings),
    )


def scores(model, payments):
    """0 is safe, 1 is fraud."""
    return model.predict_proba(payments[FEATURES])[:, 1]


def choose_limits(is_fraud, score, wanted_recall=WANTED_RECALL):
    """(block from, challenge from): the best balance, and the highest limit with the wanted recall."""
    precision, recall, limits = precision_recall_curve(is_fraud, score)
    f1 = 2 * precision * recall / (precision + recall + 1e-9)
    block = float(limits[f1[:-1].argmax()])
    challenge = float(limits[recall[:-1] >= wanted_recall].max())

    return block, min(block, challenge)


def measure(is_fraud, score, block, challenge):
    return {
        "average_precision": float(average_precision_score(is_fraud, score)),
        "block_precision": float(precision_score(is_fraud, score >= block)),
        "block_recall": float(recall_score(is_fraud, score >= block)),
        "challenge_precision": float(precision_score(is_fraud, score >= challenge)),
        "challenge_recall": float(recall_score(is_fraud, score >= challenge)),
    }


def is_better(new, champion):
    """Both measured on the same payments. Without a champion, the new model is better."""
    if champion is None:
        return True

    return new["average_precision"] >= champion["average_precision"] + MIN_GAIN
