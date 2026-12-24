"""Command-line options shared by producers.publish and producers.check."""
import argparse
import sys

import boto3
from botocore.exceptions import BotoCoreError, ClientError
from confluent_kafka import KafkaException

from producers.connection import find_brokers, iam_settings

ERRORS = (ValueError, BotoCoreError, ClientError, KafkaException)


def build_parser(program: str, description: str) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=f"python -m {program}", description=description)
    parser.add_argument("--batch", type=int, required=True, help="batch number in S3")
    parser.add_argument("--bucket", required=True, help="data bucket")
    parser.add_argument("--prefix", default="", help="optional key prefix in the bucket")
    parser.add_argument("--region", default="ap-south-1")
    parser.add_argument("--cluster", default="gpnip-kafka", help="MSK cluster name")
    return parser


def s3_client(args):
    return boto3.client("s3", region_name=args.region)


def kafka_settings(args) -> dict:
    brokers = find_brokers(boto3.client("kafka", region_name=args.region), args.cluster)

    return iam_settings(brokers, args.region)


def fail(error) -> int:
    print(f"error: {error}", file=sys.stderr)

    return 1
