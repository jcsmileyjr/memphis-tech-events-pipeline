"""Check the DAG's shape (Ticket B3). Needs Airflow, so it runs inside the Airflow container:

    Get-Content orchestration/check_dag.py | docker exec -i mtsn-airflow-airflow-scheduler-1 python -
"""

from airflow.dag_processing.dagbag import DagBag

bag = DagBag("/opt/airflow/dags")
assert not bag.import_errors, bag.import_errors
dag = bag.dags["memphis_events"]


def upstream(task_id: str) -> set:
    return set(dag.get_task(task_id).upstream_task_ids)


assert set(dag.task_ids) == {"extract", "transform", "bucket", "publish", "load.consume", "load.wait_caught_up",
                             "load.dbt", "reconcile"}, dag.task_ids
assert type(dag.timetable).__name__ == "NullTimetable", "the DAG must be manual only"
assert upstream("transform") == {"extract"} and upstream("bucket") == {"transform"}
assert "bucket" in upstream("publish")
assert "publish" in upstream("load.consume")
assert "load.consume" in upstream("load.wait_caught_up")
assert upstream("load.dbt") == {"load.wait_caught_up"}
assert upstream("reconcile") == {"load.dbt"}

# Acceptance criterion 2: one task group, mapped over both sinks.
group = dag.task_group_dict["load"]
assert type(group).__name__ == "MappedTaskGroup", type(group).__name__
sinks = group._expand_input.value["sink"]
assert list(sinks) == ["postgres", "bigquery"], sinks
print("DAG shape OK: 8 tasks, 'load' mapped over postgres and bigquery, manual only")
