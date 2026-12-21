"""Minimal 2D constant-velocity Kalman filter (state: x, y, vx, vy)."""

from __future__ import annotations

import math

import numpy as np


class Kalman2D:
    """Constant-velocity 2D Kalman filter with cheap PSD-stable covariance updates.

    Both axes share the same 2x2 covariance (isotropic model), so state updates use
    scalar arithmetic instead of 4x4 matrix products; this keeps tracking fast for
    hundreds of particles.
    """

    def __init__(self, process_noise: float = 1.0, measurement_noise: float = 1.0):
        self.process_noise = float(process_noise)
        self.measurement_noise = float(measurement_noise)
        if self.process_noise < 0:
            raise ValueError("process_noise 不能为负")
        if self.measurement_noise <= 0:
            raise ValueError("measurement_noise 必须大于 0")
        self._r = self.measurement_noise ** 2
        self._x = 0.0
        self._y = 0.0
        self._vx = 0.0
        self._vy = 0.0
        self._p00 = self.measurement_noise
        self._p01 = 0.0
        self._p11 = (self.measurement_noise * 4.0) ** 2
        self.initialized = False

    @property
    def state(self) -> np.ndarray:
        return np.array([self._x, self._y, self._vx, self._vy], dtype=np.float64)

    @property
    def cov(self) -> np.ndarray:
        p00, p01, p11 = self._p00, self._p01, self._p11
        return np.array(
            [
                [p00, 0.0, p01, 0.0],
                [0.0, p00, 0.0, p01],
                [p01, 0.0, p11, 0.0],
                [0.0, p01, 0.0, p11],
            ],
            dtype=np.float64,
        )

    def _stabilize(self) -> None:
        p00 = max(self._p00, 1e-12)
        p11 = max(self._p11, 1e-12)
        max_p01 = math.sqrt(p00 * p11)
        p01 = self._p01
        if max_p01 > 0 and abs(p01) > max_p01 * 0.999999:
            p01 = math.copysign(max_p01 * 0.999999, p01)
        self._p00, self._p01, self._p11 = p00, p01, p11

    def initialize(self, x: float, y: float) -> None:
        self._x = float(x)
        self._y = float(y)
        self._vx = 0.0
        self._vy = 0.0
        r = self.measurement_noise
        self._p00 = r
        self._p01 = 0.0
        self._p11 = (r * 4.0) ** 2
        self.initialized = True

    @property
    def position(self) -> tuple[float, float]:
        return self._x, self._y

    @property
    def velocity(self) -> tuple[float, float]:
        return self._vx, self._vy

    def predict(self, dt_frames: float = 1.0) -> tuple[float, float]:
        if dt_frames <= 0:
            raise ValueError(f"预测帧间隔必须为正: {dt_frames}")
        if not self.initialized:
            return 0.0, 0.0
        dt = float(dt_frames)
        self._x += self._vx * dt
        self._y += self._vy * dt
        dt2 = dt * dt
        dt3 = dt2 * dt
        dt4 = dt2 * dt2
        q = self.process_noise
        p00 = self._p00
        p01 = self._p01
        p11 = self._p11
        self._p00 = p00 + 2.0 * dt * p01 + dt2 * p11 + q * dt4 / 4.0
        self._p01 = p01 + dt * p11 + q * dt3 / 2.0
        self._p11 = p11 + q * dt2
        self._stabilize()
        return self._x, self._y

    def update(self, x: float, y: float) -> None:
        if not self.initialized:
            self.initialize(x, y)
            return
        x = float(x)
        y = float(y)
        s = self._p00 + self._r
        if s <= 0:
            s = self._r
        k0 = self._p00 / s
        k1 = self._p01 / s
        innovation_x = x - self._x
        innovation_y = y - self._y
        self._x += k0 * innovation_x
        self._y += k0 * innovation_y
        self._vx += k1 * innovation_x
        self._vy += k1 * innovation_y
        p00, p01, p11 = self._p00, self._p01, self._p11
        self._p00 = p00 - k0 * p00
        self._p01 = p01 - k0 * p01
        self._p11 = p11 - k1 * p01
        self._stabilize()
