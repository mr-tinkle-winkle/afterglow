"""
The local video library: adding clips, tagging, filtering, renaming, and
wiring the editor's trim/undo into the DB.

This module owns the DB<->filesystem relationship. editor.py knows nothing
about the database; library.py is the glue.
"""
from __future__ import annotations

import os
import time
import re
import shutil
import sqlite3
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from . import db
from . import config
from . import editor as editor_module
from . import overlay_support
from .editor import (
    TrimRequest, commit_trim, undo_trim, clear_backup, probe_duration,
    EditorError,
)

# Video file extensions recognized by scan_and_ingest_new_videos(). Matches
# what OBS itself can produce for the replay buffer (mp4/mkv are the two
# realistic cases; the others are included for anyone who's changed their
# OBS output format or drags in clips from elsewhere).
KNOWN_VIDEO_EXTENSIONS = {".mp4", ".mkv", ".mov", ".webm", ".avi"}

_UNSAFE_FILENAME_CHARS = re.compile(r'[\/\\:\*\?"<>\|\x00-\x1f]')


def _sanitize_filename_stem(title: str) -> str:
    cleaned = _UNSAFE_FILENAME_CHARS.sub("_", title).strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned or "clip"


def _unique_path(directory: Path, stem: str, suffix: str) -> Path:
    candidate = directory / f"{stem}{suffix}"
    n = 2
    while candidate.exists():
        candidate = directory / f"{stem} ({n}){suffix}"
        n += 1
    return candidate


class LibraryError(RuntimeError):
    pass


@dataclass
class Video:
    id: int
    filename: str
    path: str
    title: str
    description: str
    duration_sec: float | None
    created_at: str
    clip_config_id: int | None
    has_edit: bool
    backup_path: str | None
    youtube_video_id: str | None
    youtube_privacy: str | None
    tags: list[str]
    favorite: bool = False
    # YouTube upload (see afterglow/youtube/ and db.py's column comments)
    upload_state: str | None = None
    upload_error: str | None = None
    youtube_pending_id: str | None = None
    uploaded_at: str | None = None
    youtube_title: str | None = None
    youtube_description: str | None = None
    youtube_playlist: str | None = None
    thumb_cache_path: str | None = None
    file_size_bytes: int | None = None
    local_deleted: bool = False
    custom_thumb: str | None = None      # "Mark as Thumbnail Frame" / a chosen image (thumbnails.py)

    @property
    def path_obj(self) -> Path:
        return Path(self.path)

    @property
    def is_uploaded(self) -> bool:
        """On YouTube and finished (shown in the Uploaded tab)."""
        return bool(self.youtube_video_id) and (self.upload_state in (None, "done"))

    @property
    def has_local_file(self) -> bool:
        """The clip's file is still in the library (shown in the Local tab)."""
        return not self.local_deleted

    @property
    def youtube_url(self) -> str | None:
        return f"https://youtu.be/{self.youtube_video_id}" if self.youtube_video_id else None


# Called with (video_id, kind) after a user-visible metadata change -- kind is "title" or "tags".
# The GUI registers one (gui/youtube_sync.py) to offer pushing the change to an uploaded clip's
# YouTube copy; nothing registers in the daemon / CLI, so their changes never prompt.
metadata_listeners: "list" = []


def _notify_metadata(video_id: int, kind: str) -> None:
    for fn in list(metadata_listeners):
        try:
            fn(video_id, kind)
        except Exception:  # noqa: BLE001 -- a listener must never break a library write
            import logging
            logging.getLogger("afterglow").exception("metadata listener failed")


_UPLOAD_FIELDS = ("upload_state", "upload_error", "youtube_pending_id", "uploaded_at", "youtube_title",
                  "youtube_description", "youtube_playlist", "thumb_cache_path", "file_size_bytes",
                  "custom_thumb")


def _row_to_video(row: sqlite3.Row, tags: list[str]) -> Video:
    keys = row.keys()
    extra = {k: row[k] for k in _UPLOAD_FIELDS if k in keys}
    if "local_deleted" in keys:
        extra["local_deleted"] = bool(row["local_deleted"])
    return Video(
        id=row["id"], filename=row["filename"], path=row["path"],
        title=row["title"], description=row["description"],
        duration_sec=row["duration_sec"], created_at=row["created_at"],
        clip_config_id=row["clip_config_id"], has_edit=bool(row["has_edit"]),
        backup_path=row["backup_path"], youtube_video_id=row["youtube_video_id"],
        youtube_privacy=row["youtube_privacy"], tags=tags,
        favorite=bool(row["favorite"]), **extra,
    )


def _tags_for_video(conn: sqlite3.Connection, video_id: int) -> list[str]:
    rows = conn.execute(
        """SELECT t.name FROM tags t
           JOIN video_tags vt ON vt.tag_id = t.id
           WHERE vt.video_id = ? ORDER BY t.name""",
        (video_id,),
    ).fetchall()
    return [r["name"] for r in rows]


# ---------------------------------------------------------------- add/import

def add_video(path: Path, title: str, description: str = "",
              clip_config_id: int | None = None, created_at: str | None = None,
              duration: float | None = None) -> Video:
    if not path.exists():
        raise LibraryError(f"File does not exist: {path}")
    if duration is None:                      # (the capture pipeline already knows it)
        try:
            duration = probe_duration(path)
        except EditorError:
            duration = None

    # created_at defaults to "now" -- correct for the capture pipeline's
    # own call (a video that was JUST finished by OBS), but WRONG for
    # scan_and_ingest_new_videos() re-discovering a file well after it
    # was actually made (moved out and back in, dropped in manually,
    # or re-created after a prune/ingest cycle) -- that caller passes
    # the file's own mtime instead. Reported directly: "it says all of
    # my videos were created today," after files had been moved out of
    # the clips folder and back in, which re-ingested them as brand
    # new rows with no way to know their real original date other than
    # what the filesystem itself still remembers.
    now = created_at or datetime.now(timezone.utc).isoformat()
    with db.get_conn() as conn:
        _free_path_of_uploaded_record(conn, path)
        cur = conn.execute(
            """INSERT INTO videos (filename, path, title, description, duration_sec,
                                    created_at, clip_config_id, has_edit)
               VALUES (?, ?, ?, ?, ?, ?, ?, 0)""",
            (path.name, str(path), title, description, duration, now, clip_config_id),
        )
        video_id = cur.lastrowid
        tags = []
        try:
            fs = config.load_readonly().friends
            if fs.exclude_by_default:
                # Settings > Friends "Exclude New Clips by Default": the clip starts
                # with the "Exclude from Friends" filter (not a user edit)
                from .friends import EXCLUDE_TAG
                conn.execute("INSERT OR IGNORE INTO tags (name) VALUES (?)", (EXCLUDE_TAG,))
                tid = conn.execute("SELECT id FROM tags WHERE name = ?", (EXCLUDE_TAG,)).fetchone()["id"]
                conn.execute("INSERT OR IGNORE INTO video_tags (video_id, tag_id) VALUES (?, ?)", (video_id, tid))
                tags = [EXCLUDE_TAG]
        except Exception:  # noqa: BLE001 -- never cost a clip over a filter
            pass
        row = conn.execute("SELECT * FROM videos WHERE id = ?", (video_id,)).fetchone()
        return _row_to_video(row, tags)


def _free_path_of_uploaded_record(conn: sqlite3.Connection, path: Path) -> None:
    """An uploaded clip whose local file went to the trash keeps its row (the Uploaded tab) and its
    old path.  A NEW file later created at that same path (same title, or restored and re-captured)
    must not collide with it (videos.path is UNIQUE), so the old row's path is renamed to a
    tombstone that can never exist on disk."""
    row = conn.execute("SELECT id FROM videos WHERE path = ? AND local_deleted = 1", (str(path),)).fetchone()
    if row is not None:
        conn.execute("UPDATE videos SET path = ? WHERE id = ?", (f"{path}#uploaded-{row['id']}", row["id"]))


# ---------------------------------------------------------------- read/list

def get_video(video_id: int) -> Video:
    with db.get_conn() as conn:
        row = conn.execute("SELECT * FROM videos WHERE id = ?", (video_id,)).fetchone()
        if row is None:
            raise LibraryError(f"No video with id {video_id}")
        return _row_to_video(row, _tags_for_video(conn, video_id))


# Sort modes for list_videos()'s sort_by parameter. "Last modified" isn't
# a DB column -- edits (and undo) overwrite the video file in place
# (editor.py's commit_trim/undo_trim both replace the file at its
# existing path), so the filesystem's own mtime already reflects "last
# actually changed" with no schema/migration needed; it's just read at
# sort time instead of being a SQL ORDER BY column like the others.
SORT_CREATED_NEWEST = "created_newest"
SORT_CREATED_OLDEST = "created_oldest"
SORT_MODIFIED_NEWEST = "modified_newest"
SORT_MODIFIED_OLDEST = "modified_oldest"
SORT_NAME_A_TO_Z = "name_a_to_z"
SORT_NAME_Z_TO_A = "name_z_to_a"
SORT_LENGTH_SHORT_TO_LONG = "length_short_to_long"
SORT_LENGTH_LONG_TO_SHORT = "length_long_to_short"
DEFAULT_SORT = SORT_CREATED_NEWEST


def _video_mtime(video: "Video") -> float:
    try:
        return Path(video.path).stat().st_mtime
    except OSError:
        return 0.0  # file momentarily missing/racing a move -- sorts as oldest rather than erroring


def _sort_videos(videos: list["Video"], sort_by: str) -> list["Video"]:
    if sort_by == SORT_CREATED_NEWEST:
        return sorted(videos, key=lambda v: v.created_at, reverse=True)
    if sort_by == SORT_CREATED_OLDEST:
        return sorted(videos, key=lambda v: v.created_at)
    if sort_by == SORT_MODIFIED_NEWEST:
        return sorted(videos, key=_video_mtime, reverse=True)
    if sort_by == SORT_MODIFIED_OLDEST:
        return sorted(videos, key=_video_mtime)
    if sort_by == SORT_NAME_A_TO_Z:
        return sorted(videos, key=lambda v: v.title.casefold())
    if sort_by == SORT_NAME_Z_TO_A:
        return sorted(videos, key=lambda v: v.title.casefold(), reverse=True)
    if sort_by == SORT_LENGTH_SHORT_TO_LONG:
        return sorted(videos, key=lambda v: v.duration_sec if v.duration_sec is not None else 0.0)
    if sort_by == SORT_LENGTH_LONG_TO_SHORT:
        return sorted(videos, key=lambda v: v.duration_sec if v.duration_sec is not None else 0.0, reverse=True)
    return videos


def list_videos(tag_filter: list[str] | None = None, uploaded_only: bool = False,
                 local_only: bool = False, search: str | None = None,
                 sort_by: str = DEFAULT_SORT, tag_exclude: list[str] | None = None,
                 favorite_only: bool = False) -> list[Video]:
    """
    tag_filter: list of tag names, ANDed together (a video must have ALL of
    them) -- this matches "multiple filters can be applied at once" as an
    intersection, which is the more useful reading for finding a specific clip.
    tag_exclude: list of tag names, any of which BLOCK a video from
    appearing at all (an OR-of-NOT -- a single blocked tag is enough to
    hide it), applied independently of tag_filter.
    favorite_only: only videos starred as a favorite.
    search: case-insensitive substring match against title OR description.
    """
    with db.get_conn() as conn:
        query = "SELECT DISTINCT v.* FROM videos v"
        params: list = []
        conditions = []

        if tag_filter:
            # Require the video to have ALL requested tags via a count check.
            placeholders = ",".join("?" for _ in tag_filter)
            query += f"""
                JOIN video_tags vt ON vt.video_id = v.id
                JOIN tags t ON t.id = vt.tag_id AND t.name IN ({placeholders})
            """
            params.extend(tag_filter)

        if tag_exclude:
            exclude_placeholders = ",".join("?" for _ in tag_exclude)
            conditions.append(f"""
                v.id NOT IN (
                    SELECT vt2.video_id FROM video_tags vt2
                    JOIN tags t2 ON t2.id = vt2.tag_id AND t2.name IN ({exclude_placeholders})
                )
            """)
            params.extend(tag_exclude)

        if favorite_only:
            conditions.append("v.favorite = 1")
        # Uploaded = finished on YouTube.  Local = the file is still here -- an uploaded clip whose
        # file was kept shows in BOTH (with "Delete the local file after uploading" off).
        if uploaded_only:
            conditions.append("v.youtube_video_id IS NOT NULL AND COALESCE(v.upload_state, 'done') = 'done'")
        if local_only:
            conditions.append("COALESCE(v.local_deleted, 0) = 0")
        if search:
            conditions.append("(v.title LIKE ? COLLATE NOCASE OR v.description LIKE ? COLLATE NOCASE)")
            like_term = f"%{search}%"
            params.extend([like_term, like_term])

        if conditions:
            query += " WHERE " + " AND ".join(conditions)

        if tag_filter:
            query += " GROUP BY v.id HAVING COUNT(DISTINCT t.id) = ?"
            params.append(len(tag_filter))

        # created_at ordering here is just a stable default fetch order;
        # the real sort (including the non-SQL modified-date case) is
        # applied in Python below via _sort_videos.
        query += " ORDER BY v.created_at DESC"

        rows = conn.execute(query, params).fetchall()
        videos = [_row_to_video(r, _tags_for_video(conn, r["id"])) for r in rows]
        return _sort_videos(videos, sort_by)


MANIFEST_PATH = config.CONFIG_DIR / "library_manifest.json"


def write_library_manifest() -> None:
    """A plain, human-readable JSON snapshot of every video's metadata
    (title, tags, favorite, edited status, date) written to
    MANIFEST_PATH -- a durable backup living OUTSIDE the SQLite DB, per
    the direct request after a real data-loss incident (every tag
    association on every video was silently wiped when
    prune_missing_videos() saw a false mass "missing" after the whole
    clips folder was moved out and back in -- see that function's own
    safety-net comment for the full story and the fix that stops it
    from happening again going forward).

    This is NOT itself a live source of truth the app reads back from
    automatically -- it's a recovery reference a person could open and
    manually cross-check or restore from by hand if the database itself
    is ever lost or corrupted, which is a much simpler and more robust
    thing to build correctly than either baking metadata into the video
    files themselves (renaming would fight the app's own filename-
    matching logic throughout scan/prune/backup handling, and most
    video containers have no simple universal place to embed arbitrary
    per-tag metadata without a much larger, riskier rework of the
    editing/export pipeline) or trying to auto-restore from it, which
    would need its own conflict-resolution rules for what to do when
    the manifest and the DB disagree.

    Called after every mutation that changes what this describes
    (tag add/remove, rename, favorite, delete, and both scan/prune
    passes) -- cheap enough that writing on every such change (rather
    than batching or debouncing) isn't worth the added complexity, and
    keeping it always current is the entire point of a backup like
    this. Best-effort: a failure to write here (a full disk, a
    permissions issue) is logged but never raised, since a person's
    actual action (renaming a video, adding a tag) should never fail
    just because this side-channel backup couldn't be written.
    """
    try:
        videos = list_videos()
        manifest = {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "videos": [
                {
                    "filename": v.filename,
                    "path": v.path,
                    "title": v.title,
                    "description": v.description,
                    "created_at": v.created_at,
                    "favorite": v.favorite,
                    "has_edit": v.has_edit,
                    "tags": v.tags,
                    "youtube_video_id": v.youtube_video_id,
                    "youtube_privacy": v.youtube_privacy,
                    "uploaded_at": v.uploaded_at,
                    "local_deleted": v.local_deleted,
                }
                for v in videos
            ],
        }
        MANIFEST_PATH.parent.mkdir(parents=True, exist_ok=True)
        MANIFEST_PATH.write_text(json.dumps(manifest, indent=2))
    except OSError as e:
        import logging
        logging.getLogger("afterglow").error(f"write_library_manifest: failed to write {MANIFEST_PATH}: {e}")


# Any edit the USER makes to a clip -- a filter added or removed, a new name or
# description, favouriting -- counts as an edit: those functions take
# user_edit=True from the GUI / CLI and then clear the "unedited" mark
# (has_edit = 1) in the same transaction. Automatic changes (Auto Add Filter at
# capture, a Storage Filter folder's filter on scan, an export copying its
# source's filters) pass nothing and leave the mark alone.
_EXCLUDE_TAG_LC = "exclude from friends"      # friends.EXCLUDE_TAG: adding / removing it isn't an edit


def _mark_user_edit(conn, video_id: int) -> None:
    conn.execute("UPDATE videos SET has_edit = 1 WHERE id = ? AND has_edit = 0", (video_id,))


def set_favorite(video_id: int, favorite: bool, user_edit: bool = False) -> Video:
    with db.get_conn() as conn:
        cur = conn.execute("UPDATE videos SET favorite = ? WHERE id = ? AND favorite != ?",
                           (1 if favorite else 0, video_id, 1 if favorite else 0))
        if user_edit and cur.rowcount:
            _mark_user_edit(conn, video_id)
    result = get_video(video_id)
    write_library_manifest()
    _storage_follow(video_id)   # Storage Filters: Edited / Unedited rules
    return result


def set_custom_thumbnail(video_id: int, source: "str | Path | None", at_seconds: "float | None" = None,
                         user_edit: bool = True) -> "Video | None":
    """The clip's thumbnail: a frame of the clip (`at_seconds`, "Mark as
    Thumbnail Frame"), any image file (`source`), or None for the default
    first frame again. Used by the Library cards, the upload dialog and the
    YouTube thumbnail (thumbnails.get_thumbnail). A user edit clears Unedited."""
    from . import thumbnails
    video = get_video(video_id)
    if video is None:
        return None
    if at_seconds is not None:
        made = thumbnails.make_custom_from_frame(video_id, Path(video.path), float(at_seconds))
    elif source is not None:
        made = thumbnails.make_custom_from_image(video_id, Path(source))
    else:
        made = None
    if (at_seconds is not None or source is not None) and made is None:
        raise ValueError("Couldn't make a thumbnail from that.")
    with db.get_conn() as conn:
        conn.execute("UPDATE videos SET custom_thumb = ? WHERE id = ?", (str(made) if made else None, video_id))
        if user_edit:
            _mark_user_edit(conn, video_id)
    thumbnails.drop_old_custom(video_id, keep=made)
    result = get_video(video_id)
    write_library_manifest()
    _storage_follow(video_id)
    return result


def all_known_tags() -> list[str]:
    with db.get_conn() as conn:
        rows = conn.execute("SELECT name FROM tags ORDER BY name").fetchall()
        return [r["name"] for r in rows]


def all_tags_with_ids() -> list[tuple[int, str]]:
    """(id, name) pairs -- a tag's `id` is its stable identity (see
    db.py's schema comment on video_tags referencing tags by id, not
    name), so renaming never needs a migration; this is the read side
    other callers (e.g. the rename UI, per-tag icon assignment) need
    that all_known_tags() above doesn't provide, without changing that
    function's existing plain-names-only return type."""
    with db.get_conn() as conn:
        rows = conn.execute("SELECT id, name FROM tags ORDER BY name").fetchall()
        return [(r["id"], r["name"]) for r in rows]


def rename_tag(tag_id: int, new_name: str) -> None:
    new_name = new_name.strip()
    if not new_name:
        raise LibraryError("Tag name can't be empty.")
    with db.get_conn() as conn:
        existing = conn.execute(
            "SELECT id FROM tags WHERE name = ? COLLATE NOCASE AND id != ?",
            (new_name, tag_id),
        ).fetchone()
        if existing is not None:
            raise LibraryError(f"A tag named '{new_name}' already exists.")
        old_name = conn.execute("SELECT name FROM tags WHERE id = ?", (tag_id,)).fetchone()
        conn.execute("UPDATE tags SET name = ? WHERE id = ?", (new_name, tag_id))
    # Rules name their filter: follow the rename (Storage Filters and Auto Add Filter).
    if old_name is not None and old_name["name"] != new_name:
        _rename_in_rules(old_name["name"], new_name)


def _rename_in_rules(old: str, new: str) -> None:
    settings = config.load()
    changed = False
    for rule in settings.storage_rules:
        if rule.tag_name.casefold() == old.casefold():
            rule.tag_name = new
            changed = True
    for rule in settings.auto_filters:
        names = [new if n.casefold() == old.casefold() else n for n in rule.tag_names]
        if names != rule.tag_names:
            rule.tag_names = names
            changed = True
    if changed:
        config.save(settings)


def set_tag_icon(tag_id: int, icon_path: str | None) -> None:
    with db.get_conn() as conn:
        conn.execute("UPDATE tags SET icon_path = ? WHERE id = ?", (icon_path, tag_id))


_tag_cache: dict = {}


def _db_state() -> tuple:
    """Changes whenever the database does (a write lands in the WAL first)."""
    out = []
    for path in (db.DB_PATH, db.DB_PATH.with_name(db.DB_PATH.name + "-wal")):
        try:
            st = os.stat(path)
            out.append((st.st_mtime_ns, st.st_size))
        except OSError:
            out.append(None)
    return tuple(out)


def _cached_tags(name: str, fn):
    """The tag look-ups every card makes (icons, outline colours, icon styles)
    cost a database connection each: 300 cards = 900 queries during a
    Library build. Cached until the database changes (two stat() calls)."""
    state = _db_state()
    hit = _tag_cache.get(name)
    if hit is not None and hit[0] == state:
        return dict(hit[1])
    value = fn()
    _tag_cache[name] = (state, value)
    return dict(value)


def tag_icons() -> dict[str, str]:
    return _cached_tags("icons", _tag_icons_query)


def tag_icon_styles() -> dict[str, tuple[str, str]]:
    return _cached_tags("styles", _tag_icon_styles_query)


def tag_icon_tints() -> dict[str, str]:
    """{tag_name: "#rrggbb"} for every filter with a Color set (gui/filter_icons.tint_image)."""
    return _cached_tags("tints", _tag_icon_tints_query)


def _tag_icon_tints_query() -> dict[str, str]:
    with db.get_conn() as conn:
        rows = conn.execute("SELECT name, icon_tint FROM tags WHERE icon_tint IS NOT NULL AND icon_tint != ''").fetchall()
        return {r["name"]: r["icon_tint"] for r in rows}


def tag_icon_glows() -> dict[str, str]:
    """{tag_name: JSON text} for every filter with a Glow / Backglow set
    (gui/filter_icons.parse_glow reads it)."""
    return _cached_tags("glows", _tag_icon_glows_query)


def _tag_icon_glows_query() -> dict[str, str]:
    with db.get_conn() as conn:
        rows = conn.execute("SELECT name, icon_glow FROM tags WHERE icon_glow IS NOT NULL AND icon_glow != ''").fetchall()
        return {r["name"]: r["icon_glow"] for r in rows}


def set_tag_icon_glow(tag_id: int, glow: "dict | None") -> None:
    """A filter icon's Glow / Backglow: {"glow": 0-100, "back": "#rrggbb" or "",
    "back_amt": 0-100}; None (or both off) clears it."""
    import json
    text = None
    if glow and (int(glow.get("glow") or 0) > 0 or glow.get("back")):
        text = json.dumps({"glow": int(glow.get("glow") or 0), "back": glow.get("back") or "",
                           "back_amt": int(glow.get("back_amt", 100)),
                           "over": glow.get("over", True) is not False}, sort_keys=True)
    with db.get_conn() as conn:
        conn.execute("UPDATE tags SET icon_glow = ? WHERE id = ?", (text, tag_id))


def set_tag_icon_tint(tag_id: int, color: str | None) -> None:
    """A filter icon's Color (a hex string: each channel of every pixel is
    multiplied by it), or None for off."""
    with db.get_conn() as conn:
        conn.execute("UPDATE tags SET icon_tint = ? WHERE id = ?", (color or None, tag_id))


def tag_outline_colors() -> dict[str, str]:
    return _cached_tags("outlines", _tag_outline_colors_query)


# ---------------------------------------------------------------- Clip Folders
#
# A Clip Folder is a filter marked as a folder: its clips are shown in the
# Library as ONE folder card (opened to see them) instead of loose. A clip is
# in at most one folder (moving it to another takes it out of the first).

def folder_names() -> list[str]:
    return list(_cached_tags("folders", _folder_names_query).keys())


def _folder_names_query() -> dict:
    with db.get_conn() as conn:
        rows = conn.execute("SELECT name FROM tags WHERE is_folder = 1 ORDER BY name COLLATE NOCASE").fetchall()
    return {r["name"]: True for r in rows}


def set_tag_folder(tag_id: int, on: bool) -> None:
    """Make a filter a Clip Folder (or a plain filter again)."""
    with db.get_conn() as conn:
        conn.execute("UPDATE tags SET is_folder = ? WHERE id = ?", (1 if on else 0, tag_id))
    write_library_manifest()


def create_folder(name: str) -> str:
    """A new Clip Folder (or an existing filter of that name, made a folder)."""
    name = name.strip()
    if not name:
        raise LibraryError("A folder needs a name.")
    create_tag(name)
    with db.get_conn() as conn:
        conn.execute("UPDATE tags SET is_folder = 1 WHERE name = ? COLLATE NOCASE", (name,))
        row = conn.execute("SELECT name FROM tags WHERE name = ? COLLATE NOCASE", (name,)).fetchone()
    write_library_manifest()
    return row["name"] if row else name


def move_to_folder(video_ids, folder: "str | None") -> None:
    """Put clips in `folder` (out of any other folder), or None: out of every folder.
    Organising, not editing: Unedited stays."""
    folders = {f.lower() for f in folder_names()}
    for vid in video_ids:
        v = get_video(vid)
        if v is None:
            continue
        for t in v.tags:
            if t.lower() in folders and (folder is None or t.lower() != folder.lower()):
                remove_tag_from_video(vid, t, user_edit=False)
        if folder:
            add_tag_to_video(vid, folder, user_edit=False)


def remove_folder(name: str) -> None:
    """The folder goes away; its clips become loose again (the filter too is removed)."""
    with db.get_conn() as conn:
        row = conn.execute("SELECT id FROM tags WHERE name = ? COLLATE NOCASE", (name,)).fetchone()
        if row is not None:
            conn.execute("DELETE FROM video_tags WHERE tag_id = ?", (row["id"],))
            conn.execute("DELETE FROM tags WHERE id = ?", (row["id"],))
    write_library_manifest()


def rename_folder(name: str, new_name: str) -> None:
    with db.get_conn() as conn:
        row = conn.execute("SELECT id FROM tags WHERE name = ? COLLATE NOCASE", (name,)).fetchone()
    if row is not None:
        rename_tag(row["id"], new_name)


def _tag_icons_query() -> dict[str, str]:
    """{tag_name: icon_path} for every tag that has one assigned --
    used to auto-show icons above/below clip thumbnails per the
    Settings > Filters display options."""
    with db.get_conn() as conn:
        rows = conn.execute(
            "SELECT name, icon_path FROM tags WHERE icon_path IS NOT NULL AND icon_path != ''"
        ).fetchall()
        return {r["name"]: r["icon_path"] for r in rows}


ICON_SHAPES = ("circle", "hexagon", "squircle")


def set_tag_icon_shape(tag_id: int, shape: str | None) -> None:
    """Auto-crop the filter's icon to a shape (ICON_SHAPES), or None for none.
    Settings > Filters > Display > "Crop All Filter Icons" overrides it."""
    if shape not in ICON_SHAPES:
        shape = None
    with db.get_conn() as conn:
        conn.execute("UPDATE tags SET icon_shape = ? WHERE id = ?", (shape, tag_id))


def set_tag_icon_background(tag_id: int, color: str | None) -> None:
    """Background behind the icon inside its shape when every icon is cropped
    (a hex string), or None for automatic (gui/filter_icons.default_background)."""
    with db.get_conn() as conn:
        conn.execute("UPDATE tags SET icon_bg = ? WHERE id = ?", (color or None, tag_id))


def _tag_icon_styles_query() -> dict[str, tuple[str, str]]:
    """{tag_name: (icon_shape or "", icon_bg or "")} for every tag that has either set."""
    with db.get_conn() as conn:
        rows = conn.execute(
            "SELECT name, icon_shape, icon_bg FROM tags "
            "WHERE (icon_shape IS NOT NULL AND icon_shape != '') OR (icon_bg IS NOT NULL AND icon_bg != '')"
        ).fetchall()
        return {r["name"]: (r["icon_shape"] or "", r["icon_bg"] or "") for r in rows}


def set_tag_outline_color(tag_id: int, outline_color: str | None) -> None:
    """outline_color: a hex string, or None to fall back to the global
    Filter Outline color (AppearanceSettings.card_text_outline_color)."""
    with db.get_conn() as conn:
        conn.execute("UPDATE tags SET outline_color = ? WHERE id = ?", (outline_color, tag_id))


def _tag_outline_colors_query() -> dict[str, str]:
    """{tag_name: outline_color} for every tag with a per-tag Filter
    Outline color override -- tags not in this dict fall back to the
    global default."""
    with db.get_conn() as conn:
        rows = conn.execute(
            "SELECT name, outline_color FROM tags WHERE outline_color IS NOT NULL AND outline_color != ''"
        ).fetchall()
        return {r["name"]: r["outline_color"] for r in rows}


def tag_category_ids() -> dict[int, int | None]:
    """{tag_id: category_id or None} -- used by the Settings > Filters
    page to pre-select each tag's current category in its dropdown."""
    with db.get_conn() as conn:
        rows = conn.execute("SELECT id, category_id FROM tags").fetchall()
        return {r["id"]: r["category_id"] for r in rows}


def create_tag(tag_name: str) -> None:
    """Create a tag/filter without applying it to any video -- used by
    the Editor's Create New Filter dialog when "Apply to current video?"
    is left unchecked. add_tag_to_video() already creates the tag as a
    side effect when it IS being applied, so this only needs to cover
    the create-without-applying case."""
    tag_name = tag_name.strip()
    if not tag_name:
        raise LibraryError("Tag name can't be empty.")
    with db.get_conn() as conn:
        conn.execute("INSERT OR IGNORE INTO tags (name) VALUES (?)", (tag_name,))


# ---------------------------------------------------------------- edit metadata

def rename_video(video_id: int, title: str | None = None, description: str | None = None,
                 user_edit: bool = False) -> Video:
    with db.get_conn() as conn:
        row = conn.execute("SELECT * FROM videos WHERE id = ?", (video_id,)).fetchone()
        if row is None:
            raise LibraryError(f"No video with id {video_id}")
        new_title = title if title is not None else row["title"]
        new_desc = description if description is not None else row["description"]

        # Renaming a video's title used to only ever touch the DB row --
        # the Editor and Library both showed the new title (even after
        # reopening), but the actual file on disk kept its original
        # auto-generated name forever, which is confusing/unhelpful for
        # anyone who goes looking for the file directly (e.g. to send it
        # to someone -- see the Library's Copy context menu action).
        # Rename the real file to match whenever the title actually
        # changes, and keep filename/path in the DB in sync with it.
        new_path_str = row["path"]
        new_filename = row["filename"]
        if title is not None and title != row["title"]:
            current_path = Path(row["path"])
            if current_path.exists():
                target_stem = _sanitize_filename_stem(new_title)
                if target_stem != current_path.stem:
                    target_path = _unique_path(current_path.parent, target_stem, current_path.suffix)
                    current_path.rename(target_path)
                    # The clip's input-overlay sidecar travels with it.
                    try:
                        overlay_support.move_sidecar(current_path, target_path)
                    except (OSError, overlay_support.OverlayError) as e:
                        import logging
                        logging.getLogger("afterglow").warning(f"could not move overlay sidecar: {e}")
                    new_path_str = str(target_path)
                    new_filename = target_path.name
            # If the file's missing, just update the DB text fields below --
            # same "don't treat a missing file as fatal for a metadata
            # edit" leniency prune_missing_videos() already assumes
            # elsewhere in this module.

        conn.execute(
            "UPDATE videos SET title = ?, description = ?, path = ?, filename = ? WHERE id = ?",
            (new_title, new_desc, new_path_str, new_filename, video_id),
        )
        if user_edit and (new_title != row["title"] or new_desc != row["description"]):
            _mark_user_edit(conn, video_id)
        # Build the return value from THIS SAME connection/transaction,
        # not via get_video() (which opens a separate connection) -- a
        # separate connection can't see this transaction's write until it
        # commits, which only happens when this `with` block exits. Doing
        # that unearthed a real bug: rename_video() was silently returning
        # a Video with the OLD title even though the DB itself was
        # correctly updated, because get_video() was called before the
        # commit that its own fresh connection needed to see the change.
        updated_row = conn.execute("SELECT * FROM videos WHERE id = ?", (video_id,)).fetchone()
        tags = _tags_for_video(conn, video_id)
        result = _row_to_video(updated_row, tags)
    # write_library_manifest() opens its OWN connection via list_videos()
    # -- same reason as the comment just above about get_video(): it
    # can't see this transaction's write until the `with` block above
    # has actually exited/committed, so this has to happen after it,
    # not inside it.
    write_library_manifest()
    if title is not None and title != row["title"]:
        _notify_metadata(video_id, "title")
    if new_path_str != row["path"]:
        # Keep an Advanced Editor project for this clip pointing at the
        # renamed file (its unrendered edits read from the live file).
        from .nle import store  # lazy: avoids an import cycle
        try:
            store.repoint_video_sources(video_id, row["path"], new_path_str)
        except OSError:
            pass
    _storage_follow(video_id)   # Storage Filters: Edited / Unedited rules
    return result


def set_video_path(video_id: int, new_path) -> Video:
    """Point a clip's row at its file's new location (storage.relocate moved it)."""
    new_path = Path(new_path)
    with db.get_conn() as conn:
        row = conn.execute("SELECT path FROM videos WHERE id = ?", (video_id,)).fetchone()
        if row is None:
            raise LibraryError(f"No video with id {video_id}")
        old_path = row["path"]
        conn.execute("UPDATE videos SET path = ?, filename = ? WHERE id = ?",
                     (str(new_path), new_path.name, video_id))
    write_library_manifest()
    from .nle import store  # lazy: avoids an import cycle
    try:
        store.repoint_video_sources(video_id, old_path, str(new_path))
    except OSError:
        pass
    return get_video(video_id)


def delete_video(video_id: int, delete_file: bool = True) -> None:
    video = get_video(video_id)
    with db.get_conn() as conn:
        conn.execute("DELETE FROM videos WHERE id = ?", (video_id,))
    write_library_manifest()
    if delete_file and not video.local_deleted:
        p = Path(video.path)
        if p.exists():
            p.unlink()
        overlay_support.delete_sidecar(p)
        backup = Path(video.backup_path) if video.backup_path else None
        if backup and backup.exists():
            backup.unlink()
        if backup:
            overlay_support.clear_backup_sidecar(backup)


def prune_missing_videos() -> list[int]:
    """
    Remove library entries whose underlying file no longer exists on disk
    (deleted outside the app, moved, drive unmounted, etc.) -- the
    library only ever gains entries otherwise (add_video on capture,
    manual import later), so without this, a video removed externally
    stays listed forever, unclickable/broken.

    Returns the ids of removed entries. Doesn't touch anything else on
    disk (a missing file has nothing to clean up) -- this only prunes the
    DB row and its tag associations (via ON DELETE CASCADE).

    SAFETY NET: refuses to prune anything if that would remove more than
    PRUNE_SAFETY_FRACTION of the whole library in one pass (and always
    allows pruning up to PRUNE_SAFETY_MIN_ABSOLUTE regardless, so a
    small library isn't left unable to ever prune anything at all).
    This exists because of a real, direct data-loss report: tags on
    every video vanished (though the video files and trim edits
    themselves were fine) after this ran -- almost certainly because
    Path(row["path"]).exists() returned a false "missing" for every
    video at once (a drive transiently unmounted, a race at daemon
    startup before a mount was ready, or some other filesystem-
    visibility difference between the GUI and daemon processes, most
    likely surfaced by the newer offload_library_scan_to_daemon
    setting running this same check from a different process than
    before). DELETE CASCADEs to video_tags, so a false-positive mass
    prune doesn't just hide entries -- it destroys every tag
    association on them, and re-ingesting the same files afterward
    (which still exist) creates brand new rows with fresh ids and zero
    tags, exactly matching what was reported. A single video going
    missing (moved, deleted) is completely ordinary and still pruned
    immediately; ALL or MOST of them appearing to vanish at once is
    the actual signal something is wrong with the check itself, not
    with the files -- correct behavior there is to do nothing and
    leave the existing (correct) data alone rather than confidently
    deleting most of the library on a hunch.
    """
    PRUNE_SAFETY_FRACTION = 0.5
    PRUNE_SAFETY_MIN_ABSOLUTE = 5

    with db.get_conn() as conn:
        # An uploaded clip whose file went to the trash on purpose is not "missing".
        rows = conn.execute("SELECT id, path FROM videos WHERE COALESCE(local_deleted, 0) = 0").fetchall()
        missing = [row["id"] for row in rows if not Path(row["path"]).exists()]
        if not missing:
            return []
        if len(missing) > PRUNE_SAFETY_MIN_ABSOLUTE and len(missing) > len(rows) * PRUNE_SAFETY_FRACTION:
            import logging
            logging.getLogger("afterglow").error(
                f"prune_missing_videos: refusing to prune {len(missing)} of {len(rows)} videos "
                f"in one pass -- this looks like a false-positive mass \"missing\" detection "
                f"(a transiently unmounted drive, a race at startup, etc.) rather than genuinely "
                f"deleted files. Doing nothing this pass rather than risk destroying tag data on "
                f"videos that are actually still there."
            )
            return []
        for video_id in missing:
            conn.execute("DELETE FROM videos WHERE id = ?", (video_id,))
    write_library_manifest()
    return missing


def remove_stray_orig_entries() -> list[int]:
    """
    Remove any video rows that are themselves .orig backup files --
    covers entries that got ingested by an earlier version of
    scan_and_ingest_new_videos(), before it excluded them. Only removes
    the DB row/tag associations, same as prune_missing_videos() -- the
    actual .orig file on disk is a legitimate backup and is left alone.
    """
    removed_ids = []
    with db.get_conn() as conn:
        rows = conn.execute("SELECT id, path FROM videos").fetchall()
        for row in rows:
            if Path(row["path"]).stem.endswith(".orig"):
                conn.execute("DELETE FROM videos WHERE id = ?", (row["id"],))
                removed_ids.append(row["id"])
    if removed_ids:
        write_library_manifest()
    return removed_ids


def repair_incorrect_creation_dates() -> list[int]:
    """One-time-per-video repair for a real data-corruption bug: before
    prune_missing_videos() had its own safety net (see that function's
    docstring for the full story), a mass false-positive "missing"
    detection could delete a video's row and have it immediately
    re-created fresh by scan_and_ingest_new_videos() -- which, before
    THIS session's OWN fix, always stamped created_at as "now" rather
    than reading the file's actual mtime. Videos affected that way are
    still sitting in the DB today with a created_at of whenever the
    bad re-ingestion happened, not their real date -- fixing the root
    cause going forward doesn't retroactively repair data it already
    corrupted.

    Detects candidates by a simple, safe physical-impossibility check:
    a video's content (its file's mtime) can never be NEWER than when
    the DB claims the video was "created" for a genuine original
    capture -- if the file's mtime is EARLIER than its stored
    created_at, that created_at can only be an artifact of a later
    re-ingestion, not the real date, so it's corrected to the mtime.
    Anything where mtime >= created_at is left completely alone (the
    normal, correct case for every video that was never affected by
    this).

    Safe to call repeatedly/on every startup -- already-correct videos
    are no-ops, and a file that's gone missing is silently skipped
    (prune_missing_videos, not this, is responsible for that).
    Returns the ids of videos whose date was actually corrected.
    """
    repaired = []
    with db.get_conn() as conn:
        rows = conn.execute("SELECT id, path, created_at FROM videos").fetchall()
        for row in rows:
            path = Path(row["path"])
            if not path.exists():
                continue
            try:
                mtime = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)
            except OSError:
                continue
            try:
                stored = datetime.fromisoformat(row["created_at"])
            except (TypeError, ValueError):
                continue
            if stored.tzinfo is None:
                stored = stored.replace(tzinfo=timezone.utc)
            # A generous tolerance, not a strict mtime < stored check --
            # a file's mtime is set the moment its LAST byte is written,
            # which happens a little BEFORE add_video() gets called and
            # stamps created_at, even for a perfectly legitimate fresh
            # capture -- that gap is normally well under a second, but
            # without any tolerance at all, that tiny, completely
            # ordinary ordering difference was enough to falsely flag
            # every single fresh, correctly-dated video as "wrong" too.
            # An hour is far more slack than the capture pipeline could
            # ever need, while still easily catching the actual bug
            # pattern (created_at off by literal days or weeks).
            if (stored - mtime).total_seconds() > 3600:
                conn.execute(
                    "UPDATE videos SET created_at = ? WHERE id = ?",
                    (mtime.isoformat(), row["id"]),
                )
                repaired.append(row["id"])
    if repaired:
        write_library_manifest()
    return repaired


def _is_work_file(entry: Path) -> bool:
    import re
    name = entry.name
    return (".render_tmp" in name or ".storage_tmp" in name or re.search(r"\.part\d+\.[^.]+$", name) is not None
            or name.endswith(".audio.m4a") or re.search(r"\.chunk\d+\.[^.]+$", name) is not None)


def scan_and_ingest_new_videos() -> list[Video]:
    """
    Pick up video files that exist in the clips folder but aren't tracked
    in the DB yet -- e.g. dragged/dropped in manually, or copied over from
    elsewhere. Previously the library only ever gained entries through
    add_video() being called from the capture pipeline, so anything placed
    into the clips folder by other means was invisible to it forever.

    Skips the Edit Backups folder (those are .orig copies of tracked
    videos, not videos in their own right), any stray .orig file that
    might exist directly in the clips folder itself (e.g. left over from
    before backups moved into the Edit Backups folder, or from a version
    of the app where a capture-time trim briefly created one -- see
    clips.py's trigger_clip), and any file already present at that exact
    path in the DB. Ingested videos get their filename stem as a default
    title and no tags/clip_config -- same starting state a freshly-
    captured clip would have before the user names it.

    Returns the newly-added Video rows (empty if nothing new was found).
    """
    settings = config.load()
    clips_dir = settings.clips_path()
    # Storage Filters: the rule folders are library folders too.
    from . import storage
    scan_dirs = [d for d in [clips_dir] + storage.rule_dirs(settings) if d.is_dir()]
    if not scan_dirs:
        return []

    with db.get_conn() as conn:
        known_paths = {row["path"] for row in conn.execute("SELECT path FROM videos")}
        # An uploaded clip's file restored from the trash to where it was: it is local again.
        for row in conn.execute("SELECT id, path FROM videos WHERE local_deleted = 1").fetchall():
            if Path(row["path"]).exists():
                conn.execute("UPDATE videos SET local_deleted = 0 WHERE id = ?", (row["id"],))

    newly_added = []
    seen_dirs: set = set()
    entries = []
    for d in scan_dirs:
        key = d.resolve()
        if key in seen_dirs:
            continue
        seen_dirs.add(key)
        entries.extend(sorted(d.iterdir()))
    for entry in entries:
        if entry.is_dir():
            continue  # implicitly skips the "Edit Backups" folder itself
        if entry.suffix.lower() not in KNOWN_VIDEO_EXTENSIONS:
            continue
        if entry.stem.endswith(".orig"):
            continue  # a backup file (<name>.orig.<ext>), not a real clip
        if entry.with_name(entry.name + ".converting").exists():
            continue  # convert.py is handing this file to an existing clip (Replace)
        if entry.name.endswith(".trim_tmp" + entry.suffix):
            continue  # ffmpeg's in-progress trim output, not a real clip
        if _is_work_file(entry):
            continue  # an Editor export still being written (render_tmp / part / audio pieces)
        if str(entry) in known_paths:
            continue
        # mtime, not "now" -- see add_video()'s own comment on why: this
        # file is being ingested well after it was actually made (moved
        # out and back in, dropped in manually, or re-created after a
        # prune/ingest cycle), so "now" would be flatly wrong for when
        # it was really recorded. mtime survives a same-filesystem move
        # (an ordinary `mv`), which is the exact scenario reported --
        # it does NOT survive a copy-then-delete or a cross-filesystem
        # move, where the OS has no way to know the original time
        # either, so this is the best available answer, not a
        # guaranteed-perfect one.
        ingested_at = datetime.fromtimestamp(entry.stat().st_mtime, tz=timezone.utc).isoformat()
        video = add_video(entry, title=entry.stem, created_at=ingested_at)
        # Storage Filters: a clip dropped into a rule's folder gets that rule's filter,
        # so it belongs where it was put (and isn't moved back out of it).
        rule_tag = storage.tag_for_dir(entry.parent, settings)
        if rule_tag == storage.EDITED:
            video = mark_as_edited(video.id)          # dropped into the Edited folder: it's edited
        elif rule_tag and rule_tag != storage.UNEDITED:
            add_tag_to_video(video.id, rule_tag)
            video = get_video(video.id)
        newly_added.append(video)
    if newly_added:
        write_library_manifest()
    return newly_added


# ---------------------------------------------------------------- tags

def all_categories() -> list[tuple[int, str]]:
    with db.get_conn() as conn:
        rows = conn.execute("SELECT id, name FROM filter_categories ORDER BY name").fetchall()
        return [(r["id"], r["name"]) for r in rows]


def create_category(name: str) -> int:
    name = name.strip()
    if not name:
        raise LibraryError("Category name can't be empty.")
    with db.get_conn() as conn:
        conn.execute("INSERT OR IGNORE INTO filter_categories (name) VALUES (?)", (name,))
        return conn.execute(
            "SELECT id FROM filter_categories WHERE name = ?", (name,)
        ).fetchone()["id"]


def rename_category(category_id: int, new_name: str) -> None:
    new_name = new_name.strip()
    if not new_name:
        raise LibraryError("Category name can't be empty.")
    with db.get_conn() as conn:
        existing = conn.execute(
            "SELECT id FROM filter_categories WHERE name = ? COLLATE NOCASE AND id != ?",
            (new_name, category_id),
        ).fetchone()
        if existing is not None:
            raise LibraryError(f"A category named '{new_name}' already exists.")
        conn.execute("UPDATE filter_categories SET name = ? WHERE id = ?", (new_name, category_id))


def delete_category(category_id: int) -> None:
    """Deletes the category itself; any tags in it become uncategorized
    (ON DELETE SET NULL on tags.category_id), not deleted."""
    with db.get_conn() as conn:
        conn.execute("DELETE FROM filter_categories WHERE id = ?", (category_id,))


def set_tag_category(tag_id: int, category_id: int | None) -> None:
    with db.get_conn() as conn:
        conn.execute("UPDATE tags SET category_id = ? WHERE id = ?", (category_id, tag_id))


def tags_grouped_by_category() -> tuple[dict[str, list[str]], list[str]]:
    """({category_name: [tag_name, ...]}, [uncategorized_tag_name, ...]) --
    used to build the Filters dropdown's folder-style submenus. Category
    dict preserves category name alphabetical order (dict insertion
    order); each category's tag list is alphabetical too."""
    with db.get_conn() as conn:
        rows = conn.execute(
            """SELECT t.name AS tag_name, c.name AS category_name
               FROM tags t LEFT JOIN filter_categories c ON c.id = t.category_id
               ORDER BY c.name, t.name"""
        ).fetchall()
    grouped: dict[str, list[str]] = {}
    uncategorized: list[str] = []
    for row in rows:
        if row["category_name"] is None:
            uncategorized.append(row["tag_name"])
        else:
            grouped.setdefault(row["category_name"], []).append(row["tag_name"])
    return grouped, uncategorized


def add_tag_to_video(video_id: int, tag_name: str, user_edit: bool = False) -> None:
    tag_name = tag_name.strip()
    if not tag_name:
        raise LibraryError("Tag name can't be empty.")
    with db.get_conn() as conn:
        conn.execute("INSERT OR IGNORE INTO tags (name) VALUES (?)", (tag_name,))
        tag_id = conn.execute("SELECT id FROM tags WHERE name = ?", (tag_name,)).fetchone()["id"]
        cur = conn.execute("INSERT OR IGNORE INTO video_tags (video_id, tag_id) VALUES (?, ?)",
                           (video_id, tag_id))
        changed = cur.rowcount > 0
        if changed:
            conn.execute("UPDATE tags SET last_used_at = ? WHERE id = ?", (time.time(), tag_id))
            if user_edit and tag_name.lower() != _EXCLUDE_TAG_LC:   # sharing isn't editing
                _mark_user_edit(conn, video_id)
    write_library_manifest()
    if changed:
        _notify_metadata(video_id, "tags")
        _storage_follow(video_id)


def tag_usage() -> dict[str, tuple[int, float]]:
    """{tag_name: (number of clips with it, last time it was added to a clip
    or 0)} for every tag -- the filters menu's sort orders."""
    with db.get_conn() as conn:
        rows = conn.execute(
            "SELECT t.name AS name, COUNT(vt.video_id) AS n, COALESCE(t.last_used_at, 0) AS used "
            "FROM tags t LEFT JOIN video_tags vt ON vt.tag_id = t.id GROUP BY t.id"
        ).fetchall()
        return {r["name"]: (r["n"], r["used"]) for r in rows}


def _storage_follow(video_id: int) -> None:
    """Storage Filters: a filter change can mean the clip belongs in another folder."""
    from . import storage
    storage.relocate_soon(video_id)


def remove_tag_from_video(video_id: int, tag_name: str, user_edit: bool = False) -> None:
    with db.get_conn() as conn:
        cur = conn.execute(
            """DELETE FROM video_tags WHERE video_id = ? AND tag_id =
               (SELECT id FROM tags WHERE name = ?)""",
            (video_id, tag_name),
        )
        changed = cur.rowcount > 0
        if changed and user_edit and tag_name.lower() != _EXCLUDE_TAG_LC:
            _mark_user_edit(conn, video_id)
    write_library_manifest()
    if changed:
        _notify_metadata(video_id, "tags")
        _storage_follow(video_id)


# ---------------------------------------------------------------- editor integration

def apply_trim(video_id: int, start_sec: float, end_sec: float, frame_perfect: bool = False) -> Video:
    video = get_video(video_id)
    request = TrimRequest(
        video_path=video.path_obj, start_sec=start_sec, end_sec=end_sec,
        frame_perfect=frame_perfect,
    )
    existing_backup = Path(video.backup_path) if video.backup_path else None
    # Input overlay: the sidecar's pieces must be cut with the SAME in/out
    # as the video. A fast (stream-copy) trim snaps its start back to the
    # keyframe at or before start_sec, so the effective start is looked up
    # before the file is replaced.
    sidecar = overlay_support.load_sidecar(video.path_obj)
    orig_duration = probe_duration(video.path_obj) if sidecar else 0.0
    eff_start = start_sec
    if sidecar and not frame_perfect:
        eff_start = editor_module._find_keyframe_at_or_before(video.path_obj, start_sec)
    first_edit = not (video.has_edit and existing_backup and existing_backup.exists())
    backup_path = commit_trim(request, has_prior_edit=video.has_edit, existing_backup=existing_backup)
    new_duration = probe_duration(video.path_obj)
    if sidecar:
        try:
            if first_edit and backup_path is not None:
                overlay_support.backup_sidecar(video.path_obj, backup_path)
            src_dir = overlay_support.sidecar_dir(video.path_obj)
            tmp_dir = src_dir.with_name(src_dir.name + ".trim_tmp")
            shutil.rmtree(tmp_dir, ignore_errors=True)
            overlay_support.trim_sidecar(src_dir, tmp_dir, eff_start, new_duration, orig_duration)
            shutil.rmtree(src_dir)
            tmp_dir.rename(src_dir)
        except (OSError, overlay_support.OverlayError) as e:
            # The video trim already happened and is valid; a sidecar that
            # can't follow it is dropped rather than left misaligned.
            import logging
            logging.getLogger("afterglow").warning(f"overlay sidecar could not follow the trim, dropped: {e}")
            overlay_support.delete_sidecar(video.path_obj)
    # A quick trim edits the file directly, so any Advanced Editor
    # project no longer describes it (see nle/store.py).
    _discard_advanced_project(video)

    with db.get_conn() as conn:
        conn.execute(
            "UPDATE videos SET has_edit = 1, backup_path = ?, duration_sec = ? WHERE id = ?",
            (str(backup_path), new_duration, video_id),
        )
    _storage_follow(video_id)   # Storage Filters: Edited / Unedited rules
    return get_video(video_id)


def _discard_advanced_project(video: "Video") -> None:
    from .nle import store  # lazy: avoids an import cycle
    try:
        store.discard_for_video(video.id, video.path)
    except OSError:
        pass


def record_advanced_edit(video_id: int, backup_path: str) -> Video:
    """Called by the Advanced Editor after it has overwritten the clip
    with a render (see nle/save.py): marks it edited, remembers the
    original backup (so Undo Edits works), and refreshes the duration."""
    video = get_video(video_id)
    new_duration = probe_duration(video.path_obj)
    with db.get_conn() as conn:
        conn.execute(
            "UPDATE videos SET has_edit = 1, backup_path = ?, duration_sec = ? WHERE id = ?",
            (backup_path, new_duration, video_id),
        )
    _storage_follow(video_id)   # Storage Filters: Edited / Unedited rules
    return get_video(video_id)


def mark_as_edited(video_id: int) -> Video:
    """Manually flags a video as edited (has_edit=1) without an actual
    trim/backup -- useful for a video that's already edited from
    elsewhere before being brought in, or just to suppress the
    unedited-highlight border on one the user doesn't consider "raw"
    even though the app itself never touched it. Leaves backup_path
    alone (stays None if there wasn't already one) -- undo_edit() and
    clear_edit_backup() both already correctly refuse to act without a
    real backup_path regardless of has_edit, so this can't leave the
    video in a state where Undo would try to restore from nothing."""
    with db.get_conn() as conn:
        conn.execute("UPDATE videos SET has_edit = 1 WHERE id = ?", (video_id,))
    result = get_video(video_id)
    write_library_manifest()
    _storage_follow(video_id)   # Storage Filters: Edited / Unedited rules
    return result


def mark_as_unedited(video_id: int) -> Video:
    """The reverse of mark_as_edited() -- manually clears has_edit,
    for a video the app or the user marked as edited that shouldn't
    be anymore (undoing a manual mark, or a video that turns out not
    to actually be edited after all). Does NOT touch backup_path --
    if a real trim backup exists, it's left completely alone; this
    only affects the has_edit flag itself and, in turn, whether the
    Library shows the unedited-highlight border on this video."""
    with db.get_conn() as conn:
        conn.execute("UPDATE videos SET has_edit = 0 WHERE id = ?", (video_id,))
    result = get_video(video_id)
    write_library_manifest()
    _storage_follow(video_id)   # Storage Filters: Edited / Unedited rules
    return result
    write_library_manifest()
    _storage_follow(video_id)   # Storage Filters: Edited / Unedited rules
    return result


def undo_edit(video_id: int) -> Video:
    video = get_video(video_id)
    if not video.has_edit or not video.backup_path:
        raise LibraryError("This video has no pending edit to undo.")
    undo_trim(video.path_obj, Path(video.backup_path))
    overlay_support.restore_sidecar(video.path_obj, Path(video.backup_path))
    new_duration = probe_duration(video.path_obj)
    _discard_advanced_project(video)
    with db.get_conn() as conn:
        conn.execute(
            "UPDATE videos SET has_edit = 0, backup_path = NULL, duration_sec = ? WHERE id = ?",
            (new_duration, video_id),
        )
    _storage_follow(video_id)   # Storage Filters: Edited / Unedited rules
    return get_video(video_id)


def clear_edit_backup(video_id: int) -> Video:
    """Discard a video's edit backup, giving up the ability to Undo while
    leaving the edit itself in place. Distinct from undo_edit(), which
    restores from the backup instead of deleting it."""
    video = get_video(video_id)
    if not video.has_edit or not video.backup_path:
        raise LibraryError("This video has no edit backup to clear.")
    clear_backup(Path(video.backup_path))
    overlay_support.clear_backup_sidecar(Path(video.backup_path))
    # The project re-renders from the backup, so it can't survive this.
    _discard_advanced_project(video)
    with db.get_conn() as conn:
        conn.execute("UPDATE videos SET backup_path = NULL WHERE id = ?", (video_id,))
    return get_video(video_id)


def edit_backups_summary(keep_filters=()) -> dict:
    """What Clear Edit Backups would do: {"count", "bytes"} it would free, and
    {"kept", "kept_bytes"} for clips kept by one of `keep_filters`."""
    keep = {t.lower() for t in keep_filters}
    out = {"count": 0, "bytes": 0, "kept": 0, "kept_bytes": 0}
    for v in list_videos():
        if not (v.has_edit and v.backup_path):
            continue
        try:
            size = os.stat(v.backup_path).st_size
        except OSError:
            continue
        if keep and any(t.lower() in keep for t in v.tags):
            out["kept"] += 1
            out["kept_bytes"] += size
        else:
            out["count"] += 1
            out["bytes"] += size
    return out


def clear_edit_backups(keep_filters=()) -> dict:
    """Settings > Advanced > Clear Edit Backups: deletes every edited clip's
    pre-edit copy (and its overlay copy and Editor project, which render from
    it) -- the edits stay, Undo Edits goes -- except for clips with one of
    `keep_filters`. Returns {"count", "bytes"} freed."""
    keep = {t.lower() for t in keep_filters}
    freed = {"count": 0, "bytes": 0, "failed": 0}
    for v in list_videos():
        if not (v.has_edit and v.backup_path):
            continue
        if keep and any(t.lower() in keep for t in v.tags):
            continue
        try:
            size = os.stat(v.backup_path).st_size
        except OSError:
            size = 0
        try:
            clear_edit_backup(v.id)
        except Exception:  # noqa: BLE001 -- one failure doesn't stop the rest
            freed["failed"] += 1
            continue
        freed["count"] += 1
        freed["bytes"] += size
    # the Editor's sped-up preview copies (nle/speed_proxy.py) are only a cache
    try:
        from .nle import speed_proxy
        for pth in speed_proxy.CACHE_DIR.glob("*.mp4"):
            try:
                freed["bytes"] += pth.stat().st_size
            except OSError:
                pass
        speed_proxy.clear()
    except Exception:  # noqa: BLE001
        pass
    return freed


# ---------------------------------------------------------------- YouTube upload records
#
# The upload itself runs in the GUI (afterglow/youtube/queue.py drives YouTube Studio in a web
# view); these only keep the library's record of it.  Lifecycle of one clip:
#   queued -> uploading (youtube_pending_id known) -> processing -> done (youtube_video_id set)
#   or failed at any point (the local file is never touched on a failure).

def _set_fields(video_id: int, **fields) -> Video:
    if fields:
        with db.get_conn() as conn:
            set_clause = ", ".join(f"{k} = ?" for k in fields)
            conn.execute(f"UPDATE videos SET {set_clause} WHERE id = ?", (*fields.values(), video_id))
    return get_video(video_id)


def mark_upload_queued(video_id: int, title: str, description: str, playlist: str, privacy: str) -> Video:
    size = None
    try:
        size = Path(get_video(video_id).path).stat().st_size
    except OSError:
        pass
    return _set_fields(video_id, upload_state="queued", upload_error=None, youtube_pending_id=None,
                       youtube_title=title, youtube_description=description, youtube_playlist=playlist,
                       youtube_privacy=privacy, file_size_bytes=size)


def mark_upload_state(video_id: int, state: str, error: str | None = None,
                      pending_id: str | None = None) -> Video:
    fields: dict = {"upload_state": state}
    if error is not None or state != "failed":
        fields["upload_error"] = error
    if pending_id:
        fields["youtube_pending_id"] = pending_id
    return _set_fields(video_id, **fields)


def mark_upload_done(video_id: int, youtube_id: str, thumb_cache_path: str | None = None) -> Video:
    result = _set_fields(video_id, upload_state="done", upload_error=None, youtube_video_id=youtube_id,
                         youtube_pending_id=None, uploaded_at=datetime.now(timezone.utc).isoformat(),
                         thumb_cache_path=thumb_cache_path)
    write_library_manifest()
    return result


def cancel_upload_record(video_id: int) -> Video:
    """A queued / failed upload the user dropped: back to a plain local clip."""
    v = get_video(video_id)
    if v.youtube_video_id:
        return _set_fields(video_id, upload_state="done", upload_error=None, youtube_pending_id=None)
    return _set_fields(video_id, upload_state=None, upload_error=None, youtube_pending_id=None)


def set_thumb_cache_path(video_id: int, path: str | None) -> Video:
    return _set_fields(video_id, thumb_cache_path=path)


def set_youtube_metadata(video_id: int, title: str | None = None, description: str | None = None) -> Video:
    fields = {}
    if title is not None:
        fields["youtube_title"] = title
    if description is not None:
        fields["youtube_description"] = description
    return _set_fields(video_id, **fields)


def register_youtube_link(video_id: int, youtube_id: str, privacy: str = "unlisted",
                          title: str | None = None, description: str | None = None) -> Video:
    """The manual fallback: the user finished an upload in their own browser and pasted the link."""
    v = get_video(video_id)
    size = v.file_size_bytes
    if size is None:
        try:
            size = Path(v.path).stat().st_size
        except OSError:
            size = None
    _set_fields(video_id, youtube_privacy=privacy, file_size_bytes=size,
                youtube_title=title if title is not None else (v.youtube_title or v.title),
                youtube_description=description if description is not None else (v.youtube_description or ""))
    return mark_upload_done(video_id, youtube_id)


def delete_local_copy(video_id: int) -> Video:
    """Library "Delete" on a clip that is ALSO on YouTube: the local file goes (erased, like any
    Delete), the Uploaded record stays."""
    v = get_video(video_id)
    p = Path(v.path)
    if p.exists():
        p.unlink()
    overlay_support.delete_sidecar(p)
    if v.backup_path:
        b = Path(v.backup_path)
        if b.exists():
            b.unlink()
        overlay_support.clear_backup_sidecar(b)
        _set_fields(video_id, backup_path=None)
    _discard_advanced_project(v)
    return mark_local_deleted(video_id)


def mark_local_deleted(video_id: int) -> Video:
    result = _set_fields(video_id, local_deleted=1)
    write_library_manifest()
    return result


def trash_local_file(video_id: int) -> Video:
    """Move an uploaded clip's local file (plus its input-overlay sidecar and edit backup) to the
    system trash and mark the record local-deleted.  Never erases anything: the trash is
    recoverable, and a file restored to its old place makes the clip local again (see
    scan_and_ingest_new_videos)."""
    from .youtube import trash  # lazy: keeps library import-light
    v = get_video(video_id)
    if v.local_deleted:
        return v
    p = Path(v.path)
    if p.exists():
        trash.trash(p)
    side = overlay_support.sidecar_dir(p)
    if side.exists():
        trash.trash(side)
    if v.backup_path:
        b = Path(v.backup_path)
        if b.exists():
            trash.trash(b)
        bside = overlay_support.backup_sidecar_dir(b)
        if bside.exists():
            trash.trash(bside)
        _set_fields(video_id, backup_path=None)
    _discard_advanced_project(v)
    return mark_local_deleted(video_id)


def forget_youtube(video_id: int) -> "Video | None":
    """Drop afterglow's record of a clip's YouTube copy ("Remove from afterglow", or after "Delete
    from YouTube").  A clip that still has its local file stays in Local as an ordinary clip; one
    whose file is gone has nothing left, so its row is deleted.  Returns the remaining Video or None."""
    v = get_video(video_id)
    if v.local_deleted:
        delete_video(video_id, delete_file=False)
        return None
    result = _set_fields(video_id, youtube_video_id=None, youtube_privacy=None, upload_state=None,
                         upload_error=None, youtube_pending_id=None, uploaded_at=None, youtube_title=None,
                         youtube_description=None, youtube_playlist=None, thumb_cache_path=None)
    write_library_manifest()
    return result


def list_upload_states(states: "tuple[str, ...]" = ("queued", "uploading", "processing", "failed")) -> list[Video]:
    placeholders = ",".join("?" for _ in states)
    with db.get_conn() as conn:
        rows = conn.execute(f"SELECT * FROM videos WHERE upload_state IN ({placeholders})", states).fetchall()
        return [_row_to_video(r, _tags_for_video(conn, r["id"])) for r in rows]


@dataclass
class LibraryStats:
    """Snapshot for Settings > Stats. Computed on demand (see
    compute_stats()) rather than kept live, since a full requery +
    per-filter scan over the whole library on every card change would
    be wasted work the vast majority of the time nobody's looking at
    this tab -- the Stats page itself only calls compute_stats() when
    its own Refresh button is pressed."""
    total: int
    with_filter: int
    per_filter: dict[str, int]  # tag name -> count, alphabetical (matches all_known_tags() order)
    unedited: int
    edited: int
    avg_length_sec: float | None
    longest_title: str | None
    longest_length_sec: float | None
    shortest_title: str | None
    shortest_length_sec: float | None
    # filled in by compute_stats() (the ids behind each count, for the Stats page's clickable stats)
    edited_ids: list = field(default_factory=list)
    unedited_ids: list = field(default_factory=list)
    with_filter_ids: list = field(default_factory=list)
    no_filter_ids: list = field(default_factory=list)
    favorite_ids: list = field(default_factory=list)
    uploaded_ids: list = field(default_factory=list)
    local_ids: list = field(default_factory=list)
    last_7_days_ids: list = field(default_factory=list)
    last_30_days_ids: list = field(default_factory=list)
    per_clip_type: dict = field(default_factory=dict)       # clip type name -> [video ids], most clips first
    total_length_sec: float = 0.0
    total_size_bytes: int = 0
    longest_id: int | None = None
    shortest_id: int | None = None
    largest_id: int | None = None
    largest_title: str | None = None
    largest_size_bytes: int | None = None
    edited_size_bytes: int = 0       # the files of edited clips
    unedited_size_bytes: int = 0     # ...of unedited ones
    backups_size_bytes: int = 0      # the pre-edit copies kept for Undo (Edit Backups)
    overlay_size_bytes: int = 0      # input overlay files (clips' sidecars, and their backups')
    overlay_ids: list = field(default_factory=list)   # clips that have an input overlay
    newest_id: int | None = None
    newest_title: str | None = None
    newest_created: str | None = None
    oldest_id: int | None = None
    oldest_title: str | None = None
    oldest_created: str | None = None


def compute_stats() -> "LibraryStats":
    """Combined Local + Uploaded totals -- list_videos() with no
    filters already returns every video regardless of upload state."""
    videos = list_videos()
    total = len(videos)
    with_filter = sum(1 for v in videos if v.tags)
    per_filter = {tag: 0 for tag in all_known_tags()}
    for v in videos:
        for tag in v.tags:
            if tag in per_filter:
                per_filter[tag] += 1
    edited = sum(1 for v in videos if v.has_edit)
    unedited = total - edited

    timed = [v for v in videos if v.duration_sec is not None]
    longest = shortest = None
    if timed:
        avg_length_sec = sum(v.duration_sec for v in timed) / len(timed)
        longest = max(timed, key=lambda v: v.duration_sec)
        shortest = min(timed, key=lambda v: v.duration_sec)
        longest_title, longest_length_sec = longest.title, longest.duration_sec
        shortest_title, shortest_length_sec = shortest.title, shortest.duration_sec
    else:
        avg_length_sec = None
        longest_title = longest_length_sec = None
        shortest_title = shortest_length_sec = None

    stats = LibraryStats(
        total=total, with_filter=with_filter, per_filter=per_filter,
        unedited=unedited, edited=edited, avg_length_sec=avg_length_sec,
        longest_title=longest_title, longest_length_sec=longest_length_sec,
        shortest_title=shortest_title, shortest_length_sec=shortest_length_sec,
    )

    # ---- what the Stats page needs to make every stat clickable: the ids
    # behind each count, and the clip each "record" refers to
    stats.edited_ids = [v.id for v in videos if v.has_edit]
    stats.unedited_ids = [v.id for v in videos if not v.has_edit]
    stats.with_filter_ids = [v.id for v in videos if v.tags]
    stats.no_filter_ids = [v.id for v in videos if not v.tags]
    stats.favorite_ids = [v.id for v in videos if v.favorite]
    stats.uploaded_ids = [v.id for v in videos if v.is_uploaded]
    stats.local_ids = [v.id for v in videos if not v.local_deleted]
    stats.total_length_sec = sum(v.duration_sec for v in timed) if timed else 0.0
    # sizes straight from the files (the DB only records a size at upload time)
    sizes: dict = {}
    for v in videos:
        if v.local_deleted:
            continue
        try:
            sizes[v.id] = os.stat(v.path).st_size
        except OSError:
            continue
    stats.total_size_bytes = sum(sizes.values())
    stats.edited_size_bytes = sum(n for i, n in sizes.items() if i in set(stats.edited_ids))
    stats.unedited_size_bytes = stats.total_size_bytes - stats.edited_size_bytes
    from .input_overlay import sidecar_dir as _sidecar_dir

    def _dir_size(d: Path) -> int:
        total = 0
        try:
            for e in os.scandir(d):
                if e.is_file(follow_symlinks=False):
                    total += e.stat(follow_symlinks=False).st_size
                elif e.is_dir(follow_symlinks=False):
                    total += _dir_size(Path(e.path))
        except OSError:
            pass
        return total
    for v in videos:
        if v.backup_path:
            try:
                stats.backups_size_bytes += os.stat(v.backup_path).st_size
            except OSError:
                pass
            stats.overlay_size_bytes += _dir_size(_sidecar_dir(v.backup_path))
        if v.id in sizes:
            n = _dir_size(_sidecar_dir(v.path))
            if n:
                stats.overlay_size_bytes += n
                stats.overlay_ids.append(v.id)
    stats.longest_id = longest.id if longest is not None else None
    stats.shortest_id = shortest.id if shortest is not None else None
    largest = max((v for v in videos if v.id in sizes), key=lambda v: sizes[v.id], default=None)
    stats.largest_id = largest.id if largest else None
    stats.largest_title = largest.title if largest else None
    stats.largest_size_bytes = sizes[largest.id] if largest else None
    dated = [v for v in videos if v.created_at]
    newest = max(dated, key=lambda v: v.created_at) if dated else None
    oldest = min(dated, key=lambda v: v.created_at) if dated else None
    stats.newest_id, stats.newest_title = (newest.id, newest.title) if newest else (None, None)
    stats.newest_created = newest.created_at if newest else None
    stats.oldest_id, stats.oldest_title = (oldest.id, oldest.title) if oldest else (None, None)
    stats.oldest_created = oldest.created_at if oldest else None

    from datetime import datetime, timedelta, timezone

    def _when(v):
        try:
            d = datetime.fromisoformat(str(v.created_at).replace("Z", "+00:00"))
        except ValueError:
            return None
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)   # the DB stores UTC
    now = datetime.now(timezone.utc)
    stats.last_7_days_ids, stats.last_30_days_ids = [], []
    for v in dated:
        d = _when(v)
        if d is None:
            continue
        if now - d <= timedelta(days=7):
            stats.last_7_days_ids.append(v.id)
        if now - d <= timedelta(days=30):
            stats.last_30_days_ids.append(v.id)

    # per clip type (Settings > Clipping's clip options); clips whose type was deleted, or
    # that were imported rather than captured, count as "Other"
    names: dict = {}
    try:
        with db.get_conn() as conn:
            for row in conn.execute("SELECT id, name FROM clip_configs"):
                names[row["id"]] = row["name"]
    except Exception:  # noqa: BLE001
        pass
    per_type: dict = {}
    for v in videos:
        name = names.get(v.clip_config_id)
        if name:
            per_type.setdefault(name, []).append(v.id)
    stats.per_clip_type = dict(sorted(per_type.items(), key=lambda kv: (-len(kv[1]), kv[0].lower())))
    return stats


if __name__ == "__main__":
    import subprocess, tempfile, shutil

    db.init_db()
    tmpdir = Path(tempfile.mkdtemp())
    src = tmpdir / "clip1.mp4"
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i", "testsrc=duration=8:size=320x240:rate=30",
         "-c:v", "libx264", "-g", "30", str(src)],
        capture_output=True, check=True,
    )

    v = add_video(src, title="Nice clutch", description="1v3 ace")
    print("Added:", v)

    add_tag_to_video(v.id, "clutch")
    add_tag_to_video(v.id, "1v3")
    print("Tags:", get_video(v.id).tags)
    print("All known tags:", all_known_tags())

    v = apply_trim(v.id, 1.0, 5.0, frame_perfect=True)
    print("After trim:", v.duration_sec, "has_edit:", v.has_edit)

    v = undo_edit(v.id)
    print("After undo:", v.duration_sec, "has_edit:", v.has_edit)

    print("Filtered by ['clutch']:", [x.title for x in list_videos(tag_filter=["clutch"])])
    print("Filtered by ['clutch','1v3']:", [x.title for x in list_videos(tag_filter=["clutch", "1v3"])])
    print("Filtered by ['nonexistent']:", [x.title for x in list_videos(tag_filter=["nonexistent"])])

    delete_video(v.id)
    print("Deleted OK, remaining videos:", len(list_videos()))


def path_in_library(path) -> bool:
    """True when a video row already has this exact path."""
    with db.get_conn() as conn:
        return conn.execute("SELECT 1 FROM videos WHERE path = ?", (str(path),)).fetchone() is not None
