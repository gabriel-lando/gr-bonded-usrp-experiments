#!/usr/bin/env bash
#
# Create or remove the TUN interface of the throughput tests. Touches only
# that interface: a persistent TUN owned by the user (so the flowgraph opens
# it without root), an address on a private subnet of its own, IPv6 off on
# it. The default route and every other interface are left alone, and the
# script refuses to act on an existing interface that is not a TUN.
#
#   ./tun_ctl.sh up   [dev] [addr/prefix]     (defaults: wtun0 10.80.11.1/24)
#   ./tun_ctl.sh down [dev]
#
# Needs passwordless sudo for `ip` and `sysctl`. Nothing persists across a
# reboot.

set -eu
ACTION=${1:?up|down}
DEV=${2:-wtun0}
ADDR=${3:-10.80.11.1/24}

is_tun() { ip -d link show "$DEV" 2>/dev/null | grep -q ' tun '; }
default_route() { ip route show default; }

case "$ACTION" in
up)
    if ip link show "$DEV" >/dev/null 2>&1; then
        is_tun || { echo "tun_ctl: $DEV exists and is not a TUN; not touching it" >&2; exit 1; }
        echo "tun_ctl: $DEV already exists"
    else
        before=$(default_route)
        sudo -n ip tuntap add dev "$DEV" mode tun user "$(id -un)"
        sudo -n sysctl -q -w "net.ipv6.conf.$DEV.disable_ipv6=1"
        sudo -n ip addr add "$ADDR" dev "$DEV"
        sudo -n ip link set "$DEV" mtu 1500 up
        if [ "$(default_route)" != "$before" ]; then
            echo "tun_ctl: default route changed; removing $DEV" >&2
            sudo -n ip tuntap del dev "$DEV" mode tun
            exit 1
        fi
    fi
    ip -br addr show "$DEV"
    ;;
down)
    if ip link show "$DEV" >/dev/null 2>&1; then
        is_tun || { echo "tun_ctl: $DEV is not a TUN; not touching it" >&2; exit 1; }
        sudo -n ip tuntap del dev "$DEV" mode tun
        echo "tun_ctl: $DEV removed"
    fi
    ;;
*)
    echo "usage: $0 up|down [dev] [addr/prefix]" >&2
    exit 2
    ;;
esac
