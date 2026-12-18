"""Unit tests for Razer Protocol 2.5 packet framing and Naga V3 Pro commands."""

import pytest

from naga_control.adapters.hidraw.protocol25 import (
    HID_FEATURE_SIZE,
    LED_LOGO,
    LED_THUMB_GRID,
    REPORT_SIZE,
    STATUS_BUSY,
    STATUS_FAILED,
    STATUS_NOT_SUPPORTED,
    STATUS_SUCCESS,
    STATUS_TIMEOUT,
    Protocol25Client,
    Protocol25Error,
    RazerReport,
    calculate_crc,
)
from naga_control.domain.hardware import HardwareDpiStage
from naga_control.domain.profiles import LightingEffect


class _FakeHidrawTransport:
    def __init__(self, responses: list[RazerReport]) -> None:
        self.sent: list[RazerReport] = []
        self._responses = list(responses)
        self.closed = False

    def send_feature_report(self, report: bytes) -> None:
        assert len(report) == REPORT_SIZE
        self.sent.append(RazerReport.from_bytes(report))

    def get_feature_report(self, length: int) -> bytes:
        assert length == HID_FEATURE_SIZE
        resp = self._responses.pop(0)
        return b"\x00" + resp.to_bytes()

    def close(self) -> None:
        self.closed = True


def _ok(
    cmd_class: int, cmd_id: int, args: bytes = b"", data_size: int | None = None
) -> RazerReport:
    return RazerReport(
        command_class=cmd_class,
        command_id=cmd_id,
        data_size=len(args) if data_size is None else data_size,
        arguments=args,
        status=STATUS_SUCCESS,
    )


def test_razer_report_round_trip_and_crc() -> None:
    report = RazerReport(
        command_class=0x04, command_id=0x05, data_size=7, arguments=b"\x01\x03\x20"
    )
    raw = report.to_bytes()
    assert len(raw) == REPORT_SIZE
    assert raw[88] == calculate_crc(raw)
    parsed = RazerReport.from_bytes(raw)
    assert parsed.command_class == 0x04
    assert parsed.command_id == 0x05
    assert parsed.data_size == 7
    assert parsed.arguments[:3] == b"\x01\x03\x20"

    parsed_91 = RazerReport.from_bytes(b"\x00" + raw)
    assert parsed_91 == parsed


def test_razer_report_rejects_bad_crc() -> None:
    raw = bytearray(RazerReport(command_class=0x00, command_id=0x84, data_size=2).to_bytes())
    raw[88] ^= 0xFF
    with pytest.raises(Protocol25Error) as exc_info:
        RazerReport.from_bytes(bytes(raw))
    assert exc_info.value.code == "invalid_response"


def test_transact_retries_busy_then_succeeds() -> None:
    busy = RazerReport(command_class=0x00, command_id=0x81, data_size=2, status=STATUS_BUSY)
    ok = _ok(0x00, 0x81, b"\x01\x05")
    transport = _FakeHidrawTransport([busy, busy, ok])
    sleeps: list[float] = []
    client = Protocol25Client(transport, sleep_fn=sleeps.append)

    assert client.get_firmware_version() == "v1.05"
    assert len(sleeps) == 3
    assert len(transport.sent) == 1


@pytest.mark.parametrize(
    ("status", "expected_code"),
    [
        (STATUS_FAILED, "failed"),
        (STATUS_TIMEOUT, "timeout"),
        (STATUS_NOT_SUPPORTED, "not_supported"),
    ],
)
def test_transact_maps_error_statuses(status: int, expected_code: str) -> None:
    err = RazerReport(command_class=0x00, command_id=0x84, data_size=2, status=status)
    client = Protocol25Client(_FakeHidrawTransport([err]), sleep_fn=lambda _: None)
    with pytest.raises(Protocol25Error) as exc_info:
        client.get_device_mode()
    assert exc_info.value.code == expected_code


def test_device_mode_and_power_and_poll_rate() -> None:
    transport = _FakeHidrawTransport(
        [
            _ok(0x00, 0x84, b"\x00\x00"),
            _ok(0x00, 0x04, b"\x03\x00"),
            _ok(0x00, 0x84, b"\x03\x00"),
            _ok(0x07, 0x80, b"\x00\xff"),
            _ok(0x07, 0x84, b"\x00\x01"),
            _ok(0x00, 0x85, b"\x01"),
            _ok(0x00, 0x05, b"\x02"),
            _ok(0x07, 0x03, b"\x01\x2c"),
            _ok(0x07, 0x01, b"\x26"),
        ]
    )
    client = Protocol25Client(transport, sleep_fn=lambda _: None)
    assert client.get_device_mode() == "firmware"
    assert client.set_device_mode("software") == "software"
    assert client.get_battery_percent() == 100.0
    assert client.get_charging() is True
    assert client.get_poll_rate() == 1000
    client.set_poll_rate(500)
    assert transport.sent[-1].arguments[0] == 0x02
    client.set_idle_time(300)
    assert transport.sent[-1].arguments[:2] == (300).to_bytes(2, "big")
    client.set_low_battery_threshold(15)
    assert transport.sent[-1].arguments[0] == round(0.15 * 255)


def test_dpi_stages_and_scroll_and_lighting() -> None:
    stages_payload = bytearray(0x26)
    stages_payload[0] = 0x01
    stages_payload[1] = 0x02
    stages_payload[2] = 0x02
    stages_payload[3:10] = b"\x01\x03\x20\x03\x20\x00\x00"  # 800x800
    stages_payload[10:17] = b"\x02\x06\x40\x06\x40\x00\x00"  # 1600x1600

    transport = _FakeHidrawTransport(
        [
            _ok(0x04, 0x86, bytes(stages_payload)),
            _ok(0x04, 0x06),
            _ok(0x02, 0xB0, b"\x01\x02"),
            _ok(0x02, 0x30),
            _ok(0x02, 0x96, b"\x01\x01"),
            _ok(0x02, 0x16),
            _ok(0x02, 0x97, b"\x01\x01"),
            _ok(0x02, 0x17),
            _ok(0x0F, 0x04),
            _ok(0x0F, 0x02),
            _ok(0x0F, 0x02),
        ]
    )
    client = Protocol25Client(transport, sleep_fn=lambda _: None)

    active, stages = client.get_dpi_stages()
    assert active == 2
    assert stages == (HardwareDpiStage(800, 800), HardwareDpiStage(1600, 1600))
    client.set_dpi_stages(1, stages)
    assert transport.sent[-1].arguments[1] == 1
    assert transport.sent[-1].arguments[2] == 2

    assert client.get_scroll_mode() == "precision_tactile"
    client.set_scroll_mode("free_spin")
    assert transport.sent[-1].arguments[:2] == b"\x01\x01"

    assert client.get_scroll_acceleration() is True
    client.set_scroll_acceleration(False)
    assert transport.sent[-1].arguments[:2] == b"\x01\x00"

    assert client.get_scroll_smart_reel() is True
    client.set_scroll_smart_reel(False)
    assert transport.sent[-1].arguments[:2] == b"\x01\x00"

    client.set_led_brightness(LED_THUMB_GRID, 50)
    assert transport.sent[-1].arguments[:3] == bytes((0x01, LED_THUMB_GRID, round(0.5 * 255)))
    client.set_led_effect(LED_THUMB_GRID, LightingEffect(kind="static", color=(0, 255, 0)))
    assert transport.sent[-1].arguments[:9] == bytes(
        (0x01, LED_THUMB_GRID, 0x01, 0, 0, 1, 0, 255, 0)
    )
    client.set_led_effect(LED_LOGO, LightingEffect(kind="wave", direction="right"))
    assert transport.sent[-1].arguments[:6] == bytes((0x01, LED_LOGO, 0x04, 0x02, 0x28, 0x00))


def test_get_attached_plate_decodes_known_codes() -> None:
    transport = _FakeHidrawTransport(
        [
            _ok(0x00, 0xB9, b"\x00", data_size=1),
            _ok(0x00, 0xB9, b"\x01", data_size=1),
            _ok(0x00, 0xB9, b"\x03", data_size=1),
            _ok(0x00, 0xB9, b"\x04", data_size=1),
            _ok(0x00, 0xB9, b"\xff", data_size=1),
        ]
    )
    client = Protocol25Client(transport, sleep_fn=lambda _: None)

    assert client.get_attached_plate() is None
    assert client.get_attached_plate() == 2
    assert client.get_attached_plate() == 12
    assert client.get_attached_plate() == 6
    with pytest.raises(Protocol25Error) as exc_info:
        client.get_attached_plate()
    assert exc_info.value.code == "invalid_response"
