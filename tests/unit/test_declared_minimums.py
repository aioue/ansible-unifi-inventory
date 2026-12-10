"""The minimum versions users are promised must match the ones CI's minimum job installs.

CI's "minimum" job pins every >= floor in requirements.txt and requirements-dev.txt, so it
always tests whatever those files declare. Without this test a floor raised there, but not in
README.md and meta/runtime.yml, would pass CI while the docs still promised the old minimum.
"""

from __future__ import annotations

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]


def _floor(requirements: str, package: str) -> str:
    text = (ROOT / requirements).read_text(encoding="utf-8")
    match = re.search(rf"^{re.escape(package)}>=([0-9][0-9.]*)\s*$", text, re.MULTILINE | re.IGNORECASE)
    assert match, f"{requirements} declares no {package}>= floor"
    return match.group(1)


def test_readme_and_runtime_match_the_declared_floors():
    aiounifi = _floor("requirements.txt", "aiounifi")
    aiohttp = _floor("requirements.txt", "aiohttp")
    ansible_core = _floor("requirements-dev.txt", "ansible-core")

    runtime = yaml.safe_load((ROOT / "meta" / "runtime.yml").read_text(encoding="utf-8"))
    assert runtime["requires_ansible"] == f">={ansible_core}"

    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert f"'ansible-core>={ansible_core}' 'aiounifi>={aiounifi}' 'aiohttp>={aiohttp}'" in readme
    assert f"Ansible Core {ansible_core}, aiounifi {aiounifi}, and aiohttp {aiohttp}" in readme
