"""User commands share one config owner and apply to the running camera."""

import json
import os
import subprocess
import sys
import textwrap
import threading
import time
from types import SimpleNamespace

import pytest
from PyQt6.QtCore import QCoreApplication
from PyQt6.QtGui import QImage

from webcam_blur import cli
from webcam_blur.config import Config
from webcam_blur.controls import BackgroundWindow, Controls, ControlServer


@pytest.fixture
def controls(tmp_path, qt_app):
    config = Config(tmp_path / "config.json")
    settings = config.camera("cam")
    settings.update(blur=False, controls={"brightness": 77})
    worker = SimpleNamespace(settings=settings, camera=SimpleNamespace(name="OBSBOT"),
                             output_path="/dev/video-test", in_use=True, error=None)
    tray = SimpleNamespace(app=qt_app, config=config,
                           manager=SimpleNamespace(workers={"cam": worker}, error=None),
                           build_menu=lambda: None, refresh=lambda: None)
    return Controls(tray)


def photo(tmp_path):
    path = tmp_path / "a photo.png"
    image = QImage(64, 32, QImage.Format.Format_RGB32)
    image.fill(0x2478AC)
    assert image.save(str(path))
    return str(path)


def test_photo_turns_effect_on_and_remembers_without_losing_camera_controls(controls, tmp_path):
    path = photo(tmp_path)
    result = controls.apply("background", path)
    assert result["background"] == path
    assert result["cameras"][0]["enabled"]
    saved = Config(controls.config.path)
    assert saved["background"] == path
    assert saved["recent_backgrounds"] == [path]
    assert saved.camera("cam")["controls"] == {"brightness": 77}
    controls.apply("off")
    assert not controls.status()["cameras"][0]["enabled"]
    assert controls.config["background"] == path
    controls.apply("blur")
    assert controls.config["background"] is None
    assert controls.status()["cameras"][0]["enabled"]


def test_invalid_photo_leaves_previous_background_and_saved_config(controls, tmp_path):
    controls.apply("background", photo(tmp_path))
    before = controls.config.path.read_text()
    invalid = tmp_path / "bad.png"
    invalid.write_text("not an image")
    result = controls.handle({"action": "background", "path": str(invalid)})
    assert not result["ok"]
    assert controls.config.path.read_text() == before


def test_live_socket_changes_and_reports_the_running_config(controls, tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    tmp_path.chmod(0o700)
    server = ControlServer(cli.socket_path(), controls.handle)
    path = photo(tmp_path)
    replies, errors = [], []

    def client():
        try:
            replies.append(cli.request({"action": "background", "path": path}))
            replies.append(cli.request({"action": "status"}))
            replies.append(cli.request({"action": "background", "path": "missing"}))
        except Exception as error:
            errors.append(error)

    thread = threading.Thread(target=client)
    thread.start()
    deadline = time.monotonic() + 10
    while thread.is_alive() and time.monotonic() < deadline:
        QCoreApplication.processEvents()
        time.sleep(0.001)
    thread.join(0.1)
    server.close()
    assert not thread.is_alive()
    assert not errors
    assert replies[0]["background"] == replies[1]["background"] == path
    assert replies[1]["cameras"][0]["enabled"]
    assert replies[2]["ok"] is False


def test_cli_resolves_photo_and_rejects_conflicting_commands(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert cli.message_for(cli.arguments(["--background", "a photo.png"])) == {
        "action": "background", "path": str(tmp_path / "a photo.png")}
    assert cli.message_for(cli.arguments([])) == {"action": "show"}
    with pytest.raises(SystemExit):
        cli.arguments(["--off", "--blur"])


def test_status_does_not_start_app_when_not_running(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    tmp_path.chmod(0o700)
    monkeypatch.setattr(cli, "start_background_app", lambda: pytest.fail("must not start"))
    assert cli.send_command({"action": "status"}) == 0
    assert json.loads(capsys.readouterr().out) == {"running": False}


def test_choose_button_applies_photo_and_window_survives_closing(controls, tmp_path, monkeypatch):
    from webcam_blur import app
    from webcam_blur.controls import QFileDialog

    monkeypatch.setattr(app, "AUTOSTART", tmp_path / "autostart.desktop")
    monkeypatch.setattr(app, "LEGACY_AUTOSTART", tmp_path / "legacy.desktop")
    controls.tray.open_settings = lambda: None
    controls.tray.manager.label = lambda cam: cam.name + " (virtual)"
    worker = controls.tray.manager.workers["cam"]
    worker.engine = "cpu"
    path = photo(tmp_path)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a: (path, ""))
    window = BackgroundWindow(controls)
    controls.window = window
    window.choose.click()
    assert controls.config["background"] == path
    assert window.preview.pixmap() is not None and not window.preview.pixmap().isNull()
    assert "a photo.png" in window.current.text()
    assert "OBSBOT (virtual)" in window.cameras.text()
    assert window.recent_paths == [path]
    assert len(window.thumb_buttons) == 1
    assert window.thumb_buttons[0].property("active") is True
    window.close()
    assert controls.status()["running"]
    assert controls.status()["background"] == path


def test_ctrl_q_closes_window_without_stopping_camera(controls, qt_app):
    from PyQt6.QtCore import Qt
    from PyQt6.QtTest import QTest
    from PyQt6.QtWidgets import QWidget

    from webcam_blur.controls import add_close_shortcut

    window = QWidget()
    action = add_close_shortcut(window)
    window.show()
    window.activateWindow()
    QTest.qWait(20)
    QTest.keyClick(window, Qt.Key.Key_Q, Qt.KeyboardModifier.ControlModifier)
    qt_app.processEvents()
    assert not window.isVisible()
    assert controls.status()["running"]
    assert controls.status()["cameras"][0]["in_use"]
    assert action.shortcut().toString() == "Ctrl+Q"
    window.close()


def test_hide_preserves_the_photo_and_reopen_uses_same_window(controls, tmp_path, monkeypatch):
    from webcam_blur import app

    monkeypatch.setattr(app, "AUTOSTART", tmp_path / "autostart.desktop")
    controls.tray.open_settings = lambda: None
    controls.tray.manager.label = lambda cam: cam.name + " (blur)"
    controls.tray.manager.workers["cam"].engine = "cpu"
    controls.apply("background", photo(tmp_path))
    controls.open()
    window = controls.window
    assert window.isVisible()
    result = controls.handle({"action": "hide"})
    assert not window.isVisible()
    assert result["running"] and result["cameras"][0]["in_use"]
    assert result["background"] == photo(tmp_path)
    controls.handle({"action": "show"})
    assert controls.window is window and window.isVisible()
    window.close()


def test_stopped_service_is_not_started_by_hide_or_stop(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    tmp_path.chmod(0o700)
    monkeypatch.setattr(cli, "start_background_app", lambda: pytest.fail("must not start"))
    assert cli.send_command({"action": "hide"}) == 0
    assert cli.send_command({"action": "stop"}) == 0
    assert len(capsys.readouterr().out.splitlines()) == 2


def test_installed_launcher_starts_user_service(monkeypatch):
    calls = []
    monkeypatch.setattr(cli, "__file__", "/usr/lib/python3.14/site-packages/webcam_blur/cli.py")
    monkeypatch.setenv("DISPLAY", ":42")
    monkeypatch.setenv("XDG_SESSION_TYPE", "wayland")
    monkeypatch.setenv("LANG", "en_US.UTF-8")

    def run(command, **kwargs):
        calls.append(command)
        return SimpleNamespace(returncode=0, stdout="loaded\n")

    monkeypatch.setattr(cli.subprocess, "run", run)
    monkeypatch.setattr(cli.subprocess, "Popen", lambda command, **kw: calls.append(command) or "service")
    assert cli.start_background_app() == "service"
    assert calls[-1] == ["systemctl", "--user", "start", "virtual-background-webcam.service"]
    assert "import-environment" in calls[1]
    assert {"DISPLAY", "XDG_SESSION_TYPE", "LANG"}.issubset(calls[1])


def test_launcher_waits_for_socket_after_systemctl_has_succeeded(monkeypatch, capsys):
    replies = iter([None, None, {"ok": True, "running": True}])

    def request(message):
        reply = next(replies)
        if reply is None:
            raise FileNotFoundError()
        return reply

    monkeypatch.setenv("DISPLAY", ":42")
    monkeypatch.setattr(cli, "request", request)
    monkeypatch.setattr(cli, "start_background_app", lambda: SimpleNamespace(poll=lambda: 0))
    monkeypatch.setattr(cli.time, "sleep", lambda seconds: None)
    assert cli.send_command({"action": "start"}, quiet=True) == 0
    assert capsys.readouterr().out == ""


def test_stop_camera_can_be_cancelled_during_a_call(controls, monkeypatch):
    from webcam_blur.app import QMessageBox, Tray

    calls = []
    controls.tray.app = SimpleNamespace(quit=lambda: calls.append("stopped"))
    controls.tray.controls = controls
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.StandardButton.Cancel)
    Tray.stop_camera(controls.tray)
    assert calls == []
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.StandardButton.Yes)
    Tray.stop_camera(controls.tray)
    assert calls == ["stopped"]


def test_service_survives_window_close_until_explicit_stop(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    tmp_path.chmod(0o700)
    env = dict(os.environ, XDG_CONFIG_HOME=str(tmp_path), QT_QPA_PLATFORM="offscreen")
    code = textwrap.dedent('''
        import sys
        from pathlib import Path
        from PyQt6.QtCore import QObject, pyqtSignal
        from webcam_blur import app
        class Manager(QObject):
            changed = pyqtSignal()
            def __init__(self, config):
                super().__init__()
                self.workers, self.error = {}, None
            def start(self):
                pass
            def shutdown(self):
                Path(sys.argv[1]).write_text("stopped")
        app.Manager = Manager
        app.models.ensure_models = lambda: None
        app.gpucheck.gpu_support.check = lambda **kw: None
        app.QSystemTrayIcon.isSystemTrayAvailable = lambda: True
        sys.exit(app.main(["--service"]))
    ''')
    marker = tmp_path / "shutdown"
    process = subprocess.Popen([sys.executable, "-c", code, str(marker)], env=env,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        deadline = time.monotonic() + 10
        while True:
            try:
                assert cli.request({"action": "status"})["running"]
                break
            except (FileNotFoundError, ConnectionRefusedError):
                if process.poll() is not None or time.monotonic() > deadline:
                    pytest.fail(f"service did not start: {process.communicate(timeout=2)}")
                time.sleep(.02)
        assert cli.request({"action": "show"})["running"]
        assert cli.request({"action": "hide"})["running"]
        time.sleep(.1)
        assert process.poll() is None and not marker.exists()
        assert cli.request({"action": "status"})["running"]
        assert cli.request({"action": "stop"}) == {"ok": True, "running": False}
        process.communicate(timeout=10)
        assert process.returncode == 0 and marker.read_text() == "stopped"
    finally:
        if process.poll() is None:
            process.terminate()
            process.communicate(timeout=10)


def test_service_starts_immediately_without_system_tray(tmp_path, monkeypatch):
    """Desktops without a system tray (e.g. GNOME/Hyprland) must not stall for 30s at startup."""
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    tmp_path.chmod(0o700)
    env = dict(os.environ, XDG_CONFIG_HOME=str(tmp_path), QT_QPA_PLATFORM="offscreen")
    code = textwrap.dedent('''
        import sys
        from PyQt6.QtCore import QObject, pyqtSignal
        from webcam_blur import app
        class Manager(QObject):
            changed = pyqtSignal()
            def __init__(self, config):
                super().__init__()
                self.workers, self.error = {}, None
            def start(self):
                pass
            def shutdown(self):
                pass
        app.Manager = Manager
        app.models.ensure_models = lambda: None
        app.gpucheck.gpu_support.check = lambda **kw: None
        app.QSystemTrayIcon.isSystemTrayAvailable = lambda: False
        sys.exit(app.main(["--service"]))
    ''')
    started = time.monotonic()
    process = subprocess.Popen([sys.executable, "-c", code], env=env,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        deadline = started + 5.0
        while True:
            try:
                assert cli.request({"action": "status"})["running"]
                break
            except (FileNotFoundError, ConnectionRefusedError):
                if process.poll() is not None or time.monotonic() > deadline:
                    pytest.fail("service stalled or failed without a system tray")
                time.sleep(0.02)
        assert time.monotonic() - started < 5.0
        assert cli.request({"action": "stop"}) == {"ok": True, "running": False}
        process.communicate(timeout=10)
    finally:
        if process.poll() is None:
            process.terminate()
            process.communicate(timeout=10)


def test_window_inline_controls_diagnostics_and_default_off(controls, tmp_path, monkeypatch):
    from webcam_blur import app

    monkeypatch.setattr(app, "AUTOSTART", tmp_path / "autostart.desktop")
    monkeypatch.setattr(app, "LEGACY_AUTOSTART", tmp_path / "legacy.desktop")
    controls.tray.open_settings = lambda: None
    controls.tray.manager.label = lambda cam: cam.name + " (virtual)"
    retried = []
    controls.tray.manager.error = "v4l2loopback missing"
    controls.tray.manager.retry_control = lambda: (
        retried.append(True), setattr(controls.tray.manager, "error", None)
    )
    controls.tray.manager.workers["cam"].engine = "cpu"

    window = BackgroundWindow(controls)
    controls.window = window
    assert not window.error_banner.isHidden()
    window.retry_btn.click()
    assert retried == [True]
    assert window.error_banner.isHidden()

    window.blur.click()
    assert not window.strength_row_widget.isHidden()
    window.strength_buttons["strong"].click()
    assert controls.config["strength"] == "strong"

    window.off.click()
    assert controls.config["enabled"] is False
    # Newly plugged-in cameras inherit the disabled global effect state.
    assert controls.config.camera("brand-new-cam")["blur"] is False
    window.close()
