"""Razer Synapse 4-inspired dark QSS theme and dot-grid canvas brush."""

from PySide6.QtGui import QBrush, QColor, QPainter, QPixmap

RAZER_GREEN = "#44D62C"
HYPERSHIFT_CYAN = "#38BDF8"

SYNAPSE_STYLESHEET = """
QMainWindow, QWidget {
    background-color: #111111;
    color: #E8E8E8;
    font-size: 13px;
}
QTabWidget::pane {
    border: 1px solid #242424;
    background-color: #141414;
    border-radius: 4px;
}
QTabBar::tab {
    background-color: transparent;
    color: #9A9A9A;
    padding: 8px 18px;
    margin-right: 4px;
    border: none;
    border-bottom: 2px solid transparent;
    font-weight: 600;
    letter-spacing: 0.4px;
}
QTabBar::tab:hover {
    color: #FFFFFF;
}
QTabBar::tab:selected {
    background-color: #44D62C;
    color: #0B0B0B;
    border-radius: 4px;
}
QPushButton {
    background-color: #202020;
    color: #E8E8E8;
    border: 1px solid #323232;
    border-radius: 4px;
    padding: 6px 14px;
    font-weight: 600;
}
QPushButton:hover {
    border-color: #555555;
    background-color: #282828;
}
QPushButton:pressed {
    background-color: #1A1A1A;
}
QPushButton:disabled {
    color: #666666;
    background-color: #181818;
    border-color: #242424;
}
QPushButton[primary="true"] {
    background-color: #44D62C;
    color: #0A0A0A;
    border: 1px solid #44D62C;
}
QPushButton[primary="true"]:hover {
    background-color: #52E639;
}
QPushButton[primary="true"]:disabled {
    background-color: #1F381B;
    color: #557050;
    border-color: #1F381B;
}
QComboBox, QLineEdit, QSpinBox {
    background-color: #1D1D1D;
    color: #F0F0F0;
    border: 1px solid #333333;
    border-radius: 4px;
    padding: 5px 8px;
}
QComboBox:hover, QLineEdit:hover, QSpinBox:hover {
    border-color: #4D4D4D;
}
QComboBox:focus, QLineEdit:focus, QSpinBox:focus {
    border-color: #44D62C;
}
QComboBox QAbstractItemView {
    background-color: #1D1D1D;
    color: #F0F0F0;
    selection-background-color: #274D21;
    selection-color: #44D62C;
    border: 1px solid #333333;
    outline: 0;
}
QComboBox QAbstractItemView::item {
    background-color: #1D1D1D;
    color: #F0F0F0;
    padding: 5px 8px;
}
QComboBox QAbstractItemView::item:selected, QComboBox QAbstractItemView::item:hover {
    background-color: #274D21;
    color: #44D62C;
}
QListWidget, QScrollArea {
    background-color: #151515;
    border: 1px solid #262626;
    border-radius: 4px;
}
QListWidget::item:selected {
    background-color: #233D1E;
    color: #44D62C;
}
QGroupBox {
    border: 1px solid #282828;
    border-radius: 6px;
    margin-top: 12px;
    padding-top: 10px;
    font-weight: 600;
    color: #CCCCCC;
}
QGroupBox::title {
    subcontrol-origin: margin;
    left: 10px;
    padding: 0 4px;
}
QScrollBar:vertical {
    background: #141414;
    width: 8px;
}
QScrollBar::handle:vertical {
    background: #333333;
    border-radius: 4px;
    min-height: 24px;
}
QScrollBar::handle:vertical:hover {
    background: #44D62C;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0px;
}
"""


def make_dot_grid_brush() -> QBrush:
    """Create a 24x24 dark charcoal dot-grid brush matching Synapse 4's device canvas."""
    tile = QPixmap(24, 24)
    tile.fill(QColor(20, 20, 20))
    painter = QPainter(tile)
    painter.setPen(QColor(46, 46, 46))
    painter.drawPoint(12, 12)
    painter.drawPoint(13, 12)
    painter.end()
    return QBrush(tile)
