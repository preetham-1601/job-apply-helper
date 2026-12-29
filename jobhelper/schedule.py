"""The Mac login item that keeps the tracker checked while the Mac is on."""
from __future__ import annotations

import os
import plistlib
import subprocess
import sys
import time
from pathlib import Path

LABEL = "com.jobhelper.watch"
PLIST = Path.home() / "Library/LaunchAgents" / f"{LABEL}.plist"


def definition(root: Path) -> dict:
    log = str(root / "logs/background.log")
    return {
        "Label": LABEL,
        # not sys.executable resolved: the venv's own python is what has the packages
        "ProgramArguments": [sys.executable, "-u", "-m", "jobhelper", "run", "--unattended", "--watch"],
        "WorkingDirectory": str(root),
        "EnvironmentVariables": {"PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"},
        "RunAtLoad": True,
        "KeepAlive": {"SuccessfulExit": False},  # restart after a crash, not after ./apply.sh stop
        "ThrottleInterval": 300,
        "LimitLoadToSessionType": "Aqua",
        "StandardOutPath": log,
        "StandardErrorPath": log,
    }


def _launchctl(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["launchctl", *args], capture_output=True, text=True)


def load(label: str, plist: Path, agent: dict) -> str:
    """(Re)load a login item. Returns macOS's complaint, or "" when it's running."""
    _launchctl("bootout", f"gui/{os.getuid()}/{label}")
    plist.parent.mkdir(parents=True, exist_ok=True)
    plist.write_bytes(plistlib.dumps(agent))
    for _ in range(5):  # right after a bootout macOS can answer "Bootstrap failed: 5" for a moment
        r = _launchctl("bootstrap", f"gui/{os.getuid()}", str(plist))
        if not r.returncode:
            return ""
        time.sleep(1)
    return r.stderr.strip()


def _started(root: Path, seconds: int = 30) -> bool:
    """The run writes its process id once it's really going. A blocked one never gets that far."""
    for _ in range(seconds * 2):
        if (root / "logs/background.pid").exists():
            return True
        time.sleep(0.5)
    return False


def install() -> int:
    if sys.platform != "darwin":
        print("The schedule is Mac only.")
        return 1
    root = Path.cwd()
    (root / "logs").mkdir(exist_ok=True)
    error = load(LABEL, PLIST, definition(root))
    if error:
        print(f"macOS didn't load it: {error}")
        return 1
    if not _started(root):
        remove()
        print(f"It couldn't start: macOS blocks background items from reading {root.parent.name}.\n"
              "Move this folder somewhere like your home folder and run ./apply.sh schedule again, or give\n"
              f"{Path(sys.executable).resolve()} access in System Settings > Privacy & Security > Files and Folders.")
        return 1
    print("Scheduled. It starts now and at each login, and checks your tracker at 8:40, 12:40, 16:40 and 20:40.\n"
          "Remove it with ./apply.sh unschedule")
    return 0


def remove() -> int:
    _launchctl("bootout", f"gui/{os.getuid()}/{LABEL}")
    PLIST.unlink(missing_ok=True)
    print("Schedule removed. It won't check your tracker by itself any more.")
    return 0
