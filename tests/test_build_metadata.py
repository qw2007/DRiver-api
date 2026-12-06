"""Packaging metadata needed to build PhoNote's Windows sidecar."""

from __future__ import annotations

import tomllib
from pathlib import Path

PROJECT = tomllib.loads((Path(__file__).parents[1] / "pyproject.toml").read_text(encoding="utf-8"))


def test_build_extra_declares_pyinstaller() -> None:
    build_requirements = PROJECT["project"]["optional-dependencies"]["build"]
    assert any(
        requirement.lower().startswith("pyinstaller>=6.11") for requirement in build_requirements
    )
