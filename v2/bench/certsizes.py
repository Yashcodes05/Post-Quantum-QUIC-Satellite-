"""Build realistic 3-level X.509 chains (root -> intermediate -> leaf) with
typical Web PKI extensions and measure DER sizes for RSA-2048 and ECDSA-P256.
Then derive post-quantum certificate sizes by swapping in the exact public-key
and signature sizes measured from liboqs (crypto_results.jsonl).

Method for PQ: DER(PQ cert) = DER(ECDSA cert) - ECDSA SPKI - ECDSA signature
               + PQ SPKI (raw key + ASN.1 wrapping) + PQ signature (+ BIT STRING header).
"""
import datetime, json, sys
from cryptography import x509
from cryptography.x509.oid import NameOID, ExtendedKeyUsageOID, AuthorityInformationAccessOID
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa, ec

def name(cn, org="Example Trust Services", c="IN"):
    return x509.Name([x509.NameAttribute(NameOID.COUNTRY_NAME, c),
                      x509.NameAttribute(NameOID.ORGANIZATION_NAME, org),
                      x509.NameAttribute(NameOID.COMMON_NAME, cn)])

def build(key_fn):
    now = datetime.datetime(2026, 12, 1, tzinfo=datetime.timezone.utc)
    root_k, int_k, leaf_k = key_fn(), key_fn(), key_fn()
    def base(subject, issuer, pub, days):
        return (x509.CertificateBuilder().subject_name(subject).issuer_name(issuer).public_key(pub)
                .serial_number(x509.random_serial_number()).not_valid_before(now)
                .not_valid_after(now + datetime.timedelta(days=days)))
    root = (base(name("Example Root CA R1"), name("Example Root CA R1"), root_k.public_key(), 9000)
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
            .add_extension(x509.KeyUsage(False, False, False, False, False, True, True, False, False), critical=True)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(root_k.public_key()), critical=False)
            .sign(root_k, hashes.SHA256()))
    inter = (base(name("Example Issuing CA 1"), root.subject, int_k.public_key(), 1800)
             .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
             .add_extension(x509.KeyUsage(True, False, False, False, False, True, True, False, False), critical=True)
             .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH, ExtendedKeyUsageOID.CLIENT_AUTH]), critical=False)
             .add_extension(x509.SubjectKeyIdentifier.from_public_key(int_k.public_key()), critical=False)
             .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(root_k.public_key()), critical=False)
             .add_extension(x509.AuthorityInformationAccess([x509.AccessDescription(AuthorityInformationAccessOID.CA_ISSUERS,
                            x509.UniformResourceIdentifier("http://pki.example-trust.in/root-r1.crt"))]), critical=False)
             .add_extension(x509.CRLDistributionPoints([x509.DistributionPoint([x509.UniformResourceIdentifier(
                            "http://crl.example-trust.in/root-r1.crl")], None, None, None)]), critical=False)
             .add_extension(x509.CertificatePolicies([x509.PolicyInformation(x509.ObjectIdentifier("2.23.140.1.2.1"), None)]), critical=False)
             .sign(root_k, hashes.SHA256()))
    leaf = (base(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "portal.example-health.in")]), inter.subject, leaf_k.public_key(), 90)
            .add_extension(x509.SubjectAlternativeName([x509.DNSName("portal.example-health.in"), x509.DNSName("www.example-health.in")]), critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.KeyUsage(True, False, False, False, False, False, False, False, False), critical=True)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(leaf_k.public_key()), critical=False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(int_k.public_key()), critical=False)
            .add_extension(x509.AuthorityInformationAccess([
                x509.AccessDescription(AuthorityInformationAccessOID.OCSP, x509.UniformResourceIdentifier("http://ocsp.example-trust.in")),
                x509.AccessDescription(AuthorityInformationAccessOID.CA_ISSUERS, x509.UniformResourceIdentifier("http://pki.example-trust.in/ica1.crt"))]), critical=False)
            .add_extension(x509.CertificatePolicies([x509.PolicyInformation(x509.ObjectIdentifier("2.23.140.1.2.1"), None)]), critical=False)
            .sign(int_k, hashes.SHA256()))
    der = lambda c: len(c.public_bytes(serialization.Encoding.DER))
    spki = lambda k: len(k.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo))
    return {"leaf_der": der(leaf), "intermediate_der": der(inter), "root_der": der(root),
            "leaf_spki": spki(leaf_k), "int_spki": spki(int_k),
            "leaf_sig": len(leaf.signature), "int_sig": len(inter.signature)}

def asn1_len(n):  # bytes needed for an ASN.1 length field
    return 1 if n < 128 else (2 if n < 256 else 3)

def pq_spki(pk):  # SEQUENCE{ SEQUENCE{OID(11 bytes)}, BIT STRING(0x00 || pk) }
    alg = 2 + 11
    bs = 1 + asn1_len(pk + 1) + 1 + pk
    return 1 + asn1_len(alg + bs) + alg + bs

def pq_sig_field(sig):  # BIT STRING(0x00 || sig)
    return 1 + asn1_len(sig + 1) + 1 + sig

def ecdsa_sig_field(s):
    return 1 + asn1_len(s + 1) + 1 + s

if __name__ == "__main__":
    crypto = {json.loads(l)["name"]: json.loads(l) for l in open(sys.argv[1])}
    rsa_c = build(lambda: rsa.generate_private_key(65537, 2048))
    ec_runs = [build(lambda: ec.generate_private_key(ec.SECP256R1())) for _ in range(20)]
    ec_c = {k: round(sum(r[k] for r in ec_runs) / len(ec_runs)) for k in ec_runs[0]}
    out = {"method": __doc__.strip(), "RSA-2048": rsa_c, "ECDSA-P256": ec_c, "pq": {}}
    # Fixed per-certificate overhead (names, validity, extensions, algorithm ids) from the ECDSA chain
    leaf_over = ec_c["leaf_der"] - ec_c["leaf_spki"] - ecdsa_sig_field(ec_c["leaf_sig"])
    int_over = ec_c["intermediate_der"] - ec_c["int_spki"] - ecdsa_sig_field(ec_c["int_sig"])
    for alg in ["ML-DSA-44", "ML-DSA-65", "ML-DSA-87", "Falcon-512", "Falcon-1024",
                "SPHINCS+-SHA2-128s-simple", "SPHINCS+-SHA2-128f-simple"]:
        c = crypto[alg]
        sig = c.get("signature_observed_max") if alg.startswith("Falcon") else c["signature_max"]
        # leaf and intermediate both use the same PQ algorithm (signed by a same-algorithm CA)
        # outer SEQUENCE length may grow by 1-2 bytes; add 2 as an upper bound
        leaf = leaf_over + pq_spki(c["public_key"]) + pq_sig_field(sig) + 2
        inter = int_over + pq_spki(c["public_key"]) + pq_sig_field(sig) + 2
        out["pq"][alg] = {"leaf_der": leaf, "intermediate_der": inter, "public_key": c["public_key"], "signature": sig}
    out["overhead_bytes"] = {"leaf": leaf_over, "intermediate": int_over}
    json.dump(out, open(sys.argv[2], "w"), indent=2)
    print(json.dumps({k: (v if k != "method" else "...") for k, v in out.items()}, indent=1))
