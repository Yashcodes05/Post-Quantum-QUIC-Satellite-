"""Handshake byte budgets for each cryptographic configuration.

Every size here is derived from measured data in v2/bench/results:
  * key-share, ciphertext, public-key and signature sizes measured with
    liboqs 0.14.0 and OpenSSL 3.0.13 (crypto_results.jsonl)
  * X.509 certificate DER sizes from real 3-level chains built with typical
    Web-PKI extensions (cert_sizes.json)
  * compute times are medians measured on the same machine

TLS 1.3 message framing follows RFC 8446. QUIC packet framing follows RFC 9000.
"""
from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass, asdict

HERE = os.path.dirname(os.path.abspath(__file__))
BENCH = os.path.join(HERE, "..", "bench", "results")

MAX_DATAGRAM = 1200        # RFC 9000 §14: smallest allowed maximum datagram size; used before PMTU discovery
PACKET_OVERHEAD = 60       # QUIC long header + packet number + AEAD tag + CRYPTO frame header (approx.)
CRYPTO_PER_DATAGRAM = MAX_DATAGRAM - PACKET_OVERHEAD

CLIENT_HELLO_BASE = 330    # ClientHello without key share: SNI, ALPN h3, sig algs, groups, QUIC transport params
SERVER_HELLO_BASE = 90     # ServerHello without key share
ENCRYPTED_EXTENSIONS = 110 # ALPN + QUIC transport parameters
FINISHED = 4 + 32          # handshake header + HMAC-SHA256


def _load():
    crypto = {}
    with open(os.path.join(BENCH, "crypto_results.jsonl")) as fh:
        for line in fh:
            row = json.loads(line)
            crypto[row["name"]] = row
    with open(os.path.join(BENCH, "cert_sizes.json")) as fh:
        certs = json.load(fh)
    return crypto, certs


CRYPTO, CERTS = _load()

# --- key exchange groups: (client key share bytes, server key share bytes, client us, server us)
def _kex(name):
    if name == "X25519":
        r = CRYPTO["X25519"]
        return dict(client_share=32, server_share=32,
                    client_us=r["keygen_us"] + r["derive_us"], server_us=r["keygen_us"] + r["derive_us"])
    if name == "X25519MLKEM768":  # hybrid, as deployed by major browsers
        x, k = CRYPTO["X25519"], CRYPTO["ML-KEM-768"]
        return dict(client_share=32 + k["public_key"], server_share=32 + k["ciphertext"],
                    client_us=x["keygen_us"] + x["derive_us"] + k["keygen_us"] + k["decaps_us"],
                    server_us=x["keygen_us"] + x["derive_us"] + k["encaps_us"])
    k = CRYPTO[name]
    return dict(client_share=k["public_key"], server_share=k["ciphertext"],
                client_us=k["keygen_us"] + k["decaps_us"], server_us=k["encaps_us"])


# --- authentication: certificate chain (leaf + intermediate) and CertificateVerify signature
def _auth(name):
    if name == "RSA-2048":
        c, r = CERTS["RSA-2048"], CRYPTO["RSA-2048 (PSS)"]
        return dict(leaf=c["leaf_der"], inter=c["intermediate_der"], sig=256,
                    sign_us=r["sign_us"], verify_us=r["verify_us"])
    if name == "ECDSA-P256":
        c, r = CERTS["ECDSA-P256"], CRYPTO["ECDSA-P256"]
        return dict(leaf=c["leaf_der"], inter=c["intermediate_der"], sig=72,
                    sign_us=r["sign_us"], verify_us=r["verify_us"])
    key = {"SLH-DSA-128s": "SPHINCS+-SHA2-128s-simple", "SLH-DSA-128f": "SPHINCS+-SHA2-128f-simple"}.get(name, name)
    c, r = CERTS["pq"][key], CRYPTO[key]
    return dict(leaf=c["leaf_der"], inter=c["intermediate_der"], sig=c["signature"],
                sign_us=r["sign_us"], verify_us=r["verify_us"])


@dataclass(frozen=True)
class Profile:
    key: str
    label: str
    family: str            # RSA | ECC | PQ | Hybrid
    kex: str
    auth: str
    quantum_safe: bool
    nist_level: str
    client_hello: int
    server_hello: int
    certificate_msg: int
    certificate_verify: int
    server_flight: int     # total TLS bytes the server must send before the client can finish
    client_datagrams: int
    server_datagrams: int
    server_proc_ms: float  # server crypto time (KEM encaps or DH + CertificateVerify signing)
    client_proc_ms: float  # client crypto time (decaps/DH + 3 signature verifications)

    def as_dict(self):
        return asdict(self)


def build(key, label, family, kex, auth, quantum_safe, nist_level):
    k, a = _kex(kex), _auth(auth)
    ch = CLIENT_HELLO_BASE + 4 + k["client_share"]
    sh = SERVER_HELLO_BASE + 4 + k["server_share"]
    cert_msg = 4 + 1 + 3 + (3 + a["leaf"] + 2) + (3 + a["inter"] + 2)
    cv = 4 + 2 + 2 + a["sig"]
    flight = sh + ENCRYPTED_EXTENSIONS + cert_msg + cv + FINISHED
    return Profile(
        key=key, label=label, family=family, kex=kex, auth=auth,
        quantum_safe=quantum_safe, nist_level=nist_level,
        client_hello=ch, server_hello=sh, certificate_msg=cert_msg, certificate_verify=cv,
        server_flight=flight,
        client_datagrams=math.ceil(ch / CRYPTO_PER_DATAGRAM),
        server_datagrams=math.ceil(flight / CRYPTO_PER_DATAGRAM),
        server_proc_ms=(k["server_us"] + a["sign_us"]) / 1000.0,
        client_proc_ms=(k["client_us"] + 3 * a["verify_us"]) / 1000.0,
    )


PROFILES = {p.key: p for p in [
    build("rsa", "RSA-2048 certificates (X25519 key exchange)", "RSA", "X25519", "RSA-2048", False, "~112-bit classical"),
    build("ecc", "ECDSA P-256 certificates (X25519 key exchange)", "ECC", "X25519", "ECDSA-P256", False, "128-bit classical"),
    build("pq", "ML-KEM-768 + ML-DSA-65", "PQ", "ML-KEM-768", "ML-DSA-65", True, "NIST level 3"),
    # extra post-quantum variants for the explorer
    build("pq_hybrid44", "X25519MLKEM768 hybrid + ML-DSA-44", "Hybrid", "X25519MLKEM768", "ML-DSA-44", True, "NIST level 1-2"),
    build("pq_mldsa44", "ML-KEM-768 + ML-DSA-44", "PQ", "ML-KEM-768", "ML-DSA-44", True, "NIST level 2-3"),
    build("pq_falcon", "ML-KEM-512 + Falcon-512", "PQ", "ML-KEM-512", "Falcon-512", True, "NIST level 1"),
    build("pq_l5", "ML-KEM-1024 + ML-DSA-87", "PQ", "ML-KEM-1024", "ML-DSA-87", True, "NIST level 5"),
    build("pq_slh", "ML-KEM-768 + SLH-DSA-128s", "PQ", "ML-KEM-768", "SLH-DSA-128s", True, "NIST level 1 (hash-based)"),
]}

MAIN = ["rsa", "ecc", "pq"]

if __name__ == "__main__":
    for p in PROFILES.values():
        print(f"{p.key:12s} CH={p.client_hello:5d}B ({p.client_datagrams} dg)  server flight={p.server_flight:6d}B "
              f"({p.server_datagrams:3d} dg)  amp budget={3 * p.client_datagrams * MAX_DATAGRAM:6d}B  "
              f"srv={p.server_proc_ms:7.3f}ms cli={p.client_proc_ms:6.3f}ms")
