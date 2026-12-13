"""Deterministic bitrate controller. Capability is a ceiling, not thermal qualification."""
from __future__ import annotations

from dataclasses import dataclass
import math


@dataclass
class ClientTelemetry:
    received_at: float = -1e9
    max_mbps: float = 30.0
    decoder_queue: int = 0
    decode_ms: float = 0.0
    jitter_ms: float = 0.0
    thermal_stage: int = 0
    thermal_status: int = 0
    battery_c: float = 0.0
    headroom: float = -1.0
    dropped: int = 0

    def update(self, values: dict, now: float):
        specs = {"maxMbps": ("max_mbps", 4., 200.), "queue": ("decoder_queue", 0, 64),
                 "decodeMs": ("decode_ms", 0., 1000.), "jitterMs": ("jitter_ms", 0., 1000.),
                 "stage": ("thermal_stage", 0, 3), "thermal": ("thermal_status", 0, 6),
                 "batteryC": ("battery_c", 0., 80.), "headroom": ("headroom", -1., 10.),
                 "dropped": ("dropped", 0, 1e9)}
        for key, (attr, lo, hi) in specs.items():
            if key in values:
                v = float(values[key])
                if not math.isfinite(v):
                    raise ValueError(f"invalid telemetry {key}")
                setattr(self, attr, max(lo, min(hi, v)))
        self.received_at = now


class AdaptiveQuality:
    def __init__(self, base: float = 30., wifi: bool = False, maximum: float = 80.):
        self.current = max(4., min(base, maximum))
        self.base = self.current
        self.transport_maximum = 80. if wifi else 68.
        self.maximum = min(maximum, self.transport_maximum)
        self.targets = {"desktop": maximum, "media": maximum, "windows": maximum, "scene": maximum}
        self.manual: float | None = None
        self.telemetry = ClientTelemetry()
        self.wifi = wifi
        self.reason = "30 Mbps baseline"
        self.limit = self.current
        self._healthy_since: float | None = None
        self._last_cut = -1e9
        self._slow = 0
        self._overload_streak = 0
        self._last_overload_rx = -1e9
        self._last_dropped = 0

    def tick(self, now: float, tx_ms: float, mode: str, fps: float = 60.) -> float:
        t = self.telemetry
        fresh = now - t.received_at <= 3.
        cap = min(self.maximum, t.max_mbps if fresh else self.base)
        desired = min(cap, self.manual if self.manual is not None else self.targets.get(mode, self.maximum))
        # Phone ThermalGovernor applies hysteresis before bumping thermal_stage.
        # Devices like Galaxy A35 report idle headroom >=0.80 at 34-36C (HAL LIGHT=0.833,
        # MODERATE=0.90), so only enforce headroom thermal caps at >=0.92 or >=1.00.
        thermal_cap = desired
        if fresh:
            if t.thermal_stage >= 3 or t.thermal_status >= 3 or t.battery_c >= 43.0 or t.headroom >= 1.0:
                thermal_cap = min(thermal_cap, 12.)
            elif t.thermal_stage >= 2 or t.thermal_status >= 2 or t.battery_c >= 41.0 or t.headroom >= 0.92:
                thermal_cap = min(thermal_cap, 20.)
            elif t.thermal_stage >= 1 or t.thermal_status >= 1 or t.battery_c >= 39.0:
                thermal_cap = min(thermal_cap, 30.)
        severe_hot = fresh and (t.thermal_stage >= 3 or t.thermal_status >= 3 or t.battery_c >= 43.0 or t.headroom >= 1.0)
        hot_limit = thermal_cap < desired or severe_hot
        dropped_delta = max(0, int(t.dropped) - int(self._last_dropped)) if fresh else 0
        if fresh:
            self._last_dropped = t.dropped
        raw_overloaded = fresh and (
            dropped_delta >= 2
            or t.decoder_queue >= 3
            or t.decode_ms > 1000. / max(1., fps) * 1.5
            or t.jitter_ms > 20.
        )
        if not raw_overloaded:
            self._overload_streak = 0
            self._last_overload_rx = -1e9
        elif t.received_at != self._last_overload_rx:
            self._last_overload_rx = t.received_at
            self._overload_streak += 1
        overloaded = raw_overloaded and (dropped_delta >= 2 or self._overload_streak >= 2)
        desired = min(desired, thermal_cap)
        self.limit = max(4., desired)
        self._slow = self._slow + 1 if tx_ms > (12. if self.wifi else 18.) else 0
        bad = severe_hot or overloaded or self._slow >= 2
        if self.current > self.limit:
            self.current = self.limit
            self._last_cut = now
        if bad:
            self.reason = "Phone thermal limit" if severe_hot else "Decoder backlog" if overloaded else "Link congestion"
            self._healthy_since = None
            if now - self._last_cut >= 2.:
                self.current = max(6. if self.wifi else 12., round(self.current * .72, 1))
                self._last_cut = now
            self._slow = 0
            self._overload_streak = 0
        elif not fresh:
            self.reason = "Waiting for phone telemetry"
            self._healthy_since = None
        elif hot_limit:
            self._healthy_since = None
            self.reason = "Phone thermal limit"
        elif tx_ms < (5. if self.wifi else 12.):
            if self._healthy_since is None:
                self._healthy_since = now
            if now - self._healthy_since >= 30. and now - self._last_cut >= 60.:
                self.current = min(self.limit, self.current + 5.)
                self._healthy_since = now
            self.reason = "Manual target" if self.manual is not None else "Thermal and link headroom"
        else:
            self._healthy_since = None
        return self.current
