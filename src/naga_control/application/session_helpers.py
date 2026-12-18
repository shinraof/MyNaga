"""Helper factories and topology filters for FirstSliceSession."""

from typing import Protocol

from naga_control.adapters.evdev.discovery import EventNode, NagaConnection
from naga_control.adapters.evdev.frames import FrameParser
from naga_control.adapters.evdev.signatures import translations_for
from naga_control.adapters.evdev.source import AsyncInputSource
from naga_control.adapters.uinput.proxy import prepare_ready_proxy
from naga_control.domain.profiles import Profile
from naga_control.ports.forwarding import (
    ForwardingProxyFactory,
    ForwardingProxySpec,
)
from naga_control.ports.hardware import DeviceActionSubmitter
from naga_control.ports.output import KeyboardOutput, MouseOutput
from naga_control.service.action_dispatcher import ActionDispatcher, HypershiftState
from naga_control.service.frame_planner import FramePlanner
from naga_control.service.macro_scheduler import MacroScheduler
from naga_control.service.source_forwarding import ManagedSource
from naga_control.service.source_frame_consumer import SourceFrameConsumer
from naga_control.service.source_reader import SourceReader
from naga_control.service.text_typer import TextTyper


def sanitized_interface(value: object) -> str:
    if type(value) is str:
        if value == "00":
            return "00"
        if value == "01":
            return "01"
        if value == "02":
            return "02"
    return "unknown"


def sanitized_errno(error: BaseException | None) -> int | None:
    raw = getattr(error, "errno", None)
    if type(raw) is int and 1 <= raw <= 4095:
        return raw
    return None


class PreparedSource(AsyncInputSource, ManagedSource, Protocol):
    @property
    def node(self) -> EventNode: ...

    @property
    def forwarding_proxy_spec(self) -> ForwardingProxySpec: ...


class SourceProxyReadinessWaiter(Protocol):
    def wait_ready(self, spec: ForwardingProxySpec) -> None: ...


class RunningSourceReader(Protocol):
    def start(self) -> None: ...

    async def run(self) -> object: ...

    def stop(self) -> None: ...


class SessionDeviceActions(DeviceActionSubmitter, Protocol):
    async def start(self) -> None: ...

    async def stop(self) -> None: ...


class SourceReaderFactory(Protocol):
    def __call__(
        self,
        source: PreparedSource,
        profile: Profile,
        keyboard: KeyboardOutput,
        mouse: MouseOutput,
        device_actions: DeviceActionSubmitter,
        proxy_factory: ForwardingProxyFactory,
        readiness_waiter: SourceProxyReadinessWaiter,
    ) -> RunningSourceReader: ...


def create_source_reader(
    source: PreparedSource,
    profile: Profile,
    keyboard: KeyboardOutput,
    mouse: MouseOutput,
    device_actions: DeviceActionSubmitter,
    proxy_factory: ForwardingProxyFactory,
    readiness_waiter: SourceProxyReadinessWaiter,
    *,
    macro_scheduler: MacroScheduler | None = None,
    hypershift_state: HypershiftState | None = None,
    text_typer: TextTyper | None = None,
) -> SourceReader:
    """Build the ordered, proxy-before-grab path for one known physical node."""
    planner = FramePlanner(ActionDispatcher(profile, hypershift_state=hypershift_state))
    consumer = SourceFrameConsumer(
        planner,
        source,
        lambda: prepare_ready_proxy(
            factory=proxy_factory, waiter=readiness_waiter, spec=source.forwarding_proxy_spec
        ),
        keyboard,
        mouse,
        device_actions,
        macro_scheduler=macro_scheduler,
        text_typer=text_typer,
    )
    parser = FrameParser(
        source.node, translations_for(source.node.product_id, profile.plate_layout)
    )
    return SourceReader(source, parser, consumer)


def mapped_nodes(connection: NagaConnection, profile: Profile) -> tuple[EventNode, ...]:
    translations = translations_for(connection.product_id, profile.plate_layout)
    interfaces = {signature.interface_number for signature in translations}
    return tuple(node for node in connection.nodes if node.interface_number in interfaces)
