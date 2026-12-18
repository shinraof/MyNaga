"""Unit tests for Part 1 GUI wiring, rotation calibrator, DPI link, and battery OSD."""

from __future__ import annotations

import os
from collections.abc import Iterator
from typing import cast

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from gui_support import make_presenter, sync_run
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from naga_control.config import parse_toml
from naga_control.domain.defaults import default_configuration
from naga_control.domain.hardware import HardwareDpiStage, HardwareState
from naga_control.gui.buttons_page import ButtonsPage
from naga_control.gui.dpi_page import DpiPage
from naga_control.gui.models import parse_snapshot
from naga_control.gui.mouse_settings_page import MouseSettingsPage
from naga_control.gui.overview_page import OverviewPage
from naga_control.gui.rotation_calibrator import compute_calibrated_angle
from naga_control.gui.tray_icon import overlay_battery, tray_icon_path
from naga_control.service.notifications import LowBatteryAlertTracker


@pytest.fixture(scope="module")
def qapp() -> Iterator[QApplication]:
    app = QApplication.instance() or QApplication([])
    yield cast(QApplication, app)


def test_compute_calibrated_angle_and_rotation_settings_roundtrip(qapp: QApplication) -> None:
    assert compute_calibrated_angle(0, 10.0, 5.0) is None
    assert compute_calibrated_angle(0, 100.0, -100.0) == 44
    assert compute_calibrated_angle(10, 100.0, 0.0) == 10

    presenter, model, client = make_presenter("")
    page = MouseSettingsPage(presenter, model, sync_run)
    sync_run(presenter.refresh)
    qapp.processEvents()
    try:
        page.rotation_calibrator.angle_calibrated.emit(12)
        assert page.rotation_spin.value() == 12
        assert page.rotation_slider.value() == 12
        assert page.has_unsaved_changes()
        page.apply_button.click()
        qapp.processEvents()
        assert len(client.applied) == 1
        assert parse_toml(client.applied[0][1]).profile("default").sensor_rotation_angle == 12
    finally:
        page.close()
        page.deleteLater()
        qapp.processEvents()


def test_dpi_link_xy_mirrors_x_and_hides_y_controls(qapp: QApplication) -> None:
    presenter, model, _client = make_presenter("")
    page = DpiPage(presenter, model, sync_run)
    sync_run(presenter.refresh)
    qapp.processEvents()
    try:
        page.link_xy_check.setChecked(True)
        assert page.rows[0].y_spin.isHidden()
        assert page.rows[0].y_label.isHidden()
        page.rows[0].x_spin.setValue(2400)
        assert page.rows[0].y_spin.value() == 2400
    finally:
        page.close()
        page.deleteLater()
        qapp.processEvents()


def test_attached_plate_shown_in_overview_and_buttons_page(qapp: QApplication) -> None:
    snap_doc = (
        '{"status":"available","generation":1,"transport":"hyperspeed","error":null,'
        '"observed":{"attached_plate":6,"battery_percent":85.0,"charging":false}}'
    )
    snap = parse_snapshot(snap_doc)
    assert snap.observed.attached_plate == 6

    presenter, model, _client = make_presenter("")
    overview = OverviewPage(presenter, model, sync_run)
    buttons = ButtonsPage(presenter, model, sync_run)
    sync_run(presenter.refresh)
    model.apply_snapshot(snap)
    qapp.processEvents()
    try:
        assert overview.attached_plate_label.text() == "6-button"
        assert "(Hardware attached)" in buttons._view_buttons["plate_6"].toolTip()  # pyright: ignore[reportPrivateUsage]
        assert "(Hardware attached)" not in buttons._view_buttons["plate_12"].toolTip()  # pyright: ignore[reportPrivateUsage]
    finally:
        overview.close()
        buttons.close()
        overview.deleteLater()
        buttons.deleteLater()
        qapp.processEvents()


def test_tray_battery_color_and_low_battery_osd_hysteresis(qapp: QApplication) -> None:
    base = QImage(str(tray_icon_path()))
    low_img = overlay_battery(base, 15, charging=False)
    chg_img = overlay_battery(base, 15, charging=True)
    assert low_img != chg_img

    sent: list[tuple[str, str, str]] = []

    class _FakeNotifier:
        def notify(self, category: str, summary: str, body: str) -> None:
            sent.append((category, summary, body))

    def _state(pct: float, *, charging: bool = False) -> HardwareState:
        return HardwareState(
            status="available",
            generation=1,
            transport="hyperspeed",
            dpi=HardwareDpiStage(800, 800),
            dpi_stages=(HardwareDpiStage(800, 800),),
            active_dpi_stage=1,
            max_dpi=50000,
            scroll_mode="tactile",
            scroll_mode_options=("tactile",),
            scroll_acceleration=False,
            scroll_smart_reel=False,
            battery_percent=pct,
            charging=charging,
        )

    cfg = default_configuration()  # threshold = 20
    tracker = LowBatteryAlertTracker()
    notifier = _FakeNotifier()

    tracker.check(notifier, _state(20.0), cfg)
    tracker.check(notifier, _state(18.0), cfg)
    assert len(sent) == 1
    assert sent[0][0] == "battery"

    # Hysteresis: 24% (< 20 + 5) does not re-arm; 25% (>= 20 + 5) re-arms.
    tracker.check(notifier, _state(24.0), cfg)
    tracker.check(notifier, _state(19.0), cfg)
    assert len(sent) == 1

    tracker.check(notifier, _state(25.0), cfg)
    tracker.check(notifier, _state(19.0), cfg)
    assert len(sent) == 2

    # Charging resets alert state.
    tracker.check(notifier, _state(19.0, charging=True), cfg)
    tracker.check(notifier, _state(19.0, charging=False), cfg)
    assert len(sent) == 3
