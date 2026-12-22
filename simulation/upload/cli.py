"""Upload a dataset to S3.

    python -m simulation.upload --bucket gpnip-data --out data
    python -m simulation.upload --bucket gpnip-data --batches 1 2 --dry-run

Credentials come from the normal AWS setup (``aws configure``, environment
variables or a profile); nothing is stored in the project.
"""
import argparse

from boto3.exceptions import Boto3Error
from botocore.exceptions import BotoCoreError, ClientError

from simulation.upload.s3 import plan_upload, upload_items


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m simulation.upload",
        description="Upload the dataset in --out to an S3 bucket.",
    )
    parser.add_argument("--bucket", required=True)
    parser.add_argument("--out", default="data", help="dataset folder")
    parser.add_argument("--prefix", default="", help="optional key prefix")
    parser.add_argument("--batches", type=int, nargs="+",
                        help="batch numbers (default: every complete batch)")
    parser.add_argument("--no-world", action="store_true",
                        help="skip customers, cards, merchants and terminals")
    parser.add_argument("--region", help="AWS region (default: your AWS setup)")
    parser.add_argument("--profile", help="AWS profile (default: your AWS setup)")
    parser.add_argument("--dry-run", action="store_true",
                        help="show what would be uploaded, upload nothing")
    return parser


def make_client(region=None, profile=None):
    import boto3

    session = boto3.Session(profile_name=profile, region_name=region)

    return session.client("s3")


def main(argv=None, client=None) -> int:
    args = build_parser().parse_args(argv)

    try:
        items = plan_upload(
            args.out, args.prefix, args.batches, include_world=not args.no_world
        )
        client = client or make_client(args.region, args.profile)
        result = upload_items(client, args.bucket, items, dry_run=args.dry_run)
    except (ValueError, BotoCoreError, ClientError, Boto3Error) as error:
        print(f"error: {error}")
        return 1

    verb = "Would upload" if args.dry_run else "Uploaded"

    print(f"{verb} {len(result['uploaded'])} files "
          f"({result['bytes'] / 1_000_000:.1f} MB), "
          f"skipped {len(result['skipped'])} already in S3.")

    for key in result["uploaded"]:
        print(f"  s3://{args.bucket}/{key}")

    return 0
