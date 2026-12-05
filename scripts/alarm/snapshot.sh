#!/bin/sh
# SPDX-License-Identifier: MPL-2.0
# Take a pinned, signed snapshot of the Arch Linux ARM packages SpheniscaOS
# needs: every set in packages.tsv and its full aarch64 dependency closure.
#
#   snapshot.sh [ID]          ID defaults to today's UTC date (YYYY-MM-DD)
#
# Steps, all as an ordinary user (pacman runs from the tool root, lib.sh):
#   1. fetch core/extra/alarm databases from one pinned mirror (ALARM does not
#      sign them) and record their hashes;
#   2. take archlinuxarm-keyring, check its keys against the pinned
#      fingerprints, and check its own signature;
#   3. resolve the closure with pacman, download each package and its .sig;
#   4. check each package's SHA-256 against the database and its signature
#      against the ALARM keyring (good signature by the packager key, by
#      primary fingerprint);
#   5. write the lock (name, version, repo, file, SHA-256, size, signer);
#   6. build our repository with repo-add and sign the database and the lock
#      with the SpheniscaOS repo key (a development key for now, generated on
#      first use under $ALARM_WORK/keys, never in git).
#
# Output: $ALARM_WORK/ID/ with repo/aarch64/ (packages, sphenisca-alarm.db,
# signatures), sphenisca-alarm.lock(.sig), keyring/, upstream-db/ and
# snapshot.log. An existing complete snapshot is never overwritten.
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
# shellcheck source-path=SCRIPTDIR source=lib.sh
. "$HERE/lib.sh"

if [ "${1:-}" != --inner ]; then
    id=${1:-$(date -u +%Y-%m-%d)}
    case $id in *[!A-Za-z0-9._-]* | '') die "bad snapshot id '$id'" ;; esac
    [ ! -e "$ALARM_WORK/$id/DONE" ] || die "snapshot $ALARM_WORK/$id is complete; pick another id"
    need unshare
    toolroot_ensure
    mkdir -p "$ALARM_WORK/$id"
    log=$ALARM_WORK/$id/snapshot.log
    echo "snapshot $id into $ALARM_WORK/$id (log: $log)"
    rm -f "$log.rc"
    {
        toolroot_run "$HERE" sh /xxos/snapshot.sh --inner "$id"
        echo $? >"$log.rc"
    } 2>&1 | tee "$log"
    rc=$(cat "$log.rc" 2>/dev/null || echo 1)
    rm -f "$log.rc"
    [ "$rc" = 0 ] || die "snapshot failed (status $rc); see $log"
    exit 0
fi

# --- Inside the tool root ------------------------------------------------------
id=$2
S=$IN_WORK/$id
R=$S/repo/$ALARM_ARCH
T=/tmp/snapshot.$id
rm -rf "$T"
mkdir -p "$S/upstream-db" "$S/keyring" "$R" "$T/db/sync" "$T/root" "$T/gnupg" "$T/cache"
chmod 700 "$T/gnupg"
echo "started $(date -u +%Y-%m-%dT%H:%M:%SZ), mirror $ALARM_MIRROR"

# --- 1. Upstream databases ------------------------------------------------------
cat >"$S/upstream.conf" <<EOF
# Resolution only: packages are downloaded and checked by snapshot.sh.
[options]
Architecture = $ALARM_ARCH
SigLevel = Never
EOF
: >"$S/upstream-db/SHA256SUMS"
for repo in $ALARM_REPOS; do
    url=$ALARM_MIRROR/$ALARM_ARCH/$repo/$repo.db
    curl -fsS --proto '=https' --retry 3 -R -D "$S/upstream-db/$repo.headers" \
        -o "$S/upstream-db/$repo.db" "$url"
    cp "$S/upstream-db/$repo.db" "$T/db/sync/$repo.db"
    (cd "$S/upstream-db" && sha256sum "$repo.db" >>SHA256SUMS)
    printf '[%s]\nServer = %s/%s/%s\n' "$repo" "$ALARM_MIRROR" "$ALARM_ARCH" "$repo" >>"$S/upstream.conf"
    lm=$(sed -n 's/^[Ll]ast-[Mm]odified: *//p' "$S/upstream-db/$repo.headers" | tr -d '\r')
    echo "db $repo: $(cut -c1-16 <"$S/upstream-db/SHA256SUMS" | tail -n 1)..., last modified $lm"
done

pm() {
    pacman --config "$S/upstream.conf" --root "$T/root" --dbpath "$T/db" \
        --cachedir "$T/cache" --logfile "$T/pacman.log" --gpgdir "$T/gnupg" "$@"
}

# --- 2. The ALARM keyring --------------------------------------------------------
# shellcheck disable=SC2046 # four fields
set -- $(pm -Sp --nodeps --nodeps --noconfirm --print-format '%r %f %h %v' archlinuxarm-keyring)
[ $# -eq 4 ] || die "archlinuxarm-keyring not found"
krepo=$1 kfile=$2 ksum=$3 kver=$4
for f in "$kfile" "$kfile.sig"; do
    curl -fsS --proto '=https' --retry 3 -o "$R/$f" "$ALARM_MIRROR/$ALARM_ARCH/$krepo/$f"
done
echo "$ksum  $R/$kfile" | sha256sum -c --quiet - || die "$kfile does not match core.db"
mkdir -p "$T/keyring"
bsdtar -xf "$R/$kfile" -C "$T/keyring" usr/share/pacman/keyrings
kdir=$T/keyring/usr/share/pacman/keyrings
for f in archlinuxarm.gpg archlinuxarm-trusted archlinuxarm-revoked; do
    [ -f "$kdir/$f" ] || die "$kfile lacks $f"
    cp "$kdir/$f" "$S/keyring/$f"
done
# Every primary key in the keyring and every trusted entry must be one of the
# pinned fingerprints, and the packager key must be there. (Package
# 20240419-2 ships the packager key alone, trusted directly, with only
# self-signatures: the master keys play no part in it.)
gpg --homedir "$T/gnupg" --batch --quiet --import "$S/keyring/archlinuxarm.gpg" 2>/dev/null
gpg --homedir "$T/gnupg" --batch --with-colons --fingerprint 2>/dev/null |
    awk -F: '$1 == "pub" { want = 1; next } $1 == "fpr" && want { print $10; want = 0 }' |
    sort >"$T/have.fpr"
sed -n 's/^\([0-9A-F]\{40\}\):[0-9]*:$/\1/p' "$S/keyring/archlinuxarm-trusted" | sort >"$T/trusted.fpr"
pinned=" $ALARM_PACKAGER_FPR $ALARM_MASTER_FPRS "
cat "$T/have.fpr" "$T/trusted.fpr" | while read -r f; do
    case $pinned in *" $f "*) ;; *) die "keyring key $f is not a pinned fingerprint (lib.sh)" ;; esac
done
grep -qx "$ALARM_PACKAGER_FPR" "$T/have.fpr" || die "the keyring lacks the packager key $ALARM_PACKAGER_FPR"
[ -s "$T/trusted.fpr" ] || die "archlinuxarm-trusted lists no key"
if grep -q '[0-9A-F]' "$S/keyring/archlinuxarm-revoked"; then
    grep -q "$ALARM_PACKAGER_FPR" "$S/keyring/archlinuxarm-revoked" && die "the packager key is revoked"
    echo "note: archlinuxarm-revoked lists: $(tr '\n' ' ' <"$S/keyring/archlinuxarm-revoked")"
fi
# A plain keyring for gpgv, holding the pinned keys only.
# shellcheck disable=SC2046 # one fingerprint per line
gpg --homedir "$T/gnupg" --batch --export $(cat "$T/have.fpr") >"$S/keyring/archlinuxarm.kbx.gpg"
KEYRING=$S/keyring/archlinuxarm.kbx.gpg
signer=$(verify_pkg_sig "$KEYRING" "$R/$kfile.sig" "$R/$kfile") ||
    die "$kfile: no good signature by the packager key"
{
    echo "# archlinuxarm-keyring $kver ($kfile, sha256 $ksum), checked $(date -u +%Y-%m-%dT%H:%M:%SZ)"
    echo "# primary keys, each matched against the pins in scripts/alarm/lib.sh:"
    gpg --homedir "$T/gnupg" --batch --with-colons --fingerprint 2>/dev/null |
        awk -F: '$1 == "pub" { want = 1; next } $1 == "fpr" && want { f = $10; want = 0 } $1 == "uid" && f { print f "  " $10; f = "" }'
    echo "# archlinuxarm-trusted: $(tr '\n' ' ' <"$S/keyring/archlinuxarm-trusted")"
    echo "# archlinuxarm-revoked: $(tr '\n' ' ' <"$S/keyring/archlinuxarm-revoked")"
    echo "# keyring package signed by $signer"
} >"$S/keyring/fingerprints.txt"
cat "$S/keyring/fingerprints.txt"

# --- 3. Closure and download ----------------------------------------------------
cp "$HERE/packages.tsv" "$S/packages.tsv"
pkgs=$(awk -F'\t' '!/^#/ && NF >= 2 { print $2 }' "$S/packages.tsv" | sort -u)
# shellcheck disable=SC2086 # a word list
pm -Sp --noconfirm --print-format '%r	%n	%v	%f	%h	%s' $pkgs >"$T/closure.tsv" 2>"$T/closure.err" || {
    cat "$T/closure.err" >&2
    die "dependency resolution failed"
}
grep -v '^warning' "$T/closure.err" >&2 || true
sort -t '	' -k2,2 "$T/closure.tsv" >"$S/closure.tsv"
n=$(wc -l <"$S/closure.tsv")
mb=$(awk -F'\t' '{ s += $6 } END { printf "%.0f", s / 1048576 }' "$S/closure.tsv")
awk -F'\t' '$5 == "" { bad = 1 } END { exit bad }' "$S/closure.tsv" || die "a database entry has no SHA-256"
echo "closure: $n packages, $mb MiB, from $(echo "$pkgs" | wc -l) requested"

# Only what is missing or wrong is fetched, so a failed run can be resumed.
awk -F'\t' '{ print $1, $4, $5 }' "$S/closure.tsv" | while read -r repo file sum; do
    if ! echo "$sum  $R/$file" | sha256sum -c --quiet - >/dev/null 2>&1; then
        echo "$ALARM_MIRROR/$ALARM_ARCH/$repo/$file $R/$file"
    fi
    [ -s "$R/$file.sig" ] || echo "$ALARM_MIRROR/$ALARM_ARCH/$repo/$file.sig $R/$file.sig"
done >"$T/fetch.list"
echo "fetching $(wc -l <"$T/fetch.list") files"
xargs -P 8 -n 2 sh -c 'curl -fsS --proto =https --retry 3 -o "$2.part" "$1" && mv "$2.part" "$2" ||
    { echo "fetch failed: $1" >&2; exit 255; }' sh <"$T/fetch.list"

# --- 4. Check every package, 5. the lock ----------------------------------------
LOCK=$S/$REPO_NAME.lock
fail=0
awk -F'\t' '{ print $1, $2, $3, $4, $5, $6 }' "$S/closure.tsv" >"$T/check.list"
while read -r repo name ver file sum size; do
    if ! echo "$sum  $R/$file" | sha256sum -c --quiet - >/dev/null 2>&1; then
        echo "FAIL sha256 $file" >&2
        fail=$((fail + 1))
        continue
    fi
    if ! who=$(verify_pkg_sig "$KEYRING" "$R/$file.sig" "$R/$file"); then
        echo "FAIL signature $file" >&2
        fail=$((fail + 1))
        continue
    fi
    printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$name" "$ver" "$repo" "$file" "$sum" "$size" "$who"
done <"$T/check.list" >"$T/lock.body"
[ "$fail" = 0 ] || die "$fail packages failed the checks; nothing locked"
[ "$(wc -l <"$T/lock.body")" = "$n" ] || die "lock incomplete"
echo "verified: $n of $n packages, SHA-256 and signature (packager $ALARM_PACKAGER_FPR)"

# --- 6. Repo key, repository, signatures ------------------------------------------
if [ ! -d "$IN_DEVKEY_DIR" ]; then
    mkdir -p "$IN_DEVKEY_DIR"
    chmod 700 "$IN_DEVKEY_DIR"
    gpg --homedir "$IN_DEVKEY_DIR" --batch --passphrase '' \
        --quick-gen-key "$DEVKEY_UID" ed25519 sign never
    echo "generated the DEVELOPMENT repo key in $IN_DEVKEY_DIR"
fi
devfpr=$(gpg --homedir "$IN_DEVKEY_DIR" --batch --with-colons --list-secret-keys 2>/dev/null |
    awk -F: '$1 == "fpr" { print $10; exit }')
[ -n "$devfpr" ] || die "no secret key in $IN_DEVKEY_DIR"
gpg --homedir "$IN_DEVKEY_DIR" --batch --export "$devfpr" >"$IN_DEVKEY_PUB"
echo "$devfpr" >"${IN_DEVKEY_PUB%.pub.gpg}.fpr"

{
    echo "# SpheniscaOS ALARM snapshot $id: the exact package set, locked."
    echo "# created $(date -u +%Y-%m-%dT%H:%M:%SZ) from $ALARM_MIRROR ($ALARM_ARCH, repos: $ALARM_REPOS)"
    awk '{ print "# upstream " $2 " sha256 " $1 }' "$S/upstream-db/SHA256SUMS"
    echo "# keyring archlinuxarm-keyring $kver sha256 $ksum; packager $ALARM_PACKAGER_FPR"
    echo "# masters $ALARM_MASTER_FPRS"
    echo "# every package: SHA-256 equals the upstream database and good signature by the packager key"
    echo "# repo database and this file signed by $devfpr (DEVELOPMENT key, not for release)"
    printf '# name\tversion\trepo\tfile\tsha256\tsize\tsigner\n'
    cat "$T/lock.body"
} >"$LOCK"

# Our database holds only the locked packages, with their signatures.
cut -f4 "$T/lock.body" | sed "s|^|$R/|" >"$T/files.list"
rm -f "$R/$REPO_NAME".db* "$R/$REPO_NAME".files*
# shellcheck disable=SC2046 # one file per line, no spaces in package names
GNUPGHOME=$IN_DEVKEY_DIR repo-add --quiet --sign --key "$devfpr" --include-sigs \
    "$R/$REPO_NAME.db.tar.zst" $(cat "$T/files.list")
for db in "$R/$REPO_NAME.db.tar.zst" "$R/$REPO_NAME.files.tar.zst"; do
    gpgv --keyring "$IN_DEVKEY_PUB" "$db.sig" "$db" 2>/dev/null || die "$db: signature check failed"
done
gpg --homedir "$IN_DEVKEY_DIR" --batch --yes --detach-sign -u "$devfpr" -o "$LOCK.sig" "$LOCK"
gpgv --keyring "$IN_DEVKEY_PUB" "$LOCK.sig" "$LOCK" 2>/dev/null || die "lock signature check failed"
cp "$IN_DEVKEY_PUB" "$S/$REPO_NAME-DEV-ONLY.pub.gpg"

(cd "$S" && sha256sum "$REPO_NAME.lock" "repo/$ALARM_ARCH/$REPO_NAME.db.tar.zst" \
    "repo/$ALARM_ARCH/$REPO_NAME.files.tar.zst" >SHA256SUMS)
rm -rf "$T"
date -u +%Y-%m-%dT%H:%M:%SZ >"$S/DONE"
echo "done: $LOCK ($n packages, $mb MiB), $R/$REPO_NAME.db signed by $devfpr"
