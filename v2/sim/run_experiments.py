"""Runs every experiment in the v2 study and writes one JSON file for the site and report.

Usage:  python3 run_experiments.py [--quick] [--out ../results/results_v2.json]

Every trial uses its own link seed and its own random start time, so results
are averages over many independent satellite links and many moments in the
15 s handover cycle. The whole run is deterministic: same code -> same numbers.
"""
from __future__ import annotations

import argparse
import json
import os
import random
import statistics
import sys
import time
from dataclasses import asdict, replace
from multiprocessing import Pool

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from profiles import PROFILES, MAIN, MAX_DATAGRAM  # noqa: E402
from link_model import StarlinkLink, LinkParams  # noqa: E402
from quic_sim import simulate, Scheme, STANDARD, credit_datagrams  # noqa: E402

# Final scheme (chosen after the design comparison documented in the report, Section 5.3)
HAE = Scheme(name="HAE (HAE-1 + HAE-2 + HAE-3)", seeded_rtt=0.045, ha_pto=True, amp_credit=True)
ABLATIONS = [
    STANDARD,
    Scheme(name="Start gate only (v1 idea)", gate=True, guard_after=0.45),
    Scheme(name="HAE-3 amplification credit only", amp_credit=True),
    Scheme(name="HAE-1 seeded initial RTT only", seeded_rtt=0.045),
    Scheme(name="HAE-1 + HAE-2 handover-aligned PTO", seeded_rtt=0.045, ha_pto=True),
    HAE,
    Scheme(name="HAE + start gate", gate=True, seeded_rtt=0.045, ha_pto=True, amp_credit=True),
]
TERRESTRIAL = LinkParams(handovers=False, base_rtt_min=0.030, base_rtt_max=0.030, base_loss=0.001)


def pct(xs, q):
    if not xs:
        return None
    xs = sorted(xs)
    i = min(len(xs) - 1, max(0, int(round(q / 100 * (len(xs) - 1)))))
    return xs[i]


def summarise(rows):
    ok = [r["total"] for r in rows if r["total"] is not None]
    n = len(rows)
    ms = lambda v: None if v is None else round(v * 1000, 1)
    return dict(
        n=n,
        mean_ms=ms(statistics.fmean(ok)) if ok else None,
        median_ms=ms(pct(ok, 50)), p90_ms=ms(pct(ok, 90)), p95_ms=ms(pct(ok, 95)), p99_ms=ms(pct(ok, 99)),
        max_ms=ms(max(ok)) if ok else None,
        over_500ms_pct=round(100 * sum(1 for r in rows if r["total"] is None or r["total"] > 0.5) / n, 2),
        over_1s_pct=round(100 * sum(1 for r in rows if r["total"] is None or r["total"] > 1.0) / n, 2),
        over_2s_pct=round(100 * sum(1 for r in rows if r["total"] is None or r["total"] > 2.0) / n, 2),
        failed_pct=round(100 * sum(1 for r in rows if r["failed"]) / n, 3),
        deferred_pct=round(100 * sum(1 for r in rows if r["wait"] > 0) / n, 2),
        mean_wait_ms=round(1000 * statistics.fmean(r["wait"] for r in rows), 2),
        mean_client_pto=round(statistics.fmean(r["client_pto"] for r in rows), 4),
        mean_server_pto=round(statistics.fmean(r["server_pto"] for r in rows), 4),
        mean_retx=round(statistics.fmean(r["retransmissions"] for r in rows), 3),
        amp_blocked_pct=round(100 * sum(1 for r in rows if r["amp_blocked"]) / n, 2),
        collided_pct=round(100 * sum(1 for r in rows if r["collided"]) / n, 2),
        mean_up_bytes=round(statistics.fmean(r["up_bytes"] for r in rows)),
        mean_down_bytes=round(statistics.fmean(r["down_bytes"] for r in rows)),
    )


# ---------------------------------------------------------------- workers
def _trial(args):
    prof_key, scheme, lp, seed, t_req = args
    link = StarlinkLink(lp, seed)
    return simulate(PROFILES[prof_key], link, t_req, scheme, seed=seed * 31 + 7)


def run_random(pool, prof_key, scheme, lp, n, base_seed):
    rng = random.Random(base_seed)
    jobs = [(prof_key, scheme, lp, base_seed * 100_000 + i, rng.uniform(60.0, 120.0)) for i in range(n)]
    return pool.map(_trial, jobs, chunksize=200)


def run_offset(pool, prof_key, scheme, lp, offsets, n, base_seed):
    out = []
    for j, off in enumerate(offsets):
        jobs = [(prof_key, scheme, lp, base_seed * 100_000 + j * 1000 + i, 72.0 + off) for i in range(n)]
        rows = pool.map(_trial, jobs, chunksize=100)
        s = summarise(rows)
        out.append(dict(offset_s=round(off, 3), **{k: s[k] for k in ("mean_ms", "median_ms", "p95_ms", "over_1s_pct", "mean_wait_ms")}))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--quick", action="store_true")
    ap.add_argument("--out", default=os.path.join(os.path.dirname(__file__), "..", "results", "results_v2.json"))
    a = ap.parse_args()
    N = 2000 if a.quick else 20000
    N_SMALL = 600 if a.quick else 5000
    N_OFF = 100 if a.quick else 400
    lp = LinkParams()
    t0 = time.time()
    res = dict(meta=dict(
        generated_by="v2/sim/run_experiments.py", trials_main=N, trials_secondary=N_SMALL, trials_per_offset=N_OFF,
        link=asdict(lp), terrestrial_link=asdict(TERRESTRIAL), hae=asdict(HAE),
        note="Start times are uniform over a full minute of the handover cycle; each trial uses an independent link seed."))
    res["profiles"] = {k: dict(p.as_dict(), amp_budget_bytes=3 * p.client_datagrams * MAX_DATAGRAM,
                               credit_datagrams=credit_datagrams(p)) for k, p in PROFILES.items()}
    with Pool(os.cpu_count()) as pool:
        # 1. headline comparison: RSA vs ECC vs PQ vs PQ + HAE (+ HAE on classical for reference)
        main_rows = {}
        for i, k in enumerate(MAIN):
            main_rows[f"{k}|standard"] = summarise(run_random(pool, k, STANDARD, lp, N, 10 + i))
            main_rows[f"{k}|hae"] = summarise(run_random(pool, k, HAE, lp, N, 10 + i))
            main_rows[f"{k}|terrestrial"] = summarise(run_random(pool, k, STANDARD, TERRESTRIAL, N_SMALL, 20 + i))
            print("main", k, round(time.time() - t0), "s", flush=True)
        res["main"] = main_rows

        # 2. ablation of the scheme on the PQ profile
        res["ablation"] = [dict(name=s.name, **summarise(run_random(pool, "pq", s, lp, N, 30))) for s in ABLATIONS]
        print("ablation", round(time.time() - t0), "s", flush=True)

        # 3. start-time sweep around one handover (mark at 72 s = 12 s past the minute)
        offsets = [round(-1.0 + 0.05 * i, 3) for i in range(37)]  # -1.0 .. +0.8 s
        res["offset_sweep"] = {
            "rsa|standard": run_offset(pool, "rsa", STANDARD, lp, offsets, N_OFF, 40),
            "ecc|standard": run_offset(pool, "ecc", STANDARD, lp, offsets, N_OFF, 41),
            "pq|standard": run_offset(pool, "pq", STANDARD, lp, offsets, N_OFF, 42),
            "pq|hae": run_offset(pool, "pq", HAE, lp, offsets, N_OFF, 42),
        }
        print("offsets", round(time.time() - t0), "s", flush=True)

        # 4. every post-quantum variant, standard vs HAE
        res["variants"] = {}
        for k in PROFILES:
            res["variants"][k] = dict(standard=summarise(run_random(pool, k, STANDARD, lp, N_SMALL, 50)),
                                      hae=summarise(run_random(pool, k, HAE, lp, N_SMALL, 50)))
        print("variants", round(time.time() - t0), "s", flush=True)

        # 5. sensitivity: how bad handovers are, and a scheme that guesses the window length wrong
        sens = dict(ho_loss=[], ho_dur_max=[], base_loss=[], rtt=[])
        for v in [0.10, 0.25, 0.50, 0.75, 1.00]:
            l2 = replace(lp, ho_loss=v)
            sens["ho_loss"].append(dict(value=v, standard=summarise(run_random(pool, "pq", STANDARD, l2, N_SMALL, 60)),
                                        hae=summarise(run_random(pool, "pq", HAE, l2, N_SMALL, 60))))
        for v in [0.20, 0.40, 0.60, 0.80, 1.20]:
            l2 = replace(lp, ho_dur_max=v)
            sens["ho_dur_max"].append(dict(value=v, standard=summarise(run_random(pool, "pq", STANDARD, l2, N_SMALL, 61)),
                                           hae=summarise(run_random(pool, "pq", HAE, l2, N_SMALL, 61))))
        for v in [0.0, 0.002, 0.01, 0.02]:
            l2 = replace(lp, base_loss=v)
            sens["base_loss"].append(dict(value=v, standard=summarise(run_random(pool, "pq", STANDARD, l2, N_SMALL, 62)),
                                          hae=summarise(run_random(pool, "pq", HAE, l2, N_SMALL, 62))))
        for lo, hi in [(0.02, 0.03), (0.025, 0.045), (0.04, 0.07), (0.06, 0.10)]:
            l2 = replace(lp, base_rtt_min=lo, base_rtt_max=hi)
            sens["rtt"].append(dict(value=f"{int(lo*1000)}-{int(hi*1000)} ms",
                                    standard=summarise(run_random(pool, "pq", STANDARD, l2, N_SMALL, 63)),
                                    hae=summarise(run_random(pool, "pq", HAE, l2, N_SMALL, 63))))
        sens["guard_after"] = []
        for g in [0.10, 0.15, 0.25, 0.35, 0.45, 0.60]:
            sens["guard_after"].append(dict(value=g, hae=summarise(run_random(pool, "pq", replace(HAE, guard_after=g), lp, N_SMALL, 65))))
        sens["seed_rtt"] = []
        for sr in [0.03, 0.045, 0.08, 0.15]:
            sens["seed_rtt"].append(dict(value=sr, hae=summarise(run_random(pool, "pq", replace(HAE, seeded_rtt=sr), lp, N_SMALL, 66))))
        res["sensitivity"] = sens
        print("sensitivity", round(time.time() - t0), "s", flush=True)

        # 6. robustness: handover start jitters around the published mark (imperfect schedule knowledge)
        res["schedule_jitter"] = []
        for sd in [0.0, 0.02, 0.05, 0.10, 0.20]:
            l2 = replace(lp, ho_offset_sd=sd)
            res["schedule_jitter"].append(dict(value=sd, standard=summarise(run_random(pool, "pq", STANDARD, l2, N_SMALL, 64)),
                                               hae=summarise(run_random(pool, "pq", HAE, l2, N_SMALL, 64))))
    res["meta"]["runtime_s"] = round(time.time() - t0, 1)
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    with open(a.out, "w") as fh:
        json.dump(res, fh, indent=1)
    print("wrote", a.out, "in", res["meta"]["runtime_s"], "s")


if __name__ == "__main__":
    main()
