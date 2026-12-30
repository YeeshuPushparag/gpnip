"""Build the next pool of payment cases.

    python -m simulation.pool --world data/world --out data --payments 2000
    python -m simulation.pool --world /data/world --bucket gpnip-data-<account id>

With ``--bucket`` the pool gets the next free number and is uploaded; without
it the files stay in ``--out``.
"""
import argparse
import tempfile
import time

from boto3.exceptions import Boto3Error
from botocore.exceptions import BotoCoreError, ClientError

from simulation.driver.world import load_world
from simulation.pool.builder import FIRST_POOL, PoolConfig, build_pool
from simulation.pool.files import next_pool, write_pool
from simulation.upload.cli import make_client
from simulation.upload.s3 import upload_items


def build_parser() -> argparse.ArgumentParser:
    default = PoolConfig()
    parser = argparse.ArgumentParser(
        prog="python -m simulation.pool",
        description="Build the next pool of payment cases.",
    )
    parser.add_argument("--world", required=True,
                        help="folder with the customers, cards and merchants")
    parser.add_argument("--payments", type=int, default=default.payments,
                        help="payments in the pool (default %(default)s)")
    parser.add_argument("--fraud-share", type=float,
                        default=default.fraud_share,
                        help="share of fraudulent payments (default %(default)s)")
    parser.add_argument("--trip-share", type=float, default=default.trip_share,
                        help="share of honest payments in shopping trips "
                             "(default %(default)s)")
    parser.add_argument("--seed", type=int, default=default.seed)
    parser.add_argument("--out", help="folder for the files (needed without "
                                      "--bucket)")
    parser.add_argument("--bucket", help="upload to this data bucket")
    parser.add_argument("--number", type=int,
                        help="pool number (default: the next one in the bucket, "
                             f"or {FIRST_POOL})")
    parser.add_argument("--region", help="AWS region (default: your AWS setup)")
    parser.add_argument("--profile", help="AWS profile (default: your AWS setup)")
    return parser


def _make(args, client, out) -> int:
    started = time.monotonic()
    number = args.number

    if number is None:
        number = next_pool(client, args.bucket) if client else FIRST_POOL

    config = PoolConfig(
        number=number, payments=args.payments, fraud_share=args.fraud_share,
        trip_share=args.trip_share, seed=args.seed,
    )
    world, _ = load_world(args.world)
    pool = build_pool(world, config)
    items = write_pool(pool, out)

    if client:
        upload_items(client, args.bucket, items)

    summary = pool["summary"]
    share = summary["fraud_payments"] / summary["payments"]
    where = f"s3://{args.bucket}/pool/" if client else f"{out}/pool/"
    print(f"Pool {number}: {summary['payments']} payments in "
          f"{summary['cases']} cases, {summary['fraud_payments']} of them fraud "
          f"({share:.2%}), {time.monotonic() - started:.0f} seconds, in {where}")

    return 0


def main(argv=None, client=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if not args.bucket and not args.out:
        parser.error("give --bucket, or --out for a local folder")

    try:
        if args.bucket:
            client = client or make_client(args.region, args.profile)

        if args.out:
            return _make(args, client, args.out)

        with tempfile.TemporaryDirectory() as folder:
            return _make(args, client, folder)
    except (ValueError, OSError, BotoCoreError, ClientError, Boto3Error) as error:
        print(f"error: {error}")
        return 1
