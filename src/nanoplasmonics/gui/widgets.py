"""Reusable widgets: contextual help, declarative forms, plot canvas."""
from __future__ import annotations

from typing import Any, Callable, Optional, Sequence

from matplotlib.figure import Figure
from matplotlib.widgets import SpanSelector

from ..core.fields import Field, by_section, coerce
from ..core.plotting import Annotation, Curve, render, render_math_png
from ..core.presets import HelpTopic
from .qt import FigureCanvas, NavigationToolbar, QtCore, QtGui, QtWidgets, Qt, Signal


# ------------------------------------------------------------------ dialogs
def show_error(parent: Optional[QtWidgets.QWidget], title: str, error: Any) -> None:
    QtWidgets.QMessageBox.critical(parent, title, str(error))


def show_info(parent: Optional[QtWidgets.QWidget], title: str, text: str) -> None:
    QtWidgets.QMessageBox.information(parent, title, text)


def ask(parent: Optional[QtWidgets.QWidget], title: str, text: str) -> bool:
    buttons = QtWidgets.QMessageBox.StandardButton
    answer = QtWidgets.QMessageBox.question(parent, title, text, buttons.Yes | buttons.No,
                                            buttons.No)
    return answer == buttons.Yes


def hbox(*widgets: Any, margins: int = 0, stretch: bool = False) -> QtWidgets.QHBoxLayout:
    layout = QtWidgets.QHBoxLayout()
    layout.setContentsMargins(margins, margins, margins, margins)
    for w in widgets:
        if isinstance(w, QtWidgets.QLayout):
            layout.addLayout(w)
        elif w is None:
            layout.addStretch(1)
        else:
            layout.addWidget(w)
    if stretch:
        layout.addStretch(1)
    return layout


def vbox(*widgets: Any, margins: int = 0) -> QtWidgets.QVBoxLayout:
    layout = QtWidgets.QVBoxLayout()
    layout.setContentsMargins(margins, margins, margins, margins)
    for w in widgets:
        if isinstance(w, QtWidgets.QLayout):
            layout.addLayout(w)
        elif w is None:
            layout.addStretch(1)
        else:
            layout.addWidget(w)
    return layout


def grid(widgets: Sequence[Optional[QtWidgets.QWidget]], columns: int = 2
         ) -> QtWidgets.QGridLayout:
    """Lay widgets out in rows of ``columns`` (keeps button groups narrow)."""
    layout = QtWidgets.QGridLayout()
    layout.setContentsMargins(0, 0, 0, 0)
    for index, widget in enumerate(w for w in widgets if w is not None):
        layout.addWidget(widget, index // columns, index % columns)
    return layout


def compact(combo: QtWidgets.QComboBox, characters: int = 14) -> QtWidgets.QComboBox:
    """Stop long entries (file names) from dictating the window width."""
    combo.setSizeAdjustPolicy(
        QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    combo.setMinimumContentsLength(characters)
    return combo


def button(text: str, slot: Optional[Callable[..., Any]] = None, tooltip: str = "",
           primary: bool = False) -> QtWidgets.QPushButton:
    b = QtWidgets.QPushButton(text)
    if slot is not None:
        b.clicked.connect(lambda _checked=False: slot())
    if tooltip:
        b.setToolTip(tooltip)
    if primary:
        b.setProperty("primary", True)
    return b


def heading(text: str) -> QtWidgets.QLabel:
    label = QtWidgets.QLabel(text)
    label.setProperty("heading", True)
    return label


def hint(text: str) -> QtWidgets.QLabel:
    label = QtWidgets.QLabel(text)
    label.setWordWrap(True)
    label.setProperty("hint", True)
    return label


def scrollable(widget: QtWidgets.QWidget, min_width: int = 0) -> QtWidgets.QScrollArea:
    area = QtWidgets.QScrollArea()
    area.setWidgetResizable(True)
    area.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
    area.setWidget(widget)
    if min_width:
        area.setMinimumWidth(min_width)
    return area


def container(layout: QtWidgets.QLayout) -> QtWidgets.QWidget:
    widget = QtWidgets.QWidget()
    widget.setLayout(layout)
    return widget


def set_combo_items(combo: QtWidgets.QComboBox, items: Sequence[tuple[Any, str]],
                    current: Any = None) -> None:
    """Replace the items of a combo box without emitting change signals."""
    blocker = QtCore.QSignalBlocker(combo)
    compact(combo)
    combo.clear()
    for index, (value, text) in enumerate(items):
        combo.addItem(text, value)
        combo.setItemData(index, text, Qt.ItemDataRole.ToolTipRole)
    index = combo.findData(current) if current is not None else -1
    combo.setCurrentIndex(index if index >= 0 else (0 if items else -1))
    del blocker


# --------------------------------------------------------------------- help
class MathLabel(QtWidgets.QLabel):
    """Displays one or several mathtext formulas as typeset images."""

    def __init__(self, tex: str = "", fontsize: float = 11.0) -> None:
        super().__init__()
        self._fontsize = fontsize
        self.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.set_tex(tex)

    def set_tex(self, tex: str) -> None:
        if not tex:
            self.clear()
            return
        try:
            data = render_math_png(tex, self._fontsize,
                                   int(110 * max(1.0, self.devicePixelRatioF())))
            pixmap = QtGui.QPixmap()
            pixmap.loadFromData(data)
            pixmap.setDevicePixelRatio(max(1.0, self.devicePixelRatioF()))
            self.setPixmap(pixmap)
        except Exception:        # malformed mathtext: show the source instead
            self.setText(tex)


class HelpPopup(QtWidgets.QFrame):
    """Small popover with structured help text and a typeset formula."""

    def __init__(self, topic: HelpTopic, parent: Optional[QtWidgets.QWidget] = None) -> None:
        super().__init__(parent, Qt.WindowType.Popup)
        self.setObjectName("helpPopup")
        self.setFrameShape(QtWidgets.QFrame.Shape.StyledPanel)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        title = QtWidgets.QLabel(topic.title)
        title.setProperty("heading", True)
        layout.addWidget(title)
        if topic.formula:
            layout.addWidget(MathLabel(topic.formula, 12.0))
        parts = []
        for head, body in topic.sections():
            parts.append(f"<p><b>{head}</b><br>{body}</p>")
        text = QtWidgets.QLabel("".join(parts))
        text.setWordWrap(True)
        text.setTextFormat(Qt.TextFormat.RichText)
        text.setMinimumWidth(420)
        text.setMaximumWidth(520)
        layout.addWidget(text)


class HelpButton(QtWidgets.QToolButton):
    """Unobtrusive question-mark button; hover shows a summary, click the details."""

    def __init__(self, topic: HelpTopic | str, title: str = "") -> None:
        super().__init__()
        if isinstance(topic, str):
            topic = HelpTopic(title or "Hilfe", topic)
        self.topic = topic
        self.setText("?")
        self.setObjectName("helpButton")
        self.setAutoRaise(True)
        self.setCursor(Qt.CursorShape.WhatsThisCursor)
        self.setFixedSize(18, 18)
        self.setToolTip(f"<b>{topic.title}</b><br>{topic.what}")
        self.setAccessibleName(f"Hilfe: {topic.title}")
        self.clicked.connect(self.show_popup)

    def set_topic(self, topic: HelpTopic) -> None:
        self.topic = topic
        self.setToolTip(f"<b>{topic.title}</b><br>{topic.what}")

    def show_popup(self) -> None:
        popup = HelpPopup(self.topic, self)
        popup.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        popup.adjustSize()
        position = self.mapToGlobal(QtCore.QPoint(0, self.height() + 2))
        screen = self.screen().availableGeometry() if self.screen() else None
        if screen is not None:
            position.setX(max(screen.left(), min(position.x(), screen.right() - popup.width())))
            if position.y() + popup.height() > screen.bottom():
                position.setY(max(screen.top(), position.y() - popup.height() - self.height()))
        popup.move(position)
        popup.show()


def with_help(widget: QtWidgets.QWidget, topic: HelpTopic | str, title: str = ""
              ) -> QtWidgets.QWidget:
    return container(hbox(widget, HelpButton(topic, title), stretch=False))


# -------------------------------------------------------------------- forms
class ColorButton(QtWidgets.QPushButton):
    changed = Signal()

    def __init__(self, placeholder: str = "") -> None:
        super().__init__()
        self._color = ""
        self._placeholder = placeholder or "Standard"
        self.clicked.connect(self._choose)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(lambda _pos: self._reset())
        self.setToolTip("Klicken: Farbe wählen. Rechtsklick: zurücksetzen.")
        self._update()

    def color(self) -> str:
        return self._color

    def set_color(self, color: str) -> None:
        self._color = color or ""
        self._update()

    def _update(self) -> None:
        if self._color:
            self.setText(self._color)
            self.setStyleSheet(f"QPushButton {{ border-left: 18px solid {self._color}; "
                               "text-align: left; padding-left: 6px; }")
        else:
            self.setText(self._placeholder)
            self.setStyleSheet("")

    def _choose(self) -> None:
        start = QtGui.QColor(self._color) if self._color else QtGui.QColor("#0072B2")
        color = QtWidgets.QColorDialog.getColor(start, self, "Farbe wählen")
        if color.isValid():
            self.set_color(color.name())
            self.changed.emit()

    def _reset(self) -> None:
        if self._color:
            self.set_color("")
            self.changed.emit()


class OptionalFloatEdit(QtWidgets.QLineEdit):
    """Number field that may stay empty ("automatisch"). Accepts , and . """

    def __init__(self, placeholder: str = "automatisch") -> None:
        super().__init__()
        self.setPlaceholderText(placeholder or "automatisch")
        self.setClearButtonEnabled(True)

    def value(self) -> Optional[float]:
        text = self.text().strip().replace(",", ".")
        if not text:
            return None
        try:
            return float(text)
        except ValueError:
            return None

    def set_value(self, value: Optional[float]) -> None:
        self.setText("" if value is None else f"{value:g}".replace(".", ","))


class Form(QtWidgets.QWidget):
    """A form generated from ``Field`` specifications.

    ``changed`` is emitted (debounced) with the key of the edited field.
    Advanced fields are hidden until the "Erweiterte Optionen" box is ticked.
    """

    changed = Signal(str)

    def __init__(self, fields: Sequence[Field], sections_as_tabs: bool = False,
                 debounce_ms: int = 120) -> None:
        super().__init__()
        self.fields = list(fields)
        self._editors: dict[str, QtWidgets.QWidget] = {}
        self._rows: dict[str, tuple[QtWidgets.QWidget, QtWidgets.QWidget]] = {}
        self._pending: set[str] = set()
        self._loading = False
        self._timer = QtCore.QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(debounce_ms)
        self._timer.timeout.connect(self._flush)
        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        sections = by_section(self.fields)
        tabs = QtWidgets.QTabWidget() if sections_as_tabs and len(sections) > 1 else None
        for name, members in sections.items():
            form = QtWidgets.QFormLayout()
            form.setFieldGrowthPolicy(
                QtWidgets.QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
            form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)
            for f in members:
                editor = self._make_editor(f)
                self._editors[f.key] = editor
                label = QtWidgets.QLabel("" if f.kind == "bool" else f.label + ":")
                field_widget: QtWidgets.QWidget = editor
                if f.help:
                    field_widget = container(hbox(editor, HelpButton(f.help, f.label)))
                form.addRow(label, field_widget)
                self._rows[f.key] = (label, field_widget)
            page = container(form)
            if tabs is not None:
                tabs.addTab(scrollable(page), name or "Allgemein")
            elif name:
                box = QtWidgets.QGroupBox(name)
                box.setLayout(form)
                outer.addWidget(box)
                self._section_box = box
            else:
                outer.addWidget(page)
        if tabs is not None:
            outer.addWidget(tabs)
        self._advanced = None
        if any(f.advanced for f in self.fields):
            self._advanced = QtWidgets.QCheckBox("Erweiterte Optionen anzeigen")
            self._advanced.toggled.connect(self._apply_advanced)
            outer.addWidget(self._advanced)
        self._apply_advanced(False)
        self.set_values({f.key: f.default for f in self.fields})

    def _make_editor(self, f: Field) -> QtWidgets.QWidget:
        emit = lambda *_args, key=f.key: self._edited(key)   # noqa: E731
        if f.kind == "float":
            w = QtWidgets.QDoubleSpinBox()
            w.setDecimals(f.decimals)
            w.setRange(f.minimum, f.maximum)
            w.setSingleStep(f.step)
            w.setSuffix(f.suffix)
            w.setKeyboardTracking(False)
            w.valueChanged.connect(emit)
        elif f.kind == "int":
            w = QtWidgets.QSpinBox()
            w.setRange(int(max(f.minimum, -2 ** 31)), int(min(f.maximum, 2 ** 31 - 1)))
            w.setSingleStep(int(f.step))
            w.setSuffix(f.suffix)
            w.setKeyboardTracking(False)
            w.valueChanged.connect(emit)
        elif f.kind == "bool":
            w = QtWidgets.QCheckBox(f.label)
            w.toggled.connect(emit)
        elif f.kind == "choice":
            w = QtWidgets.QComboBox()
            for value, text in f.choices:
                w.addItem(text, value)
            w.currentIndexChanged.connect(emit)
        elif f.kind == "color":
            w = ColorButton(f.placeholder)
            w.changed.connect(emit)
        elif f.kind == "optfloat":
            w = OptionalFloatEdit(f.placeholder)
            w.editingFinished.connect(emit)
        else:
            w = QtWidgets.QLineEdit()
            w.setPlaceholderText(f.placeholder)
            w.editingFinished.connect(emit)
        return w

    def _apply_advanced(self, show: bool) -> None:
        for f in self.fields:
            if f.advanced:
                label, widget = self._rows[f.key]
                label.setVisible(show)
                widget.setVisible(show)

    def _edited(self, key: str) -> None:
        if self._loading:
            return
        self._pending.add(key)
        self._timer.start()

    def _flush(self) -> None:
        pending, self._pending = self._pending, set()
        for key in pending:
            self.changed.emit(key)

    def value(self, key: str) -> Any:
        f = next(x for x in self.fields if x.key == key)
        w = self._editors[key]
        if f.kind in ("float", "int"):
            return w.value()
        if f.kind == "bool":
            return w.isChecked()
        if f.kind == "choice":
            return w.currentData()
        if f.kind == "color":
            return w.color()
        if f.kind == "optfloat":
            return w.value()
        return w.text()

    def values(self) -> dict[str, Any]:
        return {f.key: self.value(f.key) for f in self.fields}

    def set_values(self, values: dict[str, Any]) -> None:
        """Load values without emitting ``changed``."""
        self._loading = True
        try:
            for f in self.fields:
                if f.key not in values:
                    continue
                value = coerce(f, values[f.key])
                w = self._editors[f.key]
                if f.kind in ("float", "int"):
                    w.setValue(value)
                elif f.kind == "bool":
                    w.setChecked(bool(value))
                elif f.kind == "choice":
                    index = w.findData(value)
                    w.setCurrentIndex(index if index >= 0 else 0)
                elif f.kind == "color":
                    w.set_color(value)
                elif f.kind == "optfloat":
                    w.set_value(value)
                else:
                    w.setText(value)
        finally:
            self._loading = False

    def set_enabled(self, key: str, enabled: bool) -> None:
        self._editors[key].setEnabled(enabled)


# --------------------------------------------------------------------- plot
SCREEN_DPI = 96.0


def new_figure() -> Figure:
    """Figure for on-screen canvases.

    The resolution is fixed so that font sizes in points match the rest of
    the interface, whatever a local ``matplotlibrc`` sets as ``figure.dpi``
    (Matplotlib multiplies by the device pixel ratio itself).
    """
    return Figure(dpi=SCREEN_DPI, layout="constrained")


def open_figure_window(parent: QtWidgets.QWidget, title: str,
                       draw: Callable[[Figure], None]) -> QtWidgets.QWidget:
    """Show a snapshot of a custom-drawn figure in its own resizable window."""
    window = QtWidgets.QWidget(parent.window(), Qt.WindowType.Window)
    window.setWindowTitle(title)
    window.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    figure = new_figure()
    canvas = FigureCanvas(figure)
    layout = QtWidgets.QVBoxLayout(window)
    layout.setContentsMargins(6, 6, 6, 6)
    layout.addWidget(NavBar(canvas, window))
    layout.addWidget(canvas, 1)
    draw(figure)
    window.resize(1100, 700)
    window.show()
    canvas.draw_idle()
    return window


def _standard_icon(name: str) -> "QtGui.QIcon":
    """Matplotlib's own toolbar icon, loaded unmodified from its image files.

    ``NavigationToolbar2QT`` recolours its icons according to the desktop
    palette, which made them white on white under a dark Windows theme. The
    original dark images are used here regardless of the theme.
    """
    import os

    import matplotlib

    folder = os.path.join(matplotlib.get_data_path(), "images")
    icon = QtGui.QIcon()
    for suffix in (".png", "_large.png"):
        path = os.path.join(folder, name + suffix)
        if os.path.exists(path):
            icon.addFile(path)
    return icon


def clear_figure(figure: Figure) -> None:
    """Empty a figure and return to automatic margins.

    Margins set by hand in Matplotlib's dialog apply until the diagram is
    rebuilt; a rebuilt diagram may have different axes and needs fresh ones.
    """
    figure.clear()
    if figure.get_layout_engine() is None:
        figure.set_layout_engine("constrained")


class NavBar(QtWidgets.QWidget):
    """The standard Matplotlib tools (home, back, forward, pan, zoom, save).

    The buttons carry Matplotlib's usual icons and drive a hidden
    ``NavigationToolbar2QT``; they are ordinary tool buttons so that their
    appearance does not depend on the desktop theme. Pages add their own
    labelled buttons with ``add_button``.
    """

    def __init__(self, canvas, parent: Optional[QtWidgets.QWidget] = None) -> None:
        super().__init__(parent)
        self._toolbar = NavigationToolbar(canvas, self)
        self._toolbar.hide()
        self.layout_ = QtWidgets.QHBoxLayout(self)
        self.layout_.setContentsMargins(0, 0, 0, 0)
        self.layout_.setSpacing(4)
        self.home_button = self._add(
            "", "Ursprüngliche Ansicht wiederherstellen", lambda: self._toolbar.home(),
            icon="home")
        self.back_button = self._add(
            "", "Vorherige Ansicht", lambda: self._toolbar.back(), icon="back")
        self.forward_button = self._add(
            "", "Nächste Ansicht", lambda: self._toolbar.forward(), icon="forward")
        self.pan_button = self._add(
            "", "Verschieben: einschalten, dann mit gedrückter linker Maustaste den "
            "Ausschnitt verschieben (rechte Maustaste: stauchen/strecken)", self._pan,
            checkable=True, icon="move")
        self.zoom_button = self._add(
            "", "Zoom: einschalten, dann ein Rechteck aufziehen, um hineinzuzoomen. "
            "Alternativ: Strg + Mausrad", self._zoom, checkable=True, icon="zoom_to_rect")
        self.subplots_button = self._add(
            "", "Ränder und Abstände des Diagramms einstellen (schaltet die automatische "
            "Randanpassung für dieses Diagramm ab)", self._configure_subplots, icon="subplots")
        self.edit_button = self._add(
            "", "Achsen, Kurven und Beschriftung bearbeiten (gilt, bis das Diagramm neu "
            "gezeichnet wird)", lambda: self._toolbar.edit_parameters(),
            icon="qt4_editor_options")
        self.save_button = self._add(
            "", "Diagramm als Bilddatei speichern", lambda: self._toolbar.save_figure(),
            icon="filesave")
        self.layout_.addStretch(1)

    def _add(self, text: str, tooltip: str, slot, checkable: bool = False,
             icon: str = "") -> QtWidgets.QToolButton:
        b = QtWidgets.QToolButton()
        if icon:
            b.setIcon(_standard_icon(icon))
            b.setIconSize(QtCore.QSize(22, 22))
            b.setAccessibleName(tooltip.split(":")[0])
            b.setProperty("plotIcon", icon)
        else:
            b.setText(text)
        b.setToolTip(tooltip)
        b.setCheckable(checkable)
        b.setProperty("plotTool", True)
        b.clicked.connect(lambda _checked=False: slot())
        # keep the trailing stretch last
        position = self.layout_.count() - 1 if self.layout_.count() and \
            self.layout_.itemAt(self.layout_.count() - 1).spacerItem() is not None \
            else self.layout_.count()
        self.layout_.insertWidget(position, b)
        return b

    def _configure_subplots(self):
        """Open Matplotlib's margin dialog.

        The figures use the "constrained" layout engine, under which the
        dialog's sliders have no effect. The engine is therefore switched
        off for this figure, keeping the margins it has produced so far as
        the starting values.
        """
        figure = self._toolbar.canvas.figure
        if figure.get_layout_engine() is not None and figure.get_axes():
            figure.canvas.draw()
            boxes = [ax.get_position() for ax in figure.get_axes()
                     if ax.get_subplotspec() is not None]
            figure.set_layout_engine(None)
            if boxes:
                figure.subplots_adjust(left=min(b.x0 for b in boxes),
                                       right=max(b.x1 for b in boxes),
                                       bottom=min(b.y0 for b in boxes),
                                       top=max(b.y1 for b in boxes))
        return self._toolbar.configure_subplots()

    def add_button(self, text: str, tooltip: str, slot) -> QtWidgets.QToolButton:
        return self._add(text, tooltip, slot)

    @property
    def mode(self) -> str:
        """Non-empty while pan or zoom is active."""
        return str(self._toolbar.mode or "")

    def _sync(self) -> None:
        mode = self.mode.lower()
        self.pan_button.setChecked("pan" in mode)
        self.zoom_button.setChecked("zoom" in mode and "pan" not in mode)

    def _pan(self) -> None:
        self._toolbar.pan()
        self._sync()

    def _zoom(self) -> None:
        self._toolbar.zoom()
        self._sync()

    def leave_mode(self) -> None:
        mode = self.mode.lower()
        if "pan" in mode:
            self._toolbar.pan()
        elif "zoom" in mode:
            self._toolbar.zoom()
        self._sync()

    def reset_history(self) -> None:
        """Forget earlier views after the figure has been redrawn from scratch."""
        self._toolbar.update()


class PlotWidget(QtWidgets.QWidget):
    """Interactive Matplotlib canvas rendering ``core.plotting`` curves.

    * style-only changes re-render the figure but never recompute data
    * identical structure + new data: existing line objects are updated
    * Ctrl + mouse wheel zooms; a click on a legend entry toggles the curve
    * "Daten exportieren" writes the plotted numbers, "Eigenes Fenster"
      opens a second view that follows this one
    * range selection / point picking are switched on by the owning page
      (``set_mode``) where they have a meaning
    """

    range_selected = Signal(float, float)
    point_clicked = Signal(float, float)
    curve_toggled = Signal(str, bool)

    def __init__(self, toolbar: bool = True, min_height: int = 260,
                 detachable: bool = True, title: str = "Diagramm") -> None:
        super().__init__()
        self.title = title
        self.placeholder = "Keine Daten"
        self.figure = new_figure()
        self.canvas = FigureCanvas(self.figure)
        self.canvas.setMinimumHeight(min_height)
        self.canvas.setMinimumWidth(200)
        self.canvas.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.toolbar = NavBar(self.canvas, self) if toolbar else None
        self._curves: list[Curve] = []
        self._style: dict[str, Any] = {}
        self._annotations: list[Annotation] = []
        self._result = None
        self._structure: Optional[tuple] = None
        self._span: Optional[SpanSelector] = None
        self._legend_map: dict[Any, str] = {}
        self._windows: list[tuple[QtWidgets.QWidget, "PlotWidget"]] = []
        self._mode = ""            # "", "span", "pick" - set by the owning page
        self._timer = QtCore.QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(25)
        self._timer.timeout.connect(self._render)
        self.coordinates = QtWidgets.QLabel("")
        self.coordinates.setProperty("hint", True)
        # Takes whatever room is left and never widens the page.
        self.coordinates.setMinimumWidth(0)
        self.coordinates.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored,
                                       QtWidgets.QSizePolicy.Policy.Preferred)
        self.coordinates.setAlignment(Qt.AlignmentFlag.AlignRight
                                      | Qt.AlignmentFlag.AlignVCenter)
        bar = QtWidgets.QHBoxLayout()
        bar.setContentsMargins(0, 0, 0, 0)
        if self.toolbar is not None:
            self.toolbar.add_button(
                "Daten …", "Daten exportieren: die im Diagramm gezeigten Zahlenwerte als CSV/TXT "
                "speichern, z. B. zum Zeichnen in einem eigenen Skript", self.export_data)
            if detachable:
                self.toolbar.add_button(
                    "Fenster", "Eigenes Fenster: dieses Diagramm zusätzlich in einem eigenen, frei "
                    "vergrößerbaren Fenster zeigen; es folgt Änderungen automatisch",
                    self.open_window)
            bar.addWidget(self.toolbar)
        bar.addWidget(self.coordinates, 1)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(bar)
        layout.addWidget(self.canvas, 1)
        self.canvas.mpl_connect("motion_notify_event", self._on_move)
        self.canvas.mpl_connect("button_press_event", self._on_click)
        self.canvas.mpl_connect("scroll_event", self._on_scroll)
        self.canvas.mpl_connect("pick_event", self._on_pick)

    # ------------------------------------------------------------- content
    def set_content(self, curves: Sequence[Curve], style: Optional[dict[str, Any]] = None,
                    annotations: Sequence[Annotation] = (), immediate: bool = False) -> None:
        self._curves = list(curves)
        self._style = dict(style or {})
        self._annotations = list(annotations)
        if immediate:
            self._render()
        else:
            self._timer.start()
        for entry in list(self._windows):       # detached views follow this one
            try:
                entry[1].set_content(curves, style, annotations)
            except RuntimeError:                # window was closed and deleted
                self._windows.remove(entry)

    # ------------------------------------------------------ export / windows
    def curve_labels(self) -> list[str]:
        from ..core.plotting import clean_style, curve_label
        template = clean_style(self._style)["label_template"]
        by_key = {c.key: c for c in self._curves}
        labels = []
        for c in self._curves:
            owner = by_key.get(c.parent, c) if c.role != "data" else c
            labels.append(curve_label(owner, template))
        return labels

    def export_data(self) -> None:
        from ..core.export import export_curves
        shown = [(c, label) for c, label in zip(self._curves, self.curve_labels())
                 if c.style.visible]
        if not shown:
            show_error(self, "Daten exportieren", "Das Diagramm enthält keine Daten.")
            return
        filters = {"CSV für Skripte – Komma, Dezimalpunkt (*.csv)": (",", "."),
                   "Text – Tabulator, Dezimalpunkt (*.txt)": ("\t", "."),
                   "CSV für Excel – Semikolon, Dezimalkomma (*.csv)": (";", ",")}
        path, chosen = QtWidgets.QFileDialog.getSaveFileName(
            self, "Daten des Diagramms speichern", "Diagrammdaten.csv", ";;".join(filters))
        if not path:
            return
        delimiter, decimal = filters.get(chosen, (",", "."))
        try:
            export_curves(path, [c for c, _ in shown], [label for _, label in shown],
                          delimiter, decimal, self.title)
        except (ValueError, OSError) as exc:
            show_error(self, "Daten exportieren", exc)

    def open_window(self) -> None:
        window = QtWidgets.QWidget(self.window(), Qt.WindowType.Window)
        window.setWindowTitle(self.title)
        window.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        view = PlotWidget(detachable=False, title=self.title)
        layout = QtWidgets.QVBoxLayout(window)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.addWidget(view)
        window.resize(1000, 620)
        view.set_content(self._curves, self._style, self._annotations)
        self._windows.append((window, view))
        window.show()

    def _structure_key(self) -> tuple:
        return (tuple((c.key, c.role, c.parent, c.style.visible, c.sigma is not None,
                       tuple(sorted(c.style.to_dict().items())), tuple(sorted(c.meta.items())),
                       c.unit, c.quantity, c.x_unit) for c in self._curves),
                tuple(sorted((k, str(v)) for k, v in self._style.items())),
                tuple(tuple(sorted(a.to_dict().items())) for a in self._annotations))

    def _render(self) -> None:
        structure = self._structure_key()
        simple = all(c.role in ("data", "fit", "component", "baseline") and not c.style.band
                     and not c.style.errorbars and c.style.scale == 1 and c.style.offset == 0
                     for c in self._curves) and self._style.get("layout", "overlay") == "overlay"
        if (self._result is not None and structure == self._structure and simple
                and not self._style.get("invalid_gaps") is False):
            # Fast path: same lines, new numbers -> update artists in place.
            for c in self._curves:
                line = self._result.lines.get(c.key)
                if line is not None:
                    line.set_data(c.x, c.y)
            for ax in self._result.axes:
                ax.relim()
                ax.autoscale_view()
            self.canvas.draw_idle()
            return
        try:
            if not any(c.style.visible for c in self._curves):
                clear_figure(self.figure)
                self.figure.text(0.5, 0.5, self.placeholder, ha="center", va="center",
                                 color="#6b737d", fontsize=10, wrap=True)
                self._result = None
            else:
                self._result = render(self.figure, self._curves, self._style,
                                      self._annotations)
        except Exception as exc:       # a broken style must not take the GUI down
            clear_figure(self.figure)
            self.figure.text(0.5, 0.5, f"Darstellung nicht möglich:\n{exc}", ha="center",
                             va="center", wrap=True)
            self._result = None
        self._structure = structure
        self._span = None
        self._map_legend()
        self._apply_mode()
        if self.toolbar is not None:
            self.toolbar.reset_history()
        self.canvas.draw_idle()

    def _map_legend(self) -> None:
        self._legend_map = {}
        if self._result is None:
            return
        for ax in self._result.axes:
            legend = ax.get_legend()
            if legend is None:
                continue
            handles = legend.get_lines()
            keys = [key for key, line in self._result.lines.items()
                    if line.axes is ax and not line.get_label().startswith("_")
                    and line.get_label() not in ("", "None")]
            for handle, key in zip(handles, keys):
                handle.set_picker(6)
                self._legend_map[handle] = key

    def autoscale(self) -> None:
        if self._result is None:
            return
        for ax in self._result.axes:
            ax.relim()
            ax.autoscale(True)
        self.canvas.draw_idle()

    def axes(self):
        return self._result.axes[0] if self._result and self._result.axes else None

    # --------------------------------------------------------- interaction
    def set_mode(self, mode: str) -> None:
        """Page-controlled interaction: "span" (select a range), "pick"
        (report the next click) or "" (none)."""
        self._mode = mode
        if mode and self.toolbar is not None:
            self.toolbar.leave_mode()
        self._apply_mode()

    def _apply_mode(self) -> None:
        ax = self.axes()
        if self._span is not None:
            self._span.set_active(False)
            self._span = None
        if ax is not None and self._mode == "span":
            self._span = SpanSelector(
                ax, lambda lo, hi: self.range_selected.emit(float(lo), float(hi)),
                "horizontal", useblit=False, interactive=True,
                props={"facecolor": "#0072B2", "alpha": 0.15})
        self.canvas.draw_idle()

    def show_span(self, lo: float, hi: float) -> None:
        if self._span is not None:
            self._span.extents = (lo, hi)

    def _busy(self) -> bool:
        return bool(self.toolbar is not None and self.toolbar.mode)

    def _on_move(self, event) -> None:
        if event.inaxes is None or event.xdata is None:
            self.coordinates.setText("")
            return
        self.coordinates.setText(f"x = {event.xdata:.2f}   y = {event.ydata:.5g}"
                                 .replace(".", ","))

    def _on_click(self, event) -> None:
        if event.inaxes is None or event.xdata is None or self._busy() or event.button != 1:
            return
        if self._mode == "pick":
            self.point_clicked.emit(float(event.xdata), float(event.ydata))

    def _on_scroll(self, event) -> None:
        """Ctrl + wheel zooms x, Ctrl + Shift + wheel zooms both axes.

        The plain wheel is left alone so that scrolling a page never changes
        the axis limits by accident.
        """
        key = event.key or ""
        if event.inaxes is None or event.xdata is None or "control" not in key:
            return
        factor = 0.8 if event.button == "up" else 1.25
        ax = event.inaxes
        lo, hi = ax.get_xlim()
        ax.set_xlim(event.xdata - (event.xdata - lo) * factor,
                    event.xdata + (hi - event.xdata) * factor)
        if "shift" in key:
            lo, hi = ax.get_ylim()
            ax.set_ylim(event.ydata - (event.ydata - lo) * factor,
                        event.ydata + (hi - event.ydata) * factor)
        self.canvas.draw_idle()

    def _on_pick(self, event) -> None:
        key = self._legend_map.get(event.artist)
        if key is None or self._result is None:
            return
        line = self._result.lines[key]
        visible = not line.get_visible()
        line.set_visible(visible)
        event.artist.set_alpha(1.0 if visible else 0.25)
        self.canvas.draw_idle()
        self.curve_toggled.emit(key, visible)
