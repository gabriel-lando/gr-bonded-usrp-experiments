#!/usr/bin/env bash
#
# UDP throughput over the 802.11 link, one direction: wifi_tun_link.py on
# both machines joined by TUN interfaces (10.80.11.1 = Machine 1,
# 10.80.11.2 = Machine 2), udp_load.py offering each load in LOADS in turn.
# Prints one line per load:
#   RESULT radios=1 rate=20e6 enc=7 phy=fused load=30 goodput=… loss=… rx_fps=…
# At a load above the link's capacity the excess queues up in the flowgraph
# and is delivered after the sender stops; the goodput over that span is the
# capacity (the loss figure then means nothing). Each load uses its own UDP
# port, and the receiver waits for the queue to drain before the next one.
#
# Usage:
#   ./throughput_test.sh                      # 1 + 1 radios, 20 MHz, 64-QAM 3/4
#   RADIOS=2 RATE=80e6 TX_GAIN=0.9 LOADS="50 100 150" ./throughput_test.sh
# Env knobs (defaults in brackets):
#   RADIOS [1]  (TX_RADIOS / RX_RADIOS [RADIOS] set one end only)  RATE [20e6]  ENC [7]  LOADS ["10 20 30"] (Mb/s)  DUR [10] (s per load)
#   SIZE [1472] (UDP payload; 1472 = 1500 B IP packets, the 802.11 PHY limit)
#   TX_GAIN [0.8 up to 20 MHz, 0.9 above]  TX_AMP [0.3; 0.4 for 2 TX radios above 60 MHz]  RX_GAIN_DB [35; 22 for Machine 2's
#             strong radio as a 1-radio receiver]  FREQ [2.484e9]
#   RX_GAIN_PLAN="A,B"  per-radio RX gain (dB) of a 2-radio receiver (overrides RX_GAIN_DB;
#             default 22,35 for Machine 2's pair, empty = RX_GAIN_DB for both)
#   TX_A TX_B RX_A RX_B  radio serials (A = lower half / the one radio); defaults per DIRECTION
#   RX_COUNT [1]  0 = the receiver does not count frames (rx_fps empty; saves CPU at 80 MHz)
#   LIB_ENV="VAR=val ..."  exported on both ends before the libraries load (other builds)
#   RX_EXTRA="..."  more wifi_tun_link.py arguments for the receiver (e.g. --rx-capture FILE)
#   PERF [1]  both ends load the patched gr-ieee802-11 (bench/use_perf_build.sh);
#             0 = the system (stock) build, receiver with the stock front-end
#   DSP_NICE [5]  nice value of both ends' block threads (wifi_tun_link.py --dsp-nice)
#   RX_ENV="VAR=val ..."  environment for the receiver (e.g. IEEE80211_DECODE_THREADS=6)
#   DIRECTION [fwd]  fwd: Machine 1 transmits to Machine 2; rev: the other way
#   REMOTE [rysen-s2c2-02]  REMOTE_DIR [~/bonded-uhd/gr-bonded-usrp-experiments]
#   KEEP_TUN=1  leave the TUN interfaces up afterwards   TAG  LOG_DIR [./tput_logs]

set -u
RADIOS=${RADIOS:-1}; TX_RADIOS=${TX_RADIOS:-$RADIOS}; RX_RADIOS=${RX_RADIOS:-$RADIOS}; RATE=${RATE:-20e6}; ENC=${ENC:-7}; LOADS=${LOADS:-"10 20 30"}
DUR=${DUR:-10}; SIZE=${SIZE:-1472}; FREQ=${FREQ:-2.484e9}
# The same TX power spread over a wider channel: one gain step more above
# 20 MHz (at 45 MHz, 0.8 halves the goodput of one radio).
TX_GAIN=${TX_GAIN:-$(awk -v r="$RATE" 'BEGIN { print (r > 20e6) ? 0.9 : 0.8 }')}; # Two radios above 60 MHz each carry half the band and take 0.4; one radio
# distorts at 0.4 (60 MHz: 112 vs 125 Mb/s at 0.3).
TX_AMP=${TX_AMP:-$(awk -v r="$RATE" -v n="$TX_RADIOS" 'BEGIN { print (n == 2 && r > 60e6) ? 0.4 : 0.3 }')}
PERF=${PERF:-1}; DIRECTION=${DIRECTION:-fwd}; DSP_NICE=${DSP_NICE:-5}
REMOTE=${REMOTE:-rysen-s2c2-02}
REMOTE_DIR=${REMOTE_DIR:-\~/bonded-uhd/gr-bonded-usrp-experiments}
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TAG=${TAG:-r${TX_RADIOS}x${RX_RADIOS}_${RATE}_e${ENC}_${DIRECTION}_perf${PERF}}
LOG_DIR=${LOG_DIR:-$HERE/tput_logs}/$TAG
mkdir -p "$LOG_DIR"
TMP=/tmp/txb/tput
TUN=wtun0
M1_IP=10.80.11.1; M2_IP=10.80.11.2

if [ "$DIRECTION" = fwd ]; then
    TX_HOST=local; RX_HOST=$REMOTE; RX_IP=$M2_IP
    TX_A=${TX_A:-30DBC3C}; TX_B=${TX_B:-30EDB63}
    if [ "$RX_RADIOS" = 2 ]; then
        # Machine 2's pair as measured on 2026-11-17: 30DBC3D receives ~15 dB
        # more than 30B56D6 at the same gain, and each hears best the TX radio
        # of the half it takes in this order (LAB_NOTES §19).
        RX_A=${RX_A:-30DBC3D}; RX_B=${RX_B:-30B56D6}; RX_GAIN_PLAN=${RX_GAIN_PLAN-22,35}
    else
        # One radio: the strong one, at the gain it gets in the pair (at 35 dB
        # it saturates and decodes nothing; 30B56D6 at 35 dB falls short of
        # the channel above 50 MHz; docs/RESULTS.md).
        RX_A=${RX_A:-30DBC3D}; RX_B=${RX_B:-30B56D6}; RX_GAIN_DB=${RX_GAIN_DB:-22}
    fi
else
    TX_HOST=$REMOTE; RX_HOST=local; RX_IP=$M1_IP
    TX_A=${TX_A:-30B56D6}; TX_B=${TX_B:-30DBC3D}
    if [ "$RX_RADIOS" = 2 ]; then
        RX_A=${RX_A:-30DBC3C}; RX_B=${RX_B:-30EDB63}
    else
        # One radio: 30EDB63 gets more of Machine 2's transmitter than 30DBC3C
        # (120 vs 115 Mb/s at 60 MHz; docs/RESULTS.md).
        RX_A=${RX_A:-30EDB63}; RX_B=${RX_B:-30DBC3C}
    fi
fi
RX_GAIN_DB=${RX_GAIN_DB:-35}

# Run a command on a host ("local" or an ssh host), in this repo with the venv.
on() {
    local host=$1; shift
    if [ "$host" = local ]; then
        (cd "$HERE" && source .venv/bin/activate && eval "$*")
    else
        ssh "$host" "cd $REMOTE_DIR && source .venv/bin/activate && $*"
    fi
}

# Our python3 processes running the link or the load generator, by their
# command line (pgrep -f would also match the shells that carry the pattern).
OURS='for p in $(pgrep -u $(id -u) -x python3); do tr "\\0" " " < /proc/$p/cmdline 2>/dev/null | grep -q -E "wifi_tun_link.py|udp_load.py" && echo $p; done'

cleanup() {
    trap - EXIT INT TERM
    # INT first (the flowgraphs stop their radios cleanly), then KILL
    # whatever is left: UHD can hang in device setup and ignore INT.
    for h in local "$REMOTE"; do
        on "$h" "for f in $TMP.*.pid; do [ -f \$f ] && kill -INT \$(cat \$f) 2>/dev/null; done; true"
    done
    sleep 4
    for h in local "$REMOTE"; do
        on "$h" "for f in $TMP.*.pid; do [ -f \$f ] || continue; p=\$(cat \$f); \
            pkill -KILL -P \$p 2>/dev/null; kill -KILL \$p 2>/dev/null; rm -f \$f; done; \
            for p in \$($OURS); do kill -KILL \$p; done; true"
    done
    if [ "${KEEP_TUN:-0}" != 1 ]; then
        on local "./tun_ctl.sh down $TUN" >/dev/null
        on "$REMOTE" "./tun_ctl.sh down $TUN" >/dev/null
    fi
}
trap cleanup EXIT INT TERM

# Start a long-running command in the background on a host; its pid (of the
# timeout wrapper) goes to $TMP.<name>.pid, its output to $TMP.<name>.log.
# PRE (may be empty) runs in the same shell first, e.g. to set up paths.
start_bg() {
    local host=$1 name=$2 pre=$3; shift 3
    on "$host" "mkdir -p /tmp/txb; rm -f $TMP.$name.log; \
        (echo \$BASHPID > $TMP.$name.pid; $pre exec timeout -s INT 3600 $*) \
        < /dev/null > $TMP.$name.log 2>&1 &"
}

wait_for() {  # host name pattern seconds
    local host=$1 name=$2 pat=$3 secs=$4 i
    for ((i = 0; i < secs * 2; i++)); do
        on "$host" "grep -q '$pat' $TMP.$name.log 2>/dev/null" && return 0
        sleep 0.5
    done
    echo "throughput_test: $name did not report '$pat' within ${secs}s; log:" >&2
    on "$host" "tail -n 20 $TMP.$name.log" >&2
    return 1
}

for h in local "$REMOTE"; do
    left=$(on "$h" "$OURS")
    if [ -n "$left" ]; then
        trap - EXIT INT TERM
        echo "throughput_test: $h still runs a test (pids $left); stop it first" >&2
        exit 1
    fi
done

on local "./tun_ctl.sh up $TUN $M1_IP/24" >/dev/null || exit 1
on "$REMOTE" "./tun_ctl.sh up $TUN $M2_IP/24" >/dev/null || exit 1

# LIB_ENV="VAR=val ..." is exported on both ends before the libraries load,
# e.g. IEEE_PERF_PREFIX=... BONDED_USRP_PYTHON_DIR=... to try other builds.
TX_PRE="${LIB_ENV:+export $LIB_ENV;}"
[ "$PERF" = 1 ] && TX_PRE="$TX_PRE source bench/use_perf_build.sh;"
RX_PRE="$TX_PRE"
[ -n "${RX_ENV:-}" ] && RX_PRE="$RX_PRE export $RX_ENV;"
FRONTEND=$([ "$PERF" = 1 ] && echo auto || echo blocks)
start_bg "$RX_HOST" rx "$RX_PRE" "./wifi_tun_link.py --role rx --radios $RX_RADIOS --tun $TUN \
    --freq $FREQ --samp-rate $RATE --rx-gain-db $RX_GAIN_DB ${RX_GAIN_PLAN:+--rx-gain-plan $RX_GAIN_PLAN} ${RX_EXTRA:-} $([ "${RX_COUNT:-1}" = 0 ] && echo --no-rx-count) --serial-a $RX_A --serial-b $RX_B \
    --phy-frontend $FRONTEND --dsp-nice $DSP_NICE"
wait_for "$RX_HOST" rx '\[rx\] running' 60 || exit 1
start_bg "$TX_HOST" tx "$TX_PRE" "./wifi_tun_link.py --role tx --radios $TX_RADIOS --tun $TUN \
    --freq $FREQ --samp-rate $RATE --encoding $ENC --tx-gain $TX_GAIN --tx-amplitude $TX_AMP \
    --serial-a $TX_A --serial-b $TX_B --dsp-nice $DSP_NICE"
wait_for "$TX_HOST" tx '\[tx\] running' 60 || exit 1
sleep 3
PHY=$(on "$RX_HOST" "grep -o 'phy_frontend=[a-z]*' $TMP.rx.log | head -1 | cut -d= -f2")

port=5201
for load in $LOADS; do
    start_bg "$RX_HOST" recv "" "./udp_load.py recv --bind $RX_IP --port $port --idle 3"
    sleep 1
    on "$TX_HOST" "./udp_load.py send --dst $RX_IP --port $port --size $SIZE \
        --rate-mbps $load --seconds $DUR" > "$LOG_DIR/send_$load.log" 2>&1
    wait_for "$RX_HOST" recv '^RESULT' $((DUR * 20 + 60)) || exit 1
    res=$(on "$RX_HOST" "grep '^RESULT' $TMP.recv.log")
    on "$RX_HOST" "cat $TMP.recv.log" > "$LOG_DIR/recv_$load.log"
    gp=$(sed 's/.*goodput=\([0-9.]*\).*/\1/' <<< "$res")
    loss=$(sed 's/.*loss=\([0-9.]*%\).*/\1/' <<< "$res")
    fps=$(on "$RX_HOST" "grep -o '\[rx\] [0-9]* frames/s' $TMP.rx.log | tail -n $((DUR + 2)) | \
        awk '{s += \$2; n++} END {if (n) printf \"%.0f\", s / n}'")
    echo "RESULT radios=${TX_RADIOS}x${RX_RADIOS} rate=$RATE enc=$ENC phy=$PHY dir=$DIRECTION load=$load" \
         "goodput=$gp loss=$loss rx_fps=$fps" | tee -a "$LOG_DIR/summary.txt"
    port=$((port + 1))
done

on "$TX_HOST" "cat $TMP.tx.log" > "$LOG_DIR/tx.log"
on "$RX_HOST" "cat $TMP.rx.log" > "$LOG_DIR/rx.log"
# UHD marks each underrun / overflow with a bare U / O at the start of a line.
marks() { grep -oE '^[UOLS]+' "$2" | tr -cd "$1" | wc -c; }
echo "underruns(tx U)=$(marks U "$LOG_DIR/tx.log") overflows(rx O)=$(marks O "$LOG_DIR/rx.log")" \
    | tee -a "$LOG_DIR/summary.txt"
