import json
import sys
from pathlib import Path

import pytest

from mcp_preflight.checks import check_file, check_server, cross_client
from mcp_preflight.cli import main
from mcp_preflight.configs import Server, discover, parse_file
from mcp_preflight.probe import probe_stdio

ROOT = Path(__file__).resolve().parents[1]
DEMO = str(ROOT / "examples" / "demo_server.py")


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("MCP_PREFLIGHT_HOME", str(h))
    return h


def write(p: Path, data):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
    return p


def msgs(issues):
    return " | ".join(f"{i.level}:{i.message}" for i in issues)


def srv(spec, name="s"):
    return Server(name, spec, "test", Path("x.json"))


def test_discover_cursor_vscode_codex(home, tmp_path):
    proj = tmp_path / "proj"
    write(home / ".cursor/mcp.json", {"mcpServers": {"a": {"command": sys.executable}}})
    write(proj / ".vscode/mcp.json", {"servers": {"b": {"type": "stdio", "command": sys.executable}}})
    write(home / ".codex/config.toml", '[mcp_servers.c]\ncommand = "python3"\nargs = ["-V"]\n')
    files = discover(proj)
    names = {f.client: [s.name for s in f.servers] for f in files}
    assert names["Cursor (user)"] == ["a"] and names["VS Code (project)"] == ["b"] and names["Codex"] == ["c"]


def test_trailing_comma_hint(tmp_path):
    p = write(tmp_path / "m.json", '{"mcpServers": {"a": {"command": "x",}}}')
    cf = parse_file("custom", p, "mcpServers", "json")
    assert "trailing comma" in cf.error


def test_comment_hint(tmp_path):
    p = write(tmp_path / "m.json", '{\n // note\n "mcpServers": {}}')
    assert "comments" in parse_file("custom", p, "mcpServers", "json").error


def test_wrong_top_level_key(tmp_path):
    p = write(tmp_path / ".vscode/mcp.json", {"mcpServers": {"a": {"command": "x"}}})
    cf = parse_file("VS Code", p, "servers", "json")
    assert "under 'mcpServers'" in cf.error


def test_missing_command_and_url():
    assert "needs either" in msgs(check_server(srv({})))


def test_command_not_found_and_spaces():
    assert "not found on PATH" in msgs(check_server(srv({"command": "definitely-not-a-real-binary-xyz"})))
    assert "contains spaces" in msgs(check_server(srv({"command": "node /opt/x/index.js"})))


def test_npx_rules():
    m = msgs(check_server(srv({"command": "npx", "args": ["@scope/pkg"]})))
    assert "without -y" in m
    assert "needs the package" in msgs(check_server(srv({"command": "npx", "args": []})))


def test_env_placeholder_literal_secret_and_types():
    m = msgs(check_server(srv({"command": sys.executable, "env": {
        "API_KEY": "<your-key>", "GITHUB_TOKEN": "not-a-real-token-1234567890", "PORT": 8080, "SAFE_TOKEN": "${TOKEN}"}})))
    assert "placeholder" in m and "literal secret" in m and "must be a string" in m
    assert "SAFE_TOKEN" not in m


def test_url_checks():
    assert "not a valid" in msgs(check_server(srv({"url": "htps://x"})))
    assert "plain http" in msgs(check_server(srv({"url": "http://example.com/mcp"})))
    assert check_server(srv({"url": "http://localhost:3000/mcp"})) == []
    assert check_server(srv({"url": "https://example.com/mcp"})) == []


def test_unknown_key_typo():
    assert "unknown setting 'comand'" in msgs(check_server(srv({"url": "https://a.b", "comand": "x"})))


def test_bad_args_and_cwd(tmp_path):
    m = msgs(check_server(srv({"command": sys.executable, "args": "-V", "cwd": str(tmp_path / "nope")})))
    assert "'args' must be a list" in m and "cwd does not exist" in m


def test_cross_client_difference(home, tmp_path):
    write(home / ".cursor/mcp.json", {"mcpServers": {"gh": {"command": "a"}}})
    write(home / ".gemini/settings.json", {"mcpServers": {"gh": {"command": "b"}}})
    files = discover(tmp_path)
    assert "defined differently" in msgs(cross_client(files))


def test_probe_ok():
    r = probe_stdio(sys.executable, [DEMO], timeout=10)
    assert r.ok, r.error
    assert r.tools == ["add", "echo"] and r.server_name == "demo-server"


def test_probe_crash_and_noise(tmp_path):
    crash = write(tmp_path / "crash.py", "import sys; sys.stderr.write('boom: missing API key\\n'); sys.exit(3)")
    r = probe_stdio(sys.executable, [str(crash)], timeout=5)
    assert not r.ok and "exited" in r.error and "boom" in r.stderr_tail
    noisy = write(tmp_path / "noisy.py", "import sys\nprint('Server starting...', flush=True)\nsys.stdin.read()")
    r2 = probe_stdio(sys.executable, [str(noisy)], timeout=5)
    assert not r2.ok and "non-JSON" in r2.error


def test_probe_timeout(tmp_path):
    hang = write(tmp_path / "hang.py", "import sys\nsys.stdin.read()")
    r = probe_stdio(sys.executable, [str(hang)], timeout=1)
    assert not r.ok and "no response" in r.error


def test_cli_end_to_end(home, tmp_path, capsys):
    cfg = write(tmp_path / "proj/.mcp.json", {"mcpServers": {
        "demo": {"command": sys.executable, "args": [DEMO]},
        "bad": {"command": "definitely-not-a-real-binary-xyz"}}})
    rc = main(["--project", str(tmp_path / "proj"), "--probe", "--json"])
    data = json.loads(capsys.readouterr().out)
    assert rc == 1
    assert data["probes"][0]["ok"] and data["probes"][0]["tools"] == ["add", "echo"]
    assert any("not found" in i["message"] for i in data["issues"])
    write(cfg, {"mcpServers": {"demo": {"command": sys.executable, "args": [DEMO]}}})
    assert main(["--project", str(tmp_path / "proj"), "--probe"]) == 0
    assert "2 tools" in capsys.readouterr().out


def test_cli_only_and_locations(home, tmp_path, capsys):
    p = write(tmp_path / "x.json", {"mcpServers": {}})
    assert main(["--config", str(p), "--only"]) == 0
    assert "no MCP servers configured" in capsys.readouterr().out
    assert main(["--locations"]) == 0
    assert "Codex" in capsys.readouterr().out
