"""Probe remote MCP servers: Streamable HTTP and the older HTTP+SSE transport.

Standard library only. Runs initialize, notifications/initialized and tools/list, and
explains auth failures (401/403) without printing header values.
"""
from __future__ import annotations

import http.client
import json
import os
import queue
import re
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from . import __version__
from .probe import PROTOCOL_VERSION, ProbeResult

_ENV_REF = re.compile(r"\$\{(?:env:)?([A-Za-z_][A-Za-z0-9_]*)\}|\$([A-Za-z_][A-Za-z0-9_]*)|\$\{(input:[^}]+)\}")


class ProbeError(Exception):
    pass


def server_headers(spec: dict) -> tuple[dict[str, str], list[str]]:
    """Headers a client would send, with ${VAR} expanded; also returns the unset variable names.

    Reads `headers` (most clients), Codex `http_headers` and `env_http_headers`
    (header name -> environment variable name) and Codex `bearer_token_env_var`."""
    headers: dict[str, str] = {}
    missing: list[str] = []

    def expand(value: str) -> str:
        def rep(m):
            if m.group(3):
                missing.append(m.group(3) + " (VS Code input; resolved only inside VS Code)")
                return ""
            name = m.group(1) or m.group(2)
            if name in os.environ:
                return os.environ[name]
            missing.append(name)
            return ""
        return _ENV_REF.sub(rep, value)

    for key in ("headers", "http_headers"):
        block = spec.get(key)
        if isinstance(block, dict):
            for k, v in block.items():
                if isinstance(v, str):
                    headers[str(k)] = expand(v)
    env_block = spec.get("env_http_headers")
    if isinstance(env_block, dict):
        for k, var in env_block.items():
            if isinstance(var, str):
                if var in os.environ:
                    headers[str(k)] = os.environ[var]
                else:
                    missing.append(var)
    bearer = spec.get("bearer_token_env_var")
    if isinstance(bearer, str):
        if bearer in os.environ:
            headers["Authorization"] = "Bearer " + os.environ[bearer]
        else:
            missing.append(bearer)
    return headers, missing


def transport_of(spec: dict) -> str:
    """'sse' when the config says so (type/transport) or the URL ends in /sse, else 'http'."""
    kind = str(spec.get("type") or spec.get("transport") or "").lower()
    if kind == "sse":
        return "sse"
    if kind in ("http", "streamable-http", "streamablehttp", "streamable_http"):
        return "http"
    url = str(spec.get("url") or spec.get("serverUrl") or spec.get("httpUrl") or "")
    if spec.get("httpUrl"):
        return "http"
    return "sse" if urllib.parse.urlparse(url).path.rstrip("/").endswith("/sse") else "http"


def _auth_message(code: int, headers, sent: dict, missing: list[str]) -> str:
    has_auth = any(k.lower() in ("authorization", "x-api-key", "api-key") for k in sent)
    msg = f"HTTP {code} {'unauthorized' if code == 401 else 'forbidden'}"
    challenge = headers.get("WWW-Authenticate") if headers else None
    if challenge:
        scheme = challenge.split()[0]
        msg += f" (server asks for {scheme} auth"
        if "resource_metadata" in challenge:
            msg += ", OAuth discovery via resource_metadata"
        msg += ")"
    if missing:
        msg += f"; header variable(s) not set in this shell: {', '.join(sorted(set(missing)))}"
    elif not has_auth:
        msg += "; no Authorization header is configured for this server"
    elif code == 401:
        msg += "; the configured credential was rejected (expired or wrong token?)"
    else:
        msg += "; the credential was accepted but lacks permission"
    return msg


def _read_sse_events(resp):
    """Yield (event, data) pairs from a text/event-stream response."""
    event, data = "message", []
    for raw in resp:
        line = raw.decode("utf-8", "replace").rstrip("\r\n")
        if not line:
            if data:
                yield event, "\n".join(data)
            event, data = "message", []
            continue
        if line.startswith(":"):
            continue
        field, _, value = line.partition(":")
        value = value[1:] if value.startswith(" ") else value
        if field == "event":
            event = value
        elif field == "data":
            data.append(value)
    if data:
        yield event, "\n".join(data)


def _rpc_result(msg: dict, msg_id):
    if msg.get("id") != msg_id:
        return None
    if "error" in msg:
        err = msg["error"]
        raise ProbeError(f"server returned error: {err.get('message', err) if isinstance(err, dict) else err}")
    return msg.get("result", {})


def _init_msg():
    return {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": PROTOCOL_VERSION, "capabilities": {},
        "clientInfo": {"name": "mcp-preflight", "version": __version__}}}


def _fill(res: ProbeResult, init: dict):
    info = init.get("serverInfo", {}) or {}
    res.server_name, res.server_version = info.get("name", ""), info.get("version", "")
    res.protocol = init.get("protocolVersion", "")


class _StreamableClient:
    def __init__(self, url, headers, missing, timeout, deadline):
        self.url, self.headers, self.missing = url, headers, missing
        self.timeout, self.deadline = timeout, deadline
        self.session = None
        self.protocol = None

    def post(self, msg, expect_id=None):
        h = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream", **self.headers}
        if self.session:
            h["Mcp-Session-Id"] = self.session
        if self.protocol:
            h["MCP-Protocol-Version"] = self.protocol
        req = urllib.request.Request(self.url, data=json.dumps(msg).encode(), headers=h, method="POST")
        left = self.deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError(f"no response within {self.timeout:.0f}s")
        try:
            resp = urllib.request.urlopen(req, timeout=left)
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403):
                raise ProbeError(_auth_message(exc.code, exc.headers, self.headers, self.missing)) from None
            raise ProbeError(f"HTTP {exc.code} {exc.reason} on POST") from None
        with resp:
            sid = resp.headers.get("Mcp-Session-Id")
            if sid:
                self.session = sid
            if expect_id is None:
                return None
            ctype = (resp.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            if ctype == "text/event-stream":
                for _event, data in _read_sse_events(resp):
                    try:
                        msg = json.loads(data)
                    except json.JSONDecodeError:
                        continue
                    for m in msg if isinstance(msg, list) else [msg]:
                        out = _rpc_result(m, expect_id) if isinstance(m, dict) else None
                        if out is not None:
                            return out
                raise ProbeError("event stream ended without a response to the request")
            if ctype != "application/json":
                raise ProbeError(f"unexpected Content-Type {ctype or '(none)'}; "
                                 "expected application/json or text/event-stream")
            body = resp.read()
            try:
                msg = json.loads(body)
            except json.JSONDecodeError:
                raise ProbeError(f"response is not JSON: {body[:80]!r}") from None
            for m in msg if isinstance(msg, list) else [msg]:
                out = _rpc_result(m, expect_id) if isinstance(m, dict) else None
                if out is not None:
                    return out
            raise ProbeError("response did not answer the request id")


def _probe_streamable(url, headers, missing, timeout, res, deadline):
    c = _StreamableClient(url, headers, missing, timeout, deadline)
    init = c.post(_init_msg(), 1)
    _fill(res, init)
    c.protocol = res.protocol or PROTOCOL_VERSION
    c.post({"jsonrpc": "2.0", "method": "notifications/initialized"})
    if "tools" in (init.get("capabilities") or {}):
        out = c.post({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}, 2)
        res.tools = [t.get("name", "?") for t in out.get("tools", [])]


def _probe_sse(url, headers, missing, timeout, res, deadline):
    h = {"Accept": "text/event-stream", **headers}
    u = urllib.parse.urlparse(url)
    conn_cls = http.client.HTTPSConnection if u.scheme == "https" else http.client.HTTPConnection
    conn = conn_cls(u.hostname, u.port, timeout=max(0.1, deadline - time.monotonic()))
    conn.request("GET", (u.path or "/") + (f"?{u.query}" if u.query else ""), headers=h)
    resp = conn.getresponse()
    if resp.status != 200:
        conn.close()
        if resp.status in (401, 403):
            raise ProbeError(_auth_message(resp.status, resp.headers, headers, missing))
        raise ProbeError(f"HTTP {resp.status} {resp.reason} on GET (SSE)")
    events: queue.Queue = queue.Queue()

    def pump():
        try:
            for ev in _read_sse_events(resp):
                events.put(ev)
        except Exception as exc:  # connection closed or timed out
            events.put(("__error__", str(exc)))
        events.put(None)

    threading.Thread(target=pump, daemon=True).start()

    def next_event():
        left = deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError(f"no response within {timeout:.0f}s")
        try:
            ev = events.get(timeout=left)
        except queue.Empty:
            raise TimeoutError(f"no response within {timeout:.0f}s") from None
        if ev is None:
            raise ProbeError("SSE stream closed by the server")
        if ev[0] == "__error__":
            raise ProbeError(f"SSE stream failed: {ev[1]}")
        return ev

    try:
        while True:
            event, data = next_event()
            if event == "endpoint":
                endpoint = urllib.parse.urljoin(url, data.strip())
                break
        if urllib.parse.urlparse(endpoint).netloc != urllib.parse.urlparse(url).netloc:
            raise ProbeError("SSE endpoint event points to a different host; refusing to post there")

        def post(msg):
            r = urllib.request.Request(endpoint, data=json.dumps(msg).encode(),
                                       headers={"Content-Type": "application/json", **headers}, method="POST")
            try:
                urllib.request.urlopen(r, timeout=max(0.1, deadline - time.monotonic())).close()
            except urllib.error.HTTPError as exc:
                if exc.code in (401, 403):
                    raise ProbeError(_auth_message(exc.code, exc.headers, headers, missing)) from None
                raise ProbeError(f"HTTP {exc.code} {exc.reason} on POST to the SSE endpoint") from None

        def wait_for(msg_id):
            while True:
                event, data = next_event()
                if event != "message":
                    continue
                try:
                    msg = json.loads(data)
                except json.JSONDecodeError:
                    continue
                out = _rpc_result(msg, msg_id) if isinstance(msg, dict) else None
                if out is not None:
                    return out

        post(_init_msg())
        init = wait_for(1)
        _fill(res, init)
        post({"jsonrpc": "2.0", "method": "notifications/initialized"})
        if "tools" in (init.get("capabilities") or {}):
            post({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
            res.tools = [t.get("name", "?") for t in wait_for(2).get("tools", [])]
    finally:
        # unblock the reader thread first; closing a response another thread reads would wait
        try:
            if conn.sock is not None:
                conn.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        conn.close()


def probe_http(spec: dict, timeout: float = 15.0) -> ProbeResult:
    """Probe a remote server from its config entry. Never puts header values in the result."""
    start = time.monotonic()
    deadline = start + timeout
    url = str(spec.get("url") or spec.get("httpUrl") or spec.get("serverUrl") or "")
    headers, missing = server_headers(spec)
    res = ProbeResult(False, 0.0)
    kind = transport_of(spec)
    res.transport = kind
    explicit = bool(spec.get("type") or spec.get("transport") or spec.get("httpUrl"))
    try:
        try:
            if kind == "sse":
                _probe_sse(url, headers, missing, timeout, res, deadline)
            else:
                _probe_streamable(url, headers, missing, timeout, res, deadline)
        except ProbeError as exc:
            # spec fallback: an old server answers POST with 404/405, then speaks SSE on GET
            if kind == "http" and not explicit and re.match(r"HTTP 40[45] ", str(exc)):
                res.transport = "sse"
                _probe_sse(url, headers, missing, timeout, res, deadline)
            else:
                raise
        res.ok = True
    except (ProbeError, TimeoutError) as exc:
        res.error = str(exc)
    except (urllib.error.URLError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        if "timed out" in str(reason):
            res.error = f"no response within {timeout:.0f}s"
        else:
            res.error = f"cannot connect to {urllib.parse.urlparse(url).netloc or url}: {reason}"
    finally:
        res.seconds = time.monotonic() - start
    return res
