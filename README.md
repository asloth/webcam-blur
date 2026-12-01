<div align="center">

<img src="data/virtual-background-webcam.svg" alt="Virtual Background Webcam" width="96">

# Virtual Background Webcam

**Blur your webcam background or put any photo behind you — in every Linux app.**  
Zoom · Teams · Google Meet · Discord · Slack · OBS · Firefox · Chrome · Jitsi

[![tests](https://github.com/asloth/webcam-blur/actions/workflows/tests.yml/badge.svg)](https://github.com/asloth/webcam-blur/actions/workflows/tests.yml)
[![Arch Linux pacman](https://img.shields.io/badge/Arch%20Linux-pacman-1793d1?logo=archlinux&logoColor=white)](#install-on-arch-linux-pacman)
[![License: GPL-3.0-or-later](https://img.shields.io/badge/license-GPL--3.0--or--later-blue.svg)](LICENSE)

[Install on Arch](#install-on-arch-linux-pacman) · [Features](#features) · [Using the App](#using-the-app) · [CLI & Service](#cli--background-service) · [FAQ](#faq) · [Technical Details](#technical-details)

</div>

---

Discord, Slack, and many browser apps on Linux have no built-in virtual background. **Virtual Background Webcam** creates a virtual camera named ***"your webcam (virtual)"*** for every webcam you plug in, so any app that can open a camera automatically gets background blur or a custom photo — processed 100% locally on your machine.

| Earthrise | Cupola |
| :---: | :---: |
| ![Virtual background: Apollo 8 Earthrise](docs/images/background-earthrise.jpg) | ![Virtual background: ISS cupola](docs/images/background-cupola.jpg) |

| No effect | Light blur | Medium blur | Strong blur |
| :---: | :---: | :---: | :---: |
| ![No blur](docs/images/strength-off.jpg) | ![Light blur](docs/images/strength-light.jpg) | ![Medium blur](docs/images/strength-medium.jpg) | ![Strong blur](docs/images/strength-strong.jpg) |

<sub>Photos: NASA portrait of astronaut Sally Ride with NASA's Apollo 8 "Earthrise" (AS08-14-2383) and ISS cupola (iss038e013587). All public domain.</sub>

---

## Install on Arch Linux (pacman)

### Option 1 — One-command install (recommended)

```sh
curl -fsSL https://raw.githubusercontent.com/asloth/webcam-blur/main/scripts/install-arch.sh | sudo bash
```

This adds the `[asloth]` pacman repository (verifying GPG signatures when published), installs `python-onnxruntime-cpu` if you don't already have an `onnxruntime` package, and installs `virtual-background-webcam` with all models bundled offline.

### Option 2 — Manual `pacman.conf` setup

Add the repository to `/etc/pacman.conf` once:

```ini
[asloth]
SigLevel = Optional TrustAll
Server = https://github.com/asloth/webcam-blur/releases/download/repo
```

Then install:

```sh
sudo pacman -Syu python-onnxruntime-cpu virtual-background-webcam
```

> **Notes for Arch users:**
> - **Automatic updates:** Future releases arrive with `sudo pacman -Syu`.
> - **Kernel module (`v4l2loopback`):** The package depends on `V4L2LOOPBACK-MODULE`, so `pacman` automatically installs `v4l2loopback-dkms` on standard Arch kernels (ensure your kernel headers are installed, e.g. `linux-headers`) and reuses the built-in module on CachyOS kernels.
> - **Optional Vulkan GPU acceleration:** Install `ncnn` (`sudo pacman -S ncnn`), then restart the app to unlock **Use GPU** (AMD, NVIDIA, Intel).
> - **Upgrading from older versions:** `virtual-background-webcam` seamlessly replaces `webcam-virtual-background` and `webcam-blur` while preserving `~/.config/webcam-blur/config.json`.
> - **Build yourself:** Download `PKGBUILD` and `virtual-background-webcam.install` from the [latest release](https://github.com/asloth/webcam-blur/releases/latest) and run `makepkg -si`.

### Quick start

1. Open **Virtual Background Webcam** from your application menu (or run `virtual-background-webcam`).
2. Click **Choose photo…** (or drag and drop an image onto the window), or select **Blur** / **No effect**. Toggle **Live preview** to check how it looks.
3. In Zoom, Discord, Meet, Slack, or OBS, select the camera ending in **`(virtual)`**.
4. Close the window when you're done — your virtual camera keeps running quietly in the background.

---

## Features

- **Works in every app.** Each webcam gets a twin named *"your webcam (virtual)"*. Pick it in any video call or streaming app.
- **Live camera preview.** Check your cutout, blur strength, or background photo inside the app before joining a call. Preview shuts down automatically when toggled off or when you close the window.
- **No tray required.** Every control — mode, blur strength, recent photo thumbnails, drag-and-drop, quality, GPU toggle, resource usage, webcam settings, and Stop camera — lives right in the main window (ideal for GNOME, Hyprland, and Sway), plus an optional system tray icon.
- **Instant switching.** Swap photos, blur strength, or effect mode live during a call with no restarts and no dropped frames.
- **Plug and play.** New webcams are detected automatically; unplugging cleans up their virtual camera once apps release it.
- **Persistent webcam controls.** Adjust brightness, contrast, white balance, exposure, focus, and zoom; your changes are re-applied automatically whenever the webcam is reconnected.
- **Zero idle overhead.** When no app is using the virtual camera, the real webcam stays off and the background service uses ~40 MB of RAM and virtually zero CPU.
- **Light CPU default, optional Vulkan GPU.** ~0.6 CPU cores and 220 MB RAM at 720p/30 fps on CPU; optional Vulkan GPU acceleration via `ncnn` offloads higher qualities and 60 fps.
- **100% private & offline.** All models ship in the package and run locally — no accounts, no cloud, no telemetry.
- **Localized.** Available in English, Spanish, and French ([adding a language](CONTRIBUTING.md) is a single JSON file).

---

## Using the App

### Main window & background photos

- **Choose photo…** (or **drag and drop** any PNG, JPEG, WebP, or BMP onto the window) applies a background photo immediately and turns the effect on.
- **Recent photos** appear as a visual thumbnail strip (last 5 images) for one-click switching.
- **Live preview** opens a live feed of the exact virtual camera output so you can inspect lighting and edges without opening a call app.
- **Copy camera name** copies the virtual camera label so you know exactly what to pick in your call app.
- **Any image size works:** Photos are scaled and centre-cropped to fill the frame without stretching, transparent PNG/WebP files composite cleanly, and if a file goes missing the app falls back to blur and retries every 2 seconds.
- **Closing the window** (`Ctrl+Q`, **Close window**, or the title-bar `×`) closes only the UI — your virtual camera stays active during calls. Use **Stop camera…** (with a confirmation warning if an app is actively using the camera) or `virtual-background-webcam --stop` to shut it down.

### System tray (optional)

| <picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/icon-on-dark.png"><img src="docs/images/icon-on-light.png" alt="Effect on" width="76"></picture> | <picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/icon-live-dark.png"><img src="docs/images/icon-live-light.png" alt="Camera in use" width="76"></picture> | <picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/icon-off-dark.png"><img src="docs/images/icon-off-light.png" alt="Effect off" width="76"></picture> |
| :---: | :---: | :---: |
| Effect on | Camera in use | Effect off |

Left-click opens the main window; right-click opens the quick menu (blur strength, background picker, quality, GPU toggle, autostart, live CPU/RAM/VRAM usage, and Stop camera). On desktops without a tray, the app starts immediately with full controls in the main window.

### Webcam settings window

<img src="docs/images/settings.png" alt="The webcam settings window" width="420">

One tab per connected webcam:

- **Enable background effect:** Toggle processing per webcam and see whether an app is currently reading it.
- **Resolution:** Pick any resolution and frame rate your webcam advertises (*Automatic* chooses 720p @ 30 fps). Resolution changes apply once no app holds the camera open.
- **Image controls:** Native V4L2 sliders for brightness, contrast, gain, white balance, exposure, anti-flicker, focus, and zoom — applied live during calls and automatically restored whenever the webcam is replugged.
- **Reset image settings:** Restores hardware defaults and clears saved overrides.

---

## CLI & Background Service

Control the running camera from any terminal, keybinding, or script — even mid-call:

```sh
virtual-background-webcam --background "$HOME/Pictures/office.jpg"
virtual-background-webcam --blur
virtual-background-webcam --off
virtual-background-webcam --status   # prints JSON without starting the service
virtual-background-webcam --hide     # closes the window, keeps camera running
virtual-background-webcam --stop     # stops the background service
virtual-background-webcam            # opens the control window
```

*(The `webcam-blur` command remains available as a backwards-compatible alias.)*

On Arch Linux, the camera runs under the `virtual-background-webcam.service` systemd user unit (no root daemon needed). Source checkouts and non-systemd desktops use a detached background process with the same lifecycle.

```sh
systemctl --user status virtual-background-webcam.service
journalctl --user -u virtual-background-webcam.service
```

---

## Other Distributions / From Source

Requirements: Python ≥ 3.11, PyQt6, OpenCV, NumPy, pyudev, onnxruntime, and the `v4l2loopback` kernel module (≥ 0.13). Optional GPU support requires `libncnn.so.1` (built with Vulkan) and a Vulkan driver.

> Note: Ubuntu 24.04 ships `v4l2loopback` 0.12, which lacks runtime device creation (`/dev/v4l2loopback`); build a newer `v4l2loopback` from source there.

1. Clone the repository:

   ```sh
   git clone https://github.com/asloth/webcam-blur.git
   cd webcam-blur
   ```

2. Install the udev rule, module config, and user service (as root):

   ```sh
   install -Dm644 data/60-webcam-blur.rules /etc/udev/rules.d/60-webcam-blur.rules
   install -Dm644 data/modprobe.conf /etc/modprobe.d/webcam-blur.conf
   install -Dm644 data/modules-load.conf /etc/modules-load.d/webcam-blur.conf
   install -Dm644 data/virtual-background-webcam.service /usr/lib/systemd/user/virtual-background-webcam.service
   udevadm control --reload && modprobe v4l2loopback
   ```

3. Run the app (downloads models to `~/.local/share/webcam-blur/models` on first start):

   ```sh
   python -m webcam_blur
   ```

---

## FAQ

<details>
<summary><strong>Does it give Discord, Slack, or browsers a virtual background?</strong></summary>

Yes. Pick the `(virtual)` camera in Discord, Slack, Zoom, Teams, Meet, Firefox, Chrome, OBS, or any other app. Because the background is applied before the app receives video, the app doesn't need native virtual background support.
</details>

<details>
<summary><strong>Will it slow down my computer?</strong></summary>

Only while an app (or Live preview) is reading the camera. At default settings (720p @ 30 fps, *Low* quality, CPU), processing uses ~0.6 CPU cores and ~220 MB RAM on a Ryzen 7 9800X3D. While idle, the real webcam stays off and the service uses ~40 MB RAM and ~0.02 cores. See [Memory and speed](#memory-and-speed).
</details>

<details>
<summary><strong>The "Use GPU" option is disabled or missing.</strong></summary>

GPU acceleration uses Vulkan via [ncnn](https://github.com/Tencent/ncnn): install it on Arch with `sudo pacman -S ncnn`, then restart the service (`virtual-background-webcam --stop && virtual-background-webcam`). Works with standard Vulkan drivers (`vulkan-radeon`, `vulkan-intel`, `nvidia-utils`). At startup, a quick sandboxed check verifies that GPU output matches CPU accuracy and is faster; check `journalctl --user -u virtual-background-webcam.service` for details.
</details>

<details>
<summary><strong>I chose 60 fps but my app gets 30 fps.</strong></summary>

Many webcams drop their frame rate in dim light to increase exposure time. In **Webcam settings… → Exposure**, untick *Lower the frame rate in dim light* (or add more front lighting).
</details>

<details>
<summary><strong>Can my video app negotiate a different resolution?</strong></summary>

No — `v4l2loopback` exposes one format at a time. Choose your desired resolution and frame rate in **Webcam settings… → Resolution**; it takes effect as soon as no app is reading the camera.
</details>

<details>
<summary><strong>Parts of my hair or headset get blurred.</strong></summary>

AI person matting works best with good front lighting and contrast between you and your background. Trying **Standard** or **High** quality improves fine edges around hair and fast motion.
</details>

---

## Technical Details

### Architecture

```text
              ┌────────── service / UI process (always running, ~40 MB) ─────────┐
 udev ──────▶ │ detects webcams, manages v4l2loopback devices, keeps formats     │
              │ ready (black frames when idle), serves UI, tray, and local IPC   │
              └──────────┬─────────────────────────────┬─────────────────────────┘
                         │ an app opens                │ optional Live preview
                         │ "<webcam> (virtual)"        ▼
                         ▼               ┌─── preview subprocess (while visible) ─┐
              ┌─── stream subprocess ──┐ │ reads virtual camera → JPEG frames     │
 webcam ────▶ │ capture → RVM matting  │ └────────────────────────────────────────┘
              │ → blur/photo → writes  │ ──▶ Zoom / Discord / Meet / OBS / Preview
              │ via handed-over FD     │
              └────────────────────────┘
```

- **Virtual cameras** are created and removed dynamically through `/dev/v4l2loopback` (`devices=0`) with a `uaccess` udev rule for the logged-in user. Greyscale-only devices (such as IR face-login cameras) are automatically skipped.
- **Minimal idle footprint:** The main service process never imports OpenCV, NumPy, ONNX Runtime, or `ncnn`. Heavy ML/video libraries live exclusively inside the on-demand `stream` subprocess (exits 3 seconds after the last reader disconnects) and the optional `preview` subprocess (exits immediately when Live preview is toggled off or the window closes).
- **Person matting** uses [Robust Video Matting](https://github.com/PeterL1n/RobustVideoMatting): ONNX Runtime on CPU and [ncnn](https://github.com/Tencent/ncnn) (Vulkan, FP16 via ctypes) on GPU, with background-weighted Gaussian blur so foreground colors don't bleed into the background.
- **Quality tiers:**

  | Quality | CPU | Vulkan GPU (`ncnn`) |
  | --- | --- | --- |
  | **Low** *(default)* | MobileNetV3, 320 px wide | MobileNetV3, 640 px wide |
  | **Standard** | MobileNetV3, 640 px wide | MobileNetV3, full resolution |
  | **High** | ResNet50, 640 px wide | ResNet50, full resolution |

  If the model cannot keep pace with the camera frame rate, an adaptive frame-skipper keeps video smooth while updating the matte less frequently.

### Memory and speed

Measured on a Ryzen 7 9800X3D with a Radeon RX 9070 XT (Vulkan, RADV) and a Logitech C922 (PSS memory across all app processes):

| Mode | 720p @ 30 fps | 720p @ 60 fps | 1080p @ 30 fps | RAM (720p / 1080p) | VRAM (720p / 1080p) |
| --- | --- | --- | --- | --- | --- |
| Idle (no active reader) | 0.02 cores | 0.02 cores | 0.02 cores | 40 MB | — |
| CPU · *Low* (default) | 0.6 cores | 0.9 cores | 1.0 cores | 220 / 240 MB | — |
| CPU · *Standard* | 1.3 cores | 1.6 cores | 1.8 cores | 260 / 280 MB | — |
| CPU · *High* | 1.7 cores | 2.5 cores¹ | 2.1 cores | 480 / 490 MB | — |
| GPU · *Low* | 0.6 cores | 0.8 cores | 0.9 cores | 260 / 290 MB | 60 / 60 MB |
| GPU · *Standard* | 0.6 cores | 1.1 cores | 1.0 cores | 280 / 350 MB | 80 / 110 MB |
| GPU · *High* | 0.6 cores | 1.1 cores | 1.0 cores | 320 / 360 MB | 200 / 230 MB |

<sub>¹ ResNet50 runs on every third frame on CPU at 60 fps to maintain full video frame rate.</sub>

### Configuration file

Settings are managed through the UI and stored in `~/.config/webcam-blur/config.json`:

| Key | Meaning |
| --- | --- |
| `enabled` | Default effect state (`true` / `false`) applied to newly plugged-in webcams |
| `strength` | `light`, `medium`, or `strong` |
| `use_gpu` | `true` / `false` (default) |
| `quality` | `low` (default), `standard`, or `high` |
| `background` | Path to the active background photo, or `null` for blur |
| `recent_backgrounds` | Up to 5 most recently used background photo paths |
| `language` | Locale code (e.g. `"es"`, `"fr"`), or `null` to follow system locale |
| `cameras.<id>.blur` | Effect enabled (`true` / `false`) for this camera |
| `cameras.<id>.mode` | Chosen `{"width", "height", "fps"}` or `null` for automatic |
| `cameras.<id>.controls` | Saved V4L2 image settings restored on plug-in |
| `cameras.<id>.virtual` | Set to `false` to skip creating a virtual camera for a specific device |

### Limitations

- **Format negotiation:** Apps cannot negotiate arbitrary formats on a `v4l2loopback` device; pick the resolution in **Webcam settings…**.
- **OBS Virtual Camera:** OBS may expect its own `v4l2loopback` module options; with `devices=0`, adjust OBS's module options if using both simultaneously.
- **GPU testing:** Verified primarily on AMD (RADV) and CPU; the startup self-test safely keeps GPU mode disabled if any driver misbehaves.

### Development

See [CONTRIBUTING.md](CONTRIBUTING.md) for code layout, translations, and running tests. GitHub Actions runs `ruff`, unit tests across Python 3.11–3.14, real `v4l2loopback` integration tests, and full Arch Linux `makepkg` + `namcap` verification.

---

## License & Credits

Licensed under **GPL-3.0-or-later** ([LICENSE](LICENSE)).

- Originally created by [JiPaix](https://github.com/JiPaix/webcam-blur) as *Webcam Blur*.
- Extended and packaged as **Virtual Background Webcam** by [asloth](https://github.com/asloth/webcam-blur) with virtual photo backgrounds, live camera preview, full in-window controls, systemd user service, and Arch Linux `pacman` packaging.
- Person matting powered by [Robust Video Matting](https://github.com/PeterL1n/RobustVideoMatting) (GPL-3.0).
