"""Stop a foreground job when the monitored volume runs low."""

import argparse
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path


MIN_FREE_BYTES = 20_000_000_000
POLL_SECONDS = 1
STOP_GRACE_SECONDS = 2


class DiskGuardError(RuntimeError):
    pass


def check_space(volume):
    if not os.path.ismount(volume):
        raise DiskGuardError(f"{volume} is not mounted")
    free = shutil.disk_usage(volume).free
    if free < MIN_FREE_BYTES:
        raise DiskGuardError(f"{volume} has {free:,} bytes free (minimum {MIN_FREE_BYTES:,})")
    return free


def signal_group(process, sig):
    try:
        os.killpg(process.pid, sig)
    except ProcessLookupError:
        return False
    return True


def stop_group(process):
    if signal_group(process, signal.SIGTERM):
        time.sleep(STOP_GRACE_SECONDS)
        signal_group(process, signal.SIGKILL)
    process.wait()


def cleanup_docker(label):
    try:
        containers = subprocess.check_output(
            ["docker", "ps", "-aq", "--filter", f"label=aicflow.experiment={label}"],
            text=True, timeout=10,
        ).split()
        if containers:
            subprocess.run(["docker", "rm", "-f", *containers], check=True, timeout=20,
                           stdout=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError) as error:
        print(f"aicflow guard: Docker cleanup failed for {label}: {error}", file=sys.stderr)


def guard(command, volume, docker_label=None):
    free = check_space(volume)
    print(f"Monitoring {volume} ({free:,} bytes free)", file=sys.stderr, flush=True)
    process = subprocess.Popen(command, start_new_session=True)
    try:
        while True:
            try:
                status = process.wait(timeout=POLL_SECONDS)
            except subprocess.TimeoutExpired:
                check_space(volume)
                continue
            check_space(volume)
            return status if status >= 0 else 128 - status
    except BaseException:
        stop_group(process)
        raise
    finally:
        if docker_label:
            cleanup_docker(docker_label)


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="aicflow guard",
        description="Monitor F: free space and stop a foreground command below 20 GB.",
    )
    parser.add_argument("--volume", type=Path, default=Path("/mnt/f"))
    parser.add_argument("--docker-label", help="Clean up containers with this aicflow.experiment label")
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    command = args.command
    if command[:1] == ["--"]:
        command = command[1:]
    if not command:
        parser.error("a foreground command is required after --")
    try:
        return guard(command, args.volume, args.docker_label)
    except (DiskGuardError, OSError) as error:
        print(f"aicflow guard: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
