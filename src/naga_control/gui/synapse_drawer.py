"""Synapse 4-inspired contextual right-hand binding inspector drawer."""

from __future__ import annotations

from typing import cast

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from naga_control.domain.actions import (
    DEVICE_ACTIONS,
    MACRO_PLAY_MODES,
    MOUSE_BUTTONS,
    Action,
    DeviceAction,
    DeviceActionToken,
    DisabledAction,
    DpiClutchAction,
    HypershiftAction,
    HypershiftMode,
    KeyAction,
    KeyComboAction,
    LaunchAction,
    MacroAction,
    MacroPlayMode,
    MouseButtonAction,
    TurboMode,
)
from naga_control.domain.errors import ConfigValidationError
from naga_control.gui.actions_view import control_display_name, format_action_detail, parse_action
from naga_control.gui.key_recorder import KeyRecorder

_CATEGORIES: tuple[tuple[str, str], ...] = (
    ("passthrough", "Default (Passthrough)"),
    ("disabled", "Disable"),
    ("keyboard", "Keyboard Function"),
    ("mouse_button", "Mouse Function"),
    ("device", "Device Function"),
    ("hypershift", "Hypershift"),
    ("macro", "Macro"),
    ("dpi_clutch", "DPI Clutch"),
    ("launch", "Launch App / URL"),
)


class SynapseBindingDrawer(QFrame):
    """Contextual right-hand editor supporting all Phase 1-5 action types."""

    action_edited = Signal(str, object)
    apply_requested = Signal()
    discard_requested = Signal()
    closed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setFixedWidth(310)
        self.setStyleSheet(
            "SynapseBindingDrawer { background-color: #17191D; border-left: 1px solid #2A2E36; } "
            "SynapseBindingDrawer QStackedWidget, SynapseBindingDrawer QStackedWidget > QWidget, "
            "SynapseBindingDrawer QFrame#TurboGroup, SynapseBindingDrawer QLabel "
            "{ background: transparent; }"
        )
        self._control_id: str | None = None
        self._layer = "standard"
        self._macro_ids: tuple[str, ...] = ()
        self._syncing = False

        header = QHBoxLayout()
        self.title_label = QLabel("Select a button")
        self.title_label.setStyleSheet("font-size: 14px; font-weight: bold; color: #FFFFFF;")
        self.layer_badge = QLabel("STANDARD")
        self.close_button = QPushButton("x")
        self.close_button.setFixedSize(26, 26)
        self.close_button.clicked.connect(self._close)
        header.addWidget(self.title_label, 1)
        header.addWidget(self.layer_badge)
        header.addWidget(self.close_button)

        self.category_box = QComboBox()
        for key, label in _CATEGORIES:
            self.category_box.addItem(label, key)
        self.category_box.currentIndexChanged.connect(self._on_category_changed)

        self.stack = QStackedWidget()
        self.stack.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        self._build_pages()

        self.turbo_group = QFrame()
        self.turbo_group.setObjectName("TurboGroup")
        turbo_form = QFormLayout(self.turbo_group)
        turbo_form.setContentsMargins(0, 6, 0, 0)
        self.turbo_enabled = QCheckBox("Enable Turbo Repeat")
        self.turbo_enabled.toggled.connect(self._emit_edit)
        self.turbo_hz = self._spin(1, 50, 15)
        self.turbo_mode = self._combo(("hold", "toggle"))
        turbo_form.addRow(self.turbo_enabled)
        turbo_form.addRow("Rate (Hz)", self.turbo_hz)
        turbo_form.addRow("Turbo Mode", self.turbo_mode)

        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)
        self.status_label.setStyleSheet("color: #A0A8B4; font-size: 12px;")

        actions_row = QHBoxLayout()
        self.discard_button = QPushButton("Discard")
        self.discard_button.clicked.connect(self.discard_requested.emit)
        self.apply_button = QPushButton("Apply")
        self.apply_button.setProperty("primary", True)
        self.apply_button.clicked.connect(self.apply_requested.emit)
        actions_row.addWidget(self.discard_button)
        actions_row.addWidget(self.apply_button)

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(10)
        root.addLayout(header)
        root.addWidget(_lbl("Action Category"))
        root.addWidget(self.category_box)
        root.addWidget(self.stack)
        root.addWidget(self.turbo_group)
        root.addStretch(1)
        root.addWidget(self.status_label)
        root.addLayout(actions_row)
        self.hide()

    def _build_pages(self) -> None:
        self._page_index: dict[str, int] = {}

        # 0: empty (passthrough / disabled)
        empty = QLabel("No extra parameters required.")
        empty.setStyleSheet("color: #7E8794; font-size: 12px;")
        empty.setAlignment(Qt.AlignmentFlag.AlignTop)
        self._page_index["passthrough"] = self.stack.addWidget(empty)
        self._page_index["disabled"] = self._page_index["passthrough"]

        # 1: keyboard
        kb_page = QWidget()
        kb_layout = QVBoxLayout(kb_page)
        kb_layout.setContentsMargins(0, 0, 0, 0)
        kb_layout.setSpacing(6)
        kb_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        kb_row = QHBoxLayout()
        self.key_edit = QLineEdit()
        self.key_edit.setPlaceholderText("e.g. a, f5, left_ctrl+c")
        self.key_edit.textEdited.connect(self._emit_edit)
        self.key_recorder = KeyRecorder()
        self.key_recorder.recorded.connect(self._on_recorded)
        kb_row.addWidget(self.key_edit, 1)
        kb_row.addWidget(self.key_recorder)
        kb_layout.addWidget(_lbl("Key or Shortcut"))
        kb_layout.addLayout(kb_row)
        self._page_index["keyboard"] = self.stack.addWidget(kb_page)

        self.mouse_box = self._combo(sorted(MOUSE_BUTTONS))
        self.device_box = self._combo(sorted(DEVICE_ACTIONS))
        self.hypershift_mode = self._combo(("hold", "toggle"))
        for cat, lbl_text, field in (
            ("mouse_button", "Mouse Button", self.mouse_box),
            ("device", "Device Function", self.device_box),
            ("hypershift", "Hypershift Mode", self.hypershift_mode),
        ):
            self._page_index[cat] = self.stack.addWidget(_make_field_page(lbl_text, field))
        # 5: macro
        mac_page = QWidget()
        mac_form = QFormLayout(mac_page)
        mac_form.setContentsMargins(0, 0, 0, 0)
        self.macro_box = self._combo(())
        self.macro_play_mode = self._combo(sorted(MACRO_PLAY_MODES))
        self.macro_repeat = self._spin(1, 1000, 1)
        mac_form.addRow("Macro", self.macro_box)
        mac_form.addRow("Play Mode", self.macro_play_mode)
        mac_form.addRow("Repeat Count", self.macro_repeat)
        self._page_index["macro"] = self.stack.addWidget(mac_page)
        # 6: dpi clutch
        c_page = QWidget()
        c_form = QFormLayout(c_page)
        c_form.setContentsMargins(0, 0, 0, 0)
        self.clutch_x = self._spin(100, 50000, 400, 50)
        self.clutch_y = self._spin(100, 50000, 400, 50)
        c_form.addRow("Clutch DPI X", self.clutch_x)
        c_form.addRow("Clutch DPI Y", self.clutch_y)
        self._page_index["dpi_clutch"] = self.stack.addWidget(c_page)
        # 7: launch
        self.launch_edit = QLineEdit()
        self.launch_edit.setPlaceholderText("Command or https:// URL")
        self.launch_edit.textEdited.connect(self._emit_edit)
        self._page_index["launch"] = self.stack.addWidget(
            _make_field_page("Command or URL", self.launch_edit)
        )
        self._update_stack_size()

    def _combo(self, items: list[str] | tuple[str, ...]) -> QComboBox:
        box = QComboBox()
        box.addItems(list(items))
        box.currentTextChanged.connect(self._emit_edit)
        return box

    def _spin(self, lo: int, hi: int, val: int, step: int = 1) -> QSpinBox:
        spin = QSpinBox()
        spin.setRange(lo, hi)
        spin.setSingleStep(step)
        spin.setValue(val)
        spin.valueChanged.connect(self._emit_edit)
        return spin

    def _update_stack_size(self) -> None:
        current = self.stack.currentIndex()
        for idx in range(self.stack.count()):
            page = self.stack.widget(idx)
            if page is not None:
                policy = QSizePolicy.Policy.Maximum if idx == current else QSizePolicy.Policy.Ignored
                page.setSizePolicy(QSizePolicy.Policy.Preferred, policy)
        self.stack.updateGeometry()

    def set_macros(self, macro_ids: tuple[str, ...]) -> None:
        self._macro_ids = macro_ids
        self.macro_box.blockSignals(True)
        self.macro_box.clear()
        self.macro_box.addItems(list(macro_ids))
        self.macro_box.blockSignals(False)

    def set_dirty_state(self, *, dirty: bool, status: str) -> None:
        self.apply_button.setEnabled(dirty)
        self.discard_button.setEnabled(dirty)
        self.status_label.setText(status)

    def show_control(
        self, control_id: str, action: Action | None, *, layer: str, dirty: bool, status: str
    ) -> None:
        self._control_id = control_id
        self._layer = layer
        self.title_label.setText(control_display_name(control_id))
        if layer == "hypershift":
            self.layer_badge.setText("HYPERSHIFT")
            self.layer_badge.setStyleSheet(
                "background: #142C3D; color: #38BDF8; border-radius: 3px; "
                "padding: 2px 6px; font-size: 10px; font-weight: bold;"
            )
        else:
            self.layer_badge.setText("STANDARD")
            self.layer_badge.setStyleSheet(
                "background: #1B3618; color: #44D62C; border-radius: 3px; "
                "padding: 2px 6px; font-size: 10px; font-weight: bold;"
            )
        self._load_action(action)
        self.set_dirty_state(dirty=dirty, status=status)
        self.show()

    def _load_action(self, action: Action | None) -> None:
        self._syncing = True
        try:
            cat = _category_for(action)
            idx = self.category_box.findData(cat)
            self.category_box.setCurrentIndex(max(0, idx))
            self.stack.setCurrentIndex(self._page_index[cat])
            self._update_stack_size()
            self.turbo_group.setVisible(cat in {"keyboard", "mouse_button"})
            if isinstance(action, (KeyAction, KeyComboAction)):
                self.key_edit.setText(format_action_detail(action))
                self.turbo_enabled.setChecked(action.turbo_hz is not None)
                self.turbo_hz.setValue(action.turbo_hz or 15)
                self.turbo_mode.setCurrentText(action.turbo_mode)
            elif isinstance(action, MouseButtonAction):
                self.mouse_box.setCurrentText(action.button)
                self.turbo_enabled.setChecked(action.turbo_hz is not None)
                self.turbo_hz.setValue(action.turbo_hz or 15)
                self.turbo_mode.setCurrentText(action.turbo_mode)
            elif isinstance(action, DeviceAction):
                self.device_box.setCurrentText(action.action)
            elif isinstance(action, HypershiftAction):
                self.hypershift_mode.setCurrentText(action.mode)
            elif isinstance(action, MacroAction):
                self.macro_box.setCurrentText(action.macro_id)
                self.macro_play_mode.setCurrentText(action.play_mode)
                self.macro_repeat.setValue(action.repeat_count)
            elif isinstance(action, DpiClutchAction):
                self.clutch_x.setValue(action.dpi_x)
                self.clutch_y.setValue(action.dpi_y)
            elif isinstance(action, LaunchAction):
                self.launch_edit.setText(action.command)
            else:
                self.turbo_enabled.setChecked(False)
        finally:
            self._syncing = False

    def _on_category_changed(self) -> None:
        cat = str(self.category_box.currentData())
        self.stack.setCurrentIndex(self._page_index[cat])
        self._update_stack_size()
        self.turbo_group.setVisible(cat in {"keyboard", "mouse_button"})
        if not self._syncing:
            self._emit_edit()

    def _on_recorded(self, _kind: str, detail: str) -> None:
        self.key_edit.setText(detail)
        self._emit_edit()

    def _emit_edit(self, *_args: object) -> None:
        if self._syncing or self._control_id is None:
            return
        cat = str(self.category_box.currentData())
        try:
            action = self._build_action(cat)
        except ConfigValidationError as exc:
            self.status_label.setText(f"Invalid input: {exc}")
            return
        self.status_label.setText("")
        self.action_edited.emit(self._control_id, action)

    def _build_action(self, cat: str) -> Action | None:
        if cat == "passthrough":
            return None
        if cat == "disabled":
            return DisabledAction()
        hz = self.turbo_hz.value() if self.turbo_enabled.isChecked() else None
        t_mode = cast(TurboMode, self.turbo_mode.currentText())
        if cat == "keyboard":
            parsed = parse_action("key", self.key_edit.text())
            if isinstance(parsed, KeyComboAction):
                return KeyComboAction(parsed.modifiers, parsed.key, turbo_hz=hz, turbo_mode=t_mode)
            assert isinstance(parsed, KeyAction)
            return KeyAction(parsed.key, turbo_hz=hz, turbo_mode=t_mode)
        if cat == "mouse_button":
            return MouseButtonAction(self.mouse_box.currentText(), turbo_hz=hz, turbo_mode=t_mode)
        if cat == "device":
            return DeviceAction(cast(DeviceActionToken, self.device_box.currentText()))
        if cat == "hypershift":
            return HypershiftAction(cast(HypershiftMode, self.hypershift_mode.currentText()))
        if cat == "macro":
            mid = self.macro_box.currentText()
            if not mid:
                raise ConfigValidationError("macro_id", "create a macro in the Macros tab first")
            return MacroAction(
                mid,
                play_mode=cast(MacroPlayMode, self.macro_play_mode.currentText()),
                repeat_count=self.macro_repeat.value(),
            )
        if cat == "dpi_clutch":
            return DpiClutchAction(self.clutch_x.value(), self.clutch_y.value())
        return LaunchAction(self.launch_edit.text())

    def _close(self) -> None:
        self._control_id = None
        self.hide()
        self.closed.emit()


_ACTION_TYPE_MAP: tuple[tuple[type[Action], str], ...] = (
    (DisabledAction, "disabled"),
    (KeyAction, "keyboard"),
    (KeyComboAction, "keyboard"),
    (MouseButtonAction, "mouse_button"),
    (DeviceAction, "device"),
    (HypershiftAction, "hypershift"),
    (MacroAction, "macro"),
    (DpiClutchAction, "dpi_clutch"),
)


def _category_for(action: Action | None) -> str:
    if action is None:
        return "passthrough"
    for cls, cat in _ACTION_TYPE_MAP:
        if isinstance(action, cls):
            return cat
    return "launch"


def _make_field_page(label: str, widget: QWidget) -> QWidget:
    page = QWidget()
    layout = QVBoxLayout(page)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(6)
    layout.setAlignment(Qt.AlignmentFlag.AlignTop)
    layout.addWidget(_lbl(label))
    layout.addWidget(widget)
    return page


def _lbl(text: str) -> QLabel:
    lbl = QLabel(text)
    lbl.setStyleSheet("color: #9AA2AE; font-size: 11px; font-weight: 600;")
    return lbl
