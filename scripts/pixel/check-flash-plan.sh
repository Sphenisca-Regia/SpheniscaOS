#!/bin/sh
# SPDX-License-Identifier: MPL-2.0
# Check a FLASH-PLAN.txt against the plan's own rules (docs/pixel-9-bringup.md
# section 3.7; docs/verified-boot-plan.md section 8 for the signed kind).
# make-boot-images.sh runs it on every plan it writes; avb/test-avb.sh feeds
# it plans that must fail. It only reads the file.
#
#   check-flash-plan.sh PLAN unsigned|signed
#
# Both kinds: no wiping, nothing on slot a, no slot switch spelled out, no
# oem commands, never disabled verification, and every fastboot line tagged
# with its risk id and "owner OK at the time".
# unsigned: no verification metadata and no `flashing` at all; only the
#   five slot-b boot partitions are written.
# signed: vbmeta_b and avb_custom_key may be written too; the one
#   `flashing` line allowed is the read-only get_unlock_ability query; a
#   lock or unlock never appears, not even in a comment (the lock is a
#   described step of the plan document, never a line of this file).
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
# shellcheck source-path=SCRIPTDIR source=config.sh
. "$HERE/config.sh"

plan=${1:?usage: check-flash-plan.sh PLAN unsigned|signed}
kind=${2:?usage: check-flash-plan.sh PLAN unsigned|signed}
[ -f "$plan" ] || die "no $plan"
ok="owner OK at the time"

forbid() {
    for pat in "$@"; do
        ! grep -niE -- "$pat" "$plan" >&2 || die "$plan matches forbidden '$pat'"
    done
}

forbid 'erase' 'format' '_a([^a-z0-9]|$)' 'set.active' 'oem ' 'disable-verif' \
    'lock_critical' '--slot' 'flashing +(lock|unlock)'
case $kind in
unsigned)
    forbid 'vbmeta' 'flashing' 'avb_custom_key'
    targets='(boot|init_boot|vendor_boot|vendor_kernel_boot|dtbo)_b'
    ;;
signed)
    forbid 'vbmeta([^_.]|$)' 'vbmeta_[^b]'
    bad=$(grep -nE 'flashing' "$plan" | grep -vE '^[0-9]+:fastboot flashing get_unlock_ability( |$)' || true)
    [ -z "$bad" ] || die "$plan names 'flashing' outside the read-only query: $bad"
    targets='(boot|init_boot|vendor_boot|vendor_kernel_boot|dtbo)_b|vbmeta_b|avb_custom_key'
    ;;
*) die "plan kind '$kind': unsigned or signed" ;;
esac
bad=$(grep -E '^[[:space:]]*fastboot ' "$plan" | grep -vE "# P[0-9]+, $ok" || true)
[ -z "$bad" ] || die "untagged steps in $plan: $bad"
bad=$(grep -E '^[[:space:]]*fastboot ' "$plan" | grep -vE '^fastboot ' || true)
[ -z "$bad" ] || die "indented fastboot lines in $plan: $bad"
bad=$(grep -E '^fastboot +flash ' "$plan" | awk -v t="^($targets)\$" '$3 !~ t { print $3 }')
[ -z "$bad" ] || die "$plan writes partitions outside the allowed set: $bad"
bad=$(grep -E '^fastboot ' "$plan" | awk '$2 !~ /^(getvar|boot|flash|flashing|reboot)$/ { print $2 }')
[ -z "$bad" ] || die "$plan uses fastboot commands outside the known set: $bad"
