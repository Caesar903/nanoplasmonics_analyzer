"""Configurable processing pipeline with provenance.

A pipeline is an ordered list of steps. ``formula`` steps evaluate a safe
expression of the measured spectra; the remaining step types are generic
one-dimensional operations. Every step returns a record describing what was
done, so that the history of each result stays traceable.

Variables available in formulas
-------------------------------
``S, B, W``          mean detector counts of sample, background, white light
``D_S, D_B, D_W``    dark counts recorded with the exposure time of S, B, W
``D``                alias of ``D_S``
``t_S, t_B, t_W``    exposure times in seconds
``lam``              wavelength axis in nm (``λ`` may be typed as well)
``R``                result of the preceding step
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Any, Callable, Optional

import numpy as np
from scipy.ndimage import gaussian_filter1d, uniform_filter1d
from scipy.signal import savgol_filter

from .expression import DIMENSIONLESS, Dimension, Expression, ExpressionError
from .models import Spectrum

ARRAY_VARIABLES = ("S", "B", "W", "D_S", "D_B", "D_W")
VARIABLE_HELP = {
    "S": "Probenmessung (mittlere Zählwerte je Pixel)",
    "B": "Untergrundmessung",
    "W": "Weißlichtreferenz",
    "D_S": "Dunkelmessung mit der Belichtungszeit der Probe",
    "D_B": "Dunkelmessung mit der Belichtungszeit des Untergrunds",
    "D_W": "Dunkelmessung mit der Belichtungszeit des Weißlichts",
    "D": "Kurzform für D_S",
    "t_S": "Belichtungszeit der Probe in s",
    "t_B": "Belichtungszeit des Untergrunds in s",
    "t_W": "Belichtungszeit des Weißlichts in s",
    "lam": "Wellenlänge in nm (auch λ)",
    "R": "Ergebnis des vorherigen Schritts",
}
ALLOWED_NAMES = set(VARIABLE_HELP)
_OWNER = {"S": "S", "B": "B", "W": "W", "D_S": "S", "D_B": "B", "D_W": "W"}


class PipelineError(ValueError):
    """A pipeline cannot be evaluated (German message for the user)."""


@dataclass
class Step:
    kind: str
    params: dict[str, Any] = field(default_factory=dict)
    enabled: bool = True

    def to_dict(self) -> dict:
        return {"kind": self.kind, "params": dict(self.params), "enabled": self.enabled}

    @classmethod
    def from_dict(cls, data: dict) -> "Step":
        return cls(data["kind"], dict(data.get("params", {})), bool(data.get("enabled", True)))


@dataclass
class Pipeline:
    key: str
    name: str
    steps: list[Step]
    description: str = ""
    quantity: str = ""          # y-axis quantity (German); empty = automatic
    builtin: bool = False

    def to_dict(self) -> dict:
        return {"key": self.key, "name": self.name, "description": self.description,
                "quantity": self.quantity, "steps": [s.to_dict() for s in self.steps]}

    @classmethod
    def from_dict(cls, data: dict, builtin: bool = False) -> "Pipeline":
        return cls(data["key"], data["name"], [Step.from_dict(s) for s in data["steps"]],
                   data.get("description", ""), data.get("quantity", ""), builtin)

    def copy(self, key: str, name: str) -> "Pipeline":
        return Pipeline(key, name, [Step.from_dict(s.to_dict()) for s in self.steps],
                        self.description, self.quantity, False)

    def fingerprint(self) -> str:
        """Hash of everything that influences the numerical result."""
        payload = json.dumps([s.to_dict() for s in self.steps if s.enabled], sort_keys=True)
        return hashlib.sha1(payload.encode()).hexdigest()[:16]

    def active_steps(self) -> list[Step]:
        return [s for s in self.steps if s.enabled]

    def required_variables(self) -> set[str]:
        names: set[str] = set()
        for step in self.active_steps():
            if step.kind == "formula":
                try:
                    names |= Expression(step.params.get("expression", ""), ALLOWED_NAMES).names
                except ExpressionError:
                    continue
        if "D" in names:
            names = (names - {"D"}) | {"D_S"}
        return names - {"R", "lam"}

    def required_roles(self) -> set[str]:
        """Reference roles (see ``assignment.ROLES``) the pipeline needs."""
        mapping = {"B": "background", "W": "white", "D_S": "dark",
                   "D_B": "dark_background", "D_W": "dark_white",
                   "t_B": "background", "t_W": "white"}
        return {mapping[v] for v in self.required_variables() if v in mapping}


@dataclass
class Inputs:
    """Resolved data for one evaluation of a pipeline."""

    x: np.ndarray
    x_unit: str = "nm"
    arrays: dict[str, np.ndarray] = field(default_factory=dict)
    sigmas: dict[str, Optional[np.ndarray]] = field(default_factory=dict)
    exposures: dict[str, float] = field(default_factory=dict)   # keys S, B, W
    sources: dict[str, str] = field(default_factory=dict)       # variable -> description
    identity: dict[str, str] = field(default_factory=dict)      # variable -> data identity
    warnings: list[str] = field(default_factory=list)
    unavailable: dict[str, str] = field(default_factory=dict)   # variable -> reason


@dataclass(frozen=True)
class StepRecord:
    index: int
    kind: str
    description: str
    warnings: tuple[str, ...] = ()


@dataclass
class Result:
    spectrum: Spectrum
    records: list[StepRecord]
    pipeline: Pipeline
    inputs: dict[str, str]
    exposures: dict[str, float]
    formula_tex: list[str]

    @property
    def warnings(self) -> tuple[str, ...]:
        return self.spectrum.warnings

    def history_text(self) -> str:
        return "\n".join(f"{r.index}. {r.description}" for r in self.records)


@dataclass
class _State:
    x: np.ndarray
    y: Optional[np.ndarray]
    sigma: Optional[np.ndarray]
    dimension: Dimension
    unit: str
    x_unit: str


StepFunction = Callable[[_State, dict, Inputs], tuple[str, list[str]]]


def _count(n: int, total: int) -> str:
    return f"{n} von {total} Punkten"


def parse_ranges(text: str) -> list[tuple[float, float]]:
    """Parse '500-520; 780-800' into [(500, 520), (780, 800)]."""
    ranges = []
    for part in str(text).replace(",", ".").split(";"):
        part = part.strip()
        if not part:
            continue
        pieces = [p for p in part.replace("…", "-").replace("–", "-").replace("..", "-")
                  .split("-") if p.strip()]
        if len(pieces) != 2:
            raise PipelineError(f"Bereich „{part}“ nicht lesbar (Form: 500-520; 780-800).")
        lo, hi = sorted(float(p) for p in pieces)
        ranges.append((lo, hi))
    return ranges


def _range_mask(x: np.ndarray, ranges: list[tuple[float, float]]) -> np.ndarray:
    mask = np.zeros(x.shape, dtype=bool)
    for lo, hi in ranges:
        mask |= (x >= lo) & (x <= hi)
    return mask


def _formula(state: _State, params: dict, inputs: Inputs) -> tuple[str, list[str]]:
    try:
        expr = Expression(str(params.get("expression", "")), ALLOWED_NAMES)
    except ExpressionError as exc:
        raise PipelineError(str(exc)) from exc
    names = set(expr.names)
    if "R" in names and state.y is None:
        raise PipelineError("Die Größe R ist erst ab dem zweiten Schritt verfügbar.")
    env: dict[str, Any] = {"lam": state.x}
    dims: dict[str, Dimension] = {"lam": DIMENSIONLESS}
    if state.y is not None:
        env["R"], dims["R"] = state.y, state.dimension
    missing = []
    for name in sorted(names - {"R", "lam"}):
        actual = "D_S" if name == "D" else name
        if actual.startswith("t_"):
            owner = actual[2:]
            if owner not in inputs.exposures:
                missing.append(f"{name} – {VARIABLE_HELP[actual]} "
                               f"({inputs.unavailable.get(owner, 'unbekannt')})")
                continue
            env[name], dims[name] = inputs.exposures[owner], Dimension(time=Fraction(1))
        elif actual in inputs.arrays:
            array = inputs.arrays[actual]
            if state.y is not None and array.shape != state.y.shape:
                raise PipelineError(
                    f"{name} hat nach den vorherigen Schritten eine andere Länge als R. "
                    "Zuschneiden oder Interpolieren erst nach den Formeln anwenden.")
            env[name] = array
            exposure = inputs.exposures.get(_OWNER[actual])
            dims[name] = Dimension(Fraction(1), Fraction(0),
                                   frozenset([exposure]) if exposure is not None else frozenset())
        else:
            reason = inputs.unavailable.get(actual, "nicht zugeordnet")
            missing.append(f"{name} – {VARIABLE_HELP[actual]} ({reason})")
    if missing:
        raise PipelineError("Für die Formel fehlen: " + "; ".join(missing) + ".")
    value = expr.evaluate(env)
    y = np.array(np.broadcast_to(np.asarray(value, dtype=float), state.x.shape))
    analysis = expr.analyze(dims)
    warnings = list(analysis.warnings)
    # Uncertainty: variables that share the same underlying data are varied together.
    groups: dict[str, list[str]] = {}
    for name in names - {"R", "lam"}:
        actual = "D_S" if name == "D" else name
        if actual in inputs.arrays and inputs.sigmas.get(actual) is not None:
            groups.setdefault(inputs.identity.get(actual, actual), []).append(name)
    sigma_groups = [(tuple(members), inputs.sigmas["D_S" if members[0] == "D" else members[0]])
                    for members in groups.values()]
    if "R" in names and state.sigma is not None:
        sigma_groups.append((("R",), state.sigma))
    sigma = expr.propagate(env, sigma_groups) if sigma_groups else None
    if "R" in names and state.sigma is None and sigma is not None and state.y is not None:
        sigma = None  # contribution of R unknown -> do not report a partial value
    invalid = ~np.isfinite(y)
    previously = ~np.isfinite(state.y) if state.y is not None else np.zeros_like(invalid)
    new_invalid = int(np.count_nonzero(invalid & ~previously))
    if new_invalid:
        warnings.append(
            f"{_count(new_invalid, y.size)} sind mathematisch nicht definiert (Division "
            "durch 0 oder Logarithmus einer nicht positiven Zahl). Sie werden als ungültig "
            "markiert und weder ersetzt noch begrenzt.")
    y[invalid] = np.nan
    if sigma is not None:
        sigma = np.where(invalid, np.nan, sigma)
    dim = analysis.dimension
    if dim.same_unit(DIMENSIONLESS) and len(dim.raw_exposures) > 1 and \
            not any(n.startswith("t_") for n in names):
        warnings.append(
            "Das Verhältnis enthält Messungen mit unterschiedlicher Belichtungszeit ohne "
            "Zeitnormierung; der Zahlenwert trägt einen konstanten Faktor (die Kurvenform "
            "bleibt unverändert).")
    state.y, state.sigma, state.dimension, state.unit = y, sigma, dim, dim.unit_text()
    return f"Formel: R = {expr.pretty()}", warnings


def _crop(state: _State, params: dict, inputs: Inputs) -> tuple[str, list[str]]:
    lo = float(params.get("min", -np.inf))
    hi = float(params.get("max", np.inf))
    if not lo < hi:
        raise PipelineError("Zuschneiden: Die untere Grenze muss kleiner als die obere sein.")
    mask = (state.x >= lo) & (state.x <= hi)
    if mask.sum() < 2:
        raise PipelineError("Zuschneiden: Im gewählten Bereich liegen keine Daten.")
    state.x, state.y = state.x[mask], state.y[mask]
    if state.sigma is not None:
        state.sigma = state.sigma[mask]
    return f"Bereich {lo:g} … {hi:g} {state.x_unit} ({int(mask.sum())} Punkte)", []


def _finite_segments(valid: np.ndarray) -> list[slice]:
    edges = np.flatnonzero(np.diff(np.r_[False, valid, False].astype(np.int8)))
    return [slice(a, b) for a, b in zip(edges[::2], edges[1::2])]


def _smooth(state: _State, params: dict, inputs: Inputs) -> tuple[str, list[str]]:
    method = params.get("method", "savgol")
    window = int(params.get("window", 21))
    order = int(params.get("order", 3))
    if window < 3:
        raise PipelineError("Glättung: Die Fensterbreite muss mindestens 3 Punkte betragen.")
    if method == "savgol":
        window |= 1
        if order >= window:
            raise PipelineError("Glättung: Die Polynomordnung muss kleiner als das Fenster sein.")
    y = state.y.copy()
    skipped = 0
    for segment in _finite_segments(np.isfinite(y)):
        part = y[segment]
        if part.size < window:
            skipped += part.size
            continue
        if method == "savgol":
            y[segment] = savgol_filter(part, window, order, mode="interp")
        elif method == "moving":
            y[segment] = uniform_filter1d(part, window, mode="nearest")
        elif method == "gauss":
            y[segment] = gaussian_filter1d(part, window / 2.355, mode="nearest")
        else:
            raise PipelineError(f"Unbekannte Glättungsmethode: {method}")
    state.y = y
    step_nm = float(np.median(np.abs(np.diff(state.x)))) if state.x.size > 1 else 0.0
    names = {"savgol": f"Savitzky-Golay (Ordnung {order})", "moving": "gleitender Mittelwert",
             "gauss": "Gauß-Filter (Fenster = Halbwertsbreite)"}
    warnings = [f"Glättung über {window} Punkte (≈ {window * step_nm:.2f} {state.x_unit}): "
                "Strukturen, die schmaler sind, werden abgeflacht und verbreitert."]
    if skipped:
        warnings.append(f"{skipped} Punkte in zu kurzen gültigen Abschnitten blieben ungeglättet.")
    if state.sigma is not None:
        state.sigma = None
        warnings.append("Nach der Glättung sind benachbarte Punkte korreliert; die "
                        "Unsicherheit wird nicht weitergeführt.")
    return f"Glättung: {names[method]}, {window} Punkte", warnings


def _baseline(state: _State, params: dict, inputs: Inputs) -> tuple[str, list[str]]:
    method = params.get("method", "constant")
    warnings: list[str] = []
    finite = np.isfinite(state.y)
    if method == "minimum":
        if not finite.any():
            raise PipelineError("Basislinie: Das Spektrum enthält keine gültigen Punkte.")
        level = float(np.min(state.y[finite]))
        state.y = state.y - level
        warnings.append("Das Minimum als Basislinie ist durch Rauschen systematisch zu tief; "
                        "das Ergebnis ist nach oben verschoben.")
        return f"Basislinie: Minimum ({level:.6g}) abgezogen", warnings
    ranges = parse_ranges(params.get("ranges", ""))
    if not ranges:
        raise PipelineError("Basislinie: Mindestens ein Stützbereich ist erforderlich.")
    mask = _range_mask(state.x, ranges) & finite
    degree = {"constant": 0, "linear": 1, "polynomial": int(params.get("degree", 2))}.get(method)
    if degree is None:
        raise PipelineError(f"Unbekannte Basislinienmethode: {method}")
    if mask.sum() < degree + 2:
        raise PipelineError("Basislinie: Zu wenige gültige Punkte in den Stützbereichen.")
    if degree > 0 and len(ranges) < 2 and method == "linear":
        warnings.append("Lineare Basislinie aus nur einem Stützbereich: Die Steigung wird "
                        "über den Bereich hinaus extrapoliert.")
    center = float(np.mean(state.x))
    coeff = np.polyfit(state.x[mask] - center, state.y[mask], degree)
    state.y = state.y - np.polyval(coeff, state.x - center)
    text = "; ".join(f"{lo:g}–{hi:g}" for lo, hi in ranges)
    label = {0: "konstant", 1: "linear"}.get(degree, f"Polynom {degree}. Grades")
    return f"Basislinie: {label}, Stützbereiche {text} {state.x_unit}", warnings


def _offset(state: _State, params: dict, inputs: Inputs) -> tuple[str, list[str]]:
    value = float(params.get("value", 0.0))
    state.y = state.y + value
    return f"Konstanter Versatz: {value:+g}", []


def _scale(state: _State, params: dict, inputs: Inputs) -> tuple[str, list[str]]:
    factor = float(params.get("factor", 1.0))
    state.y = state.y * factor
    if state.sigma is not None:
        state.sigma = state.sigma * abs(factor)
    return f"Skalierung: Faktor {factor:g}", []


def _normalize(state: _State, params: dict, inputs: Inputs) -> tuple[str, list[str]]:
    method = params.get("method", "max")
    ranges = parse_ranges(params.get("range", ""))
    mask = np.isfinite(state.y) & (_range_mask(state.x, ranges) if ranges else True)
    if not np.any(mask):
        raise PipelineError("Normierung: Keine gültigen Daten im gewählten Bereich.")
    warnings: list[str] = []
    if method == "max":
        norm = float(np.max(state.y[mask]))
        label = "Maximum"
        warnings.append("Die Normierung auf das Maximum eines verrauschten Spektrums ist "
                        "durch Rauschspitzen systematisch verzerrt.")
    elif method == "area":
        order = np.argsort(state.x[mask])
        norm = float(np.trapezoid(state.y[mask][order], state.x[mask][order]))
        label = "Fläche"
    elif method == "mean":
        norm = float(np.mean(state.y[mask]))
        label = "Mittelwert"
    elif method == "at":
        position = float(params.get("position", np.nan))
        half = float(params.get("width", 1.0)) / 2
        near = np.isfinite(state.y) & (np.abs(state.x - position) <= half)
        if not np.any(near):
            raise PipelineError(f"Normierung: Keine gültigen Daten bei {position:g} {state.x_unit}.")
        norm = float(np.mean(state.y[near]))
        label = f"Wert bei {position:g} {state.x_unit}"
    else:
        raise PipelineError(f"Unbekannte Normierungsmethode: {method}")
    if not np.isfinite(norm) or norm == 0:
        raise PipelineError("Normierung: Der Bezugswert ist null oder ungültig.")
    if norm < 0:
        warnings.append("Der Bezugswert der Normierung ist negativ; das Spektrum wird gespiegelt.")
    state.y = state.y / norm
    if state.sigma is not None:
        state.sigma = state.sigma / abs(norm)
        warnings.append("Die Unsicherheit des Bezugswerts ist in der fortgeführten "
                        "Unsicherheit nicht enthalten.")
    state.dimension = Dimension(raw_exposures=state.dimension.raw_exposures)
    state.unit = "normiert" if method != "area" else f"1/{state.x_unit}"
    return f"Normierung auf {label} (Bezugswert {norm:.6g})", warnings


def _interpolate(state: _State, params: dict, inputs: Inputs) -> tuple[str, list[str]]:
    step = float(params.get("step", 1.0))
    if step <= 0:
        raise PipelineError("Interpolation: Die Schrittweite muss positiv sein.")
    x_min, x_max = float(np.nanmin(state.x)), float(np.nanmax(state.x))
    start, stop = params.get("start"), params.get("stop")
    lo = x_min if start in (None, "") else float(start)
    hi = x_max if stop in (None, "") else float(stop)
    warnings = []
    if lo < x_min or hi > x_max:
        warnings.append("Das Zielgitter reicht über die Messdaten hinaus; dort wird nicht "
                        "extrapoliert, die Punkte bleiben ungültig.")
    grid = np.arange(lo, hi + step * 1e-9, step)
    if grid.size < 2:
        raise PipelineError("Interpolation: Das Zielgitter enthält weniger als zwei Punkte.")
    order = np.argsort(state.x)
    xs, ys = state.x[order], state.y[order]
    y = np.interp(grid, xs, ys, left=np.nan, right=np.nan)
    if state.sigma is not None:
        state.sigma = np.interp(grid, xs, state.sigma[order], left=np.nan, right=np.nan)
        warnings.append("Die Unsicherheit wurde linear mitinterpoliert (Näherung; "
                        "interpolierte Punkte sind korreliert).")
    native = float(np.median(np.diff(xs)))
    if step < native:
        warnings.append(f"Die Schrittweite ({step:g}) ist feiner als das Messgitter "
                        f"({native:.3g}); es entsteht keine zusätzliche Information.")
    state.x, state.y = grid, y
    return f"Lineare Interpolation auf {lo:g} … {hi:g} {state.x_unit}, Schritt {step:g}", warnings


@dataclass(frozen=True)
class StepType:
    kind: str
    label: str
    function: StepFunction
    defaults: dict[str, Any]


STEP_TYPES: dict[str, StepType] = {t.kind: t for t in (
    StepType("formula", "Formel", _formula, {"expression": "R"}),
    StepType("crop", "Wellenlängenbereich zuschneiden", _crop, {"min": 500.0, "max": 800.0}),
    StepType("smooth", "Glättung", _smooth, {"method": "savgol", "window": 21, "order": 3}),
    StepType("baseline", "Basislinie abziehen", _baseline,
             {"method": "constant", "ranges": "500-510", "degree": 2}),
    StepType("offset", "Konstanter Versatz", _offset, {"value": 0.0}),
    StepType("scale", "Skalierung", _scale, {"factor": 1.0}),
    StepType("normalize", "Normierung", _normalize,
             {"method": "max", "range": "", "position": 650.0, "width": 2.0}),
    StepType("interpolate", "Interpolation auf neues Gitter", _interpolate,
             {"start": None, "stop": None, "step": 0.5}),
)}


def new_step(kind: str) -> Step:
    return Step(kind, dict(STEP_TYPES[kind].defaults))


def validate(pipeline: Pipeline) -> list[str]:
    """Static checks that do not need data. Returns German problem texts."""
    problems: list[str] = []
    steps = pipeline.active_steps()
    if not steps:
        return ["Die Rechenvorschrift enthält keinen aktiven Schritt."]
    if steps[0].kind != "formula":
        problems.append("Der erste aktive Schritt muss eine Formel sein, die das "
                        "Ausgangsspektrum festlegt (z. B. „S“).")
    reshaped = False
    for number, step in enumerate(steps, 1):
        if step.kind not in STEP_TYPES:
            problems.append(f"Schritt {number}: unbekannter Typ „{step.kind}“.")
            continue
        if step.kind == "formula":
            try:
                expr = Expression(str(step.params.get("expression", "")), ALLOWED_NAMES)
            except ExpressionError as exc:
                problems.append(f"Schritt {number}: {exc}")
                continue
            if number == 1 and "R" in expr.names:
                problems.append("Schritt 1: R ist erst ab dem zweiten Schritt verfügbar.")
            if number > 1 and "R" not in expr.names:
                problems.append(f"Schritt {number}: Die Formel verwendet R nicht und "
                                "verwirft damit alle vorherigen Schritte.")
            if reshaped and expr.names & set(ARRAY_VARIABLES + ("D",)):
                problems.append(f"Schritt {number}: Nach Zuschneiden/Interpolieren können "
                                "Messgrößen nicht mehr punktweise verrechnet werden.")
        elif step.kind in ("crop", "interpolate"):
            reshaped = True
    return problems


def run_pipeline(pipeline: Pipeline, inputs: Inputs) -> Result:
    """Evaluate ``pipeline`` for one set of inputs."""
    problems = [p for p in validate(pipeline) if "verwirft" not in p]
    if problems:
        raise PipelineError(" ".join(problems))
    state = _State(np.asarray(inputs.x, dtype=float), None, None, DIMENSIONLESS, "",
                   inputs.x_unit)
    records: list[StepRecord] = []
    warnings = list(inputs.warnings)
    for index, step in enumerate(pipeline.active_steps(), 1):
        description, step_warnings = STEP_TYPES[step.kind].function(state, step.params, inputs)
        records.append(StepRecord(index, step.kind, description, tuple(step_warnings)))
        warnings.extend(f"Schritt {index}: {w}" for w in step_warnings)
    assert state.y is not None
    used = pipeline.required_variables() | {"S"}
    sources = {name: text for name, text in inputs.sources.items() if name in used}
    owners = {_OWNER[n] for n in used if n in _OWNER} | {n[2:] for n in used if n.startswith("t_")}
    exposures = {k: v for k, v in inputs.exposures.items() if k in owners}
    quantity = pipeline.quantity or "Ergebnis"
    history = tuple(f"{r.index}. {r.description}" for r in records)
    spectrum = Spectrum(state.x, state.y, state.sigma, state.x_unit, state.unit, quantity,
                        history, tuple(dict.fromkeys(warnings)),
                        {"pipeline": pipeline.name, "pipeline_key": pipeline.key,
                         "fingerprint": pipeline.fingerprint(), "inputs": sources,
                         "exposures_s": exposures})
    return Result(spectrum, records, pipeline, sources, exposures, formula_mathtext(pipeline))


def describe(pipeline: Pipeline) -> list[str]:
    """Human-readable (German) list of the active steps without data."""
    lines = []
    for number, step in enumerate(pipeline.active_steps(), 1):
        p = step.params
        if step.kind == "formula":
            try:
                text = Expression(str(p.get("expression", "")), ALLOWED_NAMES).pretty()
            except ExpressionError as exc:
                text = f"⚠ {exc}"
            lines.append(f"{number}. R = {text}")
        elif step.kind == "crop":
            lines.append(f"{number}. Zuschneiden auf {p.get('min')} … {p.get('max')} nm")
        elif step.kind == "smooth":
            lines.append(f"{number}. Glättung ({p.get('method')}, {p.get('window')} Punkte)")
        elif step.kind == "baseline":
            lines.append(f"{number}. Basislinie ({p.get('method')}; {p.get('ranges', '')})")
        elif step.kind == "offset":
            lines.append(f"{number}. Versatz {float(p.get('value', 0)):+g}")
        elif step.kind == "scale":
            lines.append(f"{number}. Skalierung × {p.get('factor')}")
        elif step.kind == "normalize":
            lines.append(f"{number}. Normierung ({p.get('method')})")
        elif step.kind == "interpolate":
            lines.append(f"{number}. Interpolation, Schritt {p.get('step')} nm")
        else:
            lines.append(f"{number}. {step.kind}")
    return lines


def formula_mathtext(pipeline: Pipeline) -> list[str]:
    """Mathtext of all formula steps (R_1 = ..., R_2 = f(R_1), ...)."""
    out: list[str] = []
    for step in pipeline.active_steps():
        if step.kind != "formula":
            continue
        try:
            expr = Expression(str(step.params.get("expression", "")), ALLOWED_NAMES)
        except ExpressionError:
            continue
        count = len(out) + 1
        tex = expr.mathtext()
        if count > 1:
            tex = tex.replace("R", f"R_{{{count - 1}}}")
        out.append(f"R_{{{count}}} = {tex}")
    return out
