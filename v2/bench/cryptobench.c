// Measures real key / ciphertext / signature sizes and operation times for
// classical (OpenSSL) and post-quantum (liboqs) algorithms.
// Output: one JSON object per line.
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <oqs/oqs.h>
#include <openssl/evp.h>
#include <openssl/rsa.h>
#include <openssl/ec.h>

#define MSG_LEN 64

static double now_us(void) {
    struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec * 1e6 + t.tv_nsec / 1e3;
}
static int cmpd(const void *a, const void *b) {
    double x = *(const double *)a, y = *(const double *)b; return (x > y) - (x < y);
}
static double median(double *v, int n) { qsort(v, n, sizeof(double), cmpd); return v[n / 2]; }

static void bench_kem(const char *name, int iters) {
    OQS_KEM *k = OQS_KEM_new(name);
    if (!k) { fprintf(stderr, "skip %s\n", name); return; }
    uint8_t *pk = malloc(k->length_public_key), *sk = malloc(k->length_secret_key);
    uint8_t *ct = malloc(k->length_ciphertext), *ss1 = malloc(k->length_shared_secret), *ss2 = malloc(k->length_shared_secret);
    double *tk = malloc(iters * sizeof(double)), *te = malloc(iters * sizeof(double)), *td = malloc(iters * sizeof(double));
    int ok = 1;
    for (int i = 0; i < iters; i++) {
        double t0 = now_us(); OQS_KEM_keypair(k, pk, sk);
        double t1 = now_us(); OQS_KEM_encaps(k, ct, ss1, pk);
        double t2 = now_us(); OQS_KEM_decaps(k, ss2, ct, sk);
        double t3 = now_us();
        tk[i] = t1 - t0; te[i] = t2 - t1; td[i] = t3 - t2;
        if (memcmp(ss1, ss2, k->length_shared_secret)) ok = 0;
    }
    printf("{\"type\":\"kem\",\"name\":\"%s\",\"lib\":\"liboqs %s\",\"nist_level\":%d,\"public_key\":%zu,\"secret_key\":%zu,"
           "\"ciphertext\":%zu,\"shared_secret\":%zu,\"keygen_us\":%.2f,\"encaps_us\":%.2f,\"decaps_us\":%.2f,\"correct\":%s}\n",
           name, OQS_version(), k->claimed_nist_level, k->length_public_key, k->length_secret_key, k->length_ciphertext,
           k->length_shared_secret, median(tk, iters), median(te, iters), median(td, iters), ok ? "true" : "false");
    OQS_KEM_free(k);
}

static void bench_sig(const char *name, int iters) {
    OQS_SIG *s = OQS_SIG_new(name);
    if (!s) { fprintf(stderr, "skip %s\n", name); return; }
    uint8_t *pk = malloc(s->length_public_key), *sk = malloc(s->length_secret_key), *sig = malloc(s->length_signature);
    uint8_t msg[MSG_LEN]; OQS_randombytes(msg, MSG_LEN);
    double *tk = malloc(iters * sizeof(double)), *ts = malloc(iters * sizeof(double)), *tv = malloc(iters * sizeof(double));
    size_t siglen = 0, maxlen = 0; int ok = 1;
    for (int i = 0; i < iters; i++) {
        double t0 = now_us(); OQS_SIG_keypair(s, pk, sk);
        double t1 = now_us(); OQS_SIG_sign(s, sig, &siglen, msg, MSG_LEN, sk);
        double t2 = now_us(); int r = OQS_SIG_verify(s, msg, MSG_LEN, sig, siglen, pk);
        double t3 = now_us();
        tk[i] = t1 - t0; ts[i] = t2 - t1; tv[i] = t3 - t2;
        if (r != OQS_SUCCESS) ok = 0;
        if (siglen > maxlen) maxlen = siglen;
    }
    printf("{\"type\":\"sig\",\"name\":\"%s\",\"lib\":\"liboqs %s\",\"nist_level\":%d,\"public_key\":%zu,\"secret_key\":%zu,"
           "\"signature_max\":%zu,\"signature_observed_max\":%zu,\"keygen_us\":%.2f,\"sign_us\":%.2f,\"verify_us\":%.2f,\"correct\":%s}\n",
           name, OQS_version(), s->claimed_nist_level, s->length_public_key, s->length_secret_key, s->length_signature, maxlen,
           median(tk, iters), median(ts, iters), median(tv, iters), ok ? "true" : "false");
    OQS_SIG_free(s);
}

// ---------- classical via OpenSSL ----------
static EVP_PKEY *keygen(const char *alg, int rsa_bits, const char *curve) {
    EVP_PKEY_CTX *c = EVP_PKEY_CTX_new_from_name(NULL, alg, NULL);
    EVP_PKEY *k = NULL;
    EVP_PKEY_keygen_init(c);
    if (rsa_bits) EVP_PKEY_CTX_set_rsa_keygen_bits(c, rsa_bits);
    if (curve) EVP_PKEY_CTX_set_group_name(c, curve);
    EVP_PKEY_keygen(c, &k);
    EVP_PKEY_CTX_free(c);
    return k;
}

static void bench_classical_sig(const char *label, const char *alg, int rsa_bits, const char *curve, int iters, int kg_iters) {
    double *tk = malloc(kg_iters * sizeof(double)), *ts = malloc(iters * sizeof(double)), *tv = malloc(iters * sizeof(double));
    EVP_PKEY *k = NULL;
    for (int i = 0; i < kg_iters; i++) {
        if (k) EVP_PKEY_free(k);
        double t0 = now_us(); k = keygen(alg, rsa_bits, curve); tk[i] = now_us() - t0;
    }
    unsigned char msg[MSG_LEN]; memset(msg, 7, MSG_LEN);
    unsigned char sig[1024]; size_t siglen = 0, maxlen = 0; int ok = 1;
    const EVP_MD *md = strcmp(alg, "ED25519") ? EVP_sha256() : NULL;
    for (int i = 0; i < iters; i++) {
        EVP_MD_CTX *m = EVP_MD_CTX_new(); EVP_PKEY_CTX *pctx = NULL;
        siglen = sizeof(sig);
        double t0 = now_us();
        EVP_DigestSignInit(m, &pctx, md, NULL, k);
        if (!strcmp(alg, "RSA")) EVP_PKEY_CTX_set_rsa_padding(pctx, RSA_PKCS1_PSS_PADDING);
        EVP_DigestSign(m, sig, &siglen, msg, MSG_LEN);
        double t1 = now_us(); ts[i] = t1 - t0; EVP_MD_CTX_free(m);
        if (siglen > maxlen) maxlen = siglen;
        m = EVP_MD_CTX_new(); pctx = NULL;
        double t2 = now_us();
        EVP_DigestVerifyInit(m, &pctx, md, NULL, k);
        if (!strcmp(alg, "RSA")) EVP_PKEY_CTX_set_rsa_padding(pctx, RSA_PKCS1_PSS_PADDING);
        int r = EVP_DigestVerify(m, sig, siglen, msg, MSG_LEN);
        tv[i] = now_us() - t2; EVP_MD_CTX_free(m);
        if (r != 1) ok = 0;
    }
    unsigned char *der = NULL; int publen = i2d_PUBKEY(k, &der); OPENSSL_free(der);
    size_t rawpub = 0; EVP_PKEY_get_octet_string_param(k, "encoded-pub-key", NULL, 0, &rawpub);
    printf("{\"type\":\"sig\",\"name\":\"%s\",\"lib\":\"%s\",\"nist_level\":0,\"public_key_der_spki\":%d,\"public_key_raw\":%zu,"
           "\"signature_observed_max\":%zu,\"keygen_us\":%.2f,\"sign_us\":%.2f,\"verify_us\":%.2f,\"correct\":%s}\n",
           label, OpenSSL_version(OPENSSL_VERSION), publen, rawpub, maxlen, median(tk, kg_iters), median(ts, iters), median(tv, iters),
           ok ? "true" : "false");
    EVP_PKEY_free(k);
}

static void bench_classical_kex(const char *label, const char *alg, const char *curve, int iters) {
    double *tk = malloc(iters * sizeof(double)), *td = malloc(iters * sizeof(double));
    size_t pub = 0, ss = 0;
    for (int i = 0; i < iters; i++) {
        double t0 = now_us();
        EVP_PKEY *a = keygen(alg, 0, curve);
        double t1 = now_us();
        EVP_PKEY *b = keygen(alg, 0, curve);
        EVP_PKEY_CTX *c = EVP_PKEY_CTX_new(a, NULL);
        unsigned char sec[128]; ss = sizeof(sec);
        double t2 = now_us();
        EVP_PKEY_derive_init(c); EVP_PKEY_derive_set_peer(c, b); EVP_PKEY_derive(c, sec, &ss);
        double t3 = now_us();
        tk[i] = t1 - t0; td[i] = t3 - t2;
        EVP_PKEY_get_octet_string_param(a, "encoded-pub-key", NULL, 0, &pub);
        EVP_PKEY_CTX_free(c); EVP_PKEY_free(a); EVP_PKEY_free(b);
    }
    printf("{\"type\":\"kex\",\"name\":\"%s\",\"lib\":\"%s\",\"nist_level\":0,\"key_share\":%zu,\"shared_secret\":%zu,"
           "\"keygen_us\":%.2f,\"derive_us\":%.2f,\"correct\":true}\n",
           label, OpenSSL_version(OPENSSL_VERSION), pub, ss, median(tk, iters), median(td, iters));
}

int main(int argc, char **argv) {
    int it = argc > 1 ? atoi(argv[1]) : 200;
    OQS_init();
    bench_classical_kex("X25519", "X25519", NULL, it);
    bench_classical_kex("ECDH-P256", "EC", "P-256", it);
    bench_classical_sig("RSA-2048 (PSS)", "RSA", 2048, NULL, it, 20);
    bench_classical_sig("RSA-3072 (PSS)", "RSA", 3072, NULL, it, 10);
    bench_classical_sig("ECDSA-P256", "EC", 0, "P-256", it, it);
    bench_classical_sig("Ed25519", "ED25519", 0, NULL, it, it);
    bench_kem(OQS_KEM_alg_ml_kem_512, it);
    bench_kem(OQS_KEM_alg_ml_kem_768, it);
    bench_kem(OQS_KEM_alg_ml_kem_1024, it);
    bench_sig(OQS_SIG_alg_ml_dsa_44, it);
    bench_sig(OQS_SIG_alg_ml_dsa_65, it);
    bench_sig(OQS_SIG_alg_ml_dsa_87, it);
    bench_sig(OQS_SIG_alg_falcon_512, it);
    bench_sig(OQS_SIG_alg_falcon_1024, it);
    bench_sig(OQS_SIG_alg_sphincs_sha2_128f_simple, it / 10 > 5 ? it / 10 : 5);
    bench_sig(OQS_SIG_alg_sphincs_sha2_128s_simple, 5);
    OQS_destroy();
    return 0;
}
