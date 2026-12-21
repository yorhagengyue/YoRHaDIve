"""Timing summary of the last N app runs in data/session.log (one run = one start of the app).

    python tests/log_summary.py [N] [--commands]

Prints per step: seconds to the first token, seconds for the whole reply, prompt and output
tokens, and how many commands came back. With --commands also the commands themselves, so
only use that on runs you started yourself for testing.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.stdout.reconfigure(encoding="utf-8")


def main() -> int:
    n = next((int(a) for a in sys.argv[1:] if a.isdigit()), 1)
    show = "--commands" in sys.argv
    runs: list[list[dict]] = []
    with open(ROOT / "data" / "session.log", encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if ev.get("type") == "log" and str(ev.get("text", "")).startswith("loading "):
                runs.append([])
            if runs:
                runs[-1].append(ev)
    for run in runs[-n:]:
        model = next((e["text"][8:].rstrip("…") for e in run if str(e.get("text", "")).startswith("loading ")), "?")
        print(f"== {model}")
        t_task = None
        for ev in run:
            kind, text = ev.get("type"), str(ev.get("text", ""))
            if kind == "task":
                t_task = ev["t"]
            elif kind == "log" and text.startswith("step "):
                st = re.search(r"\{(.*?)\}", text)
                nums = dict(re.findall(r"'(\w+)': ([\d.]+)", st.group(1))) if st else {}
                cmds = re.findall(r"'((?:open|click|dclick|rclick|type|key|look|done|tap|dtap|see|say|switch|scroll|wait|"
                                  r"confirm|point|drag|swipe)\b.*?)'(?:, |\])", text)
                at = f"+{ev['t'] - t_task:5.1f}s" if t_task else ""
                line = (f"   {at} first token {nums.get('first_token_s', '-'):>6}s | reply {nums.get('total_s', '-'):>6}s |"
                        f" in {nums.get('prompt_tokens', '-'):>5} out {nums.get('out_tokens', '-'):>4} | {len(cmds)} commands")
                if show:
                    line += ": " + " ; ".join(c[:26] for c in cmds)[:260]
                print(line)
            elif kind == "task_done":
                print("   TASK", {k: ev.get(k) for k in ("path", "outcome", "steps", "ms", "first_action_ms")})
            elif kind == "error":
                print("   error:", text[:200])
            elif kind == "say" and show:
                print("   say:", text[:120])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
