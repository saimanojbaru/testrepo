"""scripts/release_manifest.py: the update file the Android app reads (Settings, App updates), and the versions it is
built from. The Kotlin test (UpdateCheckTest) reads the same shared example, so both sides agree on every field."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
from datetime import date
from pathlib import Path

import pytest

import obscan

ROOT = Path(__file__).resolve().parents[1]
SHARED = ROOT / "android" / "app" / "src" / "test" / "resources" / "obscan-update.json"
SIGNER = "669f979262fe9fa788fd8e0f490f64cb72547effe39e63d31867bd33962413cc"
GRADLE = """
        minSdk = 24
        targetSdk = 35
        versionCode = 22
        versionName = "0.18.1"
"""
APKSIGNER_OUT = f"""Signer #1 certificate DN: C=US, O=Android, CN=Android Debug
Signer #1 certificate SHA-256 digest: {SIGNER.upper()}
Signer #1 certificate SHA-1 digest: 3c1e7cccc1f8cdda41c439785f101815a6fe5119
"""


def _load():
    spec = importlib.util.spec_from_file_location("release_manifest_script", ROOT / "scripts" / "release_manifest.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


rm = _load()


def _apksigner() -> Path | None:
    """Android build-tools' apksigner, where an SDK is installed and readable (CI runners cannot read /root)."""
    for root in (os.environ.get("ANDROID_HOME"), os.environ.get("ANDROID_SDK_ROOT"), "/root/android-sdk"):
        try:
            found = sorted(Path(root).glob("build-tools/*/apksigner")) if root else []
        except OSError:
            found = []
        if found:
            return found[-1]
    return None


def _last_release() -> Path | None:
    built = sorted((ROOT / "dist").glob("obscan-0.17.0*.apk"))
    return built[0] if built else None


def test_the_app_version_is_the_same_everywhere():
    code, name, min_sdk = rm.gradle_version(rm.GRADLE.read_text(encoding="utf-8"))
    assert name == obscan.__version__
    assert f'version = "{name}"' in (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert code > 20 and min_sdk == 24  # 0.17.0 was version code 20: each release raises it


def test_the_file_has_the_fields_the_app_reads(tmp_path):
    apk = tmp_path / "obscan-0.18.1.apk"
    apk.write_bytes(b"abc")
    doc = rm.manifest(apk, SIGNER, "  Same as 0.18.0.\n", GRADLE, date(2026, 12, 24))
    shared = json.loads(SHARED.read_text(encoding="utf-8"))
    assert {k: type(v) for k, v in doc.items()} == {k: type(v) for k, v in shared.items()}
    assert doc == {
        "schema": 1, "package": "com.obscan.app", "versionCode": 22, "versionName": "0.18.1",
        "file": "obscan-0.18.1.apk", "size": 3, "sha256": hashlib.sha256(b"abc").hexdigest(), "signer": SIGNER,
        "minSdk": 24, "notes": "Same as 0.18.0.", "published": "2026-12-24",
    }


@pytest.mark.parametrize(("name", "content", "signer", "gradle"), [
    ("obscan 0.18.1.apk", b"x", SIGNER, GRADLE),  # a name the app refuses
    ("obscan-0.18.1.apk", b"", SIGNER, GRADLE),  # an empty file
    ("obscan-0.18.1.apk", b"x", SIGNER.upper(), GRADLE),  # the app compares lowercase hex
    ("obscan-0.18.1.apk", b"x", SIGNER, GRADLE.replace('versionName = "0.18.1"', "")),
])
def test_a_file_the_app_would_refuse_is_never_written(tmp_path, name, content, signer, gradle):
    apk = tmp_path / name
    apk.write_bytes(content)
    with pytest.raises(ValueError):
        rm.manifest(apk, signer, "", gradle, date(2026, 12, 24))


def test_notes_are_cut_to_what_the_app_shows(tmp_path):
    apk = tmp_path / "obscan-0.18.1.apk"
    apk.write_bytes(b"x")
    assert len(rm.manifest(apk, SIGNER, "n" * 5000, GRADLE, date(2026, 12, 24))["notes"]) == rm.MAX_NOTES


def test_the_signer_is_read_from_apksigner():
    assert rm.signer_from(APKSIGNER_OUT) == SIGNER
    with pytest.raises(ValueError):
        rm.signer_from("")
    two = APKSIGNER_OUT + f"Signer #2 certificate SHA-256 digest: {'0' * 64}\n"
    with pytest.raises(ValueError):
        rm.signer_from(two)


@pytest.mark.skipif(_apksigner() is None or _last_release() is None,
                    reason="needs Android build-tools and the 0.17.0 APK (built locally, not in git)")
def test_the_last_release_is_signed_with_the_app_key():  # pragma: no cover - only where the build-tools are
    assert rm.read_signer(str(_apksigner()), _last_release()) == SIGNER


def test_the_release_workflow_expects_the_app_key():
    workflow = (ROOT.parent / ".github" / "workflows" / "obscan-release.yml").read_text(encoding="utf-8")
    assert f"SIGNER: {SIGNER}" in workflow
    assert "scripts/release_manifest.py" in workflow and "--expect-signer" in workflow


def test_the_command_writes_the_file_and_refuses_another_key(tmp_path, monkeypatch, capsys):
    gradle = tmp_path / "build.gradle.kts"
    gradle.write_text(GRADLE, encoding="utf-8")
    monkeypatch.setattr(rm, "GRADLE", gradle)
    apk = tmp_path / "obscan-0.18.1.apk"
    apk.write_bytes(b"abc")
    notes = tmp_path / "whatsnew.txt"
    notes.write_text("Same as 0.18.0.\n", encoding="utf-8")
    out = tmp_path / "obscan-update.json"
    common = ["--apk", str(apk), "--notes", str(notes), "--out", str(out), "--expect-signer", SIGNER]
    assert rm.main([*common, "--signer", "0" * 64]) == 1
    assert not out.exists() and "phones would refuse it" in capsys.readouterr().err
    assert rm.main([*common, "--signer", SIGNER.upper()]) == 0
    doc = json.loads(out.read_text(encoding="utf-8"))
    assert (doc["versionName"], doc["versionCode"], doc["signer"]) == ("0.18.1", 22, SIGNER)
    assert rm.main(["--apk", str(tmp_path / "missing.apk"), *common[2:], "--signer", SIGNER]) == 1
