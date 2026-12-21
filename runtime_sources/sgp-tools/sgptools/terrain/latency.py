"""Causal communication-delay queue and deadline-aware update policy."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass
class LatencyConfig:
    communication_mean_s: float = 2.0
    communication_jitter_s: float = 0.8
    sensor_processing_s: float = 0.20
    minimum_latency_s: float = 0.05
    compute_safety_factor: float = 1.15
    initial_full_compute_estimate_s: float = 11.0
    minimum_compute_window_s: float = 2.5
    minimum_step_fraction: float = 0.18
    deadline_backoff_factor: float = 1.35


class DelayedMeasurementBuffer:
    """Store measurements until their simulated communication-ready time."""

    def __init__(self, config: LatencyConfig, seed: int):
        self.config = config
        self.rng = np.random.default_rng(seed)
        self._X = np.empty((0, 3), dtype=np.float64)
        self._y = np.empty((0, 1), dtype=np.float64)
        self._capture = np.empty((0,), dtype=np.float64)
        self._ready = np.empty((0,), dtype=np.float64)
        self.total_enqueued = 0

    def enqueue(
        self,
        X: np.ndarray,
        y: np.ndarray,
        capture_times_s: np.ndarray,
    ) -> np.ndarray:
        X = np.asarray(X, dtype=np.float64).reshape(-1, 3)
        y = np.asarray(y, dtype=np.float64).reshape(-1, 1)
        capture = np.asarray(capture_times_s, dtype=np.float64).reshape(-1)
        if not (len(X) == len(y) == len(capture)):
            raise ValueError("X, y and capture_times_s must have equal lengths")
        random_delay = self.rng.normal(
            self.config.communication_mean_s,
            self.config.communication_jitter_s,
            size=len(X),
        )
        delay = self.config.sensor_processing_s + np.maximum(
            random_delay, self.config.minimum_latency_s
        )
        ready = capture + delay
        self._X = np.vstack((self._X, X))
        self._y = np.vstack((self._y, y))
        self._capture = np.concatenate((self._capture, capture))
        self._ready = np.concatenate((self._ready, ready))
        self.total_enqueued += len(X)
        return ready

    def release(self, decision_time_s: float):
        mask = self._ready <= float(decision_time_s) + 1e-12
        X = self._X[mask]
        y = self._y[mask]
        capture = self._capture[mask]
        ready = self._ready[mask]
        keep = ~mask
        self._X, self._y = self._X[keep], self._y[keep]
        self._capture, self._ready = self._capture[keep], self._ready[keep]
        return X, y, capture, ready

    @property
    def pending_count(self) -> int:
        return int(len(self._ready))

    @property
    def final_ready_time_s(self) -> float:
        return float(np.max(self._ready)) if len(self._ready) else 0.0


def adaptive_step_limits(
    available_interval_s: float,
    estimated_full_compute_s: float,
    gp_steps: int,
    planner_steps: int,
    config: LatencyConfig,
) -> tuple[str, int, int]:
    """Choose full, bounded or hold behavior without looking into the future."""
    interval = max(float(available_interval_s), 0.0)
    required = max(float(estimated_full_compute_s), 1e-6) * config.compute_safety_factor
    if interval >= required:
        return "full", int(gp_steps), int(planner_steps)
    # Optimizers have a non-negligible graph/setup cost even at very small step
    # counts. If the interval cannot cover the estimated minimum useful budget,
    # starting a candidate plan would only create a stale result.
    minimum_useful_compute = max(
        config.minimum_compute_window_s,
        required * config.minimum_step_fraction,
    )
    if interval < minimum_useful_compute:
        return "hold", 0, 0
    fraction = np.clip(interval / required, config.minimum_step_fraction, 1.0)
    return (
        "bounded",
        max(1, int(round(gp_steps * fraction))),
        max(1, int(round(planner_steps * fraction))),
    )
