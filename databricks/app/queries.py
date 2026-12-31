"""Every query of the app. Names after a colon are values that the app fills in.

A payment of this moment is only in gpnip.realtime. After the nightly job it is in Gold too, with
its status, the fraud model's score and the clues.
"""

# --- live ---------------------------------------------------------------------

LIVE = """
    SELECT
      date_format(from_utc_timestamp(
        timestamp_seconds(CAST(floor(unix_timestamp(published_at) / 10) * 10 AS BIGINT)), :zone), 'HH:mm:ss') AS time,
      count_if(event_type = 'AUTHORIZATION_APPROVED')                                    AS approved,
      count_if(event_type = 'AUTHORIZATION_DECLINED')                                    AS declined,
      CAST(avg(unix_millis(_ingested_at) - unix_millis(published_at)) / 1000 AS DOUBLE)  AS delay,
      min(published_at)                                                                  AS first
    FROM gpnip.realtime.events
    WHERE published_at >= current_timestamp() - INTERVAL 10 MINUTES
    GROUP BY 1
    ORDER BY first
"""

ALARMS = """
    SELECT
      date_format(from_utc_timestamp(a.alarm_at, :zone), 'HH:mm:ss') AS time,
      a.rule, a.card_id, a.transaction_id, a.payments, a.shops, a.smallest, a.largest,
      coalesce(s.fraud_status, 'NOT_CHECKED')                        AS fraud_status
    FROM gpnip.realtime.fraud_alerts AS a
    LEFT JOIN gpnip.review.fraud_status AS s ON a.transaction_id = s.transaction_id
    WHERE a.published_at >= current_timestamp() - INTERVAL 1 HOUR
    ORDER BY a.alarm_at DESC
    LIMIT 10
"""

# --- the list of payments that wait for a person ------------------------------

WAITING = """
    SELECT
      r.transaction_id, r.decision AS model_says, round(r.risk_score, 3) AS score,
      coalesce(s.fraud_status, 'NOT_CHECKED') AS fraud_status,
      date_format(from_utc_timestamp(f.transaction_timestamp, :zone), 'yyyy-MM-dd HH:mm') AS paid_at,
      CAST(f.amount_usd AS DOUBLE) AS usd, m.merchant_name AS shop, m.merchant_category AS category,
      f.is_cross_border AS abroad, f.payment_status, f.card_id, f.issuer_id AS bank
    FROM gpnip.gold.payment_risk        AS r
    JOIN gpnip.gold.fact_payments       AS f ON r.transaction_id = f.transaction_id
    LEFT JOIN gpnip.gold.dim_merchant   AS m ON f.merchant_id = m.merchant_id
    LEFT JOIN gpnip.review.fraud_status AS s ON r.transaction_id = s.transaction_id
    WHERE r.decision = :model_says
      AND (:bank = 'ALL' OR f.issuer_id = :bank)
      AND coalesce(s.fraud_status, 'NOT_CHECKED') = :fraud_status
      AND CAST(from_utc_timestamp(f.transaction_timestamp, :zone) AS DATE)
          BETWEEN CAST(:first_day AS DATE) AND CAST(:last_day AS DATE)
    ORDER BY CAST(from_utc_timestamp(f.transaction_timestamp, :zone) AS DATE) DESC, r.risk_score DESC, r.transaction_id
    LIMIT 200
"""

BANKS = "SELECT issuer_id AS bank FROM gpnip.gold.issuer_performance ORDER BY issuer_id"

COUNTS = """
    SELECT
      count_if(r.decision = 'BLOCK'     AND s.transaction_id IS NULL) AS block,
      count_if(r.decision = 'CHALLENGE' AND s.transaction_id IS NULL) AS challenge,
      count_if(s.fraud_status = 'UNDER_REVIEW')                       AS under_review
    FROM gpnip.gold.payment_risk        AS r
    LEFT JOIN gpnip.review.fraud_status AS s ON r.transaction_id = s.transaction_id
"""

# --- one payment, card or customer --------------------------------------------

# {where} is one of the conditions below, never something typed by a person.
PAYMENTS = """
    WITH found AS (
      SELECT
        transaction_id, transaction_timestamp, customer_id, card_id, merchant_id, channel, is_cross_border,
        currency_code, CAST(amount AS DOUBLE) AS amount, payment_status
      FROM gpnip.gold.fact_payments
      WHERE {where}
    ),
    live AS (
      SELECT
        transaction_id, transaction_timestamp, customer_id, card_id, merchant_id, channel, is_cross_border,
        currency_code, CAST(amount AS DOUBLE) AS amount, 'LIVE' AS payment_status
      FROM gpnip.realtime.purchases
      WHERE {where} AND transaction_id NOT IN (SELECT transaction_id FROM found)
    )
    SELECT
      p.transaction_id,
      date_format(from_utc_timestamp(p.transaction_timestamp, :zone), 'yyyy-MM-dd HH:mm:ss') AS paid_at,
      round(p.amount, 2) AS amount, p.currency_code AS currency,
      r.decision AS model_says, round(r.risk_score, 3) AS score, r.model_version,
      coalesce(s.fraud_status, 'NOT_CHECKED') AS fraud_status,
      m.merchant_name AS shop, m.merchant_category AS category, m.country AS shop_country,
      p.channel, p.is_cross_border AS abroad, p.payment_status,
      p.card_id, p.customer_id
    FROM (SELECT * FROM found UNION ALL SELECT * FROM live) AS p
    LEFT JOIN gpnip.gold.dim_merchant   AS m ON p.merchant_id = m.merchant_id
    LEFT JOIN gpnip.gold.payment_risk   AS r ON p.transaction_id = r.transaction_id
    LEFT JOIN gpnip.review.fraud_status AS s ON p.transaction_id = s.transaction_id
    ORDER BY p.transaction_timestamp DESC
    LIMIT 500
"""

BY = {"txn": "transaction_id = :id", "card": "card_id = :id", "cust": "customer_id = :id"}

# The purchase is not an event of its own, so the story begins with its first answer.
STORY = """
    SELECT date_format(from_utc_timestamp(event_timestamp, :zone), 'yyyy-MM-dd HH:mm:ss') AS time, event_type AS step
    FROM (
      SELECT event_id, event_timestamp, event_type FROM gpnip.silver.events
      WHERE coalesce(try_variant_get(payload, '$.original_transaction_id', 'string'), transaction_id) = :id
      UNION
      SELECT event_id, event_timestamp, event_type FROM gpnip.realtime.events
      WHERE coalesce(try_variant_get(payload, '$.original_transaction_id', 'string'), transaction_id) = :id
    )
    ORDER BY event_timestamp, event_type
"""

CLUES = """
    SELECT payments_1h, merchants_1h, smallest_1h, same_shop_15m, countries_2h, minutes_since_last
    FROM gpnip.ml.payment_features
    WHERE transaction_id = :id
"""

CARD = """
    SELECT card_id, customer_id, card_type AS type, card_status AS status,
           issuer_id AS bank, issuing_country_code AS country
    FROM gpnip.gold.dim_card
    WHERE {where}
    ORDER BY card_id
"""

# The function decides what this person may see; the app itself cannot read the names.
CARDHOLDER = "SELECT name, email FROM gpnip.security.cardholder(:id, :who)"

CUSTOMER = """
    SELECT city, country, customer_segment AS segment, customer_status AS status,
           CAST(customer_since AS STRING) AS customer_since
    FROM gpnip.gold.dim_customer
    WHERE customer_id = :id
"""

CARD_ALARMS = """
    SELECT date_format(from_utc_timestamp(alarm_at, :zone), 'yyyy-MM-dd HH:mm:ss') AS time,
           rule, payments, shops, smallest, largest
    FROM gpnip.realtime.fraud_alerts
    WHERE card_id = :id
    ORDER BY alarm_at DESC
"""

# --- decisions ----------------------------------------------------------------

# One row for each payment. The same decision sent twice (same id) is written once.
DECIDE = """
    INSERT INTO gpnip.review.fraud_decisions
      (decision_id, transaction_id, fraud_status, comment, decided_by, decided_at,
       model_decision, risk_score, model_version)
    SELECT
      :decision_id, p.transaction_id, :fraud_status, :comment, :decided_by, current_timestamp(),
      r.decision, r.risk_score, r.model_version
    FROM (SELECT explode(split(:ids, ',')) AS transaction_id) AS p
    LEFT JOIN gpnip.gold.payment_risk AS r ON p.transaction_id = r.transaction_id
    WHERE NOT EXISTS (SELECT 1 FROM gpnip.review.fraud_decisions WHERE decision_id = :decision_id)
"""

# All decisions about one payment.
HISTORY = """
    SELECT date_format(from_utc_timestamp(decided_at, :zone), 'yyyy-MM-dd HH:mm:ss') AS time,
           fraud_status, model_decision AS model_said, comment, decided_by
    FROM gpnip.review.fraud_decisions
    WHERE transaction_id = :id
    ORDER BY decided_at DESC
"""

# :words is looked for in every column that a person would search. An empty text is in all of them.
DECISIONS = """
    SELECT
      date_format(from_utc_timestamp(d.decided_at, :zone), 'yyyy-MM-dd HH:mm:ss') AS time,
      d.transaction_id, coalesce(f.card_id, p.card_id) AS card_id,
      d.fraud_status, d.model_decision AS model_said, d.comment, d.decided_by
    FROM gpnip.review.fraud_decisions        AS d
    LEFT JOIN gpnip.gold.fact_payments       AS f ON d.transaction_id = f.transaction_id
    LEFT JOIN gpnip.realtime.purchases       AS p ON d.transaction_id = p.transaction_id
    WHERE CAST(from_utc_timestamp(d.decided_at, :zone) AS DATE)
          BETWEEN CAST(:first_day AS DATE) AND CAST(:last_day AS DATE)
      AND (:fraud_status = 'ALL' OR d.fraud_status = :fraud_status)
      AND contains(
        lower(concat_ws(' ', d.transaction_id, f.card_id, p.card_id, f.customer_id, p.customer_id,
                        d.comment, d.decided_by)),
        lower(:words))
    ORDER BY d.decided_at DESC, d.transaction_id
    LIMIT 500
"""
