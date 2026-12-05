"""Host-side 2D sensor rotation with sub-pixel remainder accumulation."""

import math

from naga_control.adapters.evdev.frames import RawInputEvent

EV_REL = 2
REL_X = 0
REL_Y = 1


class SensorRotator:
    """Rotate EV_REL (REL_X, REL_Y) deltas by -44..+44 degrees without truncation drift."""

    def __init__(self, angle_degrees: int = 0) -> None:
        self._angle = angle_degrees
        rad = math.radians(angle_degrees)
        self._cos = math.cos(rad)
        self._sin = math.sin(rad)
        self._rem_x = 0.0
        self._rem_y = 0.0

    def set_angle(self, angle_degrees: int) -> None:
        if angle_degrees == self._angle:
            return
        self._angle = angle_degrees
        rad = math.radians(angle_degrees)
        self._cos = math.cos(rad)
        self._sin = math.sin(rad)
        self.reset()

    def reset(self) -> None:
        self._rem_x = 0.0
        self._rem_y = 0.0

    def rotate_frame(self, events: tuple[RawInputEvent, ...]) -> tuple[RawInputEvent, ...]:
        if self._angle == 0:
            return events
        dx = 0
        dy = 0
        has_xy = False
        for event in events:
            if event.event_type == EV_REL:
                if event.code == REL_X:
                    dx += event.value
                    has_xy = True
                elif event.code == REL_Y:
                    dy += event.value
                    has_xy = True
        if not has_xy:
            return events

        rx = dx * self._cos - dy * self._sin + self._rem_x
        ry = dx * self._sin + dy * self._cos + self._rem_y
        ix = math.trunc(rx)
        iy = math.trunc(ry)
        self._rem_x = rx - ix
        self._rem_y = ry - iy

        result: list[RawInputEvent] = []
        emitted_xy = False
        for event in events:
            if event.event_type == EV_REL and event.code in {REL_X, REL_Y}:
                if not emitted_xy:
                    if ix != 0:
                        result.append(RawInputEvent(EV_REL, REL_X, ix))
                    if iy != 0:
                        result.append(RawInputEvent(EV_REL, REL_Y, iy))
                    emitted_xy = True
                continue
            result.append(event)
        return tuple(result)
