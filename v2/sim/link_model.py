"""Starlink-like LEO access link with scheduled satellite handovers.

Calibration (see report, Section 4.2, for sources):
  * Handovers happen on a globally synchronised 15 s schedule, at 12, 27, 42
    and 57 s past every minute (Tanveer et al. 2023; Pan et al. 2024).
  * Each handover brings a short burst of delay and loss; after it, the base
    latency changes because traffic goes through a different satellite.
  * Typical Starlink idle RTT to a nearby PoP/server is roughly 25-45 ms;
    overall "micro-loss" around 1-1.5 %, mostly at handovers (Huston, APNIC).

Every random quantity is drawn from a generator seeded by (seed, handover
index), so a given seed always produces the same link, whichever handshake
asks about it and in whatever order.
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass

HANDOVER_MARKS = (12.0, 27.0, 42.0, 57.0)


@dataclass
class LinkParams:
    base_rtt_min: float = 0.025      # s, per-satellite base RTT range
    base_rtt_max: float = 0.045
    jitter_mean: float = 0.002       # s, exponential one-way jitter
    base_loss: float = 0.002         # loss probability outside handovers
    ho_dur_min: float = 0.10         # s, handover disruption length range
    ho_dur_max: float = 0.40
    ho_loss: float = 0.50            # loss probability inside a handover window
    ho_extra_rtt_min: float = 0.020  # s, extra RTT inside a handover window
    ho_extra_rtt_max: float = 0.080
    ho_offset_sd: float = 0.0        # s, jitter of the handover start around the mark
    uplink_bps: float = 20e6
    downlink_bps: float = 100e6
    handovers: bool = True           # False = terrestrial-like link


def handover_index_at(t: float) -> int:
    """Index k of the most recent scheduled handover at or before time t."""
    minute = math.floor(t / 60.0)
    within = t - 60.0 * minute
    idx = -1
    for i, m in enumerate(HANDOVER_MARKS):
        if within >= m:
            idx = i
    if idx == -1:
        return 4 * minute - 1          # last handover of previous minute
    return 4 * minute + idx


def mark_time(k: int) -> float:
    minute, i = divmod(k, 4)
    return 60.0 * minute + HANDOVER_MARKS[i]


class StarlinkLink:
    def __init__(self, params: LinkParams, seed: int):
        self.p = params
        self.seed = seed
        self._cache = {}

    def _ho(self, k: int):
        if k not in self._cache:
            r = random.Random(self.seed * 1_000_003 + k * 7919 + 17)
            p = self.p
            start = mark_time(k) + (r.gauss(0, p.ho_offset_sd) if p.ho_offset_sd > 0 else 0.0)
            self._cache[k] = dict(
                start=start,
                dur=r.uniform(p.ho_dur_min, p.ho_dur_max),
                extra=r.uniform(p.ho_extra_rtt_min, p.ho_extra_rtt_max),
                base=r.uniform(p.base_rtt_min, p.base_rtt_max),  # base RTT of the slot that begins at this handover
            )
        return self._cache[k]

    def state(self, t: float):
        """Return (rtt, loss probability, in_handover) at time t."""
        if not self.p.handovers:
            return (self.p.base_rtt_min + self.p.base_rtt_max) / 2, self.p.base_loss, False
        k = handover_index_at(t)
        for kk in (k + 1, k):  # handle a start offset that moves a window slightly
            h = self._ho(kk)
            if h["start"] <= t < h["start"] + h["dur"]:
                prev = self._ho(kk - 1)["base"]
                return prev + h["extra"], self.p.ho_loss, True
        h = self._ho(k)
        if t < h["start"]:
            h = self._ho(k - 1)
        return h["base"], self.p.base_loss, False

    def transit(self, t_send: float, size: int, uplink: bool, rng: random.Random):
        """One-way delivery of a datagram sent at t_send. Returns arrival time or None if lost.

        Loss and delay are evaluated at the moment the datagram crosses the
        satellite hop (send time + half the one-way delay).
        """
        rtt, _, _ = self.state(t_send)
        t_mid = t_send + rtt / 4
        rtt, loss, _ = self.state(t_mid)
        if rng.random() < loss:
            return None
        rate = self.p.uplink_bps if uplink else self.p.downlink_bps
        return t_send + size * 8 / rate + rtt / 2 + rng.expovariate(1 / self.p.jitter_mean)

    def windows_between(self, t0: float, t1: float):
        """Actual handover windows overlapping [t0, t1] (used for analysis only)."""
        out = []
        if not self.p.handovers:
            return out
        k = handover_index_at(t0) - 1
        while mark_time(k) <= t1 + 1:
            h = self._ho(k)
            if h["start"] < t1 and h["start"] + h["dur"] > t0:
                out.append((h["start"], h["start"] + h["dur"]))
            k += 1
        return out


def predicted_windows(t0: float, t1: float, guard_before: float, guard_after: float):
    """Handover windows a client can PREDICT from the public 15 s schedule alone.

    The client does not know the true disruption length, so it assumes
    [mark - guard_before, mark + guard_after].
    """
    out = []
    k = handover_index_at(t0) - 1
    while mark_time(k) - guard_before <= t1:
        s, e = mark_time(k) - guard_before, mark_time(k) + guard_after
        if e > t0 and s < t1:
            out.append((s, e))
        k += 1
    return out
