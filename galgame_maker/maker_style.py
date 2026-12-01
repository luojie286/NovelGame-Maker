"""Dual Light/Dark LetsGal-inspired studio stylesheets for GalGame Maker."""

from __future__ import annotations

from PySide6.QtWidgets import QWidget

LIGHT_STYLESHEET = """
QMainWindow, QDialog, QWidget {
    background-color: #F7F8FA;
    color: #182230;
    font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif;
    font-size: 13px;
}

QMenuBar {
    background-color: #FFFFFF;
    color: #344054;
    border-bottom: 1px solid #E4E7EC;
    padding: 2px 6px;
}
QMenuBar::item {
    padding: 5px 12px;
    border-radius: 5px;
}
QMenuBar::item:selected {
    background-color: #F2F4F7;
    color: #101828;
}

QMenu {
    background-color: #FFFFFF;
    color: #182230;
    border: 1px solid #D0D5DD;
    padding: 4px;
}
QMenu::item {
    padding: 6px 20px;
    border-radius: 5px;
}
QMenu::item:selected {
    background-color: #FEF3F2;
    color: #B42318;
}

QFrame[studioHeader="true"] {
    background-color: #FFFFFF;
    border-bottom: 1px solid #E4E7EC;
}

QTabWidget::pane {
    border: 1px solid #E4E7EC;
    background-color: #FFFFFF;
    border-radius: 8px;
}
QTabBar::tab {
    background-color: #F2F4F7;
    color: #475467;
    padding: 7px 16px;
    margin-right: 3px;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    border: 1px solid #E4E7EC;
    border-bottom: none;
}
QTabBar::tab:selected {
    background-color: #FFFFFF;
    color: #D92D20;
    font-weight: bold;
    border-color: #D0D5DD;
}
QTabBar::tab:hover:!selected {
    background-color: #EAECF0;
    color: #1D2939;
}

QPushButton {
    background-color: #FFFFFF;
    color: #344054;
    border: 1px solid #D0D5DD;
    border-radius: 6px;
    padding: 6px 12px;
    min-height: 22px;
}
QPushButton:hover {
    background-color: #F9FAFB;
    border-color: #98A2B3;
    color: #101828;
}
QPushButton:pressed {
    background-color: #F2F4F7;
}
QPushButton:disabled {
    background-color: #F2F4F7;
    color: #98A2B3;
    border-color: #E4E7EC;
}

QPushButton[primaryCta="true"] {
    background-color: #D92D20;
    border-color: #D92D20;
    color: #FFFFFF;
    font-weight: bold;
    padding: 7px 16px;
}
QPushButton[primaryCta="true"]:hover {
    background-color: #B42318;
    border-color: #B42318;
    color: #FFFFFF;
}
QPushButton[primaryCta="true"]:pressed {
    background-color: #912018;
}

QPushButton[accent="true"] {
    background-color: #EEF4FF;
    border-color: #84ADFF;
    color: #155EEF;
    font-weight: bold;
}
QPushButton[accent="true"]:hover {
    background-color: #E0EAFF;
    border-color: #528BFF;
}

QPushButton[primaryRun="true"] {
    background-color: #D92D20;
    border-color: #D92D20;
    color: #FFFFFF;
    font-weight: bold;
}
QPushButton[primaryRun="true"]:hover {
    background-color: #B42318;
    border-color: #B42318;
}

QPushButton[pill="true"] {
    background-color: #F2F4F7;
    color: #344054;
    border: 1px solid #E4E7EC;
    border-radius: 12px;
    padding: 3px 10px;
    min-height: 18px;
    font-size: 12px;
}
QPushButton[pill="true"]:hover {
    background-color: #FEF3F2;
    border-color: #FDA29B;
    color: #B42318;
}
QPushButton[pill="true"]:checked {
    background-color: #D92D20;
    border-color: #D92D20;
    color: #FFFFFF;
    font-weight: bold;
}

QPushButton[navPill="true"] {
    background-color: transparent;
    color: #475467;
    border: 1px solid transparent;
    border-radius: 7px;
    padding: 5px 13px;
    min-height: 20px;
    font-weight: 500;
}
QPushButton[navPill="true"]:hover {
    background-color: #F2F4F7;
    color: #101828;
}
QPushButton[navPill="true"][active="true"] {
    background-color: #FEF3F2;
    color: #D92D20;
    border: 1px solid #FECDCA;
    font-weight: bold;
}

QPushButton[actionTile="true"] {
    background-color: #FFFFFF;
    color: #1D2939;
    border: 1px solid #E4E7EC;
    border-radius: 10px;
    padding: 12px 14px;
    font-weight: 600;
}
QPushButton[actionTile="true"]:hover {
    background-color: #FEF3F2;
    border-color: #FDA29B;
    color: #B42318;
}

QFrame[studioCard="true"], QFrame[heroCard="true"] {
    background-color: #FFFFFF;
    border: 1px solid #E4E7EC;
    border-radius: 10px;
}
QFrame[wizardCard="true"] {
    background-color: #FFFFFF;
    border: 1px solid #E4E7EC;
    border-radius: 10px;
}
QFrame[wizardCard="true"]:hover {
    border-color: #FDA29B;
}
QFrame[wizardCardSelected="true"] {
    background-color: #FFFBFA;
    border: 2px solid #D92D20;
    border-radius: 10px;
}

QFrame[toolbarSep="true"] {
    background-color: #E4E7EC;
    max-width: 1px;
    margin: 3px 4px;
}

QLineEdit, QTextEdit, QSpinBox, QComboBox {
    background-color: #FFFFFF;
    color: #182230;
    border: 1px solid #D0D5DD;
    border-radius: 6px;
    padding: 5px 9px;
    selection-background-color: #FECDCA;
    selection-color: #101828;
}
QLineEdit:focus, QTextEdit:focus, QSpinBox:focus, QComboBox:focus {
    border-color: #D92D20;
}
QLineEdit[readOnly="true"] {
    background-color: #F2F4F7;
    color: #475467;
}
QComboBox::drop-down {
    border: none;
    width: 22px;
}
QComboBox QAbstractItemView {
    background-color: #FFFFFF;
    color: #182230;
    border: 1px solid #D0D5DD;
    selection-background-color: #FEF3F2;
    selection-color: #B42318;
}

QListWidget, QTreeWidget {
    background-color: #FFFFFF;
    color: #182230;
    border: 1px solid #E4E7EC;
    border-radius: 8px;
    padding: 4px;
    outline: none;
}
QListWidget::item, QTreeWidget::item {
    padding: 6px 8px;
    border-radius: 6px;
}
QListWidget::item:hover, QTreeWidget::item:hover {
    background-color: #F9FAFB;
}
QListWidget::item:selected, QTreeWidget::item:selected {
    background-color: #FEF3F2;
    color: #B42318;
}

QSplitter::handle {
    background-color: #EAECF0;
    width: 4px;
    height: 4px;
}
QSplitter::handle:hover {
    background-color: #D92D20;
}

QLabel {
    background-color: transparent;
}
QLabel[sectionTitle="true"] {
    color: #344054;
    font-weight: bold;
    font-size: 13px;
    padding-top: 2px;
}
QLabel[muted="true"] {
    color: #667085;
    font-size: 12px;
}
QLabel[eyebrow="true"] {
    color: #D92D20;
    font-size: 12px;
    font-weight: bold;
}
QLabel[heroTitle="true"] {
    color: #101828;
    font-size: 22px;
    font-weight: bold;
}
QLabel[pathPreview="true"] {
    color: #155EEF;
    background-color: #F8FAFC;
    border: 1px dashed #D0D5DD;
    border-radius: 6px;
    padding: 8px 10px;
}

QStatusBar {
    background-color: #FFFFFF;
    color: #475467;
    border-top: 1px solid #E4E7EC;
}

QSlider::groove:horizontal {
    height: 6px;
    background: #EAECF0;
    border-radius: 3px;
}
QSlider::handle:horizontal {
    background: #D92D20;
    width: 14px;
    height: 14px;
    margin: -4px 0;
    border-radius: 7px;
}
QSlider::sub-page:horizontal {
    background: #D92D20;
    border-radius: 3px;
}

QScrollBar:vertical, QScrollBar:horizontal {
    background: #F7F8FA;
    width: 10px;
    height: 10px;
    margin: 0;
}
QScrollBar::handle:vertical, QScrollBar::handle:horizontal {
    background: #D0D5DD;
    border-radius: 5px;
    min-height: 24px;
    min-width: 24px;
}
QScrollBar::handle:hover {
    background: #98A2B3;
}
QScrollBar::add-line, QScrollBar::sub-line {
    height: 0;
    width: 0;
}
"""

DARK_STYLESHEET = """
QMainWindow, QDialog, QWidget {
    background-color: #181B22;
    color: #E6EDF7;
    font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif;
    font-size: 13px;
}

QMenuBar {
    background-color: #13161C;
    color: #D8E1EE;
    border-bottom: 1px solid #282F3D;
    padding: 2px 6px;
}
QMenuBar::item {
    padding: 5px 12px;
    border-radius: 4px;
}
QMenuBar::item:selected {
    background-color: #2A3242;
}

QMenu {
    background-color: #202530;
    border: 1px solid #323B4E;
    padding: 4px;
}
QMenu::item {
    padding: 6px 20px;
    border-radius: 4px;
}
QMenu::item:selected {
    background-color: #2F4F6F;
}

QFrame[studioHeader="true"] {
    background-color: #13161C;
    border-bottom: 1px solid #282F3D;
}

QTabWidget::pane {
    border: 1px solid #2A3140;
    background-color: #1B1F28;
    border-radius: 6px;
}
QTabBar::tab {
    background-color: #151820;
    color: #94A3B8;
    padding: 8px 18px;
    margin-right: 2px;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    border: 1px solid #252B38;
    border-bottom: none;
}
QTabBar::tab:selected {
    background-color: #232936;
    color: #F4F7FB;
    font-weight: bold;
    border-color: #3A465C;
}
QTabBar::tab:hover:!selected {
    background-color: #1E232E;
    color: #CBD5E1;
}

QPushButton {
    background-color: #262D3B;
    color: #E6EDF7;
    border: 1px solid #374155;
    border-radius: 6px;
    padding: 6px 12px;
    min-height: 22px;
}
QPushButton:hover {
    background-color: #313B4D;
    border-color: #4EA8DE;
}
QPushButton:pressed {
    background-color: #1F2633;
}
QPushButton:disabled {
    background-color: #1C2029;
    color: #5C677D;
    border-color: #262C38;
}

QPushButton[primaryCta="true"] {
    background-color: #D92D20;
    border-color: #F04438;
    color: #FFFFFF;
    font-weight: bold;
    padding: 7px 16px;
}
QPushButton[primaryCta="true"]:hover {
    background-color: #F04438;
}

QPushButton[accent="true"] {
    background-color: #246894;
    border-color: #4EA8DE;
    color: #FFFFFF;
    font-weight: bold;
}
QPushButton[accent="true"]:hover {
    background-color: #2E7EB0;
}

QPushButton[primaryRun="true"] {
    background-color: #1F7A5C;
    border-color: #34D399;
    color: #FFFFFF;
    font-weight: bold;
}
QPushButton[primaryRun="true"]:hover {
    background-color: #269470;
}

QPushButton[pill="true"] {
    background-color: #1E2533;
    color: #B8D4EE;
    border: 1px solid #324059;
    border-radius: 12px;
    padding: 3px 10px;
    min-height: 18px;
    font-size: 12px;
}
QPushButton[pill="true"]:hover {
    background-color: #2A3850;
    border-color: #4EA8DE;
    color: #FFFFFF;
}
QPushButton[pill="true"]:checked {
    background-color: #2563EB;
    border-color: #60A5FA;
    color: #FFFFFF;
    font-weight: bold;
}

QPushButton[navPill="true"] {
    background-color: transparent;
    color: #94A3B8;
    border: 1px solid transparent;
    border-radius: 7px;
    padding: 5px 13px;
    min-height: 20px;
    font-weight: 500;
}
QPushButton[navPill="true"]:hover {
    background-color: #232936;
    color: #F4F7FB;
}
QPushButton[navPill="true"][active="true"] {
    background-color: #263B52;
    color: #7CC4FA;
    border: 1px solid #3B6D96;
    font-weight: bold;
}

QPushButton[actionTile="true"] {
    background-color: #1E2430;
    color: #E6EDF7;
    border: 1px solid #2D3546;
    border-radius: 10px;
    padding: 12px 14px;
    font-weight: 600;
}
QPushButton[actionTile="true"]:hover {
    background-color: #263042;
    border-color: #4EA8DE;
}

QFrame[studioCard="true"], QFrame[heroCard="true"] {
    background-color: #171B24;
    border: 1px solid #2A3244;
    border-radius: 8px;
}
QFrame[wizardCard="true"] {
    background-color: #171B24;
    border: 1px solid #2A3244;
    border-radius: 10px;
}
QFrame[wizardCard="true"]:hover {
    border-color: #4EA8DE;
}
QFrame[wizardCardSelected="true"] {
    background-color: #1D2534;
    border: 2px solid #F04438;
    border-radius: 10px;
}

QFrame[toolbarSep="true"] {
    background-color: #2D3546;
    max-width: 1px;
    margin: 3px 4px;
}

QLineEdit, QTextEdit, QSpinBox, QComboBox {
    background-color: #12151C;
    color: #E6EDF7;
    border: 1px solid #30384A;
    border-radius: 5px;
    padding: 5px 8px;
    selection-background-color: #2E6F9E;
}
QLineEdit:focus, QTextEdit:focus, QSpinBox:focus, QComboBox:focus {
    border-color: #4EA8DE;
}
QComboBox::drop-down {
    border: none;
    width: 22px;
}
QComboBox QAbstractItemView {
    background-color: #1E232E;
    color: #E6EDF7;
    border: 1px solid #374155;
    selection-background-color: #2A567A;
}

QListWidget, QTreeWidget {
    background-color: #14171F;
    color: #E6EDF7;
    border: 1px solid #2A3140;
    border-radius: 6px;
    padding: 4px;
    outline: none;
}
QListWidget::item, QTreeWidget::item {
    padding: 5px 6px;
    border-radius: 5px;
}
QListWidget::item:hover, QTreeWidget::item:hover {
    background-color: #222836;
}
QListWidget::item:selected, QTreeWidget::item:selected {
    background-color: #274B6B;
    color: #FFFFFF;
}

QSplitter::handle {
    background-color: #242A36;
    width: 4px;
    height: 4px;
}
QSplitter::handle:hover {
    background-color: #4EA8DE;
}

QLabel {
    background-color: transparent;
}
QLabel[sectionTitle="true"] {
    color: #9EC5E6;
    font-weight: bold;
    font-size: 13px;
    padding-top: 2px;
}
QLabel[muted="true"] {
    color: #94A3B8;
    font-size: 12px;
}
QLabel[eyebrow="true"] {
    color: #F97066;
    font-size: 12px;
    font-weight: bold;
}
QLabel[heroTitle="true"] {
    color: #F4F7FB;
    font-size: 22px;
    font-weight: bold;
}
QLabel[pathPreview="true"] {
    color: #7CC4FA;
    background-color: #121620;
    border: 1px dashed #374155;
    border-radius: 6px;
    padding: 8px 10px;
}

QStatusBar {
    background-color: #13161C;
    color: #9FB2C9;
    border-top: 1px solid #282F3D;
}

QSlider::groove:horizontal {
    height: 6px;
    background: #283040;
    border-radius: 3px;
}
QSlider::handle:horizontal {
    background: #4EA8DE;
    width: 14px;
    height: 14px;
    margin: -4px 0;
    border-radius: 7px;
}
QSlider::sub-page:horizontal {
    background: #4EA8DE;
    border-radius: 3px;
}

QScrollBar:vertical, QScrollBar:horizontal {
    background: #14171F;
    width: 10px;
    height: 10px;
    margin: 0;
}
QScrollBar::handle:vertical, QScrollBar::handle:horizontal {
    background: #333C4E;
    border-radius: 5px;
    min-height: 24px;
    min-width: 24px;
}
QScrollBar::handle:hover {
    background: #4A5770;
}
QScrollBar::add-line, QScrollBar::sub-line {
    height: 0;
    width: 0;
}
"""

MAKER_STYLESHEET = DARK_STYLESHEET


def get_studio_stylesheet(theme: str = "light") -> str:
    """Return the light or dark LetsGal-inspired studio stylesheet."""
    return DARK_STYLESHEET if theme == "dark" else LIGHT_STYLESHEET


def repolish(widget: QWidget) -> None:
    """Force Qt to reapply stylesheet rules after a dynamic property changes."""
    style = widget.style()
    if style is not None:
        style.unpolish(widget)
        style.polish(widget)
    widget.update()
