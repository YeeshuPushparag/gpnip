"""Damage a few settlement events on purpose, to test how broken events are handled.

Each kind is a mistake that real producers make. The first three can be repaired from
the event itself (databricks/src/lakehouse/replay.py); a cut-off event cannot, it has to be
published again.
"""
import random
from dataclasses import replace
from datetime import datetime

from producers.batch import Batch, Event

# Only settlements: the money is then visibly missing until the events are repaired, and no
# later event of the payment depends on them.
TOPIC = "payment.settlements"


def _wrong_key(event: Event) -> Event:
    return replace(event, key=f"wrong-{event.key}")


def _no_transaction_id(event: Event) -> Event:
    old, new = f'"transaction_id":"{event.key}"'.encode(), b'"transaction_id":null'
    return replace(event, value=event.value.replace(old, new))


def _other_time_format(event: Event) -> Event:
    old = event.timestamp.isoformat()
    new = datetime.strftime(event.timestamp, "%d.%m.%Y %H:%M:%S.%f")
    return replace(event, value=event.value.replace(
        f'"event_timestamp":"{old}"'.encode(), f'"event_timestamp":"{new}"'.encode()))


def _cut_off(event: Event) -> Event:
    return replace(event, value=event.value[:len(event.value) // 2])


KINDS = (_wrong_key, _no_transaction_id, _other_time_format, _cut_off)


def damage(events, batch: Batch, count: int):
    """The same events, with ``count`` settlements of the batch damaged, every kind in turn."""
    settlements = batch.counts.get(TOPIC, 0)

    if count > settlements:
        raise ValueError(f"Batch {batch.number} has only {settlements} settlements to damage.")

    # The same batch always gets the same damage.
    places = sorted(random.Random(batch.number).sample(range(settlements), count))
    chosen = {place: KINDS[n % len(KINDS)] for n, place in enumerate(places)}
    seen = 0

    for event in events:
        if event.topic == TOPIC:
            if seen in chosen:
                event = chosen[seen](event)

            seen += 1

        yield event
