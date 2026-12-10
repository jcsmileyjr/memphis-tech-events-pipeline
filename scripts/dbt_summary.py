"""
dbt_summary.py -- write the dbt part of the GitHub Actions run summary.

Standard library only. Used by the `dbt` job in .github/workflows/pipeline.yml:

    python scripts/dbt_summary.py --results dbt/target/run_results.json --output "$GITHUB_STEP_SUMMARY"

It reads dbt's run_results.json and reports models built and tests passed or failed, with
the names of anything that failed. It always exits 0: the `dbt build` step is what turns
the job red, and this step must not hide that or add a second failure.

dbt's free-text `message` field is never copied. A connection error can contain a host or
user name, and the summary file may not be masked like the log is. Only node names, counts
and the failing-row count are written.
"""

import argparse
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Optional

MODEL_OK = {"success"}
MODEL_BAD = {"error"}
TEST_OK = {"pass"}
TEST_BAD = {"fail"}
TEST_ERROR = {"error"}


def load_results(path) -> Optional[dict]:
    """Return the parsed file, or None if it is missing or not a run_results.json."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("results"), list):
        return None
    return data


def _name(unique_id: str) -> str:
    parts = unique_id.split(".")
    return parts[2] if len(parts) > 2 else unique_id


def render(data: Optional[dict]) -> str:
    lines = ["## dbt (analytics schema)", ""]
    if data is None:
        lines.append("dbt did not produce results (it stopped before running, for example on a connection "
                     "or configuration error). See the job log.")
        return "\n".join(lines) + "\n"

    models: Counter = Counter()
    tests: Counter = Counter()
    bad_models, bad_tests = [], []
    for result in data["results"]:
        if not isinstance(result, dict):
            continue
        unique_id = str(result.get("unique_id", ""))
        status = str(result.get("status", "unknown"))
        kind = unique_id.split(".", 1)[0]
        if kind == "model":
            models[status] += 1
            if status in MODEL_BAD:
                bad_models.append(_name(unique_id))
        elif kind == "test":
            tests[status] += 1
            if status in TEST_BAD or status in TEST_ERROR:
                failures = result.get("failures")
                detail = f" ({failures} row(s))" if status in TEST_BAD and isinstance(failures, int) else ""
                bad_tests.append(f"{_name(unique_id)}{detail}" + (" [errored]" if status in TEST_ERROR else ""))

    built = sum(models[s] for s in MODEL_OK)
    errored = sum(models[s] for s in MODEL_BAD)
    skipped_models = models["skipped"]
    passed = sum(tests[s] for s in TEST_OK)
    failed = sum(tests[s] for s in TEST_BAD | TEST_ERROR)
    skipped_tests = tests["skipped"]
    warned = tests["warn"]

    lines.append(f"- Models: {built} built, {errored} errored, {skipped_models} skipped")
    test_line = f"- Tests: {passed} passed, {failed} failed, {skipped_tests} skipped"
    if warned:
        test_line += f", {warned} warned"
    lines.append(test_line)

    if bad_models or bad_tests:
        lines += ["", "Failed:"]
        lines += [f"- model `{n}` errored" for n in bad_models]
        lines += [f"- test `{n}`" for n in bad_tests]
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    parser.add_argument("--results", required=True, help="path to dbt's run_results.json")
    parser.add_argument("--output", required=True, help="file to append to (use $GITHUB_STEP_SUMMARY)")
    args = parser.parse_args(argv)
    text = render(load_results(args.results))
    with open(args.output, "a", encoding="utf-8") as handle:
        handle.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
