"""Switch the live payments on and off: two workflows, each started by hand (Trigger).

gpnip_live_start: start server -> Databricks stream on -> start payments -> see them being sent
gpnip_live_stop:  stop payments -> let Databricks read the last ones -> stream off -> stop server

They are only the switch. The payments run on the generator server and the stream in
Databricks, so both go on when these workflows have ended, and even without Airflow.
Needs a pool of payments (workflow gpnip_fill_pool), and the Kafka cluster with its public
address (Jenkins job gpnip-platform, ACTION = public). With kafka = false the payments go to
S3 only and the stream stays off: the nightly job sees them, and no Databricks quota is used.
"""
import time
from datetime import timedelta

import boto3
from airflow.sdk import Param, dag, get_current_context, task

import gpnip_aws
import gpnip_databricks
from gpnip_server import start_server, stop_server

STREAM = "gpnip_live_stream"

# Events reach Databricks in seconds. Whatever is still in Kafka is read at the next start.
LAST_EVENTS_SECONDS = 60

BY_HAND = {
    "schedule": None,
    "catchup": False,
    "max_active_runs": 1,
    # No retries: a switch that did not work must be looked at.
    "default_args": {"retries": 0, "execution_timeout": timedelta(minutes=30)},
    "tags": ["gpnip", "live"],
}


@dag(
    **BY_HAND,
    params={
        "at_least": Param(500, type="integer", minimum=1, maximum=5000, description="fewest payments in a minute"),
        "at_most": Param(850, type="integer", minimum=1, maximum=5000, description="most payments in a minute"),
        "kafka": Param(True, type="boolean", description="send to Kafka and switch the Databricks stream on"),
    },
)
def gpnip_live_start():
    @task
    def stream_on() -> None:
        if get_current_context()["params"]["kafka"]:
            gpnip_databricks.switch_stream(gpnip_databricks.connect(boto3.client("ssm")), STREAM, True)
        else:
            print("without Kafka the stream has nothing to read and stays off")

    @task
    def start_payments(instance: str) -> None:
        values = get_current_context()["params"]
        gpnip_aws.run_on_generator(
            boto3.client("ssm"), instance,
            f"gpnip-live start --payments {int(values['at_least'])} {int(values['at_most'])}"
            + ("" if values["kafka"] else " --no-kafka"))

    @task
    def see_payments(instance: str) -> None:
        gpnip_aws.wait_for_live_payments(boto3.client("ssm"), instance)

    server = start_server()
    # The stream first, so nothing has to wait in Kafka.
    server >> stream_on() >> start_payments(server) >> see_payments(server)


@dag(**BY_HAND)
def gpnip_live_stop():
    @task
    def stop_payments(instance: str) -> None:
        gpnip_aws.run_on_generator(boto3.client("ssm"), instance, "gpnip-live stop")

    @task
    def read_last_events() -> None:
        time.sleep(LAST_EVENTS_SECONDS)

    @task
    def stream_off() -> None:
        gpnip_databricks.switch_stream(gpnip_databricks.connect(boto3.client("ssm")), STREAM, False)

    # A server that is off must be started too: the payments would come back with it one day.
    server = start_server()
    stop_payments(server) >> read_last_events() >> stream_off() >> stop_server(server)


gpnip_live_start()
gpnip_live_stop()
