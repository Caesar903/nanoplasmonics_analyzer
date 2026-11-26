"""Extensible filename conventions for metadata extraction.

A convention turns a file stem (and its folder name) into a ``ParsedName``.
Conventions are tried in order; the first one that matches wins. New
conventions can be added in code (subclass ``FilenameConvention``) or by the
user as a regular expression with named groups (``RegexConvention``).

Meaning of the supplied file names, established from the acquisition
software screenshots and the ``.dat`` headers (not assumed):

``<comment>_at_<center>nm_cut_at_<pos><axis>_<nn>``

* ``comment``  free text typed by the operator, e.g. ``70_110_parallel_5s``
* ``center``   monochromator centre wavelength ("go to nm")
* ``pos/axis`` "cut center at Y" of the acquisition software
* ``nn``       running file number appended by the software

Within the comment the operators used ``<a>_<b>_<polarisation>_<exposure>``.
The data show that the resonance for "parallel" polarisation red-shifts
monotonically with ``b`` while ``a`` takes only two values; ``a`` is therefore
interpreted as rod width and ``b`` as rod length. This is an inference from
the spectra and remains editable by the user.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable, Optional, Sequence

from .models import Kind, Polarization

POLARIZATION_WORDS: dict[str, Polarization] = {
    "parallel": Polarization.PARALLEL, "par": Polarization.PARALLEL,
    "longitudinal": Polarization.PARALLEL,
    "senkrecht": Polarization.PERPENDICULAR, "perpendicular": Polarization.PERPENDICULAR,
    "perp": Polarization.PERPENDICULAR, "transversal": Polarization.PERPENDICULAR,
    "unpolarisiert": Polarization.UNPOLARIZED, "unpolarized": Polarization.UNPOLARIZED,
    "unpol": Polarization.UNPOLARIZED,
}

KIND_WORDS: dict[str, Kind] = {
    "dark": Kind.DARK, "darks": Kind.DARK, "dunkel": Kind.DARK,
    "dunkelbild": Kind.DARK, "dunkelmessung": Kind.DARK,
    "hintergrund": Kind.BACKGROUND, "background": Kind.BACKGROUND,
    "untergrund": Kind.BACKGROUND, "bg": Kind.BACKGROUND,
    "weisslicht": Kind.WHITE, "weißlicht": Kind.WHITE, "white": Kind.WHITE,
    "whitelight": Kind.WHITE, "referenz": Kind.WHITE, "lampe": Kind.WHITE,
    "kalibrierung": Kind.CALIBRATION, "kalibirerung": Kind.CALIBRATION,
    "calibration": Kind.CALIBRATION, "kalib": Kind.CALIBRATION,
}

#: token sequences identifying calibration lamps -> canonical lamp name
LAMP_WORDS: dict[tuple[str, ...], str] = {
    ("ne", "ar"): "Ne-Ar", ("near",): "Ne-Ar", ("hg", "ar"): "Hg-Ar",
    ("hgar",): "Hg-Ar", ("neon",): "Ne", ("argon",): "Ar", ("hg",): "Hg",
    ("kr",): "Kr", ("xe",): "Xe",
}

_EXPOSURE_RE = re.compile(r"(?:^|_)(\d+(?:[._]\d+)?)_?(ms|s|sec)(?=_|$)", re.I)
_SUFFIX_RE = re.compile(
    r"_at_(?P<center>\d+(?:\.\d+)?)nm_cut_at_(?P<pos>-?\d+(?:\.\d+)?)(?P<axis>[XYxy])"
    r"_(?P<num>\d+)$")
_SCREENSHOT_RE = re.compile(r"scr+e+nshot|bildschirmfoto", re.I)


@dataclass
class ParsedName:
    """Metadata extracted from a file name. ``None``/empty = not present."""

    convention: str
    kind: Kind = Kind.UNKNOWN
    sample_id: str = ""
    width_nm: Optional[float] = None
    length_nm: Optional[float] = None
    polarization: Polarization = Polarization.UNKNOWN
    exposure_s: Optional[float] = None
    center_nm: Optional[float] = None
    position: Optional[float] = None
    position_axis: str = ""
    number: Optional[int] = None
    variant: str = ""
    lamp: str = ""
    issues: list[str] = field(default_factory=list)


class FilenameConvention:
    """Base class: return a ``ParsedName`` or ``None`` if not applicable."""

    name = "base"

    def parse(self, stem: str, folder: str = "") -> Optional[ParsedName]:
        raise NotImplementedError


def parse_exposure(text: str) -> tuple[Optional[float], str, bool]:
    """Find an exposure token such as ``5s``, ``0_02_s`` or ``500ms``.

    Returns (seconds, text with the token removed, ambiguous). The result is
    flagged ambiguous when an underscore was read as the decimal separator
    although it could also separate two independent numbers.
    """
    matches = list(_EXPOSURE_RE.finditer(text))
    if not matches:
        return None, text, False
    m = matches[-1]
    number = m.group(1)
    ambiguous = False
    if "_" in number:
        integer, fraction = number.split("_")
        # "0_02" is clearly a decimal; "110_5" might be "110" and "5 s".
        ambiguous = integer != "0" and not fraction.startswith("0")
        number = f"{integer}.{fraction}"
    seconds = float(number) * (1e-3 if m.group(2).lower() == "ms" else 1.0)
    rest = (text[:m.start()] + text[m.end():]).strip("_")
    return seconds, rest, ambiguous


def interpret_comment(comment: str, folder: str, result: ParsedName) -> None:
    """Fill ``result`` from an operator comment like ``70_110_parallel_5s``."""
    exposure, rest, ambiguous = parse_exposure(comment)
    result.exposure_s = exposure
    if exposure is None:
        result.issues.append("Belichtungszeit im Dateinamen nicht gefunden")
    elif ambiguous:
        result.issues.append("Belichtungszeit mehrdeutig (Unterstrich als Dezimaltrennzeichen?)")
    tokens = [t for t in rest.split("_") if t]
    lowered = [t.lower() for t in tokens]
    remaining: list[str] = []
    i = 0
    while i < len(tokens):
        low = lowered[i]
        if low in POLARIZATION_WORDS:
            result.polarization = POLARIZATION_WORDS[low]
        elif low in KIND_WORDS:
            result.kind = KIND_WORDS[low]
        elif low in ("mit", "ohne") and i + 1 < len(tokens):
            result.variant = f"{low}_{lowered[i + 1]}"
            i += 1
        else:
            lamp, used = "", 0
            for words, canonical in LAMP_WORDS.items():
                if tuple(lowered[i:i + len(words)]) == words and len(words) > used:
                    lamp, used = canonical, len(words)
            if lamp:
                result.lamp = lamp
                result.kind = Kind.CALIBRATION
                i += used - 1
            else:
                remaining.append(tokens[i])
        i += 1
    if result.kind is Kind.UNKNOWN:
        folder_kind = KIND_WORDS.get(folder.lower())
        if folder_kind is not None and not remaining:
            result.kind = folder_kind
        else:
            result.kind = Kind.SAMPLE
    if result.kind is Kind.SAMPLE:
        numeric = [t for t in remaining if re.fullmatch(r"\d+(?:\.\d+)?", t)]
        if len(remaining) >= 2 and len(numeric) >= 2 and remaining[:2] == numeric[:2]:
            result.width_nm, result.length_nm = float(numeric[0]), float(numeric[1])
            result.sample_id = "_".join(remaining[:2])
            extra = remaining[2:]
            if extra:
                result.sample_id += "_" + "_".join(extra)
        else:
            result.sample_id = "_".join(remaining)
            if not result.sample_id:
                result.issues.append("Probenbezeichnung fehlt")
        if folder and result.sample_id and KIND_WORDS.get(folder.lower()) is None \
                and re.fullmatch(r"\d+_\d+", folder) and not result.sample_id.startswith(folder):
            result.issues.append(
                f"Ordner „{folder}“ und Dateiname „{result.sample_id}“ widersprechen sich")
    elif remaining:
        result.sample_id = "_".join(remaining)


class LabviewSpectrometerConvention(FilenameConvention):
    """``<comment>_at_<center>nm_cut_at_<pos><axis>_<nn>`` (see module docs)."""

    name = "LabVIEW-Spektrometer"

    def parse(self, stem: str, folder: str = "") -> Optional[ParsedName]:
        match = _SUFFIX_RE.search(stem)
        if not match:
            return None
        result = ParsedName(self.name)
        result.center_nm = float(match.group("center"))
        result.position = float(match.group("pos"))
        result.position_axis = match.group("axis").upper()
        result.number = int(match.group("num"))
        interpret_comment(stem[:match.start()], folder, result)
        return result


class RegexConvention(FilenameConvention):
    """User-defined convention: a regular expression with named groups.

    Recognised groups: ``kind``, ``sample``, ``width``, ``length``, ``pol``,
    ``exposure`` (with optional ``unit`` = ms|s), ``center``, ``position``,
    ``number``, ``variant``, ``lamp`` and ``comment``. A ``comment`` group is
    interpreted like the operator comment of the LabVIEW convention.
    """

    def __init__(self, name: str, pattern: str) -> None:
        self.name = name
        self.pattern = pattern
        self._regex = re.compile(pattern, re.I)
        unknown = set(self._regex.groupindex) - {
            "kind", "sample", "width", "length", "pol", "exposure", "unit", "center",
            "position", "number", "variant", "lamp", "comment"}
        if unknown:
            raise ValueError("Unbekannte Gruppennamen: " + ", ".join(sorted(unknown)))

    def parse(self, stem: str, folder: str = "") -> Optional[ParsedName]:
        match = self._regex.search(stem)
        if not match:
            return None
        g = {k: v for k, v in match.groupdict().items() if v}
        result = ParsedName(self.name)
        if "comment" in g:
            interpret_comment(g["comment"], folder, result)
            if "exposure" in g:
                result.issues = [i for i in result.issues if "Belichtungszeit" not in i]

        def number(key: str) -> Optional[float]:
            try:
                return float(g[key].replace(",", ".").replace("_", ".")) if key in g else None
            except ValueError:
                result.issues.append(f"„{g[key]}“ ist keine Zahl ({key})")
                return None

        if "kind" in g:
            result.kind = KIND_WORDS.get(g["kind"].lower(), Kind.UNKNOWN)
        if "pol" in g:
            result.polarization = POLARIZATION_WORDS.get(g["pol"].lower(), Polarization.UNKNOWN)
        if "sample" in g:
            result.sample_id = g["sample"]
        for key, attr in (("width", "width_nm"), ("length", "length_nm"),
                          ("center", "center_nm"), ("position", "position")):
            if (value := number(key)) is not None:
                setattr(result, attr, value)
        if (value := number("exposure")) is not None:
            result.exposure_s = value * (1e-3 if g.get("unit", "s").lower() == "ms" else 1.0)
        if (value := number("number")) is not None:
            result.number = int(value)
        result.variant = g.get("variant", result.variant)
        result.lamp = g.get("lamp", result.lamp)
        if result.kind is Kind.UNKNOWN:
            result.kind = Kind.SAMPLE if (result.sample_id or result.width_nm) else Kind.UNKNOWN
        if result.kind is Kind.SAMPLE and not result.sample_id and result.width_nm is not None:
            result.sample_id = "_".join(
                f"{v:g}" for v in (result.width_nm, result.length_nm) if v is not None)
        return result


class FallbackConvention(FilenameConvention):
    """Last resort: keep the stem as sample name and flag it for review."""

    name = "Unbekanntes Schema"

    def parse(self, stem: str, folder: str = "") -> Optional[ParsedName]:
        result = ParsedName(self.name)
        interpret_comment(stem, folder, result)
        result.issues.append("Dateiname folgt keinem bekannten Schema – Metadaten prüfen")
        return result


def is_screenshot_name(stem: str) -> bool:
    return bool(_SCREENSHOT_RE.search(stem))


def default_conventions(custom: Iterable[RegexConvention] = ()) -> list[FilenameConvention]:
    """User conventions first, then the built-in ones, then the fallback."""
    return [*custom, LabviewSpectrometerConvention(), FallbackConvention()]


def parse_name(stem: str, folder: str = "",
               conventions: Optional[Sequence[FilenameConvention]] = None) -> ParsedName:
    for convention in conventions or default_conventions():
        result = convention.parse(stem, folder)
        if result is not None:
            return result
    raise AssertionError("FallbackConvention must always match")
