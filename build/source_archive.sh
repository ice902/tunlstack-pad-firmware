#!/usr/bin/env bash
# Write the complete corresponding source of the two firmware files as one archive:
#
#   build/out/tunlstack-pad-firmware-$VERSION-source.tar.gz
#
# with one top folder, tunlstack-pad-firmware-$VERSION/, holding
#   qmk_firmware/   QMK at the pinned commit, every submodule's files included,
#                   with this repository's firmware/ already in place
#                   (keyboards/doio/kb16/keymaps/tunl and keyboards/ymdk/cv11)
#   build/ firmware/ flasher/ LICENSE NOTICE.md README.md   from this repository
#
# Rebuild from it with no network, in the same build container:
#   tar xzf tunlstack-pad-firmware-$VERSION-source.tar.gz
#   cd tunlstack-pad-firmware-$VERSION
#   bash build/build.sh --offline qmk_firmware
# and build/out/SHA256SUMS.txt matches the release's.
#
# Run build/build.sh first: this packs the QMK tree it prepared (QMK_DIR, default
# build/qmk_firmware) and refuses if that tree is not at the pin, or if the
# firmware in it differs from firmware/.
#
# Environment: VERSION (default: dev), QMK_DIR, SOURCE_DATE_EPOCH (the time
# stamped on every file; default: this repository's last commit). The archive
# is byte-for-byte the same for the same inputs.
set -euo pipefail
export LC_ALL=C

say() { printf 'source_archive.sh: %s\n' "$*" >&2; }
die() { say "$*"; exit 1; }

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
# This repository may belong to another user than the one running the script (a
# CI container runs as root over the runner's checkout): trust it for these reads.
rgit() { git -c safe.directory="$REPO" -C "$REPO" "$@"; }
VERSION="${VERSION:-dev}"
case "$VERSION" in
    ''|*[!A-Za-z0-9._+-]*) die "VERSION may hold only letters, digits and . _ + - (got '$VERSION')" ;;
esac
QMK="${QMK_DIR:-$REPO/build/qmk_firmware}"
[ -e "$QMK/.git" ] || die "$QMK is not a QMK checkout: run build/build.sh first"
QMK="$(cd "$QMK" && pwd)"
QMK_SHA="$(sed -n 's/^QMK_SHA=\([0-9a-f]\{40\}\)[[:space:]]*$/\1/p' "$REPO/build/qmk-pin.env")"
[ -n "$QMK_SHA" ] || die "build/qmk-pin.env has no QMK_SHA=<40 hex digits> line"
rgit rev-parse --git-dir >/dev/null 2>&1 || die "$REPO is not a git checkout"

# --- the QMK tree is the one the firmware was built from ---------------------
[ "$(git -C "$QMK" rev-parse HEAD)" = "$QMK_SHA" ] || die "$QMK is not at the pin $QMK_SHA"
if git -C "$QMK" submodule status --recursive | grep -q '^[-+U]'; then
    git -C "$QMK" submodule status --recursive | grep '^[-+U]' >&2
    die "a QMK submodule is missing, or not at the commit QMK records"
fi
if [ -n "$(git -C "$QMK" status --porcelain --untracked-files=no --ignore-submodules=none)" ]; then
    git -C "$QMK" status --short --untracked-files=no >&2
    die "QMK's own files were changed; the archive would not be QMK at the pin"
fi
KB16_KEYMAP=keyboards/doio/kb16/keymaps/tunl
CV11_BOARD=keyboards/ymdk/cv11
diff -r -x tunl_protocol.h "$REPO/firmware/kb16/keymaps/tunl" "$QMK/$KB16_KEYMAP" >&2 \
    || die "$QMK/$KB16_KEYMAP differs from firmware/kb16/keymaps/tunl: run build/build.sh"
diff -r -x tunl_protocol.h "$REPO/firmware/cv11" "$QMK/$CV11_BOARD" >&2 \
    || die "$QMK/$CV11_BOARD differs from firmware/cv11: run build/build.sh"
for copy in "$KB16_KEYMAP/tunl_protocol.h" "$CV11_BOARD/keymaps/tunl/tunl_protocol.h"; do
    cmp -s "$REPO/firmware/tunl_protocol.h" "$QMK/$copy" \
        || die "$QMK/$copy differs from firmware/tunl_protocol.h: run build/build.sh"
done

# --- file lists -------------------------------------------------------------
TOP="tunlstack-pad-firmware-$VERSION"
OUT="$REPO/build/out"
ARCHIVE="$OUT/$TOP-source.tar.gz"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

# QMK: every tracked file of QMK and of its submodules (git archive would skip
# the submodules), then the firmware files build.sh placed in it.
{
    git -C "$QMK" ls-files -z --recurse-submodules \
        | grep -zv -e "^$KB16_KEYMAP/" -e "^$CV11_BOARD/" || true
    (cd "$QMK" && find "$KB16_KEYMAP" "$CV11_BOARD" -type f -print0)
} | sort -zu > "$WORK/qmk.list"
# This repository: tracked files plus new ones not yet committed, never ignored ones.
rgit ls-files -z -co --exclude-standard -- \
        build firmware flasher LICENSE NOTICE.md README.md \
    | sort -zu > "$WORK/repo.list"
for need in build/build.sh build/qmk-pin.env firmware/tunl_protocol.h LICENSE NOTICE.md README.md; do
    grep -qzx "$need" "$WORK/repo.list" || die "$need is missing from the archive's file list"
done

EPOCH="${SOURCE_DATE_EPOCH:-$(rgit log -1 --format=%ct 2>/dev/null || echo 0)}"
TAR_OPTS=(--format=gnu --owner=0 --group=0 --numeric-owner --mtime="@$EPOCH"
          --mode=u+rwX,go+rX,go-w --null --no-recursion)
tar -cf "$WORK/source.tar" "${TAR_OPTS[@]}" -C "$QMK" --transform "s|^|$TOP/qmk_firmware/|S" \
    -T "$WORK/qmk.list"
tar -rf "$WORK/source.tar" "${TAR_OPTS[@]}" -C "$REPO" --transform "s|^|$TOP/|S" \
    -T "$WORK/repo.list"

mkdir -p "$OUT"
gzip -n -9 < "$WORK/source.tar" > "$ARCHIVE.tmp"
mv "$ARCHIVE.tmp" "$ARCHIVE"
say "$(tr -cd '\0' < "$WORK/qmk.list" | wc -c) QMK files, $(tr -cd '\0' < "$WORK/repo.list" | wc -c) files of this repository"
ls -l "$ARCHIVE" >&2
(cd "$OUT" && sha256sum "$(basename "$ARCHIVE")")
