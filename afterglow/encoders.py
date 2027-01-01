"""The video encoder afterglow re-encodes with: the same one OBS records with.

Whenever afterglow has to re-encode video (a Frame Perfect Save Trim, a
capture whose keyframe is too far back, Advanced Editor exports, Combine
Videos with mixed clips, burning in the input overlay, a conversion that
can't copy), it uses OBS's replay-buffer encoder -- read from OBS's profile
(Advanced output: the recording encoder, or the stream encoder when
recording uses it; Simple output: its recording encoder) -- at OBS's own
rate control (its bitrate, or its CQP / CRF value). So an AV1 setup keeps
AV1 clips at OBS's size instead of bloating into H.264.

Settings > General > Re-encode With: "Same as OBS" (default) or "H.264 (x264)"
(the old behaviour).

Each encoder is tried once (a tiny test encode, cached); a hardware encoder
that doesn't work here (no VAAPI device, a driver without AV1 encoding...)
falls back to the software encoder of the same codec (SVT-AV1, x265), and
that to x264. Nothing ever fails for want of an encoder.

Two users:
  ffmpeg_video()  -- ffmpeg command-line pieces (global args before -i, a
                     filter to append, the codec args)
  pyav_video()    -- a software encoder name + options for PyAV (the Advanced
                     Editor's renderer, which hands frames over itself)
"""
from __future__ import annotations

import glob
import json
import subprocess
import threading
from dataclasses import dataclass, field

from . import config as config_module

_SOFTWARE = {"h264": "libx264", "hevc": "libx265", "av1": "libsvtav1"}


@dataclass
class ObsEncoder:
    codec: str = "h264"            # h264 / hevc / av1
    ffmpeg: str = "libx264"        # the matching ffmpeg encoder
    obs_id: str = ""
    bitrate_k: int = 0             # CBR / VBR bitrate (kbps), 0 = not set
    cqp: int = 0                   # CQP / CRF / ICQ value, 0 = not set
    rate_control: str = ""


@dataclass
class FfmpegVideo:
    pre: list = field(default_factory=list)     # before -i (e.g. the VAAPI device)
    vf: str = ""                                # append to the video filter chain ("" = none)
    args: list = field(default_factory=list)    # -c:v ... and its rate control
    encoder: str = "libx264"
    codec: str = "h264"


def _codec_of(obs_id: str) -> str:
    s = obs_id.lower()
    if "av1" in s:
        return "av1"
    if "hevc" in s or "h265" in s or "265" in s:
        return "hevc"
    return "h264"


def _ffmpeg_of(obs_id: str, codec: str) -> str:
    s = obs_id.lower()
    if "vaapi" in s:
        return f"{codec}_vaapi"
    if "nvenc" in s:
        return f"{codec}_nvenc"
    if "qsv" in s:
        return f"{codec}_qsv"
    if "amf" in s or s in ("amd", "amd_hevc", "amd_av1"):
        return f"{codec}_amf"
    return _SOFTWARE[codec]


def read_obs_encoder() -> "ObsEncoder | None":
    """OBS's replay-buffer encoder and its rate control, or None (no OBS
    settings found)."""
    from . import obs_profile
    root = obs_profile._root()
    if root is None:
        return None
    prof = obs_profile._profile_dir(root)
    if prof is None:
        return None
    basic = obs_profile._ini(prof / "basic.ini")
    mode = basic.get("Output", "Mode", fallback="Simple")
    data: dict = {}
    if mode == "Advanced":
        rec = basic.get("AdvOut", "RecEncoder", fallback="none")
        if rec in ("", "none"):
            enc, f = basic.get("AdvOut", "Encoder", fallback=""), prof / "streamEncoder.json"
        else:
            enc, f = rec, prof / "recordEncoder.json"
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
    else:
        enc = basic.get("SimpleOutput", "RecEncoder", fallback="") or basic.get("SimpleOutput", "StreamEncoder",
                                                                                  fallback="")
        try:
            data = {"bitrate": int(basic.get("SimpleOutput", "VBitrate", fallback="0") or 0)}
        except ValueError:
            data = {}
    if not enc:
        return None
    codec = _codec_of(enc)
    out = ObsEncoder(codec=codec, ffmpeg=_ffmpeg_of(enc, codec), obs_id=enc,
                     rate_control=str(data.get("rate_control") or data.get("rc") or "").upper())
    for key in ("bitrate", "max_bitrate"):
        try:
            if int(data.get(key) or 0) > 0:
                out.bitrate_k = int(data[key])
                break
        except (TypeError, ValueError):
            pass
    for key in ("cqp", "qp", "crf", "cq", "icq_quality", "global_quality"):
        try:
            if int(data.get(key) or 0) > 0:
                out.cqp = int(data[key])
                break
        except (TypeError, ValueError):
            pass
    return out


def _vaapi_device() -> str:
    found = sorted(glob.glob("/dev/dri/renderD*"))
    return found[0] if found else "/dev/dri/renderD128"


def _uses_quality(enc: ObsEncoder) -> bool:
    return enc.rate_control in ("CQP", "CRF", "ICQ", "CQ", "QVBR", "LOSSLESS") and enc.cqp > 0


def _build(encoder: str, codec: str, obs: "ObsEncoder | None", crf: int, preset: str) -> FfmpegVideo:
    """The ffmpeg pieces for `encoder`, at OBS's rate control when known."""
    v = FfmpegVideo(encoder=encoder, codec=codec)
    bitrate = obs.bitrate_k if obs else 0
    quality = obs.cqp if (obs and _uses_quality(obs)) else 0
    if encoder.endswith("_vaapi"):
        v.pre = ["-vaapi_device", _vaapi_device()]
        v.vf = "format=nv12,hwupload"
        v.args = ["-c:v", encoder]
        if quality:
            v.args += ["-rc_mode", "CQP", "-qp", str(quality)]
        elif bitrate:
            v.args += (["-rc_mode", "CBR", "-b:v", f"{bitrate}k"] if obs and obs.rate_control == "CBR" else
                       ["-rc_mode", "VBR", "-b:v", f"{bitrate}k", "-maxrate", f"{bitrate * 3 // 2}k"])
        else:
            v.args += ["-rc_mode", "CQP", "-qp", "24" if codec != "av1" else "110"]
    elif encoder.endswith("_nvenc"):
        v.args = ["-c:v", encoder, "-preset", "p5"]
        v.args += (["-rc", "constqp", "-qp", str(quality)] if quality else
                   ["-rc", "vbr", "-b:v", f"{bitrate}k", "-maxrate", f"{bitrate * 3 // 2}k"] if bitrate else
                   ["-rc", "vbr", "-cq", "23"])
    elif encoder.endswith("_qsv"):
        v.args = ["-c:v", encoder, "-preset", "faster"]
        v.args += (["-global_quality", str(quality)] if quality else
                   ["-b:v", f"{bitrate}k", "-maxrate", f"{bitrate * 3 // 2}k"] if bitrate else ["-global_quality", "23"])
    elif encoder.endswith("_amf"):
        v.args = ["-c:v", encoder]
        v.args += (["-rc", "cqp", "-qp_i", str(quality), "-qp_p", str(quality)] if quality else
                   ["-rc", "vbr_peak", "-b:v", f"{bitrate}k", "-maxrate", f"{bitrate * 3 // 2}k"] if bitrate else
                   ["-rc", "cqp", "-qp_i", "23", "-qp_p", "23"])
    elif encoder == "libsvtav1":
        v.args = ["-c:v", "libsvtav1", "-preset", "10", "-pix_fmt", "yuv420p"]
        v.args += (["-b:v", f"{bitrate}k"] if bitrate and not quality else ["-crf", str(quality or 30)])
    elif encoder == "libx265":
        v.args = ["-c:v", "libx265", "-preset", preset, "-pix_fmt", "yuv420p", "-tag:v", "hvc1"]
        v.args += (["-b:v", f"{bitrate}k"] if bitrate and not quality else ["-crf", str(quality or crf + 4)])
    else:
        v.encoder, v.codec = "libx264", "h264"
        v.args = ["-c:v", "libx264", "-preset", preset, "-crf", str(crf), "-pix_fmt", "yuv420p"]
    return v


_works: dict = {}
_lock = threading.Lock()


def _test(v: FfmpegVideo) -> bool:
    """A 16-frame test encode with exactly these pieces (cached per encoder)."""
    key = (v.encoder, tuple(v.pre), v.vf)
    with _lock:
        if key in _works:
            return _works[key]
    vf = ["-vf", v.vf] if v.vf else []
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", *v.pre, "-f", "lavfi", "-i",
           "testsrc2=s=256x144:r=30:d=0.55", *vf, *v.args, "-f", "null", "-"]
    try:
        ok = subprocess.run(cmd, capture_output=True, timeout=30).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        ok = False
    with _lock:
        _works[key] = ok
    return ok


def _mode(settings=None) -> str:
    s = settings or config_module.load_readonly()
    return getattr(s, "reencode_encoder", "obs") or "obs"


def ffmpeg_video(crf: int = 18, preset: str = "veryfast", settings=None,
                 max_bitrate_k: int = 0) -> FfmpegVideo:
    """The encoder for an ffmpeg re-encode (see the module docstring).
    max_bitrate_k (a "make it smaller" re-encode): OBS's bitrate, but never
    above this -- bitrate rate control even when OBS uses CQP."""
    obs = read_obs_encoder() if _mode(settings) == "obs" else None
    if max_bitrate_k > 0:
        if obs is not None:
            import dataclasses
            obs = dataclasses.replace(obs, bitrate_k=min(obs.bitrate_k or max_bitrate_k, max_bitrate_k),
                                      cqp=0, rate_control="VBR")
        else:
            v = _build("libx264", "h264", None, 23, preset)
            v.args += ["-maxrate", f"{max_bitrate_k}k", "-bufsize", f"{2 * max_bitrate_k}k"]
            return v
    tries = []
    if obs is not None:
        tries.append(_build(obs.ffmpeg, obs.codec, obs, crf, preset))
        if obs.ffmpeg != _SOFTWARE[obs.codec]:
            tries.append(_build(_SOFTWARE[obs.codec], obs.codec, obs, crf, preset))
    for v in tries:
        if _test(v):
            return v
    return _build("libx264", "h264", None, crf, preset)


def pyav_video(crf: int = 18, preset: str = "veryfast", settings=None) -> tuple:
    """(encoder name, options, codec) for PyAV: a SOFTWARE encoder of OBS's
    codec (PyAV hands it plain frames), at OBS's bitrate / quality."""
    obs = read_obs_encoder() if _mode(settings) == "obs" else None
    if obs is not None and obs.codec != "h264":
        name = _SOFTWARE[obs.codec]
        try:
            import av
            av.codec.Codec(name, "w")
        except Exception:  # noqa: BLE001 -- not in this PyAV build
            name = None
        if name:
            quality = obs.cqp if _uses_quality(obs) else 0
            if name == "libsvtav1":
                opts = {"preset": "10"}
                if obs.bitrate_k and not quality:
                    opts["b"] = f"{obs.bitrate_k}k"
                else:
                    opts["crf"] = str(quality or 30)
            else:
                opts = {"preset": preset}
                if obs.bitrate_k and not quality:
                    opts["b"] = f"{obs.bitrate_k}k"
                else:
                    opts["crf"] = str(quality or crf + 4)
            return name, opts, obs.codec
    return "libx264", {"crf": str(crf), "preset": preset}, "h264"


def video_bitrate_k(path) -> int:
    """A file's video bitrate (kbps), estimated from its size and length
    minus the audio; 0 if unknown."""
    try:
        r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration,bit_rate:stream=codec_type,bit_rate",
                            "-of", "json", str(path)], capture_output=True, text=True, timeout=20)
        data = json.loads(r.stdout or "{}")
        total = int(data.get("format", {}).get("bit_rate") or 0)
        audio = sum(int(s.get("bit_rate") or 160_000) for s in data.get("streams", []) if s.get("codec_type") == "audio")
        return max(0, (total - audio) // 1000)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return 0


SHRINK = 0.6    # a "smaller" re-encode aims at this share of the source's bitrate, at most


def describe(settings=None) -> str:
    """One line for Settings: what re-encodes will use."""
    if _mode(settings) != "obs":
        return "H.264 (x264)"
    obs = read_obs_encoder()
    if obs is None:
        return "OBS's settings weren't found: H.264 (x264)"
    v = ffmpeg_video(settings=settings)
    names = {"h264": "H.264", "hevc": "HEVC", "av1": "AV1"}
    rc = (f"{obs.bitrate_k} kbps" if obs.bitrate_k and not _uses_quality(obs) else
          f"quality {obs.cqp}" if obs.cqp else "")
    note = "" if v.encoder == obs.ffmpeg else f" (OBS's {obs.ffmpeg} didn't work here)"
    return f"{names.get(v.codec, v.codec)} with {v.encoder}" + (f", {rc}" if rc else "") + note
