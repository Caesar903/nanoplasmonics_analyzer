"""Analysis project: everything needed to reproduce an analysis.

Projects are stored as UTF-8 JSON (format ``nanoplasmonik-projekt``, version
7). Measurement files are referenced, never copied or modified. Paths are
stored relative to the project file (portable) and additionally as absolute
paths (fallback). Legacy v1-v6 project files of the old application are
migrated on load.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

import numpy as np

from .assignment import Assignment, RefChoice, set_manual
from .calibration import CalibrationPoint, WavelengthCalibration, fit_wavelength_calibration
from .geometry import Geometry
from .importer import build_measurement
from .filenames import default_conventions
from .models import Kind, Measurement, Polarization
from .pipeline import Pipeline
from .provider import SOURCE_DAT, SOURCE_FRAME

FORMAT = "nanoplasmonik-projekt"
VERSION = 7
PROJECT_SUFFIX = ".npa.json"


class ProjectError(ValueError):
    """A project file cannot be read (German message)."""


@dataclass
class SeriesGroup:
    """A user-confirmed series of measurements (e.g. one rod width)."""

    name: str
    members: list[str] = field(default_factory=list)
    note: str = ""
    repetitions: bool = False   # members are declared statistical repetitions

    def to_dict(self) -> dict:
        return {"name": self.name, "members": list(self.members), "note": self.note,
                "repetitions": self.repetitions}

    @classmethod
    def from_dict(cls, data: dict) -> "SeriesGroup":
        return cls(data["name"], list(data.get("members", [])), data.get("note", ""),
                   bool(data.get("repetitions", False)))


@dataclass
class Project:
    root: Optional[Path] = None
    measurements: dict[str, Measurement] = field(default_factory=dict)
    assignments: dict[str, Assignment] = field(default_factory=dict)
    source_mode: str = SOURCE_DAT
    global_roi: Optional[tuple[int, int]] = None
    rois: dict[str, tuple[int, int]] = field(default_factory=dict)
    geometry: Geometry = field(default_factory=Geometry)
    geometry_stored: dict[str, Any] = field(default_factory=dict)  # disabled offsets, anchors
    calibration: Optional[WavelengthCalibration] = None
    use_calibration: bool = False
    custom_lines_nm: list[float] = field(default_factory=list)
    allow_grid_interpolation: bool = False
    user_pipelines: list[Pipeline] = field(default_factory=list)
    active_pipeline: str = "scattering_normalized"
    series: list[SeriesGroup] = field(default_factory=list)
    peak_config: dict[str, Any] = field(default_factory=dict)
    fit_windows: dict[str, tuple[float, float]] = field(default_factory=dict)
    fits: dict[str, dict] = field(default_factory=dict)
    plot: dict[str, Any] = field(default_factory=dict)
    export: dict[str, Any] = field(default_factory=dict)
    notes: str = ""
    path: Optional[Path] = None          # location of the project file
    migration_notes: list[str] = field(default_factory=list)

    def spectral(self) -> list[Measurement]:
        return [m for m in self.measurements.values() if m.is_spectral]

    def of_kind(self, *kinds: Kind) -> list[Measurement]:
        return [m for m in self.measurements.values() if m.kind in kinds and m.is_spectral]


# --------------------------------------------------------------------------
# Serialisation helpers
# --------------------------------------------------------------------------

def _path_entry(path: Optional[Path], base: Optional[Path]) -> Optional[dict]:
    if path is None:
        return None
    entry = {"abs": str(path)}
    if base is not None:
        try:
            entry["rel"] = Path(os.path.relpath(path, base)).as_posix()
        except ValueError:      # different drive on Windows
            pass
    return entry


def _resolve_entry(entry: Optional[dict], base: Path) -> tuple[Optional[Path], bool]:
    """Return (path, found). Relative location wins over the absolute one."""
    if not entry:
        return None, True
    candidates = []
    if entry.get("rel"):
        candidates.append((base / entry["rel"]).resolve())
    if entry.get("abs"):
        candidates.append(Path(entry["abs"]))
    for candidate in candidates:
        if candidate.is_file():
            return candidate, True
    return (candidates[-1] if candidates else None), False


def measurement_to_dict(m: Measurement, base: Optional[Path]) -> dict:
    return {
        "id": m.id, "dat": _path_entry(m.dat_path, base),
        "image": _path_entry(m.image_path, base), "kind": m.kind.value,
        "sample_id": m.sample_id, "width_nm": m.width_nm, "length_nm": m.length_nm,
        "polarization": m.polarization.value, "exposure_s": m.exposure_s,
        "center_nm": m.center_nm, "position": m.position, "position_axis": m.position_axis,
        "number": m.number, "variant": m.variant, "lamp": m.lamp, "folder": m.folder,
        "acquired": m.acquired,
        "instrument_roi": list(m.instrument_roi) if m.instrument_roi else None,
        "convention": m.convention, "issues": list(m.issues), "edited": sorted(m.edited),
    }


def measurement_from_dict(data: dict, base: Path) -> Measurement:
    dat, dat_ok = _resolve_entry(data.get("dat"), base)
    image, image_ok = _resolve_entry(data.get("image"), base)
    roi = data.get("instrument_roi")
    return Measurement(
        id=data["id"], dat_path=dat, image_path=image, kind=Kind(data.get("kind", "unknown")),
        sample_id=data.get("sample_id", ""), width_nm=data.get("width_nm"),
        length_nm=data.get("length_nm"),
        polarization=Polarization(data.get("polarization", "unknown")),
        exposure_s=data.get("exposure_s"), center_nm=data.get("center_nm"),
        position=data.get("position"), position_axis=data.get("position_axis", ""),
        number=data.get("number"), variant=data.get("variant", ""), lamp=data.get("lamp", ""),
        folder=data.get("folder", ""), acquired=data.get("acquired", ""),
        instrument_roi=tuple(roi) if roi else None, convention=data.get("convention", ""),
        issues=list(data.get("issues", [])), edited=set(data.get("edited", [])),
        missing=not (dat_ok and image_ok))


def _array(values: Optional[list]) -> Optional[np.ndarray]:
    return None if values is None else np.asarray(values, dtype=float)


def project_to_dict(project: Project, base: Optional[Path]) -> dict:
    geometry = project.geometry
    return {
        "format": FORMAT, "version": VERSION,
        "root": _path_entry(project.root, base),
        "measurements": [measurement_to_dict(m, base) for m in project.measurements.values()],
        "assignments": {mid: {role: choice.to_dict() for role, choice in a.items()}
                        for mid, a in project.assignments.items()},
        "source_mode": project.source_mode,
        "global_roi": list(project.global_roi) if project.global_roi else None,
        "rois": {k: list(v) for k, v in project.rois.items()},
        "geometry": {
            "x_shift": None if geometry.x_shift is None else geometry.x_shift.tolist(),
            "y_shift": None if geometry.y_shift is None else geometry.y_shift.tolist(),
            "stored": {k: (v.tolist() if isinstance(v, np.ndarray) else v)
                       for k, v in project.geometry_stored.items()},
        },
        "calibration": project.calibration.to_dict() if project.calibration else None,
        "use_calibration": project.use_calibration,
        "custom_lines_nm": list(project.custom_lines_nm),
        "allow_grid_interpolation": project.allow_grid_interpolation,
        "user_pipelines": [p.to_dict() for p in project.user_pipelines],
        "active_pipeline": project.active_pipeline,
        "series": [s.to_dict() for s in project.series],
        "peak_config": project.peak_config,
        "fit_windows": {k: list(v) for k, v in project.fit_windows.items()},
        "fits": project.fits,
        "plot": project.plot, "export": project.export, "notes": project.notes,
    }


def project_from_dict(data: dict, base: Path) -> Project:
    if data.get("format") != FORMAT:
        raise ProjectError("Die Datei ist keine Projektdatei dieses Programms.")
    if int(data.get("version", 0)) > VERSION:
        raise ProjectError("Das Projekt stammt aus einer neueren Programmversion.")
    project = Project()
    root, _ = _resolve_entry(data.get("root"), base)
    project.root = root
    for entry in data.get("measurements", []):
        m = measurement_from_dict(entry, base)
        project.measurements[m.id] = m
    project.assignments = {
        mid: {role: RefChoice.from_dict(choice) for role, choice in roles.items()}
        for mid, roles in data.get("assignments", {}).items()}
    project.source_mode = data.get("source_mode", SOURCE_DAT)
    roi = data.get("global_roi")
    project.global_roi = tuple(roi) if roi else None
    project.rois = {k: tuple(v) for k, v in data.get("rois", {}).items()}
    geometry = data.get("geometry", {})
    project.geometry = Geometry(_array(geometry.get("x_shift")), _array(geometry.get("y_shift")))
    project.geometry_stored = {
        k: (np.asarray(v, dtype=float) if k in ("x_shift", "y_shift") and v is not None else v)
        for k, v in geometry.get("stored", {}).items()}
    if data.get("calibration"):
        project.calibration = WavelengthCalibration.from_dict(data["calibration"])
    project.use_calibration = bool(data.get("use_calibration", False))
    project.custom_lines_nm = [float(v) for v in data.get("custom_lines_nm", [])]
    project.allow_grid_interpolation = bool(data.get("allow_grid_interpolation", False))
    project.user_pipelines = [Pipeline.from_dict(p) for p in data.get("user_pipelines", [])]
    project.active_pipeline = data.get("active_pipeline", "scattering_normalized")
    project.series = [SeriesGroup.from_dict(s) for s in data.get("series", [])]
    project.peak_config = dict(data.get("peak_config", {}))
    project.fit_windows = {k: (float(v[0]), float(v[1]))
                           for k, v in data.get("fit_windows", {}).items()}
    project.fits = dict(data.get("fits", {}))
    project.plot = dict(data.get("plot", {}))
    project.export = dict(data.get("export", {}))
    project.notes = data.get("notes", "")
    return project


def save_project(project: Project, path: str | Path) -> Path:
    """Write the project atomically (temp file + replace)."""
    path = Path(path)
    if not path.name.endswith(".json"):
        path = path.with_name(path.name + PROJECT_SUFFIX)
    data = project_to_dict(project, path.parent)
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=1, allow_nan=False),
                    encoding="utf-8")
    os.replace(temp, path)
    project.path = path
    return path


def load_project(path: str | Path) -> Project:
    """Load a project; legacy (v1-v6) files are migrated automatically."""
    path = Path(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ProjectError(f"Projektdatei nicht lesbar: {exc}") from exc
    if not isinstance(data, dict):
        raise ProjectError("Die Datei ist keine Projektdatei.")
    if data.get("format") == FORMAT:
        project = project_from_dict(data, path.parent)
        project.path = path
    elif "samples" in data and data.get("version") in (1, 2, 3, 4, 5, 6):
        project = migrate_legacy(data, path.parent)
    else:
        raise ProjectError("Unbekanntes Projektformat.")
    return project


def missing_measurements(project: Project) -> list[Measurement]:
    return [m for m in project.measurements.values() if m.missing]


def relink(project: Project, new_root: str | Path) -> int:
    """Find moved measurement files below ``new_root``.

    First the original relative location (the measurement id) is tried, then
    a unique file-name match anywhere below the folder. Returns the number of
    measurements that were found again.
    """
    new_root = Path(new_root)
    by_name: dict[str, list[Path]] = {}
    for candidate in new_root.rglob("*"):
        if candidate.is_file():
            by_name.setdefault(candidate.name.lower(), []).append(candidate)
    fixed = 0
    for m in missing_measurements(project):
        ok = True
        for attr in ("dat_path", "image_path"):
            old: Optional[Path] = getattr(m, attr)
            if old is None or old.is_file():
                continue
            direct = new_root / (m.id + old.suffix)
            matches = by_name.get(old.name.lower(), [])
            if direct.is_file():
                setattr(m, attr, direct)
            elif len(matches) == 1:
                setattr(m, attr, matches[0])
            else:
                ok = False
        if ok:
            m.missing = False
            fixed += 1
    if fixed:
        project.root = new_root
    return fixed


# --------------------------------------------------------------------------
# Migration of legacy projects (application v1 - v6.3)
# --------------------------------------------------------------------------

_LEGACY_POL = {"0": Polarization.PARALLEL, "90": Polarization.PERPENDICULAR,
               "unpolarized": Polarization.UNPOLARIZED}
_LEGACY_KIND = {"Ne-Ar": Kind.CALIBRATION, "Background": Kind.BACKGROUND,
                "White": Kind.WHITE, "Dark": Kind.DARK}
_LEGACY_MODE = {0: "raw", 1: "background_corrected_rate", 2: "scattering_normalized",
                3: "log_ratio", 4: "neg_log_ratio", 5: "s_minus_b_over_w_minus_b"}


def migrate_legacy(data: dict, base: Path) -> Project:
    """Convert a v1-v6 project of the old application.

    The old program evaluated camera images with manually entered exposure
    times; the migrated project therefore uses the image + ROI data source.
    Numerical results will differ from the old program because of two
    corrections (true-count scaling of PNG files, dark subtraction without
    exposure scaling).
    """
    project = Project(source_mode=SOURCE_FRAME)
    notes = project.migration_notes
    notes.append(f"Projekt aus Altformat (Version {data.get('version')}) übernommen.")
    conventions = default_conventions()

    def resolve(text: str) -> Path:
        p = Path(text)
        return p if p.is_absolute() else (base / p).resolve()

    def add(text: str) -> Optional[Measurement]:
        path = resolve(text)
        if not path.is_file():
            notes.append(f"Datei nicht gefunden und übersprungen: {text}")
            return None
        files = {"image": path}
        if path.with_suffix(".dat").is_file():
            files["dat"] = path.with_suffix(".dat")
        m = build_measurement(path.parent.parent, files, conventions)
        existing = project.measurements.get(m.id)
        if existing is not None:
            return existing
        project.measurements[m.id] = m
        return m

    old_ids: dict[str, str] = {}
    for old in data.get("samples", []):
        m = add(old)
        if m is None:
            continue
        old_ids[old] = m.id
        m.kind = Kind.SAMPLE
        meta = data.get("sample_meta", {}).get(old, {})
        if meta.get("exposure_ms"):
            m.exposure_s = float(meta["exposure_ms"]) / 1000.0
        if meta.get("length_nm"):
            m.length_nm = float(meta["length_nm"])
        if meta.get("width_nm"):
            m.width_nm = float(meta["width_nm"])
        m.polarization = _LEGACY_POL.get(str(meta.get("polarization", "")), m.polarization)
        m.edited |= {"kind", "exposure_s", "length_nm", "width_nm", "polarization"}
        if old in data.get("sample_rois", {}):
            project.rois[m.id] = tuple(int(v) for v in data["sample_rois"][old])

    references: dict[tuple[str, str], str] = {}
    for key, old in data.get("references", data.get("paths", {})).items():
        if key == "Sample":
            continue
        role, _, target = key.partition("::")
        target = target or "Shared"
        m = add(old)
        if m is None or role not in _LEGACY_KIND:
            continue
        m.kind = _LEGACY_KIND[role]
        if role == "Ne-Ar":
            m.lamp = m.lamp or "Ne-Ar"
        if target in _LEGACY_POL:
            m.polarization = _LEGACY_POL[target]
        exposure = data.get("reference_exposures_ms", {}).get(f"{role}::{target}")
        if exposure and role != "Ne-Ar":
            m.exposure_s = float(exposure) / 1000.0
        m.edited |= {"kind", "polarization", "exposure_s"}
        references[(role, target)] = m.id
        old_ids[old] = m.id
    for old, bounds in data.get("reference_rois", {}).items():
        mid = old_ids.get(old) or old_ids.get(str(resolve(old)))
        if mid:
            project.rois[mid] = tuple(int(v) for v in bounds)

    legacy_names = {Polarization.PARALLEL: "0", Polarization.PERPENDICULAR: "90",
                    Polarization.UNPOLARIZED: "unpolarized"}
    for mid in old_ids.values():
        m = project.measurements[mid]
        if m.kind is not Kind.SAMPLE:
            continue
        target = legacy_names.get(m.polarization, "Shared")
        assignment: Assignment = {}
        for role, legacy in (("background", "Background"), ("white", "White"), ("dark", "Dark")):
            ref = references.get((legacy, target)) or references.get((legacy, "Shared"))
            set_manual(assignment, role, ref)
        dark = assignment["dark"].ref_id
        set_manual(assignment, "dark_background", dark)
        set_manual(assignment, "dark_white", dark)
        project.assignments[mid] = assignment
    if any(key[0] == "Dark" for key in references):
        notes.append("Das Altprogramm verwendete eine einzige Dunkelmessung für Probe, "
                     "Untergrund und Weißlicht und skalierte sie mit der Belichtungszeit. "
                     "Bitte Dunkelmessungen mit passender Belichtungszeit zuordnen.")

    x_shift, y_shift = _array(data.get("x_offsets")), _array(data.get("y_offsets"))
    apply_x, apply_y = bool(data.get("apply_x", True)), bool(data.get("apply_y", True))
    project.geometry = Geometry(x_shift if apply_x else None, y_shift if apply_y else None)
    project.geometry_stored = {"x_shift": x_shift, "y_shift": y_shift}

    points = [CalibrationPoint(float(p["pixel"]), float(p["wavelength_nm"]))
              for p in data.get("calibration_points", [])]
    degree = int(data.get("calibration_degree", 2))
    lamp_id = references.get(("Ne-Ar", "Shared"))
    if points and lamp_id and len(points) >= degree + 1:
        lamp = project.measurements[lamp_id]
        try:
            from PIL import Image
            with Image.open(lamp.image_path) as img:
                width = img.size[0]
            project.calibration = fit_wavelength_calibration(
                points, width, degree, lamp.center_nm, lamp_id, lamp.lamp)
            project.use_calibration = True
        except (OSError, ValueError) as exc:
            notes.append(f"Kalibrierung konnte nicht übernommen werden: {exc}")
    project.custom_lines_nm = [float(v) for v in data.get("reference_lines_nm", [])]
    project.active_pipeline = _LEGACY_MODE.get(int(data.get("plot_mode", 2)),
                                               "scattering_normalized")
    project.allow_grid_interpolation = False
    for old, bounds in data.get("series_fit_windows_nm", {}).items():
        if old in old_ids and len(bounds) == 2:
            project.fit_windows[old_ids[old]] = (float(bounds[0]), float(bounds[1]))
    colors = {old_ids[o]: c for o, c in data.get("series_colors", {}).items() if o in old_ids}
    hidden = [old_ids[o] for o in data.get("series_hidden", []) if o in old_ids]
    project.plot = {"legacy_colors": colors, "legacy_hidden": hidden}
    if data.get("allow_mismatched_grating"):
        notes.append("Die Altoption „abweichende Gittereinstellung zulassen“ wurde nicht "
                     "übernommen; Referenzen mit anderer Zentralwellenlänge müssen bewusst "
                     "über die Gitter-Interpolation freigegeben werden.")
    notes.append("Zahlenwerte weichen vom Altprogramm ab (korrigierte Zählwertskalierung "
                 "der PNG-Bilder, Dunkelabzug ohne Zeitskalierung). Siehe Dokumentation.")
    return project
