"""
Friends: a folder shared between friends with Syncthing (or anything else
that syncs a folder). afterglow never syncs anything itself -- it only writes
YOUR folder inside the shared one and reads everyone else's.

    <shared folder>/
        <your id>/                      written by you (publish)
            profile.json                name, description, avatar file, when
            avatar.<ext>                your picture (a gif animates)
            library.json                your edited clips + your filters + a few stats
            clips/<id>-<name>.<ext>     each edited clip (the video itself, no overlay burned in)
            clips/<id>-<name>.<ext>.input/   its input overlay (pieces + manifest), when it has one
            projects/<id>.json          its Advanced Editor project (the edited parts)
            thumbs/<id>.jpg             its thumbnail
            filters/<file>              your filters' icons
        <a friend's id>/                theirs, read-only here
        backup/<your id>/               your backup (settings, library database, filter
                                        icons) -- Settings > Advanced > Restore from Friends Backup

Only EDITED clips are shared, with everything about the edit -- except the
Edit Backups original (the "unedited" rollback copy), which stays on your
machine. Clip files are hard-linked into your folder when the shared folder is
on the same drive as your clips (no extra space), copied otherwise.

No Qt here: publish() runs on a worker thread (gui/friends_page.py starts it).
"""
from __future__ import annotations

import json
import logging
import os
import random
import re
import shutil
import sqlite3
import string
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from . import config as config_module

log = logging.getLogger("afterglow")

FORMAT = 1
BACKUP_DIR_NAME = "backup"
PROFILE = "profile.json"
LIBRARY = "library.json"
_SKIP_DIRS = {BACKUP_DIR_NAME, ".stfolder", ".stversions", ".stignore"}
# A clip with this filter is never put in your Friends folder (Settings > Friends
# "Exclude New Clips by Default" gives it to every new clip).
EXCLUDE_TAG = "Exclude from Friends"


def ensure_exclude_filter() -> None:
    """The "Exclude from Friends" filter exists, so it's in every filters menu."""
    from . import library
    if EXCLUDE_TAG.lower() not in {t.lower() for t in library.all_known_tags()}:
        library.create_tag(EXCLUDE_TAG)


def is_excluded(video) -> bool:
    return any(t.lower() == EXCLUDE_TAG.lower() for t in getattr(video, "tags", ()) or ())
_publish_lock = threading.Lock()


# ---------------------------------------------------------------- identity

def _slug(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return s[:24] or "friend"


def ensure_identity(settings) -> bool:
    """Gives `settings.friends` an id (your folder's name) if it has none.
    Returns True when it changed something (the caller saves)."""
    f = settings.friends
    if f.my_id:
        return False
    tail = "".join(random.choice(string.ascii_lowercase + string.digits) for _ in range(5))
    f.my_id = f"{_slug(f.name)}-{tail}"
    return True


def shared_folder(settings=None) -> "Path | None":
    s = settings or config_module.load_readonly()
    folder = (s.friends.folder or "").strip()
    return Path(folder).expanduser() if folder else None


def my_dir(settings=None) -> "Path | None":
    s = settings or config_module.load_readonly()
    root = shared_folder(s)
    if root is None or not s.friends.my_id:
        return None
    return root / s.friends.my_id


# ---------------------------------------------------------------- file helpers

def _same(src: Path, dst: Path) -> bool:
    try:
        a, b = src.stat(), dst.stat()
    except OSError:
        return False
    return a.st_size == b.st_size and int(a.st_mtime) == int(b.st_mtime)


def _place(src: Path, dst: Path) -> None:
    """dst = src: a hard link when both are on one drive (no extra space;
    an export rewrites the clip as a new file, which the size/time check
    then sees), a copy otherwise. Atomic for readers (temp name + rename)."""
    if _same(src, dst):
        return
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = _tmp_for(dst)
    try:
        tmp.unlink()
    except OSError:
        pass
    try:
        os.link(src, tmp)
    except OSError:
        shutil.copy2(src, tmp)
    os.replace(tmp, dst)


def _place_tree(src: Path, dst: Path) -> None:
    """dst/ mirrors src/ (files only, one level deep is all a sidecar has, but walk anyway)."""
    want = set()
    for p in src.rglob("*"):
        if p.is_file():
            rel = p.relative_to(src)
            want.add(rel)
            _place(p, dst / rel)
    if dst.exists():
        for p in sorted(dst.rglob("*"), reverse=True):
            rel = p.relative_to(dst)
            if p.is_file() and rel not in want:
                p.unlink(missing_ok=True)
            elif p.is_dir() and not any(p.iterdir()):
                p.rmdir()


def _tmp_for(dst: Path) -> Path:
    """A temp name next to `dst` that Syncthing never picks up: it ignores
    its own temp-file pattern (.syncthing.*.tmp) everywhere. A plain hidden
    temp file got indexed, vanished a moment later (renamed over the real
    file), and the other side's pull failed with "no such file"."""
    return dst.with_name(f".syncthing.{dst.name}.{os.getpid()}.tmp")


def _write_json(path: Path, data: dict) -> bool:
    """Writes `data` (plus a fresh "updated" time) only when something other
    than that time differs from what's there -- rewriting identical files
    on every publish kept a friend's Syncthing pulling versions that were
    replaced before it finished (a retry loop). Returns whether it wrote."""
    old = _read_json(path)
    if isinstance(old, dict):
        a = {k: v for k, v in old.items() if k != "updated"}
        b = json.loads(json.dumps({k: v for k, v in data.items() if k != "updated"}, default=str))
        if a == b:
            return False
    data = {**data, "updated": datetime.now(timezone.utc).isoformat()}
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = _tmp_for(path)
    tmp.write_text(json.dumps(data, indent=2, default=str))
    os.replace(tmp, path)
    return True


def _read_json(path: Path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def _icon_name(tag: str, src: Path) -> str:
    import hashlib
    return f"{_slug(tag)}-{hashlib.sha1(tag.encode()).hexdigest()[:8]}{src.suffix.lower()}"


def _safe_name(text: str) -> str:
    return re.sub(r"[^\w.\- ]+", "_", text).strip() or "clip"


def _prune(directory: Path, keep: set) -> None:
    if not directory.exists():
        return
    for p in directory.iterdir():
        if p.name in keep or p.name.startswith("."):
            continue
        if p.is_dir():
            shutil.rmtree(p, ignore_errors=True)
        else:
            p.unlink(missing_ok=True)


# ---------------------------------------------------------------- publishing

def publish(settings=None) -> "dict | None":
    """Writes your folder (profile, edited clips, filters, stats) and, when on,
    your backup. Returns a small summary, or None when Friends is off. Safe to
    call often: unchanged files are left alone. One run at a time."""
    from . import library, overlay_support, thumbnails
    s = settings or config_module.load()
    root = shared_folder(s)
    if root is None or not s.friends.my_id:
        return None
    if not root.is_dir():
        raise FileNotFoundError(f"The Friends folder doesn't exist: {root}")
    with _publish_lock:
        me = root / s.friends.my_id
        me.mkdir(parents=True, exist_ok=True)

        # ---- profile + picture
        avatar_rel = ""
        src_avatar = Path(s.friends.avatar).expanduser() if s.friends.avatar else None
        for old in me.glob("avatar.*"):
            if src_avatar is None or old.suffix.lower() != src_avatar.suffix.lower():
                old.unlink(missing_ok=True)
        if src_avatar is not None and src_avatar.is_file():
            dst = me / ("avatar" + src_avatar.suffix.lower())
            if src_avatar.resolve() != dst.resolve():
                if not _same(src_avatar, dst):
                    shutil.copy2(src_avatar, dst)
            avatar_rel = dst.name

        # ---- clips
        videos = library.list_videos()
        ensure_exclude_filter()
        shared = [v for v in videos if v.has_edit and v.has_local_file and Path(v.path).exists()
                  and not is_excluded(v)] if s.friends.share_clips else []
        keep_clips, keep_thumbs, keep_projects = set(), set(), set()
        entries = []
        from .nle import store as nle_store
        for v in shared:
            src = Path(v.path)
            name = f"{v.id}-{_safe_name(src.name)}"
            dst = me / "clips" / name
            try:
                _place(src, dst)
            except OSError as e:
                log.warning(f"friends: couldn't share {src}: {e}")
                continue
            keep_clips.add(name)
            overlay_rel = ""
            sc = overlay_support.sidecar_dir(src)
            if sc.is_dir():
                dsc = overlay_support.sidecar_dir(dst)
                _place_tree(sc, dsc)
                keep_clips.add(dsc.name)
                overlay_rel = f"clips/{dsc.name}"
            project_rel = ""
            proj = nle_store.project_path_for_video(v.id)
            if proj.exists():
                _place(proj, me / "projects" / f"{v.id}.json")
                keep_projects.add(f"{v.id}.json")
                project_rel = f"projects/{v.id}.json"
            thumb_rel = ""
            try:
                t = thumbnails.get_thumbnail(v.id, src)
            except Exception:  # noqa: BLE001
                t = None
            if t is not None and Path(t).exists():
                _place(Path(t), me / "thumbs" / f"{v.id}.jpg")
                keep_thumbs.add(f"{v.id}.jpg")
                thumb_rel = f"thumbs/{v.id}.jpg"
            entries.append({
                "id": v.id, "title": v.title, "description": v.description,
                "file": f"clips/{name}", "overlay": overlay_rel, "project": project_rel, "thumb": thumb_rel,
                "duration": v.duration_sec, "created_at": v.created_at, "tags": list(v.tags),
                "favorite": bool(v.favorite), "size": src.stat().st_size,
                "youtube": v.youtube_url if v.is_uploaded else "",
            })
        _prune(me / "clips", keep_clips)
        _prune(me / "thumbs", keep_thumbs)
        _prune(me / "projects", keep_projects)

        # ---- filters (every filter: their look and category)
        icons = library.tag_icons()
        outlines = library.tag_outline_colors()
        styles = library.tag_icon_styles()
        tints = library.tag_icon_tints()
        glows = library.tag_icon_glows()
        grouped, _loose = library.tags_grouped_by_category()
        category_of = {t: c for c, ts in grouped.items() for t in ts}
        filters, keep_icons = {}, set()
        for tag in library.all_known_tags():
            if tag.lower() == EXCLUDE_TAG.lower():
                continue                 # yours, not something to hand to friends
            icon_rel = ""
            ip = icons.get(tag)
            if ip and Path(ip).is_file():
                fname = _icon_name(tag, Path(ip))
                _place(Path(ip), me / "filters" / fname)
                keep_icons.add(fname)
                icon_rel = f"filters/{fname}"
            shape, bg = styles.get(tag, ("", ""))
            filters[tag] = {"icon": icon_rel, "outline_color": outlines.get(tag, ""), "shape": shape,
                            "background": bg, "color": tints.get(tag, ""),
                            "glow": glows.get(tag, ""), "category": category_of.get(tag, "")}
        _prune(me / "filters", keep_icons)

        # ---- stats (what a friend's Stats page shows about you)
        st = library.compute_stats()
        stats = {"clips": st.total, "edited": st.edited, "unedited": st.unedited,
                 "length_sec": round(st.total_length_sec, 1), "favorites": len(st.favorite_ids),
                 "uploaded": len(st.uploaded_ids), "shared": len(entries)}

        _write_json(me / LIBRARY, {"format": FORMAT, "clips": entries, "filters": filters,
                                   "stats": stats})
        _write_json(me / PROFILE, {"format": FORMAT, "app": "afterglow", "id": s.friends.my_id,
                                   "name": s.friends.name or s.friends.my_id,
                                   "description": s.friends.description, "avatar": avatar_rel})
        if s.friends.backup:
            write_backup(s)
        return {"clips": len(entries), "filters": len(filters), "folder": str(me)}


# ---------------------------------------------------------------- reading friends

@dataclass
class FriendClip:
    id: int
    title: str
    description: str
    path: Path
    overlay_dir: "Path | None"
    project: "Path | None"
    thumb: "Path | None"
    duration: "float | None"
    created_at: str
    tags: list
    favorite: bool
    size: int
    youtube: str = ""
    # a Medal clip (afterglow/medal.py): `path` is its Medal page, `url` the video
    source: str = ""                 # "" = a friend folder; "medal"
    url: str = ""                    # the video (signed, runs out at `expires` ms)
    page: str = ""                   # its page on medal.tv
    login: bool = False              # Medal plays it only for signed-in viewers
    expires: int = 0
    medal_id: str = ""


@dataclass
class Friend:
    id: str
    dir: Path
    name: str
    description: str
    avatar: "Path | None"
    updated: str
    clips: list = field(default_factory=list)
    filters: dict = field(default_factory=dict)
    stats: dict = field(default_factory=dict)
    is_me: bool = False          # your own profile (your folder), as friends see it
    # a Medal profile (afterglow/medal.py)
    source: str = ""             # "" = a friend folder; "medal"
    medal_name: str = ""
    medal_total: int = 0         # all their clips on Medal (only the newest are fetched)
    medal_error: str = ""        # the last refresh failed: why
    medal_url: str = ""


def _load_friend(d: Path) -> "Friend | None":
    prof = _read_json(d / PROFILE)
    if not isinstance(prof, dict) or prof.get("app") != "afterglow":
        return None
    lib = _read_json(d / LIBRARY) or {}
    av = prof.get("avatar") or ""
    avatar = d / av if av and (d / av).is_file() else None
    clips = []
    for c in lib.get("clips") or []:
        try:
            p = d / c["file"]
            clips.append(FriendClip(
                id=int(c.get("id", 0)), title=str(c.get("title", p.stem)), description=str(c.get("description", "")),
                path=p, overlay_dir=(d / c["overlay"]) if c.get("overlay") else None,
                project=(d / c["project"]) if c.get("project") else None,
                thumb=(d / c["thumb"]) if c.get("thumb") else None,
                duration=c.get("duration"), created_at=str(c.get("created_at", "")),
                tags=list(c.get("tags") or []), favorite=bool(c.get("favorite")), size=int(c.get("size") or 0),
                youtube=str(c.get("youtube") or "")))
        except (KeyError, TypeError, ValueError):
            continue
    filters = {}
    for name, info in (lib.get("filters") or {}).items():
        if not isinstance(info, dict):
            continue
        icon = info.get("icon") or ""
        filters[name] = {**info, "icon_path": str(d / icon) if icon and (d / icon).is_file() else ""}
    return Friend(id=d.name, dir=d, name=str(prof.get("name") or d.name),
                  description=str(prof.get("description") or ""), avatar=avatar,
                  updated=str(prof.get("updated") or ""), clips=clips, filters=filters,
                  stats=dict(lib.get("stats") or {}))


def list_friends(settings=None) -> list:
    """Every friend in the shared folder (not you), by name."""
    s = settings or config_module.load_readonly()
    root = shared_folder(s)
    if root is None or not root.is_dir():
        return []
    out = []
    try:
        entries = list(root.iterdir())
    except OSError:
        return []
    for d in entries:
        if not d.is_dir() or d.name in _SKIP_DIRS or d.name.startswith(".") or d.name == s.friends.my_id:
            continue
        f = _load_friend(d)
        if f is not None:
            out.append(f)
    return sorted(out, key=lambda f: f.name.lower())


def me(settings=None) -> "Friend | None":
    """Your own profile, read back from your folder exactly as friends get it."""
    d = my_dir(settings)
    if d is None or not (d / PROFILE).is_file():
        return None
    f = _load_friend(d)
    if f is not None:
        f.is_me = True
    return f


def has_friends(settings=None) -> bool:
    """Cheap check (no library.json parsing): does any friend's folder exist?"""
    s = settings or config_module.load_readonly()
    root = shared_folder(s)
    if root is None or not root.is_dir():
        return False
    try:
        for d in root.iterdir():
            if (d.is_dir() and d.name not in _SKIP_DIRS and not d.name.startswith(".")
                    and d.name != s.friends.my_id and (d / PROFILE).is_file()):
                return True
    except OSError:
        pass
    return False


# ---------------------------------------------------------------- Download Filter

FILTER_ICONS_DIR = config_module.DATA_DIR / "filter_icons"


def download_filter(friend: Friend, name: str) -> str:
    """A friend's filter into your library: same name, icon (copied to
    ~/.local/share/afterglow/filter_icons), outline colour, crop shape and
    category. A filter you already have by that name keeps everything of
    yours and only gets what it doesn't have yet (an icon, a colour)."""
    from . import library
    info = friend.filters.get(name)
    if info is None:
        raise KeyError(name)
    library.create_tag(name)
    tag_id = next((i for i, n in library.all_tags_with_ids() if n.lower() == name.lower()), None)
    if tag_id is None:
        return name
    mine = library.tag_icons()
    if info.get("icon_path") and not mine.get(name):
        FILTER_ICONS_DIR.mkdir(parents=True, exist_ok=True)
        src = Path(info["icon_path"])
        dst = FILTER_ICONS_DIR / f"{_slug(friend.id)}-{src.name}"
        shutil.copy2(src, dst)
        library.set_tag_icon(tag_id, str(dst))
    if info.get("outline_color") and name not in library.tag_outline_colors():
        library.set_tag_outline_color(tag_id, info["outline_color"])
    if (info.get("shape") or info.get("background")) and name not in library.tag_icon_styles():
        if info.get("shape"):
            library.set_tag_icon_shape(tag_id, info["shape"])
        if info.get("background"):
            library.set_tag_icon_background(tag_id, info["background"])
    if info.get("color") and name not in library.tag_icon_tints():
        library.set_tag_icon_tint(tag_id, info["color"])
    if info.get("glow") and name not in library.tag_icon_glows():
        from .gui.filter_icons import parse_glow
        library.set_tag_icon_glow(tag_id, parse_glow(info["glow"]))
    cat = (info.get("category") or "").strip()
    if cat and library.tag_category_ids().get(tag_id) is None:
        library.set_tag_category(tag_id, library.create_category(cat))
    return name


# ---------------------------------------------------------------- backup / restore

def backup_root(settings=None) -> "Path | None":
    root = shared_folder(settings)
    return root / BACKUP_DIR_NAME if root is not None else None


def write_backup(settings) -> "Path | None":
    """<shared>/backup/<your id>/: settings, the library database (a consistent
    copy: sqlite's backup API, not a file copy of a live database), the
    library manifest and every filter icon. Clips aren't here: your edited
    ones are in your friend folder already."""
    from . import db, library
    root = backup_root(settings)
    if root is None or not settings.friends.my_id:
        return None
    dst = root / settings.friends.my_id
    dst.mkdir(parents=True, exist_ok=True)
    if config_module.CONFIG_FILE.exists():
        _place_copy(config_module.CONFIG_FILE, dst / "config.toml")
    # The database copy: only when the library changed since the last one, and
    # at most every BACKUP_DB_EVERY seconds (each copy is a new file for
    # Syncthing to send to every friend).
    prev = _read_json(dst / "backup.json") or {}
    stamp = _db_stamp(db.DB_PATH)
    db_file = dst / "library.db"
    due = (not db_file.is_file() or prev.get("db_stamp") != stamp) and \
        (not db_file.is_file() or time.time() - db_file.stat().st_mtime >= BACKUP_DB_EVERY)
    if due:
        tmp = _tmp_for(db_file)
        try:
            src = sqlite3.connect(str(db.DB_PATH))
            out = sqlite3.connect(str(tmp))
            with out:
                src.backup(out)
            src.close()
            out.close()
            os.replace(tmp, db_file)
        finally:
            tmp.unlink(missing_ok=True)
    else:
        stamp = prev.get("db_stamp", stamp)
    if library.MANIFEST_PATH.exists():
        _place_copy(library.MANIFEST_PATH, dst / "library_manifest.json")
    icons, keep = {}, set()
    for tag, ip in library.tag_icons().items():
        p = Path(ip)
        if p.is_file():
            fname = _icon_name(tag, p)
            _place_copy(p, dst / "filter_icons" / fname)
            icons[tag] = fname
            keep.add(fname)
    _prune(dst / "filter_icons", keep)
    _write_json(dst / "backup.json", {"format": FORMAT, "id": settings.friends.my_id,
                                      "name": settings.friends.name or settings.friends.my_id,
                                      "icons": icons, "db_stamp": stamp})
    return dst


BACKUP_DB_EVERY = 15 * 60


def _db_stamp(path: Path) -> str:
    """Changes whenever the database does (its WAL file counts: writes land there first)."""
    parts = []
    for p in (path, path.with_name(path.name + "-wal")):
        try:
            st = p.stat()
            parts.append(f"{st.st_size}:{st.st_mtime_ns}")
        except OSError:
            parts.append("-")
    return "/".join(parts)


def _place_copy(src: Path, dst: Path) -> None:
    # never a hard link: the backup must not change when the original does
    if _same(src, dst):
        return
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = _tmp_for(dst)
    shutil.copy2(src, tmp)
    os.replace(tmp, dst)


@dataclass
class Backup:
    id: str
    name: str
    updated: str
    dir: Path


def list_backups(folder: "str | Path") -> list:
    """The backups in a shared folder (any machine's), newest first."""
    root = Path(folder).expanduser() / BACKUP_DIR_NAME
    out = []
    if not root.is_dir():
        return out
    for d in root.iterdir():
        info = _read_json(d / "backup.json")
        if isinstance(info, dict) and (d / "library.db").is_file():
            out.append(Backup(id=d.name, name=str(info.get("name") or d.name),
                              updated=str(info.get("updated") or ""), dir=d))
    return sorted(out, key=lambda b: b.updated, reverse=True)


def restore_backup(backup: Backup, folder: "str | Path") -> dict:
    """Puts a backup back: settings (with Friends pointed at `folder` and the
    backup's identity), the library database (the current one is kept as
    library.db.before-restore), filter icons, and the edited clips from that
    identity's friend folder into the clips folder -- where the database's
    clips are moved to when their old paths don't exist here. Restart after."""
    from . import db
    d = backup.dir
    restored = {"settings": False, "library": False, "icons": 0, "clips": 0}
    # settings
    if (d / "config.toml").is_file():
        config_module.CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        if config_module.CONFIG_FILE.exists():
            shutil.copy2(config_module.CONFIG_FILE, config_module.CONFIG_FILE.with_suffix(".toml.before-restore"))
        shutil.copy2(d / "config.toml", config_module.CONFIG_FILE)
        config_module.invalidate_cache()
        restored["settings"] = True
    s = config_module.load()
    s.friends.folder = str(folder)
    s.friends.my_id = backup.id
    config_module.save(s)
    # library database
    if db.DB_PATH.exists():
        shutil.copy2(db.DB_PATH, db.DB_PATH.with_name(db.DB_PATH.name + ".before-restore"))
    db.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(d / "library.db", db.DB_PATH)
    db.init_db()            # migrations, for a backup made by an older build
    restored["library"] = True
    # filter icons
    info = _read_json(d / "backup.json") or {}
    icons = info.get("icons") or {}
    if icons:
        FILTER_ICONS_DIR.mkdir(parents=True, exist_ok=True)
        with db.get_conn() as conn:
            for tag, fname in icons.items():
                src = d / "filter_icons" / fname
                if src.is_file():
                    dst = FILTER_ICONS_DIR / fname
                    shutil.copy2(src, dst)
                    conn.execute("UPDATE tags SET icon_path = ? WHERE name = ?", (str(dst), tag))
                    restored["icons"] += 1
    # edited clips from the friend folder, and the database repointed at them
    clips_dir = s.clips_path()
    clips_dir.mkdir(parents=True, exist_ok=True)
    mine = _load_friend(Path(folder).expanduser() / backup.id)
    by_id = {c.id: c for c in (mine.clips if mine else [])}
    with db.get_conn() as conn:
        for row in conn.execute("SELECT id, path, filename FROM videos").fetchall():
            if Path(row["path"]).exists():
                continue
            here = clips_dir / row["filename"]
            c = by_id.get(row["id"])
            if not here.exists() and c is not None and c.path.is_file():
                shutil.copy2(c.path, here)
                if c.overlay_dir is not None and c.overlay_dir.is_dir():
                    from . import overlay_support
                    shutil.copytree(c.overlay_dir, overlay_support.sidecar_dir(here), dirs_exist_ok=True)
                restored["clips"] += 1
            if here.exists():
                conn.execute("UPDATE videos SET path = ?, local_deleted = 0 WHERE id = ?", (str(here), row["id"]))
    return restored
