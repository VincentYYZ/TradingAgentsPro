"""Start the local factor dashboard when the main API starts."""
from __future__ import annotations

import fcntl
import http.client
import json
import logging
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _is_factor_service(port: int) -> bool:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=1)
    try:
        conn.request("GET", "/healthz")
        response = conn.getresponse()
        return response.status == 200 and json.loads(response.read(4096)).get("service") == "factor-model"
    except (OSError, ValueError, AttributeError, http.client.HTTPException):
        return False
    finally:
        conn.close()


def _port_available(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(("0.0.0.0", port))
        except OSError:
            return False
        return True


def ensure_factor_service(
    port: int = 8010,
    *,
    root: Path = PROJECT_ROOT,
    log_path: Path | None = None,
    startup_timeout: float = 20,
) -> subprocess.Popen | None:
    """Reuse a healthy server, or start one without taking ownership of existing processes."""
    lock_path = Path(tempfile.gettempdir()) / f"tradingagents-factor-{port}.lock"
    try:
        # The child inherits the lock, so a slow startup cannot spawn duplicates.
        with lock_path.open("a") as lock:
            deadline = time.monotonic() + startup_timeout
            while True:
                if _is_factor_service(port):
                    logger.info("Factor dashboard already running on port %s.", port)
                    return None
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        logger.error("Factor dashboard is still starting on port %s.", port)
                        return None
                    time.sleep(0.2)
            if _is_factor_service(port):
                logger.info("Factor dashboard already running on port %s.", port)
                return None
            if not _port_available(port):
                logger.error("Port %s is occupied, but is not a healthy factor dashboard.", port)
                return None
            log_path = log_path or Path(tempfile.gettempdir()) / "factor_8010.log"
            with log_path.open("a") as log:
                process = subprocess.Popen(
                    [
                        sys.executable, "-m", "uvicorn", "factor_model_service:app",
                        "--app-dir", str(root / "scripts"), "--host", "0.0.0.0", "--port", str(port),
                    ],
                    cwd=str(root),
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                    pass_fds=(lock.fileno(),),
                )
            # Reap the child if it ever exits, while allowing it to outlive the API.
            threading.Thread(target=process.wait, daemon=True).start()
            deadline = time.monotonic() + startup_timeout
            while time.monotonic() < deadline:
                if _is_factor_service(port):
                    logger.info("Started factor dashboard on port %s (PID %s).", port, process.pid)
                    return process
                if process.poll() is not None:
                    logger.error("Factor dashboard exited during startup; see %s.", log_path)
                    return None
                time.sleep(0.2)
            logger.error("Factor dashboard did not become healthy within %ss; see %s.", startup_timeout, log_path)
            return process
    except OSError:
        logger.exception("Could not start factor dashboard on port %s.", port)
        return None
