# Handover-Aware Post-Quantum QUIC Connection Establishment over LEO Satellite Networks

**Research report, version 2.0 (3 December 2026)**
Yash, Advait, Shashwat. Advanced Computer Networks project.
Code, data and live results: https://github.com/Yashcodes05/Post-Quantum-QUIC-Satellite-

---

## Summary

The internet is moving to post-quantum (PQ) cryptography because a large quantum computer would break RSA and elliptic-curve cryptography (ECC). PQ algorithms are fast to compute, but their keys and signatures are much larger. At the same time, more users connect through low-Earth-orbit (LEO) satellite networks such as Starlink, which switch every user to a new satellite on a fixed 15-second schedule. Each switch (a *handover*) brings a short burst of delay and packet loss.

We asked what happens when the two meet: a large PQ handshake in QUIC, the protocol behind HTTP/3, running into a satellite handover. We compared four set-ups: RSA, ECC, PQ, and PQ with our Handover-Aware Establishment scheme (HAE). Algorithm sizes and timings were measured with real cryptographic libraries. The network was simulated packet by packet, following the QUIC standards, over 20,000 connections per set-up.

Main findings:

1. A PQ handshake (ML-KEM-768 + ML-DSA-65) sends about **16.3 KB** from the server, against **1.8 KB** for ECC and **2.7 KB** for RSA. Over the satellite link it takes **103 ms** on average, against **56–57 ms** for RSA and ECC.
2. Handovers hit every algorithm. About **1.1–1.5 %** of all connections take over one second, because standard QUIC waits about one second before resending a lost first packet. For a PQ handshake started at the moment of a handover, **72 %** take over one second.
3. HAE makes three standards-compliant changes that use the public handover schedule. It cuts the slowest 1 % of PQ handshakes from **1,077 ms to 287 ms** and the share over one second from **1.54 % to 0.01 %**. It costs about **3.6 KB** of extra upload per connection.
4. With HAE, PQ handshakes over Starlink have a better tail (p99 287 ms) than today's unmodified RSA and ECC handshakes (p99 about 1,030 ms).

---

## 1. Introduction

### 1.1 The problem

Every secure web connection starts with a handshake. The two sides agree on a secret key, and the server proves its identity with a certificate. Today both steps use RSA or ECC. Shor's algorithm [28] solves the mathematical problems behind both in polynomial time on a quantum computer. An attacker can also record encrypted traffic now and decrypt it later ("harvest now, decrypt later"), so key exchange must move to quantum-safe algorithms before such machines exist.

In August 2024 NIST published three PQ standards: ML-KEM for key establishment (FIPS 203) [1], and ML-DSA [2] and SLH-DSA [3] for signatures. They are secure against known quantum attacks and run quickly on ordinary processors. Their cost is size. An ML-DSA-65 signature is 3,309 bytes, against 72 bytes for ECDSA P-256 (Table 2).

Size matters most where packets are lost. LEO satellite networks lose packets in a regular pattern. Measurement studies found that Starlink re-assigns satellites to user dishes from a global controller every 15 seconds, at 12, 27, 42 and 57 seconds past each minute [8, 9]. Around each switch, latency spikes and loss rises [10].

QUIC [4] carries the TLS 1.3 handshake [6, 7] over UDP. It has two rules that make large handshakes fragile:

* **Anti-amplification limit.** Until the client's address is confirmed, a server may send at most three times the bytes it has received [4, §8.1]. A ClientHello fills one or two 1,200-byte datagrams, so the server may send only 3.6 or 7.2 KB at first. A 16 KB PQ flight must wait an extra round trip.
* **Probe timeout (PTO).** When a packet is lost before any round-trip time has been measured, RFC 9002 assumes an RTT of 333 ms, so the first retry fires after about one second, and each further retry waits twice as long [5, §6.2].

A single lost packet during a handover can therefore turn a 40 ms handshake into a one-second one.

### 1.2 Research questions

* **RQ1.** How do RSA, ECC and PQ handshakes compare on a Starlink-like link, in size, speed and reliability?
* **RQ2.** How much worse is a handshake that overlaps a handover, and why?
* **RQ3.** Can the endpoints use the public handover schedule to avoid most of the damage, without changing the protocol?
* **RQ4.** Which parts of such a scheme matter, and how robust is it when the link differs from our model?

### 1.3 Contributions

1. Measured sizes and compute times for RSA, ECC, ML-KEM, ML-DSA, Falcon and SLH-DSA, and real X.509 certificate chains for RSA and ECDSA, with PQ chain sizes derived from them (Section 4.1).
2. An open, packet-level model of the QUIC handshake (RFC 9000/9002) over a LEO link with scheduled handovers (Sections 4.2–4.3).
3. A four-way comparison of RSA, ECC, PQ and PQ + HAE (Section 5).
4. HAE, a handover-aware establishment scheme of three changes that need no new protocol messages, with an ablation study and a robustness study (Sections 6 and 5.4–5.6).
5. A design lesson: the first version's idea of delaying the start of a handshake costs more than it saves once recovery is handover-aware, so we replaced it (Section 5.3).

---

## 2. Background: RSA, ECC and post-quantum cryptography

### 2.1 RSA

RSA's security rests on the difficulty of factoring a large number into its two prime factors. TLS 1.3 no longer uses RSA to exchange keys; it is used only to sign, mostly in certificates. A 2,048-bit key gives about 112 bits of classical security. Signing is slow (about 355 µs in our measurement) but verifying is fast (27 µs), and keys and signatures are moderate in size (256-byte signature).

### 2.2 Elliptic-curve cryptography

ECC rests on the difficulty of the discrete logarithm on an elliptic curve. It gives the same classical security as RSA with much smaller keys. X25519 is the usual key exchange in TLS 1.3, and ECDSA P-256 or Ed25519 the usual signatures. A P-256 signature is about 72 bytes and a public key 65 bytes.

### 2.3 Why both fail against a quantum computer

Shor's algorithm factors integers and computes discrete logarithms, including on elliptic curves, in polynomial time [28]. A large enough quantum computer would therefore break RSA and ECC at every key size; making keys longer does not help. Symmetric ciphers such as AES are only weakened (by Grover's algorithm) and stay safe with 256-bit keys.

### 2.4 Post-quantum algorithms

* **ML-KEM (FIPS 203, formerly Kyber)** is a key-encapsulation mechanism based on the Module Learning With Errors lattice problem. The client sends a public key and the server returns a ciphertext. Both are about 1 KB at level 3.
* **ML-DSA (FIPS 204, formerly Dilithium)** is a lattice-based signature. It is fast, but a level-3 signature is 3.3 KB and the public key 1.9 KB.
* **Falcon (to become FN-DSA)** is a lattice signature with much smaller signatures (about 660 bytes) but complex, slow key generation.
* **SLH-DSA (FIPS 205, formerly SPHINCS+)** relies only on hash functions, the most conservative assumption, but signatures are 7.9–17 KB and signing is slow.
* **Hybrid key exchange** (for example X25519MLKEM768, now used by major browsers) combines a classical and a PQ algorithm, so the connection is safe if either one holds.

### 2.5 Comparison of the four set-ups

**Table 1. The four configurations compared in this study.** Handshake sizes are computed from measured component sizes; timings and network results are from Sections 4 and 5.

| | RSA (today) | ECC (today) | Post-quantum | Post-quantum + HAE |
|---|---|---|---|---|
| Key exchange | X25519 | X25519 | ML-KEM-768 | ML-KEM-768 |
| Certificates and signature | RSA-2048 | ECDSA P-256 | ML-DSA-65 | ML-DSA-65 |
| Safe against quantum computers | No | No | Yes | Yes |
| ClientHello | 366 B (1 datagram) | 366 B (1 datagram) | 1,518 B (2 datagrams) | 1,518 B + 3 padding datagrams |
| Server first flight | 2.7 KB (3 datagrams) | 1.8 KB (2 datagrams) | 16.3 KB (15 datagrams) | 16.3 KB (15 datagrams) |
| Exceeds 3× amplification limit | No | No | Yes (limit 7.2 KB) | Credit raises the limit to 18 KB |
| Crypto time, server / client | 0.45 / 0.17 ms | 0.11 / 0.28 ms | 0.06 / 0.08 ms | 0.06 / 0.08 ms |
| Mean handshake over Starlink model | 55.8 ms | 56.5 ms | 103.4 ms | 88.9 ms |
| Slowest 1 % (p99) | 1,032 ms | 1,035 ms | 1,077 ms | 287 ms |
| Share over 1 s | 1.10 % | 1.30 % | 1.54 % | 0.01 % |

**Why PQ is better and where it hurts.** PQ algorithms are the only option of the four that stays secure against a quantum attacker, and on a CPU they are as fast as or faster than RSA and ECC. Their weakness is size: about nine times more bytes on the wire than ECC. Over a satellite link that size costs an extra round trip (amplification limit and initial congestion window) and many more packets that can be lost in a handover. HAE leaves the cryptography untouched and targets exactly those network costs.

### 2.6 QUIC handshake essentials

A QUIC client sends its ClientHello in Initial packets, each padded to at least 1,200 bytes. The server answers with its ServerHello in an Initial packet, then EncryptedExtensions, Certificate, CertificateVerify and Finished in Handshake packets. The client can decrypt Handshake packets only after it has the ServerHello. The server's address check ends when it receives a Handshake packet from the client. Until then the 3× limit applies. Separately, the server may not have more than an initial congestion window of 10 full packets (12,000 bytes) in flight [5, §7.2].

---

## 3. Related work and novelty

**Table 3. Closest prior work and how this study differs** (literature search, 3 December 2026).

| Work | What it studies | Handover model | What it lacks for our question |
|---|---|---|---|
| StarQUIC [11], SaTCP [13], StarTCP [12], AHD [14] | Congestion control for TCP/QUIC data transfer over Starlink; use the 15 s pattern to avoid needless window cuts or stall during handovers | Starlink 15 s schedule or detection | No post-quantum crypto; focus on data transfer after the handshake |
| PQ-WireGuard and PQ-IPsec over LEO [15] | PQ VPN handshakes under emulated satellite conditions | Static snapshots, no handovers | No QUIC; no handover timing; no mitigation |
| Kwon and Yoon, SpaceSec 2026 [16] | PQ certificate fragmentation over LEO in ns-3 | Single reconnect to a new station | TCP only; no schedule; recommends Falcon |
| Mutlugun et al. [17] | PQ IKEv2 over satellite links | Delay and loss only | No handovers, no QUIC |
| Eichen et al. [18] | Pre-shared-key DTLS for constrained and non-terrestrial networks | Motivational only | No simulation of handovers |
| Montenegro et al. [19], Raavi et al. [20], Sikeridis et al. [21] | PQ in TLS and QUIC on terrestrial networks | None | No satellite link |
| Indian work: IIT Bombay / IIT Gandhinagar [24], IIT Jammu [25] | PQ in mTLS under varied network conditions; PQ readiness of Indian and global domains | None | No satellite or QUIC handshake study |

Two lines of work exist side by side: handover-aware transport for LEO data transfer, and PQ handshake performance studies. We found no published work that studies post-quantum QUIC connection establishment against the Starlink handover schedule, or that proposes handover-aware handshake recovery. HAE-2 shares its core intuition, using the known handover times, with StarTCP and StarQUIC, and we credit them for it. Our contribution is applying it to the handshake phase, where QUIC has no RTT estimate and is bound by the amplification limit, and combining it with PQ-specific fixes. This statement reflects published, searchable work only; work under review elsewhere may exist.

---

## 4. Method

### 4.1 Measuring the algorithms

We built liboqs 0.14.0 [26] and wrote a C benchmark (`v2/bench/cryptobench.c`) that runs each operation 300 times and reports the median, next to OpenSSL 3.0.13 for RSA, ECDSA, Ed25519, X25519 and P-256 ECDH. All runs checked correctness (shared secrets match, signatures verify). The machine was one core of an Intel Xeon at 2.3 GHz.

**Table 2. Measured sizes and times** (bytes; microseconds, median of 300 runs).

| Algorithm | Quantum-safe | Public key | Signature / ciphertext | Sign or encaps | Verify or decaps |
|---|---|---|---|---|---|
| RSA-2048 (PSS) | No | 294 (SPKI) | 256 | 354.7 | 27.5 |
| ECDSA P-256 | No | 65 | 72 | 21.4 | 61.7 |
| X25519 | No | 32 | 32 | 53.4 (keygen) | 38.1 (derive) |
| ML-KEM-768 | Yes | 1,184 | 1,088 | 7.6 | 8.9 |
| ML-DSA-44 | Yes | 1,312 | 2,420 | 34.3 | 13.8 |
| ML-DSA-65 | Yes | 1,952 | 3,309 | 56.8 | 21.7 |
| ML-DSA-87 | Yes | 2,592 | 4,627 | 74.7 | 33.3 |
| Falcon-512 | Yes | 897 | 661 (max 752) | 174.3 | 33.8 |
| SLH-DSA-128s (SPHINCS+) | Yes | 32 | 7,856 | 137,911.8 | 215.9 |

The sizes match the published parameter sets [1–3].

**Certificates.** With the Python `cryptography` library we built real three-level chains (root, intermediate, leaf) with typical Web-PKI extensions (subject alternative names, key usage, extended key usage, key identifiers, OCSP and CA-issuer URLs, policies). Leaf and intermediate DER sizes were 1,080 and 1,095 bytes for RSA-2048, and 684 and 699 bytes for ECDSA P-256. For PQ chains we kept the measured ECDSA overhead (names, validity, extensions: 519 and 534 bytes) and replaced the ECDSA key and signature with the PQ ones, with their ASN.1 wrapping. This gives 5,809 + 5,824 bytes for an ML-DSA-65 leaf and intermediate.

### 4.2 Satellite link model

Each trial draws an independent link (`v2/sim/link_model.py`):

* Handovers at 12, 27, 42 and 57 s past every minute [8, 9].
* Each handover disrupts the link for 0.10–0.40 s (uniform), with 50 % loss and 20–80 ms extra RTT.
* Between handovers, base RTT of 25–45 ms, a new value per satellite slot, plus exponential jitter (mean 2 ms) and 0.2 % background loss.
* Uplink 20 Mbit/s, downlink 100 Mbit/s.

With these settings the long-run loss is about 1 %, in line with the roughly 1.4 % "micro-loss", mostly at handovers, reported for Starlink [10]. Section 5.6 varies every one of these values.

### 4.3 QUIC handshake model

`v2/sim/quic_sim.py` is a discrete-event model of both endpoints. It splits the ClientHello and server flight into 1,200-byte datagrams with 60 bytes of packet overhead. It enforces the 3× limit and the 10-packet initial window, buffers Handshake packets until the ServerHello arrives, and detects loss by packet threshold (3) and time threshold (9/8 RTT). It runs PTO timers with exponential backoff and an initial RTT of 333 ms, sends client anti-deadlock probes, and arms no server PTO while blocked by the amplification limit, all as in RFC 9002 [5]. Crypto time from Table 2 is added at both ends. A handshake is complete when the client holds and has verified the whole server flight. Time is counted from the moment the application asks to connect.

Simplifications: no 0-RTT resumption, no Retry, no congestion-window reduction during the handshake, and no IP fragmentation (QUIC never fragments).

### 4.4 Experiments

* **Main comparison:** 20,000 connections per set-up, start times uniform over a minute, each with its own link. Also 5,000 per set-up on a terrestrial link (30 ms RTT, 0.1 % loss, no handovers).
* **Handover sweep:** 400 connections at each of 37 start offsets from −1.0 to +0.8 s around a handover.
* **Ablation:** 20,000 connections for each subset of HAE.
* **All PQ combinations:** 5,000 connections each.
* **Robustness:** 5,000 connections per value of handover loss, handover length, background loss, base RTT, schedule jitter, HAE guard and HAE seed.

The full run takes about one minute and is deterministic (`python3 run_experiments.py`).

---

## 5. Results

### 5.1 RQ1: four-way comparison

**Table 4. Handshake time over the Starlink model** (20,000 connections each).

| Set-up | Mean | Median | p95 | p99 | Over 1 s | Upload / download bytes |
|---|---|---|---|---|---|---|
| RSA-2048 | 55.8 ms | 42.1 ms | 54.0 ms | 1,032 ms | 1.10 % | 1,963 / 2,927 |
| ECC P-256 | 56.5 ms | 41.1 ms | 53.1 ms | 1,035 ms | 1.30 % | 1,700 / 1,883 |
| ML-KEM-768 + ML-DSA-65 | 103.4 ms | 85.5 ms | 109.5 ms | 1,077 ms | 1.54 % | 4,137 / 18,090 |
| **PQ + HAE** | **88.9 ms** | **83.9 ms** | **106.1 ms** | **287 ms** | **0.01 %** | 7,741 / 19,461 |
| Terrestrial reference: PQ | 77.3 ms | 73.9 ms | 83.3 ms | 101 ms | 0.24 % | 4,100 / 18,006 |

Three things stand out. First, the median PQ handshake takes about one extra round trip (85.5 vs 41–42 ms), because its 16 KB flight exceeds both the 7.2 KB amplification budget (in 100 % of runs) and the 12 KB initial window. Second, the tail is set by handovers, not by algorithm: RSA, ECC and PQ all have a p99 just above one second, the length of QUIC's first retry timer. Third, HAE removes that tail. PQ + HAE has a p99 of 287 ms, better than today's RSA and ECC.

### 5.2 RQ2: what a handover does

When a PQ handshake starts exactly at a handover, its mean time is 913 ms, and 72 % of such handshakes take over one second. RSA (784 ms) and ECC (809 ms) suffer almost as much. The damage lasts while the disruption lasts. Starting 0.3 s after the handover gives 265 ms for PQ, and starting 0.4 s after gives normal times. With HAE, the same start times give 400, 115 and 85 ms, and at most 0.5 % of handshakes exceed one second at any offset.

The cause is the first timeout. When the ClientHello or the server's first packets are lost, neither side has measured the RTT yet, so the retry waits 3 × 333 ms ≈ 1 s. If the retry also falls inside the disruption, the next one waits 2 s.

### 5.3 Design study: why the start gate was dropped

Version 1 of this project proposed a *start gate*: delay a new handshake until the predicted handover window has passed. In version 2 we tested it against alternatives on the same 20,000 connections:

| Variant | Mean | p95 | p99 | Worst | Over 1 s |
|---|---|---|---|---|---|
| Standard QUIC | 104.7 ms | 108.9 ms | 1,080 ms | 3,096 ms | 1.70 % |
| Start gate only (v1 idea) | 101.1 ms | 134.1 ms | 569 ms | 1,496 ms | 0.34 % |
| HAE (final) | 89.0 ms | 106.4 ms | 290 ms | 816 ms | 0.00 % |
| HAE + start gate | 91.2 ms | 108.2 ms | 377 ms | 816 ms | 0.00 % |

The gate helps, but it charges every connection near a handover a fixed wait (4 % are delayed, 12 ms on average), and it raises p95 by 25 ms. Once retries are handover-aware, a handshake that starts at once and loses a packet recovers about when a delayed one would have started. The gate then only adds delay. This confirms the weakness the first version showed and explains it.

### 5.4 RQ4: ablation

| Variant (PQ, 20,000 connections each) | Mean | p99 | Worst | Over 1 s | Extra upload |
|---|---|---|---|---|---|
| Standard QUIC | 104.7 ms | 1,080 ms | 3,096 ms | 1.70 % | — |
| HAE-3 amplification credit only | 102.6 ms | 1,082 ms | 3,067 ms | 1.68 % | +3.6 KB |
| HAE-1 seeded initial RTT only | 91.3 ms | 278 ms | 1,571 ms | 0.03 % | none |
| HAE-1 + HAE-2 | 91.1 ms | 305 ms | 1,571 ms | 0.01 % | none |
| HAE-1 + HAE-2 + HAE-3 (HAE) | 89.0 ms | 290 ms | 816 ms | 0.00 % | +3.6 KB |

HAE-1 is the largest single gain: a known RTT turns a one-second first retry into one of about 135 ms. HAE-2 removes the remaining retries that would be wasted inside a handover, cutting the cases over 1 s from 0.03 % to 0.01 %. Combined with HAE-3 it halves the worst case. HAE-3 alone barely helps, because the 10-packet initial window still forces a second round. It pays off when it removes the last extra round trip. For ML-KEM-512 + Falcon-512, HAE cuts the mean from 95.8 to 49.4 ms, because the whole 5.9 KB flight then fits in the first round.

### 5.5 All PQ combinations

| Combination | Server flight | Mean: standard → HAE | p99: standard → HAE |
|---|---|---|---|
| ML-KEM-512 + Falcon-512 | 5.9 KB | 95.8 → 49.4 ms | 1,060 → 234 ms |
| ML-KEM-768 + ML-DSA-44 | 12.3 KB | 100.8 → 85.2 ms | 1,069 → 250 ms |
| X25519MLKEM768 + ML-DSA-44 | 12.4 KB | 101.0 → 85.3 ms | 1,069 → 251 ms |
| ML-KEM-768 + ML-DSA-65 | 16.3 KB | 102.5 → 88.5 ms | 1,072 → 276 ms |
| ML-KEM-1024 + ML-DSA-87 | 22.0 KB | 108.7 → 90.9 ms | 1,074 → 281 ms |
| ML-KEM-768 + SLH-DSA-128s | 26.1 KB | 276.0 → 235.3 ms | 1,225 → 438 ms |

Every combination gains. SLH-DSA is slowest mainly because signing takes 138 ms on the server.

### 5.6 Robustness

We changed one assumption at a time (5,000 connections per point, ML-KEM-768 + ML-DSA-65):

* **Handover loss 10–100 %:** standard p99 385–1,088 ms; HAE 228–357 ms, never above 0.02 % over 1 s.
* **Longest handover 0.2–1.2 s:** HAE stays strong while disruptions last up to about 0.6 s (p99 478 ms). At 1.2 s, far beyond its 0.25 s guard, its p99 reaches 1,020 ms and 1.1 % exceed one second, still better than standard (4.3 %).
* **Background loss 0–2 %:** HAE p99 284–376 ms; standard rises from 1.5 % to 5.1 % over 1 s.
* **Base RTT 20–100 ms:** HAE p99 237–430 ms; standard about 1,060–1,170 ms.
* **Handover start jitter up to 0.2 s:** HAE p99 316–337 ms; the schedule does not need to be exact.
* **HAE guard 0.10–0.60 s:** p99 243–548 ms. A guard near the true typical disruption works best, and a long guard wastes time.
* **HAE RTT seed 30–150 ms:** p99 302–533 ms. A seed close to the real RTT is best, but even a poor seed far beats 333 ms.

---

## 6. The HAE scheme

HAE needs two facts: that the path is a Starlink-like LEO link (a dish reports this, and a server can recognise the satellite operator's address range), and the public handover schedule. It changes timer behaviour and padding only; no new frames, no protocol extension, and it interoperates with unmodified peers.

**HAE-1 Seeded initial RTT.** Before the first RTT sample, use the known LEO path RTT (we use 45 ms, the 25–45 ms range plus margin) instead of 333 ms. RFC 9002 [5, §6.2.2] allows a previous RTT to be used. The first retry then fires after about 135 ms. The server applies the same seed for LEO clients.

**HAE-2 Handover-aligned PTO.** Predicted windows are [mark − 30 ms, mark + 250 ms] for each mark at 12, 27, 42 and 57 s. If a PTO would fire inside one, it is moved to the end of the window, and that move does not double the next timeout.

```
on PTO deadline d:
    w = predicted_window_containing(d)
    if w exists:
        reschedule PTO at w.end + 5 ms          # do not waste a probe in the outage
        keep pto_count unchanged
    else:
        send probe; pto_count += 1
```

**HAE-3 Amplification credit.** When the client offers a PQ key share, it expects a large certificate flight and adds padding datagrams to its first flight. That makes three times its bytes cover the expected flight, capped at the initial window: three extra 1,200-byte datagrams for ML-DSA-65. The cost is 3.6 KB of upload per new connection. Section 5.4 shows when it pays.

**Deployment.** HAE-1 and HAE-2 are local timer changes in a QUIC library such as quiche, ngtcp2 or msquic, enabled when the path is known to be LEO. HAE-3 is a client-side padding rule.

---

## 7. Limitations and threats to validity

* **Simulation, not measurement.** We did not run a real QUIC stack over a real dish. The model follows the RFCs, but real stacks differ in details such as ACK frequency, pacing and coalescing.
* **Modelled link.** Handover duration, loss and delay come from the literature, not our own traces. Section 5.6 shows the conclusions hold across wide ranges, but absolute numbers will shift.
* **Schedule dependence.** HAE-2 relies on Starlink's fixed timing. Obstructed or moving dishes also switch at other times [29, 30]. Other constellations may not publish or follow a fixed schedule.
* **Seeding risk.** With very slow server signing (SLH-DSA, 138 ms), the seeded client timer fires before the server can answer, causing about four spurious ClientHello resends per connection. A deployed seed should add the expected server compute time.
* **Certificate sizes for PQ** are derived, not issued by a real PQ certificate authority, and leave out extras such as Certificate Transparency timestamps.
* **Tuning on the same model.** The 0.25 s guard and 45 ms seed were chosen on this model. The robustness sweeps show the effect of other values, but they should be re-tuned on real traces.

---

## 8. Next steps toward publication

1. Implement HAE-1/2/3 in a real QUIC stack (quiche or ngtcp2 with liboqs) and replay our traces through Linux netem, using the Docker set-up already in the repository.
2. Capture real Starlink traces (or use public datasets [9]) and validate the link model.
3. Add 0-RTT resumption, Retry and certificate compression to the model.
4. Candidate venues: ACM LEO-NET workshop, NDSS SpaceSec workshop, IEEE COMSNETS (Bengaluru), IEEE ANTS (India), or a short paper at IEEE ICC/Globecom workshops.

---

## 9. Conclusion

Post-quantum handshakes are fast to compute but about nine times heavier to send than ECC, which costs an extra round trip and more exposure to loss. On Starlink-like links, the 15-second handover schedule causes rare but severe one-second stalls for every algorithm, and PQ handshakes are hit the most. Using the same public schedule, three small, standards-compliant changes (HAE) remove almost all of those stalls. The result is quantum-safe connections that are more reliable over satellite than today's classical ones.

---

## References

[1] NIST, FIPS 203: Module-Lattice-Based Key-Encapsulation Mechanism Standard, August 2024. https://csrc.nist.gov/pubs/fips/203/final
[2] NIST, FIPS 204: Module-Lattice-Based Digital Signature Standard, August 2024. https://csrc.nist.gov/pubs/fips/204/final
[3] NIST, FIPS 205: Stateless Hash-Based Digital Signature Standard, August 2024. https://csrc.nist.gov/pubs/fips/205/final
[4] J. Iyengar, M. Thomson (eds.), RFC 9000: QUIC: A UDP-Based Multiplexed and Secure Transport, 2021. https://www.rfc-editor.org/rfc/rfc9000
[5] J. Iyengar, I. Swett (eds.), RFC 9002: QUIC Loss Detection and Congestion Control, 2021. https://www.rfc-editor.org/rfc/rfc9002
[6] E. Rescorla, RFC 8446: The Transport Layer Security (TLS) Protocol Version 1.3, 2018. https://www.rfc-editor.org/rfc/rfc8446
[7] M. Thomson, S. Turner (eds.), RFC 9001: Using TLS to Secure QUIC, 2021. https://www.rfc-editor.org/rfc/rfc9001
[8] H. B. Tanveer et al., Making Sense of Constellations: Methodologies for Understanding Starlink's Scheduling Algorithms, arXiv:2307.00402, 2023. https://arxiv.org/abs/2307.00402
[9] J. Pan, J. Zhao, L. Cai, Measuring the Satellite Links of a LEO Network, IEEE ICC 2024. https://www.ece.uvic.ca/~cai/icc24.pdf
[10] G. Huston, Measuring Starlink Protocol Performance, APNIC, 2025. https://labs.apnic.net/presentations/store/2025-05-07-starlink-lacnic.pdf
[11] V. Kamel, J. Zhao, D. Li, J. Pan, StarQUIC: Tuning Congestion Control Algorithms for QUIC over LEO Satellite Networks, ACM LEO-NET 2024. https://doi.org/10.1145/3636534.3696227
[12] StarTCP: Handover-aware Transport Protocol for Starlink, ACM APNet 2024. https://doi.org/10.1145/3663408.3665803
[13] X. Cao, X. Zhang, SaTCP: Link-Layer Informed TCP Adaptation for Highly Dynamic LEO Satellite Networks, IEEE INFOCOM 2023. https://par.nsf.gov/servlets/purl/10467350
[14] N. B. M. Shukeri et al., Adaptive Handover Detection for QUIC over LEO Satellite Networks, 2026. https://eprints.gla.ac.uk/390916/
[15] G. H. Hong, Y. Lee, C. Lee, J. H. Park, Experimental evaluation of PQ-WireGuard and PQ-IPsec over LEO satellite networks, ICT Express, 2026. https://doi.org/10.1016/j.icte.2026.03.005
[16] Y. E. Kwon, J. W. Yoon, The 1-RTT Penalty: Quantifying the Recurring Cost of PQC Fragmentation in LEO Handovers and ISLs, NDSS SpaceSec 2026. https://www.ndss-symposium.org/wp-content/uploads/spacesec26-9.pdf
[17] A. Mutlugun, Y. Hanna, K. Akkaya, Performance Evaluation of Quantum-Resistant IKEv2 Protocol for Satellite Networking Environments, IEEE VCC 2024. https://doi.org/10.1109/VCC63113.2024.10914395
[18] E. Eichen, S. Llosa, Y. Chen, S. Ha, Practical Post-Quantum Cryptography for Bandwidth Constrained or Non-Terrestrial Networks, and Power Constrained Devices, arXiv:2607.23007, 2026. https://arxiv.org/abs/2607.23007
[19] J. A. Montenegro, R. Rios, J. Bonilla, Comparative Analysis of Post-Quantum Handshake Performance in QUIC and TLS Protocols, Computer Networks 275:111957, 2025. https://doi.org/10.1016/j.comnet.2025.111957
[20] M. Raavi, S. Wuthier, P. Chandramouli, X. Zhou, S.-Y. Chang, QUIC Protocol with Post-Quantum Authentication, 2022. https://par.nsf.gov/servlets/purl/10423198
[21] D. Sikeridis, P. Kampanakis, M. Devetsikiotis, Post-Quantum Authentication in TLS 1.3: A Performance Study, NDSS 2020. https://eprint.iacr.org/2020/071
[22] P. Kampanakis et al., Vision Paper: Do We Need to Change Some Things? Open Questions Posed by the Upcoming Post-Quantum Migration to Existing Standards and Deployments, IACR ePrint 2023/266. https://eprint.iacr.org/2023/266
[23] M. Nawrocki et al., On the Interplay between TLS Certificates and QUIC Performance, ACM CoNEXT 2022. https://arxiv.org/abs/2211.02421
[24] Rahul, M. K. Hanawal, Saravanan V, S. G. Kulkarni, K. T. Reddy, PQC Migration: End-to-End Performance Profiling of Post Quantum Cryptographic Algorithms in mTLS, arXiv:2611.21206, 2026. https://arxiv.org/abs/2611.21206
[25] V. M. Dubey, G. Varshney, Measurement Study of Post-Quantum Readiness of Internet: 2026, arXiv:2606.16473, 2026. https://arxiv.org/abs/2606.16473
[26] Open Quantum Safe project, liboqs. https://openquantumsafe.org/liboqs/
[27] C. Turino, W. J. Buchanan, O. Lo, C. Thuemmler, PQC-LEO: An Evaluation Framework for Post-Quantum Cryptographic Algorithms, arXiv:2603.06149, 2026. https://arxiv.org/abs/2603.06149
[28] P. W. Shor, Algorithms for Quantum Computation: Discrete Logarithms and Factoring, IEEE FOCS 1994.
[29] Starlink under obstruction: responsive routing in LEO satellite networks, OASIcs NINeS 2026. https://drops.dagstuhl.de/storage/01oasics/oasics-vol139-nines2026/OASIcs.NINeS.2026.7/OASIcs.NINeS.2026.7.pdf
[30] Demystifying Starlink Network Performance under Vehicular Mobility with Dynamic Beam Switching, arXiv:2601.13790, 2026. https://arxiv.org/abs/2601.13790

---

## Appendix A. Reproducing the results

```
# 1. Measure algorithms (needs liboqs 0.14.0 and OpenSSL 3)
cd v2/bench
gcc -O2 -o cryptobench cryptobench.c -loqs -lcrypto
./cryptobench 300 > results/crypto_results.jsonl
python3 certsizes.py results/crypto_results.jsonl results/cert_sizes.json

# 2. Run every experiment (standard library only, about one minute)
cd ../sim
python3 run_experiments.py            # writes v2/results/results_v2.json
```

## Appendix B. Originality statement

All text in this report was written for this project. Facts taken from other work are cited, and no passage is copied from a source. Every number in Sections 4 and 5 is produced by the code in this repository and can be regenerated with Appendix A. Version 1 of the project, including its earlier numbers, is kept unchanged under `docs/versions/v1/` and git tag `v1.0`.
