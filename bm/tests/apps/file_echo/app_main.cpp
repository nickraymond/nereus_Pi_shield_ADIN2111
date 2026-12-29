/// @file app_main.cpp
/// @brief Send a real file over the Bristlemouth bus and rebuild it from what
///        comes back: each piece goes to the neighbour as a BCMP echo request
///        and returns in the reply. Lost or damaged pieces are sent again.
///        Shows what the bus carries, with any neighbour (Spotter, mote).
///
/// Environment: FE_FILE (file to send), FE_OUT (rebuilt file), FE_WINDOW (8),
///   FE_SIZE (1400 bytes of data per piece). Compare the files afterwards.
/// Lines to read: "FE start", "FE done", "FE FAILED".
/// The rate is file bits per second in one direction, resends included in the
/// time; the same amount flows back at the same time.

#include <chrono>
#include <cinttypes>
#include <condition_variable>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <mutex>
#include <vector>

#include "bm_log.h"
extern "C" {
#include "util.h" // multicast_global_addr; first, see apps/multinode
#include "bcmp.h"
#include "device.h"
#include "packet.h"
}
#include "messages/neighbors.h"

using Clock = std::chrono::steady_clock;
static constexpr uint16_t k_id = 0xF11E;
static constexpr double k_timeout_s = 0.1; // about 10 round trips at window 8
static constexpr uint32_t k_max_resends_in_a_row = 200;

struct Slot {
  bool busy = false;
  uint32_t piece = 0;
  uint16_t seq = 0;
  Clock::time_point sent;
};

static std::mutex s_mu;
static std::condition_variable s_cv;
static std::vector<Slot> s_slots;
static std::vector<uint8_t> s_in, s_out;
static std::vector<bool> s_have;
static size_t s_size = 1400;
static uint32_t s_got = 0, s_damaged = 0, s_streak = 0;
static uint64_t s_target = 0;
static bool s_up = false;

static size_t piece_len(uint32_t i) {
  const size_t off = (size_t)i * s_size;
  return s_in.size() - off < s_size ? s_in.size() - off : s_size;
}

static void on_neighbor(bool up, BcmpNeighbor *n) {
  std::lock_guard<std::mutex> l(s_mu);
  bm_log_info("NEIGHBOR_%s node=%016" PRIx64, up ? "UP" : "DOWN", n->node_id);
  if (!s_target && up) {
    s_target = n->node_id;
  }
  if (n->node_id == s_target) {
    s_up = up;
  }
  s_cv.notify_all();
}

static BmErr on_reply(BcmpProcessData d) {
  auto *r = (BcmpEchoReply *)d.payload;
  if (!r || d.size < sizeof(*r) + sizeof(uint32_t) || d.size < sizeof(*r) + r->payload_len || r->id != k_id) {
    return BmOK;
  }
  std::lock_guard<std::mutex> l(s_mu);
  if (r->node_id != s_target) {
    return BmOK;
  }
  for (auto &s : s_slots) {
    if (!s.busy || s.seq != r->seq_num) {
      continue;
    }
    uint32_t piece;
    memcpy(&piece, r->payload, sizeof(piece));
    // The piece number travels with the data; BCMP's checksum covers both
    if (r->payload_len == piece_len(s.piece) + sizeof(piece) && piece == s.piece) {
      memcpy(&s_out[(size_t)piece * s_size], r->payload + sizeof(piece), piece_len(piece));
      s_got += !s_have[piece];
      s_have[piece] = true;
      s_streak = 0;
      s.busy = false;
    } else {
      s_damaged++;
      s.sent = {}; // resend at once
    }
    s_cv.notify_all();
    break;
  }
  return BmOK;
}

static bool send_piece(uint32_t piece, uint16_t seq) {
  const size_t n = piece_len(piece);
  std::vector<uint8_t> buf(sizeof(BcmpEchoRequest) + sizeof(piece) + n);
  auto *q = (BcmpEchoRequest *)buf.data();
  q->target_node_id = s_target;
  q->id = k_id;
  q->seq_num = seq;
  q->payload_len = (uint16_t)(sizeof(piece) + n);
  memcpy(q->payload, &piece, sizeof(piece));
  memcpy(q->payload + sizeof(piece), &s_in[(size_t)piece * s_size], n);
  return bcmp_tx(&multicast_global_addr, BcmpEchoRequestMessage, buf.data(),
                 (uint16_t)buf.size(), 0, packet_null_cb()) == BmOK;
}

static void transfer() {
  const char *in = getenv("FE_FILE"), *out = getenv("FE_OUT");
  const int window = getenv("FE_WINDOW") ? atoi(getenv("FE_WINDOW")) : 8;
  s_size = getenv("FE_SIZE") ? (size_t)atoi(getenv("FE_SIZE")) : 1400;
  FILE *f = in ? fopen(in, "rb") : nullptr;
  if (!f || !out || window < 1 || window > 64 || s_size < 1 || s_size > 1400) {
    bm_log_error("FE FAILED: need FE_FILE (readable), FE_OUT, FE_WINDOW 1..64, FE_SIZE 1..1400");
    return;
  }
  uint8_t tmp[65536];
  for (size_t n; (n = fread(tmp, 1, sizeof(tmp), f)) > 0;) {
    s_in.insert(s_in.end(), tmp, tmp + n);
  }
  fclose(f);
  if (s_in.empty()) {
    bm_log_error("FE FAILED: %s is empty", in);
    return;
  }
  std::unique_lock<std::mutex> l(s_mu);
  const uint32_t pieces = (uint32_t)((s_in.size() + s_size - 1) / s_size);
  s_out.assign(s_in.size(), 0);
  s_have.assign(pieces, false);
  s_slots.assign(window, Slot());
  uint32_t next = 0, resends = 0;
  uint16_t seq = 0;
  bool failed = false;
  bm_log_info("FE start file=%s bytes=%zu pieces=%u window=%d", in, s_in.size(), pieces, window);
  const auto t0 = Clock::now();
  while (s_got < pieces) {
    if (!s_up || s_streak > k_max_resends_in_a_row) {
      failed = true;
      break;
    }
    for (auto &s : s_slots) {
      const auto now = Clock::now();
      const bool stale = s.busy && std::chrono::duration<double>(now - s.sent).count() > k_timeout_s;
      if (stale) {
        resends++;
        s_streak++;
      } else if (!s.busy && next < pieces) {
        s.piece = next++;
        s.busy = true;
      } else {
        continue;
      }
      s.seq = seq++; // a resend has a new number: a late first reply is ignored
      s.sent = now;
      const uint32_t piece = s.piece;
      const uint16_t q = s.seq;
      l.unlock(); // the reply can arrive before bcmp_tx returns
      send_piece(piece, q);
      l.lock();
    }
    if (s_got < pieces) {
      s_cv.wait_for(l, std::chrono::milliseconds(5));
    }
  }
  const double secs = std::chrono::duration<double>(Clock::now() - t0).count();
  f = failed ? nullptr : fopen(out, "wb");
  if (f) {
    failed = fwrite(s_out.data(), 1, s_out.size(), f) != s_out.size();
    failed |= fclose(f) != 0;
  } else {
    failed = true;
  }
  if (failed) {
    bm_log_error("FE FAILED: got %u of %u pieces in %.1f s, or can't write %s", s_got, pieces, secs, out);
    return;
  }
  bm_log_info("FE done bytes=%zu secs=%.2f mbps=%.3f kBps=%.1f resends=%u damaged=%u identical=%s",
              s_out.size(), secs, s_out.size() * 8 / secs / 1e6, s_out.size() / secs / 1e3,
              resends, s_damaged, s_in == s_out ? "yes" : "NO");
}

void setup(void) {
  BcmpPacketCfg cfg = {false, false, on_reply};
  packet_remove(BcmpEchoReplyMessage); // ours in place of ping.c's print
  if (packet_add(&cfg, BcmpEchoReplyMessage) != BmOK) {
    bm_log_error("FE FAILED: cannot take over echo replies");
  }
  bcmp_neighbor_register_discovery_callback(on_neighbor);
  bm_log_info("FE waiting for a neighbour");
}

void loop(void) {
  static bool done = false;
  if (done) {
    return;
  }
  {
    std::unique_lock<std::mutex> l(s_mu);
    if (!s_cv.wait_for(l, std::chrono::seconds(1), [] { return s_up; })) {
      return;
    }
  }
  done = true;
  transfer();
}
