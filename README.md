# GPNIP: Global Payment Network & Intelligence Platform

A card payment network in miniature, from the moment somebody pays until a fraud analyst decides. It is the part between
the bank of the shop and the bank of the customer. A simulator plays the customers, shops and banks. AWS moves the payments, Databricks turns them into checked tables, finds fraud and shows the
results.

**All data is simulated.** No real person or card is in it. The benefit: the true answers are known, so every count and
every fraud decision can be checked.

| | |
|---|---|
| Customers, cards, shops | 1,000,000 / 1,500,000 / 100,000 |
| Payments in the history | 2,040,889, with about 8 million events |
| Live payments | 500 to 850 a minute, up to about 1 million a day |
| From Kafka to a Databricks table | 2.1 to 2.4 seconds on average (802,685 events in 13.4 minutes) |
| First nightly job, with the complete history | 6 min 14 s, all 18 checks passed |
| Automatic tests | more than 1,350 |

![The page Live of the app: 7,195 payments in 10 minutes and the newest fraud alarms](docs/images/app-live.png)

*The analyst's app while payments are running. It updates itself every 5 seconds; a payment is visible about 2 seconds
after Kafka received it.*

## One real case from the data

A British card makes 8 payments of 1 to 5 rupees in one Indian airline shop. Two minutes later it pays 4,231 pounds in a
British department store, and the bank approves it. Alone, the large payment looks normal. In the app, the analyst sees
the whole story, and the model says BLOCK for all nine.

![A card in the app: eight tiny payments, then a large one](docs/images/app-investigate.png)

The analyst decides, with a reason. A decision is never changed, only added:

![The page Decisions of the app](docs/images/app-decisions.png)

## How it works

```mermaid
flowchart LR
    SIM["Simulator<br/>pools of payments<br/>without a time"] --> GW["Gateway<br/>stamps the present time,<br/>sends them second by second"]
    GW -->|at once| K["Kafka<br/>(Amazon MSK)"]
    GW -->|full record| S3[("Amazon S3")]
    BANK["Daily file<br/>settlements, refunds,<br/>disputes"] --> S3
    K --> LIVE["Live pipeline<br/>fraud rules with state"]
    S3 --> NIGHT["Nightly job<br/>Bronze, Silver, Gold"]
    NIGHT --> ML["Fraud model<br/>OK, CHALLENGE, BLOCK"]
    LIVE --> APP["Analyst's app<br/>watch, investigate, decide"]
    ML --> APP
    NIGHT --> DASH["Dashboards"]
    APP -->|decisions| ML
```

1. **A payment happens.** The gateway picks a case from the pool, gives it the present time and sends it. An attack keeps
   its rhythm: five payments, 20 seconds apart.
2. **Live.** The approval is in Databricks seconds later. Rules with a memory for each card raise an alarm while an attack
   is still going on.
3. **Days later.** Settlements, refunds and disputes arrive as a daily file, as from a real bank.
4. **At night.** One job reads everything new from S3, brings each changed payment up to date, checks the result, scores
   every new payment with the fraud model and refreshes the dashboards. It needs neither Kafka nor Airflow.
5. **A person decides.** In the app, an analyst sees the whole story of a payment, card or customer and decides: fraud or
   not. The model learns from these decisions every month.

## What is interesting here

- **Nothing is lost or counted twice.** The gateway survives a crash in the middle of sending; every load can be repeated.
  The result is proven by counting, not assumed.
- **Incremental, and proven right.** The nightly job touches only what changed. It was compared with a complete
  calculation of 2.1 million payments: 0 differences.
- **Late and broken data.** A broken event waits in a dead-letter table with its reason and can be repaired and replayed.
  Tried in Databricks with 8 events broken on purpose: 6 were repaired, 2 were cut off and settled by their good copy.
- **Loading twice counts once.** A backfill read 394,779 events from S3 a second time, and all 18 checks still showed 0.
- **An honest fraud model.** It is tested only on payments newer than those it learned from. A new model replaces the old
  one only if it is better on the same payments.
- **A mistake found by looking at the dashboard.** The first live payments showed that the model stopped too many honest
  shoppers: people who go from shop to shop, which nobody did in the history. The training now learns from history and
  live payments alike. In a test, 9% of these shoppers were stopped instead of 59%. Trained again in Databricks, the new
  model beat the old one on the same payments: average precision 0.959 against 0.937.
- **An audit trail.** A decision can be added but never changed; Delta Lake itself refuses.
- **Privacy.** Names and contacts are masked, filtered by country and tagged. One notebook deletes a person everywhere.
- **Everything is code.** Terraform builds AWS, a Databricks bundle holds the jobs, pipeline, dashboards and app, and
  Jenkins tests every push and deploys it. No AWS key is stored anywhere.

## More pictures

**The nightly job**, from the files in S3 to the refreshed dashboards:

![The graph of the nightly job, all tasks green](docs/images/nightly-job.png)

**The model against simple rules**, on the newest payments of the history. The table on the right also counts live
payments: when the model blocks a payment, it is right in 96% of the cases.

![Dashboard GPNIP Fraud](docs/images/dashboard-fraud.png)

<details>
<summary>Dashboard with all payments, masked cardholder, a live alarm, Airflow, the email alert</summary>

**All payments**
![Dashboard GPNIP Payments](docs/images/dashboard-payments.png)

**What an analyst without the right to see personal data gets**
![The cardholder is masked](docs/images/app-investigate-masked.png)

**A card right after a live alarm.** The model has not scored it yet; that happens at night.
![A card with a live alarm](docs/images/app-live-alarm-card.png)

**The workflows of the sending side**
![Four workflows in Airflow](docs/images/airflow-workflows.png)

**Live switched on:** server, stream, payments, and proof that they arrive
![The workflow gpnip_live_start](docs/images/airflow-live-start.png)

**A green job can still have something to look at.** Here a check had a warning, and the alert sent an email.
![The alert was triggered](docs/images/alert.png)

</details>

## Built with

| Part | Tools |
|---|---|
| Simulator and gateway | Python, Docker, SQLite |
| Transport | Apache Kafka (Amazon MSK), Amazon S3 |
| Lakehouse | Databricks: Delta Lake, Auto Loader, Structured Streaming, Lakeflow pipelines and jobs, Unity Catalog |
| Fraud | stateful Spark streaming, scikit-learn, MLflow |
| Results | AI/BI dashboards, a Databricks App with Streamlit |
| Orchestration | Apache Airflow (Amazon MWAA) for the sending side, Databricks jobs for the rest |
| Infrastructure | Terraform, Jenkins, Amazon ECR, IAM roles |

## Find your way

| Folder | Content |
|---|---|
| [`simulation/`](simulation) | the simulator: customers, payments, fraud patterns, the pool |
| [`producers/`](producers) | the gateway, the daily file, the programs for Kafka |
| [`databricks/`](databricks/README.md) | notebooks, live pipeline, jobs, dashboards and the app |
| [`airflow/dags/`](airflow/dags) | the workflows of the sending side |
| [`terraform/`](terraform/README.md) | everything in AWS |
| [`ci/`](ci/README.md), [`jenkins/`](jenkins/README.md) | tests, image, deployment, and the jobs started by hand |
| [`docs/decisions/`](docs/decisions) | why it is built this way: one page for each decision |
| [`docs/data-dictionary/`](docs/data-dictionary) | events, files, the life of a payment |
| [`docs/operations/`](docs/operations) | how to run it: start again with new data, use the simulator by hand |

## Try it on your computer

The simulator and the tests need only Python 3.12:

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements/dev.txt
python -m simulation.run --transactions 5000 --out data
python -m pytest
```

Tests for Spark, the fraud model and the app are skipped until `requirements/spark.txt` (needs Java), `requirements/ml.txt`
and `databricks/app/requirements.txt` are installed too.

## Limits

- The project is finished, so the schedules are switched off and the AWS parts are switched off to save cost. Everything can be
  built again from this repository.
- The frauds are simulated and follow clear patterns. Real fraud is harder.
- It runs in the free edition of Databricks, so the live part is switched on for a few hours at a time. The gateway and the
  workflows are made to run all day.
- Fraud is found shortly after a payment. Approving or refusing it takes milliseconds, and in real life that happens inside
  the bank.
