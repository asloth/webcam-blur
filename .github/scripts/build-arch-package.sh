#!/bin/bash
# Build the Arch package from the current commit instead of the release tarball.
# Usage: build-arch-package.sh [OUTPUT_DIR] [extra makepkg args…]
set -euo pipefail
root=$(git rev-parse --show-toplevel)
ver=$(sed -n 's/^__version__ = "\(.*\)"/\1/p' "$root/webcam_blur/__init__.py")
out=$(realpath -m "${1:-$root/build/arch}")
shift || true
rm -rf "$out"
mkdir -p "$out"
git -C "$root" archive --format=tar.gz --prefix="webcam-blur-$ver/" -o "$out/webcam-blur-$ver.tar.gz" HEAD
cp "$root/packaging/arch/PKGBUILD" "$root/packaging/arch/webcam-virtual-background.install" "$out/"
sed -i -e "s/^pkgver=.*/pkgver=$ver/" \
       -e 's#^source=(.*#source=("$_name-$pkgver.tar.gz"#' \
       -e "0,/^sha256sums=('[0-9a-f]*'/s//sha256sums=('SKIP'/" "$out/PKGBUILD"
cd "$out"
makepkg --noconfirm "$@"
