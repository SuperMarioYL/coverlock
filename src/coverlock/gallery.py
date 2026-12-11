"""Consistency gallery — the self-proving screenshot artifact (m3).

:func:`build_gallery` takes a locked pack's rendered cover set and composes a
single ``gallery.png``:

* an N-up grid of the covers (default up to 10, in a tidy row×col layout),
* a per-cover corner badge stamping ``4:5 ✓`` and ``安全区 ✓`` (size + safe-zone),
* a footer line ``size-compliant N/N · titles-in-safe-zone N/N`` — the machine
  self-proof that the whole locked set is compliant.

That image is the strongest shareable hook: at a glance it shows ten covers that
obviously came from one account, each provably compliant. The compliance numbers
are recomputed here from the covers on disk + the platform rules, so the footer
can never lie about a set it didn't actually check.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional, Sequence

from PIL import Image, ImageDraw, ImageFont, UnidentifiedImageError

from .rules import PlatformRules, Rect, RuleError, SizeSpec, load_platform_rules_cached
from .compose import ComposeError, layout_title
from . import stylepack as _sp

__all__ = [
    "GalleryError",
    "CoverAudit",
    "GalleryReport",
    "audit_cover",
    "build_gallery",
]

# Chrome colours (Morandi-neutral so the gallery reads as one calm sheet).
_BG = (244, 241, 236)
_CARD_BG = (255, 255, 255)
_BADGE_OK_BG = (58, 122, 92)
_BADGE_BAD_BG = (176, 74, 60)
_BADGE_TEXT = (248, 246, 242)
_FOOTER_TEXT = (58, 58, 58)
_ZONE_STROKE = (184, 92, 56)


class GalleryError(ValueError):
    """Raised when a gallery cannot be built (no covers, bad dimensions…)."""


@dataclass(frozen=True)
class CoverAudit:
    """The recomputed compliance verdict for one cover on disk."""

    path: Path
    width: int
    height: int
    size_name: Optional[str]
    size_compliant: bool
    # Safe-zone compliance is taken VERBATIM from the compose-time verdict
    # persisted in the .coverlock_titles.json sidecar (each cover's
    # ComplianceReport.title_in_safe_zone), so the footer can never diverge from
    # what compose_cover actually drew — a re-derivation with the platform DEFAULT
    # font would lie True for any pack that sets layout.title_font (a real CJK font
    # renders glyphs ~2x wider than the bundled default, so the re-derived block
    # is shorter and reports in-safe-zone for a cover whose real block overflows).
    # Legacy/foreign covers without a persisted verdict fall back to re-derivation.
    title_in_safe_zone: bool

    @property
    def fully_compliant(self) -> bool:
        return self.size_compliant and self.title_in_safe_zone


@dataclass(frozen=True)
class GalleryReport:
    """The gallery's self-proof: per-cover audits + rolled-up counts."""

    audits: tuple[CoverAudit, ...]
    size_compliant_count: int
    safe_zone_count: int
    total: int
    image_path: Path

    @property
    def footer(self) -> str:
        return (
            f"size-compliant {self.size_compliant_count}/{self.total} · "
            f"titles-in-safe-zone {self.safe_zone_count}/{self.total}"
        )

    @property
    def all_compliant(self) -> bool:
        return (
            self.total > 0
            and self.size_compliant_count == self.total
            and self.safe_zone_count == self.total
        )


def _matching_size(rules: PlatformRules, width: int, height: int) -> Optional[SizeSpec]:
    for name in rules.size_names():
        s = rules.size(name)
        if s.matches_dimensions(width, height):
            return s
    return None


def _recompute_safe_zone(
    rules: PlatformRules,
    title: Optional[str],
    size_name: Optional[str],
    width: int,
    height: int,
) -> bool:
    """Re-derive whether ``title``'s layout fits the safe zone, honestly.

    Mirrors compose.py's geometry: re-run ``layout_title`` for the sidecar
    title at the sidecar size and test the safe-zone. The verdict is trusted
    only when the cover on disk IS that named size (a real CoverLock cover);
    a foreign-sized or sidecar-less cover cannot be proven compliant and
    reports ``False``. This is the FALLBACK path used only when no compose-time
    verdict was persisted in the sidecar (legacy sets / foreign covers); the
    preferred path reads the persisted verdict verbatim so the gallery can never
    diverge from the pack's locked title typography (see :func:`audit_cover`).
    Note: this fallback re-derives with the platform DEFAULT font, so for a pack
    that sets layout.title_font it can under-report overflow — which is exactly
    why audit_cover prefers the persisted verdict.
    """
    if not title or not size_name:
        return False
    try:
        size = rules.size(size_name)
    except RuleError:
        return False
    # The cover on disk must actually be the named size, else the title the
    # sidecar describes was never drawn here → cannot be safe-zone-compliant.
    if (width, height) != (size.width, size.height):
        return False
    area = rules.title_area(size)
    try:
        layout = layout_title(title, area, defaults=rules.title_defaults)
    except ComposeError:
        return False
    return size.safe_zone.contains(layout.block)


def _read_cover_size(path: Path) -> tuple[int, int]:
    """Return a cover's pixel size, verifying the file fully decodes.

    ``Image.open`` is lazy: a truncated PNG still reports its header size, so a
    size-only read would count an undecodable cover as size-compliant. ``verify``
    forces the file's own integrity check (PNG chunk CRCs, JPEG structure) and
    raises ``OSError`` for a truncated/corrupt body, while a non-image raises
    ``UnidentifiedImageError`` at ``open``. Both mean the pixels cannot be
    audited, so both are reported by the caller as non-compliant instead of
    crashing the whole sheet (no traceback, no header-only pass).
    """
    with Image.open(path) as im:
        size = im.size
        im.verify()
    return size


def audit_cover(
    path: Path,
    rules: PlatformRules,
    *,
    title: Optional[str] = None,
    size_name: Optional[str] = None,
    safe_zone_verdict: Optional[bool] = None,
) -> CoverAudit:
    """Recompute a cover's compliance from its pixels + the platform rules.

    Size compliance is derived from the cover's pixel dimensions. Safe-zone
    compliance is taken VERBATIM from ``safe_zone_verdict`` (the compose-time
    ComplianceReport.title_in_safe_zone persisted in the sidecar by gen/regen)
    when one is supplied — but ONLY when the cover on disk still IS the
    sidecar's declared ``size_name`` (the verdict was computed for that size),
    so a cover swapped to another valid size or a foreign size cannot inherit
    a stale verdict and the footer can never self-prove a cover whose title
    was never laid out in the safe-zone of its current size. Otherwise it
    falls back to re-deriving the layout from the sidecar title — but only when
    the cover on disk actually IS that named size; otherwise it reports ``False``.

    A cover whose file cannot be opened or fully decoded (not an image, or a
    truncated/interrupted write) is reported as non-compliant — size and
    safe-zone both False — because an unreadable cover is provably not a
    verified compliant cover. Raising here would abort the audit of every other
    cover and print a traceback, contradicting the footer's "never lie about a
    set it didn't actually check" guarantee.
    """
    try:
        w, h = _read_cover_size(path)
    except (UnidentifiedImageError, OSError):
        return CoverAudit(
            path=path, width=0, height=0, size_name=None,
            size_compliant=False, title_in_safe_zone=False,
        )
    size = _matching_size(rules, w, h)
    # The persisted verdict was computed at compose time for the sidecar's
    # declared ``size_name``; it is only valid for a cover whose pixels still
    # match that size. Trusting it verbatim for a cover swapped to another
    # (valid) named size — or a foreign size — let the footer self-prove a
    # cover whose title was never laid out in the safe-zone of its current
    # size, reopening the "footer can never lie about a set it didn't
    # actually check" guarantee. So trust the verdict only when the cover on
    # disk IS the declared size; otherwise fall through to re-derivation,
    # which honestly returns False for a size mismatch (it checks the cover
    # actually is the named size before re-deriving the title block).
    if (
        safe_zone_verdict is not None
        and size_name is not None
        and size is not None
        and size.name == size_name
    ):
        title_in_safe_zone = bool(safe_zone_verdict)
    else:
        title_in_safe_zone = _recompute_safe_zone(rules, title, size_name, w, h)
    return CoverAudit(
        path=path,
        width=w,
        height=h,
        size_name=size.name if size else None,
        size_compliant=size is not None,
        title_in_safe_zone=title_in_safe_zone,
    )


def _discover_covers(covers_dir: Path) -> list[Path]:
    covers = sorted(covers_dir.glob("cover_*.png"))
    if not covers:
        raise GalleryError(
            f"no covers found in {covers_dir} (expected cover_01.png …); run `coverlock gen` first"
        )
    return covers


# The cover number encoded in the filename (cover_03.png -> 3). The sidecar's
# `titles` and `compliance` lists are written keyed by this NUMBER (titles[i-1]
# is the title for cover_{i:02d}.png), so a surviving cover keeps its own entry
# even when a middle cover was deleted and the on-disk file list shifted left.
_COVER_NUM_RE = re.compile(r"cover_(\d+)\.png$")


def _cover_number(path: Path) -> Optional[int]:
    """Parse the 1-based cover index encoded in a cover filename.

    ``cover_03.png`` -> 3. Returns ``None`` when the file doesn't follow the
    ``cover_NN.png`` naming (a manually dropped foreign image), so the caller's
    out-of-range guard routes it to the no-sidecar fallback path.
    """
    m = _COVER_NUM_RE.match(path.name)
    return int(m.group(1)) if m else None


def _sidecar_entry(
    seq: Optional[Sequence[Any]], cover_num: Optional[int]
) -> Optional[Any]:
    """Look up a sidecar list (titles / compliance) by 1-based cover NUMBER.

    Indexing by cover number — NOT by position in the sorted file list — means a
    deleted middle cover no longer makes every later cover shift left one slot
    and inherit the previous cover's title / persisted safe-zone verdict. Returns
    ``None`` for an out-of-range or unparsable index (legacy / foreign covers),
    which routes :func:`audit_cover` to its re-derivation fallback.
    """
    if not seq or cover_num is None:
        return None
    idx = cover_num - 1
    if 0 <= idx < len(seq):
        return seq[idx]
    return None


def _sidecar_verdict(
    compliance: Optional[Sequence[Any]], cover_num: Optional[int]
) -> Optional[bool]:
    """Read a cover's persisted safe-zone verdict from the sidecar by cover number."""
    entry = _sidecar_entry(compliance, cover_num)
    if isinstance(entry, dict) and "title_in_safe_zone" in entry:
        return bool(entry["title_in_safe_zone"])
    return None


def _grid_shape(n: int) -> tuple[int, int]:
    """Choose (rows, cols) for ``n`` covers, favouring a 5-wide sheet for 10."""
    if n <= 0:
        raise GalleryError("cannot build a gallery from zero covers")
    if n <= 3:
        return 1, n
    if n == 4:
        return 2, 2
    if n <= 6:
        return 2, 3
    if n <= 8:
        return 2, 4
    if n <= 10:
        return 2, 5
    cols = 5
    rows = (n + cols - 1) // cols
    return rows, cols


def _load_font(size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.load_default(size=size)


def _text_size(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont) -> tuple[int, int]:
    bbox = draw.textbbox((0, 0), text, font=font)
    return bbox[2] - bbox[0], bbox[3] - bbox[1]


def _draw_badge(
    draw: ImageDraw.ImageDraw,
    x: int,
    y: int,
    text: str,
    ok: bool,
    font: ImageFont.FreeTypeFont,
) -> int:
    """Draw a small rounded compliance badge; return its width."""
    tw, th = _text_size(draw, text, font)
    pad_x, pad_y = 12, 6
    w, h = tw + 2 * pad_x, th + 2 * pad_y
    bg = _BADGE_OK_BG if ok else _BADGE_BAD_BG
    draw.rounded_rectangle((x, y, x + w, y + h), radius=h // 2, fill=bg)
    draw.text((x + pad_x, y + pad_y - 1), text, font=font, fill=_BADGE_TEXT)
    return w


def _verify_set_provenance(
    pack: "_sp.StylePack",
    side: "dict[str, Any]",
    covers_dir: Path,
) -> None:
    """Raise ``StylePackError`` when ``pack`` did not generate the set in ``side``.

    ``verify_lock`` only proves the PASSED pack is locked and unedited — it says
    nothing about the set on disk. Without comparing the pack to the sidecar's
    recorded provenance, a DIFFERENT locked pack could anchor (and self-prove)
    a set it never generated. Same guard pattern as ``regen_one``'s provenance
    checks: only refuse on fields the sidecar actually records, so matching
    sets and legacy/foreign sidecars without the keys still pass.

    * locked_sha recorded → must equal the pack's current ``locked_sha`` (a
      mismatch means another pack, or an earlier lock of this one).
    * else pack_id recorded → must equal the pack's ``id`` (unlocked-gen /
      legacy sidecars record the id but no sha).
    * else (both keys null — the packless ``gen`` marker) → the set has no pack
      provenance at all and cannot be anchored to any ``--pack``.
    """
    set_sha = side.get("locked_sha")
    if set_sha:
        if str(set_sha) != str(pack.locked_sha):
            raise _sp.StylePackError(
                f"cover set in {covers_dir} was generated from lock "
                f"{str(set_sha)[:12]}… but pack {pack.id!r} is at lock "
                f"{str(pack.locked_sha)[:12]}… (a different pack, or this pack "
                f"was re-locked after gen) — re-run `coverlock gen` to "
                f"regenerate the set in the current style, or run `coverlock "
                f"gallery` without --pack"
            )
        return
    set_pack_id = side.get("pack_id")
    if set_pack_id:
        if str(set_pack_id) != pack.id:
            raise _sp.StylePackError(
                f"cover set in {covers_dir} was generated from pack "
                f"{set_pack_id!r}, not {pack.id!r}; run `coverlock gallery` "
                f"with the set's own pack or without --pack"
            )
        return
    raise _sp.StylePackError(
        f"cover set in {covers_dir} was generated without a style-pack "
        f"(packless gen); `gallery --pack` cannot anchor it to pack "
        f"{pack.id!r} — run `coverlock gallery` without --pack"
    )


def build_gallery(
    pack_path: Optional[str | Path] = None,
    covers_dir: str | Path = "out",
    *,
    out_path: Optional[str | Path] = None,
    max_covers: int = 10,
    thumb_width: int = 360,
) -> GalleryReport:
    """Compose ``gallery.png`` from a rendered cover set + write it to disk.

    Args:
        pack_path: the locked pack (used only to resolve the platform rule table
            and to re-verify the lock; may be ``None`` to infer from the sidecar).
        covers_dir: directory holding ``cover_NN.png`` (as written by ``gen``).
        out_path: where to write the gallery (default ``<covers_dir>/gallery.png``).
        max_covers: cap how many covers are PLACED in the sheet (the thesis
            artifact is 10 cells). Every cover on disk is still audited, so the
            footer/exit code describe the whole set.
        thumb_width: per-cover thumbnail width in the grid.

    Returns:
        A :class:`GalleryReport` whose ``footer`` is the compliance self-proof.
    """
    covers_dir = Path(covers_dir)
    # Audit EVERY cover on disk; ``max_covers`` caps only how many are PLACED in
    # the contact sheet. Truncating the file list before auditing (the previous
    # behaviour) meant a set with more than ``max_covers`` covers reported a full
    # pass over a strict subset: cover 11..N were never checked, so a
    # non-compliant cover past the grid still yielded ``size-compliant 10/10``,
    # all_compliant=True and exit 0 — the footer lying about a set it didn't
    # actually check.
    cover_paths = _discover_covers(covers_dir)

    platform = "xiaohongshu"
    titles: Optional[list[str]] = None
    size_name: Optional[str] = None
    side_compliance: list = []
    # Prefer the sidecar (records platform + per-cover titles + the size + each
    # cover's compose-time safe-zone verdict), so the safe-zone count reflects
    # what compose_cover actually drew instead of a default-font re-derivation.
    try:
        side = _sp.read_sidecar(covers_dir)
        platform = str(side.get("platform") or platform)
        side_titles = side.get("titles") or []
        if side_titles:
            titles = [str(t) for t in side_titles]
        size_name = side.get("size_name")
        side_compliance = side.get("compliance") or []
    except _sp.StylePackError:
        side = None
    if pack_path is not None:
        pack = _sp.load_pack(pack_path)
        _sp.verify_lock(pack)  # a gallery must self-prove it came from a locked pack
        # The set must actually have come from THIS pack. verify_lock above only
        # proves the passed pack is locked and unedited; without comparing it to
        # the sidecar's recorded provenance, a DIFFERENT locked pack used to
        # self-prove a set it never generated — the per-cover verdicts were
        # individually real, but the artifact's "one locked pack" claim was
        # false. Guarded on what the sidecar actually records (see the helper).
        if side is not None:
            _verify_set_provenance(pack, side, covers_dir)
        platform = pack.platform

    rules = load_platform_rules_cached(platform)
    audits = [
        audit_cover(
            p,
            rules,
            # Index the sidecar by the cover NUMBER encoded in the filename
            # (cover_03.png -> 3), not by position in the sorted file list, so a
            # deleted middle cover stops making every later cover inherit the
            # previous cover's title + persisted safe-zone verdict. Out-of-range
            # / unparsable numbers fall back to re-derivation inside audit_cover.
            title=_sidecar_entry(titles, _cover_number(p)),
            size_name=size_name,
            safe_zone_verdict=_sidecar_verdict(side_compliance, _cover_number(p)),
        )
        for p in cover_paths
    ]

    report_image = _compose_grid(audits, max_covers=max_covers, thumb_width=thumb_width)
    dest = Path(out_path) if out_path else covers_dir / "gallery.png"
    dest.parent.mkdir(parents=True, exist_ok=True)
    report_image.save(dest)

    size_ok = sum(a.size_compliant for a in audits)
    zone_ok = sum(a.title_in_safe_zone for a in audits)
    return GalleryReport(
        audits=tuple(audits),
        size_compliant_count=size_ok,
        safe_zone_count=zone_ok,
        total=len(audits),
        image_path=dest,
    )


def _cell_aspect(paths: Sequence[Path]) -> float:
    """Height/width ratio for the thumbnail cells, from the first decodable cover.

    Every cell uses one aspect so the grid stays a tidy contact sheet. The first
    cover may be unreadable (audit_cover reports it as non-compliant), so probe
    in order and fall back to the 4:5 ratio when nothing decodes.
    """
    for path in paths:
        try:
            with Image.open(path) as im:
                w, h = im.size
            if w:
                return h / w
        except (UnidentifiedImageError, OSError):
            continue
    return 1.25


def _compose_grid(
    audits: Sequence[CoverAudit],
    *,
    max_covers: int,
    thumb_width: int,
) -> Image.Image:
    """Draw the contact sheet for the first ``max_covers`` audits.

    The footer counts ALL audits, not just the placed ones: ``max_covers`` is a
    contact-sheet layout cap (the thesis artifact is 10 cells), never a licence
    to ignore covers that exist on disk.
    """
    placed = audits[:max_covers]
    n = len(placed)
    rows, cols = _grid_shape(n)

    # Uniform thumbnail cells (use the first READABLE cover's aspect for the cell
    # height; an unreadable cover keeps its empty card + "✗" badges rather than
    # aborting the sheet).
    aspect = _cell_aspect([a.path for a in placed])
    thumb_h = int(round(thumb_width * aspect))

    gutter = 24
    margin = 40
    header_h = 96
    footer_h = 88

    grid_w = cols * thumb_width + (cols - 1) * gutter
    grid_h = rows * thumb_h + (rows - 1) * gutter
    canvas_w = grid_w + 2 * margin
    canvas_h = header_h + grid_h + footer_h + 2 * margin

    canvas = Image.new("RGB", (canvas_w, canvas_h), _BG)
    draw = ImageDraw.Draw(canvas)

    title_font = _load_font(34)
    badge_font = _load_font(18)
    footer_font = _load_font(30)

    # Header.
    draw.text((margin, margin), "CoverLock · consistency gallery", font=title_font, fill=_FOOTER_TEXT)

    top = margin + header_h
    for i, audit in enumerate(placed):
        r, c = divmod(i, cols)
        x = margin + c * (thumb_width + gutter)
        y = top + r * (thumb_h + gutter)

        # Card backdrop.
        draw.rounded_rectangle((x - 6, y - 6, x + thumb_width + 6, y + thumb_h + 6), radius=14, fill=_CARD_BG)

        try:
            with Image.open(audit.path) as im:
                thumb = im.convert("RGB").resize((thumb_width, thumb_h), Image.LANCZOS)
                thumb.load()
            canvas.paste(thumb, (x, y))
        except (UnidentifiedImageError, OSError):
            # Unreadable cover: leave the card empty; the "✗" badges below still
            # report its audited verdict instead of aborting the whole sheet.
            pass

        # Compliance badges, bottom-right of each thumbnail.
        size_label = f"{audit.size_name or '?'} ✓" if audit.size_compliant else "size ✗"
        zone_label = "安全区 ✓" if audit.title_in_safe_zone else "安全区 ✗"
        bw2 = _text_size(draw, zone_label, badge_font)[0] + 24
        by = y + thumb_h - 40
        _draw_badge(draw, x + thumb_width - bw2 - 10, by, zone_label, audit.title_in_safe_zone, badge_font)
        bw1 = _text_size(draw, size_label, badge_font)[0] + 24
        _draw_badge(draw, x + thumb_width - bw2 - bw1 - 20, by, size_label, audit.size_compliant, badge_font)

    # Footer self-proof — counted over EVERY audited cover, including those past
    # the placement cap, so the numbers describe the whole set on disk.
    total = len(audits)
    size_ok = sum(a.size_compliant for a in audits)
    zone_ok = sum(a.title_in_safe_zone for a in audits)
    footer = f"size-compliant {size_ok}/{total} · titles-in-safe-zone {zone_ok}/{total}"
    fy = canvas_h - margin - footer_h + 20
    draw.text((margin, fy), footer, font=footer_font, fill=_FOOTER_TEXT)

    return canvas
