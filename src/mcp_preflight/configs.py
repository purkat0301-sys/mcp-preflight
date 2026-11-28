"""Locate and parse MCP config files for popular clients."""
from __future__ import annotations

import json
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

try:
    import tomllib  # type: ignore[import-not-found]
except ModuleNotFoundError:  # Python 3.10
    import tomli as tomllib  # type: ignore[no-redef]


@dataclass
class Server:
    name: str
    spec: dict
    client: str
    path: Path


@dataclass
class ConfigFile:
    client: str
    path: Path
    key: str  # expected top-level key holding servers
    fmt: str = "json"  # json | toml
    servers: list[Server] = field(default_factory=list)
    error: str | None = None
    raw: object = None


def _home() -> Path:
    return Path(os.environ.get("MCP_PREFLIGHT_HOME") or Path.home())


def candidate_files(project: Path | None = None) -> list[tuple[str, Path, str, str]]:
    """(client, path, servers_key, format) for every known location."""
    h = _home()
    project = Path(project or Path.cwd())
    if sys.platform == "darwin":
        claude_desktop = h / "Library/Application Support/Claude/claude_desktop_config.json"
    elif os.name == "nt":
        claude_desktop = Path(os.environ.get("APPDATA", h / "AppData/Roaming")) / "Claude/claude_desktop_config.json"
    else:
        claude_desktop = h / ".config/Claude/claude_desktop_config.json"
    return [
        ("Claude Desktop", claude_desktop, "mcpServers", "json"),
        ("Claude Code (user)", h / ".claude.json", "mcpServers", "json"),
        ("Claude Code (project)", project / ".mcp.json", "mcpServers", "json"),
        ("Cursor (user)", h / ".cursor/mcp.json", "mcpServers", "json"),
        ("Cursor (project)", project / ".cursor/mcp.json", "mcpServers", "json"),
        ("VS Code (project)", project / ".vscode/mcp.json", "servers", "json"),
        ("Windsurf", h / ".codeium/windsurf/mcp_config.json", "mcpServers", "json"),
        ("Gemini CLI", h / ".gemini/settings.json", "mcpServers", "json"),
        ("Codex", h / ".codex/config.toml", "mcp_servers", "toml"),
    ]


def guess_client(path: Path) -> tuple[str, str, str]:
    p = str(path).replace("\\", "/")
    if p.endswith(".toml"):
        return "Codex", "mcp_servers", "toml"
    if "/.vscode/" in p:
        return "VS Code", "servers", "json"
    return "custom", "mcpServers", "json"


TRAILING_COMMA = re.compile(r",\s*([}\]])")


def parse_file(client: str, path: Path, key: str, fmt: str) -> ConfigFile:
    cf = ConfigFile(client, path, key, fmt)
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        cf.error = f"cannot read file: {exc}"
        return cf
    try:
        data = tomllib.loads(text) if fmt == "toml" else json.loads(text)
    except json.JSONDecodeError as exc:
        hint = ""
        if TRAILING_COMMA.search(text):
            hint = " (looks like a trailing comma; JSON does not allow them)"
        elif "//" in text or "/*" in text:
            hint = " (comments are not allowed in this JSON file)"
        cf.error = f"invalid JSON at line {exc.lineno} column {exc.colno}: {exc.msg}{hint}"
        return cf
    except tomllib.TOMLDecodeError as exc:
        cf.error = f"invalid TOML: {exc}"
        return cf
    cf.raw = data
    if not isinstance(data, dict):
        cf.error = "top level must be an object"
        return cf
    block = data.get(key)
    if block is None:
        # common mistake: using the other client's key
        other = {"mcpServers": "servers", "servers": "mcpServers", "mcp_servers": "mcpServers"}[key]
        if isinstance(data.get(other), dict):
            cf.error = f"servers are under '{other}' but {client} reads '{key}'"
        return cf
    if not isinstance(block, dict):
        cf.error = f"'{key}' must be an object mapping server names to settings"
        return cf
    for name, spec in block.items():
        cf.servers.append(Server(str(name), spec if isinstance(spec, dict) else {"__invalid__": spec}, client, path))
    return cf


def discover(project: Path | None = None, extra: list[Path] | None = None) -> list[ConfigFile]:
    found = []
    for client, path, key, fmt in candidate_files(project):
        if path.is_file():
            found.append(parse_file(client, path, key, fmt))
    for p in extra or []:
        client, key, fmt = guess_client(Path(p))
        found.append(parse_file(client, Path(p), key, fmt))
    return found
