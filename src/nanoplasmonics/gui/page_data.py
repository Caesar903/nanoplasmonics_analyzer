"""Page 'Messdaten': import, review and correction of metadata."""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from ..core import importer
from ..core.filenames import default_conventions
from ..core.io import DataFormatError
from ..core.labels import KIND_LABELS
from ..core.models import Kind
from ..core.plotting import Curve
from ..core.session import Session
from .context import Context
from .qt import QtWidgets, Qt
from .tables import MeasurementModel, make_measurement_view, selected_ids
from .widgets import (HelpButton, PlotWidget, ask, button, hbox, heading, hint, show_error,
                      vbox)
from .workers import run_task

IMPORT_HELP = (
    "Der gewählte Ordner wird samt Unterordnern durchsucht. Zusammengehörige Gerätespektren "
    "(.dat) und Kamerabilder (.png/.tif) werden gepaart; aus Dateiname, Ordner und DAT-Kopf "
    "werden Messtyp, Probe, Abmessungen, Polarisation, Belichtungszeit, Zentralwellenlänge, "
    "Position und laufende Nummer gelesen. Es werden nur Dateiköpfe gelesen und nichts "
    "verändert. Alle Angaben lassen sich in der Tabelle per Doppelklick korrigieren; "
    "korrigierte Werte erscheinen fett und bleiben bei erneutem Import erhalten.")


class ImportDialog(QtWidgets.QDialog):
    """Preview of an import: metadata, classification and problems."""

    def __init__(self, result: importer.ImportResult, parent: QtWidgets.QWidget) -> None:
        super().__init__(parent)
        self.setWindowTitle("Importvorschau")
        self.resize(1250, 680)
        self.scan = result
        self.preview = Session()
        self.preview.add_import(result)
        self.model = MeasurementModel(lambda: self.preview)
        self.view, self.proxy = make_measurement_view(self.model)
        counts: dict[Kind, int] = {}
        for m in result.measurements:
            counts[m.kind] = counts.get(m.kind, 0) + 1
        summary = ", ".join(f"{n} × {KIND_LABELS[k]}" for k, n in counts.items())
        problems = result.problem_count()
        open_refs = sum(1 for a in self.preview.project.assignments.values()
                        for role in ("background", "white")
                        if a.get(role) and a[role].status == "ambiguous")
        text = (f"<b>{result.root}</b><br>{summary}<br>{problems} Datei(en) mit Hinweisen, "
                f"{open_refs} mehrdeutige Referenzzuordnung(en), "
                f"{len(result.skipped)} nicht lesbare Datei(en).")
        info = QtWidgets.QLabel(text)
        info.setTextFormat(Qt.TextFormat.RichText)
        self.show_aux = QtWidgets.QCheckBox("Übersichtsbilder und Bildschirmfotos anzeigen")
        self.show_aux.toggled.connect(self._filter)
        self.only_problems = QtWidgets.QCheckBox("Nur Dateien mit Hinweisen")
        self.only_problems.toggled.connect(self._filter)
        self.replace = QtWidgets.QCheckBox("Vorhandene Messungen des Projekts ersetzen")
        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.StandardButton.Ok
            | QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Ok).setText("Importieren")
        buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Cancel).setText("Abbrechen")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = vbox(info, hbox(self.show_aux, self.only_problems, None,
                                 HelpButton(IMPORT_HELP, "Automatischer Import")),
                      self.view,
                      hint("Doppelklick auf eine Zelle korrigiert den erkannten Wert. "
                           "Mehrdeutige Referenzen werden nach dem Import auf der Seite "
                           "„Referenzen“ aufgelöst – das Programm wählt nicht stillschweigend."),
                      hbox(self.replace, None, buttons), margins=10)
        self.setLayout(layout)
        if result.skipped:
            skipped = "\n".join(f"{p.name}: {reason}" for p, reason in result.skipped[:20])
            layout.insertWidget(1, hint("Nicht lesbar:\n" + skipped))

    def _filter(self) -> None:
        self.proxy.show_auxiliary = self.show_aux.isChecked()
        self.proxy.only_problems = self.only_problems.isChecked()
        self.proxy.invalidate()

    def edited_result(self) -> importer.ImportResult:
        return importer.ImportResult(self.scan.root,
                                     list(self.preview.project.measurements.values()))


class DataPage(QtWidgets.QWidget):
    title = "Messdaten"

    def __init__(self, ctx: Context) -> None:
        super().__init__()
        self.ctx = ctx
        self.model = MeasurementModel(lambda: ctx.session)
        self.view, self.proxy = make_measurement_view(self.model)
        self.model.edited.connect(self._metadata_edited)
        self.view.selectionModel().selectionChanged.connect(lambda *_: self._selection_changed())
        self.filter_edit = QtWidgets.QLineEdit()
        self.filter_edit.setPlaceholderText("Filtern (Name, Typ, Polarisation …)")
        self.filter_edit.setClearButtonEnabled(True)
        self.filter_edit.textChanged.connect(self.proxy.setFilterFixedString)
        self.show_aux = QtWidgets.QCheckBox("auch Bilder")
        self.show_aux.setToolTip("Übersichtsbilder und Bildschirmfotos ohne Spektrum anzeigen")
        self.show_aux.toggled.connect(self._filter_changed)
        self.only_problems = QtWidgets.QCheckBox("nur Hinweise")
        self.only_problems.setToolTip("Nur Dateien mit Hinweisen anzeigen")
        self.only_problems.toggled.connect(self._filter_changed)
        self.summary = hint("")
        self.details = QtWidgets.QPlainTextEdit()
        self.details.setReadOnly(True)
        self.details.setMaximumHeight(84)
        self.plot = PlotWidget(min_height=170, title="Rohspektren")
        self.plot.placeholder = ("Zeilen in der Tabelle markieren, um die Rohspektren "
                                 "zu sehen.")
        self.view.setMinimumHeight(220)
        tools = hbox(
            button("Ordner importieren …", self.import_directory, "Strg+I", primary=True),
            button("Dateien …", self.import_files, "Einzelne Messdateien hinzufügen"),
            button("Entfernen", self.remove_selected,
                   "Entfernt die Auswahl aus dem Projekt. Die Dateien bleiben unverändert."),
            HelpButton(IMPORT_HELP, "Automatischer Import"), None)
        filters = hbox(self.filter_edit, self.show_aux, self.only_problems)
        top = QtWidgets.QWidget()
        top.setLayout(vbox(heading("Messdaten"), tools, filters, self.view, self.summary))
        bottom = QtWidgets.QWidget()
        bottom.setLayout(vbox(hbox(QtWidgets.QLabel("Rohspektrum der Auswahl"), None),
                              self.plot, self.details))
        splitter = QtWidgets.QSplitter(Qt.Orientation.Vertical)
        splitter.addWidget(top)
        splitter.addWidget(bottom)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        splitter.setSizes([430, 300])
        self.setLayout(vbox(splitter, margins=8))
        ctx.project_replaced.connect(self.refresh)
        ctx.measurements_changed.connect(self.refresh)

    # -------------------------------------------------------------- import
    def import_directory(self, directory: Optional[str] = None) -> None:
        if not directory:
            directory = QtWidgets.QFileDialog.getExistingDirectory(
                self, "Messordner wählen", self.ctx.settings.last_directory)
        if not directory:
            return
        self.ctx.settings.last_directory = directory
        conventions = default_conventions(self.ctx.settings.conventions())
        run_task(self, "Messordner wird durchsucht",
                 lambda progress, cancelled: importer.scan_directory(
                     directory, conventions, True, progress, cancelled),
                 self._preview_import)

    def import_files(self) -> None:
        files, _ = QtWidgets.QFileDialog.getOpenFileNames(
            self, "Messdateien wählen", self.ctx.settings.last_directory,
            "Messdateien (*.dat *.png *.tif *.tiff);;Alle Dateien (*)")
        if not files:
            return
        self.ctx.settings.last_directory = str(Path(files[0]).parent)
        try:
            result = importer.import_files(
                files, self.ctx.project.root,
                default_conventions(self.ctx.settings.conventions()))
        except (DataFormatError, OSError) as exc:
            show_error(self, "Import nicht möglich", exc)
            return
        self._preview_import(result)

    def _preview_import(self, result: importer.ImportResult) -> None:
        if result.cancelled:
            self.ctx.status.emit("Import abgebrochen.")
            return
        if not result.measurements:
            show_error(self, "Import", "Im gewählten Ordner wurden keine Messdateien gefunden.")
            return
        dialog = ImportDialog(result, self)
        if dialog.exec() != QtWidgets.QDialog.DialogCode.Accepted:
            return
        added = self.ctx.session.add_import(dialog.edited_result(), dialog.replace.isChecked())
        self.ctx.measurements_changed.emit()
        self.ctx.numerics_changed.emit()
        self.ctx.status.emit(f"{added} neue Messung(en) importiert.")

    def remove_selected(self) -> None:
        ids = selected_ids(self.view)
        if ids and ask(self, "Entfernen", f"{len(ids)} Messung(en) aus dem Projekt entfernen?\n"
                                          "Die Dateien auf dem Datenträger bleiben erhalten."):
            self.ctx.session.remove_measurements(ids)
            self.ctx.measurements_changed.emit()
            self.ctx.numerics_changed.emit()

    # ------------------------------------------------------------- display
    def _metadata_edited(self) -> None:
        self.ctx.numerics_changed.emit()
        self.ctx.dirty = True
        self._update_summary()

    def _filter_changed(self) -> None:
        self.proxy.show_auxiliary = self.show_aux.isChecked()
        self.proxy.only_problems = self.only_problems.isChecked()
        self.proxy.invalidate()

    def refresh(self) -> None:
        self.model.reload()
        self._update_summary()
        self._selection_changed()

    def _update_summary(self) -> None:
        project = self.ctx.project
        spectral = project.spectral()
        problems = sum(1 for m in project.measurements.values() if m.issues or m.missing)
        self.summary.setText(
            f"{len(project.measurements)} Dateien, davon {len(spectral)} Spektren; "
            f"{problems} mit Hinweisen. Datenordner: {project.root or '–'}")

    def _selection_changed(self) -> None:
        ids = selected_ids(self.view)
        self.ctx.selection = ids
        curves, notes = [], []
        for mid in ids[:12]:
            m = self.ctx.project.measurements.get(mid)
            if m is None:
                continue
            notes.append(f"{m.name}\n   {m.dat_path or m.image_path}")
            notes += [f"   ⚠ {issue}" for issue in m.issues]
            if not m.is_spectral:
                continue
            try:
                s = self.ctx.session.raw_spectrum(mid)
            except (DataFormatError, OSError, ValueError) as exc:
                notes.append(f"   ✖ {exc}")
                continue
            curves.append(Curve(mid, s.x, s.y, meta=self.ctx.curve_meta(m), unit=s.unit,
                                quantity=s.quantity, x_unit=s.x_unit))
        self.plot.set_content(curves, {"label_template": "{name}", "legend_size": 7.5})
        self.details.setPlainText("\n".join(notes))
