# ADR 0037 — The gateway gives a payment its time

Status: accepted

## Context

Live payments had purchase dates spread over 90 days; only their arrival in Kafka was live. A
card company registers a payment at the moment it happens, and the money moves days later.

## Decision

1. `producers.gateway` is the first system that sees a payment. It takes cases from the pool
   (ADR 0036), gives them the **present time** and sends them: a random number between 500 and
   850 payments a minute, at random moments.
2. **The waiting list goes first.** When a case has several payments, the first goes out at once
   and the others at their exact time. The gateway does not know which case is an attack.
3. Payments, OTP steps and approvals go to **Kafka and S3** at once. Capture, clearing,
   settlement, refunds, reversals and disputes go to `waiting/<date>/` in S3, one folder for each
   day in Indian time, and never to Kafka. Nothing reads that folder before its day.
4. Without Kafka (`--no-kafka`) everything works the same, to S3 only.
5. The waiting list is an **SQLite file** on the server. What happens in one second is one
   transaction. An event leaves the list only when Kafka has confirmed it.
6. A pool is marked in `pool/taken/` before its first payment, so a new server never gives the
   same payments a second time.

## Consequences

- After a crash nothing is lost. Some events can be sent twice, with the same id; Silver counts
  them once. What was missed is sent late with its original time: real late data.
- A settlement gets to S3 only after its payment was sent.
- When the server is **replaced**, its disk goes with it: payments still on the waiting list and
  the rest of its pool are never sent. A stop before that brings everything that was sent to S3.
- Large purchases at night wait on the server until 01:00 UTC and then come at most one a minute.
