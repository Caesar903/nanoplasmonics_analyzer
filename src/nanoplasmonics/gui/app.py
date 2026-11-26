"""Application entry point."""
from __future__ import annotations

import sys
import traceback

# The interface uses one fixed light theme. Diagrams are drawn on white (as they
# are exported), so following a dark Windows theme would mix dark panels with
# white canvases and make texts unreadable.
PALETTE = {
    "Window": "#f6f7f9", "WindowText": "#1b1f24", "Base": "#ffffff",
    "AlternateBase": "#f1f3f6", "Text": "#1b1f24", "Button": "#eceef1",
    "ButtonText": "#1b1f24", "BrightText": "#ffffff", "Highlight": "#0072B2",
    "HighlightedText": "#ffffff", "ToolTipBase": "#fffef7", "ToolTipText": "#1b1f24",
    "PlaceholderText": "#7b838d", "Link": "#005f95", "Light": "#ffffff",
    "Midlight": "#e4e7eb", "Mid": "#b9bfc7", "Dark": "#8b929b", "Shadow": "#5a6069",
}
DISABLED = {"WindowText": "#8b929b", "Text": "#8b929b", "ButtonText": "#8b929b"}

STYLE_SHEET = """
QWidget { font-size: 10pt; color: #1b1f24; }
QWidget:disabled { color: #8b929b; }
QLabel[heading="true"] { font-size: 13pt; font-weight: 600; padding: 2px 0 4px 0; }
QLabel[hint="true"] { color: #4d5661; }
QListWidget#navigation { background: #e9ecf0; border: none; border-right: 1px solid #cfd4da;
    font-size: 10.5pt; outline: 0; }
QListWidget#navigation::item { padding: 8px 10px; color: #1b1f24;
    border-left: 3px solid transparent; }
QListWidget#navigation::item:hover { background: #f3f5f7; }
QListWidget#navigation::item:selected { background: #ffffff; color: #0b3d66;
    border-left: 3px solid #0072B2; font-weight: 600; }
QPushButton { padding: 4px 10px; }
QPushButton[primary="true"] { background: #0072B2; color: #ffffff; border: 1px solid #005f95;
    border-radius: 3px; padding: 5px 12px; font-weight: 600; }
QPushButton[primary="true"]:hover { background: #0a80c4; }
QPushButton[primary="true"]:disabled { background: #9db8c9; border-color: #9db8c9; }
QToolButton#helpButton { border: 1px solid #7b838d; border-radius: 9px; color: #3a424c;
    font-weight: 600; font-size: 8pt; background: #ffffff; padding: 0; }
QToolButton#helpButton:hover { background: #e3eef6; border-color: #0072B2; color: #0072B2; }
QFrame#helpPopup { background: #fffef7; border: 1px solid #8a8f96; }
QGroupBox { font-weight: 600; border: 1px solid #cfd4da; border-radius: 4px;
    margin-top: 20px; padding: 8px 6px 6px 6px; }
QGroupBox::title { subcontrol-origin: margin; subcontrol-position: top left;
    left: 6px; top: 2px; padding: 0 3px; }
QGroupBox QWidget { font-weight: 400; }
QTableView, QTableWidget { gridline-color: #dfe3e8; }
QHeaderView::section { padding: 4px 6px; }
QToolButton[plotTool="true"] { background: #ffffff; color: #1b1f24;
    border: 1px solid #9aa3ad; border-radius: 3px; padding: 3px 9px; }
QToolButton[plotIcon] { padding: 2px 3px; }
QToolButton[plotTool="true"]:hover { background: #e3eef6; border-color: #0072B2; }
QToolButton[plotTool="true"]:checked { background: #bcdcf0; color: #1b1f24;
    border: 2px solid #0072B2; }
QScrollArea { background: transparent; }
QSplitter::handle { background: #dfe3e8; }
QSplitter::handle:horizontal { width: 4px; }
QSplitter::handle:vertical { height: 4px; }
QStatusBar QLabel { color: #3a424c; padding: 0 6px; }
"""


def apply_light_theme(app, QtCore, QtGui) -> None:
    """Fixed light palette, independent of the Windows light/dark setting."""
    try:    # Qt >= 6.8: also switches native dialogs and the title bar
        app.styleHints().setColorScheme(QtCore.Qt.ColorScheme.Light)
    except (AttributeError, TypeError):
        pass
    palette = QtGui.QPalette()
    roles = QtGui.QPalette.ColorRole
    for name, color in PALETTE.items():
        role = getattr(roles, name, None)
        if role is not None:
            palette.setColor(role, QtGui.QColor(color))
    for name, color in DISABLED.items():
        palette.setColor(QtGui.QPalette.ColorGroup.Disabled, getattr(roles, name),
                         QtGui.QColor(color))
    app.setPalette(palette)


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv if argv is None else argv)
    try:
        from .qt import QtCore, QtGui, QtWidgets
    except ImportError as exc:      # give Windows users an actionable message
        print("PySide6 ist nicht installiert. Bitte „pip install -r requirements.txt“ "
              f"ausführen.\n({exc})", file=sys.stderr)
        return 2
    from .. import APP_NAME, __version__
    from ..core.settings import load_settings
    from .main_window import MainWindow

    QtWidgets.QApplication.setHighDpiScaleFactorRoundingPolicy(
        QtCore.Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QtWidgets.QApplication(argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(__version__)
    app.setOrganizationName("NanoplasmonikAnalyzer")
    app.setStyle("Fusion")
    apply_light_theme(app, QtCore, QtGui)
    app.setStyleSheet(STYLE_SHEET)
    QtCore.QLocale.setDefault(QtCore.QLocale(QtCore.QLocale.Language.German,
                                             QtCore.QLocale.Country.Germany))
    # German texts for Qt's own dialogs (file dialog, colour dialog ...), if installed.
    translator = QtCore.QTranslator(app)
    path = QtCore.QLibraryInfo.path(QtCore.QLibraryInfo.LibraryPath.TranslationsPath)
    if translator.load("qtbase_de", path):
        app.installTranslator(translator)

    window = MainWindow(load_settings())

    def excepthook(kind, value, trace) -> None:
        details = "".join(traceback.format_exception(kind, value, trace))
        sys.stderr.write(details)
        box = QtWidgets.QMessageBox(
            QtWidgets.QMessageBox.Icon.Critical, "Unerwarteter Fehler",
            f"Es ist ein unerwarteter Fehler aufgetreten:\n{value}\n\nDas Programm läuft "
            "weiter. Bitte das Projekt speichern.", QtWidgets.QMessageBox.StandardButton.Ok,
            window)
        box.setDetailedText(details)
        box.exec()

    sys.excepthook = excepthook
    window.show()
    arguments = [a for a in argv[1:] if not a.startswith("-")]
    if arguments:
        from pathlib import Path
        target = Path(arguments[0])
        if target.is_dir():
            QtCore.QTimer.singleShot(0, lambda: window.data_page.import_directory(str(target)))
        elif target.is_file():
            QtCore.QTimer.singleShot(0, lambda: window.open_project(str(target)))
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
