"""Local subscription-backed Codex CLI adapter."""
import os
import subprocess
from pathlib import Path


def discover_codex():
    import shutil
    found = shutil.which("codex")
    candidates = [Path(found)] if found else []
    candidates += sorted(Path.home().glob(
        ".vscode-server/extensions/openai.chatgpt-*/bin/linux-*/codex"), reverse=True)
    for executable in candidates:
        if executable.is_file() and os.access(executable, os.X_OK):
            return executable.resolve()
    raise FileNotFoundError("Codex CLI unavailable")


def codex_version(cli):
    return subprocess.check_output([str(cli), "--version"], text=True, timeout=10).strip()


def login_is_chatgpt(cli, env):
    result = subprocess.run([str(cli), "login", "status"], env=env,
                            capture_output=True, text=True, timeout=20)
    return result.returncode == 0 and "logged in using chatgpt" in (
        result.stdout + result.stderr).lower()


def command(cli, workspace, model, effort, prompt):
    return [str(cli), "exec", "--ephemeral", "--skip-git-repo-check",
            "--ignore-rules", "--json", "--color", "never", "-C", str(workspace),
            "-m", model, "-c", f'model_reasoning_effort="{effort}"', prompt]
