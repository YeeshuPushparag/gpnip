"""What the GPNIP workflows do in Databricks: start a job there and wait for its result.

Only Python's own library, so nothing has to be installed in Airflow.
"""
import hashlib
import json
import time
import urllib.error
import urllib.parse
import urllib.request

# Written by the Jenkins job gpnip-airflow (ci/airflow-login.sh), encrypted.
LOGIN = "/gpnip/airflow/databricks"

DONE = ("TERMINATED", "SKIPPED", "INTERNAL_ERROR")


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


def run_job(call, name: str, attempt: str, timeout: int = 3000, sleep=time.sleep) -> str:
    """Run a job, show the state of its tasks, and fail if it fails.

    ``attempt`` names this try. Databricks starts only one run for it, even if asked twice.
    """
    run = call("POST", "/api/2.2/jobs/run-now", {
        "job_id": job_id(call, name),
        "idempotency_token": hashlib.sha256(attempt.encode()).hexdigest(),
    })["run_id"]
    shown, waited, problems = {}, 0, 0
    print(f"started {name}, run {run}")

    while waited < timeout:
        sleep(15)
        waited += 15

        try:
            answer = call("GET", "/api/2.2/jobs/runs/get", {"run_id": run})
            problems = 0
        except OSError as error:  # no connection, or Databricks is busy: the run itself goes on
            if isinstance(error, PermissionError) or problems == 5:
                raise

            problems += 1
            print(f"no answer, trying again: {error}")
            continue

        for task in answer.get("tasks", []):
            state = task["state"].get("result_state") or task["state"]["life_cycle_state"]

            if shown.get(task["task_key"]) != state:
                shown[task["task_key"]] = state
                print(f"{task['task_key']:22} {state}")

        state = answer["state"]

        if state["life_cycle_state"] in DONE:
            if state.get("result_state") != "SUCCESS":
                raise RuntimeError(f"{name} ended with {state.get('result_state') or state['life_cycle_state']}. "
                                   f"{state.get('state_message', '')} {answer['run_page_url']}")

            print(f"{name} succeeded: {answer['run_page_url']}")
            return answer["run_page_url"]

    raise RuntimeError(f"{name} is still running after {timeout} seconds. It goes on in Databricks, run {run}")
