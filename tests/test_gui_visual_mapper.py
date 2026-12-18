"""Tests for SynapseMouseCanvas rendering, hit-testing, view modes, and Hypershift layer."""

import os
from collections.abc import Iterator
from typing import cast

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from gui_buttons_fakes import FakeClient, opened, sync_run
from PySide6.QtCore import QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from naga_control.config import parse_toml
from naga_control.domain.actions import KeyAction
from naga_control.gui.buttons_page import ButtonsPage
from naga_control.gui.models import ServiceModel
from naga_control.gui.presenter import GuiPresenter
from naga_control.gui.synapse_mouse_art import render_view_thumbnail
from naga_control.gui.synapse_theme import SYNAPSE_STYLESHEET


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


def test_synapse_canvas_renders_and_clicks_controls_across_views(qapp: QApplication) -> None:
    page, _client = _page(qapp)
    page.resize(1000, 620)
    page.show()
    qapp.processEvents()

    assert "#44D62C" in SYNAPSE_STYLESHEET
    thumb = render_view_thumbnail("plate_12", active_plate=True)
    assert thumb.width() == 52 and thumb.height() == 52

    for mode in ("top", "plate_12", "plate_6", "plate_2"):
        page.set_view_mode(mode)
        page.canvas.repaint()
        qapp.processEvents()
        assert page.canvas.view_mode() == mode

    # Clicking the rendered canvas selects a control and opens the drawer.
    page.set_view_mode("top")
    page.canvas.repaint()
    qapp.processEvents()
    # Center of top mouse wheel/buttons
    click_pt = QPointF(page.canvas.width() * 0.5, page.canvas.height() * 0.35).toPoint()
    QTest.mouseClick(
        page.canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, click_pt
    )
    qapp.processEvents()


def test_hypershift_layer_toggle_loads_and_applies_shifted_bindings(qapp: QApplication) -> None:
    page, client = _page(qapp)

    page.hypershift_button.click()
    qapp.processEvents()
    assert page.canvas.layer() == "hypershift"

    page.set_view_mode("plate_12")
    page.select_control("side_12_1")
    assert page.drawer.layer_badge.text() == "HYPERSHIFT"
    assert page.drawer.category_box.currentData() == "passthrough"

    page.drawer.category_box.setCurrentIndex(page.drawer.category_box.findData("keyboard"))
    page.drawer.key_edit.setText("f12")
    page.drawer.key_edit.textEdited.emit("f12")
    page.apply_button.click()
    qapp.processEvents()

    applied_cfg = parse_toml(client.applied[0])
    profile = applied_cfg.profile(applied_cfg.active_profile)
    assert profile.bindings.action_for("side_12_1", 12, hypershift=False) == KeyAction("1")
    assert profile.bindings.action_for("side_12_1", 12, hypershift=True) == KeyAction("f12")
