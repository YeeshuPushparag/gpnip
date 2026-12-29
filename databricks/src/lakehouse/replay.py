"""Repair broken events, as far as the event itself holds the right value."""
import json
import re
from datetime import datetime, timezone

DAY_FIRST = ("%d.%m.%Y %H:%M:%S.%f", "%d.%m.%Y %H:%M:%S")


def repair(key, value):
    """(key, value) of the repaired event, or None if nothing can be repaired.

    Changes only the wrong place in the text, so everything else stays as it was sent.
    """
    try:
        event = json.loads(value)
    except (TypeError, ValueError):
        return None

    if not isinstance(event, dict):
        return None

    old = key, value

    if event.get("transaction_id") is None and key:
        value = _put(value, "transaction_id", "null", json.dumps(key))
    elif isinstance(event.get("transaction_id"), str):
        key = event["transaction_id"]

    time = event.get("event_timestamp")

    if isinstance(time, str) and (right := _iso(time)):
        value = _put(value, "event_timestamp", re.escape(json.dumps(time)), json.dumps(right))

    return None if (key, value) == old else (key, value)


def event_id_in(value):
    """The event_id in a text that may be cut off, or None."""
    found = re.search(r'"event_id"\s*:\s*"([^"]+)"', value or "")
    return found.group(1) if found else None


def _put(text, field, old, new):
    return re.sub(rf'("{field}"\s*:\s*){old}', lambda match: match.group(1) + new, text, count=1)


def _iso(text):
    for form in DAY_FIRST:
        try:
            return datetime.strptime(text, form).replace(tzinfo=timezone.utc).isoformat()
        except ValueError:
            continue

    return None
