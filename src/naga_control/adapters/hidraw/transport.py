"""Low-level Linux hidraw transport and 90-byte Razer Protocol 2.5 packet framing."""

import fcntl
import os
from dataclasses import dataclass
from typing import Literal, Protocol

REPORT_SIZE = 90
HID_FEATURE_SIZE = 91  # leading 0x00 report-ID byte + 90-byte Razer report
DEFAULT_TRANSACTION_ID = 0x1F
VARSTORE_PERSISTENT = 0x01

STATUS_NEW_COMMAND = 0x00
STATUS_BUSY = 0x01
STATUS_SUCCESS = 0x02
STATUS_FAILED = 0x03
STATUS_TIMEOUT = 0x04
STATUS_NOT_SUPPORTED = 0x05

# Linux ioctl numbers for hidraw feature reports (91-byte buffer: report ID + 90-byte report).
_HIDIOCSFEATURE_91 = 0xC05B4806
_HIDIOCGFEATURE_91 = 0xC05B4807

type Protocol25ErrorCode = Literal[
    "io_error",
    "busy_timeout",
    "failed",
    "timeout",
    "not_supported",
    "invalid_response",
]


class Protocol25Error(RuntimeError):
    """Error raised when a Protocol 2.5 transaction fails or returns an invalid report."""

    def __init__(self, code: Protocol25ErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = code


class HidrawFeatureTransport(Protocol):
    """Low-level HID feature-report transport for Protocol 2.5."""

    def send_feature_report(self, report: bytes) -> None: ...

    def get_feature_report(self, length: int) -> bytes: ...

    def close(self) -> None: ...


class LinuxHidrawTransport:
    """Direct Linux /dev/hidrawX feature-report transport via fcntl.ioctl."""

    def __init__(self, device_path: str) -> None:
        self._path = device_path
        try:
            self._fd: int | None = os.open(device_path, os.O_RDWR)
        except OSError as exc:
            raise Protocol25Error(
                "io_error", f"Could not open hidraw device {device_path}: {exc}"
            ) from exc

    def send_feature_report(self, report: bytes) -> None:
        if len(report) != REPORT_SIZE:
            raise ValueError(f"report must be {REPORT_SIZE} bytes")
        if self._fd is None:
            raise Protocol25Error("io_error", "hidraw transport is closed")
        buf = bytearray(HID_FEATURE_SIZE)
        buf[0] = 0x00
        buf[1:] = report
        try:
            fcntl.ioctl(self._fd, _HIDIOCSFEATURE_91, buf, True)
        except OSError as exc:
            raise Protocol25Error(
                "io_error", f"HIDIOCSFEATURE failed on {self._path}: {exc}"
            ) from exc

    def get_feature_report(self, length: int = HID_FEATURE_SIZE) -> bytes:
        if length not in (REPORT_SIZE, HID_FEATURE_SIZE):
            raise ValueError(f"length must be {REPORT_SIZE} or {HID_FEATURE_SIZE}")
        if self._fd is None:
            raise Protocol25Error("io_error", "hidraw transport is closed")
        buf = bytearray(HID_FEATURE_SIZE)
        buf[0] = 0x00
        try:
            fcntl.ioctl(self._fd, _HIDIOCGFEATURE_91, buf, True)
        except OSError as exc:
            raise Protocol25Error(
                "io_error", f"HIDIOCGFEATURE failed on {self._path}: {exc}"
            ) from exc
        return bytes(buf[1:])

    def close(self) -> None:
        if self._fd is not None:
            fd = self._fd
            self._fd = None
            os.close(fd)


def calculate_crc(report_bytes: bytes | bytearray) -> int:
    """Compute Razer Protocol 2.5 XOR checksum over bytes 2..87."""
    if len(report_bytes) < 88:
        raise ValueError("report_bytes must be at least 88 bytes")
    crc = 0
    for byte in report_bytes[2:88]:
        crc ^= byte
    return crc


@dataclass(frozen=True, slots=True)
class RazerReport:
    """90-byte Razer Protocol 2.5 command/response packet."""

    command_class: int
    command_id: int
    data_size: int
    arguments: bytes = b""
    status: int = STATUS_NEW_COMMAND
    transaction_id: int = DEFAULT_TRANSACTION_ID
    remaining_packets: int = 0
    protocol_type: int = 0x00
    crc: int | None = None

    def __post_init__(self) -> None:
        if not 0 <= self.status <= 0xFF:
            raise ValueError("status must be 0..255")
        if not 0 <= self.transaction_id <= 0xFF:
            raise ValueError("transaction_id must be 0..255")
        if not 0 <= self.data_size <= 80:
            raise ValueError("data_size must be 0..80")
        if not 0 <= self.command_class <= 0xFF or not 0 <= self.command_id <= 0xFF:
            raise ValueError("command_class and command_id must be 0..255")
        if len(self.arguments) > 80:
            raise ValueError("arguments cannot exceed 80 bytes")

    def to_bytes(self) -> bytes:
        buf = bytearray(REPORT_SIZE)
        buf[0] = self.status
        buf[1] = self.transaction_id
        buf[2] = (self.remaining_packets >> 8) & 0xFF
        buf[3] = self.remaining_packets & 0xFF
        buf[4] = self.protocol_type
        buf[5] = self.data_size
        buf[6] = self.command_class
        buf[7] = self.command_id
        if self.arguments:
            buf[8 : 8 + len(self.arguments)] = self.arguments
        buf[88] = calculate_crc(buf) if self.crc is None else self.crc
        buf[89] = 0x00
        return bytes(buf)

    @classmethod
    def from_bytes(cls, raw: bytes) -> "RazerReport":
        if len(raw) == HID_FEATURE_SIZE:
            raw = raw[1:]
        elif len(raw) != REPORT_SIZE:
            raise Protocol25Error(
                "invalid_response",
                f"Expected {REPORT_SIZE} or {HID_FEATURE_SIZE} bytes, got {len(raw)}",
            )
        expected_crc = calculate_crc(raw)
        observed_crc = raw[88]
        if observed_crc != expected_crc:
            raise Protocol25Error(
                "invalid_response",
                f"Protocol 2.5 CRC mismatch: expected 0x{expected_crc:02x}, got 0x{observed_crc:02x}",
            )
        data_size = raw[5]
        if data_size > 80:
            raise Protocol25Error("invalid_response", f"Invalid data_size {data_size}")
        return cls(
            status=raw[0],
            transaction_id=raw[1],
            remaining_packets=(raw[2] << 8) | raw[3],
            protocol_type=raw[4],
            data_size=data_size,
            command_class=raw[6],
            command_id=raw[7],
            arguments=raw[8:88],
            crc=observed_crc,
        )
