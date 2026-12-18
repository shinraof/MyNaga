"""Synapse 4-inspired Buttons (Customize) page."""

from __future__ import annotations

from typing import cast

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from naga_control.config import parse_toml
from naga_control.domain.actions import Action
from naga_control.domain.errors import ConfigValidationError
from naga_control.domain.profiles import (
    COMMON_CONTROL_IDS,
    PLATE_CONTROL_IDS,
    Configuration,
    LogicalControlId,
)
from naga_control.gui.actions_view import action_for_control
from naga_control.gui.editors import set_bindings, set_hypershift_bindings
from naga_control.gui.models import ServiceModel
from naga_control.gui.presenter import ApplyOutcome, GuiPresenter
from naga_control.gui.synapse_canvas import SynapseMouseCanvas
from naga_control.gui.synapse_drawer import SynapseBindingDrawer
from naga_control.gui.synapse_mouse_art import render_view_thumbnail
from naga_control.gui.worker import Runner

_ALL_CONTROLS: tuple[LogicalControlId, ...] = cast(
    "tuple[LogicalControlId, ...]",
    tuple(
        sorted(
            COMMON_CONTROL_IDS | PLATE_CONTROL_IDS[12] | PLATE_CONTROL_IDS[6] | PLATE_CONTROL_IDS[2]
        )
    ),
)

_OUTCOME_TEXT = {
    ApplyOutcome.APPLIED: "applied",
    ApplyOutcome.STALE: "changed on the service; reloaded, apply again",
    ApplyOutcome.INVALID: "rejected: invalid values",
    ApplyOutcome.UNREACHABLE: "service unreachable",
}

_THUMB_STYLE = """
QPushButton {
    background-color: #17191D;
    border: 2px solid #2C313A;
    border-radius: 6px;
    padding: 2px;
}
QPushButton:hover { border-color: #556070; }
QPushButton:checked { border-color: #44D62C; background-color: #152414; }
"""

_PILL_STYLE = """
QFrame#LayerPill {
    background-color: #17191D;
    border: 1px solid #30353E;
    border-radius: 16px;
}
"""

_STD_STYLE = """
QPushButton {
    background: transparent; color: #B4BCC8; border: none;
    border-radius: 13px; padding: 5px 18px; font-weight: 600;
}
QPushButton:hover { color: #FFFFFF; }
QPushButton:checked { background: #44D62C; color: #090909; font-weight: bold; }
"""

_HYP_STYLE = """
QPushButton {
    background: transparent; color: #B4BCC8; border: none;
    border-radius: 13px; padding: 5px 18px; font-weight: 600;
}
QPushButton:hover { color: #FFFFFF; }
QPushButton:checked { background: #38BDF8; color: #090909; font-weight: bold; }
"""


class ButtonsPage(QWidget):
    """Synapse 4-style visual button & side-plate remapping page."""

    model_changed = Signal()
    apply_finished = Signal()

    def __init__(self, presenter: GuiPresenter, model: ServiceModel, run: Runner) -> None:
        super().__init__()
        self.presenter = presenter
        self.model = model
        self._run = run
        self.profile_id = ""
        self._plate_layout = 12
        self._observed_plate: int | None = None
        self._layer = "standard"
        self._loaded_document: str | None = None
        self._pending_document: str | None = None
        self._dirty_deferred = False
        self._loaded_actions: dict[LogicalControlId, Action | None] = {}
        self._draft_actions: dict[LogicalControlId, Action | None] = {}

        self.apply_finished.connect(self._finish_apply, Qt.ConnectionType.QueuedConnection)
        self.model.add_listener(self.model_changed.emit)
        self.model_changed.connect(self._on_model_changed, Qt.ConnectionType.QueuedConnection)

        self.canvas = SynapseMouseCanvas()
        self.canvas.control_selected.connect(self.select_control)

        self.drawer = SynapseBindingDrawer()
        self.drawer.action_edited.connect(self._on_drawer_edited)
        self.drawer.apply_requested.connect(self._apply)
        self.drawer.discard_requested.connect(self.discard_changes)
        self.drawer.closed.connect(lambda: self.canvas.set_selected(None))

        # Bottom view thumbnail strip
        self._view_buttons: dict[str, QPushButton] = {}
        self._view_tips: dict[str, str] = {}
        self._view_group = QButtonGroup(self)
        self._view_group.setExclusive(True)
        thumb_row = QHBoxLayout()
        thumb_row.setSpacing(8)
        thumb_row.addStretch()
        for mode, tip in (
            ("top", "Top View"),
            ("plate_2", "2-Button Plate"),
            ("plate_6", "6-Button Plate"),
            ("plate_12", "12-Button Plate"),
        ):
            btn = QPushButton()
            btn.setCheckable(True)
            btn.setToolTip(tip)
            btn.setFixedSize(56, 56)
            btn.setStyleSheet(_THUMB_STYLE)
            btn.setChecked(mode == "top")
            btn.clicked.connect(lambda _c=False, m=mode: self.set_view_mode(m))
            self._view_group.addButton(btn)
            self._view_buttons[mode] = btn
            self._view_tips[mode] = tip
            thumb_row.addWidget(btn)
        thumb_row.addStretch()
        self._refresh_thumbnails()

        # Standard | Hypershift pill
        pill = QFrame()
        pill.setObjectName("LayerPill")
        pill.setStyleSheet(_PILL_STYLE)
        pill_layout = QHBoxLayout(pill)
        pill_layout.setContentsMargins(3, 3, 3, 3)
        pill_layout.setSpacing(2)
        self._layer_group = QButtonGroup(self)
        self._layer_group.setExclusive(True)
        self.standard_button = QPushButton("Standard")
        self.standard_button.setCheckable(True)
        self.standard_button.setChecked(True)
        self.standard_button.setStyleSheet(_STD_STYLE)
        self.standard_button.clicked.connect(lambda: self.set_layer("standard"))
        self.hypershift_button = QPushButton("Hypershift")
        self.hypershift_button.setCheckable(True)
        self.hypershift_button.setStyleSheet(_HYP_STYLE)
        self.hypershift_button.clicked.connect(lambda: self.set_layer("hypershift"))
        self._layer_group.addButton(self.standard_button)
        self._layer_group.addButton(self.hypershift_button)
        pill_layout.addWidget(self.standard_button)
        pill_layout.addWidget(self.hypershift_button)
        layer_row = QHBoxLayout()
        layer_row.addStretch()
        layer_row.addWidget(pill)
        layer_row.addStretch()

        # Slim bottom status/apply footer
        self.status_label = QLabel("")
        self.status_label.setStyleSheet("color: #A0A8B4;")
        self.discard_button = QPushButton("Discard")
        self.discard_button.setEnabled(False)
        self.discard_button.clicked.connect(self.discard_changes)
        self.apply_button = QPushButton("Apply")
        self.apply_button.setProperty("primary", True)
        self.apply_button.setEnabled(False)
        self.apply_button.clicked.connect(self._apply)
        footer = QHBoxLayout()
        footer.setContentsMargins(10, 4, 10, 4)
        footer.addWidget(self.status_label, 1)
        footer.addWidget(self.discard_button)
        footer.addWidget(self.apply_button)

        center = QVBoxLayout()
        center.setContentsMargins(0, 0, 0, 0)
        center.setSpacing(8)
        center.addWidget(self.canvas, 1)
        center.addLayout(thumb_row)
        center.addLayout(layer_row)
        center.addLayout(footer)

        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addLayout(center, 1)
        outer.addWidget(self.drawer)

        self._on_model_changed()

    def set_view_mode(self, mode: str) -> None:
        self.canvas.set_view_mode(mode)
        btn = self._view_buttons.get(mode)
        if btn is not None:
            btn.setChecked(True)

    def set_layer(self, layer: str) -> None:
        normalized = "hypershift" if layer == "hypershift" else "standard"
        if normalized == self._layer:
            return
        self._layer = normalized
        if normalized == "hypershift":
            self.hypershift_button.setChecked(True)
        else:
            self.standard_button.setChecked(True)
        self.canvas.set_layer(normalized)
        self._loaded_actions = {}
        self._draft_actions = {}
        self._loaded_document = None
        self.drawer.hide()
        self.canvas.set_selected(None)
        self._on_model_changed()

    def select_control(self, control_id: str) -> None:
        cid = cast(LogicalControlId, control_id)
        self.canvas.set_selected(control_id)
        self.drawer.show_control(
            control_id,
            self._draft_actions.get(cid),
            layer=self._layer,
            dirty=self.has_unsaved_changes(),
            status=self.status_label.text(),
        )

    def has_unsaved_changes(self) -> bool:
        return self._draft_actions != self._loaded_actions

    def discard_changes(self) -> None:
        self._draft_actions = dict(self._loaded_actions)
        self.canvas.set_actions(cast("dict[str, Action | None]", self._draft_actions))
        selected = self.canvas.selected_control()
        if selected is not None and not self.drawer.isHidden():
            self.drawer.show_control(
                selected,
                self._draft_actions.get(cast(LogicalControlId, selected)),
                layer=self._layer,
                dirty=False,
                status="",
            )
        self._sync_dirty()

    def _refresh_thumbnails(self) -> None:
        active_mode = f"plate_{self._plate_layout}"
        attached = self.model.snapshot.observed.attached_plate if self.model.snapshot else None
        for mode, btn in self._view_buttons.items():
            is_attached = attached is not None and mode == f"plate_{attached}"
            pix = render_view_thumbnail(
                mode, active_plate=(mode == active_mode), attached_plate=is_attached
            )
            btn.setIcon(QIcon(pix))
            btn.setIconSize(QSize(50, 50))
            base_tip = self._view_tips.get(mode, "")
            btn.setToolTip(f"{base_tip} (Hardware attached)" if is_attached else base_tip)

    def _on_model_changed(self) -> None:
        attached = self.model.snapshot.observed.attached_plate if self.model.snapshot else None
        if attached != self._observed_plate:
            self._observed_plate = attached
            self._refresh_thumbnails()
        document = self.model.configuration_document
        if document is None:
            self.status_label.setText(self.model.apply_status or "")
            return
        try:
            configuration = parse_toml(document)
        except ConfigValidationError:
            self.status_label.setText("service configuration is unreadable")
            return
        if document != self._loaded_document:
            self._loaded_document = document
            if self.has_unsaved_changes() and document != self._pending_document:
                self._dirty_deferred = True
                self.status_label.setText(f"Unsaved bindings retained for {self.profile_id}")
                return
            self._pending_document = None
            self._load(configuration)
            return
        if self.has_unsaved_changes() and configuration.active_profile != self.profile_id:
            self.status_label.setText(f"Unsaved bindings retained for {self.profile_id}")
            return
        self.status_label.setText(self.model.apply_status or "")

    def _load(self, configuration: Configuration) -> None:
        self._dirty_deferred = False
        profile = configuration.profile(configuration.active_profile)
        self.profile_id = configuration.active_profile
        if profile.plate_layout != self._plate_layout:
            self._plate_layout = profile.plate_layout
            self._refresh_thumbnails()
        self.drawer.set_macros(tuple(mid for mid, _ in configuration.macros))
        layer_bindings = (
            profile.bindings.hypershift if self._layer == "hypershift" else profile.bindings
        )
        self._loaded_actions = {
            cid: (action_for_control(layer_bindings, cid) if layer_bindings is not None else None)
            for cid in _ALL_CONTROLS
        }
        self._draft_actions = dict(self._loaded_actions)
        self.canvas.set_actions(cast("dict[str, Action | None]", self._draft_actions))
        selected = self.canvas.selected_control()
        if selected is not None and not self.drawer.isHidden():
            self.drawer.show_control(
                selected,
                self._draft_actions.get(cast(LogicalControlId, selected)),
                layer=self._layer,
                dirty=False,
                status="",
            )
        self._sync_dirty()

    def _on_drawer_edited(self, control_id: str, action: object) -> None:
        cid = cast(LogicalControlId, control_id)
        self._draft_actions[cid] = cast(Action | None, action)
        self.canvas.set_actions(cast("dict[str, Action | None]", self._draft_actions))
        self._sync_dirty()

    def _sync_dirty(self) -> None:
        dirty = self.has_unsaved_changes()
        if not dirty and self._dirty_deferred and self._loaded_document is not None:
            try:
                configuration = parse_toml(self._loaded_document)
            except ConfigValidationError:
                pass
            else:
                self._load(configuration)
                return
        self.apply_button.setEnabled(dirty)
        self.discard_button.setEnabled(dirty)
        if dirty or self.model.apply_status is None:
            self.status_label.setText("unsaved changes" if dirty else "")
        self.drawer.set_dirty_state(dirty=dirty, status=self.status_label.text())

    def _apply(self) -> None:
        document = self.model.configuration_document
        if document is None:
            self.model.set_apply_status("service unreachable")
            return
        replacements: dict[LogicalControlId, Action | None] = {
            cid: action
            for cid, action in self._draft_actions.items()
            if action != self._loaded_actions.get(cid)
        }
        try:
            edit_fn = set_hypershift_bindings if self._layer == "hypershift" else set_bindings
            updated = edit_fn(document, self.profile_id, replacements)
        except (ConfigValidationError, KeyError) as exc:
            self.model.set_apply_status(f"rejected: {exc}")
            self.status_label.setText(f"rejected: {exc}")
            self.drawer.set_dirty_state(dirty=self.has_unsaved_changes(), status=f"rejected: {exc}")
            return
        self._pending_document = updated
        self.setEnabled(False)
        self.model.set_apply_status("applying...")
        self.status_label.setText("applying...")
        self._run(lambda: self._apply_document(updated))

    async def _apply_document(self, document: str) -> None:
        outcome = await self.presenter.apply_configuration(document)
        self.model.set_apply_status(_OUTCOME_TEXT[outcome])
        if outcome is not ApplyOutcome.APPLIED:
            self._pending_document = None
        self.apply_finished.emit()
        if outcome is ApplyOutcome.STALE:
            await self.presenter.refresh()

    def _finish_apply(self) -> None:
        self.setEnabled(True)
