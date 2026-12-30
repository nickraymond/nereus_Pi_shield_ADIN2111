#!/bin/bash
# Larger receive buffers in the ADIN2111: build the kernel's adin1110 driver with one more option, fifo_size
# (patches/adin1110-fifo-size.patch), and install it beside the kernel's own, which stays untouched.
#
# Why: at reset the chip holds 4 kB per port of received data, less than 3 full frames. At full speed Linux can't always
# fetch them in time and the chip drops up to 0.2 % (docs/design-review/bristlemouth_0037.md). The driver never uses the
# chip's two high-priority receive buffers, so 0x2204042 gives their memory to the normal ones: 8 kB per port.
#
#   sudo bringup/pi/build_adin1110_fifo.sh             build, install, reload the driver (the link drops for some seconds)
#   sudo bringup/pi/build_adin1110_fifo.sh --remove    back to the kernel's own driver
# After a boot, `cat /sys/module/adin1110/parameters/fifo_size` must say 35668034 (0x2204042) and dmesg have a FIFO_SIZE line.
# Rebuild after every kernel update (without it, the kernel's own driver is used again).
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
[ "$(id -u)" = 0 ] || { echo "run with sudo"; exit 1; }
KREL="$(uname -r)"
MOD="/lib/modules/$KREL/updates/adin1110.ko"
CONF=/etc/modprobe.d/adin1110-fifo.conf
if pgrep -f /bm_sbc_ >/dev/null; then echo "a bm_sbc program is running: stop it first"; exit 1; fi

reload() {
    depmod -a "$KREL"
    # An initramfs that holds adin1110 loads it before the root file system is there: it needs the same module and option
    # (nereus004's holds only adin1100)
    if command -v update-initramfs >/dev/null; then update-initramfs -u -k "$KREL"; fi
    modprobe -r adin1110
    modprobe adin1110
    sleep 3
    "$HERE/../../bm/adin_ifaces.sh"
    # The parameter exists only in the running patched module; `modinfo` would show the file, not what is loaded
    echo "loaded: fifo_size = $(cat /sys/module/adin1110/parameters/fifo_size 2>/dev/null || echo "none, the kernel's own driver")"
    dmesg | grep FIFO_SIZE | tail -1 || true
}

if [ "${1:-}" = --remove ]; then
    rm -f "$MOD" "$CONF"
    reload
    exit 0
fi
[ -d "/lib/modules/$KREL/build" ] || { echo "no kernel headers: run build_adin_modules.sh first"; exit 1; }
BRANCH="rpi-$(echo "$KREL" | cut -d. -f1-2).y"
WORK="$(mktemp -d /tmp/adin-fifo.XXXX)"
curl -fsSL "https://raw.githubusercontent.com/raspberrypi/linux/$BRANCH/drivers/net/ethernet/adi/adin1110.c" -o "$WORK/adin1110.c"
patch -d "$WORK" -p1 < "$HERE/patches/adin1110-fifo-size.patch"
echo "obj-m += adin1110.o" > "$WORK/Kbuild"
make -C "/lib/modules/$KREL/build" M="$WORK" modules
install -D -m 644 "$WORK/adin1110.ko" "$MOD"
echo "options adin1110 fifo_size=0x2204042" > "$CONF"
rm -rf "$WORK"
reload
