"""Page 'Export und Bericht': batch export and project report."""
from __future__ import annotations

from pathlib import Path

from ..core.export import batch_export
from ..core.fields import Field
from ..core.models import Kind
from .context import Context
from .qt import QtGui, QtWidgets
from .widgets import Form, HelpButton, button, hbox, heading, hint, show_error, vbox
from .workers import run_task

HELP = (
    "Schreibt für jede gewählte Messung eine Datendatei mit Wellenlänge, Ergebnis, "
    "Unsicherheit (falls vorhanden) und Anpassungskurve. Im Dateikopf stehen "
    "Rechenvorschrift, zugeordnete Referenzen, Belichtungszeiten, alle Verarbeitungsschritte "
    "und Hinweise. Zusätzlich entstehen „Auswertung_Metadaten.json“ (maschinenlesbar) und – "
    "bei vorhandenen Anpassungen – „Anpassungsparameter“. Ungültige Punkte werden als NaN "
    "geschrieben, nie ausgelassen. Vorhandene Dateien werden nicht überschrieben (Zähler im "
    "Namen). Die Messdaten selbst werden nie verändert.")
FIELDS = [
    Field("scope", "Messungen", "choice", "samples",
          [("samples", "alle Proben"), ("selection", "aktuelle Auswahl (Seite Auswertung)"),
           ("fitted", "alle mit Anpassung")]),
    Field("format", "Datenformat", "choice", "csv",
          [("csv", "CSV"), ("txt", "TXT (tabulatorgetrennt)")]),
    Field("delimiter", "Spaltentrenner (CSV)", "choice", ";",
          [(";", "Semikolon"), (",", "Komma"), ("\t", "Tabulator")]),
    Field("decimal", "Dezimalzeichen", "choice", ",", [(",", "Komma"), (".", "Punkt")],
          help="Für deutsches Excel: Semikolon und Komma. Für Origin, Python, MATLAB: "
               "Komma bzw. Tabulator und Punkt."),
    Field("name", "Dateiname", "text", "{label}",
          help="Platzhalter: {label} Bezeichnung, {id} Messkennung, {index} laufende Nummer."),
    Field("png", "Abbildung je Messung: PNG", "bool", False),
    Field("pdf", "Abbildung je Messung: PDF", "bool", False),
    Field("svg", "Abbildung je Messung: SVG", "bool", False),
    Field("tiff", "Abbildung je Messung: TIFF", "bool", False),
]


class ExportPage(QtWidgets.QWidget):
    title = "Export"

    def __init__(self, ctx: Context, figure_style_getter) -> None:
        super().__init__()
        self.ctx = ctx
        self._style = figure_style_getter
        self.form = Form(FIELDS)
        self.form.changed.connect(lambda _k: self._store())
        self.report = QtWidgets.QPlainTextEdit()
        self.report.setReadOnly(True)
        self.report.setLineWrapMode(QtWidgets.QPlainTextEdit.LineWrapMode.NoWrap)
        self.report.setFont(QtGui.QFontDatabase.systemFont(
            QtGui.QFontDatabase.SystemFont.FixedFont))
        box = QtWidgets.QGroupBox("Stapelexport")
        box.setLayout(vbox(
            self.form,
            hint("Abbildungen verwenden die Gestaltung der Seite „Diagramm“."),
            hbox(button("Exportieren …", self.export, primary=True),
                 HelpButton(HELP, "Stapelexport"), None)))
        box.setMaximumWidth(460)
        right = QtWidgets.QWidget()
        right.setLayout(vbox(
            hbox(QtWidgets.QLabel("Projektbericht"), None,
                 button("Aktualisieren", self.refresh),
                 button("Bericht speichern …", self._save_report)),
            self.report))
        self.setLayout(vbox(heading("Export und Bericht"),
                            hbox(vbox(box, None), right), margins=8))
        ctx.project_replaced.connect(self._project_replaced)

    def _project_replaced(self) -> None:
        values = {"delimiter": self.ctx.settings.csv_delimiter,
                  "decimal": self.ctx.settings.csv_decimal}
        values.update(self.ctx.project.export)
        self.form.set_values(values)
        self.refresh()

    def _store(self) -> None:
        values = self.form.values()
        self.ctx.project.export = values
        self.ctx.settings.csv_delimiter = values["delimiter"]
        self.ctx.settings.csv_decimal = values["decimal"]
        self.ctx.dirty = True

    def refresh(self) -> None:
        self.report.setPlainText(self.ctx.session.report())

    def _save_report(self) -> None:
        path, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Bericht speichern",
                                                        "Projektbericht.txt", "Text (*.txt)")
        if path:
            Path(path).write_text(self.ctx.session.report(), encoding="utf-8")
            self.ctx.status.emit(f"Bericht gespeichert: {path}")

    def export(self) -> None:
        values = self.form.values()
        if values["format"] == "csv" and values["delimiter"] == values["decimal"]:
            show_error(self, "Export", "Spaltentrenner und Dezimalzeichen dürfen nicht "
                                       "gleich sein.")
            return
        ctx = self.ctx
        if values["scope"] == "selection":
            ids = list(ctx.selection)
        elif values["scope"] == "fitted":
            ids = list(ctx.fits)
        else:
            ids = [m.id for m in ctx.project.of_kind(Kind.SAMPLE)]
        if not ids:
            show_error(self, "Export", "Es sind keine Messungen ausgewählt.")
            return
        directory = QtWidgets.QFileDialog.getExistingDirectory(
            self, "Zielordner", ctx.settings.last_directory)
        if not directory:
            return
        figures = [f for f in ("png", "pdf", "svg", "tiff") if values[f]]
        style = self._style()

        def task(progress, cancelled):
            computed = ctx.session.compute_many(ids, None, None, cancelled)
            results = {k: v for k, v in computed.items() if not isinstance(v, Exception)}
            errors = [f"{ctx.label(k)}: {v}" for k, v in computed.items()
                      if isinstance(v, Exception)]
            labels = {mid: ctx.label(mid) for mid in results}
            curves = {}
            if figures:
                for mid, result in results.items():
                    curves[mid] = [ctx.curve(mid, result)] + (
                        ctx.fit_curves(mid, ctx.fits[mid]) if mid in ctx.fits else [])
            fits = {mid: ctx.fits[mid] for mid in results if mid in ctx.fits}
            written = batch_export(directory, results, labels, fits, values["format"],
                                   values["delimiter"], values["decimal"], figures, curves,
                                   style, values["name"], progress, cancelled)
            return written, errors

        def done(outcome):
            written, errors = outcome
            ctx.settings.last_directory = directory
            ctx.status.emit(f"{len(written)} Datei(en) nach {directory} geschrieben.")
            if errors:
                show_error(self, "Nicht exportiert", "\n".join(errors[:25]))

        run_task(self, "Export läuft", task, done)
