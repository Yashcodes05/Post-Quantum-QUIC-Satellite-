"""Packet-level discrete-event model of a QUIC v1 handshake (RFC 9000 / RFC 9001 / RFC 9002).

What is modelled, per datagram:
  * ClientHello split over 1200-byte Initial datagrams (client Initials are always padded to 1200 B)
  * Server first flight (ServerHello, EncryptedExtensions, Certificate, CertificateVerify, Finished)
    split into datagrams; packets after the ServerHello need Handshake keys, so the client buffers
    them until the ServerHello arrives
  * Anti-amplification limit: before address validation the server sends at most 3x the bytes it
    received; the address is validated when a client Handshake packet arrives (RFC 9000 §8.1)
  * Server initial congestion window of 10 x 1200 B, slow-start growth on ACKs (RFC 9002 §7.2)
  * Loss detection by packet threshold (3) and time threshold (9/8 RTT) (RFC 9002 §6.1)
  * Probe timeout (PTO) with exponential backoff, kInitialRtt = 333 ms before the first RTT
    sample, client anti-deadlock probes, and "no PTO while amplification-blocked" (RFC 9002 §6.2)
  * Per-datagram loss and delay drawn from the time-varying satellite link (link_model.py)

Simplifications (stated in the report): no 0-RTT, no Retry, no connection migration, no
congestion-window reduction during the handshake, ACK frames carry the full received set,
and every server datagram after the first carries Handshake data only.
"""
from __future__ import annotations

import heapq
import random
from dataclasses import dataclass, field

from link_model import StarlinkLink, predicted_windows
from profiles import MAX_DATAGRAM, PACKET_OVERHEAD, CRYPTO_PER_DATAGRAM, Profile

K_INITIAL_RTT = 0.333
K_GRANULARITY = 0.001
K_PACKET_THRESHOLD = 3
K_TIME_THRESHOLD = 9 / 8
INIT_CWND = 10 * MAX_DATAGRAM
ACK_ONLY_SIZE = 80


@dataclass
class Scheme:
    """Connection-establishment policy. All flags off = standard RFC 9002 behaviour."""
    name: str = "Standard QUIC"
    gate: bool = False            # start gate (the v1 idea): start only when no predicted window overlaps
    ha_pto: bool = False          # HAE-2: never fire a PTO probe into a predicted handover window
    seeded_rtt: float | None = None  # HAE-1: seed kInitialRtt from the known LEO path RTT (client; server too if server_aware)
    amp_credit: bool = False      # HAE-3: client pre-pays amplification credit for a PQ-sized flight
    server_aware: bool = True     # server recognises a LEO client (e.g. by its network) and applies HAE-2/HAE-3 too
    guard_before: float = 0.03    # s, clock-uncertainty guard before each scheduled handover
    guard_after: float = 0.25     # s, assumed disruption length after each scheduled handover
    rtt_hint: float = 0.045       # s, RTT the client assumes when predicting handshake length (cached path RTT x1.25)


STANDARD = Scheme()


def predict_rounds(prof: Profile, extra_credit: int) -> int:
    """Round trips the server needs to deliver its flight (amplification + initial cwnd)."""
    budget_dg = (3 * (prof.client_datagrams + extra_credit) * MAX_DATAGRAM) // MAX_DATAGRAM
    cap = min(10, budget_dg)
    sent, rounds = cap, 1
    while sent < prof.server_datagrams:
        cap = max(cap * 2, 10)
        sent += cap
        rounds += 1
    return rounds


def credit_datagrams(prof: Profile) -> int:
    need = -(-prof.server_datagrams * MAX_DATAGRAM // (3 * MAX_DATAGRAM))
    need = min(need, 10)  # beyond the first cwnd the extra credit no longer helps
    return max(0, need - prof.client_datagrams)


class HandshakeSim:
    def __init__(self, prof: Profile, link: StarlinkLink, t_req: float, scheme: Scheme,
                 rng: random.Random, max_time: float = 15.0):
        self.p, self.link, self.t_req, self.s, self.rng = prof, link, t_req, scheme, rng
        self.max_time = max_time
        self.ev = []
        self.seq = 0
        # stats
        self.stats = dict(client_pto=0, server_pto=0, retransmissions=0, amp_blocked=False,
                          up_datagrams=0, down_datagrams=0, up_bytes=0, down_bytes=0, lost=0,
                          pto_postponed=0)
        n = prof.server_datagrams
        last = prof.server_flight - (n - 1) * CRYPTO_PER_DATAGRAM + PACKET_OVERHEAD
        self.content_size = [MAX_DATAGRAM] * (n - 1) + [max(last, MAX_DATAGRAM if n == 1 else last)]
        self.extra = credit_datagrams(prof) if scheme.amp_credit else 0

    # ------------------------------------------------------------------ helpers
    def push(self, t, kind, data=None):
        self.seq += 1
        heapq.heappush(self.ev, (t, self.seq, kind, data))

    def in_pred_window(self, t):
        w = predicted_windows(t, t + 1e-6, self.s.guard_before, self.s.guard_after)
        return w[0][1] if w else None

    def ha_adjust(self, deadline, endpoint_aware):
        """HAE-2: a probe that would be sent inside a predicted handover window waits for its end."""
        if not (self.s.ha_pto and endpoint_aware):
            return deadline, False
        end = self.in_pred_window(deadline)
        if end is not None:
            return end + 0.005, True
        return deadline, False

    @staticmethod
    def pto_base(srtt, rttvar):
        return srtt + max(4 * rttvar, K_GRANULARITY)  # max_ack_delay is 0 in Initial/Handshake spaces

    # ------------------------------------------------------------------ start
    def start_time(self):
        if not self.s.gate:
            return self.t_req
        rounds = predict_rounds(self.p, self.extra)
        est = rounds * self.s.rtt_hint + (self.p.server_proc_ms + self.p.client_proc_ms) / 1000 + 0.5 * self.s.rtt_hint
        t = self.t_req
        for _ in range(4):
            wins = predicted_windows(t, t + est, self.s.guard_before, self.s.guard_after)
            if not wins:
                return t
            t = max(e for _, e in wins)
        return t

    def run(self):
        p = self.p
        self.t0 = self.start_time()
        # client state
        k = self.s.seeded_rtt or K_INITIAL_RTT
        self.c_srtt, self.c_rttvar, self.c_has_sample = k, k / 2, False
        self.c_pto_count = 0
        self.c_gen = 0
        self.c_ch_acked = False
        self.c_keys = False
        self.c_recv_pns = set()
        self.c_content = set()
        self.c_buffer = set()
        self.c_last_ae = self.t0
        self.c_probe_out = False
        self.c_ack_pending = False
        self.c_initial_ack_due = False
        self.c_tx_free = self.t0
        self.done = None
        # server state
        self.s_ch = set()
        self.s_recv_bytes = 0
        self.s_sent_bytes = 0
        self.s_validated = False
        self.s_ready = False
        self.s_started = False
        self.s_unsent = list(range(p.server_datagrams))
        self.s_retx = []
        self.s_inflight = {}
        self.s_acked = set()
        self.s_pn = 0
        self.s_cwnd = INIT_CWND
        self.s_bif = 0
        ks = self.s.seeded_rtt if (self.s.seeded_rtt and self.s.server_aware) else K_INITIAL_RTT
        self.s_srtt, self.s_rttvar, self.s_latest, self.s_has_sample = ks, ks / 2, 0.0, False
        self.s_pto_count = 0
        self.s_gen = 0
        self.s_last_ae = None
        self.s_largest_acked = -1
        self.s_tx_free = self.t0

        self.client_send_hello(self.t0, first=True)
        while self.ev:
            t, _, kind, data = heapq.heappop(self.ev)
            if t - self.t_req > self.max_time:
                break
            getattr(self, "on_" + kind)(t, data)
            if self.done is not None:
                break
        total = None if self.done is None else self.done - self.t_req
        windows = self.link.windows_between(self.t0, (self.done or self.t0 + 1.0))
        return dict(total=total, wait=self.t0 - self.t_req, failed=self.done is None,
                    collided=bool(windows), **self.stats)

    # ------------------------------------------------------------------ client side
    def c_send(self, t, kind, size, data):
        depart = max(t, self.c_tx_free)
        self.c_tx_free = depart + size * 8 / self.link.p.uplink_bps
        self.stats["up_datagrams"] += 1
        self.stats["up_bytes"] += size
        arr = self.link.transit(depart, size, True, self.rng)
        if arr is None:
            self.stats["lost"] += 1
        else:
            self.push(arr, "s_recv", dict(kind=kind, size=size, **data))
        return depart

    def client_send_hello(self, t, first=False):
        n = self.p.client_datagrams + (self.extra if first else 0)
        for i in range(n):
            kind = "CH" if i < self.p.client_datagrams else "PAD"
            d = self.c_send(t, kind, MAX_DATAGRAM, dict(idx=i, hs=False, acks=frozenset()))
        self.c_last_ae = d
        if not first:
            self.stats["retransmissions"] += self.p.client_datagrams
        self.c_arm(t)

    def c_pto_duration(self):
        return self.pto_base(self.c_srtt, self.c_rttvar) * (2 ** self.c_pto_count)

    def c_arm(self, now):
        self.c_gen += 1
        if self.done is not None:
            return
        base = self.c_last_ae if (not self.c_ch_acked or self.c_probe_out) else now
        deadline, moved = self.ha_adjust(base + self.c_pto_duration(), True)
        self.push(deadline, "c_pto", dict(gen=self.c_gen, moved=moved))

    def on_c_pto(self, t, d):
        if d["gen"] != self.c_gen or self.done is not None:
            return
        # A probe that is about to go out inside a predicted window waits (HAE-2)
        end = self.in_pred_window(t) if self.s.ha_pto else None
        if end is not None:
            self.stats["pto_postponed"] += 1
            self.c_gen += 1
            self.push(end + 0.005, "c_pto", dict(gen=self.c_gen, moved=True))
            return
        self.stats["client_pto"] += 1
        if not d["moved"]:
            self.c_pto_count += 1
        if not self.c_ch_acked:
            self.client_send_hello(t)
            return
        acks = frozenset(self.c_recv_pns)
        hs = self.c_keys and len(self.c_content) > 0
        size = ACK_ONLY_SIZE if hs else MAX_DATAGRAM
        self.c_last_ae = self.c_send(t, "PROBE", size, dict(hs=hs, acks=acks))
        self.c_probe_out = True
        self.c_arm(t)

    def on_c_recv(self, t, d):
        if self.done is not None:
            return
        pn, c = d["pn"], d["content"]
        self.c_recv_pns.add(pn)
        self.c_probe_out = False
        if not self.c_ch_acked:
            self.c_ch_acked = True
            sample = max(t - self.c_last_ae - self.p.server_proc_ms / 1000, K_GRANULARITY)
            self.c_srtt, self.c_rttvar, self.c_has_sample = sample, sample / 2, True
            self.c_pto_count = 0
        if c == 0 and not self.c_keys:
            self.c_keys = True
            self.c_initial_ack_due = True
            self.c_content |= self.c_buffer | {0}
            self.c_buffer.clear()
        elif self.c_keys:
            self.c_content.add(c)
        else:
            self.c_buffer.add(c)
        if len(self.c_content) == self.p.server_datagrams:
            self.done = t + self.p.client_proc_ms / 1000
            return
        if not self.c_ack_pending:
            self.c_ack_pending = True
            self.push(t + 0.0005, "c_ack", None)
        self.c_arm(t)

    def on_c_ack(self, t, _):
        self.c_ack_pending = False
        if self.done is not None or not self.c_keys:
            return
        size = MAX_DATAGRAM if self.c_initial_ack_due else ACK_ONLY_SIZE
        self.c_initial_ack_due = False
        hs = len(self.c_content) > 1
        self.c_send(t, "ACK", size, dict(hs=hs, acks=frozenset(self.c_recv_pns)))

    # ------------------------------------------------------------------ server side
    def s_pto_duration(self):
        return self.pto_base(self.s_srtt, self.s_rttvar) * (2 ** self.s_pto_count)

    def s_amp_room(self):
        return float("inf") if self.s_validated else 3 * self.s_recv_bytes - self.s_sent_bytes

    def s_arm(self, now):
        self.s_gen += 1
        if not self.s_inflight or self.s_last_ae is None:
            return
        if self.s_amp_room() < MAX_DATAGRAM:
            if self.s_unsent or self.s_retx:
                self.stats["amp_blocked"] = True
            return  # RFC 9002 §6.2.2.1: no PTO while amplification-blocked
        deadline, moved = self.ha_adjust(self.s_last_ae + self.s_pto_duration(), self.s.server_aware)
        self.push(max(deadline, now), "s_pto", dict(gen=self.s_gen, moved=moved))

    def s_send(self, t, content, probe=False):
        size = self.content_size[content]
        depart = max(t, self.s_tx_free)
        self.s_tx_free = depart + size * 8 / self.link.p.downlink_bps
        pn = self.s_pn
        self.s_pn += 1
        self.s_inflight[pn] = (content, size, depart)
        self.s_bif += size
        self.s_sent_bytes += size
        self.s_last_ae = depart
        self.stats["down_datagrams"] += 1
        self.stats["down_bytes"] += size
        arr = self.link.transit(depart, size, False, self.rng)
        if arr is None:
            self.stats["lost"] += 1
        else:
            self.push(arr, "c_recv", dict(pn=pn, content=content))

    def s_try_send(self, t):
        if not self.s_ready:
            return
        while True:
            while self.s_retx and self.s_retx[0] in self.s_acked:
                self.s_retx.pop(0)
            if self.s_retx:
                c, retx = self.s_retx[0], True
            elif self.s_unsent:
                c, retx = self.s_unsent[0], False
            else:
                break
            size = self.content_size[c]
            if self.s_amp_room() < size:
                self.stats["amp_blocked"] = True
                break
            if self.s_bif + size > self.s_cwnd:
                break
            (self.s_retx if retx else self.s_unsent).pop(0)
            if retx:
                self.stats["retransmissions"] += 1
            self.s_send(t, c)
        self.s_arm(t)

    def on_s_ready(self, t, _):
        self.s_ready = True
        self.s_try_send(t)

    def on_s_recv(self, t, d):
        self.s_recv_bytes += d["size"]
        if d.get("hs"):
            self.s_validated = True
        if d["kind"] == "CH":
            self.s_ch.add(d["idx"])
            if len(self.s_ch) == self.p.client_datagrams and not self.s_started:
                self.s_started = True
                self.push(t + self.p.server_proc_ms / 1000, "s_ready", None)
        self.s_process_acks(t, d.get("acks", frozenset()))
        self.s_try_send(t)

    def s_process_acks(self, t, acks):
        newly = [pn for pn in acks if pn in self.s_inflight]
        if newly:
            largest = max(newly)
            if largest > self.s_largest_acked:
                sample = t - self.s_inflight[largest][2]
                self.s_latest = sample
                if not self.s_has_sample:
                    self.s_srtt, self.s_rttvar, self.s_has_sample = sample, sample / 2, True
                else:
                    self.s_rttvar = 0.75 * self.s_rttvar + 0.25 * abs(self.s_srtt - sample)
                    self.s_srtt = 0.875 * self.s_srtt + 0.125 * sample
                self.s_largest_acked = largest
            for pn in newly:
                c, size, _ = self.s_inflight.pop(pn)
                self.s_bif -= size
                self.s_cwnd += size
                self.s_acked.add(c)
            self.s_pto_count = 0
        self.s_detect_loss(t)

    def s_detect_loss(self, t):
        if self.s_largest_acked < 0:
            return
        thresh = K_TIME_THRESHOLD * max(self.s_srtt, self.s_latest, K_GRANULARITY)
        next_timer = None
        for pn in sorted(self.s_inflight):
            if pn >= self.s_largest_acked:
                break
            c, size, sent = self.s_inflight[pn]
            if self.s_largest_acked - pn >= K_PACKET_THRESHOLD or t - sent >= thresh - 1e-9:
                del self.s_inflight[pn]
                self.s_bif -= size
                if c not in self.s_acked and c not in self.s_retx:
                    self.s_retx.append(c)
            else:
                cand = sent + thresh
                next_timer = cand if next_timer is None else min(next_timer, cand)
        if next_timer is not None:
            self.push(max(next_timer, t + 1e-6), "s_loss", None)

    def on_s_loss(self, t, _):
        self.s_detect_loss(t)
        self.s_try_send(t)

    def on_s_pto(self, t, d):
        if d["gen"] != self.s_gen or not self.s_inflight:
            return
        end = self.in_pred_window(t) if (self.s.ha_pto and self.s.server_aware) else None
        if end is not None:
            self.stats["pto_postponed"] += 1
            self.s_gen += 1
            self.push(end + 0.005, "s_pto", dict(gen=self.s_gen, moved=True))
            return
        self.stats["server_pto"] += 1
        if not d["moved"]:
            self.s_pto_count += 1
        # probe: retransmit up to two of the oldest unacknowledged datagrams
        oldest = []
        for pn in sorted(self.s_inflight):
            c = self.s_inflight[pn][0]
            if c not in self.s_acked and c not in oldest:
                oldest.append(c)
            if len(oldest) == 2:
                break
        for c in oldest:
            if self.s_amp_room() < self.content_size[c]:
                self.stats["amp_blocked"] = True
                break
            self.stats["retransmissions"] += 1
            self.s_send(t, c, probe=True)
        self.s_arm(t)


def simulate(prof, link, t_req, scheme=STANDARD, seed=0, max_time=15.0):
    return HandshakeSim(prof, link, t_req, scheme, random.Random(seed), max_time).run()
