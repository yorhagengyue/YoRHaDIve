"""Synthetic Excel task and an independent, read-only check of its persisted cells.

This file deliberately imports neither Excel nor the executor. The expected order,
sum, and formula come from the *input* rows. Pass a clean copy of them to the runner.
"""
from __future__ import annotations

import math
import posixpath
import random
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile


def make_task(workbook: str, sheet: str = "Sheet1", count: int = 1000, seed: int = 1,
              *, save: bool = False) -> dict:
    """Unique amounts avoid sort ties. All numbers are exact even in binary64."""
    if not 1 <= count <= 10_000:
        raise ValueError("count must be between 1 and 10000")
    rng = random.Random(seed)
    rows = []
    order = list(range(1, count + 1))
    rng.shuffle(order)
    for i in order:
        units = rng.choice((1, 2, 3, 4, 5, 6, 10, 12))
        rows.append([f"Item-{i:05d}", units, 60 * i // units, 60 * i])
    return {"workbook": str(workbook), "sheet": sheet, "start": "A1",
            "headers": ["Item", "Units", "Price", "Amount"], "rows": rows,
            "sort_by": 4, "descending": True, "sum_by": 4, "save": save}


def check_grid(task: dict, rows, formula: str) -> list[str]:
    """Check A1:D(n+2) including the header, row integrity and cached SUM value."""
    source = task["rows"]
    n = len(source)
    if len(rows) != n + 2 or any(len(r) != 4 for r in rows):
        return [f"Expected {n + 2} rows and four columns"]
    errors = []
    if list(rows[0]) != task["headers"]:
        errors.append("Incorrect headers")
    for i, row in enumerate(sorted(source, key=lambda r: r[3], reverse=True), 1):
        if list(rows[i]) != row or any(isinstance(x, bool) for x in rows[i]):
            errors.append(f"Incorrect sort or row contents at row {i + 1}")
            break
    if any(value not in (None, "") for value in rows[-1][:3]):
        errors.append("Unexpected value in summary row")
    total = rows[-1][-1]
    if total != sum(r[3] for r in source) or isinstance(total, bool):
        errors.append("Incorrect or missing SUM result")
    if str(formula).strip().upper().removeprefix("=") != f"SUM(D2:D{n + 1})":
        errors.append("Incorrect or missing SUM formula")
    return errors


def _xml(book: ZipFile, part: str):
    # Only small, newly generated benchmark files are in scope. Nothing is extracted.
    if book.getinfo(part).file_size > 16 * 1024 * 1024:
        raise ValueError("oversized XML")
    return ET.fromstring(book.read(part))


def _text(node) -> str:
    # Plain and rich strings, excluding phonetic annotations.
    return "".join(t.text or "" for t in node.findall("{*}t") + node.findall("{*}r/{*}t"))


def _sheet(book: ZipFile, name: str):
    wb = _xml(book, "xl/workbook.xml")
    sheet = next(s for s in wb.findall("{*}sheets/{*}sheet") if s.get("name") == name)
    rid = next(v for k, v in sheet.items() if k.endswith("}id"))
    rels = _xml(book, "xl/_rels/workbook.xml.rels")
    rel = next(r for r in rels if r.get("Id") == rid and r.get("TargetMode") != "External")
    target = posixpath.normpath(posixpath.join("xl", rel.attrib["Target"])).lstrip("/")
    return _xml(book, target)


def _value(cell, strings: list[str]):
    kind = cell.get("t", "n")
    if kind == "inlineStr":
        return _text(cell.find("{*}is"))
    raw = cell.findtext("{*}v")
    if kind == "s":
        if not raw or not raw.isdecimal():
            raise ValueError("malformed shared string index")
        return strings[int(raw)]
    if kind == "n" and raw:
        value = float(raw)
        if math.isfinite(value):
            return value
    if kind == "n" and raw is None:
        return None
    raise ValueError("unexpected cell type")


def check_saved(task: dict, path: str | Path, *, check_source=False) -> list[str]:
    """Read the saved cells. Optionally also verify the fixture's F2:I... source."""
    try:
        with ZipFile(path) as book:
            shared = "xl/sharedStrings.xml"
            strings = [_text(s) for s in _xml(book, shared)] if shared in book.namelist() else []
            sheet = _sheet(book, task["sheet"])
            n = len(task["rows"]) + 2
            wanted = {f"{c}{i}" for i in range(1, n + 1) for c in "ABCD"}
            if check_source:
                wanted.update(f"{c}{i}" for i in range(2, n) for c in "FGHI")
            data = {}
            formula = ""
            for cell in sheet.iterfind("{*}sheetData/{*}row/{*}c"):
                ref = cell.get("r")
                if ref not in wanted:
                    continue
                if ref in data:
                    return [f"Duplicate cell {ref}"]
                f = cell.find("{*}f")
                if f is not None:
                    if ref != f"D{n}":
                        return [f"Unexpected formula at {ref}"]
                    formula = f.text or ""
                data[ref] = _value(cell, strings)
            grid = [[data.get(f"{c}{i}") for c in "ABCD"] for i in range(1, n + 1)]
            errors = check_grid(task, grid, formula)
            if check_source:
                for i, expected in enumerate(task["rows"], 2):
                    if [data.get(f"{c}{i}") for c in "FGHI"] != list(expected):
                        errors.append(f"Changed or missing source row {i}")
                        break
            return errors
    except (OSError, BadZipFile, ET.ParseError, ValueError, KeyError, IndexError, StopIteration,
            AttributeError, RuntimeError) as exc:
        return [f"Unreadable workbook or missing sheet ({type(exc).__name__})"]
