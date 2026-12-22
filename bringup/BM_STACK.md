# Bristlemouth on the Pi: running Sofar's bm_sbc over the ADIN2111

Read 2026-12-22 from github.com/bristlemouth/bm_sbc (49bb06c, Sep 23 2026) and its bm_core submodule (f06b3b4).

## What bm_sbc is

- Linux build of bm_core for a Pi Zero 2 W ("BOREALIS hydrophone"), talking Bristlemouth over a UART to a mote.
- bm_core now has a hosted IP stack (`network/bm_linux.c`, no lwIP). It builds and sends raw Ethernet + IPv6
  frames through bm_core's L2 layer (`l2.c`).
- L2 talks to one `NetworkDevice` (`network/network_device.h`): `send(data, len, port)`, enable/disable a port,
  `num_ports`, `port_stats`, renegotiate, and callbacks `receive(port, data, len)` and `link_change(port, up)`.
  Ports are numbered 1..15 (4-bit field in the IPv6 address); 0 floods.

## What assumes a mote over UART

Only the transport. `src/transports/uart_l2/` tunnels whole L2 frames (COBS + length + CRC-32C) to the mote, and
`src/net/gateway_device.cpp` adds that link as port 15 next to local Unix-socket peers. `src/core/runtime.cpp`
picks it with `--uart`. Everything above L2 (BCMP, middleware, pub/sub, apps) is transport-agnostic.

## Why not bm_core's own ADIN2111 driver

`lib/bm_core/drivers/adin2111/adi_config.h` sets `CONFIG_SPI_OA_EN 1` and `CONFIG_SPI_PROT_EN 1`: OPEN Alliance
SPI with protection, the mote's straps (0 / 0). This board is strapped 1 / 0, generic SPI with 8-bit CRC
(DESIGN D57, ADIN2111 Rev. B Table 22). Reusing that driver would mean rebuilding it for generic SPI and writing
a spidev + GPIO-interrupt HAL for it. The kernel's adin1110 driver already speaks generic SPI with CRC, and
stages 1 and 6-8 of the bring-up test it.

## Built: a two-port NetworkDevice on the kernel netdevs

Done 2026-12-22 in `bm/` (see bm/README.md); the plan as written first:

- New `src/transports/adin_netdev/`: one AF_PACKET raw socket per ADIN netdev (phys_port_name p0 -> BM port 1,
  p1 -> BM port 2), one RX thread each calling `callbacks->receive(port, ...)`.
- `send(port)` writes to that port's socket; port 0 writes to both.
- `link_change` from carrier (netlink, or polling `/sys/class/net/<if>/carrier`).
- `port_stats` from `/sys/class/net/<if>/statistics`; `enable_port` / `disable_port` = `ip link set up/down`.
- A `--adin p0,p1` option in `runtime.cpp` beside `--uart`. Same size as the UART transport (~250 lines).
- Host setup: the two netdevs stay unbridged, with IPv6 off (`sysctl net.ipv6.conf.<if>.disable_ipv6=1`) so the
  kernel sends nothing of its own onto the bus; promiscuous or multicast-all so BM's 33:33:xx frames arrive.

## To confirm on unit 1

- The ADIN2111 does not forward port to port in hardware while the netdevs are unbridged (bm_core forwards
  in software).
- Frame sizes and the MAC address bm_core expects versus the netdev's MAC.
- bm_sbc's hosted build runs on the Pi Zero 2 W (its CI builds on Linux and macOS).
