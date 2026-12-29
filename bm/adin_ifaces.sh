#!/usr/bin/env bash
# bm/adin_ifaces.sh: find the ADIN2111's two netdevs (kernel adin1110 driver),
# prepare them for Bristlemouth, and print the --adin argument.
#
#   port p0 = BM1 = BM port 1, port p1 = BM2 = BM port 2
#   (each port's own LED seen on board 0037; the connectors not yet, they need a cable link)
#
# Prepares: not managed by NetworkManager (no DHCP), kernel IPv6 off (so Linux
# sends nothing of its own on the bus), out of any bridge (no hardware forwarding
# between ports), link up. Shieldtest stages 7-8 turn IPv6 back on: stop bm_sbc
# and rerun this script after them.
# Usage: sudo bm/adin_ifaces.sh            -> prints e.g. "--adin eth0,eth1"
set -euo pipefail
[[ $(id -u) -eq 0 ]] || { echo "Run as root" >&2; exit 1; }

declare -A by_port
for d in /sys/class/net/*; do
  n=$(basename "$d")
  drv=$(basename "$(readlink -f "$d/device/driver" 2>/dev/null)" 2>/dev/null || true)
  [[ "$drv" == "adin1110" ]] || continue
  pp=$(cat "$d/phys_port_name" 2>/dev/null || true)
  by_port[$pp]=$n
done
if [[ -z "${by_port[p0]:-}" || -z "${by_port[p1]:-}" ]]; then
  echo "ADIN2111 netdevs not found (want adin1110 driver, ports p0 and p1)." >&2
  echo "Check: dmesg | grep -i adin; ls /sys/bus/spi/drivers/adin1110" >&2
  exit 1
fi
for n in "${by_port[p0]}" "${by_port[p1]}"; do
  # NetworkManager would run DHCP / IPv6 autoconf here (bringup/pi/setup_host.sh makes this permanent)
  if command -v nmcli >/dev/null && nmcli -t -f DEVICE,STATE device 2>/dev/null | grep -q "^$n:" ; then
    st=$(nmcli -t -f DEVICE,STATE device | awk -F: -v d="$n" '$1==d{print $2}')
    if [[ "$st" != "unmanaged" ]]; then
      nmcli device set "$n" managed no && echo "NetworkManager: $n set unmanaged (was $st)" >&2
    fi
  fi
  [[ -e "/sys/class/net/$n/master" ]] && ip link set "$n" nomaster
  f="/proc/sys/net/ipv6/conf/$n/disable_ipv6"
  [[ -e "$f" ]] && echo 1 >"$f"
  ip link set "$n" up
done
# Port LEDs D9 / D10: lit with a link, blinking with traffic. Not needed for the bus, so a failure only warns.
(cd "$(dirname "$0")/../bringup" && python3 -m shieldtest leds) >&2 || echo "port LEDs not set (see above)" >&2
echo "--adin ${by_port[p0]},${by_port[p1]}"
