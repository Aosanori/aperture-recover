"""Tests for the CLI module."""

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from typer.testing import CliRunner

from aperture_recover.cli import _collect_files, app
from aperture_recover.models import (
    EstimationResult,
    ExifData,
    RawStatistics,
)

runner = CliRunner()


class TestCollectFiles:
    def test_single_file(self, tmp_path):
        f = tmp_path / "test.nef"
        f.touch()
        result = _collect_files(f, None, False)
        assert result == [f]

    def test_directory_default_extensions(self, tmp_path):
        (tmp_path / "a.nef").touch()
        (tmp_path / "b.cr2").touch()
        (tmp_path / "c.jpg").touch()  # should be excluded
        result = _collect_files(tmp_path, None, False)
        assert len(result) == 2
        names = {p.name for p in result}
        assert names == {"a.nef", "b.cr2"}

    def test_directory_custom_glob(self, tmp_path):
        (tmp_path / "a.nef").touch()
        (tmp_path / "b.cr2").touch()
        result = _collect_files(tmp_path, "*.nef", False)
        assert len(result) == 1
        assert result[0].name == "a.nef"

    def test_recursive(self, tmp_path):
        sub = tmp_path / "sub"
        sub.mkdir()
        (tmp_path / "a.nef").touch()
        (sub / "b.nef").touch()
        result = _collect_files(tmp_path, "*.nef", recursive=True)
        assert len(result) == 2

    def test_non_recursive(self, tmp_path):
        sub = tmp_path / "sub"
        sub.mkdir()
        (tmp_path / "a.nef").touch()
        (sub / "b.nef").touch()
        result = _collect_files(tmp_path, "*.nef", recursive=False)
        assert len(result) == 1

    def test_brace_expansion(self, tmp_path):
        (tmp_path / "a.nef").touch()
        (tmp_path / "b.cr2").touch()
        (tmp_path / "c.arw").touch()
        result = _collect_files(tmp_path, "*.{nef,cr2}", False)
        assert len(result) == 2

    def test_empty_directory(self, tmp_path):
        result = _collect_files(tmp_path, None, False)
        assert result == []


class TestCLIIntegration:
    """Test CLI commands with mocked processing modules."""

    @patch("aperture_recover.cli.ExifExtractor")
    @patch("aperture_recover.cli.read_raw_statistics")
    @patch("aperture_recover.cli.estimate_aperture")
    def test_single_file_jsonl(self, mock_estimate, mock_raw, mock_exif_cls, tmp_path):
        # Create a fake RAW file
        raw_file = tmp_path / "test.nef"
        raw_file.touch()

        # Mock ExifExtractor
        mock_exif_instance = MagicMock()
        mock_exif_cls.return_value.__enter__ = MagicMock(return_value=mock_exif_instance)
        mock_exif_cls.return_value.__exit__ = MagicMock(return_value=False)
        mock_exif_instance.extract.return_value = ExifData(
            iso=400, exposure_time=0.005, camera_make="Nikon", camera_model="D850"
        )

        # Mock RAW reader
        mock_raw.return_value = RawStatistics(
            q50=0.182, q95=0.7, q99=0.94,
            clip_rate=0.001, pixel_count=500000,
            observed_max_dn=15800, negative_fraction=0.001,
        )

        # Mock estimator
        mock_estimate.return_value = EstimationResult(
            lv_ev100_est=10.7, aperture_t_est=4.02,
            aperture_t_rounded=4.0, headroom_stops_p99=0.09,
            confidence_score=0.7, estimation_method="q50",
            meter_deviation_stops=None, warnings=[],
        )

        result = runner.invoke(app, ["estimate", str(raw_file)])
        assert result.exit_code == 0
        parsed = json.loads(result.stdout.strip())
        assert parsed["iso"] == 400
        assert parsed["aperture_t_est"] == 4.0
        assert parsed["camera_id"] == "Nikon:D850"

    @patch("aperture_recover.cli.ExifExtractor")
    @patch("aperture_recover.cli.read_raw_statistics")
    @patch("aperture_recover.cli.estimate_aperture")
    def test_csv_output(self, mock_estimate, mock_raw, mock_exif_cls, tmp_path):
        raw_file = tmp_path / "test.nef"
        raw_file.touch()

        mock_exif_instance = MagicMock()
        mock_exif_cls.return_value.__enter__ = MagicMock(return_value=mock_exif_instance)
        mock_exif_cls.return_value.__exit__ = MagicMock(return_value=False)
        mock_exif_instance.extract.return_value = ExifData(iso=100, exposure_time=0.01)

        mock_raw.return_value = RawStatistics(
            q50=0.18, q95=0.7, q99=0.9,
            clip_rate=0.0, pixel_count=100000,
            observed_max_dn=4000, negative_fraction=0.0,
        )
        mock_estimate.return_value = EstimationResult(
            lv_ev100_est=7.0, aperture_t_est=1.0,
            aperture_t_rounded=1.0, headroom_stops_p99=0.15,
            confidence_score=0.7, estimation_method="q50",
            meter_deviation_stops=None, warnings=[],
        )

        result = runner.invoke(app, ["estimate", str(raw_file), "--format", "csv"])
        assert result.exit_code == 0
        lines = result.stdout.strip().split("\n")
        assert len(lines) == 2  # header + 1 row
        assert lines[0].startswith("file,")

    def test_no_files_exits_with_error(self, tmp_path):
        empty_dir = tmp_path / "empty"
        empty_dir.mkdir()
        result = runner.invoke(app, ["estimate", str(empty_dir)])
        assert result.exit_code == 1

    def test_nonexistent_path(self):
        result = runner.invoke(app, ["estimate", "/nonexistent/path"])
        assert result.exit_code != 0
