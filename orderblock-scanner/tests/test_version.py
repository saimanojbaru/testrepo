"""The version is written in three places, and they must agree (0.10.0 to 0.10.2 shipped with pyproject at 0.9.1)."""

from __future__ import annotations

import re
from pathlib import Path

from obscan import __version__

ROOT = Path(__file__).resolve().parents[1]


def test_package_pyproject_and_android_versions_agree():
    pyproject = re.search(r'^version = "([^"]+)"', (ROOT / "pyproject.toml").read_text(encoding="utf-8"), re.M)
    gradle = re.search(r'versionName = "([^"]+)"', (ROOT / "android/app/build.gradle.kts").read_text(encoding="utf-8"))
    assert pyproject is not None and gradle is not None
    assert pyproject.group(1) == gradle.group(1) == __version__
