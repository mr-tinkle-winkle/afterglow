"""
Editor playback of a sped-up clip: never stalls (decode budget + seeking to a
later keyframe instead of decoding every frame in between), and still gives
exact frames when not playing (scrubbing, export).

    DISPLAY=:99 QT_QPA_PLATFORM=xcb python3 tests/test_speed_playback.py
"""
import os, sys, tempfile, subprocess, time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from PySide6.QtWidgets import QApplication
app = QApplication([])
from afterglow.nle import save, render, media

fails = []


def check(c, m):
    print(("PASS " if c else "FAIL ") + m)
    if not c:
        fails.append(m)


d = tempfile.mkdtemp()
clip = os.path.join(d, "c.mp4")
subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=1920x1080:r=60:d=12",
                "-c:v", "libx264", "-preset", "ultrafast", "-g", "120", "-bf", "0", clip], check=True)

# exact frames: sequential and jumping, budget or not, land on the right frame
src = media.VideoSource(clip)
for t in (0.0, 0.5, 0.52, 3.9, 4.05, 7.3, 1.0):
    f = src.frame_at(t)
    ft = src._t(f)
    if not (ft <= t + 1e-4 and t - ft < 1 / 60 + 1e-4):
        check(False, f"exact frame at {t} (got {ft})")
check(not [f for f in fails if f.startswith("exact")], "exact frames when not playing")
time.sleep(0.5)
check(src._keys is not None and len(src._keys) >= 5, f"keyframe index built ({src._keys})")
src.close()

p = save.new_project_for_file(clip)
for seg in p.all_segments():
    for part in seg.parts:
        part.speed = 4.0
r = render.Renderer(p)
r.decode_budget = 0.022
t0 = time.perf_counter(); worst = 0.0; n = 0
while True:
    t = time.perf_counter() - t0
    if t >= p.duration:
        break
    a = time.perf_counter(); r.frame(t, 640, 360); dt = time.perf_counter() - a
    worst = max(worst, dt); n += 1
    time.sleep(max(0.0, 0.016 - dt))
fps = n / (time.perf_counter() - t0)
check(worst < 0.25, f"4x playback: no frame takes long ({worst * 1000:.0f} ms worst)")
check(fps > 8, f"...and it keeps moving ({fps:.1f} fps)")
r.decode_budget = None
f_img = r.frame(1.234, 640, 360)
check(not f_img.isNull(), "exact frame again when stopped")
r.close()

# speed proxies: a sped-up copy made once, read while playing; never for export / paused
from afterglow.nle import speed_proxy
speed_proxy.CACHE_DIR = __import__("pathlib").Path(d) / "proxies"
part = next(iter(p.all_segments())).parts[0]
r = render.Renderer(p)
r.frame(1.0, 640, 360)
check(not speed_proxy.CACHE_DIR.exists() or not list(speed_proxy.CACHE_DIR.glob("*.mp4")),
      "an export / plain Renderer makes no proxy")
r.speed_proxies = True
r.frame(1.0, 640, 360)                       # asks for it
end = time.time() + 120
while speed_proxy.lookup(part) is None and time.time() < end:
    time.sleep(0.2)
proxy = speed_proxy.lookup(part)
check(proxy is not None and os.path.getsize(proxy) > 0, "the sped-up copy is made in the background")
src = media.VideoSource(proxy)
import av
with av.open(proxy) as _c:
    _pd = float(_c.duration / av.time_base)
check(abs(_pd - part.duration) < 0.15, f"...as long as the part plays ({_pd:.2f} vs {part.duration:.2f})")
check(src.height <= speed_proxy.PROXY_HEIGHT, "...at preview size")
src.close()
check(r.frame(1.0, 640, 360) is not None and (proxy not in r._video), "paused: still the original")
r.decode_budget = 0.022
r.frame(1.0, 640, 360)
check(proxy in r._video, "playing: frames come from the copy")
t0 = time.perf_counter(); worst = 0.0; n = 0
while time.perf_counter() - t0 < min(2.5, p.duration):
    t = time.perf_counter() - t0
    a = time.perf_counter(); r.frame(t, 640, 360); dt = time.perf_counter() - a
    worst = max(worst, dt); n += 1
    time.sleep(max(0.0, 0.016 - dt))
check(worst < 0.1, f"...smoothly ({n / 2.5:.0f} fps, {worst * 1000:.0f} ms worst)")
# the frame drawn while playing matches the original's (same moment, smaller picture)
from PySide6.QtGui import QImage
r.decode_budget = 0.022
a_img = r.frame(1.5, 320, 180).convertToFormat(QImage.Format_RGB888)
r.decode_budget = None
b_img = r.frame(1.5, 320, 180).convertToFormat(QImage.Format_RGB888)
import numpy as np
def arr(img):
    ptr = img.constBits(); return np.frombuffer(ptr, np.uint8, img.sizeInBytes()).reshape(img.height(), img.bytesPerLine())[:, :img.width() * 3].astype(int)
diff = np.abs(arr(a_img) - arr(b_img)).mean()
check(diff < 12, f"...showing the same moment as the original ({diff:.1f} mean diff)")
r.close()
check(speed_proxy.clear() >= 1, "Clear Edit Backups also clears the copies")

# sped-up audio: only the samples a chunk needs (np.interp over the whole track per chunk
# took longer than the audio it made)
aclip = os.path.join(d, "a.mp4")
subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=60",
                "-f", "lavfi", "-i", "sine=f=440:d=60", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac",
                "-shortest", aclip], check=True)
import numpy as np
pa = save.new_project_for_file(aclip)
for seg in pa.all_segments():
    for part in seg.parts:
        part.speed = 5.0
ra = render.Renderer(pa)
ra.audio(0.0, 1024)
ts = []
for i in range(30):
    a = time.perf_counter(); chunk = ra.audio(1.0 + i * 1024 / render.RATE, 1024); ts.append(time.perf_counter() - a)
check(max(ts) < 0.005, f"5x audio: a chunk takes {max(ts) * 1000:.2f} ms (21 ms of sound)")
data = render.media.load_audio(aclip)
part = next(iter(pa.all_segments())).parts[0]
t0_ = 2.0
local = t0_ + np.arange(1024) / render.RATE
idx = (part.src_in + local * 5.0) * render.RATE
ref = np.stack([np.interp(idx, np.arange(data.shape[0]), data[:, c]) for c in range(2)], axis=1)
got = ra.audio(t0_, 1024)
check(np.abs(got - ref * part.gain).max() < 1e-3, "...and it's the same sound as before")
ra.close()
print("ALL PASS" if not fails else f"{len(fails)} FAIL")
sys.exit(1 if fails else 0)
