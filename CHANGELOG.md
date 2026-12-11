# Changelog

All notable changes to this project are documented here.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.9.0] - 2026-12-12

### Fixed

- **The gallery audits an unreadable cover instead of crashing or passing it** — a
  cover file that is not an image raised `UnidentifiedImageError` from `audit_cover`,
  and a truncated PNG still reported its header size, so it was counted
  size-compliant with the sidecar's safe-zone verdict; the thumbnail reopen then
  aborted the whole sheet with `OSError: image file is truncated`. `audit_cover` now
  fully verifies the file and reports an undecodable cover as non-compliant (size and
  safe-zone both `✗`), and the grid leaves an empty card for it — the footer
  describes the whole set honestly (`1/3` in the reproduction) and the CLI exits 1
  without a traceback.
- **`lock` rejects a pack whose platform has no rule table** — `platform` is part of
  the locked identity, but `lock_pack` never resolved it, so a pack with
  `platform: weibo` printed "the style is now frozen" and every render path then
  failed with "no rule file". `lock` now validates the platform (naming the
  available ones) and writes nothing on failure.
- **The packless `gen` path keeps the clean error surface** — a provider returning
  non-image bytes escaped as a raw `UnidentifiedImageError` traceback on the packless
  path while `--pack` translated the same failure into `Error: …` + exit 2. Both
  paths now share the translation.
- **Titles files are read BOM-tolerantly and non-UTF-8 is a clean error** — a UTF-8
  BOM was kept inside cover 1's title (`'\ufeff标题一'`, drawn and persisted), and a
  GBK file (legacy Windows editors) crashed with `UnicodeDecodeError`. The reader is
  now `utf-8-sig` and translates an undecodable file into the CLI's standard
  `Error: …` + exit 2.
- **Two silently ignored layout fields are validated** — `layout.title_box_ref` was
  accepted and read nowhere, and a quoted `size_pt: "88"` loaded as `None` (rendering
  at the platform default). Unsupported box refs now raise, and a numeric string is
  honoured as the real font size, so a locked layout field always has an effect.

## [0.8.0] - 2026-11-04

### Fixed

- **The gallery audits every cover on disk, not just the first 10** — `build_gallery`
  truncated the discovered cover list before auditing, so a set with more than 10
  covers self-proved only a subset: a non-compliant `cover_11.png` was never checked
  and the footer still read `size-compliant 10/10 · titles-in-safe-zone 10/10` with
  exit 0 and `all_compliant=True`. `max_covers` now caps only the contact-sheet
  placement while the footer and the CLI exit code describe the whole set
  (`10/11` and exit 1 in the reproduction).
- **Unknown `--platform` / `--size` is a clean usage error** — `gen` (both the pack
  and packless paths) and `rules` resolved the rule table and named size without
  translating the library's `RuleError`, so a typo'd value escaped as a raw
  traceback with exit 1 while every other user-input failure prints `Error: …` and
  exits 2 (e.g. an unknown `--model`). All three sites now share the same
  `BadParameter` translation.
- **Titles starting with `#` are no longer dropped** — `_read_titles` filtered out any
  line starting with `#` (an undocumented comment convention), silently discarding
  legitimate numbered titles like `#1 极简封面` even though `--titles` and the README
  promise one cover title per line. Every non-blank line is now a title; an
  empty/all-blank file still raises.
- **`layout.title_style.align: left|right` is honoured per line** — `_draw_title`
  centred every wrapped line inside the title block regardless of the locked align,
  so a pack that locked `left`/`right` still produced centre-ragged lines. The align
  now positions each line (left → block start, right → block end, centre unchanged).
- **Version surfaces back in lockstep** — both README badges still advertised
  `v0.5.0`, the demo record said `0.6.0`, and the changelog's `[Unreleased]` link
  pointed at `v0.6.0` with no `[0.7.0]` definition at all. Every surface
  (`VERSION`, `pyproject.toml`, `__version__`, README badges in both locales,
  `docs/demo-results.json`, this changelog, and `web/site.json` in its existing
  mixed prefix style) now agrees, guarded by `tests/test_version.py`.

## [0.7.0] - 2026-09-24

### Fixed

- **`regen` refuses to inject a pack into a packless set** — the v0.6.0
  packless `gen` path writes a sidecar with null pack provenance
  (`pack_id`/`locked_sha` both null), and `regen_one`'s re-lock guard was
  skipped for a null set sha, so `coverlock regen --pack <any locked pack>`
  against a `gen --model mock` set rendered one cover in the pack's style
  inside the mock set (a mixed set) and rewrote the sidecar's provenance to
  the pack — falsely claiming the whole packless set originated from it. Regen
  now refuses when the sidecar explicitly records null pack provenance and
  points to `coverlock gen --pack` for evolving a set into a pack's style.
  This closes the provenance axis of the mixing family v0.5.0 (re-locked
  pack) and v0.6.0 (foreign size) already closed.
- **`gallery --pack` verifies the set's recorded provenance** — `build_gallery`
  loaded and `verify_lock`ed the passed pack without ever comparing it to the
  sidecar's recorded origin, so a different locked pack self-proved a set it
  never generated (`all_compliant=True` for another pack's covers). The
  gallery now refuses a pack whose `locked_sha` (or, for sidecars without one,
  `pack_id`) does not match the set's recorded provenance, and refuses to
  anchor a packless set to any pack — while a matching pack and
  `gallery` without `--pack` behave exactly as before.
- **`coverlock regen` surfaces render failures cleanly** — the CLI regen
  handler caught only `StylePackError`, so an empty `--title` (raising
  `ComposeError`) or a failing provider (raising `ModelError`) crashed with a
  raw traceback while the sibling pack path translates the same failures into
  a clean usage error. The handler now mirrors that `except Exception`
  translation, so the failure is `Error: …` + exit 2, and the set on disk is
  untouched.

## [0.6.0] - 2026-09-08

### Fixed

- **`regen` refuses a size that differs from the set's recorded size** —
  `regen_one` now compares the caller's `size_name` to the one the sidecar
  recorded at `gen` time. Regenerating one cover at another size used to render
  it in a foreign size while every other cover kept the old size, then rewrite
  the sidecar's single declared `size_name` to the new size — so the gallery's
  `audit_cover` size-swap gate routed every untouched old-size cover to
  `_recompute_safe_zone` (which honestly returns `False` for a size mismatch),
  making the footer lie for covers that WERE compliant at gen time. This closes
  the size-axis provenance hole the same way v0.5.0 closed the `locked_sha`
  axis; re-run `coverlock gen` to evolve a set's size. Guarded so the CLI
  regen path (which keeps the set's size) and legacy sidecars without a size
  still regenerate.
- **The packless `gen` path writes a sidecar** — the `coverlock gen --model
  mock` demo path (m1) now persists each cover's compose-time safe-zone
  verdict in a `.coverlock_titles.json` sidecar, just like the pack path
  always did. Without it, `gallery`'s no-sidecar fallback reported a
  definitive `0/N` for covers `gen` just verified as compliant, so the
  documented zero-key install-to-gallery chain (`size-compliant 10/10 ·
  titles-in-safe-zone 10/10`) lied. The packless path now self-proves
  honestly end to end.

## [0.5.0] - 2026-08-28

### Fixed

- **Gallery safe-zone verdict invalidated by a swapped size** — `audit_cover`
  now trusts the persisted `title_in_safe_zone` verdict only when the cover on
  disk still matches the sidecar's declared size. A cover overwritten with
  another valid Xiaohongshu size (e.g. 4:5 → 3:4) no longer inherits a stale
  `True` verdict computed for the original size, so the footer self-proof can
  no longer pass a cover whose title was never laid out in its current
  safe-zone.
- **`render_cover` forwards locked `model.params`** — the pack's locked
  model parameters (e.g. `guidance`) are now passed to the image model request
  instead of being silently dropped. The doubao client's `guidance` plumbing
  is no longer dead code; two packs that differ only in a model param now
  render differently, as their distinct lock identities imply.
- **`regen` refuses a re-locked pack** — `regen_one` now compares the pack's
  current `locked_sha` to the one the set was generated from. A pack re-locked
  after `gen` (an explicit style evolution) is rejected with a clear
  `LockError` so `regen` can no longer silently render one cover in a new
  style while the rest keep the old style, nor rewrite the sidecar to
  mislabel the whole set's origin. Re-run `coverlock gen` to evolve a set.

## [0.4.0] - 2026-08-14

### Fixed

- **Gallery sidecar indexed by cover number, not list position** — when a
  middle cover (e.g. `cover_03.png`) is deleted before `gallery` runs, the
  surviving covers now look up their own title / persisted safe-zone verdict by
  the cover number encoded in the filename (`cover_03.png` -> 3), so they no
  longer shift left one slot and inherit the deleted cover's verdict. The footer
  self-proof stops lying about a set with a gap.
- **Corrupt `.coverlock_titles.json` degrades gracefully** — `read_sidecar`
  now wraps `json.loads` and raises `StylePackError` on a truncated / malformed
  sidecar (e.g. an interrupted `gen`/`regen` write). `gallery` falls back to the
  no-sidecar path instead of crashing with a raw `JSONDecodeError`, and `regen`
  surfaces a clean error instead of a traceback.

### Added

- **Product site** — `web/site.json` (host `coverlock.lei6393.com`) formalized
  as a tracked target file and distribution channel: a static hero +
  CTA-to-GitHub landing surface, distinct from the CLI / Skill surfaces.

## [0.3.0] - 2026-08-07

### Fixed

- **Gallery safe-zone audit honors the pack's font** — the gallery now reads
  each cover's compose-time `title_in_safe_zone` verdict verbatim from the
  sidecar instead of re-deriving it with the platform default font, so a pack
  that sets `layout.title_font` can no longer report a false positive.
- **`layout_title` fallback respects `max_lines`** — the last-resort fallback
  no longer returns an unbounded line count; a title that cannot fit in
  `max_lines` at any size is capped honestly.
- **`--model` override no longer bypasses the lock check** — the original
  pack's lock is verified before the in-memory model override is applied, so a
  pack tampered after lock is still detected.

## [0.2.0] - 2026-08-02

### Fixed

- **Gallery safe-zone count is recomputed** — the footer no longer hardcodes
  every cover as title-in-safe-zone; the verdict is derived from the cover's
  title and the platform safe-zone.
- **Degenerate title fallback no longer lies** — when a title cannot fit even
  at `min_size_pt`, the fallback no longer reports `title_in_safe_zone=True`
  while the drawn text overflows it.

## [0.1.0] - 2026-07-05

### Added

- **Render size-compliant covers** — generate a cover set from a batch of
  titles: each cover is forced to an exact 4:5 or 3:4 canvas and its title is
  typeset entirely inside the Xiaohongshu safe-zone (auto shrink/wrap, never
  clipped). Platform geometry lives in an external, editable rule file
  (`assets/rules/xiaohongshu.yaml`) so sizes/safe-zones change without touching
  code.
- **Pluggable image models** — an offline, deterministic, zero-key `mock` model
  (so `install → gallery` runs with no key and no network), plus bring-your-own-key
  clients for 豆包 Seedream (`doubao-seedream`) and 阿里 Qwen-Image (`qwen-image`).
  Real provider clients import lazily, so a missing/broken one never breaks the
  offline core.
- **Lock a style-pack and regen a single cover** — persist a style-pack (model
  + prompt scaffold + palette + layout) as YAML and hash-lock it with sha256;
  `regen --index N` reuses the same locked pack to redraw one cover while the
  rest stay byte-for-byte identical (in-the-loop control).
- **Consistency gallery** — compose 10 covers from one locked pack into a single
  `gallery.png`: a 10-cell grid with per-cover `size ✓ / safe-zone ✓` corner
  badges and a self-proving footer (`size-compliant N/10 · titles-in-safe-zone
  N/10`).
- **CLI** (`coverlock`) — the full `init → lock → gen → regen → gallery` loop,
  plus `models` and `rules` introspection commands.

[Unreleased]: https://github.com/SuperMarioYL/coverlock/compare/v0.9.0...HEAD
[0.9.0]: https://github.com/SuperMarioYL/coverlock/compare/v0.8.0...v0.9.0
[0.8.0]: https://github.com/SuperMarioYL/coverlock/compare/v0.7.0...v0.8.0
[0.7.0]: https://github.com/SuperMarioYL/coverlock/compare/v0.6.0...v0.7.0
[0.6.0]: https://github.com/SuperMarioYL/coverlock/compare/v0.5.0...v0.6.0
[0.5.0]: https://github.com/SuperMarioYL/coverlock/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/SuperMarioYL/coverlock/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/SuperMarioYL/coverlock/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/SuperMarioYL/coverlock/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/SuperMarioYL/coverlock/releases/tag/v0.1.0
