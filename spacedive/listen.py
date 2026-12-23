"""From the recogniser's events to the agent. The app and the live benchmark both go through here, so what
is measured is what people use."""
from __future__ import annotations

from typing import Callable

from .dialogue import join


def wire(agent, stt=None, listening: Callable[[], bool] = lambda: True) -> Callable[[dict], None]:
    """Returns the function that wants every event of the recogniser (see stt_worker.py), in order and from
    one thread. It never waits for the screen or a model, so call it straight from the reader thread: a
    "停" must not queue behind a repaint. `stt` gets the names on the screen as they change, to hear them
    right. While `listening()` is false (muted, typing) what is heard is dropped."""
    first: dict = {}                               # the first part of a sentence too long to be taken in one piece

    def finish(ev: dict) -> None:
        nonlocal first
        if first:
            ev = {**ev, "text": join(first["text"], ev["text"]) if ev["text"] else first["text"],
                  "audio_s": first.get("audio_s", 0) + ev.get("audio_s", 0)}
            first = {}
        if ev["text"] and listening():
            agent.submit(ev["text"], "voice", ev)
        else:
            agent.hearing(False)

    def hear(ev: dict) -> None:
        nonlocal first
        kind = ev.get("type")
        if kind == "speech_start":
            if listening():
                agent.hearing(True)
        elif kind == "partial":
            if ev.get("text") and listening():
                agent.preview(ev["text"], ev.get("stable", False))
        elif kind == "final" and ev.get("cut"):
            first = {**ev, "text": join(first["text"], ev["text"]) if first else ev["text"]}
            agent.hearing(False)                   # the rest begins with a speech_start of its own
        elif kind == "final":
            finish(ev)
        elif kind == "dropped":
            finish({**ev, "text": ""})             # only noise came after the first part, if there was one
        elif kind in ("error", "closed"):
            first = {}
            agent.hearing(False)

    if stt is not None:
        agent.on_names = stt.set_names
    return hear
