# ADR 0032 — A fraud model beside the rules

Status: accepted

## Context

The simulator's rules (ADR 0007) find 72% of the frauds, and 6 of 10 payments they flag are
honest. With the labels (ADR 0031) a model can learn the patterns itself.

## Decision

1. **Features** come only from the payment and earlier payments of the same card. Nothing
   that happens later, such as a chargeback, and not the score of the rules.
2. **The split is by time:** the oldest 60% to train, the next 20% to choose the limits,
   the newest 20% to test. A random split would let the model learn from the future.
   History and live payments are split on their own and then put together. Live customers behave
   differently: 10% of the honest payments belong to a tour through several shops, which the
   history does not have. Trained on the history alone, the model stopped 59% of these shoppers in
   a test, and 9% after this change, while it still found 94% of the live frauds (before: 95%).
   In Databricks the model trained this way reached an average precision of 0.959 on the newest
   payments, the one before it 0.937.
3. **Gradient boosting with scikit-learn** on one machine. The data fits into memory, so
   distributed training would only add parts.
4. **Three answers instead of two:** OK, CHALLENGE (ask for an OTP) and BLOCK. One large
   purchase abroad looks the same for a thief and a tourist, so it is asked, not refused.
5. **The model is in Unity Catalog,** and the alias `champion` marks the version in use. The
   limits are tags of the version, so a model and its limits always belong together.
6. **Training is a job of its own, with a monthly schedule.** A new model becomes the champion only
   if it beats the present one on the same test payments. Otherwise it stays in MLflow.
7. **The daily job scores only new payments.** Every row names the model version. A new
   champion scores everything again.
8. The notebooks that train and use the model name their environment version, because a
   saved scikit-learn model should be opened with the version that saved it.

## Consequences

- On the newest 411,408 payments, BLOCK and CHALLENGE find 95% of the frauds and disturb
  3,369 honest payments. The rules find 72% and disturb 9,563.
- The frauds are simulated and follow four clear patterns. Real fraud is harder.
- The champion may have learned from payments that are in a later test part. It then looks
  a little better than it is, so a new model has to be clearly better.
- The rules stay: they decide during the simulation, and they are what the model is
  compared with.
