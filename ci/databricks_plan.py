"""Reads the answers of the Databricks CLI for ci/databricks.sh.

Runs on the Jenkins server with its own Python 3.9, so: no other libraries.
"""
import json
import sys
from collections import Counter


def problems(plan):
    """Why this plan must not be deployed. An empty list means it may."""
    found = []

    for name, step in plan.items():
        action = step["action"]

        if action == "create" and name.startswith("resources.pipelines."):
            found.append(f"{name}: would make a new pipeline with empty tables. "
                         "Run the job gpnip-databricks with ACTION = bind first")
        elif "delete" in action or "recreate" in action:
            found.append(f"{name}: would be deleted ({action})")

    return found


def summary(plan):
    actions = Counter(step["action"] for step in plan.values())
    return ", ".join(f"{n} to {action}" for action, n in sorted(actions.items())) or "nothing to change"


def only_id(rows, kind, name):
    """The id of the one job or pipeline with exactly this name, or an empty text."""
    if kind == "job":
        ids = [r["job_id"] for r in rows or [] if r["settings"]["name"] == name]
    else:
        ids = [r["pipeline_id"] for r in rows or [] if r["name"] == name]

    if len(ids) > 1:
        raise SystemExit(f"error: {len(ids)} {kind}s are called {name}; delete the wrong one first")

    return str(ids[0]) if ids else ""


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
    elif command == "id":
        print(only_id(json.load(sys.stdin), *args))
    elif command == "bound":
        print("\n".join(bound(json.load(sys.stdin))))
    else:
        raise SystemExit(f"error: unknown command {command}")


if __name__ == "__main__":
    main(*sys.argv[1:])
