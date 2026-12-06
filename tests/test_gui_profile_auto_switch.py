"""Tests for SynapseProfileBar, ProfileAutoSwitchDialog, ButtonsPage reload, and TrayIcon."""

from __future__ import annotations

import os
from dataclasses import replace
from typing import cast

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from gui_support import make_presenter, sync_run
from PySide6.QtWidgets import QApplication

from naga_control.config import dump_toml, parse_toml
from naga_control.domain.actions import MouseButtonAction
from naga_control.domain.defaults import default_configuration
from naga_control.gui.buttons_page import ButtonsPage
from naga_control.gui.editors import duplicate_profile, set_bindings
from naga_control.gui.synapse_profile_bar import SynapseProfileBar
from naga_control.gui.synapse_profile_dialog import ProfileAutoSwitchDialog
from naga_control.gui.tray_icon import TrayIcon


@pytest.fixture(scope="module")
def qapp() -> object:
    return cast(QApplication, QApplication.instance() or QApplication([]))


def test_synapse_profile_bar_switches_creates_fresh_and_edits(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    base = default_configuration()
    # Customize default profile's top_front binding so we can verify "New Profile" starts fresh
    doc = set_bindings(
        dump_toml(base),
        base.active_profile,
        {"top_front": MouseButtonAction("middle")},
    )
    doc = duplicate_profile(doc, base.active_profile, "gaming", "Gaming")
    presenter, model, client = make_presenter(doc)
    bar = SynapseProfileBar(presenter, model, sync_run)
    sync_run(presenter.refresh)
    qapp.processEvents()

    switched: list[str] = []
    bar.activate_requested.connect(switched.append)
    bar.profile_box.setCurrentIndex(bar.profile_box.findData("gaming"))
    qapp.processEvents()
    assert switched == ["gaming"]

    # New Profile creates fresh default bindings (not copying customized top_front) and activates it
    def _fake_prompt(*_args: object) -> str:
        return "fresh-work"

    monkeypatch.setattr(bar, "_prompt", _fake_prompt)
    bar.new_action.trigger()
    qapp.processEvents()
    saved = parse_toml(client.document)
    assert saved.active_profile == "fresh-work"
    assert saved.profile("fresh-work").bindings.action_for("top_front", 12) is None

    # Set Default works
    bar.default_action.trigger()
    qapp.processEvents()
    assert parse_toml(client.document).default_profile == "fresh-work"
    assert "Default" in bar.badge_label.text()

    # ProfileAutoSwitchDialog saves plate_layout, trigger_plate, and auto_match
    dlg = ProfileAutoSwitchDialog("fresh-work", parse_toml(client.document).profile("fresh-work"))
    dlg.plate_box.setCurrentIndex(dlg.plate_box.findData(6))
    dlg.trigger_plate_box.setCurrentIndex(dlg.trigger_plate_box.findData(6))
    dlg.auto_match_editor.class_edit.setText("code")
    dlg.auto_match_editor.add_button.click()
    assert dlg.selected_plate() == 6
    assert dlg.selected_trigger_plate() == 6
    assert len(dlg.selected_rules()) == 1
    dlg.close()

    bar.close()
    bar.deleteLater()
    qapp.processEvents()


def test_buttons_page_refreshes_open_drawer_on_profile_switch(qapp: QApplication) -> None:
    base = default_configuration()
    doc = set_bindings(
        dump_toml(base),
        base.active_profile,
        {"top_front": MouseButtonAction("middle")},
    )
    doc = duplicate_profile(doc, base.active_profile, "fps", "FPS")
    doc = set_bindings(doc, "fps", {"top_front": MouseButtonAction("right")})

    presenter, model, _client = make_presenter(doc)
    page = ButtonsPage(presenter, model, sync_run)
    sync_run(presenter.refresh)
    qapp.processEvents()

    page.select_control("top_front")
    assert page.drawer.category_box.currentData() == "mouse_button"
    assert page.drawer.mouse_box.currentText() == "middle"

    # Switch active profile in model -> open drawer must immediately show "right"
    cfg = parse_toml(doc)
    switched_doc = dump_toml(replace(cfg, active_profile="fps", revision=cfg.revision + 1))
    model.apply_configuration(cfg.revision + 1, switched_doc)
    qapp.processEvents()
    assert page.profile_id == "fps"
    assert page.drawer.mouse_box.currentText() == "right"

    page.close()
    page.deleteLater()
    qapp.processEvents()


def test_tray_icon_rebuild_keeps_pin_profile_action(qapp: QApplication) -> None:
    base = default_configuration()
    doc = duplicate_profile(dump_toml(base), base.active_profile, "fps", "FPS")
    _presenter, model, _client = make_presenter(doc)
    tray = TrayIcon(
        model,
        toggle_window=lambda: None,
        select_profile=lambda _pid: None,
        change_scroll=lambda _mode, _acc, _smart: None,
        quit_app=lambda: None,
    )
    qapp.processEvents()

    cfg = parse_toml(doc)
    doc2 = dump_toml(
        replace(
            cfg,
            revision=cfg.revision + 1,
            profiles=(
                (cfg.active_profile, replace(cfg.profile(cfg.active_profile), trigger_plate=6)),
                ("fps", cfg.profile("fps")),
            ),
        )
    )
    model.apply_configuration(cfg.revision + 1, doc2)
    qapp.processEvents()

    assert tray.pin_profile_action.isCheckable()
    assert tray.pin_profile_action in tray.profile_menu.actions()
    assert "Auto-switch: 6-button plate" in tray.profile_actions[cfg.active_profile].toolTip()

    tray.icon.hide()
    tray.icon.deleteLater()
    qapp.processEvents()
    del _client
