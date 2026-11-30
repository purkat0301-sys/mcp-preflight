"""Static checks for a single MCP server entry."""
from __future__ import annotations

import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

from .configs import ConfigFile, Server


@dataclass
class Issue:
    level: str  # error | warn | info
    client: str
    server: str
    message: str
    path: str


PLACEHOLDER = re.compile(r"(?i)^(<.*>|your[_-]?.*|xxx+|changeme|todo|replace[_-]?me|\.\.\.|)$")
SECRET_KEY = re.compile(r"(?i)(token|secret|password|api[_-]?key|auth)")
ENV_REF = re.compile(r"^\$\{?[A-Za-z_][A-Za-z0-9_]*\}?$|^\$\{(env|input):[^}]+\}$")
KNOWN_KEYS = {"command", "args", "env", "url", "type", "transport", "headers", "cwd", "disabled", "timeout",
              "autoApprove", "alwaysAllow", "envFile", "startup_timeout_sec", "tool_timeout_sec", "enabled",
              "httpUrl", "trust", "includeTools", "excludeTools", "description", "serverUrl", "bearer_token_env_var",
              "env_vars", "enabled_tools", "disabled_tools", "startup_timeout_ms", "http_headers", "env_http_headers"}


def check_file(cf: ConfigFile) -> list[Issue]:
    out: list[Issue] = []
    if cf.error:
        out.append(Issue("error", cf.client, "-", cf.error, str(cf.path)))
    elif not cf.servers:
        out.append(Issue("info", cf.client, "-", "no MCP servers configured", str(cf.path)))
    for s in cf.servers:
        out.extend(check_server(s))
    return out


def resolve_command(cmd: str, cwd: str | None = None) -> str | None:
    if os.path.isabs(cmd) or os.sep in cmd or "/" in cmd:
        p = Path(cwd or ".") / cmd if not os.path.isabs(cmd) else Path(cmd)
        return str(p) if p.exists() else None
    return shutil.which(cmd)


def check_server(s: Server) -> list[Issue]:
    sp = s.spec
    out: list[Issue] = []

    def add(level, msg):
        out.append(Issue(level, s.client, s.name, msg, str(s.path)))

    if "__invalid__" in sp:
        add("error", "server settings must be an object")
        return out
    if sp.get("disabled") is True or sp.get("enabled") is False:
        add("info", "server is disabled")
    url = sp.get("url") or sp.get("httpUrl") or sp.get("serverUrl")
    cmd = sp.get("command")
    if not cmd and not url:
        add("error", "needs either 'command' (stdio) or 'url' (HTTP/SSE)")
    if cmd and url:
        add("warn", "has both 'command' and 'url'; most clients use only one")
    for k in sp:
        if k not in KNOWN_KEYS:
            add("warn", f"unknown setting '{k}' (typo?)")
    if url:
        u = urlparse(str(url))
        if u.scheme not in ("http", "https") or not u.netloc:
            add("error", f"url is not a valid http(s) URL: {url!r}")
        elif u.scheme == "http" and u.hostname not in ("localhost", "127.0.0.1", "::1"):
            add("warn", "plain http to a remote host; use https")
    if cmd:
        if not isinstance(cmd, str):
            add("error", "'command' must be a string")
        else:
            if " " in cmd.strip() and not resolve_command(cmd, sp.get("cwd")):
                add("error", f"'command' contains spaces ({cmd!r}); put arguments in 'args'")
            elif not resolve_command(cmd, sp.get("cwd")):
                add("error", f"command not found on PATH: {cmd!r}")
        args = sp.get("args", [])
        if not isinstance(args, list) or not all(isinstance(a, str) for a in args):
            add("error", "'args' must be a list of strings")
            args = []
        if cmd in ("npx", "npx.cmd") and args and "-y" not in args and "--yes" not in args:
            add("warn", "npx without -y may wait for an install prompt and time out")
        if cmd in ("uvx", "npx", "npx.cmd", "bunx") and not args:
            add("error", f"'{cmd}' needs the package name in 'args'")
        cwd = sp.get("cwd")
        if cwd and not Path(os.path.expanduser(str(cwd))).is_dir():
            add("error", f"cwd does not exist: {cwd}")
    env = sp.get("env", {})
    if not isinstance(env, dict):
        add("error", "'env' must be an object of NAME: value")
        env = {}
    for k, v in env.items():
        if not isinstance(v, str):
            add("error", f"env {k} must be a string (got {type(v).__name__})")
            continue
        if PLACEHOLDER.match(v.strip()):
            add("error", f"env {k} is empty or still a placeholder")
        elif SECRET_KEY.search(k) and not ENV_REF.match(v.strip()) and len(v) >= 12:
            add("warn", f"env {k} holds a literal secret; reference an environment variable instead")
    headers = sp.get("headers", {})
    if isinstance(headers, dict):
        for k, v in headers.items():
            if not isinstance(v, str):
                add("error", f"header {k} must be a string (got {type(v).__name__})")
                continue
            if k.lower() == "authorization":
                if not re.search(r"\$\{", v) and len(v) > 20:
                    add("warn", "Authorization header holds a literal token; reference an environment variable instead")
                m = re.match(r"^\s*([A-Za-z][A-Za-z0-9_-]*)(?:\s+(.*))?$", v)
                credential = (m.group(2) or "").strip() if m else ""
                if PLACEHOLDER.match(v.strip()) or (m and m.group(1).lower() == "bearer"
                                                     and (PLACEHOLDER.match(credential) or credential.lower() == "token")):
                    add("error", "Authorization header is empty or still a placeholder")
                elif not m or not credential:
                    add("warn", "Authorization header has no scheme; most servers expect 'Bearer <token>'")
    elif headers is not None:
        add("error", "'headers' must be an object of Name: value")
    return out


def cross_client(files: list[ConfigFile]) -> list[Issue]:
    """Same server name defined differently in different clients."""
    seen: dict[str, Server] = {}
    out = []
    for cf in files:
        for s in cf.servers:
            prev = seen.get(s.name)
            if prev and prev.client != s.client:
                a = (prev.spec.get("command"), prev.spec.get("args"), prev.spec.get("url"))
                b = (s.spec.get("command"), s.spec.get("args"), s.spec.get("url"))
                if a != b:
                    out.append(Issue("info", s.client, s.name,
                                     f"defined differently in {prev.client}; clients may behave differently", str(s.path)))
            seen.setdefault(s.name, s)
    return out
