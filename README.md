> **Your MCP server shows a red dot, "0 tools", or just never appears? Start here.**
> One command checks every MCP config on your machine and actually starts each server to prove it works.

<div align="center">

# mcp-preflight

**Preflight checks for MCP servers across Claude Desktop, Claude Code, Cursor, VS Code, Windsurf, Gemini CLI and Codex.**

[![CI](https://github.com/purkat0301-sys/mcp-preflight/actions/workflows/ci.yml/badge.svg)](https://github.com/purkat0301-sys/mcp-preflight/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-3776AB.svg)](pyproject.toml)

<img src="docs/demo.png" alt="mcp-preflight checking a broken config and probing a server" width="900">

<sub>Real output of <code>mcp-preflight --config examples/broken_mcp.json --only --probe</code> on the example file in this repo.</sub>

</div>

---

## Why

Every MCP client has its own config file, its own top-level key and its own way of failing quietly.
Most broken setups come down to a handful of mistakes:

- a trailing comma or a `//` comment in a JSON file
- `mcpServers` in a VS Code file (which wants `servers`), or the other way round
- `"command": "node /path/index.js"` instead of putting the path in `args`
- `npx` without `-y`, so the server waits for an install prompt that nobody answers
- an API key still set to `<your-token>`
- a server that prints a banner to **stdout** and breaks the JSON-RPC stream

`mcp-preflight` finds these in seconds, tells you the exact file, and with `--probe` starts the server and runs the real MCP handshake.

## Features

- 🔎 **Auto-discovery** of 9 config locations: Claude Desktop, Claude Code (user and project), Cursor (user and project), VS Code, Windsurf, Gemini CLI, Codex (`config.toml`)
- 🧩 **Parse errors with hints**: line and column, plus "trailing comma" / "comments not allowed" explanations
- 🧪 **Static checks**: missing command or url, command not on PATH, spaces in command, bad `args` / `env` types, missing `cwd`, unknown keys (catches typos like `comand`), invalid or plain-http URLs
- 🔐 **Secret hygiene**: placeholders left in `env`, literal tokens in `env` or `Authorization` headers (values are never printed)
- 🚀 **Live probe** (`--probe`): starts each stdio server, sends `initialize` and `tools/list`, reports startup time, server name and tool count; shows the last stderr line when it crashes, and detects non-JSON on stdout and timeouts
- 🌐 **Remote servers too**: `--probe` connects to Streamable HTTP and older HTTP+SSE servers (picked from `type`, a `/sse` URL, or a fallback to SSE when POST answers 404/405), follows the session id, and accepts JSON or event-stream replies
- 🔑 **Auth header checks**: `${VAR}` / `${env:VAR}` in `headers`, plus Codex `http_headers`, `env_http_headers` and `bearer_token_env_var`, are expanded as a client would. A 401/403 says why: no Authorization header configured, header variable not set in this shell, or token rejected, plus the auth scheme the server asks for. Static checks flag an empty or placeholder Authorization value and one without a scheme such as `Bearer`
- 🔁 **Cross-client diff**: the same server name configured differently in two clients
- 🤖 **`--json`** output and exit code `1` on errors, for scripts and CI
- 🪶 Pure Python standard library (plus `tomli` on Python 3.10)

## Quick start

```bash
pip install git+https://github.com/purkat0301-sys/mcp-preflight
mcp-preflight            # check every config it can find
mcp-preflight --probe    # ...and start each server for real
```

Use `--locations` to see every path it looks at, and `--config path/to/file.json` to add your own.

## How it works

```mermaid
flowchart LR
    A[known config paths<br/>+ --config files] --> B[parse JSON / TOML<br/>with friendly errors]
    B --> C[per-server static checks]
    B --> D[cross-client comparison]
    C --> E{--probe?}
    E -- yes --> F[spawn stdio server or connect over HTTP / SSE<br/>initialize → initialized → tools/list]
    E -- no --> G[report]
    F --> G[report: text or JSON, exit code]
```

| Client | File | Servers key |
|---|---|---|
| Claude Desktop | `claude_desktop_config.json` (per-OS app data folder) | `mcpServers` |
| Claude Code | `~/.claude.json`, project `.mcp.json` | `mcpServers` |
| Cursor | `~/.cursor/mcp.json`, project `.cursor/mcp.json` | `mcpServers` |
| VS Code | project `.vscode/mcp.json` | `servers` |
| Windsurf | `~/.codeium/windsurf/mcp_config.json` | `mcpServers` |
| Gemini CLI | `~/.gemini/settings.json` | `mcpServers` |
| Codex | `~/.codex/config.toml` | `[mcp_servers.<name>]` |

## Compared with similar tools

Inspired by [realwigu/mcp-doctor](https://github.com/realwigu/mcp-doctor) and [Uky0Yang/mcp-server-doctor](https://github.com/Uky0Yang/mcp-server-doctor) (both MIT). The code here is written from scratch.
The official [MCP Inspector](https://github.com/modelcontextprotocol/inspector) is the right tool to explore one server interactively; `mcp-preflight` is for checking *all* of your configs at once.

| | mcp-preflight | mcp-doctor (realwigu) | MCP Inspector |
|---|---|---|---|
| Runtime | Python | Node.js | Node.js, web UI |
| Scans every client config at once | ✅ 9 locations incl. Codex TOML | ✅ | ❌ one server at a time |
| JSON error hints (trailing comma, comments) | ✅ | see project | ❌ |
| Live handshake + tool count | ✅ | see project | ✅ interactive |
| Detects stdout noise breaking JSON-RPC | ✅ | see project | see project |
| Cross-client differences | ✅ | see project | ❌ |
| Call tools interactively | ❌ | see project | ✅ |

"see project" means we did not verify it; check their README.

## FAQ

**Does `--probe` run code?** Yes: it starts exactly the commands in your config, as your client would. Without `--probe` nothing is executed.

**Will it print my API keys?** No. It only says that a value looks like a placeholder or a literal secret.

**Does it change my config files?** No, it is read-only. A `--fix` mode for trailing commas and `npx -y` is on the roadmap.

**What about HTTP / SSE servers?** Since v0.2, `--probe` connects to them, runs the same handshake and explains 401/403 answers without printing header values. It was tried against servers built with the official MCP Python SDK (version 2.3.0, `streamable-http` and `sse` transports) and the demo in `examples/demo_http_server.py`. OAuth login flows are not performed: a server that needs an OAuth sign-in is reported as `HTTP 401` with the scheme it asks for.

## Limitations

- Project-scoped servers stored inside `~/.claude.json` (`projects.<path>.mcpServers`) are not read yet.
- `--probe` against a remote server sends real requests to that URL with your configured headers; without `--probe` nothing is contacted.
- Windows paths are supported in discovery but CI runs on Linux only.
- Not published on PyPI yet; install from GitHub.

## Roadmap

See [ROADMAP.md](ROADMAP.md): `--fix`, per-project Claude Code servers, Windows and macOS CI.

## Related tools

By the same author: [agent-skill-lint](https://github.com/purkat0301-sys/agent-skill-lint) (lint `SKILL.md` folders) ·
[invoice-pdf-extractor](https://github.com/purkat0301-sys/invoice-pdf-extractor) ·
[recon-kit](https://github.com/purkat0301-sys/recon-kit)

## Contributing

Issues and pull requests are welcome. `pip install -e '.[dev]' && pytest`. A new client location goes in `configs.py` with a test in `tests/`.

## License

[MIT](LICENSE)
