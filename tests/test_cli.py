"""Tests for the CoverLock CLI (cli.py) — lock enforcement under --model.

Regression for fix-gen-model-flag-bypasses-lock-check: a pack tampered after
lock must STILL be detected when --model is passed, because verify_lock now
runs on the ORIGINAL pack right after load_pack (before the in-memory model
override is applied) — guarded only by `if require_lock:`, not by the old
`if require_lock and not model:` which exempted verification entirely whenever
--model was supplied.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from coverlock import cli as cli_mod
from coverlock import stylepack as sp


def _locked_mock_pack(tmp_path: Path) -> Path:
    """init a mock pack, retarget it at the offline mock model, then lock it."""
    path = sp.init_pack("p", desc="莫兰迪极简大留白", out_dir=tmp_path)
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["model"]["target"] = "mock"
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    sp.lock_pack(path)
    return path


def _tamper(path: Path) -> None:
    """Edit a locked field (palette) WITHOUT re-locking."""
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["palette"] = ["#000000"]
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")


def test_gen_model_override_still_verifies_tampered_pack(tmp_path):
    """A tampered pack + --model must still fail lock verification.

    Regression for fix-gen-model-flag-bypasses-lock-check: _gen_from_pack used
    to guard the lock check with `if require_lock and not model:`, so passing
    --model skipped verify_lock entirely — including on the original on-disk
    pack — and a pack tampered after lock was used silently (the stale
    locked_sha then propagated end-to-end via the sidecar). Now verify_lock
    runs on the ORIGINAL pack right after load_pack, before with_model_override.
    """
    import typer

    path = _locked_mock_pack(tmp_path)
    _tamper(path)
    out = tmp_path / "out"
    with pytest.raises(typer.BadParameter):
        cli_mod._gen_from_pack(
            path,
            ["标题一", "标题二"],
            out,
            model="mock",
            size=None,
            require_lock=True,
        )
    # Nothing should have been rendered when the lock check fails up-front.
    assert not (out / "cover_01.png").exists()


def test_gen_model_override_on_locked_pack_succeeds(tmp_path):
    """Sanity: a genuinely-locked pack + --model mock still renders.

    The fix must NOT break the offline --model demo path: a real (locked,
    untampered) pack passes verify_lock, the in-memory override is applied,
    and covers are generated with the mock model.
    """
    path = _locked_mock_pack(tmp_path)
    out = tmp_path / "out"
    cli_mod._gen_from_pack(
        path,
        ["标题一"],
        out,
        model="mock",
        size=None,
        require_lock=True,
    )
    assert (out / "cover_01.png").is_file()
    side = sp.read_sidecar(out)
    assert side["titles"] == ["标题一"]
    # The sidecar carries the persisted compose-time safe-zone verdicts.
    assert "compliance" in side and side["compliance"][0]["title_in_safe_zone"] is True


def test_gen_without_model_detects_tampered_pack(tmp_path):
    """The plain (no --model) path still catches a tampered pack (unchanged)."""
    import typer

    path = _locked_mock_pack(tmp_path)
    _tamper(path)
    out = tmp_path / "out"
    with pytest.raises(typer.BadParameter):
        cli_mod._gen_from_pack(
            path,
            ["标题一"],
            out,
            model=None,
            size=None,
            require_lock=True,
        )


# --------------------------------------------------------------------------- #
# packless `gen` writes a sidecar so the gallery self-proves honestly (v0.6.0)
# --------------------------------------------------------------------------- #
def test_packless_gen_writes_sidecar_for_gallery(tmp_path):
    """Regression for fix-packless-gen-skips-sidecar.

    The packless ``gen --model mock`` path (m1 demo) used to render each cover
    via ``compose_cover`` (which computes a real ``title_in_safe_zone``) and
    even echo ``done · titles-in-safe-zone N/N``, but write NO sidecar, so
    ``gallery``'s no-sidecar fallback (``_recompute_safe_zone`` returning
    ``False`` for a missing title) reported a definitive ``0/N`` for covers
    ``gen`` just verified as compliant — the footer lied, contradicting the
    gallery module docstring ("the footer can never lie about a set it didn't
    actually check") and the README's "install → gallery … 跑通全链路 …
    size-compliant 10/10 · titles-in-safe-zone 10/10" promise. Now the
    packless path writes a sidecar (null pack provenance, carrying the CLI
    ``platform``) so the gallery recovers the real verdicts and self-proves
    honestly end to end.
    """
    from typer.testing import CliRunner

    from coverlock.gallery import build_gallery

    titles = tmp_path / "t.txt"
    titles.write_text("\n".join(f"第{i}篇分享" for i in range(1, 6)), encoding="utf-8")
    out = tmp_path / "out"

    runner = CliRunner()
    result = runner.invoke(
        cli_mod.app,
        ["gen", "--model", "mock", "--titles", str(titles), "--out", str(out)],
    )
    assert result.exit_code == 0, result.output

    # The packless path now persists a sidecar the gallery can read back.
    side = sp.read_sidecar(out)
    assert side["platform"] == "xiaohongshu"
    assert side["size_name"] == "4:5"
    assert side["titles"] == [f"第{i}篇分享" for i in range(1, 6)]
    # No pack ⇒ null pack provenance (the gallery needs only platform/size/titles).
    assert side["pack_id"] is None
    assert side["locked_sha"] is None
    assert "compliance" in side
    assert len(side["compliance"]) == 5
    assert all(c["title_in_safe_zone"] is True for c in side["compliance"])

    # The gallery now self-proves honestly for the mock demo set (5/5, not 0/5).
    report = build_gallery(pack_path=None, covers_dir=out)
    assert report.total == 5
    assert report.size_compliant_count == 5
    assert report.safe_zone_count == 5
    assert report.all_compliant


def test_packless_gallery_reports_honest_footer_via_cli(tmp_path):
    """The full ``gen --model mock`` → ``gallery`` CLI chain self-proves 5/5.

    End-to-end regression (via the CLI, not just the library): the documented
    zero-key offline chain now ends with a ``size-compliant 5/5 ·
    titles-in-safe-zone 5/5`` footer and exit 0, instead of the previous
    ``0/5`` + ``warning: not every cover is fully compliant.`` + exit 1.
    """
    from typer.testing import CliRunner

    titles = tmp_path / "t.txt"
    titles.write_text("\n".join(f"第{i}篇分享" for i in range(1, 4)), encoding="utf-8")
    out = tmp_path / "out"

    runner = CliRunner()
    g = runner.invoke(
        cli_mod.app,
        ["gen", "--model", "mock", "--titles", str(titles), "--out", str(out)],
    )
    assert g.exit_code == 0, g.output
    gal = runner.invoke(cli_mod.app, ["gallery", "--out", str(out)])
    assert gal.exit_code == 0, gal.output
    assert "size-compliant 3/3" in gal.output
    assert "titles-in-safe-zone 3/3" in gal.output


# --------------------------------------------------------------------------- #
# regen CLI surfaces render failures cleanly, not raw tracebacks (v0.7.0)
# --------------------------------------------------------------------------- #
def test_regen_cli_clean_error_on_empty_title(tmp_path):
    """Regression for fix-regen-cli-raw-traceback.

    The regen handler caught only ``StylePackError``, so an empty ``--title``
    made ``layout_title`` raise ``ComposeError`` (a plain ``ValueError``) — an
    uncaught raw traceback in the terminal — while the sibling pack path
    (``_gen_from_pack``) translates the same class of failure (ComposeError,
    ModelError) into a clean ``typer.BadParameter``. The regen handler now
    mirrors that ``except Exception`` translation, so a render failure is a
    usage error (exit 2, ``Error: …``), never a stack trace, and the set on
    disk is untouched.
    """
    from typer.testing import CliRunner

    from coverlock.compose import ComposeError

    path = _locked_mock_pack(tmp_path)
    titles = tmp_path / "t.txt"
    titles.write_text("一\n二\n", encoding="utf-8")
    out = tmp_path / "out"
    runner = CliRunner()
    g = runner.invoke(
        cli_mod.app,
        ["gen", "--pack", str(path), "--titles", str(titles), "--out", str(out)],
    )
    assert g.exit_code == 0, g.output

    before = {p.name: p.read_bytes() for p in sorted(out.glob("cover_*.png"))}
    res = runner.invoke(
        cli_mod.app,
        ["regen", "--pack", str(path), "--index", "1", "--title", "", "--out", str(out)],
    )
    # A clean usage error (typer BadParameter → exit 2), not a raw crash.
    assert res.exit_code == 2
    assert not isinstance(res.exception, ComposeError)
    assert "Error" in res.output
    # The set on disk is untouched by the failed regen.
    after = {p.name: p.read_bytes() for p in sorted(out.glob("cover_*.png"))}
    assert before == after


# --------------------------------------------------------------------------- #
# unknown --platform / --size is a clean usage error (v0.8.0)
# --------------------------------------------------------------------------- #
def test_cli_clean_error_on_unknown_platform_and_size(tmp_path):
    """Regression for fix-cli-unhandled-rule-error.

    ``gen`` (both paths) and ``rules`` resolved platform rules / the named size
    without translating the library's ``RuleError``, so a typo'd ``--size`` or
    ``--platform`` escaped as a raw traceback with exit 1 while every other
    user-input failure is a clean ``BadParameter`` (exit 2). They now share
    ``_rules_and_size`` / the rules command's guard and surface ``Error: …``.
    """
    from typer.testing import CliRunner

    from coverlock.rules import RuleError

    titles = tmp_path / "t.txt"
    titles.write_text("一\n", encoding="utf-8")
    runner = CliRunner()

    cases = [
        ["rules", "--platform", "nope"],
        ["gen", "--titles", str(titles), "--out", str(tmp_path / "o1"), "--size", "9:16"],
        [
            "gen", "--pack", str(_locked_mock_pack(tmp_path)),
            "--titles", str(titles), "--out", str(tmp_path / "o2"), "--size", "nope",
        ],
    ]
    for argv in cases:
        res = runner.invoke(cli_mod.app, argv)
        assert res.exit_code == 2, (argv, res.output)
        assert not isinstance(res.exception, RuleError)
        assert "Error" in res.output


# --------------------------------------------------------------------------- #
# '#'-prefixed titles are titles, not comments (v0.8.0)
# --------------------------------------------------------------------------- #
def test_read_titles_keeps_hash_prefixed_titles(tmp_path):
    """Regression for fix-titles-hash-line-dropped.

    ``_read_titles`` silently dropped any line starting with ``#`` (an
    undocumented comment convention), so legitimately numbered titles like
    ``#1 极简封面`` vanished without a warning even though ``--titles`` and the
    README promise one cover title per (non-blank) line. Every non-blank line
    is now a title; an empty/all-blank file still raises.
    """
    import typer
    from typer.testing import CliRunner

    titles = tmp_path / "t.txt"
    titles.write_text("#1 极简封面\n#2 莫兰迪配色\n正常标题\n", encoding="utf-8")
    assert cli_mod._read_titles(titles) == ["#1 极简封面", "#2 莫兰迪配色", "正常标题"]

    out = tmp_path / "out"
    res = CliRunner().invoke(
        cli_mod.app,
        ["gen", "--model", "mock", "--titles", str(titles), "--out", str(out)],
    )
    assert res.exit_code == 0, res.output
    assert (out / "cover_03.png").is_file()

    blank = tmp_path / "blank.txt"
    blank.write_text("\n   \n", encoding="utf-8")
    with pytest.raises(typer.BadParameter):
        cli_mod._read_titles(blank)


# --------------------------------------------------------------------------- #
# packless gen keeps the CLI's clean error surface (v0.9.0)
# --------------------------------------------------------------------------- #
def test_packless_gen_clean_error_on_bad_main_visual(tmp_path):
    """Regression for fix-packless-gen-raw-traceback.

    ``_gen_from_pack`` already translated a failing render into the CLI's clean
    ``BadParameter``, but the packless loop called the model + ``compose_cover``
    unguarded, so a provider returning non-image bytes (a proxy error page, a
    truncated download) escaped as a raw ``UnidentifiedImageError`` traceback.
    Both gen paths now surface the same ``Error: …`` + exit 2.
    """
    from PIL import UnidentifiedImageError
    from typer.testing import CliRunner

    from coverlock import models

    class _GarbageModel:
        name = "garbage-test"

        def generate(self, request):
            return b"<html>502 Bad Gateway</html>"

    models.register_model("garbage-test", _GarbageModel)
    try:
        titles = tmp_path / "t.txt"
        titles.write_text("标题一\n", encoding="utf-8")
        res = CliRunner().invoke(
            cli_mod.app,
            ["gen", "--model", "garbage-test", "--titles", str(titles), "--out", str(tmp_path / "o")],
        )
        assert res.exit_code == 2, res.output
        assert "Error" in res.output
        assert not isinstance(res.exception, UnidentifiedImageError)
    finally:
        models._EAGER.pop("garbage-test", None)


# --------------------------------------------------------------------------- #
# titles input: BOM-tolerant UTF-8, clean error otherwise (v0.9.0)
# --------------------------------------------------------------------------- #
def test_read_titles_strips_bom_and_rejects_non_utf8(tmp_path):
    """Regression for fix-titles-bom-and-non-utf8.

    A UTF-8 BOM file used to keep ``\\ufeff`` inside cover 1's title (drawn into
    the cover and persisted in the sidecar); a GBK file (the default of legacy
    Windows editors) crashed with a raw ``UnicodeDecodeError``. The reader is now
    ``utf-8-sig`` and translates an undecodable file into the CLI's clean error.
    """
    import typer
    from PIL import Image
    from typer.testing import CliRunner

    bom = tmp_path / "bom.txt"
    bom.write_bytes("\ufeff标题一\n标题二\n".encode("utf-8"))
    assert cli_mod._read_titles(bom) == ["标题一", "标题二"]

    out = tmp_path / "out"
    res = CliRunner().invoke(
        cli_mod.app,
        ["gen", "--model", "mock", "--titles", str(bom), "--out", str(out)],
    )
    assert res.exit_code == 0, res.output
    assert sp.read_sidecar(out)["titles"] == ["标题一", "标题二"]
    assert Image.open(out / "cover_01.png").size == (1080, 1350)

    gbk = tmp_path / "gbk.txt"
    gbk.write_bytes("标题一\n".encode("gbk"))
    with pytest.raises(typer.BadParameter):
        cli_mod._read_titles(gbk)
    bad = CliRunner().invoke(
        cli_mod.app,
        ["gen", "--model", "mock", "--titles", str(gbk), "--out", str(tmp_path / "o2")],
    )
    assert bad.exit_code == 2
    assert "Error" in bad.output
