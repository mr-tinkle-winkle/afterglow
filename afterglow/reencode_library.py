"""Settings > Advanced > Re-encode Library: turn the Library's clips that aren't
in OBS's codec (H.264 ones made while afterglow re-encoded everything as H.264,
old MPEG-4 / AVI imports...) into OBS's codec (afterglow/encoders.py), smaller.

Only offered when it applies: OBS's codec isn't H.264 ("Same as OBS" is on)
and some clips use another codec. The bitrate is OBS's, but at most 60 % of
the clip's own (encoders.SHRINK), and a result that isn't smaller is thrown
away. Each clip is replaced in place (same Library
entry, filters, overlay, date); the new file must come out the same length
or the original is kept. Audio and other streams are copied. Edit Backups
are left as they are.
"""
from __future__ import annotations

import shutil
import subprocess
import threading
from pathlib import Path

from . import library, encoders

CODEC_NAMES = {"h264": "H.264", "hevc": "HEVC", "av1": "AV1"}


def video_codec(path) -> str:
    """The first video stream's codec ("h264", "av1", "hevc"...)."""
    try:
        r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                            "stream=codec_name", "-of", "csv=p=0", str(path)], capture_output=True, text=True, timeout=20)
        return r.stdout.strip().splitlines()[0] if r.stdout.strip() else ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


def target_codec(settings=None) -> str:
    """The codec the Library would be re-encoded to: OBS's when it isn't H.264
    ("Same as OBS"), H.264 when Re-encode With is H.264 (x264) -- back to the
    old, smoother-to-play clips. "" = nothing to offer (OBS records H.264)."""
    if encoders._mode(settings) == "x264":
        return "h264"
    v = encoders.ffmpeg_video(settings=settings)
    return "" if v.codec == "h264" else v.codec


def candidates(settings=None) -> tuple:
    """(target codec, [(video_id, path, size), ...]) -- the H.264 clips to
    re-encode; an empty list when there's nothing to do."""
    target = target_codec(settings)
    if not target:
        return "", []
    out = []
    for v in library.list_videos():
        p = Path(v.path) if v.path else None
        if p is None or getattr(v, "local_deleted", False) or not p.is_file():
            continue
        c = video_codec(p)
        if c and c != target:
            try:
                out.append((v.id, str(p), p.stat().st_size))
            except OSError:
                pass
    return target, out


def _duration(path) -> float:
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                       capture_output=True, text=True)
    try:
        return float(r.stdout.strip())
    except ValueError:
        return 0.0


def reencode_clip(video_id: int, cancel: "threading.Event | None" = None,
                  skip: "threading.Event | None" = None) -> bool:
    """Re-encode one clip's video with OBS's encoder, in place. False if it
    was skipped (not H.264 any more, cancelled, or the result didn't check out)."""
    v = library.get_video(video_id)
    src = Path(v.path)
    target = target_codec()
    if not src.is_file() or not target or video_codec(src) == target:
        return False
    if target == "h264":
        enc = encoders.ffmpeg_video()          # back to H.264 (x264 CRF 18): bigger, by choice
    else:
        # OBS's bitrate, but never more than SHRINK x the clip's own: always smaller
        cap = int(encoders.video_bitrate_k(src) * encoders.SHRINK)
        enc = encoders.ffmpeg_video(max_bitrate_k=cap if cap > 0 else 0)
    tmp = src.with_name(src.stem + ".trim_tmp" + src.suffix)      # skipped by the Library scan
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-nostdin", *enc.pre, "-i", str(src),
           "-map", "0:v:0", "-map", "0:a?", *(["-vf", enc.vf] if enc.vf else []), *enc.args, "-c:a", "copy"]
    if src.suffix.lower() in (".mp4", ".mov", ".m4v"):
        cmd += ["-movflags", "+faststart"]
    cmd.append(str(tmp))
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        while proc.poll() is None:
            if (cancel is not None and cancel.wait(0.2)) or (skip is not None and skip.is_set()):
                proc.kill()
                proc.wait()
                return False
        if proc.returncode != 0 or not tmp.is_file():
            return False
        if abs(_duration(tmp) - _duration(src)) > 0.25:
            return False                              # something's off: keep the original
        if target != "h264" and tmp.stat().st_size >= src.stat().st_size:
            return False                              # not smaller: keep the original
        try:
            shutil.copystat(src, tmp)                 # keep the clip's date
        except OSError:
            pass
        tmp.replace(src)
        return True
    finally:
        tmp.unlink(missing_ok=True)


class Job:
    """Re-encodes `ids` on a thread; `done`, `failed`, `current` for progress."""

    def __init__(self, ids: list):
        self.ids = list(ids)
        self.done = 0
        self.failed: list = []
        self.current = ""
        self.finished = False
        self.cancel = threading.Event()
        self.skip = threading.Event()       # give up on the current clip (it keeps its original)
        self.skipped = 0
        self.thread = threading.Thread(target=self._run, daemon=True, name="afterglow-reencode-library")

    def start(self) -> "Job":
        self.thread.start()
        return self

    def _run(self) -> None:
        try:
            for vid in self.ids:
                if self.cancel.is_set():
                    break
                self.skip.clear()
                try:
                    self.current = library.get_video(vid).title
                    ok = reencode_clip(vid, self.cancel, self.skip)
                except Exception:  # noqa: BLE001
                    ok = False
                if self.cancel.is_set():
                    break
                if self.skip.is_set():
                    self.skipped += 1
                    continue
                if ok:
                    self.done += 1
                else:
                    self.failed.append(vid)
        finally:
            self.finished = True


JOB: "Job | None" = None          # the running one (survives Settings being closed)
