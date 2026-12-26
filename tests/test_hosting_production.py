"""Pure production-catalog boundary tests. No model, sign-in, desktop or Office."""
from copy import deepcopy
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "benchmarks"))
import hosting_production as controller
import hosting_production_client as client
import hosting_production_gate as gate
from hosting_fixture import canonical
from hosting_isolation import Unavailable


def receipt():
    body = {**gate.DETAIL, "total": float(gate.DETAIL["total"])}
    return {"isError":False, "content":[{"type":"text","text":json.dumps(body)}],
            "structuredContent":body,"_meta":{"spacedive/plan":deepcopy(gate.PLAN)}}


class ProductionScope(unittest.TestCase):
    def test_reject_nonliteral_json_or_duplicate_authorization_fields(self):
        for raw in ['{"mode":"preview","mode":"apply"}', '{"a": NaN}', '{"x":{"save":true,"save":false}}']:
            with self.assertRaises(Unavailable):
                gate.strict_json(raw)

    def test_full_catalog_cannot_lose_or_weaken_the_write_tool(self):
        listing = {"tools":[{"name":n,"annotations":{"readOnlyHint":False,"destructiveHint":True}}
                            for n in sorted(gate.NAMES)]}
        self.assertEqual(len(gate.catalog_hash(listing)),64)
        for malformed in ({"tools":listing["tools"][:-1]}, {**listing,"nextCursor":"more"},
                          {"tools":listing["tools"]+[{"name":"execute_fixture"}]}):
            with self.assertRaises(Unavailable):
                gate.catalog_hash(malformed)
        next(t for t in listing["tools"] if t["name"]=="execute")["annotations"]["destructiveHint"]=False
        with self.assertRaises(Unavailable):
            gate.catalog_hash(listing)

    def test_gate_cannot_act_on_any_other_inputs(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            base = deepcopy(gate.REQUEST)
            invalid = [None,{}, {"name":"execute"}, {**base, "yes":True},
                       *[{**base,"name":name} for name in gate.NAMES-{"execute"}]]
            for field, value in [("workbook","Other.xlsx"),("source","A1:D1"),("save",1),("save",False),
                                 ("sort_by",4.0),("sheet","private"),("headers",["=1"]),("mode","apply")]:
                attempt=deepcopy(base)
                attempt["arguments"]["table"][field]=value
                invalid.append(attempt)
            for field, value in [("request","different"),("yes",True),("mode","preview")]:
                attempt=deepcopy(base)
                attempt["arguments"][field]=value
                invalid.append(attempt)
            for packet in invalid:
                self.assertTrue(gate.once(folder,packet,"a"*64,.001)["isError"])
            self.assertFalse((folder/"incoming.json").exists())
            log=(folder/"events.jsonl").read_text("utf8")
            self.assertNotIn("Other.xlsx",log)
            self.assertNotIn("private",log)

    def test_transport_metadata_is_discarded_before_the_one_shot_call(self):
        with TemporaryDirectory() as tmp:
            folder=Path(tmp)
            raw={**deepcopy(gate.REQUEST),"_meta":{"progressToken":"not forwarded"}}
            (folder/"answer.json").write_text(canonical(receipt()),"ascii")
            self.assertEqual(gate.once(folder,raw,"a"*64,.1),receipt())
            packet=json.loads((folder/"incoming.json").read_text("ascii"))
            self.assertEqual(packet,{"request":gate.REQUEST,"catalog":"a"*64})
            self.assertTrue(gate.once(folder,gate.REQUEST,"a"*64,.1)["isError"])

    def test_failure_cannot_be_replayed(self):
        for incoming in (None,{}, {"isError":False}, {**receipt(),"private":"extra"}):
            with TemporaryDirectory() as tmp:
                folder=Path(tmp)
                if incoming is not None:
                    (folder/"answer.json").write_text(canonical(incoming),"ascii")
                self.assertTrue(gate.once(folder,gate.REQUEST,"a"*64,.001)["isError"])
                (folder/"answer.json").write_text(canonical(receipt()),"ascii")
                self.assertTrue(gate.once(folder,gate.REQUEST,"a"*64,.001)["isError"])

    def test_second_boundary_rechecks_payload_and_only_binds_workbook(self):
        report={"invocations":0,"catalog_sha256":"catalog","core_sha256":"build",
                "source_sha256":"worker","skill_sha256":"skill"}
        packet={"invocation":deepcopy(gate.REQUEST),"catalog":"catalog","core":"build","source":"worker","skill":"skill"}
        table={**gate.INTENT["table"],"workbook":"temporary-test-only.xlsx"}
        apply=Mock()
        bad=deepcopy(packet)
        bad["invocation"]["arguments"]["table"]["sheet"]="another"
        for wrong in (bad,{**packet,"core":"other"},{**packet,"skill":"other"},{**packet,"yes":True}):
            with self.assertRaises(Unavailable):
                controller.execute_once(wrong,report,table,apply)
        apply.assert_not_called()
        controller.execute_once(packet,report,table,apply)
        expected=deepcopy(gate.REQUEST)
        expected["arguments"]["table"]["workbook"]=table["workbook"]
        apply.assert_called_once_with(expected)
        self.assertEqual(packet["invocation"],gate.REQUEST)
        with self.assertRaises(Unavailable):
            controller.execute_once(packet,report,table,apply)
        self.assertEqual(apply.call_count,1)

    def test_reply_must_match_verified_cells_and_plan(self):
        self.assertTrue(gate.checked_result(receipt()))
        for change in ({"total":1},{"verified":1},{"saved":False},{"range":"A1"},{"source":"private"}):
            reply=receipt()
            reply["structuredContent"].update(change)
            reply["content"][0]["text"]=canonical(reply["structuredContent"])
            self.assertFalse(gate.checked_result(reply))
        reply=receipt()
        reply["_meta"]["spacedive/plan"]["stages"].remove("save")
        self.assertFalse(gate.checked_result(reply))

    def test_no_wildcards_or_unrestricted_client_mode(self):
        argv=client.claude_args("cli","profile")
        self.assertEqual(argv[argv.index("--allowedTools")+1:],["mcp__spacedive__execute"])
        self.assertEqual(argv[argv.index("--tools")+1],"Skill,ToolSearch")
        self.assertEqual(argv[argv.index("--permission-mode")+1],"manual")
        self.assertEqual(argv[argv.index("--max-budget-usd")+1],"0.12")
        self.assertIn("--strict-mcp-config",argv)
        self.assertNotIn("bypass"," ".join(argv).lower())
        for host,folder in (("-o@host","D:/temp"),("u@host","C:/../s"),("u@host","C:/bad&command")):
            with self.assertRaises(Unavailable):
                controller.launcher(SimpleNamespace(host="claude",peer=host,directory=folder,offline=False))


if __name__ == "__main__":
    unittest.main()
