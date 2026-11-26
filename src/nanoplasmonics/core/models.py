"""Plain data models shared by all core modules."""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from enum import Enum
from pathlib import Path
from typing import Any, Optional

import numpy as np


class Kind(str, Enum):
    """Role of a recorded file within an experiment."""

    SAMPLE = "sample"
    BACKGROUND = "background"
    WHITE = "white"
    DARK = "dark"
    CALIBRATION = "calibration"
    OVERVIEW = "overview"      # microscope overview picture, not a spectrum
    SCREENSHOT = "screenshot"  # documentation screenshot, not a spectrum
    UNKNOWN = "unknown"


class Polarization(str, Enum):
    PARALLEL = "parallel"
    PERPENDICULAR = "perpendicular"
    UNPOLARIZED = "unpolarized"
    UNKNOWN = "unknown"


#: Kinds that carry spectral data and take part in the analysis.
SPECTRAL_KINDS = (Kind.SAMPLE, Kind.BACKGROUND, Kind.WHITE, Kind.DARK,
                  Kind.CALIBRATION, Kind.UNKNOWN)

#: Metadata fields a user may edit in the import preview / measurement table.
EDITABLE_FIELDS = ("kind", "sample_id", "width_nm", "length_nm", "polarization",
                   "exposure_s", "center_nm", "position", "number", "variant",
                   "lamp")


@dataclass
class Measurement:
    """One acquisition: an instrument spectrum (.dat) and/or a camera frame."""

    id: str
    dat_path: Optional[Path] = None
    image_path: Optional[Path] = None
    kind: Kind = Kind.UNKNOWN
    sample_id: str = ""
    width_nm: Optional[float] = None
    length_nm: Optional[float] = None
    polarization: Polarization = Polarization.UNKNOWN
    exposure_s: Optional[float] = None
    center_nm: Optional[float] = None
    position: Optional[float] = None
    position_axis: str = ""
    number: Optional[int] = None
    variant: str = ""            # e.g. "mit_probe" / "ohne_probe"
    lamp: str = ""               # calibration lamp type, e.g. "Ne-Ar"
    folder: str = ""             # name of the containing directory
    acquired: str = ""           # ISO timestamp from the .dat header
    instrument_roi: Optional[tuple[int, int]] = None  # inclusive rows
    convention: str = ""         # name of the filename convention that matched
    issues: list[str] = field(default_factory=list)
    edited: set[str] = field(default_factory=set)
    missing: bool = False        # files not found when a project was reopened

    @property
    def name(self) -> str:
        path = self.dat_path or self.image_path
        return path.name if path else self.id

    @property
    def is_spectral(self) -> bool:
        return self.kind in SPECTRAL_KINDS and (
            self.dat_path is not None or self.image_path is not None)

    def describe(self) -> str:
        """Short human-readable (German) label built from metadata."""
        from .labels import describe_measurement
        return describe_measurement(self)

    def copy(self) -> "Measurement":
        return replace(self, issues=list(self.issues), edited=set(self.edited))


@dataclass(frozen=True)
class Spectrum:
    """A one-dimensional spectrum with unit and provenance."""

    x: np.ndarray
    y: np.ndarray
    sigma: Optional[np.ndarray] = None
    x_unit: str = "nm"            # "nm" or "px"
    unit: str = "Zählwerte"       # unit of y, German display text
    quantity: str = "Signal"      # physical quantity, German display text
    history: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    meta: dict[str, Any] = field(default_factory=dict)

    def with_(self, **changes: Any) -> "Spectrum":
        return replace(self, **changes)

    def finite_mask(self) -> np.ndarray:
        return np.isfinite(self.x) & np.isfinite(self.y)


@dataclass(frozen=True)
class Roi:
    """Inclusive row range on the camera frame (0-based, first <= last)."""

    first: int
    last: int

    def __post_init__(self) -> None:
        if self.first < 0 or self.last < self.first:
            raise ValueError(f"Ungültige ROI: Zeilen {self.first}..{self.last}.")

    @property
    def rows(self) -> int:
        return self.last - self.first + 1

    def validate(self, height: int) -> "Roi":
        if self.last >= height:
            raise ValueError(
                f"ROI {self.first}..{self.last} liegt außerhalb des Bildes "
                f"(Zeilen 0..{height - 1}).")
        return self

    def as_tuple(self) -> tuple[int, int]:
        return (self.first, self.last)
