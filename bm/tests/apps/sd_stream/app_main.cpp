/// @file app_main.cpp
/// @brief Stream a file, or a numbered test pattern, through a Spotter: onto its
///        SD card (spotter/fprintf, append) or out of its USB console (spotter/printf).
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
///   SD_CONSOLE=1: print to the Spotter's USB console instead (spotter/printf, SD_NAME not used), as text lines
///   "@V<whole file's CRC-32, 8 hex><piece, 6 hex><base64>*<piece's CRC-32, 8 hex>@" that bm/console_file.py puts back
///   together from the console log; "SD start" prints the id (pieces:bytes:CRC-32) it needs.
///   SD_FROM / SD_LIST ("3,17,...") send again from a piece on, or only those pieces, with the same SD_CHUNK.
/// Pattern: each chunk starts with "#%010u " (its number), then bytes 0..255
/// repeating, so a lost chunk can be named afterwards.
/// Lines to read: "SD start", "SD progress", then either "SD done" or "SD FAILED".

#include <algorithm>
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

static uint32_t crc32(const uint8_t *p, size_t n, uint32_t before = 0) { // as zlib.crc32
  uint32_t c = ~before;
  while (n--) {
    c ^= *p++;
    for (int k = 0; k < 8; k++) {
      c = c & 1 ? (c >> 1) ^ 0xEDB88320u : c >> 1;
    }
  }
  return ~c;
}

/// One console line for a piece of the file.
static std::vector<uint8_t> console_line(uint32_t file_crc, uint32_t seq, const std::vector<uint8_t> &d) {
  static const char k[] = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
  char t[24];
  snprintf(t, sizeof(t), "@V%08x%06x", file_crc, seq & 0xFFFFFF);
  std::vector<uint8_t> o(t, t + 16);
  for (size_t i = 0; i < d.size(); i += 3) {
    const size_t left = d.size() - i;
    const uint32_t v = d[i] << 16 | (left > 1 ? d[i + 1] << 8 : 0) | (left > 2 ? d[i + 2] : 0);
    o.push_back(k[v >> 18]);
    o.push_back(k[v >> 12 & 63]);
    o.push_back(left > 1 ? k[v >> 6 & 63] : '=');
    o.push_back(left > 2 ? k[v & 63] : '=');
  }
  snprintf(t, sizeof(t), "*%08x@", crc32(d.data(), d.size()));
  o.insert(o.end(), t, t + 10);
  return o;
}

static void stream() {
  const bool console = env_num("SD_CONSOLE", 0) != 0;
  const char *name = console ? "" : getenv("SD_NAME"), *path = getenv("SD_FILE");
  std::vector<uint32_t> only; // pieces to send again
  for (const char *p = getenv("SD_LIST"); p && *p;) {
    char *e;
    only.push_back((uint32_t)strtoul(p, &e, 10));
    p = *e == ',' ? e + 1 : e + strlen(e);
  }
  const uint32_t from = (uint32_t)env_num("SD_FROM", 0);
  const double kbps = env_num("SD_KBPS", 20);
  const size_t chunk = (size_t)env_num("SD_CHUNK", 1300);
  const uint64_t total = (uint64_t)env_num("SD_BYTES", 0);
  if (!name || (!console && !*name) || strlen(name) >= 64 || chunk < 16 || chunk > (console ? 990 : 1350) ||
      kbps <= 0 || (!path && !total)) {
    bm_log_error("SD FAILED: need SD_NAME, SD_FILE or SD_BYTES, SD_CHUNK 16..1350 (console 990), SD_KBPS > 0");
    return;
  }
  FILE *f = path ? fopen(path, "rb") : nullptr;
  if (path && !f) {
    bm_log_error("SD FAILED: can't open %s", path);
    return;
  }
  const size_t nlen = strlen(name);
  std::vector<uint8_t> data, msg;
  uint64_t sent = 0, pos = 0; // bytes sent now; place in the file
  uint32_t seq = 0, errors = 0, pieces = 0, file_crc = 0;
  for (; next_chunk(f, total, pos, pieces, chunk, data); pieces++) { // once through, for the file's id
    pos += data.size();
    file_crc = crc32(data.data(), data.size(), file_crc);
  }
  bm_log_info("SD start name=%s id=%u:%" PRIu64 ":%08x chunk=%zu rate_kBps=%.1f source=%s", name, pieces, pos,
              file_crc, chunk, kbps, path ? path : "pattern");
  pos = 0;
  if (f) {
    rewind(f);
  }
  bool failed = false;
  const auto t0 = Clock::now();
  auto next_log = t0 + std::chrono::seconds(10);
  auto secs = [&] { return std::chrono::duration<double>(Clock::now() - t0).count(); };
  while (next_chunk(f, total, pos, seq, chunk, data)) {
    pos += data.size();
    if (seq < from || (!only.empty() && std::find(only.begin(), only.end(), seq) == only.end())) {
      seq++;
      continue;
    }
    const size_t plain = data.size();
    if (console) {
      data = console_line(file_crc, seq, data);
    }
    {
      std::lock_guard<std::mutex> l(s_mu);
      if (!s_up) {
        bm_log_error("SD FAILED: neighbour lost after %" PRIu64 " bytes", sent);
        failed = true;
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
    if (bm_pub(console ? "spotter/printf" : k_topic, msg.data(), (uint16_t)msg.size(), 1,
               BM_COMMON_PUB_SUB_VERSION) != BmOK) {
      errors++;
    }
    sent += plain;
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
  if (failed) {
    return;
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
