"""Which batch files belong to a backfill."""


def batch_files(value):
    """'2' -> ['batch-002.jsonl'];  '1-3' -> the files of batches 1, 2 and 3."""
    first, dash, last = value.strip().partition("-")
    last = last if dash else first

    if not (first.isdecimal() and last.isdecimal() and 0 < int(first) <= int(last)):
        raise ValueError(f"Give a batch or a range, for example 2 or 1-9, not {value!r}")

    return [f"batch-{number:03d}.jsonl" for number in range(int(first), int(last) + 1)]
