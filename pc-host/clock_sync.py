"""Phase 12 PTP-style clock offset, RTT, and prediction horizon estimator on port 9944."""

from __future__ import annotations

import threading
from dataclasses import dataclass


@dataclass(slots=True)
class ClockSyncStats:
    samples: int = 0
    rtt_ms: float = 0.0
    min_rtt_ms: float = 0.0
    jitter_ms: float = 0.0
    clock_offset_ns: int = 0
    prediction_lead_ms: float = 16.0


class ClockSyncEstimator:
    """Tracks PC-phone one-way clock offset, smoothed RTT, and scanout prediction horizon."""

    def __init__(self, base_lead_ms: float = 16.0) -> None:
        self._lock = threading.Lock()
        self._base_lead_ms = max(4.0, min(40.0, float(base_lead_ms)))
        self._stats = ClockSyncStats(prediction_lead_ms=self._base_lead_ms)
        self._last_rtt_ms: float = 0.0

    def record_exchange(
        self,
        t1_client_ns: int,
        t2_host_ns: int,
        t3_host_ns: int,
        t4_client_ns: int,
    ) -> ClockSyncStats:
        """Update RTT/offset from a 4-timestamp PTP/NTP exchange."""
        if t1_client_ns <= 0 or t2_host_ns <= 0 or t3_host_ns < t2_host_ns or t4_client_ns < t1_client_ns:
            return self.snapshot()
        rtt_ns = max(0, (t4_client_ns - t1_client_ns) - (t3_host_ns - t2_host_ns))
        rtt_ms = float(rtt_ns) / 1_000_000.0
        offset_ns = ((t2_host_ns - t1_client_ns) + (t3_host_ns - t4_client_ns)) // 2

        with self._lock:
            s = self._stats
            s.samples += 1
            if s.samples == 1:
                s.rtt_ms = rtt_ms
                s.min_rtt_ms = rtt_ms
                s.jitter_ms = 0.0
                s.clock_offset_ns = int(offset_ns)
            else:
                s.rtt_ms = s.rtt_ms * 0.8 + rtt_ms * 0.2
                s.min_rtt_ms = min(s.min_rtt_ms, rtt_ms)
                delta = abs(rtt_ms - self._last_rtt_ms)
                s.jitter_ms = s.jitter_ms * 0.85 + delta * 0.15
                s.clock_offset_ns = int(offset_ns)
            self._last_rtt_ms = rtt_ms
            # Prediction lead accounts for 1-way transport (~0.5*RTT) + encode/decode pipeline margin
            s.prediction_lead_ms = max(
                6.0,
                min(38.0, 0.5 * s.rtt_ms + self._base_lead_ms * 0.75 + s.jitter_ms * 0.5),
            )
            return ClockSyncStats(
                samples=s.samples,
                rtt_ms=s.rtt_ms,
                min_rtt_ms=s.min_rtt_ms,
                jitter_ms=s.jitter_ms,
                clock_offset_ns=s.clock_offset_ns,
                prediction_lead_ms=s.prediction_lead_ms,
            )

    def update_from_client_report(self, rtt_ms: float, offset_ns: int) -> ClockSyncStats:
        """Accept smoothed RTT/offset reported back from the Android client."""
        rtt = max(0.0, min(500.0, float(rtt_ms)))
        with self._lock:
            s = self._stats
            s.samples += 1
            s.rtt_ms = rtt
            if s.min_rtt_ms <= 0.0 or rtt < s.min_rtt_ms:
                s.min_rtt_ms = rtt
            s.clock_offset_ns = int(offset_ns)
            s.prediction_lead_ms = max(6.0, min(38.0, 0.5 * rtt + self._base_lead_ms * 0.75))
            return self.snapshot()

    def recommended_lead_sec(self, encode_ms: float = 10.0) -> float:
        with self._lock:
            lead_ms = max(self._stats.prediction_lead_ms, 0.5 * self._stats.rtt_ms + max(0.0, encode_ms))
            return max(0.004, min(0.045, lead_ms * 0.001))

    def snapshot(self) -> ClockSyncStats:
        with self._lock:
            s = self._stats
            return ClockSyncStats(
                samples=s.samples,
                rtt_ms=round(s.rtt_ms, 2),
                min_rtt_ms=round(s.min_rtt_ms, 2),
                jitter_ms=round(s.jitter_ms, 2),
                clock_offset_ns=s.clock_offset_ns,
                prediction_lead_ms=round(s.prediction_lead_ms, 2),
            )
