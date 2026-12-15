"""Google Cloud credential files must stay out of git and out of Docker builds.

The BigQuery code authenticates by impersonating a service account, so no key file should
exist. These checks keep a stray one (for example a downloaded key) from being committed.
They read the ignore files only, so they need no git, Docker or network.
"""

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

REQUIRED_GITIGNORE = [".gcp/", "*-key.json", "*service-account*.json", "application_default_credentials.json"]
REQUIRED_DOCKERIGNORE = [".gcp", "**/*-key.json", "**/*service-account*.json", "**/application_default_credentials.json"]


def lines(name: str) -> set[str]:
    text = (ROOT / name).read_text(encoding="utf-8")
    return {line.strip() for line in text.splitlines() if line.strip() and not line.startswith("#")}


@pytest.mark.parametrize("pattern", REQUIRED_GITIGNORE)
def test_gitignore_blocks_gcp_credentials(pattern):
    assert pattern in lines(".gitignore")


@pytest.mark.parametrize("pattern", REQUIRED_DOCKERIGNORE)
def test_dockerignore_blocks_gcp_credentials(pattern):
    assert pattern in lines(".dockerignore")


def test_env_example_holds_no_credential_values():
    values = {}
    for line in (ROOT / ".env.example").read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            key, _, value = line.partition("=")
            values[key.strip()] = value.strip()
    assert values["GOOGLE_APPLICATION_CREDENTIALS"] == ""
    assert values["BQ_PROJECT"] == ""
