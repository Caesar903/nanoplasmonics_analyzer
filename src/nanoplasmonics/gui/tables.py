"""Qt item models for measurement metadata."""
from __future__ import annotations

from typing import Any, Callable, Optional

from ..core.labels import FIELD_LABELS, KIND_LABELS, POLARIZATION_LABELS, format_number
from ..core.models import Kind, Measurement, Polarization
from ..core.session import Session
from .qt import QtCore, QtGui, QtWidgets, Qt, Signal

COLUMNS = ["name", "kind", "sample_id", "width_nm", "length_nm", "polarization", "exposure_s",
           "center_nm", "position", "number", "variant", "lamp", "source", "issues"]
EDITABLE = {"kind", "sample_id", "width_nm", "length_nm", "polarization", "exposure_s",
            "center_nm", "position", "number", "variant", "lamp"}
CHOICES = {"kind": [(k.value, KIND_LABELS[k]) for k in Kind],
           "polarization": [(p.value, POLARIZATION_LABELS[p]) for p in Polarization]}


def cell_text(m: Measurement, column: str) -> str:
    if column == "name":
        return m.name
    if column == "kind":
        return KIND_LABELS[m.kind]
    if column == "polarization":
        return POLARIZATION_LABELS[m.polarization]
    if column == "source":
        parts = (["DAT"] if m.dat_path else []) + (["Bild"] if m.image_path else [])
        return " + ".join(parts)
    if column == "issues":
        return "; ".join((["Datei fehlt"] if m.missing else []) + m.issues)
    value = getattr(m, column)
    if isinstance(value, float):
        return format_number(value)
    return "" if value is None else str(value)


class MeasurementModel(QtCore.QAbstractTableModel):
    """Editable table of all measurements of a session."""

    edited = Signal()

    def __init__(self, session_getter: Callable[[], Session]) -> None:
        super().__init__()
        self._session = session_getter
        self._rows: list[Measurement] = []
        self.reload()

    def reload(self) -> None:
        self.beginResetModel()
        self._rows = list(self._session().project.measurements.values())
        self.endResetModel()

    def measurement(self, row: int) -> Measurement:
        return self._rows[row]

    def rowCount(self, parent: QtCore.QModelIndex = QtCore.QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent: QtCore.QModelIndex = QtCore.QModelIndex()) -> int:
        return 0 if parent.isValid() else len(COLUMNS)

    def headerData(self, section: int, orientation: Qt.Orientation,
                   role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return FIELD_LABELS[COLUMNS[section]]
        return None

    def flags(self, index: QtCore.QModelIndex) -> Qt.ItemFlag:
        flags = Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled
        if index.isValid() and COLUMNS[index.column()] in EDITABLE:
            flags |= Qt.ItemFlag.ItemIsEditable
        return flags

    def data(self, index: QtCore.QModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if not index.isValid():
            return None
        m = self._rows[index.row()]
        column = COLUMNS[index.column()]
        if role == Qt.ItemDataRole.DisplayRole:
            return cell_text(m, column)
        if role == Qt.ItemDataRole.EditRole:
            value = getattr(m, column, None)
            if isinstance(value, (Kind, Polarization)):
                return value.value
            if isinstance(value, float):
                return format_number(value)
            return "" if value is None else str(value)
        if role == Qt.ItemDataRole.ToolTipRole:
            if column == "issues" or m.issues or m.missing:
                return "\n".join((["Datei fehlt"] if m.missing else []) + m.issues) or None
            if column == "name":
                return str(m.dat_path or m.image_path)
        if role == Qt.ItemDataRole.FontRole and column in m.edited:
            font = QtGui.QFont()
            font.setBold(True)
            return font
        if role == Qt.ItemDataRole.ForegroundRole:
            if m.missing:
                return QtGui.QBrush(QtGui.QColor("#b3261e"))
            if column == "issues":
                return QtGui.QBrush(QtGui.QColor("#9a5b00"))
            if m.kind in (Kind.OVERVIEW, Kind.SCREENSHOT):
                return QtGui.QBrush(QtGui.QColor("#7a7a7a"))
        if role == Qt.ItemDataRole.UserRole:
            return m.id
        return None

    def setData(self, index: QtCore.QModelIndex, value: Any,
                role: int = Qt.ItemDataRole.EditRole) -> bool:
        if role != Qt.ItemDataRole.EditRole or not index.isValid():
            return False
        m = self._rows[index.row()]
        column = COLUMNS[index.column()]
        text = str(value).strip().replace(",", ".") if column not in (
            "sample_id", "variant", "lamp", "kind", "polarization") else str(value).strip()
        try:
            self._session().update_metadata(m.id, column, text)
        except (ValueError, TypeError) as exc:
            QtWidgets.QMessageBox.warning(None, "Eingabe nicht möglich", str(exc))
            return False
        self.dataChanged.emit(self.index(index.row(), 0),
                              self.index(index.row(), len(COLUMNS) - 1))
        self.edited.emit()
        return True


class ChoiceDelegate(QtWidgets.QStyledItemDelegate):
    """Combo box editor for enumerated columns."""

    def __init__(self, choices: list[tuple[str, str]], parent: Optional[QtCore.QObject] = None):
        super().__init__(parent)
        self.choices = choices

    def createEditor(self, parent, option, index):
        combo = QtWidgets.QComboBox(parent)
        for value, text in self.choices:
            combo.addItem(text, value)
        return combo

    def setEditorData(self, editor, index):
        position = editor.findData(index.data(Qt.ItemDataRole.EditRole))
        editor.setCurrentIndex(max(position, 0))

    def setModelData(self, editor, model, index):
        model.setData(index, editor.currentData(), Qt.ItemDataRole.EditRole)


class MeasurementFilter(QtCore.QSortFilterProxyModel):
    """Text filter plus optional hiding of pictures and screenshots."""

    def __init__(self) -> None:
        super().__init__()
        self.show_auxiliary = False
        self.only_problems = False
        self.setFilterCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.setFilterKeyColumn(-1)

    def filterAcceptsRow(self, row: int, parent: QtCore.QModelIndex) -> bool:
        m = self.sourceModel().measurement(row)
        if not self.show_auxiliary and m.kind in (Kind.OVERVIEW, Kind.SCREENSHOT):
            return False
        if self.only_problems and not (m.issues or m.missing):
            return False
        return super().filterAcceptsRow(row, parent)


def make_measurement_view(model: MeasurementModel) -> tuple[QtWidgets.QTableView,
                                                           MeasurementFilter]:
    proxy = MeasurementFilter()
    proxy.setSourceModel(model)
    view = QtWidgets.QTableView()
    view.setModel(proxy)
    view.setSortingEnabled(True)
    view.setAlternatingRowColors(True)
    view.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
    view.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.ExtendedSelection)
    view.verticalHeader().setVisible(False)
    view.verticalHeader().setDefaultSectionSize(24)
    view.horizontalHeader().setStretchLastSection(True)
    view.setItemDelegateForColumn(COLUMNS.index("kind"), ChoiceDelegate(CHOICES["kind"], view))
    view.setItemDelegateForColumn(COLUMNS.index("polarization"),
                                  ChoiceDelegate(CHOICES["polarization"], view))
    view.setColumnWidth(0, 300)
    for column in range(1, len(COLUMNS) - 1):
        view.setColumnWidth(column, 96)
    return view, proxy


def selected_ids(view: QtWidgets.QTableView) -> list[str]:
    rows = sorted({index.row() for index in view.selectionModel().selectedIndexes()})
    model = view.model()
    return [model.index(row, 0).data(Qt.ItemDataRole.UserRole) for row in rows]
