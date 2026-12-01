"""Edge early-warning fallback (R11) — runs on the ward gateway, dependency-free (no pandas/numpy).

When the cloud link is up the gateway only forwards readings. When it is down it:
  1. keeps every reading in a bounded store-and-forward buffer, and
  2. scores the transparent NEWS2 rule on the last 5 readings (≈ 5-minute smoothing — the same reference rule
     the cloud shows next to the model), plus a single-reading NEWS2 ≥ 9 override, and raises a LOCAL alert on a
     Critical result (ward display / pager). The edge deliberately uses the rule, not the model: when the cloud is
     unreachable a conservative, explainable rule that over-alerts is the safe fallback.
On reconnection the buffer is flushed in sensor order before any new reading, so the cloud catches up
without gaps (and de-duplicates any QoS-1 redelivery by msgId). If a newer reading had already reached the
cloud by another path, the R9 pipeline flags the older ones as late, re-orders them into history and only
pages for those that are still clinically recent.
"""
from __future__ import annotations

import logging
from collections import defaultdict, deque

log = logging.getLogger("smartvitals.edge")
UNAMBIGUOUS_CRITICAL_NEWS2 = 9          # see src/labelling.py
PLAUSIBLE = {"hr_bpm": (20, 250), "spo2_pct": (50, 100), "resp_bpm": (3, 70), "sbp_mmhg": (50, 260), "temp_c": (30, 43)}


def news2_score(hr, spo2, rr, sbp, temp, on_oxygen=False, avpu="A"):
    """Pure-Python NEWS2 (RCP 2017, SpO2 scale 1). Missing values are skipped (lower bound)."""
    s, any3 = 0, False
    parts = [
        (rr, [(8, 3), (11, 1), (20, 0), (24, 2), (float("inf"), 3)]),
        (spo2, [(91, 3), (93, 2), (95, 1), (float("inf"), 0)]),
        (sbp, [(90, 3), (100, 2), (110, 1), (219, 0), (float("inf"), 3)]),
        (hr, [(40, 3), (50, 1), (90, 0), (110, 1), (130, 2), (float("inf"), 3)]),
        (temp, [(35.0, 3), (36.0, 1), (38.0, 0), (39.0, 1), (float("inf"), 2)]),
    ]
    for i, (v, cuts) in enumerate(parts):
        if v is None:
            continue
        v = round(v, 1) if i == 4 else round(v)
        sc = next(score for limit, score in cuts if v <= limit)
        s += sc
        any3 |= sc == 3
    s += 2 if on_oxygen else 0
    if avpu != "A":
        s, any3 = s + 3, True
    return s, any3


def label(total, any3):
    return "Critical" if total >= 7 else "Warning" if total >= 5 or any3 else "Normal"


class EdgeFallback:
    def __init__(self, window: int = 5, buffer_max: int = 20_000):
        self.windows = defaultdict(lambda: deque(maxlen=window))
        self.buffer: deque = deque(maxlen=buffer_max)
        self.last_local = {}
        self.local_alerts: list[dict] = []

    def observe(self, pkt: dict) -> str:
        """Update the patient's window with a plausible reading and return the smoothed-rule label."""
        clean = {k: (pkt.get(k) if pkt.get(k) is not None and lo <= pkt[k] <= hi else None) for k, (lo, hi) in PLAUSIBLE.items()}
        w = self.windows[pkt["patientId"]]
        w.append(clean)
        mean = {}
        for k in PLAUSIBLE:
            vals = [r[k] for r in w if r[k] is not None]
            mean[k] = sum(vals) / len(vals) if vals else None
        total, any3 = news2_score(mean["hr_bpm"], mean["spo2_pct"], mean["resp_bpm"], mean["sbp_mmhg"], mean["temp_c"],
                                  pkt.get("on_oxygen", False), pkt.get("avpu", "A"))
        single, _ = news2_score(clean["hr_bpm"], clean["spo2_pct"], clean["resp_bpm"], clean["sbp_mmhg"], clean["temp_c"],
                                pkt.get("on_oxygen", False), pkt.get("avpu", "A"))
        return "Critical" if single >= UNAMBIGUOUS_CRITICAL_NEWS2 else label(total, any3)

    def offline(self, pkt: dict) -> str:
        """Cloud unreachable: buffer the packet and alert locally on a new Critical episode."""
        self.buffer.append(pkt)
        lab = self.observe(pkt)
        if lab == "Critical" and self.last_local.get(pkt["patientId"]) != "Critical":
            alert = {"patientId": pkt["patientId"], "ts": pkt["ts"], "label": lab}
            self.local_alerts.append(alert)
            log.warning("EDGE ALERT (cloud offline): %s Critical at %s — local ward alarm raised", pkt["patientId"], pkt["ts"])
        self.last_local[pkt["patientId"]] = lab
        return lab

    def flush(self, send) -> int:
        """Forward buffered packets once the link is back; stops at the first failure. Returns the number sent."""
        n = 0
        while self.buffer:
            if not send(self.buffer[0]):
                break
            self.buffer.popleft()
            n += 1
        if n:
            log.info("Store-and-forward: %d buffered readings sent in sensor order", n)
        return n
