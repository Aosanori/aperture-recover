"""EXIF metadata extraction via PyExifTool."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional

from exiftool import ExifToolHelper

from aperture_recover.models import ExifData

logger = logging.getLogger(__name__)

_TAGS = [
    "EXIF:ISO",
    "EXIF:ISOSpeedRatings",
    "EXIF:ExposureTime",
    "EXIF:Make",
    "EXIF:Model",
    "EXIF:ExposureCompensation",
    "EXIF:ExposureProgram",
    "EXIF:MeteringMode",
    "EXIF:BrightnessValue",
    "EXIF:RecommendedExposureIndex",
    "EXIF:LensModel",
    "Composite:ShutterSpeed",
]


class ExifError(Exception):
    """Raised when mandatory EXIF data is missing or unreadable."""


class ExifExtractor:
    """Manages an ExifTool process and extracts metadata.

    Usage::

        with ExifExtractor() as ext:
            data = ext.extract(Path("IMG_001.NEF"))
    """

    def __init__(self, exiftool_path: Optional[str] = None):
        self._et: Optional[ExifToolHelper] = None
        self._exiftool_path = exiftool_path

    def __enter__(self) -> ExifExtractor:
        kwargs: dict = {}
        if self._exiftool_path:
            kwargs["executable"] = self._exiftool_path
        self._et = ExifToolHelper(**kwargs)
        self._et.__enter__()
        return self

    def __exit__(self, *exc):
        if self._et:
            self._et.__exit__(*exc)

    def extract(self, path: Path) -> ExifData:
        """Extract EXIF from one file. Raises ExifError on missing mandatory fields."""
        assert self._et is not None, "ExifExtractor must be used as context manager"
        results = self._et.get_tags(str(path), _TAGS, params=["-n"])
        if not results:
            raise ExifError(f"No EXIF data returned for {path}")
        meta = results[0]
        return self._build_exif_data(meta, path)

    def extract_batch(self, paths: list[Path]) -> list[ExifData]:
        """Extract EXIF from multiple files in one ExifTool invocation."""
        assert self._et is not None, "ExifExtractor must be used as context manager"
        str_paths = [str(p) for p in paths]
        results = self._et.get_tags(str_paths, _TAGS, params=["-n"])
        out: list[ExifData] = []
        for meta, path in zip(results, paths):
            out.append(self._build_exif_data(meta, path))
        return out

    @staticmethod
    def _build_exif_data(meta: dict, path: Path) -> ExifData:
        iso = _resolve_iso(meta)
        exposure_time = _resolve_exposure_time(meta)
        exposure_program_raw = meta.get("EXIF:ExposureProgram")
        exposure_program = int(exposure_program_raw) if exposure_program_raw is not None else None
        rei_raw = meta.get("EXIF:RecommendedExposureIndex")
        rei = int(rei_raw) if rei_raw is not None else None

        return ExifData(
            iso=iso,
            exposure_time=exposure_time,
            camera_make=meta.get("EXIF:Make"),
            camera_model=meta.get("EXIF:Model"),
            exposure_compensation=meta.get("EXIF:ExposureCompensation"),
            exposure_program=exposure_program,
            metering_mode=str(meta["EXIF:MeteringMode"]) if "EXIF:MeteringMode" in meta else None,
            brightness_value=meta.get("EXIF:BrightnessValue"),
            recommended_exposure_index=rei,
            lens_model=meta.get("EXIF:LensModel"),
            source_file=str(path),
        )


def _resolve_iso(meta: dict) -> int:
    """Resolve ISO from multiple possible tags."""
    for key in ("EXIF:ISO", "EXIF:ISOSpeedRatings"):
        val = meta.get(key)
        if val is not None:
            return int(val)
    raise ExifError(
        f"No ISO tag found in {meta.get('SourceFile', 'unknown')}. "
        f"Available keys: {list(meta.keys())}"
    )


def _resolve_exposure_time(meta: dict) -> float:
    """Resolve exposure time in seconds."""
    for key in ("EXIF:ExposureTime", "Composite:ShutterSpeed"):
        val = meta.get(key)
        if val is not None:
            return float(val)
    raise ExifError(
        f"No ExposureTime tag found in {meta.get('SourceFile', 'unknown')}. "
        f"Available keys: {list(meta.keys())}"
    )
