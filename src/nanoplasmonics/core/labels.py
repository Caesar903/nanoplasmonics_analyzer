"""German display texts for enumerations and measurement metadata."""
from __future__ import annotations

from typing import Optional

from .models import Kind, Measurement, Polarization

KIND_LABELS: dict[Kind, str] = {
    Kind.SAMPLE: "Probe",
    Kind.BACKGROUND: "Untergrund",
    Kind.WHITE: "Weißlicht",
    Kind.DARK: "Dunkelmessung",
    Kind.CALIBRATION: "Kalibrierlampe",
    Kind.OVERVIEW: "Übersichtsbild",
    Kind.SCREENSHOT: "Bildschirmfoto",
    Kind.UNKNOWN: "Unbekannt",
}

POLARIZATION_LABELS: dict[Polarization, str] = {
    Polarization.PARALLEL: "parallel",
    Polarization.PERPENDICULAR: "senkrecht",
    Polarization.UNPOLARIZED: "unpolarisiert",
    Polarization.UNKNOWN: "–",
}

FIELD_LABELS: dict[str, str] = {
    "name": "Datei",
    "kind": "Messtyp",
    "sample_id": "Probe",
    "width_nm": "Breite (nm)",
    "length_nm": "Länge (nm)",
    "polarization": "Polarisation",
    "exposure_s": "Belichtung (s)",
    "center_nm": "Zentral-λ (nm)",
    "position": "Position",
    "number": "Nr.",
    "variant": "Variante",
    "lamp": "Lampe",
    "folder": "Ordner",
    "source": "Daten",
    "issues": "Hinweise",
}


def format_number(value: Optional[float], digits: int = 6) -> str:
    """Format a number with a decimal comma; empty string for None."""
    if value is None:
        return ""
    text = f"{value:.{digits}g}"
    return text.replace(".", ",")


def format_exposure(seconds: Optional[float]) -> str:
    if seconds is None:
        return "?"
    if seconds < 1:
        return f"{format_number(seconds * 1000, 4)} ms"
    return f"{format_number(seconds, 4)} s"


def describe_measurement(m: Measurement) -> str:
    """Compact label such as '70 × 110 nm · parallel · 5 s'."""
    parts: list[str] = []
    if m.kind is Kind.SAMPLE:
        if m.width_nm is not None and m.length_nm is not None:
            parts.append(f"{format_number(m.width_nm)} × {format_number(m.length_nm)} nm")
        elif m.sample_id:
            parts.append(m.sample_id)
    else:
        parts.append(KIND_LABELS[m.kind])
        if m.variant:
            parts.append(m.variant.replace("_", " "))
        if m.lamp:
            parts.append(m.lamp)
    if m.polarization is not Polarization.UNKNOWN:
        parts.append(POLARIZATION_LABELS[m.polarization])
    if m.exposure_s is not None:
        parts.append(format_exposure(m.exposure_s))
    if m.number is not None and m.number != 1:
        parts.append(f"Nr. {m.number}")
    return " · ".join(parts) if parts else m.name
