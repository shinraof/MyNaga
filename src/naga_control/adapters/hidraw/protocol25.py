"""Razer Protocol 2.5 Naga V3 Pro command client."""

import time
from collections.abc import Callable

from naga_control.adapters.hidraw.transport import (
    DEFAULT_TRANSACTION_ID,
    HID_FEATURE_SIZE,
    REPORT_SIZE,
    STATUS_BUSY,
    STATUS_FAILED,
    STATUS_NEW_COMMAND,
    STATUS_NOT_SUPPORTED,
    STATUS_SUCCESS,
    STATUS_TIMEOUT,
    VARSTORE_PERSISTENT,
    HidrawFeatureTransport,
    LinuxHidrawTransport,
    Protocol25Error,
    Protocol25ErrorCode,
    RazerReport,
    calculate_crc,
)
from naga_control.domain.hardware import (
    DeviceMode,
    HardwareDpiStage,
    HardwareScrollMode,
)
from naga_control.domain.profiles import LightingEffect, PlateLayout

__all__ = [
    "DEFAULT_TRANSACTION_ID",
    "HID_FEATURE_SIZE",
    "LED_LOGO",
    "LED_SCROLL_WHEEL",
    "LED_THUMB_GRID",
    "REPORT_SIZE",
    "SCROLL_MODES",
    "STATUS_BUSY",
    "STATUS_FAILED",
    "STATUS_NEW_COMMAND",
    "STATUS_NOT_SUPPORTED",
    "STATUS_SUCCESS",
    "STATUS_TIMEOUT",
    "VARSTORE_PERSISTENT",
    "HidrawFeatureTransport",
    "LinuxHidrawTransport",
    "Protocol25Client",
    "Protocol25Error",
    "Protocol25ErrorCode",
    "RazerReport",
    "calculate_crc",
]

_POLL_RATE_TO_CODE: dict[int, int] = {1000: 0x01, 500: 0x02, 125: 0x08}
_CODE_TO_POLL_RATE: dict[int, int] = {code: hz for hz, code in _POLL_RATE_TO_CODE.items()}
_CODE_TO_PLATE: dict[int, PlateLayout | None] = {0x00: None, 0x01: 2, 0x03: 12, 0x04: 6}

SCROLL_MODES: tuple[HardwareScrollMode, ...] = ("tactile", "free_spin", "precision_tactile")

LED_SCROLL_WHEEL = 0x01
LED_LOGO = 0x04
LED_THUMB_GRID = 0x05


class Protocol25Client:
    """High-level Razer Protocol 2.5 command client for Naga V3 Pro."""

    def __init__(
        self,
        transport: HidrawFeatureTransport,
        *,
        transaction_id: int = DEFAULT_TRANSACTION_ID,
        sleep_fn: Callable[[float], None] | None = None,
    ) -> None:
        self._transport = transport
        self._transaction_id = transaction_id
        self._sleep: Callable[[float], None] = sleep_fn if sleep_fn is not None else time.sleep

    def close(self) -> None:
        self._transport.close()

    def transact(
        self,
        command_class: int,
        command_id: int,
        arguments: bytes = b"",
        *,
        data_size: int | None = None,
        retries: int = 5,
        retry_delay_s: float = 0.015,
    ) -> RazerReport:
        size = len(arguments) if data_size is None else data_size
        request = RazerReport(
            command_class=command_class,
            command_id=command_id,
            data_size=size,
            arguments=arguments,
            transaction_id=self._transaction_id,
        )
        self._transport.send_feature_report(request.to_bytes())

        for _attempt in range(max(1, retries)):
            self._sleep(retry_delay_s)
            raw = self._transport.get_feature_report(HID_FEATURE_SIZE)
            response = RazerReport.from_bytes(raw)
            if response.command_class != command_class or response.command_id != command_id:
                raise Protocol25Error(
                    "invalid_response",
                    f"Command mismatch: expected ({command_class:#x}, {command_id:#x}), "
                    f"got ({response.command_class:#x}, {response.command_id:#x})",
                )
            if response.status == STATUS_BUSY:
                continue
            if response.status == STATUS_SUCCESS:
                return response
            if response.status == STATUS_TIMEOUT:
                raise Protocol25Error("timeout", "Device reported command timeout")
            if response.status == STATUS_NOT_SUPPORTED:
                raise Protocol25Error("not_supported", "Device reported command not supported")
            raise Protocol25Error(
                "failed", f"Device returned command failure status 0x{response.status:02x}"
            )
        raise Protocol25Error("busy_timeout", "Device remained busy after maximum retries")

    def get_device_mode(self) -> DeviceMode:
        resp = self.transact(0x00, 0x84, data_size=0x02)
        mode_byte = resp.arguments[0]
        if mode_byte == 0x03:
            return "software"
        if mode_byte == 0x00:
            return "firmware"
        raise Protocol25Error("invalid_response", f"Unknown device mode byte 0x{mode_byte:02x}")

    def set_device_mode(self, mode: DeviceMode) -> DeviceMode:
        mode_byte = 0x03 if mode == "software" else 0x00
        self.transact(0x00, 0x04, bytes((mode_byte, 0x00)), data_size=0x02)
        return self.get_device_mode()

    def get_firmware_version(self) -> str:
        resp = self.transact(0x00, 0x81, data_size=0x02)
        return f"v{resp.arguments[0]}.{resp.arguments[1]:02d}"

    def get_attached_plate(self) -> PlateLayout | None:
        resp = self.transact(0x00, 0xB9, data_size=0x01)
        code = resp.arguments[0]
        if code not in _CODE_TO_PLATE:
            raise Protocol25Error("invalid_response", f"Unknown side-plate code 0x{code:02x}")
        return _CODE_TO_PLATE[code]

    def get_battery_percent(self) -> float:
        resp = self.transact(0x07, 0x80, data_size=0x02)
        return round((resp.arguments[1] / 255.0) * 100.0, 1)

    def get_charging(self) -> bool:
        resp = self.transact(0x07, 0x84, data_size=0x02)
        return resp.arguments[1] == 0x01

    def set_idle_time(self, seconds: int) -> None:
        if not 60 <= seconds <= 900:
            raise ValueError("idle_seconds must be 60..900")
        self.transact(0x07, 0x03, seconds.to_bytes(2, "big"), data_size=0x02)

    def set_low_battery_threshold(self, percent: int) -> None:
        if not 0 <= percent <= 25:
            raise ValueError("low_battery_threshold must be 0..25")
        raw = round((percent / 100.0) * 255.0)
        self.transact(0x07, 0x01, bytes((raw,)), data_size=0x01)

    def get_poll_rate(self) -> int:
        resp = self.transact(0x00, 0x85, data_size=0x01)
        hz = _CODE_TO_POLL_RATE.get(resp.arguments[0])
        if hz is None:
            raise Protocol25Error(
                "invalid_response", f"Unknown poll rate code 0x{resp.arguments[0]:02x}"
            )
        return hz

    def set_poll_rate(self, hz: int) -> None:
        code = _POLL_RATE_TO_CODE.get(hz)
        if code is None:
            raise ValueError("poll_rate must be 125, 500, or 1000")
        self.transact(0x00, 0x05, bytes((code,)), data_size=0x01)

    def get_dpi_xy(self) -> HardwareDpiStage:
        resp = self.transact(0x04, 0x85, bytes((VARSTORE_PERSISTENT,)), data_size=0x07)
        x = int.from_bytes(resp.arguments[1:3], "big")
        y = int.from_bytes(resp.arguments[3:5], "big")
        try:
            return HardwareDpiStage(x, y)
        except ValueError as exc:
            raise Protocol25Error("invalid_response", f"Invalid DPI XY ({x}, {y})") from exc

    def set_dpi_xy(self, x: int, y: int) -> None:
        stage = HardwareDpiStage(x, y)
        payload = (
            bytes((VARSTORE_PERSISTENT,)) + stage.x.to_bytes(2, "big") + stage.y.to_bytes(2, "big")
        )
        self.transact(0x04, 0x05, payload, data_size=0x07)

    def get_dpi_stages(self) -> tuple[int, tuple[HardwareDpiStage, ...]]:
        resp = self.transact(0x04, 0x86, bytes((VARSTORE_PERSISTENT,)), data_size=0x26)
        active = resp.arguments[1]
        count = resp.arguments[2]
        if not 1 <= count <= 5 or not 1 <= active <= count:
            raise Protocol25Error(
                "invalid_response", f"Invalid DPI stage header active={active}, count={count}"
            )
        stages: list[HardwareDpiStage] = []
        for idx in range(count):
            offset = 3 + idx * 7
            x = int.from_bytes(resp.arguments[offset + 1 : offset + 3], "big")
            y = int.from_bytes(resp.arguments[offset + 3 : offset + 5], "big")
            try:
                stages.append(HardwareDpiStage(x, y))
            except ValueError as exc:
                raise Protocol25Error("invalid_response", f"Invalid DPI stage {idx + 1}") from exc
        return active, tuple(stages)

    def set_dpi_stages(self, active_stage: int, stages: tuple[HardwareDpiStage, ...]) -> None:
        if not 1 <= len(stages) <= 5:
            raise ValueError("stages must contain 1..5 entries")
        if not 1 <= active_stage <= len(stages):
            raise ValueError("active_stage must index into stages")
        buf = bytearray(0x26)
        buf[0] = VARSTORE_PERSISTENT
        buf[1] = active_stage
        buf[2] = len(stages)
        for idx, stage in enumerate(stages):
            offset = 3 + idx * 7
            buf[offset] = idx + 1
            buf[offset + 1 : offset + 3] = stage.x.to_bytes(2, "big")
            buf[offset + 3 : offset + 5] = stage.y.to_bytes(2, "big")
        self.transact(0x04, 0x06, bytes(buf), data_size=0x26)

    def get_scroll_mode(self) -> HardwareScrollMode:
        resp = self.transact(0x02, 0xB0, bytes((VARSTORE_PERSISTENT,)), data_size=0x02)
        idx = resp.arguments[1]
        if not 0 <= idx < len(SCROLL_MODES):
            raise Protocol25Error("invalid_response", f"Unknown scroll mode index {idx}")
        return SCROLL_MODES[idx]

    def set_scroll_mode(self, mode: HardwareScrollMode) -> None:
        self.transact(
            0x02, 0x30, bytes((VARSTORE_PERSISTENT, SCROLL_MODES.index(mode))), data_size=0x02
        )

    def get_scroll_acceleration(self) -> bool:
        resp = self.transact(0x02, 0x96, bytes((VARSTORE_PERSISTENT,)), data_size=0x02)
        return resp.arguments[1] == 0x01

    def set_scroll_acceleration(self, enabled: bool) -> None:
        self.transact(
            0x02, 0x16, bytes((VARSTORE_PERSISTENT, 0x01 if enabled else 0x00)), data_size=0x02
        )

    def get_scroll_smart_reel(self) -> bool:
        resp = self.transact(0x02, 0x97, bytes((VARSTORE_PERSISTENT,)), data_size=0x02)
        return resp.arguments[1] == 0x01

    def set_scroll_smart_reel(self, enabled: bool) -> None:
        self.transact(
            0x02, 0x17, bytes((VARSTORE_PERSISTENT, 0x01 if enabled else 0x00)), data_size=0x02
        )

    def set_led_brightness(self, led_id: int, brightness: int) -> None:
        if not 0 <= brightness <= 100:
            raise ValueError("brightness must be 0..100")
        raw = round((brightness / 100.0) * 255.0)
        self.transact(0x0F, 0x04, bytes((VARSTORE_PERSISTENT, led_id, raw)), data_size=0x03)

    def set_led_effect(self, led_id: int, effect: LightingEffect) -> None:
        if effect.kind == "off":
            payload = bytes((VARSTORE_PERSISTENT, led_id, 0x00, 0x00, 0x00, 0x00))
        elif effect.kind == "static":
            assert effect.color is not None
            payload = bytes((VARSTORE_PERSISTENT, led_id, 0x01, 0x00, 0x00, 0x01, *effect.color))
        elif effect.kind == "breathing":
            assert effect.color is not None
            payload = bytes((VARSTORE_PERSISTENT, led_id, 0x02, 0x01, 0x00, 0x01, *effect.color))
        elif effect.kind == "spectrum":
            payload = bytes((VARSTORE_PERSISTENT, led_id, 0x03, 0x00, 0x00, 0x00))
        elif effect.kind == "wave":
            direction = 0x01 if (effect.direction or "left") == "left" else 0x02
            payload = bytes((VARSTORE_PERSISTENT, led_id, 0x04, direction, 0x28, 0x00))
        else:
            assert effect.color is not None
            speed = effect.speed or 1
            payload = bytes((VARSTORE_PERSISTENT, led_id, 0x05, 0x00, speed, 0x01, *effect.color))
        self.transact(0x0F, 0x02, payload, data_size=len(payload))
