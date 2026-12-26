"""Run from a trusted Windows source checkout when changing the MCP catalog."""
import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from spacedive import mcp  # noqa: E402


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    catalog = {"instructions": mcp.SHORT, "tools": mcp.TOOLS, "protocols": list(mcp.PROTOCOLS), "worker_version": mcp.VERSION}
    p = HERE / "catalog.json"
    if args.check:
        if json.loads(p.read_text("utf-8")) != catalog:
            raise SystemExit("MCP catalog changed. Re-export it before building.")
    else:
        p.write_text(json.dumps(catalog, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
