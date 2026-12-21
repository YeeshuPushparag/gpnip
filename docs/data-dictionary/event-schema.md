# GPNIP — Canonical Event Schema

## 1. Purpose

Define a consistent event contract across all payment domains.

Every event published to Amazon MSK must follow a common envelope, with event-specific payload fields.

## 2. Common Event Envelope

| Field | Data Type | Required | Description |
|---|---|---|---|
| event_id | STRING | Yes | Globally unique event identifier |
| transaction_id | STRING | Yes | Associated transaction identifier |
| correlation_id | STRING | Yes | Identifier linking related processing events |
| event_type | STRING | Yes | Type of business event |
| event_timestamp | TIMESTAMP | Yes | Business event occurrence time in UTC |
| event_sequence | LONG | Yes | Sequence assigned within a transaction lifecycle |
| schema_version | STRING | Yes | Event contract version |
| source_system | STRING | Yes | Originating system |
| payload | OBJECT | Yes | Event-specific business data |

## 3. Event Payloads

The payload structure depends on event_type.

### Authorization

| Field | Data Type | Required |
|---|---|---|
| authorization_id | STRING | Yes |
| authorization_status | STRING | Yes |
| requested_amount | DECIMAL | Yes |
| currency_code | STRING | Yes |
| response_code | STRING | Yes |
| issuer_id | STRING | Yes |

### Capture

| Field | Data Type | Required |
|---|---|---|
| capture_id | STRING | Yes |
| authorization_id | STRING | Yes |
| capture_amount | DECIMAL | Yes |
| currency_code | STRING | Yes |
| capture_status | STRING | Yes |

### Clearing

| Field | Data Type | Required |
|---|---|---|
| clearing_id | STRING | Yes |
| capture_id | STRING | Yes |
| clearing_amount | DECIMAL | Yes |
| currency_code | STRING | Yes |
| clearing_status | STRING | Yes |

### Settlement

| Field | Data Type | Required |
|---|---|---|
| settlement_id | STRING | Yes |
| clearing_id | STRING | Yes |
| settlement_amount | DECIMAL | Yes |
| settlement_currency | STRING | Yes |
| settlement_status | STRING | Yes |
| settlement_timestamp | TIMESTAMP | Yes |

### Refund

Event types: `REFUND_REQUESTED`, `REFUND_COMPLETED`, `REFUND_FAILED`
(`schema_version` 1.1). A refund is its own transaction: it has its own
`transaction_id`, shares the original payment's `correlation_id`, and references
the original through `original_transaction_id`.

| Field | Data Type | Required |
|---|---|---|
| refund_id | STRING | Yes |
| original_transaction_id | STRING | Yes |
| refund_amount | DECIMAL | Yes |
| currency_code | STRING | Yes |
| refund_status | STRING (`REQUESTED`, `COMPLETED`, `FAILED`) | Yes |
| failure_reason | STRING (`CARD_CLOSED`, `ACCOUNT_BLOCKED`, `ISSUER_UNAVAILABLE`) | Only on `REFUND_FAILED` |

A refund is `REFUND_REQUESTED` (sequence 1), then at most one `REFUND_COMPLETED`
or `REFUND_FAILED` (sequence 2). Refunds in aggregate cannot exceed the captured
amount; failed refunds do not count against it.

### Reversal

Event types: `REVERSAL_REQUESTED`, `REVERSAL_COMPLETED`
(`schema_version` 1.1). A reversal releases part or all of an authorization
that was not captured. Like a refund it is its own transaction: it has its own
`transaction_id`, shares the original payment's `correlation_id`, and references
the original through `original_transaction_id`.

| Field | Data Type | Required |
|---|---|---|
| reversal_id | STRING | Yes |
| original_transaction_id | STRING | Yes |
| authorization_id | STRING | Yes |
| reversal_amount | DECIMAL | Yes |
| currency_code | STRING | Yes |
| reversal_status | STRING (`REQUESTED`, `COMPLETED`) | Yes |
| reversal_reason | STRING (`CUSTOMER_CANCELLED`, `MERCHANT_CANCELLED`, `ORDER_PARTIALLY_FULFILLED`, `PROCESSING_ERROR`, `TIMEOUT`) | Yes |

A reversal is `REVERSAL_REQUESTED` (sequence 1), then at most one
`REVERSAL_COMPLETED` (sequence 2). Captured plus reversed amounts cannot exceed
the authorized amount; a requested reversal already holds its amount.

### Dispute and chargeback

Event types: `DISPUTE_OPENED`, `DISPUTE_UPDATED`, `CHARGEBACK_INITIATED`,
`CHARGEBACK_COMPLETED`, `CHARGEBACK_REVERSED` (`schema_version` 1.1). A dispute is
its own transaction: it has its own `transaction_id`, shares the original
payment's `correlation_id`, and references the original through
`original_transaction_id`. The whole case, chargeback included, is one
transaction.

| Field | Data Type | Required |
|---|---|---|
| dispute_id | STRING | Yes |
| original_transaction_id | STRING | Yes |
| dispute_reason_code | STRING (`FRAUD`, `PRODUCT_NOT_RECEIVED`, `NOT_AS_DESCRIBED`, `DUPLICATE_PROCESSING`, `CREDIT_NOT_PROCESSED`, `INCORRECT_AMOUNT`) | Yes |
| disputed_amount | DECIMAL | Yes |
| currency_code | STRING | Yes |
| dispute_status | STRING (`OPENED`, `UNDER_REVIEW`, `WITHDRAWN`, `CHARGEBACK_INITIATED`, `CHARGEBACK_COMPLETED`, `CHARGEBACK_REVERSED`) | Yes |
| chargeback_id | STRING | Only on chargeback events |

`DISPUTE_UPDATED` carries `UNDER_REVIEW` or `WITHDRAWN`; every other event type
carries the one status it is named after. Legal status paths:

```text
OPENED -> [UNDER_REVIEW] -> WITHDRAWN
OPENED -> [UNDER_REVIEW] -> CHARGEBACK_INITIATED -> CHARGEBACK_COMPLETED
                                                 -> CHARGEBACK_REVERSED
```

Active disputes plus requested or completed refunds cannot exceed the captured
amount. A dispute holds its amount until it is withdrawn or its chargeback is
reversed (the merchant wins). Disputes must open after the first capture and
within 120 days of the last one.

### Fraud signal

Event type: `FRAUD_SIGNAL_RAISED` (`schema_version` 1.1). Raised by the fraud
engine after the authorization decision for a payment scored MEDIUM or HIGH
risk. Like a refund, it is its own transaction: it has its own `transaction_id`
(`fraud-signal-<original>`), shares the payment's `correlation_id`, and
references the payment through `original_transaction_id`.

| Field | Data Type | Required |
|---|---|---|
| signal_id | STRING | Yes |
| original_transaction_id | STRING | Yes |
| risk_score | INTEGER (0 to 100) | Yes |
| risk_level | STRING (`MEDIUM`, `HIGH`) | Yes |
| rules_triggered | ARRAY of STRING (unique rule names such as `HIGH_VELOCITY`) | Yes |
| model_version | STRING | Yes |

A signal is a single event (sequence 1) and follows the authorization decision
of the payment it concerns. It never carries ground-truth fraud labels; those are
a separate dataset (see `fraud-labels.md`). The score is analytical, not an
authorization decision.

## 4. Serialization Standards

- Event transport format: JSON.
- Character encoding: UTF-8.
- Timestamps: ISO 8601 UTC.
- Monetary values: Decimal representation, never binary floating-point values.
- Currency codes: ISO 4217.
- Identifiers: Strings.
- Schema versioning: Explicit version field.

## 5. Event Identification and Idempotency

- event_id uniquely identifies an event.
- transaction_id identifies the payment transaction.
- correlation_id links related processing activities.
- Duplicate event detection uses event_id.
- Reprocessing must not create duplicate business records.
- Event sequence must be assigned consistently by the transaction lifecycle simulator.

## 6. Kafka Partitioning

Use transaction_id as the Kafka message key for transaction lifecycle events.

This ensures events with the same key are routed to the same partition within a topic.

Kafka ordering is guaranteed within a partition, not across multiple topics.

## 7. Schema Evolution

- Every event carries a schema_version.
- Additive optional fields should be preferred for backward-compatible changes.
- Existing field meanings and data types must not change silently.
- Breaking changes require a new schema version.
- Consumers must handle supported schema versions explicitly.

## 8. Data Engineering Requirements

Databricks ingestion must support:

- JSON parsing.
- Schema validation.
- Invalid event quarantine.
- Schema evolution.
- Event deduplication.
- Event-time processing.
- Late-arriving events.
- Event replay.
- Transaction lifecycle reconstruction.
