from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

from . import __version__
from .checks import check_file, cross_client
from .configs import candidate_files, discover
from .probe import probe_stdio
from .probe_http import probe_http

ICON = {"error": "✗", "warn": "!", "info": "·", "ok": "✓"}


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="mcp-preflight",
                                description="Check MCP server configs for every installed client, then optionally start each server.")
    p.add_argument("--config", action="append", default=[], type=Path, help="check this file too (repeatable)")
    p.add_argument("--only", action="store_true", help="check only the --config files, skip auto-discovery")
    p.add_argument("--project", type=Path, default=None, help="project folder for .mcp.json / .cursor / .vscode (default: cwd)")
    p.add_argument("--probe", action="store_true", help="start each stdio server, or connect to each HTTP/SSE server, and run initialize + tools/list")
    p.add_argument("--timeout", type=float, default=15.0, help="probe timeout per server in seconds")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    p.add_argument("--locations", action="store_true", help="print every config path that is checked")
    p.add_argument("--version", action="version", version=__version__)
    a = p.parse_args(argv)

    if a.locations:
        for client, path, key, fmt in candidate_files(a.project):
            print(f"{'found  ' if path.is_file() else 'missing'}  {client:<22} {path}")
        return 0

    files = discover(a.project, a.config)
    if a.only:
        files = [f for f in files if f.path in set(a.config)]
    issues = []
    for cf in files:
        issues.extend(check_file(cf))
    issues.extend(cross_client(files))
    probes = {}
    if a.probe:
        for cf in files:
            for s in cf.servers:
                sp = s.spec
                if sp.get("disabled") is True or sp.get("enabled") is False \
                        or any(i.server == s.name and i.client == s.client and i.level == "error" for i in issues):
                    continue
                if sp.get("command"):
                    probes[(s.client, s.name)] = probe_stdio(sp["command"], sp.get("args", []), sp.get("env"),
                                                            sp.get("cwd"), a.timeout)
                elif sp.get("url") or sp.get("httpUrl") or sp.get("serverUrl"):
                    probes[(s.client, s.name)] = probe_http(sp, a.timeout)

    errors = sum(i.level == "error" for i in issues) + sum(not r.ok for r in probes.values())
    if a.json:
        print(json.dumps({
            "files": [{"client": f.client, "path": str(f.path), "servers": [s.name for s in f.servers]} for f in files],
            "issues": [asdict(i) for i in issues],
            "probes": [{"client": c, "server": n, **asdict(r)} for (c, n), r in probes.items()],
            "errors": errors,
        }, indent=2))
        return 1 if errors else 0

    if not files:
        print("No MCP config files found. Run with --locations to see where mcp-preflight looks.")
        return 0
    for cf in files:
        print(f"\n{cf.client}  {cf.path}")
        for i in [i for i in issues if i.path == str(cf.path) and i.server == "-"]:
            print(f"  {ICON[i.level]} {i.level}: {i.message}")
        for s in cf.servers:
            mine = [i for i in issues if i.path == str(cf.path) and i.server == s.name]
            r = probes.get((s.client, s.name))
            status = "error" if any(i.level == "error" for i in mine) or (r and not r.ok) else "ok"
            kind = r.transport if r else ("http" if not s.spec.get("command") else "stdio")
            line = f"  {ICON[status]} {s.name} ({kind})"
            if r and r.ok:
                verb = "started" if kind == "stdio" else "connected"
                line += f"  {verb} in {r.seconds:.1f}s, {len(r.tools)} tools"
                if r.server_name:
                    line += f", {r.server_name} {r.server_version}".rstrip()
            print(line)
            for i in mine:
                print(f"      {ICON[i.level]} {i.level}: {i.message}")
            if r and not r.ok:
                print(f"      {ICON['error']} probe failed: {r.error}")
                if r.stderr_tail:
                    print("        stderr: " + r.stderr_tail.splitlines()[-1][:120])
    warns = sum(i.level == "warn" for i in issues)
    print(f"\n{errors} error(s), {warns} warning(s) in {len(files)} file(s), "
          f"{sum(len(f.servers) for f in files)} server(s)" + (f", {len(probes)} probed" if a.probe else ""))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
