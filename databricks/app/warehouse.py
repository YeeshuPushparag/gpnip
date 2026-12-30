"""Questions to the SQL warehouse. The app logs in as itself, with its own few rights."""
import os

import pandas as pd
import streamlit as st
from databricks import sql
from databricks.sdk.core import Config

ZONE = os.environ["TIME_ZONE"]


def _connect():
    login = Config()

    return sql.connect(
        server_hostname=login.host.removeprefix("https://"),
        http_path=f"/sql/1.0/warehouses/{os.environ['WAREHOUSE_ID']}",
        credentials_provider=lambda: login.authenticate,
    )


def _run(query, values):
    # One connection for each visitor, kept: a new one for every question would be slow.
    if "connection" not in st.session_state:
        st.session_state.connection = _connect()

    with st.session_state.connection.cursor() as cursor:
        cursor.execute(query, values)
        rows = cursor.fetchall() if cursor.description else []
        return pd.DataFrame(rows, columns=[column[0] for column in cursor.description or []])


def ask(query, **values):
    """Run one query. The values are sent apart from its text, so nobody can type SQL into a box."""
    if ":zone" in query:
        values["zone"] = ZONE

    try:
        return _run(query, values)
    except sql.Error:
        # The warehouse closes a connection that was quiet for long. Once more with a new one;
        # the only query that writes (queries.DECIDE) can be repeated without harm.
        st.session_state.pop("connection", None)
        return _run(query, values)
