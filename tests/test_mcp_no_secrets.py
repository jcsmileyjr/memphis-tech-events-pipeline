"""No credentials in the MCP server's files, its tests, or its docs.

CI runs this with no secrets. It also checks that no real .env file is tracked by git.
"""

import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
THIS_FILE = Path(__file__).resolve()

SCANNED = (
    sorted((ROOT / "mcp_server").glob("*.py"))
    + sorted((ROOT / "tests").glob("test_mcp_*.py"))
    + [ROOT / "tests" / "test_api_search.py", ROOT / "docs" / "mcp-server.md"]
)

PATTERNS = {
    "credentials inside a connection URL": re.compile(r"postgres(?:ql)?://[^\s'\"/@]+:[^\s'\"/@]+@", re.IGNORECASE),
    "a supabase host": re.compile(r"supabase\.(?:co|com)", re.IGNORECASE),
    "a JWT-style token": re.compile(r"eyJ[A-Za-z0-9_-]{15,}\.[A-Za-z0-9_-]{10,}"),
    "a quoted secret assignment": re.compile(
        r"(?:password|passwd|secret|token|api[_-]?key)\s*[=:]\s*['\"][^'\"\s]{8,}['\"]", re.IGNORECASE
    ),
    "a long random-looking string": re.compile(r"['\"][A-Za-z0-9+/_-]{40,}['\"]"),
}


def scan(text: str) -> list[str]:
    return [label for label, pattern in PATTERNS.items() if pattern.search(text)]


@pytest.mark.parametrize(
    "text",
    [
        "postgresql://someuser:hunter2hunter2@db.internal:5432/x",
        "host=aws-0-us-east-1.pooler.supabase.com",
        "key = 'eyJhbGciOiJIUzI1NiIsInR5cCI6.eyJzdWIiOiIxMjM0NTY3ODkwIn0'",
        "password = 'correct-horse-battery'",
        "x = 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMN0123'",
    ],
)
def test_scanner_detects_secrets(text):
    assert scan(text), text


def test_scanner_accepts_ordinary_text():
    assert scan("MCP_API_BASE_URL defaults to http://127.0.0.1:8000. Read from the environment.") == []


@pytest.mark.parametrize("path", [p for p in SCANNED if p.resolve() != THIS_FILE], ids=lambda p: p.name)
def test_no_secrets_in_mcp_files(path):
    if not path.exists():
        pytest.skip(f"{path.name} not present")
    assert scan(path.read_text(encoding="utf-8")) == [], f"{path.name} looks like it contains a secret"


def test_mcp_server_files_were_actually_scanned():
    assert any(p.parent.name == "mcp_server" and p.exists() for p in SCANNED), "mcp_server/ has no files"


def test_no_env_file_is_tracked_by_git():
    try:
        out = subprocess.run(
            ["git", "ls-files", "--", ".env", ".env.*", "**/.env", "**/.env.*"],
            cwd=ROOT, capture_output=True, text=True, timeout=20, check=True,
        ).stdout.split()
    except (OSError, subprocess.SubprocessError):
        pytest.skip("git is not available (for example inside the Docker test image)")
    assert [f for f in out if not f.endswith(".env.example")] == []
