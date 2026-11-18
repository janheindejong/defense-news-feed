"""Start pipeline jobs from the admin site, in the background.

Each job runs `run_pipeline.py` as a detached subprocess, wrapped in
`flock data/.pipeline.lock` like the systemd services, so it waits for a running
collection or weekly run instead of running alongside it. Output goes to
data/logs/admin-<job>-<timestamp>.log; progress shows in the runs table.

There is deliberately no job that emails the recipient list. The test send goes
only to ADMIN_EMAIL from .env, never to an address from the browser.
"""

import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from app.db import ROOT

LOG_DIR = ROOT / "data" / "logs"
LOCK_FILE = ROOT / "data" / ".pipeline.lock"
KEEP_LOGS = 30


class JobError(RuntimeError):
    pass


@dataclass(frozen=True)
class Started:
    name: str
    pid: int
    log: Path


def admin_email() -> str | None:
    return os.environ.get("ADMIN_EMAIL") or None


def pipeline_args(job: str, topic: str | None = None) -> list[str]:
    """The run_pipeline.py arguments of each job the admin site can start."""
    if job == "collect":
        return ["daily"]
    if topic is None:
        raise JobError(f"job {job} needs a topic")
    if job == "dry-run":
        # Writes (or replaces) the topic's unsent draft and the preview file; sends nothing.
        return ["weekly", "--dry-run", "--topic", topic]
    if job == "test-send":
        to = admin_email()
        if not to:
            raise JobError("ADMIN_EMAIL is not set in .env")
        return ["--stage", "email", "--topic", topic, "--to", to]
    raise JobError(f"unknown job {job}")


def start(job: str, topic: str | None = None) -> Started:
    args = pipeline_args(job, topic)
    flock = shutil.which("flock")
    if not flock:
        raise JobError("flock not found (util-linux)")

    LOG_DIR.mkdir(parents=True, exist_ok=True)
    name = f"admin-{job}{'-' + topic if topic else ''}-{datetime.now():%Y%m%d-%H%M%S}.log"
    log_path = LOG_DIR / name
    with open(log_path, "w", encoding="utf-8") as log:
        log.write(f"$ run_pipeline.py {' '.join(args)}\n")
        log.flush()
        process = subprocess.Popen(
            [flock, str(LOCK_FILE), sys.executable, str(ROOT / "run_pipeline.py"), *args],
            cwd=ROOT,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,  # keeps running if the web server restarts
        )
    prune_logs()
    return Started(name, process.pid, log_path)


def recent_logs(limit: int = 8) -> list[Path]:
    if not LOG_DIR.exists():
        return []
    return sorted(LOG_DIR.glob("admin-*.log"), key=lambda p: p.stat().st_mtime, reverse=True)[:limit]


def read_log(name: str, tail_bytes: int = 20000) -> str:
    path = LOG_DIR / name
    if path.parent != LOG_DIR or not name.startswith("admin-") or not path.is_file():
        raise FileNotFoundError(name)
    data = path.read_bytes()[-tail_bytes:]
    return data.decode("utf-8", errors="replace")


def prune_logs() -> None:
    for old in recent_logs(limit=10_000)[KEEP_LOGS:]:
        old.unlink(missing_ok=True)
