"""Two-dimensional diagnostic views of a camera frame.

The views visualise what the one-dimensional correction does; they are not
calibrated spatial maps. Reference *spectra* (ROI means) are applied column
by column, because reference ROIs may differ from the sample ROI. Averaging
a view over the sample ROI reproduces the corresponding 1-D quantity.
"""
from __future__ import annotations


import numpy as np

from .geometry import rectify_image
from .models import Kind
from .pipeline import PipelineError
from .session import Session

STAGES = [("original", "Originalbild (Zählwerte)"),
          ("geometry", "Geometrisch entzerrt"),
          ("dark", "Dunkelsignal abgezogen"),
          ("background", "Dunkel und Untergrund abgezogen"),
          ("white", "Auf Weißlicht normiert (dimensionslos)")]


def stage_image(session: Session, mid: str, stage: str) -> tuple[np.ndarray, str, list[str]]:
    """Return (image, unit, notes) for a processing stage of one frame."""
    m = session.measurement(mid)
    frame = session.provider.frame(m)
    notes: list[str] = []
    if stage == "original":
        return frame.counts, "Zählwerte", notes
    image = rectify_image(frame.counts, session.project.geometry)
    if stage == "geometry":
        if not session.project.geometry.active:
            notes.append("Keine geometrische Entzerrung aktiv.")
        return image, "Zählwerte", notes
    needed = {"dark": {"D_S"}, "background": {"D_S", "B", "D_B"},
              "white": {"D_S", "B", "D_B", "W", "D_W"}}.get(stage)
    if needed is None:
        raise ValueError(f"Unbekannte Stufe: {stage}")
    if m.kind is not Kind.SAMPLE:
        needed &= {"D_S"}
        if stage != "dark":
            notes.append("Untergrund- und Weißlichtkorrektur gelten nur für Probenmessungen.")
    inputs = session.inputs(mid, needed)
    missing = [name for name in needed if name not in inputs.arrays]
    if missing:
        raise PipelineError("Für diese Ansicht fehlen: " + ", ".join(
            inputs.unavailable.get(name, name) for name in missing))
    a, t = inputs.arrays, inputs.exposures
    result = image - a["D_S"][None, :]
    unit = "Zählwerte"
    if "B" in needed:
        scale = t["S"] / t["B"]
        result = result - (a["B"] - a["D_B"])[None, :] * scale
        if abs(scale - 1) > 1e-9:
            notes.append(f"Untergrund mit Faktor t_S/t_B = {scale:g} skaliert.")
    if "W" in needed:
        lamp = (a["W"] - a["D_W"]) / t["W"]
        with np.errstate(divide="ignore", invalid="ignore"):
            result = np.where(lamp[None, :] > 0, (result / t["S"]) / lamp[None, :], np.nan)
        unit = "dimensionslos"
    notes.extend(inputs.warnings)
    return result, unit, notes


def display_limits(image: np.ndarray, low: float = 0.5, high: float = 99.8
                   ) -> tuple[float, float]:
    """Robust grey-scale limits (percentiles of a subsampled image)."""
    sample = image[::4, ::4]
    finite = sample[np.isfinite(sample)] if sample.dtype.kind == "f" else sample.ravel()
    if finite.size == 0:
        return 0.0, 1.0
    lo, hi = np.percentile(finite, [low, high])
    if hi <= lo:
        hi = lo + 1.0
    return float(lo), float(hi)
