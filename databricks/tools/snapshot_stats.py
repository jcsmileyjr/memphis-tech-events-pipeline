"""
snapshot_stats.py -- facts about clean snapshot files, computed from the files themselves.

Standard library only. Run locally from the repository root; it never touches a database or the network.

    python databricks/tools/snapshot_stats.py stats FILE
        sha256, row count, and the count checks in the same (metric, key, n) shape as
        databricks/notebooks/03_gold_queries.sql and databricks/reconcile/postgres_counts.sql.

    python databricks/tools/snapshot_stats.py runs FILE1 FILE2 FILE3 ...
        Simulates loading the files in order with the silver MERGE rules (unconditional update of matched rows,
        insert of new ids, active rows missing from the file flagged inactive) and prints the EXPECTED
        inserted / updated / deactivated counts for each run. Nothing is hard-coded: the numbers come from
        comparing event_ids between the files.

Add --json to print machine-readable output.
"""

import argparse
import hashlib
import json
import sys
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

CATCH_ALL_GROUP_ID = 29
EVENT_TYPES = ["In-Person", "Virtual", "Hybrid"]
EVENT_CATEGORIES = ["Networking", "Tech Talk", "Workshop", "Entrepreneur", "Conference", "Hackathon", "AI"]
DATE_SEED = (date(2025, 9, 1), date(2035, 12, 31))
GROUPS_FILE = Path(__file__).resolve().parents[2] / "data" / "reference" / "groups.json"


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_rows(path: Path) -> list[dict]:
    rows = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(rows, list) or not rows:
        raise SystemExit(f"{path} is empty or not a JSON array")
    ids = [r.get("event_id") for r in rows]
    dupes = {i for i in ids if ids.count(i) > 1}
    if dupes:
        raise SystemExit(f"{path}: duplicate event_id(s): {sorted(dupes)[:5]}")
    return rows


def group_of(row: dict) -> int:
    v = row.get("group_id")
    return CATCH_ALL_GROUP_ID if v in (None, "") else int(float(v))


def count_checks(rows: list[dict]) -> list[tuple[str, str, object]]:
    """The metric/key/n rows for a snapshot where every event is active."""
    out: list[tuple[str, str, object]] = [
        ("events_total_all", "", len(rows)),
        ("events_active", "", len(rows)),
        ("events_inactive", "", 0),
    ]
    for k, v in sorted(Counter(r["event_type"] for r in rows).items()):
        out.append(("active_per_type", k, v))
    for k, v in sorted(Counter(r["event_category"] for r in rows).items()):
        out.append(("active_per_category", k, v))
    catch = sum(1 for r in rows if group_of(r) == CATCH_ALL_GROUP_ID)
    out += [("active_real_group", "", len(rows) - catch), ("active_catch_all", "", catch)]

    dates = sorted(r["date"] for r in rows)
    lo = min(date.fromisoformat(dates[0]), DATE_SEED[0])
    hi = max(date.fromisoformat(dates[-1]), DATE_SEED[1])
    n_groups = len(json.loads(GROUPS_FILE.read_text(encoding="utf-8"))) if GROUPS_FILE.exists() else None
    out += [
        ("dim_event_type_rows", "", len(EVENT_TYPES)),
        ("dim_event_category_rows", "", len(EVENT_CATEGORIES)),
        ("dim_group_rows", "", n_groups),
        ("dim_date_rows", "", (hi - lo).days + 1),
        ("min_event_date", dates[0], None),
        ("max_event_date", dates[-1], None),
    ]
    return sorted(out, key=lambda t: (t[0], t[1]))


def warnings_for(rows: list[dict]) -> list[str]:
    msgs = []
    bad_type = Counter(r.get("event_type") for r in rows if r.get("event_type") not in EVENT_TYPES)
    bad_cat = Counter(r.get("event_category") for r in rows if r.get("event_category") not in EVENT_CATEGORIES)
    if bad_type:
        msgs.append(f"event_type outside the allowed set (silver would reject): {dict(bad_type)}")
    if bad_cat:
        msgs.append(f"event_category outside the allowed set (silver would reject): {dict(bad_cat)}")
    return msgs


def cmd_stats(args) -> int:
    path = Path(args.file)
    rows = read_rows(path)
    result = {
        "file": path.name,
        "sha256": sha256_of(path),
        "rows": len(rows),
        "counts": [{"metric": m, "key": k, "n": n} for m, k, n in count_checks(rows)],
        "warnings": warnings_for(rows),
    }
    if args.json:
        print(json.dumps(result, indent=2))
        return 0
    print(f"file    : {result['file']}")
    print(f"sha256  : {result['sha256']}")
    print(f"rows    : {result['rows']}")
    for w in result["warnings"]:
        print("WARNING :", w)
    print()
    print(f"{'metric':28s} {'key':16s} n")
    for m, k, n in count_checks(rows):
        print(f"{m:28s} {k:16s} {'' if n is None else n}")
    return 0


def cmd_runs(args) -> int:
    known: dict[str, dict] = {}     # event_id -> last loaded row (what silver holds)
    active: set[str] = set()
    runs = []
    for i, f in enumerate(args.files, start=1):
        path = Path(f)
        rows = read_rows(path)
        by_id = {r["event_id"]: r for r in rows}
        ids = set(by_id)
        inserted = ids - set(known)
        updated = ids & set(known)
        changed = sum(1 for e in updated if known[e] != by_id[e])
        deactivated = active - ids
        # half-size guard, as in load.py / silver
        guard = bool(active) and len(ids) < len(active) * 0.5
        known.update(by_id)
        active = (active | ids) - deactivated
        runs.append({
            "run": i, "file": path.name, "sha256": sha256_of(path), "rows": len(rows),
            "expected_inserted": len(inserted), "expected_updated": len(updated),
            "of_which_content_changed": changed, "expected_deactivated": len(deactivated),
            "fact_rows_after": len(known), "fact_active_after": len(active),
            "half_size_guard_would_abort": guard,
        })
    if args.json:
        print(json.dumps(runs, indent=2))
        return 0
    for r in runs:
        print(f"run {r['run']}: {r['file']}  (sha256 {r['sha256'][:12]}...)  rows in file: {r['rows']}")
        print(f"   expected inserted    : {r['expected_inserted']}")
        print(f"   expected updated     : {r['expected_updated']}   (unconditional update; {r['of_which_content_changed']} of them differ in content)")
        print(f"   expected deactivated : {r['expected_deactivated']}")
        print(f"   fact rows / active after: {r['fact_rows_after']} / {r['fact_active_after']}")
        if r["half_size_guard_would_abort"]:
            print("   NOTE: the half-size guard would abort this run")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    s = sub.add_parser("stats", help="sha256, row count and count checks for one file")
    s.add_argument("file")
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_stats)
    r = sub.add_parser("runs", help="expected inserted/updated/deactivated for loads in order")
    r.add_argument("files", nargs="+")
    r.add_argument("--json", action="store_true")
    r.set_defaults(func=cmd_runs)
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
