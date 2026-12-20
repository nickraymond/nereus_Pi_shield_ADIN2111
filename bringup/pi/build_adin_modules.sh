#!/bin/bash
# Build the ADIN2111 MAC driver (adin1110.ko) and the ADIN1100 PHY driver (adin1100.ko) out of tree for
# the running Raspberry Pi kernel, from raspberrypi/linux at the branch matching `uname -r`.
# Needs the kernel headers (linux-headers-rpi-v8 on a 64-bit Zero 2 W image; this script installs them).
# Not tested on a Pi yet: run it on the host Pi before the boards arrive (bringup/README.md, "Ready before").
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "run with sudo"; exit 1; }
KREL="$(uname -r)"
BRANCH="rpi-$(echo "$KREL" | cut -d. -f1-2).y"
WORK="$(mktemp -d /tmp/adin-build.XXXX)"
CFG="/boot/config-$KREL"
[ -f "$CFG" ] || CFG=/proc/config.gz

echo "== kernel $KREL, source branch $BRANCH, work dir $WORK"
need() { (zcat -f "$CFG" 2>/dev/null || cat "$CFG") | grep -q "^$1=[ym]" || { echo "kernel lacks $1: these modules cannot load"; exit 1; }; }
need CONFIG_SPI
need CONFIG_NET_SWITCHDEV
need CONFIG_CRC8
need CONFIG_PHYLIB

if [ ! -d "/lib/modules/$KREL/build" ]; then
    apt-get install -y -qq linux-headers-rpi-v8 || apt-get install -y -qq "linux-headers-$KREL"
fi
base="https://raw.githubusercontent.com/raspberrypi/linux/$BRANCH/drivers/net"
curl -fsSL "$base/ethernet/adi/adin1110.c" -o "$WORK/adin1110.c"
curl -fsSL "$base/phy/adin1100.c" -o "$WORK/adin1100.c"
mods=""
modinfo adin1110 >/dev/null 2>&1 || mods="$mods adin1110.o"
modinfo adin1100 >/dev/null 2>&1 || mods="$mods adin1100.o"
[ -n "$mods" ] || { echo "both modules already present"; exit 0; }
echo "obj-m +=$mods" > "$WORK/Kbuild"
make -C "/lib/modules/$KREL/build" M="$WORK" modules
mkdir -p "/lib/modules/$KREL/extra"
for o in $mods; do cp "$WORK/${o%.o}.ko" "/lib/modules/$KREL/extra/"; done
depmod -a "$KREL"
for o in $mods; do modinfo "${o%.o}" | head -3; done
echo "== built:$mods  (rebuild after every kernel update)"
