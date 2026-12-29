/// @file app_main.cpp
/// @brief Stream a file, or a numbered test pattern, onto a Spotter's SD card
///        with standard spotter/fprintf publications (append to a file).
///
/// Path: Pi, BM bus, the Spotter's bridge, its UART (1 Mbaud in Sofar's
/// bm_protocol ncp_uart.cpp, 16 messages of queue, no back-pressure), Spotter
/// mainboard, SD card. Nothing on that path acknowledges a message, so this
/// app sends at a FIXED rate and says only what it sent. What arrived is the
/// file's size (and contents) on the card.
///
/// Environment: SD_NAME (needed, file name on the card, < 64 chars),
///   SD_FILE (local file to send) or SD_BYTES (size of a test pattern),
///   SD_KBPS (kB/s of file data, default 20), SD_CHUNK (default 1300, max 1350).
/// Pattern: each chunk starts with "#%010u " (its number), then bytes 0..255
/// repeating, so a lost chunk can be named afterwards.
/// Lines to read: "SD start", "SD progress", "SD done", "SD FAILED".

#include <chrono>
#include <cinttypes>
#include <condition_variable>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <mutex>
#include <thread>
#include <vector>

#include "bm_log.h"
extern "C" {
#include "util.h"
#include "device.h"
}
#include "bm_common_pub_sub.h"
#include "messages/neighbors.h"
#include "pubsub.h"

using Clock = std::chrono::steady_clock;
static constexpr const char *k_topic = "spotter/fprintf";
static std::mutex s_mu;
static std::condition_variable s_cv;
static bool s_up = false;

static void on_neighbor(bool up, BcmpNeighbor *n) {
  std::lock_guard<std::mutex> l(s_mu);
  bm_log_info("NEIGHBOR_%s node=%016" PRIx64, up ? "UP" : "DOWN", n->node_id);
  s_up = up;
  s_cv.notify_all();
}

static double env_num(const char *k, double d) {
  const char *v = getenv(k);
  return v && *v ? atof(v) : d;
}

/// Next chunk into out; false at the end.
static bool next_chunk(FILE *f, uint64_t total, uint64_t done, uint32_t seq,
                       size_t chunk, std::vector<uint8_t> &out) {
  if (f) {
    out.resize(chunk);
    out.resize(fread(out.data(), 1, chunk, f));
    return !out.empty();
  }
  if (done >= total) {
    return false;
  }
  out.resize(total - done < chunk ? total - done : chunk);
  char head[16];
  const size_t n = (size_t)snprintf(head, sizeof(head), "#%010u ", seq);
  for (size_t i = 0; i < out.size(); i++) {
    out[i] = i < n ? (uint8_t)head[i] : (uint8_t)(i - n);
  }
  return true;
}

static void stream() {
  const char *name = getenv("SD_NAME"), *path = getenv("SD_FILE");
  const double kbps = env_num("SD_KBPS", 20);
  const size_t chunk = (size_t)env_num("SD_CHUNK", 1300);
  const uint64_t total = (uint64_t)env_num("SD_BYTES", 0);
  if (!name || !*name || strlen(name) >= 64 || chunk < 16 || chunk > 1350 ||
      kbps <= 0 || (!path && !total)) {
    bm_log_error("SD FAILED: need SD_NAME, SD_FILE or SD_BYTES, SD_CHUNK 16..1350, SD_KBPS > 0");
    return;
  }
  FILE *f = path ? fopen(path, "rb") : nullptr;
  if (path && !f) {
    bm_log_error("SD FAILED: can't open %s", path);
    return;
  }
  const size_t nlen = strlen(name);
  std::vector<uint8_t> data, msg;
  uint64_t sent = 0;
  uint32_t seq = 0, errors = 0;
  bm_log_info("SD start name=%s chunk=%zu rate_kBps=%.1f source=%s", name, chunk,
              kbps, path ? path : "pattern");
  const auto t0 = Clock::now();
  auto next_log = t0 + std::chrono::seconds(10);
  auto secs = [&] { return std::chrono::duration<double>(Clock::now() - t0).count(); };
  while (next_chunk(f, total, sent, seq, chunk, data)) {
    {
      std::lock_guard<std::mutex> l(s_mu);
      if (!s_up) {
        bm_log_error("SD FAILED: neighbour lost after %" PRIu64 " bytes", sent);
        break;
      }
    }
    msg.assign(sizeof(bm_print_publication_t) + nlen + data.size(), 0);
    auto *p = (bm_print_publication_t *)msg.data();
    p->target_node_id = 0; // whoever listens: the Spotter's bridge
    p->fname_len = (uint16_t)nlen;
    p->data_len = (uint16_t)data.size();
    p->print_time = 0;
    memcpy(p->fnameAndData, name, nlen);
    memcpy(p->fnameAndData + nlen, data.data(), data.size());
    if (bm_pub(k_topic, msg.data(), (uint16_t)msg.size(), 1,
               BM_COMMON_PUB_SUB_VERSION) != BmOK) {
      errors++;
    }
    sent += data.size();
    seq++;
    if (Clock::now() >= next_log) {
      bm_log_info("SD progress bytes=%" PRIu64 " kBps=%.1f", sent, sent / 1e3 / secs());
      next_log += std::chrono::seconds(10);
    }
    // Paced from the start time: a late wake-up is caught up, the average stays at SD_KBPS
    std::this_thread::sleep_until(
        t0 + std::chrono::duration_cast<Clock::duration>(std::chrono::duration<double>(sent / 1e3 / kbps)));
  }
  if (f) {
    fclose(f);
  }
  bm_log_info("SD done name=%s bytes=%" PRIu64 " chunks=%u send_errors=%u secs=%.2f kBps=%.1f",
              name, sent, seq, errors, secs(), sent / 1e3 / secs());
}

void setup(void) {
  bcmp_neighbor_register_discovery_callback(on_neighbor);
  bm_log_info("SD waiting for a neighbour");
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
  std::this_thread::sleep_for(std::chrono::seconds(1));
  stream();
}
