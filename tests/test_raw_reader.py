"""Tests for the raw_reader module."""

from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np
import pytest

from aperture_recover.models import ROI, Channel
from aperture_recover.raw_reader import (
    RawReadError,
    _crop_to_roi,
    _identify_green_indices,
    _normalize_pixels,
    read_raw_statistics,
)


class TestIdentifyGreenIndices:
    def test_rgbg(self):
        assert _identify_green_indices("RGBG") == [1, 3]

    def test_gbrg(self):
        assert _identify_green_indices("GBRG") == [0, 3]

    def test_no_green(self):
        assert _identify_green_indices("RBR") == []

    def test_all_green(self):
        assert _identify_green_indices("GGGG") == [0, 1, 2, 3]


class TestCropToRoi:
    def test_full(self):
        img = np.ones((100, 100), dtype=np.uint16)
        colors = np.zeros((100, 100), dtype=np.uint8)
        roi = ROI.full()
        cropped_img, cropped_colors = _crop_to_roi(img, colors, roi)
        assert cropped_img.shape == (100, 100)

    def test_center(self):
        img = np.ones((100, 200), dtype=np.uint16)
        colors = np.zeros((100, 200), dtype=np.uint8)
        roi = ROI.center(0.5, 0.5)
        cropped_img, _ = _crop_to_roi(img, colors, roi)
        assert cropped_img.shape == (50, 100)

    def test_explicit(self):
        img = np.ones((100, 100), dtype=np.uint16)
        colors = np.zeros((100, 100), dtype=np.uint8)
        roi = ROI(x=0.0, y=0.0, w=0.5, h=0.5)
        cropped_img, _ = _crop_to_roi(img, colors, roi)
        assert cropped_img.shape == (50, 50)


class TestNormalizePixels:
    def test_mid_range(self):
        pixels = np.array([2048], dtype=np.float64)
        colors = np.array([1], dtype=np.uint8)
        bpc = [512, 512, 512, 512]
        wl = 16383
        result, clip, neg = _normalize_pixels(pixels, colors, bpc, wl, None)
        expected = (2048 - 512) / (16383 - 512)
        assert abs(result[0] - expected) < 1e-6
        assert clip == 0
        assert neg == 0

    def test_at_black_level(self):
        pixels = np.array([512], dtype=np.float64)
        colors = np.array([0], dtype=np.uint8)
        result, _, _ = _normalize_pixels(pixels, colors, [512, 512, 512, 512], 16383, None)
        assert result[0] == 0.0

    def test_above_white(self):
        pixels = np.array([16383], dtype=np.float64)
        colors = np.array([0], dtype=np.uint8)
        result, clip, _ = _normalize_pixels(pixels, colors, [512, 512, 512, 512], 16383, None)
        assert result[0] == 1.0
        assert clip == 1

    def test_below_black(self):
        pixels = np.array([100], dtype=np.float64)
        colors = np.array([0], dtype=np.uint8)
        result, _, neg = _normalize_pixels(pixels, colors, [512, 512, 512, 512], 16383, None)
        assert result[0] == 0.0
        assert neg == 1

    def test_per_channel_white(self):
        pixels = np.array([8000, 10000], dtype=np.float64)
        colors = np.array([0, 1], dtype=np.uint8)
        bpc = [0, 0, 0, 0]
        wpc = [10000, 12000, 10000, 12000]
        result, _, _ = _normalize_pixels(pixels, colors, bpc, 16383, wpc)
        assert abs(result[0] - 0.8) < 1e-6   # 8000/10000
        assert abs(result[1] - 10000 / 12000) < 1e-6

    def test_invalid_levels_raises(self):
        pixels = np.array([100], dtype=np.float64)
        colors = np.array([0], dtype=np.uint8)
        with pytest.raises(RawReadError):
            _normalize_pixels(pixels, colors, [1000, 0, 0, 0], 500, None)


class TestReadRawStatistics:
    @pytest.fixture
    def mock_raw(self):
        """Create a mock rawpy object with synthetic RGGB data."""
        mock = MagicMock()
        h, w = 100, 100

        # Uniform mid-range image
        mock.raw_image_visible = np.full((h, w), 2048, dtype=np.uint16)

        # RGGB pattern
        colors = np.zeros((h, w), dtype=np.uint8)
        colors[0::2, 0::2] = 0  # R
        colors[0::2, 1::2] = 1  # G1
        colors[1::2, 0::2] = 3  # G2
        colors[1::2, 1::2] = 2  # B
        mock.raw_colors_visible = colors

        mock.color_desc = b"RGBG"
        mock.black_level_per_channel = [512, 512, 512, 512]
        mock.white_level = 16383
        mock.camera_white_level_per_channel = None
        mock.close = MagicMock()

        return mock

    @patch("aperture_recover.raw_reader.rawpy.imread")
    def test_basic_statistics(self, mock_imread, mock_raw):
        mock_imread.return_value = mock_raw
        stats = read_raw_statistics(Path("test.nef"), ROI.full(), Channel.GREEN)

        expected_norm = (2048 - 512) / (16383 - 512)
        assert abs(stats.q50 - expected_norm) < 0.01
        assert stats.clip_rate == 0.0
        assert stats.negative_fraction == 0.0
        assert stats.pixel_count > 0

    @patch("aperture_recover.raw_reader.rawpy.imread")
    def test_all_channels(self, mock_imread, mock_raw):
        mock_imread.return_value = mock_raw
        stats = read_raw_statistics(Path("test.nef"), ROI.full(), Channel.ALL)
        assert stats.pixel_count == 100 * 100

    @patch("aperture_recover.raw_reader.rawpy.imread")
    def test_center_roi(self, mock_imread, mock_raw):
        mock_imread.return_value = mock_raw
        stats_full = read_raw_statistics(Path("test.nef"), ROI.full(), Channel.GREEN)
        stats_center = read_raw_statistics(Path("test.nef"), ROI.center(0.2, 0.2), Channel.GREEN)
        assert stats_center.pixel_count < stats_full.pixel_count

    @patch("aperture_recover.raw_reader.rawpy.imread")
    def test_saturated_image(self, mock_imread):
        mock = MagicMock()
        h, w = 20, 20
        mock.raw_image_visible = np.full((h, w), 16383, dtype=np.uint16)
        colors = np.zeros((h, w), dtype=np.uint8)
        colors[0::2, 1::2] = 1
        colors[1::2, 0::2] = 3
        mock.raw_colors_visible = colors
        mock.color_desc = b"RGBG"
        mock.black_level_per_channel = [512, 512, 512, 512]
        mock.white_level = 16383
        mock.camera_white_level_per_channel = None
        mock.close = MagicMock()
        mock_imread.return_value = mock

        stats = read_raw_statistics(Path("test.nef"), ROI.full(), Channel.GREEN)
        assert stats.clip_rate == 1.0
        assert stats.q99 == 1.0

    @patch("aperture_recover.raw_reader.rawpy.imread")
    def test_open_failure_raises(self, mock_imread):
        mock_imread.side_effect = RuntimeError("Corrupt file")
        with pytest.raises(RawReadError):
            read_raw_statistics(Path("bad.nef"))
