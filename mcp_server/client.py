"""The only way this package reaches data: one GET function against the local stats API.

- GET only, to three allowlisted paths.
- The base URL must point at this computer (localhost, 127.0.0.1 or ::1).
- Redirects are not followed, and every failure becomes one plain message that carries
  no host, port, URL or exception text.
- Settings come from the real environment (MCP_API_BASE_URL). No .env file is read, so
  no database credential is ever visible to this process.
"""

import os
from typing import Any, Optional
from urllib.parse import urlsplit

import requests

ALLOWED_PATHS = frozenset({"/events/search", "/stats/events-per-month", "/trending/groups"})
DEFAULT_BASE_URL = "http://127.0.0.1:8000"
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
TIMEOUT_SECONDS = 8

UNAVAILABLE = "The events API is unavailable. Is it running?"


class ApiUnavailable(Exception):
    """The API could not be reached or did not give a usable answer. The message is safe to show."""


BAD_BASE_URL = "The events API is unavailable: MCP_API_BASE_URL must be an http address on this computer."


def _base_url() -> str:
    raw = os.environ.get("MCP_API_BASE_URL") or DEFAULT_BASE_URL
    try:
        parts = urlsplit(raw)
        parts.port  # raises ValueError on a bad port
    except ValueError:
        raise ApiUnavailable(BAD_BASE_URL) from None
    valid = (
        parts.scheme in ("http", "https")
        and parts.hostname in LOOPBACK_HOSTS
        and parts.username is None
        and parts.password is None
        and parts.path in ("", "/")
        and not parts.query
        and not parts.fragment
    )
    if not valid:
        raise ApiUnavailable(BAD_BASE_URL)
    return f"{parts.scheme}://{parts.netloc}"


def get_json(path: str, params: Optional[dict] = None) -> Any:
    """GET an allowlisted API path and return the decoded JSON."""
    if path not in ALLOWED_PATHS:
        raise ApiUnavailable(UNAVAILABLE)
    url = _base_url() + path
    try:
        response = requests.get(url, params=params, timeout=TIMEOUT_SECONDS, allow_redirects=False)
        if response.status_code != 200:
            raise ApiUnavailable(UNAVAILABLE)
        return response.json()
    except ApiUnavailable:
        raise
    except (requests.RequestException, ValueError):
        raise ApiUnavailable(UNAVAILABLE) from None
