"""LV estimation and aperture reverse-calculation."""

from __future__ import annotations

import logging
import math
from typing import Optional

from aperture_recover.models import (
    CalibrationData,
    EstimationResult,
    ExifData,
    RawStatistics,
)

logger = logging.getLogger(__name__)

# Reference normalised value for 18% gray reflectance in linear RAW.
# Only used as fallback when no calibration is available.
_REFERENCE_Q50: float = 0.18

# Confidence thresholds
_CLIP_RATE_WARN: float = 0.05
_CLIP_RATE_SEVERE: float = 0.20
_Q50_TOO_LOW: float = 0.01
_Q50_TOO_HIGH: float = 0.90


def estimate_aperture(
    exif: ExifData,
    stats: RawStatistics,
    calib: Optional[CalibrationData] = None,
) -> EstimationResult:
    """Estimate aperture from EXIF + RAW statistics.

    With calibration (ref_k from known-aperture reference shot):
        N = sqrt(ref_k * t * (ISO/100) / q50)

    Without calibration (heuristic, unreliable):
        N = sqrt(q50 / 0.18)
    """
    warnings: list[str] = []
    t = exif.exposure_time
    iso = exif.iso

    q50 = stats.q50
    if q50 <= 0:
        warnings.append("q50_zero_or_negative")
        q50 = 1e-6

    if calib is not None:
        # Calibrated path
        n_squared = calib.ref_k * t * (iso / 100.0) / q50
        if n_squared <= 0:
            warnings.append("n_squared_non_positive")
            n_squared = 0.01
        n_continuous = math.sqrt(n_squared)
        lv_est = math.log2(n_continuous**2 / t) - math.log2(iso / 100.0)
        use_calib = True
    else:
        # Heuristic path (no calibration)
        warnings.append("no_calibration")
        ev_correction = math.log2(q50 / _REFERENCE_Q50)
        lv_est = -math.log2(t) - math.log2(iso / 100.0) + ev_correction
        n_squared = t * (iso / 100.0) * (2.0**lv_est)
        if n_squared <= 0:
            warnings.append("n_squared_non_positive")
            n_squared = 0.01
        n_continuous = math.sqrt(n_squared)
        use_calib = False

    n_rounded = _round_to_half_stop(n_continuous)
    headroom = _headroom_stops(stats.q99)
    confidence = _compute_confidence(stats, warnings, calibrated=use_calib)

    return EstimationResult(
        lv_ev100_est=round(lv_est, 2),
        aperture_t_est=round(n_continuous, 2),
        aperture_t_rounded=round(n_rounded, 1),
        headroom_stops_p99=round(headroom, 2),
        confidence_score=round(confidence, 2),
        warnings=warnings,
    )


def compute_calibration(
    exif: ExifData,
    stats: RawStatistics,
    known_aperture: float,
) -> CalibrationData:
    """Compute calibration constant from a reference shot with known aperture.

    The calibration constant ref_k satisfies:
        q50 = ref_k * t * (ISO/100) / N^2

    So: ref_k = q50 * N^2 / (t * (ISO/100))
    """
    t = exif.exposure_time
    iso = exif.iso
    q50 = stats.q50
    n = known_aperture

    ref_k = q50 * (n**2) / (t * (iso / 100.0))

    return CalibrationData(
        camera_id=exif.camera_id,
        ref_k=ref_k,
        ref_iso=iso,
        ref_aperture=known_aperture,
        ref_file=exif.source_file or "unknown",
        ref_q50=q50,
    )


# Standard 1/2 stop f-number series (old lens aperture rings).
# Ref: https://photo-cafeteria.com/aperture-value-table-onfix/
_FNUMBER_HALF_STOPS: tuple[float, ...] = (
    1.0, 1.2, 1.4, 1.7, 2.0, 2.4, 2.8, 3.4, 4.0, 4.8, 5.6, 6.7, 8.0, 9.5,
    11.0, 13.0, 16.0, 19.0, 22.0, 27.0, 32.0,
)


def _round_to_half_stop(n: float) -> float:
    """Round an f-number to the nearest 1/2 stop using the standard series."""
    if n <= 0:
        return 0.0
    if n <= _FNUMBER_HALF_STOPS[0]:
        return _FNUMBER_HALF_STOPS[0]
    if n >= _FNUMBER_HALF_STOPS[-1]:
        # Extend with 2^(k/4) for values >= 32
        k = round(4.0 * math.log2(n))
        return 2.0 ** (k / 4.0)
    # Find nearest in table
    best = _FNUMBER_HALF_STOPS[0]
    for candidate in _FNUMBER_HALF_STOPS:
        if abs(candidate - n) < abs(best - n):
            best = candidate
    return best


def _headroom_stops(q99: float) -> float:
    """How many stops of headroom remain at the p99 level."""
    if q99 <= 0 or q99 >= 1.0:
        return 0.0
    return math.log2(1.0 / q99)


def _compute_confidence(
    stats: RawStatistics,
    warnings: list[str],
    *,
    calibrated: bool = False,
) -> float:
    """Compute 0..1 confidence score based on data quality indicators."""
    score = 1.0

    if not calibrated:
        # Heuristic penalty (no calibration)
        score *= 0.7

    if stats.clip_rate > _CLIP_RATE_SEVERE:
        score *= 0.3
        warnings.append("highlight_clipping_severe")
    elif stats.clip_rate > _CLIP_RATE_WARN:
        score *= 0.6
        warnings.append("highlight_clipping_high")

    if stats.q50 < _Q50_TOO_LOW:
        score *= 0.4
        warnings.append("underexposure_severe")
    elif stats.q50 > _Q50_TOO_HIGH:
        score *= 0.5
        warnings.append("overexposure_severe")

    if stats.negative_fraction > 0.05:
        score *= 0.7
        warnings.append("black_level_suspect")

    return max(0.0, min(1.0, score))
