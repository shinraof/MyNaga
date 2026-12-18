"""One atomic editor for sensitivity, scrolling, and lighting settings."""

from dataclasses import replace
from typing import cast

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QGroupBox,
    QHBoxLayout,
    QPushButton,
    QSlider,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from naga_control.config import dump_toml, parse_toml
from naga_control.domain.profiles import Profile
from naga_control.gui.dpi_page import DpiPage
from naga_control.gui.editors import edit_profile
from naga_control.gui.lighting_page import LightingPage
from naga_control.gui.models import ServiceModel
from naga_control.gui.presenter import GuiPresenter
from naga_control.gui.rotation_calibrator import RotationCalibrationStrip
from naga_control.gui.scroll_page import ScrollPage
from naga_control.gui.settings_page import ProfileSettingsPage
from naga_control.gui.two_columns import TwoColumns
from naga_control.gui.worker import Runner


class MouseSettingsPage(ProfileSettingsPage):
    """Own a shared draft and one revision-checked Apply for all three sections."""

    def __init__(self, presenter: GuiPresenter, model: ServiceModel, run: Runner) -> None:
        super().__init__(presenter, model, run)
        self._loading = False
        self._loaded_poll_rate = 1000
        self._loaded_rotation_angle = 0
        self.dpi = DpiPage(presenter, model, run, managed=True)
        self.scroll_section = ScrollPage(presenter, model, run, managed=True)
        self.lighting = LightingPage(presenter, model, run, managed=True)
        self.poll_rate_box = QComboBox()
        for rate in (125, 500, 1000):
            self.poll_rate_box.addItem(f"{rate} Hz", rate)
        self.poll_rate_box.setMaximumWidth(180)
        self.dpi.form.addRow("Polling rate", self.poll_rate_box)

        self.rotation_slider = QSlider(Qt.Orientation.Horizontal)
        self.rotation_slider.setRange(-44, 44)
        self.rotation_spin = QSpinBox()
        self.rotation_spin.setRange(-44, 44)
        self.rotation_spin.setSuffix(" °")
        self.rotation_spin.setMaximumWidth(80)
        self.rotation_reset_button = QPushButton("Reset")
        self.rotation_reset_button.setMaximumWidth(70)
        rotation_row = QHBoxLayout()
        rotation_row.setContentsMargins(0, 0, 0, 0)
        rotation_row.addWidget(self.rotation_slider, 1)
        rotation_row.addWidget(self.rotation_spin)
        rotation_row.addWidget(self.rotation_reset_button)
        self.rotation_calibrator = RotationCalibrationStrip(lambda: self.rotation_spin.value())
        self.dpi.form.addRow("Sensor rotation", rotation_row)
        self.dpi.form.addRow("", self.rotation_calibrator)

        sensitivity = QGroupBox("Sensitivity")
        QVBoxLayout(sensitivity).addWidget(self.dpi)
        scrolling = QGroupBox("Scroll")
        QVBoxLayout(scrolling).addWidget(self.scroll_section)
        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.addWidget(sensitivity)
        left_layout.addWidget(scrolling)
        left_layout.addStretch()
        lighting = QGroupBox("Lighting")
        QVBoxLayout(lighting).addWidget(self.lighting)
        self.columns = TwoColumns(left, lighting)
        column = cast(QVBoxLayout, self.layout())
        column.removeItem(self.form)
        column.insertWidget(1, self.columns, 1)
        column.setAlignment(Qt.AlignmentFlag(0))
        self.header_widget.hide()
        self.apply_button.setText("Apply Settings")
        for section in (self.dpi, self.scroll_section, self.lighting):
            section.dirty_changed.connect(self._check_dirty)
        self.poll_rate_box.currentIndexChanged.connect(self._check_dirty)
        self.rotation_slider.valueChanged.connect(self._on_rotation_slider)
        self.rotation_spin.valueChanged.connect(self._on_rotation_spin)
        self.rotation_reset_button.clicked.connect(lambda: self.rotation_spin.setValue(0))
        self.rotation_calibrator.angle_calibrated.connect(self.rotation_spin.setValue)
        self._on_model_changed()

    def _on_rotation_slider(self, value: int) -> None:
        if self.rotation_spin.value() != value:
            self.rotation_spin.setValue(value)

    def _on_rotation_spin(self, value: int) -> None:
        if self.rotation_slider.value() != value:
            self.rotation_slider.blockSignals(True)
            self.rotation_slider.setValue(value)
            self.rotation_slider.blockSignals(False)
        self._check_dirty()

    def _load(self, profile: Profile) -> None:
        self._loading = True
        try:
            for section in (self.dpi, self.scroll_section, self.lighting):
                section.load_profile(self.profile_id, profile)
            self._loaded_poll_rate = profile.poll_rate
            self.poll_rate_box.setCurrentIndex(self.poll_rate_box.findData(profile.poll_rate))
            self._loaded_rotation_angle = profile.sensor_rotation_angle
            self.rotation_spin.setValue(profile.sensor_rotation_angle)
            self.rotation_slider.setValue(profile.sensor_rotation_angle)
        finally:
            self._loading = False

    def _check_dirty(self) -> None:
        if not self._loading:
            self._set_dirty(
                any(
                    section.has_unsaved_changes()
                    for section in (self.dpi, self.scroll_section, self.lighting)
                )
                or self.poll_rate_box.currentData() != self._loaded_poll_rate
                or self.rotation_spin.value() != self._loaded_rotation_angle
            )

    def _build_document(self, document: str) -> str:
        revision = parse_toml(document).revision
        updated = document
        for section in (self.dpi, self.scroll_section, self.lighting):
            if section.has_unsaved_changes():
                updated = section.build_document(updated)
        if self.poll_rate_box.currentData() != self._loaded_poll_rate:
            rate = cast(int, self.poll_rate_box.currentData())
            updated = edit_profile(
                updated, self.profile_id, lambda profile: replace(profile, poll_rate=rate)
            )
        if self.rotation_spin.value() != self._loaded_rotation_angle:
            angle = self.rotation_spin.value()
            updated = edit_profile(
                updated,
                self.profile_id,
                lambda profile: replace(profile, sensor_rotation_angle=angle),
            )
        # Section transforms compose locally; the service receives exactly one revision.
        return dump_toml(replace(parse_toml(updated), revision=revision + 1))
