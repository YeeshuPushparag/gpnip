"""Every night at 01:00 Indian time: deliver yesterday's settlements, like a bank.

start server -> deliver -> check S3 -> stop server

Captures, clearing, settlements, refunds, reversals and disputes whose day is over go from
waiting/ to historical/ (producers.daily). The nightly Databricks job reads them at 02:00. A
night without Airflow is made up for by the next one.
"""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import boto3
from airflow.sdk import CronTriggerTimetable, Param, dag, get_current_context, task

import gpnip_aws
from gpnip_server import bucket, start_server, stop_server

ZONE = "Asia/Kolkata"


@dag(
    schedule=CronTriggerTimetable("0 1 * * *", timezone=ZONE),
    catchup=False,
    max_active_runs=1,
    # A delivery can be repeated without harm: it goes on where it stopped.
    default_args={"retries": 1, "retry_delay": timedelta(minutes=2), "execution_timeout": timedelta(minutes=30)},
    params={
        "date": Param(None, type=["null", "string"], format="date", description="last day of the delivery; empty = yesterday"),
    },
    tags=["gpnip"],
)
def gpnip_daily_files():
    @task
    def choose_day() -> str:
        given = get_current_context()["params"]["date"]
        return given or str(datetime.now(ZoneInfo(ZONE)).date() - timedelta(days=1))

    @task
    def deliver(instance: str, day: str) -> None:
        gpnip_aws.run_on_generator(boto3.client("ssm"), instance, f"gpnip-daily --date {day}")

    @task
    def check_s3(day: str) -> int:
        return gpnip_aws.check_files(boto3.client("s3"), bucket(), f"deliveries/daily-{day}.json")

    server = start_server()
    day = choose_day()
    done = check_s3(day)

    deliver(server, day) >> done
    done >> stop_server(server).as_teardown(setups=server)


gpnip_daily_files()
