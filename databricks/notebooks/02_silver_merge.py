# Databricks notebook source
# MAGIC %md
# MAGIC # 02 Silver: typed, validated star schema with MERGE INTO
# MAGIC
# MAGIC Builds the same star schema as Postgres (`sql/create_tables.sql`) from **one** bronze snapshot, mirroring `load.py`:
# MAGIC
# MAGIC * `fact_events`: `MERGE INTO ... ON event_id`. Matched rows are updated unconditionally (so a re-run reports 0 inserted, N updated, like Postgres),
# MAGIC   new rows are inserted, and active rows missing from the snapshot get `is_active = false` (never deleted).
# MAGIC * `dim_group` merges on `group_id`; `dim_event_type` / `dim_event_category` merge on name (insert only); `dim_date` merges on `date_key` (insert only).
# MAGIC * Validation follows `load.py`. A duplicate `event_id` or an unknown `group_id` fails the run. Rejected rows are written to `silver_rejected_rows`.
# MAGIC * The half-size guard aborts if the snapshot has fewer than 50% of the currently active events.
# MAGIC
# MAGIC Status: **unverified until run in Databricks.** See `databricks/README.md`.

# COMMAND ----------

# PARAMETERS: edit this cell only.
NAMESPACE = "<your_catalog>.<your_schema>"
BRONZE_TABLE = "bronze_events_clean"
SNAPSHOT_ID = ""             # empty = the most recently ingested snapshot in bronze; or paste a _snapshot_id
FAIL_ON_REJECTS = True       # True: any rejected row stops the run (stricter than load.py, which skips them)
MIN_SNAPSHOT_FRACTION = 0.5  # same as load.py

# Local test harness override (ignored in Databricks, where _OVERRIDES is not defined).
for _k, _v in globals().get("_OVERRIDES", {}).items():
    globals()[_k] = _v

# COMMAND ----------

import json
from datetime import datetime, timezone

from pyspark.sql import functions as F
from pyspark.sql.types import (
    LongType, StringType, StructField, StructType, TimestampType,
)

if "<your_" in NAMESPACE:
    raise ValueError("Edit the PARAMETERS cell first: NAMESPACE still holds a placeholder.")


def T(name: str) -> str:
    return f"{NAMESPACE}.{name}"


# Same constants as load.py. Dimension ids are pinned in the order of the Postgres seed.
EVENT_TYPES = ["In-Person", "Virtual", "Hybrid"]
EVENT_CATEGORIES = ["Networking", "Tech Talk", "Workshop", "Entrepreneur", "Conference", "Hackathon", "AI"]
CATCH_ALL_GROUP_ID = 29
CATCH_ALL_GROUP_NAME = "Random Group"
DATE_SEED_START = "2025-09-01"   # sql/create_tables.sql seeds dim_date from here ...
DATE_SEED_END = "2035-12-31"     # ... to here (3,774 rows)

# Copy of data/reference/groups.json (id, name, description). Keep in sync with that file.
GROUPS = [
    {
        "id": 1,
        "name": "Memphis Design and Code",
        "description": "Your hub for UI/UX design, software development, and tech innovation in the heart of Memphis. Join a thriving community of creators and builders."
    },
    {
        "id": 2,
        "name": "Code Connector",
        "description": "Code Connector is a community-driven meetup group for people transitioning into the tech industry. Through regular workshops, coding sessions, and career-focused events, it helps members build technical skills, connect with industry peers, and discover opportunities in software development and technology. Based around the Memphis, TN area."
    },
    {
        "id": 3,
        "name": "Doers and Thinkers",
        "description": "Thinkers & Doers is a Memphis-focused initiative that connects students and emerging professionals with small businesses and nonprofits through real-world data and AI projects. Led by founder DeNisha Malone and supported by an advisory board of data and analytics professionals, it offers mentorship and hands-on experience that help newcomers build practical skills while helping local organizations make better decisions with data."
    },
    {
        "id": 6,
        "name": "901AI",
        "description": "901AI is a FedEx Technology Institute initiative that brings together AI enthusiasts, professionals, and learners in the Memphis area."
    },
    {
        "id": 9,
        "name": "DevMemphis",
        "description": "DevMemphis is a community of developers, designers, and tech enthusiasts in the Memphis area."
    },
    {
        "id": 19,
        "name": "Memphis DotNet and Azure User Group",
        "description": "The Memphis DotNet and Azure User Group is a community of developers and IT professionals interested in Microsoft technologies, including .NET and Azure. "
    },
    {
        "id": 20,
        "name": "Epicenter Memphis",
        "description": "Epicenter Memphis is a collaborative workspace and community hub for entrepreneurs, startups, and small businesses in the Memphis area. It provides resources, mentorship, and networking opportunities to help local innovators grow and succeed."
    },
    {
        "id": 21,
        "name": "Memphis World Trade Club",
        "description": "The Memphis World Trade Club is a community of business professionals and entrepreneurs dedicated to promoting international trade and economic development in the Memphis area."
    },
    {
        "id": 22,
        "name": "MemSEC",
        "description": "MemSEC is a Memphis-based cybersecurity community that brings together professionals, enthusiasts, and learners to share knowledge, best practices, and the latest trends in cybersecurity."
    },
    {
        "id": 23,
        "name": "Society of Entrepreneurs Memphis",
        "description": "The Society of Entrepreneurs Memphis is a community of business professionals and entrepreneurs dedicated to promoting entrepreneurship and economic development in the Memphis area."
    },
    {
        "id": 24,
        "name": "ProTech Services Group",
        "description": "ProTech Services Group is a Memphis-based IT services and consulting company that provides technology solutions to businesses and organizations in the area."
    },
    {
        "id": 25,
        "name": "Greater Memphis IT Council",
        "description": "The Greater Memphis IT Council is a community of IT professionals and businesses dedicated to promoting technology advancement and economic growth in the Memphis area."
    },
    {
        "id": 26,
        "name": "Memphis Game Developers",
        "description": "The Memphis Game Developers is a community of game developers and enthusiasts in the Memphis area who come together to share knowledge, network, and collaborate on game development projects."
    },
    {
        "id": 27,
        "name": "CodeCrew",
        "description": "The CodeCrew is a community of developers and programming enthusiasts in the Memphis area who come together to share knowledge, network, and collaborate on software development projects."
    },
    {
        "id": 28,
        "name": "Tech on Tap with Lia",
        "description": "The Tech on Tap with Lia is a community of tech enthusiasts and professionals in the Memphis area who come together to share knowledge, network, and collaborate on software development projects."
    },
    {
        "id": 29,
        "name": "Random Group",
        "description": "The Random Group"
    },
    {
        "id": 30,
        "name": "MAGIC",
        "description": "MAGIC"
    },
    {
        "id": 31,
        "name": "Innovate Memphis",
        "description": "Innovate Memphis"
    },
    {
        "id": 32,
        "name": "PMI Memphis",
        "description": "PMI Memphis"
    },
    {
        "id": 33,
        "name": "Memphis Python User Group",
        "description": "Memphis Python User Group"
    },
    {
        "id": 34,
        "name": "Memphis AI & AR Meetup Group",
        "description": "Memphis AI & AR Meetup Group"
    },
    {
        "id": 37,
        "name": "The Crews Center of Entrepreneurship",
        "description": "The Crews Center of Entrepreneurship"
    },
    {
        "id": 35,
        "name": "Memphis AI Meetup Group",
        "description": "Memphis AI Meetup Group"
    },
    {
        "id": 36,
        "name": "StartCo",
        "description": "StartCo"
    },
    {
        "id": 4,
        "name": "Memphis Data Professionals",
        "description": "Memphis Data Professionals is a community of data enthusiasts, professionals, and learners who come together to share knowledge, network, and explore the world of data science, analytics, and engineering. Through meetups, workshops, and collaborative projects, members enhance their skills and stay updated on the latest trends in the data industry."
    },
    {
        "id": 8,
        "name": "BDPA Memphis",
        "description": "BDPA Memphis is a chapter of the Black Data Processing Associates (BDPA) organization, dedicated to promoting the growth and development of African Americans in the IT industry. Through networking events, workshops, and mentorship programs, BDPA Memphis aims to empower its members and foster a diverse and inclusive tech community."
    },
    {
        "id": 17,
        "name": "Tech901",
        "description": "Working with Memphis’ leading businesses, Tech901 is able to create quality IT training tailored to fit local hiring needs. Tech901’s unique structure pre-tests applicants for aptitude and alleviates common impediments to success (training cost, program length, and location). Today, highly qualified Tech901 grads are working in any number of organizations right here in the Memphis area."
    },
    {
        "id": 5,
        "name": "Memphis Technology Foundation",
        "description": "The Memphis Technology Foundation is dedicated to fostering innovation and growth in the tech community of Memphis. Through various initiatives, they aim to support local startups, provide resources for tech education, and promote collaboration among tech professionals."
    },
    {
        "id": 7,
        "name": "Germantown Career Support & Networking",
        "description": "The Germantown Career Support & Networking group is a community-focused organization dedicated to helping professionals in the Memphis area advance their careers. Through regular networking events, workshops, and mentorship opportunities, the group aims to foster connections, share knowledge, and support career growth among its members."
    },
    {
        "id": 18,
        "name": "Midsouth Makers",
        "description": "Midsouth Makers is a community of creators and innovators in the Memphis area. They focus on hands-on learning, collaboration, and sharing knowledge in various fields, including technology, art, and design."
    }
]

# COMMAND ----------

# MAGIC %md
# MAGIC ## 1. Create tables (idempotent)

# COMMAND ----------

spark.sql(f"CREATE SCHEMA IF NOT EXISTS {NAMESPACE}")

spark.sql(f"""
CREATE TABLE IF NOT EXISTS {T('dim_event_type')} (
    event_type_id    SMALLINT NOT NULL,
    event_type_name  STRING   NOT NULL
) USING DELTA
""")
spark.sql(f"""
CREATE TABLE IF NOT EXISTS {T('dim_event_category')} (
    event_category_id    SMALLINT NOT NULL,
    event_category_name  STRING   NOT NULL
) USING DELTA
""")
spark.sql(f"""
CREATE TABLE IF NOT EXISTS {T('dim_group')} (
    group_id           INT     NOT NULL,
    group_name         STRING  NOT NULL,
    group_description  STRING,
    is_catch_all       BOOLEAN NOT NULL
) USING DELTA
""")
spark.sql(f"""
CREATE TABLE IF NOT EXISTS {T('dim_date')} (
    date_key     INT      NOT NULL,
    full_date    DATE     NOT NULL,
    year         SMALLINT NOT NULL,
    quarter      SMALLINT NOT NULL,
    month        SMALLINT NOT NULL,
    month_name   STRING   NOT NULL,
    month_start  DATE     NOT NULL,
    day_of_week  SMALLINT NOT NULL,
    day_name     STRING   NOT NULL,
    is_weekend   BOOLEAN  NOT NULL
) USING DELTA
""")
# event_time is STRING 'HH:MM' (local America/Chicago wall clock; NULL if unknown): no reliance on a TIME type.
spark.sql(f"""
CREATE TABLE IF NOT EXISTS {T('fact_events')} (
    event_id           STRING    NOT NULL,
    date_key           INT       NOT NULL,
    event_date         DATE      NOT NULL,
    event_time         STRING,
    event_type_id      SMALLINT  NOT NULL,
    event_category_id  SMALLINT  NOT NULL,
    group_id           INT       NOT NULL,
    name               STRING    NOT NULL,
    description        STRING,
    short_intro        STRING,
    created_at         TIMESTAMP NOT NULL,
    updated_at         TIMESTAMP NOT NULL,
    is_active          BOOLEAN   NOT NULL,
    loaded_at          TIMESTAMP NOT NULL
) USING DELTA
""")
# CHECK constraints cannot be declared inside CREATE TABLE on Databricks ("Only PRIMARY KEY and FOREIGN KEY
# constraints are currently supported" there), so they are added with ALTER TABLE. Re-running is safe: a constraint
# that already exists is skipped.
for _name, _expr in [
    ("event_id_not_empty", "event_id <> ''"),
    ("name_not_empty", "name <> ''"),
    ("date_key_matches", "date_key = year(event_date) * 10000 + month(event_date) * 100 + day(event_date)"),
]:
    try:
        spark.sql(f"ALTER TABLE {T('fact_events')} ADD CONSTRAINT {_name} CHECK ({_expr})")
    except Exception as _exc:  # noqa: BLE001
        if "already exist" not in str(_exc).lower():
            raise
spark.sql(f"""
CREATE TABLE IF NOT EXISTS {T('silver_run_log')} (
    run_at                  TIMESTAMP,
    snapshot_id             STRING,
    source_rows             BIGINT,
    rejected_rows           BIGINT,
    expected_inserted       BIGINT,
    expected_updated        BIGINT,
    expected_deactivated    BIGINT,
    merge_operation_metrics STRING,
    fact_rows_after         BIGINT,
    fact_active_after       BIGINT
) USING DELTA
""")
print("tables ready in", NAMESPACE)

# COMMAND ----------

# MAGIC %md
# MAGIC ## 2. Pick the snapshot and validate (like `load.py`)

# COMMAND ----------

bronze_all = spark.table(T(BRONZE_TABLE))

if SNAPSHOT_ID:
    sid = SNAPSHOT_ID
else:
    latest = (
        bronze_all.groupBy("_snapshot_id").agg(F.max("_ingested_at").alias("t"))
        .orderBy(F.col("t").desc()).limit(1).collect()
    )
    if not latest:
        raise ValueError(f"{T(BRONZE_TABLE)} is empty. Run notebook 01 first.")
    sid = latest[0]["_snapshot_id"]

b = bronze_all.where(F.col("_snapshot_id") == sid)
n_source = b.count()
if n_source == 0:
    raise ValueError(f"snapshot id {sid!r} not found in {T(BRONZE_TABLE)}")
print("silver reads snapshot:", sid, f"({n_source} bronze rows)")


def clean(col: str):
    """load.py clean_value: strip; blank becomes NULL."""
    c = F.trim(F.col(col))
    return F.when(F.length(c) == 0, F.lit(None).cast("string")).otherwise(c)


c = (
    b.select(
        clean("event_id").alias("event_id"),
        clean("date").alias("date_s"),
        clean("time").alias("time_s"),
        clean("name").alias("name"),
        clean("event_type").alias("event_type"),
        clean("event_category").alias("event_category"),
        clean("group_id").alias("group_s"),
        clean("description").alias("description"),
        clean("short_intro").alias("short_intro"),
        clean("created_at").alias("created_s"),
        clean("updated_at").alias("updated_s"),
    )
    # strict typed parses; try_cast gives NULL (not an error) so bad rows can be rejected with a reason
    .withColumn("event_date", F.expr("CASE WHEN date_s RLIKE '^[0-9]{4}-[0-9]{2}-[0-9]{2}$' THEN try_cast(date_s AS DATE) END"))
    .withColumn("created_at", F.expr("try_cast(created_s AS TIMESTAMP)"))
    .withColumn("updated_at", F.expr("try_cast(updated_s AS TIMESTAMP)"))
    .withColumn("group_num", F.expr("try_cast(group_s AS DOUBLE)"))
    .withColumn("t_hour", F.expr("CASE WHEN time_s RLIKE '^[0-9]{1,2}:[0-9]{2}$' THEN CAST(split(time_s, ':')[0] AS INT) END"))
    .withColumn("t_min", F.expr("CASE WHEN time_s RLIKE '^[0-9]{1,2}:[0-9]{2}$' THEN CAST(split(time_s, ':')[1] AS INT) END"))
)

time_ok = (F.col("t_hour") <= 23) & (F.col("t_min") <= 59)
c = c.withColumn(
    "event_time",
    F.when(time_ok, F.format_string("%02d:%02d", F.col("t_hour"), F.col("t_min"))).otherwise(F.lit(None).cast("string")),
)
# group_id: blank/null -> catch-all (29); otherwise must be a finite whole number
group_bad = (
    F.col("group_s").isNotNull()
    & (F.col("group_num").isNull() | (F.col("group_num") != F.floor(F.col("group_num"))))
)
c = c.withColumn(
    "group_id",
    F.when(F.col("group_s").isNull(), F.lit(CATCH_ALL_GROUP_ID)).otherwise(F.col("group_num").cast("int")),
)

reasons = [
    F.when(F.col("event_id").isNull(), F.lit("missing event_id")),
    F.when(F.col("date_s").isNull(), F.lit("missing date")),
    F.when(F.col("date_s").isNotNull() & F.col("event_date").isNull(), F.lit("date not a valid YYYY-MM-DD")),
    F.when(F.col("name").isNull(), F.lit("missing name")),
    F.when(F.col("event_type").isNull(), F.lit("missing event_type")),
    F.when(F.col("event_type").isNotNull() & ~F.col("event_type").isin(EVENT_TYPES), F.lit("event_type not allowed")),
    F.when(F.col("event_category").isNull(), F.lit("missing event_category")),
    F.when(F.col("event_category").isNotNull() & ~F.col("event_category").isin(EVENT_CATEGORIES), F.lit("event_category not allowed")),
    F.when(F.col("created_s").isNull(), F.lit("missing created_at")),
    F.when(F.col("created_s").isNotNull() & F.col("created_at").isNull(), F.lit("created_at not a valid timestamp")),
    F.when(F.col("updated_s").isNull(), F.lit("missing updated_at")),
    F.when(F.col("updated_s").isNotNull() & F.col("updated_at").isNull(), F.lit("updated_at not a valid timestamp")),
    F.when(group_bad, F.lit("group_id not a whole number")),
]
c = c.withColumn("_reject_reason", F.concat_ws("; ", *reasons))

is_rejected = F.col("_reject_reason") != ""
rejected = c.where(is_rejected)
valid = c.where(~is_rejected)

n_rejected = rejected.count()
n_valid = valid.count()
n_unparseable_time = c.where(F.col("time_s").isNotNull() & F.col("event_time").isNull()).count()
print(f"rows: {n_source} | valid: {n_valid} | rejected: {n_rejected} | non-blank time stored as NULL: {n_unparseable_time}")

# Duplicate event_id in the source: MERGE would error on multiple source matches, so stop here, like load.py.
dupes = c.where(F.col("event_id").isNotNull()).groupBy("event_id").count().where("count > 1")
n_dupes = dupes.count()
if n_dupes:
    sample = [r["event_id"] for r in dupes.limit(5).collect()]
    raise ValueError(f"duplicate event_id(s) in snapshot {sid}: {n_dupes} id(s), e.g. {sample}")

# Rejected rows are recorded (replace this snapshot's rows only), then optionally fail the run.
rej_out = rejected.select(
    F.lit(sid).alias("_snapshot_id"),
    F.current_timestamp().alias("rejected_at"),
    "_reject_reason", "event_id", "name", "date_s", "time_s", "event_type", "event_category", "group_s",
)
if spark.catalog.tableExists(T("silver_rejected_rows")):
    rej_out.write.format("delta").mode("overwrite").option("replaceWhere", f"_snapshot_id = '{sid}'") \
        .saveAsTable(T("silver_rejected_rows"))
else:
    rej_out.write.format("delta").mode("append").saveAsTable(T("silver_rejected_rows"))

if n_rejected:
    display(rej_out.limit(50))
    if FAIL_ON_REJECTS:
        raise ValueError(
            f"{n_rejected} row(s) rejected in snapshot {sid} (see {T('silver_rejected_rows')}). "
            "Fix the source, or set FAIL_ON_REJECTS = False to skip them."
        )

# Unknown group ids fail the run, like load.py check_groups_exist.
known_group_ids = [g["id"] for g in GROUPS]
unknown_groups = sorted(r["group_id"] for r in valid.where(~F.col("group_id").isin(known_group_ids)).select("group_id").distinct().collect())
if unknown_groups:
    raise ValueError(f"event group_id(s) not in the groups reference list: {unknown_groups}")

# COMMAND ----------

# MAGIC %md
# MAGIC ## 3. Build the typed source and the half-size guard

# COMMAND ----------

type_ids = {name: i + 1 for i, name in enumerate(EVENT_TYPES)}
cat_ids = {name: i + 1 for i, name in enumerate(EVENT_CATEGORIES)}


def lookup(mapping: dict, col: str):
    pairs = [F.lit(x) for kv in mapping.items() for x in kv]
    return F.create_map(*pairs)[F.col(col)]


src_fact = valid.select(
    "event_id",
    (F.year("event_date") * 10000 + F.month("event_date") * 100 + F.dayofmonth("event_date")).cast("int").alias("date_key"),
    "event_date",
    "event_time",
    lookup(type_ids, "event_type").cast("smallint").alias("event_type_id"),
    lookup(cat_ids, "event_category").cast("smallint").alias("event_category_id"),
    "group_id",
    "name", "description", "short_intro", "created_at", "updated_at",
)
src_fact.createOrReplaceTempView("src_fact")

# Every non-null event_id in the file counts as present (rejected ids too), as in load.py.
n_present_ids = c.where(F.col("event_id").isNotNull()).select("event_id").distinct().count()
fact_before = spark.table(T("fact_events"))
active_before = fact_before.where("is_active").count()
rows_before = fact_before.count()
if active_before and n_present_ids < active_before * MIN_SNAPSHOT_FRACTION:
    raise RuntimeError(
        f"Snapshot has {n_present_ids} event(s) but {active_before} are active in silver "
        f"(less than {MIN_SNAPSHOT_FRACTION:.0%}); aborting so a partial extract cannot deactivate them"
    )

# What the MERGE should do, worked out independently from the IDs (compare with the MERGE's own metrics below).
exp_inserted = src_fact.join(fact_before.select("event_id"), "event_id", "left_anti").count()
exp_updated = src_fact.join(fact_before.select("event_id"), "event_id", "left_semi").count()
exp_deactivated = fact_before.where("is_active").select("event_id").join(
    c.where(F.col("event_id").isNotNull()).select("event_id"), "event_id", "left_anti"
).count()
print(f"expected from the ID diff -> inserted: {exp_inserted}, updated: {exp_updated}, deactivated: {exp_deactivated}")

# COMMAND ----------

# MAGIC %md
# MAGIC ## 4. Dimensions (MERGE)

# COMMAND ----------

assert len({g["id"] for g in GROUPS}) == len(GROUPS), "duplicate group id in GROUPS"
assert len({g["name"] for g in GROUPS}) == len(GROUPS), "duplicate group name in GROUPS"
assert any(g["id"] == CATCH_ALL_GROUP_ID and g["name"] == CATCH_ALL_GROUP_NAME for g in GROUPS), "catch-all group missing"

spark.createDataFrame([(i, n) for n, i in type_ids.items()], "event_type_id SMALLINT, event_type_name STRING") \
    .createOrReplaceTempView("src_type")
spark.sql(f"""
    MERGE INTO {T('dim_event_type')} t USING src_type s ON t.event_type_name = s.event_type_name
    WHEN NOT MATCHED THEN INSERT (event_type_id, event_type_name) VALUES (s.event_type_id, s.event_type_name)
""")

spark.createDataFrame([(i, n) for n, i in cat_ids.items()], "event_category_id SMALLINT, event_category_name STRING") \
    .createOrReplaceTempView("src_category")
spark.sql(f"""
    MERGE INTO {T('dim_event_category')} t USING src_category s ON t.event_category_name = s.event_category_name
    WHEN NOT MATCHED THEN INSERT (event_category_id, event_category_name) VALUES (s.event_category_id, s.event_category_name)
""")

spark.createDataFrame(
    [(g["id"], g["name"], g.get("description"), g["id"] == CATCH_ALL_GROUP_ID) for g in GROUPS],
    "group_id INT, group_name STRING, group_description STRING, is_catch_all BOOLEAN",
).createOrReplaceTempView("src_group")
spark.sql(f"""
    MERGE INTO {T('dim_group')} t USING src_group s ON t.group_id = s.group_id
    WHEN MATCHED THEN UPDATE SET t.group_name = s.group_name, t.group_description = s.group_description,
                                 t.is_catch_all = s.is_catch_all
    WHEN NOT MATCHED THEN INSERT (group_id, group_name, group_description, is_catch_all)
                          VALUES (s.group_id, s.group_name, s.group_description, s.is_catch_all)
""")

# dim_date: the seeded range, extended if an event falls outside it (insert-only, like load.py).
bounds = src_fact.agg(F.min("event_date").alias("lo"), F.max("event_date").alias("hi")).collect()[0]
d_from = min(DATE_SEED_START, str(bounds["lo"])) if bounds["lo"] else DATE_SEED_START
d_to = max(DATE_SEED_END, str(bounds["hi"])) if bounds["hi"] else DATE_SEED_END
days = spark.sql(f"SELECT explode(sequence(to_date('{d_from}'), to_date('{d_to}'), interval 1 day)) AS full_date")
dow = ((F.dayofweek("full_date") + 5) % 7) + 1     # ISO: 1 = Monday ... 7 = Sunday
days.select(
    (F.year("full_date") * 10000 + F.month("full_date") * 100 + F.dayofmonth("full_date")).cast("int").alias("date_key"),
    "full_date",
    F.year("full_date").cast("smallint").alias("year"),
    F.quarter("full_date").cast("smallint").alias("quarter"),
    F.month("full_date").cast("smallint").alias("month"),
    F.date_format("full_date", "MMMM").alias("month_name"),
    F.trunc("full_date", "MM").alias("month_start"),
    dow.cast("smallint").alias("day_of_week"),
    F.date_format("full_date", "EEEE").alias("day_name"),
    (dow >= 6).alias("is_weekend"),
).createOrReplaceTempView("src_date")
spark.sql(f"""
    MERGE INTO {T('dim_date')} t USING src_date s ON t.date_key = s.date_key
    WHEN NOT MATCHED THEN INSERT *
""")
print("dimensions merged; dim_date range", d_from, "to", d_to)

# COMMAND ----------

# MAGIC %md
# MAGIC ## 5. fact_events: MERGE INTO keyed on event_id

# COMMAND ----------

spark.sql(f"""
    MERGE INTO {T('fact_events')} t USING src_fact s ON t.event_id = s.event_id
    WHEN MATCHED THEN UPDATE SET
        t.date_key = s.date_key, t.event_date = s.event_date, t.event_time = s.event_time,
        t.event_type_id = s.event_type_id, t.event_category_id = s.event_category_id, t.group_id = s.group_id,
        t.name = s.name, t.description = s.description, t.short_intro = s.short_intro,
        t.created_at = s.created_at, t.updated_at = s.updated_at,
        t.is_active = true, t.loaded_at = current_timestamp()
    WHEN NOT MATCHED THEN INSERT (event_id, date_key, event_date, event_time, event_type_id, event_category_id,
                                  group_id, name, description, short_intro, created_at, updated_at, is_active, loaded_at)
        VALUES (s.event_id, s.date_key, s.event_date, s.event_time, s.event_type_id, s.event_category_id,
                s.group_id, s.name, s.description, s.short_intro, s.created_at, s.updated_at, true, current_timestamp())
    WHEN NOT MATCHED BY SOURCE AND t.is_active = true THEN UPDATE SET t.is_active = false
""")

# COMMAND ----------

# MAGIC %md
# MAGIC ## 6. Report: what the MERGE says it did (copy these numbers)

# COMMAND ----------

hist = spark.sql(f"DESCRIBE HISTORY {T('fact_events')} LIMIT 1").collect()[0]
metrics = dict(hist["operationMetrics"] or {})
print("DESCRIBE HISTORY operation:", hist["operation"], "| version:", hist["version"])
print("operationMetrics (raw):")
for k in sorted(metrics):
    print(f"  {k:45s} {metrics[k]}")

print()
print("MERGE-reported  inserted:", metrics.get("numTargetRowsInserted"),
      "| updated:", metrics.get("numTargetRowsUpdated"),
      "| deleted:", metrics.get("numTargetRowsDeleted"))
print("ID-diff expected inserted:", exp_inserted, "| updated:", exp_updated, "| deactivated:", exp_deactivated)
print("(The docs do not say whether numTargetRowsUpdated also counts the NOT MATCHED BY SOURCE rows; compare the two lines above.)")

fact_after = spark.table(T("fact_events"))
rows_after = fact_after.count()
active_after = fact_after.where("is_active").count()
print(f"fact_events rows: {rows_before} -> {rows_after} | active: {active_before} -> {active_after}")

# COMMAND ----------

# MAGIC %md
# MAGIC ## 7. Integrity checks (fail loudly) and run log

# COMMAND ----------

f = spark.table(T("fact_events"))
problems = []
if f.groupBy("event_id").count().where("count > 1").count():
    problems.append("duplicate event_id in fact_events")
for dim, key, fk in [
    ("dim_date", "date_key", "date_key"),
    ("dim_event_type", "event_type_id", "event_type_id"),
    ("dim_event_category", "event_category_id", "event_category_id"),
    ("dim_group", "group_id", "group_id"),
]:
    orphans = f.join(spark.table(T(dim)).select(F.col(key).alias("_k")), f[fk] == F.col("_k"), "left_anti").count()
    if orphans:
        problems.append(f"{orphans} fact row(s) with no matching {dim}.{key}")
if rows_after != rows_before + exp_inserted:
    problems.append(f"row count {rows_after} != before {rows_before} + expected inserted {exp_inserted}")
for dim, key in [("dim_event_type", "event_type_name"), ("dim_event_category", "event_category_name"),
                 ("dim_group", "group_name"), ("dim_date", "date_key")]:
    d = spark.table(T(dim))
    if d.count() != d.select(key).distinct().count():
        problems.append(f"{dim}.{key} is not unique")
if problems:
    raise RuntimeError("integrity check failed: " + "; ".join(problems))
print("integrity checks passed: unique keys, no orphan foreign keys, row count as expected")

log_schema = StructType([
    StructField("run_at", TimestampType()), StructField("snapshot_id", StringType()),
    StructField("source_rows", LongType()), StructField("rejected_rows", LongType()),
    StructField("expected_inserted", LongType()), StructField("expected_updated", LongType()),
    StructField("expected_deactivated", LongType()), StructField("merge_operation_metrics", StringType()),
    StructField("fact_rows_after", LongType()), StructField("fact_active_after", LongType()),
])
spark.createDataFrame(
    [(datetime.now(timezone.utc).replace(tzinfo=None), sid, n_source, n_rejected, exp_inserted, exp_updated,
      exp_deactivated, json.dumps(metrics, sort_keys=True), rows_after, active_after)],
    log_schema,
).write.format("delta").mode("append").saveAsTable(T("silver_run_log"))

display(spark.sql(f"SELECT * FROM {T('silver_run_log')} ORDER BY run_at"))
