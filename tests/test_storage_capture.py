"""
Storage Filters at capture time: a new clip is written straight into the
folder its filters pick (Auto Add Filter result, `cli trigger --filter`), never
moved afterwards; an unavailable storage folder falls back to the clips folder.

    python3 tests/test_storage_capture.py
"""
import os, sys, tempfile, subprocess, time
from pathlib import Path
HOME = tempfile.mkdtemp(prefix="storage_cap_")
os.environ["HOME"] = HOME
os.environ["XDG_CONFIG_HOME"] = str(Path(HOME) / ".config")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from afterglow import db, config, clips, library, storage

fails = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (f"  ({detail})" if detail and not ok else ""))
    if not ok:
        fails.append(name)


work = Path(HOME)
db.init_db()
s = config.load()
s.clips_dir = str(work / "clips")
ACE = work / "ace"
s.storage_rules = [config.StorageRule(tag_name="Ace", folder=str(ACE)),
                   config.StorageRule(tag_name="Broken", folder="/proc/no-such-place")]
config.save(s)
clips.play_sound = lambda p: None
clips.POST_SAVE_SETTLE_SECONDS = 0


class FakeOBS:
    def __init__(self, settings): pass
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def get_fps(self): return 30.0

    def save_replay_buffer(self, on_sent=None):
        if on_sent:
            on_sent(time.time())
        raw = work / f"replay_{time.time_ns()}.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=160x90:r=30:d=3",
                        "-c:v", "libx264", "-g", "30", "-pix_fmt", "yuv420p", str(raw)], check=True)
        return raw


clips.OBSClient = FakeOBS
auto = {"tags": []}
clips.autofilter.compute_active_auto_tags = lambda settings: list(auto["tags"])
moves = []
real_relocate = storage.relocate
def _counting(vid, settings=None):
    out = real_relocate(vid, settings)
    if out is not None:
        moves.append(vid)
    return out
storage.relocate = _counting

cfg = clips.create_clip_config(name="Test", length_seconds=10)

v = clips.trigger_clip(cfg.id, indicator_id=None)
check("no storage filter: the clip goes to the clips folder", Path(v.path).parent == work / "clips", v.path)

auto["tags"] = ["ace"]
v = clips.trigger_clip(cfg.id, indicator_id=None)
storage.wait_idle()
check("an Auto Add Filter with a storage rule: written straight into its folder",
      Path(v.path).parent == ACE and Path(v.path).exists(), v.path)
check("...with the filter on it", v.tags == ["ace"], str(v.tags))
check("...and never moved afterwards", v.id not in moves, str(moves))

auto["tags"] = []
time.sleep(1.1)       # files are named by the second
v = clips.trigger_clip(cfg.id, indicator_id=None, extra_tags=["Ace"])
check("cli --filter counts too", Path(v.path).parent == ACE and "ace" in [t.casefold() for t in v.tags], f"{v.path} {v.tags}")

time.sleep(1.1)
v = clips.trigger_clip(cfg.id, indicator_id=None, extra_tags=["Broken"])
check("a folder that can't be made falls back to the clips folder", Path(v.path).parent == work / "clips", v.path)

print("ALL PASS" if not fails else f"{len(fails)} FAILED")
os._exit(1 if fails else 0)
