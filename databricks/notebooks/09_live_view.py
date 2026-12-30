# Databricks notebook source
# MAGIC %md
# MAGIC # Live view
# MAGIC The live events as a picture that draws itself again every few seconds. Open it and click **Run all**.
# MAGIC A dashboard shows saved results until somebody refreshes it; this asks the live table every time.

# COMMAND ----------

import time

import matplotlib.pyplot as plt
from IPython.display import clear_output

# COMMAND ----------

dbutils.widgets.text("minutes", "60", "Stop after (minutes)")
END = time.monotonic() + 60 * int(dbutils.widgets.get("minutes"))
PAUSE_SECONDS = 5

QUERY = """
    SELECT
      from_utc_timestamp(timestamp_seconds(floor(unix_timestamp(published_at) / 10) * 10), 'Asia/Kolkata') AS time,
      count(*)                                                              AS events,
      count_if(event_type = 'AUTHORIZATION_APPROVED')                       AS approved,
      count_if(event_type = 'AUTHORIZATION_DECLINED')                       AS declined,
      avg(unix_millis(_ingested_at) - unix_millis(published_at)) / 1000     AS delay
    FROM gpnip.realtime.events
    WHERE published_at >= current_timestamp() - INTERVAL 10 MINUTES
    GROUP BY 1
    ORDER BY 1
"""

ALARMS = """
    SELECT
      date_format(from_utc_timestamp(alarm_at, 'Asia/Kolkata'), 'HH:mm:ss') AS time,
      rule, card_id, payments, shops, round(smallest, 2) AS smallest, round(largest, 2) AS largest,
      round((unix_millis(found_at) - unix_millis(published_at)) / 1000, 1) AS seconds_to_find
    FROM gpnip.realtime.fraud_alerts
    WHERE published_at >= current_timestamp() - INTERVAL 10 MINUTES
    ORDER BY alarm_at DESC
"""

# COMMAND ----------

while time.monotonic() < END:
    data = spark.sql(QUERY).toPandas()
    alarms = spark.sql(ALARMS).toPandas()
    clear_output(wait=True)

    if data.empty:
        print("No live events in the last 10 minutes. Is gpnip-live running, and the job gpnip_live_stream?")
    else:
        figure, (events, payments) = plt.subplots(2, 1, figsize=(13, 7), sharex=True)
        width = 8 / 86400  # 8 of the 10 seconds, in days

        events.bar(data["time"], data["events"], width=width, color="#077A9D")
        events.set_title(f"Live events, every 10 seconds   |   {data['events'].sum():,} in 10 minutes   "
                         f"|   {data['delay'].iloc[-1]:.1f} seconds from Kafka to here")

        payments.bar(data["time"], data["approved"], width=width, color="#00A972", label="approved")
        payments.bar(data["time"], data["declined"], width=width, bottom=data["approved"], color="#FFAB00", label="declined")
        payments.set_title(f"Payments   |   {data['approved'].sum():,} approved   |   {data['declined'].sum():,} declined   "
                           f"|   {len(alarms):,} fraud alarms")
        payments.legend(loc="upper left")

        display(figure)
        plt.close(figure)

        # Databricks cannot show an empty table: the first alarm needs some minutes.
        if not alarms.empty:
            display(alarms.head(10))

    time.sleep(PAUSE_SECONDS)
