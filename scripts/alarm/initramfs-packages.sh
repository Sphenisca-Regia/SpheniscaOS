#!/bin/sh
# SPDX-License-Identifier: MPL-2.0
# Unpack the "initramfs" set of a locked ALARM snapshot into an initramfs
# staging tree: the ALARM source of scripts/pixel/make-initramfs.sh
# (XXOS_DISTRO=alarm). Runs on the host as an ordinary user, with no
# scriptlets and no emulator, and never touches a mirror.
#
#   initramfs-packages.sh STAGE
#
# Environment:
#   ALARM_SNAPSHOT   snapshot id in $ALARM_WORK (default: the newest complete)
#   ALARM_REPO_PUB   public key the snapshot must be signed by
#                    (default: the development key in $ALARM_WORK/keys)
#   EXTRA_PACKAGES   more ALARM packages to unpack whole (from the same lock)
#
# Checks, before anything is unpacked: the lock's signature (repository
# key), each package's SHA-256 against the lock and its signature by the
# pinned ALARM build key. The set's packages are unpacked whole (minus
# headers, static libraries, locales and docs). Shared libraries they need
# from other packages are found through the snapshot's signed files
# database and only those library files are taken: ALARM's modetest links
# cairo, and the whole of cairo's closure has no place in an initramfs.
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
# shellcheck source-path=SCRIPTDIR source=lib.sh
. "$HERE/lib.sh"
need gpgv sha256sum bsdtar readelf awk

[ $# -eq 1 ] || die "usage: initramfs-packages.sh STAGE"
stage=$1
[ -d "$stage" ] || die "no staging directory $stage"

id=${ALARM_SNAPSHOT:-$(latest_snapshot)}
[ -n "$id" ] || die "no complete snapshot in $ALARM_WORK (run snapshot.sh)"
case $id in *[!A-Za-z0-9._-]*) die "bad snapshot id '$id'" ;; esac
S=$ALARM_WORK/$id
R=$S/repo/$ALARM_ARCH
[ -f "$S/DONE" ] || die "snapshot $id is not complete"
pub=${ALARM_REPO_PUB:-$DEVKEY_PUB}
[ -f "$pub" ] || die "no repository public key $pub"
keyring=$S/keyring/archlinuxarm.kbx.gpg
lock=$S/$REPO_NAME.lock

T=$(mktemp -d)
trap 'rm -rf "$T"' EXIT INT TERM

# --- Signed inputs ------------------------------------------------------------
gpgv --keyring "$pub" "$lock.sig" "$lock" 2>"$T/gpgv.log" ||
    die "lock signature check failed: $(cat "$T/gpgv.log")"
files_db=$R/$REPO_NAME.files.tar.zst
gpgv --keyring "$pub" "$files_db.sig" "$files_db" 2>"$T/gpgv.log" ||
    die "files database signature check failed: $(cat "$T/gpgv.log")"
echo "ALARM snapshot $id: lock and files database signed by the repository key"

# name -> file, sha256 from the lock; package directory (name-version) -> name.
grep -v '^#' "$lock" >"$T/lock"
mkdir "$T/files"
bsdtar -xf "$files_db" -C "$T/files"
# soname index: usr/lib/<file> -> package name, for every locked package.
for d in "$T"/files/*/; do
    d=${d%/}
    awk -v dir="${d##*/}" 'NR == FNR { nv[$1 "-" $2] = $1; next }
        /^usr\/lib\/[^\/]+$/ && (dir in nv) { print substr($0, 9) "\t" nv[dir] }' \
        "$T/lock" "$d/files"
done >"$T/sonames"

# fetch NAME: check the locked package file of NAME; print its path.
fetch() {
    line=$(awk -F'\t' -v n="$1" '$1 == n' "$T/lock")
    [ -n "$line" ] || die "package $1 is not in the lock of $id"
    file=$(echo "$line" | cut -f4)
    sum=$(echo "$line" | cut -f5)
    f=$R/$file
    [ -f "$f" ] || die "$file missing from the snapshot"
    echo "$sum  $f" | sha256sum -c --quiet - >&2 || die "$file does not match the lock"
    verify_pkg_sig "$keyring" "$f.sig" "$f" >/dev/null ||
        die "$file: no good signature by the ALARM build key $ALARM_PACKAGER_FPR"
    echo "$f"
}

# --- The set, unpacked whole ------------------------------------------------------
# The set as it was when the snapshot was taken (its copy of packages.tsv).
pkgs=$(awk -F'\t' '$1 == "initramfs" { print $2 }' "$S/packages.tsv")
for p in $pkgs ${EXTRA_PACKAGES:-}; do
    f=$(fetch "$p")
    # glibc's programs (ldconfig, iconv, memusagestat, ...) are Debian's
    # libc-bin, not libc6: leave them out, as the Debian source does.
    skip=.none
    [ "$p" = glibc ] && skip=usr/bin
    bsdtar -xpf "$f" -C "$stage" --exclude "$skip" --exclude 'usr/lib/getconf' --exclude .PKGINFO --exclude .BUILDINFO \
        --exclude .MTREE --exclude .INSTALL --exclude 'usr/include' \
        --exclude 'usr/share/i18n' --exclude 'usr/share/locale' --exclude 'usr/lib/gconv' \
        --exclude 'usr/share/man' --exclude 'usr/share/info' --exclude 'usr/share/doc' \
        --exclude 'usr/lib/*.a' --exclude 'usr/lib/*.o' --exclude 'usr/lib/pkgconfig'
    echo "unpacked $p $(awk -F'\t' -v n="$p" '$1 == n { print $2 }' "$T/lock")"
done
# libdrm also ships test programs for other GPUs; keep the generic KMS tools.
rm -f "$stage"/usr/bin/amdgpu_* "$stage"/usr/bin/etnaviv_* \
    "$stage"/usr/bin/exynos_* "$stage"/usr/bin/tegra-*

# --- Shared libraries from outside the set ------------------------------------------
# needed FILE...: the sonames FILE needs.
needed() {
    for f in "$@"; do
        readelf -d "$f" 2>/dev/null | sed -n 's/.*Shared library: \[\(.*\)\]/\1/p'
    done | sort -u
}
: >"$T/taken"
round=0
while :; do
    round=$((round + 1))
    [ "$round" -le 20 ] || die "shared-library closure does not settle"
    # Every ELF file in bin and lib (the set's own and what we added).
    elves=$(find "$stage/usr/bin" "$stage/usr/lib" -maxdepth 1 -type f 2>/dev/null)
    # shellcheck disable=SC2086 # paths without spaces, from our own tree
    missing=$(needed $elves | while read -r so; do
        [ -e "$stage/usr/lib/$so" ] || echo "$so"
    done)
    [ -n "$missing" ] || break
    for so in $missing; do
        p=$(awk -F'\t' -v s="$so" '$1 == s { print $2; exit }' "$T/sonames")
        [ -n "$p" ] || die "no locked package provides $so"
        f=$(fetch "$p")
        # The soname is usually a link to the versioned file: take both.
        bsdtar -xpf "$f" -C "$stage" "usr/lib/$so"
        if [ -L "$stage/usr/lib/$so" ]; then
            t=$(readlink "$stage/usr/lib/$so")
            case $t in
            /*) die "$so in $p links to an absolute path ($t)" ;;
            esac
            bsdtar -xpf "$f" -C "$stage" "usr/lib/$t"
        fi
        echo "$p $so" >>"$T/taken"
        echo "library $so from $p"
    done
done
echo "ALARM initramfs packages: $(echo "$pkgs ${EXTRA_PACKAGES:-}" | wc -w) whole, $(wc -l <"$T/taken") libraries from $(cut -d' ' -f1 "$T/taken" | sort -u | wc -l) more"
