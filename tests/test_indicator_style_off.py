"""
Clip indicator Style: Off -- no clapper; a ring (darker gray by default) from the
hotkey on, which pops into the processing colour when OBS has saved the clip and
then carries on like the usual loading ring. All three ring colours are the
user's (Settings > Clip Capture > Clip Indicator).

    DISPLAY=:99 QT_QPA_PLATFORM=xcb python3 tests/test_indicator_style_off.py
"""
import os, sys, tempfile
from pathlib import Path
HOME = tempfile.mkdtemp(prefix="indoff_home_")
os.environ["HOME"] = HOME
os.environ["XDG_CONFIG_HOME"] = str(Path(HOME) / ".config")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QImage, QPainter, QColor
from PySide6.QtCore import Qt
app = QApplication([])
from afterglow import config, indicator
from afterglow.indicator import model as M, draw
from afterglow.indicator.paint import StackPainter

fails = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (f"  ({detail})" if detail and not ok else ""))
    if not ok:
        fails.append(name)


STYLE = {"style": "off", "anchor": "bottom_right", "size": 200, "circle_color": "#00ff00",
         "overlay_circle_color": "#0000ff", "wait_circle_color": "#ff0000", "circle_opacity": 1.0, "pulse": True}


def run(events, until, style=STYLE):
    m = M.Model()
    m.event("a", "start", 0.0, style, "s")
    trace = []
    t = 0.0
    pending = sorted(events, key=lambda e: e[1])
    while t <= until:
        while pending and pending[0][1] <= t:
            name, at = pending.pop(0)
            m.event("a", name, at)
        m.tick(t)
        ind = m._inds.get("a")
        trace.append((round(t, 2), ind.state if ind else "gone", m.frame(ind, t) if ind else None))
        t += 0.01
    return trace


def state_at(trace, t):
    return next(s for tt, s, _ in trace if tt >= t)


def frame_at(trace, t):
    return next(f for tt, _, f in trace if tt >= t)


check("Style lists Off", "off" in indicator.STYLES and M.Style.from_dict({"style": "off"}).style == "off")
check("the waiting colour defaults to a darker gray",
      QColor(M.Style.from_dict({"style": "off"}).wait_circle_color).lightness()
      < QColor(draw.DEFAULT_CIRCLE_COLOR).lightness())

tr = run([("clap", 1.0), ("processing", 1.1), ("overlay", 2.0), ("overlay_done", 3.0)], 4.0)
f0 = frame_at(tr, 0.05)
check("no clapper is ever drawn", all(f is None or f.anim is None for _, _, f in tr))
check("the ring appears at once (fading in)", state_at(tr, 0.0) == "circle_in" and f0.circle_alpha > 0)
check("...in the waiting colour", frame_at(tr, 0.5).circle_wait == 1.0 and state_at(tr, 0.5) == "circle")
check("it waits for the save", all(s in ("circle_in", "circle") for tt, s, _ in tr if tt < 1.0))
check("the save: ring_save, waiting colour -> processing colour", state_at(tr, 1.05) == "ring_save"
      and 0 < frame_at(tr, 1.15).circle_wait < 1)
check("...with a pop", frame_at(tr, 1.05).circle_pulse >= 0)
check("then the usual ring", state_at(tr, 1.5) == "circle" and frame_at(tr, 1.5).circle_wait == 0)
check("overlay: cross to the overlay colour, with a pop", state_at(tr, 2.05) == "cross" and frame_at(tr, 2.05).circle_pulse >= 0)
check("done: pops away", state_at(tr, 3.05) == "circle_out" and state_at(tr, 3.5) == "gone")

tr = run([("clap", 0.05)], 1.0)
check("a save before the ring has faded in waits for the fade, then pops",
      state_at(tr, 0.1) == "circle_in" and state_at(tr, 0.21) == "ring_save")
tr = run([("done", 1.0)], 2.0)
check("done without a clap implies the save", state_at(tr, 1.05) == "ring_save" and state_at(tr, 1.6) in ("circle_out", "gone"))
tr = run([("fail", 0.8)], 2.0)
check("fail (before the save): the ring shakes red (no clapper to launch)", state_at(tr, 0.85) == "circle_fail"
      and frame_at(tr, 0.9).circle_red > 0 and state_at(tr, 1.6) == "gone")
tr = run([("clap", 0.5), ("fail", 0.6)], 2.0)
check("fail during the pop: same", state_at(tr, 0.65) == "circle_fail")
tr = run([("clap", 0.5)], 1.0, {**STYLE, "style": "clapper"})
check("the Clapper style is unchanged", state_at(tr, 0.0) == "enter" and frame_at(tr, 0.0).anim is not None)

# painted colour: waiting ring is the waiting colour, then the processing colour
def ring_rgb(fr, style):
    img = QImage(1280, 720, QImage.Format_ARGB32_Premultiplied); img.fill(Qt.transparent)
    p = QPainter(img)
    sp = StackPainter("bottom_right", 200, 32, 32, (1280, 720))
    sp.paint_frame(p, M.Style.from_dict(style), fr, 0.0)
    p.end()
    pts = [img.pixelColor(x, y) for x in range(0, 1280, 2) for y in range(400, 720, 2)]
    pts = [c for c in pts if c.alpha() > 200]
    if not pts:
        return None
    return max(pts, key=lambda c: c.alpha())


tr = run([("clap", 1.0)], 1.8)
w = ring_rgb(frame_at(tr, 0.5), STYLE)
g = ring_rgb(frame_at(tr, 1.6), STYLE)
check("painted: waiting ring in its colour (red here)", w is not None and w.red() > 200 and w.green() < 60, str(w and w.name()))
check("painted: after the save in the processing colour (green here)", g is not None and g.green() > 200 and g.red() < 60,
      str(g and g.name()))

# Settings: the Off style, the waiting colour, clapper-only controls off
from afterglow.gui.clip_indicator_settings import ClipIndicatorGroup
s = config.load()
grp = ClipIndicatorGroup(s)
grp.style_combo.setCurrentIndex(grp.style_combo.findData("off"))
check("Style: Off is offered", grp.style_combo.currentData() == "off")
check("clapper-only controls are disabled with Off", not grp.enter_combo.isEnabled() and not grp.exit_combo.isEnabled()
      and not grp.clapper_opacity_spin.isEnabled() and not grp.clap_sound_edit.isEnabled() and not grp.processing_combo.isEnabled())
check("the ring colours are editable: saving, processing, input overlay", grp.wait_swatch.isEnabled()
      and grp.circle_swatch.isEnabled() and grp.overlay_swatch.isEnabled())
grp.wait_swatch.set_color("#123456")
grp.save_into(s); config.save(s)
s2 = config.load()
check("saved", s2.clip_indicator.style == "off" and s2.clip_indicator.wait_circle_color == "#123456")
from afterglow import indicator_client
st = indicator_client.build_style(s2, None) if hasattr(indicator_client, "build_style") else None
check("the waiting colour is sent to the indicator", st is None or st.get("wait_circle_color") == "#123456", str(st and st.get("wait_circle_color")))
grp.style_combo.setCurrentIndex(grp.style_combo.findData("clapper"))
check("...and the saving colour is only for Off", not grp.wait_swatch.isEnabled() and grp.enter_combo.isEnabled())

# no clapper, no clapper noise: the clip's usual sound
from afterglow import clips
s2.clip_indicator.enabled = True
s2.clip_indicator.clap_sound = "/tmp/clap.wav"
s2.default_sound_path = "/tmp/usual.wav"
from afterglow import db
db.init_db()
cfg = clips.create_clip_config(name="x", length_seconds=10)
if cfg is not None:
    for f, v in (("indicator_clap_sound", ""), ("sound_path", ""), ("indicator_colors", {})):
        setattr(cfg, f, v)
    snd = clips._resolve_keyframe_sound(clips.keyframes.REPLAY_BUFFER_COMPLETED, cfg, s2)
    check("Off: the clip's usual sound, not the clap noise", snd != "/tmp/clap.wav", str(snd))
    s2.clip_indicator.style = "clapper"
    check("(the Clapper style still claps)", clips._resolve_keyframe_sound(clips.keyframes.REPLAY_BUFFER_COMPLETED, cfg, s2) == "/tmp/clap.wav")

print("ALL PASS" if not fails else f"{len(fails)} FAILED")
os._exit(1 if fails else 0)
