"""Bounded requests to ModioHub, with a tool session token when there is one."""

import json
from http import HTTPStatus
from http.client import HTTPException
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from modpoll_wot import MAX_BYTES

from . import __version__

TIMEOUT = 15
PROJECT_URL = "https://github.com/top-maker/modpoll"
# The one identity of every request this tool makes to ModioHub or to a model or data link (the tool User-Agent).
USER_AGENT = f"modsim/{__version__} (+{PROJECT_URL})"


def call(
    url: str, *, method: str = "GET", body: Any = None, token: str | None = None
) -> tuple[int, bytes]:
    """One request; returns the status and at most 1 MiB of the answer. An error status is a result."""
    status, payload, _ = _request(url, method=method, body=body, token=token)
    return status, payload


def _request(
    url: str, *, method: str = "GET", body: Any = None, token: str | None = None
) -> tuple[int, bytes, str | None]:
    """As ``call``, with the Retry-After header of an error status."""
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    request = Request(url, data=data, headers=headers, method=method)
    try:
        with urlopen(request, timeout=TIMEOUT) as response:
            return response.status, response.read(MAX_BYTES + 1)[:MAX_BYTES], None
    except HTTPError as error:
        wait = error.headers.get("Retry-After")
        return error.code, error.read(MAX_BYTES + 1)[:MAX_BYTES], wait
    except (URLError, HTTPException, TimeoutError, OSError) as exc:
        raise ValueError(f"Could not reach {url}: {exc}") from exc


def call_json(url: str, **options: Any) -> tuple[int, dict]:
    status, payload = call(url, **options)
    return status, _document(payload)


def call_explained(url: str, **options: Any) -> tuple[int, dict, str]:
    """As ``call_json``, with what the server said about a refusal and how long to wait."""
    status, payload, wait = _request(url, **options)
    document = _document(payload)
    try:
        phrase = HTTPStatus(status).phrase
    except ValueError:
        phrase = "refused"
    reason = str(document.get("detail") or phrase)
    if not reason.endswith("."):
        reason += "."
    if wait and wait.isdigit():
        reason += f" Wait {wait} seconds before trying again."
    elif wait:
        reason += f" Retry after {wait}."
    return status, document, reason


def _document(payload: bytes) -> dict:
    try:
        document = json.loads(payload)
    except ValueError:
        return {}
    return document if isinstance(document, dict) else {}
