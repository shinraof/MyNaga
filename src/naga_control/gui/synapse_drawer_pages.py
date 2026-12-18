"""Stacked category page widgets for SynapseBindingDrawer."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from naga_control.domain.actions import (
    DEVICE_ACTIONS,
    MACRO_PLAY_MODES,
    MOUSE_BUTTONS,
    SCROLL_DIRECTIONS,
    TEXT_TRAILING_KEYS,
)
from naga_control.gui.key_recorder import KeyRecorder


@dataclass(slots=True)
class DrawerPages:
    page_index: dict[str, int]
    key_edit: QLineEdit
    key_recorder: KeyRecorder
    mouse_box: QComboBox
    scroll_dir_box: QComboBox
    scroll_ticks_spin: QSpinBox
    text_edit: QLineEdit
    text_trailing_box: QComboBox
    device_box: QComboBox
    hypershift_mode: QComboBox
    macro_box: QComboBox
    macro_play_mode: QComboBox
    macro_repeat: QSpinBox
    clutch_x: QSpinBox
    clutch_y: QSpinBox
    launch_edit: QLineEdit


def build_drawer_pages(
    stack: QStackedWidget,
    *,
    on_edit: Callable[..., None],
    on_recorded: Callable[[str, str], None],
) -> DrawerPages:
    page_index: dict[str, int] = {}

    empty = QLabel("No extra parameters required.")
    empty.setStyleSheet("color: #7E8794; font-size: 12px;")
    empty.setAlignment(Qt.AlignmentFlag.AlignTop)
    page_index["passthrough"] = stack.addWidget(empty)
    page_index["disabled"] = page_index["passthrough"]

    kb_page = QWidget()
    kb_layout = QVBoxLayout(kb_page)
    kb_layout.setContentsMargins(0, 0, 0, 0)
    kb_layout.setSpacing(6)
    kb_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
    kb_row = QHBoxLayout()
    key_edit = QLineEdit()
    key_edit.setPlaceholderText("e.g. a, f5, left_ctrl+c")
    key_edit.textEdited.connect(on_edit)
    key_recorder = KeyRecorder()
    key_recorder.recorded.connect(on_recorded)
    kb_row.addWidget(key_edit, 1)
    kb_row.addWidget(key_recorder)
    kb_layout.addWidget(lbl("Key or Shortcut"))
    kb_layout.addLayout(kb_row)
    page_index["keyboard"] = stack.addWidget(kb_page)

    mouse_box = make_combo(sorted(MOUSE_BUTTONS), on_edit)
    device_box = make_combo(sorted(DEVICE_ACTIONS), on_edit)
    hypershift_mode = make_combo(("hold", "toggle"), on_edit)
    for cat, lbl_text, field in (
        ("mouse_button", "Mouse Button", mouse_box),
        ("device", "Device Function", device_box),
        ("hypershift", "Hypershift Mode", hypershift_mode),
    ):
        page_index[cat] = stack.addWidget(make_field_page(lbl_text, field))

    scroll_page = QWidget()
    scroll_form = QFormLayout(scroll_page)
    scroll_form.setContentsMargins(0, 0, 0, 0)
    scroll_dir_box = make_combo(sorted(SCROLL_DIRECTIONS), on_edit)
    scroll_ticks_spin = make_spin(1, 20, 1, on_edit)
    scroll_form.addRow("Direction", scroll_dir_box)
    scroll_form.addRow("Ticks", scroll_ticks_spin)
    page_index["scroll"] = stack.addWidget(scroll_page)

    text_page = QWidget()
    text_form = QFormLayout(text_page)
    text_form.setContentsMargins(0, 0, 0, 0)
    text_edit = QLineEdit()
    text_edit.setMaxLength(500)
    text_edit.setPlaceholderText("Printable ASCII text")
    text_edit.textEdited.connect(on_edit)
    text_trailing_box = make_combo(sorted(TEXT_TRAILING_KEYS), on_edit)
    text_form.addRow("Text (ASCII)", text_edit)
    text_form.addRow("Trailing Key", text_trailing_box)
    page_index["text"] = stack.addWidget(text_page)

    mac_page = QWidget()
    mac_form = QFormLayout(mac_page)
    mac_form.setContentsMargins(0, 0, 0, 0)
    macro_box = make_combo((), on_edit)
    macro_play_mode = make_combo(sorted(MACRO_PLAY_MODES), on_edit)
    macro_repeat = make_spin(1, 1000, 1, on_edit)
    mac_form.addRow("Macro", macro_box)
    mac_form.addRow("Play Mode", macro_play_mode)
    mac_form.addRow("Repeat Count", macro_repeat)
    page_index["macro"] = stack.addWidget(mac_page)

    c_page = QWidget()
    c_form = QFormLayout(c_page)
    c_form.setContentsMargins(0, 0, 0, 0)
    clutch_x = make_spin(100, 50000, 400, on_edit, 50)
    clutch_y = make_spin(100, 50000, 400, on_edit, 50)
    c_form.addRow("Clutch DPI X", clutch_x)
    c_form.addRow("Clutch DPI Y", clutch_y)
    page_index["dpi_clutch"] = stack.addWidget(c_page)

    launch_edit = QLineEdit()
    launch_edit.setPlaceholderText("Command or https:// URL")
    launch_edit.textEdited.connect(on_edit)
    page_index["launch"] = stack.addWidget(make_field_page("Command or URL", launch_edit))

    return DrawerPages(
        page_index=page_index,
        key_edit=key_edit,
        key_recorder=key_recorder,
        mouse_box=mouse_box,
        scroll_dir_box=scroll_dir_box,
        scroll_ticks_spin=scroll_ticks_spin,
        text_edit=text_edit,
        text_trailing_box=text_trailing_box,
        device_box=device_box,
        hypershift_mode=hypershift_mode,
        macro_box=macro_box,
        macro_play_mode=macro_play_mode,
        macro_repeat=macro_repeat,
        clutch_x=clutch_x,
        clutch_y=clutch_y,
        launch_edit=launch_edit,
    )


def make_combo(items: list[str] | tuple[str, ...], on_edit: Callable[..., None]) -> QComboBox:
    box = QComboBox()
    box.addItems(list(items))
    box.currentTextChanged.connect(on_edit)
    return box


def make_spin(lo: int, hi: int, val: int, on_edit: Callable[..., None], step: int = 1) -> QSpinBox:
    spin = QSpinBox()
    spin.setRange(lo, hi)
    spin.setSingleStep(step)
    spin.setValue(val)
    spin.valueChanged.connect(on_edit)
    return spin


def make_field_page(label: str, widget: QWidget) -> QWidget:
    page = QWidget()
    layout = QVBoxLayout(page)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(6)
    layout.setAlignment(Qt.AlignmentFlag.AlignTop)
    layout.addWidget(lbl(label))
    layout.addWidget(widget)
    return page


def lbl(text: str) -> QLabel:
    lbl = QLabel(text)
    lbl.setStyleSheet("color: #9AA2AE; font-size: 11px; font-weight: 600;")
    return lbl
