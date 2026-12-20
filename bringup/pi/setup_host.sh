#!/bin/bash
# Prepare a Raspberry Pi Zero 2 W (Raspberry Pi OS) as a shield test host: packages, overlay, config.txt,
# and a check that the ADIN kernel modules exist. Run once per SD card: sudo bringup/pi/setup_host.sh
# It changes /boot/firmware/config.txt only after showing the lines and asking (or with --yes).
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
BOOT=/boot/firmware
[ -d "$BOOT" ] || BOOT=/boot
YES=${1:-}

[ "$(id -u)" = 0 ] || { echo "run with sudo"; exit 1; }

echo "== packages"
apt-get update -qq
apt-get install -y -qq python3-smbus2 python3-spidev python3-lgpio iperf3 tcpdump ethtool \
    device-tree-compiler i2c-tools

echo "== overlay -> $BOOT/overlays/adin2111-shield.dtbo"
dtc -@ -I dts -O dtb -o "$BOOT/overlays/adin2111-shield.dtbo" "$HERE/adin2111-shield-overlay.dts"

echo "== config.txt"
if grep -q "dtoverlay=adin2111-shield" "$BOOT/config.txt"; then
    echo "already has the shield lines; leaving it alone"
else
    echo "these lines will be appended under [all] to $BOOT/config.txt:"
    grep -v '^#' "$HERE/config.txt.snippet" | sed '/^$/d' | sed 's/^/    /'
    if [ "$YES" != "--yes" ]; then
        read -r -p "append them? [y/N] " a
        [ "$a" = y ] || { echo "not changed"; exit 1; }
    fi
    cp "$BOOT/config.txt" "$BOOT/config.txt.before-shield"
    { echo; echo "[all]"; cat "$HERE/config.txt.snippet"; } >> "$BOOT/config.txt"
    echo "appended; backup at $BOOT/config.txt.before-shield"
fi

echo "== kernel modules for $(uname -r)"
missing=0
for m in adin1110 adin1100; do
    if modinfo "$m" >/dev/null 2>&1; then echo "ok   $m"; else echo "MISSING $m"; missing=1; fi
done
if [ $missing = 1 ]; then
    echo "build them: sudo $HERE/build_adin_modules.sh   (Raspberry Pi kernels: 6.18 has adin1110 but not"
    echo "the adin1100 PHY; 6.12 has neither. Without adin1100 the Generic PHY binds and stage 1 fails.)"
fi
echo "== done; reboot to load the overlay"
