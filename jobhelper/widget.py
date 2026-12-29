"""Builds the desktop card (widget/JobWidget.swift) and keeps it on screen from login."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from . import schedule

LABEL = "com.jobhelper.widget"
PLIST = Path.home() / "Library/LaunchAgents" / f"{LABEL}.plist"


def install() -> int:
    if sys.platform != "darwin":
        print("The widget is Mac only.")
        return 1
    root = Path.cwd()
    app = root / "widget/build/JobWidget"
    app.parent.mkdir(parents=True, exist_ok=True)
    built = subprocess.run(["swiftc", "-O", "-parse-as-library", str(root / "widget/JobWidget.swift"), "-o", str(app)],
                           capture_output=True, text=True)
    if built.returncode:
        print(f"Couldn't build the widget:\n{built.stderr[-2000:]}")
        return 1
    error = schedule.load(LABEL, PLIST, {
        "Label": LABEL,
        "ProgramArguments": [str(app), str(root)],
        "RunAtLoad": True,
        "KeepAlive": {"SuccessfulExit": False},
        "LimitLoadToSessionType": "Aqua",
        "StandardErrorPath": str(root / "widget/build/widget.log"),
    })
    if error:
        print(f"macOS didn't load it: {error}")
        return 1
    print("The widget is on your desktop (top right). Drag it where you like.")
    return 0
