"""Chord inference and multi-modifier keyboard binding tests for SynapseButtonsPage."""

import os
from collections.abc import Iterator
from typing import cast

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from gui_buttons_fakes import FakeClient, opened, sync_run
from PySide6.QtWidgets import QApplication

from naga_control.config import parse_toml
from naga_control.domain.actions import KeyComboAction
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


@pytest.mark.parametrize(
    ("text", "expected_mods", "expected_key"),
    [
        ("left_ctrl+left_shift+8", ("left_ctrl", "left_shift"), "8"),
        ("left_ctrl+left_shift+tab", ("left_ctrl", "left_shift"), "tab"),
        ("left_alt+f4", ("left_alt",), "f4"),
    ],
)
def test_keyboard_function_parses_chords_and_applies(
    qapp: QApplication, text: str, expected_mods: tuple[str, ...], expected_key: str
) -> None:
    page, client = _page(qapp)
    page.select_control("top_front")
    page.drawer.category_box.setCurrentIndex(page.drawer.category_box.findData("keyboard"))
    page.drawer.key_edit.setText(text)
    page.drawer.key_edit.textEdited.emit(text)
    qapp.processEvents()

    page.apply_button.click()
    qapp.processEvents()

    assert client.applied != []
    cfg = parse_toml(client.applied[0])
    binding = cfg.profile(cfg.active_profile).bindings.action_for("top_front", 12)
    assert binding == KeyComboAction(modifiers=expected_mods, key=expected_key)
    assert page.status_label.text() == "applied"
