"""Tasks that several GPNIP workflows share: the generator server on and off."""
import boto3
from airflow.sdk import get_current_context, task

import gpnip_aws

# Every workflow that works on the server. The last one of them switches it off.
WORKFLOWS = ("gpnip_fill_pool", "gpnip_daily_files", "gpnip_live_start", "gpnip_live_stop")


def bucket() -> str:
    return f"gpnip-data-{boto3.client('sts').get_caller_identity()['Account']}"


@task
def start_server() -> str:
    return gpnip_aws.start_generator(boto3.client("ec2"), boto3.client("ssm"))


@task
def stop_server(instance: str) -> None:
    ti = get_current_context()["ti"]
    busy = [name for name in WORKFLOWS
            if name != ti.dag_id and ti.get_dr_count(dag_id=name, states=["queued", "running"])]

    if busy:
        print(f"the server stays on: {', '.join(busy)} is using it and decides at its own end")
        return

    gpnip_aws.stop_generator(boto3.client("ec2"), boto3.client("ssm"), instance)
