"""Aggregate checked trials only. No desktop interaction, model calls or file access."""
from __future__ import annotations

import json
import math
from collections import Counter, defaultdict
from itertools import combinations
from statistics import median


def stats(values):
    """Sample median and nearest-rank p95. Never fill absent measurements with zeros."""
    if not values:
        return {"n": 0, "p50": None, "p95": None}
    ordered = sorted(values)
    return {"n": len(values), "p50": round(median(ordered), 4),
            "p95": round(ordered[math.ceil(len(values) * .95) - 1], 4)}


def _rate(count, n):
    return {"count": count, "n": n, "rate": round(count / n, 6) if n else None}


_CONTEXT = ("suite", "client", "model", "source", "fresh", "neutral")
_LABEL = ("arm", "build")
_ARMS = {"native", "spacedive", "simulator", "both", "exclusive", "added"}
_ROUTES = {"native", "spacedive", "simulator", "other"}
_OUTCOMES = {"pass", "wrong", "timeout", "failed", "blocked", "denied", "interrupted", "setup_error"}


def _validate(r):
    if not isinstance(r, dict) or set(r) - set((*_CONTEXT, *_LABEL, "id", "available", "route",
                                                "outcome", "ms", "calls", "tokens")):
        raise ValueError("unknown fields")
    for k in ("suite", "client", "model", "id", "build"):
        if not isinstance(r.get(k), str) or not r[k].strip():
            raise ValueError(f"missing {k}")
    if type(r.get("fresh")) is not bool or type(r.get("neutral")) is not bool:
        raise ValueError("fresh and neutral must be booleans")
    arm, source = r.get("arm"), r.get("source")
    if arm not in _ARMS or source not in ("host", "script", "simulation") or r.get("outcome") not in _OUTCOMES:
        raise ValueError("invalid arm, source or outcome")
    if (arm == "simulator") != (source == "simulation"):
        raise ValueError("a simulator must be labeled simulator and simulation")
    if arm in ("native", "both", "exclusive", "added") and source != "host":
        raise ValueError("this arm requires a host trace")
    for k in ("available", "route"):
        if not isinstance(r.get(k), list) or not set(r[k]) <= _ROUTES:
            raise ValueError(f"bad {k}")
    available, route = set(r["available"]), set(r["route"])
    if not route <= available or ("simulator" in available and arm != "simulator"):
        raise ValueError("invalid route or simulated tool")
    if arm in ("added", "exclusive") and "native" in available:
        raise ValueError("native tool available for added or exclusive run")
    if arm in ("native", "spacedive", "simulator") and route - {arm}:
        raise ValueError("forced arm mixed with other tools")
    if r["outcome"] == "pass" and not route:
        raise ValueError("a desktop task cannot pass without an actual route")
    ms = r.get("ms")
    if type(ms) not in (int, float) or not math.isfinite(ms) or ms <= 0:
        raise ValueError("ms must be positive and finite")
    for k in ("calls", "tokens"):
        if k in r and (type(r[k]) is not int or r[k] < 0):
            raise ValueError(f"bad {k}")


def _summary(rows):
    passed = [r for r in rows if r["outcome"] == "pass"]
    result = {"success": _rate(len(passed), len(rows)),
              "outcomes": dict(sorted(Counter(r["outcome"] for r in rows).items())),
              "elapsed_ms_all": stats([r["ms"] for r in rows]),
              "elapsed_ms_passed": stats([r["ms"] for r in passed]),
              "calls": stats([r["calls"] for r in rows if "calls" in r]),
              "tokens": stats([r["tokens"] for r in rows if "tokens" in r])}
    if rows[0]["arm"] == "both":
        # No attempt, timeout, and an incorrect result stay in their denominators.
        visible = [r for r in rows if {"spacedive", "native"} <= set(r["available"])]
        eligible = [r for r in visible if r["fresh"] and r["neutral"]]
        result["both_visible"] = _rate(len(visible), len(rows))
        result["natural_first"] = _rate(sum(r["route"][:1] == ["spacedive"] for r in eligible), len(eligible))
        alone = sum(r["outcome"] == "pass" and set(r["route"]) == {"spacedive"} for r in eligible)
        result["natural_spacedive_only_pass"] = _rate(alone, len(eligible))
        result["native_fallbacks"] = sum("native" in r["route"] and r["route"][0] == "spacedive"
                                         for r in eligible)
    return result


def _paired(a, b):
    ids = a.keys() & b.keys()
    good = [i for i in sorted(ids) if a[i]["outcome"] == b[i]["outcome"] == "pass"]
    return {"matched": len(ids), "unmatched_a": len(a) - len(ids), "unmatched_b": len(b) - len(ids),
            "both_passed": len(good), "a_ms": stats([a[i]["ms"] for i in good]),
            "b_ms": stats([b[i]["ms"] for i in good]),
            "b_faster": sum(b[i]["ms"] < a[i]["ms"] for i in good)}


def report(lines):
    cohorts = defaultdict(lambda: defaultdict(dict))
    for line_no, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            r = json.loads(line)
            _validate(r)
            run = cohorts[tuple(r[k] for k in _CONTEXT)][tuple(r[k] for k in _LABEL)]
            if r["id"] in run:
                raise ValueError("duplicate trial ID within arm")
            run[r["id"]] = r
        except (ValueError, TypeError, OverflowError) as exc:
            raise ValueError(f"line {line_no}: {exc}") from None
    if not cohorts:
        raise ValueError("no task records")
    result = []
    for ctx, runs in sorted(cohorts.items()):
        groups, comparisons = [], []
        for label in sorted(runs):
            groups.append({**dict(zip(_LABEL, label)), **_summary(list(runs[label].values()))})
        for a, b in combinations(sorted(runs), 2):
            if a[0] not in ("native", "spacedive") or b[0] not in ("native", "spacedive"):
                continue
            comparisons.append({"a": dict(zip(_LABEL, a)), "b": dict(zip(_LABEL, b)),
                                **_paired(runs[a], runs[b])})
        result.append({**dict(zip(_CONTEXT, ctx)), "groups": groups, "paired": comparisons})
    return {"kind": "tasks", "cohorts": result}
