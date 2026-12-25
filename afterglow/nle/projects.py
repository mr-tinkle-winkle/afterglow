"""
Editor projects (the Advanced Editor's Projects tab, left of Media): a
timeline of its own -- not one clip's edit -- built from any clips/files,
kept only in the editor, exported as a clip.

Layout: CONFIG_DIR/editor_projects/<id>/
    meta.json        {"id", "name", "created", "updated", "exported_video_id"}
    project.json     the nle Project (autosaved like a clip's edit; the
                     "saved" copy beside it is what Discard Changes returns to)
    media/           the project's own copy of every file it uses

Own copies: a clip added to a project is snapshotted into media/ (a reflink
when the filesystem can, else a hard link, else a copy), so trimming,
re-editing, moving or deleting the clip in the Library never changes or
breaks the project. Library edits always write a new file and swap it in,
so a hard link keeps the old content. The clip's input overlay pieces are
snapshotted with it.

Export: the first one adds a new clip to the Library (named after the
project) and remembers it; later ones replace that clip, keeping an edit
backup like any edited clip (Undo Edits). If that clip was deleted, the
next export makes a new one.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import time
import uuid
from pathlib import Path

from ..config import CONFIG_DIR
from .model import Project, default_project

ROOT = CONFIG_DIR / "editor_projects"


def _dir(pid: str) -> Path:
    return ROOT / pid


def project_file(pid: str) -> Path:
    return _dir(pid) / "project.json"


def media_dir(pid: str) -> Path:
    return _dir(pid) / "media"


def _read_meta(pid: str) -> "dict | None":
    try:
        m = json.loads((_dir(pid) / "meta.json").read_text())
        return m if isinstance(m, dict) else None
    except (OSError, ValueError):
        return None


def _write_meta(pid: str, meta: dict) -> None:
    d = _dir(pid)
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / "meta.json.part"
    tmp.write_text(json.dumps(meta, indent=1))
    os.replace(tmp, d / "meta.json")


def meta(pid: str) -> dict:
    return _read_meta(pid) or {"id": pid, "name": pid}


def list_projects() -> list:
    """Every project's meta, most recently changed first (with "clips": how many segments)."""
    out = []
    if not ROOT.is_dir():
        return out
    for d in ROOT.iterdir():
        m = _read_meta(d.name) if d.is_dir() else None
        if m is None:
            continue
        try:
            m["updated"] = max(m.get("updated", 0), int(project_file(d.name).stat().st_mtime))
        except OSError:
            pass
        out.append(m)
    return sorted(out, key=lambda m: m.get("updated", 0), reverse=True)


def unique_name(base: str = "Untitled Project") -> str:
    names = {m.get("name", "").lower() for m in list_projects()}
    if base.lower() not in names:
        return base
    n = 2
    while f"{base} {n}".lower() in names:
        n += 1
    return f"{base} {n}"


def create(name: str = "") -> str:
    """A new, empty project (1920x1080 @ 60 until the first clip sets it). Returns its id."""
    pid = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
    now = int(time.time())
    _write_meta(pid, {"id": pid, "name": (name or "").strip() or unique_name(), "created": now, "updated": now,
                      "exported_video_id": None, "sized": False})
    media_dir(pid).mkdir(parents=True, exist_ok=True)
    project = default_project(1920, 1080, 60.0)
    from . import store
    store.save_project(project, project_file(pid))
    return pid


def load(pid: str) -> Project:
    from . import store
    p = store.load_project(project_file(pid))
    if p is None:
        p = default_project(1920, 1080, 60.0)
    p.library_video_id = None
    return p


def rename(pid: str, name: str) -> None:
    m = meta(pid)
    m["name"] = name.strip() or m.get("name") or pid
    m["updated"] = int(time.time())
    _write_meta(pid, m)


def delete(pid: str) -> None:
    shutil.rmtree(_dir(pid), ignore_errors=True)


def touch(pid: str) -> None:
    m = meta(pid)
    m["updated"] = int(time.time())
    _write_meta(pid, m)


def mark_sized(pid: str) -> bool:
    """The first clip added sets the project's size/fps: True the first time."""
    m = meta(pid)
    if m.get("sized"):
        return False
    m["sized"] = True
    _write_meta(pid, m)
    return True


# ---------------------------------------------------------------- own copies

def _link_or_copy(src: Path, dst: Path) -> str:
    from ..fileutil import clone_or_copy
    try:
        with open(src, "rb") as fs, open(dst, "wb") as fd:       # reflink (instant, independent)
            import fcntl
            fcntl.ioctl(fd.fileno(), 0x40049409, fs.fileno())
        shutil.copystat(src, dst)
        return "clone"
    except OSError:
        try:
            os.remove(dst)
        except OSError:
            pass
    try:
        os.link(src, dst)                                         # same filesystem: no extra space
        return "link"
    except OSError:
        pass
    clone_or_copy(src, dst)
    return "copy"


def snapshot(pid: str, path: str) -> str:
    """The project's own copy of `path` (made once per file version)."""
    src = Path(path)
    md = media_dir(pid)
    try:
        if md in src.resolve().parents:
            return str(src)
        st = src.stat()
    except OSError:
        return path
    md.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha1(f"{src.resolve()}|{st.st_size}|{st.st_mtime_ns}".encode()).hexdigest()[:10]
    dst = md / f"{key}_{src.name}"
    if not dst.exists():
        tmp = dst.with_name(dst.name + ".part")
        _link_or_copy(src, tmp)
        os.replace(tmp, dst)
    return str(dst)


def sources_to_snapshot(pid: str, project: Project) -> list:
    """Every file the project uses that isn't its own copy yet."""
    md = media_dir(pid)
    out = []
    seen = set()

    def want(p: str) -> None:
        if not p or p in seen:
            return
        seen.add(p)
        try:
            if md in Path(p).resolve().parents or not Path(p).is_file():
                return
        except OSError:
            return
        out.append(p)

    for seg in project.all_segments():
        for part in seg.parts:
            want(part.source)
            for ov in getattr(part, "overlays", []) or []:
                want(getattr(ov, "source", ""))
            st = getattr(part, "text", None)
            if st is not None and getattr(st, "image_path", ""):
                want(st.image_path)
    return out


def snapshot_all(pid: str, project: Project) -> dict:
    """old path -> own copy, for everything not copied yet."""
    return {p: snapshot(pid, p) for p in sources_to_snapshot(pid, project)}


# ---------------------------------------------------------------- export

def export_project(pid: str, project: Project, progress=None, cancel=None, **export_opts):
    """Render the project into its Library clip (made the first time).
    Returns the library.Video."""
    from .. import library, editor as editor_module
    from ..fileutil import clone_or_copy
    from . import store
    from .render import export
    from .save import _write_output_sidecar
    m = meta(pid)
    name = m.get("name") or "Project"
    vid = m.get("exported_video_id")
    video = None
    if vid is not None:
        try:
            video = library.get_video(int(vid))
            if not Path(video.path).exists():
                video = None
        except Exception:  # noqa: BLE001 -- deleted: make a new one
            video = None
    if video is None:
        from .. import config as config_module
        clips = config_module.load_readonly().clips_path()
        clips.mkdir(parents=True, exist_ok=True)
        out = library._unique_path(clips, library._sanitize_filename_stem(name), ".mp4")
        export(project, str(out), progress=progress, cancel=cancel, **export_opts)
        _write_output_sidecar(project, out)
        new = library.add_video(out, title=name)
        library.mark_as_edited(new.id)
        m["exported_video_id"] = new.id
        m["updated"] = int(time.time())
        _write_meta(pid, m)
        return library.get_video(new.id)
    # replace the clip it made before -- with an edit backup, like any edit
    live = Path(video.path)
    backup = Path(video.backup_path) if video.backup_path else None
    if not (video.has_edit and backup and backup.exists()):
        backup = editor_module.backup_path_for(live)
        backup.parent.mkdir(parents=True, exist_ok=True)
        if not backup.exists():
            clone_or_copy(live, backup)
    store.discard_for_video(video.id, str(live))          # its own Advanced Editor edit no longer applies
    export(project, str(live), progress=progress, cancel=cancel, **export_opts)
    _write_output_sidecar(project, live)
    result = library.record_advanced_edit(video.id, str(backup))
    m["updated"] = int(time.time())
    _write_meta(pid, m)
    return result
