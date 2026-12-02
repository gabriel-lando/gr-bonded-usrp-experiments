# Results: one radio vs two bonded radios per end (v0.1.0)

UDP goodput over an IEEE 802.11a/g link (64-QAM 3/4, 1500-byte IP packets)
between two machines, each end with one Ettus B210 or with two B210s bonded
by gr-bonded-usrp into one wider channel. Full campaign of 2026-12-01: every
configuration three times, single runs where noted. How the link is built and
how to run each test: [EXPERIMENTS.md §9](EXPERIMENTS.md#9-throughput-over-a-tun-link-udp-goodput).

## Summary

| | best single radio (61.44 MHz) | 2 + 2 radios, 80 MHz | 2 + 2 radios, 88 MHz |
|---|---|---|---|
| Machine 1 → Machine 2 | 127.6 Mb/s | **135.2 Mb/s (+6 %)** | 90.2 (receiver short of CPU) |
| Machine 2 → Machine 1 | 123.6 Mb/s | **145.2 Mb/s (+17 %)** | 143.6 Mb/s (+16 %) |

Medians of three runs; the gain is over the best single radio in the same
direction.

- **One B210 fills its own channel.** A B210 samples at most 61.44 MS/s; at
  that rate one radio per end carries 127.6 Mb/s, 99.5 % of what a channel
  full of these frames can hold (128.3 Mb/s). Up to 60 MHz, one radio and
  two bonded radios deliver the same (125 Mb/s at 60 MHz).
- **Bonding goes past the single radio's limit.** Two radios, each at 5/8 of
  the channel rate, carry an 80 MHz channel (50 MS/s per radio) and
  135–145 Mb/s, more than one B210 can sample.
- **The hosts cap the gain.** 80 MHz could hold 167 Mb/s. The receiver on
  Machine 2 runs out of CPU at 80 MHz (about 100 radio overflows per run)
  and fails at 88 MHz; above 88 MHz the transmitter falls behind too
  (thousands of underruns at 96 MHz). Machine 1 receiving keeps up to 88 MHz,
  where 64-QAM 3/4 reaches its SNR limit.

## Versions

Both machines ran the same code, with clean working trees except the scripts
listed:

| component | version |
|---|---|
| gr-bonded-usrp | `43a679d` (main) |
| gr-bonded-usrp-experiments | `b3a4e8d` (main) + `throughput_test.sh`, `demo_throughput.sh` and `bench/gr-ieee802-11-perf.patch` as committed with this document; Machine 2 runs only `wifi_tun_link.py`, `udp_load.py` and `tun_ctl.sh`, unchanged since `b3a4e8d` |
| gr-ieee802-11 | `maint-3.10` `ad0598e` + [`bench/gr-ieee802-11-perf.patch`](../bench/gr-ieee802-11-perf.patch); same tree `e53b57d` on both machines (commits `31ee9d7` and `d60c9bc`, from `git am` on each) |
| GNU Radio, UHD | 3.10.12.0, 4.10.0 (`g2af4ddb9`) |
| hosts | AMD Ryzen 7 5700G (8 cores, 16 threads), Linux 6.8.0-147 (Machine 1) and 6.8.0-149 (Machine 2), `amd-pstate-epp` with governor `performance`; both B210s of a machine on the same USB 3 controller |
| radios | Machine 1: 30DBC3C + 30EDB63; Machine 2: 30B56D6 + 30DBC3D; each pair shares a 10 MHz reference and PPS |
| campaign | 2026-12-01, 20:49–21:49 UTC, 15 s of traffic per run |

## What limits one radio

A B210 has two limits, as UHD reports them for these radios:

- **Sample rate: at most 61.44 MS/s** (the AD9361's maximum clock with one
  channel per radio; 62 MS/s is refused).
- **Analog filter: at most 56 MHz.** This is the "56 MHz of instantaneous
  bandwidth" of the B210's data sheet; UHD leaves the filter at 56 MHz at
  every sample rate used here.

The "channel width" in these tests is the sample rate. An 802.11a/g signal
uses subcarriers −26 to +26 of 64, so it occupies 53/64 of the sample rate:
a 60 MHz channel (60 MS/s) occupies 49.7 MHz of spectrum and a 61.44 MHz one
50.9 MHz, both inside the 56 MHz filter. That is why one radio works above
56 MHz: what never exceeds 56 MHz is the spectrum the signal occupies, not
the sample rate. The real limit of one radio is its 61.44 MS/s.

Earlier measurements put one radio's limit at 45–50 MHz for reasons that
were not the radio:

1. **Host CPU.** The stock gr-ieee802-11 receiver keeps up with about
   38 Mb/s whatever the width; before the PHY patch was complete, one radio
   above 45 MHz lost samples.
2. **Receiver choice.** The single-radio tests received on Machine 2's
   30B56D6, which hears the transmitter about 13 dB weaker than its
   neighbour; above 50 MHz the same power spread over a wider channel left it
   short of SNR (82 Mb/s at 60 MHz). Machine 2's 30DBC3D at 22 dB carries
   the full 60 MHz channel (at 35 dB it saturates and decodes nothing).
3. **Transmit amplitude.** 0.4 was tuned for two radios, each carrying half
   the band; one radio at 0.4 distorts (112 instead of 125 Mb/s at 60 MHz).
   One radio now uses 0.3.

`throughput_test.sh` now picks the best receiver and gain for one radio in
each direction (30DBC3D at 22 dB on Machine 2, 30EDB63 at 35 dB on
Machine 1) and 0.4 only for two transmitting radios above 60 MHz.

Two bonded radios share the channel, each at 5/8 of its rate, so the bonded
channel can reach 98 MHz (61.44 MS/s per radio) and occupy 81 MHz of
spectrum, more than one radio's filter passes. Here the hosts stop it first,
at 80–88 MHz.

## Method

- A TUN interface on each machine (10.80.11.1 and 10.80.11.2) is bridged to
  the 802.11 PHY by `wifi_tun_link.py`; the link is one-way, so `udp_load.py`
  offers a fixed UDP load (1472-byte payloads) on one end and counts what
  arrives on the other. Everything is run by `throughput_test.sh`.
- The offered load is above the link's capacity, so the goodput is the
  capacity the link actually reached; the loss column includes datagrams that
  did not fit in the transmitter's queue.
- **Capacity** is the most a channel full of these frames can carry: each
  frame takes 5641 samples (preamble, SIGNAL, 57 OFDM symbols of data, and
  680 idle samples the receiver needs between frames) and delivers 1472 bytes
  of UDP payload, so 41.75 Mb/s per 20 MHz. It ignores the signal quality,
  and there are no acknowledgements, retransmissions or contention on this
  one-way link.
- Drive levels and receivers are the script defaults: TX gain 0.9 above
  20 MHz, TX amplitude 0.3 (0.4 for two transmitting radios above 60 MHz);
  a two-radio receiver on Machine 2 uses `RX_A=30DBC3D RX_B=30B56D6
  RX_GAIN_PLAN=22,35`, on Machine 1 35 dB on both; a one-radio receiver as
  above. From 80 MHz the receiver does not count frames (`RX_COUNT=0`).

## All results

Goodput in Mb/s: median of three runs, (lowest–highest); loss is the median.

| setup | channel | capacity | load | Machine 1 → 2 | loss | Machine 2 → 1 | loss |
|---|---|---|---|---|---|---|---|
| 1 + 1 | 20 MHz | 41.8 | 45 | 41.2 (41.2–41.4) | 1.4 % | 39.4 (39.3–39.5) | 5.7 % |
| 1 + 1 | 40 MHz | 83.5 | 100 | 83.3 (83.2–83.3) | 0.3 % | 82.8 (80.5–83.0) | 0.8 % |
| 1 + 1 | 50 MHz | 104.4 | 120 | 104.2 (104.2–104.3) | 0.2 % | 100.6 (89.9–101.6) | 3.7 % |
| 1 + 1 | 56 MHz | 116.9 | 130 | 116.7 (116.6–116.7) | 0.2 % | 112.7 (97.0–113.3) | 3.6 % |
| 1 + 1 | 60 MHz | 125.3 | 140 | 124.7 (124.7–124.9) | 0.4 % | 120.0 (116.1–120.7) | 4.1 % |
| 1 + 1 | 61.44 MHz | 128.3 | 150 | **127.6** (127.5–127.7) | 0.5 % | **123.6** (123.2–123.7) | 3.6 % |
| 2 + 2 | 40 MHz | 83.5 | 100 | 83.4 (83.4–83.4) | 0.1 % | | |
| 2 + 2 | 60 MHz | 125.3 | 140 | 125.1 (125.1–125.1) | 0.1 % | 122.7 (118.0–123.8) | 2.1 % |
| 2 + 2 | 80 MHz | 167.0 | 180 | **135.2** (135.0–135.3) | 1.3 % | **145.2** (141.9–145.5) | 2.1 % |
| 2 + 2 | 88 MHz | 183.7 | 200 | 90.2 (87.9–97.4) | 38.8 % | 143.6 (142.0–145.0) | 3.5 % |
| 2 + 2 | 96 MHz | 200.4 | 220 | 43.9 (one run) | 72.8 % | 134.2 (one run) | 12.2 % |
| 2 TX → 1 RX | 40 MHz | 83.5 | 70 | 59.8 (59.0–60.6) | 14.6 % | | |
| 2 TX → 1 RX, receiver 30B56D6 | 40 MHz | 83.5 | 70 | 70.0 (70.0–70.0) | 0.0 % | | |
| 1 TX → 2 RX | 40 MHz | 83.5 | 70 | 45.5 (41.7–49.0) | 35.0 % | | |
| 1 + 1, stock PHY | 20 MHz | 41.8 | 45 | 5.8 (one run) | 86.2 % | | |
| 1 + 1, stock PHY, receiver 30B56D6 | 20 MHz | 41.8 | 45 | 36.7 (one run) | 11.7 % | | |
| 1 + 1, stock PHY, receiver 30B56D6 | 40 MHz | 83.5 | 100 | 37.9 (one run) | 54.4 % | | |
| 2 + 2, stock PHY | 60 MHz | 125.3 | 140 | 31.1 (one run) | 70.5 % | | |

Radio overflows per run on the receiver: none with one radio; 2–10 for two
radios at 60 MHz; 81–114 (Machine 2) and 50–55 (Machine 1) at 80 MHz;
186–253 at 88 MHz. At 96 MHz the transmitter had 18 722 (Machine 1) and
3 456 (Machine 2) underruns.

"Stock PHY" is gr-ieee802-11 without the patch (`PERF=0`): its receiver does
not keep up above ~38 Mb/s whatever the width, and with the strong receiver
its detector also triggers on the transmitter's LO leakage between frames,
which the patched detector's power gate rejects. The mixed rows ("2 TX →
1 RX", "1 TX → 2 RX") depend on which radios hear which: two transmitters
into 30B56D6 at 35 dB lose nothing, into 30DBC3D at 22 dB 15 %.

`demo_throughput.sh` with `WITH_60=1 WITH_88=1`, run at the end of the
campaign:

| direction | 1 radio, 60 MHz | 2 radios, 60 MHz | 2 radios, 80 MHz | 2 radios, 88 MHz |
|---|---|---|---|---|
| Machine 1 → 2 | 124.6 | 125.1 (+0 %) | 131.6 (+6 %) | 89.6 (−28 %) |
| Machine 2 → 1 | 112.2 | 121.4 (+8 %) | 147.7 (+32 %) | 138.8 (+24 %) |

The demo compares with one radio at 60 MHz, a few percent below the
61.44 MHz best; single runs vary more than the medians above (one radio
Machine 2 → 1 at 60 MHz: 116–121 in the campaign, 112 in the demo).

## Observations

- **A receiver crash fixed during this campaign.** About one start in eight
  of a bonded receiver crashed in `decode_mac` (gr-ieee802-11) right after an
  early radio overflow. Its count of copied symbols was never initialised
  (an upstream bug that the patch exposed by moving the large buffers out of
  the block). The fix is in the patch; no crash in about 140 runs since.
- **Machine 2 → Machine 1 depends on the channel.** In an earlier run the
  same afternoon, two radios in that direction gave 97–116 Mb/s at 60 MHz
  and 116–135 at 80 MHz; in this campaign 118–124 and 142–146. Repeating with
  the governor at `powersave` gave the same spread, so it was not CPU.
- **Where the CPU goes above 80 MHz.** Offline, the overlap reconstructor
  runs at 1.84× real time at 80 MHz, 1.63× at 88 and 1.50× at 96; the
  two-radio transmit chain (802.11 PHY plus `ofdm_splitter`) at about 113 MS/s
  of channel, 1.4× at 80 MHz and 1.2× at 96. Live, both share the 8 cores
  with the 802.11 PHY and UHD's streaming threads.

## Reproducing

From `gr-bonded-usrp-experiments` on Machine 1, with the patched PHY
installed as in [bench/README.md](../bench/README.md), each line is one run
(logs in `tput_logs/<TAG>/`):

```bash
RADIOS=1 RATE=61.44e6 LOADS=150 DUR=15 ./throughput_test.sh
DIRECTION=rev RADIOS=1 RATE=61.44e6 LOADS=150 DUR=15 ./throughput_test.sh
RADIOS=2 RATE=60e6 LOADS=140 DUR=15 ./throughput_test.sh
RX_COUNT=0 RADIOS=2 RATE=80e6 LOADS=180 DUR=15 ./throughput_test.sh
RX_COUNT=0 DIRECTION=rev RADIOS=2 RATE=80e6 LOADS=180 DUR=15 ./throughput_test.sh
RX_COUNT=0 DIRECTION=rev RADIOS=2 RATE=88e6 LOADS=200 DUR=15 ./throughput_test.sh
TX_RADIOS=2 RX_RADIOS=1 RATE=40e6 LOADS=70 DUR=15 ./throughput_test.sh
PERF=0 RADIOS=1 RATE=20e6 LOADS=45 DUR=15 RX_A=30B56D6 RX_B=30DBC3D RX_GAIN_DB=35 ./throughput_test.sh
./demo_throughput.sh            # 1 radio at 60 MHz vs 2 radios at 80 MHz
```

The other rows change only `RATE`, `LOADS` and `DIRECTION` as in the table.
