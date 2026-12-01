#!/usr/bin/env python3
#
# One direction of an 802.11 link between two TUN interfaces, for throughput
# tests: IP packets the kernel routes into the TUN on the TX host go out as
# 802.11 data frames, and the frames the RX host decodes come out of its TUN
# as IP packets again (udp_load.py on both ends measures the goodput).
#
#   TX: TUN -> ieee802_11.mac -> 802.11 TX PHY (wifi_phy_hier) ->
#         --radios 1: one USRP, streaming continuously (zeros between frames)
#         --radios 2: bonded_usrp.ofdm_splitter -> bonded_sink
#   RX: --radios 1: one USRP;  --radios 2: bonded_source + overlap_reconstructor
#         -> 802.11 RX PHY -> decode_mac -> ieee802_11.mac (strips the MAC
#         header) -> TUN
#
# The TUN must exist and belong to the user (see throughput_test.sh); the
# flowgraph only opens it. Usage:
#   ./wifi_tun_link.py --role rx --radios 1 --serial-a 30B56D6 --samp-rate 20e6
#   ./wifi_tun_link.py --role tx --radios 1 --serial-a 30DBC3C --samp-rate 20e6 --encoding 7
#
# Requires: gnuradio, gr-ieee802-11, uhd; gr-bonded-usrp for --radios 2.

import argparse
import os
import signal
import sys
import time

sys.path.append(os.environ.get('GRC_HIER_PATH', os.path.expanduser('~/.grc_gnuradio')))

import numpy as np
import pmt
from gnuradio import blocks, fft, gr, network, uhd
from gnuradio.fft import window
import ieee802_11

ENCODING_NAMES = [
    'BPSK 1/2', 'BPSK 3/4', 'QPSK 1/2', 'QPSK 3/4',
    '16QAM 1/2', '16QAM 3/4', '64QAM 2/3', '64QAM 3/4',
]


def load_bonded_usrp():
    """gr-bonded-usrp: the installed module, or a build tree's bindings when
    BONDED_USRP_PYTHON_DIR names them (to try a branch without installing)."""
    path = os.environ.get('BONDED_USRP_PYTHON_DIR')
    if path:
        sys.path.insert(0, path)
        import bonded_usrp_python
        return bonded_usrp_python
    from gnuradio import bonded_usrp
    return bonded_usrp


class FrameGap(gr.basic_block):
    """Passes the PHY's frames through with at least `gap` zeros after each.

    gr-ieee802-11's receiver drops a frame whose successor starts less than
    about 320 samples after it (sync_long delays its input by 320 and restarts
    on the next detection, cutting the end off the frame still in flight).
    Real 802.11 always leaves such a gap (SIFS/DIFS); a TX queue that never
    empties here would not, and every frame would fail. 680 samples is DIFS
    (34 us) at 20 MHz.

    continuous=True also emits zeros while no frame is waiting, so a USRP
    sink streams without pause: a B210 that goes idle between bursts ramps its
    TX power up again over a few hundred microseconds, longer than a
    preamble. Zeros never go inside a frame: under load the PHY hands frames
    over in pieces, so a frame (found by its packet_len tag) starts only once
    all of it is waiting. Each frame leaves with its packet_len tag on its
    first sample (ofdm_splitter needs it)."""

    LEN_KEY = pmt.intern("packet_len")

    def __init__(self, gap, continuous, chunk=4096):
        gr.basic_block.__init__(self, name="frame_gap",
                                in_sig=[np.complex64], out_sig=[np.complex64])
        self.gap = gap
        self.continuous = continuous
        self.chunk = chunk
        self.need = 0 if continuous else 1  # input items required next call
        self.remaining = 0  # items of the current frame still to copy
        self.pad = 0        # zeros still owed after the last frame
        self.sent = 0       # frames handed on in the last second
        self.t = time.monotonic()
        self.set_tag_propagation_policy(gr.TPP_DONT)

    def forecast(self, noutput_items, ninputs):
        return [self.need] * ninputs

    def general_work(self, input_items, output_items):
        inp, out = input_items[0], output_items[0]
        nin, nout = len(inp), len(out)
        nread, nwritten = self.nitems_read(0), self.nitems_written(0)
        lengths = {t.offset - nread: pmt.to_long(t.value)
                   for t in self.get_tags_in_window(0, 0, nin, self.LEN_KEY)}
        i = o = 0  # consumed, produced
        self.need = 0
        while o < nout:
            if self.pad:
                k = min(self.pad, nout - o)
                out[o:o + k] = 0
                self.pad -= k
                o += k
                continue
            if not self.remaining:
                if i == nin:
                    if self.continuous and o == 0:
                        k = min(nout, self.chunk)
                        out[:k] = 0
                        o = k
                    elif not self.continuous:
                        self.need = 1
                    break
                length = lengths.get(i, nin - i)
                if nin - i < length:
                    self.need = length  # wait for the whole frame
                    break
                self.remaining = length
                self.sent += 1
                self.add_item_tag(0, nwritten + o, self.LEN_KEY, pmt.from_long(length))
            k = min(self.remaining, nin - i, nout - o)
            out[o:o + k] = inp[i:i + k]
            i += k
            o += k
            self.remaining -= k
            if not self.remaining:
                self.pad = self.gap
        self.consume(0, i)
        now = time.monotonic()
        if now - self.t >= 1.0:
            if self.sent:
                print(f"[tx-air] {self.sent / (now - self.t):.0f} frames/s", flush=True)
            self.sent = 0
            self.t = now
        return o


class FrameCounter(gr.basic_block):
    """Counts the PDUs on its message input and prints the rate every second."""

    def __init__(self, label):
        gr.basic_block.__init__(self, name="frame_counter", in_sig=None, out_sig=None)
        self.label = label
        self.n = self.total = 0
        self.t = time.monotonic()
        self.message_port_register_in(pmt.intern("in"))
        self.set_msg_handler(pmt.intern("in"), self.handle)

    def handle(self, msg):
        self.n += 1
        self.total += 1
        now = time.monotonic()
        if now - self.t >= 1.0:
            print(f"[{self.label}] {self.n / (now - self.t):.0f} frames/s, total {self.total}",
                  flush=True)
            self.n = 0
            self.t = now


class TunTx(gr.top_block):
    def __init__(self, args):
        gr.top_block.__init__(self, "802.11 TUN TX", catch_exceptions=True)
        from wifi_phy_hier import wifi_phy_hier
        fc, rate = args.freq, args.samp_rate

        self.tun = network.tuntap_pdu(args.tun, args.mtu, True)
        self.mac = ieee802_11.mac(args.src_mac, args.dst_mac, args.bss_mac)
        self.phy = wifi_phy_hier(bandwidth=rate, chan_est=ieee802_11.LS,
                                 encoding=ieee802_11.Encoding(args.encoding),
                                 frequency=fc, sensitivity=0.56)
        # The hier block's receive half needs a stream; one sample, not an
        # endless one (that would run its RX chain flat out on zeros).
        self.null_src = blocks.vector_source_c((0,), False, 1, [])
        # GNU Radio 3.10's carrier allocator zeroes its whole free output
        # space on every frame, and the hier block sizes that buffer
        # max_symbols * 384 items of 64 samples each: that capped the TX at
        # ~800 frames/s. 1024 symbols hold the longest frame (513).
        self.phy.digital_ofdm_carrier_allocator_cvc_0_0_0.set_min_output_buffer(1024)
        self.phy.digital_ofdm_carrier_allocator_cvc_0_0_0.set_max_output_buffer(1024)
        self.scale = blocks.multiply_const_cc(args.tx_amplitude)
        self.scale.set_min_output_buffer(100000)

        self.msg_connect((self.tun, 'pdus'), (self.mac, 'app in'))
        self.msg_connect((self.mac, 'phy out'), (self.phy, 'mac_in'))
        self.connect(self.null_src, self.phy)
        self.connect(self.phy, self.scale)

        if args.radios == 1:
            self.fill = FrameGap(args.frame_gap, continuous=True, chunk=int(rate * 1e-3))
            self.fill.set_min_output_buffer(int(rate * 4e-3))
            self.sink = uhd.usrp_sink(f"serial={args.serial_a}",
                                      uhd.stream_args(cpu_format="fc32", channels=[0]))
            self.sink.set_subdev_spec('A:B', 0)
            self.sink.set_samp_rate(rate)
            self.sink.set_center_freq(fc, 0)
            self.sink.set_normalized_gain(args.tx_gain, 0)
            print(f"[tx] 1 radio {args.serial_a}: {self.sink.get_samp_rate() / 1e6:g} MS/s "
                  f"at {fc / 1e6:.3f} MHz, gain {args.tx_gain}")
            self.connect(self.scale, self.fill, self.sink)
        else:
            bonded_usrp = load_bonded_usrp()
            per_radio, off = rate * 5 / 8, rate * 12 / 64
            self.split = bonded_usrp.ofdm_splitter(rate, per_radio, -off, off, 64, 16, 8,
                                                   "packet_len")
            self.sink = bonded_usrp.bonded_sink(
                f"{args.serial_a},{args.serial_b}", per_radio, fc, args.tx_gain,
                "external", "external", False, 5.0, "A:B", f"{fc - off},{fc + off}", "",
                0, 0, "", "0,0", "0,0")
            print(f"[tx] 2 radios {args.serial_a},{args.serial_b}: {per_radio / 1e6:g} MS/s "
                  f"each at {fc / 1e6:.3f} MHz -/+ {off / 1e6:g} MHz, gain {args.tx_gain}")
            self.gap = FrameGap(args.frame_gap, continuous=False)
            self.gap.set_min_output_buffer(100000)
            self.connect(self.scale, self.gap, self.split)
            self.connect((self.split, 0), (self.sink, 0))
            self.connect((self.split, 1), (self.sink, 1))


class TunRx(gr.top_block):
    def __init__(self, args):
        gr.top_block.__init__(self, "802.11 TUN RX", catch_exceptions=True)
        fc, rate = args.freq, args.samp_rate

        if args.radios == 1:
            self.src = uhd.usrp_source(
                f"serial={args.serial_a},num_recv_frames=512,recv_frame_size=8192",
                uhd.stream_args(cpu_format="fc32", channels=[0]))
            self.src.set_subdev_spec('A:B', 0)
            self.src.set_samp_rate(rate)
            self.src.set_center_freq(fc, 0)
            self.src.set_gain(args.rx_gain_db, 0)
            self.src.set_min_output_buffer(262144)
            print(f"[rx] 1 radio {args.serial_a}: {self.src.get_samp_rate() / 1e6:g} MS/s "
                  f"at {fc / 1e6:.3f} MHz, gain {args.rx_gain_db} dB")
            head = self.src
        else:
            bonded_usrp = load_bonded_usrp()
            overlap = 0.25 * rate
            per_radio = 0.5 * (rate + overlap)
            off = 0.5 * (per_radio - overlap)
            src_args = (f"{args.serial_a},{args.serial_b}", per_radio, fc, args.rx_gain_db,
                        "external", "external", False, 5.0, 1.0, "A:B", f"{fc - off},{fc + off}",
                        "num_recv_frames=512,recv_frame_size=8192", args.rx_gain_plan)
            try:
                # One port per radio: the radios stream one channel, and a
                # second port per radio would only carry zeros to null sinks.
                self.src = bonded_usrp.bonded_source(*src_args, 1)
                ports = (0, 1)
            except TypeError:  # a gr-bonded-usrp without outputs_per_radio
                self.src = bonded_usrp.bonded_source(*src_args)
                ports = (0, 2)
                self.nulls = [blocks.null_sink(gr.sizeof_gr_complex) for _ in range(2)]
                self.connect((self.src, 1), self.nulls[0])
                self.connect((self.src, 3), self.nulls[1])
            # dc_time_constant: neither radio's DC correction reaches the
            # channel centre, where a one-radio transmitter's LO leakage sits;
            # between frames that tone false-triggers sync_short continuously.
            self.recon = bonded_usrp.overlap_reconstructor(per_radio, rate, rate, overlap,
                                                           -off, off, args.rx_dc_tau)
            self.connect((self.src, ports[0]), (self.recon, 0))
            self.connect((self.src, ports[1]), (self.recon, 1))
            gains = args.rx_gain_plan or f"{args.rx_gain_db:g}"
            print(f"[rx] 2 radios {args.serial_a},{args.serial_b}: {per_radio / 1e6:g} MS/s "
                  f"each at {fc / 1e6:.3f} MHz -/+ {off / 1e6:g} MHz, gain {gains} dB")
            head = self.recon

        if args.rx_capture:
            # The first seconds of the channel the PHY sees, for offline study.
            self.cap_skip = blocks.skiphead(gr.sizeof_gr_complex, int(args.rx_capture_skip * rate))
            self.cap_head = blocks.head(gr.sizeof_gr_complex, int(args.rx_capture_seconds * rate))
            self.cap_sink = blocks.file_sink(gr.sizeof_gr_complex, args.rx_capture)
            self.connect(head, self.cap_skip, self.cap_head, self.cap_sink)

        sync_length = 320
        if args.phy_frontend == 'fused':
            # power_gate: a steady tone between frames (a transmitter's LO
            # leakage that this receiver's DC correction does not remove,
            # when only one end has two radios) would trigger it continuously.
            try:
                self.sync_short = ieee802_11.sync_short_fused(0.56, 2, False, False,
                                                              args.sync_power_gate)
            except TypeError:  # a patched build without the gate
                self.sync_short = ieee802_11.sync_short_fused(0.56, 2, False, False)
            self.connect(head, self.sync_short)
        else:
            self.delay_sc = blocks.delay(gr.sizeof_gr_complex, 16)
            self.conj = blocks.conjugate_cc()
            self.mult_sc = blocks.multiply_vcc(1)
            self.ma_cc = blocks.moving_average_cc(48, 1, 4000, 1)
            self.ma_ff = blocks.moving_average_ff(64, 1, 4000, 1)
            self.c2mag = blocks.complex_to_mag(1)
            self.c2mag_sq = blocks.complex_to_mag_squared(1)
            self.divide = blocks.divide_ff(1)
            self.sync_short = ieee802_11.sync_short(0.56, 2, False, False)
            self.connect(head, self.delay_sc)
            self.connect(head, (self.mult_sc, 0))
            self.connect(head, self.c2mag_sq)
            self.connect(self.delay_sc, self.conj, (self.mult_sc, 1))
            self.connect(self.delay_sc, (self.sync_short, 0))
            self.connect(self.mult_sc, self.ma_cc, self.c2mag, (self.divide, 0))
            self.connect(self.ma_cc, (self.sync_short, 1))
            self.connect(self.c2mag_sq, self.ma_ff, (self.divide, 1))
            self.connect(self.divide, (self.sync_short, 2))
        self.sync_long = ieee802_11.sync_long(sync_length, False, False)
        # A sync_long that accepts one input keeps its own delay line (patched
        # build): no delay block copying every sample into another buffer.
        own_delay = self.sync_long.input_signature().min_streams() == 1
        self.s2v = blocks.stream_to_vector(gr.sizeof_gr_complex, 64)
        self.ofdm_fft = fft.fft_vcc(64, True, window.rectangular(64), True, 1)
        self.equalizer = ieee802_11.frame_equalizer(
            ieee802_11.Equalizer(args.chan_est), fc, rate, False, False)
        self.decode_mac = ieee802_11.decode_mac(False, False)
        if own_delay:
            self.connect(self.sync_short, (self.sync_long, 0))
        else:
            self.delay_sync = blocks.delay(gr.sizeof_gr_complex, sync_length)
            self.connect(self.sync_short, self.delay_sync, (self.sync_long, 1))
            self.connect(self.sync_short, (self.sync_long, 0))
        self.connect(self.sync_long, self.s2v, self.ofdm_fft, self.equalizer, self.decode_mac)

        self.mac = ieee802_11.mac(args.src_mac, args.dst_mac, args.bss_mac)
        self.tun = network.tuntap_pdu(args.tun, args.mtu, True)
        self.msg_connect((self.decode_mac, 'out'), (self.mac, 'phy in'))
        if args.rx_count:
            # A Python call per frame: a third of a core at 80 MHz.
            self.count = FrameCounter("rx")
            self.msg_connect((self.decode_mac, 'out'), (self.count, 'in'))
        self.msg_connect((self.mac, 'app out'), (self.tun, 'pdus'))


def deprioritize_dsp_threads(niceness):
    """Raises the nice value of this process's signal-processing threads.

    UHD completes every USB transfer of a process on one libusb event thread
    (one global libusb session), at normal priority. With two radios in one
    process and some twenty busy flowgraph threads competing with it, that
    thread falls behind often enough for the radios to underrun (TX) or
    overflow (RX), each of which costs frames. GNU Radio names a block's
    thread after the block; the threads that do not carry a block name are
    UHD's (libusb, send/receive helpers), Python's and worker pools such as
    decode_mac's. The named ones, except the bonded source/sink that move the
    radio samples, give way to the others when the CPU is oversubscribed.
    Raising the nice value needs no privileges."""
    me = os.getpid()
    changed = []
    for tid in os.listdir(f"/proc/{me}/task"):
        try:
            with open(f"/proc/{me}/task/{tid}/comm") as f:
                name = f.read().strip()
        except OSError:
            continue
        if name.startswith(('python', 'bonded_')) or int(tid) == me:
            continue
        try:
            os.setpriority(os.PRIO_PROCESS, int(tid), niceness)
            changed.append(name)
        except OSError:
            pass
    return changed


def parse_mac_addr(s):
    parts = s.split(':')
    if len(parts) != 6:
        raise argparse.ArgumentTypeError(f"MAC address must be xx:xx:xx:xx:xx:xx, got: {s}")
    return [int(p, 16) for p in parts]


def main():
    p = argparse.ArgumentParser(description='802.11 link between two TUN interfaces',
                                formatter_class=argparse.ArgumentDefaultsHelpFormatter)
    p.add_argument('--role', choices=('tx', 'rx'), required=True)
    p.add_argument('--radios', type=int, choices=(1, 2), default=1)
    p.add_argument('--tun', default='wtun0', help='existing TUN interface (owned by the user)')
    p.add_argument('--mtu', type=int, default=1500, help='largest IP packet (802.11 PHY limit 1500)')
    p.add_argument('--freq', type=float, default=2.484e9)
    p.add_argument('--samp-rate', type=float, default=20e6, help='802.11 channel width (Hz)')
    p.add_argument('--encoding', type=int, default=7, choices=range(8),
                   help='TX MCS: ' + ', '.join(f'{i}={n}' for i, n in enumerate(ENCODING_NAMES)))
    p.add_argument('--tx-gain', type=float, default=0.8, help='normalized TX gain')
    p.add_argument('--tx-amplitude', type=float, default=0.3,
                   help='baseband scale before the radio(s); keeps OFDM peaks below DAC full scale')
    p.add_argument('--frame-gap', type=int, default=680,
                   help='TX: zero samples after every frame (680 = DIFS at 20 MHz; the '
                        'gr-ieee802-11 receiver needs more than ~320)')
    p.add_argument('--rx-gain-db', type=float, default=35.0)
    p.add_argument('--rx-dc-tau', type=float, default=1e-3,
                   help='2 radios: time constant (s) of the DC removal at the channel '
                        'centre (0 = off)')
    p.add_argument('--rx-count', action=argparse.BooleanOptionalAction, default=True,
                   help='RX: print the decoded frames per second (costs CPU at high rates)')
    p.add_argument('--rx-capture', default='',
                   help='RX: also write the channel the PHY sees to this file (fc32)')
    p.add_argument('--rx-capture-seconds', type=float, default=2.0)
    p.add_argument('--rx-capture-skip', type=float, default=0.0,
                   help='seconds of the channel to let pass before the capture starts')
    p.add_argument('--rx-gain-plan', default='',
                   help='2 radios: per-radio RX gain "A,B" in dB (overrides --rx-gain-db); '
                        'for radios that receive at different levels, so neither clips')
    p.add_argument('--serial-a', default='30DBC3C', help='the radio (1) or radio A (2)')
    p.add_argument('--serial-b', default='30EDB63', help='radio B (2 radios)')
    p.add_argument('--phy-frontend', choices=('auto', 'blocks', 'fused'), default='auto',
                   help='RX Schmidl-Cox front-end; auto = fused when the loaded '
                        'gr-ieee802-11 has sync_short_fused (patched build)')
    p.add_argument('--chan-est', type=int, default=0, choices=range(4))
    p.add_argument('--sync-power-gate', type=float, default=4.0,
                   help='fused front-end: a detection also needs the window power this many '
                        'times above the recent floor (0 = off, as stock sync_short)')
    p.add_argument('--src-mac', type=parse_mac_addr, default='23:23:23:23:23:23')
    p.add_argument('--dst-mac', type=parse_mac_addr, default='42:42:42:42:42:42')
    p.add_argument('--bss-mac', type=parse_mac_addr, default='ff:ff:ff:ff:ff:ff')
    p.add_argument('--dsp-nice', type=int, default=5,
                   help='nice value for the flowgraph block threads, so the radio I/O '
                        'threads win when the CPU is short (0 = leave them alone)')
    args = p.parse_args()
    if args.phy_frontend == 'auto':
        args.phy_frontend = 'fused' if hasattr(ieee802_11, 'sync_short_fused') else 'blocks'

    print(f"[{args.role}] tun={args.tun} rate={args.samp_rate / 1e6:g} MHz radios={args.radios} "
          + (f"encoding={ENCODING_NAMES[args.encoding]}" if args.role == 'tx'
             else f"phy_frontend={args.phy_frontend}"), flush=True)
    tb = TunTx(args) if args.role == 'tx' else TunRx(args)

    def shutdown(sig=None, frame=None):
        tb.stop()
        tb.wait()
        sys.exit(0)

    signal.signal(signal.SIGINT, shutdown)
    signal.signal(signal.SIGTERM, shutdown)
    tb.start()
    if args.dsp_nice:
        time.sleep(0.5)  # block threads are named once they run
        n = len(deprioritize_dsp_threads(args.dsp_nice))
        print(f"[{args.role}] {n} block threads at nice {args.dsp_nice}", flush=True)
    print(f"[{args.role}] running", flush=True)
    tb.wait()


if __name__ == '__main__':
    main()
