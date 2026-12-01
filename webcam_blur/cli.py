"""Commands sent to the running desktop app, without editing its settings file."""

import argparse
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path


SERVICE_UNITS = ("virtual-background-webcam.service", "webcam-blur.service")
GRAPHICAL_ENV = (
    "DISPLAY",
    "XAUTHORITY",
    "WAYLAND_DISPLAY",
    "XDG_CURRENT_DESKTOP",
    "XDG_SESSION_TYPE",
    "QT_QPA_PLATFORM",
    "QT_QPA_PLATFORMTHEME",
    "DBUS_SESSION_BUS_ADDRESS",
    "LANG",
    "LC_ALL",
    "LANGUAGE",
)


def socket_path():
    runtime = Path(os.environ.get("XDG_RUNTIME_DIR", f"/tmp/webcam-blur-{os.getuid()}"))
    if not runtime.exists():
        runtime.mkdir(mode=0o700)
    if runtime.stat().st_uid != os.getuid() or runtime.stat().st_mode & 0o077:
        raise OSError("Virtual Background Webcam needs a private runtime directory (mode 0700).")
    return str(runtime / "webcam-blur.sock")


def request(message, timeout=3):
    with socket.socket(socket.AF_UNIX) as client:
        client.settimeout(timeout)
        client.connect(socket_path())
        client.sendall(json.dumps(message).encode() + b"\n")
        data = b""
        while b"\n" not in data:
            chunk = client.recv(4096)
            if not chunk:
                raise OSError("Virtual Background Webcam closed the connection.")
            data += chunk
            if len(data) > 65536:
                raise OSError("Invalid response from Virtual Background Webcam.")
        return json.loads(data)


def arguments(argv=None):
    parser = argparse.ArgumentParser(description="Virtual background or blur for your webcam, in every app.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--background", metavar="PHOTO", help="apply a photo and remember it for future sessions")
    mode.add_argument("--blur", action="store_true", help="use background blur")
    mode.add_argument("--off", action="store_true", help="show the original camera, without an effect")
    mode.add_argument("--status", action="store_true", help="print the current status as JSON")
    mode.add_argument("--tray", action="store_true", help="start quietly at login")
    mode.add_argument("--stop", action="store_true", help="stop the virtual camera service")
    mode.add_argument("--hide", action="store_true", help="close the control window and keep the camera running")
    mode.add_argument("--service", action="store_true", help=argparse.SUPPRESS)
    return parser.parse_args(argv)


def message_for(args):
    if args.background is not None:
        return {"action": "background", "path": str(Path(args.background).expanduser().resolve())}
    for name in ("blur", "off", "status", "stop", "hide"):
        if getattr(args, name):
            return {"action": name}
    return {"action": "start" if args.tray else "show"}


def _loaded_user_unit():
    """Name of the installed systemd user service if loaded, else None."""
    if not Path(__file__).resolve().is_relative_to("/usr"):
        return None
    for unit_name in SERVICE_UNITS:
        try:
            unit = subprocess.run(["systemctl", "--user", "show", unit_name,
                                   "-p", "LoadState", "--value"], capture_output=True, text=True, timeout=5)
            if unit.returncode == 0 and unit.stdout.strip() == "loaded":
                return unit_name
        except (OSError, subprocess.SubprocessError):
            return None
    return None


def _stop_user_service():
    """Stop the systemd user service directly if it is active (fallback for --stop)."""
    unit_name = _loaded_user_unit()
    if not unit_name:
        return False
    try:
        state = subprocess.run(["systemctl", "--user", "is-active", unit_name],
                               capture_output=True, text=True, timeout=5)
        if state.returncode == 0:
            subprocess.run(["systemctl", "--user", "stop", unit_name],
                           capture_output=True, text=True, timeout=15)
            return True
    except (OSError, subprocess.SubprocessError):
        pass
    return False


def start_background_app():
    from .models import CACHE
    from .proc import module_command

    CACHE.mkdir(parents=True, exist_ok=True)
    command, env = module_command("__main__")
    # Distro installs use a real user service. Source checkouts and non-systemd
    # desktops keep the same lifecycle with a detached background process.
    unit_name = _loaded_user_unit()
    if unit_name:
        try:
            names = [name for name in GRAPHICAL_ENV if name in env]
            if names:
                subprocess.run(["systemctl", "--user", "import-environment", *names],
                               env=env, check=True, capture_output=True, timeout=5)
            return subprocess.Popen(["systemctl", "--user", "start", unit_name],
                                    env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except (OSError, subprocess.SubprocessError):
            pass
    with (CACHE / "app.log").open("a") as log:
        return subprocess.Popen([*command, "--service"], env=env, stdin=subprocess.DEVNULL,
                                stdout=log, stderr=log, start_new_session=True)


def send_command(message, quiet=False):
    try:
        reply = request(message)
    except TimeoutError:
        if message["action"] == "stop" and _stop_user_service():
            if not quiet:
                print(json.dumps({"ok": True, "running": False}))
            return 0
        raise
    except (ConnectionRefusedError, FileNotFoundError):
        if message["action"] in ("status", "stop", "hide"):
            if message["action"] == "stop":
                _stop_user_service()
            if not quiet:
                print(json.dumps({"running": False}))
            return 0
        if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
            print("Start Virtual Background Webcam from your desktop first (no graphical session found).",
                  file=sys.stderr)
            return 1
        process = start_background_app()
        deadline = time.monotonic() + 30
        while True:
            try:
                reply = request(message)
                break
            except (ConnectionRefusedError, FileNotFoundError):
                if process.poll() not in (None, 0) or time.monotonic() > deadline:
                    print("Virtual Background Webcam could not start. See "
                          "journalctl --user -u virtual-background-webcam.service "
                          "or ~/.cache/webcam-blur/app.log.", file=sys.stderr)
                    return 1
                time.sleep(0.1)
    if not quiet:
        print(json.dumps(reply, ensure_ascii=False))
    return 0 if reply.get("ok", True) else 1
