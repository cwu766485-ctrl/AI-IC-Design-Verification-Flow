"""Two cold builds per arm on the three registered public development tasks."""
from unittest.mock import patch

from tools.efficient import preflight, trial
from tools.final_trial.launch import CLIENT, PROMPT, Gateway, build, delivery
from tools.phase17_cd import REPO, sha


def source():
    paths = {path for folder in ("efficient", "final_trial")
             for path in (REPO / "tools" / folder).glob("*.py")}
    paths.update(REPO / "tools" / name for name in ("phase17_paging.py", "phase17_audit.py", "phase17_cd.py",
                                                       "phase18_verdict.py"))
    return {p.relative_to(REPO).as_posix(): sha(p) for p in sorted(paths)}


def verify(*args):
    with patch.multiple(trial, source=source, CLIENT=CLIENT, PROMPT=PROMPT):
        trial.verify_probe(*args)


def main():
    with (delivery(), patch.multiple(preflight, CLIENT=CLIENT, PROMPT=PROMPT, build=build,
                                     Gateway=Gateway, source=source)):
        return preflight.main()


if __name__ == "__main__":
    main()
