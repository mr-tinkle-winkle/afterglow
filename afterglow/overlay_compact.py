"""Compact input-overlay pieces, losslessly.

Puppetry renders each overlay piece as all-intra QuickTime RLE (qtrle, ARGB,
every frame a full keyframe). qtrle's real compression is between frames --
it stores only the lines that changed since the previous frame -- so with a
keyframe every frame an overlay that barely changes (a keyboard with one key
lighting up) is stored whole 60 times a second. Re-encoding the SAME codec
with a keyframe every PIECE_GOP frames keeps every pixel, every frame and
every timestamp (checked with a frame-by-frame hash before the original is
replaced) at ~1/40 of the size in tests (a 20 s 520x180 keyboard piece:
71 MB -> 1.7 MB), and it decodes faster. Seeking decodes at most PIECE_GOP-1
extra frames (~0.1 ms each for qtrle).

Used for new captures (after the overlay is in place), re-rendered pieces,
cut pieces (overlay_support.cut_piece) and Settings > Advanced > Compact
Input Overlays (every existing overlay, Edit Backups' too).
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import threading
from pathlib import Path

PIECE_GOP = 60          # 1 s at 60 fps
MANIFEST = "manifest.json"


def _probe(path, entries: str, packets: bool = False) -> str:
    args = ["ffprobe", "-v", "error", "-select_streams", "v:0"]
    args += (["-show_entries", entries, "-of", "csv=p=0"])
    r = subprocess.run(args + [str(path)], capture_output=True, text=True, timeout=120)
    return r.stdout


def codec(path) -> str:
    out = _probe(path, "stream=codec_name").strip().splitlines()
    return out[0] if out else ""


def all_intra(path) -> bool:
    flags = [ln.strip() for ln in _probe(path, "packet=flags").splitlines() if ln.strip()]
    return bool(flags) and all(f.startswith("K") for f in flags)


def needs_compacting(path) -> bool:
    """An all-intra qtrle piece (what Puppetry writes)."""
    return Path(path).is_file() and codec(path) == "qtrle" and all_intra(path)


class Stopped(Exception):
    """A Skip / Stop asked for while ffmpeg was running (it's been killed)."""


def _run(cmd: list, stop=(), timeout: float = 1800) -> tuple:
    """(returncode, stdout) -- ffmpeg that can be cut short: any of the
    threading.Events in `stop` set -> killed, Stopped raised."""
    import time
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                            text=True)
    out: list = []
    reader = threading.Thread(target=lambda: out.append(proc.stdout.read()), daemon=True)
    reader.start()
    end = time.monotonic() + timeout
    while proc.poll() is None:
        if any(e.is_set() for e in stop) or time.monotonic() > end:
            proc.kill()
            proc.wait()
            reader.join(2)
            raise Stopped()
        time.sleep(0.1)
    reader.join(5)
    return proc.returncode, (out[0] if out else "")


def frames_hash(path, stop=()) -> str:
    """Every decoded frame (as RGBA) with its timestamps, hashed."""
    rc, stdout = _run(["ffmpeg", "-v", "error", "-nostdin", "-i", str(path), "-map", "0:v:0", "-f", "framemd5",
                       "-pix_fmt", "rgba", "-"], stop, 600)
    if rc != 0:
        return ""
    lines = [ln for ln in stdout.splitlines() if ln and not ln.startswith("#")]
    return hashlib.md5("\n".join(lines).encode()).hexdigest() if lines else ""


def encode_args() -> list:
    """The compact piece encoding (also used when a piece is cut)."""
    return ["-c:v", "qtrle", "-g", str(PIECE_GOP), "-pix_fmt", "argb"]


def compact_piece(path, stop=()) -> int:
    """Re-encode one piece compactly in place. Returns the bytes saved (0 when
    it's already compact, or the result didn't match exactly -- then the
    original stays). `stop`: Events that cut it short (Skip / Stop: the
    original stays, Stopped is raised)."""
    path = Path(path)
    if not needs_compacting(path):
        return 0
    tmp = path.with_name(f".{path.stem}.compact{path.suffix}")
    try:
        rc, _ = _run(["ffmpeg", "-v", "error", "-nostdin", "-y", "-i", str(path), "-map", "0:v:0",
                      "-map_metadata", "0", *encode_args(), str(tmp)], stop)
        if rc != 0 or not tmp.is_file():
            return 0
        before, after = path.stat().st_size, tmp.stat().st_size
        if after >= before:
            return 0
        h = frames_hash(path, stop)
        if not h or h != frames_hash(tmp, stop):
            return 0                             # not bit-exact: keep the original
        tmp.replace(path)
        return before - after
    except OSError:
        return 0
    finally:
        tmp.unlink(missing_ok=True)


def piece_files(sidecar_dir) -> list:
    d = Path(sidecar_dir)
    try:
        m = json.loads((d / MANIFEST).read_text())
    except (OSError, ValueError):
        return []
    return [d / info["file"] for info in m.get("pieces", {}).values() if info.get("file")]


def compact_sidecar(sidecar_dir) -> int:
    return sum(compact_piece(f) for f in piece_files(sidecar_dir))


def compact_in_background(sidecar_dir) -> None:
    threading.Thread(target=compact_sidecar, args=(sidecar_dir,), daemon=True,
                     name="afterglow-overlay-compact").start()


# ---------------------------------------------------------------- the whole Library
def library_sidecars() -> list:
    """Every overlay folder in the Library: clips' and their Edit Backups'."""
    from . import library, overlay_support
    out = []
    for v in library.list_videos():
        for p in (v.path, v.backup_path):
            if p:
                d = overlay_support.sidecar_dir(p)
                if (d / MANIFEST).is_file():
                    out.append(d)
    return out


def scan() -> tuple:
    """(pieces that can be compacted, their total bytes)."""
    pieces, size = [], 0
    for d in library_sidecars():
        for f in piece_files(d):
            if needs_compacting(f):
                pieces.append(f)
                try:
                    size += f.stat().st_size
                except OSError:
                    pass
    return pieces, size


class Job:
    """Compacts `pieces` on a thread (Settings' button): done / saved / current.
    `skip.set()` gives up on the current piece (it stays as it was), `cancel`
    stops the whole job."""

    def __init__(self, pieces: list):
        self.pieces = list(pieces)
        self.done = 0
        self.saved = 0
        self.skipped = 0
        self.current = ""
        self.finished = False
        self.cancel = threading.Event()
        self.skip = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True, name="afterglow-compact-overlays")

    def start(self) -> "Job":
        self.thread.start()
        return self

    def _run(self) -> None:
        try:
            for f in self.pieces:
                if self.cancel.is_set():
                    break
                self.current = Path(f).parent.name.removesuffix(".input")
                self.skip.clear()
                try:
                    self.saved += compact_piece(f, (self.cancel, self.skip))
                except Stopped:
                    if self.cancel.is_set():
                        break
                    self.skipped += 1
                self.done += 1
        finally:
            self.finished = True


JOB: "Job | None" = None
