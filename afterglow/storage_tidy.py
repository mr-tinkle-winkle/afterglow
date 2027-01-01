"""Settings > Advanced > Tidy Old Clips (off by default): a clip that hasn't
changed for `tidy_after_days` (30 by default) loses its Edit Backup (Undo
Edits goes, the edit stays -- clips with a "Keep" filter from Clear Edit
Backups are skipped) and its input overlay pieces are cut to the clip's
length when they run longer.

"Changed" = the clip's file, its overlay or its Edit Backup was written. Runs
in the background a minute after the app opens, then every 6 hours.
"""
from __future__ import annotations

import time
from pathlib import Path

from . import config as config_module, library, overlay_support, overlay_compact


def _mtime(p) -> float:
    try:
        return Path(p).stat().st_mtime
    except OSError:
        return 0.0


def last_change(v) -> float:
    stamps = [_mtime(v.path)]
    side = overlay_support.sidecar_dir(v.path)
    stamps.append(_mtime(side / overlay_compact.MANIFEST))
    if v.backup_path:
        stamps.append(_mtime(v.backup_path))
    return max(stamps)


def trim_overlay_to_clip(clip) -> int:
    """Cut pieces longer than the clip to its length (they line up with the
    clip's END). Returns the bytes saved."""
    d = overlay_support.sidecar_dir(clip)
    files = overlay_compact.piece_files(d)
    if not files:
        return 0
    dur = overlay_support._probe_duration(clip)
    if dur <= 0:
        return 0
    saved = 0
    for f in files:
        pdur = overlay_support._probe_duration(f)
        extra = pdur - dur
        if extra <= 0.05:
            continue
        tmp = f.with_name(f".{f.stem}.tidy{f.suffix}")
        try:
            before = f.stat().st_size
            overlay_support.cut_piece(f, tmp, extra, dur)
            tmp.replace(f)
            saved += max(0, before - f.stat().st_size)
        except Exception:  # noqa: BLE001 -- keep the piece as it was
            tmp.unlink(missing_ok=True)
    return saved


def tidy(settings=None, now: "float | None" = None) -> dict:
    """One pass (see the module docstring). Returns what it did."""
    s = settings or config_module.load_readonly()
    out = {"backups": 0, "overlays": 0, "bytes": 0}
    if not getattr(s, "tidy_old_clips", False):
        return out
    cutoff = (now or time.time()) - max(1, int(getattr(s, "tidy_after_days", 30) or 30)) * 86400
    keep = {t.lower() for t in (getattr(s, "clear_backups_keep_filters", None) or [])}
    for v in library.list_videos():
        if not v.path or not Path(v.path).is_file() or last_change(v) > cutoff:
            continue
        if v.has_edit and v.backup_path and not (keep and any(t.lower() in keep for t in v.tags)):
            size = int(_mtime(v.backup_path) and Path(v.backup_path).stat().st_size)
            try:
                library.clear_edit_backup(v.id)
                out["backups"] += 1
                out["bytes"] += size
            except Exception:  # noqa: BLE001
                pass
        saved = trim_overlay_to_clip(v.path)
        if saved:
            out["overlays"] += 1
            out["bytes"] += saved
    return out
