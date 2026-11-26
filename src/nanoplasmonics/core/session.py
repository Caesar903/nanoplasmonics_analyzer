"""Session: the application model used by the GUI and by scripts.

A ``Session`` combines a project with the data provider and offers the
high-level operations (import, reference handling, evaluation, calibration).
It contains no Qt code, so complete workflows can be scripted and tested.
"""
from __future__ import annotations

from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from threading import Lock
from typing import Any, Callable, Iterable, Optional, Sequence

import numpy as np

from . import assignment as assign
from .calibration import (LAMP_LINES, AutoCalibrationResult, WavelengthCalibration,
                          auto_calibrate, calibration_summary)
from .importer import ImportResult
from .io import DataFormatError, FrameCache
from .labels import KIND_LABELS, format_exposure
from .models import EDITABLE_FIELDS, Kind, Measurement, Polarization, Roi, Spectrum
from .pipeline import Inputs, Pipeline, PipelineError, Result, run_pipeline
from .presets import builtin_pipelines
from .project import Project
from .provider import SOURCE_DAT, SOURCE_FRAME, DataProvider, RawSpectrum

_VARIABLE_ROLES = {"B": "background", "W": "white", "D_S": "dark",
                   "D_B": "dark_background", "D_W": "dark_white"}
_DARK_OWNER = {"D_S": "S", "D_B": "B", "D_W": "W"}
_ROLE_NAMES = {"B": "Untergrund", "W": "Weißlicht", "D_S": "Dunkelmessung zur Probe",
               "D_B": "Dunkelmessung zum Untergrund", "D_W": "Dunkelmessung zum Weißlicht"}


@dataclass
class _Resolved:
    """How one formula variable is obtained (decided without loading data)."""

    variable: str
    measurement: Optional[Measurement] = None
    model_darks: tuple[Measurement, ...] = ()
    exposure: Optional[float] = None
    reason: str = ""          # why it is unavailable
    notes: tuple[str, ...] = ()


class Session:
    def __init__(self, project: Optional[Project] = None,
                 frame_cache_mb: int = 1024) -> None:
        self.project = project or Project()
        self.provider = DataProvider(FrameCache(frame_cache_mb * 1024 * 1024))
        self._results: OrderedDict[tuple, Result] = OrderedDict()
        self._lock = Lock()
        self.result_hits = 0
        self.result_misses = 0
        self._builtin = builtin_pipelines()

    # ------------------------------------------------------------------ data
    def measurement(self, mid: str) -> Measurement:
        try:
            return self.project.measurements[mid]
        except KeyError:
            raise DataFormatError(f"Messung „{mid}“ ist nicht im Projekt.") from None

    def add_import(self, result: ImportResult, replace: bool = False) -> int:
        """Merge an import into the project. Edited metadata is preserved."""
        project = self.project
        if replace:
            project.measurements.clear()
            project.assignments.clear()
        if project.root is None or replace:
            project.root = result.root
        added = 0
        for m in result.measurements:
            old = project.measurements.get(m.id)
            if old is not None and old.edited:
                for name in old.edited:
                    setattr(m, name, getattr(old, name))
                m.edited = set(old.edited)
            added += old is None
            project.measurements[m.id] = m
        self.reassign()
        return added

    def remove_measurements(self, ids: Iterable[str]) -> None:
        for mid in ids:
            self.project.measurements.pop(mid, None)
            self.project.assignments.pop(mid, None)
            self.project.rois.pop(mid, None)
            self.project.fits.pop(mid, None)
        for group in self.project.series:
            group.members = [m for m in group.members if m in self.project.measurements]
        self.reassign()

    def update_metadata(self, mid: str, name: str, value: Any) -> None:
        """Apply a manual metadata correction and refresh the suggestions."""
        if name not in EDITABLE_FIELDS:
            raise ValueError(f"Feld „{name}“ ist nicht bearbeitbar.")
        m = self.measurement(mid)
        if name == "kind":
            value = Kind(value)
        elif name == "polarization":
            value = Polarization(value)
        elif name in ("width_nm", "length_nm", "exposure_s", "center_nm", "position"):
            value = None if value in (None, "") else float(value)
            if name == "exposure_s" and value is not None and value <= 0:
                raise ValueError("Die Belichtungszeit muss positiv sein.")
        elif name == "number":
            value = None if value in (None, "") else int(value)
        setattr(m, name, value)
        m.edited.add(name)
        self.reassign()

    def reassign(self) -> None:
        """Recompute all automatic reference suggestions (manual ones stay)."""
        self.project.assignments = assign.suggest_all(
            list(self.project.measurements.values()), self.project.assignments)

    def set_reference(self, mid: str, role: str, ref_id: Optional[str]) -> None:
        assignment = self.project.assignments.setdefault(mid, {})
        assign.set_manual(assignment, role, ref_id)
        self.project.assignments[mid] = assign.suggest_assignment(
            self.measurement(mid), self.project.measurements.values(), assignment)

    def reset_reference(self, mid: str, role: str) -> None:
        assignment = self.project.assignments.get(mid, {})
        assignment.pop(role, None)
        self.project.assignments[mid] = assign.suggest_assignment(
            self.measurement(mid), self.project.measurements.values(), assignment)

    def resolve_white_variant(self, variant: str) -> int:
        changed = assign.resolve_ambiguous_by_variant(
            self.project.assignments, self.project.measurements.values(), "white", variant)
        if changed:
            self.reassign()
        return changed

    def white_variants(self) -> list[str]:
        return sorted({m.variant for m in self.project.of_kind(Kind.WHITE) if m.variant})

    # ------------------------------------------------------------- raw data
    def roi_for(self, m: Measurement) -> Optional[Roi]:
        project = self.project
        bounds = project.rois.get(m.id) or project.global_roi
        return Roi(*bounds) if bounds else None

    def raw(self, m: Measurement) -> RawSpectrum:
        source = self.project.source_mode
        if source == SOURCE_DAT and m.dat_path is None:
            raise DataFormatError(
                f"{m.name}: kein Gerätespektrum vorhanden. Datenquelle „Kamerabild + ROI“ wählen.")
        if source == SOURCE_FRAME and m.image_path is None:
            raise DataFormatError(
                f"{m.name}: kein Kamerabild vorhanden. Datenquelle „Gerätespektrum“ wählen.")
        return self.provider.raw(m, source, self.roi_for(m), self.project.geometry)

    def _calibration_for(self, m: Measurement, size: int
                         ) -> tuple[Optional[WavelengthCalibration], str]:
        cal = self.project.calibration
        if not self.project.use_calibration or cal is None:
            return None, ""
        if cal.pixel_count != size:
            return None, ("Die Wellenlängenkalibrierung passt nicht zur Pixelzahl dieser "
                          "Messung; es wird die Geräteachse verwendet.")
        if cal.center_nm is not None and m.center_nm is not None \
                and abs(cal.center_nm - m.center_nm) > 1e-3:
            return None, (f"Die Kalibrierung gilt für {cal.center_nm:g} nm Zentralwellenlänge, "
                          f"die Messung wurde bei {m.center_nm:g} nm aufgenommen; es wird die "
                          "Geräteachse verwendet.")
        return cal, ""

    def axis(self, m: Measurement, raw: RawSpectrum) -> tuple[np.ndarray, str, list[str]]:
        """Wavelength axis: own calibration > instrument axis > pixel index."""
        cal, note = self._calibration_for(m, raw.counts.size)
        notes = [note] if note else []
        if cal is not None:
            return cal.wavelengths(), "nm", notes
        if raw.instrument_axis is not None:
            return raw.instrument_axis, "nm", notes
        notes.append("Keine Wellenlängenachse vorhanden; die Abszisse ist der Pixelindex.")
        return np.arange(raw.counts.size, dtype=float), "px", notes

    def raw_spectrum(self, mid: str) -> Spectrum:
        """Raw counts of one measurement as a displayable spectrum."""
        m = self.measurement(mid)
        raw = self.raw(m)
        x, unit, notes = self.axis(m, raw)
        return Spectrum(x, raw.counts, raw.sigma, unit, "Zählwerte", "Rohsignal",
                        (f"Rohdaten: {m.name}",), tuple(notes), {"measurement": mid})

    # ----------------------------------------------------------- resolution
    def _darks(self) -> list[Measurement]:
        return [m for m in self.project.of_kind(Kind.DARK)
                if not m.missing and m.exposure_s is not None]

    def _resolve(self, mid: str, needed: set[str]) -> dict[str, _Resolved]:
        sample = self.measurement(mid)
        assignment = self.project.assignments.get(mid, {})
        out: dict[str, _Resolved] = {"S": _Resolved("S", sample, exposure=sample.exposure_s)}
        wanted = set(needed)
        for dark, owner in _DARK_OWNER.items():
            if dark in wanted and owner != "S":
                wanted.add(owner)       # the owner's exposure defines the dark
        for name in ("t_B", "t_W"):
            if name in wanted:
                wanted.add(name[2:])
        for variable in ("B", "W", "D_S", "D_B", "D_W"):
            if variable not in wanted:
                continue
            choice = assignment.get(_VARIABLE_ROLES[variable])
            label = _ROLE_NAMES[variable]
            if choice is None or (choice.ref_id is None and choice.status != "interpolated"):
                reason = {"ambiguous": "mehrdeutig – bitte auf der Seite „Referenzen“ auswählen",
                          }.get(choice.status if choice else "", "nicht zugeordnet")
                if choice and choice.notes and choice.status != "ambiguous":
                    reason += f": {choice.notes[0]}"
                out[variable] = _Resolved(variable, reason=f"{label} {reason}")
                continue
            if choice.status == "interpolated":
                owner = out.get(_DARK_OWNER[variable])
                exposure = owner.exposure if owner else None
                darks = tuple(self._darks())
                if exposure is None or len({d.exposure_s for d in darks}) < 2:
                    out[variable] = _Resolved(variable, reason=f"{label}: kein Dunkelmodell möglich")
                else:
                    out[variable] = _Resolved(variable, None, darks, exposure,
                                              notes=tuple(choice.notes))
                continue
            ref = self.project.measurements.get(choice.ref_id or "")
            if ref is None or ref.missing:
                out[variable] = _Resolved(variable, reason=f"{label}: Datei nicht gefunden")
                continue
            notes = tuple(f"{label}: {n}" for n in choice.notes
                          if choice.status in ("mismatch",))
            if variable in _DARK_OWNER:
                owner = out.get(_DARK_OWNER[variable])
                owner_exposure = owner.exposure if owner else None
                if owner_exposure is not None and ref.exposure_s is not None and \
                        not assign.same_exposure(owner_exposure, ref.exposure_s):
                    notes += (f"{label}: Belichtung {format_exposure(ref.exposure_s)} passt "
                              f"nicht zur Messung ({format_exposure(owner_exposure)}); der "
                              "belichtungsabhängige Dunkelanteil wird falsch korrigiert.",)
            out[variable] = _Resolved(variable, ref, exposure=ref.exposure_s, notes=notes)
        return out

    def signature(self, mid: str, pipeline: Pipeline) -> tuple:
        """Fingerprint of everything the result depends on (no data loaded)."""
        project = self.project
        parts: list[Any] = [mid, pipeline.fingerprint(), project.source_mode,
                            project.allow_grid_interpolation,
                            project.calibration.key() if project.calibration
                            and project.use_calibration else None]
        geometry = project.geometry
        for variable, res in sorted(self._resolve(mid, pipeline.required_variables()).items()):
            members = (res.measurement,) if res.measurement else res.model_darks
            parts.append((variable, res.exposure, res.reason, tuple(
                (m.id, m.exposure_s, m.center_nm,
                 self.provider.signature(m, project.source_mode, self.roi_for(m), geometry))
                for m in members)))
        return tuple(parts)

    # ------------------------------------------------------------ evaluation
    def _dark_model(self, darks: Sequence[Measurement], exposure: float
                    ) -> tuple[np.ndarray, list[str]]:
        """Per-pixel linear dark model D(t) = offset + rate * t."""
        by_time: dict[float, list[np.ndarray]] = {}
        for d in darks:
            by_time.setdefault(float(d.exposure_s), []).append(self.raw(d).counts)  # type: ignore[arg-type]
        times = np.array(sorted(by_time))
        stack = np.array([np.mean(by_time[t], axis=0) for t in times])
        slope, offset = np.polyfit(times, stack, 1)
        model = offset + slope * exposure
        residual = stack - (offset[None, :] + slope[None, :] * times[:, None])
        notes = [f"Dunkelsignal für {format_exposure(exposure)} aus einem linearen Modell "
                 f"({', '.join(format_exposure(t) for t in times)}) berechnet; mittlerer Sockel "
                 f"{np.mean(offset):.1f} Zählwerte, Rate {np.mean(slope):.2f} Zählwerte/s."]
        if times.size > 2:
            notes.append(f"Abweichung der Dunkelmessungen vom linearen Modell: bis "
                         f"{np.max(np.abs(residual.mean(axis=1))):.1f} Zählwerte im Mittel.")
        if not times.min() <= exposure <= times.max():
            notes.append("Die Belichtungszeit liegt außerhalb der gemessenen Dunkelzeiten "
                         "(Extrapolation).")
        return model, notes

    def inputs(self, mid: str, needed: Optional[set[str]] = None) -> Inputs:
        """Load and check all data a pipeline needs for measurement ``mid``."""
        sample = self.measurement(mid)
        resolved = self._resolve(mid, needed if needed is not None else set(_VARIABLE_ROLES))
        raw_sample = self.raw(sample)
        x, unit, notes = self.axis(sample, raw_sample)
        inputs = Inputs(x=x, x_unit=unit, warnings=list(notes))
        inputs.arrays["S"], inputs.sigmas["S"] = raw_sample.counts, raw_sample.sigma
        inputs.sources["S"], inputs.identity["S"] = sample.name, sample.id
        if sample.exposure_s is not None:
            inputs.exposures["S"] = sample.exposure_s
        else:
            inputs.unavailable["S"] = "Belichtungszeit der Probe unbekannt"
        self._saturation_note(inputs, "Probe", raw_sample)
        for variable, res in resolved.items():
            if variable == "S":
                continue
            if res.reason:
                inputs.unavailable[variable] = res.reason
                continue
            inputs.warnings.extend(res.notes)
            if res.measurement is None:
                model, model_notes = self._dark_model(res.model_darks, res.exposure or 0.0)
                array, sigma = model, None
                inputs.warnings.extend(f"{_ROLE_NAMES[variable]}: {n}" for n in model_notes)
                inputs.sources[variable] = (
                    f"lineares Dunkelmodell für {format_exposure(res.exposure)}")
                inputs.identity[variable] = f"model@{res.exposure}"
            else:
                ref = res.measurement
                raw = self.raw(ref)
                array, sigma = raw.counts, raw.sigma
                inputs.sources[variable] = ref.name
                inputs.identity[variable] = ref.id
                self._saturation_note(inputs, _ROLE_NAMES[variable], raw)
                if variable in ("B", "W"):
                    checked = self._match_grid(sample, raw_sample, ref, raw, variable, inputs)
                    if checked is None:
                        continue
                    array, sigma = checked
                    if ref.exposure_s is not None:
                        inputs.exposures[variable] = ref.exposure_s
                    else:
                        inputs.unavailable[f"t_{variable}"] = "Belichtungszeit unbekannt"
            if array.shape != raw_sample.counts.shape:
                inputs.unavailable[variable] = (
                    f"{_ROLE_NAMES[variable]} hat {array.size} statt "
                    f"{raw_sample.counts.size} Pixel")
                continue
            inputs.arrays[variable], inputs.sigmas[variable] = array, sigma
        return inputs

    @staticmethod
    def _saturation_note(inputs: Inputs, label: str, raw: RawSpectrum) -> None:
        if raw.saturated_pixels:
            inputs.warnings.append(
                f"{label}: {raw.saturated_pixels} gesättigte Pixel in der ROI – die "
                "betroffenen Spalten sind nicht mehr proportional zur Lichtmenge.")

    def _match_grid(self, sample: Measurement, raw_sample: RawSpectrum, ref: Measurement,
                    raw: RawSpectrum, variable: str, inputs: Inputs
                    ) -> Optional[tuple[np.ndarray, Optional[np.ndarray]]]:
        """Ensure a reference lives on the sample's wavelength grid."""
        label = _ROLE_NAMES[variable]
        same_grid = raw.counts.shape == raw_sample.counts.shape
        if same_grid and raw.instrument_axis is not None and raw_sample.instrument_axis is not None:
            same_grid = bool(np.allclose(raw.instrument_axis, raw_sample.instrument_axis,
                                         rtol=0, atol=1e-6))
        elif same_grid and sample.center_nm is not None and ref.center_nm is not None:
            same_grid = abs(sample.center_nm - ref.center_nm) < 1e-3
        if same_grid:
            return raw.counts, raw.sigma
        if not self.project.allow_grid_interpolation or raw.instrument_axis is None \
                or raw_sample.instrument_axis is None:
            inputs.unavailable[variable] = (
                f"{label} liegt auf einem anderen Wellenlängengitter (andere "
                "Spektrometereinstellung). Passende Referenz zuordnen oder die "
                "Gitter-Interpolation ausdrücklich freigeben.")
            return None
        array = np.interp(raw_sample.instrument_axis, raw.instrument_axis, raw.counts,
                          left=np.nan, right=np.nan)
        outside = int(np.count_nonzero(~np.isfinite(array)))
        inputs.warnings.append(
            f"{label} wurde linear auf das Gitter der Probe interpoliert; {outside} Punkte "
            "außerhalb des Überlapps bleiben ungültig. Unterschiedliche Gitterstellungen "
            "haben auch unterschiedliche Geräteempfindlichkeit.")
        return array, None

    def pipelines(self) -> list[Pipeline]:
        return self._builtin + self.project.user_pipelines

    def pipeline(self, key: Optional[str] = None) -> Pipeline:
        key = key or self.project.active_pipeline
        for p in self.pipelines():
            if p.key == key:
                return p
        return self._builtin[0]

    def compute(self, mid: str, pipeline: Optional[Pipeline] = None) -> Result:
        """Evaluate a pipeline for one measurement (cached by signature)."""
        pipeline = pipeline or self.pipeline()
        key = self.signature(mid, pipeline)
        with self._lock:
            cached = self._results.get(key)
            if cached is not None:
                self._results.move_to_end(key)
                self.result_hits += 1
                return cached
            self.result_misses += 1
        result = run_pipeline(pipeline, self.inputs(mid, pipeline.required_variables()))
        result.spectrum.meta["measurement"] = mid
        with self._lock:
            self._results[key] = result
            while len(self._results) > 3000:
                self._results.popitem(last=False)
        return result

    def compute_many(self, ids: Sequence[str], pipeline: Optional[Pipeline] = None,
                     progress: Optional[Callable[[int, int, str], None]] = None,
                     cancelled: Optional[Callable[[], bool]] = None,
                     workers: Optional[int] = None) -> dict[str, Result | Exception]:
        """Batch evaluation. Frames are decoded in parallel threads (zlib and
        NumPy release the GIL); ``.dat`` based evaluation is run serially
        because it takes well below a millisecond per spectrum."""
        pipeline = pipeline or self.pipeline()
        out: dict[str, Result | Exception] = {}
        total = len(ids)

        def one(mid: str) -> Result | Exception:
            try:
                return self.compute(mid, pipeline)
            except (PipelineError, DataFormatError, ValueError, OSError) as exc:
                return exc

        parallel = self.project.source_mode == SOURCE_FRAME and total > 2
        if not parallel:
            for index, mid in enumerate(ids):
                if cancelled is not None and cancelled():
                    break
                out[mid] = one(mid)
                if progress is not None:
                    progress(index + 1, total, mid)
            return out
        import os
        workers = workers or min(8, os.cpu_count() or 2)
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {pool.submit(one, mid): mid for mid in ids}
            done = 0
            for future in as_completed(futures):
                mid = futures[future]
                out[mid] = future.result()
                done += 1
                if progress is not None:
                    progress(done, total, mid)
                if cancelled is not None and cancelled():
                    for pending in futures:
                        pending.cancel()
                    break
        return {mid: out[mid] for mid in ids if mid in out}

    # ----------------------------------------------------------- calibration
    def lamp_signal(self, mid: str) -> tuple[np.ndarray, Optional[np.ndarray], list[str]]:
        """Raw lamp spectrum (no corrections needed for line positions)."""
        m = self.measurement(mid)
        raw = self.raw(m)
        notes = []
        if raw.saturated_pixels:
            notes.append(f"{raw.saturated_pixels} gesättigte Pixel in der ROI: gesättigte "
                         "Linien haben verfälschte Schwerpunkte.")
        return raw.counts, raw.instrument_axis, notes

    def catalog(self, lamp: str) -> list[float]:
        lines = set(LAMP_LINES.get(lamp, LAMP_LINES["Ne-Ar"])) | set(self.project.custom_lines_nm)
        return sorted(lines)

    def auto_calibrate(self, mid: str, degree: int = 3) -> AutoCalibrationResult:
        m = self.measurement(mid)
        signal, axis, notes = self.lamp_signal(mid)
        if axis is None:
            raise DataFormatError(
                "Für die automatische Zuordnung wird eine Näherungsachse (.dat) benötigt. "
                "Linien bitte manuell zuordnen.")
        result = auto_calibrate(signal, axis, self.catalog(m.lamp or "Ne-Ar"), degree,
                                center_nm=m.center_nm, source=mid, lamp=m.lamp or "Ne-Ar")
        result.notes.extend(notes)
        return result

    def set_calibration(self, calibration: Optional[WavelengthCalibration],
                        use: bool = True) -> None:
        self.project.calibration = calibration
        self.project.use_calibration = bool(calibration) and use

    # ---------------------------------------------------------------- report
    def report(self) -> str:
        """German plain-text status report of the project (quality check)."""
        project = self.project
        lines = ["NANOPLASMONIK-ANALYZER – PROJEKTBERICHT", "=" * 60]
        counts: dict[Kind, int] = {}
        for m in project.measurements.values():
            counts[m.kind] = counts.get(m.kind, 0) + 1
        lines.append("Dateien: " + ", ".join(
            f"{n} × {KIND_LABELS[k]}" for k, n in counts.items()))
        lines.append(f"Datenquelle: {'Gerätespektrum (.dat)' if project.source_mode == SOURCE_DAT else 'Kamerabild + ROI'}")
        if project.global_roi:
            lines.append(f"Gemeinsame ROI: Zeilen {project.global_roi[0]} … {project.global_roi[1]}")
        if project.geometry.active:
            lines.append("Geometrische Entzerrung: aktiv")
        lines += ["", *calibration_summary(project.calibration if project.use_calibration else None)]
        pipeline = self.pipeline()
        lines += ["", f"Rechenvorschrift: {pipeline.name}"]
        from .pipeline import describe
        lines += ["  " + text for text in describe(pipeline)]
        roles = pipeline.required_roles()
        open_items = assign.unresolved(
            {mid: a for mid, a in project.assignments.items()
             if project.measurements[mid].kind is Kind.SAMPLE}, roles)
        lines += ["", f"Offene Referenzzuordnungen für diese Rechenvorschrift: {len(open_items)}"]
        for mid, role, choice in open_items[:30]:
            lines.append(f"  {project.measurements[mid].name}: {assign.ROLE_LABELS[role]} – "
                         f"{assign.STATUS_LABELS[choice.status]}")
        flagged = [m for m in project.measurements.values() if m.issues or m.missing]
        lines += ["", f"Messungen mit Hinweisen: {len(flagged)}"]
        for m in flagged[:60]:
            issues = (["Datei fehlt"] if m.missing else []) + m.issues
            lines.append(f"  {m.name}: " + "; ".join(issues))
        if project.migration_notes:
            lines += ["", "Hinweise zur Projektübernahme:"] + [
                "  " + n for n in project.migration_notes]
        lines += ["", "Wichtig: Dunkelfeld-Streuspektren sind relative Größen. −log₁₀ eines "
                  "Streuverhältnisses ist keine Extinktion."]
        return "\n".join(lines)
