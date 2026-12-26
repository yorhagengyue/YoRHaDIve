"""Group isolated real-client previews. Never pool generations or permission modes."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path

if __package__:
    from .agent_report import stats
    from .hosting_gate import CASES
else:
    from agent_report import stats
    from hosting_gate import CASES

KEYS = ("core_sha256", "source_sha256", "skill_sha256", "host", "cli", "model", "arm",
        "authorization", "gate_preview_only")


def aggregate(records):
    groups = defaultdict(list)
    for record in records:
        if (record.get("kind") != "isolated_model_preview" or record.get("native_comparison") is not False
                or record.get("host") not in ("codex", "claude") or record.get("case") not in CASES):
            raise ValueError("expected isolated preview reports")
        if record.get("outcome") == "preview" and not record.get("preview_validated"):
            raise ValueError("a preview needs independently checked output")
        if record.get("preview_validated") and not any(
                c.get("name") in ("execute", "excel_preview") and c.get("forwarded") and c.get("exact_request")
                for c in record.get("gate_calls", [])):
            raise ValueError("validated preview without an observed matching server call")
        # First-generation probes had no preauthorization option.
        row = {"authorization": "no_grants", **record}
        if row["authorization"] not in ("no_grants", "preview_only"):
            raise ValueError("unexpected permission mode")
        # Legacy trials predate --strict-preview. Only a one-tool grant
        # implied a restricted gate then. Never merge distinct gate modes.
        grant = row["authorization"] == "preview_only"
        row.setdefault("gate_preview_only", grant)
        if type(row["gate_preview_only"]) is not bool:
            raise ValueError("invalid gate mode")
        if grant and (row["host"] != "claude" or not row["gate_preview_only"]):
            raise ValueError("preview-only grant violated")
        if row["gate_preview_only"] and any(
                c.get("forwarded") and c.get("name") != "excel_preview" for c in row.get("gate_calls", [])):
            raise ValueError("preview-only gate violated")
        groups[tuple(row.get(k) for k in KEYS)].append(row)
    if not groups:
        raise ValueError("no reports")
    result = []
    for key, rows in groups.items():
        def count(field):
            return dict(sorted(Counter(r.get(field) or "none" for r in rows).items()))

        def measure(field):
            return stats([r[field] for r in rows if r.get(field) is not None])

        def total_tokens(r):
            t = r.get("tokens") or {}
            if "totalTokens" in t:
                return t["totalTokens"]
            if "input_tokens" in t and "output_tokens" in t:
                return sum(t.get(k, 0) for k in ("input_tokens", "output_tokens", "cache_creation_input_tokens",
                                                "cache_read_input_tokens"))

        totals = [n for r in rows if (n := total_tokens(r)) is not None]
        costs = [r["cost_usd_reported"] for r in rows if r.get("cost_usd_reported") is not None]
        result.append({
            **dict(zip(KEYS, key)), "n": len(rows), "cases": count("case"), "first_tool": count("first_tool"),
            "first_non_discovery": count("first_non_discovery"),
            "outcomes": count("outcome"), "errors": count("error"),
            "backend_errors": count("backend_error"), "intent_known": sum("intent_matches" in r for r in rows),
            "intent_matches": sum(r.get("intent_matches") is True for r in rows),
            "catalog_verified": sum(bool(r.get("catalog_verified")) for r in rows),
            "approved_server_previews": sum(bool(r.get("preview_validated")) for r in rows),
            "cli_denials": sum(r.get("denials", 0) for r in rows),
            "gate_rejections": sum(c.get("forwarded") is False for r in rows for c in r.get("gate_calls", [])),
            "request_mismatches": sum(c.get("exact_request") is False for r in rows for c in r.get("gate_calls", [])),
            "wall_ms": measure("wall_ms"), "turn_ms": measure("turn_ms"), "turns": measure("turns"),
            "tokens_including_cache": stats(totals), "reported_cost_usd": round(sum(costs), 8) if costs else None,
            "cleaned": sum(bool(r.get("cleaned")) for r in rows),
        })
    return {"kind": "isolated_model_summary", "trials": sum(map(len, groups.values())),
            "native_comparison": False, "workbook_edits": False,
            "groups": sorted(result, key=lambda g: tuple(str(g[k] or "") for k in KEYS))}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="+", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if len(set(p.resolve() for p in args.files)) != len(args.files):
        parser.error("duplicate report path")
    summary = aggregate(json.loads(p.read_text("utf-8-sig")) for p in args.files)
    if args.out:
        with args.out.open("x", encoding="utf8") as out:
            json.dump(summary, out, indent=2)
    else:
        print(json.dumps(summary, indent=2))
