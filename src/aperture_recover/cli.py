"""CLI entry point using Typer."""

from __future__ import annotations

import dataclasses
import json
import logging
import re
import sys
from pathlib import Path
from typing import List, Optional

import typer

from aperture_recover.estimator import (
    compute_calibration_from_samples,
    estimate_aperture,
)
from aperture_recover.exif import ExifError, ExifExtractor
from aperture_recover.models import (
    ROI,
    CalibrationData,
    Channel,
    OutputFormat,
    ProcessingRecord,
)
from aperture_recover.output import write_results
from aperture_recover.raw_reader import RawReadError, read_raw_statistics

app = typer.Typer(
    name="aperture-recover",
    help="Estimate aperture (f-stop) from RAW files for old lenses.",
    add_completion=False,
)

logger = logging.getLogger("aperture_recover")

_DEFAULT_EXTENSIONS = ["cr2", "cr3", "nef", "arw", "orf", "raf", "dng", "pef", "rw2", "srw"]


@app.command("calibrate")
def calibrate_cmd(
    input_paths: List[Path] = typer.Argument(
        ...,
        help="One or more reference RAW files (or directories). Same camera, same aperture.",
        exists=True,
    ),
    aperture: float = typer.Option(
        ...,
        "--aperture",
        "-a",
        help="Known f-number of the reference shot(s) (e.g. 8.0 for f/8).",
    ),
    roi: str = typer.Option(
        "center:0.2x0.2",
        "--roi",
        help="Region of interest.",
    ),
    channel: Channel = typer.Option(
        Channel.GREEN,
        "--channel",
        "-c",
        help="Colour channel for statistics.",
    ),
    glob: Optional[str] = typer.Option(
        None,
        "--glob",
        "-g",
        help="Glob for directories (e.g. '*.ARW'). Default: common RAW extensions.",
    ),
    out: Path = typer.Option(
        "calib.json",
        "--out",
        "-o",
        help="Output calibration file.",
    ),
    log_level: str = typer.Option(
        "info",
        "--log-level",
        help="Logging level.",
    ),
) -> None:
    """Create calibration from reference shot(s) with known aperture.

    Multiple files improve accuracy (median ref_k). Use a gray card or
    evenly lit neutral subject; see README for best practices.
    """
    _configure_logging(log_level)

    try:
        parsed_roi = ROI.parse(roi)
    except ValueError as e:
        logger.error(str(e))
        raise typer.Exit(code=1)

    raw_files = _collect_calibration_files(input_paths, glob)
    if not raw_files:
        logger.error("No RAW files found in %s", input_paths)
        raise typer.Exit(code=1)

    try:
        with ExifExtractor() as exif_ext:
            samples = []
            for path in raw_files:
                exif_data = exif_ext.extract(path)
                stats = read_raw_statistics(path, roi=parsed_roi, channel=channel)
                samples.append((exif_data, stats))
    except (ExifError, RawReadError) as exc:
        logger.error("Failed to process reference file: %s", exc)
        raise typer.Exit(code=1)
    except FileNotFoundError:
        logger.error("ExifTool not found. Please install it.")
        raise typer.Exit(code=1)

    try:
        calib = compute_calibration_from_samples(samples, aperture)
    except ValueError as e:
        logger.error("%s", e)
        raise typer.Exit(code=1)

    calib_dict = dataclasses.asdict(calib)
    out.write_text(json.dumps(calib_dict, indent=2, ensure_ascii=False))

    sys.stderr.write(f"Calibration saved to {out}\n")
    sys.stderr.write(f"  Camera: {calib.camera_id}\n")
    sys.stderr.write(f"  Reference: f/{calib.ref_aperture}, ISO {calib.ref_iso}\n")
    sys.stderr.write(f"  ref_k = {calib.ref_k:.4f}\n")
    sys.stderr.write(f"  ref_q50 = {calib.ref_q50:.6f}\n")
    if calib.ref_bv is not None:
        sys.stderr.write(f"  ref_bv = {calib.ref_bv:.4f} (Bv-based estimation enabled)\n")
    else:
        sys.stderr.write("  ref_bv = N/A (fallback to q50-based estimation)\n")
    if calib.ref_k_count > 1:
        sys.stderr.write(f"  ref_k_count = {calib.ref_k_count}\n")
        if calib.ref_k_std is not None:
            sys.stderr.write(f"  ref_k_std = {calib.ref_k_std:.4f}\n")


@app.command("estimate")
def estimate_cmd(
    input_path: Path = typer.Argument(
        ...,
        help="RAW file or directory to process.",
        exists=True,
    ),
    calib_file: Optional[Path] = typer.Option(
        None,
        "--calib",
        help="Calibration JSON file (from 'calibrate' command).",
    ),
    recursive: bool = typer.Option(
        False,
        "--recursive",
        "-r",
        help="Recursively scan directories.",
    ),
    glob: Optional[str] = typer.Option(
        None,
        "--glob",
        "-g",
        help="Glob pattern to filter files (e.g. '*.nef'). Default: common RAW extensions.",
    ),
    roi: str = typer.Option(
        "center:0.2x0.2",
        "--roi",
        help="Region of interest: 'full', 'center:WxH', or 'x,y,w,h'.",
    ),
    channel: Channel = typer.Option(
        Channel.GREEN,
        "--channel",
        "-c",
        help="Colour channel for statistics.",
    ),
    fmt: OutputFormat = typer.Option(
        OutputFormat.JSONL,
        "--format",
        "-f",
        help="Output format.",
    ),
    out: Optional[Path] = typer.Option(
        None,
        "--out",
        "-o",
        help="Output file (default: stdout).",
    ),
    log_level: str = typer.Option(
        "warn",
        "--log-level",
        help="Logging level: debug, info, warn.",
    ),
    debug_dump: bool = typer.Option(
        False,
        "--debug-dump",
        help="Print diagnostic values for each file to stderr.",
    ),
) -> None:
    """Process RAW files and estimate aperture values."""
    _configure_logging(log_level)

    try:
        parsed_roi = ROI.parse(roi)
    except ValueError as e:
        logger.error(str(e))
        raise typer.Exit(code=1)

    # Load calibration if provided
    calib: Optional[CalibrationData] = None
    if calib_file is not None:
        calib = _load_calibration(calib_file)
        if calib is None:
            raise typer.Exit(code=1)

    files = _collect_files(input_path, glob, recursive)
    if not files:
        logger.error("No files found matching the input specification.")
        raise typer.Exit(code=1)

    logger.info("Processing %d file(s)...", len(files))
    records: list[ProcessingRecord] = []

    try:
        with ExifExtractor() as exif_ext:
            for path in files:
                try:
                    record = _process_one(
                        path, exif_ext, parsed_roi, channel, debug_dump, calib
                    )
                    records.append(record)
                except (ExifError, RawReadError) as exc:
                    logger.warning("Skipping %s: %s", path, exc)
    except FileNotFoundError:
        logger.error(
            "ExifTool not found. Please install it: "
            "brew install exiftool (macOS) or apt install libimage-exiftool-perl (Debian/Ubuntu)"
        )
        raise typer.Exit(code=1)

    if not records:
        logger.error("No files could be processed successfully.")
        raise typer.Exit(code=1)

    write_results(records, fmt, out)


def _load_calibration(path: Path) -> Optional[CalibrationData]:
    """Load calibration from JSON file (backward compatible with older calib files)."""
    try:
        data = json.loads(path.read_text())
        # Older calib.json may lack ref_k_std / ref_k_count / ref_bv
        defaults = {"ref_k_std": None, "ref_k_count": 1, "ref_bv": None}
        merged = {**defaults, **data}
        return CalibrationData(**merged)
    except (json.JSONDecodeError, TypeError, KeyError) as exc:
        logger.error("Failed to load calibration from %s: %s", path, exc)
        return None


def _process_one(
    path: Path,
    exif_ext: ExifExtractor,
    roi: ROI,
    channel: Channel,
    debug_dump: bool,
    calib: Optional[CalibrationData] = None,
) -> ProcessingRecord:
    """Process a single RAW file through the full pipeline."""
    exif_data = exif_ext.extract(path)
    stats = read_raw_statistics(path, roi=roi, channel=channel)
    estimation = estimate_aperture(exif_data, stats, calib=calib)

    if debug_dump:
        _print_debug(path, exif_data, stats, estimation)

    return ProcessingRecord(
        file=str(path),
        camera_id=exif_data.camera_id,
        iso=exif_data.iso,
        shutter_s=exif_data.exposure_time,
        raw_metric_q50=stats.q50,
        raw_metric_q99=stats.q99,
        clip_rate=stats.clip_rate,
        lv_ev100_est=estimation.lv_ev100_est,
        aperture_t_est=estimation.aperture_t_rounded,
        aperture_t_continuous=estimation.aperture_t_est,
        headroom_stops_p99=estimation.headroom_stops_p99,
        confidence_score=estimation.confidence_score,
        estimation_method=estimation.estimation_method,
        meter_deviation_stops=estimation.meter_deviation_stops,
        warnings=estimation.warnings,
        exposure_compensation=exif_data.exposure_compensation,
    )


def _collect_calibration_files(
    input_paths: List[Path],
    glob_pattern: Optional[str],
) -> list[Path]:
    """Collect RAW files from one or more paths (files or directories)."""
    out: list[Path] = []
    for p in input_paths:
        if p.is_file():
            out.append(p)
        elif p.is_dir():
            out.extend(_collect_files(p, glob_pattern, recursive=False))
    return sorted(set(out))


def _collect_files(
    input_path: Path,
    glob_pattern: Optional[str],
    recursive: bool,
) -> list[Path]:
    """Resolve input to a sorted list of file paths."""
    if input_path.is_file():
        return [input_path]

    if not input_path.is_dir():
        return []

    method = input_path.rglob if recursive else input_path.glob

    if glob_pattern:
        # Handle brace expansion: *.{cr2,nef} -> multiple globs
        brace_match = re.match(r"^(.*)\{(.+)\}(.*)$", glob_pattern)
        if brace_match:
            prefix, alternatives, suffix = brace_match.groups()
            patterns = [f"{prefix}{alt.strip()}{suffix}" for alt in alternatives.split(",")]
        else:
            patterns = [glob_pattern]
    else:
        patterns = [f"*.{ext}" for ext in _DEFAULT_EXTENSIONS]

    files: list[Path] = []
    for pat in patterns:
        files.extend(method(pat))

    return sorted(set(files))


def _configure_logging(level_str: str) -> None:
    level_map = {"debug": logging.DEBUG, "info": logging.INFO, "warn": logging.WARNING}
    level = level_map.get(level_str.lower(), logging.WARNING)
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        stream=sys.stderr,
    )


def _print_debug(path, exif_data, stats, estimation) -> None:
    """Print verbose diagnostic information to stderr."""
    sys.stderr.write(f"\n--- DEBUG: {path} ---\n")
    sys.stderr.write(f"  EXIF: ISO={exif_data.iso}, t={exif_data.exposure_time}s, cam={exif_data.camera_id}\n")
    sys.stderr.write(f"  RAW:  q50={stats.q50:.4f}, q95={stats.q95:.4f}, q99={stats.q99:.4f}\n")
    sys.stderr.write(f"        clip_rate={stats.clip_rate:.4f}, max_dn={stats.observed_max_dn}, neg_frac={stats.negative_fraction:.4f}\n")
    sys.stderr.write(f"  EST:  LV={estimation.lv_ev100_est:.2f}, N(cont)={estimation.aperture_t_est:.2f}, N(1/2)={estimation.aperture_t_rounded:.1f}\n")
    sys.stderr.write(f"        method={estimation.estimation_method}, headroom={estimation.headroom_stops_p99:.2f}stop, confidence={estimation.confidence_score:.2f}\n")
    if estimation.meter_deviation_stops is not None:
        sys.stderr.write(f"        meter_deviation={estimation.meter_deviation_stops:+.2f}stops\n")
    if estimation.warnings:
        sys.stderr.write(f"        warnings: {', '.join(estimation.warnings)}\n")
