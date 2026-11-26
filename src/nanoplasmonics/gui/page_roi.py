"""Page 'ROI und Bild': data source, ROI, geometric rectification, previews."""
from __future__ import annotations

from typing import Optional

import numpy as np
from matplotlib.widgets import SpanSelector

from ..core import geometry as geo
from ..core.io import DataFormatError
from ..core.models import Roi
from ..core.pipeline import PipelineError
from ..core.plotting import Curve, CurveStyle
from ..core.preview import STAGES, display_limits, stage_image
from ..core.provider import SOURCE_DAT, SOURCE_FRAME, SOURCE_LABELS
from ..core.roi import suggest_roi
from .context import Context
from .qt import FigureCanvas, QtCore, QtWidgets, Qt
from .widgets import (HelpButton, NavBar, clear_figure, PlotWidget, button, hbox, heading, hint, new_figure,
                      open_figure_window,
                      scrollable, set_combo_items, show_error, vbox)

SOURCE_HELP = (
    "<b>Gerätespektrum (.dat)</b>: das von der Aufnahmesoftware gespeicherte Spektrum, "
    "gemittelt über die dort eingestellten Zeilen. Schnell, aber die ROI liegt fest.<br>"
    "<b>Kamerabild + ROI</b>: das Spektrum wird aus dem 16-Bit-Bild für eine frei wählbare "
    "ROI berechnet (Mittelwert der Zählwerte je Spalte). Zusätzlich steht die Streuung "
    "zwischen den Zeilen als Unsicherheit zur Verfügung.<br><br>"
    "Die PNG-Bilder der Aufnahmesoftware sind linksbündig skaliert gespeichert; die wahren "
    "Zählwerte ergeben sich mit der im Bild vermerkten Bittiefe (sBIT). Das Programm "
    "berücksichtigt dies und reproduziert damit die .dat-Spektren exakt.")
ROI_HELP = (
    "Die ROI ist ein Zeilenbereich des Kamerabildes (beide Grenzen eingeschlossen, Zählung ab "
    "0). Das Spektrum ist der Mittelwert der Zählwerte je Spalte. Probe, Untergrund und "
    "Referenzen sollten dieselbe ROI verwenden, sofern nicht bewusst anders gewählt.")
TRACE_VIEWS = [("spectrum", "Spektrum der ROI"),
               ("x", "Linienverlauf: Spalte der Linie je Zeile"),
               ("y", "Spurverlauf: Zeile der Spur je Spalte")]
GEOMETRY_HELP = (
    "Im Kamerabild sollte eine Spektrallinie senkrecht und die Spur einer Struktur "
    "waagerecht verlaufen. Abweichungen lassen sich hier messen und ausgleichen.<br><br>"
    "<b>1. Messen:</b> Bild mit klarer Struktur wählen (Kalibrierlampe für Linien, helle "
    "Streuspur für die Spur), Knopf drücken und die Struktur im Bild anklicken. Das Programm "
    "sucht sie von dort aus in jeder Zeile bzw. Spalte.<br>"
    "<b>2. Prüfen:</b> Im Bild erscheinen die gefundenen Positionen als Punkte (orange: "
    "verwendet, grau: zu schwach oder Ausreißer, nicht verwendet) und das angepasste Polynom "
    "als Linie. Unter dem Bild lässt sich der Verlauf vergrößert ansehen. Die "
    "Streuung (RMS) der verwendeten Punkte um die Kurve steht darunter. Folgen die Punkte "
    "der Struktur nicht, andere Stelle anklicken oder verwerfen.<br>"
    "<b>3. Anwenden:</b> Erst mit dem Haken wird das Bild entzerrt (lineare Interpolation; "
    "Ränder ohne Daten bleiben ungültig). Wo keine Punkte verwendet wurden, ist die Kurve "
    "eine Extrapolation.<br><br>Die Korrektur gilt für alle Messungen des Projekts. Die "
    "Linienkorrektur verschiebt jede Zeile als Ganzes; die Krümmung hängt aber von der Lage "
    "im Spektrum ab (im mitgelieferten Lampenbild 5 bis 16 Pixel über die Bildhöhe), sie ist "
    "also nur in der Umgebung der angeklickten Linie genau. Innerhalb einer schmalen ROI ist "
    "die Krümmung klein (dort unter 0,2 Pixel bei 58 Zeilen) und die Korrektur meist "
    "unnötig; wichtig wird sie bei hohen ROIs.")


class RoiPage(QtWidgets.QWidget):
    title = "ROI und Bild"

    def __init__(self, ctx: Context) -> None:
        super().__init__()
        self.ctx = ctx
        self._pick = ""
        self._image: Optional[np.ndarray] = None
        self._unit = ""
        self._message = ""
        self._selector: Optional[SpanSelector] = None
        self.measure = QtWidgets.QComboBox()
        self.measure.currentIndexChanged.connect(lambda _i: self._load())
        self.source = QtWidgets.QComboBox()
        for key in (SOURCE_DAT, SOURCE_FRAME):
            self.source.addItem(SOURCE_LABELS[key], key)
        self.source.currentIndexChanged.connect(lambda _i: self._source_changed())
        self.first, self.last = QtWidgets.QSpinBox(), QtWidgets.QSpinBox()
        for spin in (self.first, self.last):
            spin.setRange(0, 100000)
            spin.setKeyboardTracking(False)
            spin.valueChanged.connect(lambda _v: self._roi_from_spins())
        self.scope = QtWidgets.QComboBox()
        self.scope.addItem("für alle Messungen", "all")
        self.scope.addItem("nur für diese Messung", "one")
        self.stage = QtWidgets.QComboBox()
        for key, text in STAGES:
            self.stage.addItem(text, key)
        self.stage.currentIndexChanged.connect(lambda _i: self._show_image())
        self.zoom_roi = QtWidgets.QCheckBox("Auf die ROI zoomen")
        self.zoom_roi.setChecked(True)
        self.zoom_roi.toggled.connect(lambda _on: self._show_image())
        self.apply_x = QtWidgets.QCheckBox("Linienkorrektur anwenden")
        self.apply_y = QtWidgets.QCheckBox("Spurkorrektur anwenden")
        for box in (self.apply_x, self.apply_y):
            box.toggled.connect(lambda _on: self._geometry_toggled())
        self.show_fit = QtWidgets.QCheckBox("Messpunkte und Kurve im Bild zeigen")
        self.show_fit.setChecked(True)
        self.show_fit.toggled.connect(lambda _on: self._show_image())
        self.lower_view = QtWidgets.QComboBox()
        for key, text in TRACE_VIEWS:
            self.lower_view.addItem(text, key)
        self.lower_view.currentIndexChanged.connect(lambda _i: self._show_lower())
        self.degree = QtWidgets.QComboBox()
        for d in (2, 3, 4):
            self.degree.addItem(f"Polynom {d}. Grades", d)
        self.degree.setToolTip("Grad der Kurve, die an die gefundenen Positionen angepasst "
                               "wird. Höhere Grade folgen stärkerer Krümmung, schwingen aber "
                               "außerhalb der Messpunkte leichter über.")
        self.geometry_info = hint("Noch keine Korrektur gemessen.")
        self.status = hint("")
        self.check = hint("")
        self.figure = new_figure()
        self.canvas = FigureCanvas(self.figure)
        self.canvas.setMinimumHeight(260)
        self.canvas.mpl_connect("button_press_event", self._image_clicked)
        self.toolbar = NavBar(self.canvas, self)
        self.toolbar.add_button("Fenster", "Eigenes Fenster: das Bild groß in einem eigenen "
                                "Fenster zeigen (Momentaufnahme)", self._open_window)
        self.plot = PlotWidget(min_height=180, title="ROI und Entzerrung")

        roi_box = QtWidgets.QGroupBox("Auswertebereich (ROI)")
        form = QtWidgets.QFormLayout()
        form.addRow("Erste Zeile:", self.first)
        form.addRow("Letzte Zeile:", self.last)
        form.addRow("Gilt:", self.scope)
        roi_box.setLayout(vbox(
            form,
            hbox(button("Geräte-ROI", self._instrument_roi,
                        "ROI der Aufnahmesoftware (aus dem DAT-Kopf) übernehmen"),
                 button("Vorschlag", self._suggest, "Hellstes Zeilenband vorschlagen – bitte "
                                                    "im Bild prüfen"),
                 button("Alles", self._full, "Alle Zeilen des Bildes verwenden")),
            hint("Oder im Bild mit gedrückter Maustaste senkrecht aufziehen."), self.check))
        geo_box = QtWidgets.QGroupBox("Geometrische Entzerrung")
        geo_box.setLayout(vbox(
            hbox(QtWidgets.QLabel("1. Messen"), HelpButton(GEOMETRY_HELP,
                                                           "Geometrische Entzerrung"), None),
            hbox(button("Linie anklicken", lambda: self._arm("x"),
                        "Danach eine helle senkrechte Emissionslinie im Bild anklicken"),
                 button("Spur anklicken", lambda: self._arm("y"),
                        "Danach eine helle waagerechte Spur im Bild anklicken")),
            self.degree,
            QtWidgets.QLabel("2. Prüfen"), self.show_fit, self.geometry_info,
            QtWidgets.QLabel("3. Anwenden"), self.apply_x, self.apply_y,
            button("Messung verwerfen", self._clear_geometry,
                   "Gemessene Linien- und Spurkorrektur löschen")))
        view_box = QtWidgets.QGroupBox("Ansicht")
        view_box.setLayout(vbox(
            hbox(QtWidgets.QLabel("Bild:"), HelpButton(
                "Diagnoseansichten der Korrekturschritte. Referenzspektren werden spaltenweise "
                "angewendet; es sind keine kalibrierten Ortskarten.", "Bildansicht"), None),
            self.stage, self.zoom_roi, QtWidgets.QLabel("Diagramm unter dem Bild:"),
            self.lower_view))
        side = QtWidgets.QWidget()
        side.setLayout(vbox(
            QtWidgets.QLabel("Messung:"), self.measure,
            hbox(QtWidgets.QLabel("Datenquelle:"), HelpButton(SOURCE_HELP, "Datenquelle"), None),
            self.source, roi_box, geo_box, view_box, self.status, None))
        image_panel = QtWidgets.QWidget()
        image_panel.setLayout(vbox(self.toolbar, self.canvas))
        right = QtWidgets.QSplitter(Qt.Orientation.Vertical)
        right.addWidget(image_panel)
        right.addWidget(self.plot)
        right.setStretchFactor(0, 3)
        right.setStretchFactor(1, 2)
        splitter = QtWidgets.QSplitter(Qt.Orientation.Horizontal)
        splitter.addWidget(scrollable(side, 310))
        splitter.addWidget(right)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([330, 800])
        self.setLayout(vbox(hbox(heading("ROI und Bild"), HelpButton(ROI_HELP, "ROI"), None),
                            splitter, margins=8))
        ctx.project_replaced.connect(self.refresh)
        ctx.measurements_changed.connect(self.refresh)

    # ---------------------------------------------------------------- state
    def _trace(self, axis: str) -> Optional[geo.TraceFit]:
        stored = self.ctx.project.geometry_stored.get(f"{axis}_trace")
        if not stored:
            return None
        try:
            return geo.TraceFit.from_dict(stored)
        except (KeyError, TypeError, ValueError):
            return None

    def refresh(self) -> None:
        project = self.ctx.project
        items = [(m.id, f"{m.describe()}   ({m.name})") for m in project.spectral()]
        set_combo_items(self.measure, items, self.measure.currentData())
        blocker = QtCore.QSignalBlocker(self.source)
        self.source.setCurrentIndex(max(0, self.source.findData(project.source_mode)))
        del blocker
        stored = project.geometry_stored
        for box, key, active in ((self.apply_x, "x_shift", project.geometry.x_shift),
                                 (self.apply_y, "y_shift", project.geometry.y_shift)):
            blocker = QtCore.QSignalBlocker(box)
            box.setEnabled(stored.get(key) is not None or active is not None)
            box.setChecked(active is not None)
            del blocker
        lines = []
        for axis, name, unit in (("x", "Linie", "Zeilen"), ("y", "Spur", "Spalten")):
            trace = self._trace(axis)
            if trace is not None:
                shift = trace.shift[trace.used]
                lines.append(
                    f"{name}: angeklickt bei x = {trace.anchor[0]}, y = {trace.anchor[1]}; "
                    f"{int(trace.used.sum())} von {trace.used.size} {unit} verwendet; "
                    f"Verschiebung {shift.min():+.1f} … {shift.max():+.1f} Pixel; "
                    f"Streuung um die Kurve {trace.rms:.2f} Pixel (RMS)".replace(".", ",")
                    + ".")
            elif stored.get(f"{axis}_shift") is not None:
                lines.append(f"{name}: Korrektur vorhanden (aus älterem Projekt, ohne "
                             "gespeicherte Messpunkte).")
        self.geometry_info.setText("\n".join(lines) or "Noch keine Korrektur gemessen.")
        self._load()

    def _mid(self) -> Optional[str]:
        return self.measure.currentData()

    def _roi(self) -> Optional[Roi]:
        mid = self._mid()
        if mid is None:
            return None
        m = self.ctx.session.measurement(mid)
        return self.ctx.session.provider.effective_roi(m, self.ctx.session.roi_for(m))

    def _source_changed(self) -> None:
        self.ctx.project.source_mode = self.source.currentData()
        self.ctx.numerics_changed.emit()
        self._show_lower()

    def _load(self) -> None:
        mid = self._mid()
        self._image = None
        if mid is None:
            clear_figure(self.figure)
            self.canvas.draw_idle()
            self.plot.set_content([])
            return
        roi = self._roi()
        for spin, value in ((self.first, roi.first if roi else 0),
                            (self.last, roi.last if roi else 0)):
            blocker = QtCore.QSignalBlocker(spin)
            spin.setValue(value)
            del blocker
        self._show_image()
        self._show_lower()

    # ---------------------------------------------------------------- image
    def _draw_image(self, figure, interactive: bool) -> None:
        """Draw the current frame with ROI and (optionally) the trace fits."""
        clear_figure(figure)
        ax = figure.add_subplot(111)
        image = self._image
        if image is None:
            ax.text(0.5, 0.5, self._message or "Kein Bild.", ha="center", va="center",
                    transform=ax.transAxes, wrap=True, color="#6b737d")
            ax.set_axis_off()
            return
        lo, hi = display_limits(image)
        shown = ax.imshow(image, cmap="gray", vmin=lo, vmax=hi, aspect="auto",
                          interpolation="nearest", origin="upper")
        figure.colorbar(shown, ax=ax, label=self._unit, pad=0.01)
        ax.set_xlabel("Pixel (Spektralachse)")
        ax.set_ylabel("Zeile")
        roi = self._roi()
        if roi is not None:
            for y in (roi.first - 0.5, roi.last + 0.5):
                ax.axhline(y, color="#56B4E9", linewidth=1.0)
        handles = []
        if self.show_fit.isChecked() and self.stage.currentData() == "original":
            for axis in ("x", "y"):
                trace = self._trace(axis)
                if trace is None:
                    continue
                index = np.arange(trace.raw.size)
                step = max(1, trace.raw.size // 400)
                pick = slice(None, None, step)
                used, rest = trace.used[pick], ~trace.used[pick]
                a, b = (trace.raw[pick], index[pick]) if axis == "x" else \
                    (index[pick], trace.raw[pick])
                ax.plot(a[rest], b[rest], ".", color="#9aa3ad", markersize=2.5, zorder=3)
                points, = ax.plot(a[used], b[used], ".", color="#E69F00", markersize=3.5,
                                  zorder=4)
                fa, fb = (trace.fitted, index) if axis == "x" else (index, trace.fitted)
                curve, = ax.plot(fa, fb, "-", color="#D55E00", linewidth=1.2, zorder=5)
                ax.plot([trace.anchor[0]], [trace.anchor[1]], "+", color="#ffffff",
                        markersize=11, markeredgewidth=1.6, zorder=6)
                handles = [(points, "gefundene Position (verwendet)"),
                           (curve, "angepasstes Polynom")]
            ax.set_xlim(-0.5, image.shape[1] - 0.5)
        if handles:
            ax.legend([h for h, _ in handles], [t for _, t in handles], loc="upper right",
                      fontsize=8, framealpha=0.85)
        if roi is not None and self.zoom_roi.isChecked():
            margin = max(60, 3 * roi.rows)
            ax.set_ylim(min(image.shape[0] - 0.5, roi.last + margin),
                        max(-0.5, roi.first - margin))
        else:
            ax.set_ylim(image.shape[0] - 0.5, -0.5)
        if interactive:
            self._selector = SpanSelector(ax, self._roi_dragged, "vertical", useblit=False,
                                          props={"facecolor": "#56B4E9", "alpha": 0.2},
                                          interactive=False)

    def _show_image(self) -> None:
        mid = self._mid()
        self._selector = None
        self._image, self._message = None, ""
        if mid is not None:
            m = self.ctx.session.measurement(mid)
            if m.image_path is None:
                self._message = "Zu dieser Messung liegt kein Kamerabild vor."
            else:
                QtWidgets.QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
                try:
                    self._image, self._unit, notes = stage_image(
                        self.ctx.session, mid, self.stage.currentData())
                    frame = self.ctx.session.provider.frame(m)
                    text = (f"{frame.shape[1]} × {frame.shape[0]} Pixel, "
                            f"{frame.significant_bits} signifikante Bit, Maximum "
                            f"{int(frame.counts.max())} Zählwerte")
                    saturated = frame.saturated()
                    if saturated:
                        text += f", {saturated} gesättigte Pixel"
                    self.status.setText("\n".join([text] + notes[:4]))
                except (PipelineError, DataFormatError, OSError, ValueError) as exc:
                    self._message = str(exc)
                    self.status.setText("")
                finally:
                    QtWidgets.QApplication.restoreOverrideCursor()
        self._draw_image(self.figure, interactive=True)
        self.toolbar.reset_history()
        self.canvas.draw_idle()

    def _open_window(self) -> None:
        mid = self._mid()
        title = f"Kamerabild – {self.ctx.label(mid)}" if mid else "Kamerabild"
        open_figure_window(self, title, lambda figure: self._draw_image(figure, False))

    def _roi_dragged(self, lo: float, hi: float) -> None:
        if self._image is None or self.toolbar.mode or self._pick:
            return
        first = int(np.clip(round(min(lo, hi)), 0, self._image.shape[0] - 1))
        last = int(np.clip(round(max(lo, hi)), 0, self._image.shape[0] - 1))
        if last > first:
            self._set_roi(first, last)

    def _roi_from_spins(self) -> None:
        if self.last.value() >= self.first.value():
            self._set_roi(self.first.value(), self.last.value())

    def _set_roi(self, first: int, last: int) -> None:
        mid = self._mid()
        if mid is None:
            return
        project = self.ctx.project
        if self.scope.currentData() == "all":
            project.global_roi = (first, last)
            project.rois.pop(mid, None)
        else:
            project.rois[mid] = (first, last)
        if project.source_mode != SOURCE_FRAME:
            project.source_mode = SOURCE_FRAME
            self.ctx.status.emit("Datenquelle auf „Kamerabild + ROI“ umgestellt, damit die "
                                 "gewählte ROI wirksam wird.")
            blocker = QtCore.QSignalBlocker(self.source)
            self.source.setCurrentIndex(self.source.findData(SOURCE_FRAME))
            del blocker
        self.ctx.numerics_changed.emit()
        self._load()

    def _instrument_roi(self) -> None:
        mid = self._mid()
        if mid is None:
            return
        self.ctx.project.rois.pop(mid, None)
        if self.scope.currentData() == "all":
            self.ctx.project.global_roi = None
        self.ctx.numerics_changed.emit()
        self._load()

    def _suggest(self) -> None:
        if self._image is not None:
            roi = suggest_roi(np.nan_to_num(self._image))
            self._set_roi(roi.first, roi.last)

    def _full(self) -> None:
        if self._image is not None:
            self._set_roi(0, self._image.shape[0] - 1)

    # ------------------------------------------------------------- geometry
    def _arm(self, mode: str) -> None:
        if self._image is None:
            show_error(self, "Entzerrung", "Zu dieser Messung liegt kein Kamerabild vor.")
            return
        self._pick = mode
        self.toolbar.leave_mode()
        if self.stage.currentData() != "original":
            self.stage.setCurrentIndex(self.stage.findData("original"))
        if mode == "x" and self.zoom_roi.isChecked():
            self.zoom_roi.setChecked(False)      # a line runs through all rows
        self.ctx.status.emit("Jetzt im Bild eine helle "
                             + ("senkrechte Emissionslinie" if mode == "x"
                                else "waagerechte Spur") + " anklicken.")

    def measure_geometry(self, mode: str, x: int, y: int) -> geo.TraceFit:
        """Trace the feature at (x, y) in the current frame and store the fit."""
        mid = self._mid()
        if mid is None:
            raise ValueError("Keine Messung gewählt.")
        counts = self.ctx.session.provider.frame(self.ctx.session.measurement(mid)).counts
        project = self.ctx.project
        if mode == "x":
            trace = geo.trace_spectral_line(counts, x, y, degree=self.degree.currentData())
            project.geometry = geo.Geometry(trace.shift, project.geometry.y_shift)
        else:
            trace = geo.trace_horizontal_feature(counts, x, y,
                                                 degree=self.degree.currentData())
            project.geometry = geo.Geometry(project.geometry.x_shift, trace.shift)
        project.geometry_stored[f"{mode}_shift"] = trace.shift
        project.geometry_stored[f"{mode}_trace"] = trace.to_dict()
        self.ctx.numerics_changed.emit()
        index = self.lower_view.findData(mode)
        blocker = QtCore.QSignalBlocker(self.lower_view)
        self.lower_view.setCurrentIndex(index)
        del blocker
        self.refresh()
        return trace

    def _image_clicked(self, event) -> None:
        if not self._pick or event.inaxes is None or event.xdata is None or self.toolbar.mode:
            return
        mode, self._pick = self._pick, ""
        try:
            trace = self.measure_geometry(mode, int(round(event.xdata)),
                                          int(round(event.ydata)))
        except (ValueError, np.linalg.LinAlgError) as exc:
            show_error(self, "Entzerrung nicht möglich", exc)
            return
        self.ctx.status.emit(
            f"Korrektur gemessen und angewendet (Streuung {trace.rms:.2f} Pixel). Bitte im "
            "Bild prüfen, ob die Punkte der Struktur folgen.".replace(".", ",", 1))

    def _geometry_toggled(self) -> None:
        stored = self.ctx.project.geometry_stored
        self.ctx.project.geometry = geo.Geometry(
            stored.get("x_shift") if self.apply_x.isChecked() else None,
            stored.get("y_shift") if self.apply_y.isChecked() else None)
        self.ctx.numerics_changed.emit()
        self._show_image()
        self._show_lower()

    def _clear_geometry(self) -> None:
        self.ctx.project.geometry = geo.Geometry()
        self.ctx.project.geometry_stored = {}
        self.ctx.numerics_changed.emit()
        self.refresh()

    # -------------------------------------------------------- lower diagram
    def _show_lower(self) -> None:
        view = self.lower_view.currentData()
        if view in ("x", "y"):
            self._show_trace(view)
        else:
            self._show_spectrum()

    def _show_trace(self, axis: str) -> None:
        trace = self._trace(axis)
        name = "Linie" if axis == "x" else "Spur"
        if trace is None:
            self.plot.placeholder = (f"Für die {name} wurde noch nichts gemessen.\n„{name} "
                                     "anklicken“ wählen und die Struktur im Bild anklicken.")
            self.plot.set_content([])
            return
        index = np.arange(trace.raw.size, dtype=float)
        used = np.where(trace.used, trace.raw, np.nan)
        unused = np.where(~trace.used, trace.raw, np.nan)
        quantity = "Spalte der Linie" if axis == "x" else "Zeile der Spur"
        common = {"unit": "Pixel", "quantity": quantity, "x_unit": "px"}
        curves = [
            Curve("unused", index, unused, style=CurveStyle(
                label="nicht verwendet (zu schwach / Ausreißer)", linestyle="", marker=".",
                markersize=2.5, color="#9aa3ad"), **common),
            Curve("used", index, used, style=CurveStyle(
                label="gefundene Position (verwendet)", linestyle="", marker=".",
                markersize=3.5, color="#E69F00"), **common),
            Curve("fit", index, trace.fitted, style=CurveStyle(
                label=f"angepasstes Polynom {trace.degree}. Grades", color="#D55E00",
                linewidth=1.4),
                **common)]
        good = trace.raw[trace.used]
        pad = max(2.0, 0.3 * float(np.ptp(good)))
        self.plot.set_content(curves, {
            "xlabel": "Zeile" if axis == "x" else "Spalte", "xunit": "",
            "ymin": float(good.min() - pad), "ymax": float(good.max() + pad),
            "legend_size": 7.5, "legend_loc": "upper center"})

    def _show_spectrum(self) -> None:
        mid = self._mid()
        self.plot.placeholder = "Keine Messung gewählt."
        if mid is None:
            self.plot.set_content([])
            return
        session = self.ctx.session
        m = session.measurement(mid)
        curves = []
        try:
            s = session.raw_spectrum(mid)
            curves.append(Curve("roi", s.x, s.y, s.sigma, unit=s.unit, quantity="Rohsignal",
                                x_unit=s.x_unit, meta={"name": SOURCE_LABELS[
                                    self.ctx.project.source_mode]}))
        except (DataFormatError, OSError, ValueError) as exc:
            self.plot.placeholder = str(exc)
        text = ""
        if m.dat_path is not None and m.image_path is not None and m.instrument_roi:
            try:
                frame = session.provider.raw(m, SOURCE_FRAME, Roi(*m.instrument_roi))
                dat = session.provider.dat(m)
                deviation = float(np.max(np.abs(frame.counts - dat.intensity)))
                if deviation < 0.01:
                    text = (f"Kontrolle: Die Bild-ROI {m.instrument_roi[0]}…"
                            f"{m.instrument_roi[1]} ergibt dasselbe Spektrum wie die "
                            ".dat-Datei.")
                else:
                    text = ("Kontrolle: Bild-ROI und .dat-Spektrum weichen um bis zu "
                            f"{deviation:.2f} Zählwerte ab.")
            except (DataFormatError, OSError, ValueError) as exc:
                text = f"Kontrolle nicht möglich: {exc}"
        self.check.setText(text)
        self.plot.set_content(curves, {"label_template": "{name}"})
