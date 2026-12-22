/// @file adin_netdev_device.cpp
/// @brief Bristlemouth ports on Linux network interfaces. See the header.

#include "adin_netdev_device.h"
#include "bm_log.h"
#include "l2.h"

#include <arpa/inet.h>
#include <atomic>
#include <errno.h>
#include <linux/if_ether.h>
#include <linux/if_packet.h>
#include <net/if.h>
#include <poll.h>
#include <pthread.h>
#include <stdio.h>
#include <string.h>
#include <sys/socket.h>
#include <unistd.h>

#ifndef PACKET_IGNORE_OUTGOING
#define PACKET_IGNORE_OUTGOING 23
#endif

static constexpr size_t k_eth_min_frame = 60;   // without FCS
static constexpr size_t k_eth_max_frame = 1514; // 14 B header + 1500 B MTU
static constexpr int k_carrier_poll_ms = 200;
static constexpr int k_rx_poll_ms = 200;

typedef struct {
  char name[IFNAMSIZ];
  int ifindex;
  int fd;
  pthread_t rx_thread;
  bool rx_started;
  std::atomic<bool> carrier;  ///< Last carrier read from sysfs.
  std::atomic<bool> resync;   ///< Report the carrier to L2 even if unchanged.
  std::atomic<bool> enabled;  ///< enable_port / disable_port.
  bool reported;              ///< Last state given to L2 (L2 thread only).
  std::atomic<uint32_t> rx_frames, tx_frames, tx_errors;
} Iface;

static struct {
  NetworkDevice vpd;
  NetworkDeviceCallbacks cbs; ///< The composite's callbacks: bm_l2_init fills them.
  uint8_t vpd_ports;
  int count;
  Iface ifs[ADIN_NETDEV_MAX_IFACES];
  pthread_t carrier_thread;
  bool carrier_started;
  std::atomic<bool> running;
  std::atomic<bool> powered; ///< trait enable / disable (bm_l2_netif_set_power)
} s_ad;

/// The state L2 should see for an interface: carrier, port enabled, device powered.
static inline bool effective_up(const Iface *ifc) {
  return ifc->carrier.load() && ifc->enabled.load() && s_ad.powered.load();
}

static int join_promisc(Iface *ifc);

// Port map: the interfaces are BM ports 1..count, as on a mote (BM1, BM2);
// the VPD's local peers follow at count+1..count+vpd_ports.
static inline uint8_t port_of(int i) { return (uint8_t)(1 + i); }

/// Interface index for a 1-based BM port number, -1 if the port is not ours.
static inline int iface_of(uint8_t port_num) {
  int i = (int)port_num - 1;
  return (i >= 0 && i < s_ad.count) ? i : -1;
}

/// VPD port for a 1-based BM port number, 0 if the port is not the VPD's.
static inline uint8_t vpd_port_of(uint8_t port_num) {
  int p = (int)port_num - s_ad.count;
  return (p >= 1 && p <= s_ad.vpd_ports) ? (uint8_t)p : 0;
}

// The VPD calls these through its own callbacks struct; shift its ports up.
static void vpd_receive_shim(uint8_t port_num, uint8_t *data, size_t length) {
  if (port_num >= 1 && port_num <= s_ad.vpd_ports && s_ad.cbs.receive) {
    s_ad.cbs.receive((uint8_t)(port_num + s_ad.count), data, length);
  }
}

static void vpd_link_change_shim(uint8_t port_idx, bool is_up) {
  if (port_idx < s_ad.vpd_ports && s_ad.cbs.link_change) {
    s_ad.cbs.link_change((uint8_t)(port_idx + s_ad.count), is_up);
  }
}

// ---------------------------------------------------------------------------
// sysfs helpers
// ---------------------------------------------------------------------------

/// Read a small sysfs/procfs file into @p buf. Returns bytes read or -1.
static int read_text(const char *path, char *buf, size_t sz) {
  FILE *f = fopen(path, "r");
  if (!f) {
    return -1;
  }
  size_t n = fread(buf, 1, sz - 1, f);
  fclose(f);
  buf[n] = '\0';
  return (int)n;
}

/// Carrier of @p name: true only for "1" (an interface that is down reads
/// EINVAL, which counts as no carrier).
static bool read_carrier(const char *name) {
  char path[96], buf[8];
  snprintf(path, sizeof(path), "/sys/class/net/%s/carrier", name);
  return read_text(path, buf, sizeof(buf)) > 0 && buf[0] == '1';
}

/// Warn about host settings that put the kernel's own traffic on the bus or
/// let the chip forward between its ports behind bm_core's back.
static void check_host_setup(const char *name) {
  char path[128], buf[16];
  snprintf(path, sizeof(path), "/proc/sys/net/ipv6/conf/%s/disable_ipv6", name);
  if (read_text(path, buf, sizeof(buf)) > 0 && buf[0] != '1') {
    bm_log_warn("adin: %s has kernel IPv6 on; it will send its own frames on "
                "the BM bus. Fix: sysctl -w net.ipv6.conf.%s.disable_ipv6=1",
                name, name);
  }
  snprintf(path, sizeof(path), "/sys/class/net/%s/master", name);
  if (access(path, F_OK) == 0) {
    bm_log_warn("adin: %s is in a bridge; the ADIN2111 may then forward "
                "between its ports in hardware. Fix: ip link set %s nomaster",
                name, name);
  }
  snprintf(path, sizeof(path), "/sys/class/net/%s/flags", name);
  unsigned long flags = 0;
  if (read_text(path, buf, sizeof(buf)) > 0 && sscanf(buf, "%lx", &flags) == 1 &&
      !(flags & IFF_UP)) {
    bm_log_warn("adin: %s is down; no frames until: ip link set %s up", name,
                name);
  }
}

// ---------------------------------------------------------------------------
// Threads
// ---------------------------------------------------------------------------

static void *rx_main(void *arg) {
  Iface *ifc = (Iface *)arg;
  const uint8_t port = port_of((int)(ifc - s_ad.ifs));
  uint8_t frame[k_eth_max_frame + 64];
  while (s_ad.running.load()) {
    struct pollfd pfd = {ifc->fd, POLLIN, 0};
    int pr = poll(&pfd, 1, k_rx_poll_ms);
    if (pr <= 0) {
      if (pr < 0 && errno != EINTR) {
        bm_log_error("adin: %s poll failed: %s", ifc->name, strerror(errno));
        usleep(100000);
      }
      continue;
    }
    struct sockaddr_ll from;
    socklen_t fromlen = sizeof(from);
    ssize_t n = recvfrom(ifc->fd, frame, sizeof(frame), 0,
                         (struct sockaddr *)&from, &fromlen);
    if (n < 0) {
      if (errno != EINTR && errno != EAGAIN && errno != ENETDOWN) {
        bm_log_error("adin: %s recv failed: %s", ifc->name, strerror(errno));
      }
      continue;
    }
    // Our own transmissions, if the kernel ignores PACKET_IGNORE_OUTGOING.
    if (from.sll_pkttype == PACKET_OUTGOING) {
      continue;
    }
    if ((size_t)n < 14 || (size_t)n > k_eth_max_frame) {
      continue;
    }
    if (!ifc->enabled.load() || !s_ad.powered.load()) {
      continue;
    }
    if (s_ad.cbs.receive) {
      ifc->rx_frames++;
      s_ad.cbs.receive(port, frame, (size_t)n);
    }
  }
  return nullptr;
}

static void *carrier_main(void *arg) {
  (void)arg;
  bool first = true;
  while (s_ad.running.load()) {
    bool changed = first;
    for (int i = 0; i < s_ad.count; i++) {
      Iface *ifc = &s_ad.ifs[i];
      // The interface can go away and come back with a new index (shieldtest stages 1-2 rebind the
      // driver): rebind the socket to it, or the port stays deaf while its carrier reads up.
      int idx = (int)if_nametoindex(ifc->name);
      if (idx != 0 && idx != ifc->ifindex) {
        struct sockaddr_ll sll;
        memset(&sll, 0, sizeof(sll));
        sll.sll_family = AF_PACKET;
        sll.sll_protocol = htons(ETH_P_IPV6);
        sll.sll_ifindex = idx;
        if (bind(ifc->fd, (struct sockaddr *)&sll, sizeof(sll)) == 0) {
          bm_log_warn("adin: %s came back (index %d -> %d); socket rebound", ifc->name,
                      ifc->ifindex, idx);
          ifc->ifindex = idx;
          join_promisc(ifc);
          check_host_setup(ifc->name);
        } else {
          bm_log_error("adin: %s came back but rebinding failed: %s; restart bm_sbc",
                       ifc->name, strerror(errno));
        }
      }
      bool c = idx != 0 && idx == ifc->ifindex && read_carrier(ifc->name);
      if (c != ifc->carrier.exchange(c)) {
        bm_log_info("adin: %s (port %u) carrier %s", ifc->name,
                    port_of(i), c ? "up" : "down");
        changed = true;
      }
    }
    if (changed && bm_l2_handle_device_interrupt() == BmOK) {
      first = false; // retry the first report until L2 has its queue
    }
    usleep(k_carrier_poll_ms * 1000);
  }
  return nullptr;
}

// ---------------------------------------------------------------------------
// Trait
// ---------------------------------------------------------------------------

static uint8_t ad_num_ports(void) { return (uint8_t)(s_ad.vpd_ports + s_ad.count); }

static BmErr send_iface(int i, uint8_t *data, size_t length) {
  Iface *ifc = &s_ad.ifs[i];
  if (!effective_up(ifc)) {
    return BmOK; // nobody to hear it; not an error to L2
  }
  if (length > k_eth_max_frame) {
    return BmEINVAL;
  }
  uint8_t padded[k_eth_min_frame];
  const uint8_t *buf = data;
  size_t len = length;
  if (len < k_eth_min_frame) {
    // Pad short frames ourselves; IPv6 carries its own payload length.
    memset(padded, 0, sizeof(padded));
    memcpy(padded, data, length);
    buf = padded;
    len = k_eth_min_frame;
  }
  ssize_t n = send(ifc->fd, buf, len, 0);
  if (n != (ssize_t)len) {
    if (++ifc->tx_errors % 100 == 1) {
      bm_log_warn("adin: %s send failed (%u so far): %s", ifc->name,
                  (unsigned)ifc->tx_errors.load(), strerror(errno));
    }
    return BmEIO;
  }
  ifc->tx_frames++;
  return BmOK;
}

static BmErr ad_send(void *self, uint8_t *data, size_t length, uint8_t port) {
  (void)self;
  if (port == 0) {
    BmErr err = BmOK;
    if (s_ad.vpd_ports > 0) {
      err = s_ad.vpd.trait->send(s_ad.vpd.self, data, length, 0);
    }
    for (int i = 0; i < s_ad.count; i++) {
      BmErr e = send_iface(i, data, length);
      if (err == BmOK) {
        err = e;
      }
    }
    return err;
  }
  int i = iface_of(port);
  if (i >= 0) {
    return send_iface(i, data, length);
  }
  uint8_t vp = vpd_port_of(port);
  return vp ? s_ad.vpd.trait->send(s_ad.vpd.self, data, length, vp) : BmEINVAL;
}

static BmErr ad_enable(void *self) {
  (void)self;
  s_ad.powered = true;
  BmErr err = s_ad.vpd.trait->enable(s_ad.vpd.self);
  for (int i = 0; i < s_ad.count; i++) {
    s_ad.ifs[i].resync = true;
  }
  bm_l2_handle_device_interrupt(); // report the carriers from the L2 thread
  return err;
}

/// Power off (bm_l2_netif_set_power(false)): the ports go quiet and read down, but the sockets and
/// threads stay, so a later enable brings them back. adin_netdev_deinit() closes them for good.
static BmErr ad_disable(void *self) {
  (void)self;
  s_ad.powered = false;
  for (int i = 0; i < s_ad.count; i++) {
    if (s_ad.ifs[i].reported && s_ad.cbs.link_change) {
      s_ad.cbs.link_change(port_of(i) - 1, false);
    }
    s_ad.ifs[i].reported = false;
  }
  return s_ad.vpd.trait->disable(s_ad.vpd.self);
}

static BmErr ad_enable_port(void *self, uint8_t port_num) {
  (void)self;
  int i = iface_of(port_num);
  if (i < 0) {
    uint8_t vp = vpd_port_of(port_num);
    return vp ? s_ad.vpd.trait->enable_port(s_ad.vpd.self, vp) : BmEINVAL;
  }
  s_ad.ifs[i].enabled = true;
  // L2 marks the port up after this call whatever the cable says: report the real state next.
  s_ad.ifs[i].resync = true;
  bm_l2_handle_device_interrupt();
  return BmOK;
}

static BmErr ad_disable_port(void *self, uint8_t port_num) {
  (void)self;
  int i = iface_of(port_num);
  if (i < 0) {
    uint8_t vp = vpd_port_of(port_num);
    return vp ? s_ad.vpd.trait->disable_port(s_ad.vpd.self, vp) : BmEINVAL;
  }
  s_ad.ifs[i].enabled = false;
  s_ad.ifs[i].resync = true; // L2 marks it down itself; keep our record in step
  bm_l2_handle_device_interrupt();
  return BmOK;
}

/// L2 calls this from its renegotiation timer with a 1-based port number
/// while it believes the port is down. The carrier thread does the real
/// work; here we only ask for the carrier to be reported again, in case L2
/// started the timer after our last link-up report.
static BmErr ad_retry_negotiation(void *self, uint8_t port_num,
                                  bool *renegotiated) {
  (void)self;
  int i = iface_of(port_num);
  if (i < 0) {
    uint8_t vp = vpd_port_of(port_num);
    return vp ? s_ad.vpd.trait->retry_negotiation(s_ad.vpd.self, vp, renegotiated)
              : BmEINVAL;
  }
  if (renegotiated) {
    *renegotiated = false;
  }
  if (effective_up(&s_ad.ifs[i])) {
    s_ad.ifs[i].resync = true;
    bm_l2_handle_device_interrupt();
    if (renegotiated) {
      *renegotiated = true;
    }
  }
  return BmOK;
}

static BmErr ad_port_stats(void *self, uint8_t port_index, void *stats) {
  (void)self;
  if (port_index >= s_ad.count) {
    return s_ad.vpd.trait->port_stats(s_ad.vpd.self,
                                      (uint8_t)(port_index - s_ad.count), stats);
  }
  return BmOK; // counters: /sys/class/net/<if>/statistics
}

/// Runs on the L2 thread: report carrier changes as link changes.
static BmErr ad_handle_interrupt(void *self) {
  (void)self;
  BmErr err = s_ad.vpd.trait->handle_interrupt(s_ad.vpd.self);
  for (int i = 0; i < s_ad.count; i++) {
    Iface *ifc = &s_ad.ifs[i];
    bool c = effective_up(ifc);
    bool resync = ifc->resync.exchange(false);
    if ((c != ifc->reported || resync) && s_ad.cbs.link_change) {
      ifc->reported = c;
      s_ad.cbs.link_change(port_of(i) - 1, c); // 0-based index
    }
  }
  return err;
}

static const NetworkDeviceTrait s_ad_trait = {
    ad_send,        ad_enable,       ad_disable,
    ad_enable_port, ad_disable_port, ad_retry_negotiation,
    ad_num_ports,   ad_port_stats,   ad_handle_interrupt,
};

// ---------------------------------------------------------------------------
// Public API
// ---------------------------------------------------------------------------

/// BM unicast goes to node MACs other than the interface's own: promiscuous.
static int join_promisc(Iface *ifc) {
  struct packet_mreq mr;
  memset(&mr, 0, sizeof(mr));
  mr.mr_ifindex = ifc->ifindex;
  mr.mr_type = PACKET_MR_PROMISC;
  if (setsockopt(ifc->fd, SOL_PACKET, PACKET_ADD_MEMBERSHIP, &mr, sizeof(mr)) != 0) {
    bm_log_warn("adin: promiscuous mode on %s failed: %s", ifc->name, strerror(errno));
    return -1;
  }
  return 0;
}

static int open_iface(Iface *ifc, const char *name) {
  if (strlen(name) >= IFNAMSIZ) {
    bm_log_error("adin: interface name too long: %s", name);
    return -1;
  }
  snprintf(ifc->name, sizeof(ifc->name), "%s", name);
  ifc->ifindex = (int)if_nametoindex(name);
  if (ifc->ifindex == 0) {
    bm_log_error("adin: no interface %s (ip -d link shows the ADIN ports; is "
                 "the adin1110 driver bound?)", name);
    return -1;
  }
  // BM frames are all IPv6 (BCMP is an IPv6 next header): take nothing else.
  ifc->fd = socket(AF_PACKET, SOCK_RAW, htons(ETH_P_IPV6));
  if (ifc->fd < 0) {
    bm_log_error("adin: raw socket on %s failed: %s (needs root or "
                 "CAP_NET_RAW)", name, strerror(errno));
    return -1;
  }
  struct sockaddr_ll sll;
  memset(&sll, 0, sizeof(sll));
  sll.sll_family = AF_PACKET;
  sll.sll_protocol = htons(ETH_P_IPV6);
  sll.sll_ifindex = ifc->ifindex;
  if (bind(ifc->fd, (struct sockaddr *)&sll, sizeof(sll)) != 0) {
    bm_log_error("adin: bind to %s failed: %s", name, strerror(errno));
    close(ifc->fd);
    ifc->fd = -1;
    return -1;
  }
  join_promisc(ifc);
  int one = 1;
  (void)setsockopt(ifc->fd, SOL_PACKET, PACKET_IGNORE_OUTGOING, &one, sizeof(one));
  ifc->carrier = false;
  ifc->resync = false;
  ifc->enabled = true;
  ifc->reported = false;
  ifc->rx_frames = 0;
  ifc->tx_frames = 0;
  ifc->tx_errors = 0;
  check_host_setup(name);
  return 0;
}

int adin_netdev_init(const char *const *ifnames, int count) {
  if (count < 1 || count > ADIN_NETDEV_MAX_IFACES) {
    bm_log_error("adin: need 1 or %d interfaces, got %d", ADIN_NETDEV_MAX_IFACES,
                 count);
    return -1;
  }
  s_ad.count = 0;
  for (int i = 0; i < count; i++) {
    if (open_iface(&s_ad.ifs[i], ifnames[i]) != 0) {
      adin_netdev_deinit();
      return -1;
    }
    s_ad.count = i + 1;
  }
  s_ad.running = true;
  s_ad.powered = true;
  for (int i = 0; i < s_ad.count; i++) {
    if (pthread_create(&s_ad.ifs[i].rx_thread, nullptr, rx_main, &s_ad.ifs[i]) != 0) {
      bm_log_error("adin: RX thread for %s failed", s_ad.ifs[i].name);
      adin_netdev_deinit();
      return -1;
    }
    s_ad.ifs[i].rx_started = true;
  }
  if (pthread_create(&s_ad.carrier_thread, nullptr, carrier_main, nullptr) != 0) {
    bm_log_error("adin: carrier thread failed");
    adin_netdev_deinit();
    return -1;
  }
  s_ad.carrier_started = true;
  return 0;
}

NetworkDevice adin_netdev_device_get(NetworkDevice *vpd_dev) {
  s_ad.vpd = *vpd_dev;
  uint8_t raw = s_ad.vpd.trait->num_ports();
  // Ports are a 4-bit field (1..15): leave room for our interfaces.
  uint8_t cap = (uint8_t)(15 - s_ad.count);
  s_ad.vpd_ports = raw > cap ? cap : raw;
  for (int i = 0; i < s_ad.count; i++) {
    bm_log_info("adin: %s = BM port %u", s_ad.ifs[i].name, port_of(i));
  }
  // The VPD's RX thread and renegotiation read its own callbacks struct:
  // point it at shims that move its ports above ours.
  memset(&s_ad.cbs, 0, sizeof(s_ad.cbs));
  if (s_ad.vpd.callbacks) {
    s_ad.vpd.callbacks->receive = vpd_receive_shim;
    s_ad.vpd.callbacks->link_change = vpd_link_change_shim;
  }
  NetworkDevice dev;
  dev.self = nullptr;
  dev.trait = &s_ad_trait;
  dev.callbacks = &s_ad.cbs; // bm_l2_init fills these
  return dev;
}

uint8_t adin_netdev_port_of(int index) {
  return (index >= 0 && index < s_ad.count) ? port_of(index) : 0;
}

void adin_netdev_deinit(void) {
  s_ad.running = false;
  if (s_ad.carrier_started) {
    pthread_join(s_ad.carrier_thread, nullptr);
    s_ad.carrier_started = false;
  }
  for (int i = 0; i < ADIN_NETDEV_MAX_IFACES; i++) {
    Iface *ifc = &s_ad.ifs[i];
    if (ifc->rx_started) {
      pthread_join(ifc->rx_thread, nullptr);
      ifc->rx_started = false;
    }
    if (ifc->fd > 0) {
      close(ifc->fd);
    }
    ifc->fd = -1;
  }
  s_ad.count = 0;
}
