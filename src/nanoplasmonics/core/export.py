"""Export of numerical results, fit parameters and processing metadata."""
from __future__ import annotations

import csv
import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Optional, Sequence

import numpy as np

from .peaks import FitResult
from .pipeline import Result
from .plotting import Curve, export_figure

DATA_FORMATS = ("csv", "txt")


def safe_filename(text: str, fallback: str = "export") -> str:
    """Windows-safe file name stem (no path separators or reserved chars)."""
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", text).strip(" ._")
    cleaned = re.sub(r"_+", "_", cleaned)
    if cleaned.upper() in {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)),
                           *(f"LPT{i}" for i in range(1, 10))}:
        cleaned = "_" + cleaned
    return cleaned[:150] or fallback


def unique_path(path: Path, taken: Optional[set[Path]] = None) -> Path:
    """Never overwrite: append _2, _3 ... if the file exists or is taken."""
    taken = taken if taken is not None else set()
    candidate, counter = path, 2
    while candidate.exists() or candidate in taken:
        candidate = path.with_name(f"{path.stem}_{counter}{path.suffix}")
        counter += 1
    taken.add(candidate)
    return candidate


def _number(value: float, decimal: str) -> str:
    if value is None or not np.isfinite(value):
        return "NaN"
    text = f"{float(value):.10g}"
    return text.replace(".", decimal) if decimal != "." else text


def spectrum_table(result: Result, raw: Optional[dict[str, np.ndarray]] = None,
                   fit: Optional[FitResult] = None
                   ) -> tuple[list[str], list[np.ndarray]]:
    """Columns for one result: axis, raw inputs, result, uncertainty, fit."""
    s = result.spectrum
    x_name = "Wellenlaenge_nm" if s.x_unit == "nm" else "Pixel"
    names, columns = [x_name], [s.x]
    if raw:
        for variable, values in raw.items():
            if values.shape == s.x.shape:
                names.append(f"{variable}_Zaehlwerte")
                columns.append(values)
    unit = re.sub(r"[^0-9A-Za-z]+", "_", s.unit.replace("ä", "ae")).strip("_") or "1"
    names.append(f"Ergebnis_{unit}")
    columns.append(s.y)
    if s.sigma is not None:
        names.append("Unsicherheit_1sigma")
        columns.append(s.sigma)
    if fit is not None:
        model = np.interp(s.x, fit.x, fit.fit, left=np.nan, right=np.nan)
        names.append("Anpassung")
        columns.append(model)
    return names, columns


def metadata_lines(result: Result, extra: Optional[dict[str, Any]] = None) -> list[str]:
    s = result.spectrum
    lines = [
        "Nanoplasmonik-Analyzer – Datenexport",
        f"Exportiert: {datetime.now().isoformat(timespec='seconds')}",
        f"Messung: {s.meta.get('measurement', '')}",
        f"Rechenvorschrift: {result.pipeline.name} [{result.pipeline.fingerprint()}]",
        f"Größe: {s.quantity}; Einheit: {s.unit}; Abszisse: {s.x_unit}",
    ]
    lines += [f"Eingang {name}: {source}" for name, source in result.inputs.items()]
    lines += [f"Belichtungszeit t_{name}: {value:g} s" for name, value in result.exposures.items()]
    lines += [f"Schritt {record.index}: {record.description}" for record in result.records]
    lines += [f"Hinweis: {w}" for w in s.warnings]
    for key, value in (extra or {}).items():
        lines.append(f"{key}: {value}")
    return lines


def write_table(path: str | Path, names: Sequence[str], columns: Sequence[np.ndarray],
                header: Iterable[str] = (), fmt: str = "csv", delimiter: str = ";",
                decimal: str = ",") -> Path:
    """Write columns as CSV (chosen delimiter) or TXT (tab-separated).

    Header lines are prefixed with ``#``. Invalid values are written as
    ``NaN`` - they are never dropped or replaced. UTF-8 with BOM so that
    Excel on Windows opens the file correctly.
    """
    path = Path(path)
    if fmt not in DATA_FORMATS:
        raise ValueError(f"Nicht unterstütztes Datenformat: {fmt}")
    if fmt == "txt":
        delimiter = "\t"
    if delimiter == decimal:
        raise ValueError("Spaltentrenner und Dezimalzeichen dürfen nicht gleich sein.")
    lengths = {len(c) for c in columns}
    if len(lengths) != 1:
        raise ValueError("Die Spalten sind unterschiedlich lang.")
    with path.open("w", newline="", encoding="utf-8-sig") as stream:
        for line in header:
            stream.write(f"# {line}\n")
        writer = csv.writer(stream, delimiter=delimiter, lineterminator="\n")
        writer.writerow(names)
        for row in zip(*columns):
            writer.writerow([_number(v, decimal) for v in row])
    return path


def export_result(path: str | Path, result: Result, raw: Optional[dict[str, np.ndarray]] = None,
                  fit: Optional[FitResult] = None, fmt: str = "csv", delimiter: str = ";",
                  decimal: str = ",", with_metadata: bool = True,
                  extra: Optional[dict[str, Any]] = None) -> Path:
    names, columns = spectrum_table(result, raw, fit)
    header = metadata_lines(result, extra) if with_metadata else []
    if fit is not None and with_metadata:
        header += fit_summary_lines(fit)
    return write_table(path, names, columns, header, fmt, delimiter, decimal)


def export_combined(path: str | Path, results: dict[str, Result], labels: dict[str, str],
                    fmt: str = "csv", delimiter: str = ";", decimal: str = ",") -> Path:
    """One table with a common axis and one column per spectrum."""
    items = list(results.items())
    if not items:
        raise ValueError("Keine Spektren zum Exportieren.")
    first = items[0][1].spectrum
    for _, r in items[1:]:
        if r.spectrum.x.shape != first.x.shape or not np.allclose(r.spectrum.x, first.x):
            raise ValueError("Die Spektren haben unterschiedliche Achsen; bitte einzeln "
                             "exportieren oder auf ein gemeinsames Gitter interpolieren.")
    names = ["Wellenlaenge_nm" if first.x_unit == "nm" else "Pixel"]
    columns = [first.x]
    header = ["Nanoplasmonik-Analyzer – Sammelexport",
              f"Exportiert: {datetime.now().isoformat(timespec='seconds')}",
              f"Rechenvorschrift: {items[0][1].pipeline.name}",
              f"Einheit: {first.unit}"]
    for mid, r in items:
        label = labels.get(mid, mid)
        names.append(label)
        columns.append(r.spectrum.y)
        header.append(f"Spalte „{label}“: {mid}; Eingänge: " + ", ".join(
            f"{k}={v}" for k, v in r.inputs.items()))
    return write_table(path, names, columns, header, fmt, delimiter, decimal)


def _column_name(text: str, used: set[str]) -> str:
    """ASCII column name that is unique and safe for ``names=True`` loaders."""
    table = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "Ä": "Ae", "Ö": "Oe", "Ü": "Ue",
                           "ß": "ss", "×": "x", "λ": "lambda", "−": "-"})
    name = re.sub(r"[^0-9A-Za-z]+", "_", text.translate(table)).strip("_") or "Kurve"
    candidate, counter = name, 2
    while candidate in used:
        candidate = f"{name}_{counter}"
        counter += 1
    used.add(candidate)
    return candidate


_ROLE_SUFFIX = {"fit": "Anpassung", "component": "Komponente", "baseline": "Basislinie",
                "residual": "Residuum", "band": "Band"}


def export_curves(path: str | Path, curves: Sequence[Curve], labels: Sequence[str],
                  delimiter: str = ",", decimal: str = ".",
                  title: str = "") -> Path:
    """Write exactly the data shown in a diagram, for plotting elsewhere.

    One table: if all curves share the same abscissa there is a single ``x``
    column followed by one column per curve; otherwise every curve gets its
    own ``x``/``y`` column pair and shorter columns are padded with ``NaN``.
    Uncertainties (if present) follow their curve as ``<name>_sigma``. The
    values are the underlying data - display-only scaling and offsets of a
    curve are not applied, but listed in the remarks. The first line holds
    the column names, remark lines start with ``#``; the defaults (comma, decimal point) load directly with
    ``numpy.genfromtxt(path, delimiter=",", names=True)`` or ``pandas.read_csv(path, comment="#")``.
    """
    path = Path(path)
    if not curves:
        raise ValueError("Das Diagramm enthält keine Daten.")
    if delimiter == decimal:
        raise ValueError("Spaltentrenner und Dezimalzeichen dürfen nicht gleich sein.")
    xs = [np.asarray(c.x, dtype=float) for c in curves]
    shared = all(x.shape == xs[0].shape and np.array_equal(x, xs[0], equal_nan=True)
                 for x in xs[1:])
    length = max(x.size for x in xs)

    def padded(values: np.ndarray) -> np.ndarray:
        values = np.asarray(values, dtype=float)
        if values.size == length:
            return values
        return np.concatenate([values, np.full(length - values.size, np.nan)])

    used: set[str] = set()
    x_unit = curves[0].x_unit or "nm"
    x_name = "Wellenlaenge_nm" if x_unit == "nm" else f"x_{x_unit}"
    names: list[str] = []
    columns: list[np.ndarray] = []
    header = ["Nanoplasmonik-Analyzer – Daten eines Diagramms" + (f": {title}" if title else ""),
              f"Exportiert: {datetime.now().isoformat(timespec='seconds')}",
              "Ungültige Punkte und Auffüllungen kürzerer Spalten: NaN"]
    if shared:
        names.append(_column_name(x_name, used))
        columns.append(xs[0])
    for curve, label, x in zip(curves, labels, xs):
        base = label if curve.role == "data" else f"{label}_{_ROLE_SUFFIX.get(curve.role, curve.role)}"
        name = _column_name(base, used)
        if not shared:
            names.append(_column_name(f"{name}_x", used))
            columns.append(padded(x))
        names.append(name)
        columns.append(padded(curve.y))
        if curve.sigma is not None:
            names.append(_column_name(f"{name}_sigma", used))
            columns.append(padded(curve.sigma))
        if curve.role == "band" and curve.lower is not None:
            names.append(_column_name(f"{name}_unten", used))
            columns.append(padded(curve.lower))
        note = f"Spalte {name}: {label}"
        if curve.quantity or curve.unit:
            note += f"; {curve.quantity or 'Wert'} ({curve.unit or 'ohne Einheit'})"
        if curve.style.scale != 1 or curve.style.offset != 0:
            note += (f"; im Diagramm mit Faktor {curve.style.scale:g} und Versatz "
                     f"{curve.style.offset:g} dargestellt (hier nicht angewendet)")
        header.append(note)
    with path.open("w", newline="", encoding="utf-8") as stream:
        # Column names come first and the remarks after them: that order is
        # what numpy.genfromtxt(names=True) and pandas.read_csv(comment="#")
        # both read without extra arguments.
        writer = csv.writer(stream, delimiter=delimiter, lineterminator="\n")
        writer.writerow(names)
        for line in header:
            stream.write(f"# {line}\n")
        for row in zip(*columns):
            writer.writerow([_number(v, decimal) for v in row])
    return path


def fit_summary_lines(fit: FitResult) -> list[str]:
    unit = "eV" if fit.axis == "energy" else "nm"
    lines = [f"Anpassung: {fit.message}; Fenster {fit.window[0]:.2f}–{fit.window[1]:.2f} nm; "
             f"Basislinie {fit.baseline}; R² = {fit.r_squared:.5f}; RMSE = {fit.rmse:.5g}"]
    for index, p in enumerate(fit.peaks, 1):
        err = f" ± {p.center_nm_err:.3f}" if p.center_nm_err is not None else ""
        lines.append(f"Peak {index} ({p.model}): Zentrum {p.center_nm:.3f}{err} nm; "
                     f"FWHM {p.fwhm:.4g} {unit} ({p.fwhm_nm:.3f} nm); Amplitude {p.amplitude:.5g}")
    lines += [f"Anpassungshinweis: {w}" for w in fit.warnings + fit.notes]
    return lines


FIT_COLUMNS = ["Messung", "Bezeichnung", "Peak", "Profil", "Zentrum_nm", "Zentrum_Fehler_nm",
               "FWHM_nm", "FWHM", "FWHM_Fehler", "FWHM_Einheit", "Amplitude",
               "Amplitude_Fehler", "Flaeche", "Guete_Q", "R2", "RMSE", "Chi2_reduziert",
               "Fenster_min_nm", "Fenster_max_nm", "Basislinie", "Zuverlaessig", "Hinweise"]


def fit_rows(fits: dict[str, FitResult], labels: dict[str, str]) -> list[list[Any]]:
    """Tabular summary of fit parameters (one row per peak)."""
    rows = []
    for mid, fit in fits.items():
        unit = "eV" if fit.axis == "energy" else "nm"
        for index, p in enumerate(fit.peaks, 1):
            quality = p.center / p.fwhm if p.fwhm > 0 else float("nan")
            rows.append([mid, labels.get(mid, mid), index, p.model, p.center_nm,
                         p.center_nm_err, p.fwhm_nm, p.fwhm, p.fwhm_err, unit, p.amplitude,
                         p.amplitude_err, p.area, quality, fit.r_squared, fit.rmse,
                         fit.reduced_chi2, fit.window[0], fit.window[1], fit.baseline,
                         "ja" if fit.reliable else "nein", " | ".join(fit.warnings + fit.notes)])
    return rows


def export_fit_table(path: str | Path, fits: dict[str, FitResult], labels: dict[str, str],
                     fmt: str = "csv", delimiter: str = ";", decimal: str = ",") -> Path:
    path = Path(path)
    if fmt == "txt":
        delimiter = "\t"
    with path.open("w", newline="", encoding="utf-8-sig") as stream:
        stream.write("# Nanoplasmonik-Analyzer – Anpassungsparameter\n")
        stream.write("# Unsicherheiten: formale 1-sigma-Werte der Anpassung (ohne "
                     "systematische Beiträge)\n")
        writer = csv.writer(stream, delimiter=delimiter, lineterminator="\n")
        writer.writerow(FIT_COLUMNS)
        for row in fit_rows(fits, labels):
            writer.writerow([_number(v, decimal) if isinstance(v, (float, np.floating))
                             else ("" if v is None else v) for v in row])
    return path


def export_metadata_json(path: str | Path, payload: dict[str, Any]) -> Path:
    """Machine-readable processing metadata next to exported results."""
    path = Path(path)

    def default(obj: Any) -> Any:
        if isinstance(obj, np.ndarray):
            return obj.tolist()
        if isinstance(obj, (np.floating, np.integer)):
            return obj.item()
        if isinstance(obj, Path):
            return str(obj)
        return str(obj)

    path.write_text(json.dumps(payload, ensure_ascii=False, indent=1, default=default),
                    encoding="utf-8")
    return path


def result_metadata(result: Result) -> dict[str, Any]:
    s = result.spectrum
    return {"measurement": s.meta.get("measurement"), "pipeline": result.pipeline.to_dict(),
            "fingerprint": result.pipeline.fingerprint(), "inputs": result.inputs,
            "exposures_s": result.exposures, "quantity": s.quantity, "unit": s.unit,
            "x_unit": s.x_unit, "history": list(s.history), "warnings": list(s.warnings),
            "invalid_points": int(np.count_nonzero(~np.isfinite(s.y))), "points": int(s.y.size)}


def batch_export(directory: str | Path, results: dict[str, Result], labels: dict[str, str],
                 fits: Optional[dict[str, FitResult]] = None, fmt: str = "csv",
                 delimiter: str = ";", decimal: str = ",", figures: Sequence[str] = (),
                 curves: Optional[dict[str, list[Curve]]] = None,
                 style: Optional[dict[str, Any]] = None, name_template: str = "{label}",
                 progress=None, cancelled=None) -> list[Path]:
    """Write one data file (and optionally one figure per format) per result,
    plus a JSON file with all processing metadata. Existing files are never
    overwritten."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    fits = fits or {}
    written: list[Path] = []
    taken: set[Path] = set()
    meta: dict[str, Any] = {"exported": datetime.now().isoformat(timespec="seconds"),
                            "results": {}}
    for index, (mid, result) in enumerate(results.items()):
        if cancelled is not None and cancelled():
            break
        label = labels.get(mid, mid)
        try:
            stem = safe_filename(name_template.format(label=label, id=mid.replace("/", "_"),
                                                      index=index + 1))
        except (KeyError, IndexError, ValueError):
            stem = safe_filename(label)
        target = unique_path(directory / f"{stem}.{fmt}", taken)
        written.append(export_result(target, result, None, fits.get(mid), fmt, delimiter,
                                     decimal))
        entry = result_metadata(result)
        entry["file"] = target.name
        if mid in fits:
            entry["fit"] = fits[mid].to_dict()
        meta["results"][mid] = entry
        for figure_format in figures:
            members = (curves or {}).get(mid)
            if members:
                image = unique_path(directory / f"{stem}.{figure_format}", taken)
                written.append(export_figure(image, members, style, (), figure_format))
        if progress is not None:
            progress(index + 1, len(results), label)
    if fits:
        table = unique_path(directory / f"Anpassungsparameter.{fmt}", taken)
        written.append(export_fit_table(table, {k: v for k, v in fits.items() if k in results},
                                        labels, fmt, delimiter, decimal))
    written.append(export_metadata_json(unique_path(directory / "Auswertung_Metadaten.json",
                                                    taken), meta))
    return written
