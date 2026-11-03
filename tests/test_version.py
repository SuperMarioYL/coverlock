"""Version lockstep — every shipped version surface must agree.

A release bumps `VERSION`, and the whole point of the file is that nothing else
may lag: the package constant, the README badges in BOTH locales, the recorded
demo, the changelog head + its link refs, and the product site's version keys.
v0.8.0 shipped after two releases where the README still advertised `v0.5.0`
(this test's red state), so this is the guard: one authoritative number, every
derived surface asserted against it.

`web/site.json` deliberately uses a MIXED prefix style (bare in `meta` and
`footer.tag`, `v`-prefixed at the root); the assertions below preserve exactly
that, they do not normalise it.
"""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path

import coverlock

REPO = Path(__file__).resolve().parents[1]


def _version() -> str:
    return (REPO / "VERSION").read_text(encoding="utf-8").strip()


def test_version_file_matches_package_and_pyproject():
    version = _version()
    assert re.fullmatch(r"\d+\.\d+\.\d+", version), version
    assert coverlock.__version__ == version

    pyproject = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))
    assert pyproject["project"]["version"] == version


def test_readme_badges_match_version_in_every_locale():
    version = _version()
    expected = f"`v{version}` · `Python 3.12+`"
    for name in ("README.md", "README.en.md"):
        text = (REPO / name).read_text(encoding="utf-8")
        assert expected in text, f"{name} badge is not {expected}"


def test_changelog_head_and_link_refs_match_version():
    version = _version()
    text = (REPO / "CHANGELOG.md").read_text(encoding="utf-8")

    headings = re.findall(r"^## \[(\d+\.\d+\.\d+)\]", text, flags=re.MULTILINE)
    assert headings, "CHANGELOG has no released section"
    assert headings[0] == version, f"CHANGELOG head is {headings[0]}, VERSION is {version}"

    assert (
        f"[Unreleased]: https://github.com/SuperMarioYL/coverlock/compare/v{version}...HEAD"
        in text
    )
    assert re.search(rf"^\[{re.escape(version)}\]: .+v{re.escape(version)}$", text, re.MULTILINE)


def test_demo_record_matches_version():
    record = json.loads((REPO / "docs" / "demo-results.json").read_text(encoding="utf-8"))
    assert record["version"] == _version()


def test_site_json_version_keys_match_version_in_their_own_style():
    version = _version()
    site = json.loads((REPO / "web" / "site.json").read_text(encoding="utf-8"))
    # Existing mixed style: bare under `meta`, v-prefixed at the root, bare in `footer.tag`.
    assert site["meta"]["content_version"] == version
    assert site["content_version"] == f"v{version}"
    assert site["footer"]["tag"].startswith(f"{version} · ")
