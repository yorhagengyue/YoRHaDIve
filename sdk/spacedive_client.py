"""Local spacedive 2.3 SDK. Standard library only, Python 3.9+.

    from spacedive_client import Spacedive
    with Spacedive() as desktop:
        print(desktop.capabilities())

One object owns one subprocess and session. No retries, host prompt changes,
global registration, network transport or implicit approval of writes.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from queue import Queue
import subprocess
import sys
import threading
import time

__all__ = ["Spacedive", "Task", "discover", "SpacediveError", "TransportError",
           "ProtocolError", "ToolError", "CallTimeout"]

_PROTOCOL = "2025-11-25"
_LIMIT = 8 * 1024 * 1024


class SpacediveError(Exception):
    """A failed call never triggers an automatic retry."""
    may_have_written = False


class TransportError(SpacediveError):
    """The process or its pipes closed unexpectedly."""


class ProtocolError(SpacediveError):
    """Invalid reply or JSON-RPC error. The remote error is available as .error."""
    error = None


class ToolError(SpacediveError):
    """The server refused or failed a tool. Inspect .result and .response privately."""
    def __init__(self, name, response, write=False):
        super().__init__(f"spacedive tool {name!r} reported an error. Inspect .result before continuing.")
        self.response = response
        self.result = _decode(name, response)
        self.may_have_written = write and self.result.get("status") != "not_run"


class CallTimeout(SpacediveError, TimeoutError):
    """Cancellation was requested, but any dispatched write may have taken effect."""
    def __init__(self, request_id, write=False):
        super().__init__("spacedive timed out. Inspect the task and application before any further action.")
        self.request_id = request_id
        self.may_have_written = write


def discover(executable=None):
    """Find a local install. Never search PATH, MCP configs, or the process cwd."""
    if executable is not None:
        path = Path(executable).expanduser()
        if not path.is_absolute() or path.name.lower() not in {"spacedive-core", "spacedive-core.exe"}:
            raise ValueError("Specify an absolute path to the trusted spacedive-core executable.")
        candidates = [path]
    else:
        sdk = Path(__file__).absolute().parent
        root = sdk.parent
        candidates = []
        if sys.platform == "win32":
            if sdk.name in ("sdk", "sdk.zip") and (root / "core-version.txt").is_file():
                candidates.append(root / "spacedive-core.exe")
            local = Path(os.environ.get("LOCALAPPDATA", ""))
            if local.is_absolute():
                for app in ("spacedive-agent", "spacedive"):
                    installed = local / "Programs" / app
                    if (installed / "core-version.txt").is_file():
                        candidates.append(installed / "spacedive-core.exe")
        elif sys.platform == "darwin":
            if root.name == "Resources" and root.parent.name == "Contents" and root.parents[1].suffix == ".app":
                candidates.append(root.parent / "MacOS/spacedive-core")
            for folder in (Path.home() / "Applications", Path("/Applications")):
                candidates.append(folder / "Spacedive.app/Contents/MacOS/spacedive-core")
    for path in candidates:
        if path.is_absolute() and path.is_file() and os.access(path, os.X_OK):
            return path
    raise FileNotFoundError("Install spacedive Agent 2.3 or pass executable= with a trusted absolute path.")


def _launch(exe, mode):
    # Do not forward the host agent's API keys, tokens, loader hooks or inherited
    # IPC settings. Keep the actual user profile so the Core enforces its policy.
    keys = ("SystemRoot", "WINDIR", "USERPROFILE", "HOME", "LOCALAPPDATA", "APPDATA", "TEMP",
            "TMP", "TMPDIR", "LANG", "LC_ALL", "USER", "USERNAME", "HOMEDRIVE", "HOMEPATH",
            "ProgramData", "ProgramFiles", "ProgramFiles(x86)", "CommonProgramFiles")
    env = {k: os.environ[k] for k in keys if k in os.environ}
    if sys.platform == "win32":
        windows = Path(os.environ["SystemRoot"])
        env["PATH"] = os.pathsep.join(map(str, (windows / "System32", windows)))
    else:
        env["PATH"] = "/usr/bin:/bin:/usr/sbin:/sbin"
    env["SPACEDIVE_ROUTE"] = mode
    return subprocess.Popen([str(exe), "--mcp", "--client", "sdk"], cwd=str(exe.parent), env=env,
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def _seconds(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not (0 < value <= threading.TIMEOUT_MAX):
        raise ValueError("Use a positive, finite timeout in seconds.")
    return value


def _number(value):
    if type(value) is not int or value <= 0:
        raise ValueError("Use the positive integer ID returned by this session.")
    return value


def _encode(message):
    data = json.dumps({"jsonrpc": "2.0", **message}, ensure_ascii=False, separators=(",", ":"),
                      allow_nan=False).encode("utf-8") + b"\n"
    if len(data) > _LIMIT:
        raise ValueError("Request exceeds the 8 MiB local transport limit.")
    return data


def _decode(name, response):
    """Keep text from apps as untrusted text and preserve image blocks and revision metadata."""
    blocks = response.get("content", [])
    if isinstance(response.get("structuredContent"), dict):
        result = dict(response["structuredContent"])
    elif (isinstance(blocks, list) and len(blocks) == 1 and isinstance(blocks[0], dict)
          and blocks[0].get("type") == "text" and isinstance(blocks[0].get("text"), str)):
        text = blocks[0]["text"]
        result = {"text": text}
        if name in ("capabilities", "excel_info", "excel_preview", "execute", "write_text", "observe", "status", "cancel", "workflow"):
            try:
                value = json.loads(text)
                if isinstance(value, dict):
                    result = value
            except (ValueError, RecursionError):
                pass
    else:
        result = {"content": blocks}
    if "_meta" in response:
        result["_meta"] = response["_meta"]
    return result


def _writes(name, args):
    if name in ("execute", "write_text"):
        return args.get("mode") != "preview"
    if name == "workflow":
        return args.get("action") is not None
    return name not in ("look", "manual", "inspect", "observe", "capabilities",
                        "status", "cancel", "excel_info", "excel_preview")


class _Pending:
    def __init__(self):
        self.done = threading.Event()
        self.sent = False
        self.reply = None


class Spacedive:
    """Thread-safe local MCP session. Use a context manager or explicitly close()."""

    def __init__(self, executable=None, *, timeout=60, mode="adaptive"):
        if mode not in ("prefer", "adaptive"):
            raise ValueError("mode must be 'prefer' or 'adaptive'.")
        self.timeout = _seconds(timeout)
        self.executable = discover(executable)
        self._lock = threading.Lock()
        self._out = Queue()
        self._pending = {}
        self._closed = False
        self._next = 0
        self._proc = _launch(self.executable, mode)
        self._reader = threading.Thread(target=self._read, name="spacedive-replies", daemon=True)
        self._writer = threading.Thread(target=self._write, name="spacedive-requests", daemon=True)
        self._reader.start()
        self._writer.start()
        try:
            welcome = self._request("initialize", {
                "protocolVersion": _PROTOCOL, "capabilities": {},
                "clientInfo": {"name": "spacedive-python", "version": "2.3.0"},
            })
            self.server_info = welcome.get("serverInfo")
            if (welcome.get("protocolVersion") != _PROTOCOL or not isinstance(self.server_info, dict)
                    or self.server_info.get("name") != "spacedive"):
                raise ProtocolError("Unexpected local MCP server or protocol.")
            self.instructions = welcome.get("instructions", "")
            self._out.put((None, _encode({"method": "notifications/initialized"}), None))
        except BaseException:
            self.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def _stop(self):
        with self._lock:
            if self._closed:
                return
            self._closed = True
            for pending in self._pending.values():
                pending.done.set()
            self._pending.clear()
            self._out.put(None)

    def close(self):
        """Close only the owned process. EOF gives Core a chance to retire its worker."""
        self._stop()
        try:
            self._proc.wait(timeout=1.5)
        except subprocess.TimeoutExpired:
            self._proc.kill()
            self._proc.wait(timeout=3)
        self._writer.join(timeout=1)
        self._reader.join(timeout=1)

    def _read(self):
        try:
            with self._proc.stdout as pipe:
                while True:
                    data = pipe.readline(_LIMIT + 1)
                    if not data or len(data) > _LIMIT or not data.endswith(b"\n"):
                        return
                    msg = json.loads(data.decode("utf-8"))
                    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
                        return
                    if "id" not in msg and isinstance(msg.get("method"), str):
                        continue
                    if type(msg.get("id")) is not int:
                        return
                    with self._lock:
                        target = self._pending.pop(msg["id"], None)
                        if target is not None:
                            target.reply = msg
                            target.done.set()
        except (OSError, ValueError, RecursionError):
            pass
        finally:
            self._stop()

    def _write(self):
        # Dedicated writer so a blocked child cannot hold up callers indefinitely.
        try:
            with self._proc.stdin as pipe:
                while True:
                    item = self._out.get()
                    if item is None:
                        return
                    number, packet, flushed = item
                    if number is not None:
                        with self._lock:
                            pending = self._pending.get(number)
                            if pending is None:
                                continue  # timed out while still queued
                            pending.sent = True
                    pipe.write(packet)
                    pipe.flush()
                    if flushed is not None:
                        flushed.set()
        except (OSError, ValueError):
            pass
        finally:
            self._stop()

    def _abandon(self, number, pending):
        with self._lock:
            if self._pending.pop(number, None) is None:
                return False  # a reply or EOF won the race
            if not pending.sent:
                return True
            flushed = threading.Event()
            self._out.put((None, _encode({"method": "notifications/cancelled",
                                          "params": {"requestId": number}}), flushed))
        if not flushed.wait(.25):
            self.close()
        return True

    def _request(self, method, params, timeout=None, *, write=False):
        wait = self.timeout if timeout is None else _seconds(timeout)
        pending = _Pending()
        with self._lock:
            if self._closed:
                raise TransportError("This session is closed.")
            self._next += 1
            number = self._next
            packet = _encode({"id": number, "method": method, "params": params})
            self._pending[number] = pending
            self._out.put((number, packet, None))
        try:
            done = pending.done.wait(wait)
        except BaseException:
            self._abandon(number, pending)
            raise
        if not done and self._abandon(number, pending):
            raise CallTimeout(number, write and pending.sent)
        reply = pending.reply
        if reply is None:
            failure = TransportError("Local Core disconnected. Inspect any pending changes before continuing.")
            failure.may_have_written = write and pending.sent
            raise failure
        if "error" in reply or not isinstance(reply.get("result"), dict):
            reason = ProtocolError("Local Core rejected the request or returned an invalid reply.")
            reason.error = reply.get("error")
            reason.may_have_written = write
            raise reason
        return reply["result"]

    def list_tools(self, *, timeout=None):
        tools = self._request("tools/list", {}, timeout).get("tools")
        if not isinstance(tools, list) or not all(isinstance(t, dict) and "name" in t for t in tools):
            raise ProtocolError("Invalid tool catalog.")
        return tools

    def call(self, name, arguments=None, *, timeout=None, allow_write=False, raw=False):
        """Call a single tool. A local write opt-in never grants host or desktop approval."""
        args = {} if arguments is None else arguments
        if not isinstance(name, str) or not name or not isinstance(args, dict):
            raise ValueError("Provide a tool name and a dictionary of arguments.")
        # Keep the choice between preview and apply stable through serialization.
        args = dict(args)
        nested = args.get("action") if name == "workflow" else None
        action = nested.get("arguments") if isinstance(nested, dict) else None
        if any(isinstance(obj, dict) and ("yes" in obj or "approved" in obj) for obj in (args, action)):
            raise ValueError("The SDK does not forward approval overrides.")
        write = _writes(name, args)
        if write and allow_write is not True:
            raise ValueError("Explicit allow_write=True is required for this operation.")
        result = self._request("tools/call", {"name": name, "arguments": args}, timeout, write=write)
        if result.get("isError"):
            raise ToolError(name, result, write)
        return result if raw else _decode(name, result)

    def capabilities(self, *, timeout=None):
        return self.call("capabilities", timeout=timeout)

    def status(self, task=None, *, timeout=None):
        return self.call("status", {} if task is None else {"task": _number(task)}, timeout=timeout)

    def cancel(self, task, *, timeout=None):
        return self.call("cancel", {"task": _number(task)}, timeout=timeout)

    def inspect(self, app, *, since=None, timeout=None, **options):
        if since is not None:
            options["since"] = since
        return self.call("inspect", {"app": app, **options}, timeout=timeout)

    def observe(self, app, control=None, *, wait_ms=0, timeout=None):
        args = {"app": app, "wait_ms": wait_ms}
        if control is not None:
            args["control"] = control
        return self.call("observe", args, timeout=timeout)

    def excel_info(self, workbook=None, *, timeout=None):
        """Read active worksheet identity and bounds without requesting any cell contents."""
        if workbook is not None and (not isinstance(workbook, str) or not workbook.strip()):
            raise ValueError("Omit workbook or supply the exact workbook name or local .xlsx path.")
        args = {} if workbook is None else {"workbook": workbook}
        return self.call("excel_info", args, timeout=timeout)

    def excel_preview(self, request, table, *, timeout=None):
        """Range previews are geometric only. Literal rows use the worker's preview path."""
        args = {"request": request, "table": table}
        if "source" in table:
            return self.call("excel_preview", args, timeout=timeout)
        return self.call("execute", {**args, "mode": "preview"}, timeout=timeout)

    def excel_apply(self, request, table, *, confirm=False, timeout=None):
        return self.call("execute", {"mode": "apply", "request": request, "table": table},
                         allow_write=confirm, timeout=timeout)

    def write_text(self, title, text, *, app=None, apply=False, timeout=None):
        """Preview or request a locally approved fill of a new unsaved Word or TextEdit document."""
        if app is None:
            app = "com.apple.TextEdit" if sys.platform == "darwin" else "winword"
        if app not in ("winword", "com.apple.TextEdit") or not isinstance(title, str) or not title.strip():
            raise ValueError("Provide the exact name of a new Word or TextEdit document.")
        if not isinstance(text, str) or not 1 <= len(text) <= 2048 or "\0" in text:
            raise ValueError("Use 1 to 2048 plain-text characters without NUL.")
        return self.call("write_text", {"app": app, "title": title, "text": text,
                                        "mode": "apply" if apply is True else "preview"},
                         allow_write=apply, timeout=timeout)

    def workflow(self, checks=None, *, resume=None, reuse=None, request=None, action=None,
                 remember=False, background=False, allow_write=False, timeout=None):
        if sum(arg is not None for arg in (checks, resume, reuse)) != 1:
            raise ValueError("Provide checks, a paused task ID to resume, or a saved ID to reuse.")
        args = {}
        if checks is not None:
            args["checks"] = checks
        if resume is not None:
            args["resume"] = _number(resume)
        if reuse is not None:
            args["reuse"] = _number(reuse)
        if action is not None:
            if background or resume is not None or not request:
                raise ValueError("Only a foreground workflow with an explicit request can attach an action.")
            args.update(action=action, request=request)
        if remember:
            args["remember"] = True
        if background:
            args["background"] = True
        return self.call("workflow", args, timeout=timeout, allow_write=allow_write)

    def task(self, checks, *, remember=False, timeout=None):
        """Start read-only background checks and pin the handle to this session."""
        started = self.workflow(checks, background=True, remember=remember, timeout=timeout)
        return Task(self, started["task"])


class Task:
    def __init__(self, client, number):
        self._client = client
        self.id = _number(number)

    def status(self, *, timeout=None):
        return self._client.status(self.id, timeout=timeout)

    def cancel(self, *, timeout=None):
        return self._client.cancel(self.id, timeout=timeout)

    def resume(self, *, timeout=None):
        return self._client.workflow(resume=self.id, timeout=timeout)

    def wait(self, *, timeout=None, interval=.1):
        """Wait for this exact read-only task. Stop it on deadline or keyboard interrupt."""
        deadline = time.monotonic() + _seconds(self._client.timeout if timeout is None else timeout)
        interval = _seconds(interval)
        try:
            while True:
                left = deadline - time.monotonic()
                if left <= 0:
                    raise CallTimeout(None)
                report = self.status(timeout=left)
                if report.get("status") != "running":
                    return report
                time.sleep(min(interval, max(0, deadline - time.monotonic())))
        except (CallTimeout, KeyboardInterrupt):
            try:
                self.cancel(timeout=.5)
            except SpacediveError:
                pass
            raise
