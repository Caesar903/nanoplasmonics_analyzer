"""Figure rendering independent of the GUI toolkit.

``render`` draws curves into any Matplotlib ``Figure``. The interactive
canvas and the file export call the same function, so an exported figure
reproduces the configured appearance exactly (without any GUI controls).
Changing a style never touches the numerical data of the curves.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional, Sequence

import numpy as np
import matplotlib
from matplotlib import colors as mcolors, font_manager
from matplotlib.figure import Figure
from matplotlib.ticker import (AutoMinorLocator, FormatStrFormatter, FuncFormatter,
                               MultipleLocator, ScalarFormatter)

from .fields import Field, coerce

CM_PER_INCH = 2.54

PALETTES: dict[str, list[str]] = {
    # Okabe & Ito (2008): distinguishable with all common colour-vision deficiencies
    "okabe_ito": ["#0072B2", "#D55E00", "#009E73", "#CC79A7", "#E69F00", "#56B4E9",
                  "#000000", "#F0E442"],
    # Paul Tol's "bright" and "muted" qualitative schemes
    "tol_bright": ["#4477AA", "#EE6677", "#228833", "#CCBB44", "#66CCEE", "#AA3377", "#BBBBBB"],
    "tol_muted": ["#332288", "#88CCEE", "#44AA99", "#117733", "#999933", "#DDCC77", "#CC6677",
                  "#882255", "#AA4499"],
    "grayscale": ["#000000", "#555555", "#8a8a8a", "#000000", "#555555", "#8a8a8a"],
}
# Qualitative schemes distinguish unordered curves; sequential maps show an
# order (e.g. increasing rod length). Each sequential entry is
# (Matplotlib colormap, first stop, last stop): the ends are trimmed where a
# map runs into colours that are hard to see on white paper.
PALETTES["tab10"] = ["#1f77b4", "#ff7f0e", "#2ca02c", "#d62728", "#9467bd", "#8c564b",
                     "#e377c2", "#7f7f7f", "#bcbd22", "#17becf"]
SEQUENTIAL: dict[str, tuple[str, float, float]] = {
    "viridis": ("viridis", 0.0, 0.88),
    "cividis": ("cividis", 0.0, 0.88),
    "plasma": ("plasma", 0.0, 0.88),
    "inferno": ("inferno", 0.05, 0.85),
    "magma": ("magma", 0.05, 0.85),
    "ylgnbu": ("YlGnBu", 0.25, 1.0),
    "blues": ("Blues", 0.3, 1.0),
    "reds": ("OrRd", 0.3, 1.0),
    "coolwarm": ("coolwarm", 0.0, 1.0),
    "turbo": ("turbo", 0.05, 0.95),
}
PALETTE_LABELS = [("okabe_ito", "Okabe-Ito (farbfehlsichtig-tauglich)"),
                  ("tol_bright", "Tol „bright“"), ("tol_muted", "Tol „muted“"),
                  ("tab10", "Matplotlib-Standard (tab10)"),
                  ("viridis", "Viridis (Verlauf, gleichmäßig)"),
                  ("cividis", "Cividis (Verlauf, farbfehlsichtig-tauglich)"),
                  ("plasma", "Plasma (Verlauf, gleichmäßig)"),
                  ("inferno", "Inferno (Verlauf, gleichmäßig)"),
                  ("magma", "Magma (Verlauf, gleichmäßig)"),
                  ("ylgnbu", "Gelbgrün–Blau (Verlauf)"),
                  ("blues", "Blau, hell nach dunkel (Verlauf)"),
                  ("reds", "Orange–Rot, hell nach dunkel (Verlauf)"),
                  ("coolwarm", "Blau–Rot (Verlauf mit neutraler Mitte)"),
                  ("turbo", "Turbo/Regenbogen (Verlauf, nicht gleichmäßig)"),
                  ("grayscale", "Graustufen mit Linienarten")]
LINESTYLES = [("-", "durchgezogen"), ("--", "gestrichelt"), (":", "gepunktet"),
              ("-.", "Strich-Punkt"), ("", "keine Linie")]
MARKERS = [("", "keine"), ("o", "Kreis"), ("s", "Quadrat"), ("^", "Dreieck"),
           ("D", "Raute"), ("x", "Kreuz"), ("+", "Plus"), (".", "Punkt")]
LEGEND_LOCATIONS = [("best", "automatisch"), ("upper right", "oben rechts"),
                    ("upper left", "oben links"), ("lower right", "unten rechts"),
                    ("lower left", "unten links"), ("center right", "Mitte rechts"),
                    ("center left", "Mitte links"), ("upper center", "oben Mitte"),
                    ("lower center", "unten Mitte"), ("outside right", "außerhalb rechts"),
                    ("outside top", "außerhalb oben")]
FONT_FAMILIES = [("DejaVu Sans", "DejaVu Sans"), ("Arial", "Arial"),
                 ("Helvetica", "Helvetica"), ("Calibri", "Calibri"),
                 ("Times New Roman", "Times New Roman"), ("DejaVu Serif", "DejaVu Serif"),
                 ("CMU Serif", "Computer Modern (CMU Serif)")]
LAYOUTS = [("overlay", "Ein Diagramm"), ("stacked", "Gestapelt (vertikal versetzt)"),
           ("subplots", "Getrennte Teildiagramme")]
SUBPLOT_KEYS = [("curve", "jede Kurve einzeln"), ("polarization", "Polarisation"),
                ("width", "Breite"), ("length", "Länge"), ("sample", "Probe"),
                ("pipeline", "Rechenvorschrift"), ("exposure", "Belichtungszeit")]

_S_FIG, _S_TEXT, _S_AXES, _S_TICKS, _S_GRID, _S_LEGEND, _S_CURVES, _S_LAYOUT = (
    "Abbildung", "Titel und Beschriftung", "Achsen", "Achsenstriche", "Gitter", "Legende",
    "Kurven", "Anordnung")

STYLE_FIELDS: list[Field] = [
    Field("width_cm", "Breite", "float", 16.0, minimum=3, maximum=100, step=0.5, decimals=1,
          suffix=" cm", section=_S_FIG, help="Breite der exportierten Abbildung."),
    Field("height_cm", "Höhe", "float", 10.0, minimum=3, maximum=100, step=0.5, decimals=1,
          suffix=" cm", section=_S_FIG, help="Höhe der exportierten Abbildung."),
    Field("lock_aspect", "Seitenverhältnis beibehalten", "bool", False, section=_S_FIG,
          help="Beim Ändern der Breite wird die Höhe proportional angepasst."),
    Field("dpi", "Auflösung", "int", 300, minimum=50, maximum=2400, step=50, suffix=" dpi",
          section=_S_FIG, help="Gilt für Rasterformate (PNG, TIFF). Vektorformate (PDF, SVG) "
                               "bleiben auflösungsunabhängig."),
    Field("figure_facecolor", "Hintergrund Abbildung", "color", "#ffffff", section=_S_FIG,
          advanced=True),
    Field("axes_facecolor", "Hintergrund Diagrammfläche", "color", "#ffffff", section=_S_FIG,
          advanced=True),
    Field("transparent", "Transparenter Hintergrund beim Export", "bool", False,
          section=_S_FIG, advanced=True),
    Field("auto_layout", "Ränder automatisch", "bool", True, section=_S_FIG, advanced=True,
          help="Passt die Ränder so an, dass alle Beschriftungen sichtbar sind."),
    Field("margin_left", "Rand links", "float", 0.12, minimum=0, maximum=0.45, step=0.01,
          decimals=2, section=_S_FIG, advanced=True, help="Anteil der Abbildungsbreite."),
    Field("margin_right", "Rand rechts", "float", 0.03, minimum=0, maximum=0.45, step=0.01,
          decimals=2, section=_S_FIG, advanced=True),
    Field("margin_bottom", "Rand unten", "float", 0.13, minimum=0, maximum=0.45, step=0.01,
          decimals=2, section=_S_FIG, advanced=True),
    Field("margin_top", "Rand oben", "float", 0.04, minimum=0, maximum=0.45, step=0.01,
          decimals=2, section=_S_FIG, advanced=True),
    Field("hspace", "Abstand Teildiagramme vertikal", "float", 0.08, minimum=0, maximum=1,
          step=0.01, decimals=2, section=_S_FIG, advanced=True),
    Field("wspace", "Abstand Teildiagramme horizontal", "float", 0.08, minimum=0, maximum=1,
          step=0.01, decimals=2, section=_S_FIG, advanced=True),

    Field("title", "Titel", "text", "", section=_S_TEXT),
    Field("show_title", "Titel anzeigen", "bool", True, section=_S_TEXT,
          help="Für Veröffentlichungen ist der Titel üblicherweise ausgeschaltet; die "
               "Beschreibung gehört in die Bildunterschrift."),
    Field("xlabel", "x-Beschriftung", "text", "", section=_S_TEXT,
          placeholder="automatisch", help="Leer = automatisch (z. B. „Wellenlänge“). "
          "Mathematische Notation in $…$, z. B. $\\lambda$ oder $R_{\\mathrm{norm}}$."),
    Field("xunit", "x-Einheit", "text", "", section=_S_TEXT, placeholder="automatisch"),
    Field("ylabel", "y-Beschriftung", "text", "", section=_S_TEXT, placeholder="automatisch"),
    Field("yunit", "y-Einheit", "text", "", section=_S_TEXT, placeholder="automatisch"),
    Field("font_family", "Schriftart", "choice", "DejaVu Sans", FONT_FAMILIES, section=_S_TEXT,
          help="Nicht installierte Schriften werden durch DejaVu Sans ersetzt."),
    Field("mathtext", "Formelschrift", "choice", "dejavusans",
          [("dejavusans", "serifenlos"), ("stix", "STIX (Times-ähnlich)"),
           ("cm", "Computer Modern")], section=_S_TEXT, advanced=True),
    Field("font_size", "Schriftgröße Achsentitel", "float", 10.0, minimum=4, maximum=40,
          step=0.5, decimals=1, suffix=" pt", section=_S_TEXT),
    Field("tick_size", "Schriftgröße Achsenwerte", "float", 9.0, minimum=4, maximum=40,
          step=0.5, decimals=1, suffix=" pt", section=_S_TEXT),
    Field("title_size", "Schriftgröße Titel", "float", 11.0, minimum=4, maximum=48, step=0.5,
          decimals=1, suffix=" pt", section=_S_TEXT, advanced=True),
    Field("decimal_comma", "Dezimalkomma", "bool", False, section=_S_TEXT,
          help="Achsenwerte mit Komma statt Punkt (deutschsprachige Berichte)."),

    Field("xscale", "x-Skalierung", "choice", "linear",
          [("linear", "linear"), ("log", "logarithmisch")], section=_S_AXES),
    Field("yscale", "y-Skalierung", "choice", "linear",
          [("linear", "linear"), ("log", "logarithmisch")], section=_S_AXES,
          help="Auf logarithmischen Achsen sind nicht positive Werte nicht darstellbar; "
               "sie werden ausgelassen, nicht ersetzt."),
    Field("xmin", "x-Minimum", "optfloat", None, section=_S_AXES, placeholder="automatisch"),
    Field("xmax", "x-Maximum", "optfloat", None, section=_S_AXES, placeholder="automatisch"),
    Field("ymin", "y-Minimum", "optfloat", None, section=_S_AXES, placeholder="automatisch"),
    Field("ymax", "y-Maximum", "optfloat", None, section=_S_AXES, placeholder="automatisch"),
    Field("invert_x", "x-Achse umkehren", "bool", False, section=_S_AXES, advanced=True),
    Field("invert_y", "y-Achse umkehren", "bool", False, section=_S_AXES, advanced=True),
    Field("spine_top", "Rahmen oben", "bool", True, section=_S_AXES, advanced=True),
    Field("spine_right", "Rahmen rechts", "bool", True, section=_S_AXES, advanced=True),
    Field("spine_width", "Rahmenstärke", "float", 0.8, minimum=0.1, maximum=5, step=0.1,
          decimals=1, suffix=" pt", section=_S_AXES, advanced=True),
    Field("energy_axis", "Obere Achse: Photonenenergie (eV)", "bool", False, section=_S_AXES,
          advanced=True, help="Zeigt E = 1239,84 eV·nm / λ als zweite x-Achse "
                              "(nur bei linearer Wellenlängenachse in nm)."),

    Field("tick_direction", "Richtung", "choice", "in",
          [("in", "nach innen"), ("out", "nach außen"), ("inout", "beidseitig")],
          section=_S_TICKS),
    Field("ticks_all_sides", "Striche auf allen Seiten", "bool", True, section=_S_TICKS),
    Field("minor_ticks", "Hilfsstriche", "bool", True, section=_S_TICKS),
    Field("x_major_step", "x-Abstand Hauptstriche", "optfloat", None, section=_S_TICKS,
          placeholder="automatisch"),
    Field("y_major_step", "y-Abstand Hauptstriche", "optfloat", None, section=_S_TICKS,
          placeholder="automatisch"),
    Field("tick_length", "Strichlänge", "float", 4.0, minimum=0, maximum=20, step=0.5,
          decimals=1, suffix=" pt", section=_S_TICKS, advanced=True),
    Field("x_format", "x-Zahlenformat", "text", "", section=_S_TICKS, advanced=True,
          placeholder="automatisch", help="printf-Format, z. B. %.0f oder %.2f."),
    Field("y_format", "y-Zahlenformat", "text", "", section=_S_TICKS, advanced=True,
          placeholder="automatisch"),
    Field("scientific_y", "Wissenschaftliche Notation (y)", "bool", False, section=_S_TICKS,
          help="Gemeinsamer Faktor ×10ⁿ an der Achse."),

    Field("grid", "Gitter anzeigen", "bool", False, section=_S_GRID),
    Field("grid_minor", "auch Hilfsgitter", "bool", False, section=_S_GRID, advanced=True),
    Field("grid_color", "Farbe", "color", "#b0b0b0", section=_S_GRID, advanced=True),
    Field("grid_linestyle", "Linienart", "choice", "-", LINESTYLES[:4], section=_S_GRID,
          advanced=True),
    Field("grid_linewidth", "Linienstärke", "float", 0.5, minimum=0.1, maximum=3, step=0.1,
          decimals=1, section=_S_GRID, advanced=True),
    Field("grid_alpha", "Deckkraft", "float", 0.6, minimum=0.05, maximum=1, step=0.05,
          decimals=2, section=_S_GRID, advanced=True),

    Field("legend", "Legende anzeigen", "bool", True, section=_S_LEGEND),
    Field("legend_loc", "Position", "choice", "best", LEGEND_LOCATIONS, section=_S_LEGEND),
    Field("legend_size", "Schriftgröße", "float", 8.5, minimum=4, maximum=30, step=0.5,
          decimals=1, suffix=" pt", section=_S_LEGEND),
    Field("legend_columns", "Spalten", "int", 1, minimum=1, maximum=8, section=_S_LEGEND),
    Field("legend_title", "Überschrift", "text", "", section=_S_LEGEND, advanced=True),
    Field("legend_frame", "Rahmen", "bool", False, section=_S_LEGEND),
    Field("legend_facecolor", "Hintergrundfarbe", "color", "#ffffff", section=_S_LEGEND,
          advanced=True),
    Field("legend_alpha", "Deckkraft Hintergrund", "float", 0.9, minimum=0, maximum=1,
          step=0.05, decimals=2, section=_S_LEGEND, advanced=True),
    Field("label_template", "Automatische Kurvennamen", "text", "{dims} · {pol}",
          section=_S_LEGEND, help="Platzhalter: {name} Datei, {sample} Probe, {dims} Breite × "
          "Länge, {width}, {length}, {pol} Polarisation, {exposure} Belichtung, {kind} "
          "Messtyp, {pipeline} Rechenvorschrift, {number} Nummer."),

    Field("palette", "Farbpalette", "choice", "okabe_ito", PALETTE_LABELS, section=_S_CURVES,
          help="Qualitative Paletten für wenige unterscheidbare Kurven; geordnete Paletten "
               "(Viridis, Cividis) für Reihen mit natürlicher Reihenfolge, z. B. Länge."),
    Field("palette_reverse", "Farbfolge umkehren", "bool", False, section=_S_CURVES,
          help="Durchläuft die Farbpalette in umgekehrter Richtung."),
    Field("linewidth", "Linienstärke (Standard)", "float", 1.2, minimum=0.1, maximum=8,
          step=0.1, decimals=1, suffix=" pt", section=_S_CURVES),
    Field("invalid_gaps", "Ungültige Punkte als Lücke", "bool", True, section=_S_CURVES,
          advanced=True, help="Ungültige Werte unterbrechen die Linie. Ausgeschaltet werden "
                              "die Nachbarpunkte verbunden – das täuscht Daten vor."),
    Field("band_alpha", "Deckkraft Unsicherheitsband", "float", 0.25, minimum=0.05, maximum=1,
          step=0.05, decimals=2, section=_S_CURVES, advanced=True),

    Field("layout", "Anordnung", "choice", "overlay", LAYOUTS, section=_S_LAYOUT),
    Field("stack_offset", "Stapelabstand", "optfloat", None, section=_S_LAYOUT,
          placeholder="automatisch", help="Vertikaler Versatz zwischen gestapelten Kurven "
                                          "in y-Einheiten."),
    Field("subplot_by", "Teildiagramme nach", "choice", "curve", SUBPLOT_KEYS,
          section=_S_LAYOUT),
    Field("subplot_columns", "Spalten", "int", 1, minimum=1, maximum=6, section=_S_LAYOUT),
    Field("sharex", "Gemeinsame x-Achse", "bool", True, section=_S_LAYOUT),
    Field("sharey", "Gemeinsame y-Achse", "bool", False, section=_S_LAYOUT),
    Field("panel_titles", "Teildiagramme beschriften", "bool", True, section=_S_LAYOUT),
    Field("residual_panel", "Residuen unter dem Diagramm", "bool", True, section=_S_LAYOUT,
          help="Zeigt bei vorhandenen Anpassungen die Differenz Messung − Modell."),
]
_FIELD_INDEX = {f.key: f for f in STYLE_FIELDS}


@lru_cache(maxsize=64)
def resolve_font(family: str) -> str:
    """Return ``family`` if installed, else the bundled DejaVu Sans."""
    try:
        font_manager.findfont(family, fallback_to_default=False)
        return family
    except ValueError:
        return "DejaVu Sans"


def default_style() -> dict[str, Any]:
    return {f.key: f.default for f in STYLE_FIELDS}


STYLE_PRESETS: dict[str, dict[str, Any]] = {
    "Standard": {},
    "Wissenschaftlicher Bericht": {
        "width_cm": 15.0, "height_cm": 9.5, "font_size": 11.0, "tick_size": 10.0,
        "legend_size": 9.5, "linewidth": 1.4, "decimal_comma": True, "show_title": False,
        "grid": True, "grid_alpha": 0.35},
    "Publikation": {
        "width_cm": 8.6, "height_cm": 6.4, "dpi": 600, "font_family": "Arial",
        "font_size": 8.0, "tick_size": 7.0, "legend_size": 6.5, "title_size": 8.0,
        "linewidth": 1.0, "spine_width": 0.6, "tick_length": 3.0, "show_title": False,
        "legend_frame": False, "grid": False, "palette": "okabe_ito"},
    "Präsentation": {
        "width_cm": 25.0, "height_cm": 14.0, "dpi": 200, "font_size": 18.0, "tick_size": 16.0,
        "legend_size": 14.0, "title_size": 20.0, "linewidth": 2.6, "spine_width": 1.4,
        "tick_length": 7.0, "palette": "tol_bright", "spine_top": False, "spine_right": False,
        "ticks_all_sides": False, "tick_direction": "out"},
    "Schwarz-Weiß": {
        "palette": "grayscale", "show_title": False, "legend_frame": False, "linewidth": 1.1,
        "font_family": "Times New Roman", "mathtext": "stix"},
}
PRESET_CUSTOM = "Individuell"


def style_from_preset(name: str, user_presets: Optional[dict[str, dict]] = None
                      ) -> dict[str, Any]:
    style = default_style()
    overrides = STYLE_PRESETS.get(name)
    if overrides is None and user_presets:
        overrides = user_presets.get(name)
    style.update(overrides or {})
    return style


def clean_style(style: Optional[dict[str, Any]]) -> dict[str, Any]:
    """Complete and type-check a (possibly old or partial) style dict."""
    out = default_style()
    for key, value in (style or {}).items():
        if key in _FIELD_INDEX:
            out[key] = coerce(_FIELD_INDEX[key], value)
    return out


@dataclass
class CurveStyle:
    label: str = ""             # empty = automatic from metadata
    visible: bool = True
    color: str = ""             # empty = from palette
    linewidth: Optional[float] = None
    linestyle: str = "-"
    alpha: float = 1.0
    marker: str = ""
    markersize: float = 4.0
    markevery: int = 1
    zorder: Optional[float] = None
    scale: float = 1.0
    offset: float = 0.0
    band: bool = False          # show +/- sigma band
    errorbars: bool = False

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "CurveStyle":
        known = {k: v for k, v in (data or {}).items() if k in cls.__dataclass_fields__}
        return cls(**known)


@dataclass
class Curve:
    """Data of one plotted line plus its style and descriptive metadata."""

    key: str
    x: np.ndarray
    y: np.ndarray
    sigma: Optional[np.ndarray] = None
    style: CurveStyle = field(default_factory=CurveStyle)
    meta: dict[str, str] = field(default_factory=dict)
    role: str = "data"          # data | fit | component | baseline | residual | band
    parent: str = ""            # key of the data curve a fit belongs to
    unit: str = ""
    quantity: str = ""
    x_unit: str = "nm"
    lower: Optional[np.ndarray] = None   # for role "band": y is the upper bound


@dataclass
class Annotation:
    kind: str                   # text | vline | hline | span | peak
    x: float = 0.0
    y: float = 0.0
    x2: float = 0.0
    text: str = ""
    color: str = "#444444"
    linestyle: str = "--"
    alpha: float = 0.2
    fontsize: Optional[float] = None

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "Annotation":
        return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})


ANNOTATION_KINDS = [("text", "Text"), ("vline", "Senkrechte Linie"),
                    ("hline", "Waagerechte Linie"), ("span", "Markierter Bereich"),
                    ("peak", "Peak-Markierung")]


def curve_label(curve: Curve, template: str) -> str:
    """Explicit label, else the template filled from metadata."""
    if curve.style.label:
        return curve.style.label
    meta = {k: "" for k in ("name", "sample", "dims", "width", "length", "pol", "exposure",
                            "kind", "pipeline", "number")}
    meta.update(curve.meta)
    try:
        text = template.format(**meta)
    except (KeyError, IndexError, ValueError):
        text = meta.get("name", curve.key)
    # Drop separators left over from empty placeholders.
    parts = [p.strip() for p in text.split("·")]
    text = " · ".join(p for p in parts if p)
    return text or meta.get("name") or curve.key


def palette_colors(name: str, count: int, reverse: bool = False) -> list[str]:
    """Colours for ``count`` curves; ``reverse`` runs through the scheme backwards."""
    count = max(count, 1)
    if name in SEQUENTIAL:
        cmap_name, first, last = SEQUENTIAL[name]
        cmap = matplotlib.colormaps[cmap_name]
        # a single curve gets the dark end, not an arbitrary extreme
        stops = np.linspace(first, last, count) if count > 1 else np.array([first])
        result = [mcolors.to_hex(cmap(s)) for s in stops]
    else:
        base = PALETTES.get(name, PALETTES["okabe_ito"])
        result = [base[i % len(base)] for i in range(count)]
    return result[::-1] if reverse else result


_GRAY_STYLES = ["-", "--", ":", "-."]


def _axis_text(label: str, unit: str) -> str:
    if not label:
        return ""
    if not unit or unit in ("dimensionslos", "normiert", "1"):
        return label
    return f"{label} ({unit})"


class _CommaScalarFormatter(ScalarFormatter):
    """ScalarFormatter printing a decimal comma (mathtext-safe)."""

    def __call__(self, x, pos=None):
        return super().__call__(x, pos).replace(".", "{,}")


def _formatter(fmt: str, comma: bool, scientific: bool):
    if fmt:
        if comma:
            return FuncFormatter(lambda v, _pos, f=fmt: (f % v).replace(".", ","))
        return FormatStrFormatter(fmt)
    formatter = (_CommaScalarFormatter if comma else ScalarFormatter)(useMathText=True)
    formatter.set_powerlimits((0, 0) if scientific else (-3, 4))
    return formatter


@dataclass
class RenderResult:
    axes: list = field(default_factory=list)
    lines: dict[str, Any] = field(default_factory=dict)       # curve key -> Line2D
    residual_axes: Optional[Any] = None
    notes: list[str] = field(default_factory=list)


def _panel_key(curve: Curve, mode: str) -> str:
    if mode == "curve":
        return curve.parent or curve.key
    return curve.meta.get({"polarization": "pol", "exposure": "exposure"}.get(mode, mode), "") \
        or "–"


def render(fig: Figure, curves: Sequence[Curve], style: Optional[dict[str, Any]] = None,
           annotations: Sequence[Annotation] = ()) -> RenderResult:
    """Draw ``curves`` into ``fig`` according to ``style`` (see STYLE_FIELDS)."""
    st = clean_style(style)
    result = RenderResult()
    family = resolve_font(st["font_family"])
    if family != st["font_family"]:
        result.notes.append(f"Schriftart „{st['font_family']}“ ist nicht installiert; "
                            f"es wird {family} verwendet.")
        st["font_family"] = family
    fig.clear()
    fig.set_facecolor(st["figure_facecolor"])
    try:
        fig.set_layout_engine("constrained" if st["auto_layout"] else "none")
    except (AttributeError, ValueError):
        pass
    shown = [c for c in curves if c.style.visible]
    data_curves = [c for c in shown if c.role == "data"]
    template = st["label_template"]

    # Colours follow the order of the data curves, independent of visibility
    # of other curves, so hiding one curve does not recolour the rest.
    all_data = [c for c in curves if c.role == "data"]
    palette = palette_colors(st["palette"], len(all_data), bool(st.get("palette_reverse")))
    color_of: dict[str, str] = {}
    dash_of: dict[str, str] = {}
    for index, c in enumerate(all_data):
        color_of[c.key] = c.style.color or palette[index]
        if st["palette"] == "grayscale" and c.style.linestyle == "-":
            dash_of[c.key] = _GRAY_STYLES[(index // 3) % len(_GRAY_STYLES)]

    # ---- panels
    layout = st["layout"]
    panels: dict[str, list[Curve]] = {}
    if layout == "subplots":
        for c in shown:
            if c.role == "residual":
                continue
            owner = c if c.role == "data" else next(
                (d for d in all_data if d.key == c.parent), c)
            panels.setdefault(_panel_key(owner, st["subplot_by"]), []).append(c)
    else:
        panels[""] = [c for c in shown if c.role != "residual"]
    if not panels:
        panels[""] = []
    residuals = [c for c in shown if c.role == "residual"]
    use_residual = bool(residuals) and st["residual_panel"] and layout != "subplots"

    count = len(panels)
    ncols = min(st["subplot_columns"], count) if layout == "subplots" else 1
    nrows = int(np.ceil(count / ncols))
    if use_residual:
        grid = fig.add_gridspec(2, 1, height_ratios=[3.2, 1], hspace=0.06)
        main = fig.add_subplot(grid[0])
        res_ax = fig.add_subplot(grid[1], sharex=main)
        axes = [main]
        result.residual_axes = res_ax
    else:
        grid = fig.add_gridspec(nrows, ncols)
        axes = []
        for index in range(count):
            share = {}
            if axes and st["sharex"]:
                share["sharex"] = axes[0]
            if axes and st["sharey"]:
                share["sharey"] = axes[0]
            axes.append(fig.add_subplot(grid[index // ncols, index % ncols], **share))
    if not st["auto_layout"]:
        fig.subplots_adjust(left=st["margin_left"], right=1 - st["margin_right"],
                            bottom=st["margin_bottom"], top=1 - st["margin_top"],
                            hspace=st["hspace"] if not use_residual else 0.06,
                            wspace=st["wspace"])
    result.axes = axes

    # ---- stacking offsets
    stack: dict[str, float] = {}
    if layout == "stacked" and data_curves:
        step = st["stack_offset"]
        if step is None:
            spans = [float(np.nanmax(c.y * c.style.scale) - np.nanmin(c.y * c.style.scale))
                     for c in data_curves if np.any(np.isfinite(c.y))]
            step = 1.05 * max(spans) if spans else 1.0
        for index, c in enumerate(data_curves):
            stack[c.key] = index * step

    quantity = unit = x_unit = ""
    for ax, (panel_name, members) in zip(axes, panels.items()):
        ax.set_facecolor(st["axes_facecolor"])
        for c in members:
            owner = c.parent or c.key
            color = c.style.color or color_of.get(owner, "#333333")
            shift = c.style.offset + stack.get(owner, 0.0)
            y = np.asarray(c.y, dtype=float) * c.style.scale + shift
            x = np.asarray(c.x, dtype=float)
            if not st["invalid_gaps"]:
                good = np.isfinite(y)
                x, y = x[good], y[good]
            if st["yscale"] == "log":
                y = np.where(y > 0, y, np.nan)
            width = c.style.linewidth or st["linewidth"]
            if c.role == "band" and c.lower is not None:
                ax.fill_between(x, np.asarray(c.lower) * c.style.scale + shift, y,
                                color=color, alpha=st["band_alpha"], linewidth=0,
                                zorder=c.style.zorder or 1.5)
                continue
            defaults = {"data": ("-", 1.0, 2.0), "fit": ("--", 1.0, 3.0),
                        "component": (":", 0.9, 2.5), "baseline": ("-.", 0.7, 2.4)}[
                            c.role if c.role in ("data", "fit", "component", "baseline")
                            else "data"]
            linestyle = c.style.linestyle if (c.role == "data" or c.style.linestyle != "-") \
                else defaults[0]
            if c.role == "data" and c.key in dash_of:
                linestyle = dash_of[c.key]
            if c.role == "fit" and not c.style.color:
                color = _contrast(color)
            label = curve_label(c, template) if c.role == "data" else (c.style.label or None)
            line, = ax.plot(
                x, y, color=color, linewidth=width * (1.0 if c.role == "data" else 0.9),
                linestyle=linestyle if linestyle else "None",
                alpha=c.style.alpha * defaults[1], marker=c.style.marker or None,
                markersize=c.style.markersize, markevery=max(1, int(c.style.markevery)),
                zorder=c.style.zorder if c.style.zorder is not None else defaults[2],
                label=label)
            if c.role == "data":
                line.set_picker(5)
            result.lines[c.key] = line
            if c.role == "data":
                quantity, unit, x_unit = c.quantity or quantity, c.unit or unit, c.x_unit
                if c.sigma is not None and (c.style.band or c.style.errorbars):
                    sigma = np.asarray(c.sigma, dtype=float) * abs(c.style.scale)
                    if not st["invalid_gaps"]:
                        sigma = sigma[np.isfinite(np.asarray(c.y, dtype=float))]
                    if c.style.band:
                        ax.fill_between(x, y - sigma, y + sigma, color=color,
                                        alpha=st["band_alpha"], linewidth=0, zorder=1.5)
                    if c.style.errorbars:
                        every = max(1, int(c.style.markevery), x.size // 60)
                        ax.errorbar(x[::every], y[::every], yerr=sigma[::every], fmt="none",
                                    ecolor=color, elinewidth=0.6 * width, capsize=1.5,
                                    alpha=0.8, zorder=1.8)
        if layout == "subplots" and st["panel_titles"] and panel_name and \
                st["subplot_by"] != "curve":
            ax.text(0.02, 0.95, panel_name, transform=ax.transAxes, va="top", ha="left",
                    fontsize=st["tick_size"], fontfamily=st["font_family"])

    if use_residual:
        res_ax = result.residual_axes
        res_ax.set_facecolor(st["axes_facecolor"])
        res_ax.axhline(0.0, color="#555555", linewidth=0.6, zorder=1)
        for c in residuals:
            color = c.style.color or color_of.get(c.parent or c.key, "#333333")
            res_ax.plot(c.x, np.asarray(c.y) * c.style.scale, color=color,
                        linewidth=0.8 * st["linewidth"], zorder=2)

    # ---- axes cosmetics
    xlabel = st["xlabel"] or ("Pixel" if x_unit == "px" else "Wellenlänge")
    xunit = st["xunit"] or ("" if x_unit == "px" else "nm")
    ylabel = st["ylabel"] or quantity or "Signal"
    yunit = st["yunit"] or unit
    if layout == "stacked":
        yunit = (yunit + ", versetzt") if yunit and yunit != "dimensionslos" else "versetzt"
    all_axes = list(axes) + ([result.residual_axes] if use_residual else [])
    for ax in all_axes:
        is_residual = ax is result.residual_axes
        ax.set_xscale(st["xscale"])
        if not is_residual:
            ax.set_yscale(st["yscale"])
        for side in ("top", "right", "bottom", "left"):
            ax.spines[side].set_linewidth(st["spine_width"])
        ax.spines["top"].set_visible(st["spine_top"])
        ax.spines["right"].set_visible(st["spine_right"])
        both = st["ticks_all_sides"]
        ax.tick_params(which="both", direction=st["tick_direction"], top=both and st["spine_top"],
                       right=both and st["spine_right"], labelsize=st["tick_size"],
                       width=st["spine_width"])
        ax.tick_params(which="major", length=st["tick_length"])
        ax.tick_params(which="minor", length=st["tick_length"] * 0.55)
        for text in ax.get_xticklabels() + ax.get_yticklabels():
            text.set_fontfamily(st["font_family"])
        if st["x_major_step"] and st["xscale"] == "linear":
            ax.xaxis.set_major_locator(MultipleLocator(st["x_major_step"]))
        if st["y_major_step"] and st["yscale"] == "linear" and not is_residual:
            ax.yaxis.set_major_locator(MultipleLocator(st["y_major_step"]))
        if st["minor_ticks"]:
            if st["xscale"] == "linear":
                ax.xaxis.set_minor_locator(AutoMinorLocator())
            if st["yscale"] == "linear" or is_residual:
                ax.yaxis.set_minor_locator(AutoMinorLocator())
        else:
            ax.minorticks_off()
        if st["xscale"] == "linear":
            ax.xaxis.set_major_formatter(_formatter(st["x_format"], st["decimal_comma"], False))
        if st["yscale"] == "linear" or is_residual:
            ax.yaxis.set_major_formatter(_formatter(
                "" if is_residual else st["y_format"], st["decimal_comma"],
                st["scientific_y"] and not is_residual))
            ax.yaxis.get_offset_text().set_fontsize(st["tick_size"])
        if st["grid"]:
            ax.grid(True, which="both" if st["grid_minor"] else "major",
                    color=st["grid_color"], linestyle=st["grid_linestyle"],
                    linewidth=st["grid_linewidth"], alpha=st["grid_alpha"], zorder=0)
            ax.set_axisbelow(True)
        else:
            ax.grid(False)
        if st["xmin"] is not None or st["xmax"] is not None:
            ax.set_xlim(left=st["xmin"], right=st["xmax"])
        elif ax.lines:
            ax.margins(x=0.01)
        if not is_residual and (st["ymin"] is not None or st["ymax"] is not None):
            ax.set_ylim(bottom=st["ymin"], top=st["ymax"])
        if st["invert_x"] and not ax.xaxis_inverted():
            ax.invert_xaxis()
        if st["invert_y"] and not is_residual and not ax.yaxis_inverted():
            ax.invert_yaxis()

    font = {"fontsize": st["font_size"], "fontfamily": st["font_family"]}
    bottom_axes = all_axes[-1:] if use_residual else axes[-ncols:] if st["sharex"] else axes
    for ax in all_axes:
        if ax in bottom_axes or not st["sharex"]:
            ax.set_xlabel(_axis_text(xlabel, xunit), **font)
        else:
            ax.tick_params(labelbottom=False)
    if use_residual:
        axes[0].tick_params(labelbottom=False)
        result.residual_axes.set_ylabel("Residuum", **font)
    if layout == "subplots" and len(axes) > 1:
        # One shared label instead of a repeated (and overlapping) one per panel.
        fig.supylabel(_axis_text(ylabel, yunit), **font)
        for index, ax in enumerate(axes):
            if index % ncols != 0 and st["sharey"]:
                ax.tick_params(labelleft=False)
    else:
        for ax in axes:
            ax.set_ylabel(_axis_text(ylabel, yunit), **font)
    if st["show_title"] and st["title"]:
        if len(axes) == 1:
            axes[0].set_title(st["title"], fontsize=st["title_size"],
                              fontfamily=st["font_family"])
        else:
            fig.suptitle(st["title"], fontsize=st["title_size"], fontfamily=st["font_family"])

    # ---- annotations (drawn in every main panel)
    for ax in axes:
        for a in annotations:
            size = a.fontsize or st["tick_size"]
            if not a.color:
                a = Annotation(**{**a.to_dict(), "color": "#444444"})
            if a.kind == "vline":
                ax.axvline(a.x, color=a.color, linestyle=a.linestyle, linewidth=0.9, zorder=1.2)
                if a.text:
                    ax.annotate(a.text, (a.x, 1.0), xycoords=("data", "axes fraction"),
                                xytext=(3, -3), textcoords="offset points", va="top",
                                rotation=90, color=a.color, fontsize=size,
                                fontfamily=st["font_family"])
            elif a.kind == "hline":
                ax.axhline(a.y, color=a.color, linestyle=a.linestyle, linewidth=0.9, zorder=1.2)
                if a.text:
                    ax.annotate(a.text, (1.0, a.y), xycoords=("axes fraction", "data"),
                                xytext=(-3, 3), textcoords="offset points", ha="right",
                                color=a.color, fontsize=size, fontfamily=st["font_family"])
            elif a.kind == "span":
                lo, hi = sorted((a.x, a.x2))
                ax.axvspan(lo, hi, color=a.color, alpha=a.alpha, linewidth=0, zorder=0.5)
                if a.text:
                    ax.annotate(a.text, ((lo + hi) / 2, 1.0), xycoords=("data", "axes fraction"),
                                xytext=(0, -3), textcoords="offset points", va="top",
                                ha="center", color=a.color, fontsize=size,
                                fontfamily=st["font_family"])
            elif a.kind == "peak":
                ax.plot([a.x], [a.y], marker="v", color=a.color, markersize=5, linestyle="None",
                        zorder=5)
                if a.text:
                    ax.annotate(a.text, (a.x, a.y), xytext=(0, 6), textcoords="offset points",
                                ha="center", va="bottom", color=a.color, fontsize=size,
                                fontfamily=st["font_family"])
            elif a.kind == "text":
                ax.text(a.x, a.y, a.text, color=a.color, fontsize=size,
                        fontfamily=st["font_family"], zorder=6)

    # ---- secondary energy axis
    if st["energy_axis"] and st["xscale"] == "linear" and x_unit == "nm" and axes:
        top = axes[0]
        secondary = top.secondary_xaxis(
            "top", functions=(lambda w: 1239.841984 / np.where(np.asarray(w) > 0, w, np.nan),
                              lambda e: 1239.841984 / np.where(np.asarray(e) > 0, e, np.nan)))
        secondary.set_xlabel("Photonenenergie (eV)", **font)
        secondary.tick_params(labelsize=st["tick_size"], direction=st["tick_direction"])
        secondary.xaxis.set_major_formatter(_formatter("", st["decimal_comma"], False))
        top.tick_params(which="both", top=False)

    # ---- legend
    if st["legend"]:
        for ax in axes if layout == "subplots" else axes[:1]:
            handles, labels = ax.get_legend_handles_labels()
            if not handles:
                continue
            kwargs: dict[str, Any] = {
                "fontsize": st["legend_size"], "ncol": st["legend_columns"],
                "frameon": st["legend_frame"], "facecolor": st["legend_facecolor"],
                "framealpha": st["legend_alpha"], "prop": {"family": st["font_family"],
                                                           "size": st["legend_size"]},
                "title": st["legend_title"] or None}
            loc = st["legend_loc"]
            if loc == "outside right":
                legend = ax.legend(handles, labels, loc="upper left", bbox_to_anchor=(1.01, 1.0),
                                   borderaxespad=0.0, **kwargs)
            elif loc == "outside top":
                legend = ax.legend(handles, labels, loc="lower left", bbox_to_anchor=(0.0, 1.02),
                                   borderaxespad=0.0, **kwargs)
            else:
                legend = ax.legend(handles, labels, loc=loc, **kwargs)
            if legend.get_title() is not None:
                legend.get_title().set_fontsize(st["legend_size"])
    if st["mathtext"]:
        for ax in all_axes:
            for item in ([ax.title, ax.xaxis.label, ax.yaxis.label]):
                item.set_math_fontfamily(st["mathtext"])
    return result


def _contrast(color: str) -> str:
    """Darker variant of a colour for the fit curve drawn over the data."""
    r, g, b = mcolors.to_rgb(color)
    return mcolors.to_hex((r * 0.55, g * 0.55, b * 0.55))


RASTER_FORMATS = ("png", "tiff")
VECTOR_FORMATS = ("pdf", "svg")
FIGURE_FORMATS = RASTER_FORMATS + VECTOR_FORMATS


def export_figure(path: str | Path, curves: Sequence[Curve],
                  style: Optional[dict[str, Any]] = None,
                  annotations: Sequence[Annotation] = (), fmt: Optional[str] = None) -> Path:
    """Render into a fresh off-screen figure and write it to ``path``.

    PDF and SVG stay vector graphics with embedded text; PNG/TIFF use the
    configured resolution. Size and resolution come from the style.
    """
    path = Path(path)
    st = clean_style(style)
    fmt = (fmt or path.suffix.lstrip(".")).lower().replace("tif", "tiff").replace("tifff", "tiff")
    if fmt not in FIGURE_FORMATS:
        raise ValueError(f"Nicht unterstütztes Bildformat: {fmt}")
    if path.suffix.lower().lstrip(".") not in (fmt, "tif"):
        path = path.with_suffix("." + fmt)
    fig = Figure(figsize=(st["width_cm"] / CM_PER_INCH, st["height_cm"] / CM_PER_INCH),
                 dpi=st["dpi"])
    render(fig, curves, st, annotations)
    options: dict[str, Any] = {"format": fmt, "dpi": st["dpi"],
                               "transparent": st["transparent"],
                               "facecolor": "none" if st["transparent"] else st["figure_facecolor"]}
    if fmt == "tiff":
        options["pil_kwargs"] = {"compression": "tiff_lzw"}
    if fmt in VECTOR_FORMATS:
        options["metadata"] = {"Creator": "Nanoplasmonik-Analyzer"}
    with matplotlib.rc_context({"svg.fonttype": "none", "pdf.fonttype": 42}):
        fig.savefig(path, **options)
    return path


def render_math_png(tex: str, fontsize: float = 11.0, dpi: int = 130,
                    color: str = "#1c1c1c") -> bytes:
    """Typeset a mathtext formula into a transparent PNG (for help popups)."""
    from io import BytesIO
    fig = Figure(figsize=(0.01, 0.01), dpi=dpi)
    fig.text(0, 0, f"${tex}$", fontsize=fontsize, color=color, math_fontfamily="dejavusans")
    buffer = BytesIO()
    fig.savefig(buffer, format="png", bbox_inches="tight", pad_inches=0.04, transparent=True)
    return buffer.getvalue()
