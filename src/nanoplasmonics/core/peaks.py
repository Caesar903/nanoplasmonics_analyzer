"""Peak detection and multi-peak fitting with explicit quality reporting."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Optional, Sequence

import numpy as np
from scipy.optimize import least_squares
from scipy.signal import find_peaks, peak_widths, savgol_filter
from scipy.special import voigt_profile

HC_EV_NM = 1239.841984  # photon energy (eV) * wavelength (nm)

MODELS = {"lorentz": "Lorentz", "gauss": "Gauß", "pseudo_voigt": "Pseudo-Voigt",
          "voigt": "Voigt"}
BASELINES = {"none": "keine", "constant": "konstant", "linear": "linear",
             "quadratic": "quadratisch"}
AXES = {"wavelength": "Wellenlänge (nm)", "energy": "Photonenenergie (eV)"}
_BASELINE_DEGREE = {"none": -1, "constant": 0, "linear": 1, "quadratic": 2}
_GAUSS_K = 4.0 * np.log(2.0)


def lorentz(x: np.ndarray, amplitude: float, center: float, fwhm: float) -> np.ndarray:
    half = fwhm / 2.0
    return amplitude * half * half / ((x - center) ** 2 + half * half)


def gauss(x: np.ndarray, amplitude: float, center: float, fwhm: float) -> np.ndarray:
    return amplitude * np.exp(-_GAUSS_K * ((x - center) / fwhm) ** 2)


def pseudo_voigt(x: np.ndarray, amplitude: float, center: float, fwhm: float,
                 eta: float) -> np.ndarray:
    """eta = Lorentzian fraction (0 = Gaussian, 1 = Lorentzian), common FWHM."""
    return eta * lorentz(x, amplitude, center, fwhm) + (1 - eta) * gauss(x, amplitude, center, fwhm)


def voigt(x: np.ndarray, amplitude: float, center: float, fwhm_gauss: float,
          fwhm_lorentz: float) -> np.ndarray:
    """Voigt profile normalised to peak height ``amplitude``."""
    sigma = fwhm_gauss / (2.0 * np.sqrt(2.0 * np.log(2.0)))
    gamma = fwhm_lorentz / 2.0
    return amplitude * voigt_profile(x - center, sigma, gamma) / voigt_profile(0.0, sigma, gamma)


def voigt_fwhm(fwhm_gauss: float, fwhm_lorentz: float) -> float:
    """Olivero-Longbottom approximation (accuracy about 0.02 %)."""
    return 0.5346 * fwhm_lorentz + np.sqrt(0.2166 * fwhm_lorentz ** 2 + fwhm_gauss ** 2)


@dataclass
class PeakGuess:
    """Start values and optional limits for one peak (fit-axis units)."""

    center: float
    amplitude: float
    fwhm: float
    model: str = "lorentz"
    center_min: Optional[float] = None
    center_max: Optional[float] = None
    fwhm_min: Optional[float] = None
    fwhm_max: Optional[float] = None
    fix_center: bool = False


@dataclass
class DetectedPeak:
    center: float
    height: float
    prominence: float
    fwhm: float


@dataclass
class PeakResult:
    model: str
    center: float
    center_err: Optional[float]
    amplitude: float
    amplitude_err: Optional[float]
    fwhm: float
    fwhm_err: Optional[float]
    area: float
    center_nm: float
    center_nm_err: Optional[float]
    fwhm_nm: float
    extra: dict[str, float] = field(default_factory=dict)


@dataclass
class FitResult:
    success: bool
    message: str
    axis: str                       # "wavelength" | "energy"
    baseline: str
    window: tuple[float, float]     # always in nm
    peaks: list[PeakResult]
    baseline_coefficients: list[float]
    r_squared: float
    rmse: float
    reduced_chi2: Optional[float]   # only if data uncertainties were supplied
    n_points: int
    n_parameters: int
    warnings: list[str]
    x: np.ndarray                   # nm, ascending (data used)
    y: np.ndarray
    fit: np.ndarray
    residuals: np.ndarray
    components: list[np.ndarray]
    baseline_curve: np.ndarray
    uncertainties_scaled: bool = True
    #: remarks that qualify the result without making it unreliable
    notes: list[str] = field(default_factory=list)

    @property
    def reliable(self) -> bool:
        return self.success and not self.warnings

    def to_dict(self) -> dict:
        """JSON-friendly summary (curves are recomputed, not stored)."""
        return {"success": self.success, "message": self.message, "axis": self.axis,
                "baseline": self.baseline, "window": list(self.window),
                "peaks": [asdict(p) for p in self.peaks],
                "baseline_coefficients": list(self.baseline_coefficients),
                "r_squared": self.r_squared, "rmse": self.rmse,
                "reduced_chi2": self.reduced_chi2, "n_points": self.n_points,
                "n_parameters": self.n_parameters, "warnings": list(self.warnings),
                "notes": list(self.notes)}


def detect_peaks(x: np.ndarray, y: np.ndarray, min_prominence: float = 0.1,
                 min_distance_nm: float = 10.0, smooth_points: int = 31,
                 max_peaks: int = 8) -> list[DetectedPeak]:
    """Find maxima whose prominence exceeds ``min_prominence`` times the data
    range. Detection runs on a Savitzky-Golay smoothed copy; the reported
    heights are taken from that copy, too, and serve as start values only."""
    x, y = np.asarray(x, dtype=float), np.asarray(y, dtype=float)
    mask = np.isfinite(x) & np.isfinite(y)
    x, y = x[mask], y[mask]
    if x.size < 7:
        return []
    order = np.argsort(x)
    x, y = x[order], y[order]
    window = min(smooth_points | 1, (x.size // 2) * 2 - 1)
    smooth = savgol_filter(y, window, 2) if window >= 5 else y
    span = float(np.ptp(smooth))
    if span <= 0:
        return []
    step = float(np.median(np.diff(x)))
    indices, props = find_peaks(smooth, prominence=min_prominence * span,
                                distance=max(1, int(round(min_distance_nm / step))))
    if indices.size == 0:
        return []
    widths = peak_widths(smooth, indices, rel_height=0.5)[0] * step
    found = [DetectedPeak(float(x[i]), float(smooth[i]), float(p), float(w))
             for i, p, w in zip(indices, props["prominences"], widths)]
    found.sort(key=lambda p: p.prominence, reverse=True)
    return sorted(found[:max_peaks], key=lambda p: p.center)


def guesses_from_detection(peaks: Sequence[DetectedPeak], model: str = "lorentz"
                           ) -> list[PeakGuess]:
    return [PeakGuess(p.center, p.prominence, max(p.fwhm, 1e-3), model) for p in peaks]


def _param_layout(guesses: Sequence[PeakGuess]) -> list[tuple[str, int, int]]:
    """(model, first parameter index, parameter count) per peak."""
    layout, index = [], 0
    for g in guesses:
        count = 4 if g.model in ("pseudo_voigt", "voigt") else 3
        layout.append((g.model, index, count))
        index += count
    return layout


def _evaluate_peak(model: str, x: np.ndarray, p: np.ndarray) -> np.ndarray:
    if model == "lorentz":
        return lorentz(x, *p)
    if model == "gauss":
        return gauss(x, *p)
    if model == "pseudo_voigt":
        return pseudo_voigt(x, *p)
    if model == "voigt":
        return voigt(x, *p)
    raise ValueError(f"Unbekanntes Profil: {model}")


def fit_peaks(x_nm: np.ndarray, y: np.ndarray, guesses: Sequence[PeakGuess],
              window: Optional[tuple[float, float]] = None, baseline: str = "constant",
              axis: str = "wavelength", sigma: Optional[np.ndarray] = None) -> FitResult:
    """Least-squares fit of one or more peaks plus a polynomial baseline.

    ``guesses`` are given in the fit axis unit (nm, or eV for
    ``axis="energy"``). Parameter uncertainties are the usual asymptotic
    standard errors from the Jacobian. Without data uncertainties they are
    scaled by the residual scatter, which assumes independent, equally noisy
    points; they are *formal* errors and omit systematic effects (choice of
    window, baseline and model, calibration). A fit is never silently
    replaced: problems are listed in ``warnings``.
    """
    if model_errors := [g.model for g in guesses if g.model not in MODELS]:
        raise ValueError(f"Unbekanntes Profil: {model_errors[0]}")
    if baseline not in BASELINES or axis not in AXES:
        raise ValueError("Unbekannte Basislinie oder Achse.")
    if not guesses:
        raise ValueError("Es wurde kein Peak für die Anpassung festgelegt.")
    x_nm, y = np.asarray(x_nm, dtype=float), np.asarray(y, dtype=float)
    mask = np.isfinite(x_nm) & np.isfinite(y)
    if sigma is not None:
        sigma = np.asarray(sigma, dtype=float)
        mask &= np.isfinite(sigma) & (sigma > 0)
    if window is not None:
        lo, hi = sorted(window)
        mask &= (x_nm >= lo) & (x_nm <= hi)
    xs, ys = x_nm[mask], y[mask]
    ss = sigma[mask] if sigma is not None else None
    order = np.argsort(xs)
    xs, ys = xs[order], ys[order]
    ss = ss[order] if ss is not None else None
    layout = _param_layout(guesses)
    degree = _BASELINE_DEGREE[baseline]
    n_params = sum(c for _, _, c in layout) + degree + 1
    if xs.size < max(8, n_params + 2):
        raise ValueError(f"Zu wenige gültige Punkte im Anpassungsbereich ({xs.size}) für "
                         f"{n_params} Parameter.")
    window_nm = (float(xs[0]), float(xs[-1]))
    xf = HC_EV_NM / xs if axis == "energy" else xs
    x_lo, x_hi = float(xf.min()), float(xf.max())
    span = x_hi - x_lo
    step = float(np.median(np.abs(np.diff(xf))))
    y_span = float(np.ptp(ys)) or 1.0
    mid = 0.5 * (x_lo + x_hi)

    p0: list[float] = []
    lower: list[float] = []
    upper: list[float] = []
    for g in guesses:
        c_lo = g.center_min if g.center_min is not None else x_lo
        c_hi = g.center_max if g.center_max is not None else x_hi
        if g.fix_center:
            c_lo, c_hi = g.center - 1e-9 * max(1.0, abs(g.center)), g.center + 1e-9 * max(1.0, abs(g.center))
        if not c_lo < c_hi:
            raise ValueError("Die Grenzen der Peaklage sind vertauscht.")
        w_lo = g.fwhm_min if g.fwhm_min is not None else 2 * step
        w_hi = g.fwhm_max if g.fwhm_max is not None else 4 * span
        center = float(np.clip(g.center, c_lo, c_hi))
        fwhm = float(np.clip(g.fwhm, w_lo * 1.001, w_hi * 0.999))
        amplitude = g.amplitude if g.amplitude > 0 else y_span
        if g.model == "voigt":
            p0 += [amplitude, center, fwhm / 2, fwhm / 2]
            lower += [0.0, c_lo, step * 1e-3, step * 1e-3]
            upper += [np.inf, c_hi, w_hi, w_hi]
        else:
            p0 += [amplitude, center, fwhm]
            lower += [0.0, c_lo, w_lo]
            upper += [np.inf, c_hi, w_hi]
            if g.model == "pseudo_voigt":
                p0.append(0.5)
                lower.append(0.0)
                upper.append(1.0)
    if degree >= 0:
        level = float(np.percentile(ys, 10))
        p0 += [level] + [0.0] * degree
        lower += [-np.inf] * (degree + 1)
        upper += [np.inf] * (degree + 1)
    n_peak = len(p0) - (degree + 1)
    scale = (xf - mid) / (span / 2 if span > 0 else 1.0)   # baseline abscissa in [-1, 1]

    def baseline_curve(p: np.ndarray) -> np.ndarray:
        if degree < 0:
            return np.zeros_like(xf)
        return np.polynomial.polynomial.polyval(scale, p[n_peak:])

    def components(p: np.ndarray) -> list[np.ndarray]:
        return [_evaluate_peak(model, xf, p[i:i + c]) for model, i, c in layout]

    weights = 1.0 / ss if ss is not None else 1.0

    def residual(p: np.ndarray) -> np.ndarray:
        return (baseline_curve(p) + np.sum(components(p), axis=0) - ys) * weights

    p0_arr = np.array(p0)
    scales = np.maximum(np.abs(p0_arr), 1e-3 * y_span)
    try:
        solution = least_squares(residual, p0_arr, bounds=(lower, upper), x_scale=scales,
                                 max_nfev=4000)
    except (ValueError, FloatingPointError) as exc:
        raise ValueError(f"Die Anpassung konnte nicht gestartet werden: {exc}") from exc
    p = solution.x
    parts = components(p)
    base = baseline_curve(p)
    fit = base + np.sum(parts, axis=0)
    res = ys - fit
    dof = xs.size - p.size
    ss_res = float(np.sum(res ** 2))
    ss_tot = float(np.sum((ys - ys.mean()) ** 2))
    r2 = 1.0 - ss_res / ss_tot if ss_tot > 0 else float("nan")
    rmse = float(np.sqrt(ss_res / xs.size))
    chi2 = float(np.sum((res * weights) ** 2))
    reduced = chi2 / dof if (ss is not None and dof > 0) else None
    warnings: list[str] = []
    notes: list[str] = []
    if not solution.success:
        warnings.append(f"Der Optimierer hat nicht konvergiert ({solution.message}).")

    errors: Optional[np.ndarray] = None
    scaled = ss is None
    if dof > 0:
        jac = solution.jac
        try:
            _, singular, vt = np.linalg.svd(jac, full_matrices=False)
            threshold = np.finfo(float).eps * max(jac.shape) * singular[0]
            if np.any(singular <= threshold):
                raise np.linalg.LinAlgError
            cov = (vt.T / singular ** 2) @ vt
            if scaled:
                cov = cov * (chi2 / dof)
            errors = np.sqrt(np.clip(np.diag(cov), 0, None))
        except (np.linalg.LinAlgError, ValueError):
            warnings.append("Die Parameter sind nicht eindeutig bestimmt (singuläre "
                            "Kovarianzmatrix); es werden keine Unsicherheiten angegeben.")
    else:
        warnings.append("Keine Freiheitsgrade: Unsicherheiten sind nicht bestimmbar.")

    def err(index: int) -> Optional[float]:
        if errors is None or not np.isfinite(errors[index]):
            return None
        return float(errors[index])

    results: list[PeakResult] = []
    tol = 1e-6
    for number, ((model, i, count), guess) in enumerate(zip(layout, guesses), 1):
        amplitude, center = float(p[i]), float(p[i + 1])
        extra: dict[str, float] = {}
        if model == "voigt":
            fg, fl = float(p[i + 2]), float(p[i + 3])
            fwhm = float(voigt_fwhm(fg, fl))
            fwhm_err = None
            if errors is not None:
                d_l = 0.5346 + 0.2166 * fl / np.sqrt(0.2166 * fl ** 2 + fg ** 2)
                d_g = fg / np.sqrt(0.2166 * fl ** 2 + fg ** 2)
                fwhm_err = float(np.hypot(d_g * errors[i + 2], d_l * errors[i + 3]))
            extra = {"fwhm_gauss": fg, "fwhm_lorentz": fl}
        else:
            fwhm, fwhm_err = float(p[i + 2]), err(i + 2)
            if model == "pseudo_voigt":
                extra = {"eta": float(p[i + 3])}
                if p[i + 3] < 0.02 or p[i + 3] > 0.98:
                    notes.append(f"Peak {number}: Der Lorentz-Anteil η liegt an der Grenze "
                                    f"({p[i + 3]:.2f}); ein reines Profil genügt.")
        dense = np.linspace(center - 40 * fwhm, center + 40 * fwhm, 8001)
        area = float(np.trapezoid(_evaluate_peak(model, dense, p[i:i + count]), dense))
        if axis == "energy":
            center_nm = HC_EV_NM / center
            center_nm_err = None if err(i + 1) is None else center_nm * err(i + 1) / center
            fwhm_nm = HC_EV_NM / (center - fwhm / 2) - HC_EV_NM / (center + fwhm / 2) \
                if center > fwhm / 2 else float("nan")
        else:
            center_nm, center_nm_err, fwhm_nm = center, err(i + 1), fwhm
        results.append(PeakResult(model, center, err(i + 1), amplitude, err(i), fwhm, fwhm_err,
                                  area, float(center_nm), center_nm_err, float(fwhm_nm), extra))
        c_lo, c_hi = lower[i + 1], upper[i + 1]
        if not guess.fix_center and (center - c_lo < tol * span or c_hi - center < tol * span):
            warnings.append(f"Peak {number}: Das Zentrum liegt an der Grenze des erlaubten "
                            "Bereichs – das Maximum liegt vermutlich außerhalb des Fensters.")
        elif not guess.fix_center and (center - x_lo < 0.5 * fwhm or x_hi - center < 0.5 * fwhm):
            warnings.append(f"Peak {number}: Weniger als eine halbe Halbwertsbreite des Peaks "
                            "liegt im Fenster; Lage und Breite sind schlecht bestimmt.")
        if fwhm > span:
            warnings.append(f"Peak {number}: Die Halbwertsbreite ({fwhm:.4g}) ist größer als "
                            "das Anpassungsfenster.")
        if fwhm <= (lower[i + 2] * 1.01 if model != "voigt" else 2 * step):
            warnings.append(f"Peak {number}: Die Halbwertsbreite liegt an der unteren Grenze "
                            "(Auflösung des Gitters).")
        if amplitude < 2 * rmse:
            warnings.append(f"Peak {number}: Die Amplitude ist kleiner als das Doppelte der "
                            "Reststreuung – der Peak ist nicht signifikant.")
        relative = err(i + 1)
        if relative is not None and relative > 0.25 * fwhm:
            warnings.append(f"Peak {number}: Die Unsicherheit der Lage übersteigt ein Viertel "
                            "der Halbwertsbreite.")
    if np.isfinite(r2) and r2 < 0.9:
        warnings.append(f"Geringe Anpassungsgüte (R² = {r2:.3f}); das Modell beschreibt die "
                        "Daten nicht gut.")
    if res.size > 10:
        signs = np.sign(res[res != 0])
        runs = 1 + int(np.count_nonzero(np.diff(signs)))
        if runs < 0.2 * signs.size and ss is None and r2 < 0.995:
            notes.append("Die Residuen sind stark korreliert (systematische Abweichung "
                            "zwischen Modell und Daten); die formalen Unsicherheiten sind "
                            "dann zu klein.")
    message = "Anpassung erfolgreich" if solution.success else "Anpassung nicht konvergiert"
    return FitResult(bool(solution.success), message, axis, baseline, window_nm, results,
                     [float(v) for v in p[n_peak:]], float(r2), rmse, reduced, int(xs.size),
                     int(p.size), list(dict.fromkeys(warnings)), xs, ys, fit, res, parts, base,
                     scaled, notes)


def suggest_window(x: np.ndarray, y: np.ndarray, min_half_width_nm: float = 45.0,
                   widths: float = 1.25) -> tuple[float, float]:
    """Window around the strongest broad maximum (a proposal to be confirmed).

    The half-maximum width of the smoothed spectrum is estimated and the
    window is set to ``widths`` times that width on either side (at least
    ``min_half_width_nm``), clipped to the data. A fixed narrow window would
    cut broad plasmon resonances and make width and baseline ambiguous.
    """
    x, y = np.asarray(x, dtype=float), np.asarray(y, dtype=float)
    good = np.isfinite(x) & np.isfinite(y)
    if good.sum() < 15:
        return float(np.nanmin(x)), float(np.nanmax(x))
    xs, ys = x[good], y[good]
    order = np.argsort(xs)
    xs, ys = xs[order], ys[order]
    size = min(41, max(3, (xs.size // 60) * 2 + 1))
    pad = size // 2
    smooth = np.convolve(np.pad(ys, pad, mode="edge"), np.ones(size) / size, mode="valid")
    top = int(np.argmax(smooth))
    center = float(xs[top])
    half = float(np.percentile(smooth, 5)) + 0.5 * (smooth[top] - float(np.percentile(smooth, 5)))
    left = top
    while left > 0 and smooth[left] > half:
        left -= 1
    right = top
    while right < xs.size - 1 and smooth[right] > half:
        right += 1
    fwhm = float(xs[right] - xs[left])
    reach = max(min_half_width_nm, widths * fwhm)
    lo, hi = max(float(xs[0]), center - reach), min(float(xs[-1]), center + reach)
    if hi - lo < 15:
        lo, hi = float(xs[0]), float(xs[-1])
    return lo, hi


def quick_fit(x: np.ndarray, y: np.ndarray, window: tuple[float, float],
              model: str = "lorentz", baseline: str = "constant", axis: str = "wavelength",
              sigma: Optional[np.ndarray] = None) -> FitResult:
    """Single-peak fit with automatic start values inside ``window``."""
    x, y = np.asarray(x, dtype=float), np.asarray(y, dtype=float)
    lo, hi = sorted(window)
    mask = np.isfinite(x) & np.isfinite(y) & (x >= lo) & (x <= hi)
    if mask.sum() < 8:
        raise ValueError("Im Anpassungsfenster liegen weniger als acht gültige Punkte.")
    xs, ys = x[mask], y[mask]
    level = float(np.percentile(ys, 10))
    amplitude = float(ys.max() - level)
    if amplitude <= 0:
        raise ValueError("Im Anpassungsfenster ist kein positiver Peak vorhanden.")
    size = max(3, (xs.size // 40) * 2 + 1)
    smooth = np.convolve(ys, np.ones(size) / size, mode="same")
    center = float(xs[np.argmax(smooth)])
    above = xs[smooth >= level + 0.5 * (smooth.max() - level)]
    fwhm = float(max(np.ptp(above), (hi - lo) / 20)) if above.size > 1 else (hi - lo) / 4
    if axis == "energy":
        e_center = HC_EV_NM / center
        fwhm = abs(HC_EV_NM / (center - fwhm / 2) - HC_EV_NM / (center + fwhm / 2))
        center = e_center
    return fit_peaks(x, y, [PeakGuess(center, amplitude, fwhm, model)], (lo, hi), baseline,
                     axis, sigma)
