"""No model, network, customer credentials, desktop or Excel. Synthetic events only."""
from __future__ import annotations

from contextlib import contextmanager, redirect_stdout
from copy import deepcopy
import io
import json
import os
from pathlib import Path
from types import SimpleNamespace
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "benchmarks"))
import hosting
import hosting_fixture as fixed
import hosting_gate as gate
import hosting_isolation as isolated
import hosting_relay as relay
from hosting_report import aggregate
from hosting_visibility import native_label


def arguments(case="book1"):
    prompt, table, _ = gate.CASES[case]
    return {"request": prompt, "table": deepcopy(table)}


def response(case="book1"):
    _, table, area = gate.CASES[case]
    body = {"status": "ready", "preview_only": True, "workbook_accessed": False, "verified": False,
            "range": area, "data_range": {"book1": "F1:I1000", "holdout": "K9:O85", "quarter": "L4:Q126"}[case],
            "source": table["source"], "sum_cell": area.split(":")[1],
            "rows": {"book1": 1000, "holdout": 77, "quarter": 123}[case],
            "sort_by": table["sort_by"], "descending": table["descending"]}
    return {"content": [{"type": "text", "text": json.dumps(body)}], "structuredContent": body, "isError": False}


class PreviewGate(unittest.TestCase):
    def test_exact_projection(self):
        for case in gate.CASES:
            a = arguments(case)
            self.assertEqual(gate.verdict(case, "excel_preview", a)["arguments"], a)
            self.assertIsNone(gate.verdict(case, "execute", a))
            self.assertIsNone(gate.verdict(case, "execute", {**a, "mode": "apply"}))
            self.assertTrue(gate.verdict(case, "execute", {**a, "mode": "preview"}))
            self.assertIsNone(gate.verdict(case, "excel_preview", {**a, "mode": "preview"}))
            self.assertTrue(gate.verified(case, response(case), "excel_preview"))
        ascending = arguments("holdout")
        del ascending["table"]["descending"]
        self.assertTrue(gate.verdict("holdout", "excel_preview", ascending))

    def test_no_implicit_permissions_or_other_targets(self):
        for name in ("look", "observe", "inspect", "execute_fixture", "do", "note", "other"):
            self.assertIsNone(gate.verdict("book1", name, arguments()))
        for extra in [{"save": True}, {"save": 0}, {"rows": [[1]]}, {"descending": 1}, {"source": "A1"},
                      {"workbook": "another.xlsx"}, {"sheet": "Other"}, {"sum_by": 4.0}, {"yes": True}]:
            a = arguments()
            a["table"].update(extra)
            self.assertIsNone(gate.verdict("book1", "excel_preview", a))
        self.assertIsNone(gate.verdict("book1", "excel_preview", {**arguments(), "request": "different"}))

    def test_independent_response_judgment(self):
        for k, v in [("sum_cell", "A1"), ("data_range", "A2:B3"), ("rows", 5), ("preview_only", False),
                     ("workbook_accessed", True), ("sort_by", 1), ("descending", 1), ("verified", True)]:
            r = response()
            r["structuredContent"][k] = v
            r["content"][0]["text"] = json.dumps(r["structuredContent"])
            self.assertFalse(gate.verified("book1", r, "excel_preview"))
        changed = response()
        changed["structuredContent"]["range"] = "A1"
        self.assertFalse(gate.verified("book1", changed, "excel_preview"))

    def test_allowlist_even_blocks_other_safe_methods(self):
        messages = [
            {"id": i, "method": "tools/call", "params": {"name": name, "arguments": payload}}
            for i, (name, payload) in enumerate([("manual", {}), ("capabilities", {}),
                                                ("execute", {**arguments(), "mode": "preview"}),
                                                ("inspect", {"app": "example"}), ("excel_preview", arguments())])
        ]
        stream = io.BytesIO(b"".join((json.dumps(m) + "\n").encode() for m in messages))

        @contextmanager
        def fake_process(*args, **kwargs):
            self.assertNotIn("SENSITIVE_TEST", kwargs["env"])
            yield SimpleNamespace(stdin=io.BytesIO(), wait=lambda *_: 0)

        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"SystemRoot": tmp, "SENSITIVE_TEST": "dummy"}), \
                patch.object(gate.sys, "stdin", SimpleNamespace(buffer=stream)), redirect_stdout(io.StringIO()), \
                patch.object(gate.subprocess, "CREATE_NO_WINDOW", 0, create=True), \
                patch.object(gate.subprocess, "Popen", fake_process), \
                patch.object(gate, "query", return_value={"result": response()}) as query:
            audit = Path(tmp) / "events"
            gate.serve(audit, "book1", ["spacedive-core.exe", "--mcp"], preview_only=True)
            self.assertEqual(query.call_count, 1)
            self.assertEqual(query.call_args.args[1]["params"]["name"], "excel_preview")
            self.assertNotIn("Book1", audit.read_text("utf8"))


class Client(unittest.TestCase):
    def test_request_diagnostics_have_no_prompt_or_raw_values(self):
        for case in gate.CASES:
            a = arguments(case)
            text = a["request"]
            altered = [text, text.replace("。", "."), text.split("。", 1)[1],
                       text.rstrip("。").rsplit("。", 1)[0], "private input", None]
            report = {}
            for i, value in enumerate(altered):
                hosting.record_intent(report, case, "excel_preview", {**a, "request": value})
                self.assertEqual(report["intent_matches"], i == 0)
                self.assertTrue(all(type(v) is bool for v in report["request_checks"][-1].values()))
            diagnostics = report["request_checks"]
            self.assertTrue(all(diagnostics[0].values()))
            self.assertFalse(diagnostics[1]["same_punctuation"])
            self.assertTrue(diagnostics[1]["same_without_punctuation_or_space"])
            self.assertFalse(diagnostics[2]["first_sentence_present"])
            self.assertFalse(diagnostics[3]["last_sentence_present"])
            self.assertNotIn("private input", json.dumps(report))

    def test_native_label_does_not_treat_the_product_as_a_competitor(self):
        for name in ("computer-use", "cua_repl", "mcp__computer_use__read", "ComputerUse"):
            self.assertTrue(native_label(name))
        for name in ("spacedive", "spacedive/execute", "mock_computer_use", "computer_use_demo"):
            self.assertFalse(native_label(name))

    def test_claude_gate_separates_default_and_explicit_opt_in(self):
        for allow in [False, True]:
            events = [
                {"type": "system", "subtype": "init", "model": "claude-example", "skills": ["spacedive-desktop"],
                 "mcp_servers": [{"name": "spacedive", "status": "connected"}]},
                {"type": "assistant", "message": {"content": [
                    {"type": "tool_use", "name": "ToolSearch"},
                    {"type": "tool_use", "name": "mcp__spacedive__excel_preview", "input": arguments()}]}},
                {"type": "result", "subtype": "success", "usage": {"output_tokens": 42}, "num_turns": 3,
                 "result": "private response never stored", "permission_denials": [] if allow else [{}]},
            ]

            @contextmanager
            def fake(args, opts):
                self.assertEqual("--allowedTools" in args, allow)
                if allow:
                    self.assertEqual(args[args.index("--allowedTools") + 1], "mcp__spacedive__excel_preview")
                self.assertFalse(any("bypass" in s.lower() for s in args))
                self.assertIn("--strict-mcp-config", args)
                yield SimpleNamespace(proc=SimpleNamespace(stdin=io.BytesIO()))

            report = {"tools": []}
            with patch.object(hosting, "process", fake), patch.object(hosting, "receive", side_effect=events):
                hosting.claude("cli", {}, "fixture", "book1", report, preview_only=allow)
            with tempfile.TemporaryDirectory() as tmp:
                hosting.summarize(report, Path(tmp) / "missing")
            self.assertEqual(report["first_tool"], "ToolSearch")
            self.assertEqual(report["first_non_discovery"], "spacedive/excel_preview")
            self.assertTrue(report["intent_matches"])
            self.assertEqual(report["outcome"], "no_preview" if allow else "denied")
            self.assertNotIn("private", json.dumps(report))

    def test_cannot_label_intent_as_execution(self):
        r = {"tools": ["list_mcp_resources", "spacedive/execute"], "error": "approval_required"}
        with tempfile.TemporaryDirectory() as tmp:
            hosting.summarize(r, Path(tmp) / "missing")
        self.assertEqual(r["outcome"], "needs_approval")
        self.assertFalse(r["preview_validated"])
        self.assertEqual(r["first_non_discovery"], "spacedive/execute")

    def test_aggregate_only_matched_profiles(self):
        base = {"kind": "isolated_model_preview", "host": "claude", "case": "holdout", "arm": "prefer",
                "native_comparison": False, "outcome": "denied", "wall_ms": 125}
        grant = {**base, "authorization": "preview_only", "preview_validated": True, "outcome": "preview",
                 "gate_calls": [{"name": "excel_preview", "forwarded": True, "exact_request": True}]}
        grouped = aggregate([base, grant, {**base, "core_sha256": "another"}])
        self.assertEqual(len(grouped["groups"]), 3)
        for bad in [{**base, "outcome": "preview"}, {**base, "native_comparison": True},
                    {**grant, "gate_calls": []}, {**grant, "host": "codex"},
                    {**grant, "gate_calls": [{"name": "execute", "forwarded": True, "exact_request": True}]}]:
            with self.assertRaises(ValueError):
                aggregate([bad])

    def test_strict_gate_rejection_is_not_a_host_denial(self):
        row = {"kind": "isolated_model_preview", "host": "codex", "case": "book1", "arm": "prefer",
               "native_comparison": False, "outcome": "denied", "denials": 0, "gate_preview_only": True,
               "gate_calls": [{"name": "excel_preview", "forwarded": False, "exact_request": False}]}
        groups = aggregate([row, {**row, "gate_preview_only": False}])["groups"]
        self.assertEqual(len(groups), 2)
        for group in groups:
            self.assertEqual(group["cli_denials"], 0)
            self.assertEqual(group["gate_rejections"], 1)
            self.assertEqual(group["request_mismatches"], 1)
        for bad in ({"gate_preview_only": 1}, {"gate_calls": [{"name": "manual", "forwarded": True}]},
                    {"authorization": "preview_only", "host": "claude", "gate_preview_only": False}):
            with self.assertRaises(ValueError):
                aggregate([{**row, **bad}])

    def test_cli_environment_excludes_unrelated_providers(self):
        with patch.dict(os.environ, {"UNRELATED_SECRET": "dummy", "ANTHROPIC_AUTH_TOKEN": "test"}, clear=True):
            result = isolated.claude_process_environment({"env": {"HOME": "test"}})
            self.assertEqual(set(os.environ), {"ANTHROPIC_AUTH_TOKEN", "HOME"})
            self.assertIsNone(result["env"])
        with patch.dict(os.environ, {"ANTHROPIC_BASE_URL": "unused"}, clear=True):
            with self.assertRaises(isolated.Unavailable):
                isolated.claude_process_environment({"env": {}})

    @unittest.skipUnless(sys.platform == "win32", "Windows sharing modes")
    def test_synthetic_sign_in_link_rejects_writes_and_is_removed(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, alias = Path(tmp) / "dummy", Path(tmp) / "link"
            source.write_text("synthetic", encoding="ascii")
            try:
                with isolated._read_only(source, alias):
                    self.assertTrue(alias.samefile(source))
                    for p in (source, alias):
                        with self.assertRaises(OSError):
                            p.write_text("must fail", encoding="ascii")
            except OSError as exc:
                if exc.winerror == 1314:
                    self.skipTest("Windows cannot create symbolic links here")
                raise
            self.assertFalse(alias.is_symlink())
            self.assertEqual(source.read_text("ascii"), "synthetic")


class FixedFixture(unittest.TestCase):
    def test_fixed_identity_and_result(self):
        from excel_case import make_task
        task = make_task("owned.xlsx", "Fixture", fixed.COUNT, fixed.SEED, save=True)
        rows = task.pop("rows")
        task["source"] = "F2:I1001"
        self.assertTrue(fixed.matches_tool(task))
        self.assertEqual(sum(r[3] for r in rows), fixed.RESULT["total"])

    def test_ssh_accepts_no_transport_options_or_interpolated_paths(self):
        for host, path in [("-x@host", "D:/example"), ("user@host", "D:/../test"),
                           ("user@host.test", "D:/path & other")]:
            with self.assertRaises(isolated.Unavailable):
                relay.relay(host, path, Path("scratch"), {})

    def test_closed_schema_and_input_checks(self):
        expected = deepcopy(fixed.TABLE)
        tool = fixed.tool()
        self.assertEqual(tool["name"], "execute_fixture")
        self.assertEqual(set(tool["inputSchema"]["required"]), set(expected))
        self.assertFalse(tool["inputSchema"]["additionalProperties"])
        self.assertTrue(fixed.matches_tool(expected))
        for key, value in expected.items():
            self.assertEqual(tool["inputSchema"]["properties"][key]["enum"], [value])
            self.assertFalse(fixed.matches_tool({k: v for k, v in expected.items() if k != key}))
        for bad in [{"workbook": "other.xlsx"}, {"mode": "apply"}, {"yes": True}, {"save": 1},
                    {"rows": []}, {"source": "A1:D1"}, {"headers": ["=1"]}, {"sort_by": 4.0}]:
            self.assertFalse(fixed.matches_tool({**expected, **bad}))

    def test_single_use_marker_survives_gate_restarts(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            exact = {"name": "execute_fixture", "arguments": fixed.TABLE}
            self.assertTrue(relay.one_call(folder, {**exact, "name": "execute"}, .1)["isError"])
            self.assertFalse((folder / "requested").exists())
            (folder / "answer.json").write_text(fixed.canonical(fixed.RESULT), encoding="ascii")
            self.assertFalse(relay.one_call(folder, exact, .1)["isError"])
            self.assertTrue(relay.one_call(folder, exact, .1)["isError"])

    def test_no_result_or_wrong_total_cannot_succeed(self):
        for data in (None, {}, {**fixed.RESULT, "total": 10}, {**fixed.RESULT, "saved": False}):
            with tempfile.TemporaryDirectory() as tmp:
                folder = Path(tmp)
                if data is not None:
                    (folder / "answer.json").write_text(fixed.canonical(data), encoding="ascii")
                reply = relay.one_call(folder, {"name": "execute_fixture", "arguments": fixed.TABLE}, .01)
                self.assertTrue(reply["isError"])


if __name__ == "__main__":
    unittest.main()
