"""Mac-only helpers: a browser that starts hidden without taking focus, and keeping the Mac awake."""
from __future__ import annotations

import asyncio
import os
import signal
import subprocess
import sys
from pathlib import Path

CHROME_APP = "/Applications/Google Chrome.app"


def can_hide() -> bool:
    return sys.platform == "darwin" and Path(CHROME_APP).exists()


def browser_pid(user_dir: Path) -> int | None:
    try:
        return int(os.readlink(user_dir / "SingletonLock").rsplit("-", 1)[1])
    except (OSError, ValueError, IndexError):
        return None


async def launch_hidden(pw, user_dir: Path, args: list[str]):
    """Start your Chrome on a saved profile with no window at all, without taking focus, and attach to it.
    Windows are then made already minimized (see new_window). Returns the profile's browser context."""
    command = ["open", "-g", "-j", "-n", "-a", CHROME_APP, "--args", f"--user-data-dir={user_dir.resolve()}",
               "--remote-debugging-port=0", "--no-first-run", "--no-default-browser-check",
               "--no-startup-window", *args]
    for _ in range(2):  # a start that fails is cleared away and tried once more, never more
        (user_dir / "DevToolsActivePort").unlink(missing_ok=True)
        subprocess.run(command, check=True)
        for _ in range(150):
            await asyncio.sleep(0.2)
            context = await attach(pw, user_dir)
            if context:
                return context
        kill_ours(user_dir)
        await asyncio.sleep(2)
    raise RuntimeError("Chrome didn't start in the background")


def kill_ours(user_dir: Path) -> None:
    """End a browser the helper started on this profile that never became usable. Your own Chrome
    doesn't use these folders, so it's never matched."""
    mark = f"--user-data-dir={user_dir.resolve()} --remote-debugging-port"
    for line in subprocess.run(["ps", "-axo", "pid=,command="], capture_output=True, text=True).stdout.splitlines():
        pid, _, command = line.strip().partition(" ")
        if mark in command and "--type=" not in command:
            try:
                os.kill(int(pid), signal.SIGTERM)
            except OSError:
                pass


async def attach(pw, user_dir: Path):
    """The context of a hidden browser already running on this profile, or None."""
    try:
        port = int((user_dir / "DevToolsActivePort").read_text().split()[0])
        browser = await pw.chromium.connect_over_cdp(f"http://127.0.0.1:{port}", timeout=10000)
    except Exception:
        return None
    context = browser.contexts[0]
    context._jah_hidden = True
    # a window a site opens by itself gets minimized too
    context.on("page", lambda page: asyncio.ensure_future(set_window(page, "minimized")))
    return context


async def new_window(context):
    """One more window, minimized from the start."""
    session = await context.browser.new_browser_cdp_session()
    try:
        async with context.expect_page(timeout=10000) as info:
            await session.send("Target.createTarget", {"url": "about:blank", "newWindow": True,
                                                       "background": True, "windowState": "minimized"})
        return await info.value
    finally:
        await session.detach()


async def set_window(page, state: str) -> None:
    """state: "minimized" or "normal"."""
    try:
        session = await page.context.new_cdp_session(page)
        window = (await session.send("Browser.getWindowForTarget"))["windowId"]
        await session.send("Browser.setWindowBounds", {"windowId": window, "bounds": {"windowState": state}})
        await session.detach()
    except Exception:
        pass  # the window closed under us


async def quit_browser(context) -> None:
    session = await context.browser.new_browser_cdp_session()
    await session.send("Browser.close")


def show(pid: int) -> None:
    """Bring one of the helper's browsers to the front. Only when you ask (./apply.sh show)."""
    js = ("ObjC.import('AppKit'); var a=$.NSRunningApplication.runningApplicationWithProcessIdentifier("
          f"{int(pid)}); a.unhide; a.activateWithOptions(3);")
    subprocess.run(["osascript", "-l", "JavaScript", "-e", js], check=False, capture_output=True)


class KeepAwake:
    """`caffeinate -i` while there's work: the screen may sleep, the Mac doesn't."""

    def __init__(self):
        self.proc = None

    def set(self, on: bool) -> None:
        if sys.platform != "darwin":
            return
        if on and (self.proc is None or self.proc.poll() is not None):
            self.proc = subprocess.Popen(["caffeinate", "-i", "-w", str(os.getpid())])
        elif not on and self.proc is not None:
            self.proc.terminate()
            self.proc.wait()
            self.proc = None
