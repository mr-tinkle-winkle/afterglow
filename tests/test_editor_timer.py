"""Advanced Editor Timer: a text element that counts from its Start keyframe
(or its own start) to its End keyframe, then holds the final time; formats,
"{t}" templates, a starting value; the Properties buttons; it renders."""
import os, sys, tempfile, subprocess, time
HOME = tempfile.mkdtemp(prefix="timer_home_")
os.environ["HOME"] = HOME
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from afterglow import db, config
db.init_db()
CLIPS = config.load().clips_path(); CLIPS.mkdir(parents=True, exist_ok=True)
subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "color=c=gray:s=640x360:r=30:d=12",
                "-c:v", "libx264", "-preset", "ultrafast", str(CLIPS / "clip.mp4")], check=True)
from PySide6.QtWidgets import QApplication
app = QApplication([])
from afterglow import library
from afterglow.nle import render as R
from afterglow.nle.model import TextStyle, Segment, Keyframe

fails = []


def check(c, m):
    print(("PASS " if c else "FAIL ") + m)
    if not c:
        fails.append(m)


def pump(s):
    e = time.perf_counter() + s
    while time.perf_counter() < e:
        app.processEvents(); time.sleep(0.003)


check(R.format_timer(75.678) == "1:15.67" and R.format_timer(5.0, "m:ss") == "0:05"
      and R.format_timer(3725, "h:mm:ss") == "1:02:05" and R.format_timer(9.99, "s.cc") == "9.99"
      and R.format_timer(61.25, "m:ss.s") == "1:01.2", "formats")
st = TextStyle(text="{t}", timer=True)
seg = Segment()
check(R.timer_text(seg, st, 3.5) == "0:03.50", "no keyframes: counts from the element's start")
seg.keyframes = {"timer_start": [Keyframe(2.0, 0.0)], "timer_end": [Keyframe(6.0, 0.0)]}
check(R.timer_text(seg, st, 1.0) == "0:00.00", "before the Start keyframe: 0")
check(R.timer_text(seg, st, 4.25) == "0:02.25", "counting from the Start keyframe")
check(R.timer_text(seg, st, 9.0) == "0:04.00" and R.timer_text(seg, st, 6.0) == "0:04.00",
      "after the End keyframe: the final time stays")
st2 = TextStyle(text="Time: {t}!", timer=True, timer_format="m:ss", timer_from=60)
check(R.timer_text(seg, st2, 5.0) == "Time: 1:03!", "a {t} template and a starting value")
check(R.timer_text(seg, TextStyle(text="Lap", timer=True), 5.0) == "0:03.00", "no {t}: just the time")

# ---- in the Editor
library.scan_and_ingest_new_videos()
from afterglow.gui.main_window import MainWindow
w = MainWindow(); w.resize(1600, 1000); w.show(); pump(1.5)
w._open_in_editor(library.list_videos()[0].id); pump(1.0)
page = w.editor_page; ctl = page.ctl
ctl.set_playhead(1.0)
s = ctl.add_text("Timer"); pump(0.5)
check(s is not None and s.parts[0].text.timer and s.name == "Timer", "Add Text > Timer makes a timer element")
props = page.properties
check(props._fields["timer"].isChecked() and props._fields["timer_end_btn"].isEnabled(), "Properties: its Timer box")
ctl.set_playhead(2.0); pump(0.2)
props._fields["timer_start_btn"].click(); pump(0.2)
ctl.set_playhead(4.5); pump(0.2)
props._fields["timer_end_btn"].click(); pump(0.2)
_, s2 = ctl.project.find_segment(s.id)
check(abs(s2.keyframes["timer_start"][0].t - 1.0) < 1e-6 and abs(s2.keyframes["timer_end"][0].t - 3.5) < 1e-6,
      f"Start Here / End Here: keyframes at the playhead ({ {k: [x.t for x in v] for k, v in s2.keyframes.items()} })")
check("ends at 3.50" in props._fields["timer_info"].text(), f"...and it says so ({props._fields['timer_info'].text()})")
props._fields["timer_end_btn"].click(); pump(0.2)
_, s2 = ctl.project.find_segment(s.id)
check(len(s2.keyframes["timer_end"]) == 1, "one End keyframe (a second press moves it)")
before = {k: [x.t for x in v] for k, v in s2.keyframes.items()}
ctl.undo(); pump(0.2)
_, s2 = ctl.project.find_segment(s.id)
after = {k: [x.t for x in v] for k, v in s2.keyframes.items()}
check(after != before or "timer_end" not in after, "undoable")
ctl.redo(); pump(0.2)
# rendering: the pixels differ between two counting times, and not after the end
ctl.set_playhead(2.5); pump(0.3)
r = R.Renderer(ctl.project)
a, b = r.frame(2.5, 640, 360), r.frame(3.5, 640, 360)
c, d = r.frame(5.0, 640, 360), r.frame(5.9, 640, 360)
import hashlib
hs = [hashlib.md5(bytes(x.constBits())).hexdigest()[:8] for x in (a, b, c, d)]
check(hs[0] != hs[1] and hs[2] == hs[3], "renders: changes while counting, frozen after the End")
props._fields["timer_clear_btn"].click(); pump(0.2)
_, s2 = ctl.project.find_segment(s.id)
check(not any(k.startswith("timer_") for k in s2.keyframes), "Clear removes both")
print("ALL PASS" if not fails else f"{len(fails)} FAIL")
sys.exit(1 if fails else 0)
