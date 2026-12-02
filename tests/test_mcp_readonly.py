"""The MCP server has no write path, and a test fails if one is added.

Four layers are checked here: no database code in the package, one GET-only HTTP function
with a path allowlist and a loopback-only host, every tool declared read-only, and every
HTTP request the tools make is a GET. (The API role is SELECT-only and its session is
read-only; see sql/create_api_user.sql and api/db.py.)
"""

import ast
import json
import re
from pathlib import Path

import pytest
import requests

from mcp_server import client, server
from mcp_server.client import ApiUnavailable

PACKAGE = Path(__file__).resolve().parent.parent / "mcp_server"

FORBIDDEN_IMPORTS = {
    "psycopg2", "psycopg", "asyncpg", "sqlalchemy", "sqlite3", "pymysql",  # database drivers
    "api", "load", "extract", "transform",                                  # repo code that can write
    "dotenv",                                                               # the server must not read .env
    "subprocess", "shutil", "socket", "urllib3", "http", "httpx", "aiohttp",
}
FORBIDDEN_CALLS = {  # attribute or function names
    "post", "put", "patch", "delete", "request", "send", "urlopen",
    "execute", "executemany", "commit", "copy_from", "copy_expert",
    "system", "popen", "remove", "unlink", "rmtree", "write", "write_text", "write_bytes",
}
WRITE_SQL = re.compile(
    r"\b(insert\s+into|update\s+\w+\s+set|delete\s+from|drop\s+(table|role|schema)|alter\s+(table|role)"
    r"|truncate|create\s+(table|role|schema)|grant\s+\w+)\b",
    re.IGNORECASE,
)
FORBIDDEN_SECRET_NAMES = ("DATABASE_URL", "API_DB_", "CONTENTFUL", "PASSWORD")


def find_violations(source: str) -> list[str]:
    """Return a description of every write-capable construct found in the source."""
    found: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found += [f"import {a.name}" for a in node.names if a.name.split(".")[0] in FORBIDDEN_IMPORTS]
        elif isinstance(node, ast.ImportFrom):
            if (node.module or "").split(".")[0] in FORBIDDEN_IMPORTS:
                found.append(f"from {node.module} import ...")
        elif isinstance(node, ast.Call):
            func = node.func
            name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
            if name in FORBIDDEN_CALLS:
                found.append(f"call to {name}()")
            if name in {"open", "exec", "eval", "__import__"}:
                found.append(f"call to {name}()")
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            if WRITE_SQL.search(node.value):
                found.append(f"write SQL text: {node.value[:40]!r}")
            if any(name in node.value for name in FORBIDDEN_SECRET_NAMES):
                found.append(f"reference to a credential variable: {node.value[:40]!r}")
    return found


# ---------------------------------------------------------------------------
# The scanner itself must be able to fail
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "snippet",
    [
        "import psycopg2",
        "from api import db",
        "import requests\nrequests.post('http://x', json={})",
        "import requests\nrequests.Session().delete('http://x')",
        "import requests\nrequests.request('PUT', 'http://x')",
        "cur.execute('select 1')",
        "q = 'INSERT INTO fact_events VALUES (1)'",
        "q = 'update fact_events set name = 1'",
        "q = 'DROP TABLE fact_events'",
        "import os\nos.getenv('DATABASE_URL')",
        "import os\nos.getenv('API_DB_PASSWORD')",
        "import dotenv",
        "open('x', 'w')",
    ],
)
def test_scanner_detects_write_paths(snippet):
    assert find_violations(snippet), f"scanner missed: {snippet!r}"


def test_scanner_accepts_a_get_only_snippet():
    assert find_violations("import requests\nrequests.get('http://127.0.0.1/x', timeout=5)") == []


# ---------------------------------------------------------------------------
# The real package
# ---------------------------------------------------------------------------

def test_package_exists_and_has_python_files():
    assert sorted(p.name for p in PACKAGE.glob("*.py")), "mcp_server/ is empty or missing"


@pytest.mark.parametrize("path", sorted(PACKAGE.glob("*.py")), ids=lambda p: p.name)
def test_package_has_no_write_capable_code(path):
    assert find_violations(path.read_text(encoding="utf-8")) == []


def test_exactly_three_read_only_tools_are_registered():
    import asyncio

    tools = asyncio.run(server.mcp.list_tools())

    assert {t.name for t in tools} == {"search_events", "events_per_month", "trending_groups"}
    for tool in tools:
        assert tool.annotations is not None, tool.name
        assert tool.annotations.readOnlyHint is True, tool.name
        assert tool.annotations.destructiveHint is False, tool.name
        assert tool.annotations.openWorldHint is False, tool.name


def test_the_client_allowlist_is_three_read_paths():
    assert client.ALLOWED_PATHS == {"/events/search", "/stats/events-per-month", "/trending/groups"}


# ---------------------------------------------------------------------------
# HTTP behaviour: GET only, allowlisted paths, loopback only
# ---------------------------------------------------------------------------

class Recorder:
    """Replaces requests.Session.request and records every call."""

    def __init__(self, status=200, payload=None, error=None):
        self.calls: list[dict] = []
        self.status, self.payload, self.error = status, payload, error

    def __call__(self, method, url, **kwargs):  # an instance, so it is not bound like a method
        self.calls.append({"method": method, "url": url, **kwargs})
        if self.error:
            raise self.error
        response = requests.Response()
        response.status_code = self.status
        response._content = json.dumps(self.payload if self.payload is not None else {}).encode()
        return response


@pytest.fixture
def http(monkeypatch):
    monkeypatch.delenv("MCP_API_BASE_URL", raising=False)

    def install(**kwargs) -> Recorder:
        recorder = Recorder(**kwargs)
        monkeypatch.setattr(requests.Session, "request", recorder)
        return recorder

    return install


def test_every_tool_uses_only_get_against_allowlisted_loopback_urls(http):
    recorder = http(payload={"total": 0, "limit": 10, "items": []})

    server.search_events(query="python", month="2026-11")
    recorder.payload = []
    server.events_per_month()
    recorder.payload = {"window_days": 90, "events_in_window": 0, "events_with_group": 0, "items": []}
    server.trending_groups()

    assert len(recorder.calls) == 3
    assert {c["method"].upper() for c in recorder.calls} == {"GET"}
    for call in recorder.calls:
        assert call["url"].startswith("http://127.0.0.1:8000/")
        assert call["url"].removeprefix("http://127.0.0.1:8000") in client.ALLOWED_PATHS
        assert call.get("allow_redirects") is False
        assert call.get("timeout")
        assert not call.get("data") and not call.get("json")


@pytest.mark.parametrize("path", ["/health", "/events/abc123", "/events", "/docs", "/openapi.json", "//evil", "events/search", ""])
def test_client_refuses_paths_outside_the_allowlist_without_any_request(http, path):
    recorder = http(payload={})

    with pytest.raises(ApiUnavailable):
        client.get_json(path)

    assert recorder.calls == []


@pytest.mark.parametrize(
    "base_url",
    ["http://example.com", "http://10.0.0.5:8000", "http://192.168.1.2", "http://127.0.0.1.evil.com", "ftp://127.0.0.1", "file:///etc/passwd", "not a url"],
)
def test_client_refuses_non_loopback_base_urls(http, monkeypatch, base_url):
    recorder = http(payload={})
    monkeypatch.setenv("MCP_API_BASE_URL", base_url)

    with pytest.raises(ApiUnavailable) as excinfo:
        client.get_json("/trending/groups")

    assert recorder.calls == []
    assert base_url not in str(excinfo.value)


@pytest.mark.parametrize("base_url", ["http://localhost:9000", "http://127.0.0.1:8123/", "http://[::1]:8000"])
def test_client_accepts_loopback_base_urls(http, monkeypatch, base_url):
    recorder = http(payload=[])
    monkeypatch.setenv("MCP_API_BASE_URL", base_url)

    client.get_json("/stats/events-per-month")

    assert recorder.calls[0]["url"].endswith("/stats/events-per-month")
    assert "//stats" not in recorder.calls[0]["url"].split("://", 1)[1]


@pytest.mark.parametrize(
    "kwargs",
    [
        {"status": 500},
        {"status": 503},
        {"status": 404},
        {"status": 422},
        {"status": 302},
        {"error": requests.ConnectionError("HTTPConnectionPool(host='127.0.0.1', port=8000): refused")},
        {"error": requests.Timeout("timed out")},
        {"error": requests.RequestException("boom")},
    ],
)
def test_client_turns_every_failure_into_one_plain_error_with_no_details(http, kwargs):
    http(**kwargs)

    with pytest.raises(ApiUnavailable) as excinfo:
        client.get_json("/trending/groups", {"days": 1})

    message = str(excinfo.value)
    assert "unavailable" in message.lower()
    for leak in ("127.0.0.1", "8000", "HTTPConnectionPool", "http", "Traceback"):
        assert leak not in message


def test_client_rejects_a_non_json_body(http, monkeypatch):
    def not_json(session, method, url, **kwargs):
        response = requests.Response()
        response.status_code = 200
        response._content = b"<html>oops</html>"
        return response

    monkeypatch.setattr(requests.Session, "request", not_json)

    with pytest.raises(ApiUnavailable):
        client.get_json("/trending/groups")
