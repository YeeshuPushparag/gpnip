# GPNIP — Entity Relationships

## 1. Core Business Entities

| Entity | Primary Identifier | Description |
|---|---|---|
| Customer | customer_id | Individual making payments |
| Card | card_id | Tokenized payment instrument |
| Merchant | merchant_id | Business accepting payments |
| Merchant Terminal | terminal_id | Physical or virtual transaction endpoint |
| Issuer | issuer_id | Institution issuing payment cards |
| Acquirer | acquirer_id | Institution processing merchant transactions |
| Payment Gateway | gateway_id | Connects merchant systems to acquiring infrastructure |
| Payment Network | network_id | Routes authorization requests |
| Currency | currency_code | Transaction and settlement currencies |
| Geography | geography_id | Country and regional reference data |

## 2. Entity Relationships

| Parent Entity | Child Entity | Relationship |
|---|---|---|
| Customer | Card | One-to-Many |
| Issuer | Card | One-to-Many |
| Merchant | Merchant Terminal | One-to-Many |
| Customer | Transaction | One-to-Many |
| Card | Transaction | One-to-Many |
| Merchant | Transaction | One-to-Many |
| Merchant Terminal | Transaction | One-to-Many |
| Issuer | Transaction | One-to-Many |
| Acquirer | Transaction | One-to-Many |
| Payment Gateway | Transaction | One-to-Many |
| Currency | Transaction | One-to-Many |

## 3. Transaction Relationships

Every transaction must reference the relevant business entities:

- customer_id
- card_id
- merchant_id
- terminal_id
- issuer_id
- acquirer_id
- gateway_id
- transaction_currency

The transaction_id remains the stable identifier throughout its lifecycle.

## 4. Geographic Relationships

Geography is a reference entity used to associate relevant business entities with their operating countries and regions.

It supports:
- Customer geography.
- Merchant location.
- Issuer country.
- Acquirer country.
- Cross-border transaction analysis.

## 5. Referential Integrity

The simulator must maintain referential integrity.

1. Every card must reference an existing customer and issuer.
2. Every merchant terminal must reference an existing merchant.
3. Every transaction must reference valid business entities.
4. Every transaction must reference a valid currency.
5. Every lifecycle event must reference an existing transaction.
6. Synthetic identifiers must remain unique within their respective entities.

## 6. Design Principles

- Use synthetic identifiers.
- Never generate real payment card credentials.
- Maintain consistent entity relationships.
- Separate reference entities from transactional entities.
- Keep transaction identity stable across lifecycle events.
- Support historical and incremental data generation.
- Preserve the ability to reconstruct transaction history.
