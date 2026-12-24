"""A name that is used but was never imported is no error until that line is reached: a box that should have come up under the orb did not
come, with every test passed. So every name that the functions take from their module is looked for there."""
from __future__ import annotations

import builtins
import dis
import importlib
import os
import sys
import types
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def taken(code: types.CodeType):
    """(line, name) of all that this code and the functions in it take from the module."""
    line = code.co_firstlineno
    for i in dis.get_instructions(code):
        line = i.positions.lineno or line if i.positions else line
        if i.opname in ("LOAD_GLOBAL", "LOAD_NAME"):
            yield line, i.argval
    for inner in code.co_consts:
        if isinstance(inner, types.CodeType):
            yield from taken(inner)


def missing(source: str, name: str, there: dict) -> list[str]:
    made = {n for c in _all(compile(source, name, "exec")) for n in c.co_names if c.co_flags & 2 == 0}        # what a class body or the module makes itself
    return [f"{Path(name).name}:{line} {n}" for line, n in taken(compile(source, name, "exec")) if n not in there and n not in made and not hasattr(builtins, n)]


def _all(code: types.CodeType):
    yield code
    for inner in code.co_consts:
        if isinstance(inner, types.CodeType):
            yield from _all(inner)


class Names(unittest.TestCase):
    def test_every_name_is_there(self):
        looked, wrong = 0, []
        files = [f.relative_to(ROOT).with_suffix("").parts for f in (ROOT / "spacedive").rglob("*.py")]
        # (what lies in `mac` goes by the names of the Windows files it stands in for: see spacedive/__init__.py)
        for name in sorted({".".join(x for x in parts if x != "mac") for parts in files if sys.platform != "win32" or "mac" not in parts}):
            if name.endswith("__main__"):
                continue
            try:
                m = importlib.import_module(name.removesuffix(".__init__"))
            except (ImportError, AttributeError):
                if sys.platform == "win32" or name not in ("spacedive.person", "spacedive.sheet"):
                    raise
                continue                           # (only there on Windows)
            looked += 1
            wrong += missing(Path(m.__file__).read_text(encoding="utf-8"), m.__file__, vars(m))
        self.assertGreater(looked, 30)
        self.assertEqual(sorted(set(wrong)), [])

    def test_it_finds_one_that_is_not(self):
        source = "import os\nclass A:\n    n = 3\n    m = n\n    def f(self):\n        return [QPoint(x) for x in os.sep]\n"
        there: dict = {}
        exec(compile(source, "x.py", "exec"), there)  # noqa: S102
        self.assertEqual(missing(source, "x.py", there), ["x.py:6 QPoint"])


if __name__ == "__main__":
    unittest.main()
