"""The fraud desk: watch payments live, investigate them, and decide. All data is simulated."""
import re
import time
import uuid
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import altair as alt
import pandas as pd
import streamlit as st
from databricks import sql

import queries
from warehouse import ZONE, ask

REFRESH_SECONDS = 5
# A page that somebody forgot must not keep the warehouse awake all night.
LIVE_MINUTES = 60
SAVED_SECONDS = 10

IDS = re.compile(r"(txn)-b\d+-\d+|(card)-\d+|(cust)-\d+")
WORDS = {
    "NOT_CHECKED": "not checked", "UNDER_REVIEW": "under review", "FRAUD": "fraud", "NOT_FRAUD": "not fraud",
}
DAYS = ["Today", "Yesterday", "Last 7 days", "All", "Choose"]
RULES = {
    "CARD_TESTING": "tries the card with tiny amounts in one shop",
    "MANY_PAYMENTS": "many payments within 10 minutes",
}


def analyst():
    """Who is sitting here. Databricks checks the login and adds this line to every request."""
    return st.context.headers.get("X-Forwarded-Email")


def kind_of(text):
    """'txn', 'card' or 'cust' for a complete id, otherwise None."""
    match = IDS.fullmatch(text)
    return next(part for part in match.groups() if part) if match else None


def choose_days(place, key, default="All"):
    """Buttons for the usual periods, and a calendar for any other. Gives the first and the last day."""
    today = datetime.now(ZoneInfo(ZONE)).date()
    choice = place.segmented_control("Day", DAYS, default=default, required=True, key=f"days-{key}")

    if choice == "Choose":
        days = place.date_input("From and to", (today - timedelta(days=6), today), max_value=today, key=f"dates-{key}")
        # While somebody picks the second day, there is only the first one.
        return days[0], days[-1]

    return {
        "Today": (today, today), "Yesterday": (today - timedelta(days=1),) * 2,
        "Last 7 days": (today - timedelta(days=6), today), "All": (date(2000, 1, 1), today),
    }[choice]


def open_page(wanted):
    """Go to the page Investigate with this payment, card or customer."""
    st.session_state.wanted = wanted
    st.switch_page(INVESTIGATE)


def table(rows, key=None, mode="single-row", **options):
    """Show a table with readable words. With a key it can be clicked: gives the chosen rows."""
    shown = rows.copy()

    if "fraud_status" in shown:
        shown["fraud_status"] = shown["fraud_status"].map(WORDS)

    shown.columns = [name.replace("_", " ") for name in shown.columns]

    if key is None:
        st.dataframe(shown, hide_index=True, **options)
        return rows.iloc[:0]

    chosen = st.dataframe(shown, hide_index=True, key=key, on_select="rerun", selection_mode=mode, **options)
    return rows.iloc[[row for row in chosen.selection.rows if row < len(rows)]]


# --- live ---------------------------------------------------------------------

@st.fragment(run_every=REFRESH_SECONDS)
def live_part():
    """Only this part is drawn again every few seconds, not the whole page."""
    if time.monotonic() > st.session_state.live_until:
        st.info(f"Paused after {LIVE_MINUTES} minutes, to save compute.")

        if st.button("Go on"):
            st.session_state.live_until = time.monotonic() + 60 * LIVE_MINUTES
            st.rerun(scope="fragment")

        return

    payments = ask(queries.LIVE)
    alarms = ask(queries.ALARMS)

    if payments.empty:
        st.info("No live payments in the last 10 minutes. They start with the Airflow workflow gpnip_live_start.")
    else:
        approved, declined = int(payments["approved"].sum()), int(payments["declined"].sum())
        boxes = st.columns(4)
        boxes[0].metric("Payments in 10 minutes", f"{approved + declined:,}")
        boxes[1].metric("Declined", f"{100 * declined / max(approved + declined, 1):.1f}%")
        boxes[2].metric("Alarms in the last hour", "10 or more" if len(alarms) == 10 else len(alarms))
        boxes[3].metric("Seconds until we see it", f"{payments['delay'].iloc[-1]:.1f}")

        bars = payments.melt("time", ["approved", "declined"], "answer", "payments")
        st.altair_chart(
            alt.Chart(bars).mark_bar().encode(
                x=alt.X("time:O", title=None, axis=alt.Axis(labelOverlap=True, labelAngle=0)),
                y=alt.Y("sum(payments):Q", title="payments in 10 seconds"),
                color=alt.Color("answer:N", title=None, legend=alt.Legend(orient="top"),
                                scale=alt.Scale(domain=["approved", "declined"], range=["#0f8a6d", "#e08a00"])),
                tooltip=["time", "answer", "payments"],
            ).properties(height=260),
            width="stretch",
        )

    st.subheader("Fraud alarms of the last hour")

    if alarms.empty:
        st.write("No alarm.")

    for alarm in alarms.itertuples():
        text, button = st.columns([5, 1], vertical_alignment="center")
        text.markdown(
            f"**{alarm.time}** · {alarm.card_id} · {RULES.get(alarm.rule, alarm.rule)} · {alarm.payments} payments, "
            f"{alarm.smallest:,.2f} to {alarm.largest:,.2f} · *{WORDS[alarm.fraud_status]}*")

        if button.button("Investigate", key=f"alarm-{alarm.transaction_id}"):
            open_page(alarm.card_id)


def live_page():
    st.title("Live")
    st.session_state.setdefault("live_until", time.monotonic() + 60 * LIVE_MINUTES)
    live_part()


# --- payments that wait -------------------------------------------------------

def waiting_page():
    st.title("To check")
    st.write("Payments that the fraud model would block or challenge. A person has the last word.")

    counts = ask(queries.COUNTS).iloc[0]
    boxes = st.columns(3)
    boxes[0].metric("Block, not checked", f"{int(counts.block):,}")
    boxes[1].metric("Challenge, not checked", f"{int(counts.challenge):,}")
    boxes[2].metric("Under review", f"{int(counts.under_review):,}")

    left, right = st.columns([1, 2])
    says = left.segmented_control("The model says", ["BLOCK", "CHALLENGE"], default="BLOCK", required=True)
    status = right.segmented_control("Fraud status", list(WORDS), default="NOT_CHECKED", required=True,
                                     format_func=WORDS.get)
    left, right = st.columns([1, 2])
    bank = left.selectbox("Bank of the card", ["ALL", *ask(queries.BANKS)["bank"]],
                          format_func=lambda name: "all banks" if name == "ALL" else name)
    first, last = choose_days(right, "waiting")
    rows = ask(queries.WAITING, model_says=says, fraud_status=status, bank=bank,
               first_day=str(first), last_day=str(last))

    if rows.empty:
        st.write("Nothing here.")
        return

    st.caption("Newest day first, then the highest score; at most 200. Click the box at the left of a payment to open it.")
    chosen = table(rows, key=f"waiting-{says}-{status}-{bank}-{first}-{last}")

    if len(chosen):
        open_page(chosen["transaction_id"].iloc[0])


# --- investigate --------------------------------------------------------------

def decide(ids, key):
    """The form that saves what the analyst thinks. The payment itself never changes."""
    with st.form(f"decide-{key}", clear_on_submit=True):
        st.subheader("Your decision" if len(ids) == 1 else f"Your decision for {len(ids)} payments")
        status = st.radio("Fraud status", ["FRAUD", "NOT_FRAUD", "UNDER_REVIEW"], index=None, horizontal=True,
                          format_func=WORDS.get)
        comment = st.text_input("Why?", max_chars=500)
        sent = st.form_submit_button("Save", type="primary")

    if not sent:
        return

    if not analyst():
        st.error("Databricks did not say who you are, so nothing was saved.")
    elif not status or len(comment.strip()) < 3:
        st.error("Choose a status and write a short reason. Nothing was saved.")
    else:
        ask(queries.DECIDE, decision_id=str(uuid.uuid4()), ids=",".join(ids), fraud_status=status,
            comment=comment.strip(), decided_by=analyst())
        text = f"Saved: {len(ids)} payment{'s' if len(ids) > 1 else ''} marked as {WORDS[status]}."
        st.session_state.saved = (text, time.monotonic())
        st.session_state.pop_up = text
        st.rerun()


def clues(row):
    """What stands out, in words. The limits are for the eye only; the model weighs all clues itself."""
    found = []

    if row.payments_1h >= 3:
        found.append(f"{row.payments_1h} payments with this card within one hour, in {row.merchants_1h} shop{'s' if row.merchants_1h > 1 else ''}")
    if row.same_shop_15m >= 3:
        found.append(f"{row.same_shop_15m} of them in the same shop within 15 minutes")
    if row.payments_1h >= 3 and row.smallest_1h <= 5:
        found.append(f"a tiny payment of {row.smallest_1h:.2f} among them, as if to try the card")
    if row.countries_2h >= 2:
        found.append(f"{row.countries_2h} countries within 2 hours")
    if pd.notna(row.minutes_since_last) and row.minutes_since_last < 5:
        found.append(f"only {row.minutes_since_last:.1f} minutes after the payment before")

    return found


def show_cardholder(customer_id):
    """Name and email, or *** for everybody who may not see personal data."""
    text, switch = st.columns([3, 2], vertical_alignment="center")
    hidden = switch.toggle("As other analysts see it", key="hidden")

    try:
        found = ask(queries.CARDHOLDER, id=customer_id, who="" if hidden else analyst() or "")
    except sql.Error:
        text.write("**Cardholder:** could not be read.")
        return

    for person in found.itertuples():
        # As code, so *** is not read as formatting.
        text.markdown(f"**Cardholder:** `{person.name}` · `{person.email}`")


def show_payment(payment):
    show_cardholder(payment.customer_id)
    boxes = st.columns(4)
    boxes[0].metric("Amount", f"{payment.amount:,.2f} {payment.currency}")
    boxes[1].metric("Payment status", payment.payment_status.replace("_", " ").lower())
    boxes[2].metric("The model says", "not scored yet" if pd.isna(payment.model_says) else
                    f"{payment.model_says} ({payment.score:.2f})")
    boxes[3].metric("Fraud status", WORDS[payment.fraud_status])

    left, right = st.columns(2)

    with left:
        st.subheader("What happened")
        st.write(f"{payment.paid_at}, {payment.shop} ({str(payment.category).replace('_', ' ').lower()}, "
                 f"{payment.shop_country}), {payment.channel}{', abroad' if payment.abroad else ''}")
        table(ask(queries.STORY, id=payment.transaction_id))

    with right:
        st.subheader("What stands out")
        seen = ask(queries.CLUES, id=payment.transaction_id)

        if seen.empty:
            st.write("The clues come with the nightly job.")
        else:
            found = clues(next(seen.itertuples()))
            found += ["the card was used abroad"] if payment.abroad else []
            st.markdown("\n".join(f"- {line}" for line in found) or "Nothing in the card's last hours.")

        decide([payment.transaction_id], payment.transaction_id)

    earlier = ask(queries.HISTORY, id=payment.transaction_id)

    if not earlier.empty:
        st.subheader("Decisions so far")
        table(earlier)

    here = st.columns(2)

    if here[0].button(f"All payments of {payment.card_id}"):
        open_page(payment.card_id)
    if here[1].button(f"All cards of {payment.customer_id}"):
        open_page(payment.customer_id)


def show_payments(rows, wanted):
    """The payments of a card or customer: open one, or decide on several at once."""
    st.subheader(f"{len(rows)} payments" if len(rows) < 500 else "The newest 500 payments")

    if rows.empty:
        return

    st.caption("Choose payments with the boxes at the left: one to open it, several to decide on them together.")
    chosen = table(rows.drop(columns=["model_version", "customer_id"]), key=f"payments-{wanted}", mode="multi-row")

    if len(chosen) == 1 and st.button("Open this payment"):
        open_page(chosen["transaction_id"].iloc[0])
    if len(chosen):
        decide(list(chosen["transaction_id"]), wanted)


def investigate_page():
    st.title("Investigate")

    if "pop_up" in st.session_state:
        st.toast(st.session_state.pop("pop_up"), icon=":material/check_circle:", duration=SAVED_SECONDS)

    # The page is often drawn again right after saving. The green line must not be gone with that.
    text, saved_at = st.session_state.get("saved", ("", 0))

    if text and time.monotonic() - saved_at < SAVED_SECONDS:
        st.success(text)

    # A widget's value may only be set before the widget is drawn.
    if "wanted" in st.session_state:
        st.session_state.search = st.session_state.pop("wanted")
    else:
        st.session_state.search = st.session_state.get("search", "")  # keeps it on a change of page

    wanted = st.text_input("Payment, card or customer", key="search",
                           placeholder="txn-b001-000000001, card-000000001 or cust-000000001").strip().lower()

    if not wanted:
        return

    kind = kind_of(wanted)

    if not kind:
        st.warning("That is not a complete id. It looks like txn-b001-000000001, card-000000001 or cust-000000001.")
        return

    payments = ask(queries.PAYMENTS.format(where=queries.BY[kind]), id=wanted)

    if kind == "txn":
        if payments.empty:
            st.warning("There is no such payment.")
        else:
            show_payment(next(payments.itertuples()))

        return

    cards = ask(queries.CARD.format(where=queries.BY[kind]), id=wanted)
    customer = ask(queries.CUSTOMER, id=wanted) if kind == "cust" else pd.DataFrame()

    if cards.empty and customer.empty and payments.empty:
        st.warning("Nothing was found for this id.")
        return

    for holder in cards["customer_id"].head(1):
        show_cardholder(holder)

    if kind == "cust":
        table(customer)

    chosen = table(cards, key=f"cards-{wanted}" if kind == "cust" else None)

    if len(chosen):
        open_page(chosen["card_id"].iloc[0])

    if kind == "card":
        alarms = ask(queries.CARD_ALARMS, id=wanted)

        if not alarms.empty:
            st.subheader("Live alarms")
            table(alarms)

    show_payments(payments, wanted)


# --- decisions ----------------------------------------------------------------

def decisions_page():
    st.title("Decisions")
    st.write("Who decided what, when and why. Nothing here is ever changed; a new decision is a new line.")

    left, right = st.columns([2, 3])
    words = st.text_input("Search", placeholder="a payment, card, customer, person or a word of the reason").strip()
    status = left.segmented_control("Fraud status", ["ALL", "FRAUD", "NOT_FRAUD", "UNDER_REVIEW"], default="ALL",
                                    required=True, format_func=lambda name: WORDS.get(name, "all"))
    first, last = choose_days(right, "decisions")
    rows = ask(queries.DECISIONS, words=words, fraud_status=status, first_day=str(first), last_day=str(last))

    if rows.empty:
        st.write("No decision fits.")
        return

    st.caption(f"{len(rows)} decisions" if len(rows) < 500 else "The newest 500 decisions")
    chosen = table(rows, key=f"decisions-{words}-{status}-{first}-{last}")

    if len(chosen):
        open_page(chosen["transaction_id"].iloc[0])


st.set_page_config(page_title="GPNIP fraud desk", layout="wide")

LIVE = st.Page(live_page, title="Live", url_path="live", default=True)
WAITING = st.Page(waiting_page, title="To check", url_path="to-check")
INVESTIGATE = st.Page(investigate_page, title="Investigate", url_path="investigate")
DECISIONS = st.Page(decisions_page, title="Decisions", url_path="decisions")

page = st.navigation([LIVE, WAITING, INVESTIGATE, DECISIONS])
st.sidebar.caption(f"{analyst() or 'not signed in'}\n\nAll data is simulated.")
page.run()
