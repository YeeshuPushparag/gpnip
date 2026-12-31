"""The Databricks bundle: jobs, pipeline, notebooks and what must not be in them."""
import ast
import re
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
BUNDLE = ROOT / "databricks"
NOTEBOOKS = sorted((BUNDLE / "notebooks").rglob("*.py"))
FILES = sorted(p for p in BUNDLE.rglob("*") if p.is_file() and p.suffix in {".py", ".yml", ".md", ".json"})

sys.path.insert(0, str(BUNDLE / "src"))
from lakehouse.batches import batch_files  # noqa: E402
from lakehouse.sla import TARGETS, judge  # noqa: E402
from lakehouse.topics import DOMAINS, bronze_table  # noqa: E402


def read(path):
    return path.read_text(encoding="utf-8")


def load(name):
    return yaml.safe_load(read(BUNDLE / name))


CONFIG = load("databricks.yml")
JOBS = load("resources/jobs.yml")["resources"]["jobs"]
PIPELINE = load("resources/pipeline.yml")["resources"]["pipelines"]["gpnip_live"]
LAKEHOUSE = {task["task_key"]: task for task in JOBS["gpnip_lakehouse"]["tasks"]}
# Its notebooks; the other tasks refresh the dashboards.
STEPS = {name: task["notebook_task"]["notebook_path"] for name, task in LAKEHOUSE.items() if "notebook_task" in task}


def after(task):
    return {d["task_key"] for d in task.get("depends_on", [])}


def cells(path):
    head, *rest = read(path).split("\n", 1)
    assert head == "# Databricks notebook source"
    # The block that chooses the notebook's environment is not a cell.
    text = re.sub(r"\A# /// script\n(?:# .*\n)+?# ///\n", "", rest[0])
    return [c.strip("\n") for c in text.split("# COMMAND ----------")]


# --- jobs ---------------------------------------------------------------------

@pytest.mark.parametrize("job", JOBS)
def test_every_notebook_of_a_job_exists(job):
    for task in JOBS[job]["tasks"]:
        if "notebook_task" in task:
            path = BUNDLE / "resources" / task["notebook_task"]["notebook_path"]
            assert path.resolve() in NOTEBOOKS, task["task_key"]


def test_the_daily_job_runs_in_the_right_order():
    assert {name: after(task) for name, task in LAKEHOUSE.items()} == {
        "bronze_files": set(),
        "silver_reference": {"bronze_files"},
        "silver_events": {"bronze_files"},
        "silver_transactions": {"bronze_files"},
        "silver_payments": {"silver_events", "silver_transactions"},
        "gold_dimensions": {"silver_reference"},
        "gold_facts": {"silver_payments", "gold_dimensions"},
        "gold_results": {"gold_facts"},
        "fraud_features": {"silver_transactions"},
        "fraud_scores": {"fraud_features"},
        "checks": {"gold_results", "fraud_scores"},
        "show_payments": {"checks"},
        "show_fraud": {"checks"},
        "show_operations": {"checks"},
    }


def test_the_daily_job_runs_every_night_after_the_daily_files():
    schedule = JOBS["gpnip_lakehouse"]["schedule"]
    files = read(ROOT / "airflow" / "dags" / "gpnip_daily_files.py")

    assert schedule == {"quartz_cron_expression": "0 0 2 * * ?", "timezone_id": "Asia/Kolkata",
                        "pause_status": "${var.schedules_status}"}
    assert 'CronTriggerTimetable("0 1 * * *", timezone=ZONE)' in files and 'ZONE = "Asia/Kolkata"' in files


def test_every_dashboard_is_refreshed_after_the_daily_job():
    dashboards = load("resources/dashboards.yml")["resources"]["dashboards"]
    refreshed = {t["dashboard_task"]["dashboard_id"] for t in LAKEHOUSE.values() if "dashboard_task" in t}
    assert refreshed == {f"${{resources.dashboards.{name}.id}}" for name in dashboards}


def test_the_daily_job_needs_no_kafka():
    for name, path in STEPS.items():
        text = read(BUNDLE / "resources" / path)
        assert 'format("kafka")' not in text and "kafka_brokers" not in text, name


@pytest.mark.parametrize("name, table", [
    ("silver/04_payments", "gpnip.silver.payments"), ("gold/02_facts", "gpnip.gold.fact_payments"),
    ("fraud/02_features", "gpnip.ml.payment_features"),
])
def test_the_big_tables_are_never_calculated_again_completely(name, table):
    text = read(BUNDLE / "notebooks" / f"{name}.py")
    assert f"CREATE TABLE IF NOT EXISTS {table} (" in text and f"MERGE INTO {table} AS t" in text
    assert "CREATE OR REPLACE TABLE" not in text


def test_starting_again_empties_every_table_that_keeps_payments():
    text = read(BUNDLE / "notebooks" / "10_start_again.py")
    code = "".join(c for c in cells(BUNDLE / "notebooks" / "10_start_again.py") if c.startswith("REFERENCE"))
    names = {"DOMAINS": DOMAINS, "bronze_table": bronze_table}
    exec(code, names)
    kept = set()

    for path in NOTEBOOKS:
        kept |= set(re.findall(r"CREATE TABLE IF NOT EXISTS (gpnip\.[\w.]+)", read(path)))
        kept |= set(re.findall(r'saveAsTable\("(gpnip\.[\w.]+)"\)', read(path)))

    # The results of the checks are a diary of the platform, not of the payments.
    assert {t for t in kept if not t.startswith("gpnip.monitoring.")} <= {*names["EMPTY"], *names["DROP"]}
    assert text.index("if not confirmed") < text.index("TRUNCATE TABLE") < text.index("dbutils.fs.rm")
    assert not any("10_start_again" in read(p) for p in (BUNDLE / "resources").glob("*.yml"))


@pytest.mark.parametrize("name, box", [("07_delete_customer", "customer_id"), ("10_start_again", "confirm")])
def test_a_notebook_that_deletes_forgets_what_was_typed(name, box):
    # Databricks cannot remove a box in the cell that makes it.
    assert cells(BUNDLE / "notebooks" / f"{name}.py")[-1].endswith(f'dbutils.widgets.remove("{box}")')


@pytest.mark.parametrize("alarms, tables_shown", [(0, 0), (3, 1)])
def test_the_live_view_goes_on_without_an_alarm(alarms, tables_shown):
    loop = next(c for c in cells(BUNDLE / "notebooks" / "09_live_view.py") if c.startswith("while "))
    events, found, display = MagicMock(empty=False), MagicMock(empty=alarms == 0), MagicMock()
    events.__getitem__.return_value.sum.return_value = 700
    events.__getitem__.return_value.iloc.__getitem__.return_value = 2.5
    found.__len__.return_value = alarms
    spark, plt = MagicMock(), MagicMock()
    spark.sql.side_effect = lambda query: MagicMock(toPandas=lambda: events if query == "QUERY" else found)
    plt.subplots.return_value = (MagicMock(), (MagicMock(), MagicMock()))
    clock = MagicMock(monotonic=MagicMock(side_effect=[0, 1, 2]))

    exec(loop, {"time": clock, "END": 2, "PAUSE_SECONDS": 5, "QUERY": "QUERY", "ALARMS": "ALARMS",
                "spark": spark, "plt": plt, "display": display, "clear_output": MagicMock()})

    assert plt.subplots.call_count == 2, "it draws again after the first picture"
    assert found.head.call_count == 2 * tables_shown


def test_every_stream_has_a_checkpoint_of_its_own():
    text = "".join(read(p) for p in NOTEBOOKS)
    places = re.findall(r'"checkpointLocation", (f?"[^"]+"|\w+)', text)
    assert len(places) >= 6 and len(places) == len(set(places))


@pytest.mark.parametrize("job", ["gpnip_lakehouse", "gpnip_backfill", "gpnip_replay", "gpnip_train_fraud_model"])
def test_two_runs_never_share_a_checkpoint(job):
    assert JOBS[job]["max_concurrent_runs"] == 1


@pytest.mark.parametrize("job", JOBS)
def test_every_job_reports_a_failure(job):
    assert JOBS[job]["email_notifications"]["on_failure"] == ["${workspace.current_user.userName}"]


def test_a_backfill_without_a_batch_cannot_start_by_accident():
    parameters = {p["name"]: p["default"] for p in JOBS["gpnip_backfill"]["parameters"]}
    assert parameters["batch"] == ""


def test_a_backfill_ends_with_the_daily_job():
    lakehouse = JOBS["gpnip_backfill"]["tasks"][-1]
    assert lakehouse["run_job_task"]["job_id"] == "${resources.jobs.gpnip_lakehouse.id}"
    assert after(lakehouse) == {"backfill"}


def test_the_monthly_training_has_its_schedule():
    schedule = JOBS["gpnip_train_fraud_model"]["schedule"]
    assert (schedule["quartz_cron_expression"], schedule["pause_status"]) == ("0 0 3 1 * ?", "${var.schedules_status}")


def test_a_replay_ends_with_the_daily_job():
    replay, lakehouse = JOBS["gpnip_replay"]["tasks"]
    assert replay["notebook_task"]["notebook_path"].endswith("08_replay.py")
    assert lakehouse["run_job_task"]["job_id"] == "${resources.jobs.gpnip_lakehouse.id}"
    assert after(lakehouse) == {"replay"}


def test_a_slow_daily_job_is_reported_at_the_promised_time():
    job = JOBS["gpnip_lakehouse"]
    (rule,) = job["health"]["rules"]
    minutes, unit = TARGETS["results are ready after the start of the daily job"]

    assert (rule["metric"], rule["value"], unit) == ("RUN_DURATION_SECONDS", minutes * 60, "minutes")
    assert job["email_notifications"]["on_duration_warning_threshold_exceeded"]


def test_a_missed_service_level_is_counted_and_a_missing_measurement_is_not():
    measured = dict.fromkeys(TARGETS) | {"a live event reaches Databricks": 10.5}
    missed = [name for name, _, _, _, met in judge(measured) if not met]

    assert missed == ["a live event reaches Databricks"]
    assert all(met for *_, met in judge({name: target for name, (target, _) in TARGETS.items()}))

    with pytest.raises(ValueError):
        judge({"something else": 1})


def test_a_deployment_leaves_the_live_stream_as_it_is():
    assert JOBS["gpnip_live_stream"]["continuous"]["pause_status"] == "${var.live_status}"


@pytest.mark.parametrize("job", ["gpnip_lakehouse", "gpnip_backfill", "gpnip_train_fraud_model"])
def test_a_job_sends_every_parameter_its_notebooks_read(job):
    for task in JOBS[job]["tasks"]:
        if "notebook_task" in task:
            sent = {p["name"] for p in JOBS[job]["parameters"]} | set(task["notebook_task"].get("base_parameters", {}))
            text = read(BUNDLE / "resources" / task["notebook_task"]["notebook_path"])
            assert set(re.findall(r'widgets\.get\("(\w+)"\)', text)) <= sent, task["task_key"]


def test_the_daily_job_never_trains_and_never_reads_the_answers():
    for name, path in STEPS.items():
        assert not path.endswith(("01_labels.py", "03_train.py")), name
        assert "fraud_labels" not in read(BUNDLE / "resources" / path), name


@pytest.mark.parametrize("name", ["03_train", "04_score"])
def test_the_model_is_trained_and_used_in_the_same_environment(name):
    # Another version of scikit-learn might not open the saved model.
    text = read(BUNDLE / "notebooks" / "fraud" / f"{name}.py")
    assert text.startswith('# Databricks notebook source\n# /// script\n'
                           '# [tool.databricks.environment]\n# environment_version = "5"\n# ///\n')


# --- pipeline -----------------------------------------------------------------

def test_the_pipeline_keeps_its_name_and_place():
    # Another default place would start a new event log.
    assert (PIPELINE["name"], PIPELINE["catalog"], PIPELINE["schema"]) == ("gpnip_live", "workspace", "default")


def test_every_table_of_the_pipeline_has_its_full_name():
    text = "".join(read(p) for p in sorted((BUNDLE / "pipeline").glob("*.py")))
    tables = re.findall(r'(?:dp\.table|dp\.materialized_view|create_streaming_table)\(\s*name="([^"]+)"', text)
    assert sorted(tables) == [
        "gpnip.realtime.events", "gpnip.realtime.events_broken", "gpnip.realtime.events_raw",
        "gpnip.realtime.fraud_alerts", "gpnip.realtime.payments_per_minute",
        "gpnip.realtime.purchases", "gpnip.silver.customer_history",
    ]


def test_the_pipeline_cannot_be_deleted_by_a_deployment():
    assert PIPELINE["lifecycle"]["prevent_destroy"] is True


def test_the_pipeline_gets_the_brokers_it_reads():
    text = "".join(read(p) for p in (BUNDLE / "pipeline").glob("*.py"))
    assert set(re.findall(r'spark\.conf\.get\("([\w.]+)"\)', text)) == set(PIPELINE["configuration"])


def test_the_pipeline_never_reads_kafka_from_the_beginning():
    for path in (BUNDLE / "pipeline").glob("*.py"):
        text = read(path)
        assert text.count('format("kafka")') == text.count('.option("startingOffsets", "latest")') == 1, path.name


def test_a_deleted_customer_does_not_stop_the_pipeline():
    assert '.option("skipChangeCommits", "true")' in read(BUNDLE / "pipeline" / "live.py")


# --- values that do not belong in the code --------------------------------------

def test_no_variable_has_a_value_in_the_repository():
    assert set(CONFIG["variables"]) == {"kafka_brokers", "data_bucket", "warehouse_id", "live_status", "schedules_status"}
    assert not [name for name, v in CONFIG["variables"].items() if "default" in v]


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.relative_to(BUNDLE).as_posix())
def test_no_account_workspace_or_person_is_written_down(path):
    text = read(path)
    assert not re.search(r"\b\d{12}\b", text), "AWS account id"
    assert not re.search(r"dbc-[0-9a-f]{8}|cloud\.databricks\.com", text), "workspace address"
    assert not re.search(r"\bdapi[0-9a-f]{8}", text), "Databricks token"
    assert not re.search(r"[\w.]+@(?!example\.test)[\w-]+\.\w+", text), "email address"


def test_no_kafka_address_is_written_down():
    assert [p.name for p in FILES if "amazonaws.com" in read(p)] == []


# --- notebooks ------------------------------------------------------------------

@pytest.mark.parametrize("path", NOTEBOOKS, ids=lambda p: p.relative_to(BUNDLE).as_posix())
def test_every_python_cell_can_be_read(path):
    for cell in cells(path):
        lines = cell.split("\n")

        if lines[0].startswith("# MAGIC %"):
            assert all(line.startswith("# MAGIC") for line in lines), "SQL and Python in one cell"
        else:
            assert "# MAGIC" not in cell
            ast.parse(cell)


@pytest.mark.parametrize("path", NOTEBOOKS, ids=lambda p: p.relative_to(BUNDLE).as_posix())
def test_a_notebook_finds_the_shared_functions(path):
    text = read(path)

    if "from lakehouse" in text:
        up = re.search(r'os\.path\.abspath\("([./]+src)"\)', text).group(1)
        assert (path.parent / up).resolve() == BUNDLE / "src"
        assert text.index("sys.path.append") < text.index("from lakehouse")


@pytest.mark.parametrize("path", NOTEBOOKS, ids=lambda p: p.relative_to(BUNDLE).as_posix())
def test_all_imports_are_in_the_first_python_cell(path):
    python = [c for c in cells(path) if not c.startswith("# MAGIC")]

    for cell in python[1:]:
        found = [n for n in ast.walk(ast.parse(cell)) if isinstance(n, (ast.Import, ast.ImportFrom))]
        assert not found, "an import below the first Python cell"


def test_a_stream_does_not_depend_on_the_shared_functions():
    # foreachBatch runs on another machine, where src/ cannot be imported.
    for name, function in (("silver/02_events", "save_events"), ("silver/03_transactions", "save_transactions"),
                           ("silver/04_payments", "save_payments"), ("gold/02_facts", "save_facts")):
        text = read(BUNDLE / "notebooks" / f"{name}.py")
        body = text.split(f"def {function}(")[1].split("# COMMAND")[0]
        assert ".sparkSession.sql(" in body and "spark." not in body.replace("batch.sparkSession.", ""), name


# --- shared functions -------------------------------------------------------------

def test_the_tables_of_the_topics():
    assert [bronze_table(d) for d in DOMAINS] == [
        "gpnip.bronze.authorizations_raw", "gpnip.bronze.clearing_raw",
        "gpnip.bronze.settlements_raw", "gpnip.bronze.refunds_raw",
        "gpnip.bronze.disputes_raw", "gpnip.bronze.fraud_signals_raw",
    ]


@pytest.mark.parametrize("value, expected", [
    ("2", ["batch-002.jsonl"]),
    (" 10 ", ["batch-010.jsonl"]),
    ("1-3", ["batch-001.jsonl", "batch-002.jsonl", "batch-003.jsonl"]),
])
def test_the_files_of_a_backfill(value, expected):
    assert batch_files(value) == expected


@pytest.mark.parametrize("value", ["", "abc", "0", "3-1", "1-", "-2", "1-2-3", "1.5", "1'); DROP"])
def test_a_wrong_batch_is_refused(value):
    with pytest.raises(ValueError):
        batch_files(value)


def test_the_alert_reports_warnings_and_follows_the_schedules():
    alert, = load("resources/alert.yml")["resources"]["alerts"].values()

    assert "gpnip.monitoring.check_results" in alert["query_text"]
    assert "problems" == alert["evaluation"]["source"]["name"]
    assert alert["evaluation"]["comparison_operator"] == "GREATER_THAN"
    assert alert["evaluation"]["threshold"] == {"value": {"double_value": 0}}
    assert alert["schedule"]["pause_status"] == "${var.schedules_status}"
    assert "/api/2.0/alerts" not in read(BUNDLE / "notebooks/06_monitoring.py"), "only the bundle makes the alert"
