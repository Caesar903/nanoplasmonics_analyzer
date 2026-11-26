"""Page 'Spektrenauswertung': processing pipeline editor and live result."""
from __future__ import annotations

import uuid
from typing import Optional

from ..core.export import export_result, safe_filename
from ..core.expression import Expression, ExpressionError
from ..core.forms import STEP_FIELDS
from ..core.io import DataFormatError
from ..core.labels import KIND_LABELS, format_exposure
from ..core.models import Kind
from ..core.pipeline import (ALLOWED_NAMES, STEP_TYPES, VARIABLE_HELP, Pipeline, PipelineError,
                             describe, formula_mathtext, new_step, validate)
from ..core.plotting import Curve
from ..core.presets import PIPELINE_HELP, STEP_HELP, HelpTopic
from .context import Context
from .qt import QtCore, QtWidgets, Qt
from .widgets import (Form, HelpButton, MathLabel, PlotWidget, button, grid, hbox, heading, hint,
                      scrollable, set_combo_items, show_error, vbox)

PIPELINE_HELP_GENERAL = HelpTopic(
    "Rechenvorschrift",
    "Eine Rechenvorschrift ist eine Folge von Schritten. Der erste Schritt ist immer eine "
    "Formel, die aus den zugeordneten Messungen ein Spektrum bildet; weitere Schritte "
    "(Formel mit R, Zuschneiden, Glätten, Basislinie, Normieren, Interpolieren …) werden "
    "der Reihe nach angewendet.",
    variables="; ".join(f"{k}: {v}" for k, v in VARIABLE_HELP.items()),
    result="Einheit und Warnungen werden aus der Formel und den Belichtungszeiten "
           "abgeleitet und unter dem Diagramm angezeigt.",
    limits="Mitgelieferte Verfahren sind schreibgeschützt; beim Ändern entsteht automatisch "
           "eine eigene Kopie. Mittelwerte über mehrere Messungen und Peak-Anpassungen sind "
           "eigene Auswerteschritte (Seiten „Messreihen“ und „Peak-Analyse“).")
RAW_VARIABLES = ("S", "B", "W", "D_S", "D_B", "D_W")


class AnalysisPage(QtWidgets.QWidget):
    title = "Auswertung"

    def __init__(self, ctx: Context) -> None:
        super().__init__()
        self.ctx = ctx
        self._form: Optional[Form] = None
        self._loading = False
        self._timer = QtCore.QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(150)
        self._timer.timeout.connect(self.recompute)

        # ---- measurement list
        self.kind = QtWidgets.QComboBox()
        self.kind.addItem("Proben", Kind.SAMPLE.value)
        self.kind.addItem("Weißlicht", Kind.WHITE.value)
        self.kind.addItem("Alle Spektren", "")
        self.kind.currentIndexChanged.connect(lambda _i: self._fill_list())
        self.kind.setMinimumWidth(84)
        self.search = QtWidgets.QLineEdit()
        self.search.setPlaceholderText("Filtern …")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(lambda _t: self._fill_list())
        self.list = QtWidgets.QListWidget()
        self.list.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.ExtendedSelection)
        self.list.itemSelectionChanged.connect(lambda: self._timer.start())
        left = QtWidgets.QWidget()
        self.list.setToolTip("Mehrfachauswahl mit Strg oder Umschalt + Klick")
        left.setLayout(vbox(QtWidgets.QLabel("Messungen"),
                            hbox(self.kind, self.search), self.list))

        # ---- plot
        self.plot = PlotWidget(title="Auswertung")
        self.plot.placeholder = "Links eine oder mehrere Messungen auswählen."
        self.formula = MathLabel()
        self.inputs_label = hint("")
        self.warnings = QtWidgets.QListWidget()
        self.warnings.setMaximumHeight(96)
        self.warnings.setWordWrap(True)
        self.show_raw = QtWidgets.QCheckBox("Rohsignale der beteiligten Messungen zeigen")
        self.show_raw.toggled.connect(lambda _on: self._timer.start())
        self.compare = QtWidgets.QComboBox()
        self.compare.currentIndexChanged.connect(lambda _i: self._timer.start())
        centre = QtWidgets.QWidget()
        centre.setLayout(vbox(
            self.plot,
            hbox(QtWidgets.QLabel("Vergleichen mit:"), self.compare,
                 HelpButton("Wertet dieselben Messungen zusätzlich mit einer zweiten "
                            "Rechenvorschrift aus und zeigt beide Ergebnisse in getrennten "
                            "Teildiagrammen.", "Vergleich von Rechenverfahren"), None),
            self.show_raw,
            hbox(button("In Diagramm übernehmen", self.send_to_figure,
                        "Legt die gezeigten Kurven auf die Seite „Diagramm“", primary=True),
                 button("Je Messung speichern …", self.export_data,
                        "Schreibt für jede markierte Messung eine CSV-Datei mit Rohsignalen, "
                        "Ergebnis und allen Angaben zur Rechnung"), None),
            QtWidgets.QLabel("Wirksame Formel:"), self.formula, self.inputs_label,
            QtWidgets.QLabel("Hinweise zur Rechnung:"), self.warnings))

        # ---- pipeline editor
        self.preset = QtWidgets.QComboBox()
        self.preset.currentIndexChanged.connect(lambda _i: self._preset_selected())
        self.preset_help = HelpButton(PIPELINE_HELP_GENERAL)
        self.quantity = QtWidgets.QLineEdit()
        self.quantity.setPlaceholderText("Bezeichnung der Ergebnisgröße (y-Achse)")
        self.quantity.editingFinished.connect(self._quantity_edited)
        self.steps = QtWidgets.QListWidget()
        self.steps.setMaximumHeight(170)
        self.steps.currentRowChanged.connect(lambda _r: self._show_step())
        self.steps.itemChanged.connect(self._step_toggled)
        self.add_menu = QtWidgets.QMenu(self)
        for kind, step_type in STEP_TYPES.items():
            self.add_menu.addAction(step_type.label, lambda k=kind: self._add_step(k))
        add = QtWidgets.QPushButton("Schritt hinzufügen")
        add.setMenu(self.add_menu)
        self.step_box = QtWidgets.QGroupBox("Einstellungen des Schritts")
        self.step_layout = QtWidgets.QVBoxLayout(self.step_box)
        self.step_help = HelpButton("Schritt auswählen.", "Schritt")
        self.problems = hint("")
        right = QtWidgets.QWidget()
        right.setLayout(vbox(
            hbox(QtWidgets.QLabel("Rechenvorschrift"), HelpButton(PIPELINE_HELP_GENERAL), None),
            hbox(self.preset, self.preset_help),
            grid([button("Duplizieren", self._duplicate, "Eigene Kopie zum Bearbeiten anlegen"),
                  button("Umbenennen", self._rename), button("Löschen", self._delete),
                  button("In Bibliothek", self._to_library,
                         "Für alle Projekte verfügbar machen")], 2),
            self.quantity,
            QtWidgets.QLabel("Schritte (Reihenfolge von oben nach unten)"), self.steps,
            hbox(add, self.step_help, None),
            hbox(button("Entfernen", self._remove_step), button("▲", lambda: self._move(-1)),
                 button("▼", lambda: self._move(1)), None),
            self.step_box, self.problems, None))
        splitter = QtWidgets.QSplitter(Qt.Orientation.Horizontal)
        splitter.addWidget(left)
        splitter.addWidget(centre)
        splitter.addWidget(scrollable(right, 330))
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([190, 560, 370])
        self.setLayout(vbox(heading("Spektrenauswertung"), splitter, margins=8))
        ctx.project_replaced.connect(self.refresh)
        ctx.measurements_changed.connect(self.refresh)
        ctx.numerics_changed.connect(lambda: self._timer.start())

    # ------------------------------------------------------------- lists
    def refresh(self) -> None:
        self._fill_list()
        self._fill_presets()

    def _fill_list(self) -> None:
        selected = set(self.selected_ids())
        kind, text = self.kind.currentData(), self.search.text().lower()
        blocker = QtCore.QSignalBlocker(self.list)
        self.list.clear()
        for m in self.ctx.project.spectral():
            if kind and m.kind.value != kind:
                continue
            label = self.ctx.short_label(m)
            if text and text not in (label + " " + m.name).lower():
                continue
            item = QtWidgets.QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, m.id)
            item.setToolTip(f"{m.describe()}\n{m.name}\n{KIND_LABELS[m.kind]}")
            self.list.addItem(item)
            if m.id in selected:
                item.setSelected(True)
        del blocker
        if not self.list.selectedItems() and self.list.count():
            self.list.item(0).setSelected(True)
        self._timer.start()

    def selected_ids(self) -> list[str]:
        return [item.data(Qt.ItemDataRole.UserRole) for item in self.list.selectedItems()]

    def _fill_presets(self) -> None:
        pipelines = self.ctx.session.pipelines()
        items = [(p.key, p.name + ("" if p.builtin else "  (eigene)")) for p in pipelines]
        set_combo_items(self.preset, items, self.ctx.project.active_pipeline)
        set_combo_items(self.compare, [(None, "– kein Vergleich –")] + items,
                        self.compare.currentData())
        self._load_pipeline()

    # ---------------------------------------------------------- pipeline
    def pipeline(self) -> Pipeline:
        return self.ctx.session.pipeline()

    def _preset_selected(self) -> None:
        key = self.preset.currentData()
        if key:
            self.ctx.project.active_pipeline = key
            self._load_pipeline()
            self.ctx.pipeline_changed.emit()
            self._timer.start()

    def _load_pipeline(self) -> None:
        p = self.pipeline()
        self._loading = True
        self.quantity.setText(p.quantity)
        self.quantity.setReadOnly(p.builtin)
        self.preset_help.set_topic(PIPELINE_HELP.get(p.key, HelpTopic(
            p.name, p.description or "Eigene Rechenvorschrift.",
            variables="\n".join(describe(p)))))
        row = max(self.steps.currentRow(), 0)
        self.steps.clear()
        for text, step in zip(self._step_texts(p), p.steps):
            item = QtWidgets.QListWidgetItem(text)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if step.enabled
                               else Qt.CheckState.Unchecked)
            self.steps.addItem(item)
        self._loading = False
        self.steps.setCurrentRow(min(row, self.steps.count() - 1))
        self._update_formula()

    @staticmethod
    def _step_texts(p: Pipeline) -> list[str]:
        texts = []
        for step in p.steps:
            label = STEP_TYPES[step.kind].label if step.kind in STEP_TYPES else step.kind
            if step.kind == "formula":
                label = f"Formel: R = {step.params.get('expression', '')}"
            texts.append(label)
        return texts

    def _editable(self) -> Optional[Pipeline]:
        """Return an editable pipeline; built-in ones are copied first."""
        p = self.pipeline()
        if not p.builtin:
            return p
        copy = p.copy(f"user_{uuid.uuid4().hex[:8]}", f"{p.name} (Kopie)")
        self.ctx.project.user_pipelines.append(copy)
        self.ctx.project.active_pipeline = copy.key
        row = self.steps.currentRow()
        self._fill_presets()
        self.steps.setCurrentRow(row)
        self.ctx.status.emit("Mitgelieferte Verfahren sind schreibgeschützt – es wurde eine "
                             "eigene Kopie angelegt.")
        return copy

    def _pipeline_edited(self, reload_steps: bool = True) -> None:
        if reload_steps:
            self._load_pipeline()
        else:
            self._update_formula()
        self.ctx.pipeline_changed.emit()
        self._timer.start()

    def _duplicate(self) -> None:
        p = self.pipeline()
        name, ok = QtWidgets.QInputDialog.getText(self, "Duplizieren", "Name der Kopie:",
                                                  text=f"{p.name} (Kopie)")
        if ok and name.strip():
            copy = p.copy(f"user_{uuid.uuid4().hex[:8]}", name.strip())
            self.ctx.project.user_pipelines.append(copy)
            self.ctx.project.active_pipeline = copy.key
            self._fill_presets()
            self.ctx.pipeline_changed.emit()

    def _rename(self) -> None:
        p = self.pipeline()
        if p.builtin:
            show_error(self, "Umbenennen", "Mitgelieferte Verfahren können nicht umbenannt "
                                           "werden. Bitte zuerst duplizieren.")
            return
        name, ok = QtWidgets.QInputDialog.getText(self, "Umbenennen", "Neuer Name:", text=p.name)
        if ok and name.strip():
            p.name = name.strip()
            self._fill_presets()
            self.ctx.pipeline_changed.emit()

    def _delete(self) -> None:
        p = self.pipeline()
        if p.builtin:
            show_error(self, "Löschen", "Mitgelieferte Verfahren können nicht gelöscht werden.")
            return
        self.ctx.project.user_pipelines.remove(p)
        self.ctx.settings.pipeline_library = [e for e in self.ctx.settings.pipeline_library
                                              if e.get("key") != p.key]
        self.ctx.project.active_pipeline = "scattering_normalized"
        self._fill_presets()
        self.ctx.pipeline_changed.emit()

    def _to_library(self) -> None:
        p = self.pipeline()
        if p.builtin:
            show_error(self, "Bibliothek", "Mitgelieferte Verfahren stehen bereits in allen "
                                           "Projekten zur Verfügung.")
            return
        library = [e for e in self.ctx.settings.pipeline_library if e.get("key") != p.key]
        library.append(p.to_dict())
        self.ctx.settings.pipeline_library = library
        self.ctx.status.emit(f"„{p.name}“ in der Bibliothek gespeichert.")

    def _quantity_edited(self) -> None:
        p = self.pipeline()
        if not p.builtin and p.quantity != self.quantity.text().strip():
            p.quantity = self.quantity.text().strip()
            self._pipeline_edited(False)

    def _add_step(self, kind: str) -> None:
        p = self._editable()
        step = new_step(kind)
        if kind == "formula" and p.steps:
            step.params["expression"] = "R"
        p.steps.insert(self.steps.currentRow() + 1 if p.steps else 0, step)
        self._pipeline_edited()
        self.steps.setCurrentRow(min(self.steps.currentRow() + 1, self.steps.count() - 1))

    def _remove_step(self) -> None:
        row = self.steps.currentRow()
        if row < 0:
            return
        p = self._editable()
        if len(p.steps) > 1:
            del p.steps[row]
            self._pipeline_edited()

    def _move(self, delta: int) -> None:
        row = self.steps.currentRow()
        target = row + delta
        if row < 0 or not 0 <= target < self.steps.count():
            return
        p = self._editable()
        p.steps[row], p.steps[target] = p.steps[target], p.steps[row]
        self._pipeline_edited()
        self.steps.setCurrentRow(target)

    def _step_toggled(self, item: QtWidgets.QListWidgetItem) -> None:
        if self._loading:
            return
        row = self.steps.row(item)
        enabled = item.checkState() == Qt.CheckState.Checked
        if self.pipeline().steps[row].enabled != enabled:
            p = self._editable()
            p.steps[row].enabled = enabled
            self._pipeline_edited()

    def _show_step(self) -> None:
        while self.step_layout.count():
            widget = self.step_layout.takeAt(0).widget()
            if widget is not None:
                widget.setParent(None)      # remove from view now, not at the next event
                widget.deleteLater()
        self._form = None
        row = self.steps.currentRow()
        p = self.pipeline()
        if not 0 <= row < len(p.steps):
            return
        step = p.steps[row]
        self.step_help.set_topic(STEP_HELP.get(step.kind, HelpTopic(step.kind, "")))
        form = Form(STEP_FIELDS.get(step.kind, []))
        form.set_values(step.params)
        form.changed.connect(lambda _key, r=row: self._step_edited(r))
        self._form = form
        self.step_layout.addWidget(form)
        if step.kind == "formula":
            names = QtWidgets.QLabel("Größen: " + ", ".join(
                n if n != "lam" else "λ" for n in VARIABLE_HELP))
            names.setWordWrap(True)
            names.setToolTip("\n".join(f"{k}: {v}" for k, v in VARIABLE_HELP.items()))
            self.step_layout.addWidget(names)

    def _step_edited(self, row: int) -> None:
        if self._form is None:
            return
        values = self._form.values()
        current = self.pipeline().steps[row]
        if all(current.params.get(k) == v for k, v in values.items()):
            return
        if current.kind == "formula":
            try:
                Expression(str(values.get("expression", "")), ALLOWED_NAMES)
            except ExpressionError as exc:
                self.problems.setText(f"⚠ {exc}")
                return
        p = self._editable()
        p.steps[row].params.update(values)
        blocker = QtCore.QSignalBlocker(self.steps)
        self.steps.item(row).setText(self._step_texts(p)[row])
        del blocker
        self._pipeline_edited(False)

    def _update_formula(self) -> None:
        p = self.pipeline()
        tex = formula_mathtext(p)
        self.formula.set_tex(r" \quad ".join(tex) if tex else "")
        self.problems.setText("\n".join("⚠ " + t for t in validate(p)))

    # ------------------------------------------------------------ compute
    def recompute(self) -> None:
        ids = self.selected_ids()
        self.ctx.selection = ids
        session = self.ctx.session
        pipelines = [self.pipeline()]
        other = self.compare.currentData()
        if other and other != pipelines[0].key:
            pipelines.append(session.pipeline(other))
        curves: list[Curve] = []
        messages: list[str] = []
        last = None
        for p in pipelines:
            for mid in ids:
                try:
                    result = session.compute(mid, p)
                except (PipelineError, DataFormatError, ValueError, OSError) as exc:
                    messages.append(f"✖ {self.ctx.label(mid)}: {exc}")
                    continue
                last = last or result
                key = mid if len(pipelines) == 1 else f"{mid}|{p.key}"
                curves.append(self.ctx.curve(mid, result, key))
                for w in result.warnings:
                    text = f"⚠ {self.ctx.label(mid)}: {w}"
                    if text not in messages:
                        messages.append(text)
        style = {"label_template": "{dims} · {pol}"}
        if len(pipelines) > 1:
            style.update(layout="subplots", subplot_by="pipeline", sharey=False)
        if self.show_raw.isChecked() and ids:
            curves = curves + self._raw_curves(ids[0])
            style.update(layout="subplots", subplot_by="kind", sharey=False,
                         label_template="{name}")
            for c in curves[:len(ids) * len(pipelines)]:
                c.meta["kind"] = "Ergebnis"
        self._curves = curves
        self.plot.set_content(curves, style)
        self.warnings.clear()
        self.warnings.addItems(messages or ["Keine Auffälligkeiten."])
        if last is not None:
            times = ", ".join(f"t_{k} = {format_exposure(v)}" for k, v in last.exposures.items())
            sources = "; ".join(f"{k}: {v}" for k, v in last.inputs.items())
            self.inputs_label.setText(
                f"Einheit: {last.spectrum.unit}.  {times}\nEingänge (erste Auswahl): {sources}")
        else:
            self.inputs_label.setText("")

    def _raw_curves(self, mid: str) -> list[Curve]:
        out = []
        try:
            inputs = self.ctx.session.inputs(mid, self.pipeline().required_variables())
        except (PipelineError, DataFormatError, ValueError, OSError):
            return out
        for name in RAW_VARIABLES:
            if name in inputs.arrays:
                out.append(Curve(f"raw:{name}", inputs.x, inputs.arrays[name],
                                 meta={"name": f"{name}: {inputs.sources.get(name, '')}",
                                       "kind": "Rohsignale (Zählwerte)"},
                                 unit="Zählwerte", quantity="Signal", x_unit=inputs.x_unit))
        return out

    def send_to_figure(self) -> None:
        curves = [c for c in getattr(self, "_curves", []) if not c.key.startswith("raw:")]
        if curves:
            self.ctx.send_to_figure(curves)

    def export_data(self) -> None:
        ids = self.selected_ids()
        if not ids:
            return
        directory = QtWidgets.QFileDialog.getExistingDirectory(
            self, "Zielordner für die Daten", self.ctx.settings.last_directory)
        if not directory:
            return
        from pathlib import Path
        from ..core.export import unique_path
        written = 0
        for mid in ids:
            try:
                result = self.ctx.session.compute(mid)
                inputs = self.ctx.session.inputs(mid, result.pipeline.required_variables())
            except (PipelineError, DataFormatError, ValueError, OSError) as exc:
                show_error(self, "Export", f"{self.ctx.label(mid)}: {exc}")
                continue
            target = unique_path(Path(directory) / (safe_filename(self.ctx.label(mid)) + ".csv"))
            export_result(target, result, inputs.arrays, self.ctx.fits.get(mid), "csv",
                          self.ctx.settings.csv_delimiter, self.ctx.settings.csv_decimal)
            written += 1
        self.ctx.status.emit(f"{written} Datei(en) nach {directory} exportiert.")
