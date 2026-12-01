"""Live preview reader subprocess for the UI window.

Reads frames from the virtual camera (/dev/videoN) using OpenCV and writes
length-prefixed JPEG frames to stdout. Running in a subprocess keeps the main
tray/UI process free of OpenCV and NumPy and exercises the real virtual camera
pipeline end to end.
"""

import signal
import struct
import sys
import time

import cv2


def stream_preview(device, max_w=640, max_h=360, target_fps=20.0):
    stop = False

    def handle_signal(*_):
        nonlocal stop
        stop = True

    signal.signal(signal.SIGINT, handle_signal)
    signal.signal(signal.SIGTERM, handle_signal)

    cap = cv2.VideoCapture(device, cv2.CAP_V4L2)
    if not cap.isOpened():
        return 1
    cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
    out = sys.stdout.buffer
    frame_interval = 1.0 / max(1.0, target_fps)
    next_frame = 0.0
    try:
        while not stop:
            ok, frame = cap.read()
            if not ok or frame is None:
                time.sleep(0.05)
                continue
            now = time.monotonic()
            if now < next_frame:
                continue
            next_frame = now + frame_interval
            h, w = frame.shape[:2]
            scale = min(1.0, max_w / w, max_h / h)
            if scale < 1.0:
                frame = cv2.resize(frame, (max(1, round(w * scale)), max(1, round(h * scale))),
                                   interpolation=cv2.INTER_AREA)
            encoded_ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 82])
            if not encoded_ok:
                continue
            payload = buf.tobytes()
            out.write(struct.pack(">I", len(payload)))
            out.write(payload)
            out.flush()
    except (BrokenPipeError, OSError):
        pass
    finally:
        cap.release()
    return 0


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if not args:
        return 2
    device = args[0]
    max_w = int(args[1]) if len(args) > 1 else 640
    max_h = int(args[2]) if len(args) > 2 else 360
    return stream_preview(device, max_w, max_h)


if __name__ == "__main__":
    sys.exit(main())
