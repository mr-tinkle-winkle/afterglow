"""Convert a clip to another container (MKV / MP4).

The streams are copied, not re-encoded (a remux: seconds, no quality loss).
Only when the new container can't hold a stream as it is does the audio, then
the video, get re-encoded (AAC / OBS's encoder, encoders.py), so a conversion always finishes.

Two modes:
  replace   -- the clip itself becomes the new file (same Library entry, filters,
               favourite, overlay, edit history); the old file is deleted
  duplicate -- a converted copy next to it, added to the Library as its own clip
               with the same title, description, filters and favourite

Quick Convert (the card menu) uses Settings > General's Quick Convert format and
mode (MKV, replace by default).
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

from . import library, overlay_support

FORMATS = {"mkv": "MKV", "mp4": "MP4"}
_MUXER = {"mkv": "matroska", "mp4": "mp4"}
MODES = {"replace": "Replace the Clip", "duplicate": "Make a Copy"}


class ConvertError(Exception):
    pass


def _ffmpeg(args: list) -> bool:
    try:
        r = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y", *args],
                           capture_output=True, text=True, stdin=subprocess.DEVNULL)
    except OSError as e:
        raise ConvertError(f"ffmpeg isn't available: {e}") from e
    return r.returncode == 0


def convert_file(src, dst, fmt: str, smaller: bool = False) -> str:
    """src -> dst in `fmt`. Returns how: "remux", "audio" (audio re-encoded) or
    "reencode" (everything re-encoded). Raises ConvertError if all fail.
    smaller: re-encode the video with OBS's encoder at OBS's bitrate, but at
    most encoders.SHRINK x the source's (audio copied when the format can)."""
    fmt = fmt.lower()
    if fmt not in FORMATS:
        raise ConvertError(f"Unknown format: {fmt}")
    src, dst = str(src), str(dst)
    out = ["-f", _MUXER[fmt]]
    if fmt == "mp4":
        maps = ["-map", "0:v?", "-map", "0:a?"]         # MP4 can't carry most subtitle/data streams
        out = ["-movflags", "+faststart", *out]
    else:
        maps = ["-map", "0"]
    from . import encoders      # OBS's own encoder + rate control
    if smaller:
        cap = int(encoders.video_bitrate_k(src) * encoders.SHRINK)
        enc = encoders.ffmpeg_video(18, "veryfast", max_bitrate_k=cap if cap > 0 else 0)
        vf = ["-vf", enc.vf] if enc.vf else []
        for how, audio in (("reencode", ["-c:a", "copy"]), ("reencode", ["-c:a", "aac", "-b:a", "256k"])):
            sub = ["-c:s", "copy"] if fmt == "mkv" else []
            if _ffmpeg([*enc.pre, "-i", src, *maps, *vf, *enc.args, *audio, *sub, *out, dst]) \
                    and Path(dst).is_file() and Path(dst).stat().st_size > 0:
                return how
            Path(dst).unlink(missing_ok=True)
        raise ConvertError(f"Couldn't re-encode {Path(src).name}")
    tries = [
        ("remux", [*maps, "-c", "copy"]),
        ("audio", [*maps, "-c:v", "copy", "-c:a", "aac", "-b:a", "256k", "-c:s", "copy"] if fmt == "mkv"
         else [*maps, "-c:v", "copy", "-c:a", "aac", "-b:a", "256k"]),
    ]
    enc = encoders.ffmpeg_video(16, "veryfast")
    tries.append(("reencode", [*maps, *(["-vf", enc.vf] if enc.vf else []), *enc.args,
                               "-c:a", "aac", "-b:a", "256k"]))
    for how, args in tries:
        pre = enc.pre if how == "reencode" else []
        if _ffmpeg([*pre, "-i", src, *args, *out, dst]) and Path(dst).is_file() and Path(dst).stat().st_size > 0:
            return how
        Path(dst).unlink(missing_ok=True)
    raise ConvertError(f"Couldn't convert {Path(src).name} to {FORMATS[fmt]}")


def _target(src: Path, fmt: str, duplicate: bool) -> Path:
    if duplicate or src.suffix.lower() == f".{fmt}":
        return library._unique_path(src.parent, src.stem, f".{fmt}")
    dst = src.with_suffix(f".{fmt}")
    if dst.exists():
        return library._unique_path(src.parent, src.stem, f".{fmt}")
    return dst


def convert_clip(video_id: int, fmt: str, mode: str = "replace", smaller: bool = False) -> "library.Video":
    """Convert one Library clip (see the module docstring). Returns the clip
    that holds the result (the same one for replace, the new one for duplicate).
    Replacing a clip that's already `fmt` does nothing -- unless `smaller`
    (Smaller File: re-encoded, kept only if it really is smaller)."""
    fmt = fmt.lower()
    v = library.get_video(video_id)
    src = Path(v.path)
    if not src.is_file():
        raise ConvertError(f"{v.title}: the file is missing")
    duplicate = mode == "duplicate"
    same = src.suffix.lower() == f".{fmt}"
    if not duplicate and same and not smaller:
        return v
    dst = src if (same and not duplicate) else _target(src, fmt, duplicate)
    # a name the Library scan skips while it's being written
    tmp = dst.with_name(f"{dst.stem}.convert.render_tmp{dst.suffix}")
    # until the new file is handed to its clip (Replace) or added as one (Copy),
    # the Library scan (here or in the daemon) must not ingest it on its own
    marker = dst.with_name(dst.name + ".converting")
    marker.touch()
    try:
        try:
            convert_file(src, tmp, fmt, smaller=smaller)
            if smaller and tmp.stat().st_size >= src.stat().st_size:
                raise ConvertError(f"{v.title}: re-encoding wouldn't make it smaller (kept as it is)")
            if dst == src:                          # same file, smaller: swap in place
                try:
                    shutil.copystat(src, tmp)
                except OSError:
                    pass
                os.replace(tmp, src)
                return library.get_video(v.id)
            os.replace(tmp, dst)
        finally:
            tmp.unlink(missing_ok=True)
        return _finish(v, src, dst, duplicate)
    finally:
        marker.unlink(missing_ok=True)


def _finish(v, src: Path, dst: Path, duplicate: bool) -> "library.Video":
    try:
        shutil.copystat(src, dst)                     # keep the clip's date
    except OSError:
        pass
    if duplicate:
        new = library.add_video(dst, v.title, v.description or "", created_at=v.created_at)
        for t in v.tags:
            library.add_tag_to_video(new.id, t)
        if v.favorite:
            library.set_favorite(new.id, True)
        if v.has_edit:
            library.mark_as_edited(new.id)
        overlay_support.copy_sidecar(src, dst)
        return library.get_video(new.id)
    library.set_video_path(v.id, dst)
    overlay_support.move_sidecar(src, dst)
    src.unlink(missing_ok=True)
    return library.get_video(v.id)


def convert_clips(video_ids, fmt: str, mode: str = "replace", smaller: bool = False) -> tuple:
    """Several clips: (converted Videos, [(title, error), ...])."""
    done, failed = [], []
    for vid in video_ids:
        try:
            done.append(convert_clip(vid, fmt, mode, smaller))
        except Exception as e:  # noqa: BLE001 -- keep going with the rest
            try:
                title = library.get_video(vid).title
            except Exception:  # noqa: BLE001
                title = str(vid)
            failed.append((title, str(e)))
    return done, failed
