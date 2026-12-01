"""Background picker, live preview, and local control endpoint, owned by the tray's Qt thread."""

import json
import struct
from pathlib import Path

from PyQt6.QtCore import QProcess, QProcessEnvironment, QSize, Qt, QTimer
from PyQt6.QtGui import QAction, QIcon, QImageReader, QKeySequence, QPixmap
from PyQt6.QtNetwork import QLocalServer
from PyQt6.QtWidgets import (QApplication, QCheckBox, QComboBox, QFileDialog, QFrame, QHBoxLayout, QLabel,
                             QMessageBox, QPushButton, QSizePolicy, QVBoxLayout, QWidget)

from . import gpucheck
from .config import QUALITIES, STRENGTHS, add_recent
from .i18n import tr
from .proc import module_command

IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}

WINDOW_STYLE = """
QFrame#stageCard {
    background: #141923;
    border: 1px solid rgba(255, 255, 255, 0.10);
    border-radius: 14px;
}
QFrame#infoCard, QFrame#perfCard {
    border: 1px solid rgba(128, 128, 128, 0.25);
    border-radius: 10px;
}
QFrame#errorBanner {
    background: rgba(217, 119, 6, 0.14);
    border: 1px solid rgba(217, 119, 6, 0.45);
    border-radius: 10px;
}
QLabel#statusPill {
    border-radius: 10px;
    padding: 3px 10px;
    font-size: 12px;
    font-weight: 600;
}
QLabel#statusPill[state="live"] {
    background: rgba(220, 38, 38, 0.18);
    color: #ef4444;
    border: 1px solid rgba(220, 38, 38, 0.4);
}
QLabel#statusPill[state="ready"] {
    background: rgba(34, 197, 94, 0.16);
    color: #22c55e;
    border: 1px solid rgba(34, 197, 94, 0.35);
}
QLabel#statusPill[state="warn"] {
    background: rgba(217, 119, 6, 0.18);
    color: #f59e0b;
    border: 1px solid rgba(217, 119, 6, 0.4);
}
QPushButton[role="mode"] {
    padding: 8px 14px;
    border-radius: 9px;
    border: 1px solid rgba(128, 128, 128, 0.32);
    font-weight: 600;
}
QPushButton[role="mode"][active="true"] {
    background: #2563eb;
    color: #ffffff;
    border: 1px solid #3b82f6;
}
QPushButton[role="strength"] {
    padding: 5px 12px;
    border-radius: 7px;
    border: 1px solid rgba(128, 128, 128, 0.28);
}
QPushButton[role="strength"][active="true"] {
    background: rgba(37, 99, 235, 0.20);
    border: 1px solid #3b82f6;
    font-weight: 600;
}
QPushButton[role="thumb"] {
    border: 2px solid rgba(128, 128, 128, 0.28);
    border-radius: 8px;
    padding: 2px;
    background: #141923;
}
QPushButton[role="thumb"][active="true"] {
    border: 2px solid #3b82f6;
}
QPushButton#stopButton {
    color: #ef4444;
}
"""


def add_close_shortcut(window):
    action = QAction(tr("panel.close"), window)
    action.setShortcut(QKeySequence("Ctrl+Q"))
    action.setShortcutContext(Qt.ShortcutContext.WindowShortcut)
    action.triggered.connect(window.close)
    window.addAction(action)
    return action


def read_photo(path, max_size=(640, 360)):
    path = Path(path).expanduser().resolve()
    if not path.is_file():
        raise ValueError(tr("panel.invalid_photo"))
    reader = QImageReader(str(path))
    reader.setAutoTransform(True)
    size = reader.size()
    if (bytes(reader.format()) not in (b"png", b"jpeg", b"webp", b"bmp")
            or not size.isValid() or size.width() * size.height() > 40_000_000):
        raise ValueError(tr("panel.invalid_photo"))
    reader.setScaledSize(size.scaled(QSize(*max_size), Qt.AspectRatioMode.KeepAspectRatio))
    image = reader.read()
    if image.isNull():
        raise ValueError(tr("panel.invalid_photo"))
    return str(path), image


class Controls:
    def __init__(self, tray):
        self.tray = tray
        self.config = tray.config
        self.window = None

    def status(self):
        workers = self.tray.manager.workers.values()
        return {"ok": True, "running": True, "background": self.config["background"],
                "cameras": [{"name": w.camera.name, "device": w.output_path,
                             "enabled": w.settings["blur"], "in_use": w.in_use, "error": w.error}
                            for w in workers], "error": self.tray.manager.error}

    def apply(self, action, path=None):
        if action == "background":
            path, _ = read_photo(path)
            self.config.data["recent_backgrounds"] = add_recent(self.config["recent_backgrounds"], path)
            self.config.data["background"] = path
        elif action == "blur":
            self.config.data["background"] = None
        elif action != "off":
            raise ValueError("Unknown command")
        # Choosing a photo also turns the effect on; a previous toggle must not hide it.
        enabled = action != "off"
        self.config.data["enabled"] = enabled
        for cam in self.config.data["cameras"].values():
            cam["blur"] = enabled
        self.config.save()
        if hasattr(self.tray.manager, "notify_workers"):
            self.tray.manager.notify_workers()
        self.tray.build_menu()
        self.tray.refresh()
        self.refresh()
        return self.status()

    def handle(self, message):
        try:
            action = message.get("action")
            if action == "show":
                self.open()
            elif action == "hide":
                if self.window is not None:
                    self.window.close()
            elif action == "stop":
                if self.window is not None:
                    self.window.stop_preview()
                QTimer.singleShot(100, self.tray.app.quit)
                return {"ok": True, "running": False}
            elif action not in ("status", "start"):
                return self.apply(action, message.get("path"))
            return self.status()
        except (ValueError, TypeError, OSError) as error:
            return {"ok": False, "error": str(error)}

    def open(self):
        if self.window is None:
            self.window = BackgroundWindow(self)
        self.refresh()
        self.window.show()
        self.window.raise_()
        self.window.activateWindow()

    def refresh(self):
        if self.window is not None:
            self.window.refresh()


def _repolish(widget):
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)


class BackgroundWindow(QWidget):
    def __init__(self, controls):
        super().__init__()
        from .app import app_icon, is_autostart_enabled

        self.controls = controls
        self.close_action = add_close_shortcut(self)
        self.photo_key = object()
        self.recent_paths = []
        self.thumb_buttons = []
        self.thumb_cache = {}
        self.preview_proc = None
        self.preview_buf = bytearray()
        self.preview_device = None

        self.setWindowTitle(tr("app.name"))
        self.setWindowIcon(app_icon())
        self.setAcceptDrops(True)
        self.setStyleSheet(WINDOW_STYLE)
        self.resize(660, 740)
        self.setMinimumWidth(560)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 14)
        root.setSpacing(12)

        # --- Header ---
        header = QHBoxLayout()
        title_box = QVBoxLayout()
        title_box.setSpacing(2)
        title = QLabel(tr("app.name"))
        title.setStyleSheet("font-size: 20px; font-weight: 700;")
        subtitle = QLabel(tr("panel.description"))
        subtitle.setWordWrap(True)
        subtitle.setStyleSheet("color: palette(placeholder-text); font-size: 12px;")
        title_box.addWidget(title)
        title_box.addWidget(subtitle)
        header.addLayout(title_box, 1)

        self.status_pill = QLabel()
        self.status_pill.setObjectName("statusPill")
        self.status_pill.setAlignment(Qt.AlignmentFlag.AlignCenter)
        header.addWidget(self.status_pill, 0, Qt.AlignmentFlag.AlignTop)
        root.addLayout(header)

        # --- Diagnostics / setup banner (only visible on setup error) ---
        self.error_banner = QFrame()
        self.error_banner.setObjectName("errorBanner")
        eb_layout = QHBoxLayout(self.error_banner)
        eb_layout.setContentsMargins(12, 10, 12, 10)
        eb_text = QVBoxLayout()
        eb_text.setSpacing(4)
        self.error_label = QLabel()
        self.error_label.setWordWrap(True)
        self.error_hint = QLabel(tr("panel.setup_hint"))
        self.error_hint.setWordWrap(True)
        self.error_hint.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.error_hint.setStyleSheet("font-family: monospace; font-size: 11px;")
        eb_text.addWidget(self.error_label)
        eb_text.addWidget(self.error_hint)
        eb_layout.addLayout(eb_text, 1)
        self.retry_btn = QPushButton(tr("panel.retry"))
        self.retry_btn.clicked.connect(self._retry_setup)
        eb_layout.addWidget(self.retry_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        self.error_banner.hide()
        root.addWidget(self.error_banner)

        # --- Preview Stage ---
        stage_card = QFrame()
        stage_card.setObjectName("stageCard")
        stage_layout = QVBoxLayout(stage_card)
        stage_layout.setContentsMargins(10, 10, 10, 10)
        stage_layout.setSpacing(8)

        self.preview = QLabel()
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setMinimumHeight(230)
        self.preview.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.preview.setStyleSheet("color: #cbd5e1; font-size: 14px; background: transparent;")
        stage_layout.addWidget(self.preview, 1)

        stage_bar = QHBoxLayout()
        self.current = QLabel()
        self.current.setWordWrap(True)
        self.current.setStyleSheet("color: #e2e8f0; font-size: 12px;")
        stage_bar.addWidget(self.current, 1)

        self.camera_picker = QComboBox()
        self.camera_picker.currentIndexChanged.connect(self._on_camera_picked)
        self.camera_picker.hide()
        stage_bar.addWidget(self.camera_picker)

        self.preview_toggle = QPushButton(tr("panel.live_preview"))
        self.preview_toggle.setCheckable(True)
        self.preview_toggle.toggled.connect(self._on_preview_toggled)
        stage_bar.addWidget(self.preview_toggle)
        stage_layout.addLayout(stage_bar)
        root.addWidget(stage_card, 1)

        # --- Primary Mode Buttons ---
        modes = QHBoxLayout()
        modes.setSpacing(8)
        self.choose = QPushButton(tr("panel.choose"))
        self.choose.setProperty("role", "mode")
        self.choose.setMinimumHeight(40)
        self.choose.clicked.connect(self.choose_photo)
        modes.addWidget(self.choose, 2)

        self.blur = QPushButton(tr("panel.blur"))
        self.blur.setProperty("role", "mode")
        self.blur.setMinimumHeight(40)
        self.blur.clicked.connect(lambda: self.apply("blur"))
        modes.addWidget(self.blur, 1)

        self.off = QPushButton(tr("panel.off"))
        self.off.setProperty("role", "mode")
        self.off.setMinimumHeight(40)
        self.off.clicked.connect(lambda: self.apply("off"))
        modes.addWidget(self.off, 1)
        root.addLayout(modes)

        # --- Inline Blur Strength ---
        self.strength_row_widget = QWidget()
        strength_row = QHBoxLayout(self.strength_row_widget)
        strength_row.setContentsMargins(0, 0, 0, 0)
        strength_row.setSpacing(6)
        strength_row.addWidget(QLabel(tr("menu.strength") + ":"))
        self.strength_buttons = {}
        for key in STRENGTHS:
            btn = QPushButton(tr(f"strength.{key}"))
            btn.setProperty("role", "strength")
            btn.clicked.connect(lambda _=False, k=key: self._set_option("strength", k))
            self.strength_buttons[key] = btn
            strength_row.addWidget(btn)
        strength_row.addStretch(1)
        root.addWidget(self.strength_row_widget)

        # --- Recent Photos Thumbnail Strip ---
        recent_header = QHBoxLayout()
        recent_lbl = QLabel(tr("panel.recent"))
        recent_lbl.setStyleSheet("font-weight: 600;")
        recent_header.addWidget(recent_lbl)
        hint_lbl = QLabel(tr("panel.drop_hint"))
        hint_lbl.setStyleSheet("color: palette(placeholder-text); font-size: 11px;")
        recent_header.addWidget(hint_lbl)
        recent_header.addStretch(1)
        self.clear_recent_btn = QPushButton(tr("background.clear_recent"))
        self.clear_recent_btn.setFlat(True)
        self.clear_recent_btn.clicked.connect(self._clear_recent)
        recent_header.addWidget(self.clear_recent_btn)
        root.addLayout(recent_header)

        self.thumbs_layout = QHBoxLayout()
        self.thumbs_layout.setSpacing(8)
        self.recent_empty = QLabel(tr("panel.recent_empty"))
        self.recent_empty.setStyleSheet("color: palette(placeholder-text); font-size: 12px;")
        self.thumbs_layout.addWidget(self.recent_empty)
        self.thumbs_layout.addStretch(1)
        root.addLayout(self.thumbs_layout)

        # --- Performance & Quality Card ---
        perf_card = QFrame()
        perf_card.setObjectName("perfCard")
        perf_layout = QHBoxLayout(perf_card)
        perf_layout.setContentsMargins(12, 8, 12, 8)
        perf_layout.setSpacing(12)
        perf_layout.addWidget(QLabel(tr("menu.quality") + ":"))
        self.quality_combo = QComboBox()
        for key in QUALITIES:
            self.quality_combo.addItem(tr(f"quality.{key}"), key)
        self.quality_combo.activated.connect(
            lambda i: self._set_option("quality", self.quality_combo.itemData(i)))
        perf_layout.addWidget(self.quality_combo)

        self.gpu_check = QCheckBox(tr("menu.use_gpu"))
        self.gpu_check.toggled.connect(lambda on: self._set_option("use_gpu", on))
        perf_layout.addWidget(self.gpu_check)
        perf_layout.addStretch(1)

        self.resources_label = QLabel()
        self.resources_label.setStyleSheet("color: palette(placeholder-text); font-size: 11px;")
        perf_layout.addWidget(self.resources_label)
        root.addWidget(perf_card)

        # --- Camera Callout Card ---
        info_card = QFrame()
        info_card.setObjectName("infoCard")
        info_layout = QHBoxLayout(info_card)
        info_layout.setContentsMargins(12, 10, 12, 10)
        self.cameras = QLabel()
        self.cameras.setWordWrap(True)
        self.cameras.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        info_layout.addWidget(self.cameras, 1)
        self.copy_cam_btn = QPushButton(tr("panel.copy_camera"))
        self.copy_cam_btn.clicked.connect(self._copy_camera_name)
        info_layout.addWidget(self.copy_cam_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        root.addWidget(info_card)

        # --- Footer ---
        self.autostart = QCheckBox(tr("menu.autostart"))
        self.autostart.setChecked(is_autostart_enabled())
        self.autostart.toggled.connect(self._toggle_autostart)
        root.addWidget(self.autostart)

        bottom = QHBoxLayout()
        settings = QPushButton(tr("menu.webcam_settings"))
        settings.clicked.connect(controls.tray.open_settings)
        bottom.addWidget(settings)

        self.stop_btn = QPushButton(tr("menu.stop_camera"))
        self.stop_btn.setObjectName("stopButton")
        self.stop_btn.clicked.connect(self._stop_camera)
        bottom.addWidget(self.stop_btn)

        bottom.addStretch(1)
        close = QPushButton(tr("panel.close"))
        close.clicked.connect(self.close)
        bottom.addWidget(close)
        root.addLayout(bottom)

        note = QLabel(tr("panel.background_note"))
        note.setWordWrap(True)
        note.setStyleSheet("color: palette(placeholder-text); font-size: 11px;")
        root.addWidget(note)

        self.refresh()

    # --- Drag and drop support ---

    def _dropped_image(self, event):
        if not event.mimeData().hasUrls():
            return None
        for url in event.mimeData().urls():
            if url.isLocalFile():
                path = Path(url.toLocalFile())
                if path.suffix.lower() in IMAGE_SUFFIXES and path.is_file():
                    return str(path)
        return None

    def dragEnterEvent(self, event):
        if self._dropped_image(event):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event):
        path = self._dropped_image(event)
        if path:
            event.acceptProposedAction()
            self.apply("background", path)

    # --- Live camera preview subprocess ---

    def _selected_worker(self):
        workers = sorted(self.controls.tray.manager.workers.values(), key=lambda w: w.camera.name)
        if not workers:
            return None
        device = self.camera_picker.currentData()
        if device:
            for w in workers:
                if w.output_path == device:
                    return w
        return workers[0]

    def _on_camera_picked(self, _index):
        if self.preview_toggle.isChecked():
            worker = self._selected_worker()
            if worker and worker.output_path != self.preview_device:
                self.stop_preview(uncheck=False)
                self._start_preview()

    def _on_preview_toggled(self, on):
        if on:
            self._start_preview()
        else:
            self.stop_preview(uncheck=False)
            self.photo_key = object()  # restore static preview
            self.refresh()

    def _start_preview(self):
        worker = self._selected_worker()
        if worker is None:
            self.preview_toggle.blockSignals(True)
            self.preview_toggle.setChecked(False)
            self.preview_toggle.blockSignals(False)
            return
        self.stop_preview(uncheck=False)
        cmd, env_dict = module_command("preview")
        proc = QProcess(self)
        qenv = QProcessEnvironment()
        for k, v in env_dict.items():
            qenv.insert(k, v)
        proc.setProcessEnvironment(qenv)
        proc.readyReadStandardOutput.connect(self._read_preview_frames)
        proc.finished.connect(self._on_preview_finished)
        self.preview_buf.clear()
        self.preview_device = worker.output_path
        self.preview_proc = proc
        self.preview.setText(tr("panel.preview_starting"))
        proc.start(cmd[0], [*cmd[1:], worker.output_path, "600", "338"])

    def _read_preview_frames(self):
        if self.preview_proc is None:
            return
        self.preview_buf.extend(bytes(self.preview_proc.readAllStandardOutput()))
        latest = None
        while len(self.preview_buf) >= 4:
            size = struct.unpack(">I", self.preview_buf[:4])[0]
            if size == 0 or size > 4_000_000:
                self.preview_buf.clear()
                break
            if len(self.preview_buf) < 4 + size:
                break
            latest = bytes(self.preview_buf[4:4 + size])
            del self.preview_buf[:4 + size]
        if latest:
            pm = QPixmap()
            if pm.loadFromData(latest, "JPG"):
                target = self.preview.size()
                self.preview.setPixmap(pm.scaled(
                    max(240, target.width()), max(180, target.height()),
                    Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))

    def _on_preview_finished(self):
        if self.preview_proc is not None and self.preview_proc.state() == QProcess.ProcessState.NotRunning:
            self.preview_proc = None
            self.preview_device = None
            if self.preview_toggle.isChecked():
                self.preview_toggle.blockSignals(True)
                self.preview_toggle.setChecked(False)
                self.preview_toggle.blockSignals(False)
                self.photo_key = object()
                self.refresh()

    def stop_preview(self, uncheck=True):
        proc = self.preview_proc
        self.preview_proc = None
        self.preview_device = None
        self.preview_buf.clear()
        if proc is not None:
            try:
                proc.readyReadStandardOutput.disconnect()
                proc.finished.disconnect()
            except TypeError:
                pass
            if proc.state() != QProcess.ProcessState.NotRunning:
                proc.terminate()
                if not proc.waitForFinished(1000):
                    proc.kill()
                    proc.waitForFinished(500)
            proc.deleteLater()
        if uncheck and self.preview_toggle.isChecked():
            self.preview_toggle.blockSignals(True)
            self.preview_toggle.setChecked(False)
            self.preview_toggle.blockSignals(False)

    def hideEvent(self, event):
        self.stop_preview()
        super().hideEvent(event)

    def closeEvent(self, event):
        self.stop_preview()
        super().closeEvent(event)

    # --- User Actions ---

    def _set_option(self, key, value):
        if hasattr(self.controls.tray, "set_option"):
            self.controls.tray.set_option(key, value)
        else:
            self.controls.config[key] = value
            self.refresh()

    def _toggle_autostart(self, on):
        from .app import set_autostart
        if hasattr(self.controls.tray, "toggle_autostart"):
            self.controls.tray.toggle_autostart(on)
        else:
            set_autostart(on)

    def _clear_recent(self):
        if hasattr(self.controls.tray, "clear_recent_backgrounds"):
            self.controls.tray.clear_recent_backgrounds()
        else:
            self.controls.config["recent_backgrounds"] = []
            self.refresh()

    def _stop_camera(self):
        self.stop_preview()
        if hasattr(self.controls.tray, "stop_camera"):
            self.controls.tray.stop_camera()
        else:
            self.controls.tray.app.quit()

    def _retry_setup(self):
        if hasattr(self.controls.tray.manager, "retry_control"):
            self.controls.tray.manager.retry_control()
        self.refresh()

    def _copy_camera_name(self):
        worker = self._selected_worker()
        if worker is None:
            return
        name = self.controls.tray.manager.label(worker.camera)
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(name)
            self.copy_cam_btn.setText(tr("panel.copied"))
            QTimer.singleShot(1500, lambda: self.copy_cam_btn.setText(tr("panel.copy_camera")))

    def set_resources(self, text):
        self.resources_label.setText(text)

    def choose_photo(self):
        current = self.controls.config["background"]
        start_dir = Path(current).parent if current and Path(current).parent.is_dir() else (Path.home() / "Pictures")
        if not start_dir.is_dir():
            start_dir = Path.home()
        path, _ = QFileDialog.getOpenFileName(self, tr("panel.choose"), str(start_dir),
                                              tr("background.dialog_filter") + " (*.png *.jpg *.jpeg *.webp *.bmp)")
        if path:
            self.apply("background", path)

    def apply(self, action, path=None):
        reply = self.controls.handle({"action": action, "path": path})
        if not reply["ok"]:
            QMessageBox.warning(self, tr("app.name"), reply["error"])

    # --- UI Sync ---

    def _rebuild_thumbs(self, recent, active_path, enabled):
        if recent == self.recent_paths:
            for btn, p in zip(self.thumb_buttons, recent, strict=True):
                active = enabled and p == active_path
                if btn.property("active") != active:
                    btn.setProperty("active", active)
                    _repolish(btn)
            return
        self.recent_paths = list(recent)
        for btn in self.thumb_buttons:
            self.thumbs_layout.removeWidget(btn)
            btn.deleteLater()
        self.thumb_buttons.clear()
        self.recent_empty.setVisible(not recent)
        self.clear_recent_btn.setVisible(bool(recent))
        for idx, p in enumerate(recent):
            btn = QPushButton()
            btn.setProperty("role", "thumb")
            btn.setProperty("active", enabled and p == active_path)
            btn.setFixedSize(96, 58)
            btn.setIconSize(QSize(88, 50))
            btn.setToolTip(f"{Path(p).name}\n{p}")
            pm = self.thumb_cache.get(p)
            if pm is None:
                try:
                    _, img = read_photo(p, max_size=(176, 100))
                    pm = QPixmap.fromImage(img).scaled(
                        88, 50, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                        Qt.TransformationMode.SmoothTransformation)
                    # Center crop to 88x50 for uniform cards
                    x = max(0, (pm.width() - 88) // 2)
                    y = max(0, (pm.height() - 50) // 2)
                    pm = pm.copy(x, y, min(88, pm.width()), min(50, pm.height()))
                    self.thumb_cache[p] = pm
                except ValueError:
                    pm = QPixmap()
            if not pm.isNull():
                btn.setIcon(QIcon(pm))
            else:
                btn.setText(Path(p).name[:10])
            btn.clicked.connect(lambda _=False, path=p: self.apply("background", path))
            self.thumbs_layout.insertWidget(idx, btn)
            self.thumb_buttons.append(btn)

    def refresh(self):
        from .app import camera_status, is_autostart_enabled

        config = self.controls.config
        path = config["background"]
        workers = sorted(self.controls.tray.manager.workers.values(), key=lambda w: w.camera.name)
        enabled = any(w.settings["blur"] for w in workers) if workers else bool(
            config.data.get("enabled", True) if not config["cameras"]
            else any(c.get("blur", True) for c in config["cameras"].values()))
        mode = "off" if not enabled else ("photo" if path else "blur")

        # Status pill + diagnostics banner
        err = self.controls.tray.manager.error
        self.error_banner.setVisible(bool(err))
        if err:
            self.error_label.setText(err)
            pill_text, pill_state = tr("panel.pill_setup"), "warn"
        elif any(w.in_use for w in workers):
            pill_text, pill_state = tr("panel.pill_live"), "live"
        elif workers:
            pill_text, pill_state = tr("panel.pill_ready"), "ready"
        else:
            pill_text, pill_state = tr("panel.pill_no_camera"), "warn"
        self.status_pill.setText(pill_text)
        if self.status_pill.property("state") != pill_state:
            self.status_pill.setProperty("state", pill_state)
            _repolish(self.status_pill)

        # Camera picker for multi-camera setups
        cam_items = [(w.camera.name, w.output_path) for w in workers]
        existing = [(self.camera_picker.itemText(i), self.camera_picker.itemData(i))
                    for i in range(self.camera_picker.count())]
        if cam_items != existing:
            prev_dev = self.camera_picker.currentData()
            self.camera_picker.blockSignals(True)
            self.camera_picker.clear()
            for name, dev in cam_items:
                self.camera_picker.addItem(name, dev)
            idx = self.camera_picker.findData(prev_dev)
            if idx >= 0:
                self.camera_picker.setCurrentIndex(idx)
            self.camera_picker.blockSignals(False)
        self.camera_picker.setVisible(len(workers) > 1)
        self.preview_toggle.setEnabled(bool(workers))
        if not workers and self.preview_proc is not None:
            self.stop_preview()

        # Preview stage (skip overwriting pixmap while live preview is active)
        if self.preview_proc is None:
            key = (path, enabled, Path(path).exists() if path else False)
            if key != self.photo_key:
                self.photo_key = key
                self.preview.clear()
                if path and enabled:
                    try:
                        _, image = read_photo(path)
                        self.preview.setPixmap(QPixmap.fromImage(image).scaled(
                            560, 250, Qt.AspectRatioMode.KeepAspectRatio,
                            Qt.TransformationMode.SmoothTransformation))
                        self.current.setText(tr("panel.current", name=Path(path).name))
                    except ValueError:
                        self.preview.setText(tr("panel.missing"))
                        self.current.setText(tr("panel.missing"))
                else:
                    label = tr("panel.blur_active" if enabled else "panel.off_active")
                    self.preview.setText(label)
                    self.current.setText(label)
        else:
            if path and enabled:
                self.current.setText(tr("panel.current", name=Path(path).name))
            else:
                self.current.setText(tr("panel.blur_active" if enabled else "panel.off_active"))

        # Active state on mode buttons
        for btn, is_active in ((self.choose, mode == "photo"),
                               (self.blur, mode == "blur"),
                               (self.off, mode == "off")):
            if btn.property("active") != is_active:
                btn.setProperty("active", is_active)
                _repolish(btn)

        # Inline blur strength row
        self.strength_row_widget.setVisible(mode == "blur")
        cur_strength = config["strength"]
        for k, btn in self.strength_buttons.items():
            active = k == cur_strength
            if btn.property("active") != active:
                btn.setProperty("active", active)
                _repolish(btn)

        # Recent photos thumbnails
        recent = [p for p in config["recent_backgrounds"] if Path(p).is_file()]
        self._rebuild_thumbs(recent, path, enabled)

        # Quality + GPU
        self.quality_combo.blockSignals(True)
        q_idx = self.quality_combo.findData(config["quality"])
        if q_idx >= 0:
            self.quality_combo.setCurrentIndex(q_idx)
        self.quality_combo.blockSignals(False)

        gpu_state = gpucheck.gpu_support.state
        self.gpu_check.blockSignals(True)
        if gpu_state == "ok":
            self.gpu_check.setVisible(True)
            self.gpu_check.setEnabled(True)
            self.gpu_check.setText(tr("menu.use_gpu"))
            self.gpu_check.setChecked(config["use_gpu"])
        elif gpu_state == "no_ncnn":
            self.gpu_check.setVisible(True)
            self.gpu_check.setEnabled(False)
            self.gpu_check.setText(tr("menu.use_gpu_needs_ncnn"))
            self.gpu_check.setChecked(False)
        else:
            self.gpu_check.setVisible(False)
        self.gpu_check.blockSignals(False)

        # Virtual camera callout
        lines = [tr("panel.camera", name=self.controls.tray.manager.label(w.camera),
                    status=camera_status(w)) for w in workers]
        self.cameras.setText("\n".join(lines) if lines else (err or tr("menu.no_cameras")))
        self.copy_cam_btn.setVisible(bool(workers))

        # Autostart
        self.autostart.blockSignals(True)
        self.autostart.setChecked(is_autostart_enabled())
        self.autostart.blockSignals(False)


class ControlServer(QLocalServer):
    def __init__(self, path, handler):
        super().__init__()
        self.handler = handler
        self.clients = set()
        self.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        # Called only by the process holding the single-instance lock.
        self.removeServer(path)
        if not self.listen(path):
            raise OSError(self.errorString())
        self.newConnection.connect(self.accept)

    def accept(self):
        while self.hasPendingConnections():
            client = self.nextPendingConnection()
            self.clients.add(client)
            client.readyRead.connect(lambda c=client: self.read(c))
            client.disconnected.connect(lambda c=client: self.discard(c))
            if client.bytesAvailable():
                self.read(client)

    def discard(self, client):
        self.clients.discard(client)
        client.deleteLater()

    def read(self, client):
        if client.bytesAvailable() > 65536:
            client.abort()
            return
        if not client.canReadLine():
            return
        try:
            message = json.loads(bytes(client.readLine()))
            if not isinstance(message, dict):
                raise ValueError("Expected a command object")
            reply = self.handler(message)
        except (ValueError, TypeError) as error:
            reply = {"ok": False, "error": str(error)}
        client.write(json.dumps(reply).encode() + b"\n")
        client.disconnectFromServer()
