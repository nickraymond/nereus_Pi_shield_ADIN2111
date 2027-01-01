# bm/: Bristlemouth on the Pi over the shield's ADIN2111

Sofar's [bm_sbc](https://github.com/bristlemouth/bm_sbc) runs the Bristlemouth stack (bm_core) on Linux but
reaches the bus through a mote on a UART. This folder adds a transport that uses the shield's ADIN2111
directly: its two 10BASE-T1L ports, as the kernel adin1110 driver presents them (generic SPI with CRC,
straps CFG1/CFG0 = 1/0; bm_core's own ADIN2111 driver is built for OPEN Alliance SPI, the mote's straps).
Why this route: `bringup/BM_STACK.md`.

Nothing here is pushed upstream. `build.sh` fetches bm_sbc at a pinned commit and applies the files below.

| File | What |
|---|---|
| `src/adin_netdev_device.{h,cpp}` | NetworkDevice with the interfaces as BM ports 1 and 2 (as on a mote), the VPD's local Unix-socket peers from port 3. One AF_PACKET raw socket per interface (IPv6 ethertype, promiscuous); link state from the interface's carrier, reported to L2 on the L2 thread |
| `patches/0001-bm_sbc-adin-transport.patch` | `--adin <if>[,<if>]` and TOML `adin-ifaces = ["eth0","eth1"]` in `runtime.cpp`; the source in `CMakeLists.txt`. `--uart` and `--adin` are exclusive |
| `patches/0002-bm_core-ll_remove-previous-links.patch` | bm_core bug fix: `ll_remove()` left the next node's `previous` pointing at the freed node, so after some removal orders a later `ll_item_add()` wrote through a freed tail and the item was lost. Seen here as a renegotiation timer that could not be stopped (L2 reported "Port up" every 100 ms) when the ADIN ports were numbered 14 and 15. Worth reporting to Sofar, Nick's call |
| `build.sh` | clone bm_sbc @ 49bb06c (bm_core f06b3b4), copy `src/`, apply `patches/`, build, run ctest |
| `adin_ifaces.sh` | on the Pi: find the adin1110 netdevs by port (p0, p1), take them out of any bridge, turn kernel IPv6 off on them, bring them up, switch the port LEDs on, print the `--adin` argument |
| `node_id.py` | print this Pi's node ID: its serial number through the same hash Sofar's motes use on their microcontroller's unique ID. Unique per Pi, and stays with the Pi |
| `tests/apps/echo_speed/` | data rate to a Bristlemouth neighbour and back, with standard echo messages (built as `bm_sbc_echo_speed`) |
| `tests/apps/sd_stream/` | stream a file or a numbered pattern to the Spotter's SD card at a fixed rate, with `spotter/fprintf` (built as `bm_sbc_sd_stream`) |
| `tests/apps/file_echo/`, `console_file.py` | a real file over the bus and back, rebuilt with resends (`bm_sbc_file_echo`); a file rebuilt from the Spotter's console log (`bm_sbc_sd_stream` with `SD_CONSOLE=1`) |
| `loss.py` | where unanswered messages get lost: counts them in the app, the kernel, the driver, the PHY and (`--chip`) the ADIN2111 |
| `boot_check.py` | one line per power-up: ports, link, neighbour, speed; installed as a service for power-cycle tests |
| `bench.py` | the speed benchmark, one command, about 4 min: link-up time, signal quality, echo speeds, a 12 MB file over the bus and back; `compare` prints all runs side by side (cable lengths); `soak` runs at full speed for hours |
| `tests/veth_chain_test.sh` | no hardware: A - B - C over veth links, D a local peer of B, E - F for the port and power controls. 31 checks |
| `tests/apps/adin_portctl/` | test app: drives L2's port and power controls and logs the result; `build.sh` builds it as `bm_sbc_adin_portctl` |

## Run on the Pi

```
sudo apt-get install -y cmake                 # 3.29 or later; on bookworm: pip install --user cmake
bm/build.sh ~/bm_sbc_build                    # not in /tmp: too small on a Zero 2 W
ARGS=$(sudo bm/adin_ifaces.sh)                # e.g. --adin eth0,eth1
sudo ~/bm_sbc_build/bm_sbc/build/all/bm_sbc_multinode --node-id $(bm/node_id.py) $ARGS --log-stdout
```

Root (or CAP_NET_RAW) is needed for the raw sockets. Kernel IPv6 must stay off on the two ports, or Linux
puts its own router and neighbour solicitations on the bus; the transport warns at start if it is on, or if
a port is in a bridge (the ADIN2111 could then forward between ports in hardware, behind bm_core).
NetworkManager (Raspberry Pi OS since Bookworm) would also run DHCP on the ports: `bringup/pi/setup_host.sh`
marks the adin1110 devices unmanaged for good, and `adin_ifaces.sh` does it for the running system.
Confirm on the host Pi with `nmcli device` (both ports "unmanaged") and `tcpdump -i <port>` (no DHCP, RS or
MLD from the Pi).

If an interface disappears and comes back (a driver rebind), the transport rebinds its socket to the new
interface and logs "came back". Still, stop bm_sbc before a shieldtest run.

## Checked

- `tests/veth_chain_test.sh` (root, iproute2): 31 / 31 on 2026-12-22 in a Linux x86-64 container. Neighbour
  discovery on every link with the right port numbers; multicast ping and pub/sub from A reach C and D
  through B (bm_core forwards in software); link down and up on b2 followed within one carrier poll (200 ms);
  the b2-c1 link deleted and created again (new interface index) and C found again through the rebound
  socket; L2's disable / enable port and power off / on (test app `tests/apps/adin_portctl`), with a ping
  answered after the power cycle.
- On the Pi Zero 2 W (nereus004, 2026-12-29): builds in about 2 min with a work dir on the SD card
  (`bm/build.sh ~/bm_sbc_build`; `/tmp` is a 207 MB RAM disk there), 31 / 31, and `bm_sbc_multinode` runs on the real ports
  without a link: no errors, 2.8 % of one core.
- Against a Spotter (bridge v0.13.11) over BM1, 2026-12-29: neighbours both ways, 9.2 Mbit/s each way, 16-18 % of one core
  for a 12 MB file. p0 is the BM1 connector. Numbers: `docs/design-review/bristlemouth_0037.md`.
- bm_sbc's own `ctest` and `scripts/multinode_test.sh` (13 / 13) still pass with the patches.

## Not checked yet (unit 1)

- On the ADIN2111 itself: that the adin1110 driver keeps port-to-port forwarding off while unbridged; that
  p1 is the BM2 connector; frames under 60 bytes (padded here) and BM's multicast MACs pass
  the driver's filters in promiscuous mode.
- Against a mote.
