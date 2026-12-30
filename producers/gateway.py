"""The payment gateway: the first system of the card company that sees a payment.

    python -m producers.gateway --bucket gpnip-data-<account id> --state /data/gateway
    python -m producers.gateway --bucket ... --state ... --payments 200 400 --no-kafka

Every second:

  1. Whatever is due on the waiting list goes first: the second payment of an attack, the
     answer to an OTP.
  2. If this minute still has room, the next case is taken from the pool (simulation.pool,
     shuffled) and gets the present time. Its first payment goes out at once, the others
     go on the waiting list with their exact time.

Payments, OTP steps and approvals go to Kafka and to S3 (``historical/``, a file every 15
minutes). Capture, clearing, settlement, refunds, reversals and disputes happen later: they
go to ``waiting/<date>/`` in S3, one folder for each day, and never to Kafka.

The waiting list is on disk (producers.ledger). After a crash or a stop the gateway goes on
where it was, and what was missed is sent late with its original time. An event leaves the
waiting list only when Kafka confirmed it; after a crash some are sent twice with the same
event_id, and consumers ignore the copies.
"""
import argparse
import json
import random
import re
import signal
import tempfile
import threading
import time
from bisect import bisect_right
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from itertools import groupby, islice
from pathlib import Path
from zoneinfo import ZoneInfo

from boto3.exceptions import Boto3Error
from botocore.exceptions import BotoCoreError, ClientError
from confluent_kafka import Producer

from producers.connection import require_topics
from producers.ledger import Ledger, Waiting
from producers.options import ERRORS, fail, kafka_settings, s3_client
from producers.publish import DELIVERY, FLUSH_SECONDS
from simulation.driver.domains import topic_of
from simulation.pool.builder import may_start, stamp
from simulation.pool.files import SUMMARY_PATTERN, cases_key, read_cases, summary_key
from simulation.upload.s3 import Item, sha256_of, upload_items

# These are seen at the second they happen. Everything else waits for its day.
AT_ONCE = ("transactions", "authorizations")
TOPICS = tuple(topic_of(domain) for domain in AT_ONCE)

UPLOAD_PAUSE = timedelta(minutes=1)
S3_ERRORS = (BotoCoreError, ClientError, Boto3Error, OSError)


def taken_key(number: int) -> str:
    return f"pool/taken/pool-{number}.json"


def pool_of(record: dict) -> str:
    """The pool a record comes from; it is part of every transaction id."""
    return re.search(r"txn-b(\d+)-", record["transaction_id"]).group(1)


def plan_case(case: dict, start: datetime) -> list[Waiting]:
    """Give a case its time. Later steps hang on the approval of their own payment, so a
    settlement can never be there before its payment was sent."""
    items, approval = [], {}
    later = []

    for due, domain, record in stamp(case, start):
        if domain in AT_ONCE:
            items.append(Waiting(due, domain, record, []))

            if domain == "authorizations":
                approval[record["transaction_id"]] = items[-1]
        else:
            later.append((due, domain, record))

    for due, domain, record in later:
        payment = record["payload"].get("original_transaction_id", record["transaction_id"])
        approval[payment].later.append([due.isoformat(), domain, record])

    return items


class Pace:
    """How many payments may have been sent by now in this minute.

    Every minute gets a random number of payments at random moments.
    """

    def __init__(self, payments: tuple[int, int], rng: random.Random) -> None:
        self.payments, self.rng = payments, rng
        self.minute, self.moments, self.sent = None, [], 0

    def room(self, now: datetime) -> int:
        minute = now.replace(second=0, microsecond=0)
        passed = (now - minute).total_seconds()

        if minute != self.minute:
            first = self.minute is None
            self.minute = minute
            count = self.rng.randint(*self.payments)
            self.moments = sorted(self.rng.uniform(0, 60) for _ in range(count))
            # Started in the middle of a minute: the part that is over is not made up for.
            self.sent = bisect_right(self.moments, passed) if first else 0

        return max(0, bisect_right(self.moments, passed) - self.sent)


class Pools:
    """The cases of the pools in S3, one after another, each used once."""

    def __init__(self, client, bucket: str, ledger: Ledger, folder) -> None:
        self.client, self.bucket, self.ledger = client, bucket, ledger
        self.folder = Path(folder)
        self.reader = self.cases = None

    def _claim(self, number: int) -> bool:
        """Mark a pool as used by this gateway. A server that was replaced has a new
        gateway, which must not give the payments of an old pool a second time."""
        name = self.ledger.note("gateway")

        try:
            self.client.put_object(
                Bucket=self.bucket, Key=taken_key(number), IfNoneMatch="*",
                Body=json.dumps({"gateway": name}).encode(), ServerSideEncryption="AES256")
            return True
        except self.client.exceptions.ClientError as error:
            if error.response["Error"]["Code"] not in ("PreconditionFailed", "412"):
                raise

        body = self.client.get_object(Bucket=self.bucket, Key=taken_key(number))["Body"].read()
        return json.loads(body)["gateway"] == name

    def _numbers(self) -> list[int]:
        pages = self.client.get_paginator("list_objects_v2").paginate(Bucket=self.bucket, Prefix="pool/")
        found = [SUMMARY_PATTERN.match(item["Key"]) for page in pages for item in page.get("Contents", [])]
        return sorted(int(match.group(1)) for match in found if match)

    def _open(self, number: int, position: int) -> None:
        path = self.folder / f"pool-{number}.jsonl.gz"
        summary = json.loads(
            self.client.get_object(Bucket=self.bucket, Key=summary_key(number))["Body"].read())
        wanted = summary["files"][cases_key(number)]

        if not path.is_file() or sha256_of(path) != wanted:
            self.client.download_file(self.bucket, cases_key(number), str(path))

            if sha256_of(path) != wanted:
                raise ValueError(f"{cases_key(number)} does not match its checksum.")

        self.reader = read_cases(path)
        self.cases = islice(self.reader, position, None)

    def close(self) -> None:
        """Let go of the pool file: Windows does not delete a file that is open."""
        if self.reader:
            self.reader.close()

        self.reader = self.cases = None

    def next(self) -> dict | None:
        """The next case, or None if every pool is used up."""
        number, position = int(self.ledger.note("pool") or 0), int(self.ledger.note("position") or 0)

        if self.cases is None and number:
            self._open(number, position)

        while True:
            case = next(self.cases, None) if self.cases else None

            if case is not None:
                self.ledger.set_note("position", int(self.ledger.note("position")) + 1)
                return case

            following = next((n for n in self._numbers() if n > number and self._claim(n)), None)

            if following is None:
                return None

            self.close()
            (self.folder / f"pool-{number}.jsonl.gz").unlink(missing_ok=True)
            self._open(following, 0)
            self.ledger.set_note("pool", following)
            self.ledger.set_note("position", 0)
            number = following


class Kafka:
    """Sends purchases and events, and returns only when Kafka has confirmed every one."""

    def __init__(self, settings: dict) -> None:
        self.producer = Producer({**settings, **DELIVERY, "client.id": "gpnip-gateway"})
        require_topics(self.producer, TOPICS)

    def send(self, items: list[Waiting]) -> None:
        failures = []

        def on_delivery(error, message):
            if error is not None:
                failures.append(f"{message.topic()}: {error.str()}")

        for item in items:
            record = item.record
            message = {
                # Kafka keeps the order for one key: the payments of a card, the events of a payment.
                "topic": topic_of(item.domain),
                "key": record["card_id" if item.domain == "transactions" else "transaction_id"],
                "value": json.dumps(record, sort_keys=True, separators=(",", ":")).encode(),
                "headers": [("batch", pool_of(record).encode()),
                            ("event_type", record.get("event_type", "PURCHASE").encode())],
                "on_delivery": on_delivery,
            }

            while True:
                try:
                    self.producer.produce(**message)
                    break
                except BufferError:
                    self.producer.poll(0.5)

        unanswered = self.producer.flush(FLUSH_SECONDS)

        if failures or unanswered:
            reason = failures[0] if failures else "no answer"
            raise ValueError(f"Kafka did not confirm every event ({reason}). They stay on the waiting list.")


class Gateway:
    def __init__(self, client, bucket: str, folder, payments: tuple[int, int], *, kafka=None,
                 zone: str = "Asia/Kolkata", file_every: timedelta = timedelta(minutes=15),
                 clock=lambda: datetime.now(timezone.utc), rng=None, say=print) -> None:
        self.client, self.bucket, self.kafka = client, bucket, kafka
        self.zone, self.file_every, self.clock, self.say = ZoneInfo(zone), file_every, clock, say
        self.rng = rng or random.Random()
        self.ledger = Ledger(Path(folder) / "ledger.db")
        self.pools = Pools(client, bucket, self.ledger, folder)
        self.pace = Pace(payments, self.rng)
        self.next_file = clock() + file_every
        self.uploader = ThreadPoolExecutor(1)
        self.uploads, self.upload_after = {}, None
        self.minute, self.payments, self.events, self.empty = None, 0, 0, None
        self.night_minute = None
        self._upload_sealed()

    # ---- one second ----

    def tick(self) -> None:
        now = self.clock()
        self._report(now)

        with self.ledger.together():
            room = self.pace.room(now) - self.ledger.due_payments(now)

            for _ in range(max(0, room)):
                case = self._next_case(now)

                if case is None:
                    break

                self.ledger.wait(plan_case(case, self.clock()))

        self._deliver(self.clock())

        if now >= self.next_file:
            self.next_file = now + self.file_every
            self._seal(now)

        self._upload_sealed()

    def _next_case(self, now: datetime) -> dict | None:
        minute = now.replace(second=0, microsecond=0)

        # At most one case from the shelf a minute, or all would come at the stroke of one.
        if minute != self.night_minute and (found := self.ledger.shelved()) and may_start(found[1], now):
            self.night_minute = minute
            self.ledger.unshelve(found[0])
            return found[1]

        if self.empty == minute:  # look for a new pool once a minute
            return None

        while (case := self.pools.next()) is not None:
            if may_start(case, now):
                return case

            self.ledger.shelve(case)

        self.empty = minute
        self.say("The pool is empty: no new customers until simulation.pool makes the next one")
        return None

    def _deliver(self, moment: datetime) -> None:
        items = self.ledger.due(moment)

        if not items:
            return

        events = [item for item in items if item.domain != "transactions"]

        if self.kafka:
            self.kafka.send(items)

        out = []

        for item in items:
            out.append((f"historical/{item.domain}/batch-{pool_of(item.record)}", item.record))

            for due, domain, record in item.later:
                day = datetime.fromisoformat(due).astimezone(self.zone).date()
                out.append((f"waiting/{day}/batch-{pool_of(item.record)}",
                            {"due": due, "domain": domain, "record": record}))

        with self.ledger.together():
            self.ledger.done(items)
            self.ledger.send_out(out)

        payments = len(items) - len(events)
        self.pace.sent += payments
        self.payments += payments
        self.events += len(events)

    # ---- files ----

    def _seal(self, now: datetime) -> None:
        name = f"{now.astimezone(timezone.utc):%Y%m%dT%H%M%S%fZ}-{self.ledger.note('gateway')}"

        with self.ledger.together():
            self.ledger.seal(name)

    def _upload(self, folder: Path) -> None:
        """Runs beside the payments, so a slow upload does not hold them up. A file that
        is there already with the same content is left alone."""
        paths = sorted(path for path in folder.rglob("*.jsonl"))
        upload_items(self.client, self.bucket, [
            Item(path, path.relative_to(folder).as_posix(), sha256_of(path), path.stat().st_size)
            for path in paths])

    def _upload_sealed(self) -> None:
        for name, (future, folder) in list(self.uploads.items()):
            if not future.done():
                continue

            del self.uploads[name]
            folder.cleanup()

            try:
                future.result()
            except S3_ERRORS as error:
                self.upload_after = self.clock() + UPLOAD_PAUSE
                self.say(f"upload of {name} failed and is tried again in a minute: {error}")
            else:
                self.ledger.uploaded(name)

        if self.uploads or (self.upload_after and self.clock() < self.upload_after):
            return

        for name in self.ledger.sealed()[:1]:
            folder = tempfile.TemporaryDirectory()

            for place, rows in groupby(self.ledger.files(name), key=lambda row: row[0]):
                path = Path(folder.name) / f"{place}-{name}.jsonl"
                path.parent.mkdir(parents=True, exist_ok=True)

                with open(path, "w", encoding="utf-8", newline="\n") as handle:
                    handle.writelines(line + "\n" for _, line in rows)

            self.uploads[name] = (self.uploader.submit(self._upload, Path(folder.name)), folder)

    # ---- the life of the gateway ----

    def _report(self, now: datetime) -> None:
        minute = now.replace(second=0, microsecond=0)

        if self.minute not in (None, minute):
            self.say(f"{self.minute.astimezone(self.zone):%Y-%m-%d %H:%M} {self.payments} payments, "
                     f"{self.ledger.waiting_payments()} on the waiting list, {self.events} events sent")
            self.payments = self.events = 0

        self.minute = minute

    def run(self, stop: threading.Event, second: float = 1) -> None:
        following = time.monotonic()

        while not stop.is_set():
            self.tick()
            # After a delay the next second starts at once, but lost ones are not repeated.
            following = max(following + second, time.monotonic())
            stop.wait(following - time.monotonic())

    def close(self) -> None:
        """Bring everything that was sent to S3. The waiting list stays on disk."""
        try:
            self._seal(self.clock())
            self.upload_after = None

            while self.uploads or self.ledger.sealed():
                self._upload_sealed()

                for name, (future, _) in list(self.uploads.items()):
                    if error := future.exception():
                        raise ValueError(f"{name} is not in S3 yet; the next start uploads it ({error})")
        finally:
            self.pools.close()
            self.uploader.shutdown()

            for _, folder in self.uploads.values():
                folder.cleanup()

            waiting = self.ledger.waiting_payments()
            self.ledger.close()

        self.say(f"stopped: {waiting} payments stay on the waiting list for the next start")


def positive(text: str) -> int:
    value = int(text)

    if not 1 <= value <= 5000:
        raise ValueError(text)

    return value


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m producers.gateway", description="Give the payments of the pool their time and send them.")
    parser.add_argument("--bucket", required=True, help="data bucket")
    parser.add_argument("--state", required=True, help="folder for the waiting list; keep it between starts")
    parser.add_argument("--payments", type=positive, nargs=2, default=(500, 850), metavar=("FROM", "TO"),
                        help="payments in a minute: a random number in this range (default 500 850)")
    parser.add_argument("--no-kafka", action="store_true", help="write to S3 only")
    parser.add_argument("--file-minutes", type=positive, default=15, help="a file in S3 every so many minutes")
    parser.add_argument("--zone", default="Asia/Kolkata", help="time zone of the days in waiting/")
    parser.add_argument("--region", default="ap-south-1")
    parser.add_argument("--cluster", default="gpnip-kafka", help="MSK cluster name")
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    payments = tuple(sorted(args.payments))
    stop = threading.Event()

    for name in (signal.SIGTERM, signal.SIGINT):
        signal.signal(name, lambda *_: stop.set())

    def say(text):
        print(text, flush=True)

    try:
        kafka = None if args.no_kafka else Kafka(kafka_settings(args))
        gateway = Gateway(s3_client(args), args.bucket, args.state, payments, kafka=kafka, zone=args.zone,
                          file_every=timedelta(minutes=args.file_minutes), say=say)
        say(f"{payments[0]} to {payments[1]} payments every minute, to "
            f"{'S3 only' if args.no_kafka else 'Kafka and S3'}, until this is stopped")
        gateway.run(stop)
        gateway.close()
    except (*ERRORS, Boto3Error) as error:
        return fail(error)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
