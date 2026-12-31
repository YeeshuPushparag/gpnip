"""Reads the answers of the Databricks CLI for ci/databricks.sh.

Runs on the Jenkins server with its own Python 3.9, so: no other libraries.
"""
import json
import sys
from collections import Counter


def moved(step):
    """Which of the pipeline's default places this step would change."""
    return [name for name in ("catalog", "schema")
            if step.get("changes", {}).get(name, {}).get("action") == "update"]


def problems(plan):
    """Why this plan must not be deployed. An empty list means it may."""
    found = []

    for name, step in plan.items():
        action = step["action"]

        if action == "create" and name.startswith("resources.pipelines."):
            found.append(f"{name}: would make a new pipeline with empty tables. "
                         "Run the job gpnip-databricks with ACTION = bind first")
        elif name.startswith("resources.pipelines.") and moved(step):
            found.append(f"{name}: {' and '.join(moved(step))} would change, and the event log "
                         "would start again somewhere else")
        elif "delete" in action or "recreate" in action:
            found.append(f"{name}: would be deleted ({action})")

    return found


def summary(plan):
    actions = Counter(step["action"] for step in plan.values())
    return ", ".join(f"{n} to {action}" for action, n in sorted(actions.items())) or "nothing to change"


def job_id(rows, *names):
    """The id of the one job with the first of these names that exists."""
    found = [(row["settings"]["name"], row["job_id"]) for row in rows or []]

    for name in names:
        ids = [i for n, i in found if n == name]

        if len(ids) > 1:
            raise SystemExit(f"error: {len(ids)} jobs are called {name}; delete the wrong one first")
        if ids:
            return str(ids[0])

    raise SystemExit(f"error: no job called {' or '.join(names)}. "
                     f"This login sees: {sorted(n for n, _ in found)}")


def pipeline_id(job):
    """The id of the one pipeline that this job runs."""
    ids = {task["pipeline_task"]["pipeline_id"]
           for task in job["settings"].get("tasks", []) if "pipeline_task" in task}

    if len(ids) != 1:
        raise SystemExit(f"error: the live job should run one pipeline, not {len(ids)}")

    return ids.pop()


def warehouse_id(rows):
    """The SQL warehouse for the dashboards: a serverless one if there is a choice."""
    if not rows:
        raise SystemExit("error: the workspace has no SQL warehouse for the dashboards")

    return min(rows, key=lambda row: (not row.get("enable_serverless_compute"), row["name"]))["id"]


def switch_of(job):
    """The part of the job that starts it by itself: the live stream runs continuously, others have a schedule."""
    settings = job["settings"]
    return settings.get("continuous") or settings["schedule"]


def status(job):
    """Whether the job starts by itself now, in Databricks' words."""
    return switch_of(job)["pause_status"]


def new_settings(job, wanted):
    """The complete settings of the job, with only the switch changed."""
    settings = job["settings"]
    switch_of(job)["pause_status"] = wanted

    return {"job_id": job["job_id"], "new_settings": settings}


def alert_update(alerts, name, wanted):
    """The id of the alert and the body that changes its switch. A deleted alert stays in the list for a while."""
    found = [a for a in alerts or [] if a["display_name"] == name and a.get("lifecycle_state") != "DELETED"]

    if len(found) != 1:
        raise SystemExit(f"error: {len(found)} alerts are called {name}, there should be one")

    alert = found[0]
    body = {key: alert[key] for key in ("display_name", "query_text", "warehouse_id", "evaluation", "schedule")}

    return alert["id"], {**body, "schedule": {**alert["schedule"], "pause_status": wanted}}


def app_is_on(app):
    """Whether the app is running or just starting."""
    return app.get("compute_status", {}).get("state") in ("ACTIVE", "STARTING", "UPDATING")


def bound(answer):
    """'name id' of everything the bundle manages already."""
    return [f"{name} {item['id']}"
            for items in answer.get("resources", {}).values()
            for name, item in items.items() if item.get("id")]


def main(command, *args):
    if command == "check":
        with open(args[0], encoding="utf-8") as file:
            plan = json.load(file)["plan"]

        for problem in problems(plan):
            print("error:", problem, file=sys.stderr)

        if problems(plan):
            raise SystemExit(1)

        print(summary(plan))
    elif command == "job":
        print(job_id(json.load(sys.stdin), *args))
    elif command == "pipeline":
        print(pipeline_id(json.load(sys.stdin)))
    elif command == "warehouse":
        print(warehouse_id(json.load(sys.stdin)))
    elif command == "status":
        print(status(json.load(sys.stdin)))
    elif command == "settings":
        print(json.dumps(new_settings(json.load(sys.stdin), args[0])))
    elif command == "alert":
        alert, body = alert_update(json.load(sys.stdin), *args)
        print(alert, json.dumps(body))
    elif command == "app-status":
        print("on" if app_is_on(json.load(sys.stdin)) else "off")
    elif command == "bound":
        print("\n".join(bound(json.load(sys.stdin))))
    else:
        raise SystemExit(f"error: unknown command {command}")


if __name__ == "__main__":
    main(*sys.argv[1:])
