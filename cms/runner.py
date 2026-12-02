"""Execution of external commands (docker, qemu-img, qemu-system-*).

Every command goes through this module so that:

* failures are turned into a single exception type (:class:`CommandError`)
  with a readable message instead of raw tracebacks;
* a bounded history of executed commands is kept. The web UI shows it in its
  console panel so the user can see exactly which command each action ran.

Commands are always passed as argument lists (never through a shell), so user
input cannot be interpreted as shell syntax.
"""

from __future__ import annotations

import shlex
import shutil
import subprocess
import threading
import time
from collections import deque
from dataclasses import asdict, dataclass, field

HISTORY_SIZE = 200
OUTPUT_TAIL = 4000  # characters of output kept per history entry


class CommandError(Exception):
    """An external command could not run or exited with a non-zero status."""

    def __init__(self, message: str, command: str | None = None, returncode: int | None = None):
        super().__init__(message)
        self.message = message
        self.command = command
        self.returncode = returncode


@dataclass
class HistoryEntry:
    id: int
    command: str
    started_at: float
    duration: float
    returncode: int | None
    ok: bool
    output: str = field(default="")


_history: deque[HistoryEntry] = deque(maxlen=HISTORY_SIZE)
_lock = threading.Lock()
_counter = 0


def _record(command: str, started: float, returncode: int | None, ok: bool, output: str) -> None:
    global _counter
    with _lock:
        _counter += 1
        _history.append(
            HistoryEntry(
                id=_counter,
                command=command,
                started_at=started,
                duration=round(time.time() - started, 3),
                returncode=returncode,
                ok=ok,
                output=output[-OUTPUT_TAIL:],
            )
        )


def history(since: int = 0) -> list[dict]:
    """Return history entries with an id greater than ``since`` (oldest first)."""
    with _lock:
        return [asdict(e) for e in _history if e.id > since]


def clear_history() -> None:
    with _lock:
        _history.clear()


def which(tool: str) -> str | None:
    """Full path of ``tool`` if it is installed, otherwise ``None``."""
    return shutil.which(tool)


def run(
    cmd: list[str],
    *,
    timeout: float = 120,
    check: bool = True,
    input_text: str | None = None,
) -> subprocess.CompletedProcess:
    """Run ``cmd`` and wait for it to finish.

    Raises :class:`CommandError` when the program is missing, times out, or
    (with ``check=True``) exits with a non-zero status.
    """
    printable = shlex.join(cmd)
    started = time.time()
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            input=input_text,
        )
    except FileNotFoundError:
        msg = f"'{cmd[0]}' is not installed or is not on your PATH."
        _record(printable, started, None, False, msg)
        raise CommandError(msg, printable) from None
    except subprocess.TimeoutExpired:
        msg = f"The command did not finish within {int(timeout)} seconds and was stopped."
        _record(printable, started, None, False, msg)
        raise CommandError(msg, printable) from None

    combined = (proc.stdout or "") + (proc.stderr or "")
    ok = proc.returncode == 0
    _record(printable, started, proc.returncode, ok, combined)
    if check and not ok:
        detail = (proc.stderr or proc.stdout or "").strip() or f"exit status {proc.returncode}"
        raise CommandError(detail, printable, proc.returncode)
    return proc


def spawn(cmd: list[str], log_path: str | None = None) -> subprocess.Popen:
    """Start ``cmd`` in the background (used for running VMs).

    Output goes to ``log_path`` when given. The process gets its own session so
    it keeps running independently of the web server's request.
    """
    printable = shlex.join(cmd)
    started = time.time()
    log = open(log_path, "ab") if log_path else subprocess.DEVNULL
    try:
        kwargs = {"stdout": log, "stderr": subprocess.STDOUT, "stdin": subprocess.DEVNULL}
        if hasattr(subprocess, "CREATE_NEW_PROCESS_GROUP"):  # Windows
            kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            kwargs["start_new_session"] = True
        proc = subprocess.Popen(cmd, **kwargs)
    except FileNotFoundError:
        msg = f"'{cmd[0]}' is not installed or is not on your PATH."
        _record(printable, started, None, False, msg)
        raise CommandError(msg, printable) from None
    finally:
        if log_path:
            log.close()
    _record(printable, started, None, True, f"started in background (pid {proc.pid})")
    return proc
