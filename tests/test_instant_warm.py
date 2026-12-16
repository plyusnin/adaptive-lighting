"""Instant warm-on-low for already-on lights (installed AL fork, this checkout).

Real HA core, real ``light`` domain/services and the real Adaptive Lighting
integration from ``custom_components/adaptive_lighting`` in this repository;
only the hardware is synthetic (``FakeLight``). No production connection.
"""

from __future__ import annotations

import asyncio
import datetime

import pytest
from homeassistant.components import light as light_domain
from homeassistant.components.adaptive_lighting import color_and_brightness
from homeassistant.components.adaptive_lighting.switch import _switch_with_lights
from homeassistant.components.light import ColorMode
from homeassistant.core import Context, HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component

try:
    from pytest_homeassistant.common import (
        MockConfigEntry,
        async_capture_events,
        setup_test_component_platform,
    )
except ImportError:
    from tests.common import (
        MockConfigEntry,
        async_capture_events,
        setup_test_component_platform,
    )

from typing import TYPE_CHECKING

from .fakes import Call, FakeLight

if TYPE_CHECKING:
    from freezegun.api import FrozenDateTimeFactory

LAMP = "light.lamp"


async def user(hass: HomeAssistant, service: str, entity_id: str, **data) -> Context:
    """Call a light service as a user (dashboard, automation) would."""
    context = Context()
    await hass.services.async_call(
        "light",
        service,
        {"entity_id": entity_id, **data},
        blocking=True,
        context=context,
    )
    await hass.async_block_till_done()
    return context


async def user_nowait(
    hass: HomeAssistant,
    service: str,
    entity_id: str,
    **data,
) -> Context:
    """Like `user`, without waiting for other tasks (e.g. a blocked command)."""
    context = Context()
    await hass.services.async_call(
        "light",
        service,
        {"entity_id": entity_id, **data},
        blocking=True,
        context=context,
    )
    for _ in range(10):
        await asyncio.sleep(0)
    return context


def is_al_followup(call: Call, user_context: Context, **kwargs) -> bool:
    """Check that hardware got exactly `kwargs` from AL, caused by the user's call."""
    return (
        call.service == "turn_on"
        and call.kwargs == kwargs
        and ":al:" in (call.context_id or "")
        and call.parent_id == user_context.id
    )


@pytest.fixture
async def lamp(hass: HomeAssistant) -> FakeLight:
    """Tunable-white light whose range reaches the 2000K warm-on-low floor."""
    fake = FakeLight("lamp", {ColorMode.COLOR_TEMP}, min_kelvin=2000, max_kelvin=6500)
    setup_test_component_platform(hass, "light", [fake])
    assert await async_setup_component(hass, "light", {"light": {"platform": "test"}})
    await hass.async_block_till_done()
    assert hass.states.get(LAMP) is not None
    return fake


async def setup_al(hass: HomeAssistant, **extra) -> dict[str, str]:
    """Set up one AL switch for LAMP; return its switch entity ids by role."""
    entry = MockConfigEntry(
        domain="adaptive_lighting",
        data={
            "name": "lamp_al",
            "lights": [LAMP],
            "intercept": False,
            "transition": 0,
            "initial_transition": 0,
            # One hour: no interval adaptation can happen during the test.
            "interval": 3600,
            "min_brightness": 60,
            "max_brightness": 60,
            # Fixed solar base color temperature.
            "min_color_temp": 4000,
            "max_color_temp": 4000,
            "take_over_control": True,
            "take_over_control_mode": "pause_changed",
            "detect_non_ha_changes": False,
            **extra,
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    registry = er.async_get(hass)
    switches = {
        e.unique_id: e.entity_id
        for e in er.async_entries_for_config_entry(registry, entry.entry_id)
        if e.domain == "switch"
    }
    main = [
        s.entity_id
        for s in hass.states.async_all("switch")
        if "manual_control" in s.attributes
    ]
    assert len(main) == 1, main
    return {
        "main": main[0],
        "color": switches["lamp_al_adapt_color"],
        "brightness": switches["lamp_al_adapt_brightness"],
        "sleep": switches["lamp_al_sleep_mode"],
    }


@pytest.mark.parametrize("intercept", [False, True])
async def test_brightness_only_dim_of_on_light_rewarms_immediately(
    hass: HomeAssistant,
    lamp: FakeLight,
    intercept: bool,
) -> None:
    switches = await setup_al(hass, intercept=intercept)
    assert hass.states.get(switches["main"]).state == "on"
    assert hass.states.get(switches["color"]).state == "on"

    await user(hass, "turn_on", LAMP)
    state = hass.states.get(LAMP)
    # 60 % of the 4000K base above the 2000K floor.
    assert (state.attributes["brightness"], state.attributes["color_temp_kelvin"]) == (
        153,
        3200,
    )

    lamp.calls.clear()

    # User dims the already-on light; no color in the command. Nothing else
    # runs afterwards: no interval tick (interval=3600), no adaptive_lighting.apply.
    dim = await user(hass, "turn_on", LAMP, brightness=64)

    state = hass.states.get(LAMP)
    assert state.attributes["brightness"] == 64  # user's brightness is honored
    assert state.attributes["color_mode"] == "color_temp"
    # warm-on-low for 64/255 of the 4000K base: 2000 + 2000 * 64 / 255
    assert state.attributes["color_temp_kelvin"] == 2502
    # Exactly the user's command, then one color-only follow-up from AL.
    assert len(lamp.calls) == 2, lamp.calls
    assert lamp.calls[0].kwargs == {"brightness": 64}
    assert lamp.calls[0].context_id == dim.id
    assert is_al_followup(lamp.calls[1], dim, color_temp_kelvin=2502)


async def settle(hass: HomeAssistant) -> None:
    """Run loop iterations so timers due on the (frozen) loop clock fire."""
    for _ in range(5):
        await asyncio.sleep(0)
    await hass.async_block_till_done()


def warm(brightness: int, base: int = 4000) -> int:
    """The installed warm-on-low rule: 2000K at 0 brightness, `base` at 255."""
    return round(2000 + (base - 2000) * brightness / 255)


async def lamp_on(hass: HomeAssistant, lamp: FakeLight, **al) -> dict[str, str]:
    """Set up AL, turn the lamp on (adapted to 153/3200K) and clear its calls."""
    switches = await setup_al(hass, **al)
    await user(hass, "turn_on", LAMP)
    state = hass.states.get(LAMP)
    assert state.attributes["brightness"] == 153
    assert state.attributes["color_temp_kelvin"] == warm(153) == 3200
    lamp.calls.clear()
    return switches


async def test_small_dim_below_change_threshold_rewarms(
    hass: HomeAssistant,
    lamp: FakeLight,
    freezer: FrozenDateTimeFactory,
) -> None:
    # 153 → 140 is below the 25-step threshold for device-level reports.
    await lamp_on(hass, lamp)
    freezer.tick(10)  # Past the turn-on burst window; isolates the threshold.
    dim = await user(hass, "turn_on", LAMP, brightness=140)
    assert [c.kwargs for c in lamp.calls] == [
        {"brightness": 140},
        {"color_temp_kelvin": warm(140)},
    ]
    assert is_al_followup(lamp.calls[1], dim, color_temp_kelvin=3098)
    assert hass.states.get(LAMP).attributes["color_temp_kelvin"] == 3098


async def test_dim_during_al_transition_rewarms(
    hass: HomeAssistant,
    lamp: FakeLight,
    freezer: FrozenDateTimeFactory,
) -> None:
    switches = await setup_al(hass, initial_transition=30, autoreset_control_seconds=60)
    await user(hass, "turn_on", LAMP)
    assert lamp.calls[-1].kwargs == {
        "transition": 30,
        "brightness": 153,
        "color_temp_kelvin": 3200,
    }
    manager = hass.data["adaptive_lighting"]["manager"]
    lamp.calls.clear()
    manual_events = async_capture_events(hass, "adaptive_lighting.manual_control")
    # The turn-on burst window is over, AL's own 30 s transition is not.
    freezer.tick(10)
    assert manager.transition_timers[LAMP].is_running()

    dim = await user(hass, "turn_on", LAMP, brightness=64)
    assert [c.kwargs for c in lamp.calls] == [
        {"brightness": 64},
        {"color_temp_kelvin": 2502},
    ]
    assert is_al_followup(lamp.calls[1], dim, color_temp_kelvin=2502)
    assert hass.states.get(switches["main"]).attributes["manual_control"] == [LAMP]
    assert [e.context.id for e in manual_events] == [dim.id]
    reset_timer = manager.auto_reset_manual_control_timers[LAMP]
    reset_started = reset_timer.start_time

    # The echo of the instant follow-up (sent without a transition) neither
    # restarts AL's 30 s transition timer nor renews manual control.
    freezer.tick(21)
    await settle(hass)
    assert not manager.transition_timers[LAMP].is_running()
    assert reset_timer.is_running()
    assert reset_timer.start_time == reset_started
    assert len(manual_events) == 1
    assert len(lamp.calls) == 2


async def test_dim_with_transition_keeps_caller_transition(
    hass: HomeAssistant,
    lamp: FakeLight,
    freezer: FrozenDateTimeFactory,
) -> None:
    await lamp_on(hass, lamp)
    dim = await user(hass, "turn_on", LAMP, brightness=64, transition=3)
    # The user's command reaches the hardware unchanged; color ramps alongside.
    assert lamp.calls[0].kwargs == {"brightness": 64, "transition": 3}
    assert lamp.calls[0].context_id == dim.id
    assert len(lamp.calls) == 2, lamp.calls
    assert is_al_followup(
        lamp.calls[1],
        dim,
        color_temp_kelvin=2502,
        transition=3,
    )
    freezer.tick(4)  # Expire the transition timer of the follow-up.
    await settle(hass)


async def test_pause_all_dim_does_not_adapt_color(
    hass: HomeAssistant,
    lamp: FakeLight,
    freezer: FrozenDateTimeFactory,
) -> None:
    switches = await lamp_on(hass, lamp, take_over_control_mode="pause_all")
    manual_events = async_capture_events(hass, "adaptive_lighting.manual_control")
    freezer.tick(10)  # Past the turn-on burst window: the report path is active.
    await user(hass, "turn_on", LAMP, brightness=64)
    # The dim takes over control; pause_all stops color adaptation as well.
    assert [c.kwargs for c in lamp.calls] == [{"brightness": 64}]
    assert hass.states.get(LAMP).attributes["color_temp_kelvin"] == 3200
    assert hass.states.get(switches["main"]).attributes["manual_control"] == [LAMP]
    assert len(manual_events) == 1


@pytest.mark.parametrize(
    ("params", "expected"),
    [
        ({"brightness": 64}, 64),
        ({"brightness_pct": 25}, 64),
        ({"brightness_step": -50}, 90),
        ({"brightness_step": 200}, 255),
        # HA steps a percentage on the rounded percentage scale: 55 % - 10 %.
        ({"brightness_step_pct": -10}, 115),
        ({"brightness_step_pct": 5.5}, 154),
    ],
)
async def test_dim_params_are_normalized_like_home_assistant(
    hass: HomeAssistant,
    lamp: FakeLight,
    params: dict,
    expected: int,
) -> None:
    await lamp_on(hass, lamp)
    await user(hass, "turn_on", LAMP, brightness=140)
    lamp.calls.clear()
    dim = await user(hass, "turn_on", LAMP, **params)
    assert lamp.calls[0].kwargs == {"brightness": expected}
    assert hass.states.get(LAMP).attributes["brightness"] == expected
    assert len(lamp.calls) == 2, lamp.calls
    assert is_al_followup(lamp.calls[1], dim, color_temp_kelvin=warm(expected))
    assert hass.states.get(LAMP).attributes["color_temp_kelvin"] == warm(expected)


@pytest.fixture
async def color_lamp(hass: HomeAssistant) -> FakeLight:
    """LAMP with every color mode that can be combined with color temperature."""
    fake = FakeLight(
        "lamp",
        {
            ColorMode.COLOR_TEMP,
            ColorMode.HS,
            ColorMode.XY,
            ColorMode.RGB,
            ColorMode.RGBW,
            ColorMode.RGBWW,
            ColorMode.WHITE,
        },
        min_kelvin=2000,
        max_kelvin=6500,
    )
    setup_test_component_platform(hass, "light", [fake])
    assert await async_setup_component(hass, "light", {"light": {"platform": "test"}})
    await hass.async_block_till_done()
    return fake


def al_calls(lamp: FakeLight) -> list[Call]:
    return [c for c in lamp.calls if ":al:" in (c.context_id or "")]


@pytest.mark.parametrize(
    "color",
    [
        {"color_temp_kelvin": 5000},
        {"hs_color": [240, 100]},
        {"rgb_color": [255, 0, 0]},
        {"rgbw_color": [255, 0, 0, 10]},
        {"rgbww_color": [255, 0, 0, 10, 10]},
        {"xy_color": [0.2, 0.3]},
        {"color_name": "red"},
        {"white": True},
        {"profile": "relax"},
    ],
    ids=lambda c: next(iter(c)),
)
async def test_dim_with_explicit_color_is_not_overridden(
    hass: HomeAssistant,
    color_lamp: FakeLight,
    color: dict,
) -> None:
    switches = await lamp_on(hass, color_lamp)
    dim = await user(hass, "turn_on", LAMP, brightness=64, **color)
    assert len(color_lamp.calls) == 1, color_lamp.calls
    assert color_lamp.calls[0].context_id == dim.id
    assert al_calls(color_lamp) == []
    # The explicit color is held afterwards, also for a later plain dim.
    manual = hass.states.get(switches["main"]).attributes["manual_control"]
    assert manual == [LAMP]
    color_lamp.calls.clear()
    await user(hass, "turn_on", LAMP, brightness=30)
    assert [c.kwargs for c in color_lamp.calls] == [{"brightness": 30}]


@pytest.mark.parametrize("attr", ["kelvin", "color_temp"])
async def test_dim_with_legacy_color_respects_core_schema(
    hass: HomeAssistant,
    color_lamp: FakeLight,
    attr: str,
) -> None:
    """Early HA 2026 accepts color aliases; later cores reject them."""
    await lamp_on(hass, color_lamp)
    if hasattr(light_domain, "_DEPRECATED_ATTR_COLOR_TEMP"):
        value = 4000 if attr == "kelvin" else 250
        await user(hass, "turn_on", LAMP, brightness=64, **{attr: value})
        assert [c.kwargs for c in color_lamp.calls] == [
            {"brightness": 64, "color_temp_kelvin": 4000},
        ]
        return
    with pytest.raises(Exception, match=attr):
        await user(hass, "turn_on", LAMP, brightness=64, **{attr: 300})
    assert color_lamp.calls == []
    assert hass.states.get(LAMP).attributes["color_temp_kelvin"] == 3200


async def test_dim_of_full_color_lamp_adapts_color_temp(
    hass: HomeAssistant,
    color_lamp: FakeLight,
) -> None:
    await lamp_on(hass, color_lamp)
    dim = await user(hass, "turn_on", LAMP, brightness=64)
    assert [c.kwargs for c in color_lamp.calls] == [
        {"brightness": 64},
        {"color_temp_kelvin": 2502},
    ]
    assert is_al_followup(color_lamp.calls[1], dim, color_temp_kelvin=2502)


async def test_held_manual_color_is_kept_on_later_dim(
    hass: HomeAssistant,
    color_lamp: FakeLight,
    freezer: FrozenDateTimeFactory,
) -> None:
    await lamp_on(hass, color_lamp)
    await user(hass, "turn_on", LAMP, hs_color=[240, 100])
    freezer.tick(60)
    color_lamp.calls.clear()
    await user(hass, "turn_on", LAMP, brightness=64)
    assert [c.kwargs for c in color_lamp.calls] == [{"brightness": 64}]
    attributes = hass.states.get(LAMP).attributes
    assert (attributes["color_mode"], attributes["hs_color"]) == ("hs", (240, 100))


async def switch_off(hass: HomeAssistant, entity_id: str, *, wait: bool = True) -> None:
    await hass.services.async_call(
        "switch",
        "turn_off",
        {"entity_id": entity_id},
        blocking=True,
    )
    if wait:
        await hass.async_block_till_done()


@pytest.mark.parametrize("which", ["main", "color"])
async def test_dim_with_al_or_adapt_color_off_keeps_color(
    hass: HomeAssistant,
    lamp: FakeLight,
    which: str,
) -> None:
    switches = await lamp_on(hass, lamp)
    await switch_off(hass, switches[which])
    lamp.calls.clear()
    await user(hass, "turn_on", LAMP, brightness=64)
    assert [c.kwargs for c in lamp.calls] == [{"brightness": 64}]
    assert hass.states.get(LAMP).attributes["color_temp_kelvin"] == 3200


async def test_dim_with_adapt_brightness_off_still_adapts_color(
    hass: HomeAssistant,
    lamp: FakeLight,
) -> None:
    switches = await lamp_on(hass, lamp)
    await switch_off(hass, switches["brightness"])
    assert hass.states.get(switches["brightness"]).state == "off"
    lamp.calls.clear()
    dim = await user(hass, "turn_on", LAMP, brightness=64)
    assert [c.kwargs for c in lamp.calls] == [
        {"brightness": 64},
        {"color_temp_kelvin": 2502},
    ]
    assert is_al_followup(lamp.calls[1], dim, color_temp_kelvin=2502)


@pytest.mark.parametrize("delay", [0, 10])
async def test_dim_without_take_over_control_keeps_existing_behavior(
    hass: HomeAssistant,
    lamp: FakeLight,
    freezer: FrozenDateTimeFactory,
    delay: int,
) -> None:
    """Without take_over_control, AL does not react to manual changes at all."""
    switches = await lamp_on(hass, lamp, take_over_control=False)
    manual_events = async_capture_events(hass, "adaptive_lighting.manual_control")
    freezer.tick(delay)
    await user(hass, "turn_on", LAMP, brightness=64)
    assert [c.kwargs for c in lamp.calls] == [{"brightness": 64}]
    assert hass.states.get(switches["main"]).attributes["manual_control"] == []
    assert manual_events == []


async def lamp_with_range(
    hass: HomeAssistant,
    min_kelvin: int,
    max_kelvin: int,
) -> FakeLight:
    fake = FakeLight(
        "lamp",
        {ColorMode.COLOR_TEMP},
        min_kelvin=min_kelvin,
        max_kelvin=max_kelvin,
    )
    setup_test_component_platform(hass, "light", [fake])
    assert await async_setup_component(hass, "light", {"light": {"platform": "test"}})
    await hass.async_block_till_done()
    return fake


@pytest.mark.parametrize(
    ("device_range", "base", "brightness", "expected"),
    [
        # Interpolate from the literal 2000K, then clamp to the device range.
        ((2700, 6500), 4000, 200, 3569),  # not 2700 + 1300 * 200 / 255
        ((2700, 6500), 4000, 64, 2700),  # 2502 clamped up
        ((2200, 6500), 4000, 10, 2200),  # 2078 clamped up
        ((2200, 5000), 6500, 255, 5000),  # 6500 clamped down
        ((2200, 6500), 6500, 128, 4259),
    ],
)
async def test_dim_interpolates_from_2000k_then_clamps_to_device_range(
    hass: HomeAssistant,
    device_range: tuple[int, int],
    base: int,
    brightness: int,
    expected: int,
) -> None:
    lamp = await lamp_with_range(hass, *device_range)
    await setup_al(hass, min_color_temp=base, max_color_temp=base)
    await user(hass, "turn_on", LAMP)
    lamp.calls.clear()
    dim = await user(hass, "turn_on", LAMP, brightness=brightness)
    assert lamp.calls[0].kwargs == {"brightness": brightness}
    followups = [c.kwargs for c in al_calls(lamp)]
    assert followups == [{"color_temp_kelvin": expected}]
    assert lamp.calls[1].parent_id == dim.id
    assert hass.states.get(LAMP).attributes["color_temp_kelvin"] == expected


async def sleep_on(hass: HomeAssistant, switches: dict[str, str]) -> None:
    await hass.services.async_call(
        "switch",
        "turn_on",
        {"entity_id": switches["sleep"]},
        blocking=True,
    )
    await hass.async_block_till_done()
    assert hass.states.get(switches["sleep"]).state == "on"


async def test_dim_in_sleep_mode_warms_the_sleep_color_temp(
    hass: HomeAssistant,
    lamp: FakeLight,
) -> None:
    switches = await setup_al(
        hass,
        sleep_rgb_or_color_temp="color_temp",
        sleep_color_temp=2600,
        sleep_brightness=50,
    )
    await sleep_on(hass, switches)
    await user(hass, "turn_on", LAMP)
    state = hass.states.get(LAMP).attributes
    # The adaptive sleep brightness is 50 %: 2000 + (2600 - 2000) * 0.5
    assert (state["brightness"], state["color_temp_kelvin"]) == (128, 2300)
    lamp.calls.clear()
    await user(hass, "turn_on", LAMP, brightness=64)
    assert [c.kwargs for c in lamp.calls] == [
        {"brightness": 64},
        {"color_temp_kelvin": warm(64, 2600)},
    ]


async def test_dim_in_sleep_rgb_mode_sends_the_sleep_rgb_color(
    hass: HomeAssistant,
    color_lamp: FakeLight,
) -> None:
    switches = await setup_al(
        hass,
        sleep_rgb_or_color_temp="rgb_color",
        sleep_rgb_color=[255, 56, 0],
        sleep_brightness=50,
    )
    await sleep_on(hass, switches)
    await user(hass, "turn_on", LAMP, hs_color=[0, 0])  # leave the sleep color
    await hass.services.async_call(
        "adaptive_lighting",
        "set_manual_control",
        {"entity_id": "switch.adaptive_lighting_lamp_al", "manual_control": False},
        blocking=True,
    )
    color_lamp.calls.clear()
    dim = await user(hass, "turn_on", LAMP, brightness=64)
    assert [c.kwargs for c in color_lamp.calls] == [
        {"brightness": 64},
        {"rgb_color": (255, 56, 0)},
    ]
    assert is_al_followup(color_lamp.calls[1], dim, rgb_color=(255, 56, 0))


async def test_dim_with_prefer_rgb_color_sends_rgb_not_color_temp(
    hass: HomeAssistant,
    color_lamp: FakeLight,
) -> None:
    await setup_al(hass, prefer_rgb_color=True)
    await user(hass, "turn_on", LAMP)
    assert hass.states.get(LAMP).attributes["color_mode"] == "rgb"
    rgb = hass.states.get(LAMP).attributes["rgb_color"]
    await user(hass, "turn_on", LAMP, hs_color=[0, 0])
    await hass.services.async_call(
        "adaptive_lighting",
        "set_manual_control",
        {"entity_id": "switch.adaptive_lighting_lamp_al", "manual_control": False},
        blocking=True,
    )
    color_lamp.calls.clear()
    await user(hass, "turn_on", LAMP, brightness=64)
    assert [c.kwargs for c in color_lamp.calls] == [
        {"brightness": 64},
        {"rgb_color": rgb},  # the adaptive color as-is, no warm-on-low mapping
    ]


async def test_dim_with_forced_rgb_after_sunset_sends_rgb(
    hass: HomeAssistant,
    color_lamp: FakeLight,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # AL's settings use their own `utcnow` reference, so freezegun cannot move it.
    night = datetime.datetime(2026, 1, 15, 9, tzinfo=datetime.UTC)  # 01:00 local
    monkeypatch.setattr(color_and_brightness, "utcnow", lambda: night)
    await setup_al(
        hass,
        sleep_rgb_or_color_temp="rgb_color",
        sleep_rgb_color=[255, 56, 0],
        transition_until_sleep=True,
    )
    await user(hass, "turn_on", LAMP)
    assert "rgb_color" in color_lamp.calls[-1].kwargs, color_lamp.calls  # forced RGB
    rgb = hass.states.get(LAMP).attributes["rgb_color"]
    await user(hass, "turn_on", LAMP, hs_color=[0, 0])
    await hass.services.async_call(
        "adaptive_lighting",
        "set_manual_control",
        {"entity_id": "switch.adaptive_lighting_lamp_al", "manual_control": False},
        blocking=True,
    )
    color_lamp.calls.clear()
    await user(hass, "turn_on", LAMP, brightness=64)
    assert [c.kwargs for c in color_lamp.calls] == [
        {"brightness": 64},
        {"rgb_color": rgb},
    ]


async def test_dim_of_rgb_only_light_sends_adaptive_rgb(hass: HomeAssistant) -> None:
    strip = FakeLight("lamp", {ColorMode.RGB})
    setup_test_component_platform(hass, "light", [strip])
    assert await async_setup_component(hass, "light", {"light": {"platform": "test"}})
    await setup_al(hass)
    await user(hass, "turn_on", LAMP)
    rgb = hass.states.get(LAMP).attributes["rgb_color"]
    await user(hass, "turn_on", LAMP, hs_color=[0, 0])
    await hass.services.async_call(
        "adaptive_lighting",
        "set_manual_control",
        {"entity_id": "switch.adaptive_lighting_lamp_al", "manual_control": False},
        blocking=True,
    )
    strip.calls.clear()
    await user(hass, "turn_on", LAMP, brightness=64)
    assert [c.kwargs for c in strip.calls] == [{"brightness": 64}, {"rgb_color": rgb}]


@pytest.mark.parametrize(
    "params",
    [{"brightness": 0}, {"brightness_step": -255}, {"brightness_pct": 0}],
)
async def test_dim_to_zero_turns_off_without_follow_up(
    hass: HomeAssistant,
    lamp: FakeLight,
    params: dict,
) -> None:
    await lamp_on(hass, lamp)
    await user(hass, "turn_on", LAMP, **params)
    assert lamp.services() == ["turn_off"]
    assert hass.states.get(LAMP).state == "off"
    assert al_calls(lamp) == []


async def start_gated_dim(
    hass: HomeAssistant,
    lamp: FakeLight,
    **params,
) -> tuple[Context, asyncio.Event, asyncio.Task]:
    """Start a dim whose hardware command blocks until the returned gate is set."""
    gate = asyncio.Event()
    lamp.gate = gate
    context = Context()
    task = hass.async_create_task(
        hass.services.async_call(
            "light",
            "turn_on",
            {"entity_id": LAMP, **params},
            blocking=True,
            context=context,
        ),
    )
    for _ in range(10):
        await asyncio.sleep(0)
    assert lamp.calls[-1].context_id == context.id  # waiting at the hardware
    return context, gate, task


async def release(hass: HomeAssistant, gate: asyncio.Event, task: asyncio.Task) -> None:
    gate.set()
    await task
    await hass.async_block_till_done()


async def test_rapid_dims_latest_intent_wins(
    hass: HomeAssistant,
    lamp: FakeLight,
) -> None:
    await lamp_on(hass, lamp)
    _, gate, task = await start_gated_dim(hass, lamp, brightness=200)
    latest = await user_nowait(hass, "turn_on", LAMP, brightness=64)
    await release(hass, gate, task)
    assert [c.kwargs for c in al_calls(lamp)] == [{"color_temp_kelvin": warm(64)}]
    assert is_al_followup(al_calls(lamp)[0], latest, color_temp_kelvin=warm(64))
    assert hass.states.get(LAMP).attributes["color_temp_kelvin"] == warm(64)


async def test_stale_dim_does_not_override_newer_color(
    hass: HomeAssistant,
    color_lamp: FakeLight,
) -> None:
    await lamp_on(hass, color_lamp)
    _, gate, task = await start_gated_dim(hass, color_lamp, brightness=64)
    await user_nowait(hass, "turn_on", LAMP, hs_color=[240, 100])
    await release(hass, gate, task)
    assert al_calls(color_lamp) == []
    assert hass.states.get(LAMP).attributes["hs_color"] == (240, 100)


@pytest.mark.parametrize("which", ["main", "color"])
async def test_stale_dim_does_not_adapt_after_switch_turned_off(
    hass: HomeAssistant,
    lamp: FakeLight,
    which: str,
) -> None:
    switches = await lamp_on(hass, lamp)
    _, gate, task = await start_gated_dim(hass, lamp, brightness=64)
    await switch_off(hass, switches[which], wait=False)
    await release(hass, gate, task)
    assert al_calls(lamp) == []
    assert hass.states.get(LAMP).attributes["color_temp_kelvin"] == 3200


async def test_stale_dim_does_not_adapt_after_turn_off(
    hass: HomeAssistant,
    lamp: FakeLight,
) -> None:
    await lamp_on(hass, lamp)
    _, gate, task = await start_gated_dim(hass, lamp, brightness=64)
    await user_nowait(hass, "turn_off", LAMP)
    # The fake applies the stale dim last (as late hardware could); AL must
    # not act on the dim intent that the newer turn_off replaced.
    await release(hass, gate, task)
    assert al_calls(lamp) == []


class SlowLight(FakeLight):
    """Once `slow`, commands only show up in the state when the light reports."""

    slow = False

    async def async_turn_on(self, **kwargs) -> None:
        """Optionally delay state reports until the test supplies them."""
        if not self.slow:
            await super().async_turn_on(**kwargs)
            return
        await self._maybe_block("turn_on", kwargs)  # sent, nothing reported yet

    def report(self, *, device: bool = False, **attributes) -> None:
        """Report progress, under the last command's context or as the device."""
        if device:
            self._context = None
        self._attr_brightness = attributes.get("brightness", self._attr_brightness)
        self._attr_color_temp_kelvin = attributes.get(
            "color_temp_kelvin",
            self._attr_color_temp_kelvin,
        )
        self.async_write_ha_state()


@pytest.mark.parametrize(
    ("mode", "final_brightness"),
    [("pause_changed", 64), ("pause_changed", 67), ("pause_all", 64)],
)
async def test_slow_light_follow_up_uses_the_call_not_the_reports(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mode: str,
    final_brightness: int,
) -> None:
    lamp = SlowLight("lamp", {ColorMode.COLOR_TEMP}, min_kelvin=2000, max_kelvin=6500)
    setup_test_component_platform(hass, "light", [lamp])
    assert await async_setup_component(hass, "light", {"light": {"platform": "test"}})
    switches = await lamp_on(hass, lamp, take_over_control_mode=mode)
    manual_events = async_capture_events(hass, "adaptive_lighting.manual_control")
    lamp.slow = True
    freezer.tick(10)

    dim = await user(hass, "turn_on", LAMP, brightness=64, transition=3)
    assert hass.states.get(LAMP).attributes["brightness"] == 153  # nothing reported
    expected = [{"brightness": 64, "transition": 3}]
    if mode == "pause_changed":
        # The follow-up comes from the call's intent, not from a report.
        expected.append({"color_temp_kelvin": 2502, "transition": 3})
        assert is_al_followup(lamp.calls[1], dim, color_temp_kelvin=2502, transition=3)
    assert [c.kwargs for c in lamp.calls] == expected

    # Progress reports while ramping, then the (late, not exact) final report.
    # The color only ramps when AL sent the follow-up; it ends near 2502K.
    ramp = (2900, 2700, 2510) if mode == "pause_changed" else (3200, 3200, 3200)
    lamp.report(brightness=120, color_temp_kelvin=ramp[0])
    await settle(hass)
    for delay, report in [
        (1, {"brightness": 90, "color_temp_kelvin": ramp[1]}),
        (3, {"brightness": final_brightness, "color_temp_kelvin": ramp[2]}),
        (10, {}),
    ]:
        freezer.tick(delay)
        await settle(hass)  # let due timers expire first
        lamp.report(device=True, **report)
        await settle(hass)

    assert [c.kwargs for c in lamp.calls] == expected
    assert len(manual_events) == 1
    assert hass.states.get(switches["main"]).attributes["manual_control"] == [LAMP]


@pytest.fixture
async def room(hass: HomeAssistant) -> dict[str, FakeLight]:
    """LAMP, a second tunable lamp and an RGB-only strip."""
    fakes = {
        LAMP: FakeLight(
            "lamp",
            {ColorMode.COLOR_TEMP},
            min_kelvin=2000,
            max_kelvin=6500,
        ),
        "light.lamp2": FakeLight(
            "lamp2",
            {ColorMode.COLOR_TEMP},
            min_kelvin=2000,
            max_kelvin=6500,
        ),
        "light.strip": FakeLight("strip", {ColorMode.RGB}),
    }
    setup_test_component_platform(hass, "light", list(fakes.values()))
    assert await async_setup_component(hass, "light", {"light": {"platform": "test"}})
    await hass.async_block_till_done()
    return fakes


async def light_group(hass: HomeAssistant, members: list[str]) -> str:
    assert await async_setup_component(hass, "group", {})
    entry = MockConfigEntry(
        domain="group",
        title="Grp",
        options={
            "group_type": "light",
            "name": "Grp",
            "entities": members,
            "hide_members": False,
            "all": False,
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return "light.grp"


@pytest.mark.parametrize("intercept", [False, True])
async def test_dim_of_group_with_expanded_members_adapts_each_member(
    hass: HomeAssistant,
    room: dict[str, FakeLight],
    intercept: bool,
) -> None:
    group = await light_group(hass, [LAMP, "light.strip"])
    switches = await setup_al(
        hass,
        lights=[group],
        expand_light_groups=True,
        intercept=intercept,
    )
    await user(hass, "turn_on", group)
    rgb = hass.states.get(switches["main"]).attributes["rgb_color"]  # adaptive RGB
    assert hass.states.get(LAMP).attributes["color_temp_kelvin"] == 3200
    for fake in room.values():
        fake.calls.clear()

    dim = await user(hass, "turn_on", group, brightness=64)
    lamp, strip = room[LAMP], room["light.strip"]
    assert [c.kwargs for c in lamp.calls] == [
        {"brightness": 64},
        {"color_temp_kelvin": 2502},
    ]
    assert is_al_followup(lamp.calls[1], dim, color_temp_kelvin=2502)
    assert [c.kwargs for c in strip.calls] == [{"brightness": 64}, {"rgb_color": rgb}]
    assert is_al_followup(strip.calls[1], dim, rgb_color=rgb)


async def test_dim_of_group_as_one_light_adapts_the_group(
    hass: HomeAssistant,
    room: dict[str, FakeLight],
) -> None:
    group = await light_group(hass, [LAMP, "light.lamp2"])
    await setup_al(hass, lights=[group], expand_light_groups=False)
    await user(hass, "turn_on", group)
    for fake in room.values():
        fake.calls.clear()
    service_calls = async_capture_events(hass, "call_service")

    dim = await user(hass, "turn_on", group, brightness=64)
    followups = [
        e
        for e in service_calls
        if e.context.parent_id == dim.id
        and e.data["service_data"]["entity_id"] == group
    ]
    assert [e.data["service_data"] for e in followups] == [
        {"entity_id": group, "color_temp_kelvin": 2502},
    ]
    for member in (LAMP, "light.lamp2"):
        assert [c.kwargs for c in room[member].calls] == [
            {"brightness": 64},
            {"color_temp_kelvin": 2502},
        ]
        assert hass.states.get(member).attributes["color_temp_kelvin"] == 2502


async def test_dim_by_area_and_device_target_resolves_through_registries(
    hass: HomeAssistant,
    room: dict[str, FakeLight],
) -> None:
    from homeassistant.helpers import area_registry as ar
    from homeassistant.helpers import device_registry as dr

    config_entry = MockConfigEntry(domain="test")
    config_entry.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=config_entry.entry_id,
        identifiers={("test", "lamp")},
    )
    area = ar.async_get(hass).async_create("Den")
    entities = er.async_get(hass)
    entities.async_update_entity(LAMP, device_id=device.id)
    entities.async_update_entity("light.lamp2", area_id=area.id)
    await setup_al(hass, lights=[LAMP, "light.lamp2"])
    await user(hass, "turn_on", LAMP)
    await user(hass, "turn_on", "light.lamp2")
    for fake in room.values():
        fake.calls.clear()

    by_device = await hass_user_target(hass, {"device_id": device.id}, brightness=64)
    by_area = await hass_user_target(hass, {"area_id": area.id}, brightness=30)
    assert [c.kwargs for c in room[LAMP].calls] == [
        {"brightness": 64},
        {"color_temp_kelvin": 2502},
    ]
    assert room[LAMP].calls[1].parent_id == by_device.id
    assert [c.kwargs for c in room["light.lamp2"].calls] == [
        {"brightness": 30},
        {"color_temp_kelvin": warm(30)},
    ]
    assert room["light.lamp2"].calls[1].parent_id == by_area.id


async def hass_user_target(hass: HomeAssistant, target: dict, **data) -> Context:
    context = Context()
    await hass.services.async_call(
        "light",
        "turn_on",
        data,
        target=target,
        blocking=True,
        context=context,
    )
    await hass.async_block_till_done()
    return context


async def test_dim_of_all_lights_adapts_controlled_on_lights(
    hass: HomeAssistant,
    room: dict[str, FakeLight],
) -> None:
    await setup_al(hass, lights=[LAMP, "light.lamp2"])
    await user(hass, "turn_on", LAMP)  # lamp2 stays off, strip is not controlled
    await user(hass, "turn_on", "light.strip")
    for fake in room.values():
        fake.calls.clear()
    dim = await user(hass, "turn_on", "all", brightness=64)
    assert [c.kwargs for c in room[LAMP].calls] == [
        {"brightness": 64},
        {"color_temp_kelvin": 2502},
    ]
    assert is_al_followup(room[LAMP].calls[1], dim, color_temp_kelvin=2502)
    assert [c.kwargs for c in room["light.strip"].calls] == [{"brightness": 64}]
    # The off lamp2 is turned on by the call (its off → on adaptation is the
    # existing turn-on behavior, not asserted here).
    assert hass.states.get("light.lamp2").state == "on"


async def test_turn_on_without_target_is_rejected(
    hass: HomeAssistant,
    room: dict[str, FakeLight],
) -> None:
    await setup_al(hass, lights=[LAMP])
    await user(hass, "turn_on", LAMP)
    room[LAMP].calls.clear()
    with pytest.raises(Exception, match="at least one of"):
        await hass.services.async_call(
            "light",
            "turn_on",
            {"brightness": 64},
            blocking=True,
        )
    await hass.async_block_till_done()
    assert room[LAMP].calls == []


async def test_intercepted_multi_light_dim_of_on_and_off_lights(
    hass: HomeAssistant,
    room: dict[str, FakeLight],
) -> None:
    await setup_al(
        hass,
        lights=[LAMP, "light.lamp2"],
        intercept=True,
        multi_light_intercept=True,
    )
    await user(hass, "turn_on", LAMP)
    room[LAMP].calls.clear()
    service_calls = async_capture_events(hass, "call_service")
    dim = await user(hass, "turn_on", [LAMP, "light.lamp2"], brightness=64)
    # lamp2 is turned on by the intercepted call, with the matching color.
    assert room["light.lamp2"].calls[0].kwargs == {
        "brightness": 64,
        "color_temp_kelvin": 2502,
    }
    # The already-on lamp gets the user's brightness and one color follow-up.
    lamp_calls = room[LAMP].calls
    assert [c.kwargs for c in lamp_calls] == [
        {"brightness": 64},
        {"color_temp_kelvin": 2502},
    ]
    assert ":al:" in lamp_calls[1].context_id
    assert hass.states.get(LAMP).attributes["color_temp_kelvin"] == 2502
    # AL re-issues the user's call for the already-on lamp ("skipped") and the
    # follow-up belongs to that call, which belongs to the user's call.
    [skipped] = [e.context for e in service_calls if ":skpp:" in e.context.id]
    assert (skipped.parent_id, lamp_calls[1].parent_id) == (dim.id, skipped.id)


@pytest.mark.parametrize("second_on", [False, True])
async def test_dim_of_light_with_two_owners(
    hass: HomeAssistant,
    lamp: FakeLight,
    second_on: bool,
) -> None:
    switches = await setup_al(hass)
    entry = MockConfigEntry(
        domain="adaptive_lighting",
        data={
            "name": "other_al",
            "lights": [LAMP],
            "interval": 3600,
            "min_color_temp": 6000,
            "max_color_temp": 6000,
            "take_over_control": True,
            "detect_non_ha_changes": False,
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    other = "switch.adaptive_lighting_other_al"
    assert hass.states.get(other).state == "on"
    if not second_on:
        await switch_off(hass, other)
    await user(hass, "turn_on", LAMP)
    lamp.calls.clear()
    await user(hass, "turn_on", LAMP, brightness=64)
    if second_on:
        # Ambiguous owner: like AL's interceptor and apply, adapt nothing.
        assert [c.kwargs for c in lamp.calls] == [{"brightness": 64}]
    else:
        assert [c.kwargs for c in lamp.calls] == [
            {"brightness": 64},
            {"color_temp_kelvin": 2502},
        ]
    assert hass.states.get(switches["main"]).attributes["manual_control"] == [LAMP]


async def test_queued_dim_cannot_overwrite_later_explicit_color(
    hass,
    lamp,
    monkeypatch,
):
    await lamp_on(hass, lamp)
    switch = _switch_with_lights(hass, [LAMP], expand_light_groups=False)
    original = switch.execute_cancellable_adaptation_calls
    entered = asyncio.Event()
    release = asyncio.Event()

    async def gated(data):
        entered.set()
        await release.wait()
        await original(data)

    monkeypatch.setattr(switch, "execute_cancellable_adaptation_calls", gated)
    await hass.services.async_call(
        "light",
        "turn_on",
        {"entity_id": LAMP, "brightness": 64},
        blocking=True,
        context=Context(),
    )
    await asyncio.wait_for(entered.wait(), 2)
    await hass.services.async_call(
        "light",
        "turn_on",
        {"entity_id": LAMP, "color_temp_kelvin": 5000},
        blocking=True,
        context=Context(),
    )
    release.set()
    await hass.async_block_till_done()
    assert hass.states.get(LAMP).attributes["color_temp_kelvin"] == 5000, lamp.calls


@pytest.mark.parametrize("reuse_context", [False, True])
async def test_newest_dim_wins_when_old_followup_was_queued(
    hass,
    lamp,
    monkeypatch,
    reuse_context,
):
    await lamp_on(hass, lamp)
    switch = _switch_with_lights(hass, [LAMP], expand_light_groups=False)
    original = switch.execute_cancellable_adaptation_calls
    entered = asyncio.Event()
    release = asyncio.Event()
    first = True

    async def gated(data):
        nonlocal first
        if first:
            first = False
            entered.set()
            await release.wait()
        await original(data)

    monkeypatch.setattr(switch, "execute_cancellable_adaptation_calls", gated)
    context = Context()
    await hass.services.async_call(
        "light",
        "turn_on",
        {"entity_id": LAMP, "brightness": 64},
        blocking=True,
        context=context,
    )
    await asyncio.wait_for(entered.wait(), 2)
    await hass.services.async_call(
        "light",
        "turn_on",
        {"entity_id": LAMP, "brightness": 140},
        blocking=True,
        context=context if reuse_context else Context(),
    )
    # Give the new followup a chance to finish, without awaiting the gated old one.
    for _ in range(20):
        await asyncio.sleep(0)
    release.set()
    await hass.async_block_till_done()
    assert hass.states.get(LAMP).attributes["brightness"] == 140
    assert hass.states.get(LAMP).attributes["color_temp_kelvin"] == warm(
        140,
    ), lamp.calls
