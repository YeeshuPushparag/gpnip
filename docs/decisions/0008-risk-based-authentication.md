# ADR 0008 — Risk-based authentication (OTP simulation)

Status: accepted

## Context

Cardholder authentication (an OTP or 3-D Secure style challenge) happens before
the issuer's authorization decision. Challenging every payment would be bad
practice and bad data: real issuers keep friction low and spend it where risk is
high. The project also keeps the fraud, authentication and authorization engines
separate, has no customer login and sends no real SMS, and must never store a
password, PIN or CVV.

## Decision

- **Risk-based, three outcomes.** `simulation/authentication/engine.py` reads the
  fraud assessment's `risk_score` and decides, per transaction:
  `FRICTIONLESS` below 40, `CHALLENGE` from 40 to 69, `DECLINE` from 70. The
  thresholds belong to the frozen, validated `AuthenticationConfig` and are
  independent of the fraud engine's own level boundaries (they merely default to
  the same numbers).
- **Exemptions.** A medium-risk payment skips the challenge when it is
  card-present (`channel` is `POS`; the card is verified at the terminal) or low
  value (30.00 or less in the transaction's currency; currencies are not
  converted). A high-risk payment is never exempt. Both exemptions can be turned
  off.
- **Sampling.** One percent of low-risk, non-exempt purchases are challenged
  anyway, as issuers do, so the challenge path keeps producing data. It is
  seeded, so runs reproduce.
- **A challenge is only a method and an outcome.** Method is `SMS_OTP`,
  `APP_PUSH` or `BIOMETRIC`; the outcome is `SUCCEEDED` (90%), `FAILED` (6%) or
  `EXPIRED` (the rest). No one-time code, password, PIN or CVV exists anywhere,
  and the payload schema rejects unknown fields such as those.
- **Events.** A `CHALLENGE` produces `AUTHENTICATION_CHALLENGE_REQUESTED`
  (sequence 1) and one outcome event (sequence 2), `schema_version` 1.1,
  `source_system` `authentication_service`, sharing the payment's
  `transaction_id` and `correlation_id`. Authorization follows at sequence 3. The
  payment's own events are unchanged; frictionless payments carry no
  authentication events at all. The schema is additive.
- **Timing.** A new `authentication` stage (5 to 90 seconds) is how long the
  cardholder takes. An expired challenge lasts the configured timeout (5
  minutes) instead.
- **Lifecycle validation.** Pre-authorization events must now be a request then
  exactly one outcome. Reconciliation of a challenge (`reconcile_authentication`)
  also checks identity, consistent method and risk, status against event type and
  ordering around the authorization.
- **Separate decisions.** A successful challenge does not guarantee approval, and
  this step does not yet make a failed or expired challenge, or a `DECLINE`
  decision, decline the payment. That coupling is the authorization integration
  step. Until then the decision (`action`, `reason`) is a plain record.
- **PINs.** Nothing is stored. A later step can model a cardholder-verification
  method and a simulated PIN outcome for card-present payments on this same
  decision and outcome interface.

## Measured behaviour

On 3,000 generated transactions plus 3% injected fraud (seed 3, authentication
seed 7; 3,101 transactions):

| | Count | Share |
|---|---|---|
| Frictionless | 2,993 | 96.5% |
| Challenged | 56 | 1.8% |
| Declined | 52 | 1.7% |

Of the 56 challenges, 51 succeeded, 4 failed and 1 expired. 43 medium-risk
payments were exempt as card-present and 4 as low value. 63% of fraud met a
challenge or decline, against 1.5% of genuine spending.

## Consequences

- Fraud on card-present terminals that scores MEDIUM is waved through by the
  card-present exemption (37 fraud transactions were frictionless in the run
  above). That is realistic for a PIN-verified channel but is exactly the gap a
  simulated PIN outcome would close.
- One challenge per payment: retries, attempt counts and step-up between methods
  are not modelled.
- The low-value limit ignores exchange rates.
- Not wired to authorization yet; see above.
