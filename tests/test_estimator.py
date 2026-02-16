"""Tests for the estimator module."""

import math

import pytest

from aperture_recover.estimator import (
    _compute_meter_deviation,
    _headroom_stops,
    _round_to_half_stop,
    compute_calibration,
    compute_calibration_from_samples,
    estimate_aperture,
)
from aperture_recover.models import CalibrationData, ExifData, RawStatistics


def _make_exif(
    iso=100,
    t=0.01,
    exposure_compensation=None,
    exposure_program=None,
    brightness_value=None,
    recommended_exposure_index=None,
):
    return ExifData(
        iso=iso,
        exposure_time=t,
        exposure_compensation=exposure_compensation,
        exposure_program=exposure_program,
        brightness_value=brightness_value,
        recommended_exposure_index=recommended_exposure_index,
    )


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
        assert abs(_headroom_stops(0.5) - 1.0) < 0.001

    def test_near_saturation(self):
        result = _headroom_stops(0.99)
        assert result > 0
        assert result < 0.02

    def test_saturated(self):
        assert _headroom_stops(1.0) == 0.0

    def test_zero(self):
        assert _headroom_stops(0.0) == 0.0


class TestMeterDeviation:
    """Test _compute_meter_deviation helper."""

    def test_returns_none_when_bv_missing(self):
        exif = _make_exif(iso=100, t=0.01, brightness_value=None)
        assert _compute_meter_deviation(exif) is None

    def test_zero_deviation(self):
        # Tv = -log2(1/125) = log2(125) ≈ 6.966
        # If Bv == Tv then deviation == 0
        t = 1 / 125
        tv = -math.log2(t)
        exif = _make_exif(iso=100, t=t, brightness_value=tv)
        dev = _compute_meter_deviation(exif)
        assert dev is not None
        assert abs(dev) < 0.001

    def test_overexposed_positive(self):
        # Overexposed: Tv > Bv => positive deviation
        exif = _make_exif(iso=100, t=1 / 125, brightness_value=5.0)
        dev = _compute_meter_deviation(exif)
        assert dev is not None
        tv = -math.log2(1 / 125)  # ~6.966
        assert abs(dev - (tv - 5.0)) < 0.01


class TestEstimateAperture:
    def test_18_percent_gray(self):
        """When q50=0.18, N = sqrt(0.18/0.18) = 1.0 (heuristic, no calibration)."""
        result = estimate_aperture(
            _make_exif(iso=100, t=1 / 125),
            _make_stats(q50=0.18),
        )
        assert abs(result.aperture_t_est - 1.0) < 0.05
        assert result.estimation_method == "q50"

    def test_brighter_scene_gives_larger_aperture(self):
        result = estimate_aperture(
            _make_exif(iso=100, t=1 / 125),
            _make_stats(q50=0.36),
        )
        assert abs(result.aperture_t_est - 1.41) < 0.05

    def test_darker_scene_gives_smaller_aperture(self):
        result = estimate_aperture(
            _make_exif(iso=100, t=1 / 125),
            _make_stats(q50=0.09),
        )
        assert abs(result.aperture_t_est - 0.71) < 0.05

    def test_iso_and_shutter_cancel_out(self):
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
        assert abs(result.aperture_t_rounded - 2.0) < 0.1

    def test_headroom_calculated(self):
        result = estimate_aperture(
            _make_exif(),
            _make_stats(q99=0.5),
        )
        assert abs(result.headroom_stops_p99 - 1.0) < 0.01

    def test_meter_deviation_in_result(self):
        """When brightness_value is available, meter_deviation is populated."""
        exif = _make_exif(iso=100, t=1 / 125, brightness_value=6.0)
        result = estimate_aperture(exif, _make_stats())
        assert result.meter_deviation_stops is not None

    def test_meter_deviation_none_without_bv(self):
        """When brightness_value is missing, meter_deviation is None."""
        result = estimate_aperture(_make_exif(), _make_stats())
        assert result.meter_deviation_stops is None


class TestCalibrationQ50:
    """Test q50-based calibration and calibrated estimation (no Bv)."""

    def test_compute_calibration(self):
        exif = _make_exif(iso=100, t=0.004)
        stats = _make_stats(q50=0.08)
        calib = compute_calibration(exif, stats, known_aperture=8.0)
        assert abs(calib.ref_k - 1280.0) < 0.1
        assert calib.ref_aperture == 8.0
        assert calib.ref_bv is None  # no brightness_value in exif

    def test_calibrated_estimation_recovers_aperture(self):
        """Calibration from f/8 should recover f/8 for same scene (q50 fallback)."""
        exif = _make_exif(iso=100, t=0.004)
        stats = _make_stats(q50=0.08)
        calib = compute_calibration(exif, stats, known_aperture=8.0)

        result = estimate_aperture(exif, stats, calib=calib)
        assert abs(result.aperture_t_rounded - 8.0) < 0.5
        assert result.estimation_method == "q50"

    def test_calibrated_estimation_different_aperture(self):
        """If q50 doubles (2x light), aperture should be ~1 stop wider."""
        exif_ref = _make_exif(iso=100, t=0.004)
        stats_ref = _make_stats(q50=0.08)
        calib = compute_calibration(exif_ref, stats_ref, known_aperture=8.0)

        exif_test = _make_exif(iso=100, t=0.004)
        stats_test = _make_stats(q50=0.16)
        result = estimate_aperture(exif_test, stats_test, calib=calib)
        assert abs(result.aperture_t_est - 5.66) < 0.1

    def test_calibrated_confidence_higher(self):
        exif = _make_exif(iso=100, t=0.004)
        stats = _make_stats(q50=0.08)
        calib = compute_calibration(exif, stats, known_aperture=8.0)

        result_calib = estimate_aperture(exif, stats, calib=calib)
        result_heuristic = estimate_aperture(exif, stats)
        assert result_calib.confidence_score > result_heuristic.confidence_score

    def test_calibrated_no_calibration_warning(self):
        exif = _make_exif(iso=100, t=0.004)
        stats = _make_stats(q50=0.08)
        calib = compute_calibration(exif, stats, known_aperture=8.0)

        result = estimate_aperture(exif, stats, calib=calib)
        assert "no_calibration" not in result.warnings


class TestCalibrationBv:
    """Test Bv-based estimation (primary method)."""

    def _make_bv_calib(self, ref_bv=5.0, ref_aperture=8.0) -> CalibrationData:
        """Helper to create a calibration with ref_bv set."""
        return CalibrationData(
            camera_id="unknown",
            ref_k=1280.0,
            ref_iso=100,
            ref_aperture=ref_aperture,
            ref_file="ref.arw",
            ref_q50=0.08,
            ref_bv=ref_bv,
        )

    def test_same_bv_recovers_ref_aperture(self):
        """Same Bv as ref → same aperture as ref."""
        calib = self._make_bv_calib(ref_bv=5.0, ref_aperture=8.0)
        exif = _make_exif(iso=100, t=0.004, brightness_value=5.0)
        stats = _make_stats(q50=0.08)
        result = estimate_aperture(exif, stats, calib=calib)
        assert result.estimation_method == "bv"
        assert abs(result.aperture_t_rounded - 8.0) < 0.5

    def test_darker_bv_gives_wider_aperture(self):
        """Lower Bv (darker) → wider aperture (smaller f-number).

        Bv_ref=5.0, Bv_new=4.0 → delta_bv=+1.0 (darker)
        Av_new = Av_ref + 1.0 → N_new = 2^((Av_ref+1)/2)
        Av_ref = 2*log2(8) = 6.0, Av_new = 7.0
        N_new = 2^(7/2) = 2^3.5 ≈ 11.31
        """
        calib = self._make_bv_calib(ref_bv=5.0, ref_aperture=8.0)
        exif = _make_exif(iso=100, t=0.004, brightness_value=4.0)
        stats = _make_stats(q50=0.08)
        result = estimate_aperture(exif, stats, calib=calib)
        assert result.estimation_method == "bv"
        assert abs(result.aperture_t_est - 11.31) < 0.5

    def test_brighter_bv_gives_narrower_aperture(self):
        """Higher Bv (brighter) → narrower aperture (larger f-number).

        Bv_ref=5.0, Bv_new=6.0 → delta_bv=-1.0 (brighter)
        Av_new = 6.0 - 1.0 = 5.0
        N_new = 2^(5/2) = 2^2.5 ≈ 5.66
        """
        calib = self._make_bv_calib(ref_bv=5.0, ref_aperture=8.0)
        exif = _make_exif(iso=100, t=0.004, brightness_value=6.0)
        stats = _make_stats(q50=0.16)
        result = estimate_aperture(exif, stats, calib=calib)
        assert result.estimation_method == "bv"
        assert abs(result.aperture_t_est - 5.66) < 0.2

    def test_two_stops_darker_gives_two_stops_narrower(self):
        """2 stops darker Bv → 2 stops narrower.

        Bv_ref=5.0, Bv_new=3.0 → delta_bv=+2.0
        Av_new = 6.0 + 2.0 = 8.0
        N_new = 2^(8/2) = 16.0
        """
        calib = self._make_bv_calib(ref_bv=5.0, ref_aperture=8.0)
        exif = _make_exif(iso=100, t=0.004, brightness_value=3.0)
        stats = _make_stats(q50=0.02)
        result = estimate_aperture(exif, stats, calib=calib)
        assert abs(result.aperture_t_rounded - 16.0) < 0.5

    def test_falls_back_to_q50_when_bv_missing(self):
        """If exif.brightness_value is None, fall back to q50-based."""
        calib = self._make_bv_calib(ref_bv=5.0, ref_aperture=8.0)
        exif = _make_exif(iso=100, t=0.004, brightness_value=None)
        stats = _make_stats(q50=0.08)
        result = estimate_aperture(exif, stats, calib=calib)
        assert result.estimation_method == "q50"

    def test_falls_back_to_q50_when_ref_bv_missing(self):
        """If calib.ref_bv is None, fall back to q50-based."""
        calib = CalibrationData(
            camera_id="unknown",
            ref_k=1280.0,
            ref_iso=100,
            ref_aperture=8.0,
            ref_file="ref.arw",
            ref_q50=0.08,
            ref_bv=None,
        )
        exif = _make_exif(iso=100, t=0.004, brightness_value=5.0)
        stats = _make_stats(q50=0.08)
        result = estimate_aperture(exif, stats, calib=calib)
        assert result.estimation_method == "q50"

    def test_compute_calibration_stores_bv(self):
        """compute_calibration should store brightness_value as ref_bv."""
        exif = _make_exif(iso=100, t=0.004, brightness_value=5.5)
        stats = _make_stats(q50=0.08)
        calib = compute_calibration(exif, stats, known_aperture=8.0)
        assert calib.ref_bv == 5.5

    def test_compute_calibration_from_samples_stores_median_bv(self):
        """Multiple samples with Bv: ref_bv should be the median."""
        samples = [
            (_make_exif(iso=100, t=0.004, brightness_value=5.0), _make_stats(q50=0.08)),
            (_make_exif(iso=100, t=0.004, brightness_value=5.5), _make_stats(q50=0.09)),
            (_make_exif(iso=100, t=0.004, brightness_value=6.0), _make_stats(q50=0.10)),
        ]
        calib = compute_calibration_from_samples(samples, known_aperture=8.0)
        assert calib.ref_bv is not None
        assert abs(calib.ref_bv - 5.5) < 0.01  # median of [5.0, 5.5, 6.0]


class TestExposureCompensation:
    """Test EC handling for different shooting modes."""

    def test_ec_ignored_in_manual_mode(self):
        """In manual mode (ExposureProgram=1), EC doesn't affect the actual
        exposure, so the estimate should be the same as without EC."""
        stats = _make_stats(q50=0.08)
        calib = compute_calibration(
            _make_exif(iso=100, t=0.004),
            stats,
            known_aperture=8.0,
        )

        exif_manual = _make_exif(
            iso=100, t=0.004, exposure_compensation=1.0, exposure_program=1,
        )
        result = estimate_aperture(exif_manual, stats, calib=calib)
        assert abs(result.aperture_t_rounded - 8.0) < 0.5
        assert not any(w.startswith("ec_applied") for w in result.warnings)

    def test_ec_applied_in_aperture_priority(self):
        """In aperture-priority (ExposureProgram=3), EC correction is applied."""
        stats = _make_stats(q50=0.08)
        calib = compute_calibration(
            _make_exif(iso=100, t=0.004),
            stats,
            known_aperture=8.0,
        )

        exif_av = _make_exif(
            iso=100, t=0.004, exposure_compensation=1.0, exposure_program=3,
        )
        result = estimate_aperture(exif_av, stats, calib=calib)
        assert abs(result.aperture_t_rounded - 11.0) < 0.5
        assert any(w.startswith("ec_applied") for w in result.warnings)

    def test_ec_applied_when_program_unknown(self):
        """When ExposureProgram is None, EC is still applied as safe default."""
        stats = _make_stats(q50=0.08)
        calib = compute_calibration(
            _make_exif(iso=100, t=0.004),
            stats,
            known_aperture=8.0,
        )

        exif_unknown = _make_exif(
            iso=100, t=0.004, exposure_compensation=1.0, exposure_program=None,
        )
        result = estimate_aperture(exif_unknown, stats, calib=calib)
        assert abs(result.aperture_t_rounded - 11.0) < 0.5
        assert any(w.startswith("ec_applied") for w in result.warnings)


class TestCalibrationSamples:
    """Test compute_calibration_from_samples."""

    def test_single(self):
        exif = _make_exif(iso=100, t=0.004)
        stats = _make_stats(q50=0.08)
        calib = compute_calibration_from_samples([(exif, stats)], known_aperture=8.0)
        assert abs(calib.ref_k - 1280.0) < 0.1
        assert calib.ref_k_count == 1
        assert calib.ref_k_std is None

    def test_median(self):
        exif = _make_exif(iso=100, t=0.004)
        samples = [
            (exif, _make_stats(q50=0.08)),
            (exif, _make_stats(q50=0.09)),
            (exif, _make_stats(q50=0.07)),
        ]
        calib = compute_calibration_from_samples(samples, known_aperture=8.0)
        assert abs(calib.ref_k - 1280.0) < 0.1
        assert calib.ref_k_count == 3
        assert calib.ref_k_std is not None
        assert calib.ref_k_std > 0

    def test_different_camera_raises(self):
        exif_a = _make_exif(iso=100, t=0.004)
        exif_b = ExifData(iso=100, exposure_time=0.004, camera_make="Other", camera_model="X")
        stats = _make_stats(q50=0.08)
        with pytest.raises(ValueError, match="same camera_id"):
            compute_calibration_from_samples(
                [(exif_a, stats), (exif_b, stats)],
                known_aperture=8.0,
            )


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
