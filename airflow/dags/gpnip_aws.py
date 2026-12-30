"""What the GPNIP workflows do in AWS. Plain boto3, so it can be tested on its own."""
import json
import re
import time

GENERATOR = "gpnip-generator"


def find_generator(ec2) -> tuple[str, str]:
    """(instance id, state) of the generator server. Its id changes when it is replaced."""
    pages = ec2.describe_instances(Filters=[
        {"Name": "tag:Name", "Values": [GENERATOR]},
        {"Name": "instance-state-name", "Values": ["pending", "running", "stopping", "stopped"]},
    ])
    found = [i for r in pages["Reservations"] for i in r["Instances"]]

    if len(found) != 1:
        raise RuntimeError(f"expected one {GENERATOR} server, found {len(found)}")

    return found[0]["InstanceId"], found[0]["State"]["Name"]


def start_generator(ec2, ssm, timeout: float = 600, sleep=time.sleep) -> str:
    """Start the server if needed and wait until it accepts commands."""
    instance, state = find_generator(ec2)
    print(f"{instance} is {state}")
    waited = 0

    while state == "stopping" and waited < timeout:
        sleep(15)
        waited += 15
        instance, state = find_generator(ec2)

    if state == "stopped":
        ec2.start_instances(InstanceIds=[instance])

    while waited < timeout:
        info = ssm.describe_instance_information(
            Filters=[{"Key": "InstanceIds", "Values": [instance]}])["InstanceInformationList"]

        if info and info[0]["PingStatus"] == "Online":
            return instance

        sleep(15)
        waited += 15

    raise RuntimeError(f"{instance} did not become ready in {timeout:.0f} seconds")


def run_on_generator(ssm, instance: str, command: str, timeout: int = 3600, sleep=time.sleep) -> str:
    """Run one command on the server, show its output, and fail if it fails."""
    print(f"$ {command}")
    sent = ssm.send_command(
        InstanceIds=[instance],
        DocumentName="AWS-RunShellScript",
        Parameters={"commands": [command], "executionTimeout": [str(timeout)]},
    )["Command"]["CommandId"]
    waited = 0

    while waited <= timeout + 120:
        sleep(5)
        waited += 5

        try:
            result = ssm.get_command_invocation(CommandId=sent, InstanceId=instance)
        except ssm.exceptions.InvocationDoesNotExist:  # not registered yet
            continue

        if result["Status"] in ("Pending", "InProgress", "Delayed"):
            continue

        print(result["StandardOutputContent"])

        if result["Status"] != "Success":
            print(result["StandardErrorContent"])
            raise RuntimeError(f"'{command}' ended with {result['Status']}")

        return result["StandardOutputContent"]

    raise RuntimeError(f"'{command}' gave no result in time")


def stop_generator(ec2, ssm, instance: str, sleep=time.sleep) -> bool:
    """Switch the server off, unless the gateway is on. Returns whether it did."""
    live = run_on_generator(ssm, instance, "docker ps --quiet --filter name=gpnip-live", sleep=sleep)

    if live.strip():
        print("the server stays on: it sends live payments (the workflow gpnip_live_stop ends that)")
        return False

    ec2.stop_instances(InstanceIds=[instance])
    return True


def wait_for_live_payments(ssm, instance: str, timeout: float = 420, sleep=time.sleep) -> None:
    """Wait until the first minute with live payments is over."""
    waited = 0

    while waited < timeout:
        sleep(30)
        waited += 30

        if re.search(r" [1-9]\d* events sent$", run_on_generator(ssm, instance, "gpnip-live status", sleep=sleep), re.M):
            return

    raise RuntimeError("no live payments were sent. The reason is in the last lines above: is Kafka on, and is there a pool?")


def waiting_pools(s3, bucket: str) -> list[int]:
    """The pools of payments that no gateway has begun yet, the oldest first."""
    ready, begun = set(), set()

    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix="pool/"):
        for item in page.get("Contents", []):
            if match := re.fullmatch(r"pool/(taken/)?pool-(\d+)\.json", item["Key"]):
                (begun if match.group(1) else ready).add(int(match.group(2)))

    return sorted(ready - begun)


def check_files(s3, bucket: str, summary: str) -> int:
    """Every file that a summary lists must be there with its checksum. Returns how many."""
    files = json.loads(s3.get_object(Bucket=bucket, Key=summary)["Body"].read())["files"]

    for key, info in files.items():
        wanted = info["sha256"] if isinstance(info, dict) else info

        try:
            found = s3.head_object(Bucket=bucket, Key=key)["Metadata"].get("sha256")
        except s3.exceptions.ClientError as error:
            if error.response["Error"]["Code"] not in ("404", "NoSuchKey"):
                raise

            raise RuntimeError(f"{key} is missing in S3, but {summary} lists it") from None

        if found != wanted:
            raise RuntimeError(f"{key} is not the file that {summary} lists")

    print(f"{summary}: {len(files)} files are there")
    return len(files)
