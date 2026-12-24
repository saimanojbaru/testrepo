"""Write obscan-update.json: what the Android app's update check (Updater.kt) reads about one built APK.

The app offers an update only when this file's signer is its own key, and installs it only when the downloaded APK
has exactly the size and SHA-256 written here. The signer is read from the APK itself with apksigner (Android
build-tools), and the run stops unless it is the key every earlier version was signed with.

    python scripts/release_manifest.py --apk dist/obscan-0.18.1.apk --notes android/whatsnew.txt \\
        --apksigner $ANDROID_HOME/build-tools/36.0.0/apksigner --expect-signer 669f97...13cc \\
        --out dist/obscan-update.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GRADLE = ROOT / "android" / "app" / "build.gradle.kts"
PACKAGE = "com.obscan.app"
SCHEMA = 1
MAX_NOTES = 4000
MAX_APK_BYTES = 300 * 1024 * 1024  # UpdateCheck.MAX_APK_BYTES
HEX64 = re.compile(r"^[0-9a-f]{64}$")
APK_NAME = re.compile(r"^[A-Za-z0-9._-]{1,80}\.apk$")
SIGNER_LINE = re.compile(r"^Signer #(\d+) certificate SHA-256 digest: ([0-9a-fA-F]{64})$", re.M)


def gradle_version(text: str) -> tuple[int, str, int]:
    """versionCode, versionName and minSdk, as android/app/build.gradle.kts sets them."""
    code = re.search(r"^\s*versionCode\s*=\s*(\d+)\s*$", text, re.M)
    name = re.search(r'^\s*versionName\s*=\s*"(\d{1,3}\.\d{1,3}\.\d{1,3})"\s*$', text, re.M)
    min_sdk = re.search(r"^\s*minSdk\s*=\s*(\d+)\s*$", text, re.M)
    if not (code and name and min_sdk):
        raise ValueError("versionCode, versionName or minSdk is missing from build.gradle.kts")
    return int(code.group(1)), name.group(1), int(min_sdk.group(1))


def signer_from(apksigner_output: str) -> str:
    """The one signing certificate's SHA-256 in `apksigner verify --print-certs` output."""
    signers = {digest.lower() for _, digest in SIGNER_LINE.findall(apksigner_output)}
    if len(signers) != 1:
        raise ValueError(f"expected one signer, apksigner listed {len(signers)}")
    return signers.pop()


def read_signer(apksigner: str, apk: Path) -> str:  # pragma: no cover - runs the Android build-tools
    done = subprocess.run([apksigner, "verify", "--print-certs", str(apk)], capture_output=True, text=True,
                          check=False)
    if done.returncode != 0:
        raise ValueError(f"apksigner could not verify {apk.name}: {done.stderr.strip()[:300]}")
    return signer_from(done.stdout)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def manifest(apk: Path, signer: str, notes: str, gradle_text: str, published: date) -> dict:
    """The update file for [apk], built from build.gradle.kts as it stands (the version the APK was built at)."""
    code, name, min_sdk = gradle_version(gradle_text)
    if not APK_NAME.match(apk.name):
        raise ValueError(f"the APK's file name {apk.name!r} is not one the app accepts")
    if not HEX64.match(signer):
        raise ValueError("the signer must be 64 lowercase hex digits (the certificate's SHA-256)")
    size = apk.stat().st_size
    if not 0 < size <= MAX_APK_BYTES:
        raise ValueError(f"the APK has {size} bytes")
    return {
        "schema": SCHEMA,
        "package": PACKAGE,
        "versionCode": code,
        "versionName": name,
        "file": apk.name,
        "size": size,
        "sha256": sha256_file(apk),
        "signer": signer,
        "minSdk": min_sdk,
        "notes": notes.strip()[:MAX_NOTES],
        "published": published.isoformat(),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--apk", type=Path, required=True)
    parser.add_argument("--notes", type=Path, required=True, help="plain text shown in Settings, App updates")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--expect-signer", required=True, help="SHA-256 of the key every version is signed with")
    how = parser.add_mutually_exclusive_group(required=True)
    how.add_argument("--apksigner", help="path to Android build-tools' apksigner, to read the APK's signer")
    how.add_argument("--signer", help="the APK's signer, already read")
    args = parser.parse_args(argv)
    try:
        signer = (args.signer or read_signer(args.apksigner, args.apk)).lower()
        if signer != args.expect_signer.lower():
            raise ValueError(f"the APK is signed with {signer[:12]}…, not the app's key {args.expect_signer[:12]}…: "
                             "phones would refuse it as an update")
        doc = manifest(args.apk, signer, args.notes.read_text(encoding="utf-8"), GRADLE.read_text(encoding="utf-8"),
                       date.today())
    except (OSError, ValueError) as e:
        print(f"release_manifest: {e}", file=sys.stderr)
        return 1
    args.out.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {args.out} for {doc['versionName']} ({doc['versionCode']}), {doc['size']} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
