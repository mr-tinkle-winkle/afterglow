"""Re-encodes use OBS's own encoder and rate control (afterglow/encoders.py):
read from OBS's profile, tested once, hardware -> same-codec software -> x264
fallback; Settings > Re-encode With: H.264 (x264) gives the old behaviour."""
import os, sys, tempfile, subprocess, json, time
from pathlib import Path
HOME = tempfile.mkdtemp(prefix="obsenc_home_")
os.environ["HOME"] = HOME
os.environ["XDG_CONFIG_HOME"] = str(Path(HOME) / ".config")
os.environ["XDG_DATA_HOME"] = str(Path(HOME) / ".local" / "share")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

fails = []


def check(c, m):
    print(("PASS " if c else "FAIL ") + m)
    if not c:
        fails.append(m)


def codec(p):
    return subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=codec_name",
                           "-of", "csv=p=0", str(p)], capture_output=True, text=True).stdout.strip()


obs = Path(HOME) / ".config/obs-studio"
prof = obs / "basic/profiles/Test"
prof.mkdir(parents=True)
(obs / "user.ini").write_text("[Basic]\nProfileDir=Test\n")
(prof / "basic.ini").write_text("[General]\nName=Test\n[Output]\nMode=Advanced\n[AdvOut]\nEncoder=obs_x264\n"
                                "RecEncoder=ffmpeg_vaapi_av1\n")
(prof / "recordEncoder.json").write_text(json.dumps({"rate_control": "CBR", "bitrate": 2000, "keyint_sec": 1}))

import afterglow.obs_profile as op
op.CONFIG_ROOTS = (obs,)
from afterglow import encoders, config
e = encoders.read_obs_encoder()
check(e.codec == "av1" and e.ffmpeg == "av1_vaapi" and e.bitrate_k == 2000, f"reads OBS's recording encoder ({e})")
v = encoders._build("av1_vaapi", "av1", e, 18, "veryfast")
check(v.pre[:1] == ["-vaapi_device"] and v.vf == "format=nv12,hwupload" and "CBR" in v.args and "2000k" in v.args,
      f"VAAPI: device, hwupload, OBS's bitrate ({v.args})")
have_vaapi = encoders._test(v)
v = encoders.ffmpeg_video()
check(v.codec == "av1" and (v.encoder == "av1_vaapi" if have_vaapi else v.encoder == "libsvtav1") and "2000k" in v.args,
      f"re-encodes use AV1 at OBS's bitrate ({v.encoder}{'' if have_vaapi else ': no VAAPI here, SVT-AV1 instead'})")
check("AV1" in encoders.describe(), f"Settings' note: {encoders.describe()}")

# ---- a Frame Perfect trim of an AV1 clip comes out AV1 (not H.264)
from afterglow.editor import TrimRequest, commit_trim, probe_duration
d = Path(HOME) / "v"; d.mkdir()
src = d / "a.mp4"
subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=4",
                "-c:v", "libsvtav1", "-g", "30", "-b:v", "800k", str(src)], check=True, capture_output=True)
commit_trim(TrimRequest(video_path=src, start_sec=1.3, end_sec=3.5, frame_perfect=True, preset="ultrafast"),
            has_prior_edit=False, existing_backup=None, skip_backup=True)
check(codec(src) == "av1" and abs(probe_duration(src) - 2.2) < 0.1, f"Frame Perfect trim: exact, and AV1 ({codec(src)})")

# ---- Combine Videos with mixed clips
from afterglow import combine
b = d / "b.mp4"
subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=1",
                "-c:v", "libx264", "-preset", "ultrafast", str(b)], check=True, capture_output=True)
out = d / "c.mp4"
how = combine.combine_files([src, b], out)
check(how == "reencode" and codec(out) == "av1", f"Combine (mixed): re-encoded as AV1 ({codec(out)})")

# ---- the Advanced Editor's renderer (PyAV): a software AV1 encoder at OBS's bitrate
import av
from afterglow.nle import render
p = d / "r.mp4"
with av.open(str(p), "w", format="mp4") as o:
    vs = render._new_video_stream(o, 30, 320, 180, 18, "veryfast")
    check(vs.codec_context.name == "libsvtav1" and vs.bit_rate == 2_000_000, f"editor export: {vs.codec_context.name}, {vs.bit_rate}")
    import numpy as np
    for i in range(10):
        fr = av.VideoFrame.from_ndarray(np.full((180, 320, 3), i * 20, np.uint8), format="rgb24").reformat(format="yuv420p")
        fr.pts = i
        for pk in vs.encode(fr):
            o.mux(pk)
    for pk in vs.encode():
        o.mux(pk)
check(codec(p) == "av1", "...and writes AV1")

# ---- CQP in OBS -> quality, not bitrate
(prof / "recordEncoder.json").write_text(json.dumps({"rate_control": "CQP", "cqp": 28, "bitrate": 2000}))
v = encoders._build("av1_vaapi", "av1", encoders.read_obs_encoder(), 18, "veryfast")
check("-qp" in v.args and "28" in v.args and "-b:v" not in v.args, f"OBS on CQP: the same QP ({v.args})")

# ---- Simple output mode
(prof / "basic.ini").write_text("[Output]\nMode=Simple\n[SimpleOutput]\nRecEncoder=nvenc_hevc\nVBitrate=9000\n")
e = encoders.read_obs_encoder()
check(e.codec == "hevc" and e.ffmpeg == "hevc_nvenc" and e.bitrate_k == 9000, f"Simple mode: {e.ffmpeg} {e.bitrate_k}")
v = encoders.ffmpeg_video()
check(v.codec == "hevc", f"an encoder that doesn't work here falls back to the same codec in software ({v.encoder})")

# ---- Re-encode With: H.264 (x264); no OBS at all
s = config.load(); s.reencode_encoder = "x264"; config.save(s)
check(encoders.ffmpeg_video().encoder == "libx264" and encoders.pyav_video()[0] == "libx264", "H.264 (x264): always x264")
s.reencode_encoder = "obs"; config.save(s)
op.CONFIG_ROOTS = (Path(HOME) / "nowhere",)
check(encoders.ffmpeg_video().encoder == "libx264", "no OBS settings found: x264, as before")

print("ALL PASS" if not fails else f"{len(fails)} FAIL")
sys.exit(1 if fails else 0)
