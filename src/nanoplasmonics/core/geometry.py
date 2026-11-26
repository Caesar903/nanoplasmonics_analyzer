"""Geometric rectification of spectrometer frames (tilt / curvature).

Two optional corrections, both measured on the raw frame:

* ``x_shift[row]``  horizontal displacement of a spectral line in each row
  (line curvature / tilt), measured by tracing an emission line;
* ``y_shift[col]``  vertical displacement of a spatial feature in each
  column (trace slope), measured by tracing a bright horizontal trace.

``rectified_rows`` evaluates the rectified image only for the rows that are
actually needed, which makes ROI extraction with rectification about two
orders of magnitude cheaper than resampling the whole frame.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import numpy as np
from scipy.ndimage import gaussian_filter1d, median_filter


@dataclass(frozen=True)
class Geometry:
    """Rectification offsets; ``None`` disables the respective correction."""

    x_shift: Optional[np.ndarray] = None   # one value per image row
    y_shift: Optional[np.ndarray] = None   # one value per image column

    @property
    def active(self) -> bool:
        return self.x_shift is not None or self.y_shift is not None

    def key(self) -> tuple:
        """Hashable fingerprint for cache invalidation."""
        return tuple(None if a is None else (a.shape[0], hash(a.tobytes()))
                     for a in (self.x_shift, self.y_shift))

    def check(self, shape: tuple[int, int]) -> None:
        if self.x_shift is not None and self.x_shift.shape != (shape[0],):
            raise ValueError("Die Linienkorrektur passt nicht zur Bildhöhe.")
        if self.y_shift is not None and self.y_shift.shape != (shape[1],):
            raise ValueError("Die Spurkorrektur passt nicht zur Bildbreite.")


@dataclass(frozen=True)
class TraceFit:
    """Result of following a bright feature across the frame.

    ``axis == "x"``: position (column) of a spectral line in every row;
    ``axis == "y"``: position (row) of a spatial trace in every column.
    Only positions where the feature is clearly visible (``used``) enter the
    polynomial; elsewhere the polynomial is an extrapolation.
    """

    axis: str
    anchor: tuple[int, int]            # clicked (x, y)
    raw: np.ndarray                    # traced position per row / column
    used: np.ndarray                   # bool: feature strong enough to be trusted
    fitted: np.ndarray                 # polynomial position per row / column
    shift: np.ndarray                  # fitted minus fitted at the anchor
    degree: int
    rms: float                         # scatter of the used positions around the fit (px)

    @property
    def coverage(self) -> float:
        return float(np.mean(self.used))

    def to_dict(self) -> dict:
        return {"axis": self.axis, "anchor": list(self.anchor), "raw": self.raw.tolist(),
                "used": self.used.astype(int).tolist(), "fitted": self.fitted.tolist(),
                "shift": self.shift.tolist(), "degree": self.degree, "rms": self.rms}

    @classmethod
    def from_dict(cls, data: dict) -> "TraceFit":
        return cls(data["axis"], (int(data["anchor"][0]), int(data["anchor"][1])),
                   np.asarray(data["raw"], dtype=float), np.asarray(data["used"], dtype=bool),
                   np.asarray(data["fitted"], dtype=float),
                   np.asarray(data["shift"], dtype=float), int(data["degree"]),
                   float(data["rms"]))


def _trace_bright_feature(image: np.ndarray, anchor: int, fixed: int, axis: int,
                          search_radius: int) -> tuple[np.ndarray, np.ndarray]:
    """Follow a continuous bright feature starting from a clicked point.

    axis=0: x position in every row (spectral line);
    axis=1: y position in every column (spatial trace).
    Returns (position, contrast) where contrast is the height of the feature
    above the local minimum of the search window.
    """
    profiles = image if axis == 0 else image.T
    num, width = profiles.shape
    if not 0 <= fixed < num or not 0 <= anchor < width:
        raise ValueError("Der gewählte Punkt liegt außerhalb des Bildes.")
    result = np.full(num, np.nan)
    contrast = np.zeros(num)

    def locate(i: int, predicted: float) -> tuple[float, float]:
        low = max(0, int(round(predicted)) - search_radius)
        high = min(width, int(round(predicted)) + search_radius + 1)
        if high - low < 3:
            return float(predicted), 0.0
        # Smooth only a padded window instead of the whole profile.
        pad_lo, pad_hi = max(0, low - 6), min(width, high + 6)
        window = gaussian_filter1d(
            np.asarray(profiles[i, pad_lo:pad_hi], dtype=float), sigma=1.1)
        sub = window[low - pad_lo:high - pad_lo]
        local = int(np.argmax(sub)) + low
        floor = float(sub.min())
        height = float(sub.max() - floor)
        if height <= 0:
            return float(local), 0.0
        # Centroid over the contiguous part of the feature above half its
        # height. A fixed narrow window would pull the result towards the
        # brightest pixel and turn a smooth trace into a staircase.
        half = floor + 0.5 * height
        lo = hi = local - low
        while lo > 0 and sub[lo - 1] >= half:
            lo -= 1
        while hi < sub.size - 1 and sub[hi + 1] >= half:
            hi += 1
        weights = sub[lo:hi + 1] - half
        if weights.sum() <= 0:
            return float(local), height
        return float(np.dot(np.arange(lo, hi + 1) + low, weights) / weights.sum()), height

    result[fixed], contrast[fixed] = locate(fixed, anchor)
    for direction in (-1, 1):
        previous = result[fixed]
        stop = num if direction > 0 else -1
        for i in range(fixed + direction, stop, direction):
            previous, contrast[i] = locate(i, previous)
            result[i] = previous
    return result, contrast


def _trace_fit(image: np.ndarray, anchor_x: int, anchor_y: int, axis: str,
               search_radius: int, degree: int, min_contrast: float) -> TraceFit:
    if axis == "x":
        raw, contrast = _trace_bright_feature(image, anchor_x, anchor_y, 0, search_radius)
        origin = anchor_y
    else:
        raw, contrast = _trace_bright_feature(image, anchor_y, anchor_x, 1, search_radius)
        origin = anchor_x
    # The clicked spot must show a feature that stands out from the noise.
    profile = np.asarray(image[anchor_y] if axis == "x" else image[:, anchor_x], dtype=float)
    noise = 1.4826 * float(np.median(np.abs(np.diff(profile)))) / np.sqrt(2.0)
    if contrast[origin] <= max(5.0 * noise, 0.0) or contrast[origin] <= 0:
        raise ValueError("An der angeklickten Stelle ist keine helle Struktur erkennbar.")
    positions = np.arange(raw.size, dtype=float)
    filtered = median_filter(raw, size=7, mode="nearest")
    # Trust the trace only where the feature stands out: relative to its
    # brightest part, and with a position that agrees with its neighbours.
    reference = float(np.percentile(contrast, 95))
    used = (contrast >= min_contrast * reference) & (np.abs(raw - filtered) <= 1.5)
    if used.sum() < max(20, 4 * (degree + 1)):
        raise ValueError(
            "Die Struktur ist nur in wenigen Zeilen bzw. Spalten erkennbar. Bitte eine "
            "hellere Linie oder Spur wählen.")
    coeff = np.polyfit(positions[used], filtered[used], degree)
    for _ in range(2):                     # reject outliers once or twice
        residual = filtered - np.polyval(coeff, positions)
        scatter = 1.4826 * float(np.median(np.abs(residual[used])))
        keep = used & (np.abs(residual) <= max(3 * scatter, 0.3))
        if keep.sum() == used.sum() or keep.sum() < 4 * (degree + 1):
            break
        used = keep
        coeff = np.polyfit(positions[used], filtered[used], degree)
    fitted = np.polyval(coeff, positions)
    rms = float(np.sqrt(np.mean((raw[used] - fitted[used]) ** 2)))
    return TraceFit(axis, (int(anchor_x), int(anchor_y)), raw, used, fitted,
                    fitted - float(np.polyval(coeff, origin)), degree, rms)


def trace_spectral_line(image: np.ndarray, anchor_x: int, anchor_y: int,
                        search_radius: int = 12, degree: int = 2,
                        min_contrast: float = 0.2) -> TraceFit:
    """Follow an emission line through all rows and fit x(row)."""
    return _trace_fit(image, anchor_x, anchor_y, "x", search_radius, degree, min_contrast)


def trace_horizontal_feature(image: np.ndarray, anchor_x: int, anchor_y: int,
                             search_radius: int = 15, degree: int = 2,
                             min_contrast: float = 0.2) -> TraceFit:
    """Follow a bright horizontal trace through all columns and fit y(column)."""
    return _trace_fit(image, anchor_x, anchor_y, "y", search_radius, degree, min_contrast)


def fit_line_curvature(image: np.ndarray, anchor_x: int, anchor_y: int,
                       search_radius: int = 12, degree: int = 2
                       ) -> tuple[np.ndarray, np.ndarray]:
    """Return (x shift per row, fitted line x position per row)."""
    fit = trace_spectral_line(image, anchor_x, anchor_y, search_radius, degree)
    return fit.shift, fit.fitted


def fit_horizontal_trace(image: np.ndarray, anchor_x: int, anchor_y: int,
                         search_radius: int = 15, degree: int = 2
                         ) -> tuple[np.ndarray, np.ndarray]:
    """Return (y shift per column, fitted trace y position per column)."""
    fit = trace_horizontal_feature(image, anchor_x, anchor_y, search_radius, degree)
    return fit.shift, fit.fitted


def _shift_rows_x(image: np.ndarray, rows: np.ndarray, x_shift: Optional[np.ndarray]
                  ) -> np.ndarray:
    """Rows of ``image`` resampled at x + x_shift[row] (linear, NaN outside)."""
    source = image[rows].astype(np.float64, copy=False)
    if x_shift is None:
        return source
    nx = image.shape[1]
    positions = np.arange(nx, dtype=float)[None, :] + x_shift[rows][:, None]
    valid = (positions >= 0) & (positions <= nx - 1)
    base = np.clip(np.floor(positions).astype(np.intp), 0, nx - 2)
    frac = positions - base
    left = np.take_along_axis(source, base, axis=1)
    right = np.take_along_axis(source, base + 1, axis=1)
    out = left + (right - left) * frac
    out[~valid] = np.nan
    return out


def rectified_rows(image: np.ndarray, first: int, last: int, geometry: Geometry
                   ) -> np.ndarray:
    """Rectified image rows ``first..last`` (inclusive) as float array.

    Equivalent to resampling the full frame first in x (per-row shift) and
    then in y (per-column shift) with linear interpolation and NaN outside
    the frame, but only the contributing source rows are touched.
    """
    ny, nx = image.shape
    geometry.check((ny, nx))
    out_rows = np.arange(first, last + 1)
    if geometry.y_shift is None:
        return _shift_rows_x(image, out_rows, geometry.x_shift)
    positions = out_rows[:, None].astype(float) + geometry.y_shift[None, :]
    valid = (positions >= 0) & (positions <= ny - 1)
    base = np.clip(np.floor(positions).astype(np.intp), 0, ny - 2)
    frac = positions - base
    lo, hi = int(base.min()), int(base.max()) + 1
    block = _shift_rows_x(image, np.arange(lo, hi + 1), geometry.x_shift)
    cols = np.arange(nx)[None, :]
    upper = block[base - lo, cols]
    lower = block[base - lo + 1, cols]
    out = upper + (lower - upper) * frac
    out[~valid] = np.nan
    return out


def rectify_image(image: np.ndarray, geometry: Geometry) -> np.ndarray:
    """Rectify a complete frame (for display); see ``rectified_rows``."""
    if not geometry.active:
        return np.asarray(image, dtype=float)
    return rectified_rows(image, 0, image.shape[0] - 1, geometry)
