#!/usr/bin/env bash
# bm/build.sh: fetch Sofar's bm_sbc at a pinned commit, add the ADIN2111
# transport from bm/src, apply bm/patches, and build all apps.
#
# Usage: bm/build.sh [work-dir]     (default /tmp/bm_sbc_build)
# Result: <work-dir>/bm_sbc/build/all/bm_sbc_{multinode,gateway,example,ipc_test}
# Needs: git, cmake >= 3.29, ninja or make, a C/C++ compiler.
set -euo pipefail

BM_SBC_URL=https://github.com/bristlemouth/bm_sbc.git
BM_SBC_PIN=49bb06c                                   # Sep 23 2026; bm_core f06b3b4
HERE="$(cd "$(dirname "$0")" && pwd)"
WORK="${1:-/tmp/bm_sbc_build}"
SRC="$WORK/bm_sbc"

need() { command -v "$1" >/dev/null || { echo "Missing $1. $2"; exit 1; }; }
need git ""
need cmake "Install cmake >= 3.29 (pip install cmake on Raspberry Pi OS bookworm)."
ver=$(cmake --version | awk 'NR==1{print $3}')
if [[ "$(printf '%s\n3.29\n' "$ver" | sort -V | head -1)" != "3.29" ]]; then
  echo "cmake $ver is too old: bm_core needs 3.29 (pip install --user cmake)"; exit 1
fi

if [[ ! -d "$SRC/.git" ]]; then
  mkdir -p "$WORK"
  git clone -q "$BM_SBC_URL" "$SRC"
fi
cd "$SRC"
if [[ -n "$(git status --porcelain --ignore-submodules=none)" ]]; then
  echo "Resetting local changes in $SRC"
  git reset -q --hard
  git clean -qfd -e build
  git submodule foreach -q --recursive git reset -q --hard
fi
git fetch -q origin
git checkout -q "$BM_SBC_PIN"
git submodule update -q --init --recursive

mkdir -p src/transports/adin_netdev
cp "$HERE/src/adin_netdev_device.h" "$HERE/src/adin_netdev_device.cpp" src/transports/adin_netdev/
# Test apps (bm/tests/apps/<name>/app_main.cpp) are built with the rest as bm_sbc_<name>
for d in "$HERE"/tests/apps/*/; do
  mkdir -p "apps/$(basename "$d")"
  cp "$d"*.cpp "apps/$(basename "$d")/"
done
for p in "$HERE"/patches/*.patch; do
  echo "apply $(basename "$p")"
  git apply --whitespace=nowarn "$p"
done

cmake --preset all >/dev/null
cmake --build --preset all -j"$(nproc)"
ctest --test-dir build/all --output-on-failure | tail -2
echo "Built: $SRC/build/all/bm_sbc_multinode (and gateway, example, ipc_test)"
