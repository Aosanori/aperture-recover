"""Tests for the output module."""

import json
from io import StringIO
from pathlib import Path

import pytest

from aperture_recover.models import OutputFormat, ProcessingRecord
from aperture_recover.output import _write_csv, _write_jsonl, format_single_jsonl, write_results


def _make_record(**overrides):
    defaults = {
        "file": "IMG_0001.NEF",
        "camera_id": "Nikon:D850",
        "iso": 400,
        "shutter_s": 0.005,
        "raw_metric_q50": 0.182,
        "raw_metric_q99": 0.940,
        "clip_rate": 0.001,
        "lv_ev100_est": 10.7,
        "aperture_t_est": 4.0,
        "aperture_t_continuous": 4.02,
        "headroom_stops_p99": 0.09,
        "confidence_score": 0.92,
        "estimation_method": "bv",
        "meter_deviation_stops": None,
        "warnings": [],
    }
    defaults.update(overrides)
    return ProcessingRecord(**defaults)


class TestFormatSingleJsonl:
    def test_basic(self):
        rec = _make_record()
        line = format_single_jsonl(rec)
        parsed = json.loads(line)
        assert parsed["file"] == "IMG_0001.NEF"
        assert parsed["iso"] == 400
        assert parsed["aperture_t_est"] == 4.0
        assert parsed["warnings"] == []

    def test_with_warnings(self):
        rec = _make_record(warnings=["highlight_clipping_high", "underexposure_severe"])
        line = format_single_jsonl(rec)
        parsed = json.loads(line)
        assert len(parsed["warnings"]) == 2


class TestWriteJsonl:
    def test_multiple_records(self):
        records = [_make_record(file="a.nef"), _make_record(file="b.nef")]
        buf = StringIO()
        _write_jsonl(records, buf)
        lines = buf.getvalue().strip().split("\n")
        assert len(lines) == 2
        assert json.loads(lines[0])["file"] == "a.nef"
        assert json.loads(lines[1])["file"] == "b.nef"

    def test_empty_records(self):
        buf = StringIO()
        _write_jsonl([], buf)
        assert buf.getvalue() == ""


class TestWriteCsv:
    def test_header_and_row(self):
        records = [_make_record()]
        buf = StringIO()
        _write_csv(records, buf)
        output = buf.getvalue()
        lines = output.strip().split("\n")
        assert len(lines) == 2
        assert lines[0].startswith("file,")
        assert "IMG_0001.NEF" in lines[1]
        assert "400" in lines[1]

    def test_warnings_joined(self):
        rec = _make_record(warnings=["warn_a", "warn_b"])
        buf = StringIO()
        _write_csv([rec], buf)
        output = buf.getvalue()
        assert "warn_a;warn_b" in output

    def test_empty_warnings(self):
        rec = _make_record(warnings=[])
        buf = StringIO()
        _write_csv([rec], buf)
        output = buf.getvalue()
        lines = output.strip().split("\n")
        # Empty warnings should be empty string, not "[]"
        assert "[]" not in lines[1]


class TestWriteResults:
    def test_to_file_jsonl(self, tmp_path):
        dest = tmp_path / "out.jsonl"
        records = [_make_record()]
        write_results(records, OutputFormat.JSONL, dest)
        content = dest.read_text()
        parsed = json.loads(content.strip())
        assert parsed["file"] == "IMG_0001.NEF"

    def test_to_file_csv(self, tmp_path):
        dest = tmp_path / "out.csv"
        records = [_make_record()]
        write_results(records, OutputFormat.CSV, dest)
        content = dest.read_text()
        assert content.startswith("file,")
        assert "IMG_0001.NEF" in content
