"""Page 'Referenzen': review and correct reference assignments."""
from __future__ import annotations

from ..core import assignment as assign
from ..core.models import Kind
from .context import Context
from .qt import QtGui, QtWidgets
from .widgets import HelpButton, button, hbox, heading, hint, set_combo_items, vbox

STATUS_COLORS = {"ok": "#1b7f3b", "manual": "#1f5fa8", "mismatch": "#b06a00",
                 "interpolated": "#b06a00", "ambiguous": "#b3261e", "missing": "#b3261e"}
HELP = (
    "Für jede Messung schlägt das Programm Untergrund, Weißlicht und Dunkelmessungen vor.<br>"
    "<b>eindeutig</b>: genau eine passende Referenz. <b>mehrdeutig</b>: mehrere gleichwertige "
    "Kandidaten – bitte auswählen. <b>abweichend</b>: beste Referenz weicht ab (Belichtung, "
    "Polarisation …). <b>interpoliert</b>: keine Dunkelmessung mit dieser Belichtungszeit; es "
    "wird ein lineares Dunkelmodell D(t) = Sockel + Rate·t aus allen Dunkelmessungen "
    "verwendet. <b>fehlt</b>: keine Referenz vorhanden.<br><br>"
    "Untergrund: gleiche Zentralwellenlänge, Polarisation und Belichtungszeit erwartet. "
    "Weißlicht: gleiche Zentralwellenlänge und Polarisation; eine andere Belichtungszeit ist "
    "üblich und wird über die Zeitnormierung berücksichtigt. Dunkelmessungen müssen die "
    "Belichtungszeit der Messung haben, von der sie abgezogen werden.")
GRID_HELP = (
    "Referenzen, die bei einer anderen Spektrometereinstellung aufgenommen wurden, liegen auf "
    "einem anderen Wellenlängengitter und werden normalerweise abgelehnt. Mit dieser Option "
    "werden sie linear auf das Gitter der Probe interpoliert (nie extrapoliert). Das ist nur "
    "eine Notlösung: Gitter- und Detektorempfindlichkeit hängen von der Einstellung ab.")


class ReferencesPage(QtWidgets.QWidget):
    title = "Referenzen"

    def __init__(self, ctx: Context) -> None:
        super().__init__()
        self.ctx = ctx
        self._ids: list[str] = []
        self.kind_filter = QtWidgets.QComboBox()
        self.kind_filter.addItem("Nur Proben", "samples")
        self.kind_filter.addItem("Alle Spektren", "all")
        self.kind_filter.addItem("Nur offene Zuordnungen", "open")
        self.kind_filter.currentIndexChanged.connect(lambda _i: self.refresh())
        self.table = QtWidgets.QTableWidget(0, 1 + len(assign.ROLES))
        self.table.setHorizontalHeaderLabels(
            ["Messung"] + [assign.ROLE_LABELS[r] for r in assign.ROLES])
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.itemSelectionChanged.connect(self._selection_changed)
        self.role_combos: dict[str, QtWidgets.QComboBox] = {}
        form = QtWidgets.QFormLayout()
        for role in assign.ROLES:
            combo = QtWidgets.QComboBox()
            combo.setMinimumWidth(180)
            self.role_combos[role] = combo
            form.addRow(assign.ROLE_LABELS[role] + ":", hbox(
                combo, button("Zuweisen", lambda r=role: self._assign(r)),
                button("Auto", lambda r=role: self._reset(r),
                       "Manuelle Auswahl verwerfen und Vorschlag wiederherstellen")))
        self.notes = hint("")
        self.variant = QtWidgets.QComboBox()
        self.interpolate = QtWidgets.QCheckBox(
            "Referenzen mit anderem Wellenlängengitter interpolieren (Notlösung)")
        self.interpolate.toggled.connect(self._toggle_interpolation)
        box = QtWidgets.QGroupBox("Zuordnung der ausgewählten Messung(en)")
        box.setLayout(vbox(form, self.notes))
        quick = QtWidgets.QGroupBox("Mehrdeutiges Weißlicht für alle auflösen")
        quick.setLayout(hbox(QtWidgets.QLabel("Variante:"), self.variant,
                             button("Für alle übernehmen", self._resolve_variant,
                                    "Setzt diese Variante bei allen mehrdeutigen "
                                    "Weißlicht-Zuordnungen"),
                             None))
        self.summary = hint("")
        self.setLayout(vbox(
            hbox(heading("Referenzen"), HelpButton(HELP, "Referenzzuordnung"), None,
                 self.kind_filter,
                 button("Neu vorschlagen", self._reassign,
                        "Alle Vorschläge neu berechnen; manuelle Zuordnungen bleiben erhalten")),
            self.summary, self.table, quick, box,
            hbox(self.interpolate, HelpButton(GRID_HELP, "Gitter-Interpolation"), None),
            margins=8))
        ctx.project_replaced.connect(self.refresh)
        ctx.measurements_changed.connect(self.refresh)

    def refresh(self) -> None:
        project = self.ctx.project
        mode = self.kind_filter.currentData()
        needed = self.ctx.session.pipeline().required_roles()
        ids = []
        for mid, a in project.assignments.items():
            m = project.measurements.get(mid)
            if m is None:
                continue
            if mode == "samples" and m.kind is not Kind.SAMPLE:
                continue
            if mode == "open" and not any(
                    a.get(r) is None or a[r].status in ("ambiguous", "missing") for r in needed):
                continue
            ids.append(mid)
        self._ids = ids
        self.table.setRowCount(len(ids))
        for row, mid in enumerate(ids):
            self.table.setItem(row, 0, QtWidgets.QTableWidgetItem(self.ctx.label(mid)))
            self.table.item(row, 0).setToolTip(project.measurements[mid].name)
            for column, role in enumerate(assign.ROLES, 1):
                choice = project.assignments[mid].get(role, assign.RefChoice())
                ref = project.measurements.get(choice.ref_id or "")
                name = self.ctx.label(ref.id) if ref else "–"
                item = QtWidgets.QTableWidgetItem(
                    f"{name}  [{assign.STATUS_LABELS[choice.status]}]")
                item.setForeground(QtGui.QBrush(QtGui.QColor(STATUS_COLORS[choice.status])))
                item.setToolTip("\n".join(([ref.name] if ref else []) + choice.notes))
                self.table.setItem(row, column, item)
        self.table.resizeColumnsToContents()
        variants = self.ctx.session.white_variants()
        set_combo_items(self.variant, [(v, v.replace("_", " ")) for v in variants],
                        "ohne_probe")
        blocker = self.interpolate.blockSignals(True)
        self.interpolate.setChecked(project.allow_grid_interpolation)
        self.interpolate.blockSignals(blocker)
        samples = {mid: a for mid, a in project.assignments.items()
                   if project.measurements[mid].kind is Kind.SAMPLE}
        open_items = assign.unresolved(samples, needed)
        self.summary.setText(
            f"Aktive Rechenvorschrift „{self.ctx.session.pipeline().name}“ benötigt: "
            + (", ".join(assign.ROLE_LABELS[r] for r in sorted(needed)) or "keine Referenzen")
            + f". Offene Zuordnungen bei Proben: {len(open_items)}.")
        self._selection_changed()

    def _selected(self) -> list[str]:
        rows = sorted({i.row() for i in self.table.selectedIndexes()})
        return [self._ids[r] for r in rows if r < len(self._ids)]

    def _selection_changed(self) -> None:
        ids = self._selected()
        project = self.ctx.project
        kinds = {"background": Kind.BACKGROUND, "white": Kind.WHITE}
        first = project.assignments.get(ids[0], {}) if ids else {}
        notes = []
        for role, combo in self.role_combos.items():
            pool = project.of_kind(kinds.get(role, Kind.DARK))
            choice = first.get(role)
            ordered = [project.measurements[c] for c in (choice.candidates if choice else [])
                       if c in project.measurements]
            ordered += [m for m in pool if m not in ordered]
            items = [(None, "– keine –")] + [(m.id, f"{m.describe()}   ({m.name})")
                                              for m in ordered]
            set_combo_items(combo, items, choice.ref_id if choice else None)
            combo.setEnabled(bool(ids))
            if choice and choice.notes:
                notes.append(f"{assign.ROLE_LABELS[role]}: " + "; ".join(choice.notes))
        self.notes.setText("\n".join(notes) if ids else
                           "Zeile(n) auswählen, um Referenzen zuzuweisen.")

    def _changed(self) -> None:
        self.refresh()
        self.ctx.numerics_changed.emit()

    def _assign(self, role: str) -> None:
        for mid in self._selected():
            self.ctx.session.set_reference(mid, role, self.role_combos[role].currentData())
        self._changed()

    def _reset(self, role: str) -> None:
        for mid in self._selected():
            self.ctx.session.reset_reference(mid, role)
        self._changed()

    def _reassign(self) -> None:
        self.ctx.session.reassign()
        self._changed()

    def _resolve_variant(self) -> None:
        variant = self.variant.currentData()
        if variant:
            count = self.ctx.session.resolve_white_variant(variant)
            self.ctx.status.emit(f"{count} Zuordnung(en) auf „{variant}“ gesetzt.")
            self._changed()

    def _toggle_interpolation(self, on: bool) -> None:
        self.ctx.project.allow_grid_interpolation = on
        self.ctx.numerics_changed.emit()
