"""Tests for Part 4: Manual macro authoring, step reordering, and standalone import/export."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from pathlib import Path
from typing import cast

import pytest
from PySide6.QtWidgets import QApplication

from naga_control.config import dump_toml, parse_toml
from naga_control.domain import ConfigValidationError, default_configuration
from naga_control.domain.macros import (
    DelayStep,
    KeyStep,
    MacroDefinition,
    MouseButtonStep,
    MouseMoveStep,
)
from naga_control.gui.macro_editors import (
    disambiguate_macro_id,
    export_macro_document,
    import_macro_document,
)
from naga_control.gui.macro_step_dialog import MacroStepDialog, build_steps_from_spec
from naga_control.gui.macros_page import MacrosPage
from naga_control.gui.models import ServiceModel
from naga_control.gui.presenter import GuiPresenter
from naga_control.gui.worker import CoroFactory


def test_standalone_macro_export_import_and_disambiguation() -> None:
    macro = MacroDefinition(
        display_name="Burst Combo",
        steps=(
            KeyStep("left_ctrl", True),
            DelayStep(15),
            MouseButtonStep("left", True),
            MouseMoveStep(12, -8),
            MouseButtonStep("left", False),
            KeyStep("left_ctrl", False),
        ),
        delay_mode="jitter",
        fixed_delay_ms=25,
        jitter_ms=5,
    )
    exported = export_macro_document("combo", macro)
    imported_id, imported_macro = import_macro_document(exported)
    assert imported_id == "combo"
    assert imported_macro == macro

    assert disambiguate_macro_id("combo", {"combo"}) == "combo_imported"
    assert disambiguate_macro_id("combo", {"combo", "combo_imported"}) == "combo_imported_2"
    collided_id, _ = import_macro_document(exported, {"combo", "combo_imported"})
    assert collided_id == "combo_imported_2"

    full_cfg = replace(default_configuration(), macros=(("from_cfg", macro),))
    cfg_id, cfg_macro = import_macro_document(dump_toml(full_cfg), {"from_cfg"})
    assert cfg_id == "from_cfg_imported"
    assert cfg_macro == macro

    with pytest.raises(ConfigValidationError):
        import_macro_document("not = [valid")
    with pytest.raises(ConfigValidationError, match="schema_version"):
        import_macro_document(
            'schema_version = 2\nmacro_id = "x"\n[macro]\ndisplay_name = "X"\nsteps = []\n'
        )


def test_build_steps_from_spec_and_dialog() -> None:
    assert build_steps_from_spec("key", key_text="a", action_mode="tap", delay_ms=40) == (
        KeyStep("a", True),
        DelayStep(40),
        KeyStep("a", False),
    )
    assert build_steps_from_spec("key", key_text="left_ctrl+c", action_mode="tap", delay_ms=30) == (
        KeyStep("left_ctrl", True),
        KeyStep("c", True),
        DelayStep(30),
        KeyStep("c", False),
        KeyStep("left_ctrl", False),
    )
    assert build_steps_from_spec("key", key_text="space", action_mode="release") == (
        KeyStep("space", False),
    )
    with pytest.raises(ConfigValidationError):
        build_steps_from_spec("key", key_text="left_ctrl+c", action_mode="press")

    assert build_steps_from_spec(
        "mouse_button", button="right", action_mode="tap", delay_ms=25
    ) == (
        MouseButtonStep("right", True),
        DelayStep(25),
        MouseButtonStep("right", False),
    )
    assert build_steps_from_spec("delay", delay_ms=120) == (DelayStep(120),)
    assert build_steps_from_spec("mouse_move", dx=15, dy=-5) == (MouseMoveStep(15, -5),)
    with pytest.raises(ConfigValidationError):
        build_steps_from_spec("mouse_move", dx=0, dy=0)

    app = QApplication.instance() or QApplication([])
    del app

    add_dialog = MacroStepDialog()
    add_dialog.kind_combo.setCurrentIndex(add_dialog.kind_combo.findData("mouse_move"))
    add_dialog.dx_spin.setValue(0)
    add_dialog.dy_spin.setValue(0)
    add_dialog._on_accept()  # type: ignore[attr-defined]
    assert not add_dialog.error_label.isHidden()
    assert "non-zero" in add_dialog.error_label.text()
    assert add_dialog.result_steps() == ()

    add_dialog.dx_spin.setValue(20)
    add_dialog.dy_spin.setValue(-10)
    add_dialog._on_accept()  # type: ignore[attr-defined]
    assert add_dialog.result_steps() == (MouseMoveStep(20, -10),)

    edit_dialog = MacroStepDialog(initial_step=MouseMoveStep(12, -4))
    assert edit_dialog.kind_combo.currentData() == "mouse_move"
    assert edit_dialog.dx_spin.value() == 12
    assert edit_dialog.dy_spin.value() == -4
    edit_dialog.dy_spin.setValue(8)
    edit_dialog._on_accept()  # type: ignore[attr-defined]
    assert edit_dialog.result_steps() == (MouseMoveStep(12, 8),)


def test_macros_page_manual_authoring_reordering_and_file_io(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication([])
    del app

    applied_docs: list[str] = []
    model = ServiceModel()
    model.apply_configuration(1, dump_toml(default_configuration()))

    class _FakePresenter:
        async def apply_configuration(self, document: str) -> None:
            applied_docs.append(document)
            rev = (model.configuration_revision or 0) + 1
            model.apply_configuration(rev, document)

    def _run(fn: CoroFactory) -> None:
        asyncio.run(fn())

    page = MacrosPage(cast(GuiPresenter, _FakePresenter()), model, _run)
    page.new_button.click()
    assert page.id_edit.text() == "macro_1"
    assert page.steps_list.count() == 1

    page.id_edit.setText("custom_burst")
    page.name_edit.setText("Custom Burst")
    assert page.insert_steps((KeyStep("a", True), KeyStep("a", False)))
    assert page.replace_step(0, DelayStep(25))
    assert page.steps_list.count() == 3

    # Move step 1 (Key a down) up to index 0, then back down to index 1.
    page.steps_list.setCurrentRow(1)
    page.move_up_button.click()
    assert page.steps_list.currentRow() == 0
    assert page.steps_list.item(0).text() == "Key a down"
    page.move_down_button.click()
    assert page.steps_list.currentRow() == 1
    assert page.steps_list.item(0).text() == "Delay 25 ms"

    page.save_button.click()
    assert applied_docs
    saved_cfg = parse_toml(applied_docs[-1])
    macro_ids = [mid for mid, _ in saved_cfg.macros]
    assert macro_ids == ["custom_burst"]
    assert saved_cfg.macro("custom_burst") == MacroDefinition(
        display_name="Custom Burst",
        steps=(DelayStep(25), KeyStep("a", True), KeyStep("a", False)),
    )

    export_path = tmp_path / "burst.toml"
    page.export_macro_to_path(export_path)
    assert export_path.is_file()

    page.import_macro_from_path(export_path)
    imported_cfg = parse_toml(applied_docs[-1])
    assert [mid for mid, _ in imported_cfg.macros] == ["custom_burst", "custom_burst_imported"]
    assert imported_cfg.macro("custom_burst_imported") == saved_cfg.macro("custom_burst")
