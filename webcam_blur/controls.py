"""Background picker and local control endpoint, owned by the tray's Qt thread."""

import json
from pathlib import Path

from PyQt6.QtCore import QSize, Qt
from PyQt6.QtGui import QAction, QImageReader, QKeySequence, QPixmap
from PyQt6.QtNetwork import QLocalServer
from PyQt6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QHBoxLayout, QLabel,
                             QMessageBox, QPushButton, QVBoxLayout, QWidget)

from .config import add_recent
from .i18n import tr


def add_quit_shortcut(window, quit_app):
    action = QAction(tr("menu.quit"), window)
    action.setShortcut(QKeySequence("Ctrl+Q"))
    action.setShortcutContext(Qt.ShortcutContext.WindowShortcut)
    action.triggered.connect(quit_app)
    window.addAction(action)
    return action


def read_photo(path):
    path = Path(path).expanduser().resolve()
    if not path.is_file():
        raise ValueError(tr("panel.invalid_photo"))
    reader = QImageReader(str(path))
    reader.setAutoTransform(True)
    size = reader.size()
    if (bytes(reader.format()) not in (b"png", b"jpeg", b"webp", b"bmp")
            or not size.isValid() or size.width() * size.height() > 40_000_000):
        raise ValueError(tr("panel.invalid_photo"))
    reader.setScaledSize(size.scaled(QSize(640, 360), Qt.AspectRatioMode.KeepAspectRatio))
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
        # Choosing a photo also turns the effect on; a previous tray toggle must not hide it.
        for cam in self.config.data["cameras"].values():
            cam["blur"] = action != "off"
        self.config.save()
        self.tray.build_menu()
        self.tray.refresh()
        self.refresh()
        return self.status()

    def handle(self, message):
        try:
            action = message.get("action")
            if action == "show":
                self.open()
            elif action != "status":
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


class BackgroundWindow(QWidget):
    def __init__(self, controls):
        super().__init__()
        from .app import AUTOSTART, set_autostart

        self.controls = controls
        self.quit_action = add_quit_shortcut(self, controls.tray.app.quit)
        self.photo_key = object()
        self.setWindowTitle(tr("panel.title"))
        self.resize(620, 600)
        layout = QVBoxLayout(self)
        title = QLabel(tr("panel.title"))
        title.setStyleSheet("font-size: 24px; font-weight: bold; margin: 8px 0;")
        layout.addWidget(title)
        subtitle = QLabel(tr("panel.description"))
        subtitle.setWordWrap(True)
        layout.addWidget(subtitle)
        self.preview = QLabel()
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setMinimumHeight(210)
        self.preview.setStyleSheet("background: #202632; color: #e7eaf0; border-radius: 12px; padding: 12px;")
        layout.addWidget(self.preview)
        self.current = QLabel()
        self.current.setWordWrap(True)
        layout.addWidget(self.current)
        buttons = QHBoxLayout()
        self.choose = QPushButton(tr("panel.choose"))
        self.choose.setMinimumHeight(44)
        self.choose.clicked.connect(self.choose_photo)
        buttons.addWidget(self.choose, 2)
        self.blur = QPushButton(tr("panel.blur"))
        self.blur.clicked.connect(lambda: self.apply("blur"))
        buttons.addWidget(self.blur)
        self.off = QPushButton(tr("panel.off"))
        self.off.clicked.connect(lambda: self.apply("off"))
        buttons.addWidget(self.off)
        layout.addLayout(buttons)
        layout.addWidget(QLabel(tr("panel.recent")))
        self.recent = QComboBox()
        self.recent.activated.connect(lambda i: self.apply("background", self.recent.itemData(i)))
        layout.addWidget(self.recent)
        self.cameras = QLabel()
        self.cameras.setWordWrap(True)
        self.cameras.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.cameras)
        self.autostart = QCheckBox(tr("menu.autostart"))
        self.autostart.setChecked(AUTOSTART.exists())
        self.autostart.toggled.connect(set_autostart)
        layout.addWidget(self.autostart)
        bottom = QHBoxLayout()
        settings = QPushButton(tr("menu.webcam_settings"))
        settings.clicked.connect(controls.tray.open_settings)
        bottom.addWidget(settings)
        bottom.addStretch()
        quit_button = QPushButton(tr("panel.quit"))
        quit_button.clicked.connect(controls.tray.app.quit)
        bottom.addWidget(quit_button)
        close = QPushButton(tr("panel.close"))
        close.clicked.connect(self.close)
        bottom.addWidget(close)
        layout.addLayout(bottom)
        self.refresh()

    def choose_photo(self):
        current = self.controls.config["background"]
        start = str(Path(current).parent) if current else str(Path.home() / "Pictures")
        path, _ = QFileDialog.getOpenFileName(self, tr("panel.choose"), start,
                                              tr("background.dialog_filter") + " (*.png *.jpg *.jpeg *.webp *.bmp)")
        if path:
            self.apply("background", path)

    def apply(self, action, path=None):
        reply = self.controls.handle({"action": action, "path": path})
        if not reply["ok"]:
            QMessageBox.warning(self, tr("panel.title"), reply["error"])

    def refresh(self):
        from .app import AUTOSTART, camera_status

        config = self.controls.config
        path = config["background"]
        workers = list(self.controls.tray.manager.workers.values())
        enabled = any(w.settings["blur"] for w in workers) if workers else any(
            c.get("blur", True) for c in config["cameras"].values())
        key = (path, enabled, Path(path).exists() if path else False)
        if key != self.photo_key:
            self.photo_key = key
            self.preview.clear()
            if path and enabled:
                try:
                    _, image = read_photo(path)
                    self.preview.setPixmap(QPixmap.fromImage(image).scaled(
                        540, 240, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
                    self.current.setText(tr("panel.current", name=Path(path).name))
                except ValueError:
                    self.preview.setText(tr("panel.missing"))
                    self.current.setText(tr("panel.missing"))
            else:
                label = tr("panel.blur_active" if enabled else "panel.off_active")
                self.preview.setText(label)
                self.current.setText(label)
        recent = [p for p in config["recent_backgrounds"] if Path(p).is_file()]
        if [self.recent.itemData(i) for i in range(self.recent.count())] != recent:
            self.recent.clear()
            for p in recent:
                self.recent.addItem(Path(p).name, p)
                self.recent.setItemData(self.recent.count() - 1, p, Qt.ItemDataRole.ToolTipRole)
        self.recent.setEnabled(bool(recent))
        self.recent.setCurrentIndex(self.recent.findData(path) if enabled else -1)
        lines = [tr("panel.camera", name=self.controls.tray.manager.label(w.camera),
                    status=camera_status(w)) for w in workers]
        self.cameras.setText("\n".join(lines) if lines else (
            self.controls.tray.manager.error or tr("menu.no_cameras")))
        self.autostart.blockSignals(True)
        self.autostart.setChecked(AUTOSTART.exists())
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
