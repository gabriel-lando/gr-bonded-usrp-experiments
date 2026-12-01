#!/usr/bin/env python3
#
# How many frames/s the 802.11 TX chain of wifi_tun_link.py produces, without
# radios: N PDUs go into ieee802_11.mac at once, the chain runs into null
# sinks, and the time until the last sample is out gives the rate.
#   --stage phy    mac -> wifi_phy_hier -> scale              (1 radio, minus FrameGap)
#   --stage gap    ... -> FrameGap(continuous=False)          (as before ofdm_splitter)
#   --stage split  ... -> FrameGap -> ofdm_splitter (2 outputs)  (the 2-radio TX)
# Prints  RESULT stage=… enc=… frames=… fps=… msps=… samples_per_frame=…
# A channel of rate R full of frames needs R / samples_per_frame frames/s.
#
#   ./tx_speed.py --stage split --rate 80e6
#   (source use_perf_build.sh first for the patched gr-ieee802-11)

import argparse
import os
import sys
import time

# All PDUs are posted up front; GNU Radio drops messages beyond a block's
# queue limit (max_messages, default 8192), so raise it for this process.
os.environ.setdefault('GR_CONF_DEFAULT_MAX_MESSAGES', '1000000')

import pmt
from gnuradio import blocks, gr
import ieee802_11

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
from wifi_tun_link import FrameGap  # noqa: E402


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--stage', choices=('phy', 'gap', 'split'), default='phy')
    p.add_argument('--rate', type=float, default=20e6, help='channel width (only matters for split)')
    p.add_argument('--encoding', type=int, default=7, choices=range(8))
    p.add_argument('--size', type=int, default=1500, help='MAC payload bytes (an IP packet)')
    p.add_argument('--frames', type=int, default=20000)
    p.add_argument('--frame-gap', type=int, default=680)
    args = p.parse_args()

    from wifi_phy_hier import wifi_phy_hier
    tb = gr.top_block()
    mac = ieee802_11.mac([0x23] * 6, [0x42] * 6, [0xff] * 6)
    phy = wifi_phy_hier(bandwidth=args.rate, chan_est=ieee802_11.LS,
                        encoding=ieee802_11.Encoding(args.encoding),
                        frequency=2.484e9, sensitivity=0.56)
    phy.digital_ofdm_carrier_allocator_cvc_0_0_0.set_min_output_buffer(1024)
    phy.digital_ofdm_carrier_allocator_cvc_0_0_0.set_max_output_buffer(1024)
    null_src = blocks.vector_source_c((0,), False, 1, [])
    scale = blocks.multiply_const_cc(0.3)
    scale.set_min_output_buffer(100000)
    tb.msg_connect((mac, 'phy out'), (phy, 'mac_in'))
    tb.connect(null_src, phy, scale)
    sinks = []
    if args.stage == 'phy':
        sinks = [blocks.null_sink(gr.sizeof_gr_complex)]
        tb.connect(scale, sinks[0])
    else:
        gap = FrameGap(args.frame_gap, continuous=False)
        gap.set_min_output_buffer(100000)
        tb.connect(scale, gap)
        if args.stage == 'gap':
            sinks = [blocks.null_sink(gr.sizeof_gr_complex)]
            tb.connect(gap, sinks[0])
        else:
            from gnuradio import bonded_usrp
            r = args.rate
            split = bonded_usrp.ofdm_splitter(r, r * 5 / 8, -r * 12 / 64, r * 12 / 64,
                                              64, 16, 8, "packet_len")
            tb.connect(gap, split)
            sinks = [blocks.null_sink(gr.sizeof_gr_complex) for _ in range(2)]
            tb.connect((split, 0), sinks[0])
            tb.connect((split, 1), sinks[1])

    payload = pmt.init_u8vector(args.size, [0x5a] * args.size)
    pdu = pmt.cons(pmt.PMT_NIL, payload)
    port = pmt.intern('app in')
    for _ in range(args.frames):
        mac.to_basic_block()._post(port, pdu)

    t0 = time.monotonic()
    tb.start()
    last_n, last_t = 0, t0
    while True:
        time.sleep(0.01)
        n = sinks[0].nitems_read(0)
        now = time.monotonic()
        if n != last_n:
            last_n, last_t = n, now
        elif now - last_t > 1.0:
            break
    if abs(last_n / args.frames - last_n // args.frames) > 0.01 and args.stage != 'split':
        print(f"warning: {last_n} samples is not a whole number of frames; "
              f"were PDUs dropped?", file=sys.stderr)
    tb.stop()
    tb.wait()
    el = last_t - t0
    if args.stage == 'split':
        # Per-radio samples: scale back to channel samples per frame.
        spf = last_n / args.frames * 8 / 5
    else:
        spf = last_n / args.frames
    print(f"RESULT stage={args.stage} enc={args.encoding} frames={args.frames} "
          f"fps={args.frames / el:.0f} msps={args.frames * spf / el / 1e6:.1f} "
          f"samples_per_frame={spf:.0f}")


if __name__ == '__main__':
    main()
