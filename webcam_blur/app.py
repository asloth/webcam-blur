"""Tray application."""

import fcntl
import os
import shlex
import shutil
import signal
import sys
import traceback
from pathlib import Path

from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer
from PyQt6.QtGui import QAction, QActionGroup, QColor, QIcon, QPainter, QPen, QPixmap
from PyQt6.QtWidgets import QApplication, QMenu, QMessageBox, QSystemTrayIcon

from . import cli, gpucheck, i18n, models
from .config import QUALITIES, STRENGTHS, Config
from .i18n import number, tr
from .manager import Manager
from .resources import ResourceMeter
from .settings import SettingsWindow
from .controls import Controls, ControlServer, add_close_shortcut

AUTOSTART_DIR = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "autostart"
AUTOSTART = AUTOSTART_DIR / "virtual-background-webcam.desktop"
LEGACY_AUTOSTART = AUTOSTART_DIR / "webcam-blur.desktop"
APP_ICON_PATH = Path(__file__).resolve().parent / "data" / "icon.svg"


def app_icon():
    """Application icon for windows and taskbar."""
    if APP_ICON_PATH.is_file():
        icon = QIcon(str(APP_ICON_PATH))
        if not icon.isNull():
            return icon
    return webcam_icon(QColor(232, 238, 248), True, False)


def webcam_icon(fg, blur_on, live):
    """Drawn webcam: blue lens when blur is on, red dot while a camera is in use."""
    pm = QPixmap(64, 64)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(fg)
    p.drawRect(QRectF(29, 44, 6, 8))  # stand
    p.drawRoundedRect(QRectF(16, 52, 32, 6), 3, 3)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(QPen(fg, 5))
    p.drawEllipse(QPointF(32, 26), 19, 19)  # body
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(61, 174, 233) if blur_on else QColor(fg.red(), fg.green(), fg.blue(), 110))
    p.drawEllipse(QPointF(32, 26), 8, 8)  # lens
    if live:
        p.setBrush(QColor(237, 21, 21))
        p.drawEllipse(QPointF(53, 9), 8, 8)
    p.end()
    return QIcon(pm)


def engine_text(engine):
    if engine.startswith("gpu_error:"):
        return tr("engine.gpu_error", error=engine[len("gpu_error:"):])
    return tr(f"engine.{engine}") if engine else "…"


def camera_state(worker):
    """("on" / "off", "idle" / "in use, GPU" / error) of one webcam."""
    if worker.error:
        status = tr("status.error", error=tr(worker.error))
    elif worker.in_use:
        status = tr("status.in_use", engine=engine_text(worker.engine))
    else:
        status = tr("status.idle")
    return tr("tooltip.on" if worker.settings["blur"] else "tooltip.off"), status


def camera_status(worker):
    state, status = camera_state(worker)
    return tr("settings.status", state=state, status=status)


class Tray:
    def __init__(self, app, manager, config):
        self.app, self.manager, self.config = app, manager, config
        fg = app.palette().windowText().color()
        self.icons = {(on, live): webcam_icon(fg, on, live) for on in (False, True) for live in (False, True)}
        self.tray = QSystemTrayIcon(self.icons[(True, False)])
        self.menu = QMenu()
        self.tray.setContextMenu(self.menu)
        self.tray.activated.connect(self.on_activated)
        self.layout = None
        self.settings = None  # the settings window, created when first opened
        self.controls = Controls(self)
        manager.changed.connect(self.refresh)
        self.timer = QTimer(interval=3000, timeout=self.refresh)
        self.timer.start()
        self.meter = ResourceMeter()
        self.usage = None
        self.resources = None
        self.resource_timer = QTimer(interval=2000, timeout=self.update_resources)
        self.resource_timer.start()
        self.refresh()
        self._tray_checks = 0
        self._tray_timer = QTimer(interval=2000, timeout=self._ensure_tray_visible)
        self._ensure_tray_visible()

    def _ensure_tray_visible(self):
        """Show the tray icon as soon as a system tray exists, without blocking startup."""
        if QSystemTrayIcon.isSystemTrayAvailable():
            if not self.tray.isVisible():
                self.tray.show()
                if self.manager.error:
                    self.tray.showMessage(tr("app.name"), self.manager.error, QSystemTrayIcon.MessageIcon.Warning)
            self._tray_timer.stop()
            return
        self._tray_checks += 1
        if self._tray_checks == 1:
            self._tray_timer.start()
        elif self._tray_checks >= 60:
            self._tray_timer.stop()

    def set_option(self, key, value):
        """Update a global setting, wake live workers immediately, and sync all UI."""
        self.config[key] = value
        if hasattr(self.manager, "notify_workers"):
            self.manager.notify_workers()
        self.build_menu()
        self.refresh()

    def build_menu(self):
        """(Re)build the menu; needed whenever the webcams or their mode lists change."""
        m = self.menu
        m.clear()
        m.addAction(tr("panel.title"), self.controls.open)
        m.addAction(tr("menu.webcam_settings"), self.open_settings)
        if not self.manager.workers:
            m.addAction(self.manager.error or tr("menu.no_cameras")).setEnabled(False)
        m.addSeparator()

        sub = m.addMenu(tr("menu.strength"))
        group = QActionGroup(sub)
        for key in STRENGTHS:
            act = QAction(tr(f"strength.{key}"), sub, checkable=True)
            act.setChecked(self.config["strength"] == key)
            act.triggered.connect(lambda _=False, k=key: self.set_option("strength", k))
            group.addAction(act)
            sub.addAction(act)

        sub = m.addMenu(tr("menu.background"))
        group = QActionGroup(sub)
        background = self.config["background"]
        act = QAction(tr("background.blur"), sub, checkable=True)
        act.setChecked(background is None)
        act.triggered.connect(lambda: self.set_background(None))
        group.addAction(act)
        sub.addAction(act)
        shown = [p for p in self.config["recent_backgrounds"] if Path(p).exists()]
        if background is not None and background not in shown:
            shown.insert(0, background)  # still listed (checked) when its file is gone, so the blur is explained
        for path in shown:
            name = Path(path).name
            label = tr("background.image", name=name) if Path(path).exists() else tr("background.missing", name=name)
            act = QAction(label, sub, checkable=True)
            act.setChecked(path == background)
            act.triggered.connect(lambda _=False, p=path: self.set_background(p))
            group.addAction(act)
            sub.addAction(act)
        sub.addSeparator()
        sub.addAction(tr("background.choose"), self.choose_background)
        if any(p in shown for p in self.config["recent_backgrounds"]):  # only when a recent image is listed
            sub.addAction(tr("background.clear_recent"), self.clear_recent_backgrounds)

        # GPU options are only offered where the startup check ran a model on the GPU.
        gpu_ok = gpucheck.gpu_support.state == "ok"
        sub = m.addMenu(tr("menu.quality"))
        group = QActionGroup(sub)
        for key in QUALITIES:
            act = QAction(tr(f"quality.{key}"), sub, checkable=True)
            act.setChecked(self.config["quality"] == key)
            act.triggered.connect(lambda _=False, k=key: self.set_option("quality", k))
            group.addAction(act)
            sub.addAction(act)
        if gpu_ok:
            act = m.addAction(tr("menu.use_gpu"))
            act.setCheckable(True)
            act.setChecked(self.config["use_gpu"])
            act.toggled.connect(lambda on: self.set_option("use_gpu", on))
        elif gpucheck.gpu_support.state == "no_ncnn":
            m.addAction(tr("menu.use_gpu_needs_ncnn")).setEnabled(False)

        m.addSeparator()
        act = m.addAction(tr("menu.autostart"))
        act.setCheckable(True)
        act.setChecked(is_autostart_enabled())
        act.toggled.connect(self.toggle_autostart)
        self.resources = m.addAction("")
        self.resources.setEnabled(False)
        self.update_resources(sample=False)
        m.addAction(tr("menu.stop_camera"), self.stop_camera)

    def toggle_autostart(self, on):
        set_autostart(on)
        self.controls.refresh()

    def stop_camera(self):
        if any(w.in_use for w in self.manager.workers.values()):
            answer = QMessageBox.question(
                self.controls.window, tr("menu.stop_camera"), tr("panel.stop_warning"),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel)
            if answer != QMessageBox.StandardButton.Yes:
                return
        self.app.quit()

    def set_background(self, path):
        reply = self.controls.handle({"action": "background" if path else "blur", "path": path})
        if not reply["ok"]:
            self.tray.showMessage(tr("app.name"), reply["error"], QSystemTrayIcon.MessageIcon.Warning)

    def clear_recent_backgrounds(self):
        self.config["recent_backgrounds"] = []  # the current background stays
        self.build_menu()
        self.controls.refresh()

    def choose_background(self):
        self.controls.open()
        self.controls.window.choose_photo()

    def set_camera(self, key, setting, value):
        self.config.camera(key)[setting] = value
        self.config.save()
        if hasattr(self.manager, "notify_workers"):
            self.manager.notify_workers()
        self.refresh()

    def open_settings(self):
        if self.settings is None:
            self.settings = SettingsWindow(self.manager, self.config, self.set_camera, camera_status)
            self.settings.setWindowIcon(app_icon())
            add_close_shortcut(self.settings)
        self.settings.open()

    def on_activated(self, reason):
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            self.controls.open()

    def refresh(self):
        layout = (tuple((k, len(w.modes)) for k, w in sorted(self.manager.workers.items())),
                  gpucheck.gpu_support.state)
        if layout != self.layout:
            self.layout = layout
            self.build_menu()
        workers = sorted(self.manager.workers.values(), key=lambda w: w.camera.name)
        lines = [tr("tooltip.camera", name=w.camera.name, state=camera_state(w)[0], status=camera_state(w)[1])
                 for w in workers]
        if not lines:
            lines.append(self.manager.error or tr("menu.no_cameras"))
        any_on = any(w.settings["blur"] for w in workers)
        live = any(w.in_use for w in workers)
        self.tray.setIcon(self.icons[(any_on, live)])
        self.tray.setToolTip(tr("app.tooltip_title") + "\n" + "\n".join(lines))
        if self.settings is not None and self.settings.isVisible():
            self.settings.refresh()
        self.controls.refresh()

    def update_resources(self, sample=True):
        if sample or self.usage is None:
            self.usage = self.meter.sample()
        text = resources_text(self.usage)
        if self.resources is not None:
            self.resources.setText(text)
        if self.controls.window is not None and self.controls.window.isVisible():
            self.controls.window.set_resources(text)


def size_text(n):
    if n >= 1e9:
        return tr("unit.gb", value=number(n / 1e9, 1))
    return tr("unit.mb", value=number(n / 1e6, 0))


def resources_text(usage):
    cpu = number(usage["cpu"], 1 if usage["cpu"] < 10 else 0)
    if usage["vram"] is None:
        return tr("menu.resources", cpu=cpu, ram=size_text(usage["ram"]))
    return tr("menu.resources_vram", cpu=cpu, ram=size_text(usage["ram"]), vram=size_text(usage["vram"]))


def launch_command():
    """Command line that starts this app, for the autostart entry."""
    exe = shutil.which("virtual-background-webcam") or shutil.which("webcam-blur")
    if exe:
        return f"{shlex.quote(exe)} --tray"
    root = Path(__file__).resolve().parent.parent  # running from a source checkout
    return f"env PYTHONPATH={shlex.quote(str(root))} {shlex.quote(sys.executable)} -m webcam_blur --tray"


def is_autostart_enabled():
    return AUTOSTART.exists() or LEGACY_AUTOSTART.exists()


def set_autostart(on):
    LEGACY_AUTOSTART.unlink(missing_ok=True)
    if on:
        AUTOSTART.parent.mkdir(parents=True, exist_ok=True)
        AUTOSTART.write_text(
            "[Desktop Entry]\nType=Application\n"
            f"Name={tr('app.name')}\nExec={launch_command()}\nIcon=virtual-background-webcam\n"
            "Terminal=false\nX-GNOME-Autostart-enabled=true\n")
    else:
        AUTOSTART.unlink(missing_ok=True)


def single_instance():
    """Hold a lock for the app's lifetime; return None if another instance has it."""
    path = Path(cli.socket_path()).with_suffix(".lock")
    f = open(path, "w")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        f.close()
        return None
    return f


def log_exception(exc_type, exc, tb):
    # PyQt aborts the whole app on an exception raised in a slot unless a hook is set.
    traceback.print_exception(exc_type, exc, tb)


def main(argv=None):
    sys.excepthook = log_exception
    args = cli.arguments(argv)
    message = cli.message_for(args)
    if not args.service:
        try:
            return cli.send_command(message, quiet=args.tray)
        except (OSError, ValueError) as error:
            print(str(error), file=sys.stderr)
            return 1
    lock = single_instance()
    if lock is None:
        return 0
    config = Config()
    i18n.setup(config["language"])
    models.ensure_models()

    app = QApplication([sys.argv[0]])
    app.setApplicationName("virtual-background-webcam")
    app.setApplicationDisplayName(tr("app.name"))
    app.setDesktopFileName("virtual-background-webcam")
    app.setWindowIcon(app_icon())
    app.setQuitOnLastWindowClosed(False)
    signal.signal(signal.SIGINT, lambda *_: app.quit())
    signal.signal(signal.SIGTERM, lambda *_: app.quit())

    manager = Manager(config)
    tray = Tray(app, manager, config)
    server = ControlServer(cli.socket_path(), tray.controls.handle)
    manager.start()
    gpucheck.gpu_support.check(on_done=manager.changed.emit)
    # Let Python handle SIGINT/SIGTERM while Qt's event loop runs.
    tick = QTimer(interval=500, timeout=lambda: None)
    tick.start()
    rc = app.exec()
    if tray.controls.window is not None:
        tray.controls.window.stop_preview()
    manager.shutdown()
    server.close()
    del tray, lock
    return rc
