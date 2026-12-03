# Handover-Aware Post-Quantum QUIC Connection Establishment over LEO Satellite Networks

[![Deploy site to GitHub Pages](https://github.com/Yashcodes05/Post-Quantum-QUIC-Satellite-/actions/workflows/pages.yml/badge.svg)](https://github.com/Yashcodes05/Post-Quantum-QUIC-Satellite-/actions/workflows/pages.yml)

**Live site:** https://yashcodes05.github.io/Post-Quantum-QUIC-Satellite-/
**Report (v2.0):** [web](https://yashcodes05.github.io/Post-Quantum-QUIC-Satellite-/report/) · [PDF](reports/v2/report_v2.pdf) · [Markdown](reports/v2/report.md)
**All versions:** https://yashcodes05.github.io/Post-Quantum-QUIC-Satellite-/versions/

Advanced Computer Networks project by **Yash, Advait and Shashwat**.

## In one paragraph

Post-quantum (PQ) cryptography protects connections against future quantum computers, but its keys and signatures are large. Starlink-style LEO satellite links switch every user to a new satellite every 15 seconds (at 12, 27, 42 and 57 s past each minute), losing packets for a fraction of a second. We compare **RSA, ECC, PQ and PQ + our Handover-Aware Establishment scheme (HAE)** for QUIC handshakes over such a link. Algorithm sizes and timings are measured with liboqs and OpenSSL. The network is simulated packet by packet following RFC 9000/9002.

## Headline results (version 2.0, 20,000 simulated connections per set-up)

| Set-up over Starlink model | Mean | Slowest 1 % (p99) | Over 1 s | Quantum-safe |
|---|---|---|---|---|
| RSA-2048 certificates | 55.8 ms | 1,032 ms | 1.10 % | No |
| ECDSA P-256 certificates | 56.5 ms | 1,035 ms | 1.30 % | No |
| ML-KEM-768 + ML-DSA-65 | 103.4 ms | 1,077 ms | 1.54 % | Yes |
| **ML-KEM-768 + ML-DSA-65 with HAE** | **88.9 ms** | **287 ms** | **0.01 %** | **Yes** |

HAE consists of three standards-compliant changes:

1. **HAE-1** seeds the initial RTT with the known LEO path RTT.
2. **HAE-2** never fires a retransmission probe into a predicted handover window.
3. **HAE-3** has the client pre-pay QUIC's 3× amplification credit for the large PQ certificate flight.

See the report for the ablation, robustness study and limitations. This is a **simulation study**; validating it on a real QUIC stack and a real dish is the next step.

## Repository layout

```text
├── v2/                         # Version 2 research code (current)
│   ├── bench/                  # Crypto benchmark (C, liboqs + OpenSSL) and real X.509 chain sizes
│   │   └── results/            # Measured sizes/timings and certificate sizes (JSON)
│   ├── sim/                    # Packet-level QUIC handshake model, link model, HAE, experiment runner
│   └── results/results_v2.json # Every number used in the report and site
├── reports/
│   ├── v2/                     # Report v2.0: report.md and report_v2.pdf
│   └── build_report_html.py    # Renders the report into docs/report/
├── docs/                       # GitHub Pages site (current = v2)
│   ├── index.html              # Results site
│   ├── data/results_v2.json
│   ├── report/                 # Report as a web page
│   └── versions/               # Version index; v1/ = original site, unchanged apart from an "archived" banner
├── experiments/ scheme/ emulator/ analysis/ traces/ docker/   # Version 1 code, kept for the record
└── CHANGELOG.md
```

## Reproduce version 2

```bash
# Measure algorithms (needs liboqs 0.14.0 and OpenSSL 3 development headers)
cd v2/bench
gcc -O2 -o cryptobench cryptobench.c -loqs -lcrypto
./cryptobench 300 > results/crypto_results.jsonl
python3 certsizes.py results/crypto_results.jsonl results/cert_sizes.json

# Run every experiment (Python 3.10+, standard library only, about one minute on 2 cores)
cd ../sim
python3 run_experiments.py              # add --quick for a 10-second smoke run

# Rebuild the site data and the report page
cd ../..
python3 - <<'EOF'
import json
r = json.load(open('v2/results/results_v2.json'))
r['crypto'] = [json.loads(l) for l in open('v2/bench/results/crypto_results.jsonl')]
c = json.load(open('v2/bench/results/cert_sizes.json')); c.pop('method', None); r['certs'] = c
json.dump(r, open('docs/data/results_v2.json', 'w'), separators=(',', ':'))
EOF
python3 reports/build_report_html.py
python3 -m http.server 8080 --directory docs   # open http://localhost:8080
```

## Versions

| Version | Date | Git tag | Site |
|---|---|---|---|
| 2.0 (current) | 3 Dec 2026 | `v2.0` | [/](https://yashcodes05.github.io/Post-Quantum-QUIC-Satellite-/) |
| 1.0 | Nov 2026 | `v1.0` | [/versions/v1/](https://yashcodes05.github.io/Post-Quantum-QUIC-Satellite-/versions/v1/) |

Version 1 numbers come from a simpler model and are superseded; they are kept for traceability. See [CHANGELOG.md](CHANGELOG.md).
