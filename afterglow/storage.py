"""
Storage Filters: where a clip's file lives, decided by its filters.

Settings > Filters > Storage holds an ordered list of rules (config.StorageRule:
a filter name and a folder). A clip with one of those filters is kept in that
rule's folder -- the first matching rule wins when it has several -- and a clip
with none of them is kept in the clips folder (Settings > Clipping).

When it applies:
  - a new capture is written straight into its folder (clips.trigger_clip uses
    target_dir_for_tags with the Auto Add Filter result), so nothing is moved;
  - adding or removing a filter (library.add_tag_to_video / remove_tag_from_video)
    queues the clip on a background mover (relocate_soon), so the caller never
    waits on a copy to another drive;
  - existing clips move only when asked (Settings > Filters > Storage >
    "Move existing clips now", relocate_all) -- changing a rule never moves
    gigabytes on its own.

Only clips already in a folder afterglow manages (managed_dirs: the clips
folder, every rule folder, every folder a rule used to point at) are moved: a
clip that was imported from somewhere else stays where it is.

A move keeps the file name (numbered if taken), the modification time (the
thumbnail cache is keyed on it), the input-overlay sidecar, and an Advanced
Editor project's sources. Between drives the file is copied to a temporary name
first (skipped by the library scan), then renamed into place; the original is
removed only after the database points at the new copy.
"""
from __future__ import annotations

import logging
import os
import queue
import shutil
import threading
from pathlib import Path

from . import config

log = logging.getLogger("afterglow")

TMP_MARK = ".storage_tmp"


# ---------------------------------------------------------------- rules

def _norm(path) -> Path:
    p = Path(str(path)).expanduser()
    try:
        return p.resolve()
    except OSError:
        return p.absolute()


# Two rules don't name a filter: "Edited" and "Unedited" (the clip's edited
# mark). In config they're stored as these names; the dropdown shows the labels.
EDITED = "__edited__"
UNEDITED = "__unedited__"
SPECIAL_LABELS = {EDITED: "Edited", UNEDITED: "Unedited"}


def active_rules(settings=None) -> list[tuple[str, Path]]:
    """(filter name lower-cased, folder) of every complete rule, in priority order."""
    settings = settings or config.load_readonly()
    out = []
    for rule in getattr(settings, "storage_rules", []) or []:
        name = (rule.tag_name or "").strip()
        folder = (rule.folder or "").strip()
        if not name or not folder:
            continue
        p = Path(folder).expanduser()
        if not p.is_absolute():
            continue
        out.append((name.casefold(), p))
    return out


def target_dir_for_tags(tags, settings=None, edited: bool = False) -> Path:
    """Where a clip with these filters (and this edited mark) belongs."""
    settings = settings or config.load_readonly()
    have = {t.strip().casefold() for t in (tags or [])}
    have.add(EDITED if edited else UNEDITED)
    for name, folder in active_rules(settings):
        if name in have:
            return folder
    return settings.clips_path()


def tag_for_dir(directory, settings=None) -> "str | None":
    """The filter of the highest-priority rule whose folder is `directory`
    (None for the clips folder or any other folder)."""
    settings = settings or config.load_readonly()
    here = _norm(directory)
    if here == _norm(settings.clips_path()):
        return None
    for rule in getattr(settings, "storage_rules", []) or []:
        name, folder = (rule.tag_name or "").strip(), (rule.folder or "").strip()
        if name and folder and Path(folder).expanduser().is_absolute() and _norm(folder) == here:
            return name
    return None


def rule_dirs(settings=None) -> list[Path]:
    seen, out = set(), []
    for _name, folder in active_rules(settings):
        key = _norm(folder)
        if key not in seen:
            seen.add(key)
            out.append(folder)
    return out


def managed_dirs(settings=None) -> set[Path]:
    settings = settings or config.load_readonly()
    dirs = {_norm(settings.clips_path())}
    dirs.update(_norm(d) for d in rule_dirs(settings))
    dirs.update(_norm(d) for d in (getattr(settings, "storage_known_dirs", []) or []) if d)
    return dirs


def remember_dirs(settings) -> None:
    """Add every current rule folder to settings.storage_known_dirs (in place)."""
    known = list(getattr(settings, "storage_known_dirs", []) or [])
    have = {_norm(d) for d in known}
    for folder in rule_dirs(settings):
        if _norm(folder) not in have:
            known.append(str(folder))
            have.add(_norm(folder))
    settings.storage_known_dirs = known


# ---------------------------------------------------------------- moving

_lock = threading.RLock()          # _held / _deferred / the worker (never held during a copy)
_move_lock = threading.Lock()      # one move at a time per process
_held: dict[int, int] = {}          # video id -> hold count (open in the previewer)
_deferred: set[int] = set()


def hold(video_id: int) -> None:
    """Don't move this clip while it is open (the previewer has its files open
    and its paths in hand); a move asked for meanwhile happens on release()."""
    with _lock:
        _held[video_id] = _held.get(video_id, 0) + 1


def release(video_id: int) -> None:
    with _lock:
        n = _held.get(video_id, 0) - 1
        if n > 0:
            _held[video_id] = n
            return
        _held.pop(video_id, None)
        pending = video_id in _deferred
        _deferred.discard(video_id)
    if pending:
        relocate_soon(video_id)


def needs_move(video, settings=None) -> "Path | None":
    """The folder `video` should move to, or None when it stays."""
    settings = settings or config.load_readonly()
    if getattr(video, "local_deleted", False):
        return None
    path = Path(video.path)
    if not path.is_file() or path.stem.endswith(".orig"):
        return None
    here = _norm(path.parent)
    if here not in managed_dirs(settings):
        return None
    target = target_dir_for_tags(video.tags, settings, edited=bool(getattr(video, "has_edit", False)))
    if _norm(target) == here:
        return None
    return target


def _unique_dest(directory: Path, name: str) -> Path:
    from .library import path_in_library
    stem, suffix = Path(name).stem, Path(name).suffix
    candidate = directory / name
    n = 2
    while candidate.exists() or path_in_library(candidate):
        candidate = directory / f"{stem} ({n}){suffix}"
        n += 1
    return candidate


def relocate(video_id: int, settings=None):
    """Move one clip to where its filters say. Returns the updated Video, or
    None when it stays (already there, not managed, open, missing)."""
    from . import library, overlay_support
    with _move_lock:
        with _lock:
            if video_id in _held:
                _deferred.add(video_id)
                return None
        try:
            video = library.get_video(video_id)
        except library.LibraryError:
            return None
        settings = settings or config.load_readonly()
        target = needs_move(video, settings)
        if target is None:
            return None
        src = Path(video.path)
        target.mkdir(parents=True, exist_ok=True)
        dest = _unique_dest(target, src.name)
        moved_by_rename = False
        try:
            os.rename(src, dest)
            moved_by_rename = True
        except OSError:
            # another drive: copy under a name the library scan skips, then into place
            tmp = dest.with_name(f".{dest.stem}{TMP_MARK}{dest.suffix}")
            try:
                shutil.copy2(src, tmp)
                os.replace(tmp, dest)
            except OSError as e:
                try:
                    tmp.unlink()
                except OSError:
                    pass
                log.warning(f"storage filters: could not move {src} to {target}: {e}")
                return None
        try:
            overlay_support.move_sidecar(src, dest)
        except (OSError, overlay_support.OverlayError) as e:
            log.warning(f"storage filters: could not move the overlay sidecar of {src}: {e}")
        updated = library.set_video_path(video_id, dest)
        if not moved_by_rename:
            try:
                src.unlink()
            except OSError as e:
                log.warning(f"storage filters: copied {src} to {dest} but could not remove the original: {e}")
        log.info(f"storage filters: moved {src} -> {dest}")
        return updated


def pending_moves(settings=None) -> list:
    """Every clip that isn't where its filters say (for "Move existing clips now")."""
    from . import library
    settings = settings or config.load_readonly()
    return [v for v in library.list_videos() if needs_move(v, settings) is not None]


def relocate_all(progress=None, settings=None) -> int:
    """Move every clip that isn't where its filters say. progress(done, total)
    is called after each clip. Returns how many moved."""
    settings = settings or config.load_readonly()
    todo = pending_moves(settings)
    moved = 0
    for i, video in enumerate(todo, 1):
        try:
            if relocate(video.id, settings) is not None:
                moved += 1
        except Exception:  # noqa: BLE001 -- one clip must not stop the rest
            log.exception(f"storage filters: moving clip {video.id} failed")
        if progress is not None:
            progress(i, len(todo))
    return moved


# ---------------------------------------------------------------- background mover

_queue: "queue.Queue[int] | None" = None
_worker: "threading.Thread | None" = None
# Called (video_id, updated_video) on the mover's thread after a clip moved.
moved_listeners: list = []


def _run_worker() -> None:
    while True:
        video_id = _queue.get()
        try:
            updated = relocate(video_id)
            if updated is not None:
                for fn in list(moved_listeners):
                    try:
                        fn(video_id, updated)
                    except Exception:  # noqa: BLE001
                        log.exception("storage filters: listener failed")
        except Exception:  # noqa: BLE001
            log.exception(f"storage filters: moving clip {video_id} failed")
        finally:
            _queue.task_done()


def relocate_soon(video_id: int) -> None:
    """Queue a clip for the background mover (no-op without storage rules)."""
    global _queue, _worker
    try:
        if not active_rules() and not (config.load_readonly().storage_known_dirs or []):
            return
    except Exception:  # noqa: BLE001 -- a config problem must not break a filter change
        return
    with _lock:
        if _worker is None or not _worker.is_alive():
            _queue = queue.Queue()
            _worker = threading.Thread(target=_run_worker, name="afterglow-storage-mover", daemon=True)
            _worker.start()
    _queue.put(video_id)


def wait_idle(timeout: float = 30.0) -> bool:
    """For tests / shutdown: wait until queued moves are done."""
    import time
    end = time.monotonic() + timeout
    while _queue is not None and _queue.unfinished_tasks:
        if time.monotonic() > end:
            return False
        time.sleep(0.02)
    return True
