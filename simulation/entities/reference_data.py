
ISSUERS = (
    {"issuer_id": "iss-001", "issuer_name": "Global Union Bank", "country_code": "US"},
    {"issuer_id": "iss-002", "issuer_name": "Meridian Financial", "country_code": "GB"},
    {"issuer_id": "iss-003", "issuer_name": "Pacific Commercial Bank", "country_code": "SG"},
    {"issuer_id": "iss-004", "issuer_name": "Continental Banking Group", "country_code": "DE"},
    {"issuer_id": "iss-005", "issuer_name": "Eastern Digital Bank", "country_code": "IN"},
)

ACQUIRERS = (
    {"acquirer_id": "acq-001", "acquirer_name": "Global Merchant Acquiring", "country_code": "US"},
    {"acquirer_id": "acq-002", "acquirer_name": "Meridian Acquiring Services", "country_code": "GB"},
    {"acquirer_id": "acq-003", "acquirer_name": "Pacific Payment Services", "country_code": "SG"},
    {"acquirer_id": "acq-004", "acquirer_name": "Continental Acquiring", "country_code": "DE"},
    {"acquirer_id": "acq-005", "acquirer_name": "Eastern Payment Solutions", "country_code": "IN"},
)

PAYMENT_GATEWAYS = (
    {"gateway_id": "gw-001", "gateway_name": "Northstar Gateway"},
    {"gateway_id": "gw-002", "gateway_name": "Meridian Gateway"},
    {"gateway_id": "gw-003", "gateway_name": "Pacific Gateway"},
)

GEOGRAPHIES = (
    {
        "country_code": "US",
        "country": "United States",
        "cities": ("New York", "Chicago", "San Francisco", "Austin"),
        "currency_code": "USD",
    },
    {
        "country_code": "GB",
        "country": "United Kingdom",
        "cities": ("London", "Manchester", "Birmingham", "Edinburgh"),
        "currency_code": "GBP",
    },
    {
        "country_code": "SG",
        "country": "Singapore",
        "cities": ("Singapore",),
        "currency_code": "SGD",
    },
    {
        "country_code": "DE",
        "country": "Germany",
        "cities": ("Berlin", "Munich", "Hamburg", "Frankfurt"),
        "currency_code": "EUR",
    },
    {
        "country_code": "IN",
        "country": "India",
        "cities": ("Mumbai", "Pune", "Bengaluru", "Delhi"),
        "currency_code": "INR",
    },
)

MERCHANT_CATEGORIES = (
    {"mcc": "5411", "category": "GROCERY"},
    {"mcc": "5812", "category": "RESTAURANT"},
    {"mcc": "5311", "category": "DEPARTMENT_STORE"},
    {"mcc": "5732", "category": "ELECTRONICS"},
    {"mcc": "4511", "category": "AIRLINES"},
    {"mcc": "5541", "category": "FUEL"},
    {"mcc": "5912", "category": "PHARMACY"},
    {"mcc": "7995", "category": "ENTERTAINMENT"},
    {"mcc": "5651", "category": "CLOTHING"},
    {"mcc": "5814", "category": "FAST_FOOD"},
)
