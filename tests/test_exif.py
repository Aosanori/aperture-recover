"""Tests for the exif module."""

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from aperture_recover.exif import ExifError, ExifExtractor, _resolve_exposure_time, _resolve_iso


class TestResolveIso:
    def test_exif_iso(self):
        assert _resolve_iso({"EXIF:ISO": 400}) == 400

    def test_iso_speed_ratings_fallback(self):
        assert _resolve_iso({"EXIF:ISOSpeedRatings": 800}) == 800

    def test_prefers_exif_iso(self):
        assert _resolve_iso({"EXIF:ISO": 200, "EXIF:ISOSpeedRatings": 400}) == 200

    def test_missing_raises(self):
        with pytest.raises(ExifError):
            _resolve_iso({"EXIF:Make": "Nikon"})

    def test_string_iso_converted(self):
        assert _resolve_iso({"EXIF:ISO": "1600"}) == 1600


class TestResolveExposureTime:
    def test_exif_exposure_time(self):
        assert _resolve_exposure_time({"EXIF:ExposureTime": 0.005}) == 0.005

    def test_composite_fallback(self):
        assert _resolve_exposure_time({"Composite:ShutterSpeed": 0.01}) == 0.01

    def test_prefers_exif(self):
        result = _resolve_exposure_time({
            "EXIF:ExposureTime": 0.005,
            "Composite:ShutterSpeed": 0.004,
        })
        assert result == 0.005

    def test_missing_raises(self):
        with pytest.raises(ExifError):
            _resolve_exposure_time({"EXIF:Make": "Canon"})


class TestExifExtractor:
    @pytest.fixture
    def mock_et(self):
        with patch("aperture_recover.exif.ExifToolHelper") as MockClass:
            instance = MagicMock()
            MockClass.return_value = instance
            instance.__enter__ = MagicMock(return_value=instance)
            instance.__exit__ = MagicMock(return_value=False)
            yield instance

    def test_extract_normal(self, mock_et):
        mock_et.get_tags.return_value = [{
            "SourceFile": "test.nef",
            "EXIF:ISO": 400,
            "EXIF:ExposureTime": 0.005,
            "EXIF:Make": "Nikon",
            "EXIF:Model": "D850",
            "EXIF:ExposureProgram": 3,
            "EXIF:BrightnessValue": 5.5,
            "EXIF:RecommendedExposureIndex": 400,
        }]
        with ExifExtractor() as ext:
            data = ext.extract(Path("test.nef"))
        assert data.iso == 400
        assert data.exposure_time == 0.005
        assert data.camera_id == "Nikon:D850"
        assert data.exposure_program == 3
        assert not data.is_manual_mode
        assert data.brightness_value == 5.5
        assert data.recommended_exposure_index == 400

    def test_extract_minimal(self, mock_et):
        mock_et.get_tags.return_value = [{
            "SourceFile": "test.nef",
            "EXIF:ISO": 100,
            "EXIF:ExposureTime": 1 / 125,
        }]
        with ExifExtractor() as ext:
            data = ext.extract(Path("test.nef"))
        assert data.iso == 100
        assert data.camera_id == "unknown"
        assert data.exposure_program is None
        assert not data.is_manual_mode  # None is not manual

    def test_extract_manual_mode(self, mock_et):
        mock_et.get_tags.return_value = [{
            "SourceFile": "test.nef",
            "EXIF:ISO": 100,
            "EXIF:ExposureTime": 0.01,
            "EXIF:ExposureProgram": 1,
        }]
        with ExifExtractor() as ext:
            data = ext.extract(Path("test.nef"))
        assert data.exposure_program == 1
        assert data.is_manual_mode

    def test_missing_iso_raises(self, mock_et):
        mock_et.get_tags.return_value = [{
            "SourceFile": "test.nef",
            "EXIF:ExposureTime": 0.005,
        }]
        with ExifExtractor() as ext:
            with pytest.raises(ExifError):
                ext.extract(Path("test.nef"))

    def test_missing_exposure_time_raises(self, mock_et):
        mock_et.get_tags.return_value = [{
            "SourceFile": "test.nef",
            "EXIF:ISO": 400,
        }]
        with ExifExtractor() as ext:
            with pytest.raises(ExifError):
                ext.extract(Path("test.nef"))

    def test_no_results_raises(self, mock_et):
        mock_et.get_tags.return_value = []
        with ExifExtractor() as ext:
            with pytest.raises(ExifError):
                ext.extract(Path("test.nef"))

    def test_extract_batch(self, mock_et):
        mock_et.get_tags.return_value = [
            {"SourceFile": "a.nef", "EXIF:ISO": 200, "EXIF:ExposureTime": 0.01},
            {"SourceFile": "b.nef", "EXIF:ISO": 400, "EXIF:ExposureTime": 0.005},
        ]
        with ExifExtractor() as ext:
            results = ext.extract_batch([Path("a.nef"), Path("b.nef")])
        assert len(results) == 2
        assert results[0].iso == 200
        assert results[1].iso == 400

    def test_numeric_mode_param(self, mock_et):
        """Ensure -n is passed to ExifTool to suppress rounding."""
        mock_et.get_tags.return_value = [{
            "SourceFile": "test.nef",
            "EXIF:ISO": 100,
            "EXIF:ExposureTime": 0.008,
        }]
        with ExifExtractor() as ext:
            ext.extract(Path("test.nef"))
        call_args = mock_et.get_tags.call_args
        assert "-n" in call_args.kwargs.get("params", call_args[0][-1] if len(call_args[0]) > 2 else [])
