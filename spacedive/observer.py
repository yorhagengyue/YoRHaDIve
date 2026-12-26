"""Bounded, read-only inspection. This never supplies an execution snapshot or coordinates."""
from __future__ import annotations

import hashlib
import re
import secrets
import threading
import time

from . import behind, logbook, rules


def _error(reason):
    return [{"type": "text", "text": reason, "_failed": True}]


def _capture(hands, window, region, timeout):
    # PrintWindow can block on an unresponsive app. No overlapping worker on retry.
    if not hasattr(hands, "_draw"):
        hands._draw = threading.Lock()
    if not hands._draw.acquire(blocking=False):
        return None
    event, result = threading.Event(), []

    def draw():
        try:
            result.append(behind.picture(window, 1280, region=region))
        except (OSError, ValueError, MemoryError):
            pass
        finally:
            hands._draw.release()
            event.set()

    try:
        threading.Thread(target=draw, daemon=True, name="window-picture").start()
    except RuntimeError:
        hands._draw.release()
        return None
    return result[0] if event.wait(timeout) and result else None


def inspect(hands, args, excluded):
    """A complete read is separate from a cropped image. An incomplete read never triggers a screenshot."""
    if args.keys() - {"app", "mode", "budget_ms", "region", "frame", "wait_ms"}:
        return _error("Unknown option.")
    app, mode = args.get("app"), args.get("mode", "controls")
    if type(app) is not str or not app.strip() or len(app) > 260 or mode not in ("controls", "image"):
        return _error("Name one open desktop program.")
    program = app.strip().casefold().removesuffix(".exe") + ".exe"
    budget, wait = args.get("budget_ms", 350), args.get("wait_ms", 0)
    if type(budget) is not int or not 50 <= budget <= 2000 or type(wait) is not int or not 0 <= wait <= 10000:
        return _error("Invalid time budget.")
    region, frame = args.get("region"), args.get("frame", "")
    if region is not None and (type(region) is not list or len(region) != 4 or not all(type(n) is int for n in region)
                               or not (0 <= region[0] < region[2] <= 1000 and 0 <= region[1] < region[3] <= 1000)):
        return _error("Invalid region. Use [left,top,right,bottom] in thousandths of the window.")
    if mode == "controls" and any(k in args for k in ("region", "frame", "wait_ms")):
        return _error("Only image mode accepts a frame, region or wait.")
    if type(frame) is not str or (frame and not re.fullmatch("[a-f0-9]{64}", frame)) or (wait and not frame):
        return _error("Use the previous image frame with wait_ms.")
    if program in excluded or program in {"codex.exe", "spacedive.exe", "applicationframehost.exe", "chatgpt.exe",
                                           "lockapp.exe", "logonui.exe", "credentialui.exe", "securityhealthsystray.exe"}:
        return _error("Restricted program. Use an approved dedicated integration.")
    if hands._shut_off() or hands._shut(program):
        return _error("Read disabled by local settings.")
    p = hands.P
    windows = [w for w in p.list_windows() if w.process.casefold() == program and not w.minimized]
    if len(windows) != 1:
        return _error("Need exactly one non-minimized window. Use look with a specific title instead.")
    w = windows[0]
    hwnd, pid = w.hwnd, w.pid
    identity = (pid, hwnd, w.title, p.window_rect(hwnd))
    if getattr(hands, "_identity", None) != identity:
        hands._identity, hands._nonce = identity, secrets.token_hex(12)
        hands._slow_controls = (0, 0.0)

    def valid():
        return (not hands.unwanted() and not hands._shut_off() and not hands._shut(program)
                and rules.host_allowed("inspect", program)
                and not hands._consent(hwnd) and not hands._consent(p.user32.GetForegroundWindow() or 0)
                and p.window_pid(hwnd) == pid and pid and hands._about(hwnd) == program
                and p.user32.IsWindowVisible(hwnd) and not p._cloaked(hwnd)
                and p.window_title(hwnd) == w.title and p.window_rect(hwnd) == identity[3] and not p.user32.IsIconic(hwnd))

    if not valid():
        return _error("Window unavailable or changed.")
    if mode == "controls":
        # A pair of timed-out reads is evidence that repeated scans are
        # expensive. Cache the failure only, never the controls. An explicit
        # budget opts back into probing this window immediately.
        misses, last = hands._slow_controls
        if misses >= 2 and time.monotonic() - last < 5 and "budget_ms" not in args:
            return [{"type": "text", "text": "Skipped a repeated slow query. Request image with a region, or supply budget_ms to recheck."}]
        snap = hands.observe(hwnd, budget)
        if not valid() or snap.hwnd != hwnd:
            return _error("Window changed. Discarded the observation.")
        if snap.partial or snap.stale or not snap.elements:
            hands._slow_controls = (misses + 1, time.monotonic())
            return [{"type": "text", "text": "No reliable controls in budget. For a visual check, request image with a small region."}]
        hands._slow_controls = (0, 0.0)
        # No actionable control IDs; they refer to a different tree than do's.
        lines = []
        for e in snap.elements:
            if len(lines) >= 250:
                break
            if (e.listed and getattr(e, "value", "") != "•••" and not getattr(e, "password", False)
                    and (not e.hwnd or p.window_pid(e.hwnd) == pid)):
                lines.append(f"{e.kind} {e.name[:256]} {e.state[:80]}".rstrip())
        if not lines:
            return _error("No readable controls.")
        hands.book.read(w.title, program, False)
        text = hands.leave_out(logbook.clean("\n".join(lines)))
        complete = len(lines) < 250 and len(text) <= 24000
        suffix = "" if complete else "\n[Listing limited]"
        return [{"type":"text", "text":text[:24000] + suffix,
                 "_window":{"identity":hands._nonce, "complete":complete}}]

    if hands.cfg.vision == "off":
        return _error("Pictures are disabled.")
    until = time.monotonic() + wait / 1000
    while True:
        if not valid():
            return _error("Window no longer available.")
        shot = _capture(hands, hwnd, tuple(region) if region else None, budget / 1000)
        if not shot or not valid():
            return _error("No picture within budget or the target changed. No screen fallback.")
        token = hashlib.sha256((hands._nonce + str(region) + shot["b64"]).encode("ascii")).hexdigest()
        if token != frame or time.monotonic() >= until:
            break
        time.sleep(min(0.2, max(0, until - time.monotonic())))
    hands.book.read(w.title, program, True)
    if token == frame:
        return [{"type":"text", "text":f"Unchanged. frame={token}"}]
    return [{"type":"text", "text":f"Read-only window image. frame={token}"},
            {"type":"image", "mimeType":shot["mime"], "data":shot["b64"]}]
