#!/bin/bash
# Build the Arch package from the current commit (or --working-tree for uncommitted changes).
# Usage: build-arch-package.sh [--working-tree] [OUTPUT_DIR] [extra makepkg args…]
set -euo pipefail
root=$(git rev-parse --show-toplevel)
working_tree=0
if [ "${1:-}" = "--working-tree" ]; then
  working_tree=1
  shift
fi
ver=$(sed -n 's/^__version__ = "\(.*\)"/\1/p' "$root/webcam_blur/__init__.py")
out=$(realpath -m "${1:-$root/build/arch}")
shift || true
rm -rf "$out"
mkdir -p "$out"
if [ "$working_tree" -eq 1 ]; then
  tar --exclude-vcs --exclude='.venv' --exclude='build' --exclude='dist' --exclude='*.egg-info' \
      --exclude='.pytest_cache' --exclude='.ruff_cache' --exclude='__pycache__' \
      --transform="s,^\.,webcam-blur-$ver," \
      -czf "$out/webcam-blur-$ver.tar.gz" -C "$root" .
else
  git -C "$root" archive --format=tar.gz --prefix="webcam-blur-$ver/" -o "$out/webcam-blur-$ver.tar.gz" HEAD
fi
cp "$root/packaging/arch/PKGBUILD" "$root/packaging/arch/virtual-background-webcam.install" "$out/"
sed -i -e "s/^pkgver=.*/pkgver=$ver/" \
       -e 's#^source=(.*#source=("$_name-$pkgver.tar.gz"#' \
       -e "0,/^sha256sums=('[0-9a-fA-Z]*'/s//sha256sums=('SKIP'/" "$out/PKGBUILD"
cd "$out"
makepkg --noconfirm "$@"
