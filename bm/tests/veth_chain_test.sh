#!/usr/bin/env bash
# bm/tests/veth_chain_test.sh: three bm_sbc nodes over Linux veth links, through
# the adin_netdev transport (the same code path as the ADIN2111's netdevs).
#
#   A [a1] ---- [b1] B [b2] ---- [c1] C
#                    |
#                    D   (local process on B's host, Unix socket, port 3)
#
# B uses two interfaces, like a shield with BM1 and BM2 cabled; A and C are leaves.
# Checks: neighbour discovery on each link, a multicast ping and a publish from
# A reaching C through B (bm_core forwards in software), and link down/up on
# one link when its carrier drops, the link deleted and created again (a driver
# rebind: the socket must follow the new interface), and L2's port and power
# controls on a fifth node (E, test app bm_sbc_adin_portctl).
#
# Needs root (veth + raw sockets) and iproute2. No hardware.
# Usage: sudo bm/tests/veth_chain_test.sh [path/to/bm_sbc_multinode]

trap '' HUP INT
set -euo pipefail

BIN="${1:-/tmp/bm_sbc_build/bm_sbc/build/all/bm_sbc_multinode}"
PORTCTL="$(dirname "$BIN")/bm_sbc_adin_portctl"
[[ -x "$BIN" ]] || { echo "Binary not found: $BIN (build with bm/build.sh)"; exit 1; }
[[ $(id -u) -eq 0 ]] || { echo "Run as root: veth links and raw sockets"; exit 1; }
command -v ip >/dev/null || { echo "Needs iproute2 (ip)"; exit 1; }

WORK=$(mktemp -d /tmp/bm_adin_veth_XXXXXX)
PASS=0; FAIL=0; PIDS=()
A=0000000000000a01; B=0000000000000b02; C=0000000000000c03; D=0000000000000d04
E=0000000000000e05; F=0000000000000f06

check() { # desc file fixed-string
  if grep -qF "$3" "$2" 2>/dev/null; then echo "  PASS: $1"; PASS=$((PASS+1))
  else echo "  FAIL: $1 (no '$3' in $2)"; FAIL=$((FAIL+1)); fi
}

link() { # x y: veth pair x<->y, no kernel IPv6, up
  ip link add "$1" type veth peer name "$2"
  for i in "$1" "$2"; do
    f="/proc/sys/net/ipv6/conf/$i/disable_ipv6"
    [[ -e "$f" ]] && echo 1 >"$f"   # absent when the kernel has no IPv6
    ip link set "$i" up
  done
}

cleanup() {
  for p in "${PIDS[@]}"; do kill "$p" 2>/dev/null || true; done
  wait 2>/dev/null || true
  ip link del a1 2>/dev/null || true
  ip link del b2 2>/dev/null || true
  ip link del e1 2>/dev/null || true
  echo "  Logs in: $WORK"
}
trap cleanup EXIT

start() { # name id socket-dir-of [args...]   (BIN_OVERRIDE picks another binary)
  local n="$1" id="$2" sd="$WORK/sock_$3"; shift 3
  mkdir -p "$sd" "$WORK/cfg_$n"
  env BM_SBC_LOG_STDOUT=1 BM_SBC_LOG_LEVEL=debug "${BIN_OVERRIDE:-$BIN}" --log-dir "$WORK/logs_$n" \
    --node-id "0x$id" --socket-dir "$sd" --cfg-dir "$WORK/cfg_$n" \
    "$@" >"$WORK/$n.log" 2>&1 &
  PIDS+=($!)
}

echo "=== veth links: a1-b1, b2-c1 ==="
ip link del a1 2>/dev/null || true; ip link del b2 2>/dev/null || true
link a1 b1
link b2 c1
echo "=== Start A (a1), B (b1,b2 + local peer D), C (c1), D; wait 15 s ==="
start A $A A --adin a1
start B $B B --adin b1,b2 --peer 0x$D
start C $C C --adin c1
start D $D B --peer 0x$B
sleep 15

LA="$WORK/A.log"; LB="$WORK/B.log"; LC="$WORK/C.log"; LD="$WORK/D.log"
check "A stack up"                 "$LA" "stack initialized"
check "B stack up"                 "$LB" "stack initialized"
check "C stack up"                 "$LC" "stack initialized"
check "B: b1 is port 1"            "$LB" "adin: b1 = BM port 1"
check "B: b2 is port 2"            "$LB" "adin: b2 = BM port 2"
check "A found B"                  "$LA" "NEIGHBOR_UP node=$B"
check "B found A on port 1"        "$LB" "NEIGHBOR_UP node=$A port=1"
check "B found C on port 2"        "$LB" "NEIGHBOR_UP node=$C port=2"
check "C found B"                  "$LC" "NEIGHBOR_UP node=$B"
check "B found D on port 3"        "$LB" "NEIGHBOR_UP node=$D port=3"
check "D found B"                  "$LD" "NEIGHBOR_UP node=$B"
check "A: ping reply from B"       "$LA" "from $B bcmp_seq="
check "A: ping reply from C via B" "$LA" "from $C bcmp_seq="
check "C: ping reply from A via B" "$LC" "from $A bcmp_seq="
check "C got A's publish via B"    "$LC" "PUBSUB_RX from=$A"
check "A got C's publish via B"    "$LA" "PUBSUB_RX from=$C"
check "A: ping reply from D via B" "$LA" "from $D bcmp_seq="
check "D: ping reply from C via B" "$LD" "from $C bcmp_seq="

echo "=== Drop the b2-c1 link, then restore it ==="
ip link set c1 down; sleep 3
check "B saw carrier down on b2"   "$LB" "adin: b2 (port 2) carrier down"
check "B: L2 port 2 down"          "$LB" "Network Device Port 2: down"
ip link set c1 up; sleep 8
check "B saw carrier up on b2"     "$LB" "adin: b2 (port 2) carrier up"
grep -c "Network Device Port 2: up" "$LB" | awk '{exit !($1>=2)}' \
  && { echo "  PASS: B: L2 port 2 up again"; PASS=$((PASS+1)); } \
  || { echo "  FAIL: B: L2 port 2 up again"; FAIL=$((FAIL+1)); }
for n in A B C D; do
  if grep -q "kernel IPv6 on\|send failed" "$WORK/$n.log"; then
    echo "  FAIL: $n logged a host warning or send failure"; FAIL=$((FAIL+1))
  fi
done

echo "=== Delete the b2-c1 link for 30 s, create it again (new interface index) ==="
ip link del b2
sleep 30
check "B lost C (heartbeats stopped)"   "$LB" "NEIGHBOR_DOWN node=$C"
link b2 c1
sleep 25
check "B rebound its socket to b2"      "$LB" "adin: b2 came back"
check "C rebound its socket to c1"      "$LC" "adin: c1 came back"
if awk -v c="NEIGHBOR_UP node=$C" '/adin: b2 came back/{r=1} r && index($0,c){f=1} END{exit !f}' "$LB"; then
  echo "  PASS: B found C again through the new b2"; PASS=$((PASS+1))
else
  echo "  FAIL: B found C again through the new b2"; FAIL=$((FAIL+1))
fi

echo "=== Port and power controls: E (adin_portctl, e1) -- F (multinode, f1) ==="
if [[ -x "$PORTCTL" ]]; then
  link e1 f1
  start F $F F --adin f1
  BIN_OVERRIDE="$PORTCTL" start E $E E --adin e1
  sleep 18
  LE="$WORK/E.log"
  check "E: port 1 down after disable_port"  "$LE" "PORTCTL after_disable port1=0"
  check "E: port 1 up after enable_port"     "$LE" "PORTCTL after_enable port1=1"
  check "E: port 1 down after power off"     "$LE" "PORTCTL after_power_off port1=0"
  check "E: port 1 up after power on"        "$LE" "PORTCTL after_power_on port1=1"
  check "E: ping reply from F after power on" "$LE" "from $F bcmp_seq="
else
  echo "  FAIL: $PORTCTL not built (bm/build.sh builds it)"; FAIL=$((FAIL+1))
fi

echo "=== Results: $PASS passed, $FAIL failed ==="
[[ $FAIL -eq 0 ]]
