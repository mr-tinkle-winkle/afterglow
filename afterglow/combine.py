"""Combine Videos: join clips end to end, in the order they were selected,
into the FIRST clip.

The first clip keeps its Library entry (title, favourite, thumbnail choice,
history) and gets the other clips' filters too; its original goes to Edit
Backups first, so Undo Edits brings it back. The other clips stay unless
"delete the others" is asked for.

When every clip has the same video and audio format (codec, size, frame rate,
pixel format, sample rate, channels -- e.g. clips from the same OBS setup) the
streams are joined as they are: seconds, no quality loss. Otherwise everything
is re-encoded to the first clip's size and frame rate (others are scaled to
fit, with black bars) with OBS's encoder (encoders.py) + AAC; a clip without
sound gets silence.

The first clip's input overlay only covers its own part, so it's kept with
the backup (Undo restores it) and removed from the combined clip.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from pathlib import Path

from . import library, overlay_support, editor as editor_module
from .fileutil import clone_or_copy


class CombineError(Exception):
    pass


def _probe(path) -> dict:
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                        "stream=index,codec_type,codec_name,width,height,r_frame_rate,pix_fmt,"
                        "sample_rate,channels:format=duration", "-of", "json", str(path)],
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise CombineError(f"Can't read {Path(path).name}")
    data = json.loads(r.stdout or "{}")
    v = next((s for s in data.get("streams", []) if s.get("codec_type") == "video"), None)
    a = next((s for s in data.get("streams", []) if s.get("codec_type") == "audio"), None)
    if v is None:
        raise CombineError(f"{Path(path).name} has no video")
    try:
        dur = float(data.get("format", {}).get("duration") or 0)
    except ValueError:
        dur = 0.0
    return {"v": (v.get("codec_name"), v.get("width"), v.get("height"), v.get("r_frame_rate"), v.get("pix_fmt")),
            "a": (a.get("codec_name"), a.get("sample_rate"), a.get("channels")) if a else None,
            "w": int(v.get("width") or 0), "h": int(v.get("height") or 0),
            "fps": v.get("r_frame_rate") or "60/1", "duration": dur}


def can_copy(infos: list) -> bool:
    """Every clip has the same video and audio format: join without re-encoding."""
    return len({(i["v"], i["a"]) for i in infos}) == 1


def _run(args: list) -> bool:
    r = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y", *args],
                       capture_output=True, text=True, stdin=subprocess.DEVNULL)
    return r.returncode == 0


def _muxer_args(dst: Path) -> list:
    return ["-movflags", "+faststart"] if dst.suffix.lower() in (".mp4", ".mov", ".m4v") else []


def combine_files(paths: list, dst: Path) -> str:
    """Join `paths` into `dst`. Returns "copy" (streams joined as they are) or
    "reencode"."""
    paths = [Path(p) for p in paths]
    if len(paths) < 2:
        raise CombineError("Pick at least two clips to combine")
    infos = [_probe(p) for p in paths]
    dst = Path(dst)
    if can_copy(infos):
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as f:
            for p in paths:
                f.write("file '" + str(p).replace("'", "'\\''") + "'\n")
            listing = f.name
        try:
            if _run(["-f", "concat", "-safe", "0", "-i", listing, "-map", "0", "-c", "copy",
                     *_muxer_args(dst), str(dst)]) and dst.is_file():
                return "copy"
        finally:
            Path(listing).unlink(missing_ok=True)
        dst.unlink(missing_ok=True)
    # re-encode to the first clip's size / frame rate
    W, H = infos[0]["w"] or 1920, infos[0]["h"] or 1080
    W, H = W - W % 2, H - H % 2
    fps = infos[0]["fps"]
    any_audio = any(i["a"] for i in infos)
    args, parts = [], []
    for p in paths:
        args += ["-i", str(p)]
    fc = []
    for k, i in enumerate(infos):
        fc.append(f"[{k}:v]scale={W}:{H}:force_original_aspect_ratio=decrease,"
                  f"pad={W}:{H}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={fps},format=yuv420p[v{k}]")
        if any_audio:
            if i["a"]:
                fc.append(f"[{k}:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo[a{k}]")
            else:
                fc.append(f"anullsrc=r=48000:cl=stereo,atrim=duration={max(0.01, i['duration']):.3f},"
                          f"aformat=sample_fmts=fltp:channel_layouts=stereo[a{k}]")
            parts.append(f"[v{k}][a{k}]")
        else:
            parts.append(f"[v{k}]")
    from . import encoders      # OBS's own encoder + rate control
    enc = encoders.ffmpeg_video(16, "veryfast")
    fc.append("".join(parts) + f"concat=n={len(infos)}:v=1:a={1 if any_audio else 0}"
              + ("[vc][a]" if any_audio else "[vc]"))
    fc.append(f"[vc]{enc.vf}[v]" if enc.vf else "[vc]null[v]")
    out = ["-filter_complex", ";".join(fc), "-map", "[v]"]
    if any_audio:
        out += ["-map", "[a]", "-c:a", "aac", "-b:a", "256k"]
    out += [*enc.args, *_muxer_args(dst), str(dst)]
    if _run(enc.pre + args + out) and dst.is_file():
        return "reencode"
    dst.unlink(missing_ok=True)
    raise CombineError("Couldn't combine these clips")


def combine_into_first(video_ids: list, delete_others: bool = False) -> "library.Video":
    """See the module docstring. `video_ids` in the order they were selected."""
    ids = list(dict.fromkeys(video_ids))
    if len(ids) < 2:
        raise CombineError("Pick at least two clips to combine")
    videos = [library.get_video(i) for i in ids]
    for v in videos:
        if not v.path or not Path(v.path).is_file():
            raise CombineError(f"{v.title}: the file is missing")
    first = videos[0]
    fpath = Path(first.path)
    tmp = fpath.with_name(fpath.stem + ".trim_tmp" + fpath.suffix)   # the Library scan skips these
    try:
        combine_files([v.path for v in videos], tmp)
        # the original first clip -> Edit Backups (only on its first edit)
        existing = Path(first.backup_path) if first.backup_path else None
        if first.has_edit and existing and existing.exists():
            backup = existing
            first_edit = False
        else:
            backup = editor_module.backup_path_for(fpath)
            clone_or_copy(fpath, backup)
            first_edit = True
        if overlay_support.has_sidecar(fpath):
            if first_edit:
                overlay_support.backup_sidecar(fpath, backup)
            overlay_support.delete_sidecar(fpath)
        tmp.replace(fpath)
    finally:
        tmp.unlink(missing_ok=True)
    library._discard_advanced_project(first)
    library.record_advanced_edit(first.id, str(backup))
    have = set(library.get_video(first.id).tags)
    for v in videos[1:]:
        for t in v.tags:
            if t not in have:
                library.add_tag_to_video(first.id, t)
                have.add(t)
    if delete_others:
        for v in videos[1:]:
            library.delete_local_copy(v.id) if v.is_uploaded else library.delete_video(v.id)
    return library.get_video(first.id)
