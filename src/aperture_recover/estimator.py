"""LV estimation and aperture reverse-calculation."""

from __future__ import annotations

import logging
import math
import statistics
from typing import Optional, Sequence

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


def _compute_meter_deviation(exif: ExifData) -> Optional[float]:
    """Compute metering deviation in stops: how far actual exposure departs from
    the camera's metered ideal.

    Uses the APEX system:  Ev_actual = Tv + Sv,  Ev_metered = Bv + Sv
    => deviation = Tv - Bv  (positive = overexposed relative to meter)

    Returns None when BrightnessValue is unavailable.
    """
    if exif.brightness_value is None:
        return None
    tv = -math.log2(exif.exposure_time)  # APEX Tv
    bv = exif.brightness_value  # APEX Bv (from EXIF)
    return round(tv - bv, 3)


def estimate_aperture(
    exif: ExifData,
    stats: RawStatistics,
    calib: Optional[CalibrationData] = None,
) -> EstimationResult:
    """Estimate aperture from EXIF + RAW statistics.

    **Primary method (Bv-based)**:
    When both calibration ``ref_bv`` and EXIF ``BrightnessValue`` are available,
    use the camera's internal metering to derive the aperture change relative to
    the calibration shot:

        Av_new = Av_ref + (Bv_ref - Bv_new)
        N_new  = 2^(Av_new / 2)

    This approach is robust against scene-content variation because Bv comes from
    the camera's full-frame metering (not a small ROI).

    **Fallback method (q50-based)**:
    When Bv is unavailable, use the ROI median pixel value:

        N = sqrt(ref_k * t * (ISO/100) / q50)   (calibrated)
        N = sqrt(q50 / 0.18)                      (heuristic)

    Exposure compensation handling depends on shooting mode:
      - Manual mode (ExposureProgram=1): EC is ignored because the
        recorded ExposureTime/ISO *are* the actual exposure.
      - Auto modes (Aperture-priority, etc.): the camera already adjusted
        ExposureTime (and/or ISO) to include EC, so we undo that shift
        to normalise to 0 EV metering.
    """
    warnings: list[str] = []
    t = exif.exposure_time
    iso = exif.iso
    ev_comp = exif.exposure_compensation if exif.exposure_compensation is not None else 0.0

    apply_ec = not exif.is_manual_mode and ev_comp != 0.0

    q50 = stats.q50
    if q50 <= 0:
        warnings.append("q50_zero_or_negative")
        q50 = 1e-6

    meter_dev = _compute_meter_deviation(exif)

    # --- Choose estimation method ---
    use_bv = (
        calib is not None
        and calib.ref_bv is not None
        and exif.brightness_value is not None
    )

    if use_bv:
        # Bv-based estimation (primary)
        assert calib is not None and calib.ref_bv is not None
        bv_ref = calib.ref_bv
        bv_new = exif.brightness_value
        assert bv_new is not None

        av_ref = 2.0 * math.log2(calib.ref_aperture)  # Av = 2 * log2(N)
        delta_bv = bv_ref - bv_new  # positive = darker scene → wider aperture

        av_new = av_ref + delta_bv
        n_continuous = 2.0 ** (av_new / 2.0)
        lv_est = math.log2(n_continuous**2 / t) - math.log2(iso / 100.0)
        estimation_method = "bv"
    elif calib is not None:
        # q50-based calibrated path (fallback)
        n_squared = calib.ref_k * t * (iso / 100.0) / q50
        if n_squared <= 0:
            warnings.append("n_squared_non_positive")
            n_squared = 0.01
        n_continuous = math.sqrt(n_squared)
        lv_est = math.log2(n_continuous**2 / t) - math.log2(iso / 100.0)
        estimation_method = "q50"
    else:
        # Heuristic path (no calibration at all)
        warnings.append("no_calibration")
        ev_correction = math.log2(q50 / _REFERENCE_Q50)
        lv_est = -math.log2(t) - math.log2(iso / 100.0) + ev_correction
        n_squared = t * (iso / 100.0) * (2.0**lv_est)
        if n_squared <= 0:
            warnings.append("n_squared_non_positive")
            n_squared = 0.01
        n_continuous = math.sqrt(n_squared)
        estimation_method = "q50"

    use_calib = calib is not None

    if apply_ec:
        n_continuous = n_continuous * (2.0 ** (ev_comp / 2.0))
        lv_est = lv_est - ev_comp
        if abs(ev_comp) > 0:
            warnings.append(f"ec_applied:{ev_comp:+.1f}EV")

    n_rounded = _round_to_half_stop(n_continuous)
    headroom = _headroom_stops(stats.q99)
    confidence = _compute_confidence(stats, warnings, calibrated=use_calib, method=estimation_method)

    return EstimationResult(
        lv_ev100_est=round(lv_est, 2),
        aperture_t_est=round(n_continuous, 2),
        aperture_t_rounded=round(n_rounded, 1),
        headroom_stops_p99=round(headroom, 2),
        confidence_score=round(confidence, 2),
        estimation_method=estimation_method,
        meter_deviation_stops=meter_dev,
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
        ref_bv=exif.brightness_value,
    )


def compute_calibration_from_samples(
    samples: Sequence[tuple[ExifData, RawStatistics]],
    known_aperture: float,
) -> CalibrationData:
    """Compute calibration from multiple reference shots (median ref_k).

    Reduces noise and outliers compared to a single shot. Uses median ref_k
    and median ref_q50; ref_k_std and ref_k_count are set for diagnostics.
    All samples must be from the same camera and same known aperture.
    """
    if not samples:
        raise ValueError("At least one (exif, stats) sample is required")
    ref_k_list: list[float] = []
    ref_q50_list: list[float] = []
    ref_bv_list: list[float] = []
    first_exif = samples[0][0]
    for exif, stats in samples:
        if exif.camera_id != first_exif.camera_id:
            raise ValueError(
                f"All samples must share the same camera_id; got {exif.camera_id} vs {first_exif.camera_id}"
            )
        t = exif.exposure_time
        iso = exif.iso
        q50 = stats.q50
        n = known_aperture
        ref_k_list.append(q50 * (n**2) / (t * (iso / 100.0)))
        ref_q50_list.append(q50)
        if exif.brightness_value is not None:
            ref_bv_list.append(exif.brightness_value)
    ref_k = statistics.median(ref_k_list)
    ref_q50_med = statistics.median(ref_q50_list)
    ref_bv_med = statistics.median(ref_bv_list) if ref_bv_list else None
    ref_k_std = statistics.stdev(ref_k_list) if len(ref_k_list) > 1 else None
    return CalibrationData(
        camera_id=first_exif.camera_id,
        ref_k=ref_k,
        ref_iso=first_exif.iso,
        ref_aperture=known_aperture,
        ref_file=first_exif.source_file or "unknown",
        ref_q50=ref_q50_med,
        ref_bv=ref_bv_med,
        ref_k_std=ref_k_std,
        ref_k_count=len(samples),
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
    method: str = "q50",
) -> float:
    """Compute 0..1 confidence score based on data quality indicators."""
    score = 1.0

    if not calibrated:
        score *= 0.7
    elif method == "bv":
        # Bv-based is generally more stable than q50; give a small bonus
        score *= 1.0
    else:
        # q50-based calibrated
        score *= 0.95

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
