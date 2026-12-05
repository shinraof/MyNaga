"""Tests for Phase 3 Hypershift dual-layer bindings, dispatcher, config, and GUI helpers."""

from dataclasses import replace
from typing import cast

import pytest
import tomli_w

from naga_control.config import dump_toml, parse_toml, to_toml_data
from naga_control.domain import ConfigValidationError, default_configuration
from naga_control.domain.actions import (
    DeviceAction,
    DisabledAction,
    HypershiftAction,
    HypershiftMode,
    KeyAction,
    KeyComboAction,
)
from naga_control.domain.intents import KeyOutputIntent, TurboIntent
from naga_control.domain.profiles import Binding, Bindings, Profile
from naga_control.gui.actions_view import action_kind, format_action_detail, parse_action
from naga_control.gui.editors import set_bindings
from naga_control.service.action_dispatcher import ActionDispatcher


def _hypershift_profile(*, mode: HypershiftMode = "hold") -> Profile:
    base = default_configuration().profile("default")
    standard = replace(
        base.bindings,
        common=(
            *(b for b in base.bindings.common if b.control_id != "ring_finger"),
            Binding("ring_finger", HypershiftAction(mode=mode)),
        ),
    )
    shifted = Bindings(
        common=(Binding("top_front", DisabledAction()),),
        plate_2=(),
        plate_6=(),
        plate_12=(
            Binding("side_12_1", KeyAction("f5")),
            Binding("side_12_2", KeyComboAction(("left_ctrl",), "c")),
            Binding("side_12_3", KeyAction("space", turbo_hz=20)),
        ),
    )
    return replace(base, bindings=replace(standard, hypershift=shifted))


def test_hypershift_action_and_bindings_validation() -> None:
    with pytest.raises(ConfigValidationError, match="must be hold or toggle"):
        HypershiftAction(mode=cast(HypershiftMode, "latch"))

    inner = Bindings(
        common=(Binding("top_front", KeyAction("a")),),
        plate_2=(),
        plate_6=(),
        plate_12=(),
    )
    nested = Bindings(common=(), plate_2=(), plate_6=(), plate_12=(), hypershift=inner)
    with pytest.raises(ConfigValidationError) as nested_err:
        Bindings(common=(), plate_2=(), plate_6=(), plate_12=(), hypershift=nested)
    assert nested_err.value.field_path == "bindings.hypershift"

    with pytest.raises(ConfigValidationError) as action_err:
        Bindings(
            common=(Binding("ring_finger", HypershiftAction()),),
            plate_2=(),
            plate_6=(),
            plate_12=(),
            hypershift=Bindings(
                common=(Binding("top_front", HypershiftAction()),),
                plate_2=(),
                plate_6=(),
                plate_12=(),
            ),
        )
    assert action_err.value.field_path == "bindings.hypershift.top_front"

    with pytest.raises(ConfigValidationError) as trigger_err:
        Bindings(
            common=(Binding("ring_finger", HypershiftAction()),),
            plate_2=(),
            plate_6=(),
            plate_12=(),
            hypershift=Bindings(
                common=(Binding("ring_finger", KeyAction("a")),),
                plate_2=(),
                plate_6=(),
                plate_12=(),
            ),
        )
    assert trigger_err.value.field_path == "bindings.hypershift.ring_finger"


def test_action_for_prefers_hypershift_and_falls_back() -> None:
    profile = _hypershift_profile()

    assert profile.bindings.action_for("side_12_1", 12, hypershift=False) == KeyAction("1")
    assert profile.bindings.action_for("side_12_1", 12, hypershift=True) == KeyAction("f5")
    assert profile.bindings.action_for("side_12_4", 12, hypershift=True) == KeyAction("4")
    assert profile.bindings.action_for("top_front", 12, hypershift=True) == DisabledAction()
    assert profile.bindings.action_for("dpi_up", 12, hypershift=True) == DeviceAction(
        "dpi_stage_up"
    )
    assert profile.bindings.action_for("left_click", 12, hypershift=True) is None


def test_dispatcher_hypershift_hold_and_chord_interleaving() -> None:
    dispatcher = ActionDispatcher(_hypershift_profile(mode="hold"))

    assert dispatcher.hypershift_active is False
    assert dispatcher.dispatch("ring_finger", 1).handled is True
    assert dispatcher.hypershift_active is True
    assert dispatcher.dispatch("ring_finger", 2).intents == ()

    press_shifted = dispatcher.dispatch("side_12_1", 1)
    assert press_shifted.handled is True
    assert press_shifted.intents == (KeyOutputIntent("f5", 1),)

    # Release Hypershift BEFORE releasing side_12_1: must still release F5 cleanly.
    assert dispatcher.dispatch("ring_finger", 0).intents == ()
    assert dispatcher.hypershift_active is False

    release_shifted = dispatcher.dispatch("side_12_1", 0)
    assert release_shifted.handled is True
    assert release_shifted.intents == (KeyOutputIntent("f5", 0),)

    # Next press uses the standard layer again.
    assert dispatcher.dispatch("side_12_1", 1).intents == (KeyOutputIntent("1", 1),)
    assert dispatcher.dispatch("side_12_1", 0).intents == (KeyOutputIntent("1", 0),)


def test_dispatcher_hypershift_toggle_mode() -> None:
    dispatcher = ActionDispatcher(_hypershift_profile(mode="toggle"))

    assert dispatcher.dispatch("ring_finger", 1).handled is True
    assert dispatcher.hypershift_active is True
    assert dispatcher.dispatch("ring_finger", 2).handled is True
    assert dispatcher.hypershift_active is True
    assert dispatcher.dispatch("ring_finger", 0).handled is True
    assert dispatcher.hypershift_active is True

    assert dispatcher.dispatch("side_12_1", 1).intents == (KeyOutputIntent("f5", 1),)
    assert dispatcher.dispatch("side_12_1", 0).intents == (KeyOutputIntent("f5", 0),)

    # Second press toggles Hypershift off.
    assert dispatcher.dispatch("ring_finger", 1).handled is True
    assert dispatcher.hypershift_active is False
    assert dispatcher.dispatch("ring_finger", 0).handled is True
    assert dispatcher.dispatch("side_12_1", 1).intents == (KeyOutputIntent("1", 1),)


def test_dispatcher_hypershift_combo_turbo_and_releases() -> None:
    dispatcher = ActionDispatcher(_hypershift_profile(mode="hold"))

    dispatcher.dispatch("ring_finger", 1)
    combo_press = dispatcher.dispatch("side_12_2", 1)
    assert combo_press.intents == (KeyOutputIntent("left_ctrl", 1), KeyOutputIntent("c", 1))
    turbo_press = dispatcher.dispatch("side_12_3", 1)
    assert turbo_press.intents == (
        TurboIntent("side_12_3", KeyAction("space", turbo_hz=20), True),
    )

    # Releasing trigger via release_controls deactivates Hypershift without dropping held chords.
    assert dispatcher.release_controls(["ring_finger"]) == ()
    assert dispatcher.hypershift_active is False

    assert dispatcher.dispatch("side_12_2", 0).intents == (
        KeyOutputIntent("c", 0),
        KeyOutputIntent("left_ctrl", 0),
    )
    assert dispatcher.dispatch("side_12_3", 0).intents == (
        TurboIntent("side_12_3", KeyAction("space", turbo_hz=20), False),
    )

    # release_all resets both held and toggled state and releases held actions.
    toggle_dispatcher = ActionDispatcher(_hypershift_profile(mode="toggle"))
    toggle_dispatcher.dispatch("ring_finger", 1)
    toggle_dispatcher.dispatch("ring_finger", 0)
    toggle_dispatcher.dispatch("side_12_1", 1)
    assert toggle_dispatcher.hypershift_active is True
    assert toggle_dispatcher.release_all() == (KeyOutputIntent("f5", 0),)
    assert toggle_dispatcher.hypershift_active is False


def test_toml_round_trip_with_partial_hypershift_layer_and_validation() -> None:
    data = to_toml_data(default_configuration())
    profiles = cast(dict[str, object], data["profiles"])
    profile = cast(dict[str, object], profiles["default"])
    bindings = cast(dict[str, object], profile["bindings"])
    common = cast(dict[str, object], bindings["common"])
    common["ring_finger"] = {"type": "hypershift"}
    common["top_rear"] = {"type": "hypershift", "mode": "toggle"}
    bindings["hypershift"] = {
        "plate_12": {"side_12_1": {"type": "key", "key": "f5"}},
    }

    parsed = parse_toml(tomli_w.dumps(data))
    parsed_bindings = parsed.profile("default").bindings
    assert parsed_bindings.action_for("ring_finger", 12) == HypershiftAction("hold")
    assert parsed_bindings.action_for("top_rear", 12) == HypershiftAction("toggle")
    assert parsed_bindings.action_for("side_12_1", 12, hypershift=True) == KeyAction("f5")
    assert parse_toml(dump_toml(parsed)) == parsed

    bindings["hypershift"] = {
        "common": {"ring_finger": {"type": "key", "key": "a"}},
    }
    with pytest.raises(ConfigValidationError) as err:
        parse_toml(tomli_w.dumps(data))
    assert err.value.field_path == "profiles.default.bindings.hypershift.ring_finger"


def test_gui_actions_view_and_editors_preserve_hypershift() -> None:
    assert action_kind(HypershiftAction("hold")) == "hypershift"
    assert format_action_detail(HypershiftAction("toggle")) == "toggle"
    assert parse_action("hypershift", "") == HypershiftAction("hold")
    assert parse_action("hypershift", "toggle") == HypershiftAction("toggle")
    with pytest.raises(ConfigValidationError) as err:
        parse_action("hypershift", "invalid")
    assert err.value.field_path == "hypershift"

    profile = _hypershift_profile(mode="hold")
    config = replace(default_configuration(), profiles=(("default", profile),))
    updated_toml = set_bindings(
        dump_toml(config),
        "default",
        {"side_12_4": KeyAction("f13")},
    )
    updated = parse_toml(updated_toml).profile("default")
    assert updated.bindings.action_for("side_12_4", 12) == KeyAction("f13")
    assert updated.bindings.action_for("side_12_1", 12, hypershift=True) == KeyAction("f5")
