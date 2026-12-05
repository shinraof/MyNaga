"""Discover Razer Naga V3 Pro hidraw control nodes via udev ancestry."""

from importlib import import_module
from typing import cast

from naga_control.adapters.evdev.discovery import PRODUCT_TRANSPORTS, VENDOR_ID, UdevContext

_PREFERRED_INTERFACES: dict[str, str] = {
    "00e7": "00",
    "00e8": "03",
}


def discover_hidraw_path(
    usb_path: str | None,
    product_id: str,
    context: UdevContext | None = None,
) -> str | None:
    """Return the /dev/hidrawX control node for a physical Naga USB device."""
    target_product = product_id.lower().zfill(4)
    if target_product not in PRODUCT_TRANSPORTS:
        return None
    if context is None:
        context_factory = cast("type[UdevContext]", import_module("pyudev").Context)
        active_context = context_factory()
    else:
        active_context = context

    candidates: list[tuple[str, str]] = []
    for device in active_context.list_devices(subsystem="hidraw"):
        node = device.device_node
        if not node or not device.is_initialized:
            continue
        usb_device = device.find_parent("usb", "usb_device")
        usb_interface = device.find_parent("usb", "usb_interface")
        if usb_device is None or usb_interface is None:
            continue
        if usb_path is not None and usb_device.sys_path != usb_path:
            continue
        vid = _text(usb_device.attributes.get("idVendor"))
        pid = _text(usb_device.attributes.get("idProduct"))
        iface = _text(usb_interface.attributes.get("bInterfaceNumber"))
        if vid is None or pid is None or iface is None:
            continue
        if vid.lower().zfill(4) != VENDOR_ID or pid.lower().zfill(4) != target_product:
            continue
        candidates.append((iface.lower().zfill(2), node))

    if not candidates:
        return None
    preferred = _PREFERRED_INTERFACES.get(target_product, "00")
    candidates.sort(key=lambda item: (0 if item[0] == preferred else 1, item[0], item[1]))
    return candidates[0][1]


def _text(value: object) -> str | None:
    if isinstance(value, bytes):
        return value.decode("ascii", errors="replace")
    if isinstance(value, str):
        return value
    return None
