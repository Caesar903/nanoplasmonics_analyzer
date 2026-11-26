"""Main window: navigation, menus, project handling."""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from .. import APP_NAME, __version__
from ..core import project as proj
from ..core.filenames import RegexConvention, default_conventions, parse_name
from ..core.presets import BUILTIN_PIPELINES, PIPELINE_HELP
from ..core.provider import SOURCE_LABELS
from ..core.settings import AppSettings, save_settings
from .context import Context
from .page_analysis import AnalysisPage
from .page_calibration import CalibrationPage
from .page_data import DataPage
from .page_export import ExportPage
from .page_figure import FigurePage
from .page_peaks import PeaksPage
from .page_references import ReferencesPage
from .page_roi import RoiPage
from .page_series import SeriesPage
from .qt import QtCore, QtGui, QtWidgets
from .widgets import ask, button, hbox, hint, scrollable, show_error, show_info, vbox

PROJECT_FILTER = "Nanoplasmonik-Projekt (*.npa.json);;Altes Projektformat (*.json);;Alle Dateien (*)"

QUICK_GUIDE = """
<h3>Kurzanleitung</h3>
<ol>
<li><b>Messdaten</b>: Messordner importieren. Die Vorschau zeigt erkannte Metadaten und
Hinweise; alles lässt sich per Doppelklick korrigieren.</li>
<li><b>Referenzen</b>: Vorschläge für Untergrund, Weißlicht und Dunkelmessungen prüfen.
Mehrdeutige Zuordnungen (z. B. Weißlicht mit/ohne Probe) auswählen.</li>
<li><b>ROI und Bild</b> (optional): eigene ROI auf dem Kamerabild, Entzerrung.</li>
<li><b>Kalibrierung</b> (empfohlen): Lampenspektrum automatisch zuordnen und die eigene
Wellenlängenachse aktivieren.</li>
<li><b>Auswertung</b>: Rechenvorschrift wählen oder eigene Schritte zusammenstellen.
Formel, Einheit und Hinweise stehen unter dem Diagramm.</li>
<li><b>Messreihen</b> und <b>Peak-Analyse</b>: Reihen vergleichen, Resonanzen anpassen.</li>
<li><b>Diagramm</b>: Abbildung gestalten und exportieren. <b>Export</b>: Daten im Stapel.</li>
</ol>
<p>Die kleinen <b>?</b>-Schaltflächen erklären Einstellungen und Rechenverfahren.</p>
<h3>Tastenkürzel</h3>
<p>Strg+1 … Strg+9 Seiten · Strg+I Ordner importieren · Strg+O / Strg+S Projekt öffnen /
speichern · F5 neu berechnen · Strg+E Abbildung exportieren · F1 diese Hilfe.<br>
Im Diagramm: Strg+Mausrad zoomt die x-Achse, Strg+Umschalt+Mausrad beide Achsen; Klick auf einen
Legendeneintrag blendet die Kurve aus.</p>
"""


class ConventionsDialog(QtWidgets.QDialog):
    """Manage user-defined filename conventions (regular expressions)."""

    def __init__(self, settings: AppSettings, parent: QtWidgets.QWidget) -> None:
        super().__init__(parent)
        self.settings = settings
        self.setWindowTitle("Dateinamensschemata")
        self.resize(760, 480)
        self.list = QtWidgets.QListWidget()
        self.list.currentRowChanged.connect(self._show)
        self.name = QtWidgets.QLineEdit()
        self.pattern = QtWidgets.QLineEdit()
        self.pattern.setPlaceholderText(
            r"z. B. ^(?P<sample>\w+)-(?P<pol>par|perp)-(?P<exposure>\d+)(?P<unit>ms|s)$")
        self.test = QtWidgets.QLineEdit()
        self.test.setPlaceholderText("Dateiname (ohne Endung) zum Testen")
        self.output = hint("")
        for edit in (self.pattern, self.test):
            edit.textChanged.connect(lambda _t: self._test())
        form = QtWidgets.QFormLayout()
        form.addRow("Name:", self.name)
        form.addRow("Regulärer Ausdruck:", self.pattern)
        form.addRow("Test:", self.test)
        close = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Close)
        close.button(QtWidgets.QDialogButtonBox.StandardButton.Close).setText("Schließen")
        close.rejected.connect(self.accept)
        self.setLayout(vbox(
            hint("Eigene Schemata werden vor dem eingebauten LabVIEW-Schema geprüft. Benannte "
                 "Gruppen: kind, sample, width, length, pol, exposure, unit (ms|s), center, "
                 "position, number, variant, lamp, comment. Die Gruppe „comment“ wird wie der "
                 "Kommentar der Aufnahmesoftware ausgewertet (z. B. 70_110_parallel_5s)."),
            self.list, form, self.output,
            hbox(button("Neu / Übernehmen", self._apply), button("Löschen", self._delete),
                 None, close), margins=10))
        self._fill()

    def _fill(self) -> None:
        self.list.clear()
        for entry in self.settings.custom_conventions:
            self.list.addItem(entry.get("name", "?"))

    def _show(self, row: int) -> None:
        if 0 <= row < len(self.settings.custom_conventions):
            entry = self.settings.custom_conventions[row]
            self.name.setText(entry.get("name", ""))
            self.pattern.setText(entry.get("pattern", ""))

    def _test(self) -> None:
        if not self.pattern.text():
            self.output.setText("")
            return
        try:
            convention = RegexConvention(self.name.text() or "Test", self.pattern.text())
        except Exception as exc:
            self.output.setText(f"⚠ Ausdruck ungültig: {exc}")
            return
        if not self.test.text():
            self.output.setText("Ausdruck ist gültig.")
            return
        p = parse_name(self.test.text(), "", default_conventions([convention]))
        self.output.setText(
            f"Schema: {p.convention} · Typ: {p.kind.value} · Probe: {p.sample_id or '–'} · "
            f"Breite/Länge: {p.width_nm}/{p.length_nm} · Polarisation: {p.polarization.value} · "
            f"Belichtung: {p.exposure_s} s · Zentrum: {p.center_nm} · Nr.: {p.number}"
            + ("\nHinweise: " + "; ".join(p.issues) if p.issues else ""))

    def _apply(self) -> None:
        name, pattern = self.name.text().strip(), self.pattern.text().strip()
        if not name or not pattern:
            return
        try:
            RegexConvention(name, pattern)
        except Exception as exc:
            show_error(self, "Schema", f"Ausdruck ungültig: {exc}")
            return
        entries = [e for e in self.settings.custom_conventions if e.get("name") != name]
        entries.append({"name": name, "pattern": pattern})
        self.settings.custom_conventions = entries
        self._fill()

    def _delete(self) -> None:
        row = self.list.currentRow()
        if 0 <= row < len(self.settings.custom_conventions):
            del self.settings.custom_conventions[row]
            self._fill()


class MainWindow(QtWidgets.QMainWindow):
    def __init__(self, settings: AppSettings) -> None:
        super().__init__()
        self.settings = settings
        self.ctx = Context(settings)
        self.setWindowTitle(APP_NAME)
        screen = QtGui.QGuiApplication.primaryScreen()
        available = screen.availableGeometry() if screen is not None else None
        if available is not None and available.width() > 0:
            self.resize(min(1500, int(available.width() * 0.94)),
                        min(920, int(available.height() * 0.92)))
        else:
            self.resize(1300, 820)
        self.nav = QtWidgets.QListWidget()
        self.nav.setObjectName("navigation")
        self.nav.setFixedWidth(150)
        self.stack = QtWidgets.QStackedWidget()
        self.figure_page = FigurePage(self.ctx)
        self.data_page = DataPage(self.ctx)
        self.pages: list[QtWidgets.QWidget] = [
            self.data_page, ReferencesPage(self.ctx), RoiPage(self.ctx),
            CalibrationPage(self.ctx), AnalysisPage(self.ctx), SeriesPage(self.ctx),
            PeaksPage(self.ctx), self.figure_page,
            ExportPage(self.ctx, lambda: dict(self.figure_page.plot_style))]
        for index, page in enumerate(self.pages, 1):
            self.nav.addItem(f"{index}  {page.title}")
            # Scroll areas let the window shrink below a page's natural size
            # (small or strongly scaled screens) instead of cutting it off.
            self.stack.addWidget(scrollable(page))
        self.nav.currentRowChanged.connect(self._page_changed)
        central = QtWidgets.QWidget()
        central.setLayout(hbox(self.nav, self.stack))
        self.setCentralWidget(central)
        self.source_label = QtWidgets.QLabel()
        self.axis_label = QtWidgets.QLabel()
        self.pipeline_label = QtWidgets.QLabel()
        for label in (self.pipeline_label, self.source_label, self.axis_label):
            self.statusBar().addPermanentWidget(label)
        self.ctx.status.connect(lambda text: self.statusBar().showMessage(text, 9000))
        for signal in (self.ctx.numerics_changed, self.ctx.pipeline_changed,
                       self.ctx.project_replaced, self.ctx.measurements_changed):
            signal.connect(self._update_status)
        self._build_menus()
        self.ctx.replace_project(None)
        self.nav.setCurrentRow(0)
        self._update_status()
        if settings.window_geometry:
            self.restoreGeometry(QtCore.QByteArray.fromBase64(
                settings.window_geometry.encode("ascii")))

    # ---------------------------------------------------------------- menus
    def _action(self, menu: QtWidgets.QMenu, text: str, slot, shortcut: str = "",
                tip: str = "") -> QtGui.QAction:
        action = QtGui.QAction(text, self)
        if shortcut:
            action.setShortcut(QtGui.QKeySequence(shortcut))
        if tip:
            action.setStatusTip(tip)
        action.triggered.connect(lambda _checked=False: slot())
        menu.addAction(action)
        return action

    def _build_menus(self) -> None:
        bar = self.menuBar()
        file_menu = bar.addMenu("&Datei")
        self._action(file_menu, "&Neues Projekt", self.new_project, "Ctrl+N")
        self._action(file_menu, "Projekt &öffnen …", self.open_project, "Ctrl+O")
        self.recent_menu = file_menu.addMenu("Zuletzt geöffnet")
        self._action(file_menu, "Projekt &speichern", self.save_project, "Ctrl+S")
        self._action(file_menu, "Projekt speichern &unter …", self.save_project_as,
                     "Ctrl+Shift+S")
        file_menu.addSeparator()
        self._action(file_menu, "Messordner &importieren …", self.data_page.import_directory,
                     "Ctrl+I")
        self._action(file_menu, "Messdateien hinzufügen …", self.data_page.import_files)
        self._action(file_menu, "Verschobene Messdaten neu zuordnen …", self.relink,
                     tip="Sucht fehlende Messdateien in einem anderen Ordner")
        file_menu.addSeparator()
        self._action(file_menu, "Abbildung exportieren …", self.figure_page.export, "Ctrl+E")
        file_menu.addSeparator()
        self._action(file_menu, "&Beenden", self.close, "Ctrl+Q")
        view_menu = bar.addMenu("&Ansicht")
        for index, page in enumerate(self.pages):
            self._action(view_menu, page.title, lambda i=index: self.nav.setCurrentRow(i),
                         f"Ctrl+{index + 1}")
        view_menu.addSeparator()
        self._action(view_menu, "Neu berechnen", self.recompute, "F5",
                     "Verwirft alle Zwischenergebnisse und liest die Dateien neu")
        tools = bar.addMenu("E&xtras")
        self._action(tools, "Dateinamensschemata …", self.edit_conventions)
        self._action(tools, "Bildspeicher …", self.edit_cache,
                     tip="Arbeitsspeicher für geladene Kamerabilder")
        help_menu = bar.addMenu("&Hilfe")
        self._action(help_menu, "Kurzanleitung", self.show_guide, "F1")
        self._action(help_menu, "Rechenverfahren im Überblick", self.show_methods)
        self._action(help_menu, f"Über {APP_NAME}", self.show_about)
        self._fill_recent()

    def _fill_recent(self) -> None:
        self.recent_menu.clear()
        for path in self.settings.recent_projects:
            self._action(self.recent_menu, path, lambda p=path: self.open_project(p))
        self.recent_menu.setEnabled(bool(self.settings.recent_projects))

    # ----------------------------------------------------------------- pages
    def _page_changed(self, row: int) -> None:
        self.stack.setCurrentIndex(row)
        page = self.pages[row]
        if hasattr(page, "refresh"):
            page.refresh()

    def _update_status(self) -> None:
        project = self.ctx.project
        name = self.ctx.session.pipeline().name
        self.pipeline_label.setText(name if len(name) <= 30 else name[:29] + "…")
        self.pipeline_label.setToolTip(f"Aktive Rechenvorschrift: {name}")
        self.source_label.setText("DAT" if project.source_mode == "dat" else "Bild + ROI")
        self.source_label.setToolTip(f"Datenquelle: {SOURCE_LABELS[project.source_mode]}")
        calibrated = bool(project.use_calibration and project.calibration)
        self.axis_label.setText("λ kalibriert" if calibrated else "λ Geräteachse")
        self.axis_label.setToolTip("Wellenlängenachse: eigene Kalibrierung" if calibrated
                                   else "Wellenlängenachse: Näherungsachse der .dat-Datei")
        name = project.path.name if project.path else "unbenannt"
        self.setWindowTitle(f"{name} – {APP_NAME}")

    def recompute(self) -> None:
        self.ctx.session.provider.clear()
        self.ctx.session._results.clear()
        self.ctx.numerics_changed.emit()
        self._page_changed(self.nav.currentRow())
        self.ctx.status.emit("Alle Zwischenergebnisse verworfen und neu berechnet.")

    # --------------------------------------------------------------- project
    def _confirm_discard(self) -> bool:
        if not self.ctx.dirty or not self.ctx.project.measurements:
            return True
        buttons = QtWidgets.QMessageBox.StandardButton
        answer = QtWidgets.QMessageBox.question(
            self, "Ungespeicherte Änderungen",
            "Das Projekt enthält ungespeicherte Änderungen. Jetzt speichern?",
            buttons.Save | buttons.Discard | buttons.Cancel, buttons.Save)
        if answer == buttons.Save:
            return self.save_project()
        return answer == buttons.Discard

    def new_project(self) -> None:
        if self._confirm_discard():
            self.ctx.replace_project(None)
            self._page_changed(self.nav.currentRow())

    def open_project(self, path: Optional[str] = None) -> None:
        if not self._confirm_discard():
            return
        if not path:
            path, _ = QtWidgets.QFileDialog.getOpenFileName(
                self, "Projekt öffnen", self.settings.last_directory, PROJECT_FILTER)
        if not path:
            return
        try:
            project = proj.load_project(path)
        except (proj.ProjectError, OSError, KeyError, ValueError) as exc:
            show_error(self, "Projekt kann nicht geöffnet werden", exc)
            return
        self.ctx.replace_project(project)
        self.settings.add_recent(path)
        self.settings.last_directory = str(Path(path).parent)
        self._fill_recent()
        self._page_changed(self.nav.currentRow())
        missing = proj.missing_measurements(project)
        if project.migration_notes:
            show_info(self, "Projekt aus älterer Version übernommen",
                      "\n\n".join(project.migration_notes))
            self.ctx.dirty = True
        if missing:
            if ask(self, "Messdateien nicht gefunden",
                   f"{len(missing)} Messdatei(en) wurden nicht gefunden (verschoben oder "
                   "umbenannt?). Jetzt den neuen Datenordner angeben?"):
                self.relink()
        self.ctx.status.emit(f"Projekt geöffnet: {path}")

    def relink(self) -> None:
        missing = proj.missing_measurements(self.ctx.project)
        if not missing:
            show_info(self, "Messdaten", "Alle Messdateien des Projekts sind vorhanden.")
            return
        directory = QtWidgets.QFileDialog.getExistingDirectory(
            self, "Neuer Datenordner", self.settings.last_directory)
        if not directory:
            return
        fixed = proj.relink(self.ctx.project, directory)
        self.ctx.measurements_changed.emit()
        self.ctx.numerics_changed.emit()
        show_info(self, "Messdaten", f"{fixed} von {len(missing)} fehlenden Messungen wurden "
                                     "gefunden.")

    def save_project(self) -> bool:
        if self.ctx.project.path is None or not str(self.ctx.project.path).endswith(
                proj.PROJECT_SUFFIX):
            return self.save_project_as()
        return self._write(self.ctx.project.path)

    def save_project_as(self) -> bool:
        start = str(self.ctx.project.path or Path(self.settings.last_directory or ".")
                    / f"Auswertung{proj.PROJECT_SUFFIX}")
        path, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Projekt speichern", start,
                                                        PROJECT_FILTER)
        return bool(path) and self._write(Path(path))

    def _write(self, path: Path) -> bool:
        self.figure_page.store()
        self.ctx.project.fits = {mid: fit.to_dict() for mid, fit in self.ctx.fits.items()}
        try:
            written = proj.save_project(self.ctx.project, path)
        except OSError as exc:
            show_error(self, "Speichern fehlgeschlagen", exc)
            return False
        self.ctx.dirty = False
        self.settings.add_recent(written)
        self._fill_recent()
        self._update_status()
        self.ctx.status.emit(f"Projekt gespeichert: {written}")
        return True

    # ----------------------------------------------------------------- tools
    def edit_conventions(self) -> None:
        ConventionsDialog(self.settings, self).exec()
        save_settings(self.settings)

    def edit_cache(self) -> None:
        value, ok = QtWidgets.QInputDialog.getInt(
            self, "Bildspeicher", "Arbeitsspeicher für geladene Kamerabilder (MB).\n"
            "Ein 16-Bit-Bild mit 2560 × 2160 Pixeln belegt etwa 11 MB.",
            self.settings.frame_cache_mb, 64, 16384, 64)
        if ok:
            self.settings.frame_cache_mb = value
            self.ctx.session.provider.frames.max_bytes = value * 1024 * 1024

    def _text_dialog(self, title: str, html: str) -> None:
        dialog = QtWidgets.QDialog(self)
        dialog.setWindowTitle(title)
        dialog.resize(760, 640)
        browser = QtWidgets.QTextBrowser()
        browser.setHtml(html)
        browser.setOpenExternalLinks(False)
        close = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Close)
        close.button(QtWidgets.QDialogButtonBox.StandardButton.Close).setText("Schließen")
        close.rejected.connect(dialog.accept)
        dialog.setLayout(vbox(browser, close, margins=10))
        dialog.exec()

    def show_guide(self) -> None:
        self._text_dialog("Kurzanleitung", QUICK_GUIDE)

    def show_methods(self) -> None:
        parts = ["<h3>Mitgelieferte Rechenverfahren</h3>"]
        for p in BUILTIN_PIPELINES:
            topic = PIPELINE_HELP[p.key]
            steps = " → ".join(s.params["expression"] for s in p.steps)
            parts.append(f"<h4>{p.name}</h4><p><code>{steps}</code></p>")
            parts += [f"<p><b>{head}</b><br>{body}</p>" for head, body in topic.sections()]
        self._text_dialog("Rechenverfahren", "".join(parts))

    def show_about(self) -> None:
        show_info(self, f"Über {APP_NAME}",
                  f"{APP_NAME} {__version__}\n\nAuswertung von Dunkelfeld-Mikrospektroskopie "
                  "an plasmonischen Nanostrukturen.\n\nDie Messdateien werden ausschließlich "
                  "gelesen und nie verändert.")

    def closeEvent(self, event: QtGui.QCloseEvent) -> None:
        if not self._confirm_discard():
            event.ignore()
            return
        self.settings.window_geometry = bytes(self.saveGeometry().toBase64()).decode("ascii")
        save_settings(self.settings)
        event.accept()
