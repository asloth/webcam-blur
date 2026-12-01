#!/usr/bin/env bash
# Install Virtual Background Webcam on Arch Linux via pacman.
# Adds the [asloth] pacman repository (idempotently), imports its signing key if
# published, installs python-onnxruntime-cpu by default (avoiding CUDA/ROCm prompts),
# and installs virtual-background-webcam.
set -euo pipefail

REPO_NAME="asloth"
REPO_URL="https://github.com/asloth/webcam-blur/releases/download/repo"
PKG_NAME="virtual-background-webcam"

if [ "${EUID:-$(id -u)}" -ne 0 ]; then
  exec sudo bash "$0" "$@"
fi

if ! command -v pacman >/dev/null 2>&1; then
  echo "Error: pacman not found. This installer is for Arch Linux and derivatives." >&2
  exit 1
fi

SIG_LEVEL="Optional TrustAll"
TMP_KEY=$(mktemp)
trap 'rm -f "$TMP_KEY"' EXIT

if curl -fsSL "$REPO_URL/$REPO_NAME.gpg" -o "$TMP_KEY" 2>/dev/null && [ -s "$TMP_KEY" ]; then
  echo "==> Importing $REPO_NAME repository GPG signing key..."
  FPR=$(gpg --with-colons --import-options show-only --import "$TMP_KEY" 2>/dev/null | awk -F: '/^fpr:/ {print $10; exit}')
  if [ -n "$FPR" ]; then
    pacman-key --add "$TMP_KEY"
    pacman-key --lsign-key "$FPR"
    SIG_LEVEL="Required DatabaseOptional"
  fi
fi

if grep -q "^\[$REPO_NAME\]" /etc/pacman.conf; then
  echo "==> [$REPO_NAME] repository is already configured in /etc/pacman.conf."
else
  echo "==> Adding [$REPO_NAME] repository to /etc/pacman.conf..."
  cat >> /etc/pacman.conf <<EOF

[$REPO_NAME]
SigLevel = $SIG_LEVEL
Server = $REPO_URL
EOF
fi

EXTRA_PKGS=()
# Pre-select the lightweight CPU build of onnxruntime unless the user already has one.
if ! pacman -Qq python-onnxruntime >/dev/null 2>&1 \
   && ! pacman -Qq python-onnxruntime-cpu >/dev/null 2>&1 \
   && ! pacman -Qq python-onnxruntime-cuda >/dev/null 2>&1 \
   && ! pacman -Qq python-onnxruntime-rocm >/dev/null 2>&1 \
   && ! pacman -Qq python-onnxruntime-opt-cuda >/dev/null 2>&1 \
   && ! pacman -Qq python-onnxruntime-opt-rocm >/dev/null 2>&1; then
  EXTRA_PKGS+=(python-onnxruntime-cpu)
fi

echo "==> Installing $PKG_NAME..."
pacman -Syu --needed "${EXTRA_PKGS[@]}" "$PKG_NAME"

echo ""
echo "Done! Launch 'Virtual Background Webcam' from your application menu"
echo "or run: virtual-background-webcam"
echo "(Optional GPU acceleration: sudo pacman -S ncnn)"
