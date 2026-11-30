"""User commands share one config owner and apply to the running camera."""

import json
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
    controls.tray.open_settings = lambda: None
    controls.tray.manager.label = lambda cam: cam.name + " (blur)"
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
    assert "OBSBOT (blur)" in window.cameras.text()
    assert window.recent.currentData() == path
    window.close()
    assert controls.status()["running"]
    assert controls.status()["background"] == path


def test_ctrl_q_exits_instead_of_hiding_the_window(qt_app):
    from PyQt6.QtCore import Qt
    from PyQt6.QtTest import QTest
    from PyQt6.QtWidgets import QWidget

    from webcam_blur.controls import add_quit_shortcut

    calls = []
    window = QWidget()
    action = add_quit_shortcut(window, lambda: calls.append("quit"))
    window.show()
    window.activateWindow()
    QTest.qWait(20)
    QTest.keyClick(window, Qt.Key.Key_Q, Qt.KeyboardModifier.ControlModifier)
    qt_app.processEvents()
    assert calls == ["quit"]
    assert action.shortcut().toString() == "Ctrl+Q"
    window.close()
