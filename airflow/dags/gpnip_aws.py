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


def next_batch(s3, bucket: str) -> int:
    """One more than the highest batch in S3. A batch is never overwritten."""
    numbers = [0]

    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix="runs/"):
        for item in page.get("Contents", []):
            if match := re.fullmatch(r"runs/batch-(\d+)\.json", item["Key"]):
                numbers.append(int(match.group(1)))

    return max(numbers) + 1


def check_batch_in_s3(s3, bucket: str, batch: int) -> int:
    """Every file the batch's run summary lists must be there. Returns how many."""
    body = s3.get_object(Bucket=bucket, Key=f"runs/batch-{batch:03d}.json")["Body"].read()
    files = json.loads(body)["files"]
    there = set()

    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket):
        there.update(item["Key"] for item in page.get("Contents", []) if item["Size"])

    missing = sorted(set(files) - there)

    if missing:
        raise RuntimeError(f"batch {batch} is not complete in S3: {', '.join(missing)}")

    return len(files)
