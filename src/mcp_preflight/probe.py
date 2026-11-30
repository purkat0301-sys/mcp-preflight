"""Start a stdio MCP server and run the initialize + tools/list handshake."""
from __future__ import annotations

import json
import os
import queue
import subprocess
import threading
import time
from dataclasses import dataclass, field

from . import __version__

PROTOCOL_VERSION = "2025-06-18"


@dataclass
class ProbeResult:
    ok: bool
    seconds: float
    server_name: str = ""
    server_version: str = ""
    protocol: str = ""
    tools: list[str] = field(default_factory=list)
    error: str = ""
    stderr_tail: str = ""
    transport: str = "stdio"


def _reader(stream, q):
    for line in iter(stream.readline, ""):
        q.put(line)
    q.put(None)


def probe_stdio(command: str, args: list[str], env: dict | None = None, cwd: str | None = None,
                timeout: float = 15.0) -> ProbeResult:
    start = time.monotonic()
    full_env = dict(os.environ)
    full_env.update({k: os.path.expandvars(v) for k, v in (env or {}).items() if isinstance(v, str)})
    try:
        proc = subprocess.Popen([command, *args], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, env=full_env, cwd=cwd, bufsize=1)
    except OSError as exc:
        return ProbeResult(False, 0.0, error=f"failed to start: {exc}")
    out_q: queue.Queue = queue.Queue()
    err_lines: list[str] = []
    threading.Thread(target=_reader, args=(proc.stdout, out_q), daemon=True).start()
    threading.Thread(target=lambda: err_lines.extend(iter(proc.stderr.readline, "")), daemon=True).start()

    def send(msg):
        proc.stdin.write(json.dumps(msg) + "\n")
        proc.stdin.flush()

    def wait_for(msg_id):
        deadline = start + timeout
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                raise TimeoutError(f"no response within {timeout:.0f}s")
            try:
                line = out_q.get(timeout=left)
            except queue.Empty:
                continue
            if line is None:
                raise RuntimeError(f"server exited (code {proc.poll()}) before answering")
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                raise RuntimeError(f"server wrote non-JSON to stdout (log to stderr instead): {line[:80]!r}")
            if msg.get("id") == msg_id:
                if "error" in msg:
                    raise RuntimeError(f"server returned error: {msg['error'].get('message', msg['error'])}")
                return msg.get("result", {})

    res = ProbeResult(False, 0.0)
    try:
        send({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": PROTOCOL_VERSION, "capabilities": {},
            "clientInfo": {"name": "mcp-preflight", "version": __version__}}})
        init = wait_for(1)
        info = init.get("serverInfo", {})
        res.server_name, res.server_version = info.get("name", ""), info.get("version", "")
        res.protocol = init.get("protocolVersion", "")
        send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        if "tools" in init.get("capabilities", {}):
            send({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
            res.tools = [t.get("name", "?") for t in wait_for(2).get("tools", [])]
        res.ok = True
    except (TimeoutError, RuntimeError, BrokenPipeError, OSError) as exc:
        res.error = str(exc)
    finally:
        res.seconds = time.monotonic() - start
        try:
            proc.stdin.close()
        except OSError:
            pass
        try:
            proc.terminate()
            proc.wait(timeout=3)
        except (subprocess.TimeoutExpired, OSError):
            proc.kill()
        res.stderr_tail = "".join(err_lines[-5:]).strip()
    return res
