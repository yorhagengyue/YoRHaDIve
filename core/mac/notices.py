"""Collect license notices from the exact locked crates in the build graph."""
import json
import pathlib
import subprocess
import sys

sources = {}
for manifest in sys.argv[1:]:
    output = subprocess.check_output(["cargo", "metadata", "--locked", "--format-version", "1",
                                      "--filter-platform", "aarch64-apple-darwin", "--manifest-path", manifest])
    for package in json.loads(output)["packages"]:
        if package["source"] is None:
            continue
        sources[package["name"], package["version"]] = package

print("Spacedive 2.3.0   ·   Third-party software notices\n")
for key, crate in sorted(sources.items()):
    folder = pathlib.Path(crate["manifest_path"]).parent
    print("\n" + "=" * 72)
    print(*key, crate["license"] or "")
    print("https://crates.io/crates/%s/%s" % key)
    candidates = [p for p in sorted(folder.iterdir()) if p.is_file() and
                  p.name.upper().startswith(("LICENSE", "LICENCE", "NOTICE", "COPYING"))]
    if not candidates:
        raise SystemExit("License requires review: %s %s" % key)
    for path in candidates:
        print("\n" + path.name + "\n")
        print(path.read_text(encoding="utf-8"))
