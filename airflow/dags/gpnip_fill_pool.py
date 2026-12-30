"""Every hour: make the next pool of payments, if fewer than two are waiting.

enough pools? -> (stop here) or start server -> make a pool -> check S3 -> stop server

The first step only looks into S3, so the server is not started for nothing. A pool is
100,000 payments, about two and a half hours of the gateway.
"""
from datetime import timedelta

import boto3
from airflow.sdk import CronTriggerTimetable, Param, dag, get_current_context, task

import gpnip_aws
from gpnip_server import bucket, start_server, stop_server


def params() -> dict:
    return get_current_context()["params"]


@dag(
    # Half past, so it does not begin together with the daily files at one o'clock.
    schedule=CronTriggerTimetable("30 * * * *", timezone="Asia/Kolkata"),
    catchup=False,
    max_active_runs=1,
    # No retries: the next hour is the retry.
    default_args={"retries": 0, "execution_timeout": timedelta(minutes=45)},
    params={
        "payments": Param(100000, type="integer", minimum=1000, maximum=200000, description="payments in the pool"),
        "waiting": Param(2, type="integer", minimum=1, maximum=5, description="make no pool if so many are waiting"),
    },
    tags=["gpnip"],
)
def gpnip_fill_pool():
    @task.short_circuit
    def pool_is_low() -> bool:
        pools = gpnip_aws.waiting_pools(boto3.client("s3"), bucket())
        print(f"{len(pools)} pools are waiting: {pools}")
        return len(pools) < int(params()["waiting"])

    @task
    def make_pool(instance: str) -> None:
        gpnip_aws.run_on_generator(
            boto3.client("ssm"), instance, f"gpnip-pool --payments {int(params()['payments'])}")

    @task
    def check_s3() -> int:
        s3 = boto3.client("s3")
        return gpnip_aws.check_files(s3, bucket(), f"pool/pool-{gpnip_aws.waiting_pools(s3, bucket())[-1]}.json")

    server = start_server()
    done = check_s3()

    pool_is_low() >> server >> make_pool(server) >> done
    # A teardown runs even if a step failed, and does not hide that failure.
    done >> stop_server(server).as_teardown(setups=server)


gpnip_fill_pool()
