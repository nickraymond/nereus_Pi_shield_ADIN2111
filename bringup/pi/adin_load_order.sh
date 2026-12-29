#!/bin/bash
# Load the ADIN1100 PHY driver before the adin1110 MAC driver. Without this the kernel binds "Generic PHY" to both ports
# at boot (seen on board 0037, 2026-12-29); stage 1 rebinds the chip and hides it, so it checks the state it finds first.
# Called by setup_host.sh and build_adin_modules.sh; takes effect at the next boot.
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "run with sudo"; exit 1; }
modinfo adin1100 >/dev/null 2>&1 || { echo "adin1100 module missing: run build_adin_modules.sh first"; exit 1; }
echo "== load order: adin1100 before adin1110"
echo "softdep adin1110 pre: adin1100" > /etc/modprobe.d/nereus-adin.conf
# The initramfs can load adin1110 before the root file system is there, so it needs adin1100 as well
if [ -f /etc/initramfs-tools/modules ] && command -v update-initramfs >/dev/null; then
    grep -qx adin1100 /etc/initramfs-tools/modules || echo adin1100 >> /etc/initramfs-tools/modules
    update-initramfs -u -k "$(uname -r)"
fi
