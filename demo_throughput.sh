#!/usr/bin/env bash
#
# Demo: UDP goodput of the 802.11 link with one radio per end against two
# bonded radios per end, back to back, then a side-by-side summary.
#
#   ./demo_throughput.sh                 # 1 radio at 45 MHz vs 2 radios at 60 MHz
#   WITH_80=1 ./demo_throughput.sh       # also 2 radios at 80 MHz
#   DIRECTION=rev ./demo_throughput.sh   # Machine 2 transmits, Machine 1 receives
#
# 45 MHz is the widest channel one radio carries on these hosts (50 MHz
# fails); two radios each run at 5/8 of the channel rate, so 60 MHz needs
# 37.5 MS/s per radio. Each step takes about a minute (radio setup on both
# machines, then DUR seconds of traffic). Everything else is throughput_test.sh
# with its defaults (64-QAM 3/4, 1500-byte packets, patched gr-ieee802-11).

set -u
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DUR=${DUR:-15}
DIRECTION=${DIRECTION:-fwd}
STAMP=$(date +%Y%m%d-%H%M%S)

# name | radios | rate | offered load (Mb/s) | extra env
STEPS=("1 radio per end|1|45e6|110|"
       "2 radios per end|2|60e6|140|")
[ "${WITH_80:-0}" = 1 ] && STEPS+=("2 radios per end|2|80e6|180|RX_COUNT=0")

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
