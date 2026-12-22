/// @file app_main.cpp
/// @brief Test app for bm/tests/veth_chain_test.sh: drives L2's port and power
///        controls on BM port 1 and logs what L2 then reports (QE S12 #9).
///
/// Timeline (s after start): 4 disable port 1; 5 log state (expect 0);
/// 6 enable; 7 log (expect 1); 8 power off; 9 log (expect 0); 10 power on;
/// 12 log (expect 1) and send a multicast ping, whose replies show that
/// frames flow again after the power cycle ("bcmp_seq=" lines).

#include "bm_log.h"
#include "l2.h"
extern "C" {
#include "util.h"          // multicast_global_addr
#include "messages/ping.h" // bcmp_send_ping_request
}
#include <time.h>

static double t0 = -1;
static int step = 0;

static double now_s(void) {
  struct timespec ts;
  clock_gettime(CLOCK_MONOTONIC, &ts);
  return ts.tv_sec + ts.tv_nsec / 1e9;
}

static void state(const char *when) {
  bm_log_info("PORTCTL %s port1=%d", when, (int)bm_l2_get_port_state(0));
}

void setup(void) { bm_log_info("adin_portctl: setup"); }

void loop(void) {
  if (t0 < 0) {
    t0 = now_s();
    return;
  }
  double t = now_s() - t0;
  static const double at[] = {4, 5, 6, 7, 8, 9, 10, 12};
  if (step >= 8 || t < at[step]) {
    return;
  }
  switch (step++) {
  case 0: bm_l2_netif_enable_disable_port(1, false); break;
  case 1: state("after_disable"); break;
  case 2: bm_l2_netif_enable_disable_port(1, true); break;
  case 3: state("after_enable"); break;
  case 4: bm_l2_netif_set_power(false); break;
  case 5: state("after_power_off"); break;
  case 6: bm_l2_netif_set_power(true); break;
  case 7:
    state("after_power_on");
    bcmp_send_ping_request(0, &multicast_global_addr, nullptr, 0);
    bm_log_info("PORTCTL ping sent");
    break;
  }
}
