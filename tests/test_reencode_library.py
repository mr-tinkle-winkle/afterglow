"""Settings > Advanced > Re-encode Library: only when OBS's codec isn't H.264
and there are H.264 clips; re-encodes them in place to OBS's codec."""
import os, sys, tempfile, subprocess, json, time
from pathlib import Path
HOME = tempfile.mkdtemp(prefix="reenc_home_")
os.environ["HOME"] = HOME
os.environ["XDG_CONFIG_HOME"] = str(Path(HOME) / ".config")
os.environ["XDG_DATA_HOME"] = str(Path(HOME) / ".local" / "share")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from PySide6.QtWidgets import QApplication
app = QApplication([])
import afterglow.obs_profile as op
from afterglow import db, config, library, reencode_library as rl

fails = []


def check(c, m):
    print(("PASS " if c else "FAIL ") + m)
    if not c:
        fails.append(m)


def pump(t):
    e = time.perf_counter() + t
    while time.perf_counter() < e:
        app.processEvents(); time.sleep(0.01)


obs = Path(HOME) / ".config/obs-studio"
prof = obs / "basic/profiles/T"; prof.mkdir(parents=True)
(obs / "user.ini").write_text("[Basic]\nProfileDir=T\n")
(prof / "basic.ini").write_text("[Output]\nMode=Advanced\n[AdvOut]\nRecEncoder=obs_x264\n")
(prof / "recordEncoder.json").write_text(json.dumps({"rate_control": "CBR", "bitrate": 1500}))
op.CONFIG_ROOTS = (obs,)

db.init_db()
CLIPS = config.load().clips_path(); CLIPS.mkdir(parents=True, exist_ok=True)
for name, vc in (("old h264", "libx264"), ("new av1", "libsvtav1")):
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=2",
                    "-f", "lavfi", "-i", "sine=d=2", "-c:v", vc, "-c:a", "aac", "-shortest", str(CLIPS / f"{name}.mp4")],
                   check=True, capture_output=True)
library.scan_and_ingest_new_videos()
v = {x.title: x for x in library.list_videos()}
library.add_tag_to_video(v["old h264"].id, "Clutch")

check(rl.candidates() == ("", []), "OBS records H.264: nothing to offer")
from afterglow.gui.settings_page import SettingsPage
page = SettingsPage(); page.show(); pump(0.5)
grp = page._build_reencode_library_group(); pump(3)
check(grp.isHidden(), "...and the Settings group stays hidden")

(prof / "basic.ini").write_text("[Output]\nMode=Advanced\n[AdvOut]\nRecEncoder=ffmpeg_vaapi_av1\n")
target, found = rl.candidates()
check(target == "av1" and [f[0] for f in found] == [v["old h264"].id], f"OBS records AV1: the H.264 clip is offered ({found})")
grp = page._build_reencode_library_group()
pump(4)
check(not grp.isHidden() and "Re-encode 1 Clip to AV1" in page.reencode_lib_btn.text(),
      f"the group shows up with its button ({page.reencode_lib_btn.text()})")

import afterglow.gui.custom_message_dialog as cmd
cmd.ask_confirm = lambda *a, **k: True
page._reencode_library()
end = time.time() + 60
while time.time() < end and rl.JOB is not None:
    pump(0.3)
r = library.get_video(v["old h264"].id)
check(rl.video_codec(r.path) == "av1" and r.path == v["old h264"].path and "Clutch" in r.tags,
      f"re-encoded in place to AV1 (same clip, same filters) ({rl.video_codec(r.path)}, {r.path == v['old h264'].path}, {r.tags})")
check("Re-encoded 1 of 1" in page.reencode_lib_note.text(), f"the result is shown ({page.reencode_lib_note.text()})")
check(not [p for p in CLIPS.iterdir() if "trim_tmp" in p.name], "no temp files left")
pump(5)
check(grp.isHidden(), "nothing left: the group hides again")

# a result that doesn't check out keeps the original
subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=2",
                "-c:v", "libx264", str(CLIPS / "keep.mp4")], check=True, capture_output=True)
library.scan_and_ingest_new_videos()
k = next(x for x in library.list_videos() if x.title == "keep")
rl._duration_orig = rl._duration
rl._duration = lambda p: 99.0 if "trim_tmp" in str(p) else rl._duration_orig(p)
check(rl.reencode_clip(k.id) is False and rl.video_codec(k.path) == "h264", "a wrong-length result: the original stays")

rl._duration = rl._duration_orig
# Skip on Re-encode Library
import afterglow.encoders as enc_mod
for name in ("slow", "next"):
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=s=320x180:r=30:d={20 if name == 'slow' else 1}",
                    "-c:v", "libx264", "-preset", "ultrafast", str(CLIPS / f"{name}.mp4")], check=True, capture_output=True)
library.scan_and_ingest_new_videos()
vs = {x.title: x for x in library.list_videos()}
real = enc_mod.ffmpeg_video
def slow_enc(*a, **k):
    v = real(*a, **k); v.vf = (v.vf + "," if v.vf else "") + "realtime"; return v
rl.encoders.ffmpeg_video = slow_enc
job = rl.Job([vs["slow"].id, vs["next"].id]).start()
time.sleep(2.0)
job.skip.set()
job.thread.join(30)
rl.encoders.ffmpeg_video = real
check(job.finished and job.skipped == 1 and rl.video_codec(vs["slow"].path) == "h264",
      f"Skip: the stuck clip keeps its original ({job.skipped} skipped)")
check(rl.video_codec(vs["next"].path) == "av1" and job.done == 1, "...and the next clip is re-encoded")
check(hasattr(page, "reencode_lib_skip"), "Settings has the Skip button")
# Re-encode With: H.264 (x264) -> back to H.264 (bigger allowed)
s = config.load(); s.reencode_encoder = "x264"; config.save(s)
target, found = rl.candidates()
check(target == "h264" and v["old h264"].id in [f[0] for f in found], f"H.264 mode: the AV1 clips are offered back to H.264 ({target})")
check(rl.reencode_clip(v["old h264"].id) and rl.video_codec(library.get_video(v["old h264"].id).path) == "h264",
      "...and re-encoded to H.264")

print("ALL PASS" if not fails else f"{len(fails)} FAIL")
sys.exit(1 if fails else 0)
