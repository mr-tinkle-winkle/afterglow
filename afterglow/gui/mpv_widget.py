"""
Embedded video preview/playback for the Editor page, via mpv's OpenGL
render API -- deliberately NOT mpv's window-ID ("wid") embedding.

wid-based embedding is an X11-specific mechanism: it works by handing mpv
a raw X11 window ID to draw into. It does not work when Qt is running as
a native Wayland client, because Wayland has no equivalent concept of
"embed into this arbitrary window handle" -- window composition works
fundamentally differently there. Since fixing the earlier Qt
platform-plugin loading issue means this app can now actually run as a
native Wayland client (rather than failing to start at all), wid
embedding is not a safe bet here. mpv's render API sidesteps the question
entirely: it draws into whatever target it is handed (originally an OpenGL
context, now a memory buffer -- see below), whatever is hosting it.

SOFTWARE RENDERING (since 2026-11): mpv draws each frame into a plain
memory buffer (libmpv's "sw" render API) on a background thread, and this
widget -- an ordinary QWidget -- paints that image. It used to be a
QOpenGLWidget. A single OpenGL widget anywhere in a window switches Qt to
compositing the WHOLE window through OpenGL on every repaint, for the rest
of the session (and MainWindow kept a hidden 0x0 GL widget from startup so
the switch wouldn't make the window flicker). Every repaint of anything --
a hover, a tooltip, a theme animation frame -- then paid for a full-window
GL composite and a vsync-blocking buffer swap: measured 19% CPU to repaint
a 50x50 square 12 times a second, 3% without. With the themes' animations
that became the app-wide lag. mpv's software renderer costs 2-5 ms per
frame (measured, preview to 1440p size) off the GUI thread, and the window
stays a plain raster window.
"""
from __future__ import annotations

import ctypes
import locale
import threading

import numpy as np
from PySide6.QtCore import Signal, QTimer, Qt, QRectF
from PySide6.QtGui import QImage, QPainter, QColor
from PySide6.QtWidgets import QWidget

import mpv

# libmpv render.h parameter ids for the software renderer (python-mpv 1.0.x
# doesn't list them, so the parameter array is built here directly)
_SW_SIZE, _SW_FORMAT, _SW_STRIDE, _SW_POINTER = 17, 18, 19, 20


def _sw_render(ctx: "mpv.MpvRenderContext", width: int, height: int, stride: int, pointer: int) -> None:
    size = (ctypes.c_int * 2)(width, height)
    fmt = ctypes.c_char_p(b"bgr0")            # = QImage.Format_RGB32 on little-endian
    st = ctypes.c_size_t(stride)
    params = (mpv.MpvRenderParam * 5)()
    for i, (tid, data) in enumerate(((_SW_SIZE, ctypes.cast(size, ctypes.c_void_p)),
                                     (_SW_FORMAT, ctypes.cast(fmt, ctypes.c_void_p)),
                                     (_SW_STRIDE, ctypes.cast(ctypes.pointer(st), ctypes.c_void_p)),
                                     (_SW_POINTER, ctypes.c_void_p(pointer)),
                                     (0, ctypes.c_void_p()))):
        params[i].type_id = tid
        params[i].data = data
    mpv._mpv_render_context_render(ctx._handle, params)


class MpvVideoWidget(QWidget):
    """
    Small GUI-friendly surface over mpv -- editor_page.py talks to this,
    not to mpv's own API directly, so mpv-specific details stay contained
    in one place.
    """

    position_changed = Signal(float)   # current playback position, seconds
    duration_known = Signal(float)     # fires once when duration becomes available
    playback_ended = Signal()
    clicked = Signal()                 # left-click on the video, or Space while it has focus -- toggle play/pause
    _frame_ready = Signal()            # render thread -> GUI thread: a new image is in self._frame

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_OpaquePaintEvent, True)    # paintEvent covers every pixel
        # 120, not 300 -- this floor propagates up through EditorPage into
        # MainWindow's own minimum height, and 300 was the single largest
        # remaining contributor once Settings became scrollable.
        self.setMinimumHeight(120)
        # StrongFocus (not the QOpenGLWidget default of NoFocus) so this
        # widget can actually receive the Space key and so a click can
        # grab focus for it -- both needed for the click/Space-to-play
        # handlers below to work at all.
        self.setFocusPolicy(Qt.StrongFocus)
        self._first_load_done = False

        # libmpv requires the process's LC_NUMERIC to be exactly "C" --
        # confirmed against a real crash: Qt's own QApplication changes
        # the C library's locale internally based on the desktop
        # environment's settings, and if that leaves LC_NUMERIC using a
        # non-"." decimal separator (many non-English locales use ","),
        # libmpv's internal numeric parsing breaks in ways that can
        # segfault rather than just misbehave -- this is documented
        # directly in mpv's own client API and is a well-known gotcha for
        # anything embedding libmpv. Only LC_NUMERIC is touched here, not
        # the whole locale -- this doesn't affect date formatting, text,
        # or anything else the rest of the app relies on.
        locale.setlocale(locale.LC_NUMERIC, "C")

        self._mpv = mpv.MPV(
            vo="libmpv", loglevel="error",
            # Without this, mpv's default at end-of-file is to stop and
            # effectively unload the file rather than just pausing on the
            # last frame -- which is why playback became impossible once
            # you reached the end: is_paused would still read False (mpv
            # never actually set pause=True, it just stopped), so Space/
            # click would toggle it INTO pause instead of starting
            # playback, and even a subsequent seek()+play() had nothing
            # loaded to act on. keep_open pauses at the last frame
            # instead, leaving the file loaded so seek+play afterward
            # behaves the same as it would from any other paused state.
            keep_open="yes",
        )
        # Decode on its own thread into a small queue of frames ahead of the
        # player: a clip starts without the first-second stutter (the queue
        # fills while it opens paused), and heavy video (1440p120 AV1 decoded in
        # software) keeps up instead of dropping frames in bursts. Measured on a
        # 2-core box: 47 frames dropped in the first 0.5 s and ~24/s after -> none.
        # Plus GPU decoding when it works safely (copied back for the software
        # renderer; silently software otherwise). Set one by one: an mpv without
        # an option just skips it.
        for key, value in (("vd-queue-enable", "yes"), ("vd-queue-max-bytes", str(256 * 1024 * 1024)),
                           ("vd-queue-max-samples", "240"), ("vd-queue-max-secs", "2"),
                           ("hwdec", "auto-copy-safe")):
            try:
                self._mpv[key] = value
            except Exception:  # noqa: BLE001
                pass
        self._duration_reported = False

        # The software render context exists from the start (no GL context to
        # wait for), so the old "first frame announced before anyone listened"
        # race of the GL version can't happen. Frames are rendered on
        # _render_loop's thread whenever mpv says one is ready
        # (update_cb, called on mpv's thread) or the size changed.
        self._render_ctx = mpv.MpvRenderContext(self._mpv, "sw")
        self._frame: "tuple[QImage, np.ndarray] | None" = None   # latest image + the buffer it wraps
        self._frame_lock = threading.Lock()
        self._target = (0, 0, 1.0)            # pixel width, height, device pixel ratio
        self._wake = threading.Event()
        self._stop = False
        self._frame_ready.connect(self.update, Qt.QueuedConnection)
        self._render_ctx.update_cb = self._wake.set
        self._render_thread = threading.Thread(target=self._render_loop, name="afterglow-mpv-render", daemon=True)
        self._render_thread.start()

        # mpv's property-observer callbacks fire on mpv's own internal
        # thread, not Qt's. Signals are emitted directly from that thread
        # below -- Qt's signal/slot mechanism automatically marshals a
        # cross-thread emission onto the RECEIVER's event loop (Qt::Auto-
        # Connection becomes queued when sender and receiver live in
        # different threads), which only requires an event loop on the
        # receiving side (always true here -- it's the main GUI thread).
        #
        # An earlier version of this wrapped each emit in
        # QTimer.singleShot(0, ...), on the assumption that this was needed
        # to safely bounce onto the Qt thread. That was itself the actual
        # bug behind "video renders but the clock/scrubber never move":
        # QTimer.singleShot(msec, callback) requires a running Qt event
        # loop on the thread that CALLS it, and mpv's internal callback
        # thread doesn't have one, so those timers were silently created
        # and never fired. Confirmed directly with a headless repro
        # (vo=null, no GL/display needed): the QTimer.singleShot version
        # received 0 position updates across a 3.5s real clip; emitting
        # the signal directly received 30/30. The GL render path
        # (update_cb = self.update, below) was unaffected by this bug
        # because QWidget.update() posts its event directly rather than
        # going through a timer that needs an event loop on the caller's
        # side -- which is also why video could render while the time
        # display and scrubber stayed frozen at 0:00.
        self._mpv.observe_property("time-pos", self._on_time_pos)
        self._mpv.observe_property("duration", self._on_duration)
        self._mpv.observe_property("eof-reached", self._on_eof)

    # ------------------------------------------------------------ rendering

    def _render_loop(self) -> None:
        """mpv's frames, drawn into a buffer on this thread. One image is
        kept (the latest); the GUI thread only paints it."""
        ctx = self._render_ctx
        while True:
            self._wake.wait()
            self._wake.clear()
            if self._stop:
                return
            width, height, dpr = self._target
            if width <= 0 or height <= 0:
                continue
            try:
                new_frame = ctx.update()        # (clears mpv's "frame ready" flag)
                stride = (width * 4 + 63) & ~63
                buf = np.empty((height, stride), np.uint8)
                _sw_render(ctx, width, height, stride, buf.ctypes.data)
            except Exception:  # noqa: BLE001 -- a frame lost, never the thread
                if self._stop:
                    return
                continue
            image = QImage(buf.data, width, height, stride, QImage.Format_RGB32)
            image.setDevicePixelRatio(dpr)
            with self._frame_lock:
                self._frame = (image, buf)
                if new_frame and self._file_loaded:
                    self._video_shown = True     # a frame of the loaded file (not mpv's idle black)
            try:
                self._frame_ready.emit()
            except RuntimeError:
                return                          # the widget is gone

    def _request_frame(self) -> None:
        dpr = self.devicePixelRatioF()
        self._target = (max(0, int(round(self.width() * dpr))), max(0, int(round(self.height() * dpr))), dpr)
        self._wake.set()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._request_frame()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._request_frame()

    def update(self, *args) -> None:
        # (kept for callers that ask for a repaint after loading: the
        # previous GL widget re-rendered on update(); here a new frame is
        # requested from the render thread as well)
        if not args:
            self._wake.set()
        super().update(*args)

    # ---- loading indicator: shown from set_loading(True) until the first
    # frame of the file arrives (the previewer opens before the clip is
    # loaded, see video_preview_dialog.VideoPreviewContent._load_video)
    _loading = False
    _loading_timer = None
    _file_loaded = False        # load() was called
    _video_shown = False        # a frame of that file has been rendered
    _loading_since = 0.0

    def set_loading(self, on: bool) -> None:
        self._loading = on
        if on:
            import time as _time
            self._loading_since = _time.monotonic()
            with self._frame_lock:
                self._frame = None       # the previous clip's last frame must not linger
                self._video_shown = False
            if self._loading_timer is None:
                self._loading_timer = QTimer(self)
                self._loading_timer.setInterval(40)
                self._loading_timer.timeout.connect(lambda: QWidget.update(self))
            self._loading_timer.start()
        elif self._loading_timer is not None:
            self._loading_timer.stop()
        QWidget.update(self)

    @property
    def is_loading(self) -> bool:
        return self._loading

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(0, 0, 0))
        with self._frame_lock:
            frame = self._frame
            shown = self._video_shown
        if self._loading and shown:
            self.set_loading(False)
        if frame is not None and not self._loading:
            image = frame[0]
            size = image.deviceIndependentSize()
            x = (self.width() - size.width()) / 2
            y = (self.height() - size.height()) / 2
            p.drawImage(QRectF(x, y, size.width(), size.height()), image)
        elif self._loading:
            self._paint_spinner(p)
        p.end()

    def _paint_spinner(self, p: QPainter) -> None:
        import math as _math
        import time as _time
        from PySide6.QtGui import QPen
        p.setRenderHint(QPainter.Antialiasing)
        r = max(8.0, min(22.0, min(self.width(), self.height()) * 0.06))
        c = QRectF(self.width() / 2 - r, self.height() / 2 - r, 2 * r, 2 * r)
        pen = QPen(QColor(255, 255, 255, 60), max(2.0, r / 5))
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        p.drawEllipse(c)
        pen.setColor(QColor(255, 255, 255, 220))
        p.setPen(pen)
        t = _time.monotonic() - self._loading_since
        start = int((-t * 360 * 1.2) % 360 * 16)
        span = int((70 + 50 * _math.sin(t * 3)) * 16)
        p.drawArc(c, start, span)

    # ------------------------------------------------------------ playback control

    def load(self, path: str, overlay_files: "list[str] | None" = None, overlay_graph: str = "") -> None:
        """Load `path`. `overlay_files` / `overlay_graph` are the input
        overlay's pieces (external transparent videos) and the lavfi-complex
        graph that composites them (see overlay_support.preview_graph); both
        are RESET on every load, so a clip without an overlay never inherits
        the previous clip's."""
        self._duration_reported = False
        with self._frame_lock:
            self._video_shown = False
            self._file_loaded = True
        self.set_overlay(overlay_files or [], overlay_graph if overlay_files else "")
        self._mpv.play(path)
        self._mpv.pause = True  # load paused -- Editor decides whether/when to auto-play

        self._first_load_done = True
        # (The GL version reloaded the first file 150 ms later to dodge a
        # black first frame; the software renderer has no such race, and the
        # reload restarted playback -- part of the previewer's slow open.)

    def set_overlay(self, files: "list[str]", graph: str) -> None:
        """Set the overlay's external files (read when a file is loaded)
        and the lavfi-complex graph (can change any time -- the previewer's
        on/off toggle just swaps the graph). An empty graph = no overlay."""
        try:
            self._mpv["external-files"] = list(files)
        except Exception:  # noqa: BLE001
            pass
        self.set_overlay_graph(graph)

    def set_overlay_graph(self, graph: str) -> None:
        try:
            self._mpv["lavfi-complex"] = graph or ""
        except Exception:  # noqa: BLE001
            pass

    def play(self) -> None:
        self._mpv.pause = False

    def pause(self) -> None:
        self._mpv.pause = True

    @property
    def is_paused(self) -> bool:
        return bool(self._mpv.pause)

    def seek(self, position_sec: float) -> None:
        self._mpv.seek(position_sec, reference="absolute", precision="exact")

    def frame_step(self) -> None:
        """Advances exactly one frame forward, pausing playback first if
        it was running -- mpv's own "frame-step" command already does
        this (steps then pauses), matching what frame-by-frame nudging
        should do regardless of whether the video was playing when the
        nudge happened."""
        self._mpv.frame_step()

    def frame_back_step(self) -> None:
        """The reverse of frame_step() -- one frame backward."""
        self._mpv.frame_back_step()

    def set_volume(self, value: int) -> None:
        """Client-side playback volume only (0-100) -- akin to a YouTube
        player's volume control, this affects nothing about the saved
        video file, only how loud THIS preview plays back."""
        self._mpv.volume = max(0, min(100, value))

    def set_speed(self, multiplier: float) -> None:
        """Preview-only playback speed (e.g. 0.1 = 10% speed) -- a plain
        property on the live mpv instance, same as volume above: affects
        nothing about the saved file or any future trim/export, purely
        how fast THIS preview plays back right now."""
        self._mpv.speed = max(0.01, multiplier)

    # ------------------------------------------------------------ click/keyboard play-pause

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self.setFocus()  # so Space keeps working right after a click, without a separate step
            self.clicked.emit()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key_Space:
            self.clicked.emit()
        else:
            super().keyPressEvent(event)

    def shutdown(self) -> None:
        """Call before the widget/app is destroyed -- mpv holds real
        native resources (decoder threads, GL context state) that need
        explicit teardown, not just Python garbage collection."""
        self._stop = True
        self._wake.set()
        thread = getattr(self, "_render_thread", None)
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=2.0)
        if self._render_ctx is not None:
            self._render_ctx.free()
            self._render_ctx = None
        self._mpv.terminate()

    # ------------------------------------------------------------ mpv callbacks (foreign thread)

    def _on_time_pos(self, _name, value) -> None:
        if value is not None:
            self.position_changed.emit(value)

    def _on_duration(self, _name, value) -> None:
        if value is not None and not self._duration_reported:
            self._duration_reported = True
            self.duration_known.emit(value)

    def _on_eof(self, _name, value) -> None:
        if value:
            self.playback_ended.emit()
