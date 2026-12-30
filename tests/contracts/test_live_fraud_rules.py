"""The live fraud rules, on payments as the gateway sends them."""
import ast
from datetime import datetime, timezone
from pathlib import Path

import pytest

from simulation.driver.world import WorldConfig, generate_world
from simulation.pool.builder import PoolConfig, build_pool, stamp

PATH = Path(__file__).resolve().parents[2] / "databricks" / "pipeline" / "fraud_rules.py"
START = datetime(2027, 1, 5, 14, 30, tzinfo=timezone.utc)
MINUTE = 60_000


def rules():
    """The class alone: the rest of the file runs only inside a Databricks pipeline."""
    tree = ast.parse(PATH.read_text(encoding="utf-8"))
    (watcher,) = [node for node in tree.body if isinstance(node, ast.ClassDef)]
    names = {"StatefulProcessor": object}
    exec(compile(ast.Module([watcher], []), str(PATH), "exec"), names)
    return names["CardWatcher"]


WATCHER = rules()


def alarms(payments):
    recent, alarm, found = [], None, []

    for payment in payments:
        recent, rule = WATCHER.judge(recent, alarm, payment)

        if rule:
            alarm = payment[0]
            found.append((rule, payment[0]))

    return found


def pay(minutes, shop="a", amount=50.0):
    return (int(minutes * MINUTE), shop, amount)


def test_the_fifth_payment_in_ten_minutes_is_one_too_many():
    assert alarms([pay(m) for m in (0, 2, 4, 6)]) == []
    assert alarms([pay(m) for m in (0, 2, 4, 6, 9)]) == [("MANY_PAYMENTS", 9 * MINUTE)]
    assert alarms([pay(m) for m in (0, 3, 6, 9, 12, 15)]) == [], "never five within ten minutes"


def test_the_third_tiny_payment_in_one_shop_is_a_test_of_the_card():
    assert alarms([pay(m, amount=2.0) for m in (0, 1, 2)]) == [("CARD_TESTING", 2 * MINUTE)]
    assert alarms([pay(0, "a", 2.0), pay(1, "b", 2.0), pay(2, "c", 2.0)]) == [], "different shops"
    assert alarms([pay(0, amount=2.0), pay(1, amount=2.0), pay(2, amount=80.0)]) == []


def test_one_attack_gives_one_alarm_and_a_later_one_a_new_alarm():
    attack = [pay(m) for m in range(20)]
    assert len(alarms(attack)) == 1
    assert len(alarms(attack + [pay(200 + m) for m in range(6)])) == 2


def test_only_the_last_minutes_are_remembered():
    recent, _ = WATCHER.judge([pay(0), pay(5)], None, pay(12))
    assert recent == [pay(5), pay(12)]


def test_fast_attacks_are_found_and_honest_shopping_trips_are_left_alone():
    world = generate_world(WorldConfig(customers=2000, cards=3000, merchants=300))
    pool = build_pool(world, PoolConfig(payments=20000, fraud_share=0.05))
    kinds = {label["transaction_id"]: label["fraud_scenario"] for label in pool["labels"]}
    tested, found, honest, disturbed = 0, 0, 0, 0

    for case in pool["cases"]:
        rows = [r for _, domain, r in stamp(case, START) if domain == "transactions"]
        result = alarms([
            (int(datetime.fromisoformat(r["transaction_timestamp"]).timestamp() * 1000),
             r["merchant_id"], r["amount_minor"] / 10 ** r["currency_exponent"]) for r in rows])
        kind = kinds[rows[0]["transaction_id"]]
        assert len(result) <= 1

        if kind == "CARD_TESTING":
            tested += 1
            found += bool(result)
        elif kind is None:
            honest += 1
            disturbed += bool(result)

    assert tested > 30 and found == tested, "every test of a card has at least four tiny payments"
    assert honest > 15000 and disturbed / honest < 0.001


@pytest.mark.parametrize("name", ["handleInputRows", "handleExpiredTimer"])
def test_spark_calls_the_methods_with_these_names(name):
    # Spark passes them by name; another spelling fails only when the pipeline runs.
    wanted = {"handleInputRows": ("self", "key", "rows", "timerValues"),
              "handleExpiredTimer": ("self", "key", "timerValues", "expiredTimerInfo")}
    code = getattr(WATCHER, name).__code__
    assert code.co_varnames[:code.co_argcount] == wanted[name]
