"""Capture trims of non-H.264 recordings (AV1 / HEVC): copied from the
keyframe before the start (OBS's encode kept: same codec, no bloat, instant)
instead of a whole-clip H.264 re-encode. H.264 keeps the exact smart cut; a
keyframe too far before the start still falls back to the re-encode."""
import os, sys, tempfile, time, subprocess, shutil
from pathlib import Path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from afterglow.editor import TrimRequest, commit_trim, probe_duration

fails = []


def check(c, m):
    print(("PASS " if c else "FAIL ") + m)
    if not c:
        fails.append(m)


def codec(p):
    return subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=codec_name",
                           "-of", "csv=p=0", str(p)], capture_output=True, text=True).stdout.strip()


d = Path(tempfile.mkdtemp(prefix="av1trim_"))
src = d / "raw_av1.mp4"
subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=60:d=8",
                "-f", "lavfi", "-i", "sine=d=8", "-c:v", "libsvtav1", "-g", "60", "-b:v", "1M", "-c:a", "aac",
                "-shortest", str(src)], check=True, capture_output=True)
out = d / "clip.mp4"
t = time.perf_counter()
commit_trim(TrimRequest(video_path=src, start_sec=5.3, end_sec=probe_duration(src), frame_perfect=True,
                        preset="veryfast", keyframe_copy_fallback=True),
            has_prior_edit=False, existing_backup=None, skip_backup=True, output_path=out)
dt = time.perf_counter() - t
dur = probe_duration(out)
check(codec(out) == "av1", f"an AV1 recording stays AV1 ({codec(out)})")
check(2.7 - 0.05 <= dur <= 2.7 + 1.25 + 0.05, f"starts at the keyframe before the start: at most one interval early ({dur:.2f}s for 2.7s)")
check(out.stat().st_size < src.stat().st_size * 0.6, f"no bloat ({out.stat().st_size} vs raw {src.stat().st_size})")
check(dt < 2, f"instant ({dt:.2f}s)")

# without the flag (Save Trim with Frame Perfect): still exact (re-encoded)
out2 = d / "exact.mp4"
commit_trim(TrimRequest(video_path=src, start_sec=5.3, end_sec=probe_duration(src), frame_perfect=True,
                        preset="ultrafast"), has_prior_edit=False, existing_backup=None, skip_backup=True, output_path=out2)
check(abs(probe_duration(out2) - 2.7) < 0.1, "without it (a Frame Perfect Save Trim): exact, as before")

# a keyframe too far back: the old exact re-encode
far = d / "far_av1.mp4"
subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=8",
                "-c:v", "libsvtav1", "-g", "300", "-b:v", "500k", str(far)], check=True, capture_output=True)
out3 = d / "far_clip.mp4"
commit_trim(TrimRequest(video_path=far, start_sec=5.0, end_sec=probe_duration(far), frame_perfect=True,
                        preset="ultrafast", keyframe_copy_fallback=True),
            has_prior_edit=False, existing_backup=None, skip_backup=True, output_path=out3)
check(abs(probe_duration(out3) - 3.0) < 0.1, "a keyframe more than 1.25 s back: still cut exactly (re-encoded)")

# H.264: the smart cut, exact
h = d / "raw_h264.mp4"
subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=8",
                "-c:v", "libx264", "-preset", "ultrafast", "-g", "30", str(h)], check=True, capture_output=True)
out4 = d / "h_clip.mp4"
commit_trim(TrimRequest(video_path=h, start_sec=5.3, end_sec=probe_duration(h), frame_perfect=True,
                        preset="veryfast", keyframe_copy_fallback=True),
            has_prior_edit=False, existing_backup=None, skip_backup=True, output_path=out4)
check(codec(out4) == "h264" and abs(probe_duration(out4) - 2.7) < 0.08, "H.264 keeps the exact smart cut")
shutil.rmtree(d, ignore_errors=True)
print("ALL PASS" if not fails else f"{len(fails)} FAIL")
sys.exit(1 if fails else 0)
