"""Sign in to ModioHub and read Workspace Thing Models (POLL-02b)."""

import hashlib
import io
import json
import os
import stat
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import patch
from urllib.error import HTTPError, URLError

import modpoll_wot
import pytest

from modsim import hub, login, main, sources

SERVER = "https://hub.test"
ID = "k3x9f2m7q4a8n5bd"


@pytest.fixture(autouse=True)
def isolated_login(monkeypatch, tmp_path):
    monkeypatch.setenv("MODIOHUB_URL", SERVER)
    monkeypatch.setenv("MODIOHUB_CREDENTIALS", str(tmp_path / "credentials.json"))
    monkeypatch.delenv("MODIOHUB_TOKEN", raising=False)
    return tmp_path / "credentials.json"


class Answer(io.BytesIO):
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def reply(status, body):
    payload = body if isinstance(body, bytes) else json.dumps(body).encode()
    if status < 400:
        answer = Answer(payload)
        answer.status = status
        return answer
    return HTTPError("https://hub.test", status, "error", {}, io.BytesIO(payload))


def fake_hub(routes, calls, agents=None):
    """Answer by URL suffix; a list is consumed in order. Records (method, url, token) and the User-Agents."""

    def urlopen(request, timeout=None):
        if agents is not None:
            agents.append(request.get_header("User-agent"))
        calls.append(
            (
                request.get_method(),
                request.full_url,
                request.get_header("Authorization"),
            )
        )
        for suffix, answer in routes.items():
            if request.full_url.endswith(suffix):
                result = answer.pop(0) if isinstance(answer, list) else answer
                if isinstance(result, HTTPError):
                    raise result
                return result
        raise AssertionError(f"unexpected request {request.full_url}")

    return patch.object(hub, "urlopen", urlopen)


def grant():
    return reply(
        200,
        {
            "device_code": "secret",
            "user_code": "ABCD1234",
            "interval": 5,
            "expires_in": 900,
            "verification_uri": f"{SERVER}/activate/",
            "verification_uri_complete": f"{SERVER}/activate/?user_code=ABCD1234",
        },
    )


def test_login_waits_for_the_browser_and_shares_the_login_with_modpoll(isolated_login):
    calls = []
    routes = {
        "/device-authorization": [grant()],
        "/token": [
            reply(400, {"error": "authorization_pending"}),
            reply(400, {"error": "slow_down"}),
            reply(
                200,
                {"access_token": "tok", "token_type": "Bearer", "expires_in": 604800},
            ),
        ],
        "/api/v1/me": [reply(200, {"githubUser": "octo"})],
    }
    slept, out, agents = [], io.StringIO(), []
    with fake_hub(routes, calls, agents):
        session = login.login(
            SERVER, sleep=slept.append, open_browser=lambda url: False, out=out
        )
    assert set(agents) == {hub.USER_AGENT} and len(agents) == len(calls)
    assert slept == [5, 5, 10]
    assert (
        "ABCD1234" in out.getvalue()
        and "Open the address above in a browser" in out.getvalue()
    )
    assert calls[0][:2] == (
        "POST",
        f"{SERVER}/api/v1/tool-sessions/device-authorization",
    )
    assert ("GET", f"{SERVER}/api/v1/me", "Bearer tok") in calls
    assert (session.token, session.github_user) == ("tok", "octo")
    assert modpoll_wot.load_session(SERVER).token == "tok"
    if os.name == "posix":
        assert stat.S_IMODE(isolated_login.stat().st_mode) == 0o600


@pytest.mark.parametrize(
    "error, message",
    [
        ("access_denied", "denied"),
        ("expired_token", "expired"),
        ("invalid_grant", "failed"),
    ],
)
def test_login_ends_with_a_reason(error, message):
    routes = {
        "/device-authorization": [grant()],
        "/token": [reply(400, {"error": error})],
    }
    with fake_hub(routes, []), pytest.raises(login.LoginError, match=message):
        login.login(
            SERVER,
            sleep=lambda seconds: None,
            open_browser=lambda url: True,
            out=io.StringIO(),
        )
    assert modpoll_wot.load_session(SERVER) is None


def test_commands(capsys):
    routes = {
        "/device-authorization": [grant()],
        "/token": [reply(200, {"access_token": "tok", "expires_in": 60})],
        "/api/v1/me": [reply(200, {"githubUser": "octo"})],
    }
    with (
        fake_hub(routes, []),
        patch.object(login, "open_in_browser", return_value=True),
        patch.object(login.time, "sleep"),
    ):
        assert login.command(["login"]) == 0
    assert (
        "Signed in to https://hub.test as @octo. modpoll uses the same login."
        in capsys.readouterr().out
    )
    assert login.command(["logout"]) == 0
    assert "revoke it in Settings" in capsys.readouterr().out
    assert login.command(["logout"]) == 0
    assert "No stored login" in capsys.readouterr().out
    assert login.command(["login", "--server", "http://example.com"]) == 1
    assert login.command(["login", "--bogus"]) == 1


def test_login_and_logout_run_before_the_normal_arguments(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["modsim", "logout"])
    with pytest.raises(SystemExit) as exit_info:
        main.app()
    assert exit_info.value.code == 0


def model(
    *, status=200, sha256=None, file_url=None, versions=None, body=b'{"title": "meter"}'
):
    versions = versions or [
        {
            "version": 2,
            "sha256": sha256 or hashlib.sha256(body).hexdigest(),
            "fileUrl": file_url or f"{SERVER}/api/v1/thing-models/{ID}/versions/2/file",
        }
    ]
    return {
        f"/thing-models/{ID}": reply(status, {"versions": versions}),
        "/versions/2/file": reply(200, body),
    }


def test_a_workspace_model_is_read_with_the_login_and_checked():
    modpoll_wot.save_session(SERVER, "tok", expires_in=3600)
    calls = []
    with fake_hub(model(), calls):
        assert sources.model_document(f"modiohub:{ID}@latest") == {"title": "meter"}
    assert {token for _, _, token in calls} == {"Bearer tok"}
    with fake_hub(model(), []), pytest.raises(ValueError, match="no version 5"):
        sources.model_document(f"modiohub:{ID}@5")


def test_a_shared_model_needs_no_login_and_a_private_one_says_so():
    calls = []
    with fake_hub(model(), calls):
        sources.model_document(f"modiohub:{ID}@2")
    assert {token for _, _, token in calls} == {None}
    with (
        fake_hub(model(status=404), []),
        pytest.raises(ValueError, match="run modsim login if it is yours"),
    ):
        sources.model_document(f"modiohub:{ID}")


def test_a_download_that_does_not_match_or_leaves_the_server_is_refused():
    modpoll_wot.save_session(SERVER, "tok", expires_in=3600)
    with (
        fake_hub(model(sha256="0" * 64), []),
        pytest.raises(ValueError, match="SHA-256"),
    ):
        sources.model_document(f"modiohub:{ID}@2")
    calls = []
    with (
        fake_hub(model(file_url="https://elsewhere.test/m.json"), calls),
        pytest.raises(ValueError, match="another address"),
    ):
        sources.model_document(f"modiohub:{ID}@2")
    assert all(url.startswith(SERVER) for _, url, _ in calls)


def test_a_bad_reference_and_a_deployment_manifest_do_not_use_the_login():
    with pytest.raises(ValueError, match="modiohub:<id>@<version>"):
        sources.model_document("modiohub:nope")


class Finished:
    def __init__(self, returncode):
        self.returncode = returncode


@pytest.mark.parametrize(
    "environ, platform, expected_calls",
    [
        ({"DISPLAY": ":0"}, "linux", 1),
        ({"WAYLAND_DISPLAY": "wayland-0"}, "linux", 1),
        ({}, "linux", 0),  # no desktop: SSH or a minimal WSL
        ({"DISPLAY": ":0", "SSH_CONNECTION": "1 2 3 4"}, "linux", 0),
    ],
)
def test_a_browser_is_tried_only_where_there_is_a_desktop(
    environ, platform, expected_calls
):
    calls = []
    opened = login.open_in_browser(
        "https://hub.test/activate/?user_code=X",
        environ=environ,
        platform=platform,
        run=lambda command, **options: calls.append((command, options)) or Finished(0),
        which=lambda name: "/usr/bin/xdg-open",
    )
    assert len(calls) == expected_calls and opened is bool(expected_calls)
    if calls:
        # The opener's complaints stay out of the terminal.
        assert (
            calls[0][1]["stdout"] == login.subprocess.DEVNULL
            and calls[0][1]["stderr"] == login.subprocess.DEVNULL
        )


def test_an_opener_that_finds_no_browser_or_is_missing_is_a_failure_not_noise():
    environ = {"DISPLAY": ":0"}
    assert (
        login.open_in_browser(
            "https://x.test",
            environ=environ,
            platform="linux",
            run=lambda *a, **k: Finished(3),
            which=lambda name: "/usr/bin/xdg-open",
        )
        is False
    )
    assert (
        login.open_in_browser(
            "https://x.test", environ=environ, platform="linux", which=lambda name: None
        )
        is False
    )

    def broken(*args, **kwargs):
        raise OSError("gone")

    assert (
        login.open_in_browser(
            "https://x.test",
            environ=environ,
            platform="linux",
            run=broken,
            which=lambda name: "/usr/bin/xdg-open",
        )
        is False
    )


def test_the_browser_variable_and_other_platforms_use_the_standard_opener(monkeypatch):
    seen = []
    monkeypatch.setattr(login.webbrowser, "open", lambda url: seen.append(url) or True)
    assert (
        login.open_in_browser(
            "https://a.test", environ={"BROWSER": "wslview"}, platform="linux"
        )
        is True
    )
    assert (
        login.open_in_browser("https://b.test", environ={}, platform="darwin") is True
    )
    assert seen == ["https://a.test", "https://b.test"]


def test_ctrl_c_while_waiting_is_a_one_line_cancel(capsys):
    with patch.object(login, "login", side_effect=KeyboardInterrupt):
        assert login.command(["login"]) == 130
    assert "Login cancelled." in capsys.readouterr().err


def unreachable(*args, **kwargs):
    raise URLError("Name or service not known")


@pytest.mark.parametrize("arguments", [["login"], ["login", "--server", SERVER]])
def test_an_unreachable_server_is_reported_in_one_message(arguments, capsys):
    with patch.object(hub, "urlopen", unreachable):
        assert login.command(arguments) == 1
    error = capsys.readouterr().err.strip()
    assert error.startswith(f"Could not reach {SERVER}/")
    assert "\n" not in error


@pytest.mark.parametrize(
    "answer, headers, reason",
    [
        (
            {"detail": "Down for maintenance"},
            {"Retry-After": "60"},
            "Down for maintenance. Wait 60 seconds",
        ),
        (b"slow down", {}, "Too Many Requests."),
    ],
)
def test_a_refused_login_gives_the_reason_of_the_server(
    answer, headers, reason, capsys
):
    payload = answer if isinstance(answer, bytes) else json.dumps(answer).encode()
    refusal = HTTPError(SERVER, 429, "error", headers, io.BytesIO(payload))
    with fake_hub({"/device-authorization": [refusal]}, []):
        assert login.command(["login"]) == 1
    assert f"refused the login (429): {reason}" in capsys.readouterr().err


class Refusing(BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        payload = b'{"detail": "Down for maintenance"}'
        self.send_response(503)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args):
        pass


def run_login(port):
    environ = {**os.environ, "NO_PROXY": "127.0.0.1", "no_proxy": "127.0.0.1"}
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "modsim",
            "login",
            "--server",
            f"http://127.0.0.1:{port}",
        ],
        capture_output=True,
        text=True,
        env=environ,
        timeout=30,
    )


@pytest.mark.parametrize("serving", [True, False], ids=["refused", "unreachable"])
def test_the_login_command_fails_with_one_message(serving):
    server = HTTPServer(("127.0.0.1", 0), Refusing)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    if serving:
        thread.start()
    else:
        server.server_close()
    try:
        result = run_login(server.server_port)
    finally:
        if serving:
            server.shutdown()
            server.server_close()
    assert result.returncode == 1
    (message,) = result.stderr.strip().splitlines()
    expected = (
        "Down for maintenance." if serving else "Could not reach http://127.0.0.1:"
    )
    assert expected in message
