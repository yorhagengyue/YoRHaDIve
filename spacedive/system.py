"""What differs from one system to the next, apart from seeing and acting: names, keys, paths. This is the table for Windows;
the Mac's is mac/system.py. The rest of the app thinks in the words of this one. On a Mac programs, keys and controls are
translated where they come in and where they go out, so the names below are what a rule may ask for on both."""
from __future__ import annotations

import ctypes

user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short

PATH = r"[A-Za-z]:\\"                            # how a whole path begins
PATH_EXAMPLE = r"C:\folder\name.ext"
SAME_MOMENT = 0.0                                # seconds: two things that far apart happened together (the clock here moves in steps of 16 ms)
COPY_NAME = r" - (?:副本|Copy).*"                # what the system adds to the name of a copy
SETTINGS_PAGE = "ms-settings:"
SETTINGS: dict[str, str] | None = None           # pages by their spoken names, where they are not those of Windows
SPOKEN_KEYS: dict[str, str] = {}                 # what a key is called here, where that differs
KEYS: dict[str, str] = {}                        # how a key is called on screen, likewise
SHORTCUTS: dict[str, str] = {}
APPS: dict[str, str] = {}
CODEX: tuple[str, ...] = ()                      # where the Codex program may lie besides PATH
PROMPT: tuple[tuple[str, str], ...] = ()         # pieces of the planner's prompt that read differently


ONE_NAME = False                                 # does `heard` give every key its one name already?


def heard(line: str) -> str:
    """A command as the planner wrote it, in the app's own words."""
    return line


def told(text: str) -> str:
    """The other way: a command, or a sentence with one in it, as the planner would write it."""
    return text


def app_name(process: str) -> str:
    """What the planner is told a program is called."""
    return process


def keys_shown(combo: str, title: bool = True) -> str:
    """A combination as it is shown to the person."""
    return combo.title() if title else combo


def folder_key(combo: str) -> str:
    """What a key means among files, where it is another one than elsewhere."""
    return combo


def pressed_since(when: float) -> bool:
    """Has the person used mouse or keyboard since then, where the system tells that from what we do ourselves?"""
    return False


WHOLE_SCREEN = True                              # may the model be shown all of the screen, when it asks for it or no window is in front?


WORK: str | None = None                          # where Codex works, which it tells along with every conversation. None: beside our own data


def outgoing(text: str, pictures=(), mime: str = "") -> str:
    """Every text and picture for the model passes here last. What is returned is sent."""
    return text


# What asks for the person's yes, and what keys do, where that is more or other than on Windows
RISKS = ""                                       # names of controls that cannot be taken back, as a regular expression
STAKES = ""                                      # and the same in what the person asks for
DELETE_KEYS = ("delete", "shift+delete", "ctrl+d")          # in a list of files
ERASES = ("delete",)                             # keys that take away what is selected, in any program
EMPTIES: tuple[str, ...] = ()                    # keys that empty the bin
WHOLE_LISTS: tuple[int, ...] = ()                # kinds of control that have the keyboard for the row that is selected in them
LAUNCHES: tuple[str, ...] = ()                   # more keys that open what is selected in a folder, so that another program may come up
SEND_KEYS: dict[str, str] = {}                   # program -> a key of its own that sends
CHATS: frozenset[str] = frozenset()              # more programs through which words reach other people
MAILS: frozenset[str] = frozenset()              # those of them in which Enter is a new line
BROWSERS: tuple[str, ...] = ()
ADDRESS = ""                                     # how another browser calls its address box
OPENERS: tuple[str, ...] = ()                    # keys that bring up a window of its own
SENDS_ANYWHERE: tuple[str, ...] = ()             # more keys that send, in whatever program lets one write to people
SENDS_APART = False                              # the Enter that sends does not go into a box with the text before it
QUIT = ""                                        # what ends a program, where that is another key than what closes its window


def brought_up(op: str, text: str, element, by: str, program: str, chat: bool) -> bool:
    """Can a window of another `program` be what this action in the program `by` has opened, or did it come by itself?"""
    return True


def overwrites(element) -> str:
    """What this button does away with, where its name alone does not say so, or ""."""
    return ""


def shown(text: str) -> str:
    """A sentence for the person that speaks of the system, in the words of this one."""
    return text


def not_allowed() -> str:
    """What the person has to allow before anything can be done, as they are told, or ""."""
    return ""


def no_look(snapshot) -> bool:
    """Was the program too busy to be looked at? Then what is not in it has not gone."""
    return False


def untold(hwnd: int) -> bool:
    """Has this window never yet said what it is called? Then its first title is no news."""
    return False


def keys_only(process: str) -> bool:
    """A command line, whose text is no document that somebody writes."""
    return False


def said_keys(combo: str, process: str) -> str:
    """Keys as somebody said them, in the app's words."""
    return combo


def same_folder(hwnd: int, path: str) -> bool:
    """Does this window show that folder, whatever it is called on screen?"""
    return False


def opened(executor, name: str) -> None:
    """A program was started and is in front."""


def selected(executor, hwnd: int) -> list[str]:
    """What is selected in a list of files, where a look does not tell."""
    return []


# What the model hears of windows
def showing(hwnd: int) -> None:
    """It is about to be shown this one."""


def named(hwnd: int, title: str) -> str:
    """What a window is called in a report."""
    return title


def again(text: str) -> str:
    """An earlier message, before it goes out once more as a part of another one."""
    return text


stranger = None                                  # stranger(snapshot) -> what is shown of a window that is none of the task's


save_as = None                                   # save_as(executor, path, window) -> Outcome, where the dialog works differently
