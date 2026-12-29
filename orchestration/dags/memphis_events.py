"""Memphis events DAG (Ticket B3): the learning path, on this computer only.

    extract -> transform -> bucket -> publish
        -> for each sink: consume -> wait_caught_up -> dbt
        -> reconcile -> alert_on_rejects

Retries are given only to steps that are safe to run twice. A task that still fails sends one
Discord message (alerts.py).

Sinks: the local Postgres and BigQuery (star_kafka). Nothing here can reach Supabase.
Manual only: GitHub Actions owns the weekly schedule.

Settings come from the scheduler's environment (orchestration/compose.yml). The DAG processor
does not have the secrets and does not need them, so every read below allows a missing value.
"""

import json
import os
from datetime import timedelta
from urllib.parse import quote

from alerts import REJECT_TASK, on_failure, rejected_counts
from airflow.providers.docker.operators.docker import DockerOperator
from airflow.sdk import DAG, PokeReturnValue, task, task_group
from airflow.sdk.exceptions import AirflowFailException
from docker.types import Mount

TASK_IMAGE = "mtsn-tasks:local"
NETWORK = "mtsn-kafka_default"       # Redpanda's network
SINKS = ["postgres", "bigquery"]
ADC_PATH = "/gcp/adc.json"           # the Google sign-in file, inside a container
KAFKA = {
    "KAFKA_BOOTSTRAP": "redpanda:9092",
    "KAFKA_TOPIC": "events_airflow",
    "KAFKA_REJECTED_TOPIC": "events_airflow.rejected",
}


# Why each number: a retry is only safe if running the task twice does no harm.
RETRIES = {
    "extract": 2,            # safe; network errors often pass
    "transform": 0,          # safe, but bad input fails the same way every time
    "bucket": 2,             # safe: identical data is accepted, different data is never replaced
    "publish": 0,            # NOT safe: every message would be added again
    "consume": 2,            # safe: rows are updated by event_id
    "wait_caught_up": 0,     # it already waits
    "dbt": 1,                # safe: tables are rebuilt
    "reconcile": 1,          # read-only
    REJECT_TASK: 0,          # a repeat would send a second message
}
# Waits between attempts: about 30 seconds, then about 60, never more than 5 minutes.
DEFAULT_ARGS = {
    "retry_delay": timedelta(seconds=30),
    "retry_exponential_backoff": 2.0,
    "max_retry_delay": timedelta(minutes=5),
    "on_failure_callback": on_failure,
}


def from_env(*names: str) -> dict[str, str]:
    """Only the settings that have a value: the scripts treat "" as a value, not as unset."""
    return {name: os.environ[name] for name in names if os.environ.get(name)}


def snapshot_env() -> dict[str, str]:
    return {
        "SNAPSHOT_S3_ENDPOINT_URL": "http://host.docker.internal:9000",
        **from_env("SNAPSHOT_S3_BUCKET", "SNAPSHOT_S3_ACCESS_KEY_ID", "SNAPSHOT_S3_SECRET_ACCESS_KEY",
                   "SNAPSHOT_S3_REGION"),
    }


def postgres_sink_env() -> dict[str, str]:
    part = {key: quote(os.environ.get(f"LOCAL_PG_{key}", ""), safe="")
            for key in ("USER", "PASSWORD", "PORT", "DBNAME")}
    url = f"postgresql://{part['USER']}:{part['PASSWORD']}@host.docker.internal:{part['PORT']}/{part['DBNAME']}"
    return {"KAFKA_PG_URL": url, "KAFKA_PG_IN_DOCKER": "1"}


def dbt_postgres_env() -> dict[str, str]:
    return {f"DBT_LOCAL_{key}": os.environ.get(f"LOCAL_PG_{key}", "")
            for key in ("USER", "PASSWORD", "PORT", "DBNAME")}


def bigquery_env() -> dict[str, str]:
    return {"KAFKA_BQ_DATASET": "star_kafka", "GOOGLE_APPLICATION_CREDENTIALS": ADC_PATH,
            **from_env("BQ_PROJECT", "BQ_LOCATION")}


def adc_mount(variable: str) -> Mount:
    """The folder holding one identity's adc.json, read-only. `variable` holds the folder's path.

    The folder, not the file: if a mounted path is missing, Docker creates a folder with that name,
    which for a file would get in the way of saving it later.
    """
    return Mount(target="/gcp", source=os.environ.get(variable, ""), type="bind", read_only=True)


def data_mount(layer: str) -> Mount:
    """A named volume that carries data/raw or data/clean from one task's container to the next."""
    return Mount(target=f"/app/data/{layer}", source=f"mtsn-airflow-{layer}", type="volume")


def container(**extra) -> dict:
    """What every DockerOperator here shares."""
    return {"image": TASK_IMAGE, "network_mode": NETWORK, "mount_tmp_dir": False, "auto_remove": "force",
            "execution_timeout": timedelta(minutes=10), **extra}


class SinkOperator(DockerOperator):
    """consume or dbt for one sink.

    The sink's name is known only when the mapped task runs, so the command, the secrets and the
    mounts are chosen then. Each sink gets only its own credentials.
    """

    template_fields = (*DockerOperator.template_fields, "sink")

    def __init__(self, *, sink: str, step: str, **kwargs):
        super().__init__(**kwargs)
        self.sink = sink
        self.step = step

    def execute(self, context):
        sink, step = self.sink, self.step
        if sink not in SINKS:
            raise ValueError(f"unknown sink {sink!r}")
        if step == "consume":
            self.command = ["python", "-m", "kafka_transport.consume", "--sink", sink,
                            "--group", f"airflow-to-{sink}", "--until-caught-up"]
            self.environment = {**self.environment, **KAFKA}
            self._private_environment = postgres_sink_env() if sink == "postgres" else bigquery_env()
            self.mounts = [] if sink == "postgres" else [adc_mount("MTSN_LOADER_ADC_DIR")]
        else:
            self.command = ["dbt", "build", "--target", "local" if sink == "postgres" else "bigquery"]
            if sink == "postgres":
                self._private_environment = dbt_postgres_env()
                self.mounts = []
            else:
                self._private_environment = {**bigquery_env(), "DBT_SOURCE_SCHEMA": "star_kafka"}
                self.mounts = [adc_mount("MTSN_DBT_ADC_DIR")]
        return super().execute(context)


with DAG(
    dag_id="memphis_events",
    description="Learning-path orchestration on this computer. Never touches Supabase.",
    schedule=None,
    catchup=False,
    max_active_runs=1,
    tags=["learning"],
    default_args=DEFAULT_ARGS,
):
    # Local dates in file names should match Memphis, not UTC.
    clock = {"TZ": "America/Chicago"}

    extract = DockerOperator(
        task_id="extract",
        command=["python", "extract.py"],
        environment=clock,
        private_environment=from_env("CONTENTFUL_SPACE_ID", "CONTENTFUL_ACCESS_TOKEN",
                                     "CONTENTFUL_ENVIRONMENT", "CONTENTFUL_CONTENT_TYPE"),
        mounts=[data_mount("raw")],
        retries=RETRIES["extract"],
        **container(),
    )
    # extract and transform get no snapshot settings on purpose: the bucket task is the one writer.
    transform = DockerOperator(
        task_id="transform",
        retries=RETRIES["transform"],
        command=["python", "transform.py"],
        environment=clock,
        mounts=[data_mount("raw"), data_mount("clean")],
        **container(),
    )
    bucket = DockerOperator(
        task_id="bucket",
        retries=RETRIES["bucket"],
        command=["python", "orchestration/steps.py", "bucket"],
        environment=clock,
        private_environment=snapshot_env(),
        mounts=[data_mount("raw"), data_mount("clean")],
        **container(),
    )
    publish = DockerOperator(
        task_id="publish",
        retries=RETRIES["publish"],
        command=["python", "orchestration/steps.py", "publish", "--key", "{{ ti.xcom_pull(task_ids='bucket') }}"],
        environment={**clock, **KAFKA},
        private_environment=snapshot_env(),
        **container(),
    )

    @task.sensor(poke_interval=15, timeout=300, mode="reschedule", retries=RETRIES["wait_caught_up"],
                 map_index_template="{{ task.op_kwargs['sink'] }}")
    def wait_caught_up(sink: str, published: str) -> PokeReturnValue:
        """Done when this sink's consumer group has passed everything publish sent.

        Rejected messages are committed like any other, so they cannot make this wait forever.
        """
        from confluent_kafka import Consumer, TopicPartition

        sent = json.loads(published)
        group = f"airflow-to-{sink}"
        reader = Consumer({"bootstrap.servers": KAFKA["KAFKA_BOOTSTRAP"], "group.id": group,
                           "enable.auto.commit": False})
        try:
            wanted = [TopicPartition(KAFKA["KAFKA_TOPIC"], int(p)) for p in sent["end"]]
            behind = sum(max(sent["end"][str(c.partition)] - max(c.offset, 0), 0)
                         for c in reader.committed(wanted, timeout=10))
            print(f"{sink}: {behind} message(s) still to handle")
            if behind:
                return PokeReturnValue(is_done=False)

            # Count what this group rejected since this run published. A set, so that a message
            # rejected twice (after a retried batch) counts once.
            rejected_part = TopicPartition(KAFKA["KAFKA_REJECTED_TOPIC"], 0, sent["rejected_start"])
            _, high = reader.get_watermark_offsets(rejected_part, timeout=10)
            reader.assign([rejected_part])
            rejected, position = set(), sent["rejected_start"]
            while position < high:
                message = reader.poll(10)
                if message is None or message.error():
                    raise RuntimeError(f"could not read {KAFKA['KAFKA_REJECTED_TOPIC']}")
                position = message.offset() + 1
                headers = dict(message.headers() or [])
                if headers.get("consumer_group", b"").decode() == group:
                    rejected.add((headers.get("source_partition"), headers.get("source_offset")))
        finally:
            reader.close()
        print(f"{sink}: caught up; {len(rejected)} of {sent['sent']} message(s) rejected")
        return PokeReturnValue(is_done=True, xcom_value={"sink": sink, "rejected": len(rejected)})

    @task_group(group_id="load")
    def load_sink(sink: str):
        consume = SinkOperator(task_id="consume", sink=sink, step="consume", environment=clock,
                               retries=RETRIES["consume"],
                               map_index_template="{{ task.sink }}", **container())
        dbt = SinkOperator(task_id="dbt", sink=sink, step="dbt", environment=clock, working_dir="/app/dbt",
                           retries=RETRIES["dbt"],
                           map_index_template="{{ task.sink }}", **container())
        consume >> wait_caught_up(sink=sink, published=publish.output) >> dbt

    reconcile = DockerOperator(
        task_id="reconcile",
        retries=RETRIES["reconcile"],
        command=["python", "orchestration/steps.py", "reconcile"],
        environment=clock,
        # Only reads. The dbt sign-in can read star_kafka and analytics_kafka, so one file is enough.
        private_environment={**postgres_sink_env(), **bigquery_env()},
        mounts=[adc_mount("MTSN_DBT_ADC_DIR")],
        **container(),
    )

    @task(task_id=REJECT_TASK, retries=RETRIES[REJECT_TASK])
    def alert_on_rejects(ti=None):
        """Everything else has finished by now. Fail, so that an alert is sent, if a row was rejected."""
        rejected = rejected_counts(ti.xcom_pull(task_ids="load.wait_caught_up", map_indexes=[0, 1]))
        if rejected:
            raise AirflowFailException(f"rows were rejected: {rejected}")
        print("no rows were rejected")

    extract >> transform >> bucket >> publish >> load_sink.expand(sink=SINKS) >> reconcile >> alert_on_rejects()
