"""Check the DAG's shape (Ticket B3). Needs Airflow, so it runs inside the Airflow container:

    Get-Content orchestration/check_dag.py | docker exec -i mtsn-airflow-airflow-scheduler-1 python -
"""

import sys

from airflow.dag_processing.dagbag import DagBag

sys.path.insert(0, "/opt/airflow/dags")   # Airflow adds this itself when it runs the DAG

bag = DagBag("/opt/airflow/dags")
assert not bag.import_errors, bag.import_errors
dag = bag.dags["memphis_events"]


def upstream(task_id: str) -> set:
    return set(dag.get_task(task_id).upstream_task_ids)


assert set(dag.task_ids) == {"extract", "transform", "bucket", "publish", "load.consume", "load.wait_caught_up",
                             "load.dbt", "reconcile", "alert_on_rejects"}, dag.task_ids
assert type(dag.timetable).__name__ == "NullTimetable", "the DAG must be manual only"
assert upstream("transform") == {"extract"} and upstream("bucket") == {"transform"}
assert "bucket" in upstream("publish")
assert "publish" in upstream("load.consume")
assert "load.consume" in upstream("load.wait_caught_up")
assert upstream("load.dbt") == {"load.wait_caught_up"}
assert upstream("reconcile") == {"load.dbt"}
assert upstream("alert_on_rejects") == {"reconcile"}

# Acceptance criteria 3 and 4: retries only where safe, backoff between them, an alert on every task.
EXPECTED = {"extract": 2, "transform": 0, "bucket": 2, "publish": 0, "load.consume": 2,
            "load.wait_caught_up": 0, "load.dbt": 1, "reconcile": 1, "alert_on_rejects": 0}
for task_id, retries in EXPECTED.items():
    found = dag.get_task(task_id)
    assert found.retries == retries, f"{task_id}: retries={found.retries}, expected {retries}"
    assert found.retry_exponential_backoff == 2.0, f"{task_id}: no backoff"
    assert found.has_on_failure_callback, f"{task_id}: no failure alert"

# Acceptance criterion 2: one task group, mapped over both sinks.
group = dag.task_group_dict["load"]
assert type(group).__name__ == "MappedTaskGroup", type(group).__name__
sinks = group._expand_input.value["sink"]
assert list(sinks) == ["postgres", "bigquery"], sinks
print("DAG OK: 9 tasks, 'load' mapped over postgres and bigquery, manual only, retries and alerts as planned")
