// SPDX-License-Identifier: GPL-2.0-only
/*
 * Xiaomi Book S 12.4 (a51) SLPI Ambient Light Sensor (STK3A5X) feeder daemon.
 *
 * Subscribes to SLPI SSC "ambient_light" over QRTR (via spx::SscSensor),
 * solves the inverse TCS3430 golden calibration (via spx::LuxCalibration),
 * and writes live readings to a51_als_bridge's /sys/bus/iio/devices/.../set_reading
 * so GooglebookOS sensors.spx.so natively advertises SensorType::LIGHT for
 * Android Automatic Brightness.
 */
#include "spx-lux.h"
#include "a51-ssc.h"

#include <algorithm>
#include <array>
#include <cmath>
#include <cstdio>
#include <dirent.h>
#include <fstream>
#include <string>
#include <unistd.h>
#include <vector>

static std::string readFirstLine(const std::string& path) {
  std::ifstream in(path);
  std::string s;
  std::getline(in, s);
  return s;
}

static bool isScreenOn() {
  std::string br = readFirstLine("/sys/class/backlight/backlight/brightness");
  if (!br.empty()) {
    try {
      if (std::stoi(br) <= 0) return false;
    } catch (...) {}
  }
  std::string bp = readFirstLine("/sys/class/backlight/backlight/bl_power");
  if (!bp.empty()) {
    try {
      if (std::stoi(bp) != 0) return false;
    } catch (...) {}
  }
  return true;
}

static std::string findIioByName(const std::string& want) {
  DIR* d = opendir("/sys/bus/iio/devices");
  if (!d) return {};
  std::string found;
  while (auto* e = readdir(d)) {
    if (e->d_name[0] == '.') continue;
    std::string p = std::string("/sys/bus/iio/devices/") + e->d_name;
    if (readFirstLine(p + "/name") == want) {
      found = p;
      break;
    }
  }
  closedir(d);
  return found;
}

struct Reading {
  int x, y, z, ir, gain;
  double itime;
  float achieved;
};

static bool solveReading(spx::LuxCalibration& cal, float targetLux, Reading& out) {
  targetLux = std::clamp(targetLux, 0.5f, 120000.0f);
  struct Mode { int gain; int atime; };
  // Ordered from most sensitive (low lux) to least sensitive (bright sunlight)
  static constexpr Mode kModes[] = {
    {128, 255},
    {64,  255},
    {16,  255},
    {4,   255},
    {1,   255},
    {1,   63},
    {1,   15},
  };
  bool haveBest = false;
  float bestErr = 1e30f;
  for (const auto& m : kModes) {
    int lo = 1, hi = 60000;
    for (int iter = 0; iter < 18; iter++) {
      int mid = (lo + hi) / 2;
      std::array<int, 4> raw = {mid, mid, mid, mid / 10};
      float lux = 0.0f;
      if (!cal.convert(m.atime, m.gain, raw, lux)) {
        hi = mid - 1;
        continue;
      }
      float err = std::fabs(lux - targetLux);
      if (!haveBest || err < bestErr) {
        haveBest = true;
        bestErr = err;
        out = {raw[0], raw[1], raw[2], raw[3], m.gain, (m.atime + 1) * 0.00278, lux};
      }
      if (lux < targetLux) lo = mid + 1;
      else hi = mid - 1;
    }
    if (haveBest && bestErr <= std::max(0.5f, targetLux * 0.02f)) break;
  }
  return haveBest;
}

int main(int argc, char** argv) {
  setvbuf(stdout, nullptr, _IOLBF, 0);
  setvbuf(stderr, nullptr, _IOLBF, 0);
  const bool probeOnly = (argc > 1 && std::string(argv[1]) == "--probe");

  spx::LuxCalibration cal;
  const char* calPaths[] = {
    "/etc/spx-sensors/userspace/spx-tcs3430-golden.bin",
    "/vendor/etc/sensors/spx-tcs3430-golden.bin",
  };
  bool calOk = false;
  for (const char* p : calPaths) {
    if (cal.load(p)) {
      std::printf("A51_ALS: loaded calibration %s\n", p);
      calOk = true;
      break;
    }
  }
  if (!calOk && !probeOnly) {
    std::fprintf(stderr, "A51_ALS: failed to load spx-tcs3430-golden.bin\n");
    return 1;
  }

  std::string iioPath;
  if (!probeOnly) {
    for (int i = 0; i < 30; i++) {
      iioPath = findIioByName("spx-tcs3430");
      if (!iioPath.empty()) break;
      sleep(1);
    }
    if (iioPath.empty()) {
      std::fprintf(stderr, "A51_ALS: spx-tcs3430 IIO bridge not found\n");
      return 1;
    }
  }
  std::string setPath = iioPath + "/set_reading";
  if (!probeOnly) std::printf("A51_ALS: bridge=%s\n", setPath.c_str());

  spx::SscSensor ssc("ambient_light");
  int logged = 0;
  bool haveLast = false;
  float lastLux = -1.0f;
  std::vector<spx::SscSample> batch;

  while (true) {
    if (!probeOnly && !isScreenOn()) {
      if (ssc.isOpen()) {
        ssc.close(true);
        haveLast = false;
      }
      sleep(1);
      continue;
    }

    if (!ssc.isOpen()) {
      if (!ssc.open(2000)) {
        if (probeOnly) { std::fprintf(stderr, "A51_ALS: open ambient_light failed\n"); return 1; }
        sleep(2);
        continue;
      }
      if (!ssc.configure(1.0f, 0)) {
        std::fprintf(stderr, "A51_ALS: ambient_light rate config failed, retrying\n");
        ssc.close(true);
        if (probeOnly) return 1;
        sleep(2);
        continue;
      }
      ssc.configureOnChange();
      haveLast = false;
      std::printf("A51_ALS: subscribed to SLPI ambient_light (513@1Hz+514 nowakeup)\n");
    }

    int n = ssc.readBatch(batch, 1500);
    if (n < 0) {
      std::fprintf(stderr, "A51_ALS: readBatch error %d, reconnecting\n", n);
      ssc.close(true);
      haveLast = false;
      if (probeOnly) return 1;
      sleep(1);
      continue;
    }
    if (n == 0 || batch.empty()) {
      if (probeOnly) {
        static int emptyCount = 0;
        if (++emptyCount >= 10) { std::printf("A51_ALS: timeout waiting for sample\n"); return 0; }
      }
      continue;
    }

    float lux = batch.back().xyz[0];
    if (probeOnly) {
      std::printf("A51_ALS_PROBE: lux=%.2f raw=%.2f acc=%d\n",
                  batch.back().xyz[0], batch.back().xyz[1], batch.back().accuracy);
      if (++logged >= 3) return 0;
      continue;
    }
    if (!std::isfinite(lux) || lux < 0.0f) continue;

    // Skip solver and sysfs write when ambient light is stable within 3% (min 0.5 lux)
    if (haveLast && std::fabs(lux - lastLux) <= std::max(0.5f, lastLux * 0.03f)) {
      continue;
    }

    Reading r{};
    if (solveReading(cal, lux, r)) {
      std::ofstream out(setPath);
      if (out) {
        char buf[128];
        std::snprintf(buf, sizeof(buf), "%d %d %d %d %d %.5f\n",
                      r.x, r.y, r.z, r.ir, r.gain, r.itime);
        out << buf;
        lastLux = lux;
        haveLast = true;
      }
      if (logged < 10) {
        std::printf("A51_ALS: slpi_lux=%.2f -> raw=%d gain=%d itime=%.5f achieved=%.2f\n",
                    lux, r.x, r.gain, r.itime, r.achieved);
        logged++;
      }
    }
  }
  return 0;
}
