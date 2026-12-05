"""Macro management and live Synapse-standard recording page."""

from __future__ import annotations

import json
from dataclasses import replace
from typing import cast

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from naga_control.config import parse_toml
from naga_control.config.macros_toml import macro_definition_from_dict
from naga_control.domain.errors import ConfigValidationError
from naga_control.domain.macros import DelayStep, KeyStep, MacroDefinition, MacroDelayMode
from naga_control.gui.macro_editors import delete_macro, upsert_macro
from naga_control.gui.models import ServiceModel
from naga_control.gui.presenter import GuiPresenter
from naga_control.gui.worker import Runner


class MacrosPage(QWidget):
    """Display, edit, record, and persist macros in the active configuration."""

    _model_changed = Signal()
    _recording_finished = Signal(str)

    def __init__(self, presenter: GuiPresenter, model: ServiceModel, run: Runner) -> None:
        super().__init__()
        self.presenter = presenter
        self.model = model
        self._run = run
        self._macros: dict[str, MacroDefinition] = {}
        self._recording = False

        layout = QHBoxLayout(self)
        left = QVBoxLayout()
        self.macro_list = QListWidget()
        self.macro_list.currentTextChanged.connect(self._on_select)
        left.addWidget(QLabel("Macros"))
        left.addWidget(self.macro_list)

        btn_row = QHBoxLayout()
        self.record_button = QPushButton("Record")
        self.record_button.clicked.connect(self._toggle_recording)
        self.delete_button = QPushButton("Delete")
        self.delete_button.clicked.connect(self._delete_selected)
        btn_row.addWidget(self.record_button)
        btn_row.addWidget(self.delete_button)
        left.addLayout(btn_row)
        layout.addLayout(left, 1)

        right = QVBoxLayout()
        form = QFormLayout()
        self.id_edit = QLineEdit()
        self.name_edit = QLineEdit()
        self.delay_mode = QComboBox()
        self.delay_mode.addItems(["recorded", "fixed", "none", "jitter"])
        self.fixed_delay = QSpinBox()
        self.fixed_delay.setRange(1, 10_000)
        self.fixed_delay.setValue(20)
        self.jitter = QSpinBox()
        self.jitter.setRange(0, 1_000)
        form.addRow("Macro ID", self.id_edit)
        form.addRow("Display Name", self.name_edit)
        form.addRow("Delay Mode", self.delay_mode)
        form.addRow("Fixed Delay (ms)", self.fixed_delay)
        form.addRow("Jitter (ms)", self.jitter)
        right.addLayout(form)

        self.steps_list = QListWidget()
        right.addWidget(QLabel("Steps"))
        right.addWidget(self.steps_list)

        save_row = QHBoxLayout()
        self.save_button = QPushButton("Save Macro")
        self.save_button.clicked.connect(self._save_selected)
        self.status_label = QLabel("")
        save_row.addWidget(self.save_button)
        save_row.addWidget(self.status_label, 1)
        right.addLayout(save_row)
        layout.addLayout(right, 2)

        self._model_changed.connect(self._refresh, Qt.ConnectionType.QueuedConnection)
        self._recording_finished.connect(self._on_recorded_json, Qt.ConnectionType.QueuedConnection)
        self.model.add_listener(self._model_changed.emit)
        self._refresh()

    def _refresh(self) -> None:
        doc = self.model.configuration_document
        if not doc:
            return
        try:
            config = parse_toml(doc)
        except ConfigValidationError:
            return
        self._macros = dict(config.macros)
        selected = self.macro_list.currentItem().text() if self.macro_list.currentItem() else ""
        self.macro_list.blockSignals(True)
        self.macro_list.clear()
        for macro_id in self._macros:
            self.macro_list.addItem(macro_id)
        self.macro_list.blockSignals(False)
        if selected and selected in self._macros:
            matches = self.macro_list.findItems(selected, Qt.MatchFlag.MatchExactly)
            if matches:
                self.macro_list.setCurrentItem(matches[0])
        elif self._macros and self.macro_list.count() > 0:
            self.macro_list.setCurrentRow(0)

    def _on_select(self, macro_id: str) -> None:
        macro = self._macros.get(macro_id)
        if macro is None:
            return
        self.id_edit.setText(macro_id)
        self.name_edit.setText(macro.display_name)
        self.delay_mode.setCurrentText(macro.delay_mode)
        self.fixed_delay.setValue(macro.fixed_delay_ms)
        self.jitter.setValue(macro.jitter_ms)
        self._show_steps(macro)

    def _show_steps(self, macro: MacroDefinition) -> None:
        self.steps_list.clear()
        for step in macro.steps:
            if isinstance(step, KeyStep):
                self.steps_list.addItem(f"Key {step.key} {'down' if step.pressed else 'up'}")
            elif isinstance(step, DelayStep):
                self.steps_list.addItem(f"Delay {step.milliseconds} ms")
            else:
                self.steps_list.addItem(
                    f"Mouse {step.button} {'down' if step.pressed else 'up'}"
                )

    def _toggle_recording(self) -> None:
        if not self._recording:
            self._recording = True
            self.record_button.setText("Stop Recording")
            self.status_label.setText("Recording keyboard + clicks...")
            self._run(self.presenter.begin_macro_recording)
        else:
            self._recording = False
            self.record_button.setText("Record")
            self._run(self._end_remote_recording)

    async def _end_remote_recording(self) -> None:
        payload = await self.presenter.end_macro_recording()
        self._recording_finished.emit(payload)

    def _on_recorded_json(self, payload: str) -> None:
        if not payload:
            self.status_label.setText("No input steps recorded.")
            return
        data = cast(dict[str, object], json.loads(payload))
        macro = macro_definition_from_dict(data)
        macro_id = self.id_edit.text().strip() or f"macro_{len(self._macros) + 1}"
        self.id_edit.setText(macro_id)
        self.name_edit.setText(macro.display_name)
        self._macros[macro_id] = macro
        self._show_steps(macro)
        self.status_label.setText(f"Recorded {len(macro.steps)} steps (unsaved).")

    def _save_selected(self) -> None:
        doc = self.model.configuration_document
        macro_id = self.id_edit.text().strip()
        existing = self._macros.get(macro_id)
        if not doc or existing is None:
            return
        updated = replace(
            existing,
            display_name=self.name_edit.text().strip() or existing.display_name,
            delay_mode=cast(MacroDelayMode, self.delay_mode.currentText()),
            fixed_delay_ms=self.fixed_delay.value(),
            jitter_ms=self.jitter.value(),
        )
        try:
            new_doc = upsert_macro(doc, macro_id, updated)
        except ConfigValidationError as exc:
            self.status_label.setText(str(exc))
            return
        self._run(lambda: self.presenter.apply_configuration(new_doc))
        self.status_label.setText("Saved.")

    def _delete_selected(self) -> None:
        doc = self.model.configuration_document
        macro_id = self.id_edit.text().strip()
        if not doc or macro_id not in self._macros:
            return
        try:
            new_doc = delete_macro(doc, macro_id)
        except ConfigValidationError as exc:
            self.status_label.setText(str(exc))
            return
        self._run(lambda: self.presenter.apply_configuration(new_doc))
        self.status_label.setText("Deleted.")
