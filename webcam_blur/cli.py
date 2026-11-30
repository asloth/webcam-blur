"""Commands sent to the running desktop app, without editing its settings file."""

import argparse
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path


def socket_path():
    runtime = Path(os.environ.get("XDG_RUNTIME_DIR", f"/tmp/webcam-blur-{os.getuid()}"))
    if not runtime.exists():
        runtime.mkdir(mode=0o700)
    if runtime.stat().st_uid != os.getuid() or runtime.stat().st_mode & 0o077:
        raise OSError("Webcam Blur needs a private runtime directory (mode 0700).")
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
                raise OSError("Webcam Blur closed the connection.")
            data += chunk
            if len(data) > 65536:
                raise OSError("Invalid response from Webcam Blur.")
        return json.loads(data)


def arguments(argv=None):
    parser = argparse.ArgumentParser(description="Choose a photo for your webcam background.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--background", metavar="PHOTO", help="apply a photo and remember it for future sessions")
    mode.add_argument("--blur", action="store_true", help="use background blur")
    mode.add_argument("--off", action="store_true", help="show the original camera, without an effect")
    mode.add_argument("--status", action="store_true", help="print the current status as JSON")
    mode.add_argument("--tray", action="store_true", help="start quietly at login")
    return parser.parse_args(argv)


def message_for(args):
    if args.background is not None:
        return {"action": "background", "path": str(Path(args.background).expanduser().resolve())}
    for name in ("blur", "off", "status"):
        if getattr(args, name):
            return {"action": name}
    return {"action": "show"}


def start_background_app():
    from .models import CACHE
    from .proc import module_command

    CACHE.mkdir(parents=True, exist_ok=True)
    command, env = module_command("__main__")
    with (CACHE / "app.log").open("a") as log:
        return subprocess.Popen([*command, "--tray"], env=env, stdin=subprocess.DEVNULL,
                                stdout=log, stderr=log, start_new_session=True)


def send_command(message):
    try:
        reply = request(message)
    except (ConnectionRefusedError, FileNotFoundError):
        if message["action"] == "status":
            print(json.dumps({"running": False}))
            return 0
        if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
            print("Start Webcam Blur from your desktop first (no graphical session found).", file=sys.stderr)
            return 1
        process = start_background_app()
        deadline = time.monotonic() + 30
        while True:
            try:
                reply = request(message)
                break
            except (ConnectionRefusedError, FileNotFoundError):
                if process.poll() is not None or time.monotonic() > deadline:
                    print("Webcam Blur could not start. See ~/.cache/webcam-blur/app.log.", file=sys.stderr)
                    return 1
                time.sleep(0.1)
    print(json.dumps(reply, ensure_ascii=False))
    return 0 if reply.get("ok", True) else 1
