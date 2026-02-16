"""Output formatting for JSONL and CSV."""

from __future__ import annotations

import csv
import json
import sys
from pathlib import Path
from typing import Optional, TextIO

from aperture_recover.models import OutputFormat, ProcessingRecord

_CSV_FIELDS = [
    "file",
    "camera_id",
    "iso",
    "shutter_s",
    "raw_metric_q50",
    "raw_metric_q99",
    "clip_rate",
    "lv_ev100_est",
    "aperture_t_est",
    "aperture_t_continuous",
    "headroom_stops_p99",
    "confidence_score",
    "estimation_method",
    "meter_deviation_stops",
    "warnings",
    "exposure_compensation",
]


def write_results(
    records: list[ProcessingRecord],
    fmt: OutputFormat = OutputFormat.JSONL,
    dest: Optional[Path] = None,
) -> None:
    """Write processing records to file or stdout."""
    out: TextIO = sys.stdout
    should_close = False
    if dest is not None:
        out = open(dest, "w", encoding="utf-8")
        should_close = True
    try:
        if fmt == OutputFormat.JSONL:
            _write_jsonl(records, out)
        elif fmt == OutputFormat.CSV:
            _write_csv(records, out)
    finally:
        if should_close:
            out.close()


def format_single_jsonl(record: ProcessingRecord) -> str:
    """Format a single record as a JSONL line."""
    return json.dumps(record.to_dict(), ensure_ascii=False)


def _write_jsonl(records: list[ProcessingRecord], out: TextIO) -> None:
    for rec in records:
        out.write(format_single_jsonl(rec) + "\n")


def _write_csv(records: list[ProcessingRecord], out: TextIO) -> None:
    writer = csv.DictWriter(out, fieldnames=_CSV_FIELDS, extrasaction="ignore")
    writer.writeheader()
    for rec in records:
        d = rec.to_dict()
        if isinstance(d.get("warnings"), list):
            d["warnings"] = ";".join(d["warnings"])
        writer.writerow(d)
