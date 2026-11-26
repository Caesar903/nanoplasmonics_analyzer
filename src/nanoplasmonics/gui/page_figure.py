"""Page 'Diagramm': publication figure studio with styles and export."""
from __future__ import annotations

import copy
from pathlib import Path
from typing import Optional

from ..core.export import safe_filename, unique_path
from ..core.fields import Field
from ..core.forms import CURVE_FIELDS
from ..core.plotting import (ANNOTATION_KINDS, CM_PER_INCH, FIGURE_FORMATS, PRESET_CUSTOM,
                             STYLE_FIELDS, STYLE_PRESETS, Annotation, Curve, CurveStyle,
                             clean_style, curve_label, export_figure, style_from_preset)
from .context import Context
from .qt import QtCore, QtWidgets, Qt
from .widgets import (Form, HelpButton, PlotWidget, ask, button, grid, hbox, heading, hint,
                      scrollable, set_combo_items, show_error, vbox)

HELP = (
    "Hier entsteht die fertige Abbildung. Kurven werden von den Seiten „Auswertung“, "
    "„Messreihen“ und „Peak-Analyse“ übernommen. Alle Einstellungen betreffen nur die "
    "Darstellung; die Messdaten werden dabei nie neu berechnet oder verändert.<br><br>"
    "Die Vorschau zeigt die Abbildung in der eingestellten Exportgröße. PDF und SVG bleiben "
    "Vektorgrafiken mit echtem Text; PNG und TIFF verwenden die eingestellte Auflösung.<br><br>"
    "<b>Vorlagen</b>: „Publikation“ (einspaltig 8,6 cm, kleine serifenlose Schrift, ohne "
    "Titel), „Wissenschaftlicher Bericht“, „Präsentation“ (große Schrift, kräftige Linien), "
    "„Schwarz-Weiß“ (Graustufen und Linienarten). Eigene Vorlagen lassen sich speichern.")
ANNOTATION_FIELDS = [
    Field("kind", "Art", "choice", "vline", ANNOTATION_KINDS),
    Field("x", "x (nm)", "float", 650.0, minimum=-1e6, maximum=1e6, decimals=3),
    Field("x2", "x-Ende (Bereich)", "float", 700.0, minimum=-1e6, maximum=1e6, decimals=3),
    Field("y", "y", "float", 0.0, minimum=-1e12, maximum=1e12, decimals=6),
    Field("text", "Text", "text", "", help="Mathematische Notation in $…$ möglich."),
    Field("color", "Farbe", "color", "#444444"),
    Field("linestyle", "Linienart", "choice", "--",
          [("-", "durchgezogen"), ("--", "gestrichelt"), (":", "gepunktet")]),
    Field("alpha", "Deckkraft (Bereich)", "float", 0.2, minimum=0.02, maximum=1, step=0.05,
          decimals=2),
]


class FigurePage(QtWidgets.QWidget):
    title = "Diagramm"

    def __init__(self, ctx: Context) -> None:
        super().__init__()
        self.ctx = ctx
        self.plot_style = clean_style(None)
        self._loading = False
        self.plot = PlotWidget(min_height=200, title="Abbildung")
        self.plot.placeholder = ("Noch keine Kurven.\nAuf den Seiten „Auswertung“, "
                                 "„Messreihen“ oder „Peak-Analyse“\n„In Diagramm übernehmen“ "
                                 "wählen.")
        self.plot.curve_toggled.connect(self._legend_toggled)
        self.scroll_area = QtWidgets.QScrollArea()
        self.scroll_area.setWidget(self.plot)
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.true_size = QtWidgets.QCheckBox("Vorschau in Exportgröße")
        self.true_size.setChecked(True)
        self.true_size.toggled.connect(lambda _on: self._apply_size())

        # ---- curves
        self.curves = QtWidgets.QListWidget()
        self.curves.currentRowChanged.connect(lambda _r: self._show_curve())
        self.curves.itemChanged.connect(self._curve_checked)
        self.curve_form = Form(CURVE_FIELDS, debounce_ms=80)
        self.curve_form.changed.connect(lambda _k: self._curve_edited())
        curve_tab = QtWidgets.QWidget()
        curve_tab.setLayout(vbox(
            self.curves,
            hbox(button("▲", lambda: self._move(-1), "Nach oben (früher zeichnen)"),
                 button("▼", lambda: self._move(1)),
                 button("Duplizieren", self._duplicate), None),
            hbox(button("Entfernen", self._remove),
                 button("Alle entfernen", self._remove_all), None),
            self.curve_form, None, margins=6))

        # ---- style
        self.preset = QtWidgets.QComboBox()
        self.preset.activated.connect(lambda _i: self._preset_chosen())
        self.style_form = Form(STYLE_FIELDS, sections_as_tabs=True, debounce_ms=80)
        self.style_form.changed.connect(self._style_edited)
        style_tab = QtWidgets.QWidget()
        style_tab.setLayout(vbox(
            hbox(QtWidgets.QLabel("Vorlage:"), self.preset),
            hbox(button("Speichern als …", self._save_preset),
                 button("Löschen", self._delete_preset), None),
            self.style_form, margins=6))

        # ---- annotations
        self.annotations = QtWidgets.QListWidget()
        self.annotations.currentRowChanged.connect(lambda _r: self._show_annotation())
        self.annotation_form = Form(ANNOTATION_FIELDS, debounce_ms=80)
        self.annotation_form.changed.connect(lambda _k: self._annotation_edited())
        note_tab = QtWidgets.QWidget()
        note_tab.setLayout(vbox(
            self.annotations,
            grid([button("Hinzufügen", self._add_annotation),
                  button("Entfernen", self._remove_annotation),
                  button("Peaks beschriften", self._annotate_peaks,
                         "Markiert die Zentren aller Anpassungen der gezeigten Kurven")], 2),
            self.annotation_form, None, margins=6))

        tabs = QtWidgets.QTabWidget()
        tabs.addTab(scrollable(curve_tab), "Kurven")
        tabs.addTab(style_tab, "Gestaltung")
        tabs.addTab(scrollable(note_tab), "Markierungen")
        tabs.setMinimumWidth(385)
        self.format = QtWidgets.QComboBox()
        for fmt in ("pdf", "svg", "png", "tiff"):
            self.format.addItem(fmt.upper(), fmt)
        self.notes = hint("")
        left = QtWidgets.QWidget()
        left.setLayout(vbox(
            self.scroll_area,
            self.notes,
            hbox(self.true_size, None, QtWidgets.QLabel("Format:"), self.format,
                 button("Exportieren …", self.export, "Abbildung speichern (Strg+E)",
                        primary=True),
                 button("Einzeln …", self.export_each,
                        "Jede Kurve als eigene Abbildung speichern"))))
        self.notes.setWordWrap(True)
        splitter = QtWidgets.QSplitter(Qt.Orientation.Horizontal)
        splitter.addWidget(left)
        splitter.addWidget(tabs)
        splitter.setStretchFactor(0, 1)
        splitter.setSizes([680, 400])
        self.setLayout(vbox(hbox(heading("Diagramm"), HelpButton(HELP, "Diagramm"), None),
                            splitter, margins=8))
        ctx.project_replaced.connect(self._project_replaced)
        ctx.figure_changed.connect(self._curves_changed)

    # ---------------------------------------------------------------- state
    def _project_replaced(self) -> None:
        stored = self.ctx.project.plot
        self.plot_style = clean_style(stored.get("style"))
        self._fill_presets(stored.get("preset", "Standard"))
        self.style_form.set_values(self.plot_style)
        self._curves_changed()

    def store(self) -> None:
        """Write the figure configuration into the project (before saving)."""
        self.ctx.project.plot = {
            "style": dict(self.plot_style), "preset": self.preset.currentData(),
            "annotations": [a.to_dict() for a in self.ctx.figure_annotations],
            "curve_styles": {c.key: c.style.to_dict() for c in self.ctx.figure_curves}}

    def _fill_presets(self, current: Optional[str] = None) -> None:
        names = list(STYLE_PRESETS) + sorted(self.ctx.settings.plot_presets) + [PRESET_CUSTOM]
        set_combo_items(self.preset, [(n, n) for n in names], current or PRESET_CUSTOM)

    def _curves_changed(self) -> None:
        stored = self.ctx.project.plot.get("curve_styles", {})
        for c in self.ctx.figure_curves:
            if c.key in stored and c.style == CurveStyle():
                c.style = CurveStyle.from_dict(stored[c.key])
        row = self.curves.currentRow()
        self._loading = True
        self.curves.clear()
        for c in self.ctx.figure_curves:
            role = {"fit": "  ↳ Anpassung", "component": "  ↳ Komponente",
                    "baseline": "  ↳ Basislinie", "residual": "  ↳ Residuum"}.get(c.role)
            item = QtWidgets.QListWidgetItem(role or curve_label(c, self.plot_style["label_template"]))
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if c.style.visible
                               else Qt.CheckState.Unchecked)
            self.curves.addItem(item)
        self._loading = False
        self.curves.setCurrentRow(min(max(row, 0), self.curves.count() - 1))
        self._fill_annotations()
        self.redraw()

    def redraw(self) -> None:
        self._apply_size()
        self.plot.set_content(self.ctx.figure_curves, self.plot_style, self.ctx.figure_annotations)
        data = [c for c in self.ctx.figure_curves if c.role == "data"]
        units = {c.unit for c in data if c.style.visible}
        self.notes.setText("Achtung: Kurven mit unterschiedlichen Einheiten in einem "
                           "Diagramm (" + ", ".join(sorted(units)) + ")."
                           if len(units) > 1 and self.plot_style["layout"] != "subplots" else "")

    def _apply_size(self) -> None:
        if self.true_size.isChecked():
            dpi = self.plot.logicalDpiX() or 96
            width = int(self.plot_style["width_cm"] / CM_PER_INCH * dpi)
            height = int(self.plot_style["height_cm"] / CM_PER_INCH * dpi)
            self.plot.canvas.setFixedSize(width, height)
            self.scroll_area.setWidgetResizable(False)
            self.plot.adjustSize()
        else:
            self.plot.canvas.setMinimumSize(200, 200)
            self.plot.canvas.setMaximumSize(16777215, 16777215)
            self.scroll_area.setWidgetResizable(True)

    # ---------------------------------------------------------------- style
    def _style_edited(self, key: str) -> None:
        values = self.style_form.values()
        if key == "width_cm" and values["lock_aspect"] and self.plot_style["width_cm"] > 0:
            ratio = self.plot_style["height_cm"] / self.plot_style["width_cm"]
            values["height_cm"] = round(values["width_cm"] * ratio, 1)
            self.style_form.set_values({"height_cm": values["height_cm"]})
        self.plot_style = clean_style(values)
        blocker = QtCore.QSignalBlocker(self.preset)
        self.preset.setCurrentIndex(self.preset.findData(PRESET_CUSTOM))
        del blocker
        self.ctx.dirty = True
        if key == "label_template":
            self._curves_changed()
        else:
            self.redraw()

    def _preset_chosen(self) -> None:
        name = self.preset.currentData()
        if name == PRESET_CUSTOM:
            return
        keep = {k: self.plot_style[k] for k in ("title", "xlabel", "xunit", "ylabel", "yunit",
                                           "layout", "subplot_by", "label_template")}
        self.plot_style = style_from_preset(name, self.ctx.settings.plot_presets)
        if name not in self.ctx.settings.plot_presets:
            self.plot_style.update(keep)
        self.plot_style = clean_style(self.plot_style)
        self.style_form.set_values(self.plot_style)
        self.ctx.dirty = True
        self.redraw()

    def _save_preset(self) -> None:
        name, ok = QtWidgets.QInputDialog.getText(self, "Vorlage speichern", "Name der Vorlage:")
        name = name.strip()
        if not ok or not name:
            return
        if name in STYLE_PRESETS or name == PRESET_CUSTOM:
            show_error(self, "Vorlage", "Dieser Name ist für eine mitgelieferte Vorlage "
                                        "vergeben.")
            return
        self.ctx.settings.plot_presets[name] = dict(self.plot_style)
        self._fill_presets(name)
        self.ctx.status.emit(f"Vorlage „{name}“ gespeichert (für alle Projekte verfügbar).")

    def _delete_preset(self) -> None:
        name = self.preset.currentData()
        if name in self.ctx.settings.plot_presets:
            del self.ctx.settings.plot_presets[name]
            self._fill_presets(PRESET_CUSTOM)
        else:
            show_error(self, "Vorlage", "Nur eigene Vorlagen können gelöscht werden.")

    # --------------------------------------------------------------- curves
    def _curve(self) -> Optional[Curve]:
        row = self.curves.currentRow()
        return self.ctx.figure_curves[row] if 0 <= row < len(self.ctx.figure_curves) else None

    def _show_curve(self) -> None:
        c = self._curve()
        self.curve_form.setEnabled(c is not None)
        if c is not None:
            self.curve_form.set_values(c.style.to_dict())

    def _curve_edited(self) -> None:
        c = self._curve()
        if c is None:
            return
        c.style = CurveStyle.from_dict(self.curve_form.values())
        row = self.curves.currentRow()
        self._loading = True
        item = self.curves.item(row)
        if c.role == "data":
            item.setText(curve_label(c, self.plot_style["label_template"]))
        item.setCheckState(Qt.CheckState.Checked if c.style.visible else Qt.CheckState.Unchecked)
        self._loading = False
        self.ctx.dirty = True
        self.redraw()

    def _curve_checked(self, item: QtWidgets.QListWidgetItem) -> None:
        if self._loading:
            return
        row = self.curves.row(item)
        c = self.ctx.figure_curves[row]
        c.style.visible = item.checkState() == Qt.CheckState.Checked
        for other in self.ctx.figure_curves:        # overlays follow their data curve
            if other.parent == c.key:
                other.style.visible = c.style.visible
        self._show_curve()
        self.redraw()

    def _legend_toggled(self, key: str, visible: bool) -> None:
        for row, c in enumerate(self.ctx.figure_curves):
            if c.key == key:
                c.style.visible = visible
                self._loading = True
                self.curves.item(row).setCheckState(
                    Qt.CheckState.Checked if visible else Qt.CheckState.Unchecked)
                self._loading = False

    def _move(self, delta: int) -> None:
        row, target = self.curves.currentRow(), self.curves.currentRow() + delta
        curves = self.ctx.figure_curves
        if 0 <= row < len(curves) and 0 <= target < len(curves):
            curves[row], curves[target] = curves[target], curves[row]
            self._curves_changed()
            self.curves.setCurrentRow(target)

    def _duplicate(self) -> None:
        c = self._curve()
        if c is None:
            return
        clone = copy.copy(c)
        clone.style = CurveStyle.from_dict(c.style.to_dict())
        clone.meta = dict(c.meta)
        clone.key = f"{c.key}~{sum(1 for o in self.ctx.figure_curves if o.key.startswith(c.key))}"
        clone.style.label = curve_label(c, self.plot_style["label_template"]) + " (Kopie)"
        self.ctx.figure_curves.insert(self.curves.currentRow() + 1, clone)
        self._curves_changed()

    def _remove(self) -> None:
        c = self._curve()
        if c is not None:
            self.ctx.figure_curves[:] = [o for o in self.ctx.figure_curves
                                         if o is not c and o.parent != c.key]
            self._curves_changed()

    def _remove_all(self) -> None:
        if self.ctx.figure_curves and ask(self, "Diagramm", "Alle Kurven aus dem Diagramm "
                                                             "entfernen?"):
            self.ctx.figure_curves.clear()
            self._curves_changed()

    # ---------------------------------------------------------- annotations
    def _fill_annotations(self) -> None:
        row = self.annotations.currentRow()
        self.annotations.clear()
        names = dict(ANNOTATION_KINDS)
        for a in self.ctx.figure_annotations:
            where = f"{a.x:g}–{a.x2:g}" if a.kind == "span" else (
                f"y = {a.y:g}" if a.kind == "hline" else f"{a.x:g}")
            self.annotations.addItem(f"{names[a.kind]}: {where} {a.text}".strip())
        self.annotations.setCurrentRow(min(max(row, 0), self.annotations.count() - 1))

    def _annotation(self) -> Optional[Annotation]:
        row = self.annotations.currentRow()
        items = self.ctx.figure_annotations
        return items[row] if 0 <= row < len(items) else None

    def _show_annotation(self) -> None:
        a = self._annotation()
        if a is not None:
            self.annotation_form.set_values(a.to_dict())

    def _add_annotation(self) -> None:
        values = self.annotation_form.values()
        self.ctx.figure_annotations.append(Annotation.from_dict(values))
        self._fill_annotations()
        self.annotations.setCurrentRow(self.annotations.count() - 1)
        self.redraw()

    def _annotation_edited(self) -> None:
        row = self.annotations.currentRow()
        if 0 <= row < len(self.ctx.figure_annotations):
            self.ctx.figure_annotations[row] = Annotation.from_dict(self.annotation_form.values())
            self._fill_annotations()
            self.redraw()

    def _remove_annotation(self) -> None:
        row = self.annotations.currentRow()
        if 0 <= row < len(self.ctx.figure_annotations):
            del self.ctx.figure_annotations[row]
            self._fill_annotations()
            self.redraw()

    def _annotate_peaks(self) -> None:
        import numpy as np
        added = 0
        for c in self.ctx.figure_curves:
            fit = self.ctx.fits.get(c.key)
            if c.role != "data" or fit is None:
                continue
            for p in fit.peaks:
                y = float(np.interp(p.center_nm, fit.x, fit.fit)) * c.style.scale + c.style.offset
                self.ctx.figure_annotations.append(Annotation(
                    "peak", x=p.center_nm, y=y, text=f"{p.center_nm:.1f} nm".replace(".", ",")))
                added += 1
        self._fill_annotations()
        self.redraw()
        self.ctx.status.emit(f"{added} Peak-Markierung(en) hinzugefügt." if added else
                             "Für die gezeigten Kurven liegen keine Anpassungen vor.")

    # --------------------------------------------------------------- export
    def export(self) -> None:
        if not self.ctx.figure_curves:
            show_error(self, "Export", "Das Diagramm enthält keine Kurven.")
            return
        fmt = self.format.currentData()
        default = str(Path(self.ctx.settings.last_directory or ".") / f"Abbildung.{fmt}")
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, "Abbildung exportieren", default,
            ";;".join(f"{f.upper()} (*.{f})" for f in [fmt] + [x for x in FIGURE_FORMATS
                                                               if x != fmt]))
        if not path:
            return
        try:
            written = export_figure(path, self.ctx.figure_curves, self.plot_style,
                                    self.ctx.figure_annotations)
        except (ValueError, OSError) as exc:
            show_error(self, "Export fehlgeschlagen", exc)
            return
        self.ctx.settings.last_directory = str(written.parent)
        self.ctx.status.emit(f"Abbildung gespeichert: {written}")

    def export_each(self) -> None:
        data = [c for c in self.ctx.figure_curves if c.role == "data"]
        if not data:
            return
        directory = QtWidgets.QFileDialog.getExistingDirectory(
            self, "Zielordner für Einzelabbildungen", self.ctx.settings.last_directory)
        if not directory:
            return
        fmt = self.format.currentData()
        taken: set[Path] = set()
        for c in data:
            members = [c] + [o for o in self.ctx.figure_curves if o.parent == c.key]
            name = safe_filename(curve_label(c, self.plot_style["label_template"]))
            target = unique_path(Path(directory) / f"{name}.{fmt}", taken)
            export_figure(target, members, self.plot_style, (), fmt)
        self.ctx.status.emit(f"{len(data)} Abbildung(en) nach {directory} exportiert.")
