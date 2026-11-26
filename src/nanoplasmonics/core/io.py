"""Readers for instrument spectra (.dat) and camera frames (PNG/TIFF).

Two properties of the supplied instrument files were verified against the
real data and are relied upon here:

* The ``.dat`` header line ``top cursor: T bottom cursor: B mean of: N lines``
  describes the image rows ``B .. T-1`` (inclusive, 0-based, no flip).
* The LabVIEW/NI-IMAQ 16-bit PNG files are stored *left-justified*: the pixel
  values are scaled up to fill 16 bit and the number of significant bits is
  recorded in the PNG ``sBIT`` chunk. True camera counts are obtained by
  ``value >> (16 - sBIT)``. This reproduces the ``.dat`` spectra to within
  their print precision. Ignoring ``sBIT`` yields counts that are wrong by a
  different factor (1x .. 257x) for every file.
"""
from __future__ import annotations

import re
import struct
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from typing import Optional

import numpy as np
from PIL import Image

DAT_ENCODINGS = ("utf-8-sig", "cp1252")
IMAGE_SUFFIXES = (".png", ".tif", ".tiff")

_ROI_RE = re.compile(
    r"top\s+cursor:\s*(\d+)\s+bottom\s+cursor:\s*(\d+)\s+mean\s+of:\s*(\d+)\s+lines",
    re.I)
_CUT_RE = re.compile(r"cut\s+center\s+at\s+([XY]):\s*(-?\d+(?:[.,]\d+)?)", re.I)
_NUMBER_ROW_RE = re.compile(
    r"^\s*[-+]?\d+(?:[.,]\d+)?(?:[eE][-+]?\d+)?[\t ;]+[-+]?\d+(?:[.,]\d+)?(?:[eE][-+]?\d+)?\s*$")


class DataFormatError(ValueError):
    """Raised when a measurement file cannot be interpreted."""


@dataclass(frozen=True)
class DatHeader:
    """Metadata of an instrument ``.dat`` export (all fields optional)."""

    original_name: str = ""
    acquired: str = ""                       # ISO-like "YYYY-MM-DDTHH:MM:SS"
    cut_axis: str = ""
    cut_center: Optional[float] = None
    roi: Optional[tuple[int, int]] = None    # inclusive image rows
    roi_inconsistent: bool = False
    column_titles: tuple[str, ...] = ()
    header_lines: int = 0


@dataclass(frozen=True)
class DatFile:
    header: DatHeader
    wavelength: np.ndarray
    intensity: np.ndarray


def _read_text(path: Path) -> str:
    raw = path.read_bytes()
    for encoding in DAT_ENCODINGS:
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1")


def _parse_header(lines: list[str]) -> DatHeader:
    """Interpret the free-form header lines preceding the numeric block."""
    original = lines[0].strip() if lines else ""
    acquired = ""
    cut_axis, cut_center = "", None
    roi, inconsistent = None, False
    titles: tuple[str, ...] = ()
    date_text = time_text = ""
    for line in lines:
        text = line.strip()
        if m := re.fullmatch(r"(\d{1,2})[./](\d{1,2})[./](\d{4})", text):
            # The supplied files use DD/MM/YYYY (11/11/2026); both fields are
            # identical there, so the order cannot be verified from the data.
            date_text = f"{m.group(3)}-{int(m.group(2)):02d}-{int(m.group(1)):02d}"
        elif re.fullmatch(r"\d{1,2}:\d{2}(:\d{2})?", text):
            time_text = text if text.count(":") == 2 else text + ":00"
        elif m := _CUT_RE.search(text):
            cut_axis = m.group(1).upper()
            cut_center = float(m.group(2).replace(",", "."))
        elif m := _ROI_RE.search(text):
            top, bottom, count = (int(g) for g in m.groups())
            if top > bottom:
                roi = (bottom, top - 1)
                inconsistent = count != top - bottom
            else:
                inconsistent = True
        elif "\t" in text and re.search(r"[A-Za-z]", text):
            titles = tuple(t.strip() for t in text.split("\t"))
    if date_text:
        acquired = f"{date_text}T{time_text or '00:00:00'}"
    return DatHeader(original, acquired, cut_axis, cut_center, roi, inconsistent,
                     titles, len(lines))


def read_dat_header(path: str | Path, max_lines: int = 40) -> DatHeader:
    """Read only the header of a ``.dat`` file (cheap; used during import)."""
    path = Path(path)
    header: list[str] = []
    with path.open("r", encoding="cp1252", errors="replace") as stream:
        for _ in range(max_lines):
            line = stream.readline()
            if not line or _NUMBER_ROW_RE.match(line):
                break
            header.append(line.lstrip("﻿"))
    return _parse_header(header)


def read_dat(path: str | Path) -> DatFile:
    """Read a two-column instrument spectrum (wavelength, intensity).

    The numeric block starts at the first line consisting of two numbers.
    Decimal commas are accepted. The wavelength axis must be finite and
    strictly monotonic; a decreasing axis is reversed together with the data.
    """
    path = Path(path)
    lines = _read_text(path).splitlines()
    start = next((i for i, line in enumerate(lines) if _NUMBER_ROW_RE.match(line)), None)
    if start is None:
        raise DataFormatError(f"{path.name}: keine Zahlenspalten gefunden.")
    body = "\n".join(line for line in lines[start:] if line.strip())
    if "," in body and "." not in body:
        body = body.replace(",", ".")
    try:
        data = np.array(body.replace(";", " ").split(), dtype=float)
    except ValueError as exc:
        raise DataFormatError(f"{path.name}: nicht lesbare Zahlenwerte ({exc}).") from exc
    if data.size < 4 or data.size % 2:
        raise DataFormatError(f"{path.name}: erwartet werden genau zwei Spalten.")
    data = data.reshape(-1, 2)
    x, y = data[:, 0], data[:, 1]
    if not np.isfinite(x).all():
        raise DataFormatError(f"{path.name}: Wellenlängenachse enthält ungültige Werte.")
    steps = np.diff(x)
    if np.all(steps < 0):
        x, y = x[::-1].copy(), y[::-1].copy()
    elif not np.all(steps > 0):
        raise DataFormatError(f"{path.name}: Wellenlängenachse ist nicht streng monoton.")
    return DatFile(_parse_header(lines[:start]), x, y)


# --------------------------------------------------------------------------
# Camera frames
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class Frame:
    """A camera frame in true detector counts."""

    counts: np.ndarray            # 2-D unsigned integer array (rows, columns)
    significant_bits: int         # from sBIT (PNG) or the container bit depth
    container_bits: int
    full_scale: int               # largest representable count of the camera ADC

    @property
    def shape(self) -> tuple[int, int]:
        return self.counts.shape  # type: ignore[return-value]

    def saturated(self, roi: Optional[tuple[int, int]] = None) -> int:
        """Number of pixels at the ADC full scale (optionally within rows)."""
        part = self.counts if roi is None else self.counts[roi[0]:roi[1] + 1]
        return int(np.count_nonzero(part >= self.full_scale))


def png_significant_bits(path: str | Path) -> Optional[int]:
    """Return the value of the PNG ``sBIT`` chunk (grayscale) or ``None``."""
    with Path(path).open("rb") as stream:
        if stream.read(8) != b"\x89PNG\r\n\x1a\n":
            return None
        while True:
            head = stream.read(8)
            if len(head) < 8:
                return None
            length, tag = struct.unpack(">I4s", head)
            if tag == b"sBIT":
                return stream.read(length)[0]
            if tag in (b"IDAT", b"IEND"):
                return None
            stream.seek(length + 4, 1)


def image_is_camera_frame(path: str | Path) -> bool:
    """True for single-channel integer images (cheap header-only check)."""
    try:
        with Image.open(path) as img:
            return img.mode in ("I;16", "I;16B", "I;16L", "I", "L", "F")
    except (OSError, ValueError):
        return False


def read_frame(path: str | Path) -> Frame:
    """Read a single-channel camera image as true counts (see module docs)."""
    path = Path(path)
    try:
        with Image.open(path) as img:
            mode = img.mode
            data = np.asarray(img)
    except (OSError, ValueError) as exc:
        raise DataFormatError(f"{path.name}: Bild nicht lesbar ({exc}).") from exc
    if data.ndim != 2 or data.dtype.kind not in "ui":
        raise DataFormatError(
            f"{path.name}: kein einkanaliges Kamerabild (Modus {mode}, Form {data.shape}).")
    container_bits = data.dtype.itemsize * 8
    if data.dtype.kind == "i":
        if data.min() < 0:
            raise DataFormatError(f"{path.name}: negative Pixelwerte.")
        data = data.astype(np.uint32)
        container_bits = 32
    bits = container_bits
    if path.suffix.lower() == ".png":
        sbit = png_significant_bits(path)
        if sbit is not None and 0 < sbit < container_bits:
            data = data >> (container_bits - sbit)
            bits = sbit
    # The detector ADC range is that of the container (16-bit mode for the
    # supplied data); sBIT only records how many bits the brightest pixel used.
    return Frame(np.ascontiguousarray(data), bits, container_bits,
                 (1 << min(container_bits, 16)) - 1)


class FrameCache:
    """Thread-safe LRU cache for decoded frames, bounded by memory use."""

    def __init__(self, max_bytes: int = 1024 * 1024 * 1024) -> None:
        self.max_bytes = max_bytes
        self._items: OrderedDict[tuple[str, int, int], Frame] = OrderedDict()
        self._bytes = 0
        self._lock = Lock()
        self._loading: dict[tuple[str, int, int], Lock] = {}
        self.hits = 0
        self.misses = 0

    @staticmethod
    def _key(path: Path) -> tuple[str, int, int]:
        stat = path.stat()
        return (str(path), stat.st_mtime_ns, stat.st_size)

    def get(self, path: str | Path) -> Frame:
        path = Path(path)
        key = self._key(path)
        with self._lock:
            frame = self._items.get(key)
            if frame is not None:
                self._items.move_to_end(key)
                self.hits += 1
                return frame
            # One lock per file: concurrent requests for the same frame wait
            # for the first decode instead of decoding it several times.
            loading = self._loading.setdefault(key, Lock())
        with loading:
            with self._lock:
                frame = self._items.get(key)
                if frame is not None:
                    self.hits += 1
                    return frame
            frame = read_frame(path)
            with self._lock:
                self.misses += 1
                self._items[key] = frame
                self._bytes += frame.counts.nbytes
                while self._bytes > self.max_bytes and len(self._items) > 1:
                    _, old = self._items.popitem(last=False)
                    self._bytes -= old.counts.nbytes
                self._loading.pop(key, None)
        return frame

    def clear(self) -> None:
        with self._lock:
            self._items.clear()
            self._bytes = 0

    @property
    def used_bytes(self) -> int:
        return self._bytes
