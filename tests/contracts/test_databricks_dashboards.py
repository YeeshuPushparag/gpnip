"""The dashboards: every chart finds its columns, and only the allowed tables are read."""
import json
import re
from pathlib import Path

import pytest
import yaml

BUNDLE = Path(__file__).resolve().parents[2] / "databricks"
RESOURCES = yaml.safe_load((BUNDLE / "resources" / "dashboards.yml").read_text(encoding="utf-8"))
DASHBOARDS = RESOURCES["resources"]["dashboards"]

# A wrong version gives an empty chart, not an error.
VERSIONS = {"counter": 2, "table": 2, "bar": 3, "line": 3}


def load(name):
    path = BUNDLE / "resources" / DASHBOARDS[name]["file_path"]
    return json.loads(path.read_text(encoding="utf-8"))


def widgets(dashboard):
    return [item for page in dashboard["pages"] for item in page["layout"]]


def charts(dashboard):
    return [item["widget"] for item in widgets(dashboard) if "spec" in item["widget"]]


def field_names(node):
    """Every column that the drawing of a chart asks for."""
    if isinstance(node, dict):
        own = [node["fieldName"]] if "fieldName" in node else []
        return own + [name for value in node.values() for name in field_names(value)]

    return [name for value in node for name in field_names(value)] if isinstance(node, list) else []


def test_every_file_is_deployed():
    used = {(BUNDLE / "resources" / d["file_path"]).resolve() for d in DASHBOARDS.values()}
    assert used == set((BUNDLE / "dashboards").glob("*"))


@pytest.mark.parametrize("name", DASHBOARDS)
def test_viewers_use_their_own_rights(name):
    assert DASHBOARDS[name]["embed_credentials"] is False
    assert DASHBOARDS[name]["warehouse_id"] == "${var.warehouse_id}"


@pytest.mark.parametrize("name", DASHBOARDS)
def test_every_chart_finds_its_data_and_its_columns(name):
    dashboard = load(name)
    queries = {d["name"]: "".join(d["queryLines"]) for d in dashboard["datasets"]}
    used = set()

    for widget in charts(dashboard):
        spec, query = widget["spec"], widget["queries"][0]["query"]
        assert spec["version"] == VERSIONS[spec["widgetType"]], widget["name"]
        assert set(field_names(spec["encodings"])) == {f["name"] for f in query["fields"]}, widget["name"]
        used.add(query["datasetName"])

        for field in query["fields"]:
            column = re.search(r"`(\w+)`", field["expression"]).group(1)
            assert re.search(rf"\b{column}\b", queries[query["datasetName"]]), (widget["name"], column)

    assert used == set(queries), "a query without a chart"


@pytest.mark.parametrize("name", DASHBOARDS)
def test_no_two_charts_overlap_and_no_row_has_a_gap(name):
    for page in load(name)["pages"]:
        assert page["layoutVersion"] == "GRID_V1"
        taken = {}

        for item in page["layout"]:
            place = item["position"]

            for x in range(place["x"], place["x"] + place["width"]):
                for y in range(place["y"], place["y"] + place["height"]):
                    assert (x, y) not in taken, (item["widget"]["name"], taken.get((x, y)))
                    taken[x, y] = item["widget"]["name"]

        height = max(y for _, y in taken) + 1
        assert set(taken) == {(x, y) for x in range(12) for y in range(height)}


@pytest.mark.parametrize("name, schemas", [
    ("gpnip_payments", {"gold"}),
    ("gpnip_fraud", {"gold", "ml"}),
    ("gpnip_operations", {"monitoring", "realtime"}),
])
def test_a_dashboard_reads_only_the_allowed_schemas(name, schemas):
    assert set(re.findall(r"gpnip\.(\w+)\.", json.dumps(load(name)))) == schemas


def test_the_model_is_judged_only_on_payments_it_never_learned_from():
    for dataset in load("gpnip_fraud")["datasets"]:
        query = "".join(dataset["queryLines"])

        if "fraud_labels" in query:
            assert "WHERE NOT r.used_in_training" in query, dataset["name"]
