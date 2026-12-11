"""CoverLock command-line interface (typer).

Commands (the whole `init → lock → gen → regen → gallery` loop):

* ``coverlock init``    — scaffold a style-pack draft from a style description.
* ``coverlock lock``    — validate + hash-lock a style-pack, freezing the style.
* ``coverlock gen``     — render a compliant cover set from a titles file.
* ``coverlock regen``   — re-render exactly one cover, keeping the rest intact.
* ``coverlock gallery`` — build the 10-cover consistency gallery + self-proof.
* ``coverlock models``  — list available image models.
* ``coverlock rules``   — show the loaded platform rule table.

Every command runs fully offline with ``--model mock`` (no key, no network), so
``init → lock → gen → gallery`` is demonstrable end to end out of the box.
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import typer

from . import __version__
from .compose import compose_cover
from .models import ImageRequest, available_models, get_model
from .rules import RuleError, load_platform_rules_cached

app = typer.Typer(
    name="coverlock",
    help="Lock an account-level cover style-pack; render size-compliant, "
    "safe-zone-aware vertical cover sets for Xiaohongshu.",
    add_completion=False,
    no_args_is_help=True,
)


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"coverlock {__version__}")
        raise typer.Exit()


@app.callback()
def _main(
    version: bool = typer.Option(
        False, "--version", "-V", callback=_version_callback, is_eager=True,
        help="Show version and exit.",
    ),
) -> None:
    """CoverLock — consistent, compliant Xiaohongshu cover sets from a locked style-pack."""


def _read_titles(path: Path) -> list[str]:
    """Read one cover title per non-blank line.

    Every non-blank line is a title. There is deliberately NO comment syntax: a
    former ``not ln.startswith("#")`` filter silently discarded legitimately
    '#'-prefixed titles ("#1 极简封面"), shrinking the set with no warning even
    though ``--titles`` and the README promise one cover title per line.

    Read as ``utf-8-sig`` so a BOM written by a Windows editor is stripped instead
    of becoming an invisible first character inside cover 1's title. A file that
    is not UTF-8 at all (e.g. legacy GBK) is a usage error — the CLI's standard
    clean ``BadParameter`` — not a raw ``UnicodeDecodeError`` traceback.
    """
    if not path.is_file():
        raise typer.BadParameter(f"titles file not found: {path}")
    try:
        text = path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as exc:
        raise typer.BadParameter(
            f"titles file {path} is not valid UTF-8 ({exc}); "
            f"re-save it as UTF-8 (e.g. `iconv -f GBK -t UTF-8`)."
        )
    lines = [ln.strip() for ln in text.splitlines()]
    titles = [ln for ln in lines if ln]
    if not titles:
        raise typer.BadParameter(f"titles file {path} has no usable lines")
    return titles


def _rules_and_size(platform: str, size: Optional[str]):
    """Resolve the platform rule table and the requested named size.

    A typo'd ``--platform`` or ``--size`` is ordinary usage error, not a crash:
    translate the library's ``RuleError`` into the CLI's standard clean
    ``BadParameter`` (``Error: …`` + exit 2), exactly like an unknown ``--model``.
    """
    try:
        rules = load_platform_rules_cached(platform)
        return rules, rules.size(size)
    except RuleError as exc:
        raise typer.BadParameter(str(exc))


def _echo_cover_line(dest: Path, rep) -> None:
    mark = "✓" if rep.fully_compliant else "✗"
    typer.echo(
        f"  [{mark}] {dest.name}  {rep.width}x{rep.height}  "
        f"size={'✓' if rep.size_compliant else '✗'} "
        f"safe-zone={'✓' if rep.title_in_safe_zone else '✗'}"
    )


@app.command()
def gen(
    titles: Path = typer.Option(..., "--titles", "-t", help="Text file, one cover title per line."),
    pack: Optional[Path] = typer.Option(None, "--pack", "-p", help="Style-pack YAML (a locked pack keeps the set consistent)."),
    model: Optional[str] = typer.Option(None, "--model", "-m", help="Override the image model (e.g. mock, doubao, qwen)."),
    out: Path = typer.Option(Path("out"), "--out", "-o", help="Output directory for cover_NN.png."),
    platform: str = typer.Option("xiaohongshu", "--platform", help="Platform rule table (used when no pack is given)."),
    size: Optional[str] = typer.Option(None, "--size", help="Named size to enforce (default: platform default)."),
    seed: Optional[int] = typer.Option(None, "--seed", help="Base seed for reproducible main visuals (packless mode)."),
    require_lock: bool = typer.Option(
        True, "--require-lock/--no-require-lock",
        help="When a pack is given, require it to be locked and unmodified (default: on).",
    ),
) -> None:
    """Render a size-compliant, safe-zone-aware cover for each title.

    With ``--pack``, the covers are rendered from the *locked* style-pack (same
    model + scaffold + palette + layout for every cover) and a sidecar is written
    so ``regen`` / ``gallery`` can reconstruct the set. Without a pack it runs the
    packless m1 path (handy for a one-off ``--model mock`` demo).
    """
    title_list = _read_titles(titles)

    if pack is not None:
        _gen_from_pack(pack, title_list, out, model=model, size=size, require_lock=require_lock)
        return

    # -- packless path (no style-pack; a quick offline demo) ---------------- #
    from . import stylepack

    rules, size_spec = _rules_and_size(platform, size)
    model_name = model or "mock"
    try:
        image_model = get_model(model_name)
    except Exception as exc:  # ModelError
        raise typer.BadParameter(str(exc))

    out.mkdir(parents=True, exist_ok=True)
    size_ok = zone_ok = 0
    compliance: list = []
    typer.echo(
        f"coverlock gen · model={model_name} · size={size_spec.name} "
        f"({size_spec.width}x{size_spec.height}) · {len(title_list)} title(s)"
    )
    for i, title in enumerate(title_list, start=1):
        prompt = f"极简杂志风、莫兰迪低饱和、大留白、单一主体居中，画面不含任何文字. {title} 主视觉，低饱和莫兰迪配色，不含文字"
        req = ImageRequest(
            prompt=prompt,
            width=size_spec.width,
            height=size_spec.height,
            seed=(seed + i) if seed is not None else None,
        )
        # Mirror _gen_from_pack: a provider returning non-image/truncated bytes or
        # a zero-area visual is a usage-visible failure, not a PIL traceback. Both
        # gen paths must surface the same clean `Error: …` + exit 2.
        try:
            main_visual = image_model.generate(req)
            cover = compose_cover(main_visual, title, rules, size_name=size_spec.name)
        except Exception as exc:  # ModelError, UnidentifiedImageError, ComposeError…
            raise typer.BadParameter(str(exc))
        dest = out / f"cover_{i:02d}.png"
        cover.save(dest)
        rep = cover.report
        compliance.append(stylepack.report_to_compliance(rep))
        size_ok += int(rep.size_compliant)
        zone_ok += int(rep.title_in_safe_zone)
        _echo_cover_line(dest, rep)

    # Persist a sidecar so `regen` / `gallery` can reconstruct this exact set
    # and read each cover's compose-time safe-zone verdict verbatim — without it
    # the gallery's no-sidecar fallback (_recompute_safe_zone with title=None)
    # reports 0/N for covers `gen` just verified as compliant, so the
    # documented install-to-gallery mock chain (README: "install → gallery …
    # 跑通全链路 … size-compliant 10/10 · titles-in-safe-zone 10/10") lies. The
    # pack path already writes this sidecar (see _gen_from_pack); the packless
    # m1 demo path now does too, keyed by the CLI `platform` with null pack
    # provenance (no pack ⇒ no locked_sha).
    stylepack.write_sidecar(
        out, None, list(title_list), size_spec.name,
        compliance=compliance, platform=platform,
    )

    n = len(title_list)
    typer.echo(f"done · size-compliant {size_ok}/{n} · titles-in-safe-zone {zone_ok}/{n} · out={out}")
    if size_ok != n or zone_ok != n:
        raise typer.Exit(code=1)


def _gen_from_pack(
    pack: Path,
    title_list: list[str],
    out: Path,
    *,
    model: Optional[str],
    size: Optional[str],
    require_lock: bool,
) -> None:
    """Render a cover set from a (locked) style-pack via the stylepack module."""
    from . import stylepack

    try:
        sp = stylepack.load_pack(pack)
    except stylepack.StylePackError as exc:
        raise typer.BadParameter(str(exc))

    # Verify the ORIGINAL pack's lock BEFORE applying any --model override, so
    # a pack tampered after lock (palette/layout/scaffold/platform edited
    # without re-locking) is still detected even when --model is passed. The
    # guard used to be `if require_lock and not model:`, which exempted lock
    # verification entirely whenever --model was supplied — but the override is
    # in-memory only and legitimately diverges from the sha; the original pack's
    # OTHER locked fields must still be checked. This completes the m2 guarantee.
    if require_lock:
        try:
            stylepack.verify_lock(sp)
        except stylepack.LockError as exc:
            raise typer.BadParameter(str(exc))

    if model:
        # Allow overriding the pack's model on the CLI (e.g. --model mock offline).
        # The override is in-memory only; the on-disk lock is unaffected.
        sp = stylepack.with_model_override(sp, model)

    rules, size_spec = _rules_and_size(sp.platform, size)
    typer.echo(
        f"coverlock gen · pack={sp.id} "
        f"({'locked' if sp.is_locked else 'UNLOCKED'}) · model={sp.model_target} · "
        f"size={size_spec.name} ({size_spec.width}x{size_spec.height}) · {len(title_list)} title(s)"
    )

    out.mkdir(parents=True, exist_ok=True)
    size_ok = zone_ok = 0
    compliance: list = []
    for i, title in enumerate(title_list, start=1):
        try:
            cover = stylepack.render_cover(sp, title, i, rules, size_name=size_spec.name)
        except Exception as exc:  # ModelError etc.
            raise typer.BadParameter(str(exc))
        dest = out / f"cover_{i:02d}.png"
        cover.save(dest)
        rep = cover.report
        compliance.append(stylepack.report_to_compliance(rep))
        size_ok += int(rep.size_compliant)
        zone_ok += int(rep.title_in_safe_zone)
        _echo_cover_line(dest, rep)

    # Persist the sidecar so `regen` / `gallery` can reconstruct this exact set,
    # including each cover's compose-time safe-zone verdict (the gallery reads it
    # verbatim rather than re-deriving with the platform default font, which
    # diverges from the pack's locked title typography).
    stylepack.write_sidecar(out, sp, list(title_list), size_spec.name, compliance=compliance)

    n = len(title_list)
    typer.echo(f"done · size-compliant {size_ok}/{n} · titles-in-safe-zone {zone_ok}/{n} · out={out}")
    if size_ok != n or zone_ok != n:
        raise typer.Exit(code=1)


@app.command()
def models() -> None:
    """List the image models CoverLock can drive."""
    for name in available_models():
        suffix = "  (offline, no key)" if name == "mock" else "  (needs API key)"
        typer.echo(f"{name}{suffix}")


@app.command()
def rules(
    platform: str = typer.Option("xiaohongshu", "--platform", help="Platform rule table to show."),
) -> None:
    """Print the loaded platform rule table (sizes + safe-zones)."""
    try:
        r = load_platform_rules_cached(platform)
    except RuleError as exc:
        raise typer.BadParameter(str(exc))
    typer.echo(f"platform: {r.platform} ({r.display_name}) · default={r.default_aspect}")
    for name in r.size_names():
        s = r.size(name)
        sz = s.safe_zone
        typer.echo(
            f"  {name}: {s.width}x{s.height}  safe_zone=({sz.x},{sz.y},{sz.width},{sz.height})"
        )


# --------------------------------------------------------------------------- #
# Style-pack lifecycle commands (m2 / m3).
# --------------------------------------------------------------------------- #
@app.command()
def init(
    pack_id: str = typer.Argument(..., help="Style-pack id (also the output filename stem)."),
    desc: str = typer.Option("", "--desc", "-d", help="Free-text account style description."),
    out: Path = typer.Option(Path("."), "--out", "-o", help="Directory to write <pack_id>.yaml into."),
) -> None:
    """Scaffold a new style-pack draft from a style description."""
    from . import stylepack

    try:
        dest = stylepack.init_pack(pack_id=pack_id, desc=desc, out_dir=out)
    except stylepack.StylePackError as exc:
        raise typer.BadParameter(str(exc))
    typer.echo(f"created style-pack draft: {dest}")
    typer.echo(f"next: edit it, then `coverlock lock {dest}` to freeze the style.")


@app.command()
def lock(
    pack: Path = typer.Argument(..., help="Path to the style-pack YAML to lock."),
) -> None:
    """Validate + hash-lock a style-pack, freezing its style."""
    from . import stylepack

    try:
        sha = stylepack.lock_pack(pack)
    except stylepack.StylePackError as exc:
        raise typer.BadParameter(str(exc))
    typer.echo(f"locked {pack}")
    typer.echo(f"locked_sha: {sha}")
    typer.echo("the style is now frozen; any edit to a locked field will be detected.")


@app.command()
def regen(
    pack: Path = typer.Option(..., "--pack", "-p", help="Locked style-pack YAML."),
    index: int = typer.Option(..., "--index", "-i", help="1-based index of the cover to re-render."),
    title: str = typer.Option(..., "--title", help="New title for that single cover."),
    out: Path = typer.Option(Path("out"), "--out", "-o", help="Cover output directory (from `gen`)."),
) -> None:
    """Re-render exactly one cover, keeping the rest of the locked set intact."""
    from . import stylepack

    try:
        dest = stylepack.regen_one(pack_path=pack, index=index, title=title, out_dir=out)
    except Exception as exc:  # StylePackError/LockError, ComposeError, ModelError, …
        # Mirror _gen_from_pack's translation: a render failure (an empty
        # --title raising ComposeError, a failing provider raising ModelError)
        # is a usage error with a clean message, never a raw traceback.
        raise typer.BadParameter(str(exc))
    typer.echo(f"regenerated cover {index:02d} → {dest} (same locked pack; other covers untouched)")


@app.command()
def gallery(
    pack: Optional[Path] = typer.Option(None, "--pack", "-p", help="Locked style-pack YAML (optional; inferred from the set otherwise)."),
    out: Path = typer.Option(Path("out"), "--out", "-o", help="Directory holding cover_NN.png."),
    image: Optional[Path] = typer.Option(None, "--image", help="Where to write the gallery (default: <out>/gallery.png)."),
) -> None:
    """Compose the 10-cover consistency gallery with the compliance self-proof."""
    from . import gallery as gallery_mod
    from . import stylepack

    try:
        report = gallery_mod.build_gallery(pack_path=pack, covers_dir=out, out_path=image)
    except (gallery_mod.GalleryError, stylepack.StylePackError) as exc:
        raise typer.BadParameter(str(exc))
    typer.echo(f"gallery → {report.image_path}")
    typer.echo(report.footer)
    if not report.all_compliant:
        typer.echo("warning: not every cover is fully compliant.", err=True)
        raise typer.Exit(code=1)


if __name__ == "__main__":  # pragma: no cover
    app()
