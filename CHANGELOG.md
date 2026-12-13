# Changelog

## 2.0 — 3 December 2026

**New research code (`v2/`)**
- Crypto benchmark in C against liboqs 0.14.0 and OpenSSL 3.0.13: real sizes and median timings for RSA-2048/3072, ECDSA P-256, Ed25519, X25519, P-256 ECDH, ML-KEM-512/768/1024, ML-DSA-44/65/87, Falcon-512/1024 and SPHINCS+ (SLH-DSA) 128s/128f.
- Real three-level X.509 certificate chains for RSA and ECDSA. PQ chain sizes are derived from them using the measured key and signature sizes.
- New packet-level QUIC handshake model (RFC 9000/9002): 1,200-byte datagrams, 3× anti-amplification, 10-packet initial window, packet and time-threshold loss detection, PTO with backoff and the 333 ms initial RTT, client anti-deadlock probes.
- New Starlink-like link model with per-trial randomness and published-schedule handovers.
- Four-way comparison: RSA, ECC, PQ, PQ + HAE. Also an ablation, a handover-offset sweep, all PQ combinations and seven robustness sweeps.

**Scheme redesigned (HAE)**
- The v1 start gate (delay the handshake past a handover) is no longer part of the scheme. The v2 design study shows it adds about 25 ms to p95 and helps less than recovery-side changes. It remains in the ablation.
- New components: HAE-1 seeded initial RTT, HAE-2 handover-aligned PTO, HAE-3 amplification credit.
- v1's "profile switching to Falcon near a handover" is replaced by reporting each PQ combination separately.

**Site and report**
- New results site at `docs/` and a full report (`reports/v2/`, also at `docs/report/`).
- Version 1 site moved unchanged to `docs/versions/v1/` with an "archived" banner. v1 scripts now write to that folder.

**Corrections to v1 text**
- The v1 README listed "SatPipe" among prior LEO transport work; we could not find that paper and removed it. Verified prior work is cited in the report.

## 1.0 — November 2026

- First prototype: simplified handshake simulator, Starlink 15 s trace, tc/netem replay in Docker, handover-aware scheme (start gate, adaptive PTO, profile switching), interactive analyzer on GitHub Pages.
