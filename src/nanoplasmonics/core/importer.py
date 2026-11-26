"""Directory scan: discover files, extract metadata, classify, group."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, Optional, Sequence

from .filenames import (FilenameConvention, default_conventions, is_screenshot_name,
                        parse_name)
from .io import IMAGE_SUFFIXES, DataFormatError, image_is_camera_frame, read_dat_header
from .models import Kind, Measurement, Polarization

ProgressCallback = Callable[[int, int, str], None]
CancelCallback = Callable[[], bool]


@dataclass
class ImportResult:
    root: Path
    measurements: list[Measurement] = field(default_factory=list)
    skipped: list[tuple[Path, str]] = field(default_factory=list)
    cancelled: bool = False

    def spectral(self) -> list[Measurement]:
        return [m for m in self.measurements if m.is_spectral]

    def problem_count(self) -> int:
        return sum(1 for m in self.measurements if m.issues)


def measurement_id(root: Path, path: Path) -> str:
    """Stable identifier: POSIX path of the stem relative to the import root."""
    try:
        relative = path.relative_to(root)
    except ValueError:
        relative = Path(path.name)
    return relative.with_suffix("").as_posix()


def _discover(root: Path, recursive: bool) -> dict[Path, dict[str, Path]]:
    """Map 'path without suffix' -> {'dat': path, 'image': path}."""
    found: dict[Path, dict[str, Path]] = defaultdict(dict)
    iterator = root.rglob("*") if recursive else root.glob("*")
    for path in iterator:
        if not path.is_file():
            continue
        suffix = path.suffix.lower()
        if suffix == ".dat":
            found[path.with_suffix("")]["dat"] = path
        elif suffix in IMAGE_SUFFIXES:
            found[path.with_suffix("")]["image"] = path
    return dict(sorted(found.items()))


def build_measurement(root: Path, files: dict[str, Path],
                      conventions: Sequence[FilenameConvention]) -> Measurement:
    """Create one ``Measurement`` from a .dat and/or image file."""
    dat, image = files.get("dat"), files.get("image")
    primary = dat or image
    assert primary is not None
    stem, folder = primary.stem, primary.parent.name if primary.parent != root else ""
    m = Measurement(id=measurement_id(root, primary), dat_path=dat, image_path=image,
                    folder=folder)

    if dat is None and image is not None:
        if is_screenshot_name(stem):
            m.kind, m.sample_id = Kind.SCREENSHOT, folder
            return m
        if not image_is_camera_frame(image):
            # Colour pictures are microscope overviews, not spectrometer frames.
            m.kind, m.sample_id = Kind.OVERVIEW, stem
            return m

    parsed = parse_name(stem, folder, conventions)
    m.convention = parsed.convention
    for attr in ("kind", "sample_id", "width_nm", "length_nm", "polarization",
                 "exposure_s", "center_nm", "position", "position_axis", "number",
                 "variant", "lamp"):
        setattr(m, attr, getattr(parsed, attr))
    m.issues.extend(parsed.issues)

    if dat is not None:
        try:
            header = read_dat_header(dat)
        except OSError as exc:
            m.issues.append(f"DAT-Datei nicht lesbar: {exc}")
        else:
            m.acquired = header.acquired
            m.instrument_roi = header.roi
            if header.roi_inconsistent:
                m.issues.append("ROI-Angabe im DAT-Kopf ist widersprüchlich")
            if header.original_name and Path(header.original_name).stem != stem:
                m.issues.append(
                    f"Datei wurde umbenannt (ursprünglich „{header.original_name}“)")
            if (header.cut_center is not None and m.position is not None
                    and abs(header.cut_center - m.position) > 1e-6):
                m.issues.append("Position im Dateinamen und im DAT-Kopf verschieden")
            if m.position is None and header.cut_center is not None:
                m.position, m.position_axis = header.cut_center, header.cut_axis
    else:
        m.issues.append("Kein Gerätespektrum (.dat) – Auswertung nur über Bild und ROI")
    if image is None and m.kind is not Kind.UNKNOWN:
        m.issues.append("Kein Kamerabild – ROI kann nicht geändert werden")
    if m.kind in (Kind.BACKGROUND, Kind.WHITE, Kind.SAMPLE) and \
            m.polarization is Polarization.UNKNOWN:
        m.issues.append("Polarisation nicht erkannt")
    if m.kind is Kind.CALIBRATION and not m.lamp:
        m.issues.append("Lampentyp nicht erkannt")
    return m


def scan_directory(root: str | Path,
                   conventions: Optional[Sequence[FilenameConvention]] = None,
                   recursive: bool = True,
                   progress: Optional[ProgressCallback] = None,
                   cancelled: Optional[CancelCallback] = None) -> ImportResult:
    """Discover and classify all measurement files below ``root``.

    Only file headers are read; spectra and frames are loaded lazily later.
    Nothing is ever written to the measurement directory.
    """
    root = Path(root)
    if not root.is_dir():
        raise DataFormatError(f"„{root}“ ist kein Ordner.")
    conventions = list(conventions or default_conventions())
    found = _discover(root, recursive)
    result = ImportResult(root)
    total = len(found)
    for index, (base, files) in enumerate(found.items()):
        if cancelled is not None and cancelled():
            result.cancelled = True
            break
        if progress is not None:
            progress(index, total, base.name)
        try:
            result.measurements.append(build_measurement(root, files, conventions))
        except (OSError, ValueError) as exc:
            result.skipped.append((base, str(exc)))
    flag_group_issues(result.measurements)
    if progress is not None:
        progress(total, total, "")
    return result


def import_files(paths: Iterable[str | Path], root: Optional[Path] = None,
                 conventions: Optional[Sequence[FilenameConvention]] = None
                 ) -> ImportResult:
    """Import individually selected files (manual workflow)."""
    paths = [Path(p) for p in paths]
    if not paths:
        raise DataFormatError("Keine Dateien ausgewählt.")
    if root is None:
        parents = {p.parent for p in paths}
        root = parents.pop() if len(parents) == 1 else Path(
            *_common_parts([p.parent.parts for p in paths]))
    found: dict[Path, dict[str, Path]] = defaultdict(dict)
    for path in paths:
        key = "dat" if path.suffix.lower() == ".dat" else "image"
        found[path.with_suffix("")][key] = path
        # Pick up the sibling file with the same stem if it exists.
        siblings = [".dat"] if key == "image" else list(IMAGE_SUFFIXES)
        for suffix in siblings:
            sibling = path.with_suffix(suffix)
            if sibling.is_file():
                found[path.with_suffix("")].setdefault(
                    "dat" if suffix == ".dat" else "image", sibling)
    conventions = list(conventions or default_conventions())
    result = ImportResult(root)
    for base, files in sorted(found.items()):
        try:
            result.measurements.append(build_measurement(root, files, conventions))
        except (OSError, ValueError) as exc:
            result.skipped.append((base, str(exc)))
    flag_group_issues(result.measurements)
    return result


def _common_parts(all_parts: list[tuple[str, ...]]) -> tuple[str, ...]:
    common = []
    for parts in zip(*all_parts):
        if len(set(parts)) != 1:
            break
        common.append(parts[0])
    return tuple(common) or (".",)


def repetition_key(m: Measurement) -> tuple:
    """Measurements sharing this key differ only in their running number."""
    return (m.kind, m.sample_id, m.width_nm, m.length_nm, m.polarization,
            m.exposure_s, m.center_nm, m.position, m.variant, m.lamp)


def flag_group_issues(measurements: list[Measurement]) -> None:
    """Add cross-file hints (folders without spectra, differing settings)."""
    spectral = [m for m in measurements if m.is_spectral]
    folders_with_spectra = {m.folder for m in spectral}
    for m in measurements:
        if m.kind is Kind.OVERVIEW and m.folder and m.folder not in folders_with_spectra:
            note = "Ordner enthält kein Spektrum zu diesem Übersichtsbild"
            if note not in m.issues:
                m.issues.append(note)
    centers = {m.center_nm for m in spectral if m.center_nm is not None}
    if len(centers) > 1:
        for m in spectral:
            note = "Mehrere Zentralwellenlängen im Datensatz – Referenzen prüfen"
            if m.kind is Kind.SAMPLE and note not in m.issues:
                m.issues.append(note)
    rois = {m.instrument_roi for m in spectral if m.instrument_roi is not None}
    if len(rois) > 1:
        for m in spectral:
            note = "Geräte-ROI unterscheidet sich zwischen den Messungen"
            if note not in m.issues:
                m.issues.append(note)


def repetitions(measurements: Iterable[Measurement]) -> dict[tuple, list[Measurement]]:
    """Groups of true repetitions (identical metadata, different number).

    Similar file names alone never make two measurements repetitions.
    """
    groups: dict[tuple, list[Measurement]] = defaultdict(list)
    for m in measurements:
        if m.is_spectral:
            groups[repetition_key(m)].append(m)
    return {k: sorted(v, key=lambda x: x.number or 0) for k, v in groups.items() if len(v) > 1}


def group_by(measurements: Iterable[Measurement], keys: Sequence[str]
             ) -> dict[tuple, list[Measurement]]:
    """Group measurements by arbitrary metadata fields (ordered by key)."""
    groups: dict[tuple, list[Measurement]] = defaultdict(list)
    for m in measurements:
        groups[tuple(getattr(m, key) for key in keys)].append(m)

    def sort_key(item: tuple[tuple, list[Measurement]]) -> tuple:
        return tuple((v is None, str(v) if not isinstance(v, (int, float)) else "", 
                      v if isinstance(v, (int, float)) else 0) for v in item[0])

    return dict(sorted(groups.items(), key=sort_key))
