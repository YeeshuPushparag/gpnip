"""What the GPNIP workflows do in Databricks: switch the live stream on and off.

Only Python's own library, so nothing has to be installed in Airflow.
"""
import json
import time
import urllib.error
import urllib.parse
import urllib.request

# Written by the Jenkins job gpnip-airflow (ci/airflow-login.sh), encrypted.
LOGIN = "/gpnip/airflow/databricks"


def connect(ssm):
    """A function that calls the Databricks API: call("GET", "/api/...", {...})."""
    login = json.loads(ssm.get_parameter(Name=LOGIN, WithDecryption=True)["Parameter"]["Value"])
    host = login["host"].rstrip("/")

    def call(method: str, path: str, values: dict) -> dict:
        query = f"?{urllib.parse.urlencode(values)}" if method == "GET" else ""
        request = urllib.request.Request(
            host + path + query,
            method=method,
            data=None if method == "GET" else json.dumps(values).encode(),
            headers={"Authorization": f"Bearer {login['token']}", "Content-Type": "application/json"},
        )

        try:
            with urllib.request.urlopen(request, timeout=60) as answer:
                return json.load(answer)
        except urllib.error.HTTPError as error:
            if error.code in (401, 403):
                raise PermissionError(
                    "Databricks refused the login. If the token has expired, renew it in Jenkins and "
                    "run the job gpnip-airflow with ACTION = apply") from None

            if error.code == 429 or error.code >= 500:
                raise ConnectionError(f"Databricks answered {error.code}") from None

            raise RuntimeError(f"Databricks answered {error.code}: {error.read().decode()[:500]}") from None

    return call


def job_id(call, name: str) -> int:
    """The id of the one job with exactly this name."""
    found = [job["job_id"] for job in call("GET", "/api/2.2/jobs/list", {"name": name}).get("jobs", [])
             if job["settings"]["name"] == name]

    if len(found) != 1:
        raise RuntimeError(f"expected one Databricks job {name}, found {len(found)}")

    return found[0]


def switch_stream(call, name: str, on: bool, timeout: int = 900, sleep=time.sleep) -> None:
    """Switch a continuous job on or off, and wait until it really runs or has really ended."""
    job = job_id(call, name)
    settings = call("GET", "/api/2.2/jobs/get", {"job_id": job})["settings"]
    status = "UNPAUSED" if on else "PAUSED"

    if settings["continuous"]["pause_status"] != status:
        # A job of the bundle takes only its complete settings, not one of them.
        settings["continuous"]["pause_status"] = status
        call("POST", "/api/2.2/jobs/reset", {"job_id": job, "new_settings": settings})

    if not on:
        call("POST", "/api/2.2/jobs/runs/cancel-all", {"job_id": job})

    print(f"{name} is {status}")
    waited, state = 0, None

    while waited < timeout:
        sleep(15)
        waited += 15
        runs = call("GET", "/api/2.2/jobs/runs/list", {"job_id": job, "active_only": "true"}).get("runs", [])
        now = runs[0]["state"]["life_cycle_state"] if runs else "no run"

        if now != state:
            state = now
            print(f"{name}: {state}")

        if state == ("RUNNING" if on else "no run"):
            return

    raise RuntimeError(f"{name} is {status}, but after {timeout} seconds its state is still: {state}")
