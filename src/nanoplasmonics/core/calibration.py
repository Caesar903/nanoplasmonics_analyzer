"""Wavelength calibration from emission lines of a calibration lamp.

Line wavelengths are *air* wavelengths in nanometres (NIST ASD, Ritz values
rounded to 1e-4 nm); a calibration built from them therefore yields air
wavelengths. The legacy application labelled the same numbers "vacuum".
"""
from __future__ import annotations

import csv
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional, Sequence

import numpy as np
from scipy.ndimage import gaussian_filter1d
from scipy.optimize import curve_fit
from scipy.signal import find_peaks

NEON_LINES_NM = (
    540.0562, 585.2488, 588.1895, 594.4834, 597.5534, 602.9997, 607.4338, 609.6163,
    614.3063, 616.3594, 621.7281, 626.6495, 630.4789, 633.4428, 638.2992, 640.2248,
    650.6528, 653.2882, 659.8953, 667.8276, 671.7043, 692.9467, 702.4050, 703.2413,
    717.3938, 724.5167, 743.8899, 748.8871, 753.5774, 754.4044, 837.7608, 849.5360,
    865.4383, 878.0623,
)
ARGON_LINES_NM = (
    696.5431, 706.7218, 714.7042, 727.2936, 738.3980, 750.3869, 751.4652, 763.5106,
    772.3761, 772.4207, 794.8176, 800.6157, 801.4786, 810.3693, 811.5311, 826.4522,
    840.8210, 842.4648, 852.1442, 866.7944, 912.2967, 922.4499, 965.7786,
)
MERCURY_LINES_NM = (404.6565, 407.7837, 435.8335, 546.0750, 576.9610, 579.0670)

LAMP_LINES: dict[str, tuple[float, ...]] = {
    "Ne-Ar": tuple(sorted(NEON_LINES_NM + ARGON_LINES_NM)),
    "Ne": NEON_LINES_NM,
    "Ar": ARGON_LINES_NM,
    "Hg-Ar": tuple(sorted(MERCURY_LINES_NM + ARGON_LINES_NM)),
    "Hg": MERCURY_LINES_NM,
}

PEAK_METHODS = {"gaussian": "Gauß + lineare Basislinie", "quadratic": "Lokale Parabel",
                "centroid": "Schwerpunkt"}


@dataclass(frozen=True)
class CalibrationPoint:
    pixel: float
    wavelength_nm: float
    uncertainty_px: Optional[float] = None
    method: str = ""


@dataclass(frozen=True)
class PeakLocation:
    """Sub-pixel emission line centre with fit diagnostics."""

    pixel: float
    uncertainty_px: Optional[float]
    width_px: Optional[float]
    method: str
    relative_rms: Optional[float] = None
    fallback: bool = False


@dataclass
class WavelengthCalibration:
    coefficients: np.ndarray           # numpy.polyval order, pixel -> nm
    degree: int
    points: list[CalibrationPoint]
    pixel_count: int
    rms_nm: float
    center_nm: Optional[float] = None  # monochromator setting it is valid for
    source: str = ""                   # id of the lamp measurement
    lamp: str = ""

    def wavelengths(self) -> np.ndarray:
        return np.polyval(self.coefficients, np.arange(self.pixel_count, dtype=float))

    def wavelength_at(self, pixel: float) -> float:
        return float(np.polyval(self.coefficients, pixel))

    def residuals_nm(self) -> np.ndarray:
        x = np.array([p.pixel for p in self.points])
        y = np.array([p.wavelength_nm for p in self.points])
        return np.polyval(self.coefficients, x) - y

    def key(self) -> tuple:
        return (tuple(np.round(self.coefficients, 12)), self.pixel_count)

    def to_dict(self) -> dict:
        return {"coefficients": [float(c) for c in self.coefficients], "degree": self.degree,
                "points": [vars(p) for p in self.points], "pixel_count": self.pixel_count,
                "rms_nm": self.rms_nm, "center_nm": self.center_nm, "source": self.source,
                "lamp": self.lamp}

    @classmethod
    def from_dict(cls, data: dict) -> "WavelengthCalibration":
        return cls(np.asarray(data["coefficients"], dtype=float), int(data["degree"]),
                   [CalibrationPoint(**p) for p in data.get("points", [])],
                   int(data["pixel_count"]), float(data.get("rms_nm", float("nan"))),
                   data.get("center_nm"), data.get("source", ""), data.get("lamp", ""))


def _centroid(signal: np.ndarray, nearest: int) -> float:
    lo, hi = max(0, nearest - 3), min(signal.size, nearest + 4)
    coords = np.arange(lo, hi, dtype=float)
    values = signal[lo:hi]
    weights = np.maximum(0, np.nan_to_num(values - np.nanmin(values), nan=0.0))
    return float(np.sum(coords * weights) / weights.sum()) if weights.sum() else float(nearest)


def locate_emission_peak(signal: np.ndarray, clicked_x: float, radius: int = 12,
                         method: str = "gaussian") -> PeakLocation:
    """Refine the emission line nearest to ``clicked_x`` to sub-pixel accuracy.

    The uncertainty is the formal 1-sigma value of the local model. It does
    not cover line identification, blends or instrument systematics. If the
    requested model is unreliable the result is an explicitly labelled
    centroid (``fallback=True``) - never a silently accepted bad fit.
    """
    if method not in PEAK_METHODS:
        raise ValueError("Unbekannte Methode zur Linienbestimmung.")
    signal = np.asarray(signal, dtype=float)
    if signal.ndim != 1 or signal.size < 5:
        raise ValueError("Es wird ein Spektrum mit mindestens fünf Punkten erwartet.")
    center = int(round(clicked_x))
    if not 0 <= center < signal.size:
        raise ValueError("Die gewählte Position liegt außerhalb des Spektrums.")
    a, b = max(0, center - radius), min(signal.size, center + radius + 1)
    window = signal[a:b]
    if not np.any(np.isfinite(window)):
        raise ValueError("Keine gültigen Werte in der Umgebung der Position.")
    cleaned = np.where(np.isfinite(window), window, np.nanmedian(window))
    smooth = gaussian_filter1d(cleaned, sigma=0.8)
    maxima, _ = find_peaks(smooth)
    nearest = a + int(maxima[np.argmin(np.abs(maxima + a - clicked_x))]) if maxima.size \
        else a + int(np.argmax(smooth))

    left, right = max(0, nearest - 7), min(signal.size, nearest + 8)
    xx = np.arange(left, right, dtype=float)
    yy = signal[left:right]
    valid = np.isfinite(yy)
    xx, yy = xx[valid], yy[valid]
    if xx.size < 7:
        raise ValueError("Zu wenige gültige Punkte zur Bestimmung des Linienzentrums.")
    baseline = float(np.median(np.r_[yy[:2], yy[-2:]]))
    amplitude = float(yy.max() - baseline)
    if amplitude <= 0:
        raise ValueError("Keine Emissionslinie an der gewählten Position.")

    if method == "centroid":
        return PeakLocation(_centroid(signal, nearest), None, None, "Schwerpunkt")

    if method == "quadratic":
        lo, hi = max(0, nearest - 3), min(signal.size, nearest + 4)
        px = np.arange(lo, hi, dtype=float)
        py = signal[lo:hi]
        mask = np.isfinite(py)
        px, py = px[mask], py[mask]
        if px.size >= 5:
            rel = px - float(nearest)
            coeff = np.polyfit(rel, py, 2)
            if np.isfinite(coeff[0]) and coeff[0] < 0:
                offset = -coeff[1] / (2 * coeff[0])
                rms = float(np.sqrt(np.mean((py - np.polyval(coeff, rel)) ** 2)) / amplitude)
                if np.isfinite(offset) and abs(offset) <= 2 and rms <= 0.30:
                    return PeakLocation(float(nearest + offset), None, None,
                                        "Lokale Parabel", rms)
        return PeakLocation(_centroid(signal, nearest), None, None,
                            "Schwerpunkt (Ersatz für Parabel)", fallback=True)

    def model(x, amp, mu, sigma, bg, slope):
        return bg + slope * (x - mu) + amp * np.exp(-0.5 * ((x - mu) / sigma) ** 2)

    try:
        popt, pcov = curve_fit(
            model, xx, yy, p0=(amplitude, float(nearest), 2.0, baseline, 0.0),
            bounds=((0.0, max(float(xx.min()), nearest - 2.5), 0.4, -np.inf, -np.inf),
                    (np.inf, min(float(xx.max()), nearest + 2.5), 10.0, np.inf, np.inf)),
            maxfev=5000)
        rms = float(np.sqrt(np.mean((model(xx, *popt) - yy) ** 2)) / max(popt[0], 1e-12))
        variance = float(pcov[1, 1])
        sigma_mu = float(np.sqrt(variance)) if np.isfinite(variance) and variance >= 0 else None
        if (np.isfinite(popt[1]) and np.isfinite(rms) and rms <= 0.25
                and sigma_mu is not None and sigma_mu <= 2.0 and 0.45 < popt[2] < 9.5):
            return PeakLocation(float(popt[1]), sigma_mu, float(popt[2]), "Gauß-Anpassung", rms)
    except (RuntimeError, ValueError, FloatingPointError):
        pass
    return PeakLocation(_centroid(signal, nearest), None, None,
                        "Schwerpunkt (Ersatz für Gauß)", fallback=True)


def fit_wavelength_calibration(points: Sequence[CalibrationPoint], pixel_count: int,
                               degree: int = 2, center_nm: Optional[float] = None,
                               source: str = "", lamp: str = "") -> WavelengthCalibration:
    """Least-squares polynomial pixel -> wavelength map (degree 1..3).

    The map must be strictly monotonic over the whole detector; a fit that
    folds over outside the reference lines is rejected.
    """
    if degree not in (1, 2, 3):
        raise ValueError("Der Polynomgrad muss 1, 2 oder 3 sein.")
    if len(points) < degree + 1:
        raise ValueError(f"Für Grad {degree} werden mindestens {degree + 1} Linien benötigt.")
    x = np.array([p.pixel for p in points], dtype=float)
    y = np.array([p.wavelength_nm for p in points], dtype=float)
    if not (np.isfinite(x).all() and np.isfinite(y).all()):
        raise ValueError("Kalibrierpunkte müssen endliche Werte haben.")
    if x.min() < 0 or x.max() >= pixel_count:
        raise ValueError("Eine Kalibrierlinie liegt außerhalb des Detektors.")
    if len(np.unique(x)) != len(x) or len(np.unique(y)) != len(y):
        raise ValueError("Pixel und Wellenlängen der Kalibrierpunkte müssen eindeutig sein.")
    steps = np.diff(y[np.argsort(x)])
    if not (np.all(steps > 0) or np.all(steps < 0)):
        raise ValueError("Die zugeordneten Wellenlängen sind nicht monoton im Pixel geordnet.")
    # Centre and scale pixels for a well-conditioned fit, then convert back.
    scale = pixel_count / 2.0
    poly = np.polynomial.Polynomial.fit(x, y, degree, domain=[0, 2 * scale])
    coeff = poly.convert().coef[::-1]
    coeff = np.r_[np.zeros(degree + 1 - coeff.size), coeff]
    full = np.polyval(coeff, np.arange(pixel_count, dtype=float))
    slopes = np.diff(full)
    if not (np.all(slopes > 0) or np.all(slopes < 0)):
        raise ValueError("Die Kalibrierkurve ist außerhalb der Linien nicht monoton. "
                         "Niedrigeren Grad wählen oder weitere Linien zuordnen.")
    rms = float(np.sqrt(np.mean((np.polyval(coeff, x) - y) ** 2)))
    return WavelengthCalibration(coeff, degree, sorted(points, key=lambda p: p.pixel),
                                 pixel_count, rms, center_nm, source, lamp)


@dataclass
class AutoCalibrationResult:
    calibration: WavelengthCalibration
    rejected: list[tuple[float, str]] = field(default_factory=list)  # (pixel, reason)
    detected_peaks: int = 0
    notes: list[str] = field(default_factory=list)


def detect_emission_lines(signal: np.ndarray, min_prominence_fraction: float = 0.004,
                          method: str = "gaussian") -> list[PeakLocation]:
    """Detect isolated emission lines and refine their centres."""
    signal = np.asarray(signal, dtype=float)
    finite = np.where(np.isfinite(signal), signal, np.nanmedian(signal))
    span = float(finite.max() - np.median(finite))
    noise = 1.4826 * float(np.median(np.abs(np.diff(finite)))) / np.sqrt(2)
    prominence = max(span * min_prominence_fraction, 8 * noise)
    indices, _ = find_peaks(finite, prominence=prominence, distance=4)
    lines: list[PeakLocation] = []
    for index in indices:
        try:
            location = locate_emission_peak(signal, float(index), radius=4, method=method)
        except ValueError:
            continue
        if not location.fallback:
            lines.append(location)
    return lines


def auto_calibrate(signal: np.ndarray, approx_wavelength: np.ndarray,
                   catalog: Sequence[float], degree: int = 3, tolerance_nm: float = 0.45,
                   center_nm: Optional[float] = None, source: str = "", lamp: str = ""
                   ) -> AutoCalibrationResult:
    """Assign catalogue lines to detected peaks and fit the calibration.

    ``approx_wavelength`` is a rough axis (e.g. the instrument axis of the
    ``.dat`` file). Step 1 finds the linear correction of that axis which
    matches the most lines; step 2 alternates polynomial fits and
    re-assignment so that regions where the rough axis is off by several
    nanometres are recovered. Catalogue lines closer together than the
    resolvable separation are not used (blends). The assignment must be
    reviewed by the user; residuals and rejected peaks are reported.
    """
    signal = np.asarray(signal, dtype=float)
    approx = np.asarray(approx_wavelength, dtype=float)
    if signal.shape != approx.shape:
        raise ValueError("Spektrum und Näherungsachse sind verschieden lang.")
    peaks = detect_emission_lines(signal)
    if len(peaks) < degree + 2:
        raise ValueError(f"Nur {len(peaks)} auswertbare Linien gefunden – "
                         "automatische Kalibrierung nicht möglich.")
    pixels = np.array([p.pixel for p in peaks])
    widths = np.array([p.width_px or 2.0 for p in peaks])
    dispersion = float(np.median(np.abs(np.diff(approx))))
    blend_nm = 1.5 * 2.355 * float(np.median(widths)) * dispersion
    lines = np.array(sorted(catalog), dtype=float)
    lo, hi = approx.min() - 15, approx.max() + 15
    lines = lines[(lines > lo) & (lines < hi)]
    if lines.size > 1:
        gaps = np.diff(lines)
        isolated = np.r_[True, gaps > blend_nm] & np.r_[gaps > blend_nm, True]
        lines = lines[isolated]
    if lines.size < degree + 2:
        raise ValueError("Zu wenige Kataloglinien im Spektralbereich.")
    rough = np.interp(pixels, np.arange(approx.size), approx)
    pivot = float(np.mean(approx))

    def match(predicted: np.ndarray, tol: float) -> tuple[np.ndarray, np.ndarray]:
        idx = np.clip(np.searchsorted(lines, predicted), 1, lines.size - 1)
        nearest = np.where(np.abs(lines[idx] - predicted) < np.abs(lines[idx - 1] - predicted),
                           idx, idx - 1)
        delta = predicted - lines[nearest]
        ok = np.abs(delta) <= tol
        # A catalogue line may be used only once: keep the closest peak.
        for line_index in np.unique(nearest[ok]):
            members = np.flatnonzero(ok & (nearest == line_index))
            if members.size > 1:
                keep = members[np.argmin(np.abs(delta[members]))]
                ok[members[members != keep]] = False
        return ok, nearest

    best = (-1, np.inf, 1.0, 0.0)
    for scale in np.arange(0.94, 1.0601, 0.002):
        base = pivot + scale * (rough - pivot)
        for offset in np.arange(-10.0, 10.01, 0.2):
            ok, nearest = match(base + offset, tolerance_nm)
            count = int(ok.sum())
            if count >= best[0]:
                err = float(np.abs(base[ok] + offset - lines[nearest[ok]]).sum()) if count else np.inf
                if count > best[0] or err < best[1]:
                    best = (count, err, float(scale), float(offset))
    if best[0] < degree + 2:
        raise ValueError("Linienmuster konnte dem Katalog nicht zugeordnet werden.")
    predicted = pivot + best[2] * (rough - pivot) + best[3]
    ok, nearest = match(predicted, tolerance_nm)
    for iteration in range(12):
        use_degree = min(degree, 2 if iteration == 0 else degree, int(ok.sum()) - 2)
        coeff = np.polyfit(pixels[ok], lines[nearest[ok]], max(1, use_degree))
        predicted = np.polyval(coeff, pixels)
        new_ok, new_nearest = match(predicted, tolerance_nm)
        if np.array_equal(new_ok, ok) and np.array_equal(new_nearest[ok], nearest[ok]) \
                and use_degree == degree:
            break
        ok, nearest = new_ok, new_nearest
    # Final outlier rejection: drop points beyond 4 robust sigma.
    residual = np.polyval(np.polyfit(pixels[ok], lines[nearest[ok]], degree), pixels) - lines[nearest]
    robust = 1.4826 * float(np.median(np.abs(residual[ok] - np.median(residual[ok]))))
    limit = max(4 * robust, 0.05)
    final = ok & (np.abs(residual) <= limit)
    points = [CalibrationPoint(float(pixels[i]), float(lines[nearest[i]]),
                               peaks[i].uncertainty_px, peaks[i].method)
              for i in np.flatnonzero(final)]
    calibration = fit_wavelength_calibration(points, signal.size, degree, center_nm, source, lamp)
    rejected = [(float(pixels[i]),
                 "Ausreißer" if ok[i] else "keine isolierte Kataloglinie in der Nähe")
                for i in np.flatnonzero(~final)]
    notes = [f"{len(points)} von {len(peaks)} erkannten Linien zugeordnet",
             f"Katalog: {lines.size} isolierte Linien (Abstand > {blend_nm:.2f} nm)"]
    return AutoCalibrationResult(calibration, rejected, len(peaks), notes)


def calibration_summary(calibration: Optional[WavelengthCalibration]) -> list[str]:
    """German text report with residual table and validity cautions."""
    if calibration is None:
        return ["Wellenlängenkalibrierung: keine eigene Kalibrierung – es wird die "
                "Geräteachse der DAT-Datei bzw. die Pixelachse verwendet."]
    residual = calibration.residuals_nm()
    lines = [
        f"Wellenlängenkalibrierung: Polynom {calibration.degree}. Grades, "
        f"{len(calibration.points)} Linien" + (f" ({calibration.lamp})" if calibration.lamp else ""),
        f"RMS-Abweichung: {calibration.rms_nm:.4f} nm",
        f"Größte Abweichung: {np.max(np.abs(residual)):.4f} nm",
        f"Bereich: {calibration.wavelength_at(0):.2f} … "
        f"{calibration.wavelength_at(calibration.pixel_count - 1):.2f} nm (Luftwellenlängen)",
        "     Pixel   Referenz (nm)   Anpassung (nm)   Abweichung (nm)",
    ]
    for point, delta in zip(calibration.points, residual):
        lines.append(f"{point.pixel:10.2f} {point.wavelength_nm:15.4f} "
                     f"{point.wavelength_nm + delta:16.4f} {delta:17.4f}")
    if len(calibration.points) <= calibration.degree + 1:
        lines.append("ACHTUNG: keine überzähligen Linien – die Abweichungen sagen nichts "
                     "über die Genauigkeit aus.")
    x = np.array([p.pixel for p in calibration.points])
    edge = calibration.pixel_count - 1
    if x.min() > 0.15 * edge or x.max() < 0.85 * edge:
        lines.append("ACHTUNG: Die Linien decken den Detektor nicht ab; außerhalb wird "
                     "extrapoliert.")
    return lines


def read_reference_line_csv(path: str | Path) -> list[float]:
    """Read wavelengths from a CSV with a ``NIST (A)`` (angstrom) or
    ``wavelength_nm`` column. Rows without a value are ignored."""
    wavelengths: list[float] = []
    with Path(path).open("r", newline="", encoding="utf-8-sig") as stream:
        reader = csv.DictReader(stream)
        fields = reader.fieldnames or []
        if "NIST (A)" in fields:
            column, factor = "NIST (A)", 0.1
        elif "wavelength_nm" in fields:
            column, factor = "wavelength_nm", 1.0
        else:
            raise ValueError("Die CSV-Datei benötigt eine Spalte „NIST (A)“ oder „wavelength_nm“.")
        for row in reader:
            text = (row.get(column) or "").strip().replace(",", ".")
            if text:
                value = float(text) * factor
                if not np.isfinite(value) or value <= 0:
                    raise ValueError("Die CSV-Datei enthält eine ungültige Wellenlänge.")
                wavelengths.append(value)
    if not wavelengths:
        raise ValueError("Die CSV-Datei enthält keine Linien.")
    return sorted(set(wavelengths))
