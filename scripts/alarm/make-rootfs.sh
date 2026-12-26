#!/bin/sh
# SPDX-License-Identifier: MPL-2.0
# Build the SpheniscaOS aarch64 root filesystem from a locked ALARM snapshot
# (snapshot.sh), never from a live mirror.
#
#   make-rootfs.sh [ID]         build from snapshot ID (default: the newest)
#   make-rootfs.sh --clean ID   remove the unpacked tree of a build
#
# Environment:
#   ROOTFS_SETS           extra sets from packages.tsv to install (e.g. "later");
#                         the "image" set is always installed
#   ROOTFS_REPO_PUB       public key the snapshot must be signed by
#                         (default: the development key in $ALARM_WORK/keys)
#   ROOTFS_PASSWORD_HASH  crypt(3) hash for the user's password (e.g. from
#                         `openssl passwd -6`); without it the password is
#                         locked and only greetd's autologin gets in
#
# Output in $ALARM_WORK/rootfs/ID/: root/ (the tree; its files belong to
# your subordinate ids, so remove it with --clean), sphenisca-rootfs-ID.tar.zst
# (numeric owners, xattrs), manifest.tsv, build-report.md and rootfs.log.
#
# x86 cannot run the packages' aarch64 install scriptlets and hooks without
# qemu-user binfmt. Without it (the default, and the case on main-rig and
# valkyrie as of 2026-12-05) the build installs with --noscriptlet, masks the
# hooks, redoes host-side what is architecture-independent, and leaves the
# rest to systemd's first-boot updates and sphenisca-firstboot.service.
# build-report.md lists every skipped scriptlet and hook and how it is
# covered. See docs/alarm-base.md.
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
# shellcheck source-path=SCRIPTDIR source=lib.sh
. "$HERE/lib.sh"

# toolroot_run as root of the user namespace, for files we cannot touch as
# ourselves (subordinate owners).
as_nsroot() {
    PATH=$PATH:/usr/sbin:/sbin unshare --map-auto --map-root-user "$@"
}

if [ "${1:-}" = --clean ]; then
    id=${2:?usage: make-rootfs.sh --clean ID}
    d=$ALARM_WORK/rootfs/$id
    [ -d "$d/root" ] || die "no tree at $d/root"
    as_nsroot rm -rf "$d/root"
    echo "removed $d/root"
    exit 0
fi

if [ "${1:-}" != --inner ]; then
    if [ $# -ge 1 ]; then
        id=$1
    else
        id=$(latest_snapshot)
        [ -n "$id" ] || die "no complete snapshot in $ALARM_WORK; run snapshot.sh"
    fi
    case $id in *[!A-Za-z0-9._-]* | '') die "bad snapshot id '$id'" ;; esac
    [ -f "$ALARM_WORK/$id/DONE" ] || die "snapshot $ALARM_WORK/$id is not complete"
    pub=${ROOTFS_REPO_PUB:-$DEVKEY_PUB}
    [ -f "$pub" ] || die "no repo public key at $pub (ROOTFS_REPO_PUB)"
    need unshare
    toolroot_ensure
    out=$ALARM_WORK/rootfs/$id
    mkdir -p "$out"
    [ ! -d "$out/root" ] || as_nsroot rm -rf "$out/root"
    rm -f "$out"/*.tar.zst "$out/manifest.tsv" "$out/build-report.md"
    cp "$pub" "$out/repo.pub.gpg"
    # Inputs the namespace's clean environment does not carry.
    printf '%s\n' "${ROOTFS_SETS:-}" >"$out/.sets"
    (umask 077 && printf '%s\n' "${ROOTFS_PASSWORD_HASH:-}" >"$out/.pwhash")
    log=$out/rootfs.log
    echo "rootfs from snapshot $id into $out (log: $log)"
    src=$(cd "$HERE/../.." && pwd)
    {
        toolroot_run "$src" sh /xxos/scripts/alarm/make-rootfs.sh --inner "$id"
        echo $? >"$log.rc"
    } 2>&1 | tee "$log"
    rm -f "$out/.pwhash" "$out/.sets"
    rc=$(cat "$log.rc" 2>/dev/null || echo 1)
    rm -f "$log.rc"
    [ "$rc" = 0 ] || die "rootfs build failed (status $rc); see $log"
    exit 0
fi

# --- Inside the tool root --------------------------------------------------------
id=$2
S=$IN_WORK/$id
R=$S/repo/$ALARM_ARCH
O=$IN_WORK/rootfs/$id
ROOT=$O/root
T=/tmp/rootfs.$id
REPORT=$O/build-report.md
rm -rf "$T"
mkdir -p "$T/gnupg" "$T/hooks" "$ROOT/var/lib/pacman"
chmod 700 "$T/gnupg"
sets="image $(cat "$O/.sets")"
pwhash=$(cat "$O/.pwhash")
rm -f "$O/.pwhash"
now() { date -u +%Y-%m-%dT%H:%M:%SZ; }
echo "started $(now), sets: $sets"

# --- 1. The snapshot is ours and intact --------------------------------------------
LOCK=$S/$REPO_NAME.lock
gpgv --keyring "$O/repo.pub.gpg" "$LOCK.sig" "$LOCK" 2>/dev/null ||
    die "$LOCK: no good signature by the repo key"
for db in "$R/$REPO_NAME.db.tar.zst" "$R/$REPO_NAME.files.tar.zst"; do
    gpgv --keyring "$O/repo.pub.gpg" "$db.sig" "$db" 2>/dev/null || die "$db: bad signature"
done
grep -v '^#' "$LOCK" | awk -F'\t' '{ print $5 "  " $4 }' >"$T/lock.sums"
(cd "$R" && sha256sum -c --quiet "$T/lock.sums") || die "packages differ from the lock"
echo "snapshot $id: lock and databases signed by the repo key, $(wc -l <"$T/lock.sums") packages match the lock"

# --- 2. pacman: our file:// repo only, packages checked again ---------------------
# The ALARM build key signs the packages, the repo key the database; both are
# trusted only in this throwaway keyring. (pubring.gpg: where pacman looks.)
: >"$T/gnupg/pubring.gpg"
gpg --homedir "$T/gnupg" --batch --quiet --import "$S/keyring/archlinuxarm.kbx.gpg" "$O/repo.pub.gpg" 2>/dev/null
repofpr=$(gpg --homedir "$T/gnupg" --batch --with-colons --show-keys "$O/repo.pub.gpg" 2>/dev/null |
    awk -F: '$1 == "fpr" { print $10; exit }')
printf '%s:6:\n%s:6:\n' "$ALARM_PACKAGER_FPR" "$repofpr" |
    gpg --homedir "$T/gnupg" --batch --quiet --import-ownertrust 2>/dev/null
gpg --homedir "$T/gnupg" --batch --quiet --check-trustdb 2>/dev/null || true

# pacman with --root reads hooks from this (x86) system and from the tree it
# installs, and would run them chrooted into the aarch64 tree, where they
# cannot execute: mask every one by name (a /dev/null link in HookDir wins).
{
    for h in /usr/share/libalpm/hooks/*.hook /etc/pacman.d/hooks/*.hook; do
        [ -e "$h" ] && echo "${h##*/}"
    done
    bsdtar -xOf "$R/$REPO_NAME.files.tar.zst" | sed -n 's|^usr/share/libalpm/hooks/\([^/]*\.hook\)$|\1|p'
} | sort -u | while read -r h; do
    ln -sf /dev/null "$T/hooks/$h"
done
echo "masked $(find "$T/hooks" -name '*.hook' | wc -l) pacman hooks (x86 tool root and image)"
cat >"$T/pacman.conf" <<EOF
[options]
Architecture = $ALARM_ARCH
HookDir = $T/hooks/
SigLevel = Required DatabaseRequired
LocalFileSigLevel = Required
DisableSandbox
[$REPO_NAME]
Server = file://$R
EOF
pm() {
    pacman --config "$T/pacman.conf" --root "$ROOT" --dbpath "$ROOT/var/lib/pacman" \
        --cachedir "$R" --gpgdir "$T/gnupg" --logfile "$T/pacman.log" "$@"
}
pkgs=$(awk -F'\t' -v sets=" $sets " '!/^#/ && NF >= 2 && index(sets, " " $1 " ") { print $2 }' \
    "$S/packages.tsv" | sort -u)
echo "installing $(echo "$pkgs" | wc -l) requested packages, no scriptlets, no network"
# In a network namespace with no route out: nothing can come from a live mirror.
# shellcheck disable=SC2086 # a word list
unshare --net pacman --config "$T/pacman.conf" --root "$ROOT" --dbpath "$ROOT/var/lib/pacman" \
    --cachedir "$R" --gpgdir "$T/gnupg" --logfile "$T/pacman.log" \
    --noconfirm --noprogressbar --noscriptlet -Sy $pkgs
grep "\\[ALPM\\] running '.*\\.hook'" "$T/pacman.log" &&
    die "pacman ran hooks; the mask in $T/hooks is incomplete"

# Every installed package is the locked version.
pm -Q >"$T/installed"
awk -F'\t' '!/^#/ { print $1 " " $2 }' "$LOCK" | sort >"$T/locked"
sort "$T/installed" >"$T/installed.sorted"
n_inst=$(wc -l <"$T/installed")
extra=$(comm -23 "$T/installed.sorted" "$T/locked" | tr '\n' ' ')
[ -z "$extra" ] || die "installed but not in the lock: $extra"
echo "installed $n_inst packages, every one at its locked version"

# --- 3. Host-side equivalents of the skipped work ------------------------------------
# What the image's hooks and scriptlets do that does not depend on the CPU:
# the x86 tools of the tool root write the same files. The rest waits for
# the first boot (section 4). pacman also tried to run the image's ldconfig
# ("Exec format error" above); ldconfig.service runs it at first boot.
echo "host-side: sysusers, schemas, hwdb, catalog, CA trust, fontconfig links"
systemd-sysusers --root="$ROOT" || die "systemd-sysusers"
grep -qx /usr/bin/systemd-home-fallback-shell "$ROOT/etc/shells" ||
    echo /usr/bin/systemd-home-fallback-shell >>"$ROOT/etc/shells"
glib-compile-schemas "$ROOT/usr/share/glib-2.0/schemas" || die "glib-compile-schemas"
systemd-hwdb --root="$ROOT" --usr update || die "systemd-hwdb"
journalctl --root="$ROOT" --update-catalog || die "journalctl --update-catalog"
# update-ca-trust is a script around p11-kit's trust: run it with the image's
# trust sources and outputs mounted over ours. Its /etc/ssl/certs links are
# relative, so they hold in the image.
unshare --mount --propagation unchanged sh -c '
    r=$1
    for d in /usr/share/ca-certificates/trust-source /etc/ca-certificates/trust-source \
        /etc/ca-certificates/extracted /etc/ssl/certs; do
        mkdir -p "$r$d"
        mount --bind "$r$d" "$d"
    done
    exec update-ca-trust' sh "$ROOT" || die "update-ca-trust"
[ -s "$ROOT/etc/ca-certificates/extracted/tls-ca-bundle.pem" ] || die "no CA bundle in the image"
echo "CA bundle: $(grep -c 'BEGIN CERTIFICATE' "$ROOT/etc/ca-certificates/extracted/tls-ca-bundle.pem") certificates"
# fontconfig's 40-fontconfig-config: link each default conf into conf.d.
for f in "$ROOT"/usr/share/fontconfig/conf.default/*; do
    [ -e "$f" ] || continue
    l=$ROOT/etc/fonts/conf.d/${f##*/}
    [ -e "$l" ] || [ -L "$l" ] || ln -s "/usr/share/fontconfig/conf.default/${f##*/}" "$l"
done

# --- 4. SpheniscaOS configuration (as the Debian plan: docs/pixel-9-bringup.md) ------
echo "configuration: host, user, session, services"
echo sphenisca >"$ROOT/etc/hostname"
echo LANG=C.UTF-8 >"$ROOT/etc/locale.conf"
ln -sf ../usr/share/zoneinfo/UTC "$ROOT/etc/localtime"

# The user: uid 1000, the groups XX-WM and the hardware need.
useradd --prefix "$ROOT" -m -u 1000 -U -G wheel,video,input,audio -s /bin/bash \
    -c "SpheniscaOS user" user
if [ -n "$pwhash" ]; then
    usermod --prefix "$ROOT" -p "$pwhash" user
    pwstate="set from ROOTFS_PASSWORD_HASH"
else
    usermod --prefix "$ROOT" -L user
    pwstate="locked (no ROOTFS_PASSWORD_HASH)"
fi
install -d -m 750 "$ROOT/etc/sudoers.d"
printf '%%wheel ALL=(ALL:ALL) ALL\n' >"$ROOT/etc/sudoers.d/10-sphenisca-wheel"
chmod 440 "$ROOT/etc/sudoers.d/10-sphenisca-wheel"

# The XX-WM river session, as xx-wm/wm/river/install-session.sh installs it.
# Not switched to the Hyprland session yet, on purpose: that waits for the
# first boot of the Hyprland session on the device (docs/alarm-base.md 2.1.1).
sess=/xxos/xx-wm/wm/river/session
install -Dm755 "$sess/xx-wm-river-session" "$ROOT/usr/local/libexec/xx-wm-river-session"
install -Dm755 "$sess/xx-wm-river-init" "$ROOT/usr/local/libexec/xx-wm-river-init"
sed 's|^Exec=.*|Exec=/usr/local/libexec/xx-wm-river-session|' "$sess/xx-wm-river.desktop" |
    install -Dm644 /dev/stdin "$ROOT/usr/share/wayland-sessions/xx-wm-river.desktop"

# greetd: straight into the session at boot; agreety after logout.
cat >"$ROOT/etc/greetd/config.toml" <<'EOF'
# SpheniscaOS: XX-WM (river) for the phone's user at boot.
[terminal]
vt = 1

[initial_session]
command = "/usr/local/libexec/xx-wm-river-session"
user = "user"

[default_session]
command = "agreety --cmd /usr/local/libexec/xx-wm-river-session"
user = "greeter"
EOF

# First boot: the caches only aarch64 binaries can build.
install -Dm755 /dev/stdin "$ROOT/usr/local/libexec/sphenisca-firstboot" <<'EOF'
#!/bin/sh
# SPDX-License-Identifier: MPL-2.0
# SpheniscaOS first boot: what the image build (x86, no scriptlets) could not
# do. Each step is what a pacman hook or scriptlet does on a native install.
run() { "$@" || echo "sphenisca-firstboot: failed: $*" >&2; }
run ldconfig
run gdk-pixbuf-query-loaders --update-cache
run gio-querymodules /usr/lib/gio/modules
for d in /usr/lib/gtk-4.0/4.0.0/*/; do
    [ -d "$d" ] && run gio-querymodules "$d"
done
command -v gtk-query-immodules-3.0 >/dev/null && run gtk-query-immodules-3.0 --update-cache
run fc-cache -rs
# gstreamer's scriptlet: PTP clock helper capabilities.
[ -x /usr/lib/gstreamer-1.0/gst-ptp-helper ] &&
    run setcap cap_net_bind_service,cap_net_admin+ep /usr/lib/gstreamer-1.0/gst-ptp-helper
run update-mime-database /usr/share/mime
for d in /usr/share/icons/*/; do
    [ -f "$d/index.theme" ] && run gtk-update-icon-cache -q -t -f "$d"
done
run update-desktop-database -q /usr/share/applications
command -v dconf >/dev/null && run dconf update
# pacman's own keyring, for updates from our repository.
run pacman-key --init
run pacman-key --populate
mkdir -p /var/lib/sphenisca
date -u +%Y-%m-%dT%H:%M:%SZ >/var/lib/sphenisca/firstboot.done
EOF
cat >"$ROOT/etc/systemd/system/sphenisca-firstboot.service" <<'EOF'
[Unit]
Description=SpheniscaOS first boot: caches the image build could not make
ConditionPathExists=!/var/lib/sphenisca/firstboot.done
After=ldconfig.service systemd-update-done.service
Before=greetd.service systemd-user-sessions.service

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/local/libexec/sphenisca-firstboot
TimeoutSec=infinity

[Install]
WantedBy=multi-user.target
EOF

# Sleep: s2idle only, C2 off across it, Wi-Fi unloaded for it when it is a
# module (docs/pixel-9-bringup.md 3.9; test-sleep-hooks.sh).
install -Dm644 /xxos/scripts/alarm/sleep/10-sphenisca-sleep.conf \
    "$ROOT/etc/systemd/sleep.conf.d/10-sphenisca.conf"
install -Dm644 /xxos/scripts/alarm/sleep/10-sphenisca-reboot-watchdog.conf \
    "$ROOT/etc/systemd/system.conf.d/10-sphenisca-reboot-watchdog.conf"
install -Dm755 /xxos/scripts/alarm/sleep/sphenisca-cpuidle \
    "$ROOT/usr/lib/systemd/system-sleep/sphenisca-cpuidle"
install -Dm755 /xxos/scripts/alarm/sleep/sphenisca-wifi \
    "$ROOT/usr/lib/systemd/system-sleep/sphenisca-wifi"

# Services, as presets: the build applies them, and systemd's first boot (no
# machine-id) would apply the same, not 90-systemd.preset. Arch itself
# applies no presets; the units its scriptlets enable are listed here.
install -Dm644 /dev/stdin "$ROOT/etc/systemd/system-preset/10-sphenisca.preset" <<'EOF'
# SpheniscaOS service policy. Read before 90-systemd.preset; first match wins.
enable greetd.service
enable NetworkManager.service
enable bluetooth.service
enable systemd-timesyncd.service
enable sphenisca-firstboot.service
# What systemd's own scriptlet enables on Arch. greetd conflicts with
# getty@tty1, so tty1 goes to greetd; getty@ stays for the other VTs.
enable getty@.service
enable remote-fs.target
enable systemd-userdbd.socket
# Everything else off: networkd and resolved (NetworkManager owns the
# network), sshd (the owner decides, docs/alarm-base.md), homed and the rest.
disable *
EOF
install -Dm644 /dev/stdin "$ROOT/etc/systemd/user-preset/10-sphenisca.preset" <<'EOF'
# SpheniscaOS user units: what the pipewire, pipewire-pulse, wireplumber and
# p11-kit scriptlets enable globally on Arch.
enable pipewire.socket
enable pipewire-pulse.socket
enable wireplumber.service
enable p11-kit-server.socket
disable *
EOF
systemctl --root="$ROOT" preset-all
systemctl --root="$ROOT" --global preset-all
systemctl --root="$ROOT" set-default graphical.target

# pacman on the phone: our signed repository only, never a live mirror.
cat >"$ROOT/etc/pacman.conf" <<EOF
# SpheniscaOS: packages come from our signed snapshot repository only.
[options]
HoldPkg = pacman glibc
Architecture = $ALARM_ARCH
CheckSpace
SigLevel = Required DatabaseRequired
LocalFileSigLevel = Optional
# os-release is SpheniscaOS's, not the filesystem package's (which owns
# usr/lib/os-release). Both lines are needed: an upgrade first deletes the
# old package's files except NoUpgrade ones, then extracts the new ones
# except NoExtract ones (pacman lib/libalpm/remove.c, add.c).
NoUpgrade = usr/lib/os-release etc/os-release
NoExtract = usr/lib/os-release etc/os-release

# Placeholder: set where the owner hosts the repository, and add the repo
# key to pacman's keyring (pacman-key --add, --lsign-key).
[$REPO_NAME]
Server = https://repo.sphenisca.invalid/alarm/\$arch
EOF
install -Dm644 "$O/repo.pub.gpg" "$ROOT/usr/share/sphenisca/keys/$REPO_NAME-repo.pub.gpg"

# os-release: SpheniscaOS over the filesystem package's "Arch Linux ARM".
# pacman.conf above keeps upgrades off it; the hook restores it from the
# unowned copy in /usr/share/sphenisca if pacman.conf ever loses those lines.
# /etc/os-release is the relative link os-release(5) asks for (systemd's
# tmpfiles.d/etc.conf would make the same one at boot).
osr=/xxos/scripts/alarm/os-release
install -Dm644 "$osr" "$ROOT/usr/lib/os-release"
install -Dm644 "$osr" "$ROOT/usr/share/sphenisca/os-release"
ln -sfn ../usr/lib/os-release "$ROOT/etc/os-release"
install -Dm644 /xxos/scripts/alarm/90-sphenisca-os-release.hook \
    "$ROOT/etc/pacman.d/hooks/90-sphenisca-os-release.hook"
# Warns in pacman's output when pacman.conf has lost the two lines above.
install -Dm644 /xxos/scripts/alarm/10-sphenisca-pacman-conf.hook \
    "$ROOT/etc/pacman.d/hooks/10-sphenisca-pacman-conf.hook"
grep -qx 'ID=sphenisca' "$ROOT/etc/os-release" || die "the image's os-release is not SpheniscaOS"
grep -qx 'NoExtract = usr/lib/os-release etc/os-release' "$ROOT/etc/pacman.conf" ||
    die "the image's pacman.conf does not keep os-release"

# The logo os-release names (LOGO=sphenisca-logo), in hicolor. No package
# owns these paths (none of the snapshot's packages lists them); they move
# into our own package with os-release (docs/alarm-base.md 4.1.1). The
# hicolor icon cache is made at first boot by sphenisca-firstboot, as for
# every other icon of the image; later, gtk-update-icon-cache's own hook
# rebuilds it whenever a package touches the hicolor directory.
logo=/xxos/branding/sphenisca-logo/hicolor
for n in 16 24 32 48 64 128 256 512; do
    [ -s "$logo/${n}x$n/apps/sphenisca-logo.png" ] || die "no ${n}x$n sphenisca-logo icon in $logo"
    install -Dm644 "$logo/${n}x$n/apps/sphenisca-logo.png" \
        "$ROOT/usr/share/icons/hicolor/${n}x$n/apps/sphenisca-logo.png"
done

# A new machine id at first boot; /etc/.updated and /var/.updated absent, so
# systemd's ConditionNeedsUpdate units (ldconfig, hwdb, catalog) run then too.
rm -f "$ROOT/etc/machine-id" "$ROOT/etc/.updated" "$ROOT/var/.updated"
rm -rf "$ROOT/var/cache/pacman/pkg/"* "$ROOT/var/log/pacman.log"

# --- 5. Report: what a native (or qemu) install would also have done ---------------
mkdir -p "$ROOT/usr/share/sphenisca"
cat >"$ROOT/usr/share/sphenisca/image-info" <<EOF
SNAPSHOT=$id
LOCK_SHA256=$(sha256sum "$LOCK" | cut -d' ' -f1)
BUILT=$(now)
EOF
pm -Q | awk '{ print $1 "\t" $2 }' >"$O/manifest.tsv"
{
    echo "# Rootfs build report: snapshot $id"
    echo
    echo "Built $(now) by make-rootfs.sh in the tool root (x86_64, no qemu)."
    echo "Sets: $sets. Packages: $n_inst, each the locked version (lock sha256"
    echo "$(sha256sum "$LOCK" | cut -d' ' -f1)). Password: $pwstate."
    echo
    echo "## Scriptlets skipped (--noscriptlet)"
    echo
    echo "| package | functions | done instead |"
    echo "|---|---|---|"
    for f in "$ROOT"/var/lib/pacman/local/*/install; do
        [ -f "$f" ] || continue
        p=$(sed -n '/^%NAME%$/{n;p;q}' "${f%/install}/desc")
        fns=$(sed -n 's/^\(post_install\|pre_install\)[[:space:]]*().*/\1/p' "$f" | tr '\n' ' ')
        [ -n "$fns" ] || continue
        case $p in
            systemd) how="build: sysusers, /etc/shells, the units it enables (preset); first boot: machine-id" ;;
            pipewire | pipewire-pulse | wireplumber | p11-kit) how="build: its global user unit (user preset)" ;;
            fontconfig) how="build: conf.d links; first boot: fc-cache -rs" ;;
            dconf) how="first boot: dconf update" ;;
            gstreamer) how="first boot: setcap on gst-ptp-helper" ;;
            archlinux-keyring | archlinuxarm-keyring) how="first boot: pacman-key --init, --populate" ;;
            *) how="NOT COVERED" ;;
        esac
        echo "| $p | $fns| $how |"
    done
    echo
    echo "## Hooks of the image (/usr/share/libalpm/hooks)"
    echo
    echo "| hook | runs | done instead |"
    echo "|---|---|---|"
    for h in "$ROOT"/usr/share/libalpm/hooks/*.hook; do
        [ -f "$h" ] || continue
        b=${h##*/}
        ex=$(sed -n 's/^Exec *= *//p' "$h" | head -n 1)
        case $b in
            *systemd-sysusers*) how="build: systemd-sysusers --root" ;;
            *systemd-hwdb*) how="build: systemd-hwdb --root --usr update" ;;
            *systemd-catalog*) how="build: journalctl --root --update-catalog" ;;
            *systemd-tmpfiles*) how="first boot: systemd-tmpfiles-setup.service" ;;
            *systemd-update*) how="first boot: /etc/.updated absent" ;;
            *systemd-daemon-reload* | *systemd-enqueue-marked* | *systemd-udev-reload* | *systemd-sysctl* | \
                *systemd-binfmt* | *systemd-modules-load* | *openssh-*sshd* | dbus-reload.hook)
                how="nothing to do: no running system" ;;
            *-remove-*) how="nothing to do: runs on package removal" ;;
            60-depmod.hook) how="no kernel modules in this image: depmod -b when they go in" ;;
            *glib-compile-schemas*) how="build: glib-compile-schemas" ;;
            *update-ca-trust*) how="build: update-ca-trust" ;;
            40-fontconfig-config.hook) how="build: conf.d links" ;;
            *querymodules* | *gdk-pixbuf* | *immodules* | fontconfig.hook | *icon-cache* | *mime-database* | \
                *desktop-database* | *dconf*)
                how="first boot: sphenisca-firstboot" ;;
            *) how="NOT COVERED" ;;
        esac
        echo "| $b | \`$ex\` | $how |"
    done
} >"$REPORT"
! grep -q 'NOT COVERED' "$REPORT" || echo "note: hooks not covered: $(grep 'NOT COVERED' "$REPORT" | cut -d'|' -f2 | tr -d ' ' | tr '\n' ' ')"

# --- 6. Tarball ----------------------------------------------------------------------
tarball=$O/sphenisca-rootfs-$id.tar.zst
echo "packing $tarball"
bsdtar --numeric-owner --xattrs --acls -cf - -C "$ROOT" . | zstd -q -T0 -10 -o "$tarball"
(cd "$O" && sha256sum "${tarball##*/}" >"${tarball##*/}.sha256")
du_root=$(du -sm "$ROOT" | cut -f1)
du_tar=$(du -sm "$tarball" | cut -f1)
{
    echo
    echo "## Output"
    echo
    echo "Tree $du_root MiB, tarball $du_tar MiB: $(cat "$tarball.sha256")"
} >>"$REPORT"
rm -rf "$T"
echo "done $(now): $tarball ($du_tar MiB; tree $du_root MiB), report $REPORT"
