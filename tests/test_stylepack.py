"""Tests for the style-pack primitive (stylepack.py) — the m2 milestone.

The three invariants m2 must prove:

1. A pack can be scaffolded, schema-validated, and hash-locked; the lock is a
   sha256 over the *style* fields only (model + scaffold + palette + layout +
   platform), independent of key ordering / comments / the id.
2. After lock, ANY edit to a locked field is DETECTED (verify_lock raises).
3. ``regen --index N`` re-renders exactly one cover using the SAME locked pack;
   every other cover file is left byte-for-byte identical (style preserved), and
   the single re-rendered cover changes with the new title.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
import yaml

from coverlock import stylepack as sp
from coverlock.stylepack import (
    LockError,
    StylePack,
    StylePackError,
    compute_sha,
    init_pack,
    load_pack,
    lock_pack,
    regen_one,
    render_set,
    verify_lock,
    with_model_override,
)


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def _sha_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _mock_locked_pack(tmp_path: Path, pack_id: str = "p") -> Path:
    """init a pack, retarget it at the offline mock model, then lock it."""
    path = init_pack(pack_id, desc="莫兰迪极简大留白", out_dir=tmp_path)
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["model"]["target"] = "mock"
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    lock_pack(path)
    return path


# --------------------------------------------------------------------------- #
# init + load + schema validation
# --------------------------------------------------------------------------- #
def test_init_writes_unlocked_draft(tmp_path):
    path = init_pack("mypack", desc="极简杂志风", out_dir=tmp_path)
    assert path == tmp_path / "mypack.yaml"
    pack = load_pack(path)
    assert isinstance(pack, StylePack)
    assert pack.id == "mypack"
    assert pack.locked_sha is None
    assert pack.is_locked is False
    # The description is threaded into the system prompt.
    assert "极简杂志风" in pack.system_prompt


def test_init_refuses_overwrite(tmp_path):
    init_pack("dup", out_dir=tmp_path)
    with pytest.raises(StylePackError):
        init_pack("dup", out_dir=tmp_path)


def test_load_missing_file_raises(tmp_path):
    with pytest.raises(StylePackError):
        load_pack(tmp_path / "nope.yaml")


def test_load_rejects_missing_id(tmp_path):
    p = tmp_path / "bad.yaml"
    p.write_text("model: {target: mock}\n", encoding="utf-8")
    with pytest.raises(StylePackError):
        load_pack(p)


def test_load_rejects_missing_model_target(tmp_path):
    p = tmp_path / "bad.yaml"
    p.write_text("id: x\nmodel: {params: {}}\n", encoding="utf-8")
    with pytest.raises(StylePackError):
        load_pack(p)


def test_load_rejects_unknown_template_placeholder(tmp_path):
    p = tmp_path / "bad.yaml"
    p.write_text(
        "id: x\nmodel: {target: mock}\n"
        "prompt_scaffold: {per_cover_template: '{topic} {unknown_var}'}\n",
        encoding="utf-8",
    )
    with pytest.raises(StylePackError):
        load_pack(p)


def test_shipped_example_pack_loads():
    path = sp.example_pack_path()
    assert path is not None and path.is_file()
    pack = load_pack(path)
    assert pack.id == "example"
    assert pack.model_target in {"doubao-seedream", "qwen-image", "mock"}
    assert pack.palette  # non-empty locked palette


# --------------------------------------------------------------------------- #
# canonical hashing
# --------------------------------------------------------------------------- #
def test_sha_ignores_key_order_and_id(tmp_path):
    a = {
        "id": "a",
        "platform": "xiaohongshu",
        "model": {"target": "mock", "params": {"aspect": "4:5", "guidance": 6.5}},
        "prompt_scaffold": {"system": "s", "per_cover_template": "{topic}"},
        "palette": ["#111111", "#222222"],
        "layout": {"title_style": {"color": "#333333", "align": "center-top"}},
    }
    # Same style, different id + reordered params + a locked_sha present.
    b = {
        "locked_sha": "irrelevant",
        "layout": {"title_style": {"align": "center-top", "color": "#333333"}},
        "palette": ["#111111", "#222222"],
        "prompt_scaffold": {"per_cover_template": "{topic}", "system": "s"},
        "model": {"params": {"guidance": 6.5, "aspect": "4:5"}, "target": "mock"},
        "platform": "xiaohongshu",
        "id": "DIFFERENT",
    }
    assert compute_sha(a) == compute_sha(b)


def test_sha_changes_when_style_field_changes():
    base = {
        "id": "a",
        "platform": "xiaohongshu",
        "model": {"target": "mock"},
        "prompt_scaffold": {"system": "s", "per_cover_template": "{topic}"},
        "palette": ["#111111"],
        "layout": {"title_style": {"color": "#333333"}},
    }
    changed = {**base, "palette": ["#999999"]}
    assert compute_sha(base) != compute_sha(changed)


# --------------------------------------------------------------------------- #
# lock / verify
# --------------------------------------------------------------------------- #
def test_lock_writes_sha_and_verifies(tmp_path):
    path = _mock_locked_pack(tmp_path)
    pack = load_pack(path)
    assert pack.is_locked
    assert len(pack.locked_sha) == 64  # sha256 hex
    verify_lock(pack)  # must not raise


def test_lock_is_idempotent(tmp_path):
    path = _mock_locked_pack(tmp_path)
    first = load_pack(path).locked_sha
    second = lock_pack(path)  # re-lock unchanged pack
    assert first == second


def test_verify_lock_rejects_unlocked(tmp_path):
    path = init_pack("draft", out_dir=tmp_path)
    pack = load_pack(path)
    with pytest.raises(LockError):
        verify_lock(pack)


def test_edit_after_lock_is_detected(tmp_path):
    path = _mock_locked_pack(tmp_path)
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    # Tamper with a locked field WITHOUT re-locking.
    data["palette"] = ["#000000"]
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    tampered = load_pack(path)
    assert tampered.locked_sha is not None  # stale sha still present
    with pytest.raises(LockError):
        verify_lock(tampered)


def test_relock_adopts_new_style(tmp_path):
    path = _mock_locked_pack(tmp_path)
    original = load_pack(path).locked_sha
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["palette"] = ["#000000", "#ffffff"]
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    new_sha = lock_pack(path)  # explicit re-lock
    assert new_sha != original
    verify_lock(load_pack(path))  # now valid again


# --------------------------------------------------------------------------- #
# prompt assembly + model override
# --------------------------------------------------------------------------- #
def test_prompt_injects_only_title(tmp_path):
    path = _mock_locked_pack(tmp_path)
    pack = load_pack(path)
    p1 = pack.prompt_for("春日穿搭")
    p2 = pack.prompt_for("秋日穿搭")
    assert "春日穿搭" in p1 and "秋日穿搭" in p2
    # Everything except the injected title is identical across covers.
    assert p1.replace("春日穿搭", "X") == p2.replace("秋日穿搭", "X")


def test_with_model_override_keeps_locked_sha_but_changes_target(tmp_path):
    path = _mock_locked_pack(tmp_path, "p")
    pack = load_pack(path)
    over = with_model_override(pack, "doubao-seedream")
    assert over.model_target == "doubao-seedream"
    assert pack.model_target == "mock"
    # Overriding the model changes the identity, so verify against the OLD sha fails.
    with pytest.raises(LockError):
        verify_lock(over)


# --------------------------------------------------------------------------- #
# render_set + regen (the core m2 in-the-loop guarantee)
# --------------------------------------------------------------------------- #
def test_render_set_requires_lock(tmp_path):
    path = init_pack("unlocked", out_dir=tmp_path)
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["model"]["target"] = "mock"
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    pack = load_pack(path)  # never locked
    with pytest.raises(LockError):
        render_set(pack, ["标题一", "标题二"], tmp_path / "out")


def test_render_set_writes_covers_and_sidecar(tmp_path):
    path = _mock_locked_pack(tmp_path)
    pack = load_pack(path)
    titles = [f"第{i}篇分享" for i in range(1, 6)]
    written = render_set(pack, titles, tmp_path / "out")
    assert len(written) == 5
    assert all(p.is_file() for p in written)
    side = sp.read_sidecar(tmp_path / "out")
    assert side["titles"] == titles
    assert side["locked_sha"] == pack.locked_sha


def test_render_set_is_deterministic_for_locked_pack(tmp_path):
    """A locked pack reproduces byte-identical covers across two gen runs."""
    path = _mock_locked_pack(tmp_path)
    pack = load_pack(path)
    titles = ["一", "二", "三"]
    a = render_set(pack, titles, tmp_path / "a")
    b = render_set(pack, titles, tmp_path / "b")
    for pa, pb in zip(a, b):
        assert pa.read_bytes() == pb.read_bytes()


def test_regen_changes_only_the_target_cover(tmp_path):
    path = _mock_locked_pack(tmp_path)
    pack = load_pack(path)
    titles = [f"标题{i}" for i in range(1, 11)]
    out = tmp_path / "out"
    render_set(pack, titles, out)

    before = {p.name: _sha_file(p) for p in sorted(out.glob("cover_*.png"))}
    dest = regen_one(path, index=3, title="全新的第三个标题", out_dir=out)
    assert dest.name == "cover_03.png"

    after = {p.name: _sha_file(p) for p in sorted(out.glob("cover_*.png"))}
    changed = [n for n, h in before.items() if after[n] != h]
    assert changed == ["cover_03.png"], f"regen touched more than one cover: {changed}"

    # The sidecar records the new title for that slot only.
    side = sp.read_sidecar(out)
    assert side["titles"][2] == "全新的第三个标题"
    assert side["titles"][0] == "标题1"


def test_regen_reflects_new_title(tmp_path):
    path = _mock_locked_pack(tmp_path)
    pack = load_pack(path)
    titles = ["原标题一", "原标题二", "原标题三"]
    out = tmp_path / "out"
    render_set(pack, titles, out)
    original = _sha_file(out / "cover_02.png")
    regen_one(path, index=2, title="完全不同的新标题", out_dir=out)
    assert _sha_file(out / "cover_02.png") != original


def test_regen_rejects_out_of_range_index(tmp_path):
    path = _mock_locked_pack(tmp_path)
    pack = load_pack(path)
    out = tmp_path / "out"
    render_set(pack, ["a", "b"], out)
    with pytest.raises(StylePackError):
        regen_one(path, index=9, title="x", out_dir=out)


# --------------------------------------------------------------------------- #
# read_sidecar degrades on a corrupt sidecar instead of crashing (v0.4.0)
# --------------------------------------------------------------------------- #
def test_read_sidecar_malformed_json_raises_stylepackerror(tmp_path):
    """Regression for fix-read-sidecar-json-crash.

    A truncated / malformed ``.coverlock_titles.json`` (e.g. an interrupted
    gen/regen write) must surface as a ``StylePackError`` — NOT a raw
    ``json.JSONDecodeError`` (a ``ValueError`` that the gallery/regen handlers
    don't catch, so they used to crash with a traceback instead of degrading
    gracefully). ``read_sidecar`` now wraps ``json.loads`` and raises
    ``StylePackError`` on ``(json.JSONDecodeError, ValueError)``.
    """
    import json

    out = tmp_path / "out"
    out.mkdir()
    # A truncated JSON document (the kind an interrupted write leaves behind).
    (out / sp.TITLES_FILENAME).write_text('{"titles": ["a", "b"', encoding="utf-8")

    with pytest.raises(StylePackError) as excinfo:
        sp.read_sidecar(out)
    # The original JSON parse failure is chained as the cause, not leaked.
    assert isinstance(excinfo.value.__cause__, json.JSONDecodeError)


def test_read_sidecar_non_object_json_raises_stylepackerror(tmp_path):
    """A sidecar that parses to a JSON non-object (e.g. a bare list) is invalid."""
    out = tmp_path / "out"
    out.mkdir()
    (out / sp.TITLES_FILENAME).write_text('["not", "an", "object"]', encoding="utf-8")
    with pytest.raises(StylePackError):
        sp.read_sidecar(out)


def test_regen_raises_stylepackerror_on_malformed_sidecar(tmp_path):
    """Regression for fix-read-sidecar-json-crash (regen path).

    A corrupt sidecar must make ``regen_one`` surface a clean ``StylePackError``
    (which the CLI turns into a ``BadParameter``) instead of crashing with a
    raw ``JSONDecodeError``.
    """
    import json

    path = _mock_locked_pack(tmp_path)
    pack = load_pack(path)
    out = tmp_path / "out"
    render_set(pack, ["一", "二", "三"], out)
    # Corrupt the sidecar (simulate an interrupted regen write).
    (out / sp.TITLES_FILENAME).write_text('{"titles":', encoding="utf-8")
    with pytest.raises(StylePackError) as excinfo:
        regen_one(path, index=2, title="新标题", out_dir=out)
    assert isinstance(excinfo.value.__cause__, json.JSONDecodeError)


def test_regen_requires_locked_pack(tmp_path):
    path = init_pack("nolock", out_dir=tmp_path)
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["model"]["target"] = "mock"
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    # No render/lock; regen must refuse an unlocked pack.
    with pytest.raises(LockError):
        regen_one(path, index=1, title="x", out_dir=tmp_path / "out")


# --------------------------------------------------------------------------- #
# render_cover forwards the pack's locked model.params (v0.5.0)
# --------------------------------------------------------------------------- #
def test_render_cover_forwards_locked_model_params(tmp_path, monkeypatch):
    """Regression for fix-render-cover-drops-locked-model-params.

    ``render_cover`` used to build the ``ImageRequest`` with no ``params``,
    so a locked provider knob like ``guidance`` was silently dropped — the
    doubao client's ``request.params.get("guidance")`` was dead code (always
    ``None``). Now ``render_cover`` forwards ``pack.model_params`` so each
    provider client receives the knobs the pack froze as part of the style
    identity (``model`` is a locked field). Verified with a spy model that
    captures the request the render path actually builds.
    """
    import coverlock.stylepack as sp_mod
    from coverlock.models import get_model as real_get_model
    from coverlock.rules import load_platform_rules

    captured: dict = {}
    real_mock = real_get_model("mock")

    class _Spy:
        name = "spy"

        def generate(self, request):
            captured["params"] = dict(request.params)
            return real_mock.generate(request)

    # Intercept the model lookup inside the stylepack module so the pack's
    # declared target is irrelevant to the assertion.
    monkeypatch.setattr(sp_mod, "get_model", lambda name: _Spy())

    path = _mock_locked_pack(tmp_path)
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["model"]["params"] = {"guidance": 6.5, "aspect": "4:5", "seed_strategy": "pinned"}
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    lock_pack(path)  # re-lock so the new params join the frozen identity
    pack = load_pack(path)
    rules = load_platform_rules("xiaohongshu")

    sp.render_cover(pack, "标题", 1, rules, size_name="4:5")

    assert captured["params"].get("guidance") == 6.5
    assert captured["params"].get("aspect") == "4:5"


# --------------------------------------------------------------------------- #
# regen refuses a pack re-locked after the set was generated (v0.5.0)
# --------------------------------------------------------------------------- #
def test_regen_refuses_relocked_pack(tmp_path):
    """Regression for fix-regen-mixes-relocked-pack.

    ``regen_one`` used to call ``verify_lock`` (pack locked & unedited) but
    never compared the pack's current ``locked_sha`` to the ``locked_sha``
    the sidecar recorded at gen time. A re-locked (evolved) pack passed
    ``verify_lock``, so regen silently rendered one cover in the NEW style
    while the rest kept the old style, then rewrote the sidecar's
    ``locked_sha`` to the new sha — mislabelling the whole set's origin. Now
    regen raises ``LockError`` when the set's origin sha differs from the
    pack's current sha, and no cover file on disk changes.
    """
    path = _mock_locked_pack(tmp_path)
    pack = load_pack(path)
    out = tmp_path / "out"
    render_set(pack, ["一", "二", "三"], out)
    origin_sha = pack.locked_sha

    # Evolve the style: edit a locked field and re-lock (the documented way).
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["palette"] = ["#000000", "#ffffff", "#123456"]
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    lock_pack(path)
    relocked = load_pack(path)
    assert relocked.locked_sha != origin_sha  # style genuinely evolved

    before = {p.name: _sha_file(p) for p in sorted(out.glob("cover_*.png"))}
    with pytest.raises(LockError):
        regen_one(path, index=2, title="新", out_dir=out)
    after = {p.name: _sha_file(p) for p in sorted(out.glob("cover_*.png"))}
    # No cover file changed: regen refused before rendering.
    assert before == after
    # The sidecar's origin sha is NOT corrupted to the re-locked sha.
    assert sp.read_sidecar(out)["locked_sha"] == origin_sha


# --------------------------------------------------------------------------- #
# regen refuses a size that differs from the set's recorded size (v0.6.0)
# --------------------------------------------------------------------------- #
def test_regen_refuses_mismatched_size(tmp_path):
    """Regression for fix-regen-mixes-resized-pack.

    ``regen_one`` used to compute ``resolved_size = size_name or
    side.get("size_name")`` and rewrite the sidecar's single declared
    ``size_name`` to whatever size was passed, so regenerating one cover at
    another size rendered it in a foreign size while every other cover kept
    the old size — and the gallery's ``audit_cover`` size-swap gate (which
    compares each cover's on-disk size to the declared ``size_name``) then
    routed every untouched old-size cover to ``_recompute_safe_zone``, which
    honestly returns ``False`` for a size mismatch, so the footer lied for
    covers that WERE compliant at gen time. Reproduced: a 4:5 set, regen
    index 2 at 3:4 → footer ``titles-in-safe-zone 1/3``. This is the
    size-axis analogue of ``fix-regen-mixes-relocked-pack`` (which closed
    the locked_sha axis with the same guard pattern). Now regen raises
    ``StylePackError`` when the caller's ``size_name`` differs from the
    set's recorded size, and no cover file on disk changes.
    """
    path = _mock_locked_pack(tmp_path)
    pack = load_pack(path)
    out = tmp_path / "out"
    render_set(pack, ["一", "二", "三"], out, size_name="4:5")
    assert sp.read_sidecar(out)["size_name"] == "4:5"

    before = {p.name: _sha_file(p) for p in sorted(out.glob("cover_*.png"))}
    with pytest.raises(StylePackError):
        regen_one(path, index=2, title="新", out_dir=out, size_name="3:4")
    after = {p.name: _sha_file(p) for p in sorted(out.glob("cover_*.png"))}
    # No cover file changed: regen refused before rendering.
    assert before == after
    # The sidecar's declared size is NOT corrupted to the requested foreign size.
    assert sp.read_sidecar(out)["size_name"] == "4:5"


def test_regen_keeps_set_size_when_size_name_omitted(tmp_path):
    """The guard must not block a valid regen that keeps the set's size.

    The CLI regen path always passes ``size_name=None`` (it keeps the set's
    recorded size); a legacy/foreign sidecar without a ``size_name`` also
    falls through. Both must still regenerate exactly one cover.
    """
    path = _mock_locked_pack(tmp_path)
    pack = load_pack(path)
    out = tmp_path / "out"
    render_set(pack, ["一", "二", "三"], out, size_name="4:5")

    before = {p.name: _sha_file(p) for p in sorted(out.glob("cover_*.png"))}
    dest = regen_one(path, index=2, title="全新的二", out_dir=out)  # size_name omitted
    assert dest.name == "cover_02.png"
    after = {p.name: _sha_file(p) for p in sorted(out.glob("cover_*.png"))}
    changed = [n for n, h in before.items() if after[n] != h]
    assert changed == ["cover_02.png"], f"regen touched more than one cover: {changed}"
    # The set's declared size is unchanged.
    assert sp.read_sidecar(out)["size_name"] == "4:5"


# --------------------------------------------------------------------------- #
# regen refuses a locked pack on a PACKLESS set's null-provenance sidecar (v0.7.0)
# --------------------------------------------------------------------------- #
def test_regen_refuses_packless_set(tmp_path):
    """Regression for fix-regen-into-packless-set.

    The v0.6.0 packless ``gen`` path writes a sidecar with NULL pack
    provenance (``pack_id: null``, ``locked_sha: null``). ``regen_one``'s
    re-lock guard (``if set_sha and pack.locked_sha and ...``) is skipped for
    a null ``set_sha``, so ``regen --pack <any locked pack>`` against a
    packless ``gen --model mock`` set used to PROCEED: one cover was
    re-rendered in the pack's style inside the mock set (a mixed set) and
    ``_write_sidecar`` rewrote the sidecar's provenance to the pack — falsely
    claiming the whole packless set originated from it. Now regen raises
    ``StylePackError`` when the sidecar explicitly records both keys as null
    (the v0.6.0 packless writer's marker), no cover file on disk changes, and
    the sidecar keeps its null provenance.
    """
    from typer.testing import CliRunner

    from coverlock.cli import app

    titles = tmp_path / "t.txt"
    titles.write_text("一\n二\n三\n", encoding="utf-8")
    out = tmp_path / "out"
    runner = CliRunner()
    res = runner.invoke(
        app, ["gen", "--model", "mock", "--titles", str(titles), "--out", str(out)]
    )
    assert res.exit_code == 0, res.output
    side = sp.read_sidecar(out)
    assert side["pack_id"] is None
    assert side["locked_sha"] is None

    path = _mock_locked_pack(tmp_path)
    before = {p.name: _sha_file(p) for p in sorted(out.glob("cover_*.png"))}
    with pytest.raises(StylePackError):
        regen_one(path, index=2, title="新", out_dir=out)
    after = {p.name: _sha_file(p) for p in sorted(out.glob("cover_*.png"))}
    # No cover file changed: regen refused before rendering.
    assert before == after
    # The sidecar's pack provenance is NOT falsified to the passed pack.
    side2 = sp.read_sidecar(out)
    assert side2["pack_id"] is None
    assert side2["locked_sha"] is None


# --------------------------------------------------------------------------- #
# lock validates what it freezes (v0.9.0)
# --------------------------------------------------------------------------- #
def test_lock_rejects_unknown_platform(tmp_path):
    """Regression for fix-lock-freezes-unusable-platform.

    ``platform`` is part of LOCKED_FIELDS, but ``lock_pack`` never checked that a
    rule table exists for it: a pack with ``platform: weibo`` locked successfully
    ("the style is now frozen") and then every render path failed with "no rule
    file". ``lock`` now validates the platform and writes nothing on failure.
    """
    path = init_pack("badplat", out_dir=tmp_path)
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["platform"] = "weibo"
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")

    with pytest.raises(StylePackError):
        lock_pack(path)
    # Nothing was frozen: the draft still carries no locked_sha.
    assert load_pack(path).locked_sha is None


def test_layout_rejects_unknown_box_ref_and_non_numeric_size(tmp_path):
    """Regression for fix-layout-silently-ignored-fields.

    ``layout.title_box_ref`` was accepted and read nowhere, and a quoted
    ``size_pt: "88"`` loaded as ``None`` (rendering at the platform default), so
    a locked layout field could change nothing. Unsupported box refs now raise;
    a numeric string is honoured as the real font size.
    """
    def _write_pack(name, layout):
        path = init_pack(name, out_dir=tmp_path)
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        data["layout"].update(layout)
        path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
        return path

    with pytest.raises(StylePackError):
        load_pack(_write_pack("boxbad", {"title_box_ref": "title_only"}))

    ok = load_pack(_write_pack("quoted", {"title_style": {"size_pt": "88"}}))
    assert ok.title_max_pt == 88

    with pytest.raises(StylePackError):
        load_pack(_write_pack("tall", {"title_style": {"size_pt": "tall"}}))
