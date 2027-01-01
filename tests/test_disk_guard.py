import signal
import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

from runtime import disk_guard


def test_threshold_and_unmounted_volume(monkeypatch):
    volume = Path("/mnt/f")
    monkeypatch.setattr(disk_guard.os.path, "ismount", lambda path: True)
    usage = Mock(return_value=Mock(free=disk_guard.MIN_FREE_BYTES))
    monkeypatch.setattr(disk_guard.shutil, "disk_usage", usage)
    assert disk_guard.check_space(volume) == disk_guard.MIN_FREE_BYTES

    usage.return_value.free -= 1
    with pytest.raises(disk_guard.DiskGuardError, match="minimum"):
        disk_guard.check_space(volume)

    monkeypatch.setattr(disk_guard.os.path, "ismount", lambda path: False)
    with pytest.raises(disk_guard.DiskGuardError, match="not mounted"):
        disk_guard.check_space(volume)


def test_running_job_stops_when_disk_crosses_floor(monkeypatch):
    process = Mock(pid=123)
    process.wait.side_effect = [subprocess.TimeoutExpired("sim", 1), -signal.SIGTERM]
    start = Mock(return_value=process)
    monkeypatch.setattr(disk_guard.subprocess, "Popen", start)
    check = Mock(side_effect=[disk_guard.MIN_FREE_BYTES, disk_guard.DiskGuardError("low")])
    monkeypatch.setattr(disk_guard, "check_space", check)
    send_signal = Mock(side_effect=[None, ProcessLookupError])
    monkeypatch.setattr(disk_guard.os, "killpg", send_signal)
    monkeypatch.setattr(disk_guard, "STOP_GRACE_SECONDS", 0)

    with pytest.raises(disk_guard.DiskGuardError, match="low"):
        disk_guard.guard([sys.executable], Path("/mnt/f"))

    start.assert_called_once_with([sys.executable], start_new_session=True)
    assert [call.args for call in send_signal.call_args_list] == [
        (123, signal.SIGTERM),
        (123, signal.SIGKILL),
    ]


def test_docker_cleanup_targets_only_matching_experiment(monkeypatch):
    lookup = Mock(return_value="container1\ncontainer2\n")
    remove = Mock()
    monkeypatch.setattr(disk_guard.subprocess, "check_output", lookup)
    monkeypatch.setattr(disk_guard.subprocess, "run", remove)

    disk_guard.cleanup_docker("ibex-pr-54")

    assert lookup.call_args.args[0] == [
        "docker", "ps", "-aq", "--filter", "label=aicflow.experiment=ibex-pr-54"
    ]
    assert remove.call_args.args[0] == ["docker", "rm", "-f", "container1", "container2"]
