"""Built-in calculation presets and their documentation (German).

The presets are mathematical recipes. Whether a recipe is physically
meaningful depends on the experiment; each preset therefore documents its
assumptions and limits, and no dark-field quantity is called extinction,
absorption or transmission.
"""
from __future__ import annotations

from dataclasses import dataclass

from .pipeline import Pipeline, Step


@dataclass(frozen=True)
class HelpTopic:
    """Structured contextual help; rendered by the GUI and the manual."""

    title: str
    what: str
    formula: str = ""          # mathtext
    variables: str = ""
    inputs: str = ""
    result: str = ""
    assumptions: str = ""
    useful: str = ""
    limits: str = ""
    errors: str = ""

    def sections(self) -> list[tuple[str, str]]:
        pairs = [("Was wird berechnet?", self.what), ("Größen", self.variables),
                 ("Benötigte Messungen", self.inputs), ("Ergebnis und Einheit", self.result),
                 ("Annahmen", self.assumptions), ("Sinnvoll, wenn …", self.useful),
                 ("Grenzen", self.limits), ("Häufige Fehlerquellen", self.errors)]
        return [(head, body) for head, body in pairs if body]


_VARS_BASIC = ("S: Probe, B: Untergrund, W: Weißlicht – jeweils mittlere Zählwerte je "
               "Pixel in der ROI. D_S, D_B, D_W: Dunkelmessung mit der Belichtungszeit "
               "der jeweiligen Messung. t_S, t_B, t_W: Belichtungszeiten in s.")
_DARK_NOTE = ("Das Dunkelsignal besteht aus einem belichtungsunabhängigen Sockel "
              "(hier ≈ 100 Zählwerte) und einem zeitproportionalen Anteil. Es darf deshalb "
              "nicht mit der Belichtungszeit skaliert werden; es muss mit derselben "
              "Belichtungszeit aufgenommen sein wie die Messung, von der es abgezogen wird.")


def _p(key: str, name: str, quantity: str, *expressions: str, description: str = "") -> Pipeline:
    return Pipeline(key, name, [Step("formula", {"expression": e}) for e in expressions],
                    description, quantity, builtin=True)


_SCATTER = "((S - D_S)/t_S - (B - D_B)/t_B) / ((W - D_W)/t_W)"
_TRANSMISSION = "((S - D_S)/t_S) / ((W - D_W)/t_W)"

BUILTIN_PIPELINES: list[Pipeline] = [
    _p("scattering_normalized", "Normiertes Streuspektrum (Standard)",
       "Normierte Streuintensität", _SCATTER,
       description="Dunkel- und untergrundkorrigierte Zählrate, geteilt durch die "
                   "dunkelkorrigierte Zählrate der Lampe."),
    _p("raw", "Rohsignal S", "Rohsignal", "S"),
    _p("dark_corrected_rate", "Dunkelkorrigierte Zählrate (S − D)/t", "Zählrate",
       "(S - D_S)/t_S"),
    _p("background_corrected_rate", "Untergrundkorrigierte Zählrate", "Streusignal",
       "(S - D_S)/t_S - (B - D_B)/t_B"),
    _p("s_minus_b", "S − B", "Differenzsignal", "S - B"),
    _p("s_over_w", "S / W", "Verhältnis S/W", "S / W"),
    _p("s_minus_b_over_w", "(S − B) / W", "Verhältnis (S−B)/W", "(S - B) / W"),
    _p("s_minus_b_over_w_minus_b", "(S − B) / (W − B)", "Verhältnis (S−B)/(W−B)",
       "(S - B) / (W - B)"),
    _p("s_minus_b_over_w_minus_d", "(S − B) / (W − D)", "Verhältnis (S−B)/(W−D)",
       "(S - B) / (W - D_W)"),
    _p("log_ratio", "log₁₀ des normierten Streuspektrums", "log₁₀(R)", _SCATTER, "log10(R)"),
    _p("neg_log_ratio", "−log₁₀ des normierten Streuspektrums (keine Extinktion)",
       "−log₁₀(R)", _SCATTER, "-log10(R)"),
    _p("transmission", "Transmissionsgrad (Hellfeld)", "Transmissionsgrad T", _TRANSMISSION),
    _p("extinction", "Extinktion −log₁₀(T) (Hellfeld)", "Extinktion (dekadisch)",
       _TRANSMISSION, "-log10(R)"),
    _p("one_minus_t", "Abschwächung 1 − T (Hellfeld)", "1 − T", _TRANSMISSION, "1 - R"),
]

PIPELINE_HELP: dict[str, HelpTopic] = {
    "scattering_normalized": HelpTopic(
        "Normiertes Streuspektrum",
        "Das Streusignal der Struktur wird von Dunkelsignal und Untergrund befreit, auf die "
        "Belichtungszeit bezogen und durch das ebenso behandelte Lampenspektrum geteilt. "
        "Damit werden Lampenspektrum, Gitter- und Detektorempfindlichkeit herausgerechnet.",
        r"R = \frac{(S - D_S)/t_S - (B - D_B)/t_B}{(W - D_W)/t_W}",
        _VARS_BASIC,
        "Probe, Untergrund gleicher Polarisation, Weißlicht gleicher Polarisation, "
        "Dunkelmessungen mit den Belichtungszeiten von Probe/Untergrund und Weißlicht.",
        "Dimensionslose, relative Streuintensität. Der Absolutwert hat keine direkte "
        "physikalische Bedeutung, weil Dunkelfeld- und Weißlichtmessung unterschiedliche "
        "Beleuchtungsgeometrien haben; aussagekräftig sind Lage, Breite und Form der Resonanz.",
        "Lampe und Aufbau sind zwischen den Messungen stabil. Das Weißlichtspektrum gibt die "
        "spektrale Form der Dunkelfeldbeleuchtung wieder. Der Untergrund wurde an einer "
        "strukturfreien Stelle mit gleicher Belichtungszeit und Polarisation gemessen. "
        + _DARK_NOTE,
        "Resonanzlagen und Linienformen verschiedener Strukturen verglichen werden sollen.",
        "Kein Streuquerschnitt, keine Extinktion, keine Transmission. An den Rändern des "
        "Spektralbereichs ist das Lampensignal klein; das Rauschen des Quotienten wächst dort "
        "stark an.",
        "Weißlicht „mit Probe“ statt „ohne Probe“ zugeordnet; Dunkelmessung mit anderer "
        "Belichtungszeit; gesättigte Pixel im Weißlicht; ROI trifft die Struktur nicht."),
    "raw": HelpTopic(
        "Rohsignal", "Unverändertes Signal der Messung.", "R = S",
        "S: mittlere Zählwerte je Pixel in der ROI.", "Nur die Messung selbst.",
        "Zählwerte (ADU), enthält Dunkelsockel, Untergrund und Lampenspektrum.",
        useful="Kontrolle der Aussteuerung und der Rohdaten.",
        limits="Nicht zwischen Messungen mit verschiedener Belichtungszeit vergleichbar."),
    "dark_corrected_rate": HelpTopic(
        "Dunkelkorrigierte Zählrate",
        "Abzug des Dunkelsignals und Bezug auf die Belichtungszeit.",
        r"R = \frac{S - D_S}{t_S}", _VARS_BASIC,
        "Messung und Dunkelmessung mit gleicher Belichtungszeit.",
        "Zählrate in Zählwerten/s.", _DARK_NOTE,
        "Messungen mit unterschiedlicher Belichtungszeit verglichen werden sollen.",
        "Enthält weiterhin Untergrund und Lampenspektrum."),
    "background_corrected_rate": HelpTopic(
        "Untergrundkorrigierte Zählrate",
        "Zählrate der Probe abzüglich der Zählrate des Untergrunds, jeweils dunkelkorrigiert.",
        r"R = \frac{S - D_S}{t_S} - \frac{B - D_B}{t_B}", _VARS_BASIC,
        "Probe, Untergrund, Dunkelmessungen.",
        "Zählwerte/s; Streusignal der Struktur multipliziert mit Lampenspektrum und "
        "Geräteempfindlichkeit.",
        "Der Untergrund ist an Proben- und Untergrundposition gleich. " + _DARK_NOTE,
        "kein Weißlicht vorliegt oder das unnormierte Signal beurteilt werden soll.",
        "Die Kurvenform ist durch das Lampenspektrum verzerrt; Resonanzlagen sind verschoben.",
        "Untergrund mit anderer Polarisation oder Belichtungszeit."),
    "s_minus_b": HelpTopic(
        "Differenz S − B", "Punktweise Differenz der Zählwerte.", "R = S - B", _VARS_BASIC,
        "Probe und Untergrund mit GLEICHER Belichtungszeit.",
        "Zählwerte. Das Dunkelsignal hebt sich nur bei gleicher Belichtungszeit heraus.",
        useful="beide Messungen dieselbe Belichtungszeit haben und keine Dunkelmessung vorliegt.",
        limits="Bei unterschiedlicher Belichtungszeit physikalisch nicht sinnvoll (Warnung)."),
    "s_over_w": HelpTopic(
        "Verhältnis S / W", "Punktweises Verhältnis der Rohzählwerte.", r"R = \frac{S}{W}",
        _VARS_BASIC, "Probe und Weißlicht.",
        "Dimensionslos, aber durch Dunkelsockel und Untergrund verfälscht.",
        limits="Der Dunkelsockel (≈ 100 Zählwerte) steckt in Zähler und Nenner; bei schwachen "
               "Signalen dominiert er das Ergebnis. Nur zur schnellen Orientierung."),
    "s_minus_b_over_w": HelpTopic(
        "Verhältnis (S − B) / W", "Untergrundkorrigierte Zählwerte geteilt durch die "
        "Rohzählwerte des Weißlichts.", r"R = \frac{S - B}{W}", _VARS_BASIC,
        "Probe, Untergrund (gleiche Belichtungszeit), Weißlicht.",
        "Dimensionslos mit konstantem Faktor aus den Belichtungszeiten.",
        limits="Der Dunkelsockel des Weißlichts bleibt im Nenner und verzerrt die Kurve dort, "
               "wo das Lampensignal schwach ist."),
    "s_minus_b_over_w_minus_b": HelpTopic(
        "Verhältnis (S − B) / (W − B)",
        "Vom Weißlicht wird dieselbe Untergrundmessung abgezogen wie von der Probe.",
        r"R = \frac{S - B}{W - B}", _VARS_BASIC, "Probe, Untergrund, Weißlicht.",
        "Dimensionslos.",
        "Sinnvoll nur, wenn Untergrund und Weißlicht mit GLEICHER Belichtungszeit und in "
        "derselben Beleuchtungsgeometrie gemessen wurden, B also der Nullpegel beider ist.",
        limits="Im mitgelieferten Datensatz hat B 5 s und W 0,02 s Belichtungszeit: W − B wird "
               "negativ und das Ergebnis ist physikalisch unbrauchbar. Das Programm warnt "
               "entsprechend.",
        errors="Verwechslung von Untergrund (Streulicht des Substrats) und Dunkelmessung."),
    "s_minus_b_over_w_minus_d": HelpTopic(
        "Verhältnis (S − B) / (W − D)",
        "Untergrundkorrigierte Zählwerte geteilt durch dunkelkorrigierte Lampenzählwerte, "
        "ohne Zeitnormierung.", r"R = \frac{S - B}{W - D_W}", _VARS_BASIC,
        "Probe, Untergrund gleicher Belichtungszeit, Weißlicht, Dunkel zum Weißlicht.",
        "Dimensionslos; entspricht dem Standardspektrum bis auf den konstanten Faktor "
        "t_S/t_W, sofern S und B gleich belichtet sind.",
        useful="der Absolutwert keine Rolle spielt."),
    "log_ratio": HelpTopic(
        "log₁₀ des normierten Streuspektrums",
        "Dekadischer Logarithmus des normierten Streuspektrums.",
        r"R_2 = \log_{10}(R_1)", "R₁: normiertes Streuspektrum.", "Wie Standardspektrum.",
        "Dimensionslos.", useful="Signale über mehrere Größenordnungen dargestellt werden.",
        limits="Nur für R₁ > 0 definiert; rauschbedingt negative Werte werden als ungültig "
               "markiert, nicht ersetzt."),
    "neg_log_ratio": HelpTopic(
        "−log₁₀ des normierten Streuspektrums",
        "Negativer dekadischer Logarithmus des normierten Streuspektrums.",
        r"R_2 = -\log_{10}(R_1)", "R₁: normiertes Streuspektrum.", "Wie Standardspektrum.",
        "Dimensionslos. KEINE Extinktion: Im Dunkelfeld wird gestreutes Licht gemessen, "
        "nicht die Abschwächung eines transmittierten Strahls.",
        limits="Die formale Ähnlichkeit zum Lambert-Beer-Gesetz hat hier keine physikalische "
               "Grundlage. Für Extinktion die Hellfeld-Auswertung verwenden."),
    "transmission": HelpTopic(
        "Transmissionsgrad (Hellfeld)",
        "Verhältnis der dunkelkorrigierten Zählraten mit und ohne Probe im Strahlengang.",
        r"T = \frac{(S - D_S)/t_S}{(W - D_W)/t_W}",
        "S: Weißlicht MIT Probe, W: Weißlicht OHNE Probe, D: passende Dunkelmessungen.",
        "Zwei Weißlichtmessungen gleicher Polarisation (mit / ohne Probe).",
        "Transmissionsgrad T, dimensionslos, typischerweise 0 … 1.",
        "Beide Messungen in Durchlicht-Geometrie, gleiche Beleuchtung, Lampe stabil.",
        "Durchlichtmessungen vorliegen (im Datensatz: „Weisslicht mit/ohne Probe“).",
        "Mittelt über die ganze ROI; einzelne Nanostrukturen füllen sie nur zu einem "
        "kleinen Teil. Reflexionsverluste des Substrats sind enthalten.",
        "Als S eine Dunkelfeldmessung gewählt – dann ist das Ergebnis kein Transmissionsgrad."),
    "extinction": HelpTopic(
        "Extinktion (Hellfeld)", "Dekadische Extinktion aus dem Transmissionsgrad.",
        r"E = -\log_{10}(T)", "T: Transmissionsgrad (siehe dort).",
        "Wie Transmissionsgrad.", "Extinktion (dekadisch), dimensionslos.",
        "Gültig nur für Durchlichtmessungen.", limits="Nur für T > 0 definiert."),
    "one_minus_t": HelpTopic(
        "Abschwächung 1 − T", "Anteil des nicht transmittierten Lichts.", "R = 1 - T",
        "T: Transmissionsgrad.", "Wie Transmissionsgrad.",
        "Dimensionslos. Summe aus Absorption, Streuung und Reflexion – keine reine Absorption.",
        limits="Ohne Reflexions- und Streumessung nicht in Absorption umrechenbar."),
}

STEP_HELP: dict[str, HelpTopic] = {
    "formula": HelpTopic(
        "Formel",
        "Berechnet aus den zugeordneten Messungen ein Spektrum. Erlaubt sind Zahlen, "
        "+ − * / ^, Klammern sowie log10(), ln(), exp(), sqrt(), abs().",
        variables="S, B, W, D_S, D_B, D_W (D = D_S), t_S, t_B, t_W, λ (lam) und R "
                  "(Ergebnis des vorherigen Schritts).",
        result="Die Einheit wird aus der Formel abgeleitet und angezeigt.",
        limits="Nicht definierte Punkte (Division durch 0, Logarithmus ≤ 0) werden als "
               "ungültig markiert und gezählt, nie ersetzt.",
        errors="Zählwerte verschieden belichteter Messungen ohne Division durch t "
               "verrechnet; Logarithmus einer einheitenbehafteten Größe."),
    "crop": HelpTopic("Zuschneiden", "Behält nur den gewählten Wellenlängenbereich.",
                      limits="Danach können Messgrößen nicht mehr punktweise in Formeln "
                             "verwendet werden."),
    "smooth": HelpTopic(
        "Glättung", "Verringert Rauschen durch lokale Mittelung.",
        variables="Savitzky-Golay: lokale Polynomanpassung; gleitender Mittelwert; "
                  "Gauß-Filter (Fenster = Halbwertsbreite in Punkten).",
        limits="Strukturen schmaler als das Fenster werden abgeflacht und verbreitert; "
               "Halbwertsbreiten werden systematisch zu groß.",
        errors="Peak-Anpassung an geglätteten Daten liefert zu kleine Unsicherheiten."),
    "baseline": HelpTopic(
        "Basislinie", "Zieht eine konstante, lineare oder polynomiale Basislinie ab, die an "
        "frei wählbare Stützbereiche angepasst wird.",
        variables="Stützbereiche in nm, z. B. „500-520; 780-800“.",
        limits="Die Stützbereiche müssen signalfrei sein, sonst wird Signal abgezogen. "
               "„Minimum“ ist durch Rauschen systematisch verfälscht."),
    "offset": HelpTopic("Versatz", "Addiert eine Konstante.", "R' = R + c"),
    "scale": HelpTopic("Skalierung", "Multipliziert mit einem Faktor.", r"R' = a \cdot R"),
    "normalize": HelpTopic(
        "Normierung", "Teilt durch Maximum, Fläche, Mittelwert oder den Wert bei einer "
        "Wellenlänge (optional innerhalb eines Bereichs).",
        limits="Die Normierung auf das Maximum ist rauschempfindlich; Absolutwerte gehen "
               "verloren."),
    "interpolate": HelpTopic(
        "Interpolation", "Lineare Interpolation auf ein gleichmäßiges Gitter.",
        limits="Es wird nie extrapoliert. Ein feineres Gitter erzeugt keine Information."),
}


def builtin_pipelines() -> list[Pipeline]:
    """Fresh copies, so that callers cannot modify the built-in presets."""
    return [Pipeline.from_dict(p.to_dict(), builtin=True) for p in BUILTIN_PIPELINES]
