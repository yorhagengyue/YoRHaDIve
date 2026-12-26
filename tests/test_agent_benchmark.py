"""Synthetic fixtures for the benchmark tools. No model, desktop, or Office required."""
from __future__ import annotations

import io
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "benchmarks"))
from agent import ProbeError, probe, sample  # noqa: E402
from backends import check_catalog  # noqa: E402
from agent_report import report, stats  # noqa: E402
from excel_case import check_grid, check_saved, make_task  # noqa: E402


SERVER = """
import json, os, subprocess, sys, time
mode = sys.argv[1]
for line in sys.stdin:
    req = json.loads(line)
    method = req["method"]
    result = {}
    if method == "initialize":
        assert not os.path.exists(os.environ["SPACEDIVE_NOTES"])
        result = {"serverInfo":{"name":"test","version":"1"}, "capabilities":{"tools":{}},
                  "protocolVersion":req["params"]["protocolVersion"]}
        print(json.dumps({"jsonrpc":"2.0","method":"notifications/message","params":{}}),flush=True)
    elif method == "notifications/initialized":
        continue
    elif method == "tools/list":
        if mode == "stall":
            # The subprocess deliberately inherits the pipe. It must also be stopped.
            subprocess.Popen([sys.executable, "-c",
                "import pathlib,sys,time; time.sleep(1.2); pathlib.Path(sys.argv[1]).touch()", sys.argv[2]])
            time.sleep(10)
        result = {"tools":[{"name":name,"inputSchema":{"type":"object"}}
                          for name in ("look","do","manual","capabilities")]}
    elif method == "tools/call":
        assert req["params"]["name"] in ("manual","capabilities")
        result = {"content":[{"type":"text","text":"private text"}],"isError":mode=="tool_error"}
    else:
        assert method == "ping"
    if mode == "bad_json":
        print("debug output",flush=True)
    print(json.dumps({"jsonrpc":"2.0","id":req["id"]+(mode=="wrong_id"),"result":result}),flush=True)
"""


class PackagedRoutes(unittest.TestCase):
    def test_three_catalogs_with_same_version(self):
        baseline = {"look", "do", "note", "manual"}
        python = baseline | {"inspect", "execute", "capabilities", "excel_info", "write_text"}
        native = python | {"observe", "excel_preview", "workflow", "status", "cancel"}
        for seen, names in enumerate((baseline, python, native)):
            for wanted in range(3):
                with self.subTest(seen=seen, wanted=wanted):
                    if wanted == seen:
                        check_catalog(names, baseline=wanted == 0, native=wanted == 2)
                    else:
                        with self.assertRaisesRegex(ProbeError, "baseline_or_release"):
                            check_catalog(names, baseline=wanted == 0, native=wanted == 2)


class Stdio(unittest.TestCase):
    @staticmethod
    def command(mode, *args):
        return [sys.executable, "-c", SERVER, mode, *args]

    def test_wire_and_sizes(self):
        result = probe(self.command("ok"), runs=2, warm=3, required=["look", "do"])
        self.assertEqual((result["ok"], result["failed"]), (2, 0))
        summary = result["metrics"]
        self.assertEqual(summary["ready_ms"]["n"], 2)
        self.assertEqual(summary["warm_call_ms"]["n"], 6)
        self.assertGreater(summary["reply_bytes"]["p50"], 10)
        self.assertNotIn("private text", json.dumps(result))
        for row in result["samples"]:
            self.assertGreaterEqual(row["first_result_ms"], row["ready_ms"] + row["first_call_ms"])
            self.assertEqual(row["version"], "1")

    def test_catalog_only(self):
        result = sample(self.command("tool_error"), tool="none")
        self.assertTrue(result["ok"])
        self.assertNotIn("first_call_ms", result)
        self.assertEqual(len(result["ping_ms"]), 3)
        with self.assertRaises(ValueError):
            sample(self.command("ok"), tool="do")

    def test_bad_samples_fail_without_making_the_fast_path_look_better(self):
        for mode in ("wrong_id", "bad_json", "tool_error"):
            with self.subTest(mode=mode):
                result = probe(self.command(mode), runs=1)
                self.assertEqual(result["failed"], 1)
                self.assertEqual(result["metrics"], {})
        row = sample(self.command("ok"), required=["not_here"])
        self.assertEqual(row["stage"], "tools/list")
        self.assertFalse(row["ok"])

    def test_timeout_kills_our_worker_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            marker = Path(tmp) / "survived"
            row = sample(self.command("stall", str(marker)), timeout=.5)
            self.assertEqual(row["stage"], "tools/list")
            self.assertEqual(row["error"], "timeout")
            time.sleep(1.1)
            self.assertFalse(marker.exists())


def case(case_id, **changes):
    return {"suite": "desktop", "id": case_id, "client": "test", "model": "example",
            "source": "host", "fresh": True, "neutral": True, "arm": "both", "build": "a",
            "available": ["native", "spacedive"], "route": ["spacedive"], "outcome": "pass",
            "ms": 1000, **changes}


def compile_report(*rows):
    return report([json.dumps(row) for row in rows])["cohorts"]


class Records(unittest.TestCase):
    def test_natural_first_vs_success(self):
        group = compile_report(case("a"), case("b", route=["native"]),
                               case("c", route=["spacedive", "native"]),
                               case("d", route=[], outcome="timeout"),
                               case("e", available=[], route=[], outcome="setup_error"))[0]["groups"][0]
        self.assertEqual(group["success"]["rate"], .6)
        self.assertEqual(group["both_visible"]["rate"], .8)
        self.assertEqual(group["natural_first"], {"count": 2, "n": 4, "rate": .5})
        self.assertEqual(group["natural_spacedive_only_pass"]["rate"], .25)
        self.assertEqual(group["native_fallbacks"], 1)

    def test_forcing_or_reusing_excluded(self):
        cohorts = compile_report(case("a", neutral=False), case("b", fresh=False))
        self.assertEqual(len(cohorts), 2)
        for cohort in cohorts:
            self.assertIsNone(cohort["groups"][0]["natural_first"]["rate"])

    def test_same_id_same_conditions_both_successful(self):
        rows = [
            case("a", arm="native", route=["native"], ms=900),
            case("b", arm="native", route=["native"], ms=1900),
            case("c", arm="native", route=["native"], ms=1000),
            case("a", arm="spacedive", ms=400),
            case("b", arm="spacedive", outcome="wrong", ms=10),
            case("d", arm="spacedive"),
        ]
        ab = compile_report(*rows)[0]["paired"][0]
        self.assertEqual((ab["matched"], ab["unmatched_a"], ab["unmatched_b"]), (2, 1, 1))
        self.assertEqual((ab["both_passed"], ab["b_faster"]), (1, 1))
        self.assertEqual((ab["a_ms"]["p50"], ab["b_ms"]["p50"]), (900, 400))
        self.assertEqual(stats([5, 4, 12, 1]), {"n": 4, "p50": 4.5, "p95": 12})

    def test_ambiguous_or_duplicate_records_are_rejected(self):
        with self.assertRaises(ValueError):
            compile_report(case("a"), case("a"))
        for changes in ({"source": "script"}, {"source": "simulation"}, {"route": []},
                        {"available": []}, {"ms": -1}, {"ms": float("nan")}, {"fresh": "true"},
                        {"arm": "native"}, {"tokens": True}, {"prompt": "do not log"}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                compile_report(case("a", **changes))


def workbook(task, *, include_source=False):
    """A small .xlsx fixture with a non-default worksheet path and shared strings."""
    out = io.BytesIO()
    row = task["rows"][0]
    with ZipFile(out, "w") as book:
        book.writestr("xl/workbook.xml",
                      '<workbook xmlns:r="ref"><sheets><sheet r:id="r3" name="销售"/></sheets></workbook>')
        book.writestr("xl/_rels/workbook.xml.rels",
                      '<Relationships><Relationship Id="r3" Target="worksheets/sheet3.xml"/></Relationships>')
        book.writestr("xl/sharedStrings.xml", f'<sst><si><t>{row[0]}</t></si></sst>')
        headers = "".join(f'<c r="{c}1" t="inlineStr"><is><t>{t}</t></is></c>' for c, t in zip("ABCD", task["headers"]))
        cells = "".join(f'<c r="{c}2"><v>{v}</v></c>' for c, v in zip("BCD", row[1:]))
        if include_source:
            cells += '<c r="F2" t="s"><v>0</v></c>'
            cells += "".join(f'<c r="{c}2"><v>{v}</v></c>' for c, v in zip("GHI", row[1:]))
        book.writestr("xl/worksheets/sheet3.xml",
                      f'<worksheet><sheetData><row>{headers}</row><row><c r="A2" t="s"><v>0</v></c>{cells}</row>'
                      '<row><c r="D3"><f>SUM(D2:D2)</f><v>60</v></c></row></sheetData></worksheet>')
    out.seek(0)
    return out


class ExcelFixture(unittest.TestCase):
    def test_1000_rows(self):
        task = make_task("sample")
        self.assertEqual(task, make_task("sample"))
        self.assertNotEqual(task, make_task("sample", seed=2))
        rows = sorted(task["rows"], key=lambda r: r[3], reverse=True)
        grid = [task["headers"], *rows, [None, None, None, 30_030_000]]
        self.assertEqual(check_grid(task, grid, "=SUM(D2:D1001)"), [])
        self.assertTrue(check_grid(task, grid, "=SUM(D2:D1000)"))
        grid[1], grid[2] = grid[2], grid[1]
        self.assertTrue(check_grid(task, grid, "=SUM(D2:D1001)"))

    def test_verify_persisted_sheet_independently(self):
        task = make_task("sample", sheet="销售", count=1)
        self.assertEqual(check_saved(task, workbook(task)), [])
        self.assertTrue(check_saved(dict(task, sheet="other"), workbook(task)))
        self.assertTrue(check_saved(task, io.BytesIO(b"damaged")))

    def test_source_range_checked_after_save(self):
        task = make_task("sample", sheet="销售", count=1)
        self.assertEqual(check_saved(task, workbook(task, include_source=True), check_source=True), [])
        self.assertTrue(check_saved(task, workbook(task), check_source=True))


if __name__ == "__main__":
    unittest.main()
