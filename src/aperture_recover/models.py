"""Data models for aperture-recover."""

from __future__ import annotations

import enum
import re
from dataclasses import dataclass, field
from typing import Optional


class Channel(str, enum.Enum):
    GREEN = "green"
    ALL = "all"


class OutputFormat(str, enum.Enum):
    JSONL = "jsonl"
    CSV = "csv"


@dataclass(frozen=True)
class ROI:
    """Region of interest (fractional coordinates 0.0-1.0)."""

    x: float
    y: float
    w: float
    h: float

    @classmethod
    def center(cls, frac_w: float = 0.2, frac_h: float = 0.2) -> ROI:
        return cls(
            x=0.5 - frac_w / 2,
            y=0.5 - frac_h / 2,
            w=frac_w,
            h=frac_h,
        )

    @classmethod
    def full(cls) -> ROI:
        return cls(x=0.0, y=0.0, w=1.0, h=1.0)

    @classmethod
    def parse(cls, text: str) -> ROI:
        """Parse CLI string: 'full', 'center:WxH', or 'x,y,w,h'."""
        text = text.strip().lower()
        if text == "full":
            return cls.full()

        m = re.match(r"^center:(\d*\.?\d+)x(\d*\.?\d+)$", text)
        if m:
            return cls.center(float(m.group(1)), float(m.group(2)))

        parts = text.split(",")
        if len(parts) == 4:
            x, y, w, h = (float(p.strip()) for p in parts)
            return cls(x=x, y=y, w=w, h=h)

        raise ValueError(
            f"Invalid ROI format: '{text}'. "
            "Use 'full', 'center:WxH', or 'x,y,w,h'."
        )


@dataclass(frozen=True)
class ExifData:
    """EXIF fields extracted from a single file."""

    iso: int
    exposure_time: float  # seconds
    camera_make: Optional[str] = None
    camera_model: Optional[str] = None
    exposure_compensation: Optional[float] = None
    metering_mode: Optional[str] = None
    brightness_value: Optional[float] = None
    lens_model: Optional[str] = None
    source_file: Optional[str] = None

    @property
    def camera_id(self) -> str:
        parts = [p for p in (self.camera_make, self.camera_model) if p]
        return ":".join(parts) if parts else "unknown"


@dataclass(frozen=True)
class RawStatistics:
    """Normalized per-channel statistics from a RAW file."""

    q50: float
    q95: float
    q99: float
    clip_rate: float
    pixel_count: int
    observed_max_dn: int
    negative_fraction: float


@dataclass(frozen=True)
class EstimationResult:
    """LV estimation and aperture calculation result."""

    lv_ev100_est: float
    aperture_t_est: float
    aperture_t_rounded: float
    headroom_stops_p99: float
    confidence_score: float
    warnings: list[str] = field(default_factory=list)


@dataclass
class CalibrationData:
    """Camera-specific calibration derived from a known-aperture reference shot.

    The calibration constant `ref_k` relates RAW statistics to exposure:
        q50 = ref_k * t * (ISO/100) / N^2

    So for estimation:
        N = sqrt(ref_k * t * (ISO/100) / q50)
    """

    camera_id: str
    ref_k: float  # calibration constant
    ref_iso: int
    ref_aperture: float  # known f-number used for calibration
    ref_file: str
    ref_q50: float  # observed q50 of reference shot


@dataclass
class ProcessingRecord:
    """One row of output for a single RAW file."""

    file: str
    camera_id: str
    iso: int
    shutter_s: float
    raw_metric_q50: float
    raw_metric_q99: float
    clip_rate: float
    lv_ev100_est: float
    aperture_t_est: float
    headroom_stops_p99: float
    confidence_score: float
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "file": self.file,
            "camera_id": self.camera_id,
            "iso": self.iso,
            "shutter_s": self.shutter_s,
            "raw_metric_q50": self.raw_metric_q50,
            "raw_metric_q99": self.raw_metric_q99,
            "clip_rate": self.clip_rate,
            "lv_ev100_est": self.lv_ev100_est,
            "aperture_t_est": self.aperture_t_est,
            "headroom_stops_p99": self.headroom_stops_p99,
            "confidence_score": self.confidence_score,
            "warnings": self.warnings,
        }
