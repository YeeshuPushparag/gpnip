"""Generate a new batch of payments and bring it through Kafka into Databricks.

start server -> generate and upload -> check S3 -> publish -> check Kafka -> run Databricks
                                                                        -> stop server

Started by hand (Trigger). Needs the Kafka cluster with its public address (Jenkins job
gpnip-platform, ACTION = public), because Databricks reads the events from it.
"""
from datetime import datetime, timedelta

import boto3
from airflow.sdk import Param, dag, get_current_context, task

import gpnip_aws
import gpnip_databricks


def bucket() -> str:
    return f"gpnip-data-{boto3.client('sts').get_caller_identity()['Account']}"


def params() -> dict:
    return get_current_context()["params"]


@dag(
    schedule=None,
    start_date=datetime(2026, 12, 24),
    catchup=False,
    max_active_runs=1,
    # No retries: a batch that was half written must be looked at, not repeated.
    default_args={"retries": 0, "execution_timeout": timedelta(hours=1)},
    params={
        "transactions": Param(2000, type="integer", minimum=1, maximum=100000),
        "rate": Param(200, type="integer", minimum=0, description="events per second, 0 = full speed"),
        "stop_server": Param(False, type="boolean", description="stop the generator server at the end"),
    },
    tags=["gpnip"],
)
def gpnip_new_batch():
    @task
    def start_server() -> str:
        return gpnip_aws.start_generator(boto3.client("ec2"), boto3.client("ssm"))

    @task
    def choose_batch() -> int:
        return gpnip_aws.next_batch(boto3.client("s3"), bucket())

    @task
    def generate(instance: str, batch: int) -> None:
        gpnip_aws.run_on_generator(
            boto3.client("ssm"), instance,
            f"gpnip-generate --transactions {int(params()['transactions'])} --batch {batch}")

    @task
    def check_s3(batch: int) -> int:
        return gpnip_aws.check_batch_in_s3(boto3.client("s3"), bucket(), batch)

    @task
    def publish(instance: str, batch: int) -> None:
        gpnip_aws.run_on_generator(
            boto3.client("ssm"), instance,
            f"gpnip-publish --batch {batch} --rate {int(params()['rate'])}")

    @task
    def check_kafka(instance: str, batch: int) -> None:
        gpnip_aws.run_on_generator(
            boto3.client("ssm"), instance, f"gpnip-check --batch {batch}")

    @task
    def run_databricks() -> str:
        context = get_current_context()
        return gpnip_databricks.run_job(
            gpnip_databricks.connect(boto3.client("ssm")), "gpnip_lakehouse",
            # A step that is cleared and run again is a new try, so it gets a new run.
            attempt=f"{context['run_id']}/{context['ti'].try_number}")

    @task
    def stop_server(instance: str) -> None:
        if params()["stop_server"]:
            boto3.client("ec2").stop_instances(InstanceIds=[instance])

    server = start_server()
    batch = choose_batch()
    done = check_kafka(server, batch)

    generate(server, batch) >> check_s3(batch) >> publish(server, batch) >> done
    done >> run_databricks()
    # A teardown runs even if a step failed, and does not hide that failure.
    done >> stop_server(server).as_teardown(setups=server)


gpnip_new_batch()
