"""Input overlays: pieces compacted losslessly (qtrle with a keyframe every
second instead of every frame: every pixel, frame and timestamp kept), cuts
stay exact and compact; Settings' Compact button; Tidy Old Clips (off by
default: after N days without changes, the Edit Backup goes and overlay
pieces longer than the clip are cut to it)."""
import os, sys, tempfile, subprocess, json, time, shutil
from pathlib import Path
HOME = tempfile.mkdtemp(prefix="ovc_home_")
os.environ["HOME"] = HOME
os.environ["XDG_CONFIG_HOME"] = str(Path(HOME) / ".config")
os.environ["XDG_DATA_HOME"] = str(Path(HOME) / ".local" / "share")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from PySide6.QtWidgets import QApplication
app = QApplication([])
from afterglow import db, config, library, overlay_support, overlay_compact as oc, storage_tidy

fails = []


def check(c, m):
    print(("PASS " if c else "FAIL ") + m)
    if not c:
        fails.append(m)


def pump(t):
    e = time.perf_counter() + t
    while time.perf_counter() < e:
        app.processEvents(); time.sleep(0.01)


def make_piece(path, secs=3):
    # a mostly-static transparent overlay with a small blinking box (like one key lighting up)
    graph = (f"color=c=black@0.0:s=320x120:r=60:d={secs},format=rgba,"
             "drawbox=x=10:y=10:w=300:h=100:color=white@0.5:t=2,"
             "drawbox=x='40+mod(floor(t*4),6)*40':y=40:w=30:h=30:color=red@0.9:t=fill")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", graph, "-c:v", "qtrle", "-g", "1",
                    "-pix_fmt", "argb", str(path)], check=True)


d = Path(HOME) / "p"; d.mkdir()
src = d / "keys.mov"
make_piece(src)
orig = d / "orig.mov"; shutil.copy(src, orig)
check(oc.needs_compacting(src), "Puppetry-style piece: all-intra qtrle")
h0 = oc.frames_hash(src)
saved = oc.compact_piece(src)
check(saved > 0 and src.stat().st_size * 5 < orig.stat().st_size,
      f"compacted to a fraction ({orig.stat().st_size} -> {src.stat().st_size} bytes)")
check(oc.frames_hash(src) == h0 and oc.codec(src) == "qtrle", "every pixel, frame and timestamp kept (same codec)")
check(not oc.needs_compacting(src) and oc.compact_piece(src) == 0, "already compact: left alone")

# cuts: exact and compact
a, b = d / "cut_orig.mov", d / "cut_compact.mov"
overlay_support.cut_piece(orig, a, 1.2, 1.0)
overlay_support.cut_piece(src, b, 1.2, 1.0)
ref = subprocess.run(["ffmpeg", "-v", "error", "-i", str(orig), "-ss", "1.2", "-t", "1.0", "-f", "framemd5", "-pix_fmt",
                      "rgba", "-"], capture_output=True, text=True).stdout
ref = [ln.split(",")[-1].strip() for ln in ref.splitlines() if ln and not ln.startswith("#")]
got = subprocess.run(["ffmpeg", "-v", "error", "-i", str(b), "-f", "framemd5", "-pix_fmt", "rgba", "-"],
                     capture_output=True, text=True).stdout
got = [ln.split(",")[-1].strip() for ln in got.splitlines() if ln and not ln.startswith("#")]
check(got == ref and len(got) == 60, f"cutting a compact piece is frame-exact ({len(got)} frames)")
check(not oc.all_intra(b) and b.stat().st_size < a.stat().st_size * 2, "...and the cut stays compact")

# the Library: scan + Settings' button + Tidy Old Clips
db.init_db()
CLIPS = config.load().clips_path(); CLIPS.mkdir(parents=True, exist_ok=True)
clip = CLIPS / "c.mp4"
subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=60:d=2", "-c:v", "libx264",
                "-preset", "ultrafast", str(clip)], check=True)
library.scan_and_ingest_new_videos()
v = library.list_videos()[0]
side = overlay_support.sidecar_dir(clip); side.mkdir()
make_piece(side / "keys.mov", secs=3)          # longer than the 2 s clip
(side / "manifest.json").write_text(json.dumps({"clip": clip.name, "clip_end": 100.0,
                                                "pieces": {"keys": {"file": "keys.mov", "width": 320, "height": 120}}}))
pieces, size = oc.scan()
check(len(pieces) == 1 and size > 0, f"scan finds the uncompressed overlay ({len(pieces)}, {size})")
from afterglow.gui.settings_page import SettingsPage
page = SettingsPage(); page.show()
pump(3)
check(page.compact_btn.isEnabled() and "1 Overlay Piece" in page.compact_btn.text(), f"Settings' button ({page.compact_btn.text()})")
check(not page.tidy_check.isChecked() and page.tidy_days_spin.value() == 30, "Tidy Old Clips: off, 30 days by default")
h = oc.frames_hash(side / "keys.mov")
page._compact_overlays()
end = time.time() + 60
while time.time() < end and oc.JOB is not None:
    pump(0.3)
check(not oc.needs_compacting(side / "keys.mov") and oc.frames_hash(side / "keys.mov") == h,
      f"the button compacts it, losslessly ({page.compact_note.text()})")

# Skip: a piece that takes forever is given up on (stays as it was), the next one is done
slow, fast = d / "slow.mov", d / "fast.mov"
make_piece(slow, secs=20); make_piece(fast, secs=2)
slow_size = slow.stat().st_size
real_args = oc.encode_args
oc.encode_args = lambda: ["-vf", "realtime", *real_args()]      # 20 s of piece = 20 s of encoding
job = oc.Job([slow, fast]).start()
time.sleep(1.5)
check(not job.finished and job.current, "the job is stuck on the slow piece")
job.skip.set()
job.thread.join(15)
oc.encode_args = real_args
check(job.finished and job.skipped == 1 and job.done == 2, f"Skip: the stuck piece is skipped, the job goes on ({job.skipped}, {job.done})")
check(slow.stat().st_size == slow_size and oc.needs_compacting(slow), "...the skipped piece is left as it was")
check(not oc.needs_compacting(fast), "...and the next one is compacted")
check(not list(d.glob(".*compact*")), "no temp files left")
check(hasattr(page, "compact_skip"), "Settings has the Skip button")

# Tidy: a backup + the 3 s piece on a 2 s clip
backup = CLIPS / "c.orig.mp4"; shutil.copy(clip, backup)
library.record_advanced_edit(v.id, str(backup))
s = config.load()
check(storage_tidy.tidy(s) == {"backups": 0, "overlays": 0, "bytes": 0}, "off: nothing happens")
s.tidy_old_clips = True; s.tidy_after_days = 30
check(storage_tidy.tidy(s)["backups"] == 0, "on, but the clip changed recently: nothing")
r = storage_tidy.tidy(s, now=time.time() + 31 * 86400)
v2 = library.get_video(v.id)
check(r["backups"] == 1 and not v2.backup_path and not backup.exists() and v2.has_edit,
      "after 30 days unchanged: the Edit Backup goes (the edit stays)")
check(r["overlays"] == 1 and abs(overlay_support._probe_duration(side / "keys.mov") - 2.0) < 0.05,
      f"...and the overlay piece is cut to the clip's length ({overlay_support._probe_duration(side / 'keys.mov'):.2f}s)")
s.clear_backups_keep_filters = ["Keep"]
print("ALL PASS" if not fails else f"{len(fails)} FAIL")
sys.exit(1 if fails else 0)
