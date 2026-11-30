# Changelog

## Unreleased

## 0.2.0 - 2026-11-30

### Added
- `--probe` now covers remote servers: Streamable HTTP (POST with JSON or `text/event-stream` replies, `Mcp-Session-Id` and `MCP-Protocol-Version` headers) and the older HTTP+SSE transport (GET event stream, `endpoint` event, POST to the message endpoint). The transport comes from `type` / `transport`, a URL ending in `/sse`, or a fallback to SSE when POST answers 404/405 and no type is set. The SSE endpoint must be on the same host.
- Auth: headers from `headers`, Codex `http_headers`, `env_http_headers` and `bearer_token_env_var`, with `${VAR}`, `$VAR` and `${env:VAR}` expanded. 401/403 messages say whether no Authorization header is configured, a header variable is not set, or the token was rejected, and name the scheme in `WWW-Authenticate` (header values are never printed).
- Static checks: empty or placeholder Authorization values (error), Authorization without a scheme (warning), non-string header values and non-object `headers` (error).
- `examples/demo_http_server.py` (Streamable HTTP, SSE, optional bearer token) and `tests/test_http_probe.py` (16 tests). CI probes the demo over HTTP and SSE.

### Changed
- The probe's `clientInfo.version` now reports the real package version.
- CI: GitHub Actions are pinned to commit SHAs, and third-party Python packages are installed with `constraints-ci.txt` (exact versions, regenerated with `uv pip compile`). No code change.

## 0.1.0 - 2026-11-29

### Added
- Discovery of 9 MCP config locations (Claude Desktop, Claude Code, Cursor, VS Code, Windsurf, Gemini CLI, Codex).
- JSON/TOML parsing with trailing-comma and comment hints; wrong top-level key detection.
- Static server checks (command, args, env, cwd, url, unknown keys, placeholders, literal secrets).
- `--probe`: stdio handshake (initialize, tools/list) with timeout, crash and stdout-noise detection.
- Cross-client difference report, `--json`, `--locations`, `--config`, `--only`.
- Demo stdio server and 17 tests.
