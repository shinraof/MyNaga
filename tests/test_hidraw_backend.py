"""Unit tests for HidrawProtocol25Backend and dual-transport handoff."""

from dataclasses import dataclass

from naga_control.adapters.evdev.discovery import EventNode, NagaConnection
from naga_control.adapters.hidraw.backend import HidrawProtocol25Backend
from naga_control.adapters.hidraw.protocol25 import (
    STATUS_SUCCESS,
    Protocol25Client,
    RazerReport,
)
from naga_control.domain.defaults import default_configuration
from naga_control.domain.hardware import HardwareDpiStage


@dataclass
class _ScriptedTransport:
    """In-memory Protocol 2.5 responder for backend unit tests."""

    mode: int = 0x03
    active_stage: int = 1
    stages: tuple[HardwareDpiStage, ...] = (
        HardwareDpiStage(800, 800),
        HardwareDpiStage(1600, 1600),
    )
    scroll_mode: int = 0
    scroll_accel: int = 1
    smart_reel: int = 1
    poll_rate_code: int = 0x01
    plate_code: int = 0x03
    closed: bool = False

    def __post_init__(self) -> None:
        self._pending: RazerReport | None = None

    def send_feature_report(self, report: bytes) -> None:
        req = RazerReport.from_bytes(report)
        cls_id = (req.command_class, req.command_id)
        args = b""
        if cls_id == (0x00, 0x84):
            args = bytes((self.mode, 0x00))
        elif cls_id == (0x00, 0x04):
            self.mode = req.arguments[0]
            args = bytes((self.mode, 0x00))
        elif cls_id == (0x00, 0x81):
            args = b"\x02\x01"
        elif cls_id == (0x00, 0x85):
            args = bytes((self.poll_rate_code,))
        elif cls_id == (0x00, 0xB9):
            args = bytes((self.plate_code,))
        elif cls_id == (0x00, 0x05):
            self.poll_rate_code = req.arguments[0]
        elif cls_id == (0x07, 0x80):
            args = b"\x00\xcc"
        elif cls_id == (0x07, 0x84):
            args = b"\x00\x01"
        elif cls_id == (0x04, 0x86):
            buf = bytearray(0x26)
            buf[0] = 0x01
            buf[1] = self.active_stage
            buf[2] = len(self.stages)
            for idx, st in enumerate(self.stages):
                off = 3 + idx * 7
                buf[off] = idx + 1
                buf[off + 1 : off + 3] = st.x.to_bytes(2, "big")
                buf[off + 3 : off + 5] = st.y.to_bytes(2, "big")
            args = bytes(buf)
        elif cls_id == (0x04, 0x06):
            self.active_stage = req.arguments[1]
            count = req.arguments[2]
            parsed: list[HardwareDpiStage] = []
            for idx in range(count):
                off = 3 + idx * 7
                x = int.from_bytes(req.arguments[off + 1 : off + 3], "big")
                y = int.from_bytes(req.arguments[off + 3 : off + 5], "big")
                parsed.append(HardwareDpiStage(x, y))
            self.stages = tuple(parsed)
        elif cls_id == (0x02, 0xB0):
            args = bytes((0x01, self.scroll_mode))
        elif cls_id == (0x02, 0x30):
            self.scroll_mode = req.arguments[1]
        elif cls_id == (0x02, 0x96):
            args = bytes((0x01, self.scroll_accel))
        elif cls_id == (0x02, 0x16):
            self.scroll_accel = req.arguments[1]
        elif cls_id == (0x02, 0x97):
            args = bytes((0x01, self.smart_reel))
        elif cls_id == (0x02, 0x17):
            self.smart_reel = req.arguments[1]

        self._pending = RazerReport(
            command_class=req.command_class,
            command_id=req.command_id,
            data_size=req.data_size,
            arguments=args,
            status=STATUS_SUCCESS,
        )

    def get_feature_report(self, length: int) -> bytes:
        assert self._pending is not None
        return b"\x00" + self._pending.to_bytes()

    def close(self) -> None:
        self.closed = True


def _conn(transport: str) -> NagaConnection:
    pid = "00e7" if transport == "wired" else "00e8"
    usb_path = f"/sys/bus/usb/devices/{'1-1' if transport == 'wired' else '1-2'}"
    return NagaConnection(
        usb_path=usb_path,
        vendor_id="1532",
        product_id=pid,
        transport=transport,  # type: ignore[arg-type]
        serial="SN123",
        physical_path="pci-0",
        nodes=(
            EventNode(
                event_path="/dev/input/event10",
                usb_path=usb_path,
                interface_number="00",
                vendor_id="1532",
                product_id=pid,
            ),
        ),
    )


def test_rescan_dual_transport_prefers_wired_without_conflict() -> None:
    opened_paths: list[str] = []
    transport = _ScriptedTransport()

    def resolver(_usb: str | None, pid: str) -> str | None:
        return f"/dev/hidraw-{'wired' if pid == '00e7' else 'hs'}"

    def factory(path: str) -> Protocol25Client:
        opened_paths.append(path)
        return Protocol25Client(transport, sleep_fn=lambda _: None)

    backend = HidrawProtocol25Backend(client_factory=factory, path_resolver=resolver)
    state = backend.rescan((_conn("hyperspeed"), _conn("wired")))

    assert state.status == "available"
    assert state.transport == "wired"
    assert opened_paths == ["/dev/hidraw-wired"]
    assert state.firmware_version == "v2.01"
    assert state.poll_rate == 1000
    assert state.attached_plate == 12

    # Unplugging wired falls back seamlessly to hyperspeed.
    state2 = backend.rescan((_conn("hyperspeed"),))
    assert state2.status == "available"
    assert state2.transport == "hyperspeed"
    assert opened_paths == ["/dev/hidraw-wired", "/dev/hidraw-hs"]


def test_rescan_rejects_duplicate_same_transport() -> None:
    backend = HidrawProtocol25Backend(
        client_factory=lambda _: Protocol25Client(_ScriptedTransport(), sleep_fn=lambda _: None),
        path_resolver=lambda _u, _p: "/dev/hidraw0",
    )
    state = backend.rescan((_conn("wired"), _conn("wired")))
    assert state.status == "multiple_device_conflict"


def test_backend_mutations_and_apply_profile() -> None:
    transport = _ScriptedTransport()
    backend = HidrawProtocol25Backend(
        client_factory=lambda _: Protocol25Client(transport, sleep_fn=lambda _: None),
        path_resolver=lambda _u, _p: "/dev/hidraw0",
    )
    state = backend.rescan((_conn("hyperspeed"),))
    assert state.status == "available"

    assert backend.read_device_mode() == "software"
    assert backend.set_device_mode("firmware") == "firmware"
    assert backend.set_device_mode("software") == "software"

    s_dpi = backend.move_dpi_stage(1)
    assert s_dpi.active_dpi_stage == 2

    s_scroll = backend.move_scroll_mode(1)
    assert s_scroll.scroll_mode == "free_spin"

    s_prec = backend.set_scroll_mode("precision_tactile")
    assert s_prec.scroll_mode == "precision_tactile"

    cfg = default_configuration()
    profile = cfg.profile(cfg.active_profile)
    applied_state, failures = backend.apply_profile_settings(profile)
    assert failures == ()
    assert applied_state.status == "available"
    assert applied_state.poll_rate == profile.poll_rate
