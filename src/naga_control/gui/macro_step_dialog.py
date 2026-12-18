"""Manual macro step authoring dialog and pure step-builder helper."""

from __future__ import annotations

from typing import Literal, cast

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from naga_control.domain.actions import MOUSE_BUTTONS
from naga_control.domain.errors import ConfigValidationError
from naga_control.domain.macros import (
    DelayStep,
    KeyStep,
    MacroStep,
    MouseButtonStep,
    MouseMoveStep,
)
from naga_control.gui.key_recorder import KeyRecorder

type StepActionMode = Literal["tap", "press", "release"]
type StepKindChoice = Literal["key", "mouse_button", "delay", "mouse_move"]


def build_steps_from_spec(
    kind: StepKindChoice,
    *,
    key_text: str = "a",
    button: str = "left",
    action_mode: StepActionMode = "tap",
    delay_ms: int = 50,
    dx: int = 0,
    dy: int = 0,
) -> tuple[MacroStep, ...]:
    """Validate manual step inputs and build one or more ``MacroStep`` instances."""
    if kind == "delay":
        return (DelayStep(delay_ms),)
    if kind == "mouse_move":
        return (MouseMoveStep(dx, dy),)
    if kind == "mouse_button":
        if action_mode == "press":
            return (MouseButtonStep(button, True),)
        if action_mode == "release":
            return (MouseButtonStep(button, False),)
        return (
            MouseButtonStep(button, True),
            DelayStep(delay_ms),
            MouseButtonStep(button, False),
        )

    tokens = [part.strip() for part in key_text.strip().split("+") if part.strip()]
    if not tokens:
        raise ConfigValidationError("key", "key token is required")
    if action_mode == "tap":
        presses = tuple(KeyStep(tok, True) for tok in tokens)
        releases = tuple(KeyStep(tok, False) for tok in reversed(tokens))
        return (*presses, DelayStep(delay_ms), *releases)
    if len(tokens) != 1:
        raise ConfigValidationError("key", "single press/release step requires one key token")
    return (KeyStep(tokens[0], action_mode == "press"),)


class MacroStepDialog(QDialog):
    """Modal dialog for inserting or editing a manual macro step."""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        initial_step: MacroStep | None = None,
    ) -> None:
        super().__init__(parent)
        self._is_edit = initial_step is not None
        self._result_steps: tuple[MacroStep, ...] = ()
        self.setWindowTitle("Edit Macro Step" if self._is_edit else "Add Macro Step")

        layout = QVBoxLayout(self)
        form = QFormLayout()

        self.kind_combo = QComboBox()
        self.kind_combo.addItem("Key", "key")
        self.kind_combo.addItem("Mouse Button", "mouse_button")
        self.kind_combo.addItem("Delay", "delay")
        self.kind_combo.addItem("Mouse Move", "mouse_move")
        form.addRow("Step Type", self.kind_combo)

        self._key_row = QWidget()
        key_layout = QHBoxLayout(self._key_row)
        key_layout.setContentsMargins(0, 0, 0, 0)
        self.key_edit = QLineEdit("a")
        self.key_recorder = KeyRecorder()
        self.key_recorder.recorded.connect(self._on_key_recorded)
        key_layout.addWidget(self.key_edit, 1)
        key_layout.addWidget(self.key_recorder)
        self._key_label = QLabel("Key / Chord")
        form.addRow(self._key_label, self._key_row)

        self.button_combo = QComboBox()
        self.button_combo.addItems(sorted(MOUSE_BUTTONS))
        self.button_combo.setCurrentText("left")
        self._button_label = QLabel("Mouse Button")
        form.addRow(self._button_label, self.button_combo)

        self.mode_combo = QComboBox()
        if self._is_edit:
            self.mode_combo.addItem("Press (down)", "press")
            self.mode_combo.addItem("Release (up)", "release")
        else:
            self.mode_combo.addItem("Tap / Click (down + delay + up)", "tap")
            self.mode_combo.addItem("Press (down)", "press")
            self.mode_combo.addItem("Release (up)", "release")
        self._mode_label = QLabel("Action")
        form.addRow(self._mode_label, self.mode_combo)

        self.delay_spin = QSpinBox()
        self.delay_spin.setRange(1, 60_000)
        self.delay_spin.setSuffix(" ms")
        self.delay_spin.setValue(50)
        self._delay_label = QLabel("Delay")
        form.addRow(self._delay_label, self.delay_spin)

        self.dx_spin = QSpinBox()
        self.dx_spin.setRange(-10_000, 10_000)
        self.dx_spin.setValue(10)
        self._dx_label = QLabel("Delta X")
        form.addRow(self._dx_label, self.dx_spin)

        self.dy_spin = QSpinBox()
        self.dy_spin.setRange(-10_000, 10_000)
        self.dy_spin.setValue(0)
        self._dy_label = QLabel("Delta Y")
        form.addRow(self._dy_label, self.dy_spin)

        layout.addLayout(form)

        self.error_label = QLabel("")
        self.error_label.setStyleSheet("color: #ff5555;")
        self.error_label.setVisible(False)
        layout.addWidget(self.error_label)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        if initial_step is not None:
            self._populate_from_step(initial_step)

        self.kind_combo.currentIndexChanged.connect(self._update_field_visibility)
        self.mode_combo.currentIndexChanged.connect(self._update_field_visibility)
        self._update_field_visibility()

    def result_steps(self) -> tuple[MacroStep, ...]:
        """Return validated steps produced when the dialog was accepted."""
        return self._result_steps

    def _populate_from_step(self, step: MacroStep) -> None:
        if isinstance(step, KeyStep):
            self._set_combo_data(self.kind_combo, "key")
            self.key_edit.setText(step.key)
            self._set_combo_data(self.mode_combo, "press" if step.pressed else "release")
        elif isinstance(step, MouseButtonStep):
            self._set_combo_data(self.kind_combo, "mouse_button")
            self.button_combo.setCurrentText(step.button)
            self._set_combo_data(self.mode_combo, "press" if step.pressed else "release")
        elif isinstance(step, DelayStep):
            self._set_combo_data(self.kind_combo, "delay")
            self.delay_spin.setValue(step.milliseconds)
        else:
            self._set_combo_data(self.kind_combo, "mouse_move")
            self.dx_spin.setValue(step.dx)
            self.dy_spin.setValue(step.dy)

    @staticmethod
    def _set_combo_data(combo: QComboBox, value: str) -> None:
        index = combo.findData(value)
        if index >= 0:
            combo.setCurrentIndex(index)

    def _on_key_recorded(self, _kind: str, text: str) -> None:
        if self._is_edit and "+" in text:
            text = text.split("+")[-1]
        self.key_edit.setText(text)

    def _update_field_visibility(self) -> None:
        kind = cast(StepKindChoice, self.kind_combo.currentData())
        mode = cast(StepActionMode, self.mode_combo.currentData())
        is_key = kind == "key"
        is_mouse = kind == "mouse_button"
        is_delay = kind == "delay"
        is_move = kind == "mouse_move"
        needs_delay = is_delay or ((is_key or is_mouse) and mode == "tap")

        self._key_label.setVisible(is_key)
        self._key_row.setVisible(is_key)
        self._button_label.setVisible(is_mouse)
        self.button_combo.setVisible(is_mouse)
        self._mode_label.setVisible(is_key or is_mouse)
        self.mode_combo.setVisible(is_key or is_mouse)
        self._delay_label.setVisible(needs_delay)
        self.delay_spin.setVisible(needs_delay)
        self._dx_label.setVisible(is_move)
        self.dx_spin.setVisible(is_move)
        self._dy_label.setVisible(is_move)
        self.dy_spin.setVisible(is_move)

    def _on_accept(self) -> None:
        kind = cast(StepKindChoice, self.kind_combo.currentData())
        mode = cast(StepActionMode, self.mode_combo.currentData())
        try:
            self._result_steps = build_steps_from_spec(
                kind,
                key_text=self.key_edit.text(),
                button=self.button_combo.currentText(),
                action_mode=mode,
                delay_ms=self.delay_spin.value(),
                dx=self.dx_spin.value(),
                dy=self.dy_spin.value(),
            )
        except ConfigValidationError as exc:
            self.error_label.setText(str(exc))
            self.error_label.setVisible(True)
            return
        self.error_label.setVisible(False)
        self.accept()
