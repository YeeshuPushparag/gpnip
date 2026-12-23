"""Download the world from S3 when the local folder does not have one.

    python -m simulation.download --bucket gpnip-data --out data

Prints what happened and exits 0 when there is simply no world in S3 yet (the
first run then creates one). Exits 1 on a real problem: an incomplete world in
S3, or a file that does not match its checksum.
"""
import argparse

from boto3.exceptions import Boto3Error
from botocore.exceptions import BotoCoreError, ClientError

from simulation.download.world import (
    ABSENT,
    DOWNLOADED,
    NO_MANIFEST,
    fetch_world,
)
from simulation.upload.cli import make_client


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m simulation.download",
        description="Fetch the world from S3 if --out has none.",
    )
    parser.add_argument("--bucket", required=True)
    parser.add_argument("--out", default="data", help="dataset folder")
    parser.add_argument("--prefix", default="", help="optional key prefix")
    parser.add_argument("--region", help="AWS region (default: your AWS setup)")
    parser.add_argument("--profile", help="AWS profile (default: your AWS setup)")
    return parser


def main(argv=None, client=None) -> int:
    args = build_parser().parse_args(argv)

    try:
        client = client or make_client(args.region, args.profile)
        outcome = fetch_world(client, args.bucket, args.out, args.prefix)
    except (ValueError, BotoCoreError, ClientError, Boto3Error) as error:
        print(f"error: {error}")
        return 1

    if outcome == DOWNLOADED:
        print(f"Downloaded the world from s3://{args.bucket}.")
    elif outcome == ABSENT:
        print(f"No world in s3://{args.bucket}; a new one will be created.")
    elif outcome == NO_MANIFEST:
        print(f"s3://{args.bucket} has world files but no world/manifest.json "
              "(uploaded by an older version), so they cannot be reused. A new "
              "world will be created; the upload succeeds only if it is "
              "identical to the one in S3.")
    else:
        print(f"The world is already in {args.out}/world; nothing to download.")

    return 0
