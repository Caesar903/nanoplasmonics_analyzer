"""Statistics over several spectra and the rod-length resonance model."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

import numpy as np

from .models import Spectrum


@dataclass(frozen=True)
class SpectrumStatistics:
    x: np.ndarray
    mean: np.ndarray
    std: np.ndarray          # sample standard deviation (ddof = 1)
    sem: np.ndarray          # standard error of the mean
    count: np.ndarray        # finite contributions per point
    n: int
    x_unit: str
    unit: str


def combine(spectra: Sequence[Spectrum]) -> SpectrumStatistics:
    """Point-wise mean, standard deviation and standard error.

    All spectra must share the same axis and unit. The standard deviation is
    a meaningful noise estimate only for true repetitions of the same
    measurement; for different samples it describes their variation.
    Invalid points are excluded per wavelength (count is reported).
    """
    if len(spectra) < 2:
        raise ValueError("Für eine Statistik werden mindestens zwei Spektren benötigt.")
    first = spectra[0]
    for s in spectra[1:]:
        if s.x.shape != first.x.shape or not np.allclose(s.x, first.x, rtol=0, atol=1e-6):
            raise ValueError("Die Spektren liegen auf unterschiedlichen Wellenlängengittern; "
                             "bitte zuerst auf ein gemeinsames Gitter interpolieren.")
        if s.unit != first.unit:
            raise ValueError(f"Unterschiedliche Einheiten ({first.unit} / {s.unit}).")
    stack = np.array([s.y for s in spectra], dtype=float)
    count = np.sum(np.isfinite(stack), axis=0)
    with np.errstate(invalid="ignore", divide="ignore"):
        total = np.nansum(stack, axis=0)
        mean = np.where(count > 0, total / np.maximum(count, 1), np.nan)
        squares = np.nansum((stack - mean) ** 2, axis=0)
        std = np.where(count > 1, np.sqrt(squares / np.maximum(count - 1, 1)), np.nan)
        sem = std / np.sqrt(np.maximum(count, 1))
    return SpectrumStatistics(first.x, mean, std, sem, count, len(spectra), first.x_unit,
                              first.unit)


@dataclass(frozen=True)
class LengthFit:
    """lambda_res * m = 2 * n_eff * (L + delta_L), fitted as a straight line."""

    n_eff: float
    n_eff_error: float
    delta_length_nm: float
    delta_length_error_nm: float
    slope: float
    intercept_nm: float
    x_fit: np.ndarray
    y_fit: np.ndarray
    n_points: int
    weighted: bool


def fit_length_dependence(lengths_nm: Sequence[float], resonance_nm: Sequence[float],
                          mode_number: int = 1,
                          resonance_error_nm: Sequence[float] | None = None) -> LengthFit:
    """Fabry-Perot-type standing-wave model of a nanorod (mode ``m``).

    A linear relation between resonance wavelength and rod length is an
    empirical approximation; ``n_eff`` and ``delta_L`` are effective
    parameters of that model, not material constants. Uncertainties follow
    from the straight-line fit (with at least three distinct lengths) and
    use the supplied resonance errors as weights when all are available.
    """
    lengths = np.asarray(lengths_nm, dtype=float)
    resonance = np.asarray(resonance_nm, dtype=float)
    if mode_number < 1:
        raise ValueError("Die Modenzahl muss eine positive ganze Zahl sein.")
    valid = np.isfinite(lengths) & np.isfinite(resonance)
    weights = None
    if resonance_error_nm is not None:
        errors = np.asarray(resonance_error_nm, dtype=float)
        if np.all(np.isfinite(errors[valid]) & (errors[valid] > 0)):
            weights = 1.0 / errors[valid]
    lengths, resonance = lengths[valid], resonance[valid]
    if lengths.size < 3 or np.unique(lengths).size < 3:
        raise ValueError("Für die Anpassung werden mindestens drei verschiedene Längen benötigt.")
    (slope, intercept), cov = np.polyfit(lengths, resonance, 1, w=weights, cov=True)
    if slope <= 0:
        raise ValueError("Die Steigung ist nicht positiv; die Resonanzen verschieben sich "
                         "nicht mit der Länge (keine longitudinale Mode?).")
    n_eff = 0.5 * mode_number * slope
    delta = intercept / slope
    dn = 0.5 * mode_number * float(np.sqrt(max(cov[0, 0], 0))) if np.isfinite(cov[0, 0]) else float("nan")
    jac = np.array([-intercept / slope ** 2, 1.0 / slope])
    dd = float(np.sqrt(max(jac @ cov @ jac, 0))) if np.all(np.isfinite(cov)) else float("nan")
    xx = np.linspace(float(lengths.min()), float(lengths.max()), 200)
    return LengthFit(float(n_eff), dn, float(delta), dd, float(slope), float(intercept), xx,
                     slope * xx + intercept, int(lengths.size), weights is not None)
