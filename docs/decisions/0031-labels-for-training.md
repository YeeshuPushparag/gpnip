# ADR 0031 — Databricks may read the fraud labels, for training only

Status: accepted

## Context

The simulator writes the true answers, which payment is fraud, to `labels/`. Databricks
could not read them, so that no table and no rule could use them by mistake. A model
cannot learn without them.

## Decision

1. The role `gpnip-databricks-s3` may read `labels/` as well as `historical/`. It still
   cannot write.
2. In Databricks the folder is an external location of its own, `gpnip_labels`. Loading
   `historical/` can therefore never bring in a label.
3. The labels go to the schema `gpnip.ml`. Nobody gets rights on it; analysts still see
   Gold only.
4. Labels are used as the answers for training and testing, never as an input of the
   model or of a table in Bronze, Silver or Gold.

## Consequences

- A real company gets these answers weeks later, from customers and investigators.
  Here they exist from the start, so results look better than in real life.
