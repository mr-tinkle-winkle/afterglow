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
print("ALL PASS" if not fails else f"{len(fails)} FAIL")
sys.exit(1 if fails else 0)
