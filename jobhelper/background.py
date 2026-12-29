"""Running detached: start, stop and status, starting Ollama, and a Mac notification when you're needed."""
from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

PID_FILE = Path("logs/background.pid")
REQUEST_FILE = Path("logs/background.request")
LOG_FILE = Path("logs/background.log")


def notify(message: str) -> None:
    if sys.platform != "darwin" or not PID_FILE.exists():
        return
    script = "on run argv\ndisplay notification (item 1 of argv) with title \"Job helper\"\nend run"
    subprocess.run(["osascript", "-e", script, message], check=False, capture_output=True)


def running() -> int | None:
    try:
        pid = int(PID_FILE.read_text())
        cmd = subprocess.run(["ps", "-p", str(pid), "-o", "command="], capture_output=True, text=True).stdout
    except (OSError, ValueError):
        return None
    return pid if "jobhelper" in cmd else None  # a reused process id doesn't count


_ollama = None  # the server this process started, if any


def stop_ollama() -> None:
    global _ollama
    if _ollama is not None and _ollama.poll() is None:
        _ollama.terminate()
    _ollama = None


def ensure_ollama(mapper) -> str | None:
    """Start Ollama if it's installed but not running. Returns what's wrong, or None when the model is ready."""
    if mapper.installed_models() is None:
        exe = shutil.which("ollama") or next(
            (p for p in ("/opt/homebrew/bin/ollama", "/usr/local/bin/ollama",
                         "/Applications/Ollama.app/Contents/Resources/ollama") if Path(p).exists()), None)
        if not exe:
            return "Ollama isn't installed. Get it from https://ollama.com/download (or add --no-llm)."
        global _ollama
        _ollama = subprocess.Popen([exe, "serve"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                   start_new_session=True)
        for _ in range(20):
            time.sleep(0.5)
            if mapper.installed_models() is not None:
                break
    if not mapper.available():
        return f"Ollama has no model '{mapper.model}' ready. Run: ollama pull {mapper.model} (or add --no-llm)."
    return None


def claim() -> None:
    PID_FILE.parent.mkdir(parents=True, exist_ok=True)
    REQUEST_FILE.unlink(missing_ok=True)
    PID_FILE.write_text(str(os.getpid()))


def release() -> None:
    PID_FILE.unlink(missing_ok=True)


def request(what: str) -> bool:
    """Ask the run that's going to do something: "all" (fill every open posting) or "show" (its windows)."""
    if not running():
        return False
    with open(REQUEST_FILE, "a", encoding="utf-8") as fh:
        fh.write(what + "\n")
    return True


def take_requests() -> list[str]:
    try:
        lines = REQUEST_FILE.read_text(encoding="utf-8").split()
        REQUEST_FILE.unlink()
    except OSError:
        return []
    return list(dict.fromkeys(lines))


def start(argv: list[str], log_dir: str) -> int:
    if request("all"):
        print("The helper is already running, so it's filling the open postings now. See: ./apply.sh status")
        return 0
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    args = [a for a in argv if a != "--background"] + ["--unattended"]
    with open(LOG_FILE, "a", encoding="utf-8") as log:
        proc = subprocess.Popen([sys.executable, "-u", "-m", "jobhelper", *args], stdin=subprocess.DEVNULL,
                                stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    PID_FILE.write_text(str(proc.pid))
    print(f"Running in the background. A notification tells you when a posting needs you.\n"
          f"See its windows: ./apply.sh show    Progress: ./apply.sh status    End it: ./apply.sh stop")
    return 0


def status() -> int:
    print("Running." if running() else "Not running.")
    if LOG_FILE.exists():
        print(LOG_FILE.read_text(encoding="utf-8", errors="replace")[-4000:])
    return 0


def stop() -> int:
    pid = running()
    if not pid:
        print("Nothing is running.")
        PID_FILE.unlink(missing_ok=True)
        return 0
    os.kill(pid, signal.SIGTERM)  # it closes its own browsers, then exits
    for _ in range(60):
        time.sleep(0.5)
        if not running():
            print("Stopped, and its windows are closed.")
            return 0
    print(f"It hasn't stopped yet (process {pid}).")
    return 1
