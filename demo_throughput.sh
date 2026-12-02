#!/usr/bin/env bash
#
# Demo: UDP goodput of the 802.11 link with one radio per end against two
# bonded radios per end, back to back, then a side-by-side summary.
#
#   ./demo_throughput.sh                 # 1 radio at 60 MHz vs 2 radios at 80 MHz
#   WITH_60=1 ./demo_throughput.sh       # also 2 radios at 60 MHz (same width as 1 radio)
#   WITH_88=1 ./demo_throughput.sh       # also 2 radios at 88 MHz
#   DIRECTION=rev ./demo_throughput.sh   # Machine 2 transmits, Machine 1 receives
#
# A B210 samples at most 61.44 MS/s, so one radio tops out at a 60 MHz
# channel here (a channel of rate R occupies 53/64 R of spectrum, 50 MHz at
# 60 MS/s, inside the radio's 56 MHz analog filter). Two bonded radios each
# run at 5/8 of the channel rate, so 80 MHz needs 50 MS/s per radio
# (docs/RESULTS.md). Each step takes about a minute (radio setup on both
# machines, then DUR seconds of traffic). Everything else is throughput_test.sh
# with its defaults (64-QAM 3/4, 1500-byte packets, patched gr-ieee802-11, the
# best radio and gain for a 1-radio receiver).

set -u
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DUR=${DUR:-15}
DIRECTION=${DIRECTION:-fwd}
STAMP=$(date +%Y%m%d-%H%M%S)

# name | radios | rate | offered load (Mb/s) | extra env
STEPS=("1 radio per end|1|60e6|140|")
[ "${WITH_60:-0}" = 1 ] && STEPS+=("2 radios per end|2|60e6|140|")
STEPS+=("2 radios per end|2|80e6|180|RX_COUNT=0")
[ "${WITH_88:-0}" = 1 ] && STEPS+=("2 radios per end|2|88e6|200|RX_COUNT=0")

capacity() {  # UDP payload Mb/s of a channel full of 1500-byte 64-QAM 3/4 frames
    awk -v r="$1" 'BEGIN { printf "%.0f", r / 5641 * 1472 * 8 / 1e6 }'
}

declare -a ROWS
for step in "${STEPS[@]}"; do
    IFS='|' read -r name radios rate load extra <<< "$step"
    mhz=$(awk -v r="$rate" 'BEGIN { printf "%g", r / 1e6 }')
    echo "=== $name, ${mhz} MHz channel, offering $load Mb/s for ${DUR} s ($DIRECTION)"
    out=$(env $extra DIRECTION=$DIRECTION RADIOS=$radios RATE=$rate LOADS=$load DUR=$DUR \
          TAG=demo_${STAMP}_${radios}r_${mhz}MHz "$HERE/throughput_test.sh" 2>&1)
    res=$(grep '^RESULT' <<< "$out" | tail -1)
    if [ -z "$res" ]; then
        echo "$out" | tail -15
        echo "=== $name at ${mhz} MHz did not produce a result (log above)"
        ROWS+=("$name|$mhz|-|-|$(capacity "$rate")")
        continue
    fi
    gp=$(sed 's/.*goodput=\([0-9.]*\).*/\1/' <<< "$res")
    loss=$(sed 's/.*loss=\([0-9.]*%\).*/\1/' <<< "$res")
    echo "    goodput $gp Mb/s, packet loss $loss"
    ROWS+=("$name|$mhz|$gp|$loss|$(capacity "$rate")")
done

echo
echo "Summary ($DIRECTION, 64-QAM 3/4, 1500-byte packets)"
printf '%-18s %8s %12s %8s %10s %10s\n' "setup" "channel" "goodput" "loss" "capacity" "vs 1 radio"
base=""
for row in "${ROWS[@]}"; do
    IFS='|' read -r name mhz gp loss cap <<< "$row"
    rel="-"
    if [ -z "$base" ] && [ "$gp" != "-" ]; then
        base=$gp
    elif [ -n "$base" ] && [ "$gp" != "-" ]; then
        rel=$(awk -v a="$gp" -v b="$base" 'BEGIN { printf "%+.0f %%", 100 * (a / b - 1) }')
    fi
    printf '%-18s %6s MHz %7s Mb/s %8s %5s Mb/s %10s\n' "$name" "$mhz" "$gp" "$loss" "$cap" "$rel"
done
echo "Logs: $HERE/tput_logs/demo_${STAMP}_*"
