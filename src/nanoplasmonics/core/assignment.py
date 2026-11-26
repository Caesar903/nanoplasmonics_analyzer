"""Suggest background, white-light and dark references for each sample.

Every suggestion carries a status so that the GUI never has to guess
silently:

``ok``          exactly one fully compatible candidate
``ambiguous``   several equally suitable candidates - the user must choose
``mismatch``    best candidate deviates (exposure, polarisation, ...)
``interpolated``no dark with this exposure; a linear dark model is used
``missing``     no candidate at all
``manual``      chosen by the user
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable, Optional

from .labels import POLARIZATION_LABELS, format_exposure
from .models import Kind, Measurement

ROLES = ("background", "white", "dark", "dark_background", "dark_white")
ROLE_LABELS = {
    "background": "Untergrund (B)",
    "white": "Weißlicht (W)",
    "dark": "Dunkel zur Probe (D_S)",
    "dark_background": "Dunkel zum Untergrund (D_B)",
    "dark_white": "Dunkel zum Weißlicht (D_W)",
}
STATUS_LABELS = {
    "ok": "eindeutig", "ambiguous": "mehrdeutig", "mismatch": "abweichend",
    "interpolated": "interpoliert", "missing": "fehlt", "manual": "manuell",
}
EXPOSURE_TOLERANCE = 1e-6


@dataclass
class RefChoice:
    """Reference selected for one role of one sample."""

    ref_id: Optional[str] = None
    status: str = "missing"
    candidates: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"ref_id": self.ref_id, "status": self.status,
                "candidates": list(self.candidates), "notes": list(self.notes)}

    @classmethod
    def from_dict(cls, data: dict) -> "RefChoice":
        return cls(data.get("ref_id"), data.get("status", "missing"),
                   list(data.get("candidates", [])), list(data.get("notes", [])))


Assignment = dict[str, RefChoice]


def same_exposure(a: Optional[float], b: Optional[float]) -> bool:
    return a is not None and b is not None and abs(a - b) <= EXPOSURE_TOLERANCE * max(a, b, 1.0)


def _deviations(target: Measurement, ref: Measurement, need_exposure: bool,
                need_polarization: bool) -> tuple[list[str], bool]:
    """Describe how ``ref`` deviates from ``target``; flag hard conflicts."""
    notes: list[str] = []
    hard = False
    if target.center_nm is not None and ref.center_nm is not None \
            and abs(target.center_nm - ref.center_nm) > 1e-3:
        notes.append(f"Zentralwellenlänge {ref.center_nm:g} nm statt {target.center_nm:g} nm")
        hard = True
    elif target.center_nm is None or ref.center_nm is None:
        notes.append("Zentralwellenlänge unbekannt – Kompatibilität nicht prüfbar")
    if need_polarization and ref.polarization is not target.polarization:
        notes.append(f"Polarisation {POLARIZATION_LABELS[ref.polarization]} statt "
                     f"{POLARIZATION_LABELS[target.polarization]}")
    if need_exposure and not same_exposure(target.exposure_s, ref.exposure_s):
        notes.append(f"Belichtung {format_exposure(ref.exposure_s)} statt "
                     f"{format_exposure(target.exposure_s)}")
    if target.instrument_roi and ref.instrument_roi and target.instrument_roi != ref.instrument_roi:
        notes.append("Geräte-ROI verschieden")
    if (target.position is not None and ref.position is not None
            and abs(target.position - ref.position) > 1e-6 and ref.kind is not Kind.DARK):
        notes.append("Messposition verschieden")
    return notes, hard


def _choose(target: Measurement, candidates: list[Measurement], need_exposure: bool,
            need_polarization: bool) -> RefChoice:
    usable: list[tuple[int, Measurement, list[str]]] = []
    for ref in candidates:
        if ref.id == target.id or ref.missing:
            continue
        notes, hard = _deviations(target, ref, need_exposure, need_polarization)
        if not hard:
            usable.append((len(notes), ref, notes))
    if not usable:
        return RefChoice()
    best = min(score for score, _, _ in usable)
    top = [(ref, notes) for score, ref, notes in usable if score == best]
    ids = [ref.id for _, ref, _ in sorted(usable, key=lambda item: item[0])]
    if len(top) > 1:
        variants = sorted({ref.variant or ref.name for ref, _ in top})
        return RefChoice(None, "ambiguous", ids,
                         [f"{len(top)} gleichwertige Kandidaten: " + ", ".join(variants)])
    ref, notes = top[0]
    return RefChoice(ref.id, "mismatch" if notes else "ok", ids, notes)


def _choose_dark(owner: Optional[Measurement], darks: list[Measurement]) -> RefChoice:
    """Dark frames must match the exposure time; the grating is irrelevant."""
    if owner is None:
        return RefChoice(None, "missing", [], ["zugehörige Messung nicht zugeordnet"])
    usable = [d for d in darks if not d.missing and d.id != owner.id]
    exact = [d for d in usable if same_exposure(d.exposure_s, owner.exposure_s)]
    ids = [d.id for d in exact] + [d.id for d in usable if d not in exact]
    if len(exact) == 1:
        return RefChoice(exact[0].id, "ok", ids)
    if len(exact) > 1:
        return RefChoice(None, "ambiguous", ids,
                         [f"{len(exact)} Dunkelmessungen mit {format_exposure(owner.exposure_s)}"])
    distinct = {round(d.exposure_s, 9) for d in usable if d.exposure_s is not None}
    if owner.exposure_s is not None and len(distinct) >= 2:
        lo, hi = min(distinct), max(distinct)
        note = (f"keine Dunkelmessung mit {format_exposure(owner.exposure_s)}; lineares "
                f"Dunkelmodell aus {len(distinct)} Belichtungszeiten")
        if not lo <= owner.exposure_s <= hi:
            note += " (Extrapolation!)"
        return RefChoice(None, "interpolated", ids, [note])
    if usable:
        return RefChoice(None, "missing", ids,
                         ["keine Dunkelmessung mit passender Belichtungszeit"])
    return RefChoice()


def suggest_assignment(sample: Measurement, measurements: Iterable[Measurement],
                       previous: Optional[Assignment] = None) -> Assignment:
    """Suggest all reference roles for ``sample``; manual choices are kept."""
    pool = [m for m in measurements if m.is_spectral]
    by_id = {m.id: m for m in pool}
    by_kind = {kind: [m for m in pool if m.kind is kind]
               for kind in (Kind.BACKGROUND, Kind.WHITE, Kind.DARK)}
    previous = previous or {}

    def keep(role: str) -> Optional[RefChoice]:
        old = previous.get(role)
        if old and old.status == "manual" and (old.ref_id is None or old.ref_id in by_id):
            return old
        return None

    result: Assignment = {}
    not_applicable = RefChoice(None, "missing", [], ["für diesen Messtyp nicht anwendbar"])
    if sample.kind in (Kind.SAMPLE, Kind.UNKNOWN):
        # A background shares illumination and exposure with the sample.
        result["background"] = keep("background") or _choose(
            sample, by_kind[Kind.BACKGROUND], need_exposure=True, need_polarization=True)
        # A white-light reference is normally recorded with a much shorter
        # exposure; that is expected and handled by exposure normalisation.
        result["white"] = keep("white") or _choose(
            sample, by_kind[Kind.WHITE], need_exposure=False, need_polarization=True)
    elif sample.kind is Kind.WHITE:
        # Transmission-type evaluation: white light with sample (S) against
        # white light without sample (W). Only other variants qualify.
        others = [m for m in by_kind[Kind.WHITE] if m.variant != sample.variant]
        result["background"] = keep("background") or not_applicable
        result["white"] = keep("white") or _choose(
            sample, others, need_exposure=True, need_polarization=True)
    else:
        result["background"] = keep("background") or not_applicable
        result["white"] = keep("white") or not_applicable
    owners = {
        "dark": sample,
        "dark_background": by_id.get(result["background"].ref_id or ""),
        "dark_white": by_id.get(result["white"].ref_id or ""),
    }
    for role, owner in owners.items():
        result[role] = keep(role) or _choose_dark(owner, by_kind[Kind.DARK])
    return result


def suggest_all(measurements: list[Measurement],
                previous: Optional[dict[str, Assignment]] = None) -> dict[str, Assignment]:
    """Suggest references for every sample-like measurement."""
    previous = previous or {}
    targets = [m for m in measurements if m.is_spectral and m.kind is not Kind.DARK]
    return {m.id: suggest_assignment(m, measurements, previous.get(m.id)) for m in targets}


def set_manual(assignment: Assignment, role: str, ref_id: Optional[str]) -> None:
    """Record a user decision for one role."""
    old = assignment.get(role, RefChoice())
    assignment[role] = RefChoice(ref_id, "manual", old.candidates,
                                 ["vom Benutzer festgelegt"])


def resolve_ambiguous_by_variant(assignments: dict[str, Assignment],
                                 measurements: Iterable[Measurement], role: str,
                                 variant: str) -> int:
    """Resolve ambiguous choices by picking the candidate with ``variant``.

    Returns the number of assignments changed. Used for the common case of
    'white light with / without sample' being recorded side by side.
    """
    by_id = {m.id: m for m in measurements}
    changed = 0
    for assignment in assignments.values():
        choice = assignment.get(role)
        if not choice or choice.status != "ambiguous":
            continue
        matches = [c for c in choice.candidates
                   if c in by_id and by_id[c].variant == variant]
        # Candidates are ordered by suitability; take the best of the variant.
        if matches:
            assignment[role] = RefChoice(matches[0], "manual", choice.candidates,
                                         [f"Variante „{variant}“ für alle gewählt"])
            changed += 1
    return changed


def unresolved(assignments: dict[str, Assignment], roles: Iterable[str]
               ) -> list[tuple[str, str, RefChoice]]:
    """All (measurement id, role, choice) needing attention for ``roles``."""
    out = []
    for mid, assignment in assignments.items():
        for role in roles:
            choice = assignment.get(role)
            if choice is None or choice.status in ("ambiguous", "missing"):
                out.append((mid, role, choice or RefChoice()))
    return out
