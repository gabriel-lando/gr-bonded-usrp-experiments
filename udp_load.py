#!/usr/bin/env python3
#
# One-way UDP load for throughput tests over the 802.11 link (no return path
# needed, unlike iperf3's control connection).
#
#   udp_load.py send --dst 10.80.11.2 --rate-mbps 20 --seconds 20
#   udp_load.py recv --bind 10.80.11.2 [--idle 3]
#
# Every datagram carries a sequence number and its send time. The receiver
# prints one line per second and, once no datagram arrived for --idle seconds
# after the first one, a summary:
#   RESULT received=N bytes=B lost=L loss=X% goodput=M Mb/s span=S s
# goodput counts UDP payload bytes between the first and the last datagram.

import argparse
import socket
import struct
import sys
import time

HDR = struct.Struct("!Qd")  # sequence number, send time (s)


def send(args):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    payload = bytearray(args.size)
    period = args.size * 8 / (args.rate_mbps * 1e6)
    t0 = time.monotonic()
    end = t0 + args.seconds
    seq = 0
    next_t = t0
    last_print = t0
    while True:
        now = time.monotonic()
        if now >= end:
            break
        # Send what is due, in a burst if the loop fell behind.
        while next_t <= now and seq < 1 << 62:
            HDR.pack_into(payload, 0, seq, time.time())
            try:
                s.sendto(payload, (args.dst, args.port))
            except (BlockingIOError, OSError):
                pass  # tun queue full: counts as lost at the receiver
            seq += 1
            next_t += period
        if now - last_print >= 1.0:
            print(f"[send] {seq} datagrams, {seq * args.size * 8 / (now - t0) / 1e6:.2f} Mb/s offered",
                  flush=True)
            last_print = now
        delay = next_t - time.monotonic()
        if delay > 0:
            time.sleep(min(delay, 0.001))
    el = time.monotonic() - t0
    print(f"SENT datagrams={seq} bytes={seq * args.size} rate={seq * args.size * 8 / el / 1e6:.2f} Mb/s "
          f"seconds={el:.2f}", flush=True)


def recv(args):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 8 << 20)
    s.bind((args.bind, args.port))
    s.settimeout(0.5)
    seen = set()
    nbytes = 0
    first = last = None
    max_seq = -1
    sec_bytes = 0
    sec_t = None
    give_up = time.monotonic() + args.wait
    while True:
        try:
            data, _ = s.recvfrom(65536)
        except socket.timeout:
            now = time.monotonic()
            if first is None and now > give_up:
                break
            if first is not None and now - last > args.idle:
                break
            continue
        now = time.monotonic()
        if len(data) < HDR.size:
            continue
        seq, _ = HDR.unpack_from(data, 0)
        if seq in seen:
            continue
        seen.add(seq)
        max_seq = max(max_seq, seq)
        nbytes += len(data)
        if first is None:
            first = sec_t = now
        last = now
        sec_bytes += len(data)
        if now - sec_t >= 1.0:
            print(f"[recv] {sec_bytes * 8 / (now - sec_t) / 1e6:.2f} Mb/s, {len(seen)} datagrams",
                  flush=True)
            sec_bytes = 0
            sec_t = now
    if first is None:
        print("RESULT received=0 bytes=0 lost=0 loss=100.0% goodput=0.00 Mb/s span=0.00 s",
              flush=True)
        return
    span = max(last - first, 1e-9)
    lost = max_seq + 1 - len(seen)
    print(f"RESULT received={len(seen)} bytes={nbytes} lost={lost} "
          f"loss={100.0 * lost / (max_seq + 1):.1f}% goodput={nbytes * 8 / span / 1e6:.2f} Mb/s "
          f"span={span:.2f} s", flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)
    ps = sub.add_parser("send")
    ps.add_argument("--dst", required=True)
    ps.add_argument("--port", type=int, default=5201)
    ps.add_argument("--size", type=int, default=1472, help="UDP payload bytes (1472 = 1500 B IP)")
    ps.add_argument("--rate-mbps", type=float, required=True)
    ps.add_argument("--seconds", type=float, default=20)
    pr = sub.add_parser("recv")
    pr.add_argument("--bind", required=True)
    pr.add_argument("--port", type=int, default=5201)
    pr.add_argument("--idle", type=float, default=3.0,
                    help="stop this long after the last datagram")
    pr.add_argument("--wait", type=float, default=120.0,
                    help="give up if nothing arrives within this long")
    args = p.parse_args()
    send(args) if args.cmd == "send" else recv(args)


if __name__ == "__main__":
    sys.exit(main())
