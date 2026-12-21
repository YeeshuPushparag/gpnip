# ADR 0009 — Authentication result feeds the authorization decision

Status: accepted

## Context

ADR 0008 produces authentication decisions and challenge events, but nothing
acted on them: a failed challenge could still be approved. Authentication and
authorization stay separate engines, so the link must be explicit and narrow.

## Decision

- `authorize_transaction` takes an optional `authentication_decision` next to the
  existing `pre_authorization_events`. Authentication never approves anything; it
  can only stop a payment:
  - A failed or expired challenge declines it with response code `05`.
  - An authentication `DECLINE` (high risk) declines it with `59`, suspected
    fraud.
  - A successful challenge or a frictionless decision changes nothing: the issuer
    rules decide, exactly as before.
- **Issuer rules come first.** Invalid transactions, unsupported currency, limits
  and restricted cards are checked before the authentication result, so their
  codes win when both apply.
- **Events are the truth.** A failed or expired challenge declines the payment
  from the events alone, even with no decision supplied. When a decision is
  supplied it must agree with the events (a challenge needs events and only a
  challenge has them; the outcomes must match), otherwise `ValueError`.
- **Backward compatible.** Without these arguments `authorize_transaction`
  behaves exactly as before. The authorization payload, schema and response-code
  field are unchanged (codes are plain strings); no new event or field.
- `authorize_transactions` accepts the output of `generate_authentication`
  (`authentication_decisions`, `authentication_events`) and requires a decision
  for every transaction when they are used.

## Consequences

- A transaction that fails authentication still gets an authorization event
  (declined, sequence 3 or 1), so the payment lifecycle stays complete and
  analytics see every attempt.
- `05` is shared by failed and expired challenges; the authentication events
  carry the difference. A distinct code would need review of the contract.
- On the 3,101-transaction sample, 37% of fraud is declined by authentication
  (`59` or `05`), against under 1% of genuine spending. Other fraud is stopped by
  issuer limits first, or passes (card-present medium risk, see ADR 0008).
