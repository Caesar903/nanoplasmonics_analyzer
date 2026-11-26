"""Shared application state and change notifications for the pages."""
from __future__ import annotations

from typing import Optional

from ..core.labels import KIND_LABELS, POLARIZATION_LABELS, format_exposure, format_number
from ..core.models import Kind, Measurement
from ..core.peaks import FitResult
from ..core.pipeline import Result
from ..core.plotting import Annotation, Curve, CurveStyle
from ..core.project import Project
from ..core.session import Session
from ..core.settings import AppSettings
from .qt import QtCore, Signal


class Context(QtCore.QObject):
    """Owns the session; pages listen to the signals and refresh lazily."""

    measurements_changed = Signal()   # files or metadata changed
    numerics_changed = Signal()       # anything that changes computed spectra
    pipeline_changed = Signal()       # active pipeline or its steps
    fits_changed = Signal()
    figure_changed = Signal()         # curves sent to the figure page
    project_replaced = Signal()
    status = Signal(str)

    def __init__(self, settings: AppSettings) -> None:
        super().__init__()
        self.settings = settings
        self.session = Session(frame_cache_mb=settings.frame_cache_mb)
        self.fits: dict[str, FitResult] = {}
        self.figure_curves: list[Curve] = []
        self.figure_annotations: list[Annotation] = []
        self.selection: list[str] = []
        self.dirty = False
        for signal in (self.measurements_changed, self.numerics_changed,
                       self.pipeline_changed, self.fits_changed, self.figure_changed):
            signal.connect(self._mark_dirty)

    def _mark_dirty(self) -> None:
        self.dirty = True

    @property
    def project(self) -> Project:
        return self.session.project

    def replace_project(self, project: Optional[Project]) -> None:
        self.session = Session(project, self.settings.frame_cache_mb)
        self.session.project.user_pipelines = self._merge_library(
            self.session.project.user_pipelines)
        self.fits.clear()
        self.figure_curves = []
        self.figure_annotations = [Annotation.from_dict(a) for a in
                                   self.project.plot.get("annotations", [])]
        self.selection = []
        self.project_replaced.emit()
        self.dirty = False

    def _merge_library(self, own: list) -> list:
        keys = {p.key for p in own}
        return own + [p for p in self.settings.library() if p.key not in keys]

    # ------------------------------------------------------------ helpers
    def label(self, mid: str) -> str:
        m = self.project.measurements.get(mid)
        return m.describe() if m else mid

    def short_label(self, m: Measurement) -> str:
        """Label for narrow lists: dimensions and polarisation only; details
        that distinguish otherwise equal entries are kept."""
        if m.kind is not Kind.SAMPLE or m.width_nm is None or m.length_nm is None:
            return m.describe()
        text = (f"{format_number(m.width_nm)} × {format_number(m.length_nm)} nm · "
                f"{POLARIZATION_LABELS[m.polarization]}")
        twins = [o for o in self.project.of_kind(Kind.SAMPLE)
                 if (o.width_nm, o.length_nm, o.polarization) ==
                 (m.width_nm, m.length_nm, m.polarization)]
        return m.describe() if len(twins) > 1 else text

    def curve_meta(self, m: Measurement, pipeline_name: str = "") -> dict[str, str]:
        dims = ""
        if m.width_nm is not None and m.length_nm is not None:
            dims = f"{format_number(m.width_nm)} × {format_number(m.length_nm)} nm"
        elif m.kind is not Kind.SAMPLE:
            dims = KIND_LABELS[m.kind] + (f" {m.variant.replace('_', ' ')}" if m.variant else "")
        return {
            "name": m.name, "sample": m.sample_id, "dims": dims or m.sample_id,
            "width": format_number(m.width_nm), "length": format_number(m.length_nm),
            "pol": POLARIZATION_LABELS[m.polarization].replace("–", ""),
            "exposure": format_exposure(m.exposure_s) if m.exposure_s else "",
            "kind": KIND_LABELS[m.kind], "pipeline": pipeline_name,
            "number": "" if m.number is None else str(m.number)}

    def curve(self, mid: str, result: Result, key: Optional[str] = None) -> Curve:
        s = result.spectrum
        m = self.session.measurement(mid)
        return Curve(key or mid, s.x, s.y, s.sigma, CurveStyle(),
                     self.curve_meta(m, result.pipeline.name), unit=s.unit,
                     quantity=s.quantity, x_unit=s.x_unit)

    def fit_curves(self, key: str, fit: FitResult, with_components: bool = True) -> list[Curve]:
        """Overlay curves (fit, components, baseline, residual) for a data curve."""
        out = [Curve(f"{key}#fit", fit.x, fit.fit, role="fit", parent=key)]
        if with_components and len(fit.peaks) > 1:
            for index, part in enumerate(fit.components, 1):
                out.append(Curve(f"{key}#c{index}", fit.x, part + fit.baseline_curve,
                                 role="component", parent=key))
        if fit.baseline != "none":
            out.append(Curve(f"{key}#base", fit.x, fit.baseline_curve, role="baseline",
                             parent=key))
        out.append(Curve(f"{key}#res", fit.x, fit.residuals, role="residual", parent=key))
        return out

    # ---------------------------------------------------------------- fits
    def peak_config(self) -> dict:
        from ..core.fields import defaults
        from ..core.forms import PEAK_FIELDS
        config = defaults(PEAK_FIELDS)
        config.update(self.project.peak_config)
        return config

    def auto_fit(self, mid: str, suggest_window: bool = False) -> FitResult:
        """Single-peak fit with automatic start values for one measurement."""
        from ..core import peaks
        config = self.peak_config()
        s = self.session.compute(mid).spectrum
        window = self.project.fit_windows.get(mid)
        if window is None:
            window = peaks.suggest_window(s.x, s.y) if suggest_window else (
                config["window_min"], config["window_max"])
        sigma = s.sigma if config["use_sigma"] else None
        fit = peaks.quick_fit(s.x, s.y, window, config["model"], config["baseline"],
                              config["axis"], sigma)
        self.fits[mid] = fit
        self.project.fits[mid] = fit.to_dict()
        self.project.fit_windows[mid] = (float(window[0]), float(window[1]))
        return fit

    def send_to_figure(self, curves: list[Curve], replace: bool = False) -> None:
        if replace:
            self.figure_curves = []
        existing = {c.key for c in self.figure_curves}
        for c in curves:
            if c.key in existing:
                self.figure_curves = [c if old.key == c.key else old
                                      for old in self.figure_curves]
            else:
                self.figure_curves.append(c)
        self.figure_changed.emit()
        self.status.emit(f"{len(curves)} Kurve(n) in das Diagramm übernommen.")
