import importlib.util
import json
import socket
from pathlib import Path

import pytest

from mcp_preflight.checks import check_server
from mcp_preflight.cli import main
from mcp_preflight.configs import Server
from mcp_preflight.probe_http import probe_http, server_headers, transport_of

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("demo_http_server", ROOT / "examples" / "demo_http_server.py")
demo = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(demo)


def _start(**kw):
    srv = demo.start_in_thread(**kw)
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


@pytest.fixture
def server():
    srv, base = _start()
    yield base
    srv.shutdown()


@pytest.fixture
def secured():
    srv, base = _start(token="s3cret-value-123")
    yield base
    srv.shutdown()


def test_streamable_http_json(server):
    r = probe_http({"url": server + "/mcp"}, timeout=5)
    assert r.ok, r.error
    assert r.transport == "http"
    assert r.server_name == "demo-http" and r.tools == ["echo", "add"]


def test_streamable_http_event_stream_replies():
    srv, base = _start(sse_replies=True)
    try:
        r = probe_http({"type": "http", "url": base + "/mcp"}, timeout=5)
    finally:
        srv.shutdown()
    assert r.ok, r.error
    assert r.tools == ["echo", "add"]


def test_legacy_sse_by_type_and_by_path(server):
    for spec in ({"type": "sse", "url": server + "/sse"}, {"url": server + "/sse"}):
        r = probe_http(spec, timeout=5)
        assert r.ok, r.error
        assert r.transport == "sse" and r.tools == ["echo", "add"]


def test_falls_back_to_sse_when_post_is_405(server):
    r = probe_http({"url": server + "/legacy"}, timeout=5)
    assert r.ok, r.error
    assert r.transport == "sse"


def test_no_fallback_when_type_is_explicit(server):
    r = probe_http({"type": "http", "url": server + "/legacy"}, timeout=5)
    assert not r.ok and "HTTP 405" in r.error


def test_auth_missing_header(secured):
    r = probe_http({"url": secured + "/mcp"}, timeout=5)
    assert not r.ok
    assert "HTTP 401" in r.error and "no Authorization header" in r.error
    assert "Bearer auth" in r.error and "resource_metadata" in r.error


def test_auth_wrong_token_and_unset_variable(secured, monkeypatch):
    monkeypatch.setenv("DEMO_TOKEN", "wrong")
    r = probe_http({"url": secured + "/mcp", "headers": {"Authorization": "Bearer ${DEMO_TOKEN}"}}, timeout=5)
    assert "rejected" in r.error and "wrong" not in r.error.replace("wrong token", "")
    monkeypatch.delenv("DEMO_TOKEN")
    r = probe_http({"url": secured + "/mcp", "headers": {"Authorization": "Bearer ${DEMO_TOKEN}"}}, timeout=5)
    assert "not set in this shell: DEMO_TOKEN" in r.error


def test_auth_ok_from_env_and_codex_keys(secured, monkeypatch):
    monkeypatch.setenv("DEMO_TOKEN", "s3cret-value-123")
    for spec in ({"url": secured + "/mcp", "headers": {"Authorization": "Bearer ${DEMO_TOKEN}"}},
                 {"url": secured + "/mcp", "bearer_token_env_var": "DEMO_TOKEN"},
                 {"url": secured + "/sse", "headers": {"Authorization": "Bearer ${env:DEMO_TOKEN}"}}):
        r = probe_http(spec, timeout=5)
        assert r.ok, (spec, r.error)
        assert "s3cret" not in json.dumps(r.__dict__)


def test_connection_refused_is_reported():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    r = probe_http({"url": f"http://127.0.0.1:{port}/mcp"}, timeout=3)
    assert not r.ok and "cannot connect" in r.error


def test_header_helpers(monkeypatch):
    monkeypatch.setenv("K", "v1")
    h, missing = server_headers({"headers": {"X-Api-Key": "$K", "A": "${NOPE}", "B": "${input:tok}"},
                                 "env_http_headers": {"X-Other": "MISSING_VAR"}})
    assert h["X-Api-Key"] == "v1"
    assert "NOPE" in missing and "MISSING_VAR" in missing and any(m.startswith("input:tok") for m in missing)
    assert transport_of({"serverUrl": "https://x.test/sse/"}) == "sse"
    assert transport_of({"httpUrl": "https://x.test/sse"}) == "http"


@pytest.mark.parametrize("value,expect", [
    ("Bearer ${TOKEN}", None),
    ("${TOKEN}", "no scheme"),
    ("Bearer <your-token>", "placeholder"),
    ("Bearer", "placeholder"),
    ("", "placeholder"),
])
def test_static_authorization_checks(value, expect):
    issues = check_server(Server("s", {"url": "https://x.test/mcp", "headers": {"Authorization": value}},
                                 "test", Path("x.json")))
    text = " | ".join(i.message for i in issues)
    if expect is None:
        assert "Authorization" not in text
    else:
        assert expect in text


def test_cli_probes_http_server(server, tmp_path, capsys):
    cfg = tmp_path / "mcp.json"
    cfg.write_text(json.dumps({"mcpServers": {"remote": {"url": server + "/mcp"},
                                              "old": {"type": "sse", "url": server + "/sse"}}}))
    assert main(["--config", str(cfg), "--only", "--probe"]) == 0
    out = capsys.readouterr().out
    assert "remote (http)  connected in" in out and "old (sse)  connected in" in out and "2 tools" in out
