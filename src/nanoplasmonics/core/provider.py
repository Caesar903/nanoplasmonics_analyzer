"""Access to raw spectra of measurements with caching.

A raw spectrum is the mean detector count per pixel column, either taken
from the instrument's ``.dat`` export or computed from the camera frame for
an arbitrary ROI (optionally after geometric rectification).
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from typing import Optional

import numpy as np

from .geometry import Geometry, rectified_rows
from .io import DataFormatError, DatFile, Frame, FrameCache, read_dat
from .models import Measurement, Roi
from .roi import roi_spectrum

SOURCE_DAT = "dat"
SOURCE_FRAME = "frame"
SOURCE_LABELS = {SOURCE_DAT: "Gerätespektrum (.dat)", SOURCE_FRAME: "Kamerabild + ROI"}


@dataclass(frozen=True)
class RawSpectrum:
    counts: np.ndarray
    sigma: Optional[np.ndarray]            # standard error across ROI rows
    instrument_axis: Optional[np.ndarray]  # wavelength axis of the .dat file
    source: str
    roi: Optional[Roi]
    saturated_pixels: Optional[int]        # within the ROI; None if unknown


def _stat_key(path: Path) -> tuple[str, int, int]:
    stat = path.stat()
    return (str(path), stat.st_mtime_ns, stat.st_size)


class DataProvider:
    """Loads and caches ``.dat`` files, frames and ROI spectra (thread-safe)."""

    def __init__(self, frame_cache: Optional[FrameCache] = None) -> None:
        self.frames = frame_cache or FrameCache()
        self._dat: dict[tuple, DatFile] = {}
        self._raw: dict[tuple, RawSpectrum] = {}
        self._lock = Lock()
        self.raw_hits = 0
        self.raw_misses = 0

    def dat(self, m: Measurement) -> DatFile:
        if m.dat_path is None:
            raise DataFormatError(f"{m.name}: kein Gerätespektrum (.dat) vorhanden.")
        key = _stat_key(m.dat_path)
        with self._lock:
            cached = self._dat.get(key)
        if cached is None:
            cached = read_dat(m.dat_path)
            with self._lock:
                self._dat[key] = cached
        return cached

    def frame(self, m: Measurement) -> Frame:
        if m.image_path is None:
            raise DataFormatError(f"{m.name}: kein Kamerabild vorhanden.")
        return self.frames.get(m.image_path)

    def instrument_axis(self, m: Measurement) -> Optional[np.ndarray]:
        return self.dat(m).wavelength if m.dat_path is not None else None

    def effective_roi(self, m: Measurement, roi: Optional[Roi]) -> Optional[Roi]:
        """User ROI, else the ROI recorded by the acquisition software."""
        if roi is not None:
            return roi
        return Roi(*m.instrument_roi) if m.instrument_roi else None

    def signature(self, m: Measurement, source: str, roi: Optional[Roi],
                  geometry: Geometry) -> tuple:
        """Cheap fingerprint of everything a raw spectrum depends on."""
        if m.missing:
            return (m.id, "missing")
        if source == SOURCE_DAT:
            return (SOURCE_DAT, _stat_key(m.dat_path) if m.dat_path else None)
        effective = self.effective_roi(m, roi)
        return (SOURCE_FRAME, _stat_key(m.image_path) if m.image_path else None,
                effective.as_tuple() if effective else None, geometry.key())

    def raw(self, m: Measurement, source: str, roi: Optional[Roi] = None,
            geometry: Geometry = Geometry()) -> RawSpectrum:
        if m.missing:
            raise DataFormatError(f"{m.name}: Messdatei nicht gefunden.")
        key = self.signature(m, source, roi, geometry)
        with self._lock:
            cached = self._raw.get(key)
            if cached is not None:
                self.raw_hits += 1
                return cached
            self.raw_misses += 1
        if source == SOURCE_DAT:
            dat = self.dat(m)
            result = RawSpectrum(dat.intensity, None, dat.wavelength, SOURCE_DAT,
                                 Roi(*m.instrument_roi) if m.instrument_roi else None, None)
        elif source == SOURCE_FRAME:
            effective = self.effective_roi(m, roi)
            if effective is None:
                raise DataFormatError(f"{m.name}: keine ROI festgelegt.")
            frame = self.frame(m)
            effective.validate(frame.shape[0])
            if geometry.active:
                rows = rectified_rows(frame.counts, effective.first, effective.last, geometry)
                counts, sigma = roi_spectrum(rows, Roi(0, effective.rows - 1))
            else:
                counts, sigma = roi_spectrum(frame.counts, effective)
            axis = self.instrument_axis(m)
            if axis is not None and axis.size != counts.size:
                axis = None
            result = RawSpectrum(counts, sigma, axis, SOURCE_FRAME, effective,
                                 frame.saturated(effective.as_tuple()))
        else:
            raise ValueError(f"Unbekannte Datenquelle: {source}")
        with self._lock:
            self._raw[key] = result
            if len(self._raw) > 4000:
                for old in list(self._raw)[:1000]:
                    del self._raw[old]
        return result

    def clear(self) -> None:
        with self._lock:
            self._dat.clear()
            self._raw.clear()
        self.frames.clear()
