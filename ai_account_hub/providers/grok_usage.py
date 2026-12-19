"""Read the linked Grok TUI's /usage view without sending a model prompt."""
from __future__ import annotations

import datetime as dt
import os
from pathlib import Path
import queue
import re
import sys
import tempfile
import threading
import time


def local_reset(text: str, now: dt.datetime) -> str:
    date = None
    for pattern in ("%Y %B %d, %H:%M", "%Y %b %d, %H:%M",
                    "%Y %B %d, %I:%M %p", "%Y %b %d, %I:%M %p"):
        try:
            date = dt.datetime.strptime(f"{now.year} {text}", pattern)
            break
        except ValueError:
            continue
    if date is None:
        return ""
    if now.month == 12 and date.month == 1:
        date = date.replace(year=now.year + 1)
    elif now.month == 1 and date.month == 12:
        date = date.replace(year=now.year - 1)
    return date.astimezone().isoformat()


def parse_grok_usage(lines: list[str], now: dt.datetime) -> dict | None:
    for index, line in enumerate(lines):
        heading = re.search(r"\b(Weekly|Monthly) limit(?:\s*\(([^)│]+)\))?\s*(?:│|$)", line, re.I)
        if not heading:
            continue
        nearby = "\n".join(lines[index+1:index+5])
        usage = re.search(r"(\d{1,3}(?:\.\d+)?)\s*%", nearby)
        if not usage or float(usage[1]) > 100:
            continue
        reset = re.search(r"\bResets:\s*([^│\r\n]+)", nearby, re.I)
        return {"period": heading[1].lower(), "plan": (heading[2] or "").strip(),
                "used": float(usage[1]), "reset": local_reset(reset[1].strip(),now) if reset else "",
                "at": now.isoformat()}
    return None


def free_plan_shown(lines: list[str]) -> bool:
    """Grok's header offers an upgrade only to accounts without a paid plan."""
    return any(re.search(r"\bClick here to Upgrade\b", line, re.I) for line in lines[:6])


def probe_grok_usage(binary: str, home: Path) -> dict | None:
    """The /usage reading, {"freePlan": True} when Grok shows no allowance on a free plan, or None."""
    if sys.platform != "win32":
        return None
    try:
        import pyte
        from winpty import PtyProcess
    except ImportError:
        return None

    with tempfile.TemporaryDirectory(prefix="hub-grok-usage-",ignore_cleanup_errors=True) as workspace:
        environment = {**os.environ, "GROK_HOME": str(home), "TERM": "xterm-256color"}
        screen = pyte.Screen(130,38)
        terminal = pyte.Stream(screen)
        stream = queue.Queue()
        child = None
        try:
            child = PtyProcess.spawn([binary,"--no-memory","--fullscreen"], cwd=workspace,
                                     env=environment, dimensions=(38,130))

            def read():
                while child.isalive():
                    try:
                        chunk = child.read(4096)
                    except (EOFError,OSError):
                        break
                    if not chunk:
                        break
                    stream.put(chunk)

            last_output = [time.monotonic()]

            def wait_for(check, seconds):
                deadline = time.monotonic() + seconds
                while child.isalive() and time.monotonic() < deadline:
                    try:
                        terminal.feed(stream.get(timeout=0.18))
                        last_output[0] = time.monotonic()
                    except queue.Empty:
                        pass
                    found = check()
                    if found:
                        return found
                return None

            def settled(quiet, least, most):
                # Grok keeps drawing while it starts its session. /usage sent before that finishes
                # opens a panel that stays on "Loading session usage…", so wait for the screen to rest.
                start = time.monotonic()
                wait_for(lambda: time.monotonic() - start >= least and time.monotonic() - last_output[0] >= quiet, most)

            def ready():
                return any("Dashboard" in row or "Ask Grok" in row or "ctrl+q" in row for row in screen.display)

            def current():
                return parse_grok_usage(screen.display,dt.datetime.now().astimezone())

            worker = threading.Thread(target=read,daemon=True)
            worker.start()
            if not wait_for(ready,15):
                return None
            def free_plan():
                # The header draws after the input box, so look at the screen as it is now.
                return {"freePlan": True, "at": dt.datetime.now().astimezone().isoformat()} if free_plan_shown(screen.display) else None
            for attempt in range(2):
                settled(1.5, 3 if attempt == 0 else 2, 15)
                child.write("/usage")
                if not wait_for(lambda: any("/usage" in row for row in screen.display),3):
                    return free_plan()
                wait_for(lambda:False,0.5)
                child.write("\r")
                reading = wait_for(current,12)
                if reading:
                    if not reading["reset"]:
                        reading = wait_for(lambda: (result if (result := current()) and result["reset"] else None),2) or reading
                    return reading
                child.write("\x1b")
            # The free plan has no /usage panel; the upgrade prompt is the plan signal.
            return free_plan()
        except (OSError,RuntimeError,ValueError):
            return None
        finally:
            if child is not None:
                try:
                    if child.isalive():
                        child.terminate(force=True)
                except OSError:
                    # The TUI can exit between the check and the kill; Windows then refuses the kill.
                    pass
