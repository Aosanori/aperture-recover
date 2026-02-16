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
    exposure_program: Optional[int] = None  # EXIF ExposureProgram (1=Manual, 3=Aperture-priority, etc.)
    metering_mode: Optional[str] = None
    brightness_value: Optional[float] = None  # APEX Bv (sensor-plane brightness for FNumber=0)
    recommended_exposure_index: Optional[int] = None  # REI for accurate Sv in auto-ISO
    lens_model: Optional[str] = None
    source_file: Optional[str] = None

    @property
    def is_manual_mode(self) -> bool:
        """True if shot in full manual exposure mode (ExposureProgram == 1)."""
        return self.exposure_program == 1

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
    aperture_t_est: float  # continuous (unrounded) f-number estimate
    aperture_t_rounded: float  # rounded to nearest 1/2 stop
    headroom_stops_p99: float
    confidence_score: float
    estimation_method: str = "q50"  # "bv" or "q50"
    meter_deviation_stops: Optional[float] = None  # Tv - Bv - Sv (manual mode diagnostic)
    warnings: list[str] = field(default_factory=list)


@dataclass
class CalibrationData:
    """Camera-specific calibration derived from a known-aperture reference shot(s).

    The calibration constant `ref_k` relates RAW statistics to exposure:
        q50 = ref_k * t * (ISO/100) / N^2

    So for estimation:
        N = sqrt(ref_k * t * (ISO/100) / q50)

    When built from multiple reference files, ref_k is the median of per-file ref_k
    and ref_k_std/ref_k_count describe the sample (for diagnostics).
    """

    camera_id: str
    ref_k: float  # calibration constant (median when from multiple files)
    ref_iso: int
    ref_aperture: float  # known f-number used for calibration
    ref_file: str  # first / single reference file path
    ref_q50: float  # q50 of single ref, or median q50 when multiple
    ref_bv: Optional[float] = None  # BrightnessValue of ref shot (enables Bv-based estimation)
    ref_k_std: Optional[float] = None  # std of ref_k across samples (if multiple)
    ref_k_count: int = 1  # number of reference files used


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
    aperture_t_est: float  # rounded (1/2 stop)
    aperture_t_continuous: float  # unrounded continuous estimate
    headroom_stops_p99: float
    confidence_score: float
    estimation_method: str = "q50"  # "bv" or "q50"
    meter_deviation_stops: Optional[float] = None
    warnings: list[str] = field(default_factory=list)
    exposure_compensation: Optional[float] = None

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
            "aperture_t_continuous": self.aperture_t_continuous,
            "headroom_stops_p99": self.headroom_stops_p99,
            "confidence_score": self.confidence_score,
            "estimation_method": self.estimation_method,
            "meter_deviation_stops": self.meter_deviation_stops,
            "warnings": self.warnings,
            "exposure_compensation": self.exposure_compensation,
        }
