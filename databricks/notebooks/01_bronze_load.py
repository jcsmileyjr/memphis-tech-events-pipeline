# Databricks notebook source
# MAGIC %md
# MAGIC # 01 Bronze load: Memphis Tech Events
# MAGIC
# MAGIC Loads one weekly clean snapshot (`events_clean_YYYY-MM-DD.json`) **as-is** into a Delta table.
# MAGIC
# MAGIC * Every source field is kept as a STRING. No cleaning, no typing, no validation (that is silver's job).
# MAGIC * Adds `_ingested_at`, `_source_file` and `_snapshot_id` (file stem + first 12 hex characters of the file's sha256).
# MAGIC * Re-loading the **same** snapshot id replaces only that snapshot's rows, so bronze never holds two copies of one snapshot.
# MAGIC   A different snapshot id is appended.
# MAGIC
# MAGIC Status: **unverified until run in Databricks.** See `databricks/README.md`.

# COMMAND ----------

# PARAMETERS: edit this cell only. Nothing below hard-codes a catalog, schema or path.
NAMESPACE = "<your_catalog>.<your_schema>"          # e.g. the catalog and schema shown in Catalog Explorer
SNAPSHOT_PATH = "/Volumes/<your_catalog>/<your_schema>/<your_volume>/events_clean_2026-11-07.json"
BRONZE_TABLE = "bronze_events_clean"
SNAPSHOT_SHA256 = ""   # optional: paste the sha256 if reading the file bytes from the volume path fails

# Local test harness override (ignored in Databricks, where _OVERRIDES is not defined).
for _k, _v in globals().get("_OVERRIDES", {}).items():
    globals()[_k] = _v

# COMMAND ----------

import hashlib
import os
import re

from pyspark.sql import functions as F
from pyspark.sql.types import StringType, StructField, StructType

if "<your_" in NAMESPACE or "<your_" in SNAPSHOT_PATH:
    raise ValueError("Edit the PARAMETERS cell first: NAMESPACE and SNAPSHOT_PATH still hold placeholders.")


def T(name: str) -> str:
    return f"{NAMESPACE}.{name}"


SOURCE_FIELDS = [
    "event_id", "created_at", "updated_at", "name", "date", "time",
    "event_type", "event_category", "group_id", "description", "short_intro",
]
# All STRING on purpose: bronze keeps what the file says, silver decides types.
BRONZE_SCHEMA = StructType([StructField(c, StringType(), True) for c in SOURCE_FIELDS])

# COMMAND ----------

# Snapshot id = file stem + first 12 hex of sha256, so the same name with different content is a different snapshot.
file_name = os.path.basename(SNAPSHOT_PATH)
if SNAPSHOT_SHA256:
    sha256 = SNAPSHOT_SHA256.strip().lower()
else:
    h = hashlib.sha256()
    with open(SNAPSHOT_PATH, "rb") as f:   # assumes the volume path is readable as a file (unverified on Free Edition)
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    sha256 = h.hexdigest()
if not re.fullmatch(r"[0-9a-f]{64}", sha256):
    raise ValueError("SNAPSHOT_SHA256 must be 64 hex characters")

stem = os.path.splitext(file_name)[0]
snapshot_id = f"{stem}__{sha256[:12]}"
print("source file :", file_name)
print("sha256      :", sha256)
print("snapshot id :", snapshot_id)

# COMMAND ----------

raw = (
    spark.read
    .option("multiLine", True)          # the file is one JSON array spread over many lines
    .option("mode", "FAILFAST")         # a malformed file must stop the load, not produce null rows
    .schema(BRONZE_SCHEMA)
    .json(SNAPSHOT_PATH)
)

bronze = (
    raw
    .withColumn("_ingested_at", F.current_timestamp())
    .withColumn("_source_file", F.lit(file_name))
    .withColumn("_snapshot_id", F.lit(snapshot_id))
)

n_rows = bronze.count()
if n_rows == 0:
    raise ValueError(f"{file_name} contains no rows")
print("rows read   :", n_rows)

# COMMAND ----------

spark.sql(f"CREATE SCHEMA IF NOT EXISTS {NAMESPACE}")

if spark.catalog.tableExists(T(BRONZE_TABLE)):
    # Same snapshot id -> replace that snapshot's rows; new snapshot id -> rows are added.
    (
        bronze.write.format("delta").mode("overwrite")
        .option("replaceWhere", f"_snapshot_id = '{snapshot_id}'")
        .saveAsTable(T(BRONZE_TABLE))
    )
else:
    bronze.write.format("delta").mode("append").saveAsTable(T(BRONZE_TABLE))

print(f"wrote {n_rows} rows for snapshot {snapshot_id} into {T(BRONZE_TABLE)}")

# COMMAND ----------

# Result to copy into the case study: one row per snapshot held in bronze.
summary = spark.sql(f"""
    SELECT _snapshot_id, _source_file, count(*) AS rows, max(_ingested_at) AS ingested_at
    FROM {T(BRONZE_TABLE)}
    GROUP BY _snapshot_id, _source_file
    ORDER BY max(_ingested_at)
""")
display(summary)
