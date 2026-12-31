# ADR 0042 — An app where a person decides about fraud

Status: accepted

## Context

The rules and the model only suspect. In a payment company an analyst looks at the suspicious payments, sees the
whole story and decides. A dashboard cannot do that: it shows results but saves nothing, and an open page does not
change by itself.

## Decision

1. A **Databricks App** with Streamlit, deployed with the bundle: pages Live, To check, Investigate and Decisions.
2. **The payment never changes.** A decision is a new row in `gpnip.review.fraud_decisions`: who, when, what, why, and
   what the model said at that moment. Delta refuses to change or delete rows (`delta.appendOnly`). The view
   `fraud_status` gives the newest decision for each payment.
3. **The app has a login of its own and few rights:** read the tables it shows, add decisions, nothing else. It cannot
   read the customers, nor the true answers that the model is measured with. For the cardholder it asks the function
   `security.cardholder`, with the email of the analyst: people in `security.access_list` with permission see name and
   email, everyone else `***`. A mask on the table would not work here, since it would only see the app.
4. The page Live asks again every 5 seconds, and stops after 60 minutes.
5. **The training takes the analyst's last word** instead of the known answer. "Under review" counts as undecided.
6. A deployment does not start the app, because it uses compute. Jenkins switches it on and off.
7. A payment of this moment comes from `gpnip.realtime`, an older one from Gold, so both can be investigated.

## Consequences

- Every click asks the SQL warehouse, which takes about a second or more. For many analysts at once, a database made
  for single rows (Lakebase) would fit better.
- The app and the warehouse use compute while a page is open. The Free Edition stops an app after 24 hours.
- The model learns from the decisions, but only once they are older than the newest 20% of the payments: those are the
  test, which always uses the true answers.
