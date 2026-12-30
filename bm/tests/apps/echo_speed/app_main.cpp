/// @file app_main.cpp
/// @brief How fast data moves to a Bristlemouth neighbour and back, with
///        standard BCMP echo (ping) messages, so the other end needs no
///        special firmware (a Spotter, a mote, another bm_sbc).
///
/// Waits for the first neighbour, then for each payload size keeps a fixed
/// number of echo requests in flight (1, 2, 4, 8) and counts the replies that
/// come back with the right bytes. Closed loop: a slow neighbour slows us down
/// instead of being flooded. A size stops at the first window losing > 1 %.
/// Ends with one longer run at the fastest setting that lost nothing.
///
/// Environment: ECHO_STEP_S (5), ECHO_FINAL_S (30), ECHO_SIZES ("64,512,1024,1400"),
///              ECHO_WINDOWS ("1,2,4,8"), ECHO_NODE (hex id; default first neighbour).
/// Lines to read: "ECHO step ..." / "ECHO final ..." / "ECHO done"; "ECHO lost_at_s=..." = when the unanswered messages of
/// the run before it were sent, in seconds from its start (the first 400).
/// Rates are echo payload bits per second in ONE direction; the same amount
/// flows the other way at the same time.

#include <cinttypes>
#include <chrono>
#include <condition_variable>
#include <cstdlib>
#include <cstring>
#include <ctime>
#include <mutex>
#include <string>
#include <vector>

#include "bm_log.h"
extern "C" {
#include "util.h" // multicast_global_addr; first, see apps/multinode
#include "bcmp.h"
#include "device.h"
#include "packet.h"
}
#include "messages/neighbors.h"

static constexpr double k_reply_timeout_s = 0.5;
static constexpr uint16_t k_id = 0x5EED;

struct Slot {
  bool busy;
  uint16_t seq;
  double sent;
};
struct Result {
  size_t size = 0;
  int window = 0;
  uint32_t sent = 0, ok = 0, lost = 0, corrupt = 0, late = 0, tx_err = 0;
  double secs = 0, rtt_sum = 0, rtt_max = 0;
  std::vector<double> lost_at;
  double mbps() const { return secs > 0 ? ok * size * 8 / secs / 1e6 : 0; }
  double loss_pct() const { return sent ? 100.0 * (sent - ok) / sent : 100; }
};

static std::mutex s_mu;
static std::condition_variable s_cv;
static std::vector<Slot> s_slots;
static Result s_r;
static uint64_t s_target = 0;
static bool s_target_up = false;
static uint16_t s_seq = 0;

static double now_s() {
  struct timespec ts;
  clock_gettime(CLOCK_MONOTONIC, &ts);
  return ts.tv_sec + ts.tv_nsec / 1e9;
}

static uint8_t pattern(uint16_t seq, size_t i) { return (uint8_t)(seq * 31 + i * 7); }

static void on_neighbor(bool up, BcmpNeighbor *n) {
  std::lock_guard<std::mutex> l(s_mu);
  bm_log_info("NEIGHBOR_%s node=%016" PRIx64 " port=%u", up ? "UP" : "DOWN",
              n->node_id, (unsigned)n->port);
  if (s_target == 0 && up) {
    s_target = n->node_id;
  }
  if (n->node_id == s_target) {
    s_target_up = up;
  }
  s_cv.notify_all();
}

static BmErr on_reply(BcmpProcessData d) {
  auto *r = (BcmpEchoReply *)d.payload;
  if (!r || d.size < sizeof(*r) || d.size < sizeof(*r) + r->payload_len || r->id != k_id) {
    return BmOK;
  }
  const double t = now_s();
  std::lock_guard<std::mutex> l(s_mu);
  if (r->node_id != s_target) {
    return BmOK;
  }
  for (auto &s : s_slots) {
    if (!s.busy || s.seq != r->seq_num) {
      continue;
    }
    s.busy = false;
    bool good = r->payload_len == s_r.size;
    for (size_t i = 0; good && i < s_r.size; i++) {
      good = r->payload[i] == pattern(s.seq, i);
    }
    if (good) {
      s_r.ok++;
      s_r.rtt_sum += t - s.sent;
      s_r.rtt_max = t - s.sent > s_r.rtt_max ? t - s.sent : s_r.rtt_max;
    } else {
      s_r.corrupt++;
    }
    s_cv.notify_all();
    return BmOK;
  }
  s_r.late++; // answered after its timeout, or twice
  return BmOK;
}

static bool send_one(uint16_t seq, size_t size) {
  std::vector<uint8_t> buf(sizeof(BcmpEchoRequest) + size);
  auto *q = (BcmpEchoRequest *)buf.data();
  q->target_node_id = s_target;
  q->id = k_id;
  q->seq_num = seq;
  q->payload_len = (uint16_t)size;
  for (size_t i = 0; i < size; i++) {
    q->payload[i] = pattern(seq, i);
  }
  return bcmp_tx(&multicast_global_addr, BcmpEchoRequestMessage, buf.data(),
                 (uint16_t)buf.size(), 0, packet_null_cb()) == BmOK;
}

static Result run(size_t size, int window, double secs, const char *what) {
  std::unique_lock<std::mutex> l(s_mu);
  s_slots.assign(window, Slot{false, 0, 0});
  s_r = Result();
  s_r.size = size;
  s_r.window = window;
  const double t0 = now_s();
  double last_tx = t0;
  for (;;) {
    const double t = now_s();
    const bool sending = t - t0 < secs && s_target_up;
    bool busy = false;
    for (auto &s : s_slots) {
      if (s.busy && t - s.sent > k_reply_timeout_s) {
        s.busy = false;
        s_r.lost++;
        if (s_r.lost_at.size() < 400) {
          s_r.lost_at.push_back(s.sent - t0);
        }
      }
      if (!s.busy && sending) {
        s.busy = true;
        s.seq = s_seq++;
        s.sent = last_tx = now_s();
        const uint16_t seq = s.seq;
        s_r.sent++;
        l.unlock(); // the reply can arrive before bcmp_tx returns
        const bool ok = send_one(seq, size);
        l.lock();
        if (!ok) {
          s_r.tx_err++;
        }
      }
      busy |= s.busy;
    }
    if (!sending && !busy) {
      break;
    }
    s_cv.wait_for(l, std::chrono::milliseconds(20));
  }
  s_r.secs = (last_tx > t0 ? last_tx : now_s()) - t0;
  Result r = s_r;
  l.unlock();
  bm_log_info("ECHO %s size=%zu window=%d mbps=%.3f msgs_per_s=%.1f sent=%u ok=%u "
              "timeout=%u corrupt=%u late=%u tx_err=%u rtt_avg_ms=%.2f rtt_max_ms=%.2f",
              what, r.size, r.window, r.mbps(), r.ok / (r.secs > 0 ? r.secs : 1),
              r.sent, r.ok, r.lost, r.corrupt, r.late, r.tx_err,
              r.ok ? 1000 * r.rtt_sum / r.ok : 0, 1000 * r.rtt_max);
  for (size_t i = 0; i < r.lost_at.size(); i += 20) { // 20 per line: a log line has a limited length
    std::string t;
    for (size_t j = i; j < i + 20 && j < r.lost_at.size(); j++) {
      char v[24];
      snprintf(v, sizeof(v), "%s%.4f", j > i ? "," : "", r.lost_at[j]);
      t += v;
    }
    bm_log_info("ECHO lost_at_s=%s", t.c_str());
  }
  return r;
}

static double env_num(const char *k, double d) {
  const char *v = getenv(k);
  return v && *v ? atof(v) : d;
}

static std::vector<int> env_list(const char *k, const char *d) {
  const char *v = getenv(k);
  std::vector<int> out;
  for (const char *p = v && *v ? v : d; *p;) {
    char *e;
    const long n = strtol(p, &e, 10);
    if (e == p) {
      break;
    }
    out.push_back((int)n);
    p = *e == ',' ? e + 1 : e;
  }
  return out;
}

void setup(void) {
  if (const char *v = getenv("ECHO_NODE")) {
    s_target = strtoull(v, nullptr, 16);
  }
  BcmpPacketCfg cfg = {false, false, on_reply};
  packet_remove(BcmpEchoReplyMessage); // our counter in place of ping.c's print
  if (packet_add(&cfg, BcmpEchoReplyMessage) != BmOK) {
    bm_log_error("ECHO cannot take over echo replies");
  }
  bcmp_neighbor_register_discovery_callback(on_neighbor);
  bm_log_info("ECHO waiting for a neighbour");
}

void loop(void) {
  static bool done = false;
  if (done) {
    return;
  }
  {
    std::unique_lock<std::mutex> l(s_mu);
    if (!s_cv.wait_for(l, std::chrono::seconds(1), [] { return s_target_up; })) {
      return;
    }
    bm_log_info("ECHO target node=%016" PRIx64, s_target);
  }
  done = true;
  const double step = env_num("ECHO_STEP_S", 5), fin = env_num("ECHO_FINAL_S", 30);
  Result best;
  for (int size : env_list("ECHO_SIZES", "64,512,1024,1400")) {
    for (int w : env_list("ECHO_WINDOWS", "1,2,4,8")) {
      if (size < 1 || size > 1400 || w < 1 || w > 64) {
        bm_log_error("ECHO skipped size=%d window=%d (1..1400, 1..64)", size, w);
        continue;
      }
      const Result r = run((size_t)size, w, step, "step");
      if (r.ok == r.sent && r.mbps() > best.mbps()) {
        best = r;
      }
      if (r.loss_pct() > 1) {
        break;
      }
    }
  }
  if (best.ok) {
    run(best.size, best.window, fin, "final");
  } else {
    bm_log_error("ECHO no setting without loss");
  }
  bm_log_info("ECHO done");
}
