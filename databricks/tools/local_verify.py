"""
local_verify.py -- run the Databricks notebooks' logic on a LOCAL Spark + open-source Delta Lake.

This is NOT Databricks. It can show that the PySpark validation, the MERGE logic and the gold SQL behave as intended
on open-source Delta. It cannot show anything about serverless limits, Unity Catalog, volumes, Databricks's MERGE
metrics, or Free Edition. Nothing here counts as a Databricks result.

Needs pyspark + delta-spark (NOT in the project's requirements; install them in a throwaway virtual environment
outside the repo), Java 17+ (set JAVA_HOME for the process if your default is older), and on Windows a HADOOP_HOME
with winutils. Everything is written under --workdir; the repo is only read.

STATUS: written but never run to completion. A first attempt on Windows stopped at "HADOOP_HOME and hadoop.home.dir
are unset". Expect it may need fixes on its first successful run.

    python databricks/tools/local_verify.py --workdir DIR --earlier data/clean/events_clean_2026-11-07.json --pinned PINNED.json

Runs: earlier, earlier again, pinned (the three-run test), the gold SQL, then negative tests
(duplicate id, rejected row, half-size guard). Prints real output and exits non-zero if any check fails.
"""

import argparse
import contextlib
import io
import json
import re
import shutil
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
NOTEBOOKS = REPO / "databricks" / "notebooks"
sys.path.insert(0, str(Path(__file__).resolve().parent))
import snapshot_stats  # noqa: E402  (same folder; stdlib only)

CELL_SPLIT = re.compile(r"^(?:# |-- )COMMAND ----------\s*$", re.MULTILINE)
FAILURES: list[str] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {label}{(' -- ' + detail) if detail else ''}")
    if not ok:
        FAILURES.append(label)


def make_spark(workdir: Path):
    from delta import configure_spark_with_delta_pip
    from pyspark.sql import SparkSession

    builder = (
        SparkSession.builder.master("local[2]").appName("memphis-local-verify")
        .config("spark.sql.extensions", "io.delta.sql.DeltaSparkSessionExtension")
        .config("spark.sql.catalog.spark_catalog", "org.apache.spark.sql.delta.catalog.DeltaCatalog")
        .config("spark.sql.warehouse.dir", str(workdir / "warehouse"))
        .config("spark.sql.session.timeZone", "UTC")
        .config("spark.sql.ansi.enabled", "true")           # serverless runs with ANSI mode on
        .config("spark.ui.enabled", "false")
        .config("spark.sql.shuffle.partitions", "4")
    )
    return configure_spark_with_delta_pip(builder).getOrCreate()


def run_notebook(spark, path: Path, overrides: dict) -> None:
    """Execute a Databricks-source-format .py notebook cell by cell, with parameter overrides."""
    text = path.read_text(encoding="utf-8")
    g = {"spark": spark, "display": lambda df, *a, **k: df.show(50, truncate=60), "_OVERRIDES": overrides,
         "__name__": "__notebook__"}
    for i, cell in enumerate(CELL_SPLIT.split(text)):
        code = "\n".join(line for line in cell.splitlines() if not line.startswith("# MAGIC"))
        if code.strip():
            exec(compile(code, f"{path.name}[cell {i}]", "exec"), g)


def run_sql_notebook(spark, path: Path, namespace: str) -> list:
    text = path.read_text(encoding="utf-8")
    results = []
    for cell in CELL_SPLIT.split(text):
        lines = [ln for ln in cell.splitlines() if not ln.startswith("-- MAGIC") and not ln.startswith("-- Databricks")]
        sql = "\n".join(lines)
        sql = re.sub(r"USE CATALOG <your_catalog>;", "", sql)
        sql = re.sub(r"USE SCHEMA <your_schema>;", f"USE {namespace};", sql)
        for stmt in [s.strip() for s in sql.split(";") if s.strip() and not all(
                ln.strip().startswith("--") or not ln.strip() for ln in s.splitlines())]:
            results.append((stmt, spark.sql(stmt)))
    return results


def load_run(spark, namespace: str, file: Path, label: str, **extra) -> None:
    print(f"\n===== {label}: {file.name} =====")
    run_notebook(spark, NOTEBOOKS / "01_bronze_load.py", {"NAMESPACE": namespace, "SNAPSHOT_PATH": str(file)})
    run_notebook(spark, NOTEBOOKS / "02_silver_merge.py", {"NAMESPACE": namespace, **extra})


def last_log(spark, namespace: str) -> dict:
    return spark.sql(f"SELECT * FROM {namespace}.silver_run_log ORDER BY run_at DESC LIMIT 1").collect()[0].asDict()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--workdir", required=True, help="scratch folder for the local warehouse (recreated each run)")
    ap.add_argument("--earlier", required=True, help="earlier clean JSON (three-run test)")
    ap.add_argument("--pinned", required=True, help="pinned clean JSON")
    args = ap.parse_args()

    workdir = Path(args.workdir).resolve()
    if workdir == REPO or REPO in workdir.parents:
        raise SystemExit("--workdir must be outside the repository")
    shutil.rmtree(workdir, ignore_errors=True)
    workdir.mkdir(parents=True)
    earlier, pinned = Path(args.earlier).resolve(), Path(args.pinned).resolve()

    spark = make_spark(workdir)
    spark.sparkContext.setLogLevel("ERROR")
    ns = "memphis_local"

    # expected counts come from comparing the files, not from constants
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        snapshot_stats.main(["runs", "--json", str(earlier), str(earlier), str(pinned)])
    expected = json.loads(buf.getvalue())

    # ---------------- three-run test ----------------
    for i, f in enumerate([earlier, earlier, pinned]):
        load_run(spark, ns, f, f"RUN {i + 1}")
        log, exp = last_log(spark, ns), expected[i]
        m = json.loads(log["merge_operation_metrics"])
        print(f"\n  run {i + 1} summary: expected (file diff) {exp['expected_inserted']} inserted / {exp['expected_updated']} updated / "
              f"{exp['expected_deactivated']} deactivated")
        print(f"                  silver ID-diff  {log['expected_inserted']} / {log['expected_updated']} / {log['expected_deactivated']}")
        print(f"                  merge metrics   inserted={m.get('numTargetRowsInserted')} updated={m.get('numTargetRowsUpdated')} "
              f"deleted={m.get('numTargetRowsDeleted')} (open-source Delta; raw: {json.dumps(m, sort_keys=True)})")
        check(f"run {i + 1} silver ID-diff matches the file comparison",
              (log["expected_inserted"], log["expected_updated"], log["expected_deactivated"]) ==
              (exp["expected_inserted"], exp["expected_updated"], exp["expected_deactivated"]))
        check(f"run {i + 1} MERGE metrics: inserted", str(m.get("numTargetRowsInserted")) == str(exp["expected_inserted"]),
              f"reported {m.get('numTargetRowsInserted')}, expected {exp['expected_inserted']}")
        check(f"run {i + 1} rows/active after", (log["fact_rows_after"], log["fact_active_after"]) ==
              (exp["fact_rows_after"], exp["fact_active_after"]))

    # ---------------- gold SQL vs the file ----------------
    print("\n===== GOLD (03_gold_queries.sql) =====")
    results = run_sql_notebook(spark, NOTEBOOKS / "03_gold_queries.sql", ns)
    checks_df = [df for stmt, df in results if "metric" in stmt and "UNION ALL" in stmt][-1]
    got = {(r["metric"], r["key"]): r["n"] for r in checks_df.collect()}
    want = {(m, k): n for m, k, n in snapshot_stats.count_checks(snapshot_stats.read_rows(pinned))}
    for (m, k), n in sorted(want.items()):
        check(f"count check {m} {k}".strip(), got.get((m, k)) == n, f"delta={got.get((m, k))} file={n}")
    for stmt, df in results:
        first = stmt.strip().splitlines()[0][:70]
        print(f"\n-- {first}")
        df.show(40, truncate=50)

    # ---------------- negative tests (separate namespace) ----------------
    print("\n===== NEGATIVE TESTS =====")
    ns2 = "memphis_neg"
    load_run(spark, ns2, pinned, "baseline load")
    base = spark.sql(f"SELECT count(*) c, sum(CASE WHEN is_active THEN 1 ELSE 0 END) a FROM {ns2}.fact_events").collect()[0]
    rows = json.loads(pinned.read_text(encoding="utf-8"))

    def attempt(label: str, new_rows: list, expect: str, **extra) -> None:
        f = workdir / f"{label}.json"
        f.write_text(json.dumps(new_rows), encoding="utf-8")
        try:
            load_run(spark, ns2, f, label, **extra)
            check(label, False, "no error was raised")
        except Exception as exc:  # noqa: BLE001
            check(label, expect in str(exc), f"raised {type(exc).__name__}: {str(exc)[:140]}")
        now = spark.sql(f"SELECT count(*) c, sum(CASE WHEN is_active THEN 1 ELSE 0 END) a FROM {ns2}.fact_events").collect()[0]
        check(f"{label}: fact_events unchanged", (now["c"], now["a"]) == (base["c"], base["a"]))

    attempt("duplicate_event_id", rows + [rows[0]], "duplicate event_id")
    bad = [dict(r) for r in rows]
    bad[0]["event_type"] = "Not A Type"
    attempt("rejected_row_fails_by_default", bad, "rejected")
    unknown_group = [dict(r) for r in rows]
    unknown_group[0]["group_id"] = 9999
    attempt("unknown_group_id", unknown_group, "not in the groups reference")
    attempt("half_size_guard", rows[: len(rows) // 3], "less than 50%")

    # rejected row with FAIL_ON_REJECTS = False: skipped and recorded
    f = workdir / "skip_rejects.json"
    f.write_text(json.dumps(bad), encoding="utf-8")
    load_run(spark, ns2, f, "rejected row skipped (FAIL_ON_REJECTS=False)", FAIL_ON_REJECTS=False)
    rej = spark.sql(f"SELECT count(*) c FROM {ns2}.silver_rejected_rows").collect()[0]["c"]
    check("rejected row recorded in silver_rejected_rows", rej == 1, f"{rej} row(s)")
    log = last_log(spark, ns2)
    check("rejected row counted in run log", log["rejected_rows"] == 1)

    print("\n=====", "ALL CHECKS PASSED" if not FAILURES else f"{len(FAILURES)} CHECK(S) FAILED: {FAILURES}", "=====")
    spark.stop()
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())
