"""Fake light hardware used by the HA-backed tests.

These are real ``LightEntity`` instances registered through HA's light domain,
so every command in the tests travels through ``light.turn_on``/``turn_off``
service validation and parameter conversion exactly like real hardware would.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_COLOR_TEMP_KELVIN,
    ATTR_HS_COLOR,
    ATTR_RGB_COLOR,
    ATTR_XY_COLOR,
    ColorMode,
    LightEntity,
    LightEntityFeature,
)
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import color as color_util

if TYPE_CHECKING:
    import asyncio


@dataclass
class Call:
    """One command received by fake hardware."""

    service: str
    kwargs: dict[str, Any]
    context_id: str | None = None
    parent_id: str | None = None


class FakeLight(LightEntity):
    """Synthetic light with configurable capabilities, latency and failures."""

    def __init__(
        self,
        object_id: str,
        modes: set[ColorMode],
        *,
        min_kelvin: int = 2200,
        max_kelvin: int = 6500,
        transition: bool = True,
    ) -> None:
        """Set capabilities and initial state without contacting a device."""
        self.object_id = object_id
        self.modes = frozenset(modes)
        self.min_kelvin = min_kelvin
        self.max_kelvin = max_kelvin
        self.transition = transition
        self.calls: list[Call] = []
        # When set, the next command waits for this event before applying.
        self.gate: asyncio.Event | None = None
        self.fail = False
        self._attr_name = self.object_id
        self._attr_unique_id = f"fake_{self.object_id}"
        self._attr_supported_color_modes = set(self.modes)
        self._attr_supported_features = (
            LightEntityFeature.TRANSITION if self.transition else LightEntityFeature(0)
        )
        self._attr_is_on = False
        self._attr_available = True
        self._attr_should_poll = False
        if ColorMode.COLOR_TEMP in self.modes:
            self._attr_min_color_temp_kelvin = self.min_kelvin
            self._attr_max_color_temp_kelvin = self.max_kelvin
            self._attr_color_temp_kelvin = self.max_kelvin
        self._attr_brightness = 255 if self._dimmable else None
        self._attr_color_mode = self._default_mode()
        if self._has_color:
            self._attr_hs_color = (0.0, 0.0)

    @property
    def _dimmable(self) -> bool:
        return self.modes != {ColorMode.ONOFF}

    @property
    def _has_color(self) -> bool:
        return bool(self.modes & {ColorMode.HS, ColorMode.RGB, ColorMode.XY})

    def _default_mode(self) -> ColorMode:
        if ColorMode.COLOR_TEMP in self.modes:
            return ColorMode.COLOR_TEMP
        return next(iter(sorted(self.modes)))

    async def _maybe_block(self, service: str, kwargs: dict[str, Any]) -> None:
        # Older HA passes the same temperature twice. Check the alias before
        # comparing the effective hardware command across core versions.
        if "color_temp" in kwargs and ATTR_COLOR_TEMP_KELVIN in kwargs:
            assert kwargs.pop(
                "color_temp",
            ) == color_util.color_temperature_kelvin_to_mired(
                kwargs[ATTR_COLOR_TEMP_KELVIN],
            )
        context = self._context
        self.calls.append(
            Call(
                service,
                dict(kwargs),
                context.id if context else None,
                context.parent_id if context else None,
            ),
        )
        if self.gate is not None:
            gate, self.gate = self.gate, None
            await gate.wait()
        if self.fail:
            msg = f"{self.object_id} hardware failure"
            raise HomeAssistantError(msg)

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Record and apply a turn-on command."""
        await self._maybe_block("turn_on", kwargs)
        self._attr_is_on = True
        if ATTR_BRIGHTNESS in kwargs:
            self._attr_brightness = kwargs[ATTR_BRIGHTNESS]
        if ATTR_COLOR_TEMP_KELVIN in kwargs:
            self._attr_color_temp_kelvin = kwargs[ATTR_COLOR_TEMP_KELVIN]
            self._attr_color_mode = ColorMode.COLOR_TEMP
        if ATTR_HS_COLOR in kwargs:
            self._attr_hs_color = kwargs[ATTR_HS_COLOR]
            self._attr_color_mode = ColorMode.HS
        if ATTR_RGB_COLOR in kwargs:
            self._attr_hs_color = color_util.color_RGB_to_hs(*kwargs[ATTR_RGB_COLOR])
            self._attr_rgb_color = kwargs[ATTR_RGB_COLOR]
            self._attr_color_mode = ColorMode.RGB
        if ATTR_XY_COLOR in kwargs:
            self._attr_xy_color = kwargs[ATTR_XY_COLOR]
            self._attr_color_mode = ColorMode.XY
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Record and apply a turn-off command."""
        await self._maybe_block("turn_off", kwargs)
        self._attr_is_on = False
        self.async_write_ha_state()

    # Helpers to simulate events that do not originate from HA services.

    def physical(self, *, on: bool, brightness: int | None = None) -> None:
        """Simulate a commandless report (wall switch, vendor app)."""
        self._context = None
        self._attr_is_on = on
        if brightness is not None:
            self._attr_brightness = brightness
        self.async_write_ha_state()

    def set_available(self, available: bool) -> None:
        """Simulate a change of availability."""
        self._context = None
        self._attr_available = available
        self.async_write_ha_state()

    def services(self) -> list[str]:
        """List the commands in dispatch order."""
        return [c.service for c in self.calls]
