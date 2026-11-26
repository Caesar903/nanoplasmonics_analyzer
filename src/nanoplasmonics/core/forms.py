"""Form specifications (German) for pipeline steps, peak fits and curves."""
from __future__ import annotations

from .fields import Field
from .peaks import AXES, BASELINES, MODELS
from .plotting import LINESTYLES, MARKERS

STEP_FIELDS: dict[str, list[Field]] = {
    "formula": [Field("expression", "Formel", "text", "S",
                      help="Erlaubt: S, B, W, D_S, D_B, D_W, t_S, t_B, t_W, λ, R; "
                           "+ − * / ^, Klammern, log10(), ln(), exp(), sqrt(), abs().")],
    "crop": [Field("min", "von", "float", 500.0, minimum=0, maximum=1e5, suffix=" nm"),
             Field("max", "bis", "float", 800.0, minimum=0, maximum=1e5, suffix=" nm")],
    "smooth": [
        Field("method", "Verfahren", "choice", "savgol",
              [("savgol", "Savitzky-Golay"), ("moving", "Gleitender Mittelwert"),
               ("gauss", "Gauß-Filter")]),
        Field("window", "Fensterbreite", "int", 21, minimum=3, maximum=2001, step=2,
              suffix=" Punkte", help="Savitzky-Golay verwendet die nächste ungerade Zahl. "
                                     "Beim Gauß-Filter ist dies die Halbwertsbreite."),
        Field("order", "Polynomordnung", "int", 3, minimum=1, maximum=9,
              help="Nur für Savitzky-Golay.")],
    "baseline": [
        Field("method", "Verfahren", "choice", "constant",
              [("constant", "Konstante"), ("linear", "Gerade"), ("polynomial", "Polynom"),
               ("minimum", "Minimum des Spektrums")]),
        Field("ranges", "Stützbereiche", "text", "500-510",
              help="Signalfreie Bereiche in nm, z. B. „500-520; 780-800“."),
        Field("degree", "Polynomgrad", "int", 2, minimum=2, maximum=6)],
    "offset": [Field("value", "Versatz", "float", 0.0, decimals=6, step=0.1)],
    "scale": [Field("factor", "Faktor", "float", 1.0, decimals=6, step=0.1)],
    "normalize": [
        Field("method", "Bezug", "choice", "max",
              [("max", "Maximum"), ("area", "Fläche"), ("mean", "Mittelwert"),
               ("at", "Wert bei Wellenlänge")]),
        Field("range", "Bereich", "text", "", placeholder="gesamter Bereich",
              help="Optionaler Bereich in nm, z. B. „550-750“."),
        Field("position", "Wellenlänge", "float", 650.0, minimum=0, maximum=1e5, suffix=" nm",
              help="Nur für „Wert bei Wellenlänge“."),
        Field("width", "Mittelungsbreite", "float", 2.0, minimum=0, maximum=1e3, suffix=" nm")],
    "interpolate": [
        Field("start", "Beginn", "optfloat", None, placeholder="Beginn der Daten"),
        Field("stop", "Ende", "optfloat", None, placeholder="Ende der Daten"),
        Field("step", "Schrittweite", "float", 0.5, minimum=1e-4, maximum=1e3, decimals=4,
              suffix=" nm")],
}

PEAK_FIELDS: list[Field] = [
    Field("model", "Profil", "choice", "lorentz", list(MODELS.items()),
          help="Lorentz: homogen verbreiterte Resonanz (Plasmon). Gauß: inhomogene oder "
               "apparative Verbreiterung. Voigt: Faltung beider; Pseudo-Voigt: gewichtete "
               "Summe mit gemeinsamer Halbwertsbreite."),
    Field("baseline", "Basislinie", "choice", "constant", list(BASELINES.items()),
          help="Wird gleichzeitig mit den Peaks angepasst. Eine zu flexible Basislinie "
               "kann breite Peaks teilweise aufnehmen."),
    Field("axis", "Anpassung über", "choice", "wavelength", list(AXES.items()),
          help="Eine Lorentz-Resonanz ist streng genommen in der Photonenenergie "
               "symmetrisch. Bei breiten Resonanzen unterscheiden sich die Ergebnisse."),
    Field("window_min", "Fenster von", "float", 550.0, minimum=0, maximum=1e5, decimals=1,
          suffix=" nm"),
    Field("window_max", "Fenster bis", "float", 750.0, minimum=0, maximum=1e5, decimals=1,
          suffix=" nm"),
    Field("use_sigma", "Mit Unsicherheiten gewichten", "bool", False,
          help="Nur verfügbar, wenn das Spektrum Unsicherheiten trägt (Datenquelle "
               "Kamerabild). Dann wird χ²/Freiheitsgrad angegeben."),
    Field("prominence", "Erkennung: Mindestprominenz", "float", 0.10, minimum=0.005, maximum=1,
          step=0.01, decimals=3, section="Automatische Erkennung", advanced=True,
          help="Anteil der Spannweite des geglätteten Spektrums."),
    Field("distance", "Erkennung: Mindestabstand", "float", 10.0, minimum=0.5, maximum=500,
          decimals=1, suffix=" nm", section="Automatische Erkennung", advanced=True),
    Field("max_peaks", "Erkennung: höchstens", "int", 3, minimum=1, maximum=10,
          suffix=" Peaks", section="Automatische Erkennung", advanced=True),
]

CURVE_FIELDS: list[Field] = [
    Field("label", "Name", "text", "", placeholder="automatisch aus Metadaten"),
    Field("visible", "Sichtbar", "bool", True),
    Field("color", "Farbe", "color", "", placeholder="aus Palette"),
    Field("linewidth", "Linienstärke", "optfloat", None, placeholder="Standard"),
    Field("linestyle", "Linienart", "choice", "-", LINESTYLES),
    Field("alpha", "Deckkraft", "float", 1.0, minimum=0.05, maximum=1, step=0.05, decimals=2),
    Field("marker", "Marker", "choice", "", MARKERS),
    Field("markersize", "Markergröße", "float", 4.0, minimum=0.5, maximum=30, step=0.5,
          decimals=1),
    Field("markevery", "Marker jeden n-ten Punkt", "int", 1, minimum=1, maximum=1000),
    Field("zorder", "Zeichenreihenfolge", "optfloat", None, placeholder="automatisch",
          help="Größere Werte liegen weiter vorn."),
    Field("scale", "Skalierung", "float", 1.0, decimals=6, step=0.1,
          help="Nur für die Darstellung; die Daten bleiben unverändert. Skalierte Kurven "
               "in der Legende kennzeichnen (z. B. „× 2“)."),
    Field("offset", "Vertikaler Versatz", "float", 0.0, decimals=6, step=0.1),
    Field("band", "Unsicherheitsband (±1σ)", "bool", False),
    Field("errorbars", "Fehlerbalken", "bool", False),
]
