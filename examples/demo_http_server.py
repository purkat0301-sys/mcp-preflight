"""Tiny MCP server for trying `mcp-preflight --probe` on remote transports (standard library only).

    python examples/demo_http_server.py [--port 8765] [--token SECRET] [--sse-replies]

Endpoints: POST /mcp (Streamable HTTP), GET /sse + POST /messages (older HTTP+SSE),
POST /legacy answers 405 so clients fall back to SSE on GET /legacy.
With --token, every request needs `Authorization: Bearer SECRET`.
"""
from __future__ import annotations

import argparse
import json
import queue
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

TOOLS = [{"name": "echo", "description": "Echo text back", "inputSchema": {"type": "object"}},
         {"name": "add", "description": "Add two numbers", "inputSchema": {"type": "object"}}]


def answer(msg: dict):
    if "id" not in msg:
        return None
    if msg.get("method") == "initialize":
        return {"jsonrpc": "2.0", "id": msg["id"], "result": {
            "protocolVersion": msg.get("params", {}).get("protocolVersion", "2025-06-18"),
            "capabilities": {"tools": {}}, "serverInfo": {"name": "demo-http", "version": "1.0.0"}}}
    if msg.get("method") == "tools/list":
        return {"jsonrpc": "2.0", "id": msg["id"], "result": {"tools": TOOLS}}
    return {"jsonrpc": "2.0", "id": msg["id"], "error": {"code": -32601, "message": "method not found"}}


def make_server(port: int = 0, token: str | None = None, sse_replies: bool = False) -> ThreadingHTTPServer:
    sessions: dict[str, queue.Queue] = {}

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            pass

        def _authorized(self) -> bool:
            if token is None or self.headers.get("Authorization") == f"Bearer {token}":
                return True
            body = b'{"error":"unauthorized"}'
            self.send_response(401)
            self.send_header("WWW-Authenticate", 'Bearer resource_metadata="/.well-known/oauth-protected-resource"')
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return False

        def _send(self, code, body=b"", ctype="application/json", extra=None):
            self.send_response(code)
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            if body:
                self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _body(self):
            n = int(self.headers.get("Content-Length") or 0)
            return json.loads(self.rfile.read(n) or b"{}")

        def do_POST(self):
            path = urlparse(self.path)
            if path.path == "/legacy":
                self._send(405)
                return
            if not self._authorized():
                return
            msg = self._body()
            if path.path == "/mcp":
                reply = answer(msg)
                extra = {"Mcp-Session-Id": "demo-session"} if msg.get("method") == "initialize" else {}
                if reply is None:
                    self._send(202, extra=extra)
                elif sse_replies:
                    data = f"event: message\ndata: {json.dumps(reply)}\n\n".encode()
                    self._send(200, data, "text/event-stream", extra)
                else:
                    self._send(200, json.dumps(reply).encode(), extra=extra)
            elif path.path == "/messages":
                sid = parse_qs(path.query).get("sessionId", [""])[0]
                q = sessions.get(sid)
                if q is None:
                    self._send(404)
                    return
                reply = answer(msg)
                if reply is not None:
                    q.put(reply)
                self._send(202)
            else:
                self._send(404)

        def do_GET(self):
            path = urlparse(self.path).path
            if path not in ("/sse", "/legacy"):
                self._send(404 if path != "/mcp" else 405)
                return
            if not self._authorized():
                return
            sid = uuid.uuid4().hex
            q: queue.Queue = queue.Queue()
            sessions[sid] = q
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            try:
                self.wfile.write(f"event: endpoint\ndata: /messages?sessionId={sid}\n\n".encode())
                self.wfile.flush()
                while True:
                    try:
                        reply = q.get(timeout=30)
                    except queue.Empty:
                        break
                    self.wfile.write(f"event: message\ndata: {json.dumps(reply)}\n\n".encode())
                    self.wfile.flush()
            except OSError:
                pass
            finally:
                sessions.pop(sid, None)
                self.close_connection = True

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def start_in_thread(**kw) -> ThreadingHTTPServer:
    srv = make_server(**kw)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--token")
    ap.add_argument("--sse-replies", action="store_true", help="answer POST /mcp with text/event-stream")
    a = ap.parse_args()
    srv = make_server(a.port, a.token, a.sse_replies)
    print(f"demo MCP server on http://127.0.0.1:{srv.server_address[1]}/mcp and /sse", flush=True)
    srv.serve_forever()
