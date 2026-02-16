"""Tests for the estimator module."""

import math

import pytest

from aperture_recover.estimator import (
    _headroom_stops,
    _round_to_half_stop,
    compute_calibration,
    estimate_aperture,
)
from aperture_recover.models import CalibrationData, ExifData, RawStatistics


def _make_exif(iso=100, t=0.01):
    return ExifData(iso=iso, exposure_time=t)


def _make_stats(
    q50=0.18,
    q95=0.7,
    q99=0.9,
    clip_rate=0.0,
    pixel_count=100000,
    observed_max_dn=4000,
    negative_fraction=0.0,
):
    return RawStatistics(
        q50=q50,
        q95=q95,
        q99=q99,
        clip_rate=clip_rate,
        pixel_count=pixel_count,
        observed_max_dn=observed_max_dn,
        negative_fraction=negative_fraction,
    )


class TestRoundToHalfStop:
    """1/2 stop rounding matches old lens aperture ring (photo-cafeteria.com)."""

    @pytest.mark.parametrize(
        "n_in, expected",
        [
            (1.0, 1.0),
            (1.41, 1.4),
            (2.0, 2.0),
            (2.85, 2.8),
            (4.05, 4.0),
            (5.5, 5.6),
            (8.1, 8.0),
            (16.0, 16.0),
            (22.0, 22.0),
            (10.5, 11.0),
            (6.2, 6.7),
        ],
    )
    def test_known_stops(self, n_in, expected):
        result = _round_to_half_stop(n_in)
        assert abs(result - expected) < 0.15

    def test_zero_returns_zero(self):
        assert _round_to_half_stop(0.0) == 0.0

    def test_negative_returns_zero(self):
        assert _round_to_half_stop(-1.0) == 0.0


class TestHeadroomStops:
    def test_typical(self):
        # q99=0.5 -> headroom = log2(1/0.5) = 1.0 stop
        assert abs(_headroom_stops(0.5) - 1.0) < 0.001

    def test_near_saturation(self):
        # q99=0.99 -> headroom ~ 0.014 stops
        result = _headroom_stops(0.99)
        assert result > 0
        assert result < 0.02

    def test_saturated(self):
        assert _headroom_stops(1.0) == 0.0

    def test_zero(self):
        assert _headroom_stops(0.0) == 0.0


class TestEstimateAperture:
    def test_18_percent_gray(self):
        """When q50=0.18, N = sqrt(0.18/0.18) = 1.0."""
        result = estimate_aperture(
            _make_exif(iso=100, t=1 / 125),
            _make_stats(q50=0.18),
        )
        assert abs(result.aperture_t_est - 1.0) < 0.05

    def test_brighter_scene_gives_larger_aperture(self):
        """q50 > 0.18 -> more light -> larger N estimate."""
        result = estimate_aperture(
            _make_exif(iso=100, t=1 / 125),
            _make_stats(q50=0.36),
        )
        # N = sqrt(0.36/0.18) = sqrt(2) ~ 1.41
        assert abs(result.aperture_t_est - 1.41) < 0.05

    def test_darker_scene_gives_smaller_aperture(self):
        """q50 < 0.18 -> less light -> smaller N estimate."""
        result = estimate_aperture(
            _make_exif(iso=100, t=1 / 125),
            _make_stats(q50=0.09),
        )
        # N = sqrt(0.09/0.18) = sqrt(0.5) ~ 0.707
        assert abs(result.aperture_t_est - 0.71) < 0.05

    def test_iso_and_shutter_cancel_out(self):
        """Changing ISO/shutter with same q50 gives same aperture."""
        result_a = estimate_aperture(
            _make_exif(iso=100, t=1 / 125),
            _make_stats(q50=0.18),
        )
        result_b = estimate_aperture(
            _make_exif(iso=400, t=1 / 500),
            _make_stats(q50=0.18),
        )
        assert abs(result_a.aperture_t_est - result_b.aperture_t_est) < 0.01

    def test_lv_changes_with_different_q50(self):
        """LV should differ when q50 differs (same ISO/shutter)."""
        result_a = estimate_aperture(
            _make_exif(iso=100, t=1 / 125),
            _make_stats(q50=0.18),
        )
        result_b = estimate_aperture(
            _make_exif(iso=100, t=1 / 125),
            _make_stats(q50=0.36),
        )
        assert result_b.lv_ev100_est > result_a.lv_ev100_est

    def test_high_clip_rate_lowers_confidence(self):
        result = estimate_aperture(
            _make_exif(),
            _make_stats(clip_rate=0.25),
        )
        assert result.confidence_score < 0.5
        assert "highlight_clipping_severe" in result.warnings

    def test_moderate_clip_rate_warning(self):
        result = estimate_aperture(
            _make_exif(),
            _make_stats(clip_rate=0.08),
        )
        assert "highlight_clipping_high" in result.warnings

    def test_zero_q50_handled_gracefully(self):
        """Completely black image should not crash."""
        result = estimate_aperture(
            _make_exif(),
            _make_stats(q50=0.0),
        )
        assert result.aperture_t_est >= 0
        assert "q50_zero_or_negative" in result.warnings

    def test_underexposure_warning(self):
        result = estimate_aperture(
            _make_exif(),
            _make_stats(q50=0.005),
        )
        assert "underexposure_severe" in result.warnings
        assert result.confidence_score < 0.3

    def test_overexposure_warning(self):
        result = estimate_aperture(
            _make_exif(),
            _make_stats(q50=0.95),
        )
        assert "overexposure_severe" in result.warnings

    def test_black_level_suspect(self):
        result = estimate_aperture(
            _make_exif(),
            _make_stats(negative_fraction=0.10),
        )
        assert "black_level_suspect" in result.warnings

    def test_no_calibration_warning(self):
        """Without calibration, 'no_calibration' warning is present."""
        result = estimate_aperture(
            _make_exif(),
            _make_stats(q50=0.18, clip_rate=0.0, negative_fraction=0.0),
        )
        assert "no_calibration" in result.warnings
        assert result.confidence_score == 0.7

    def test_rounded_aperture_is_half_stop(self):
        result = estimate_aperture(
            _make_exif(),
            _make_stats(q50=0.72),
        )
        # N = sqrt(0.72/0.18) = 2.0 -> should round to 2.0 (1/2 stop)
        assert abs(result.aperture_t_rounded - 2.0) < 0.1

    def test_headroom_calculated(self):
        result = estimate_aperture(
            _make_exif(),
            _make_stats(q99=0.5),
        )
        assert abs(result.headroom_stops_p99 - 1.0) < 0.01


class TestCalibration:
    """Test calibration computation and calibrated estimation."""

    def test_compute_calibration(self):
        """ref_k = q50 * N^2 / (t * ISO/100)"""
        exif = _make_exif(iso=100, t=0.004)
        stats = _make_stats(q50=0.08)
        calib = compute_calibration(exif, stats, known_aperture=8.0)
        # ref_k = 0.08 * 64 / (0.004 * 1.0) = 1280
        assert abs(calib.ref_k - 1280.0) < 0.1
        assert calib.ref_aperture == 8.0

    def test_calibrated_estimation_recovers_aperture(self):
        """Calibration from f/8 should recover f/8 for same scene."""
        exif = _make_exif(iso=100, t=0.004)
        stats = _make_stats(q50=0.08)
        calib = compute_calibration(exif, stats, known_aperture=8.0)

        # Same file should estimate back to f/8
        result = estimate_aperture(exif, stats, calib=calib)
        assert abs(result.aperture_t_rounded - 8.0) < 0.5

    def test_calibrated_estimation_different_aperture(self):
        """If q50 doubles (2x light), aperture should be ~1 stop wider."""
        exif_ref = _make_exif(iso=100, t=0.004)
        stats_ref = _make_stats(q50=0.08)
        calib = compute_calibration(exif_ref, stats_ref, known_aperture=8.0)

        # Same scene but 2x brighter (1 stop wider = f/5.6)
        exif_test = _make_exif(iso=100, t=0.004)
        stats_test = _make_stats(q50=0.16)
        result = estimate_aperture(exif_test, stats_test, calib=calib)
        # N = sqrt(1280 * 0.004 * 1.0 / 0.16) = sqrt(32) ≈ 5.66
        assert abs(result.aperture_t_est - 5.66) < 0.1

    def test_calibrated_confidence_higher(self):
        """Calibrated estimation should have higher confidence than heuristic."""
        exif = _make_exif(iso=100, t=0.004)
        stats = _make_stats(q50=0.08)
        calib = compute_calibration(exif, stats, known_aperture=8.0)

        result_calib = estimate_aperture(exif, stats, calib=calib)
        result_heuristic = estimate_aperture(exif, stats)
        assert result_calib.confidence_score > result_heuristic.confidence_score

    def test_calibrated_no_calibration_warning(self):
        """Calibrated path should NOT have 'no_calibration' warning."""
        exif = _make_exif(iso=100, t=0.004)
        stats = _make_stats(q50=0.08)
        calib = compute_calibration(exif, stats, known_aperture=8.0)

        result = estimate_aperture(exif, stats, calib=calib)
        assert "no_calibration" not in result.warnings


class TestROIParsing:
    """Test ROI.parse() from models, included here for completeness."""

    from aperture_recover.models import ROI

    def test_full(self):
        roi = self.ROI.parse("full")
        assert roi.x == 0.0 and roi.y == 0.0
        assert roi.w == 1.0 and roi.h == 1.0

    def test_center(self):
        roi = self.ROI.parse("center:0.3x0.4")
        assert abs(roi.w - 0.3) < 0.001
        assert abs(roi.h - 0.4) < 0.001
        assert abs(roi.x - 0.35) < 0.001
        assert abs(roi.y - 0.3) < 0.001

    def test_explicit_coords(self):
        roi = self.ROI.parse("0.1,0.2,0.5,0.6")
        assert abs(roi.x - 0.1) < 0.001
        assert abs(roi.y - 0.2) < 0.001
        assert abs(roi.w - 0.5) < 0.001
        assert abs(roi.h - 0.6) < 0.001

    def test_invalid_raises(self):
        with pytest.raises(ValueError):
            self.ROI.parse("invalid")
