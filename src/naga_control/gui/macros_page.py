"""Macro management and live Synapse-standard recording page."""

from __future__ import annotations

import functools
import json
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import cast

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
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
from naga_control.domain.macros import DelayStep, MacroDefinition, MacroDelayMode, MacroStep
from naga_control.gui import macro_editors
from naga_control.gui.macro_step_dialog import MacroStepDialog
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
        self._editing_id = ""
        self._recording = False

        layout = QHBoxLayout(self)
        left = QVBoxLayout()
        self.macro_list = QListWidget()
        self.macro_list.currentTextChanged.connect(self._on_select)
        left.addWidget(QLabel("Macros"))
        left.addWidget(self.macro_list)

        btn_row = QHBoxLayout()
        self.new_button = self._btn(btn_row, "New", self._create_new_macro)
        self.record_button = self._btn(btn_row, "Record", self._toggle_recording)
        self.delete_button = self._btn(btn_row, "Delete", self._delete_selected)
        left.addLayout(btn_row)

        io_row = QHBoxLayout()
        self.import_button = self._btn(io_row, "Import…", self._import_macro_dialog)
        self.export_button = self._btn(io_row, "Export…", self._export_macro_dialog)
        left.addLayout(io_row)

        self.record_mouse_move_cb = QCheckBox("Record Mouse Movement")
        left.addWidget(self.record_mouse_move_cb)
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
        for label, widget in (
            ("Macro ID", self.id_edit),
            ("Display Name", self.name_edit),
            ("Delay Mode", self.delay_mode),
            ("Fixed Delay (ms)", self.fixed_delay),
            ("Jitter (ms)", self.jitter),
        ):
            form.addRow(label, widget)
        right.addLayout(form)

        self.steps_list = QListWidget()
        self.steps_list.itemDoubleClicked.connect(self._on_step_double_clicked)
        right.addWidget(QLabel("Steps"))
        right.addWidget(self.steps_list)

        step_row = QHBoxLayout()
        self.add_step_button = self._btn(step_row, "Add Step…", self._add_step_dialog)
        self.edit_step_button = self._btn(step_row, "Edit Step…", self._edit_selected_step)
        self.move_up_button = self._btn(
            step_row, "↑ Up", functools.partial(self._move_selected_step, -1)
        )
        self.move_down_button = self._btn(
            step_row, "↓ Down", functools.partial(self._move_selected_step, 1)
        )
        self.remove_step_button = self._btn(step_row, "Remove Step", self._remove_selected_step)
        right.addLayout(step_row)

        save_row = QHBoxLayout()
        self.save_button = self._btn(save_row, "Save Macro", self._save_selected)
        self.status_label = QLabel("")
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
        self.macro_list.addItems(list(self._macros))
        self.macro_list.blockSignals(False)
        if selected and selected in self._macros:
            if matches := self.macro_list.findItems(selected, Qt.MatchFlag.MatchExactly):
                self.macro_list.setCurrentItem(matches[0])
        elif self._macros and self.macro_list.count() > 0:
            self.macro_list.setCurrentRow(0)

    def _on_select(self, macro_id: str) -> None:
        if (macro := self._macros.get(macro_id)) is None:
            return
        self._editing_id = macro_id
        self.id_edit.setText(macro_id)
        self.name_edit.setText(macro.display_name)
        self.delay_mode.setCurrentText(macro.delay_mode)
        self.fixed_delay.setValue(macro.fixed_delay_ms)
        self.jitter.setValue(macro.jitter_ms)
        self._show_steps(macro)

    @staticmethod
    def _btn(row: QHBoxLayout, label: str, slot: Callable[[], object]) -> QPushButton:
        button = QPushButton(label)
        button.clicked.connect(slot)
        row.addWidget(button)
        return button

    def _show_steps(self, macro: MacroDefinition) -> None:
        self.steps_list.clear()
        self.steps_list.addItems([macro_editors.format_macro_step(step) for step in macro.steps])

    def _toggle_recording(self) -> None:
        if self._recording:
            self._recording = False
            self.record_button.setText("Record")
            self._run(self._end_remote_recording)
            return
        self._recording = True
        self.record_button.setText("Stop Recording")
        include_move = self.record_mouse_move_cb.isChecked()
        self.status_label.setText(
            "Recording keyboard + mouse + movement..."
            if include_move
            else "Recording keyboard + clicks..."
        )
        self._run(lambda: self.presenter.begin_macro_recording(record_mouse_move=include_move))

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
        self._editing_id = macro_id
        self.id_edit.setText(macro_id)
        self.name_edit.setText(macro.display_name)
        self._macros[macro_id] = macro
        self._show_steps(macro)
        self.status_label.setText(f"Recorded {len(macro.steps)} steps (unsaved).")

    def _active_macro_entry(self) -> tuple[str, MacroDefinition] | None:
        typed_id = self.id_edit.text().strip()
        if typed_id in self._macros:
            return (typed_id, self._macros[typed_id])
        if self._editing_id in self._macros:
            return (self._editing_id, self._macros[self._editing_id])
        return None

    def _create_new_macro(self) -> None:
        macro_id = macro_editors.next_blank_macro_id(self._macros)
        draft = MacroDefinition(
            display_name=macro_id.replace("_", " ").title(), steps=(DelayStep(50),)
        )
        self._macros[macro_id] = draft
        self._editing_id = macro_id
        self.macro_list.addItem(macro_id)
        self.macro_list.setCurrentRow(self.macro_list.count() - 1)
        self.status_label.setText("Created blank macro (unsaved).")

    def _commit_macro_steps(
        self, key: str, updated: MacroDefinition, selected_row: int, status: str
    ) -> None:
        self._macros[key] = updated
        self._show_steps(updated)
        self.steps_list.setCurrentRow(selected_row)
        self.status_label.setText(status)

    def _snapshot_from_form(self, existing: MacroDefinition) -> MacroDefinition:
        return replace(
            existing,
            display_name=self.name_edit.text().strip() or existing.display_name,
            delay_mode=cast(MacroDelayMode, self.delay_mode.currentText()),
            fixed_delay_ms=self.fixed_delay.value(),
            jitter_ms=self.jitter.value(),
        )

    def insert_steps(
        self, new_steps: tuple[MacroStep, ...], *, after_row: int | None = None
    ) -> bool:
        """Insert *new_steps* into the active macro after *after_row* (or append)."""
        entry = self._active_macro_entry()
        if entry is None or not new_steps:
            return False
        key, existing = entry
        row = self.steps_list.currentRow() if after_row is None else after_row
        try:
            updated, selected = macro_editors.insert_macro_steps(existing, new_steps, after_row=row)
        except ConfigValidationError as exc:
            self.status_label.setText(str(exc))
            return False
        self._commit_macro_steps(
            key, updated, selected, f"Added {len(new_steps)} step(s) (unsaved)."
        )
        return True

    def replace_step(self, row: int, new_step: MacroStep) -> bool:
        """Replace one step in the active macro at *row*."""
        entry = self._active_macro_entry()
        if entry is None or row < 0 or row >= len(entry[1].steps):
            return False
        key, existing = entry
        self._commit_macro_steps(
            key,
            macro_editors.replace_macro_step(existing, row, new_step),
            row,
            f"Updated step {row + 1} (unsaved).",
        )
        return True

    def _add_step_dialog(self) -> None:
        if self._active_macro_entry() is None:
            self.status_label.setText("Create or select a macro first.")
            return
        if (dialog := MacroStepDialog(self)).exec():
            self.insert_steps(dialog.result_steps())

    def _on_step_double_clicked(self, _item: object) -> None:
        self._edit_selected_step()

    def _edit_selected_step(self) -> None:
        entry = self._active_macro_entry()
        row = self.steps_list.currentRow()
        if entry is None or row < 0 or row >= len(entry[1].steps):
            return
        if (
            dialog := MacroStepDialog(self, initial_step=entry[1].steps[row])
        ).exec() and dialog.result_steps():
            self.replace_step(row, dialog.result_steps()[0])

    def _move_selected_step(self, delta: int) -> None:
        entry = self._active_macro_entry()
        if entry is None:
            return
        key, existing = entry
        moved = macro_editors.move_macro_step(existing, self.steps_list.currentRow(), delta)
        if moved is not None:
            updated, target = moved
            self._commit_macro_steps(key, updated, target, f"Moved step to {target + 1} (unsaved).")

    def _import_macro_dialog(self) -> None:
        if selected := QFileDialog.getOpenFileName(
            self, "Import Macro TOML", "", "TOML Macro (*.toml)"
        )[0]:
            self.import_macro_from_path(Path(selected))

    def _export_macro_dialog(self) -> None:
        entry = self._active_macro_entry()
        default_name = (
            f"{(self.id_edit.text().strip() or entry[0])}.toml" if entry else "macro.toml"
        )
        if selected := QFileDialog.getSaveFileName(
            self, "Export Macro TOML", default_name, "TOML Macro (*.toml)"
        )[0]:
            self.export_macro_to_path(Path(selected))

    def import_macro_from_path(self, path: Path) -> None:
        """Read a TOML macro file, disambiguate its ID, and persist it."""
        doc = self.model.configuration_document
        if not doc:
            self.status_label.setText("No active configuration.")
            return
        try:
            macro_id, macro, new_doc = macro_editors.load_imported_macro_file(
                path, doc, set(self._macros)
            )
        except (OSError, ConfigValidationError) as exc:
            self.status_label.setText(str(exc))
            return
        self._macros[macro_id] = macro
        self._editing_id = macro_id
        self.macro_list.addItem(macro_id)
        self.macro_list.setCurrentRow(self.macro_list.count() - 1)
        self._run(lambda: self.presenter.apply_configuration(new_doc))
        self.status_label.setText(f"Imported {macro_id}.")

    def export_macro_to_path(self, path: Path) -> None:
        """Write the active macro definition to a standalone TOML file."""
        entry = self._active_macro_entry()
        if entry is None:
            self.status_label.setText("Select a macro to export.")
            return
        key, existing = entry
        export_id = self.id_edit.text().strip() or key
        try:
            macro_editors.write_exported_macro_file(
                path, export_id, self._snapshot_from_form(existing)
            )
        except (OSError, ConfigValidationError) as exc:
            self.status_label.setText(str(exc))
            return
        self.status_label.setText(f"Exported {export_id}.")

    def _remove_selected_step(self) -> None:
        entry = self._active_macro_entry()
        row = self.steps_list.currentRow()
        if entry is None or row < 0 or row >= len(entry[1].steps):
            return
        key, existing = entry
        try:
            updated, selected = macro_editors.remove_macro_step(existing, row)
        except ConfigValidationError as exc:
            self.status_label.setText(exc.message)
            return
        self._commit_macro_steps(key, updated, selected, f"Removed step {row + 1} (unsaved).")

    def _save_selected(self) -> None:
        doc = self.model.configuration_document
        entry = self._active_macro_entry()
        macro_id = self.id_edit.text().strip()
        if not doc or entry is None:
            return
        old_key, existing = entry
        try:
            updated = self._snapshot_from_form(existing)
            new_doc = macro_editors.upsert_macro(doc, macro_id, updated)
        except ConfigValidationError as exc:
            self.status_label.setText(str(exc))
            return
        if old_key != macro_id and old_key not in dict(parse_toml(doc).macros):
            self._macros.pop(old_key, None)
        self._macros[macro_id] = updated
        self._editing_id = macro_id
        self._run(lambda: self.presenter.apply_configuration(new_doc))
        self.status_label.setText("Saved.")

    def _delete_selected(self) -> None:
        doc = self.model.configuration_document
        macro_id = self.id_edit.text().strip()
        if not doc or macro_id not in self._macros:
            return
        try:
            new_doc = macro_editors.delete_macro(doc, macro_id)
        except ConfigValidationError as exc:
            self.status_label.setText(str(exc))
            return
        self._run(lambda: self.presenter.apply_configuration(new_doc))
        self.status_label.setText("Deleted.")
