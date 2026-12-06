"""Hyprland window-matching rules editor and profile auto-switch helpers."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from naga_control.domain.auto_profile import AppMatchRule
from naga_control.domain.errors import ConfigValidationError
from naga_control.domain.profiles import Configuration, PlateLayout


class ProfileAutoSwitchDrafts:
    """Tracks unsaved trigger-plate and Hyprland auto-match edits per profile."""

    def __init__(self) -> None:
        self.triggers: dict[str, PlateLayout | None] = {}
        self.rules: dict[str, tuple[AppMatchRule, ...]] = {}

    def prune(self, valid_ids: set[str]) -> None:
        self.triggers = {k: v for k, v in self.triggers.items() if k in valid_ids}
        self.rules = {k: v for k, v in self.rules.items() if k in valid_ids}

    def record_trigger(
        self, profile_id: str, configured: PlateLayout | None, value: PlateLayout | None
    ) -> None:
        if value == configured:
            self.triggers.pop(profile_id, None)
        else:
            self.triggers[profile_id] = value

    def record_rules(
        self,
        profile_id: str,
        configured: tuple[AppMatchRule, ...],
        value: tuple[AppMatchRule, ...],
    ) -> None:
        if value == configured:
            self.rules.pop(profile_id, None)
        else:
            self.rules[profile_id] = value

    def clear_for(self, profile_id: str) -> None:
        self.triggers.pop(profile_id, None)
        self.rules.pop(profile_id, None)

    def clear(self) -> None:
        self.triggers.clear()
        self.rules.clear()

    def pending_ids(self) -> set[str]:
        return set(self.triggers) | set(self.rules)

    def __bool__(self) -> bool:
        return bool(self.triggers) or bool(self.rules)


def format_profile_summary(
    selected: str | None,
    configuration: Configuration | None,
    layout: int | None,
    trigger: PlateLayout | None,
    rules: tuple[AppMatchRule, ...],
) -> str:
    if selected is None or configuration is None:
        return ""
    parts: list[str] = []
    if selected == configuration.default_profile:
        parts.append("Default fallback")
    if layout in (12, 6, 2):
        parts.append(f"Plate: {layout}-button")
    if trigger in (12, 6, 2):
        parts.append(f"Auto-switch: {trigger}-button plate")
    if rules:
        parts.append(f"{len(rules)} Hyprland rule{'s' if len(rules) != 1 else ''}")
    elif trigger is None:
        parts.append("No auto-switch triggers")
    return "  ·  ".join(parts)


def prompt_profile_text(parent: QWidget, title: str, label: str, default: str) -> str | None:
    answer, ok = QInputDialog.getText(parent, title, label, text=default)
    return answer.strip() if ok and answer.strip() else None


def confirm_profile_action(parent: QWidget, title: str, message: str) -> bool:
    return QMessageBox.question(parent, title, message) == QMessageBox.StandardButton.Yes


class AutoMatchRulesEditor(QWidget):
    """Compact list + regex input bar for per-profile Hyprland window auto-switch rules."""

    rules_changed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self._rules: list[AppMatchRule] = []
        self._syncing = False

        self.rules_list = QListWidget()
        self.rules_list.setMaximumHeight(88)
        self.rules_list.currentRowChanged.connect(self._sync_buttons)

        self.class_edit = QLineEdit()
        self.class_edit.setPlaceholderText("Window class regex (e.g. steam_app_.*)")
        self.title_edit = QLineEdit()
        self.title_edit.setPlaceholderText("Optional title regex")

        self.add_button = QPushButton("+ Add")
        self.add_button.clicked.connect(self._add_rule)
        self.remove_button = QPushButton("Remove")
        self.remove_button.clicked.connect(self._remove_selected)

        self.error_label = QLabel("")
        self.error_label.setWordWrap(True)
        self.error_label.setStyleSheet("color: #F87171; font-size: 11px;")
        self.error_label.hide()

        inputs = QHBoxLayout()
        inputs.setContentsMargins(0, 0, 0, 0)
        inputs.setSpacing(6)
        inputs.addWidget(self.class_edit, 1)
        inputs.addWidget(self.title_edit, 1)
        inputs.addWidget(self.add_button)
        inputs.addWidget(self.remove_button)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(6)
        root.addWidget(self.rules_list)
        root.addLayout(inputs)
        root.addWidget(self.error_label)
        self._sync_buttons()

    def rules(self) -> tuple[AppMatchRule, ...]:
        return tuple(self._rules)

    def set_rules(self, rules: tuple[AppMatchRule, ...]) -> None:
        self._syncing = True
        try:
            self._rules = list(rules)
            self._rebuild_list()
            self.error_label.hide()
        finally:
            self._syncing = False

    def setEnabled(self, enabled: bool) -> None:
        super().setEnabled(enabled)
        self.rules_list.setEnabled(enabled)
        self.class_edit.setEnabled(enabled)
        self.title_edit.setEnabled(enabled)
        self.add_button.setEnabled(enabled)
        self._sync_buttons()

    def _add_rule(self) -> None:
        w_class = self.class_edit.text().strip()
        w_title = self.title_edit.text().strip() or None
        try:
            rule = AppMatchRule(window_class=w_class, window_title=w_title)
        except ConfigValidationError as exc:
            self.error_label.setText(f"{exc.field_path}: {exc.message}")
            self.error_label.show()
            return
        self.error_label.hide()
        if rule not in self._rules:
            self._rules.append(rule)
            self._rebuild_list()
            self.class_edit.clear()
            self.title_edit.clear()
            if not self._syncing:
                self.rules_changed.emit()

    def _remove_selected(self) -> None:
        row = self.rules_list.currentRow()
        if 0 <= row < len(self._rules):
            self._rules.pop(row)
            self._rebuild_list()
            if not self._syncing:
                self.rules_changed.emit()

    def _rebuild_list(self) -> None:
        self.rules_list.clear()
        for rule in self._rules:
            text = f"class: {rule.window_class}"
            if rule.window_title is not None:
                text += f"  ·  title: {rule.window_title}"
            item = QListWidgetItem(text)
            item.setData(Qt.ItemDataRole.UserRole, rule)
            self.rules_list.addItem(item)
        self._sync_buttons()

    def _sync_buttons(self, *_args: object) -> None:
        can_remove = self.isEnabled() and self.rules_list.currentRow() >= 0
        self.remove_button.setEnabled(can_remove)


class ProfileAutoSwitchSection(QWidget):
    """Summary strip, plate/trigger dropdowns, Hyprland rules editor, and Apply button."""

    def __init__(self) -> None:
        super().__init__()
        self.summary_label = QLabel("")
        self.summary_label.setWordWrap(True)
        self.summary_label.setStyleSheet(
            "background: #17191D; border: 1px solid #2A2E36; border-radius: 4px; "
            "padding: 6px 8px; color: #A0A8B4; font-size: 11px;"
        )
        self.plate_box = QComboBox()
        self.trigger_plate_box = QComboBox()
        self.trigger_plate_box.addItem("None", None)
        for layout in (12, 6, 2):
            self.plate_box.addItem(f"{layout}-button", layout)
            self.trigger_plate_box.addItem(f"{layout}-button", layout)
        self.plate_box.setToolTip(
            "Attached plate for the selected profile (also auto-detected on plate swap)."
        )
        self.trigger_plate_box.setToolTip(
            "Automatically switch to this profile when this plate is attached."
        )
        self.auto_match_editor = AutoMatchRulesEditor()
        self.apply_plate_button = QPushButton("Apply profile settings")
        self.apply_plate_button.setProperty("primary", True)

        plate_form = QFormLayout()
        plate_form.addRow("Attached plate", self.plate_box)
        plate_form.addRow("Auto-switch on plate", self.trigger_plate_box)
        match_hdr = QLabel("Hyprland window auto-switch")
        match_hdr.setStyleSheet("color: #B4BCC8; font-size: 12px; font-weight: 600;")

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(8)
        root.addWidget(self.summary_label)
        root.addLayout(plate_form)
        root.addWidget(match_hdr)
        root.addWidget(self.auto_match_editor)
        root.addWidget(self.apply_plate_button)

    def load_values(
        self, layout: int | None, trigger: PlateLayout | None, rules: tuple[AppMatchRule, ...]
    ) -> None:
        self.plate_box.blockSignals(True)
        self.trigger_plate_box.blockSignals(True)
        try:
            self.plate_box.setCurrentIndex(
                self.plate_box.findData(layout) if layout in (12, 6, 2) else -1
            )
            t_idx = self.trigger_plate_box.findData(trigger)
            self.trigger_plate_box.setCurrentIndex(t_idx if t_idx >= 0 else 0)
        finally:
            self.plate_box.blockSignals(False)
            self.trigger_plate_box.blockSignals(False)
        self.auto_match_editor.set_rules(rules)

    def update_controls(self, *, editable: bool) -> None:
        plate_ok = editable and self.plate_box.currentData() in (12, 6, 2)
        self.plate_box.setEnabled(plate_ok)
        self.trigger_plate_box.setEnabled(editable)
        self.auto_match_editor.setEnabled(editable)
        self.apply_plate_button.setEnabled(plate_ok)
