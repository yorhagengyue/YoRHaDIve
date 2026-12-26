"""What the person has closed to agents on this computer. They write it into a file, `agents.json` in %LOCALAPPDATA%\\spacedive:

    {"closed": ["bank.exe", "WeChat.exe"], "logbook": true}

It is a file of its own, the same one for every copy of spacedive, and nothing here ever writes to it. (The app writes config.json anew with
every setting, and what it does not know is gone then.) When it cannot be understood, everything is closed until it can: a comma too many
must not open what they have closed.
"""
from __future__ import annotations

import json
import os
from pathlib import Path, PureWindowsPath
from typing import NamedTuple

PATH = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "spacedive" / "agents.json"
_YES_NO = {"true": True, "yes": True, "on": True, "false": False, "no": False, "off": False}


class Rules(NamedTuple):
    closed: frozenset[str] = frozenset()             # programs, as Windows calls them: "bank.exe"
    logbook: bool = True                             # what an agent did is written down for them (logbook.py)
    wrong: str = ""                                  # why it cannot be understood


def load(path: Path = PATH) -> Rules:
    try:
        raw = json.loads(path.read_text("utf-8-sig"))
    except FileNotFoundError:
        return Rules()
    except (OSError, ValueError) as e:
        return Rules(wrong=f"it cannot be read as JSON: {e}")
    if not isinstance(raw, dict):
        return Rules(wrong='it has to be of the form {"closed": ["bank.exe"], "logbook": true}')
    if unknown := [k for k in raw if k not in Rules._fields[:2]]:
        return Rules(wrong=f'"{unknown[0]}" is not known. There are "closed" and "logbook"')
    names, book = raw.get("closed", []), raw.get("logbook", True)
    names = [names] if isinstance(names, str) else names
    if not isinstance(names, list) or not all(isinstance(n, str) and n.strip() for n in names):
        return Rules(wrong='"closed" has to be a list of programs, as ["bank.exe"]')
    book = _YES_NO.get(book.strip().lower()) if isinstance(book, str) else book
    if not isinstance(book, bool):
        return Rules(wrong='"logbook" is either true or false')
    names = [PureWindowsPath(n.strip()).name.lower() for n in names]
    return Rules(frozenset(n if n.endswith(".exe") else n + ".exe" for n in names), book)


_CLIENTS = frozenset({"codex", "claude", "claude-desktop", "cursor", "sdk", "other"})


def host_allowed(tool: str, program: str = "", *, writing: bool = False, path: Path | None = None) -> bool:
    """Re-check the host limits at the point of access, including after a human decision.

    A name reported by initialize is never used for access control. The launcher
    selects a client slot. A malformed or unreadable policy closes access.
    """
    slot = os.environ.get("SPACEDIVE_RUNTIME_CLIENT", "other")
    if slot not in _CLIENTS:
        return False
    try:
        path = path or PATH.with_name("access.json")
        if path.stat().st_size > 65536:
            return False
        root = json.loads(path.read_text("utf-8-sig"))
    except FileNotFoundError:
        return True
    except (OSError, ValueError, RecursionError):
        return False
    if type(root) is not dict or type(root.get("clients", {})) is not dict:
        return False
    clients = root.pop("clients", {})
    if clients.keys() - _CLIENTS:
        return False
    for section in (root, *clients.values()):
        if type(section) is not dict or section.keys() - {"disabled", "read_only", "closed", "deny_tools"}:
            return False
        for key in ("closed", "deny_tools"):
            names = section.get(key, [])
            if type(names) is not list or any(type(v) is not str or not v.strip() for v in names):
                return False
        if any(type(section.get(key, False)) is not bool for key in ("disabled", "read_only")):
            return False
    for section in (root, clients.get(slot, {})):
        if section.get("disabled") or writing and section.get("read_only"):
            return False
        if tool in {name.strip().lower() for name in section.get("deny_tools", [])}:
            return False
        closed = {PureWindowsPath(name.strip()).name.casefold().removesuffix(".exe")
                  for name in section.get("closed", [])}
        if closed and (tool in {"do", "look", "note", "manual"} or program.strip().casefold().removesuffix(".exe") in closed):
            return False
    return True
