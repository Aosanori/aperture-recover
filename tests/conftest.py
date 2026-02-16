"""Shared fixtures for aperture-recover tests."""

import pytest

from aperture_recover.models import ExifData, RawStatistics, ROI


@pytest.fixture
def standard_exif():
    return ExifData(
        iso=100,
        exposure_time=1 / 125,
        camera_make="Nikon",
        camera_model="D850",
    )


@pytest.fixture
def standard_stats():
    return RawStatistics(
        q50=0.18,
        q95=0.70,
        q99=0.90,
        clip_rate=0.001,
        pixel_count=500000,
        observed_max_dn=15800,
        negative_fraction=0.001,
    )


@pytest.fixture
def center_roi():
    return ROI.center(0.2, 0.2)
