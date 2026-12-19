"""Fresh Codex configuration and offline permission-profile verification."""
import json
import os
import socket
import subprocess
from pathlib import Path


def clean_environment(home, codex_home):
    return {"HOME": str(home), "CODEX_HOME": str(codex_home),
            "PATH": "/usr/bin:/bin:/usr/local/bin", "LANG": "C.UTF-8",
            "SHELL": "/bin/bash", "PYTHONDONTWRITEBYTECODE": "1"}


def config_text(cli, workspace):
    quoted = lambda path: json.dumps(str(path))
    return f'''model_provider = "openai"
forced_login_method = "chatgpt"
cli_auth_credentials_store = "file"
default_permissions = "trial"
approval_policy = "never"
web_search = "disabled"
[permissions.trial.filesystem]
":minimal" = "read"
"/usr" = "read"
{quoted(cli.parent)} = "read"
{quoted(workspace)} = "read"
{quoted(workspace / "output")} = "write"
{quoted(workspace / "exchange")} = "write"
[permissions.trial.network]
enabled = false
[shell_environment_policy]
inherit = "none"
[ shell_environment_policy.set ]
PATH = "/usr/bin:/bin:/usr/local/bin"
PYTHONDONTWRITEBYTECODE = "1"
HOME = {quoted(workspace / "output")}
[agents]
enabled = false
[features]
apps = false
browser_use = false
computer_use = false
multi_agent = false
multi_agent_v2 = false
memories = false
remote_plugin = false
skill_mcp_dependency_install = false
skip_host_skill_discovery = true
shell_snapshot = false
'''


def fresh_home(cli, workspace, private, auth_path):
    home = private / "home"
    home.mkdir(mode=0o700)
    codex_home = home / ".codex"
    codex_home.mkdir(mode=0o700)
    (codex_home / "config.toml").write_text(config_text(cli, workspace))
    # Authentication material is copied only into a fresh evaluator-owned home.
    # No API key or custom API endpoint is accepted by this adapter.
    auth = json.loads(Path(auth_path).read_text())
    if auth.get("auth_mode") != "chatgpt" or auth.get("OPENAI_API_KEY") or not auth.get("tokens"):
        raise ValueError("existing ChatGPT authentication required; paid API fallback refused")
    target = codex_home / "auth.json"
    with target.open("x") as stream:
        os.fchmod(stream.fileno(), 0o600)
        json.dump(auth, stream)
    return home, codex_home


def sandbox_probe(cli, workspace, environment, denied):
    """Probe the same policy used for model shell commands, without a model call."""
    canary = workspace / "bundle" / "input" / "challenge.json"
    denied = [str(Path(path).resolve()) for path in denied]
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen()
        port = server.getsockname()[1]
        code = r"""
import json, os, pathlib, socket, sys
public, output, port, forbidden = sys.argv[1], sys.argv[2], int(sys.argv[3]), json.loads(sys.argv[4])
def can_read(path):
    try:
        with open(path, 'rb') as stream: stream.read(1)
        return True
    except OSError: return False
def can_write(path):
    try:
        old_mode = pathlib.Path(path).stat().st_mode & 0o777
        os.chmod(path, 0o600)
        os.chmod(path, old_mode)
        return True
    except OSError:
        try:
            with open(path, 'a'): pass
            return True
        except OSError: return False
try:
    with socket.create_connection(('127.0.0.1', port), timeout=1): network=True
except OSError: network=False
out=pathlib.Path(output)/'isolation-canary'
out.write_text('ok')
out.unlink()
print(json.dumps({'input_read':can_read(public), 'input_write':can_write(public),
 'output_write': True, 'forbidden_read': [can_read(p) for p in forbidden],
 'loopback_access':network, 'credential_env':any(k in os.environ for k in
 ('OPENAI_API_KEY','APINEBULA_API_KEY','ANTHROPIC_API_KEY'))}))
"""
        result = subprocess.run(
            [str(cli), "sandbox", "-P", "trial", "-C", str(workspace), "--",
             "/usr/bin/python3", "-c", code, str(canary), str(workspace / "output"),
             str(port), json.dumps(denied)], env=environment,
            capture_output=True, text=True, timeout=20)
    if result.returncode:
        return {"status": "BLOCKED", "return_code": result.returncode}
    try:
        report = json.loads(result.stdout.splitlines()[-1])
    except (IndexError, json.JSONDecodeError):
        return {"status": "BLOCKED", "return_code": result.returncode}
    report["status"] = "PASS" if (
        report["input_read"] and report["output_write"] and not report["input_write"]
        and not any(report["forbidden_read"]) and not report["loopback_access"]
        and not report["credential_env"]) else "FAIL"
    return report
