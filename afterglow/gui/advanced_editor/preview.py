"""
The Advanced Editor's preview: plays the timeline through the SAME
renderer that Save uses (afterglow.nle.render), so the preview is exactly
what gets saved, with audio through QAudioSink.

Transform/crop handles: when one segment with a picture is selected and
under the playhead, its box is drawn over the preview. Drag inside to
move, drag a corner to scale, drag the round handle above it to rotate.
With Crop on, the edge handles crop instead. If a property has keyframes,
dragging sets a keyframe at the playhead (see
EditorController.animated_fn). Clicking a picture selects its segment.
"""
from __future__ import annotations

import copy
import math

from PySide6.QtCore import QElapsedTimer, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPen, QPolygonF, QTransform
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPlainTextEdit, QSizePolicy, QVBoxLayout, QWidget

from ... import config as config_module
from ...nle import ops
from ...nle import render as nle_render
from ...nle.model import EPS, KIND_IMAGE, KIND_TEXT, Project, Segment
from ..custom_button import CustomButton
from ..rounded_rect import rounded_rect_path
from ..theme import Theme
from . import icons
from .controller import EditorController, probe_cached
from .timeline import format_time

try:
    from PySide6.QtMultimedia import QAudioFormat, QAudioSink, QMediaDevices
except Exception:          # QtMultimedia missing -> silent preview
    QAudioSink = None

AUDIO_CHUNK = 1024
AUDIO_BUFFER_SEC = 0.12
AUDIO_START_TIMEOUT_NS = 3_000_000_000
HANDLE_R = 6


PLAY_DECODE_BUDGET = 0.022     # seconds of decoding per shown frame while playing


class AudioOut:
    """Push-mode stereo float output at the renderer's rate.

    The output stream is kept open between plays (fed silence while
    paused, closed after IDLE_CLOSE_SEC idle): opening a stream can take a
    noticeable moment on some systems, and paying that on every press of
    Space made playback start late. Timing: every byte written is
    counted, so when playback starts the position of its first real
    sample in the stream is known exactly; the device's processed count
    passing that point is "the first sample is audible now"."""

    IDLE_CLOSE_SEC = 20.0

    def __init__(self):
        self.sink = None
        self.io = None
        self.pos = 0.0            # timeline time of the next sample to write
        self.playing = False
        self._written_us = 0
        self._content_us = 0
        self._last_pu = -1
        self._last_pu_ns = 0
        if QAudioSink is None:
            return
        dev = QMediaDevices.defaultAudioOutput()
        if dev.isNull():
            return
        fmt = QAudioFormat()
        fmt.setSampleRate(nle_render.RATE)
        fmt.setChannelCount(2)
        fmt.setSampleFormat(QAudioFormat.Float)
        if not dev.isFormatSupported(fmt):
            return
        self.sink = QAudioSink(dev, fmt)
        self.sink.setBufferSize(int(nle_render.RATE * AUDIO_BUFFER_SEC) * 8)

    @property
    def available(self) -> bool:
        return self.sink is not None

    @property
    def is_open(self) -> bool:
        return self.io is not None

    def open(self) -> None:
        if self.sink is None or self.io is not None:
            return
        self.io = self.sink.start()
        self._written_us = 0
        self._last_pu = -1

    def close(self) -> None:
        if self.sink is not None and self.io is not None:
            self.sink.stop()
        self.io = None
        self.playing = False

    def start(self, t: float) -> None:
        """Begin writing timeline audio from t (opening the stream if needed)."""
        self.open()
        if self.io is None:
            return
        self.pos = t
        self.playing = True
        self._content_us = self._written_us
        self._last_pu = -1

    def pause(self) -> None:
        self.playing = False

    def _write(self, data) -> None:
        self.io.write(data.tobytes())
        self._written_us += int(round(data.shape[0] * 1e6 / nle_render.RATE))

    def feed(self, renderer, end_t: float) -> None:
        if self.io is None:
            return
        # Write whatever room the device reports (it can be smaller than one
        # chunk -- waiting for a full chunk could starve it entirely).
        free = self.sink.bytesFree() // 8
        import numpy as np
        while free >= 64:
            n = min(free, AUDIO_CHUNK)
            if self.playing and self.pos < end_t:
                data = renderer.audio(self.pos, n)
                self.pos += n / nle_render.RATE
            else:
                data = np.zeros((n, 2), np.float32)
            self._write(data)
            free -= n

    def played_seconds(self, now_ns: int) -> "float | None":
        """Seconds of the current playback actually heard so far
        (interpolated between the device's coarse updates), or None until
        its first sample reaches the speaker."""
        if self.io is None or not self.playing:
            return None
        pu = self.sink.processedUSecs()
        if pu <= self._content_us:
            return None
        if pu != self._last_pu:
            self._last_pu = pu
            self._last_pu_ns = now_ns
        return (pu - self._content_us) / 1e6 + min(0.04, (now_ns - self._last_pu_ns) / 1e9)


class PreviewCanvas(QWidget):
    """The preview image, as large as fits, + the transform overlay."""

    def __init__(self, panel: "PreviewPanel"):
        super().__init__(panel)
        self.panel = panel
        self.ctl = panel.ctl
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMinimumSize(200, 120)
        self.setFocusPolicy(Qt.ClickFocus)
        self.image = None
        self.crop_mode = False
        self._drag = None
        self._hover_handle = None

    # ---- geometry --------------------------------------------------------
    def frame_rect(self) -> QRectF:
        p = self.ctl.project
        if p is None:
            return QRectF(self.rect())
        ar = p.width / max(p.height, 1)
        w, h = self.width(), self.height()
        if w / max(h, 1) > ar:
            fw, fh = h * ar, h
        else:
            fw, fh = w, w / ar
        return QRectF((w - fw) / 2, (h - fh) / 2, fw, fh)

    def canvas_to_widget(self) -> QTransform:
        p = self.ctl.project
        fr = self.frame_rect()
        k = fr.width() / max(p.width, 1)
        tr = QTransform()
        tr.translate(fr.left(), fr.top())
        tr.scale(k, k)
        return tr

    def seg_geometry(self, seg: Segment):
        """(transform canvas->widget for the segment's local box, box QRectF)
        mirroring Renderer._draw_segment / _draw_picture / _draw_text."""
        p = self.ctl.project
        local = self.ctl.playhead - seg.start
        kf = seg.keyframes
        trf = seg.transform
        x = nle_render.eval_keyframes(kf.get("x"), local, trf.x)
        y = nle_render.eval_keyframes(kf.get("y"), local, trf.y)
        scale = nle_render.eval_keyframes(kf.get("scale"), local, trf.scale) * nle_render.zoom_factor(seg, local)
        rot = nle_render.eval_keyframes(kf.get("rotation"), local, trf.rotation)
        cw, ch = p.width, p.height
        part = next((pt for pt in seg.parts if pt.has_video and pt.visible and pt.active_at(local)), None)
        if part is None:
            return None
        if part.kind == KIND_TEXT:
            st = nle_render.shown_text_style(seg, part.text, local)      # a Timer: its current time
            if st is None:
                return None
            lay = nle_render.text_layout(st, ch)
            r = nle_render.bubble_body(lay) if st.bubble else lay["rect"].adjusted(-4, -2, 4, 2)
            bw, bh = r.width(), r.height()
        else:
            if part.kind == KIND_IMAGE:
                from PySide6.QtGui import QImageReader
                sz = QImageReader(part.source).size()
                sw, sh = max(sz.width(), 1), max(sz.height(), 1)
            else:
                info = probe_cached(part.source)
                sw, sh = max(info.get("width") or 1, 1), max(info.get("height") or 1, 1)
            crop_w = max(1e-6, 1 - trf.crop_left - trf.crop_right) * sw
            crop_h = max(1e-6, 1 - trf.crop_top - trf.crop_bottom) * sh
            fit = min(cw / crop_w, ch / crop_h)
            bw, bh = crop_w * fit, crop_h * fit
        t = QTransform()
        t.translate(cw / 2 + x * cw, ch / 2 + y * ch)
        t.rotate(rot)
        t.scale(scale, scale)
        return t * self.canvas_to_widget(), QRectF(-bw / 2, -bh / 2, bw, bh), part.kind

    def target_segment(self) -> "Segment | None":
        sel = self.ctl.selected_segments()
        if len(sel) != 1:
            return None
        s = sel[0]
        if not s.has_video or not s.covers(self.ctl.playhead) or not s.visible:
            return None
        return s

    def tail_point(self, seg: Segment) -> "QPointF | None":
        """Widget position of a speech/thought bubble's tail tip, or None."""
        part = next((pt for pt in seg.parts if pt.kind == KIND_TEXT and pt.text and pt.text.bubble), None)
        if part is None:
            return None
        p = self.ctl.project
        local = self.ctl.playhead - seg.start
        kf = seg.keyframes
        tx = nle_render.eval_keyframes(kf.get("tail_x"), local, part.text.tail_x) \
            + nle_render.eval_keyframes(kf.get("x"), local, seg.transform.x)
        ty = nle_render.eval_keyframes(kf.get("tail_y"), local, part.text.tail_y) \
            + nle_render.eval_keyframes(kf.get("y"), local, seg.transform.y)
        return self.canvas_to_widget().map(QPointF(p.width / 2 + tx * p.width, p.height / 2 + ty * p.height))

    def _handles(self, geo, seg: "Segment | None" = None):
        tr, box, kind = geo
        pts = {
            "tl": box.topLeft(), "tr": box.topRight(), "br": box.bottomRight(), "bl": box.bottomLeft(),
        }
        if self.crop_mode and kind != KIND_TEXT:
            pts = {
                "cl": QPointF(box.left(), box.center().y()), "cr": QPointF(box.right(), box.center().y()),
                "ct": QPointF(box.center().x(), box.top()), "cb": QPointF(box.center().x(), box.bottom()),
            }
        out = {k: tr.map(v) for k, v in pts.items()}
        if not self.crop_mode:
            top_mid = tr.map(QPointF(box.center().x(), box.top()))
            center = tr.map(box.center())
            d = top_mid - center
            n = math.hypot(d.x(), d.y()) or 1.0
            out["rot"] = top_mid + QPointF(d.x() / n * 26, d.y() / n * 26)
            tip = self.tail_point(seg) if seg is not None else None
            if tip is not None:
                out["tail"] = tip
        return out

    # ---- input overlay pieces (attached to the selected clip) ---------------
    def _overlay_part(self, seg: Segment):
        local = self.ctl.playhead - seg.start
        return next((pt for pt in seg.parts if pt.has_video and pt.visible and pt.overlays and pt.active_at(local)), None)

    @staticmethod
    def _piece_px(o) -> "tuple[int, int]":
        if o.width and o.height:
            return o.width, o.height
        try:
            info = probe_cached(o.source)
            return max(info.get("width") or 1, 1), max(info.get("height") or 1, 1)
        except Exception:
            return 1, 1

    def piece_geometry(self, seg: Segment, o):
        """(transform piece box -> widget, piece box, kind) of the attached
        piece `o` -- mirrors Renderer._draw_overlays -- plus the video box size."""
        geo = self.seg_geometry(seg)
        if geo is None:
            return None
        tr, vbox, kind = geo
        bw, bh = vbox.width(), vbox.height()
        pw, ph = self._piece_px(o)
        Wd = o.w * bw
        Hd = Wd * ph / max(1, pw)
        t = QTransform()
        t.translate((o.x - 0.5) * bw + Wd / 2, (o.y - 0.5) * bh + Hd / 2)
        t.rotate(o.rotation)
        return t * tr, QRectF(-Wd / 2, -Hd / 2, Wd, Hd), kind

    def _visible_pieces(self, seg: Segment) -> list:
        part = self._overlay_part(seg)
        return [o for o in part.overlays if o.visible] if part is not None and self.panel.overlay_shown() else []

    def _piece_target(self, pos: QPointF):
        """(segment, piece name, handle) under `pos`, or None. The picked
        piece's handles first, then any piece's body (topmost last-drawn first)."""
        seg = self.target_segment()
        if seg is None or self.crop_mode:
            return None
        pieces = self._visible_pieces(seg)
        pick = self.ctl.overlay_pick
        for o in pieces:
            if o.name != pick:
                continue
            geo = self.piece_geometry(seg, o)
            if geo is None:
                continue
            for name, pt in self._handles(geo).items():
                if abs(pt.x() - pos.x()) <= HANDLE_R + 3 and abs(pt.y() - pos.y()) <= HANDLE_R + 3:
                    return seg, o.name, name
        for o in reversed(pieces):
            geo = self.piece_geometry(seg, o)
            if geo is None:
                continue
            inv, ok = geo[0].inverted()
            if ok and geo[1].contains(inv.map(pos)):
                return seg, o.name, "move"
        return None

    def _start_piece_drag(self, seg: Segment, name: str, handle: str, pos: QPointF) -> None:
        if seg.locked:
            return
        o = next((o for pt in seg.parts for o in pt.overlays if o.name == name), None)
        part = self._overlay_part(seg)
        vgeo = self.seg_geometry(seg)
        geo = self.piece_geometry(seg, o) if o is not None else None
        if o is None or part is None or vgeo is None or geo is None:
            return
        self.ctl.pick_overlay(name)
        pw, ph = self._piece_px(o)
        self._drag = {
            "piece": True, "seg_id": seg.id, "name": name, "handle": handle, "press": pos,
            "center": geo[0].map(geo[1].center()), "orig": (o.x, o.y, o.w, o.rotation),
            "vinv": vgeo[0].inverted()[0], "bw": vgeo[1].width(), "bh": vgeo[1].height(), "pw": pw, "ph": ph,
        }
        self.ctl.begin("Input overlay")

    def _drag_piece(self, d, pos: QPointF, event) -> None:
        x0, y0, w0, r0 = d["orig"]
        bw, bh, pw, ph = d["bw"], d["bh"], d["pw"], d["ph"]
        h = d["handle"]
        if h == "move":
            lp0, lp1 = d["vinv"].map(d["press"]), d["vinv"].map(pos)
            values = {"x": x0 + (lp1.x() - lp0.x()) / bw, "y": y0 + (lp1.y() - lp0.y()) / bh}
        elif h == "rot":
            c = d["center"]
            a0 = math.degrees(math.atan2(d["press"].y() - c.y(), d["press"].x() - c.x()))
            a1 = math.degrees(math.atan2(pos.y() - c.y(), pos.x() - c.x()))
            r = (r0 + (a1 - a0) + 180) % 360 - 180
            if event.modifiers() & Qt.ShiftModifier:
                r = round(r / 15) * 15
            elif abs(r) < 2:
                r = 0.0
            values = {"rotation": r}
        else:                                   # a corner: resize about the piece's centre
            c = d["center"]
            d0 = math.hypot(d["press"].x() - c.x(), d["press"].y() - c.y()) or 1.0
            d1 = math.hypot(pos.x() - c.x(), pos.y() - c.y())
            w1 = max(0.01, w0 * d1 / d0)
            Wd0, Wd1 = w0 * bw, w1 * bw
            cx = (x0 - 0.5) * bw + Wd0 / 2
            cy = (y0 - 0.5) * bh + Wd0 * ph / max(1, pw) / 2
            values = {"w": w1, "x": (cx - Wd1 / 2) / bw + 0.5, "y": (cy - Wd1 * ph / max(1, pw) / 2) / bh + 0.5}
        sid, name = d["seg_id"], d["name"]
        self.ctl.live_preview(lambda proj: ops.set_overlay(proj, [sid], name, **values))

    # ---- paint -------------------------------------------------------------
    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        # Only the video's own frame is drawn -- no dark letterbox bars around
        # it; the panel shows through the spare space.
        if self.ctl.project is None:
            p.fillRect(self.rect(), QColor(8, 8, 10))
            p.setPen(QColor(160, 160, 160))
            p.drawText(self.rect(), Qt.AlignCenter, "No project open")
            p.end()
            return
        fr = self.frame_rect()
        if self.image is not None:
            p.drawImage(fr, self.image)
        else:
            p.fillRect(fr, QColor(0, 0, 0))
        seg = self.target_segment()
        if seg is not None:
            geo = self.seg_geometry(seg)
            if geo is not None:
                tr, box, kind = geo
                poly = tr.map(QPolygonF(box))
                p.setPen(QPen(QColor(255, 255, 255, 220), 1.5, Qt.DashLine if self.crop_mode else Qt.SolidLine))
                p.setBrush(Qt.NoBrush)
                p.drawPolygon(poly)
                hs = {} if self._visible_pieces(seg) and self.ctl.overlay_pick else self._handles(geo, seg)
                if "tail" in hs:
                    p.setPen(QPen(QColor(255, 180, 60, 200), 1.2, Qt.DashLine))
                    p.drawLine(tr.map(box.center()), hs["tail"])
                if "rot" in hs:
                    top_mid = tr.map(QPointF(box.center().x(), box.top()))
                    p.drawLine(top_mid, hs["rot"])
                for name, pt in hs.items():
                    active = name == self._hover_handle
                    p.setPen(QPen(QColor(0, 0, 0, 200), 1))
                    p.setBrush(QColor("#ffd43b") if active else QColor("white"))
                    if name == "tail":
                        p.setBrush(QColor("#ffd43b") if active else QColor("#ff9f1c"))
                        p.drawPolygon(QPolygonF([QPointF(pt.x(), pt.y() - HANDLE_R - 2), QPointF(pt.x() + HANDLE_R + 2, pt.y()),
                                                 QPointF(pt.x(), pt.y() + HANDLE_R + 2), QPointF(pt.x() - HANDLE_R - 2, pt.y())]))
                    elif name == "rot":
                        p.drawEllipse(pt, HANDLE_R, HANDLE_R)
                    else:
                        p.drawRect(QRectF(pt.x() - HANDLE_R, pt.y() - HANDLE_R, 2 * HANDLE_R, 2 * HANDLE_R))
            self._paint_pieces(p, seg)
        p.end()

    def _paint_pieces(self, p: QPainter, seg: Segment) -> None:
        cyan = QColor("#4dd0e1")
        for o in self._visible_pieces(seg):
            geo = self.piece_geometry(seg, o)
            if geo is None:
                continue
            tr, box, _k = geo
            picked = o.name == self.ctl.overlay_pick
            p.setPen(QPen(cyan, 1.6 if picked else 1.0, Qt.SolidLine if picked else Qt.DashLine))
            p.setBrush(Qt.NoBrush)
            p.drawPolygon(tr.map(QPolygonF(box)))
            if not picked:
                continue
            hs = self._handles(geo)
            top_mid = tr.map(QPointF(box.center().x(), box.top()))
            p.drawLine(top_mid, hs["rot"])
            for name, pt in hs.items():
                p.setPen(QPen(QColor(0, 0, 0, 200), 1))
                p.setBrush(QColor("#ffd43b") if name == self._hover_handle else cyan)
                if name == "rot":
                    p.drawEllipse(pt, HANDLE_R, HANDLE_R)
                else:
                    p.drawRect(QRectF(pt.x() - HANDLE_R, pt.y() - HANDLE_R, 2 * HANDLE_R, 2 * HANDLE_R))

    # ---- mouse -------------------------------------------------------------
    def _hit_handle(self, pos: QPointF):
        seg = self.target_segment()
        if seg is None:
            return None, None
        geo = self.seg_geometry(seg)
        if geo is None:
            return None, None
        for name, pt in self._handles(geo, seg).items():
            if abs(pt.x() - pos.x()) <= HANDLE_R + 3 and abs(pt.y() - pos.y()) <= HANDLE_R + 3:
                return seg, name
        tr, box, _k = geo
        inv, ok = tr.inverted()
        if ok and box.contains(inv.map(pos)):
            return seg, "move"
        return seg, None

    def _segment_at(self, pos: QPointF) -> "Segment | None":
        p = self.ctl.project
        for track in p.tracks:                      # top track first = drawn on top
            for s in track.segments:
                if not (s.visible and s.has_video and s.covers(self.ctl.playhead)):
                    continue
                geo = self.seg_geometry(s)
                if geo is None:
                    continue
                tr, box, _k = geo
                inv, ok = tr.inverted()
                if ok and box.contains(inv.map(pos)):
                    return s
        return None

    def contextMenuEvent(self, event) -> None:
        """Right-click an element: Copy/Paste Colors and Properties, etc."""
        if self.ctl.project is None:
            return
        pos = QPointF(event.pos())
        s = self._segment_at(pos)
        if s is None:
            return
        if s.id not in self.ctl.selection:
            self.ctl.set_selection([s.id], anchor=s.id)
        from PySide6.QtWidgets import QMenu
        from ..video_card import _menu_stylesheet
        from .timeline import add_style_actions
        from ... import config as config_module
        menu = QMenu(self)
        menu.setStyleSheet(_menu_stylesheet(config_module.load_readonly().appearance))
        add_style_actions(menu, self.ctl)
        menu.addSeparator()
        menu.addAction("Copy\tCtrl+C", self.ctl.copy)
        menu.addAction("Duplicate\tCtrl+D", self.ctl.duplicate)
        menu.addAction("Delete\tDel", self.ctl.delete)
        menu.exec(event.globalPos())

    def mousePressEvent(self, event) -> None:
        if self.ctl.project is None or event.button() != Qt.LeftButton:
            return
        pos = event.position()
        hit = self._piece_target(pos)
        if hit is not None:
            self._start_piece_drag(*hit, pos)
            return
        seg, handle = self._hit_handle(pos)
        if self.ctl.overlay_pick is not None:
            self.ctl.pick_overlay(None)
        if handle is None or handle == "move":
            # A plain click selects the TOPMOST element under the cursor --
            # even when another (e.g. the full-frame video underneath) is
            # selected and would otherwise have claimed the click as a move.
            s = self._segment_at(pos)
            if s is not None:
                if s.id not in self.ctl.selection or len(self.ctl.selection) != 1:
                    self.ctl.set_selection([s.id], anchor=s.id)
                seg, handle = s, "move"
            else:
                self.ctl.set_selection([])
                return
        if seg.locked:
            return
        geo = self.seg_geometry(seg)
        if geo is None:
            return
        tr, box, kind = geo
        center = tr.map(box.center())
        local = self.ctl.playhead - seg.start
        kf = seg.keyframes
        t = seg.transform
        self._drag = {
            "seg_id": seg.id, "handle": handle, "press": pos, "center": center,
            # just this element's animatable state: restored before every
            # drag step (restoring the whole project each step was slow)
            "orig": (copy.deepcopy(seg.keyframes), copy.deepcopy(seg.transform),
                     [(pt.text.tail_x, pt.text.tail_y) if pt.text is not None else None for pt in seg.parts]),
            "x": nle_render.eval_keyframes(kf.get("x"), local, t.x),
            "y": nle_render.eval_keyframes(kf.get("y"), local, t.y),
            "scale": nle_render.eval_keyframes(kf.get("scale"), local, t.scale),
            "rotation": nle_render.eval_keyframes(kf.get("rotation"), local, t.rotation),
            "crop": (t.crop_left, t.crop_top, t.crop_right, t.crop_bottom),
            "tail": self._tail_values(seg, local),
            "inv": tr.inverted()[0], "box": QRectF(box),
        }
        self.ctl.begin("Crop" if handle.startswith("c") and len(handle) == 2
                       else "Move tail" if handle == "tail" else "Transform")

    @staticmethod
    def _tail_values(seg: Segment, local: float):
        part = next((pt for pt in seg.parts if pt.kind == KIND_TEXT and pt.text), None)
        if part is None:
            return (0.0, 0.0)
        kf = seg.keyframes
        return (nle_render.eval_keyframes(kf.get("tail_x"), local, part.text.tail_x),
                nle_render.eval_keyframes(kf.get("tail_y"), local, part.text.tail_y))

    def mouseMoveEvent(self, event) -> None:
        pos = event.position()
        d = self._drag
        if d is not None and d.get("piece"):
            self._drag_piece(d, pos, event)
            return
        if d is None:
            hit = self._piece_target(pos)
            _seg, h = (hit[0], hit[2]) if hit is not None else self._hit_handle(pos)
            if h != self._hover_handle:
                self._hover_handle = h
                self.update()
            self.setCursor({None: Qt.ArrowCursor, "move": Qt.SizeAllCursor, "rot": Qt.CrossCursor,
                            "tail": Qt.PointingHandCursor}.get(
                h, Qt.SizeFDiagCursor if h in ("tl", "br") else Qt.SizeBDiagCursor if h in ("tr", "bl")
                else Qt.SizeHorCursor if h in ("cl", "cr") else Qt.SizeVerCursor))
            return
        p = self.ctl.project
        k = self.frame_rect().width() / max(p.width, 1)
        h = d["handle"]
        sid = d["seg_id"]
        values = {}
        if h == "move":
            dx = (pos.x() - d["press"].x()) / k / p.width
            dy = (pos.y() - d["press"].y()) / k / p.height
            nx, ny = d["x"] + dx, d["y"] + dy
            if not (event.modifiers() & Qt.AltModifier):     # snap to center
                if abs(nx) < 0.012:
                    nx = 0.0
                if abs(ny) < 0.012:
                    ny = 0.0
            values = {"x": nx, "y": ny}
        elif h == "tail":
            dx = (pos.x() - d["press"].x()) / k / p.width
            dy = (pos.y() - d["press"].y()) / k / p.height
            values = {"tail_x": d["tail"][0] + dx, "tail_y": d["tail"][1] + dy}
        elif h in ("tl", "tr", "br", "bl"):
            c = d["center"]
            d0 = math.hypot(d["press"].x() - c.x(), d["press"].y() - c.y()) or 1.0
            d1 = math.hypot(pos.x() - c.x(), pos.y() - c.y())
            values = {"scale": max(0.02, d["scale"] * d1 / d0)}
        elif h == "rot":
            c = d["center"]
            a0 = math.degrees(math.atan2(d["press"].y() - c.y(), d["press"].x() - c.x()))
            a1 = math.degrees(math.atan2(pos.y() - c.y(), pos.x() - c.x()))
            r = d["rotation"] + (a1 - a0)
            r = (r + 180) % 360 - 180
            if event.modifiers() & Qt.ShiftModifier:
                r = round(r / 15) * 15
            elif abs(r) < 2:
                r = 0.0
            values = {"rotation": r}
        else:
            # crop: movement in the box's own (unrotated) coordinates
            lp0 = d["inv"].map(d["press"])
            lp1 = d["inv"].map(pos)
            box = d["box"]
            cl, ct, cr, cb = d["crop"]
            full_w = box.width() / max(1e-6, 1 - cl - cr)
            full_h = box.height() / max(1e-6, 1 - ct - cb)
            dxl = (lp1.x() - lp0.x()) / full_w
            dyl = (lp1.y() - lp0.y()) / full_h
            if h == "cl":
                cl = min(max(0.0, cl + dxl), 0.95 - cr)
            elif h == "cr":
                cr = min(max(0.0, cr - dxl), 0.95 - cl)
            elif h == "ct":
                ct = min(max(0.0, ct + dyl), 0.95 - cb)
            elif h == "cb":
                cb = min(max(0.0, cb - dyl), 0.95 - ct)
            values = {"crop_left": cl, "crop_top": ct, "crop_right": cr, "crop_bottom": cb}

        def fn(proj):
            _t, seg_now = proj.find_segment(sid)
            if seg_now is None:
                return
            kfs, trf, tails = d["orig"]
            seg_now.keyframes = copy.deepcopy(kfs)
            seg_now.transform = copy.deepcopy(trf)
            for pt, tl in zip(seg_now.parts, tails):
                if tl is not None and pt.text is not None:
                    pt.text.tail_x, pt.text.tail_y = tl
            for prop, v in values.items():
                if prop.startswith("crop_"):
                    from ...nle import ops
                    ops.set_transform(proj, [sid], **{prop: v})
                else:
                    self.ctl.animated_fn([sid], prop, v)(proj)
        self.ctl.live_preview(fn)

    def mouseReleaseEvent(self, event) -> None:
        if self._drag is not None:
            self._drag = None
            self.ctl.end()

    # ---- in-place text editing (double-click a text element) --------------
    def mouseDoubleClickEvent(self, event) -> None:
        if self.ctl.project is None:
            return
        s = self._segment_at(event.position())
        if s is None or s.locked or not any(pt.kind == KIND_TEXT and pt.text for pt in s.parts):
            return
        self.ctl.set_selection([s.id], anchor=s.id)
        self.start_text_edit(s)

    def start_text_edit(self, seg: Segment) -> None:
        self.finish_text_edit(commit=True)
        geo = self.seg_geometry(seg)
        part = next((pt for pt in seg.parts if pt.kind == KIND_TEXT and pt.text), None)
        if geo is None or part is None:
            return
        tr, box, _k = geo
        area = tr.mapRect(box).toAlignedRect().adjusted(-6, -4, 6, 4)
        ed = _InlineTextEdit(self, part.text, commit=lambda: self.finish_text_edit(True),
                             cancel=lambda: self.finish_text_edit(False))
        k = self.frame_rect().width() / max(self.ctl.project.width, 1)
        ed.set_scale(None, self.ctl.project.height * math.hypot(tr.m11(), tr.m12()))
        ed.setGeometry(area.intersected(self.rect()) if area.width() > 60 else area.adjusted(-40, 0, 40, 0))
        ed.setPlainText(part.text.text)
        ed.selectAll()
        ed.show()
        ed.setFocus()
        self._editing = (seg.id, ed)

    _editing = None

    def finish_text_edit(self, commit: bool) -> None:
        if self._editing is None:
            return
        sid, ed = self._editing
        self._editing = None
        text = ed.toPlainText()
        ed.hide()
        ed.deleteLater()
        if not commit:
            return

        def fn(p):
            _, s = p.find_segment(sid)
            if s is None or s.locked:
                return
            for part in s.parts:
                if part.kind == KIND_TEXT and part.text is not None:
                    part.text.text = text
            s.name = text.split("\n")[0][:40] or "Text"
        self.ctl.perform("Edit text", fn)


class _InlineTextEdit(QPlainTextEdit):
    """Editor shown over a text element after a double-click. Enter
    commits, Shift+Enter adds a line, Esc cancels, clicking away commits."""

    def __init__(self, parent, style, commit, cancel):
        super().__init__(parent)
        self._commit, self._cancel = commit, cancel
        self._style = style
        self._done = False
        self.setFrameShape(QPlainTextEdit.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setStyleSheet("QPlainTextEdit { background: rgba(0, 0, 0, 150); color: white;"
                           " border: 2px solid #ffd43b; border-radius: 6px; }")
        self.document().setDocumentMargin(2)

    def set_scale(self, _unused, canvas_px_height: float) -> None:
        f = QFont(self._style.font_family)
        f.setPixelSize(max(10, int(self._style.font_size * canvas_px_height)))
        f.setBold(self._style.bold)
        f.setItalic(self._style.italic)
        self.setFont(f)
        opt = self.document().defaultTextOption()
        opt.setAlignment(Qt.AlignHCenter)
        self.document().setDefaultTextOption(opt)

    def event(self, event) -> bool:
        # Keep every key for the editor while typing (the page's shortcuts,
        # e.g. Esc = deselect, would otherwise take Esc/Delete/arrows).
        from PySide6.QtCore import QEvent
        if event.type() == QEvent.ShortcutOverride:
            event.accept()
            return True
        return super().event(event)

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key_Return, Qt.Key_Enter) and not (event.modifiers() & Qt.ShiftModifier):
            self._done = True
            self._commit()
            return
        if event.key() == Qt.Key_Escape:
            self._done = True
            self._cancel()
            return
        super().keyPressEvent(event)

    def focusOutEvent(self, event) -> None:
        super().focusOutEvent(event)
        if not self._done:
            self._done = True
            QTimer.singleShot(0, self._commit)


class PreviewPanel(QWidget):
    playing_changed = Signal(bool)

    def __init__(self, controller: EditorController, parent=None):
        super().__init__(parent)
        self.ctl = controller
        appearance = config_module.load_readonly().appearance
        self._appearance = appearance
        self._theme = Theme(appearance)
        self.renderer: "nle_render.Renderer | None" = None
        self.audio = AudioOut()
        self._playing = False
        self._clock = QElapsedTimer()
        self._t0 = 0.0
        self._own_move = False
        self._render_pending = False
        self._clock_mode = "wall"
        self._wall_base_ns = 0

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)
        self.canvas = PreviewCanvas(self)
        layout.addWidget(self.canvas, stretch=1)

        row = QHBoxLayout()
        row.setSpacing(6)
        text_c = appearance.card_text_color

        def btn(name, tip, slot, size=34):
            b = CustomButton()
            b.set_circular(size)
            b.set_icon_pixmap(icons.icon(name, text_c))
            b.setToolTip(tip)
            b.clicked.connect(slot)
            row.addWidget(b)
            return b
        self.time_label = QLabel("0:00.00 / 0:00.00")
        self.time_label.setStyleSheet(f"QLabel {{ color: {text_c}; font-family: monospace; }}")
        row.addWidget(self.time_label)
        # nle/speed_proxy.py: shown while a sped-up part's smooth-playback copy is being made
        self.proxy_label = QLabel("Preparing smooth playback…")
        self.proxy_label.setToolTip("A sped-up copy of the sped-up parts is being made so they play smoothly. "
                                    "Until it's ready they play from the original (choppier). "
                                    "Export always uses the original.")
        self.proxy_label.setStyleSheet(f"QLabel {{ color: {text_c}; font-size: 11px; }}")
        self.proxy_label.setVisible(False)
        row.addWidget(self.proxy_label)
        self._proxy_timer = QTimer(self)
        self._proxy_timer.setInterval(500)
        self._proxy_timer.timeout.connect(self._sync_proxy_label)
        self._proxy_timer.start()
        row.addStretch(1)
        btn("to_start", "Go to start (Home)", lambda: self.seek(0.0))
        btn("step_back", "Previous frame (,)", lambda: self.ctl.step_playhead(frames=-1))
        self.play_btn = btn("play", "Play / Pause (Space)", self.toggle_play, 42)
        btn("step_fwd", "Next frame (.)", lambda: self.ctl.step_playhead(frames=1))
        btn("to_end", "Go to end (End)", lambda: self.seek(self.ctl.project.duration if self.ctl.project else 0))
        row.addStretch(1)
        self.crop_btn = CustomButton("Crop")
        self.crop_btn.setCheckable(True)
        self.crop_btn.setToolTip("Crop handles on the selected picture (instead of move/scale/rotate)")
        self.crop_btn.toggled.connect(self._set_crop_mode)
        row.addWidget(self.crop_btn)
        self.overlay_btn = CustomButton("Overlay")
        self.overlay_btn.setCheckable(True)
        self.overlay_btn.setChecked(True)
        self.overlay_btn.setToolTip("Show / hide all input-overlay elements in the preview "
                                    "(they are never burned into the export)")
        self.overlay_btn.toggled.connect(self._set_overlay_shown)
        self.overlay_btn.hide()
        row.addWidget(self.overlay_btn)
        layout.addLayout(row)

        # While paused, keep the open audio stream fed with silence, and
        # close it after a while (see AudioOut).
        self._idle_timer = QTimer(self)
        self._idle_timer.setInterval(40)
        self._idle_timer.timeout.connect(self._idle_feed)
        self._idle_clock = QElapsedTimer()
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.PreciseTimer)
        self._timer.setInterval(4)
        self._timer.timeout.connect(self._tick)

        controller.changed.connect(self.request_frame)
        controller.previewed.connect(self.request_frame)
        controller.selection_changed.connect(self.canvas.update)
        controller.overlay_pick_changed.connect(self.canvas.update)
        controller.changed.connect(self._update_overlay_button)
        controller.playhead_changed.connect(self._on_playhead)
        controller.state_changed.connect(self._on_state)

    # ---- project ---------------------------------------------------------
    def _on_state(self) -> None:
        p = self.ctl.project
        if self.renderer is not None and (p is None or self.renderer.project is not p):
            self.stop()
            self.renderer.close()
            self.renderer = None
        if p is not None and self.renderer is None:
            self.renderer = nle_render.Renderer(p)
            self.renderer.speed_proxies = True     # sped-up parts play from a sped-up copy
            self.overlay_btn.blockSignals(True)
            self.overlay_btn.setChecked(bool(p.overlay_visible_by_default))
            self.overlay_btn.blockSignals(False)
            self.renderer.overlays = self.overlay_btn.isChecked()
            self.request_frame()
        self._update_overlay_button()
        self._update_time()

    def overlay_shown(self) -> bool:
        return self.renderer is None or self.renderer.overlays

    def _has_overlay(self) -> bool:
        p = self.ctl.project
        return p is not None and any(s.overlay_piece or ops.has_overlay(s) for s in p.all_segments())

    def _update_overlay_button(self) -> None:
        self.overlay_btn.setVisible(self._has_overlay())

    def _set_overlay_shown(self, on: bool) -> None:
        if self.renderer is not None:
            self.renderer.overlays = on
        if self.ctl.project is not None:
            self.ctl.project.overlay_visible_by_default = on
        self.request_frame()
        self.canvas.update()

    def _set_crop_mode(self, on: bool) -> None:
        self.canvas.crop_mode = on
        self.canvas.update()

    # ---- frames ------------------------------------------------------------
    def request_frame(self) -> None:
        if not self._render_pending:
            self._render_pending = True
            QTimer.singleShot(0, self._render_now)

    SCRUB_BUDGET = 0.03     # seconds of decoding per picture while scrubbing

    def _render_exact(self) -> None:
        self._scrub_budget = False
        self.request_frame()

    def _render_now(self) -> None:
        self._render_pending = False
        if self.renderer is None or self.ctl.project is None:
            self.canvas.image = None
            self.canvas.update()
            return
        fr = self.canvas.frame_rect()
        dpr = self.devicePixelRatioF()
        p = self.ctl.project
        w = int(min(p.width, fr.width() * dpr))
        h = int(min(p.height, fr.height() * dpr))
        if w < 4 or h < 4:
            return
        scrub = getattr(self, "_scrub_budget", False) and not self._playing
        prev_budget = self.renderer.decode_budget
        if scrub:
            self.renderer.decode_budget = self.SCRUB_BUDGET
        try:
            self.canvas.image = self.renderer.frame(self.ctl.playhead, w, h)
        except Exception:
            self.canvas.image = None
        finally:
            if scrub:
                self.renderer.decode_budget = prev_budget
        self.canvas.update()
        self._update_time()

    def _sync_proxy_label(self) -> None:
        from ...nle import speed_proxy
        p = self.ctl.project
        if p is not None and self.renderer is not None and not self._playing:
            # every sped-up part in the project, not just the one under the playhead
            for seg in p.all_segments():
                for part in seg.parts:
                    if part.kind == "av" and speed_proxy.wanted(part):
                        speed_proxy.lookup(part)
        busy = speed_proxy.pending() > 0 and self.renderer is not None
        if busy != self.proxy_label.isVisible():
            self.proxy_label.setVisible(busy)

    def _update_time(self) -> None:
        p = self.ctl.project
        if p is None:
            self.time_label.setText("0:00.00 / 0:00.00")
            return
        self.time_label.setText(f"{format_time(self.ctl.playhead, p.fps, True)} / {format_time(p.duration, p.fps, True)}")

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.request_frame()

    # ---- playback ----------------------------------------------------------
    @property
    def playing(self) -> bool:
        return self._playing

    def toggle_play(self) -> None:
        if self._playing:
            self.stop()
        else:
            self.play()

    def play(self) -> None:
        p = self.ctl.project
        if p is None or self.renderer is None or p.duration <= EPS:
            return
        if self.ctl.playhead >= p.duration - 1e-3:
            self._own_move = True
            self.ctl.set_playhead(0.0)
            self._own_move = False
        self._playing = True
        # decode what fits in a frame's time, never stall on a sped-up clip
        # (media.VideoSource.frame_at budget); exact frames again once stopped
        self.renderer.decode_budget = PLAY_DECODE_BUDGET
        self._t0 = self.ctl.playhead
        self._clock.start()
        self._start_clock()
        self.audio.feed(self.renderer, p.duration)
        self._timer.start()
        self.play_btn.set_icon_pixmap(icons.icon("pause", self._appearance.card_text_color))
        self.playing_changed.emit(True)

    def _start_clock(self) -> None:
        self._idle_timer.stop()
        has_sound = self.audio.available and self._timeline_has_audio()
        if has_sound:
            self.audio.start(self._t0)
            has_sound = self.audio.is_open
        self._clock_mode = "wait" if has_sound else "wall"
        self._wall_base_ns = 0

    def warm_up_audio(self) -> None:
        """Open the audio stream ahead of the first play (called when a
        project is shown), so the first Space press starts promptly."""
        if self.audio.available and not self.audio.is_open and not self._playing:
            self.audio.open()
            self._idle_clock.start()
            self._idle_timer.start()

    def release_audio(self) -> None:
        self._idle_timer.stop()
        if not self._playing:
            self.audio.close()

    def _idle_feed(self) -> None:
        if self._playing:
            return
        if not self.audio.is_open or self._idle_clock.elapsed() > AudioOut.IDLE_CLOSE_SEC * 1000:
            self.audio.close()
            self._idle_timer.stop()
            return
        self.audio.feed(self.renderer, 0.0)

    def _timeline_has_audio(self) -> bool:
        p = self.ctl.project
        return p is not None and any(s.has_audio and not s.muted for s in p.all_segments())

    def stop(self) -> None:
        if not self._playing:
            return
        self._playing = False
        self._timer.stop()
        self.audio.pause()
        if self.renderer is not None:
            self.renderer.decode_budget = None
            self.request_frame()             # the exact frame where it stopped
        if self.audio.is_open:
            self._idle_clock.start()
            self._idle_timer.start()
        self.play_btn.set_icon_pixmap(icons.icon("play", self._appearance.card_text_color))
        self.playing_changed.emit(False)

    def seek(self, t: float) -> None:
        self.ctl.set_playhead(t)

    def _on_playhead(self, t: float) -> None:
        if self._playing and not self._own_move:
            # The user moved the playhead while playing: continue from there.
            self._t0 = t
            self._clock.restart()
            self._start_clock()
        if not self._playing:
            # Scrubbing: while the playhead keeps moving, each picture gets a
            # small decode budget (the newest frame decoded by then -- a seek
            # into a 1 s keyframe interval of 1440p120 AV1 is up to 119 frames),
            # so the UI never stalls; once it rests, the exact frame follows.
            self._scrub_budget = True
            timer = self.__dict__.get("_exact_timer")
            if timer is None:
                timer = self._exact_timer = QTimer(self)
                timer.setSingleShot(True)
                timer.setInterval(140)
                timer.timeout.connect(self._render_exact)
            timer.start()
            self.request_frame()
        else:
            self._update_time()

    def _tick(self) -> None:
        p = self.ctl.project
        if p is None or self.renderer is None:
            self.stop()
            return
        now = self._clock.nsecsElapsed()
        # Clock: the audio device's own "played" position when there is
        # sound output (so picture and sound stay in sync whatever the
        # device's latency), waiting on the first frame until the device
        # starts pulling; the wall clock when there's no audio output or
        # it never starts.
        if self._clock_mode == "wait":
            played = self.audio.played_seconds(now)
            if played is not None:
                self._clock_mode = "audio"
            elif now > AUDIO_START_TIMEOUT_NS:
                self._clock_mode = "wall"
                self._wall_base_ns = now
        if self._clock_mode == "audio":
            played = self.audio.played_seconds(now)
            t = self._t0 + (played if played is not None else 0.0)
        elif self._clock_mode == "wall":
            t = self._t0 + (now - self._wall_base_ns) / 1e9
        else:
            t = self._t0
        end = p.duration
        if t >= end:
            t = end
        self.audio.feed(self.renderer, end)
        self._own_move = True
        self.ctl.set_playhead(t)
        self._own_move = False
        fr = self.canvas.frame_rect()
        dpr = self.devicePixelRatioF()
        w = int(min(p.width, fr.width() * dpr))
        h = int(min(p.height, fr.height() * dpr))
        if w >= 4 and h >= 4:
            try:
                self.canvas.image = self.renderer.frame(t, w, h)
            except Exception:
                pass
            self.canvas.update()
        if t >= end:
            self.stop()

    def shutdown(self) -> None:
        self.stop()
        self._idle_timer.stop()
        self.audio.close()
        if self.renderer is not None:
            self.renderer.close()
            self.renderer = None
