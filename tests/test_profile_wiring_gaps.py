"""Tests for end-to-end Pin Profile D-Bus/snapshot sync and Profile Import/Export."""

from __future__ import annotations

import os
from dataclasses import replace
from typing import cast

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from gui_support import make_presenter, sync_run
from PySide6.QtWidgets import QApplication

from naga_control.adapters.compositor.hyprland import HyprlandAutoProfileMonitor
from naga_control.adapters.hidraw.plate_monitor import HidrawPlateMonitor
from naga_control.config import dump_toml, parse_toml
from naga_control.domain.actions import MacroAction, MouseButtonAction
from naga_control.domain.defaults import default_configuration
from naga_control.domain.macros import KeyStep, MacroDefinition
from naga_control.domain.profiles import Profile
from naga_control.gui.editors import export_profile_document, import_profile_document, set_bindings
from naga_control.gui.models import parse_snapshot
from naga_control.gui.synapse_profile_bar import SynapseProfileBar
from naga_control.gui.tray_icon import TrayIcon
from naga_control.service.runtime import NagaService


@pytest.fixture(scope="module")
def qapp() -> object:
    return cast(QApplication, QApplication.instance() or QApplication([]))


def test_service_set_profile_pinned_updates_monitors_and_snapshot() -> None:
    class _StubWorker:
        async def start(self) -> None:
            pass

        async def stop(self) -> None:
            pass

        def mark_topology_stale(self) -> None:
            pass

    svc = NagaService(lambda: (), default_configuration, _StubWorker(), lambda _c, _cfg: None)  # type: ignore[arg-type]
    hypr = HyprlandAutoProfileMonitor(svc)
    plate = HidrawPlateMonitor(svc)
    svc.add_pin_listener(hypr.set_pinned)
    svc.add_pin_listener(plate.set_pinned)

    assert svc.snapshot()["profile_pinned"] is False
    assert svc.set_profile_pinned(True) is True
    assert hypr.pinned is True
    assert plate.pinned is True
    assert svc.snapshot()["profile_pinned"] is True

    assert svc.set_profile_pinned(False) is False
    assert hypr.pinned is False
    assert plate.pinned is False
    assert svc.snapshot()["profile_pinned"] is False


def test_export_and_import_profile_roundtrip_and_deduplicates_id() -> None:
    base = default_configuration()
    macro = MacroDefinition(display_name="Burst", steps=(KeyStep("a", True), KeyStep("a", False)))
    cfg = replace(base, macros=(("burst", macro),))
    doc = set_bindings(
        dump_toml(cfg),
        "default",
        {"top_front": MacroAction("burst"), "top_rear": MouseButtonAction("middle")},
    )
    cfg2 = parse_toml(doc)
    prof = replace(cfg2.profile("default"), display_name="Raid", trigger_plate=12)
    doc = dump_toml(replace(cfg2, profiles=(("default", prof),)))

    exported = export_profile_document(doc, "default")
    imported_doc = import_profile_document(doc, exported)
    parsed = parse_toml(imported_doc)
    assert "default-imported" in {pid for pid, _ in parsed.profiles}
    assert parsed.active_profile == "default-imported"
    imported_prof: Profile = parsed.profile("default-imported")
    assert imported_prof.display_name == "Raid"
    assert imported_prof.trigger_plate == 12
    assert imported_prof.bindings.action_for("top_front", 12) == MacroAction("burst")


def test_profile_bar_and_tray_sync_with_snapshot_profile_pinned(qapp: QApplication) -> None:
    doc = dump_toml(default_configuration())
    presenter, model, _client = make_presenter(doc)
    bar = SynapseProfileBar(presenter, model, sync_run)
    tray = TrayIcon(
        model,
        toggle_window=lambda: None,
        select_profile=lambda _pid: None,
        change_scroll=lambda _mode, _acc, _smart: None,
        quit_app=lambda: None,
    )
    sync_run(presenter.refresh)
    qapp.processEvents()

    assert not bar.pin_button.isChecked()
    assert not tray.pin_profile_action.isChecked()

    view = parse_snapshot(
        '{"status":"available","generation":2,"transport":"hyperspeed","error":null,'
        '"calibrating":false,"desired_mode":"software","observed_mode":"software",'
        '"mode_ready":true,"profile_pinned":true,"observed":{}}'
    )
    model.apply_snapshot(view)
    qapp.processEvents()

    assert bar.pin_button.isChecked()
    assert "Pinned" in bar.badge_label.text()
    assert tray.pin_profile_action.isChecked()

    bar.close()
    bar.deleteLater()
    tray.icon.hide()
    tray.icon.deleteLater()
    qapp.processEvents()
