"""A tiny stdio MCP server used by the tests and the README demo (no dependencies)."""
import json
import sys

TOOLS = [{"name": "add", "description": "Add two numbers", "inputSchema": {"type": "object"}},
         {"name": "echo", "description": "Echo text", "inputSchema": {"type": "object"}}]

for line in sys.stdin:
    msg = json.loads(line)
    if "id" not in msg:
        continue
    if msg["method"] == "initialize":
        result = {"protocolVersion": msg["params"]["protocolVersion"], "capabilities": {"tools": {}},
                  "serverInfo": {"name": "demo-server", "version": "1.0.0"}}
    elif msg["method"] == "tools/list":
        result = {"tools": TOOLS}
    else:
        print(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "error": {"code": -32601, "message": "not found"}}), flush=True)
        continue
    print(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": result}), flush=True)
