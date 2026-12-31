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
                             "load.dbt", "reconcile", "alert_on_rejects",
                             "choose_path", "reset_backfill", "weekly_report"}, dag.task_ids
assert type(dag.timetable).__name__ == "CronTriggerTimetable", dag.timetable
assert dag.timetable.summary == "0 10 * * 1", dag.timetable.summary
assert not dag.catchup, "missed weeks must not all run at once"
assert upstream("transform") == {"extract"} and upstream("bucket") == {"transform"}
assert "bucket" in upstream("publish")
assert "publish" in upstream("load.consume")
assert "load.consume" in upstream("load.wait_caught_up")
assert upstream("load.dbt") == {"load.wait_caught_up"}
assert upstream("reconcile") == {"load.dbt"}
assert upstream("alert_on_rejects") == {"reconcile"}
assert upstream("weekly_report") == {"reconcile"}
assert dag.get_task("weekly_report").trigger_rule == "all_success", "the report needs reconcile to succeed"

# Acceptance criterion 5: a backfill goes round extract, transform and bucket.
assert upstream("extract") == {"choose_path"} and upstream("reset_backfill") == {"choose_path"}
assert upstream("publish") == {"bucket", "reset_backfill"}
assert dag.get_task("publish").trigger_rule == "none_failed_min_one_success"
assert dag.get_task("reconcile").trigger_rule == "none_failed"
assert dag.params["snapshot"] == "", "a run with no settings must be a normal run"

# Acceptance criteria 3 and 4: retries only where safe, backoff between them, an alert on every task.
EXPECTED = {"choose_path": 0, "reset_backfill": 1, "extract": 2, "transform": 0, "bucket": 2, "publish": 0, "load.consume": 2,
            "load.wait_caught_up": 0, "load.dbt": 1, "reconcile": 1, "alert_on_rejects": 0, "weekly_report": 1}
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
print("DAG OK: 12 tasks, 'load' mapped over postgres and bigquery, Mondays 10:00, retries, alerts and backfill path as planned")
