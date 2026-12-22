#!/usr/bin/env bash
# bm/adin_ifaces.sh: find the ADIN2111's two netdevs (kernel adin1110 driver),
# prepare them for Bristlemouth, and print the --adin argument.
#
#   port p0 = BM1 = BM port 1, port p1 = BM2 = BM port 2   (confirm on unit 1)
#
# Prepares: kernel IPv6 off (so Linux sends nothing of its own on the bus),
# out of any bridge (no hardware forwarding between ports), link up.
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
  [[ -e "/sys/class/net/$n/master" ]] && ip link set "$n" nomaster
  f="/proc/sys/net/ipv6/conf/$n/disable_ipv6"
  [[ -e "$f" ]] && echo 1 >"$f"
  ip link set "$n" up
done
echo "--adin ${by_port[p0]},${by_port[p1]}"
