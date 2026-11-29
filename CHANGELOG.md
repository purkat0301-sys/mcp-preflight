# Changelog

## Unreleased

### Changed
- CI: GitHub Actions are pinned to commit SHAs, and third-party Python packages are installed with `constraints-ci.txt` (exact versions, regenerated with `uv pip compile`). No code change.

## 0.1.0 - 2026-11-29

### Added
- Discovery of 9 MCP config locations (Claude Desktop, Claude Code, Cursor, VS Code, Windsurf, Gemini CLI, Codex).
- JSON/TOML parsing with trailing-comma and comment hints; wrong top-level key detection.
- Static server checks (command, args, env, cwd, url, unknown keys, placeholders, literal secrets).
- `--probe`: stdio handshake (initialize, tools/list) with timeout, crash and stdout-noise detection.
- Cross-client difference report, `--json`, `--locations`, `--config`, `--only`.
- Demo stdio server and 17 tests.
