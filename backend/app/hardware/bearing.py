"""Planar TDOA bearing solver (0 <= deg < 360)."""

from __future__ import annotations

import math
from typing import Optional, Sequence

import numpy as np

from app.config import MIC_POSITIONS_M, SAMPLE_RATE_HZ, SPEED_OF_SOUND_MPS


def solve_bearing_deg(
    dt12_samples: float,
    dt13_samples: float,
    mic_positions_m: Sequence[tuple[float, float]] = MIC_POSITIONS_M,
    sample_rate_hz: int = SAMPLE_RATE_HZ,
    speed_of_sound_mps: float = SPEED_OF_SOUND_MPS,
) -> Optional[float]:
    """Estimate source azimuth bearing in degrees [0.0, 360.0) from TDOA deltas.

    Convention:
        dt1j = t_j - t_1 (in PCM samples) for a plane wave arriving from unit vector u:
            (p_j - p_1) . u = -c * (dt1j / fs)
        Bearing is atan2(u_y, u_x) normalized to [0, 360).

    Returns None for degenerate geometry, zero/non-finite inputs, or singular matrices.
    """
    if len(mic_positions_m) < 3 or sample_rate_hz <= 0 or speed_of_sound_mps <= 0:
        return None
    if not (math.isfinite(dt12_samples) and math.isfinite(dt13_samples)):
        return None

    p1 = np.asarray(mic_positions_m[0], dtype=np.float64)
    p2 = np.asarray(mic_positions_m[1], dtype=np.float64)
    p3 = np.asarray(mic_positions_m[2], dtype=np.float64)

    A = np.vstack([p2 - p1, p3 - p1])  # 2x2 baseline matrix
    det = float(np.linalg.det(A))
    if abs(det) < 1e-9:
        return None

    # Convert sample deltas to path-length differences (meters)
    b = -speed_of_sound_mps * np.array(
        [dt12_samples / float(sample_rate_hz), dt13_samples / float(sample_rate_hz)],
        dtype=np.float64,
    )

    try:
        u = np.linalg.solve(A, b)
    except np.linalg.LinAlgError:
        return None

    norm = float(np.linalg.norm(u))
    if not math.isfinite(norm) or norm < 1e-9:
        return None

    angle_deg = math.degrees(math.atan2(float(u[1]), float(u[0]))) % 360.0
    if not math.isfinite(angle_deg):
        return None
    # Guard floating-point edge case where x % 360.0 == 360.0
    if angle_deg >= 360.0:
        angle_deg = 0.0
    return float(angle_deg)
