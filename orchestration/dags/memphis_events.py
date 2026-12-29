"""Memphis events DAG (Ticket B3). Slice 2: one task, to prove that Airflow can start the task
image and that the container can reach the Postgres on this computer. It only reads.

Manual only: GitHub Actions owns the weekly schedule.
"""

import os
from datetime import timedelta

from airflow.providers.docker.operators.docker import DockerOperator
from airflow.sdk import DAG

TASK_IMAGE = "mtsn-tasks:local"

CHECK_POSTGRES = """
import os, psycopg2
conn = psycopg2.connect(host="host.docker.internal", port=os.environ["PGPORT"], user=os.environ["PGUSER"],
                        password=os.environ["PGPASSWORD"], dbname=os.environ["PGDATABASE"], connect_timeout=5)
conn.set_session(readonly=True)
with conn.cursor() as cur:
    cur.execute("SELECT count(*) FROM fact_events")
    print("reached local Postgres; fact_events rows:", cur.fetchone()[0])
conn.close()
"""

with DAG(
    dag_id="memphis_events",
    description="Learning-path orchestration on this computer. Never touches Supabase.",
    schedule=None,
    catchup=False,
    max_active_runs=1,
    tags=["learning"],
):
    DockerOperator(
        task_id="check_postgres",
        image=TASK_IMAGE,
        command=["python", "-c", CHECK_POSTGRES],
        # private_environment is hidden from the web page. The values come from the scheduler's
        # environment (compose.yml); the DAG processor does not have them and does not need them.
        private_environment={
            "PGUSER": os.environ.get("LOCAL_PG_USER", ""),
            "PGPASSWORD": os.environ.get("LOCAL_PG_PASSWORD", ""),
            "PGPORT": os.environ.get("LOCAL_PG_PORT", ""),
            "PGDATABASE": os.environ.get("LOCAL_PG_DBNAME", ""),
        },
        mount_tmp_dir=False,
        auto_remove="force",
        execution_timeout=timedelta(minutes=5),
        retries=0,
    )
