"""Razer Synapse 4-style top profile selector bar for Naga Control."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QWidget,
)

from naga_control.config import parse_toml
from naga_control.domain.errors import ConfigValidationError
from naga_control.domain.profiles import Configuration, Profile
from naga_control.gui.editors import (
    create_fresh_profile,
    duplicate_profile,
    export_profile_document,
    import_profile_document,
    remove_profile,
    rename_profile,
    set_default_profile,
    set_profile_auto_switch,
)
from naga_control.gui.models import ServiceModel
from naga_control.gui.presenter import ApplyOutcome, GuiPresenter
from naga_control.gui.profile_auto_match import confirm_profile_action, prompt_profile_text
from naga_control.gui.profile_mode_view import software_profile_label
from naga_control.gui.synapse_profile_dialog import ProfileAutoSwitchDialog
from naga_control.gui.worker import Runner

OUTCOME_TEXT = {
    ApplyOutcome.APPLIED: "applied",
    ApplyOutcome.STALE: "changed on the service; reloaded, apply again",
    ApplyOutcome.INVALID: "rejected: invalid values",
    ApplyOutcome.UNREACHABLE: "service unreachable",
}


class SynapseProfileBar(QWidget):
    """Top Synapse 4 profile bar: instant selector, [...] actions menu, Pin, and status pill."""

    model_changed = Signal()
    activate_requested = Signal(str)
    pin_toggled = Signal(bool)

    def __init__(self, presenter: GuiPresenter, model: ServiceModel, run: Runner) -> None:
        super().__init__()
        self.presenter = presenter
        self.model = model
        self._run = run
        self._loaded_document: str | None = None
        self._configuration: Configuration | None = None
        self._updating = False
        self.confirm_profile_change: Callable[[], bool] = lambda: True

        self.model.add_listener(self.model_changed.emit)
        self.model_changed.connect(self._on_model_changed, Qt.ConnectionType.QueuedConnection)

        self.profile_box = QComboBox()
        self.profile_box.setMinimumWidth(190)
        self.profile_box.currentIndexChanged.connect(self._on_combo_changed)

        self.menu_button = QPushButton("⋯")
        self.menu_button.setFixedWidth(34)
        self.menu_button.setToolTip("Profile actions (New, Duplicate, Rename, Delete, Auto-Switch)")
        self.actions_menu = QMenu(self.menu_button)
        self.new_action = QAction("New Profile…", self.actions_menu)
        self.duplicate_action = QAction("Duplicate Profile…", self.actions_menu)
        self.rename_action = QAction("Rename Profile…", self.actions_menu)
        self.delete_action = QAction("Delete Profile", self.actions_menu)
        self.default_action = QAction("Set as Default Fallback", self.actions_menu)
        self.auto_switch_action = QAction("Auto-Switch && Plate Rules…", self.actions_menu)
        self.export_action = QAction("Export Profile…", self.actions_menu)
        self.import_action = QAction("Import Profile…", self.actions_menu)
        for act in (
            self.new_action,
            self.duplicate_action,
            self.rename_action,
            self.delete_action,
        ):
            self.actions_menu.addAction(act)
        self.actions_menu.addSeparator()
        self.actions_menu.addAction(self.default_action)
        self.actions_menu.addAction(self.auto_switch_action)
        self.actions_menu.addSeparator()
        self.actions_menu.addAction(self.export_action)
        self.actions_menu.addAction(self.import_action)
        self.menu_button.setMenu(self.actions_menu)

        self.pin_button = QPushButton("Pin")
        self.pin_button.setCheckable(True)
        self.pin_button.setToolTip("Pause automatic Hyprland and side-plate profile switching.")
        self.pin_button.toggled.connect(self._on_pin_toggled)

        self.badge_label = QLabel("")
        self.badge_label.setStyleSheet(
            "background: #17191D; border: 1px solid #2A2E36; border-radius: 4px; "
            "padding: 3px 8px; color: #A0A8B4; font-size: 11px;"
        )

        self.new_action.triggered.connect(self._new_profile)
        self.duplicate_action.triggered.connect(self._duplicate_profile)
        self.rename_action.triggered.connect(self._rename_profile)
        self.delete_action.triggered.connect(self._delete_profile)
        self.default_action.triggered.connect(self._set_default)
        self.auto_switch_action.triggered.connect(self._edit_auto_switch)
        self.export_action.triggered.connect(self._export_profile)
        self.import_action.triggered.connect(self._import_profile)

        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        row.addWidget(self.profile_box)
        row.addWidget(self.menu_button)
        row.addWidget(self.pin_button)
        row.addWidget(self.badge_label)
        self._on_model_changed()

    def active_profile_id(self) -> str | None:
        return self._configuration.active_profile if self._configuration is not None else None

    def _on_pin_toggled(self, checked: bool) -> None:
        self._refresh_badge()
        self.pin_toggled.emit(checked)

    def _on_model_changed(self) -> None:
        document = self.model.configuration_document
        configuration: Configuration | None = None
        if document is not None:
            try:
                configuration = parse_toml(document)
            except ConfigValidationError:
                configuration = None
        self._configuration = configuration
        if (
            configuration is not None
            and document != self._loaded_document
            and not self.profile_box.view().isVisible()
        ):
            self._loaded_document = document
            self._rebuild_combo(configuration)
        snapshot = self.model.snapshot
        if snapshot is not None:
            self.pin_button.blockSignals(True)
            self.pin_button.setChecked(snapshot.profile_pinned)
            self.pin_button.blockSignals(False)
        self._refresh_badge()
        self._update_enabled()

    def _rebuild_combo(self, configuration: Configuration) -> None:
        self._updating = True
        try:
            self.profile_box.blockSignals(True)
            existing_ids = [self.profile_box.itemData(i) for i in range(self.profile_box.count())]
            new_ids = [identifier for identifier, _ in configuration.profiles]
            if existing_ids == new_ids:
                for idx, (identifier, profile) in enumerate(configuration.profiles):
                    self.profile_box.setItemText(
                        idx, software_profile_label(profile.display_name, identifier)
                    )
            else:
                self.profile_box.clear()
                for identifier, profile in configuration.profiles:
                    self.profile_box.addItem(
                        software_profile_label(profile.display_name, identifier), identifier
                    )
            self.profile_box.setCurrentIndex(
                self.profile_box.findData(configuration.active_profile)
            )
        finally:
            self.profile_box.blockSignals(False)
            self._updating = False

    def _refresh_badge(self) -> None:
        if self._configuration is None:
            self.badge_label.setText("Offline")
            return
        pid = self._configuration.active_profile
        profile = self._configuration.profile(pid)
        parts = [f"{profile.plate_layout}-btn"]
        if pid == self._configuration.default_profile:
            parts.append("Default")
        if profile.trigger_plate is not None or profile.auto_match:
            parts.append("Auto")
        if self.pin_button.isChecked():
            parts.append("Pinned")
        self.badge_label.setText(" · ".join(parts))

    def _update_enabled(self) -> None:
        can_browse = (
            self.model.connection.reachable
            and self._configuration is not None
            and self.model.apply_status != "applying…"
        )
        if self.profile_box.isEnabled() != can_browse:
            self.profile_box.setEnabled(can_browse)
        if self.menu_button.isEnabled() != can_browse:
            self.menu_button.setEnabled(can_browse)
        can_pin = self._configuration is not None
        if self.pin_button.isEnabled() != can_pin:
            self.pin_button.setEnabled(can_pin)
        if self._configuration is not None:
            pid = self._configuration.active_profile
            self.delete_action.setEnabled(len(self._configuration.profiles) > 1)
            self.default_action.setEnabled(pid != self._configuration.default_profile)

    def _on_combo_changed(self, _index: int) -> None:
        if self._updating or self._configuration is None:
            return
        selected = self.profile_box.currentData()
        if isinstance(selected, str) and selected != self._configuration.active_profile:
            self.activate_requested.emit(selected)

    def _new_profile(self) -> None:
        if (doc := self._document_or_complain()) is None:
            return
        answer = self._prompt("New Profile", "Profile ID (lowercase slug):", "new-profile")
        if answer is not None:
            self._apply_edit(
                doc, lambda d: create_fresh_profile(d, answer, answer.replace("-", " ").title())
            )

    def _duplicate_profile(self) -> None:
        if self._configuration is None or (doc := self._document_or_complain()) is None:
            return
        src = self._configuration.active_profile
        answer = self._prompt("Duplicate Profile", "Profile ID (lowercase slug):", f"{src}-copy")
        if answer is not None:
            self._apply_edit(
                doc, lambda d: duplicate_profile(d, src, answer, answer.replace("-", " ").title())
            )

    def _rename_profile(self) -> None:
        if self._configuration is None or (doc := self._document_or_complain()) is None:
            return
        pid = self._configuration.active_profile
        cur = self._configuration.profile(pid).display_name
        answer = self._prompt("Rename Profile", "Display name:", cur)
        if answer is not None:
            self._apply_edit(doc, lambda d: rename_profile(d, pid, answer))

    def _delete_profile(self) -> None:
        if self._configuration is None or (doc := self._document_or_complain()) is None:
            return
        pid = self._configuration.active_profile
        if not self._confirm("Delete Profile", f"Delete {pid!r}?"):
            return
        if not self.confirm_profile_change():
            return
        self._apply_edit(doc, lambda d: remove_profile(d, pid))

    def _set_default(self) -> None:
        if self._configuration is None or (doc := self._document_or_complain()) is None:
            return
        pid = self._configuration.active_profile
        self._apply_edit(doc, lambda d: set_default_profile(d, pid))

    def _edit_auto_switch(self) -> None:
        if self._configuration is None or (doc := self._document_or_complain()) is None:
            return
        pid = self._configuration.active_profile
        profile: Profile = self._configuration.profile(pid)
        dlg = ProfileAutoSwitchDialog(pid, profile, self)
        if dlg.exec() == ProfileAutoSwitchDialog.DialogCode.Accepted:
            plate = dlg.selected_plate()
            trigger = dlg.selected_trigger_plate()
            rules = dlg.selected_rules()
            self._apply_edit(doc, lambda d: set_profile_auto_switch(d, pid, plate, trigger, rules))

    def _export_profile(self) -> None:
        if self._configuration is None or (doc := self._document_or_complain()) is None:
            return
        pid = self._configuration.active_profile
        path, _ = QFileDialog.getSaveFileName(
            self, "Export Profile", f"{pid}.toml", "TOML Profiles (*.toml)"
        )
        if path:
            Path(path).write_text(export_profile_document(doc, pid), encoding="utf-8")
            self.model.set_apply_status(f"exported {pid}")

    def _import_profile(self) -> None:
        if (doc := self._document_or_complain()) is None:
            return
        path, _ = QFileDialog.getOpenFileName(self, "Import Profile", "", "TOML Profiles (*.toml)")
        if not path:
            return
        try:
            imported_toml = Path(path).read_text(encoding="utf-8")
        except OSError as exc:
            self.model.set_apply_status(f"import failed: {exc}")
            return
        self._apply_edit(doc, lambda d: import_profile_document(d, imported_toml))

    def _apply_edit(self, document: str, fn: Callable[[str], str]) -> None:
        try:
            updated = fn(document)
        except (ConfigValidationError, KeyError) as exc:
            msg = exc.message if isinstance(exc, ConfigValidationError) else str(exc)
            self.model.set_apply_status(f"rejected: {msg}")
            return
        if self.model.apply_status == "applying…":
            return
        self.model.set_apply_status("applying…")
        self._run(lambda: self._send(updated))

    async def _send(self, updated: str) -> None:
        outcome = await self.presenter.apply_configuration(updated)
        self.model.set_apply_status(OUTCOME_TEXT[outcome])
        if outcome is ApplyOutcome.STALE:
            await self.presenter.refresh()

    def _document_or_complain(self) -> str | None:
        doc = self.model.configuration_document
        if doc is None or not self.model.connection.reachable:
            self.model.set_apply_status("service unreachable")
            return None
        return doc

    def _prompt(self, title: str, label: str, default: str) -> str | None:
        return prompt_profile_text(self, title, label, default)

    def _confirm(self, title: str, message: str) -> bool:
        return confirm_profile_action(self, title, message)
