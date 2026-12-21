# GPNIP — Payment Transaction Lifecycle

## 1. Overview

A payment transaction moves through multiple processing stages. Each stage generates an independent event associated with the original transaction.

A transaction maintains a stable transaction_id throughout its lifecycle.

## 2. Primary Transaction Flow

```text
Payment Initiated
       |
       v
Authorization Requested
       |
       v
Authorization Decision
       |
       +--------------------+
       |                    |
       v                    v
    Approved             Declined
       |
       v
     Capture
       |
       v
    Clearing
       |
       v
   Settlement
```

## 3. Additional Lifecycle Events

### Pre-authorization (cardholder authentication)
- AUTHENTICATION_CHALLENGE_REQUESTED
- AUTHENTICATION_SUCCEEDED
- AUTHENTICATION_FAILED
- AUTHENTICATION_EXPIRED

These occur before the authorization decision and take the first event sequence
numbers. A successful authentication does not guarantee approval; the authorization
decision is separate. See `docs/decisions/0001-event-evolution.md` and
`docs/decisions/0008-risk-based-authentication.md`.

A challenge is always a request followed by exactly one outcome:

```
AUTHENTICATION_CHALLENGE_REQUESTED -> AUTHENTICATION_SUCCEEDED
                                   -> AUTHENTICATION_FAILED
                                   -> AUTHENTICATION_EXPIRED
```

Payments that need no challenge carry no authentication events and keep
authorization at sequence 1. Payload (`schema_version` 1.1), identical on all four
events apart from `authentication_status`:

| Field | Meaning |
|---|---|
| `authentication_id` | `authn-<transaction_id>` |
| `challenge_method` | `SMS_OTP`, `APP_PUSH` or `BIOMETRIC` (simulated; no code is ever generated) |
| `authentication_status` | `PENDING`, `SUCCEEDED`, `FAILED` or `EXPIRED`, matching the event type |
| `risk_score`, `risk_level` | The fraud engine's assessment that led to the decision |

How authentication affects the authorization decision (ADR 0009):

| Authentication result | Authorization |
|---|---|
| No events (frictionless) | Issuer rules decide |
| `AUTHENTICATION_SUCCEEDED` | Issuer rules still decide; success does not guarantee approval |
| `AUTHENTICATION_FAILED` or `AUTHENTICATION_EXPIRED` | Declined, response code `05` |
| Decision `DECLINE` (high risk, no events) | Declined, response code `59` (suspected fraud) |

Issuer rules (invalid transaction, limits, restricted card) are checked first, so a
payment that breaks one carries that code instead.

### Authorization
- AUTHORIZATION_REQUESTED
- AUTHORIZATION_APPROVED
- AUTHORIZATION_DECLINED

### Capture
- CAPTURE_REQUESTED
- CAPTURE_COMPLETED
- PARTIAL_CAPTURE

### Clearing
- CLEARING_SUBMITTED
- CLEARING_ACCEPTED
- CLEARING_REJECTED

### Settlement
- SETTLEMENT_INITIATED
- SETTLEMENT_COMPLETED
- SETTLEMENT_FAILED

### Reversal
- REVERSAL_REQUESTED
- REVERSAL_COMPLETED

### Refund
- REFUND_REQUESTED
- REFUND_COMPLETED
- REFUND_FAILED

### Dispute and Chargeback
- DISPUTE_OPENED
- DISPUTE_UPDATED
- CHARGEBACK_INITIATED
- CHARGEBACK_COMPLETED
- CHARGEBACK_REVERSED

### Operational Events
- TRANSACTION_TIMEOUT
- PROCESSING_ERROR

## 4. Business Rules

1. Every transaction has a unique transaction_id.
2. Every event has a unique event_id.
3. A declined authorization cannot proceed to successful capture or settlement.
4. Capture must reference an approved authorization.
5. Partial captures must not exceed the authorized amount in aggregate.
6. Clearing must reference eligible captured transactions.
7. Settlement must reference accepted clearing records.
8. A reversal is distinct from a refund.
9. Refunds must reference an eligible original transaction and cannot exceed the eligible captured amount in aggregate.
10. A dispute must reference an existing transaction.
11. A chargeback must reference a relevant transaction and dispute.
12. Every event must preserve its original event timestamp.

## 5. Event Identification

Every lifecycle event must contain:

| Field | Description |
|---|---|
| event_id | Unique event identifier |
| transaction_id | Original transaction identifier |
| correlation_id | Identifier linking related processing activity |
| event_type | Lifecycle event type |
| event_timestamp | Time the business event occurred |
| event_sequence | Sequence assigned within the transaction lifecycle |
| schema_version | Event schema version |
| source_system | System generating the event |

## 6. Event Processing Requirements

The platform must support:

- Duplicate event detection.
- Out-of-order event processing.
- Late-arriving events.
- Event replay and reprocessing.
- Transaction lifecycle reconstruction.
- Partial captures and multiple refunds.
- Invalid transition detection.
- Event correlation across payment processing stages.

## 7. Important Design Distinctions

### Reversal vs Refund

A reversal cancels or releases an authorization or reverses an eligible payment operation before or during completion.

A refund is a separate financial operation that returns money from an already captured payment.

### Transaction vs Transaction Event

A transaction represents the payment business entity.

A transaction event represents an individual occurrence during its lifecycle.

One transaction can have multiple events.

### Transaction vs Settlement

A transaction is not the same as a settlement record. Settlement can aggregate multiple eligible clearing records.

