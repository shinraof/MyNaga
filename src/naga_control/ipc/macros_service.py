"""D-Bus interface for macro recording and emergency macro cancellation."""

import json

from dbus_next.service import ServiceInterface, method

from naga_control.config.macros_toml import macro_definition_to_dict
from naga_control.ipc.service import ServiceSnapshotProvider
from naga_control.service.macro_recorder import EvdevMacroRecorderSession

MACROS_INTERFACE_NAME = "org.nagacontrol.Macros1"


class NagaMacrosInterface(ServiceInterface):
    """Expose Synapse-standard macro recording and StopAllMacros without altering Service1."""

    def __init__(
        self,
        service: ServiceSnapshotProvider,
        *,
        macro_recorder: EvdevMacroRecorderSession | None = None,
    ) -> None:
        super().__init__(MACROS_INTERFACE_NAME)
        self._service = service
        self._macro_recorder = macro_recorder

    @method()
    async def BeginMacroRecording(  # pyright: ignore[reportUnknownParameterType]
        self,
    ) -> "b":  # noqa: F821  # pyright: ignore[reportUndefinedVariable, reportUnknownParameterType]
        return await self.begin_macro_recording_state()

    @method()
    async def BeginMacroRecordingWithMovement(  # pyright: ignore[reportUnknownParameterType]
        self,
        record_mouse_move: "b",  # noqa: F821  # pyright: ignore[reportUndefinedVariable, reportUnknownParameterType]
    ) -> "b":  # noqa: F821  # pyright: ignore[reportUndefinedVariable, reportUnknownParameterType]
        return await self.begin_macro_recording_state(
            record_mouse_move=bool(record_mouse_move)  # pyright: ignore[reportUnknownArgumentType]
        )

    @method()
    async def EndMacroRecording(  # pyright: ignore[reportUnknownParameterType]
        self,
    ) -> "s":  # noqa: F821  # pyright: ignore[reportUndefinedVariable, reportUnknownParameterType]
        return await self.end_macro_recording_state()

    @method()
    async def StopAllMacros(self) -> None:
        self.stop_all_macros()

    async def begin_macro_recording_state(self, *, record_mouse_move: bool = False) -> bool:
        if self._macro_recorder is None:
            self._macro_recorder = EvdevMacroRecorderSession()
        if record_mouse_move:
            return await self._macro_recorder.begin(record_mouse_move=True)
        return await self._macro_recorder.begin()

    async def end_macro_recording_state(self) -> str:
        if self._macro_recorder is None:
            return ""
        macro = await self._macro_recorder.end()
        if macro is None:
            return ""
        return json.dumps(macro_definition_to_dict(macro), sort_keys=True, separators=(",", ":"))

    def stop_all_macros(self) -> None:
        self._service.release_all()
