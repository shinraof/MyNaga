"""Direct hidraw Protocol 2.5 implementation of the Naga hardware port."""

import logging
from collections.abc import Callable
from typing import cast

from naga_control.adapters.hidraw.discovery import discover_hidraw_path
from naga_control.adapters.hidraw.protocol25 import (
    LED_LOGO,
    LED_SCROLL_WHEEL,
    LED_THUMB_GRID,
    SCROLL_MODES,
    LinuxHidrawTransport,
    Protocol25Client,
    Protocol25Error,
)
from naga_control.adapters.hidraw.settings import apply_hidraw_settings
from naga_control.domain.hardware import (
    DeviceMode,
    DeviceModeError,
    HardwareIssue,
    HardwareIssueCode,
    HardwareScrollMode,
    HardwareState,
    HardwareStatus,
    HardwareTransport,
    SettingsFailure,
)
from naga_control.domain.profiles import Profile
from naga_control.ports.hardware import NagaTopology

logger = logging.getLogger(__name__)

_VENDOR_ID = "1532"
_PRODUCT_IDS: dict[HardwareTransport, str] = {"wired": "00e7", "hyperspeed": "00e8"}
_MAX_DPI = 50000

type HidrawClientFactory = Callable[[str], Protocol25Client]
type HidrawPathResolver = Callable[[str | None, str], str | None]


def _default_client_factory(path: str) -> Protocol25Client:
    return Protocol25Client(LinuxHidrawTransport(path))


class HidrawProtocol25Backend:
    """Direct Protocol 2.5 hidraw backend with wired-priority dual-transport handoff."""

    def __init__(
        self,
        *,
        client_factory: HidrawClientFactory | None = None,
        path_resolver: HidrawPathResolver | None = None,
    ) -> None:
        self._client_factory = client_factory or _default_client_factory
        self._path_resolver = path_resolver or discover_hidraw_path
        self._client: Protocol25Client | None = None
        self._connections: tuple[NagaTopology, ...] = ()
        self._state = HardwareState(status="absent", generation=0)

    @property
    def state(self) -> HardwareState:
        return self._state

    def rescan(self, connections: tuple[NagaTopology, ...]) -> HardwareState:
        self._connections = connections
        self.invalidate()
        generation = self._state.generation + 1
        if not connections:
            return self._set_clear("absent", generation)

        by_transport: dict[HardwareTransport, list[NagaTopology]] = {}
        for conn in connections:
            by_transport.setdefault(conn.transport, []).append(conn)
        for items in by_transport.values():
            if len(items) > 1:
                return self._set_clear(
                    "multiple_device_conflict",
                    generation,
                    error=_issue(
                        "multiple_device_conflict", "Multiple Naga devices share one transport."
                    ),
                )

        selected = (
            by_transport["wired"][0] if "wired" in by_transport else by_transport["hyperspeed"][0]
        )
        if not selected.nodes:
            return self._set_clear(
                "unavailable",
                generation,
                transport=selected.transport,
                error=_issue("input_nodes_unavailable", "The Naga input interfaces are not ready."),
            )

        expected_pid = _PRODUCT_IDS.get(selected.transport)
        if (
            selected.vendor_id.lower() != _VENDOR_ID
            or expected_pid is None
            or selected.product_id.lower().zfill(4) != expected_pid
        ):
            return self._set_clear(
                "unsupported",
                generation,
                error=_issue(
                    "matching_device_not_found",
                    "The physical device is not a supported Naga V3 Pro.",
                ),
            )

        usb_path = cast("str | None", getattr(selected, "usb_path", None))
        hidraw_path = self._path_resolver(usb_path, expected_pid)
        if hidraw_path is None:
            return self._set_clear(
                "unavailable",
                generation,
                transport=selected.transport,
                error=_issue(
                    "device_unavailable", "No hidraw control node was found for the Naga V3 Pro."
                ),
            )

        try:
            client = self._client_factory(hidraw_path)
        except Exception as exc:
            return self._set_clear(
                "unavailable",
                generation,
                transport=selected.transport,
                error=_issue("device_unavailable", f"Could not open hidraw device: {exc}"),
            )

        try:
            state = self._read_state(client, generation, selected.transport)
        except Protocol25Error as exc:
            client.close()
            code = _map_error_code(exc)
            status: HardwareStatus = (
                "unsupported"
                if code in {"invalid_response", "unsupported_capability"}
                else "unavailable"
            )
            return self._set_clear(
                status,
                generation,
                transport=selected.transport if status == "unavailable" else None,
                error=_issue(code, str(exc)),
            )
        except Exception as exc:
            client.close()
            return self._set_clear(
                "unavailable",
                generation,
                transport=selected.transport,
                error=_issue("device_unavailable", f"Naga hidraw read failed: {exc}"),
            )

        self._client = client
        self._state = state
        return state

    def refresh_state(self) -> HardwareState:
        client = self._client_for_operation()
        return self._state if client is None else self._refresh_after_operation(client)

    def read_device_mode(self) -> DeviceMode:
        client = self._client_for_operation()
        if client is None:
            raise DeviceModeError("unavailable", "The Naga device is not available.")
        try:
            return client.get_device_mode()
        except Protocol25Error as exc:
            self.invalidate()
            code = (
                "invalid_response"
                if exc.code == "invalid_response"
                else "unsupported"
                if exc.code == "not_supported"
                else "read_failed"
            )
            raise DeviceModeError(code, str(exc)) from exc

    def set_device_mode(self, mode: DeviceMode) -> DeviceMode:
        if mode not in {"software", "firmware"}:
            raise ValueError("mode must be software or firmware")
        client = self._client_for_operation()
        if client is None:
            raise DeviceModeError("unavailable", "The Naga device is not available.")
        try:
            if client.get_device_mode() == mode:
                return mode
            observed = client.set_device_mode(mode)
        except Protocol25Error as exc:
            self.invalidate()
            code = (
                "invalid_response"
                if exc.code == "invalid_response"
                else "unsupported"
                if exc.code == "not_supported"
                else "write_failed"
            )
            raise DeviceModeError(code, str(exc)) from exc
        if observed != mode:
            self.invalidate()
            raise DeviceModeError("mismatch", "Naga device mode did not match the request.")
        return observed

    def move_dpi_stage(self, direction: int) -> HardwareState:
        if direction not in {-1, 1}:
            raise ValueError("direction must be -1 or 1")
        return self._mutate(lambda c: _step_dpi(c, direction))

    def cycle_dpi_stage(self) -> HardwareState:
        return self._mutate(_cycle_dpi)

    def set_temporary_dpi(self, x: int, y: int) -> HardwareState:
        return self._mutate(lambda c: c.set_dpi_xy(x, y))

    def restore_stage_dpi(self) -> HardwareState:
        return self._mutate(_restore_dpi)

    def set_scroll_mode(self, mode: HardwareScrollMode) -> HardwareState:
        if mode not in SCROLL_MODES:
            raise ValueError("mode must be a supported scroll mode")
        return self._mutate(
            lambda c: c.set_scroll_mode(mode) if c.get_scroll_mode() != mode else None
        )

    def move_scroll_mode(self, direction: int) -> HardwareState:
        if direction not in {-1, 1}:
            raise ValueError("direction must be -1 or 1")
        return self._mutate(lambda c: _step_scroll(c, direction))

    def set_all_leds_brightness(self, brightness: int) -> HardwareState:
        clamped = max(0, min(100, brightness))

        def _apply(client: Protocol25Client) -> None:
            for led_id in (LED_THUMB_GRID, LED_LOGO, LED_SCROLL_WHEEL):
                client.set_led_brightness(led_id, clamped)

        return self._mutate(_apply)

    def apply_profile_settings(
        self, profile: Profile
    ) -> tuple[HardwareState, tuple[SettingsFailure, ...]]:
        client = self._client_for_operation()
        if client is None:
            return self._state, (SettingsFailure("profile", "hardware is not available"),)
        failures = apply_hidraw_settings(client, profile)
        return self._refresh_after_operation(client), failures

    def invalidate(self) -> None:
        if self._client is not None:
            client, self._client = self._client, None
            try:
                client.close()
            except Exception:
                logger.debug("hidraw client close failed during invalidate", exc_info=True)

    def close(self) -> None:
        self.invalidate()
        self._connections = ()

    def _mutate(self, fn: Callable[[Protocol25Client], None]) -> HardwareState:
        client = self._client_for_operation()
        if client is None:
            return self._state
        try:
            fn(client)
        except Protocol25Error as exc:
            return self._operation_failure(_map_error_code(exc), str(exc))
        except Exception as exc:
            return self._operation_failure("device_unavailable", str(exc))
        return self._refresh_after_operation(client)

    def _client_for_operation(self) -> Protocol25Client | None:
        if self._client is not None and self._state.status == "available":
            return self._client
        if self._state.status in {"available", "unavailable"} and self._connections:
            self.rescan(self._connections)
        return self._client if self._state.status == "available" else None

    def _refresh_after_operation(self, client: Protocol25Client) -> HardwareState:
        transport = self._state.transport
        if transport is None:
            return self._operation_failure("device_unavailable", "The Naga device is unavailable.")
        try:
            self._state = self._read_state(client, self._state.generation, transport)
        except Protocol25Error as exc:
            return self._operation_failure(_map_error_code(exc), str(exc))
        except Exception as exc:
            return self._operation_failure("device_unavailable", str(exc))
        return self._state

    @staticmethod
    def _read_state(
        client: Protocol25Client, generation: int, transport: HardwareTransport
    ) -> HardwareState:
        active, stages = client.get_dpi_stages()
        return HardwareState(
            status="available",
            generation=generation,
            transport=transport,
            dpi=stages[active - 1],
            dpi_stages=stages,
            active_dpi_stage=active,
            max_dpi=_MAX_DPI,
            scroll_mode=client.get_scroll_mode(),
            scroll_mode_options=SCROLL_MODES,
            scroll_acceleration=client.get_scroll_acceleration(),
            scroll_smart_reel=client.get_scroll_smart_reel(),
            poll_rate=_optional(client.get_poll_rate),
            battery_percent=_optional(client.get_battery_percent),
            charging=_optional(client.get_charging),
            firmware_version=_optional(client.get_firmware_version),
            attached_plate=_optional(client.get_attached_plate),
        )

    def _operation_failure(self, code: HardwareIssueCode, message: str) -> HardwareState:
        self.invalidate()
        status: HardwareStatus = (
            "unsupported"
            if code in {"unsupported_capability", "invalid_response"}
            else "unavailable"
        )
        return self._set_clear(
            status,
            self._state.generation,
            transport=self._state.transport,
            error=_issue(code, message),
        )

    def _set_clear(
        self,
        status: HardwareStatus,
        generation: int,
        *,
        transport: HardwareTransport | None = None,
        error: HardwareIssue | None = None,
    ) -> HardwareState:
        self._state = HardwareState(
            status=status, generation=generation, transport=transport, error=error
        )
        return self._state


def _step_dpi(client: Protocol25Client, direction: int) -> None:
    active, stages = client.get_dpi_stages()
    target = max(1, min(len(stages), active + direction))
    if target != active:
        client.set_dpi_stages(target, stages)


def _cycle_dpi(client: Protocol25Client) -> None:
    active, stages = client.get_dpi_stages()
    target = (active % len(stages)) + 1
    if target != active:
        client.set_dpi_stages(target, stages)


def _restore_dpi(client: Protocol25Client) -> None:
    active, stages = client.get_dpi_stages()
    stage = stages[active - 1]
    client.set_dpi_xy(stage.x, stage.y)


def _step_scroll(client: Protocol25Client, direction: int) -> None:
    current = client.get_scroll_mode()
    target = SCROLL_MODES[(SCROLL_MODES.index(current) + direction) % len(SCROLL_MODES)]
    if target != current:
        client.set_scroll_mode(target)


def _optional[T](fn: Callable[[], T]) -> T | None:
    try:
        return fn()
    except Exception:
        return None


def _map_error_code(exc: Protocol25Error) -> HardwareIssueCode:
    if exc.code == "invalid_response":
        return "invalid_response"
    if exc.code == "not_supported":
        return "unsupported_capability"
    return "device_unavailable"


def _issue(code: HardwareIssueCode, message: str) -> HardwareIssue:
    return HardwareIssue(code=code, message=message)
