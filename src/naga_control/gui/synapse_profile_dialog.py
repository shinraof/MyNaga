"""Synapse-style dialog for editing a profile's plate and Hyprland auto-switch rules."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from naga_control.domain.auto_profile import AppMatchRule
from naga_control.domain.profiles import PlateLayout, Profile
from naga_control.gui.profile_auto_match import AutoMatchRulesEditor


class ProfileAutoSwitchDialog(QDialog):
    """Modal dialog for configuring attached plate, trigger plate, and Hyprland rules."""

    def __init__(
        self, profile_id: str, profile: Profile, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Auto-Switch & Plate Rules — {profile.display_name} ({profile_id})")
        self.setMinimumWidth(460)

        self.plate_box = QComboBox()
        self.trigger_plate_box = QComboBox()
        self.trigger_plate_box.addItem("None", None)
        for layout in (12, 6, 2):
            self.plate_box.addItem(f"{layout}-button", layout)
            self.trigger_plate_box.addItem(f"{layout}-button", layout)

        self.plate_box.setCurrentIndex(max(0, self.plate_box.findData(profile.plate_layout)))
        t_idx = self.trigger_plate_box.findData(profile.trigger_plate)
        self.trigger_plate_box.setCurrentIndex(t_idx if t_idx >= 0 else 0)

        self.auto_match_editor = AutoMatchRulesEditor()
        self.auto_match_editor.set_rules(profile.auto_match)

        form = QFormLayout()
        form.addRow("Attached plate", self.plate_box)
        form.addRow("Auto-switch on plate", self.trigger_plate_box)

        hdr = QLabel("Hyprland window auto-switch rules")
        hdr.setStyleSheet("color: #B4BCC8; font-size: 12px; font-weight: 600;")

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        root = QVBoxLayout(self)
        root.setSpacing(10)
        root.addLayout(form)
        root.addWidget(hdr)
        root.addWidget(self.auto_match_editor)
        root.addWidget(buttons)

    def selected_plate(self) -> PlateLayout:
        raw = self.plate_box.currentData()
        return raw if raw in (12, 6, 2) else 12

    def selected_trigger_plate(self) -> PlateLayout | None:
        raw = self.trigger_plate_box.currentData()
        return raw if raw in (12, 6, 2) else None

    def selected_rules(self) -> tuple[AppMatchRule, ...]:
        return self.auto_match_editor.rules()
