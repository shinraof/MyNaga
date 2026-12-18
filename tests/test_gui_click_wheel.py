"""Wheel editing requires a direct click, not merely focus or a programmatic jump."""

from __future__ import annotations

import os
from collections.abc import Iterator
from typing import cast

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QScrollArea, QVBoxLayout, QWidget

from naga_control.gui.click_wheel_combo import ClickWheelComboBox


@pytest.fixture(scope="module")
def qapp() -> Iterator[QApplication]:
    yield cast(QApplication, QApplication.instance() or QApplication([]))


@pytest.fixture
def scroll_host(
    qapp: QApplication,
) -> Iterator[tuple[QScrollArea, ClickWheelComboBox, ClickWheelComboBox]]:
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    content = QWidget()
    layout = QVBoxLayout(content)
    prev_box = ClickWheelComboBox()
    prev_box.addItems(["prev_a", "prev_b", "prev_c"])
    target_box = ClickWheelComboBox()
    target_box.addItems(["opt_1", "opt_2", "opt_3", "opt_4"])
    spacer = QWidget()
    spacer.setMinimumHeight(800)
    layout.addWidget(prev_box)
    layout.addWidget(target_box)
    layout.addWidget(spacer)
    scroll.setWidget(content)
    scroll.resize(400, 300)
    scroll.show()
    scroll.activateWindow()
    assert QTest.qWaitForWindowExposed(scroll)
    qapp.processEvents()
    scroll.setFocus()
    qapp.processEvents()
    yield scroll, prev_box, target_box
    scroll.close()
    scroll.deleteLater()
    qapp.processEvents()


def _wheel(qapp: QApplication, target: QWidget) -> None:
    position = target.rect().center()
    window = target.window()
    handle = window.windowHandle()
    assert handle is not None
    assert window.childAt(target.mapTo(window, position)) is target
    event = QWheelEvent(
        QPointF(target.mapTo(window, position)),
        QPointF(target.mapToGlobal(position)),
        QPoint(),
        QPoint(0, -120),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase,
        False,
    )
    QTest.wheelEvent(handle, event.position(), event.angleDelta(), event.pixelDelta())
    qapp.processEvents()


def _blocked(qapp: QApplication, scroll: QScrollArea, combo: QComboBox) -> None:
    scroll.ensureWidgetVisible(combo)
    qapp.processEvents()
    scrollbar = scroll.verticalScrollBar()
    before_scroll = scrollbar.value()
    assert before_scroll < scrollbar.maximum()
    before_index = combo.currentIndex()
    focus = qapp.focusWidget()
    _wheel(qapp, combo.lineEdit() or combo)
    assert combo.currentIndex() == before_index
    assert qapp.focusWidget() is focus, "Hovering with the wheel must not steal focus"
    assert scrollbar.value() > before_scroll, "Unarmed wheel must scroll the container"


def _click(qapp: QApplication, combo: QComboBox) -> None:
    target = combo.lineEdit() or combo
    QTest.mouseClick(target, Qt.MouseButton.LeftButton, pos=target.rect().center())
    qapp.processEvents()
    if not combo.isEditable():
        assert combo.view().isVisible(), "A direct combo click should open its popup"
        combo.hidePopup()
        qapp.processEvents()
    assert combo.hasFocus(), "Closing the popup should restore focus to the clicked editor"


def test_unfocused_hover_scrolls_without_editing(
    qapp: QApplication,
    scroll_host: tuple[QScrollArea, ClickWheelComboBox, ClickWheelComboBox],
) -> None:
    scroll, _prev, combo = scroll_host
    QTest.mouseMove(combo)
    qapp.processEvents()
    assert not combo.hasFocus()
    _blocked(qapp, scroll, combo)


@pytest.mark.parametrize("focus_method", ["programmatic", "tab"])
def test_focus_without_click_does_not_arm(
    qapp: QApplication,
    scroll_host: tuple[QScrollArea, ClickWheelComboBox, ClickWheelComboBox],
    focus_method: str,
) -> None:
    scroll, prev, combo = scroll_host
    if focus_method == "tab":
        prev.setFocus()
        qapp.processEvents()
        QTest.keyClick(prev, Qt.Key.Key_Tab)
        qapp.processEvents()
    else:
        combo.setFocus()
        qapp.processEvents()
    assert combo.hasFocus()
    _blocked(qapp, scroll, combo)


def test_direct_click_arms_normal_wheel_editing(
    qapp: QApplication,
    scroll_host: tuple[QScrollArea, ClickWheelComboBox, ClickWheelComboBox],
) -> None:
    scroll, _prev, combo = scroll_host
    before = combo.currentIndex()
    _click(qapp, combo)
    scrollbar = scroll.verticalScrollBar()
    before_scroll = scrollbar.value()
    _wheel(qapp, combo)
    assert combo.currentIndex() == before + 1
    assert scrollbar.value() == before_scroll


def test_focus_leaving_disarms_even_after_programmatic_return(
    qapp: QApplication,
    scroll_host: tuple[QScrollArea, ClickWheelComboBox, ClickWheelComboBox],
) -> None:
    scroll, _prev, combo = scroll_host
    _click(qapp, combo)
    scroll.setFocus()
    qapp.processEvents()
    assert not combo.hasFocus()
    combo.setFocus()
    qapp.processEvents()
    assert combo.hasFocus()
    _blocked(qapp, scroll, combo)


def test_keyboard_arrow_after_tab_still_edits(
    qapp: QApplication,
    scroll_host: tuple[QScrollArea, ClickWheelComboBox, ClickWheelComboBox],
) -> None:
    _scroll, prev, combo = scroll_host
    prev.setFocus()
    qapp.processEvents()
    QTest.keyClick(prev, Qt.Key.Key_Tab)
    qapp.processEvents()
    before = combo.currentIndex()
    QTest.keyClick(combo, Qt.Key.Key_Down)
    qapp.processEvents()
    assert combo.currentIndex() == before + 1
