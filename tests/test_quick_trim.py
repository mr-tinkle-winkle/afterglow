"""
Quick Trim (afterglow/quick_trim.py + the previewer's trim bar): middle-drag
flips a range, middle-tap flips a section (melding it), right-drag moves the
nearest edge, Ctrl+Z / Ctrl+Y, Skip Cuts, saving several sections (frame-exact,
sound fades at the joins, input overlay follows) and handing unsaved sections
to the Advanced Editor.

    DISPLAY=:99 QT_QPA_PLATFORM=xcb python3 tests/test_quick_trim.py
"""
import os, sys, tempfile, subprocess, time
from pathlib import Path
HOME = tempfile.mkdtemp(prefix="quicktrim_home_")
os.environ["HOME"] = HOME
os.environ["XDG_CONFIG_HOME"] = str(Path(HOME) / ".config")
os.environ["XDG_DATA_HOME"] = str(Path(HOME) / ".local" / "share")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from PySide6.QtWidgets import QApplication
app = QApplication([])
from afterglow import db, config, library, quick_trim as q

fails = []


def check(c, m):
    print(("PASS " if c else "FAIL ") + m)
    if not c:
        fails.append(m)


def pump(s=0.2):
    end = time.perf_counter() + s
    while time.perf_counter() < end:
        app.processEvents()
        time.sleep(0.005)


# ---------------------------------------------------------------- the section logic
D = 10.0
k = q.invert_range([(0, D)], 3, 5, D)
check(k == [(0, 3), (5, 10)], f"middle-drag over footage cuts it ({k})")
k = q.invert_range(k, 4, 7, D)
check(k == [(0, 3), (4, 5), (7, 10)], f"...a drag over a mix: cut restored, kept cut ({k})")
k = q.invert_section(k, 6, D)
check(k == [(0, 3), (4, 10)], f"middle-tap on an 'off' between two 'on's melds them ({k})")
k = q.invert_section([(0, 2), (4, 6), (8, 10)], 3, D)
check(k == [(0, 6), (8, 10)], "on|off|on|off|on, tap the first off -> one long on, then off, on")
check(q.invert_section([(0, 2), (4, 6), (8, 10)], 5, D) == [(0, 2), (8, 10)], "tap an 'on': it's cut, melding the offs")
check(q.invert_range([(0, D)], 0, D, D) == [(0, D)], "cutting everything isn't allowed (nothing left)")
check(q.normalize([(0, 3), (3.01, 6)], D) == [(0, 6)], "a sliver of a cut melds away")
check(q.normalize([(0, 0.02), (1, 4)], D) == [(1, 4)], "a sliver of a kept bit disappears")
check(q.move_edge([(0, 3), (5, 10)], 1, 4.0, D) == [(0, 4.0), (5, 10)], "an edge moves")
check(q.move_edge([(0, 3), (5, 10)], 1, 9.0, D) == [(0, 5), (5, 10)], "...but not past its neighbour")
check(q.nearest_edge([(0, 3), (5, 10)], 4.4, D) == 2, "the nearest edge")
# right-click: the side of the playhead decides, not the half of the clip
check(q.grab_edge([(0, 10)], 6.0, 8.0, D) == 0, "left of the playhead (past the middle) pulls the start in")
check(q.grab_edge([(0, 10)], 4.0, 2.0, D) == 1, "right of the playhead (before the middle) pulls the end in")
check(q.grab_edge([(0, 4), (6, 10)], 7.0, 8.0, D) == 2 and q.grab_edge([(0, 4), (6, 10)], 9.0, 8.0, D) == 3,
      "inside a section: that section's edge on the click's side of the playhead")
check(q.grab_edge([(0, 4), (6, 10)], 3.0, 8.0, D) == 0, "playhead past the section: its start (playhead held inside it)")
check(q.grab_edge([(2, 8)], 1.0, 5.0, D) == 0 and q.grab_edge([(2, 8)], 9.0, 5.0, D) == 1, "outside the clip's sections: that outer edge")
check(q.grab_edge([(0, 10)], 9.9, 2.0, D, near=0.2) == 1 and q.grab_edge([(0, 10)], 0.1, 8.0, D, near=0.2) == 0,
      "right on a handle: that handle")

# ---------------------------------------------------------------- the trim bar
db.init_db()
CLIPS = config.load().clips_path(); CLIPS.mkdir(parents=True, exist_ok=True)
# 8 s, a frame counter you can read back: each second a different colour; a tone
subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=8",
                "-f", "lavfi", "-i", "sine=f=440:r=48000:d=8", "-c:v", "libx264", "-preset", "ultrafast", "-g", "30",
                "-c:a", "aac", "-shortest", str(CLIPS / "a.mp4")], check=True)
library.scan_and_ingest_new_videos()
v = library.list_videos()[0]
from afterglow.gui.preview_trim_bar import PreviewTrimBar
bar = PreviewTrimBar()
bar.resize(816, 40)
bar.set_duration(8.0)
x = lambda t: bar._time_to_x(t)
check(bar.keeps() == [(0.0, 8.0)] and bar.is_whole(), "a new clip: one whole section")
bar.middle_release(x(2.0), x(3.0))
check(bar.keeps() == [(0.0, 2.0), (3.0, 8.0)] or all(abs(a - b) < 0.02 for p, r in zip(bar.keeps(), [(0, 2), (3, 8)]) for a, b in zip(p, r)),
      f"bar: middle-drag cuts 2-3 ({bar.keeps()})")
bar.middle_release(x(5.0), x(6.0))
check(len(bar.keeps()) == 3, f"...and 5-6 ({bar.keeps()})")
bar.middle_release(x(2.5), x(2.5))
check(len(bar.keeps()) == 2 and abs(bar.keeps()[0][1] - 5.0) < 0.02, f"bar: middle-tap restores 2-3 and melds ({bar.keeps()})")
check(bar.undo() and len(bar.keeps()) == 3, "Ctrl+Z: back to three sections")
check(bar.redo() and len(bar.keeps()) == 2, "Ctrl+Y: and forward again")
check(bar.undo() and bar.undo() and len(bar.keeps()) == 2 and bar.undo() and bar.is_whole(), "...undo all the way back")
check(not bar.undo(), "...nothing more to undo")
# right-drag: the nearest edge (the old handles are just the outer edges)
bar.set_keeps([(0.0, 2.0), (3.0, 8.0)])
bar._press_at(x(2.9))
check(bar.dragging_time is not None and abs(bar.dragging_time - bar._x_to_time(x(2.9))) < 0.02,
      "right-drag grabs the nearest edge (the cut's right side)")
bar._drag_to(3.5)
bar._release()
check(abs(bar.keeps()[1][0] - 3.5) < 1e-6, f"...and moves it ({bar.keeps()})")
bar._press_at(x(0.1))
bar._drag_to(0.5)
bar._release()
check(abs(bar.keeps()[0][0] - 0.5) < 1e-6 and abs(bar.start - 0.5) < 1e-6, "the outer edge = the old start handle")
bar.set_keeps([(0.0, 8.0)])
bar.set_playhead(7.0)
bar._press_at(x(5.0))
bar._drag_to(6.0)
bar._release()
check(abs(bar.keeps()[0][0] - 6.0) < 1e-6 and abs(bar.keeps()[0][1] - 8.0) < 1e-6,
      f"bar: right-drag left of the playhead (in the right half) moves the start ({bar.keeps()})")
bar.set_keeps([(0.0, 8.0)])
bar.set_playhead(1.0)
bar._press_at(x(3.0))
bar._drag_to(2.0)
bar._release()
check(abs(bar.keeps()[0][1] - 2.0) < 1e-6, f"...right of the playhead moves the end ({bar.keeps()})")
bar.set_range(1.0, 7.0)
check(bar.keeps() == [(1.0, 7.0)] and bar.start == 1.0 and bar.end == 7.0, "set_range: one section")

# ---------------------------------------------------------------- the previewer
from afterglow.gui.video_preview_dialog import VideoPreviewContent
pv = VideoPreviewContent(library.get_video(v.id))
pv.resize(1000, 700)
pv.show()
pump(1.5)
pv._on_duration_known(8.0)
tb = pv.trim_timeline
check(pv.skip_cuts_checkbox.isChecked(), "Skip Cuts: on by default")
tb.set_keeps([(0.0, 2.0), (4.0, 8.0)])
check("Kept: 0:06" in pv.trim_range_label.text() and "2 sections" in pv.trim_range_label.text(),
      f"the label shows what's kept ({pv.trim_range_label.text()})")
# playing into a cut jumps over it
seeks = []
pv.video_widget.seek = lambda t: seeks.append(t)
type(pv.video_widget).is_paused = property(lambda self_: False)
pv._awaiting_restart_seek = False
pv._on_position_changed(2.3)
check(seeks and abs(seeks[-1] - 4.0) < 1e-6, f"Skip Cuts: playing into a cut jumps to the next kept part ({seeks})")
seeks.clear()
pv._awaiting_restart_seek = False
pv.skip_cuts_checkbox.setChecked(False)
pv._on_position_changed(2.4)
check(not seeks, "...off: it plays through")
check(config.load().preview_skip_cuts is False, "...the toggle is remembered")
pv.skip_cuts_checkbox.setChecked(True)
type(pv.video_widget).is_paused = property(lambda self_: True)
# unsaved sections go to the Advanced Editor
emitted = []
pv.advanced_edit_requested.connect(lambda i: emitted.append(i))
pv._open_in_advanced_editor()
check(emitted == [v.id] and q.PENDING.get(v.id) == [(0.0, 2.0), (4.0, 8.0)], "Advanced Editor: the sections go along")
from afterglow.nle import save, store
proj = save.open_for_library_video(library.get_video(v.id))
segs = [s for t in proj.tracks for s in t.segments]
check(len(segs) == 2 and abs(segs[1].start - 2.0) < 1e-6 and abs(segs[1].parts[0].src_in - 4.0) < 1e-6,
      "...the editor opens with the clip cut that way (two segments back to back)")
check(segs[0].audio_fade_out > 0 and segs[1].audio_fade_in > 0 and segs[0].fade_out == 0,
      "...with sound-only fades at the join (the picture doesn't fade)")
check(v.id not in q.PENDING, "...used once")

# ---------------------------------------------------------------- saving several sections
orig_frame_2 = subprocess.run(["ffmpeg", "-loglevel", "error", "-ss", "4.5", "-i", str(v.path), "-frames:v", "1",
                               "-f", "rawvideo", "-pix_fmt", "gray", "-s", "32x18", "-"], capture_output=True).stdout
pv._save_trim()
end = time.time() + 120
while time.time() < end and not pv.save_trim_btn.isEnabled():
    pump(0.2)
v2 = library.get_video(v.id)
dur = library.probe_duration(Path(v2.path))
check(abs(dur - 6.0) < 0.1, f"Save Trim with two sections: 6 s kept of 8 ({dur:.2f})")
check(v2.has_edit and v2.backup_path and Path(v2.backup_path).exists(), "...an edit backup (Undo Edits works)")
new_frame = subprocess.run(["ffmpeg", "-loglevel", "error", "-ss", "2.5", "-i", str(v2.path), "-frames:v", "1",
                            "-f", "rawvideo", "-pix_fmt", "gray", "-s", "32x18", "-"], capture_output=True).stdout
dd = sum(abs(a - b) for a, b in zip(orig_frame_2, new_frame)) / max(1, len(new_frame))
check(len(new_frame) == len(orig_frame_2) and dd < 6, f"...2.5 s in is the original's 4.5 s (the cut is exact; diff {dd:.1f})")
pcm = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", str(v2.path), "-vn", "-ac", "1", "-ar", "48000",
                      "-f", "s16le", "-"], capture_output=True).stdout
import array
a = array.array("h"); a.frombytes(pcm[:len(pcm) // 2 * 2])
j = int(2.0 * 48000)
near = max(abs(s) for s in a[j - 30:j + 30]) if len(a) > j + 30 else 99999
mid = max(abs(s) for s in a[j - 4800:j - 2400])
check(near < mid * 0.5, f"...the sound fades through the join (peak {near} vs {mid} away from it)")
check(proj is not None and store.project_path_for_video(v.id).exists(), "...the cut is kept as its Advanced Editor project")
pv.close()

print("ALL PASS" if not fails else f"{len(fails)} FAIL")
sys.exit(1 if fails else 0)
