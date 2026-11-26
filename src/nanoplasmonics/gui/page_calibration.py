"""Page 'Wellenlängenkalibrierung'."""
from __future__ import annotations

from typing import Optional

import numpy as np

from ..core import calibration as cal
from ..core.io import DataFormatError
from ..core.models import Kind
from .context import Context
from .qt import FigureCanvas, QtCore, QtGui, QtWidgets, Qt
from .widgets import (HelpButton, NavBar, clear_figure, button, grid, hbox, heading, hint, new_figure,
                      open_figure_window, scrollable,
                      set_combo_items, show_error, vbox)

HELP = (
    "Die Aufnahmesoftware speichert eine lineare Näherungsachse. Mit den Emissionslinien "
    "einer Kalibrierlampe wird daraus eine genaue Zuordnung Pixel → Wellenlänge "
    "(Polynom 1. bis 3. Grades).<br><br><b>Automatisch zuordnen</b> erkennt isolierte "
    "Linien, ordnet sie dem Linienkatalog (NIST, Luftwellenlängen) zu und verwirft "
    "Ausreißer. Eng benachbarte Kataloglinien werden nicht verwendet. Die Zuordnung ist zu "
    "prüfen: Die Abweichungen sollten klein und ohne Trend sein.<br><b>Manuell</b>: "
    "Wellenlänge in der Liste wählen und die zugehörige Linie im Spektrum anklicken.<br><br>"
    "Die Kalibrierung gilt nur für die Zentralwellenlänge, bei der die Lampe aufgenommen "
    "wurde. Die angegebene Unsicherheit der Linienlage ist die formale Unsicherheit der "
    "lokalen Anpassung und enthält keine systematischen Beiträge.")


class CalibrationPage(QtWidgets.QWidget):
    title = "Kalibrierung"

    def __init__(self, ctx: Context) -> None:
        super().__init__()
        self.ctx = ctx
        self.points: list[cal.CalibrationPoint] = []
        self._signal: Optional[np.ndarray] = None
        self._axis: Optional[np.ndarray] = None
        self.lamp = QtWidgets.QComboBox()
        self.lamp.currentIndexChanged.connect(lambda _i: self._load())
        self.degree = QtWidgets.QComboBox()
        for d in (1, 2, 3):
            self.degree.addItem(f"{d}. Grades", d)
        self.degree.setCurrentIndex(2)
        self.degree.currentIndexChanged.connect(lambda _i: self._fit(silent=True))
        self.method = QtWidgets.QComboBox()
        for key, text in cal.PEAK_METHODS.items():
            self.method.addItem(text, key)
        self.lines = QtWidgets.QComboBox()
        self.custom = QtWidgets.QDoubleSpinBox()
        self.custom.setRange(0, 3000)
        self.custom.setDecimals(4)
        self.custom.setSuffix(" nm")
        self.custom.setSpecialValueText("aus Liste")
        self.use = QtWidgets.QCheckBox("Eigene Kalibrierung für alle Auswertungen verwenden")
        self.use.toggled.connect(self._toggle_use)
        self.table = QtWidgets.QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Pixel", "Referenz (nm)", "Abw. (nm)",
                                              "Methode"])
        self.table.setMinimumHeight(150)
        for column, width in enumerate((70, 100, 80)):
            self.table.setColumnWidth(column, width)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.summary = QtWidgets.QPlainTextEdit()
        self.summary.setReadOnly(True)
        self.summary.setMaximumHeight(120)
        self.summary.setFont(QtGui.QFontDatabase.systemFont(
            QtGui.QFontDatabase.SystemFont.FixedFont))
        self.summary.setLineWrapMode(QtWidgets.QPlainTextEdit.LineWrapMode.NoWrap)
        self.figure = new_figure()
        self.canvas = FigureCanvas(self.figure)
        self.canvas.setMinimumHeight(320)
        self.canvas.mpl_connect("button_press_event", self._clicked)
        self.toolbar = NavBar(self.canvas, self)
        self.toolbar.add_button("Fenster", "Eigenes Fenster: Lampenspektrum und Abweichungen "
                                "groß zeigen (Momentaufnahme)",
                                lambda: open_figure_window(
                                    self, "Wellenlängenkalibrierung", self._draw_figure))
        form = QtWidgets.QFormLayout()
        form.addRow("Lampenmessung:", self.lamp)
        form.addRow("Polynom:", self.degree)
        form.addRow("Linienlage über:", self.method)
        form.addRow("Wellenlänge für Klick:", self.lines)
        form.addRow("oder eigener Wert:", self.custom)
        side = QtWidgets.QWidget()
        side.setLayout(vbox(
            form,
            hbox(button("Automatisch zuordnen", self._auto, primary=True),
                 button("Anpassen", lambda: self._fit(silent=False))),
            grid([button("Linie entfernen", self._remove),
                  button("Alle entfernen", self._clear),
                  button("Linienliste (CSV) …", self._import_lines,
                         "CSV mit Spalte „NIST (A)“ oder „wavelength_nm“")], 2),
            self.table, self.use, self.summary))
        splitter = QtWidgets.QSplitter(Qt.Orientation.Horizontal)
        splitter.addWidget(scrollable(side, 320))
        right = QtWidgets.QWidget()
        right.setLayout(vbox(self.toolbar, self.canvas,
                             hint("Linie anklicken, um sie der gewählten Wellenlänge "
                                  "zuzuordnen (Zoom/Verschieben vorher ausschalten).")))
        splitter.addWidget(right)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([360, 900])
        self.setLayout(vbox(hbox(heading("Wellenlängenkalibrierung"),
                                 HelpButton(HELP, "Wellenlängenkalibrierung"), None),
                            splitter, margins=8))
        ctx.project_replaced.connect(self._project_replaced)
        ctx.measurements_changed.connect(self.refresh)

    def _project_replaced(self) -> None:
        c = self.ctx.project.calibration
        self.points = list(c.points) if c else []
        if c:
            self.degree.setCurrentIndex(self.degree.findData(c.degree))
        self.refresh()

    def refresh(self) -> None:
        stored = self.ctx.project.calibration
        if stored is not None and [p.pixel for p in stored.points] != \
                [p.pixel for p in self.points]:
            self.points = list(stored.points)       # calibration set elsewhere
        lamps = self.ctx.project.of_kind(Kind.CALIBRATION)
        others = [m for m in self.ctx.project.spectral() if m.kind is not Kind.CALIBRATION]
        items = [(m.id, f"{m.describe()}   ({m.name})") for m in lamps + others]
        set_combo_items(self.lamp, items, self.lamp.currentData())
        blocker = QtCore.QSignalBlocker(self.use)
        self.use.setChecked(self.ctx.project.use_calibration)
        self.use.setEnabled(self.ctx.project.calibration is not None)
        del blocker
        self._load()

    def _load(self) -> None:
        mid = self.lamp.currentData()
        self._signal = self._axis = None
        if mid is not None:
            try:
                self._signal, self._axis, notes = self.ctx.session.lamp_signal(mid)
            except (DataFormatError, OSError, ValueError) as exc:
                self.summary.setPlainText(str(exc))
            m = self.ctx.session.measurement(mid)
            catalog = self.ctx.session.catalog(m.lamp or "Ne-Ar")
            set_combo_items(self.lines, [(w, f"{w:.4f} nm".replace(".", ",")) for w in catalog],
                            self.lines.currentData())
        self._draw()

    def _calibration(self) -> Optional[cal.WavelengthCalibration]:
        return self.ctx.project.calibration

    def _draw_figure(self, figure) -> None:
        clear_figure(figure)
        if self._signal is None:
            figure.text(0.5, 0.5, "Keine Lampenmessung gewählt.", ha="center", va="center",
                        color="#6b737d")
            return
        c = self._calibration()
        grid = figure.add_gridspec(2, 1, height_ratios=[3, 1])
        ax = figure.add_subplot(grid[0])
        pixels = np.arange(self._signal.size)
        ax.plot(pixels, self._signal, color="#0072B2", linewidth=0.9)
        ax.set_yscale("log")
        ax.set_xlabel("Pixel")
        ax.set_ylabel("Zählwerte")
        top = float(np.nanmax(self._signal))
        for p in self.points:
            ax.axvline(p.pixel, color="#D55E00", linewidth=0.7, alpha=0.8)
            ax.annotate(f"{p.wavelength_nm:.2f}".replace(".", ","), (p.pixel, top), rotation=90,
                        va="top", ha="right", fontsize=7, color="#D55E00")
        res = figure.add_subplot(grid[1])
        res.axhline(0, color="#555555", linewidth=0.6)
        if c is not None and c.points:
            res.plot([p.pixel for p in c.points], c.residuals_nm(), "o", color="#D55E00", ms=4)
            res.set_xlim(ax.get_xlim())
        res.set_xlabel("Pixel")
        res.set_ylabel("Abweichung (nm)")

    def _draw(self) -> None:
        self._draw_figure(self.figure)
        self.canvas.draw_idle()
        c = self._calibration()
        self.table.setRowCount(len(self.points))
        residuals = {}
        if c is not None:
            residuals = {round(p.pixel, 4): r for p, r in zip(c.points, c.residuals_nm())}
        for row, p in enumerate(self.points):
            r = residuals.get(round(p.pixel, 4))
            for column, text in enumerate((
                    f"{p.pixel:.2f}", f"{p.wavelength_nm:.4f}",
                    "" if r is None else f"{r:+.4f}", p.method)):
                self.table.setItem(row, column, QtWidgets.QTableWidgetItem(
                    text.replace(".", ",")))
        lines = cal.calibration_summary(c)
        if c is not None and self._axis is not None and self._axis.size == c.pixel_count:
            diff = c.wavelengths() - self._axis
            lines.append(f"Abweichung der Geräteachse (.dat) von dieser Kalibrierung: "
                         f"{diff.min():+.2f} … {diff.max():+.2f} nm.")
        self.summary.setPlainText("\n".join(lines))

    def _store(self, calibration: Optional[cal.WavelengthCalibration]) -> None:
        was_used = self.ctx.project.use_calibration or self.ctx.project.calibration is None
        self.ctx.session.set_calibration(calibration, use=was_used)
        self.ctx.numerics_changed.emit()
        self.refresh()

    def _auto(self) -> None:
        mid = self.lamp.currentData()
        if mid is None:
            return
        try:
            result = self.ctx.session.auto_calibrate(mid, self.degree.currentData())
        except (ValueError, DataFormatError) as exc:
            show_error(self, "Automatische Kalibrierung", exc)
            return
        self.points = list(result.calibration.points)
        self._store(result.calibration)
        self.ctx.status.emit("; ".join(result.notes))

    def _fit(self, silent: bool) -> None:
        mid = self.lamp.currentData()
        if mid is None or self._signal is None or not self.points:
            return
        m = self.ctx.session.measurement(mid)
        try:
            calibration = cal.fit_wavelength_calibration(
                self.points, self._signal.size, self.degree.currentData(), m.center_nm, mid,
                m.lamp or "")
        except ValueError as exc:
            if not silent:
                show_error(self, "Kalibrierung", exc)
            return
        self._store(calibration)

    def _clicked(self, event) -> None:
        if event.inaxes is None or event.xdata is None or self.toolbar.mode \
                or self._signal is None or event.inaxes is not self.figure.axes[0]:
            return
        wavelength = self.custom.value() if self.custom.value() > 0 else self.lines.currentData()
        if wavelength is None:
            return
        try:
            found = cal.locate_emission_peak(self._signal, event.xdata,
                                             method=self.method.currentData())
        except ValueError as exc:
            show_error(self, "Linie nicht bestimmbar", exc)
            return
        self.points = [p for p in self.points if abs(p.wavelength_nm - wavelength) > 1e-6
                       and abs(p.pixel - found.pixel) > 0.5]
        self.points.append(cal.CalibrationPoint(found.pixel, float(wavelength),
                                                found.uncertainty_px, found.method))
        self.points.sort(key=lambda p: p.pixel)
        if found.fallback:
            self.ctx.status.emit("Hinweis: Linienlage nur über den Schwerpunkt bestimmt "
                                 "(Anpassung unzuverlässig).")
        index = self.lines.currentIndex()
        if self.custom.value() == 0 and index + 1 < self.lines.count():
            self.lines.setCurrentIndex(index + 1)
        self._fit(silent=True)
        self._draw()

    def _remove(self) -> None:
        rows = sorted({i.row() for i in self.table.selectedIndexes()}, reverse=True)
        for row in rows:
            del self.points[row]
        if len(self.points) > self.degree.currentData():
            self._fit(silent=True)
        else:
            self._store(None)

    def _clear(self) -> None:
        self.points = []
        self._store(None)

    def _toggle_use(self, on: bool) -> None:
        self.ctx.project.use_calibration = on and self.ctx.project.calibration is not None
        self.ctx.numerics_changed.emit()

    def _import_lines(self) -> None:
        path, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Linienliste wählen", "",
                                                        "CSV (*.csv)")
        if not path:
            return
        try:
            lines = cal.read_reference_line_csv(path)
        except (ValueError, OSError) as exc:
            show_error(self, "Linienliste", exc)
            return
        merged = sorted(set(self.ctx.project.custom_lines_nm) | set(lines))
        self.ctx.project.custom_lines_nm = merged
        self.ctx.measurements_changed.emit()
        self.ctx.status.emit(f"{len(lines)} Linien übernommen.")
