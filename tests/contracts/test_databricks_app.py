"""The analyst's app: its pages with stand-in answers, its rights, and what it must never read."""
import os
import re
import sys
from pathlib import Path

import pytest
import yaml

pytest.importorskip("streamlit", reason="needs databricks/app/requirements.txt")
pytest.importorskip("databricks.sql", reason="needs databricks/app/requirements.txt")

BUNDLE = Path(__file__).resolve().parents[2] / "databricks"
APP = BUNDLE / "app"
NOTEBOOK = (BUNDLE / "notebooks" / "11_analyst_app.py").read_text(encoding="utf-8")
ANALYST = "analyst@example.test"

os.environ.update(WAREHOUSE_ID="w", TIME_ZONE="Asia/Kolkata")
sys.path.insert(0, str(APP))
import pandas as pd  # noqa: E402
import queries  # noqa: E402
import streamlit as st  # noqa: E402
import warehouse  # noqa: E402
from databricks import sql  # noqa: E402
from streamlit.testing.v1 import AppTest  # noqa: E402

TEXTS = {name: text for name, text in vars(queries).items() if name.isupper() and isinstance(text, str)}

PAYMENT = {
    "transaction_id": "txn-b001-000000007", "paid_at": "2026-12-30 10:00:00", "amount": 99.5, "currency": "EUR",
    "shop": "A shop", "category": "DEPARTMENT_STORE", "shop_country": "Germany", "channel": "POS", "abroad": True,
    "payment_status": "SETTLED", "model_says": "BLOCK", "score": 0.91, "model_version": 2,
    "fraud_status": "NOT_CHECKED", "card_id": "card-000000003", "customer_id": "cust-000000002",
}
LIVE_PAYMENT = PAYMENT | {"payment_status": "LIVE", "model_says": None, "score": None, "model_version": None}
ALARM = {
    "time": "10:00:00", "rule": "CARD_TESTING", "card_id": "card-000000003", "transaction_id": "txn-b001-000000007",
    "payments": 3, "shops": 1, "smallest": 1.0, "largest": 4.0, "fraud_status": "NOT_CHECKED",
}
ANSWERS = {
    "LIVE": [{"time": "10:00:00", "approved": 90, "declined": 10, "delay": 2.5, "first": 1}],
    "ALARMS": [ALARM], "COUNTS": [{"block": 5, "challenge": 4, "under_review": 1}],
    "WAITING": [{k: PAYMENT[k] for k in ("transaction_id", "model_says", "score", "fraud_status")}],
    "PAYMENTS": [PAYMENT], "STORY": [{"time": "2026-12-30 10:00:00", "step": "AUTHORIZATION_APPROVED"}],
    "CLUES": [{"payments_1h": 4, "merchants_1h": 1, "smallest_1h": 1.0, "same_shop_15m": 4, "countries_2h": 1,
               "minutes_since_last": 0.5}],
    "CARD": [{"card_id": "card-000000003", "customer_id": "cust-000000002"}], "CUSTOMER": [{"city": "Berlin"}],
    "CARD_ALARMS": [{k: ALARM[k] for k in ("time", "rule", "payments")}], "DECIDE": [], "HISTORY": [],
}


class Warehouse:
    """Answers every query of the app and keeps what was asked."""

    def __init__(self, **answers):
        self.answers, self.asked = ANSWERS | answers, []

    def __call__(self, query, **values):
        name = next(n for n, text in TEXTS.items()
                    if query in (text, *(text.replace("{where}", by) for by in queries.BY.values())))
        needed = set(re.findall(r":([a-z_]+)", re.sub(r"'[^']*'", "", query))) - {"zone"}
        assert needed == set(values), name
        self.asked.append((name, values))
        return pd.DataFrame(self.answers[name])


@pytest.fixture
def desk(monkeypatch):
    def start(who=ANALYST, **answers):
        house = Warehouse(**answers)
        monkeypatch.setattr(warehouse, "ask", house)
        monkeypatch.setattr(type(st.context), "headers", property(lambda _: {"X-Forwarded-Email": who} if who else {}))
        page = AppTest.from_file(str(APP / "app.py"), default_timeout=60).run()
        assert not page.exception
        return page, house

    return start


def press(page, label):
    next(button for button in page.button if button.label == label).click()
    page.run()
    assert not page.exception


def search(page, text):
    """On the page Investigate, which the first alarm opens."""
    if not page.text_input:
        press(page, "Investigate")

    page.text_input[0].set_value(text)
    page.run()
    assert not page.exception


# --- the pages ----------------------------------------------------------------

def test_live_shows_payments_and_leads_from_an_alarm_to_the_card(desk):
    page, house = desk()
    assert [m.value for m in page.metric] == ["100", "10.0%", "1", "2.5"]

    press(page, "Investigate")

    assert page.title[0].value == "Investigate" and page.text_input[0].value == "card-000000003"
    assert ("CARD_ALARMS", {"id": "card-000000003"}) in house.asked


def test_live_without_payments_says_how_they_start(desk):
    page, _ = desk(LIVE=[], ALARMS=[])
    assert "gpnip_live_start" in page.info[0].value


@pytest.mark.parametrize("payment, says", [(PAYMENT, "BLOCK (0.91)"), (LIVE_PAYMENT, "not scored yet")])
def test_a_payment_is_shown_with_and_without_the_nightly_results(desk, payment, says):
    page, _ = desk(PAYMENTS=[payment], **({"CLUES": []} if payment is LIVE_PAYMENT else {}))
    search(page, "TXN-b001-000000007 ")
    assert page.metric[2].value == says


@pytest.mark.parametrize("text", ["card-1' OR '1'='1", "hello", "txn-b001"])
def test_only_a_complete_id_is_asked_for(desk, text):
    page, house = desk()
    search(page, "card-000000003")
    before = len(house.asked)
    search(page, text)
    assert "not a complete id" in page.warning[0].value and len(house.asked) == before


# --- decisions ----------------------------------------------------------------

def decide(page, status, comment):
    search(page, "txn-b001-000000007")
    page.radio[0].set_value(status)
    page.text_input[1].set_value(comment)
    press(page, "Save")


def written(house):
    return [values for name, values in house.asked if name == "DECIDE"]


def test_a_decision_is_saved_with_its_author(desk):
    page, house = desk()
    decide(page, "FRAUD", "four tiny payments")
    row, = written(house)
    assert row.pop("decision_id")
    assert row == {"ids": "txn-b001-000000007", "fraud_status": "FRAUD", "comment": "four tiny payments",
                   "decided_by": ANALYST}
    assert "Saved" in page.success[0].value


@pytest.mark.parametrize("who, status, comment", [
    (None, "FRAUD", "a good reason"), (ANALYST, None, "a good reason"), (ANALYST, "FRAUD", " x "),
])
def test_nothing_is_saved_without_a_name_a_status_and_a_reason(desk, who, status, comment):
    page, house = desk(who=who)
    decide(page, status, comment)
    assert page.error and not written(house)


# --- the warehouse ------------------------------------------------------------

def test_a_closed_connection_is_opened_again_once(monkeypatch):
    calls = []

    def run(query, values):
        calls.append(values)
        if len(calls) == 1:
            raise sql.Error("session closed")
        return "answer"

    monkeypatch.setattr(warehouse, "_run", run)
    assert warehouse.ask("SELECT :zone, :id", id="x") == "answer"
    assert calls == [{"id": "x", "zone": "Asia/Kolkata"}] * 2


# --- rights -------------------------------------------------------------------

def test_the_app_may_read_exactly_what_it_asks_for():
    used = {table for text in TEXTS.values() for table in re.findall(r"gpnip\.(\w+\.\w+)", text)}
    granted = set(re.findall(r'"(\w+\.\w+)"', re.search(r"READ = \[(.*?)\]", NOTEBOOK, re.S).group(1)))
    assert used == granted
    # No personal data, and not the answers that the fraud model is measured with.
    assert not granted & {"silver.customers", "ml.fraud_labels"} and not any(t.startswith("security.") for t in granted)


def test_the_app_can_only_add_decisions():
    writing = [name for name, text in TEXTS.items() if re.search(r"\b(INSERT|UPDATE|DELETE|MERGE|DROP)\b", text)]
    assert writing == ["DECIDE"]
    assert "decision_id = :decision_id" in queries.DECIDE, "sent twice, written once"
    assert "delta.appendOnly = true" in NOTEBOOK
    assert re.findall(r"GRANT MODIFY ON TABLE (\S+)", NOTEBOOK) == ["gpnip.review.fraud_decisions"]


def test_the_names_fit_together():
    app = yaml.safe_load((BUNDLE / "resources" / "app.yml").read_text(encoding="utf-8"))["resources"]["apps"]["gpnip_analyst"]
    start = yaml.safe_load((APP / "app.yaml").read_text(encoding="utf-8"))
    assert (BUNDLE / "resources" / app["source_code_path"]).resolve() == APP
    assert {e["valueFrom"] for e in start["env"] if "valueFrom" in e} == {r["name"] for r in app["resources"]}
    assert f'dbutils.widgets.text("app", "{app["name"]}")' in NOTEBOOK
    assert app["lifecycle"] == {"started": False}, "a deployment must not use up compute"
