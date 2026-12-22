"""
Speed proxies: sped-up preview copies of sped-up parts, for Editor playback.

Decoding a 1440p120 clip at 5x in real time means 600 source frames a second,
more than a desktop decodes while also drawing the editor. So when a part plays
faster than SPEED_MIN, ffmpeg renders that part's source range once, in the
background, already sped up (`setpts`), at preview size (≤ PROXY_HEIGHT) and
PROXY_FPS, with frequent keyframes. Playback then reads one ordinary frame per
tick from the proxy. The original file is untouched: export, scrubbing and the
paused frame still come from it (Renderer.speed_proxies / decode_budget, see
nle/render.py).

Proxies live in ~/.cache/afterglow/speed_proxies, named by the source (path,
size, mtime), the range and the speed, so an edit makes a new one and an undo
finds the old one again. The cache is trimmed to MAX_FILES / MAX_BYTES.
"""
from __future__ import annotations

import hashlib
import os
import subprocess
import threading
from pathlib import Path

CACHE_DIR = Path.home() / ".cache" / "afterglow" / "speed_proxies"
SPEED_MIN = 1.25          # parts at least this fast get a proxy
PROXY_HEIGHT = 1080
PROXY_FPS = 60
MAX_FILES = 60
MAX_BYTES = 6 * 1024 ** 3

_lock = threading.Lock()
_ready: dict = {}         # key -> path (exists)
_building: set = set()    # keys being made
_failed: set = set()      # keys ffmpeg couldn't make (not retried this run)
_queue: list = []         # (key, source, src_in, src_out, speed) waiting
_worker: "threading.Thread | None" = None
_listeners: list = []     # callables(key) told when a proxy is ready


def wanted(part) -> bool:
    return (getattr(part, "has_video", True) and part.source and part.speed >= SPEED_MIN - 1e-6
            and part.src_out - part.src_in > 0.05)


def _key(part) -> "str | None":
    try:
        st = os.stat(part.source)
    except OSError:
        return None
    raw = f"{os.path.abspath(part.source)}|{st.st_size}|{st.st_mtime_ns}|{part.src_in:.4f}|{part.src_out:.4f}|{part.speed:.4f}"
    return hashlib.sha1(raw.encode()).hexdigest()[:20]


def _path(key: str) -> Path:
    return CACHE_DIR / f"{key}.mp4"


def lookup(part) -> "str | None":
    """The proxy for `part` if it's ready; otherwise starts making it (in the
    background) and returns None -- the caller shows the original meanwhile."""
    if not wanted(part):
        return None
    key = _key(part)
    if key is None:
        return None
    with _lock:
        p = _ready.get(key)
        if p is not None:
            return p
        if key in _building or key in _failed:
            return None
    path = _path(key)
    if path.exists() and path.stat().st_size > 0:
        with _lock:
            _ready[key] = str(path)
        return str(path)
    _enqueue(key, part)
    return None


def proxy_time(part, source_t: float) -> float:
    """Where source time `source_t` of `part` is in its proxy."""
    return max(0.0, (source_t - part.src_in) / part.speed)


def add_listener(fn) -> None:
    with _lock:
        if fn not in _listeners:
            _listeners.append(fn)


def remove_listener(fn) -> None:
    with _lock:
        if fn in _listeners:
            _listeners.remove(fn)


def pending() -> int:
    with _lock:
        return len(_building)


def _enqueue(key: str, part) -> None:
    global _worker
    with _lock:
        if key in _building:
            return
        _building.add(key)
        _queue.append((key, part.source, float(part.src_in), float(part.src_out), float(part.speed)))
        if _worker is None or not _worker.is_alive():
            _worker = threading.Thread(target=_work, daemon=True, name="speed-proxies")
            _worker.start()


def _work() -> None:
    while True:
        with _lock:
            if not _queue:
                return
            job = _queue.pop(0)
        key = job[0]
        ok = _build(*job)
        with _lock:
            _building.discard(key)
            if ok:
                _ready[key] = str(_path(key))
            else:
                _failed.add(key)
            listeners = list(_listeners)
        if ok:
            for fn in listeners:
                try:
                    fn(key)
                except Exception:  # noqa: BLE001
                    pass


def command(source: str, src_in: float, src_out: float, speed: float, out: str, hw: bool = False) -> list:
    vf = (f"setpts=(PTS-STARTPTS)/{speed:.6f},fps={PROXY_FPS},"
          f"scale=-2:'min({PROXY_HEIGHT},ih)':flags=fast_bilinear")
    # hw: decode on the GPU if there is one (-hwaccel auto; frames come back to
    # system memory for the filters) -- most of the time goes into decoding
    # every source frame of a high-fps clip
    return ["ffmpeg", "-y", "-v", "error", "-nostdin", *(["-hwaccel", "auto"] if hw else []),
            "-ss", f"{src_in:.6f}", "-to", f"{src_out:.6f}", "-i", source,
            "-an", "-sn", "-dn", "-vf", vf,
            "-c:v", "libx264", "-preset", "ultrafast", "-tune", "fastdecode", "-crf", "22",
            "-g", str(PROXY_FPS // 2), "-bf", "0", "-pix_fmt", "yuv420p", "-movflags", "+faststart",
            "-f", "mp4", out]


def _build(key: str, source: str, src_in: float, src_out: float, speed: float) -> bool:
    try:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        final = _path(key)
        tmp = final.with_suffix(".part.mp4")
        r = None
        for hw in (True, False):                 # GPU decode first, plain software if that fails
            r = subprocess.run(command(source, src_in, src_out, speed, str(tmp), hw=hw),
                               stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=1800)
            if r.returncode == 0 and tmp.exists() and tmp.stat().st_size > 0:
                break
            tmp.unlink(missing_ok=True)
        if r is None or r.returncode != 0 or not tmp.exists() or tmp.stat().st_size == 0:
            tmp.unlink(missing_ok=True)
            return False
        os.replace(tmp, final)
        _trim()
        return True
    except Exception:  # noqa: BLE001
        return False


def _trim() -> None:
    try:
        files = sorted((p for p in CACHE_DIR.glob("*.mp4") if not p.name.endswith(".part.mp4")),
                       key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        return
    total = 0
    for i, p in enumerate(files):
        try:
            size = p.stat().st_size
        except OSError:
            continue
        total += size
        if i >= MAX_FILES or total > MAX_BYTES:
            try:
                p.unlink()
            except OSError:
                pass
            with _lock:
                for k, v in list(_ready.items()):
                    if v == str(p):
                        del _ready[k]


def clear() -> int:
    """Delete every proxy (Settings > Advanced > Clear Edit Backups also calls this)."""
    n = 0
    with _lock:
        _ready.clear()
    for p in CACHE_DIR.glob("*.mp4"):
        try:
            p.unlink()
            n += 1
        except OSError:
            pass
    return n
