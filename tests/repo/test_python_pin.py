"""The image's Python is the series CI tests on, and `uv.lock` carries wheels for it.

`deploy/openassist.Dockerfile` installs from `uv.lock` on a slim image with no compiler, so a Python the lock has no
wheel for (3.15 against pydantic-core) breaks a build no PR check runs. Dependabot may not move the minor
(.github/dependabot.yml): a bump is one PR that moves the Dockerfile, the workflows and the lock together.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _image_series() -> str:
    found = re.search(r"^FROM python:(3\.\d+)-slim", (ROOT / "deploy" / "openassist.Dockerfile").read_text(), re.M)
    assert found, "deploy/openassist.Dockerfile has no `FROM python:3.X-slim` line"
    return found.group(1)


def test_the_image_runs_the_python_ci_tests_on():
    series = _image_series()
    workflows = "".join(p.read_text() for p in sorted((ROOT / ".github" / "workflows").glob("*.yml")))
    pins = set(re.findall(r'python-version: "(3\.\d+)"', workflows))
    assert pins == {series}, f"the image runs Python {series}, the workflows test {sorted(pins)}"


def test_the_lock_has_a_linux_wheel_for_the_images_python():
    tag = "cp" + _image_series().replace(".", "")
    lock = (ROOT / "uv.lock").read_text()
    start = lock.index('[[package]]\nname = "pydantic-core"\n')  # its own entry, not a mention in another's dependencies
    end = lock.find("\n[[package]]", start + 1)
    block = lock[start : end if end != -1 else len(lock)]
    for arch in ("x86_64", "aarch64"):
        assert re.search(rf"{tag}-{tag}-manylinux[^\"]*{arch}\.whl", block), f"uv.lock has no pydantic-core {tag} wheel for {arch}"


def test_requires_python_is_the_series_ci_tests_and_the_lock_agrees():
    """`>=3.11` was a claim no run proved: every workflow and the image use one series, so the floor is that series."""
    declared = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["requires-python"]
    assert declared == f">={_image_series()}"
    assert tomllib.loads((ROOT / "uv.lock").read_text())["requires-python"] == declared, "run `uv lock`"
