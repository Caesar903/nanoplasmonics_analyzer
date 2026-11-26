"""Page 'Messreihen': grouping, comparison, statistics, length dependence."""
from __future__ import annotations

from typing import Optional

import numpy as np

from ..core import importer
from ..core.io import DataFormatError
from ..core.labels import POLARIZATION_LABELS, format_exposure, format_number
from ..core.models import Kind, Measurement
from ..core.pipeline import PipelineError
from ..core.plotting import PALETTE_LABELS, Curve, CurveStyle
from ..core.project import SeriesGroup
from ..core.statistics import combine, fit_length_dependence
from .context import Context
from .qt import QtCore, QtWidgets, Qt
from .widgets import (HelpButton, PlotWidget, ask, button, hbox, heading, hint, scrollable,
                      set_combo_items, show_error, vbox)
from .workers import run_task

HELP = (
    "Messungen werden über ihre Metadaten gefiltert und als Reihe gemeinsam ausgewertet – "
    "immer mit der aktiven Rechenvorschrift.<br><br><b>Mittelwert und Streuung</b> sind nur "
    "für echte Wiederholungen derselben Messung eine Aussage über das Rauschen. Das Programm "
    "betrachtet Messungen nur dann als Wiederholungen, wenn alle Metadaten übereinstimmen "
    "und sich allein die laufende Nummer unterscheidet. Für andere Auswahlen beschreibt die "
    "Standardabweichung die Unterschiede zwischen den Proben; das muss ausdrücklich "
    "bestätigt werden.<br><br><b>Resonanz gegen Länge</b>: lineares Stehwellen-Modell "
    "λ·m = 2·n_eff·(L + ΔL). n_eff und ΔL sind effektive Parameter dieses Modells.")
# What determines the order of the curves and with it the order of colours.
ORDERS = [("table", "Reihenfolge der Tabelle"), ("length_nm", "Länge"),
          ("width_nm", "Breite"), ("polarization", "Polarisation"),
          ("exposure_s", "Belichtungszeit"), ("position", "Position"),
          ("number", "laufende Nummer"), ("resonance", "Resonanzwellenlänge")]
FILTERS = [("width_nm", "Breite"), ("length_nm", "Länge"), ("polarization", "Polarisation"),
           ("exposure_s", "Belichtung"), ("sample_id", "Probe"), ("position", "Position"),
           ("number", "Nummer")]


def _text(name: str, value) -> str:
    if value is None or value == "":
        return "–"
    if name == "polarization":
        return POLARIZATION_LABELS[value]
    if name == "exposure_s":
        return format_exposure(value)
    return format_number(value) if isinstance(value, float) else str(value)


class SeriesPage(QtWidgets.QWidget):
    title = "Messreihen"

    def __init__(self, ctx: Context) -> None:
        super().__init__()
        self.ctx = ctx
        self._curves: list[Curve] = []
        self._style: dict = {}
        self.filters: dict[str, QtWidgets.QComboBox] = {}
        filter_layout = QtWidgets.QGridLayout()
        for index, (name, label) in enumerate(FILTERS):
            combo = QtWidgets.QComboBox()
            combo.setMinimumWidth(96)
            combo.currentIndexChanged.connect(lambda _i: self._fill_members())
            self.filters[name] = combo
            filter_layout.addWidget(QtWidgets.QLabel(label + ":"), index // 3 * 2, index % 3)
            filter_layout.addWidget(combo, index // 3 * 2 + 1, index % 3)
        self.saved = QtWidgets.QComboBox()
        self.saved.activated.connect(lambda _i: self._load_saved())
        self.table = QtWidgets.QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(["Messung", "Länge (nm)", "Polarisation",
                                              "Resonanz (nm)", "± (nm)", "FWHM (nm)", "Höhe"])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.NoSelection)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setMinimumHeight(170)
        self.table.setColumnWidth(0, 190)
        self.mode_number = QtWidgets.QSpinBox()
        self.mode_number.setRange(1, 9)
        self.mode_number.setValue(1)
        self.mode_number.setPrefix("Ordnung m = ")
        self.mode_number.setToolTip(
            "Ordnung m der Stehwelle im Modell λ·m = 2·n_eff·(L + ΔL) für „Resonanz gegen "
            "Länge“. m = 1 ist die Dipolresonanz (Normalfall). Ein anderes m ändert nur den "
            "ausgegebenen Wert n_eff (proportional zu m), nicht die Gerade und nicht ΔL.")
        self._last_view = None
        self.palette = QtWidgets.QComboBox()
        self.palette.addItem("automatisch", "auto")
        for key, label in PALETTE_LABELS:
            self.palette.addItem(label, key)
        self.palette.setToolTip(
            "Farbschema der Kurven. Verläufe eignen sich für Reihen mit einer Ordnung (z. B. "
            "Länge), Paletten mit Einzelfarben für wenige, ungeordnete Kurven. "
            "„automatisch“: Okabe-Ito bis 4 Kurven, darüber Viridis.")
        self.order = QtWidgets.QComboBox()
        for key, label in ORDERS:
            self.order.addItem(label, key)
        self.order.setToolTip(
            "Größe, nach der die Kurven sortiert werden. Die erste Kurve erhält die erste "
            "Farbe des Schemas, die letzte die letzte; die Legende folgt derselben "
            "Reihenfolge. Bei gleichem Wert gilt die Reihenfolge der Tabelle. Für "
            "„Resonanzwellenlänge“ vorher „Resonanzen bestimmen“ ausführen.")
        self.reverse = QtWidgets.QCheckBox("Farbfolge umkehren")
        self.reverse.setToolTip("Durchläuft das Farbschema rückwärts; die Reihenfolge der "
                                "Kurven in der Legende bleibt gleich.")
        self.palette.setMinimumWidth(120)
        self.order.setMinimumWidth(120)
        self.palette.currentIndexChanged.connect(lambda _i: self._colors_changed())
        self.order.currentIndexChanged.connect(lambda _i: self._colors_changed())
        self.reverse.toggled.connect(lambda _on: self._colors_changed())
        self.info = hint("")
        self.result = QtWidgets.QLabel("")
        self.result.setWordWrap(True)
        self.result.setTextFormat(Qt.TextFormat.RichText)
        self.plot = PlotWidget(title="Messreihe")
        self.plot.placeholder = ("Links Messungen auswählen und unter „2 · Auswerten“\n"
                                 "eine Auswertung starten.")

        def action(text: str, slot, explanation: str, primary: bool = False):
            label = hint(explanation)
            return button(text, slot, explanation, primary=primary), label

        select = QtWidgets.QGroupBox("1 · Messungen auswählen")
        select.setLayout(vbox(
            filter_layout,
            QtWidgets.QLabel("Gespeicherte Auswahl:"),
            hbox(self.saved,
                 button("Speichern …", self._save_series,
                        "Die angehakten Messungen unter einem Namen merken"),
                 button("Löschen", self._delete_series,
                        "Die gewählte gespeicherte Auswahl löschen (nicht die Messungen)")),
            self.table,
            hbox(button("Alle anhaken", lambda: self._check_all(True)),
                 button("Keine", lambda: self._check_all(False)), None),
            self.info))
        actions = QtWidgets.QGridLayout()
        actions.setColumnStretch(1, 1)
        rows = [
            action("Spektren überlagern", self.compare,
                   "Zeichnet alle angehakten Messungen in ein Diagramm.", True),
            action("Mittelwert und Streuung", self.statistics,
                   "Mittelt die angehakten Spektren punktweise (Band: ± Standardabweichung)."),
            action("Resonanzen bestimmen", self.fit_all,
                   "Passt je Messung einen Peak an (Einstellungen der Seite „Peak-Analyse“) "
                   "und füllt die Spalten Resonanz, FWHM und Höhe."),
            action("Resonanz gegen Länge", self.length_plot,
                   "Trägt die bestimmten Resonanzen über der Stäbchenlänge auf und passt "
                   "eine Gerade an. Vorher „Resonanzen bestimmen“ ausführen."),
            action("Tabelle speichern …", self._export_table,
                   "Speichert die bestimmten Resonanzen der angehakten Messungen als CSV."),
        ]
        for row, (b_, label) in enumerate(rows):
            actions.addWidget(b_, row, 0)
            actions.addWidget(label, row, 1)
        actions.addWidget(self.mode_number, len(rows), 0)
        actions.addWidget(hint("Nur für „Resonanz gegen Länge“: Ordnung der Stehwelle "
                               "(m = 1: Dipolresonanz, Normalfall)."), len(rows), 1)
        evaluate = QtWidgets.QGroupBox("2 · Auswerten (wirkt auf die angehakten Messungen)")
        evaluate.setLayout(vbox(actions, self.result))
        colors = QtWidgets.QGridLayout()
        colors.setColumnStretch(1, 1)
        colors.addWidget(QtWidgets.QLabel("Farbschema:"), 0, 0)
        colors.addWidget(self.palette, 0, 1)
        colors.addWidget(QtWidgets.QLabel("Farben folgen:"), 1, 0)
        colors.addWidget(self.order, 1, 1)
        colors.addWidget(self.reverse, 2, 1)
        coloring = QtWidgets.QGroupBox("3 · Farben der Kurven")
        coloring.setLayout(vbox(colors, hint(
            "Wirkt sofort auf „Spektren überlagern“ und „Resonanz gegen Länge“.")))
        left = QtWidgets.QWidget()
        left.setLayout(vbox(select, evaluate, coloring, None))
        right = QtWidgets.QWidget()
        right.setLayout(vbox(self.plot, hbox(None, button(
            "In Diagramm übernehmen", self._send,
            "Legt die gezeigten Kurven auf die Seite „Diagramm“ zum Gestalten und "
            "Exportieren"))))
        splitter = QtWidgets.QSplitter(Qt.Orientation.Horizontal)
        splitter.addWidget(scrollable(left, 440))
        splitter.addWidget(right)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([490, 630])
        self.setLayout(vbox(hbox(heading("Messreihen"), HelpButton(HELP, "Messreihen"), None),
                            splitter, margins=8))
        ctx.project_replaced.connect(self.refresh)
        ctx.measurements_changed.connect(self.refresh)
        ctx.fits_changed.connect(self._fill_members)

    # ------------------------------------------------------------- members
    def refresh(self) -> None:
        samples = self.ctx.project.of_kind(Kind.SAMPLE)
        for name, combo in self.filters.items():
            values = sorted({getattr(m, name) for m in samples if getattr(m, name) is not None},
                            key=lambda v: (str(type(v)), v if not hasattr(v, "value") else v.value))
            set_combo_items(combo, [("*", "alle")] + [(v, _text(name, v)) for v in values],
                            combo.currentData())
        set_combo_items(self.saved, [(None, "–")] + [(s.name, s.name)
                                                      for s in self.ctx.project.series])
        self._fill_members()

    def _matching(self) -> list[Measurement]:
        out = []
        for m in self.ctx.project.of_kind(Kind.SAMPLE):
            if all(combo.currentData() in ("*", None) or getattr(m, name) == combo.currentData()
                   for name, combo in self.filters.items()):
                out.append(m)
        return sorted(out, key=lambda m: (m.width_nm or 0, m.polarization.value,
                                          m.length_nm or 0, m.number or 0))

    def _fill_members(self, checked: Optional[set[str]] = None) -> None:
        previous = {mid: state for mid, state in self._states().items()}
        members = self._matching()
        self.table.setRowCount(len(members))
        for row, m in enumerate(members):
            item = QtWidgets.QTableWidgetItem(m.describe())
            item.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
            on = (m.id in checked) if checked is not None else previous.get(m.id, True)
            item.setCheckState(Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)
            item.setData(Qt.ItemDataRole.UserRole, m.id)
            item.setToolTip(m.name)
            self.table.setItem(row, 0, item)
            fit = self.ctx.fits.get(m.id)
            peak = fit.peaks[0] if fit and fit.peaks else None
            values = [format_number(m.length_nm), POLARIZATION_LABELS[m.polarization]]
            if peak is not None:
                values += [f"{peak.center_nm:.2f}", "" if peak.center_nm_err is None
                           else f"{peak.center_nm_err:.2f}", f"{peak.fwhm_nm:.2f}",
                           f"{peak.amplitude:.4g}"]
                values = [v.replace(".", ",") for v in values]
            else:
                values += ["", "", "", ""]
            for column, text in enumerate(values, 1):
                cell = QtWidgets.QTableWidgetItem(text)
                if fit is not None and not fit.reliable:
                    cell.setToolTip("Mit Vorbehalt: " + "; ".join(fit.warnings))
                    cell.setText(text + (" (!)" if column == 3 and text else ""))
                self.table.setItem(row, column, cell)
        reps = importer.repetitions(members)
        self.info.setText(
            f"{len(members)} Messungen; Rechenvorschrift „{self.ctx.session.pipeline().name}“. "
            + (f"{len(reps)} Gruppe(n) echter Wiederholungen." if reps else
               "Keine echten Wiederholungen (alle Messungen unterscheiden sich in den Metadaten)."))

    def _states(self) -> dict[str, bool]:
        out = {}
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            if item is not None:
                out[item.data(Qt.ItemDataRole.UserRole)] = \
                    item.checkState() == Qt.CheckState.Checked
        return out

    def checked_ids(self) -> list[str]:
        return [mid for mid, on in self._states().items() if on]

    def _check_all(self, on: bool) -> None:
        for row in range(self.table.rowCount()):
            self.table.item(row, 0).setCheckState(
                Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)

    def _save_series(self) -> None:
        ids = self.checked_ids()
        if not ids:
            return
        name, ok = QtWidgets.QInputDialog.getText(self, "Reihe speichern", "Name der Reihe:")
        if ok and name.strip():
            series = self.ctx.project.series
            series[:] = [s for s in series if s.name != name.strip()]
            series.append(SeriesGroup(name.strip(), ids))
            self.ctx.dirty = True
            self.refresh()

    def _load_saved(self) -> None:
        name = self.saved.currentData()
        group = next((s for s in self.ctx.project.series if s.name == name), None)
        if group is None:
            return
        for combo in self.filters.values():
            blocker = QtCore.QSignalBlocker(combo)
            combo.setCurrentIndex(0)
            del blocker
        self._fill_members(set(group.members))

    def _delete_series(self) -> None:
        name = self.saved.currentData()
        self.ctx.project.series[:] = [s for s in self.ctx.project.series if s.name != name]
        self.ctx.dirty = True
        self.refresh()

    # ------------------------------------------------------------ analysis
    def _results(self, ids: list[str]) -> dict:
        out, errors = {}, []
        computed = self.ctx.session.compute_many(ids)
        for mid, value in computed.items():
            if isinstance(value, Exception):
                errors.append(f"{self.ctx.label(mid)}: {value}")
            else:
                out[mid] = value
        if errors:
            show_error(self, "Nicht auswertbar", "\n".join(errors[:20]))
        return out

    # -------------------------------------------------------------- colours
    def _order_value(self, mid: str):
        """Sort value of a measurement for the chosen colour order (None = unknown)."""
        key = self.order.currentData()
        if key == "table":
            return None
        if key == "resonance":
            fit = self.ctx.fits.get(mid)
            if fit is None or not fit.peaks:
                return None
            return float(max(fit.peaks, key=lambda q: q.amplitude).center_nm)
        value = getattr(self.ctx.session.measurement(mid), key, None)
        if key == "polarization":
            return POLARIZATION_LABELS.get(value, "")
        return value

    def _ordered(self, ids: list[str]) -> tuple[list[str], int]:
        """Ids sorted by the chosen quantity; unknown values keep their place at the end."""
        values = {mid: self._order_value(mid) for mid in ids}
        known = [mid for mid in ids if values[mid] is not None]
        unknown = [mid for mid in ids if values[mid] is None]
        known.sort(key=lambda mid: values[mid])        # stable: ties keep table order
        return known + unknown, (len(unknown) if self.order.currentData() != "table" else 0)

    def _palette_style(self, count: int) -> dict:
        name = self.palette.currentData()
        if name == "auto":
            name = "viridis" if count > 4 else "okabe_ito"
        return {"palette": name, "palette_reverse": self.reverse.isChecked()}

    def _colors_changed(self) -> None:
        if self._last_view == "compare":
            self.compare()
        elif self._last_view == "length":
            self.length_plot()

    def compare(self) -> None:
        results = self._results(self.checked_ids())
        ids, unknown = self._ordered(list(results))
        self._curves = [self.ctx.curve(mid, results[mid]) for mid in ids]
        count = len(self._curves)
        self._style = self._palette_style(count)
        self._last_view = "compare"
        note = ""
        if count > 20:
            self._style["legend"] = False
            note = (f"{count} Kurven: Die Legende ist ausgeblendet. Für eine lesbare "
                    "Darstellung die Auswahl über die Filter eingrenzen (z. B. eine Breite "
                    "und eine Polarisation).")
        elif count > 8:
            self._style.update(legend_loc="outside right", legend_size=7.0)
        if unknown:
            note = (f"Für {unknown} Messung(en) ist „{self.order.currentText()}“ nicht "
                    "bekannt; sie stehen am Ende der Farbfolge. " + note)
        self.plot.set_content(self._curves, self._style)
        self.result.setText(note)

    def statistics(self) -> None:
        ids = self.checked_ids()
        if len(ids) < 2:
            show_error(self, "Mittelwert und Streuung", "Mindestens zwei Messungen anhaken.")
            return
        members = [self.ctx.session.measurement(mid) for mid in ids]
        true_repetitions = len({importer.repetition_key(m) for m in members}) == 1
        if not true_repetitions and not ask(
                self, "Keine Wiederholungen",
                "Die ausgewählten Messungen unterscheiden sich in ihren Metadaten und sind "
                "keine Wiederholungen derselben Messung.\n\nMittelwert und Standardabweichung "
                "beschreiben dann die Unterschiede zwischen den Proben, nicht das "
                "Messrauschen. Trotzdem berechnen?"):
            return
        results = self._results(ids)
        try:
            stats = combine([r.spectrum for r in results.values()])
        except ValueError as exc:
            show_error(self, "Statistik", exc)
            return
        first = next(iter(results.values())).spectrum
        label = f"Mittelwert (n = {stats.n})"
        mean = Curve("mean", stats.x, stats.mean, stats.std, CurveStyle(label=label, band=True),
                     unit=first.unit, quantity=first.quantity, x_unit=first.x_unit)
        members_curves = []
        for mid, r in results.items():
            c = self.ctx.curve(mid, r)
            c.style.alpha, c.style.linewidth = 0.45, 0.7
            members_curves.append(c)
        self._curves = [mean] + members_curves
        self._style = {"palette": "okabe_ito"}
        self._last_view = "statistics"
        self.plot.set_content(self._curves, self._style)
        kind = "Wiederholungen" if true_repetitions else "verschiedene Proben (Streuung = "\
            "Probenunterschiede)"
        self.result.setText(
            f"Mittelwert über {stats.n} Spektren ({kind}). Band: ±1 Standardabweichung. "
            f"Mittlerer Standardfehler: {np.nanmean(stats.sem):.3g} {first.unit}.")

    def fit_all(self) -> None:
        ids = self.checked_ids()
        if not ids:
            return

        def task(progress, cancelled):
            errors = []
            for index, mid in enumerate(ids):
                if cancelled():
                    break
                try:
                    self.ctx.auto_fit(mid, suggest_window=True)
                except (ValueError, PipelineError, DataFormatError, OSError) as exc:
                    errors.append(f"{self.ctx.label(mid)}: {exc}")
                progress(index + 1, len(ids), self.ctx.label(mid))
            return errors

        def done(errors):
            self.ctx.fits_changed.emit()
            if errors:
                show_error(self, "Nicht angepasst", "\n".join(errors[:20]))

        run_task(self, "Peaks werden angepasst", task, done)

    def length_plot(self) -> None:
        points = []
        for mid in self.checked_ids():
            m = self.ctx.session.measurement(mid)
            fit = self.ctx.fits.get(mid)
            if fit is None or not fit.peaks or m.length_nm is None:
                continue
            p = max(fit.peaks, key=lambda q: q.amplitude)
            points.append((m, fit, p))
        if not points:
            show_error(self, "Resonanz gegen Länge", "Für die angehakten Messungen wurden "
                       "noch keine Resonanzen bestimmt. Zuerst „Resonanzen bestimmen“ "
                       "ausführen.")
            return
        curves, lines = [], []
        groups: dict[tuple, list] = {}
        for m, fit, p in points:
            groups.setdefault((m.width_nm, m.polarization), []).append((m, fit, p))
        for (width, pol), members in groups.items():
            members.sort(key=lambda item: item[0].length_nm)
            key = f"len:{width}:{pol.value}"
            x = np.array([m.length_nm for m, _, _ in members])
            y = np.array([p.center_nm for _, _, p in members])
            err = np.array([p.center_nm_err if p.center_nm_err is not None else np.nan
                            for _, _, p in members])
            name = f"Breite {format_number(width)} nm · {POLARIZATION_LABELS[pol]}"
            reliable = np.array([fit.reliable for _, fit, _ in members])
            good_err = err[reliable]
            with_bars = bool(good_err.size and np.all(np.isfinite(good_err)))
            curves.append(Curve(key, x[reliable], y[reliable], good_err if with_bars else None,
                                CurveStyle(label=name, linestyle="", marker="o",
                                           errorbars=with_bars),
                                unit="nm", quantity="Resonanzwellenlänge"))
            if (~reliable).any():
                curves.append(Curve(
                    key + "#flag", x[~reliable], y[~reliable], None,
                    CurveStyle(label=f"{name}: mit Vorbehalt, nicht in der Geraden",
                               linestyle="", marker="x", markersize=6, color="#8a8f96"),
                    unit="nm", quantity="Resonanzwellenlänge"))
            try:
                result = fit_length_dependence(x[reliable], y[reliable],
                                               self.mode_number.value(), err[reliable])
            except ValueError as exc:
                lines.append(f"{name}: keine Gerade – {exc}")
                continue
            curves.append(Curve(key + "#fit", result.x_fit, result.y_fit, role="fit",
                                parent=key))
            skipped = int((~reliable).sum())
            lines.append(
                f"{name}: n_eff = {result.n_eff:.3f} ± {result.n_eff_error:.3f}, "
                f"ΔL = {result.delta_length_nm:.1f} ± {result.delta_length_error_nm:.1f} nm "
                f"({result.n_points} Punkte"
                + (f", {skipped} unzuverlässige Anpassung(en) ausgeschlossen" if skipped else "")
                + ")")
        self._curves = curves
        self._style = {"xlabel": "Stäbchenlänge", "xunit": "nm", "residual_panel": False,
                       "legend_size": 7.5}
        groups_shown = sum(1 for c in curves if c.role == "data" and "#" not in c.key)
        palette = self._palette_style(groups_shown)
        if self.palette.currentData() != "auto" or self.reverse.isChecked():
            self._style.update(palette)
        self._last_view = "length"
        self.plot.set_content(curves, self._style)
        self.result.setText("<br>".join(lines).replace(".", ","))

    def _send(self) -> None:
        if self._curves:
            self.ctx.send_to_figure(self._curves, replace=ask(
                self, "Diagramm", "Vorhandene Kurven im Diagramm ersetzen?"))

    def _export_table(self) -> None:
        fits = {mid: self.ctx.fits[mid] for mid in self.checked_ids() if mid in self.ctx.fits}
        if not fits:
            show_error(self, "Tabelle speichern", "Für die angehakten Messungen wurden noch "
                       "keine Resonanzen bestimmt.")
            return
        path, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Übersichtstabelle speichern",
                                                        "Messreihe.csv", "CSV (*.csv)")
        if path:
            from ..core.export import export_fit_table
            export_fit_table(path, fits, {mid: self.ctx.label(mid) for mid in fits}, "csv",
                             self.ctx.settings.csv_delimiter, self.ctx.settings.csv_decimal)
            self.ctx.status.emit(f"Tabelle gespeichert: {path}")
