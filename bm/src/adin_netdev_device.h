#pragma once

/// @file adin_netdev_device.h
/// @brief Bristlemouth ports on Linux network interfaces (the ADIN2111's two
///        10BASE-T1L ports under the kernel adin1110 driver).
///
/// Composite NetworkDevice, built like bm_sbc's gateway_device: BM ports 1 and
/// 2 are the interfaces given to adin_netdev_init(), in that order (as on a
/// mote); the VirtualPortDevice's local Unix-socket peers follow from port 3. Whole L2 frames go
/// out and come in through one AF_PACKET raw socket per interface; nothing is
/// translated.
///
/// Link state follows the interface's carrier, polled from sysfs; changes are
/// reported to L2 from the L2 thread (through bm_l2_handle_device_interrupt).
///
/// The interfaces must be up and should not carry the kernel's own IPv6
/// (net.ipv6.conf.<if>.disable_ipv6=1) or sit in a bridge: see bm/README.md.

#include "network_device.h"
#include <stddef.h>
#include <stdint.h>

#define ADIN_NETDEV_MAX_IFACES 2

#ifdef __cplusplus
extern "C" {
#endif

/// Open a raw socket on each interface and start the RX and carrier threads.
/// Received frames are dropped until bm_l2_init() has set the callbacks.
///
/// @param ifnames  Interface names, e.g. {"eth0", "eth1"}.
/// @param count    1 or 2.
/// @return 0 on success, -1 on failure (logged; nothing left open).
int adin_netdev_init(const char *const *ifnames, int count);

/// Build the composite NetworkDevice wrapping @p vpd_dev (copied by value)
/// plus the interfaces opened by adin_netdev_init().
NetworkDevice adin_netdev_device_get(NetworkDevice *vpd_dev);

/// 1-based BM port number of interface @p index (0 or 1), 0 if none.
uint8_t adin_netdev_port_of(int index);

/// Stop the threads and close the sockets.
void adin_netdev_deinit(void);

#ifdef __cplusplus
}
#endif
