#!/usr/bin/env python3
#
# How fast the gr-ieee802-11 RX PHY decodes a recording (no logging, no
# radios): loops the file for --seconds of signal and prints
#   RESULT frontend=… msps=… realtime=…x frames=… frames_per_s_signal=…
# realtime > 1 means the PHY keeps up with that sample rate live.
#
#   ./phy_speed.py capture.fc32 --rate 20e6 --frontend fused
#   (source use_perf_build.sh first for the patched build / --frontend fused)

import argparse
import time

from gnuradio import blocks, fft, gr
from gnuradio.fft import window
import ieee802_11


def main():
    p = argparse.ArgumentParser()
    p.add_argument('file')
    p.add_argument('--rate', type=float, required=True, help='sample rate of the recording')
    p.add_argument('--frontend', choices=('blocks', 'fused'), default='blocks')
    p.add_argument('--seconds', type=float, default=10.0, help='seconds of signal to decode')
    p.add_argument('--own-delay', action='store_true',
                   help='sync_long with one input, keeping its own delay line '
                        '(a patched build that allows it), instead of a delay block')
    p.add_argument('--src-buffer', type=int, default=0,
                   help='min output buffer (items) of the source, as a live radio source '
                        'has (wifi_tun_link: 262144); 0 = GNU Radio default')
    args = p.parse_args()

    tb = gr.top_block()
    src = blocks.file_source(gr.sizeof_gr_complex, args.file, True)
    nsamp = int(args.seconds * args.rate)
    head = blocks.head(gr.sizeof_gr_complex, nsamp)
    tb.connect(src, head)
    if args.src_buffer:
        head.set_min_output_buffer(args.src_buffer)
    if args.frontend == 'fused':
        ss = ieee802_11.sync_short_fused(0.56, 2, False, False)
        tb.connect(head, ss)
    else:
        d16 = blocks.delay(gr.sizeof_gr_complex, 16)
        conj = blocks.conjugate_cc()
        mult = blocks.multiply_vcc(1)
        macc = blocks.moving_average_cc(48, 1, 4000, 1)
        maff = blocks.moving_average_ff(64, 1, 4000, 1)
        c2m = blocks.complex_to_mag(1)
        c2m2 = blocks.complex_to_mag_squared(1)
        div = blocks.divide_ff(1)
        ss = ieee802_11.sync_short(0.56, 2, False, False)
        tb.connect(head, d16, conj, (mult, 1))
        tb.connect(head, (mult, 0))
        tb.connect(head, c2m2, maff, (div, 1))
        tb.connect(mult, macc, c2m, (div, 0))
        tb.connect(macc, (ss, 1))
        tb.connect(d16, (ss, 0))
        tb.connect(div, (ss, 2))
    sl = ieee802_11.sync_long(320, False, False)
    s2v = blocks.stream_to_vector(gr.sizeof_gr_complex, 64)
    f = fft.fft_vcc(64, True, window.rectangular(64), True, 1)
    eq = ieee802_11.frame_equalizer(ieee802_11.Equalizer(0), 2.484e9, args.rate, False, False)
    dm = ieee802_11.decode_mac(False, False)
    store = blocks.message_debug()
    if args.own_delay:
        tb.connect(ss, (sl, 0))
    else:
        dl = blocks.delay(gr.sizeof_gr_complex, 320)
        tb.connect(ss, dl, (sl, 1))
        tb.connect(ss, (sl, 0))
    tb.connect(sl, s2v, f, eq, dm)
    tb.msg_connect((dm, 'out'), (store, 'store'))
    t0 = time.monotonic()
    tb.run()
    el = time.monotonic() - t0
    n = store.num_messages()
    print(f"RESULT frontend={args.frontend} msps={nsamp / el / 1e6:.1f} "
          f"realtime={nsamp / el / args.rate:.2f}x frames={n} "
          f"frames_per_s_signal={n / args.seconds:.0f}")


if __name__ == '__main__':
    main()
