"""Container health check by role (stdlib only).

api: GET /api/v1/healthz must answer 200. worker with `--deep`: this container's Celery node answers
`inspect ping` (slow: imports the app, so only for compose/ECS checks with a long interval).
Otherwise beat/migrate/worker are alive while their main process is (the orchestrator watches it).
"""

import os
import socket
import subprocess
import sys
import urllib.request


def _role() -> str:
    """EXIMFLOW_ROLE if set, else the entrypoint's first argument (PID 1 is tini)."""
    if role := os.environ.get("EXIMFLOW_ROLE"):
        return role
    try:
        with open("/proc/1/cmdline", "rb") as f:
            argv = [a.decode() for a in f.read().split(b"\0") if a]
    except OSError:
        return "api"
    for i, arg in enumerate(argv):
        if arg.endswith("eximflow-entrypoint"):
            return argv[i + 1] if i + 1 < len(argv) else "api"
    return "api"


def _worker_ping() -> int:
    queues = os.environ.get("CELERY_QUEUES", "default,ingest,ai_fast,ai_heavy,integrations")
    node = f"{queues.replace(',', '-')}@{socket.gethostname()}"
    cmd = [
        "celery",
        "-A",
        "app.workers.celery_app",
        "inspect",
        "ping",
        "-d",
        node,
        "--timeout",
        "10",
    ]
    result = subprocess.run(cmd, capture_output=True, timeout=25, check=False)  # noqa: S603
    return 0 if result.returncode == 0 else 1


def main() -> int:
    role = _role()
    if role == "worker" and "--deep" in sys.argv:
        return _worker_ping()
    if role != "api":
        return 0
    port = os.environ.get("PORT", "8000")
    prefix = os.environ.get("API_V1_PREFIX", "/api/v1")
    url = f"http://127.0.0.1:{port}{prefix}/healthz"
    try:
        with urllib.request.urlopen(url, timeout=4) as resp:
            return 0 if resp.status == 200 else 1
    except OSError:
        return 1


if __name__ == "__main__":
    sys.exit(main())
