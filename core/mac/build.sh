#!/bin/bash
# Run from an Apple Silicon Mac with Xcode Command Line Tools and Rust >=1.90.
set -euo pipefail
umask 022
cd "$(dirname "$0")"
here="$(pwd -P)"
core="$(cd .. && pwd -P)"
out="$core/target/mac"
mkdir -p "$out"
stage="$(/usr/bin/mktemp -d "$out/build.XXXXXXXX")"
mounted=0
cleanup() {
    if [[ "$mounted" == 1 ]] && ! /usr/bin/hdiutil detach -quiet "$stage/mount"; then
        echo "The test volume is still mounted at $stage/mount. Keeping its build directory." >&2
        return 1
    fi
    if [[ -d "$stage" && "$stage" == "$out"/build.* ]]; then /bin/rm -rf -- "$stage"; fi
}
trap cleanup EXIT
export MACOSX_DEPLOYMENT_TARGET=13.0
[[ "$(uname -m)" == arm64 ]] || { echo 'Use an Apple Silicon build host.' >&2; exit 2; }
name=spacedive-Agent-mac-arm64
image="$stage/image"
app="$image/Spacedive.app"
bin="$app/Contents/MacOS"
resources="$app/Contents/Resources"
mkdir -p "$bin" "$resources" "$stage/Icon.iconset"
cargo test --locked --manifest-path "$here/links/Cargo.toml"
cargo build --release --locked --manifest-path "$here/links/Cargo.toml"
cargo build --release --locked --manifest-path "$core/Cargo.toml"
cp "$core/target/release/spacedive-core" "$bin/"
cp "$here/links/target/release/spacedive-links" "$bin/"
cp "$here/Info.plist" "$app/Contents/"
cp "$here/Start.txt" "$image/"
/usr/bin/plutil -lint "$app/Contents/Info.plist"
swiftc -O -target arm64-apple-macos13.0 -framework AppKit -framework ApplicationServices -framework Security \
    "$here/Observe.swift" -o "$bin/spacedive-observe"
swiftc -O -target arm64-apple-macos13.0 -framework AppKit "$here/Installer.swift" -o "$bin/Spacedive"
swiftc -O -target arm64-apple-macos13.0 -framework AppKit "$here/Icon.swift" -o "$stage/Icon"
"$stage/Icon" "$stage/Icon.iconset"
/usr/bin/iconutil -c icns -o "$resources/Spacedive.icns" "$stage/Icon.iconset"
python3 -I -B "$here/notices.py" "$here/links/Cargo.toml" "$core/Cargo.toml" > "$resources/ThirdParty.txt"

# Importing loose Python files from Resources can create __pycache__ inside
# the signed app. zipimport leaves the bundle intact. The DMG also contains
# plain sources to copy into a project. Development checkouts can omit them.
sdk="$core/../sdk"
if [[ -f "$sdk/spacedive_client.py" && -f "$sdk/README.md" ]]; then
    mkdir "$image/sdk"
    /usr/bin/install -m 0644 "$sdk/spacedive_client.py" "$sdk/README.md" "$image/sdk/"
    (cd "$image/sdk" && /usr/bin/zip -X -q "$resources/sdk.zip" spacedive_client.py README.md)
    /usr/bin/unzip -tq "$resources/sdk.zip"
elif [[ "${SPACEDIVE_REQUIRE_SDK:-0}" == "1" ]]; then
    echo "Release build requires sdk/spacedive_client.py and sdk/README.md." >&2
    exit 2
else
    echo "Development build without optional Python SDK."
fi

for tool in spacedive-core spacedive-links spacedive-observe; do
    /usr/bin/codesign --force --sign - --timestamp=none "$bin/$tool"
done
/usr/bin/codesign --force --sign - --timestamp=none "$app"
/usr/bin/codesign --verify --deep --strict --verbose=2 "$app"
"$bin/spacedive-observe" --check
"$bin/spacedive-observe" --self-test
"$bin/spacedive-observe" --self-test-window
"$bin/spacedive-links" --probe
python3 -I -B "$here/smoke.py" "$app" "$stage"

/usr/bin/ditto -c -k --keepParent "$app" "$stage/$name.zip"
/usr/bin/hdiutil create -quiet -ov -srcfolder "$image" -fs HFS+ -volname "Spacedive 2.3.0" \
    -format UDZO "$stage/$name.dmg"
/usr/bin/hdiutil verify -quiet "$stage/$name.dmg"
mkdir "$stage/mount"
/usr/bin/hdiutil attach -quiet -readonly -nobrowse -noautoopen -mountpoint "$stage/mount" "$stage/$name.dmg"
mounted=1
/usr/bin/codesign --verify --strict --deep "$stage/mount/Spacedive.app"
"$stage/mount/Spacedive.app/Contents/MacOS/spacedive-links" --probe
/usr/bin/hdiutil detach -quiet "$stage/mount"
mounted=0
for suffix in dmg zip; do mv -f "$stage/$name.$suffix" "$out/$name.$suffix"; done
cd "$out"
/usr/bin/shasum -a 256 "$name.dmg" "$name.zip" > SHA256SUMS
cat SHA256SUMS
