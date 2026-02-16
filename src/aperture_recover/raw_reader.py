"""RAW pixel processing via rawpy."""

from __future__ import annotations

import logging
from pathlib import Path

import numpy as np
import rawpy

from aperture_recover.models import ROI, Channel, RawStatistics

logger = logging.getLogger(__name__)

_DEFAULT_LINEAR_LIMIT: float = 0.98


class RawReadError(Exception):
    """Raised when a RAW file cannot be decoded."""


def read_raw_statistics(
    path: Path,
    roi: ROI = ROI.center(),
    channel: Channel = Channel.GREEN,
    linear_limit: float = _DEFAULT_LINEAR_LIMIT,
) -> RawStatistics:
    """Read a RAW file and compute normalised pixel statistics."""
    try:
        raw = rawpy.imread(str(path))
    except Exception as exc:
        raise RawReadError(f"Failed to open {path}: {exc}") from exc

    try:
        img = raw.raw_image_visible.copy()
        colors = raw.raw_colors_visible.copy()
        bpc = list(raw.black_level_per_channel)
        wl = raw.white_level

        # Prefer per-channel white levels if available
        wpc = None
        if hasattr(raw, "camera_white_level_per_channel"):
            val = raw.camera_white_level_per_channel
            if val is not None:
                wpc = list(val)

        color_desc = raw.color_desc
        if isinstance(color_desc, bytes):
            color_desc = color_desc.decode("ascii", errors="replace")
    finally:
        raw.close()

    observed_max_dn = int(img.max())

    # Crop to ROI
    roi_img, roi_colors = _crop_to_roi(img, colors, roi)

    # Select channel pixels
    if channel == Channel.GREEN:
        green_indices = _identify_green_indices(color_desc)
        if not green_indices:
            logger.warning(
                "No green channel found in CFA '%s', falling back to all pixels",
                color_desc,
            )
            mask = np.ones(roi_colors.shape, dtype=bool)
        else:
            mask = np.isin(roi_colors, green_indices)
    else:
        mask = np.ones(roi_colors.shape, dtype=bool)

    selected_pixels = roi_img[mask]
    if selected_pixels.size == 0:
        raise RawReadError(f"No pixels selected in ROI for {path}")

    # Per-channel normalization
    selected_colors = roi_colors[mask]
    normalised, clip_count, neg_count = _normalize_pixels(
        selected_pixels, selected_colors, bpc, wl, wpc
    )

    # Exclude near-saturation pixels from percentile stats
    in_linear = normalised[normalised <= linear_limit]
    if in_linear.size == 0:
        in_linear = normalised  # all saturated, use everything

    q50, q95, q99 = np.percentile(in_linear, [50, 95, 99]).tolist()

    pixel_count = int(selected_pixels.size)
    clip_rate = clip_count / pixel_count if pixel_count > 0 else 0.0
    negative_fraction = neg_count / pixel_count if pixel_count > 0 else 0.0

    return RawStatistics(
        q50=round(q50, 6),
        q95=round(q95, 6),
        q99=round(q99, 6),
        clip_rate=round(clip_rate, 6),
        pixel_count=pixel_count,
        observed_max_dn=observed_max_dn,
        negative_fraction=round(negative_fraction, 6),
    )


def _crop_to_roi(
    img: np.ndarray,
    colors: np.ndarray,
    roi: ROI,
) -> tuple[np.ndarray, np.ndarray]:
    """Crop image and colour arrays to the specified ROI."""
    h, w = img.shape[:2]
    y0 = int(roi.y * h)
    x0 = int(roi.x * w)
    y1 = min(int((roi.y + roi.h) * h), h)
    x1 = min(int((roi.x + roi.w) * w), w)
    return img[y0:y1, x0:x1], colors[y0:y1, x0:x1]


def _identify_green_indices(color_desc: str) -> list[int]:
    """Return CFA colour indices that correspond to Green."""
    return [i for i, c in enumerate(color_desc) if c == "G"]


def _normalize_pixels(
    pixels: np.ndarray,
    colors: np.ndarray,
    bpc: list[int],
    wl: int,
    wpc: list[int] | None,
) -> tuple[np.ndarray, int, int]:
    """Normalize raw pixel values to 0..1 range with per-channel black/white."""
    pixels_f = pixels.astype(np.float64)
    result = np.empty_like(pixels_f)
    total_clip = 0
    total_neg = 0

    unique_channels = np.unique(colors)
    for c in unique_channels:
        c = int(c)
        chan_mask = colors == c
        chan_pixels = pixels_f[chan_mask]

        b = bpc[c] if c < len(bpc) else 0
        w = wpc[c] if (wpc and c < len(wpc)) else wl

        denom = w - b
        if denom <= 0:
            raise RawReadError(
                f"Invalid levels for channel {c}: black={b}, white={w}"
            )

        raw_norm = (chan_pixels - b) / denom
        total_neg += int(np.sum(raw_norm < 0))
        total_clip += int(np.sum(raw_norm >= 1.0))
        result[chan_mask] = np.clip(raw_norm, 0.0, 1.0)

    return result, total_clip, total_neg
