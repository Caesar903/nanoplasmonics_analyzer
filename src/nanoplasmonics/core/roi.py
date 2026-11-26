"""Region-of-interest extraction from camera frames.

The spectrum of a ROI is the *mean count per pixel* over the selected rows,
identical to the acquisition software's ``.dat`` export. The standard error
of that mean across rows is offered as an uncertainty estimate; it contains
real spatial structure of the image and is therefore an upper bound for the
statistical noise, not a calibrated noise figure.
"""
from __future__ import annotations

from typing import Optional

import numpy as np
from scipy.ndimage import gaussian_filter1d

from .models import Roi


def roi_spectrum(image: np.ndarray, roi: Roi) -> tuple[np.ndarray, Optional[np.ndarray]]:
    """Return (mean, standard error) per column over the inclusive row range.

    Integer frames are averaged without creating a float copy of the frame.
    NaN pixels (edges introduced by geometric rectification) are ignored;
    columns without any valid pixel become NaN.
    """
    if image.ndim != 2:
        raise ValueError("Es wird ein zweidimensionales Kamerabild erwartet.")
    roi.validate(image.shape[0])
    part = image[roi.first:roi.last + 1]
    if part.dtype.kind in "ui":
        mean = part.mean(axis=0, dtype=np.float64)
        if roi.rows < 2:
            return mean, None
        sem = part.std(axis=0, ddof=1, dtype=np.float64) / np.sqrt(roi.rows)
        return mean, sem
    count = np.sum(np.isfinite(part), axis=0)
    total = np.nansum(part, axis=0)
    mean = np.divide(total, count, out=np.full(image.shape[1], np.nan), where=count > 0)
    if roi.rows < 2:
        return mean, None
    with np.errstate(invalid="ignore", divide="ignore"):
        squares = np.nansum((part - mean) ** 2, axis=0)
        sem = np.sqrt(squares / np.maximum(count - 1, 1)) / np.sqrt(np.maximum(count, 1))
    sem = np.where(count > 1, sem, np.nan)
    return mean, sem


def suggest_roi(image: np.ndarray, fraction: float = 0.08) -> Roi:
    """Propose the brightest row band of a given relative height.

    A convenience proposal only: it cannot tell which bright object is the
    structure of interest and must be verified on the image.
    """
    if image.ndim != 2 or image.size == 0:
        raise ValueError("Es wird ein zweidimensionales Kamerabild erwartet.")
    if not 0 < fraction <= 1:
        raise ValueError("Der ROI-Anteil muss zwischen 0 und 1 liegen.")
    height = image.shape[0]
    width = max(3, min(height, round(height * fraction)))
    if width >= height:
        return Roi(0, height - 1)
    row_level = image.mean(axis=1, dtype=np.float64)
    smooth = gaussian_filter1d(row_level, sigma=max(2, width / 8))
    windows = np.convolve(smooth, np.ones(width) / width, mode="valid")
    first = int(np.argmax(windows))
    return Roi(first, first + width - 1)


def row_profile(image: np.ndarray) -> np.ndarray:
    """Mean count of every row (used to display the spatial profile)."""
    return image.mean(axis=1, dtype=np.float64)
