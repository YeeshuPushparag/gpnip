# ADR 0040 — Live fraud rules with a memory for each card

Status: accepted

## Context

Databricks has to find fraud in the live payments by itself: nobody marks them. The live events
had no card number; only the purchase record has it, and that went to S3 only.

## Decision

1. The gateway also sends the **purchase record** to Kafka: topic `payment.transactions`, key
   `card_id`, so the payments of one card stay in order.
2. The pipeline keeps a **memory for each card** (`transformWithStateInPandas`): its payments of
   the last 10 minutes and its last alarm. Two rules:
   - `CARD_TESTING`: 3 payments of at most 5.00 in one shop;
   - `MANY_PAYMENTS`: 5 payments in any shops.
3. **One alarm for each attack**, at the payment that breaks the rule, in
   `realtime.fraud_alerts`. After it the card is quiet for an hour.
4. A card without a payment for an hour is forgotten (a timer in event time).

## Consequences

- Sliding windows were tried first: 153 results for 19 attacks, and each only after its window
  had closed. The memory gave 19 alarms, 2.5 to 5 minutes earlier.
- On 174 fraudulent payments with the second rule alone, 19 of 22 fast attacks were found, 76
  payments came after the alarm, and no honest customer was disturbed.
- Attacks with one to three payments are not seen. The fraud model finds them at night.
- Payments that arrive more than 2 minutes late, for example after a stop of the gateway, are
  not watched live. The nightly job sees them.
- The alarm stops nothing. Declining a payment happens in the bank's own system.
