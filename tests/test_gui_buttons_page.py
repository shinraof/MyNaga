"""Tests for the Synapse 4-inspired ButtonsPage and SynapseBindingDrawer."""

import os
from collections.abc import Iterator
from typing import cast

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from gui_buttons_fakes import FakeClient, opened, sync_run
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication

from naga_control.config import parse_toml
from naga_control.domain.actions import (
    DeviceAction,
    DisabledAction,
    DpiClutchAction,
    HypershiftAction,
    KeyAction,
    LaunchAction,
    MouseButtonAction,
)
from naga_control.domain.defaults import default_configuration
from naga_control.gui.buttons_page import ButtonsPage
from naga_control.gui.models import ServiceModel
from naga_control.gui.presenter import GuiPresenter


@pytest.fixture(scope="module")
def qapp() -> Iterator[QApplication]:
    app = QApplication.instance() or QApplication([])
    yield cast(QApplication, app)


def _page(qapp: QApplication) -> tuple[ButtonsPage, FakeClient]:
    client = FakeClient()
    model = ServiceModel()
    presenter = GuiPresenter(model, open_client=lambda: opened(client))
    page = ButtonsPage(presenter, model, sync_run)
    sync_run(presenter.refresh)
    qapp.processEvents()
    return page, client


def test_buttons_page_starts_in_top_view_and_selects_controls(qapp: QApplication) -> None:
    page, _client = _page(qapp)

    assert page.canvas.view_mode() == "top"
    assert page.canvas.layer() == "standard"
    assert page.drawer.isHidden()
    assert not page.apply_button.isEnabled()

    page.select_control("dpi_up")
    qapp.processEvents()
    assert not page.drawer.isHidden()
    assert page.drawer.title_label.text() == "DPI up"
    assert page.drawer.category_box.currentData() == "device"
    assert page.drawer.device_box.currentText() == "dpi_stage_up"


def test_editing_via_drawer_marks_dirty_and_applies(qapp: QApplication) -> None:
    page, client = _page(qapp)

    page.select_control("dpi_up")
    idx = page.drawer.category_box.findData("mouse_button")
    page.drawer.category_box.setCurrentIndex(idx)
    page.drawer.mouse_box.setCurrentText("forward")
    qapp.processEvents()

    assert page.has_unsaved_changes()
    assert page.apply_button.isEnabled()
    assert page.status_label.text() == "unsaved changes"

    page.apply_button.click()
    qapp.processEvents()

    configuration = parse_toml(client.applied[0])
    profile = configuration.profile(configuration.active_profile)
    assert profile.bindings.action_for("dpi_up", profile.plate_layout) == MouseButtonAction(
        "forward"
    )
    assert configuration.revision == default_configuration().revision + 1
    assert page.status_label.text() == "applied"
    assert not page.apply_button.isEnabled()


def test_discard_reverts_draft_actions(qapp: QApplication) -> None:
    page, _client = _page(qapp)

    page.select_control("top_front")
    page.drawer.category_box.setCurrentIndex(page.drawer.category_box.findData("disabled"))
    qapp.processEvents()
    assert page.has_unsaved_changes()

    page.discard_button.click()
    qapp.processEvents()
    assert not page.has_unsaved_changes()
    assert page.drawer.category_box.currentData() == "passthrough"


def test_invalid_keyboard_input_shows_error_and_does_not_apply(qapp: QApplication) -> None:
    page, client = _page(qapp)

    page.select_control("top_front")
    page.drawer.category_box.setCurrentIndex(page.drawer.category_box.findData("keyboard"))
    page.drawer.key_edit.setText("not_a_real_key_token")
    page.drawer.key_edit.textEdited.emit("not_a_real_key_token")
    qapp.processEvents()

    assert "Invalid input:" in page.drawer.status_label.text()
    assert not page.has_unsaved_changes()
    assert client.applied == []


def test_drawer_supports_turbo_clutch_hypershift_launch_and_recorder(qapp: QApplication) -> None:
    page, client = _page(qapp)
    page.show()
    qapp.processEvents()

    # KeyRecorder + Turbo toggle
    page.select_control("ring_finger")
    page.drawer.category_box.setCurrentIndex(page.drawer.category_box.findData("keyboard"))
    page.drawer.key_recorder.click()
    qapp.sendEvent(
        page.drawer.key_recorder,
        QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_F5, Qt.KeyboardModifier.NoModifier),
    )
    page.drawer.turbo_enabled.setChecked(True)
    page.drawer.turbo_hz.setValue(25)
    page.drawer.turbo_mode.setCurrentText("toggle")
    qapp.processEvents()

    # DPI Clutch
    page.select_control("top_front")
    page.drawer.category_box.setCurrentIndex(page.drawer.category_box.findData("dpi_clutch"))
    page.drawer.clutch_x.setValue(400)
    page.drawer.clutch_y.setValue(400)

    # Launch
    page.select_control("top_rear")
    page.drawer.category_box.setCurrentIndex(page.drawer.category_box.findData("launch"))
    page.drawer.launch_edit.setText("kitty")
    page.drawer.launch_edit.textEdited.emit("kitty")

    # Hypershift on side_12_1
    page.set_view_mode("plate_12")
    page.select_control("side_12_1")
    page.drawer.category_box.setCurrentIndex(page.drawer.category_box.findData("hypershift"))
    page.drawer.hypershift_mode.setCurrentText("toggle")

    page.apply_button.click()
    qapp.processEvents()

    cfg = parse_toml(client.applied[0])
    prof = cfg.profile(cfg.active_profile)
    assert prof.bindings.action_for("ring_finger", 12) == KeyAction(
        "f5", turbo_hz=25, turbo_mode="toggle"
    )
    assert prof.bindings.action_for("top_front", 12) == DpiClutchAction(400, 400)
    assert prof.bindings.action_for("top_rear", 12) == LaunchAction("kitty")
    assert prof.bindings.action_for("side_12_1", 12) == HypershiftAction("toggle")
    assert isinstance(prof.bindings.action_for("dpi_up", 12), DeviceAction)
    assert DisabledAction() != KeyAction("a")
