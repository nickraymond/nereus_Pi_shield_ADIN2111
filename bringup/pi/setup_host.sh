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
apt-get install -y -qq python3-smbus2 python3-spidev iperf3 tcpdump ethtool \
    device-tree-compiler i2c-tools

echo "== i2c-dev (makes /dev/i2c-0 and /dev/i2c-3; raspi-config would add it, the overlay route does not)"
echo i2c-dev > /etc/modules-load.d/nereus-shield.conf
modprobe i2c-dev || echo "modprobe i2c-dev failed; it loads at the next boot"

echo "== NetworkManager: leave the ADIN ports alone"
# By default NetworkManager starts DHCP and IPv6 autoconf on every Ethernet port, which would put the host's
# own traffic on the Bristlemouth bus. The stages and bm/ bring the ports up themselves.
if [ -d /etc/NetworkManager ]; then
    mkdir -p /etc/NetworkManager/conf.d
    printf '[keyfile]\nunmanaged-devices=driver:adin1110\n' > /etc/NetworkManager/conf.d/90-nereus-adin.conf
    if systemctl is-active -q NetworkManager; then nmcli general reload conf || systemctl reload NetworkManager; fi
    echo "wrote /etc/NetworkManager/conf.d/90-nereus-adin.conf (unmanaged-devices=driver:adin1110)"
else
    echo "no NetworkManager; if dhcpcd runs (older images), add 'denyinterfaces eth*' for the ADIN ports"
fi

echo "== overlay -> $BOOT/overlays/adin2111-shield.dtbo"
dtc -@ -I dts -O dtb -o "$BOOT/overlays/adin2111-shield.dtbo" "$HERE/adin2111-shield-overlay.dts"

echo "== config.txt"
# The adin1110 driver needs a MAC address. Make a locally administered one (02:...) from this Pi's serial number:
# stable across reflashes, different on every Pi. Both ADIN ports share it (one property, one chip).
SERIAL="$(tr -d '\0' < /proc/device-tree/serial-number)"
MAC="02${SERIAL: -10}"
[[ "$MAC" =~ ^02[0-9a-f]{10}$ ]] || { echo "can't make a MAC address from serial '$SERIAL'"; exit 1; }
OVERLAY_LINE="dtoverlay=adin2111-shield,mac=$MAC"
if grep -q "dtoverlay=adin2111-shield" "$BOOT/config.txt"; then
    if grep -q "^$OVERLAY_LINE$" "$BOOT/config.txt"; then
        echo "already has the shield lines; leaving it alone"
    else
        cp "$BOOT/config.txt" "$BOOT/config.txt.before-mac"
        sed -i "s/^dtoverlay=adin2111-shield.*/$OVERLAY_LINE/" "$BOOT/config.txt"
        echo "set the ADIN's MAC address: $OVERLAY_LINE; backup at $BOOT/config.txt.before-mac"
    fi
else
    echo "these lines will be appended under [all] to $BOOT/config.txt:"
    grep -v '^#' "$HERE/config.txt.snippet" | sed '/^$/d' | sed 's/^/    /'
    if [ "$YES" != "--yes" ]; then
        read -r -p "append them? [y/N] " a
        [ "$a" = y ] || { echo "not changed"; exit 1; }
    fi
    cp "$BOOT/config.txt" "$BOOT/config.txt.before-shield"
    { echo; echo "[all]"; sed "s/^dtoverlay=adin2111-shield$/$OVERLAY_LINE/" "$HERE/config.txt.snippet"; } >> "$BOOT/config.txt"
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
else
    "$HERE/adin_load_order.sh"
fi
echo "== done; reboot to load the overlay"
