"""Page 'Peak-Analyse': detection, multi-peak fitting, result table."""
from __future__ import annotations

from dataclasses import replace
from typing import Optional

import numpy as np

from ..core import peaks
from ..core.export import export_fit_table
from ..core.forms import PEAK_FIELDS
from ..core.io import DataFormatError
from ..core.models import Kind
from ..core.pipeline import PipelineError
from ..core.plotting import Annotation
from .context import Context
from .qt import QtCore, QtGui, QtWidgets, Qt
from .widgets import (Form, HelpButton, PlotWidget, button, hbox, heading, hint, scrollable,
                      show_error, vbox)
from .workers import run_task

HELP = (
    "Angepasst wird die Summe aus einem oder mehreren Profilen und einer Basislinie nach der "
    "Methode der kleinsten Quadrate, innerhalb des gewählten Fensters.<br><br>"
    "<b>Unsicherheiten</b> sind formale 1σ-Werte aus der Krümmung der Fehlerquadratsumme. "
    "Ohne Messunsicherheiten werden sie mit der Reststreuung skaliert; das setzt unabhängige, "
    "gleich verrauschte Punkte voraus. Systematische Beiträge (Wahl von Fenster, Basislinie "
    "und Profil, Wellenlängenkalibrierung) sind nicht enthalten und meist größer.<br><br>"
    "<b>Gütemaße</b>: R² (Anteil erklärter Varianz), RMSE (Reststreuung), bei gewichteter "
    "Anpassung χ²/Freiheitsgrad (≈ 1 bei passendem Modell).<br><br>"
    "Unzuverlässige Anpassungen werden rot markiert und begründet, z. B. wenn das Maximum "
    "am Rand des Fensters liegt, die Breite größer als das Fenster ist oder der Peak nicht "
    "signifikant ist. Es wird nie stillschweigend ein anderes Modell verwendet.")
COLUMNS = ["Profil", "Zentrum", "Höhe", "Breite (FWHM)", "Zentrum fest", "Zentrum min",
           "Zentrum max"]
_BY_KEY = {f.key: f for f in PEAK_FIELDS}
WINDOW_FIELDS = [_BY_KEY[k] for k in ("window_min", "window_max")]
MODEL_FIELDS = [_BY_KEY[k] for k in ("model", "baseline", "axis", "use_sigma")]
DETECT_FIELDS = [replace(_BY_KEY[k], advanced=False, section="")
                 for k in ("prominence", "distance", "max_peaks")]
PEAKS_HELP = (
    "Dieser Schritt ist nur nötig, wenn mehrere Peaks gleichzeitig angepasst, Startwerte "
    "vorgegeben oder die Lage festgehalten werden sollen. Bleibt die Tabelle leer, wird "
    "genau ein Peak mit automatisch bestimmten Startwerten angepasst.<br><br>"
    "<b>Suchen</b> trägt die im Fenster erkannten Maxima ein (Empfindlichkeit über die drei "
    "Werte darunter). <b>Klick im Diagramm</b>: Knopf drücken, dann im Diagramm auf den "
    "Gipfel klicken. Die Werte in der Tabelle lassen sich überschreiben; „Zentrum fest“ "
    "hält die Lage bei der Anpassung fest, „Zentrum min/max“ begrenzen sie.")


class _Forms:
    """Presents several forms as one (values, single value, loading)."""

    def __init__(self, *forms: Form) -> None:
        self.forms = forms

    def values(self) -> dict:
        out: dict = {}
        for form in self.forms:
            out.update(form.values())
        return out

    def value(self, key: str):
        return self.values()[key]

    def set_values(self, values: dict) -> None:
        for form in self.forms:
            form.set_values(values)


class PeaksPage(QtWidgets.QWidget):
    title = "Peak-Analyse"

    def __init__(self, ctx: Context) -> None:
        super().__init__()
        self.ctx = ctx
        self._spectrum = None
        self.list = QtWidgets.QListWidget()
        self.list.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.ExtendedSelection)
        self.list.currentItemChanged.connect(lambda *_: self._show())
        self.list.setMinimumWidth(165)
        self.plot = PlotWidget(title="Peak-Analyse")
        self.plot.placeholder = "Links eine Messung auswählen."
        self.plot.range_selected.connect(self._window_selected)
        self.plot.point_clicked.connect(self._add_peak_at)
        self.window_form = Form(WINDOW_FIELDS, debounce_ms=200)
        self.model_form = Form(MODEL_FIELDS, debounce_ms=200)
        self.detect_form = Form(DETECT_FIELDS, debounce_ms=200)
        self.form = _Forms(self.window_form, self.model_form, self.detect_form)
        for form in (self.window_form, self.model_form, self.detect_form):
            form.changed.connect(self._config_changed)
        self.guesses = QtWidgets.QTableWidget(0, len(COLUMNS))
        self.guesses.setHorizontalHeaderLabels(COLUMNS)
        self.guesses.verticalHeader().setVisible(False)
        self.guesses.setMinimumHeight(96)
        self.guesses.setMaximumHeight(130)
        self.guesses.setToolTip("Startwerte in der Einheit der Anpassungsachse. Leere Grenzen = "
                                "Fenstergrenzen. Profil: lorentz, gauss, pseudo_voigt, voigt.")
        self.suggest = QtWidgets.QCheckBox("Fenster je Messung automatisch wählen")
        self.suggest.setToolTip("Für jede Messung ohne gespeichertes Fenster wird eines um ihr "
                                "stärkstes Maximum gelegt. Ohne Haken gilt das Fenster aus "
                                "Schritt 1 für alle.")
        self.suggest.setChecked(True)
        self.pick_hint = hint("")
        self.message = QtWidgets.QLabel("")
        self.message.setWordWrap(True)
        self.message.setTextFormat(Qt.TextFormat.RichText)
        self.results = QtWidgets.QTableWidget(0, 9)
        self.results.setHorizontalHeaderLabels(
            ["Messung", "Peak", "Profil", "Zentrum (nm)", "± (nm)", "FWHM (nm)", "Höhe",
             "R²", "Bewertung"])
        self.results.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.results.verticalHeader().setVisible(False)
        self.results.horizontalHeader().setStretchLastSection(True)
        self.results.setMinimumHeight(110)
        self.results.setMaximumHeight(190)

        step1 = QtWidgets.QGroupBox("1 · Bereich der Anpassung")
        step1.setLayout(vbox(
            self.window_form,
            hbox(button("Vorschlagen", self._suggest_window,
                        "Fenster um das stärkste Maximum legen (Breite nach der geschätzten "
                        "Halbwertsbreite)"),
                 button("Im Diagramm wählen", self._arm_span,
                        "Danach im Diagramm mit gedrückter Maustaste den Bereich markieren")),
            hint("Der blau hinterlegte Bereich im Diagramm wird angepasst.")))
        step2 = QtWidgets.QGroupBox("2 · Modell")
        step2.setLayout(vbox(self.model_form))
        step3 = QtWidgets.QGroupBox("3 · Peaks vorgeben (optional)")
        step3.setLayout(vbox(
            hbox(hint("Leer lassen für einen Peak mit automatischen Startwerten."),
                 HelpButton(PEAKS_HELP, "Peaks vorgeben")),
            self.guesses,
            hbox(button("Suchen", self._detect, "Maxima im Fenster suchen und eintragen"),
                 button("Klick im Diagramm", self._arm_pick,
                        "Danach im Diagramm auf den Gipfel eines Peaks klicken"),
                 button("Zeile löschen", self._remove_guess,
                        "Markierte Zeile aus der Tabelle entfernen")),
            self.pick_hint, self.detect_form))
        step4 = QtWidgets.QGroupBox("4 · Anpassen")
        step4.setLayout(vbox(
            button("Angezeigte Messung anpassen", self._fit_current, primary=True),
            hint("Stapel: links mehrere Messungen markieren (Strg/Umschalt + Klick). Jede "
                 "erhält einen Peak mit dem Modell aus Schritt 2."),
            self.suggest,
            button("Alle markierten Messungen anpassen", self._fit_batch)))
        right = QtWidgets.QWidget()
        right.setLayout(vbox(
            hbox(QtWidgets.QLabel("Ablauf"), HelpButton(HELP, "Peak-Anpassung"), None),
            step1, step2, step3, step4, None))
        centre = QtWidgets.QWidget()
        centre.setLayout(vbox(
            self.plot, self.message,
            QtWidgets.QLabel("Ergebnisse aller Anpassungen"),
            hbox(button("In Diagramm übernehmen", self._send,
                        "Messdaten und Anpassungskurven auf die Seite „Diagramm“ legen"),
                 button("Tabelle speichern …", self._export),
                 button("Alle verwerfen", self._clear, "Alle Anpassungsergebnisse löschen"),
                 None),
            self.results))
        left = QtWidgets.QWidget()
        left.setLayout(vbox(QtWidgets.QLabel("Messung"), self.list))
        splitter = QtWidgets.QSplitter(Qt.Orientation.Horizontal)
        splitter.addWidget(left)
        splitter.addWidget(centre)
        splitter.addWidget(scrollable(right, 350))
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([185, 540, 390])
        self.note = hint("")
        self.setLayout(vbox(heading("Peak-Analyse"), self.note, splitter, margins=8))
        ctx.project_replaced.connect(self._project_replaced)
        ctx.measurements_changed.connect(self.refresh)
        ctx.numerics_changed.connect(self._invalidate)
        ctx.pipeline_changed.connect(self._invalidate)

    def _arm_span(self) -> None:
        self.plot.set_mode("span")
        self.ctx.status.emit("Jetzt im Diagramm den Bereich mit gedrückter Maustaste markieren.")

    def _arm_pick(self) -> None:
        self.plot.set_mode("pick")
        self.pick_hint.setText("Jetzt im Diagramm auf den Gipfel klicken …")

    # ---------------------------------------------------------------- state
    def _project_replaced(self) -> None:
        self.form.set_values(self.ctx.peak_config())
        self.refresh()

    def refresh(self) -> None:
        current = self._mid()
        blocker = QtCore.QSignalBlocker(self.list)
        self.list.clear()
        for m in self.ctx.project.of_kind(Kind.SAMPLE, Kind.WHITE):
            item = QtWidgets.QListWidgetItem(self.ctx.short_label(m))
            item.setData(Qt.ItemDataRole.UserRole, m.id)
            item.setToolTip(f"{m.describe()}\n{m.name}")
            self.list.addItem(item)
            if m.id == current:
                self.list.setCurrentItem(item)
        del blocker
        if self.list.currentItem() is None and self.list.count():
            self.list.setCurrentRow(0)
        self._set_note()
        self._show()
        self._fill_results()

    def _invalidate(self) -> None:
        """Fits belong to the data they were made on - drop them when it changes."""
        if self.ctx.fits:
            self.ctx.fits.clear()
            self.ctx.project.fits.clear()
            self.ctx.status.emit("Die Daten haben sich geändert – vorhandene Anpassungen "
                                 "wurden verworfen.")
        self._set_note()
        if self.isVisible():
            self._show()
            self._fill_results()

    def _set_note(self) -> None:
        self.note.setText(
            f"Angepasst wird das Spektrum der Seite „Auswertung“ (Rechenvorschrift "
            f"„{self.ctx.session.pipeline().name}“). Eine Messung links anklicken, dann die "
            "Schritte 1 bis 4 rechts von oben nach unten.")

    def _mid(self) -> Optional[str]:
        item = self.list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def _config_changed(self, key: str) -> None:
        self.ctx.project.peak_config = self.form.values()
        mid = self._mid()
        if mid and key in ("window_min", "window_max"):
            lo, hi = self.form.value("window_min"), self.form.value("window_max")
            if lo < hi:
                self.ctx.project.fit_windows[mid] = (lo, hi)
        self.ctx.dirty = True

    def _window(self) -> tuple[float, float]:
        return (self.form.value("window_min"), self.form.value("window_max"))

    def _window_selected(self, lo: float, hi: float) -> None:
        if hi - lo <= 0:
            return
        self.form.set_values({"window_min": lo, "window_max": hi})
        self._config_changed("window_min")
        self.plot.set_mode("")
        self._show()

    def _suggest_window(self) -> None:
        if self._spectrum is not None:
            lo, hi = peaks.suggest_window(self._spectrum.x, self._spectrum.y)
            self._window_selected(lo, hi)

    # -------------------------------------------------------------- display
    def _show(self) -> None:
        mid = self._mid()
        self._spectrum = None
        self.message.setText("")
        if mid is None:
            self.plot.set_content([])
            return
        try:
            result = self.ctx.session.compute(mid)
        except (PipelineError, DataFormatError, ValueError, OSError) as exc:
            self.plot.set_content([])
            self.message.setText(f"<span style='color:#b3261e'>{exc}</span>")
            return
        self._spectrum = result.spectrum
        window = self.ctx.project.fit_windows.get(mid)
        if window:
            self.form.set_values({"window_min": window[0], "window_max": window[1]})
        curves = [self.ctx.curve(mid, result)]
        annotations = [Annotation("span", x=self._window()[0], x2=self._window()[1],
                                  color="#0072B2", alpha=0.07)]
        fit = self.ctx.fits.get(mid)
        if fit is not None:
            curves += self.ctx.fit_curves(mid, fit)
            for p in fit.peaks:
                y = float(np.interp(p.center_nm, fit.x, fit.fit))
                annotations.append(Annotation("peak", x=p.center_nm, y=y,
                                              text=f"{p.center_nm:.1f} nm".replace(".", ",")))
            self._describe(fit)
        self.plot.set_content(curves, {"legend": False}, annotations)

    def _describe(self, fit: peaks.FitResult) -> None:
        color = "#1b7f3b" if fit.reliable else "#b3261e"
        unit = "eV" if fit.axis == "energy" else "nm"
        parts = [f"<b style='color:{color}'>{fit.message}"
                 f"{'' if fit.reliable else ' – mit Vorbehalt'}</b>: R² = {fit.r_squared:.4f}, "
                 f"RMSE = {fit.rmse:.3g}"
                 + (f", χ²/FG = {fit.reduced_chi2:.2f}" if fit.reduced_chi2 is not None else "")
                 + f", {fit.n_points} Punkte, {fit.n_parameters} Parameter"]
        for index, p in enumerate(fit.peaks, 1):
            err = f" ± {p.center_nm_err:.2f}" if p.center_nm_err is not None else ""
            werr = f" ± {p.fwhm_err:.3g}" if p.fwhm_err is not None else ""
            extra = "".join(f", {k} = {v:.3g}" for k, v in p.extra.items())
            parts.append(f"Peak {index} ({peaks.MODELS[p.model]}): Zentrum {p.center_nm:.2f}"
                         f"{err} nm, Halbwertsbreite {p.fwhm:.4g}{werr} {unit}, Amplitude "
                         f"{p.amplitude:.4g}{extra}")
        parts += [f"<span style='color:#b3261e'>⚠ {w}</span>" for w in fit.warnings]
        parts += [f"<span style='color:#5c6470'>Hinweis: {n}</span>" for n in fit.notes]
        if fit.uncertainties_scaled:
            parts.append("<i>Formale Unsicherheiten, mit der Reststreuung skaliert.</i>")
        self.message.setText("<br>".join(parts))

    def _fill_results(self) -> None:
        rows = []
        for mid, fit in self.ctx.fits.items():
            for index, p in enumerate(fit.peaks, 1):
                rows.append((mid, fit, index, p))
        self.results.setRowCount(len(rows))
        for row, (mid, fit, index, p) in enumerate(rows):
            values = [self.ctx.label(mid), str(index), peaks.MODELS[p.model],
                      f"{p.center_nm:.2f}", "" if p.center_nm_err is None
                      else f"{p.center_nm_err:.2f}", f"{p.fwhm_nm:.2f}", f"{p.amplitude:.4g}",
                      f"{fit.r_squared:.4f}",
                      "zuverlässig" if fit.reliable else "; ".join(fit.warnings)]
            for column, text in enumerate(values):
                item = QtWidgets.QTableWidgetItem(text.replace(".", ",") if column in
                                                  (3, 4, 5, 6, 7) else text)
                if not fit.reliable:
                    item.setForeground(QtGui.QBrush(QtGui.QColor("#b3261e")))
                    item.setToolTip("\n".join(fit.warnings))
                self.results.setItem(row, column, item)

    # --------------------------------------------------------------- guesses
    def _add_guess(self, g: peaks.PeakGuess) -> None:
        row = self.guesses.rowCount()
        self.guesses.insertRow(row)
        values = [g.model, f"{g.center:.5g}", f"{g.amplitude:.5g}", f"{g.fwhm:.5g}", "",
                  "" if g.center_min is None else f"{g.center_min:.5g}",
                  "" if g.center_max is None else f"{g.center_max:.5g}"]
        for column, text in enumerate(values):
            item = QtWidgets.QTableWidgetItem(text)
            if column == 4:
                item.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
                item.setCheckState(Qt.CheckState.Checked if g.fix_center
                                   else Qt.CheckState.Unchecked)
            self.guesses.setItem(row, column, item)

    def _read_guesses(self) -> list[peaks.PeakGuess]:
        def number(row: int, column: int) -> Optional[float]:
            text = self.guesses.item(row, column).text().strip().replace(",", ".")
            return float(text) if text else None

        out = []
        for row in range(self.guesses.rowCount()):
            model = self.guesses.item(row, 0).text().strip().lower()
            if model not in peaks.MODELS:
                raise ValueError(f"Zeile {row + 1}: unbekanntes Profil „{model}“.")
            center, amplitude, fwhm = (number(row, c) for c in (1, 2, 3))
            if center is None or amplitude is None or fwhm is None:
                raise ValueError(f"Zeile {row + 1}: Zentrum, Amplitude und Breite angeben.")
            out.append(peaks.PeakGuess(
                center, amplitude, fwhm, model, number(row, 5), number(row, 6),
                fix_center=self.guesses.item(row, 4).checkState() == Qt.CheckState.Checked))
        return out

    def _to_axis(self, center_nm: float, fwhm_nm: float) -> tuple[float, float]:
        if self.form.value("axis") != "energy":
            return center_nm, fwhm_nm
        return (peaks.HC_EV_NM / center_nm,
                abs(peaks.HC_EV_NM / (center_nm - fwhm_nm / 2)
                    - peaks.HC_EV_NM / (center_nm + fwhm_nm / 2)))

    def _detect(self) -> None:
        if self._spectrum is None:
            return
        s = self._spectrum
        lo, hi = self._window()
        mask = (s.x >= lo) & (s.x <= hi)
        found = peaks.detect_peaks(s.x[mask], s.y[mask], self.form.value("prominence"),
                                   self.form.value("distance"),
                                   max_peaks=self.form.value("max_peaks"))
        self.guesses.setRowCount(0)
        for p in found:
            center, fwhm = self._to_axis(p.center, p.fwhm)
            self._add_guess(peaks.PeakGuess(center, p.prominence, fwhm,
                                            self.form.value("model")))
        self.ctx.status.emit(f"{len(found)} Peak(s) im Fenster erkannt." if found else
                             "Kein Peak erkannt – Mindestprominenz verringern oder Peak "
                             "per Klick setzen.")

    def _add_peak_at(self, x: float, y: float) -> None:
        lo, hi = self._window()
        center, fwhm = self._to_axis(x, (hi - lo) / 6)
        self._add_guess(peaks.PeakGuess(center, max(y, 0.0), fwhm, self.form.value("model")))
        self.plot.set_mode("")
        self.pick_hint.setText("")

    def _remove_guess(self) -> None:
        for row in sorted({i.row() for i in self.guesses.selectedIndexes()}, reverse=True):
            self.guesses.removeRow(row)

    # ------------------------------------------------------------------ fit
    def _fit_current(self) -> None:
        mid = self._mid()
        if mid is None or self._spectrum is None:
            return
        s = self._spectrum
        config = self.form.values()
        sigma = s.sigma if config["use_sigma"] else None
        if config["use_sigma"] and s.sigma is None:
            show_error(self, "Anpassung", "Das Spektrum trägt keine Unsicherheiten (nur mit "
                                          "Datenquelle „Kamerabild + ROI“ und ohne Glättung).")
            return
        try:
            guesses = self._read_guesses()
            if guesses:
                fit = peaks.fit_peaks(s.x, s.y, guesses, self._window(), config["baseline"],
                                      config["axis"], sigma)
            else:
                fit = peaks.quick_fit(s.x, s.y, self._window(), config["model"],
                                      config["baseline"], config["axis"], sigma)
        except ValueError as exc:
            show_error(self, "Anpassung nicht möglich", exc)
            return
        self.ctx.fits[mid] = fit
        self.ctx.project.fits[mid] = fit.to_dict()
        self.ctx.project.fit_windows[mid] = self._window()
        self.ctx.fits_changed.emit()
        self._show()
        self._fill_results()

    def _fit_batch(self) -> None:
        ids = [item.data(Qt.ItemDataRole.UserRole) for item in self.list.selectedItems()]
        if not ids:
            return
        self.ctx.project.peak_config = self.form.values()
        suggest = self.suggest.isChecked()
        if not suggest:
            for mid in ids:
                self.ctx.project.fit_windows[mid] = self._window()

        def task(progress, cancelled):
            errors = []
            for index, mid in enumerate(ids):
                if cancelled():
                    break
                try:
                    self.ctx.auto_fit(mid, suggest)
                except (ValueError, PipelineError, DataFormatError, OSError) as exc:
                    errors.append(f"{self.ctx.label(mid)}: {exc}")
                progress(index + 1, len(ids), self.ctx.label(mid))
            return errors

        def done(errors):
            self.ctx.fits_changed.emit()
            self._show()
            self._fill_results()
            unreliable = sum(1 for mid in ids if mid in self.ctx.fits
                             and not self.ctx.fits[mid].reliable)
            self.ctx.status.emit(f"{len(ids) - len(errors)} Anpassung(en), davon {unreliable} "
                                 f"mit Vorbehalt; {len(errors)} fehlgeschlagen.")
            if errors:
                show_error(self, "Nicht angepasst", "\n".join(errors[:25]))

        run_task(self, "Peaks werden angepasst", task, done)

    def _clear(self) -> None:
        self.ctx.fits.clear()
        self.ctx.project.fits.clear()
        self.ctx.fits_changed.emit()
        self._show()
        self._fill_results()

    def _send(self) -> None:
        curves = []
        for mid, fit in self.ctx.fits.items():
            try:
                curves.append(self.ctx.curve(mid, self.ctx.session.compute(mid)))
            except (PipelineError, DataFormatError, ValueError, OSError):
                continue
            curves += self.ctx.fit_curves(mid, fit, with_components=False)[:1]
        if curves:
            self.ctx.send_to_figure(curves)

    def _export(self) -> None:
        if not self.ctx.fits:
            return
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, "Anpassungsparameter speichern", "Anpassungsparameter.csv",
            "CSV (*.csv);;Text, tabulatorgetrennt (*.txt)")
        if path:
            labels = {mid: self.ctx.label(mid) for mid in self.ctx.fits}
            export_fit_table(path, self.ctx.fits, labels, "txt" if path.endswith(".txt")
                             else "csv", self.ctx.settings.csv_delimiter,
                             self.ctx.settings.csv_decimal)
            self.ctx.status.emit(f"Anpassungsparameter gespeichert: {path}")
