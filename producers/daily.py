"""The bank's daily file: what happened to older payments until the end of a day.

    python -m producers.daily --bucket gpnip-data-<account id>                      yesterday
    python -m producers.daily --bucket ... --date 2026-12-31

The gateway keeps every capture, clearing, settlement, refund, reversal and dispute in
``waiting/<date>/``. This takes the days that are over and writes one file for each kind to
``historical/<domain>/daily-<date>.jsonl``, where Databricks reads it.

It looks at **all** days up to the date, not only at the last one: a night without Airflow is
made up for, and a payment that was sent late can bring steps whose day is already over.

    deliveries/plan-<date>.json    written first: which waiting files belong to this delivery
    deliveries/daily-<date>.json   written last: the files and counts; its existence means the
                                   delivery is complete

Nothing in S3 is deleted or overwritten. After a crash the same plan is used again, so the
files are the same too, and no event is delivered twice.
"""
import argparse
import json
import re
import tempfile
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from boto3.exceptions import Boto3Error

from producers.options import ERRORS, fail, s3_client
from simulation.driver.domains import domain_of
from simulation.upload.s3 import Item, sha256_of, upload_items

WAITING = re.compile(r"^waiting/(\d{4}-\d{2}-\d{2})/.+\.jsonl$")


def plan_key(day: date) -> str:
    return f"deliveries/plan-{day}.json"


def delivery_key(day: date) -> str:
    return f"deliveries/daily-{day}.json"


def _keys(client, bucket: str, prefix: str) -> list[str]:
    pages = client.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix)
    return [item["Key"] for page in pages for item in page.get("Contents", [])]


def _read(client, bucket: str, key: str) -> bytes:
    return client.get_object(Bucket=bucket, Key=key)["Body"].read()


def make_plan(client, bucket: str, day: date) -> list[str]:
    """The waiting files of this delivery: due by the end of the day, in no other plan."""
    keys = _keys(client, bucket, "deliveries/plan-")

    if plan_key(day) in keys:  # a delivery that was interrupted
        return json.loads(_read(client, bucket, plan_key(day)))["waiting"]

    taken = {name for key in keys for name in json.loads(_read(client, bucket, key))["waiting"]}
    chosen = sorted(
        key for key in _keys(client, bucket, "waiting/")
        if (match := WAITING.match(key)) and date.fromisoformat(match.group(1)) <= day and key not in taken)
    client.put_object(
        Bucket=bucket, Key=plan_key(day), IfNoneMatch="*", ServerSideEncryption="AES256",
        ContentType="application/json", Body=json.dumps({"waiting": chosen}, indent=2).encode())

    return chosen


def collect(client, bucket: str, waiting: list[str]) -> dict[str, list[str]]:
    """domain -> its events as lines, the oldest first."""
    found = defaultdict(list)

    for key in waiting:
        for text in _read(client, bucket, key).splitlines():
            line = json.loads(text)
            record = line["record"]

            if domain_of(record["event_type"]) != line["domain"]:
                raise ValueError(f"{record['event_type']} in {key} does not belong to {line['domain']}.")

            found[line["domain"]].append((
                datetime.fromisoformat(line["due"]), record["transaction_id"], record["event_sequence"],
                json.dumps(record, sort_keys=True, separators=(",", ":"))))

    return {domain: [row[-1] for row in sorted(rows)] for domain, rows in sorted(found.items())}


def deliver(client, bucket: str, day: date) -> dict | None:
    """Deliver everything up to this day. Returns the summary, or None if that is done already."""
    if delivery_key(day) in _keys(client, bucket, delivery_key(day)):
        return None

    waiting = make_plan(client, bucket, day)

    with tempfile.TemporaryDirectory() as folder:
        items, files = [], {}

        def add(key: str, text: str) -> Item:
            path = Path(folder) / key
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8", newline="\n")
            items.append(Item(path, key, sha256_of(path), path.stat().st_size))
            return items[-1]

        for domain, lines in collect(client, bucket, waiting).items():
            item = add(f"historical/{domain}/daily-{day}.jsonl", "".join(f"{line}\n" for line in lines))
            files[item.key] = {"records": len(lines), "sha256": item.sha256}

        summary = {"date": str(day), "waiting_files": len(waiting), "files": files}
        add(delivery_key(day), json.dumps(summary, indent=2, sort_keys=True) + "\n")
        upload_items(client, bucket, items)

    return summary


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m producers.daily", description="Deliver the settlements and the like of the days that are over.")
    parser.add_argument("--bucket", required=True, help="data bucket")
    parser.add_argument("--date", type=date.fromisoformat, help="last day of the delivery (default: yesterday)")
    parser.add_argument("--zone", default="Asia/Kolkata", help="time zone of the days, as in producers.gateway")
    parser.add_argument("--region", default="ap-south-1")
    return parser


def main(argv=None, client=None) -> int:
    args = build_parser().parse_args(argv)
    today = datetime.now(ZoneInfo(args.zone)).date()
    day = args.date or today - timedelta(days=1)

    try:
        if day >= today:
            raise ValueError(f"{day} is not over yet in {args.zone}.")

        summary = deliver(client or s3_client(args), args.bucket, day)
    except (*ERRORS, Boto3Error) as error:
        return fail(error)

    if summary is None:
        print(f"The delivery of {day} was made before; nothing changed.")
        return 0

    print(f"Delivery of {day}, from {summary['waiting_files']} waiting files:")

    for key, info in summary["files"].items():
        print(f"  {key:<48}{info['records']:>9}")

    if not summary["files"]:
        print("  nothing was due")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
