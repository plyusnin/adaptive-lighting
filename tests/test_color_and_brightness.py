import dataclasses
import datetime as dt
import zoneinfo
from pathlib import Path

import astral.sun
import pytest
from astral import LocationInfo
from astral.location import Location
from homeassistant.components.adaptive_lighting.color_and_brightness import (
    _POLAR_SUN_EVENT_OFFSET,
    SunEvent,
    SunEvents,
    SunLightSettings,
    clamp,
    color_temperature_to_planckian_xy,
    lerp_color_hsv,
)
from homeassistant.util.color import color_temperature_to_rgb

# Create a mock astral location object (its `.observer` is passed to `SunEvents`)
location = Location(LocationInfo())

LAT_LONG_TZS = [
    (52.379189, 4.899431, "Europe/Amsterdam"),
    (32.87336, -117.22743, "US/Pacific"),
    (60, 50, "GMT"),
    (60, 50, "UTC"),
]


@pytest.fixture(params=LAT_LONG_TZS)
def tzinfo_and_location(request):
    lat, long, timezone = request.param
    tzinfo = zoneinfo.ZoneInfo(timezone)
    location = Location(
        LocationInfo(
            name="name",
            region="region",
            timezone=timezone,
            latitude=lat,
            longitude=long,
        ),
    )
    return tzinfo, location


def test_replace_time(tzinfo_and_location):
    tzinfo, location = tzinfo_and_location
    sun_events = SunEvents(
        name="test",
        astral_observer=location.observer,
        sunrise_time=None,
        min_sunrise_time=None,
        max_sunrise_time=None,
        sunset_time=None,
        min_sunset_time=None,
        max_sunset_time=None,
        timezone=tzinfo,
    )

    new_time = dt.time(5, 30)
    datetime = dt.datetime(2022, 1, 1)
    replaced_time_utc = sun_events._replace_time(datetime.date(), new_time)
    assert replaced_time_utc.astimezone(tzinfo).time() == new_time


def test_sunrise_without_offset(tzinfo_and_location):
    tzinfo, location = tzinfo_and_location

    sun_events = SunEvents(
        name="test",
        astral_observer=location.observer,
        sunrise_time=None,
        min_sunrise_time=None,
        max_sunrise_time=None,
        sunset_time=None,
        min_sunset_time=None,
        max_sunset_time=None,
        timezone=tzinfo,
    )
    date = dt.datetime(2022, 1, 1).date()
    result = sun_events.sunrise(date)
    assert result == location.sunrise(date)


def test_sun_position_no_fixed_sunset_and_sunrise(tzinfo_and_location):
    tzinfo, location = tzinfo_and_location
    sun_events = SunEvents(
        name="test",
        astral_observer=location.observer,
        sunrise_time=None,
        min_sunrise_time=None,
        max_sunrise_time=None,
        sunset_time=None,
        min_sunset_time=None,
        max_sunset_time=None,
        timezone=tzinfo,
    )
    date = dt.datetime(2022, 1, 1).date()
    sunset = location.sunset(date)
    position = sun_events.sun_position(sunset)
    assert position == 0
    sunrise = location.sunrise(date)
    position = sun_events.sun_position(sunrise)
    assert position == 0
    noon = location.noon(date)
    position = sun_events.sun_position(noon)
    assert position == 1
    midnight = location.midnight(date)
    position = sun_events.sun_position(midnight)
    assert position == -1


def test_sun_position_fixed_sunset_and_sunrise(tzinfo_and_location):
    tzinfo, location = tzinfo_and_location
    sun_events = SunEvents(
        name="test",
        astral_observer=location.observer,
        sunrise_time=dt.time(6, 0),
        min_sunrise_time=None,
        max_sunrise_time=None,
        sunset_time=dt.time(18, 0),
        min_sunset_time=None,
        max_sunset_time=None,
        timezone=tzinfo,
    )
    date = dt.datetime(2022, 1, 1).date()
    sunset = sun_events.sunset(date)
    position = sun_events.sun_position(sunset)
    assert position == 0
    sunrise = sun_events.sunrise(date)
    position = sun_events.sun_position(sunrise)
    assert position == 0
    noon, midnight = sun_events.noon_and_midnight(date)
    position = sun_events.sun_position(noon)
    assert position == 1
    position = sun_events.sun_position(midnight)
    assert position == -1


def test_noon_and_midnight(tzinfo_and_location):
    tzinfo, location = tzinfo_and_location
    sun_events = SunEvents(
        name="test",
        astral_observer=location.observer,
        sunrise_time=None,
        min_sunrise_time=None,
        max_sunrise_time=None,
        sunset_time=None,
        min_sunset_time=None,
        max_sunset_time=None,
        timezone=tzinfo,
    )
    date = dt.datetime(2022, 1, 1)
    noon, midnight = sun_events.noon_and_midnight(date)
    assert noon == location.noon(date)
    assert midnight == location.midnight(date)


@pytest.mark.parametrize("day", [dt.date(2026, 4, 17), dt.date(2026, 8, 30)])
def test_midnight_falls_in_the_night_it_belongs_to(day):
    """Derived midnight must lie between sunset and the next sunrise (#1599)."""
    location = Location(
        LocationInfo(
            name="name",
            region="region",
            timezone="UTC",
            latitude=51.5,
            longitude=0.0,  # on the prime meridian
        ),
    )
    sun_events = SunEvents(
        name="test",
        astral_observer=location.observer,
        sunrise_time=None,
        min_sunrise_time=None,
        max_sunrise_time=dt.time(8, 0),
        sunset_time=None,
        min_sunset_time=dt.time(17, 0),
        max_sunset_time=dt.time(20, 0),
        timezone=zoneinfo.ZoneInfo("UTC"),
    )
    date = dt.datetime.combine(day, dt.time(12), tzinfo=dt.UTC)
    sunset = sun_events.sunset(date)
    next_sunrise = sun_events.sunrise(date + dt.timedelta(days=1))
    _, midnight = sun_events.noon_and_midnight(date)
    assert sunset < midnight < next_sunrise

    just_after_sunset = sunset + dt.timedelta(minutes=40)
    events = sun_events.prev_and_next_events(just_after_sunset)
    assert [event for event, _ in events] == [SunEvent.SUNSET, SunEvent.MIDNIGHT]
    assert sun_events.sun_position(just_after_sunset) > -0.5


def test_sun_events(tzinfo_and_location):
    tzinfo, location = tzinfo_and_location
    sun_events = SunEvents(
        name="test",
        astral_observer=location.observer,
        sunrise_time=None,
        min_sunrise_time=None,
        max_sunrise_time=None,
        sunset_time=None,
        min_sunset_time=None,
        max_sunset_time=None,
        timezone=tzinfo,
    )

    date = dt.datetime(2022, 1, 1)
    events = sun_events.sun_events(date)
    assert len(events) == 4
    assert (SunEvent.SUNRISE, location.sunrise(date).timestamp()) in events


def test_prev_and_next_events(tzinfo_and_location):
    tzinfo, location = tzinfo_and_location
    sun_events = SunEvents(
        name="test",
        astral_observer=location.observer,
        sunrise_time=None,
        min_sunrise_time=None,
        max_sunrise_time=None,
        sunset_time=None,
        min_sunset_time=None,
        max_sunset_time=None,
        timezone=tzinfo,
    )
    datetime = dt.datetime(2022, 1, 1, 10, 0)
    after_sunrise = sun_events.sunrise(datetime.date()) + dt.timedelta(hours=1)
    prev_event, next_event = sun_events.prev_and_next_events(after_sunrise)
    assert prev_event[0] == SunEvent.SUNRISE
    assert next_event[0] == SunEvent.NOON


def test_closest_event(tzinfo_and_location):
    tzinfo, location = tzinfo_and_location
    sun_events = SunEvents(
        name="test",
        astral_observer=location.observer,
        sunrise_time=None,
        min_sunrise_time=None,
        max_sunrise_time=None,
        sunset_time=None,
        min_sunset_time=None,
        max_sunset_time=None,
        timezone=tzinfo,
    )
    datetime = dt.datetime(2022, 1, 1, 6, 0)
    sunrise = sun_events.sunrise(datetime.date())
    event_name, ts = sun_events.closest_event(sunrise)
    assert event_name == SunEvent.SUNRISE
    assert ts == location.sunrise(sunrise.date()).timestamp()


def _make_brightness_settings(
    tzinfo,
    location,
    *,
    min_brightness,
    max_brightness,
    brightness_mode,
):
    """Build a SunLightSettings with only the fields brightness_pct() needs."""
    return SunLightSettings(
        name="test",
        astral_observer=location.observer,
        adapt_until_sleep=False,
        max_brightness=max_brightness,
        max_color_temp=6500,
        min_brightness=min_brightness,
        min_color_temp=2000,
        sleep_brightness=1,
        sleep_rgb_or_color_temp="color_temp",
        sleep_color_temp=2000,
        sleep_rgb_color=(255, 56, 0),
        sunrise_time=None,
        min_sunrise_time=None,
        max_sunrise_time=None,
        sunset_time=None,
        min_sunset_time=None,
        max_sunset_time=None,
        brightness_mode_time_dark=dt.timedelta(minutes=30),
        brightness_mode_time_light=dt.timedelta(minutes=30),
        brightness_mode=brightness_mode,
        timezone=tzinfo,
    )


def test_clamp_handles_inverted_bounds():
    """A user can intentionally set min_brightness > max_brightness for an
    inverted timescale (#1421, e.g. a porch light that should be brighter at
    night than during the day). clamp() must still bound the value between
    whichever of the two is actually smaller/larger, not silently collapse
    to `minimum` for every input the way `max(minimum, min(value, maximum))`
    does when minimum > maximum.
    """
    assert clamp(50, 100, 15) == 50
    assert clamp(0, 100, 15) == 15
    assert clamp(200, 100, 15) == 100


def test_clamp_normal_bounds_unaffected():
    """The ordinary min <= max case must keep behaving exactly as before."""
    assert clamp(50, 0, 100) == 50
    assert clamp(-10, 0, 100) == 0
    assert clamp(150, 0, 100) == 100


@pytest.mark.parametrize("brightness_mode", ["linear", "tanh"])
def test_brightness_pct_varies_with_inverted_brightness_bounds(
    tzinfo_and_location,
    brightness_mode,
):
    """#1421: with min_brightness > max_brightness, linear/tanh modes got
    stuck returning min_brightness for every sample, because the final
    `clamp(brightness, self.min_brightness, self.max_brightness)` call
    collapsed to `minimum` regardless of the computed value. Sampling a few
    points around sunrise must show the brightness actually move instead of
    being pinned to one value.
    """
    tzinfo, location = tzinfo_and_location
    settings = _make_brightness_settings(
        tzinfo,
        location,
        min_brightness=100,
        max_brightness=15,
        brightness_mode=brightness_mode,
    )

    sunrise = location.sunrise(dt.datetime(2022, 6, 1).date())
    samples = [
        settings.brightness_pct(
            sunrise + dt.timedelta(minutes=offset),
            is_sleep=False,
        )
        for offset in (-20, -10, 0, 10, 20)
    ]

    assert len({round(value) for value in samples}) > 1, samples
    assert all(15 <= value <= 100 for value in samples), samples


# Tromsø, Norway (69.6°N) has polar night (Nov-Jan) and midnight sun (May-Jul).
TROMSO = Location(
    LocationInfo(
        name="Tromsø",
        region="Norway",
        timezone="Europe/Oslo",
        latitude=69.6489,
        longitude=18.9551,
    ),
)
POLAR_NIGHT_DATE = dt.date(2026, 1, 7)
MIDNIGHT_SUN_DATE = dt.date(2026, 7, 7)
MCMURDO = Location(
    LocationInfo(
        name="McMurdo Station",
        region="Antarctica",
        timezone="Antarctica/McMurdo",
        latitude=-77.8419,
        longitude=166.6863,
    ),
)


def _polar_sun_events(location=TROMSO, **kwargs):
    defaults = {
        "name": "test",
        "astral_observer": location.observer,
        "sunrise_time": None,
        "min_sunrise_time": None,
        "max_sunrise_time": None,
        "sunset_time": None,
        "min_sunset_time": None,
        "max_sunset_time": None,
        "timezone": zoneinfo.ZoneInfo(location.timezone),
    }
    return SunEvents(**{**defaults, **kwargs})


def test_polar_night_synthesizes_short_day():
    # `astral` cannot compute sunrise/sunset (the sun never rises), see #1485
    with pytest.raises(ValueError):  # noqa: PT011
        astral.sun.sunrise(TROMSO.observer, POLAR_NIGHT_DATE)
    sun_events = _polar_sun_events()
    noon = astral.sun.noon(TROMSO.observer, POLAR_NIGHT_DATE)
    assert sun_events.sunrise(POLAR_NIGHT_DATE) == noon - _POLAR_SUN_EVENT_OFFSET
    assert sun_events.sunset(POLAR_NIGHT_DATE) == noon + _POLAR_SUN_EVENT_OFFSET


def test_midnight_sun_synthesizes_short_night():
    # `astral` cannot compute sunrise/sunset (the sun never sets), see #1485
    with pytest.raises(ValueError):  # noqa: PT011
        astral.sun.sunset(TROMSO.observer, MIDNIGHT_SUN_DATE)
    sun_events = _polar_sun_events()
    midnight = astral.sun.midnight(TROMSO.observer, MIDNIGHT_SUN_DATE)
    next_midnight = astral.sun.midnight(
        TROMSO.observer,
        MIDNIGHT_SUN_DATE + dt.timedelta(days=1),
    )
    assert sun_events.sunrise(MIDNIGHT_SUN_DATE) == midnight + _POLAR_SUN_EVENT_OFFSET
    assert (
        sun_events.sunset(MIDNIGHT_SUN_DATE) == next_midnight - _POLAR_SUN_EVENT_OFFSET
    )


@pytest.mark.parametrize(
    ("date", "midnight_sun"),
    [(dt.date(2026, 1, 7), True), (dt.date(2026, 7, 7), False)],
)
def test_polar_fallback_handles_southern_hemisphere(date, midnight_sun):
    sun_events = _polar_sun_events(MCMURDO)
    noon = astral.sun.noon(MCMURDO.observer, date)
    midnight = astral.sun.midnight(MCMURDO.observer, date)
    next_midnight = astral.sun.midnight(MCMURDO.observer, date + dt.timedelta(days=1))

    if midnight_sun:
        assert sun_events.sunrise(date) == midnight + _POLAR_SUN_EVENT_OFFSET
        assert sun_events.sunset(date) == next_midnight - _POLAR_SUN_EVENT_OFFSET
    else:
        assert sun_events.sunrise(date) == noon - _POLAR_SUN_EVENT_OFFSET
        assert sun_events.sunset(date) == noon + _POLAR_SUN_EVENT_OFFSET


def test_boundary_day_with_real_sunrise_and_synthetic_sunset():
    # At the start of the midnight sun period, `astral` computes a real
    # sunrise for this date but raises for sunset (this exact date depends on
    # astral's numerics). The synthetic sunset must stay consistent with the
    # nearly 24-hour day instead of collapsing into a polar-night day.
    date = dt.date(2026, 5, 18)
    astral.sun.sunrise(TROMSO.observer, date)  # does not raise
    with pytest.raises(ValueError):  # noqa: PT011
        astral.sun.sunset(TROMSO.observer, date)
    sun_events = _polar_sun_events()
    day_length = sun_events.sunset(date) - sun_events.sunrise(date)
    assert day_length > dt.timedelta(hours=22)


@pytest.mark.parametrize("date", [POLAR_NIGHT_DATE, MIDNIGHT_SUN_DATE])
def test_sun_position_on_polar_days(date):
    sun_events = _polar_sun_events()
    datetime = dt.datetime(date.year, date.month, date.day, tzinfo=dt.timezone.utc)
    noon, midnight = sun_events.noon_and_midnight(datetime)
    assert sun_events.sun_position(noon) == 1
    assert sun_events.sun_position(midnight) == -1
    assert sun_events.sun_position(sun_events.sunrise(date)) == 0
    assert sun_events.sun_position(sun_events.sunset(date)) == 0


def test_polar_night_min_max_times_shape_the_synthetic_day():
    # The (min/max)_(sunrise/sunset)_time options apply on top of the
    # synthetic sun events, so users can still shape their schedule.
    sun_events = _polar_sun_events(
        max_sunrise_time=dt.time(9, 0),
        min_sunset_time=dt.time(17, 0),
        timezone=dt.timezone.utc,
    )
    expected_sunrise = dt.datetime(2026, 1, 7, 9, 0, tzinfo=dt.timezone.utc)
    expected_sunset = dt.datetime(2026, 1, 7, 17, 0, tzinfo=dt.timezone.utc)
    assert sun_events.sunrise(POLAR_NIGHT_DATE) == expected_sunrise
    assert sun_events.sunset(POLAR_NIGHT_DATE) == expected_sunset


@pytest.mark.parametrize("date", [POLAR_NIGHT_DATE, MIDNIGHT_SUN_DATE])
@pytest.mark.parametrize(
    ("sunrise_offset", "sunset_offset"),
    [
        (dt.timedelta(hours=-20), dt.timedelta(hours=-20)),
        (dt.timedelta(hours=-20), dt.timedelta(hours=20)),
        (dt.timedelta(hours=20), dt.timedelta(hours=-20)),
        (dt.timedelta(hours=20), dt.timedelta(hours=20)),
    ],
)
def test_polar_offsets_cannot_invert_event_order(
    date,
    sunrise_offset,
    sunset_offset,
):
    sun_events = _polar_sun_events(
        sunrise_offset=sunrise_offset,
        sunset_offset=sunset_offset,
    )

    events = dict(
        sun_events.sun_events(dt.datetime.combine(date, dt.time(), tzinfo=dt.UTC)),
    )
    midnight = dt.datetime.fromtimestamp(events[SunEvent.MIDNIGHT], tz=dt.UTC)
    next_midnight = astral.sun.midnight(TROMSO.observer, date + dt.timedelta(days=1))
    noon = dt.datetime.fromtimestamp(events[SunEvent.NOON], tz=dt.UTC)
    sunrise = dt.datetime.fromtimestamp(events[SunEvent.SUNRISE], tz=dt.UTC)
    sunset = dt.datetime.fromtimestamp(events[SunEvent.SUNSET], tz=dt.UTC)

    assert midnight < sunrise < noon < sunset < next_midnight


def test_polar_fallback_applies_offsets_within_solar_anchors():
    offset = dt.timedelta(minutes=15)
    plain = _polar_sun_events()
    shifted = _polar_sun_events(
        sunrise_offset=offset,
        sunset_offset=offset,
    )

    assert (
        shifted.sunrise(MIDNIGHT_SUN_DATE) - plain.sunrise(MIDNIGHT_SUN_DATE) == offset
    )
    assert shifted.sunset(MIDNIGHT_SUN_DATE) - plain.sunset(MIDNIGHT_SUN_DATE) == offset


def test_sun_position_all_year_in_polar_region():
    # Covers the transitions into and out of polar night and midnight sun;
    # `sun_position` internally validates the order of the sun events.
    sun_events = _polar_sun_events()
    datetime = dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc)
    end = dt.datetime(2027, 1, 1, tzinfo=dt.timezone.utc)
    while datetime < end:
        position = sun_events.sun_position(datetime)
        assert -1 <= position <= 1
        datetime += dt.timedelta(hours=8)


@pytest.mark.parametrize("date", [POLAR_NIGHT_DATE, MIDNIGHT_SUN_DATE])
def test_brightness_and_color_on_polar_days(date):
    settings = SunLightSettings(
        name="test",
        astral_observer=TROMSO.observer,
        adapt_until_sleep=False,
        max_brightness=100,
        max_color_temp=5500,
        min_brightness=30,
        min_color_temp=2000,
        sleep_brightness=1,
        sleep_rgb_or_color_temp="color_temp",
        sleep_color_temp=1000,
        sleep_rgb_color=(255, 56, 0),
        sunrise_time=None,
        min_sunrise_time=None,
        max_sunrise_time=None,
        sunset_time=None,
        min_sunset_time=None,
        max_sunset_time=None,
        brightness_mode_time_dark=dt.timedelta(hours=1),
        brightness_mode_time_light=dt.timedelta(hours=1),
        timezone=zoneinfo.ZoneInfo("Europe/Oslo"),
    )
    datetime = dt.datetime(date.year, date.month, date.day, tzinfo=dt.timezone.utc)
    noon, midnight = settings.sun.noon_and_midnight(datetime)
    at_noon = settings.brightness_and_color(noon, is_sleep=False)
    assert at_noon["brightness_pct"] == 100
    assert at_noon["color_temp_kelvin"] == 5500
    at_midnight = settings.brightness_and_color(midnight, is_sleep=False)
    assert at_midnight["brightness_pct"] == 30
    assert at_midnight["color_temp_kelvin"] == 2000


def _make_color_settings(
    tzinfo,
    location,
    *,
    color_temp_mode,
    time_dark=dt.timedelta(0),
    time_light=dt.timedelta(hours=2),
    adapt_until_sleep=False,
):
    """Build a SunLightSettings for color_temp_mode tests (2700-6500 K)."""
    return SunLightSettings(
        name="test",
        astral_observer=location.observer,
        adapt_until_sleep=adapt_until_sleep,
        max_brightness=100,
        max_color_temp=6500,
        min_brightness=1,
        min_color_temp=2700,
        sleep_brightness=1,
        sleep_rgb_or_color_temp="color_temp",
        sleep_color_temp=1000,
        sleep_rgb_color=(255, 56, 0),
        sunrise_time=None,
        min_sunrise_time=None,
        max_sunrise_time=None,
        sunset_time=None,
        min_sunset_time=None,
        max_sunset_time=None,
        brightness_mode_time_dark=dt.timedelta(minutes=30),
        brightness_mode_time_light=dt.timedelta(minutes=30),
        color_temp_mode=color_temp_mode,
        color_temp_mode_time_dark=time_dark,
        color_temp_mode_time_light=time_light,
        timezone=tzinfo,
    )


def _ct(settings, when):
    return settings.brightness_and_color(when, is_sleep=False)["color_temp_kelvin"]


def test_color_temp_mode_linear_holds_max_between_ramps(tzinfo_and_location):
    """Linear mode: min at sunrise, max from sunrise+time_light until
    sunset-time_light, back to min at sunset (time_dark=0).
    """
    tzinfo, location = tzinfo_and_location
    settings = _make_color_settings(tzinfo, location, color_temp_mode="linear")
    date = dt.datetime(2022, 3, 21, tzinfo=tzinfo)
    sunrise = settings.sun.sunrise(date)
    sunset = settings.sun.sunset(date)
    hour = dt.timedelta(hours=1)

    assert _ct(settings, sunrise) == 2700
    assert _ct(settings, sunrise + hour) == 4600  # halfway up the 2 h ramp
    assert _ct(settings, sunrise + 2 * hour) == 6500
    assert _ct(settings, sunrise + 3 * hour) == 6500
    assert _ct(settings, sunset - 3 * hour) == 6500
    assert _ct(settings, sunset - 2 * hour) == 6500
    assert _ct(settings, sunset - hour) == 4600
    assert _ct(settings, sunset) == 2700
    assert _ct(settings, sunset + hour) == 2700
    assert _ct(settings, sunrise - hour) == 2700


def test_color_temp_mode_time_dark_extends_ramp_into_night(tzinfo_and_location):
    """time_dark moves the warm end of the ramp before sunrise / after sunset."""
    tzinfo, location = tzinfo_and_location
    settings = _make_color_settings(
        tzinfo,
        location,
        color_temp_mode="linear",
        time_dark=dt.timedelta(hours=1),
        time_light=dt.timedelta(hours=1),
    )
    date = dt.datetime(2022, 3, 21, tzinfo=tzinfo)
    sunrise = settings.sun.sunrise(date)
    sunset = settings.sun.sunset(date)
    hour = dt.timedelta(hours=1)
    assert _ct(settings, sunrise - hour) == 2700
    assert _ct(settings, sunrise) == 4600
    assert _ct(settings, sunrise + hour) == 6500
    assert _ct(settings, sunset - hour) == 6500
    assert _ct(settings, sunset) == 4600
    assert _ct(settings, sunset + hour) == 2700


def test_color_temp_mode_tanh_is_monotonic_and_holds(tzinfo_and_location):
    tzinfo, location = tzinfo_and_location
    settings = _make_color_settings(tzinfo, location, color_temp_mode="tanh")
    date = dt.datetime(2022, 3, 21, tzinfo=tzinfo)
    sunrise = settings.sun.sunrise(date)
    sunset = settings.sun.sunset(date)
    up = [_ct(settings, sunrise + dt.timedelta(minutes=m)) for m in range(0, 121, 10)]
    assert up == sorted(up)
    assert up[0] < 3000  # ~5 % of the range at sunrise
    assert up[-1] > 6200  # ~95 % of the range at sunrise + time_light
    assert _ct(settings, sunrise + dt.timedelta(hours=4)) == 6500
    down = [
        _ct(settings, sunset - dt.timedelta(minutes=m)) for m in range(120, -1, -10)
    ]
    assert down == sorted(down, reverse=True)


def test_color_temp_mode_default_is_unchanged(tzinfo_and_location):
    """Default mode ignores dt: same values as the sun-position curve."""
    tzinfo, location = tzinfo_and_location
    settings = _make_color_settings(tzinfo, location, color_temp_mode="default")
    date = dt.datetime(2022, 3, 21, tzinfo=tzinfo)
    sunrise = settings.sun.sunrise(date)
    for minutes in range(-120, 15 * 60, 37):
        when = sunrise + dt.timedelta(minutes=minutes)
        pos = settings.sun.sun_position(when)
        assert _ct(settings, when) == settings.color_temp_kelvin(pos)


def test_color_temp_mode_adapt_until_sleep_at_night(tzinfo_and_location):
    """After the ramp has reached min_color_temp, adapt_until_sleep still
    walks toward sleep_color_temp at night, as in default mode.
    """
    tzinfo, location = tzinfo_and_location
    linear = _make_color_settings(
        tzinfo,
        location,
        color_temp_mode="linear",
        adapt_until_sleep=True,
    )
    default = _make_color_settings(
        tzinfo,
        location,
        color_temp_mode="default",
        adapt_until_sleep=True,
    )
    date = dt.datetime(2022, 3, 21, tzinfo=tzinfo)
    sunset = linear.sun.sunset(date)
    for hours in (1, 3, 5):
        when = sunset + dt.timedelta(hours=hours)
        assert _ct(linear, when) == _ct(default, when)
        assert _ct(linear, when) < 2700


def _sunset_settings(timezone="Europe/Amsterdam", lat=52.379189, lon=4.899431, **kw):
    """Sunset mode in Amsterdam, with a virtual sunset no earlier than 17:00."""
    location = Location(LocationInfo("n", "r", timezone, lat, lon))
    settings = _make_color_settings(
        zoneinfo.ZoneInfo(timezone),
        location,
        color_temp_mode="sunset",
    )
    return dataclasses.replace(settings, min_sunset_time=dt.time(17), **kw)


def _local(settings, *args):
    return dt.datetime(*args, tzinfo=settings.timezone)


def _evening_ct(t):
    """Quadratic ease-out of the evening ramp, before rounding to 5 K."""
    return 2700 + (6500 - 2700) * (1 - t) ** 2


def test_color_temp_mode_sunset_ramps_from_real_sunset_until_23():
    """Max Kelvin until astronomical sunset + 30 min, then eases out to min at 23:00."""
    settings = _sunset_settings()
    sunset = astral.sun.sunset(settings.astral_observer, dt.date(2026, 12, 23))
    start = sunset + dt.timedelta(minutes=30)
    end = _local(settings, 2026, 12, 23, 23)
    assert start < _local(settings, 2026, 12, 23, 17)  # virtual sunset is ignored
    assert _ct(settings, start - dt.timedelta(minutes=1)) == 6500
    assert _ct(settings, start) == 6500
    # Quarter points land on 4837.5 K and 2937.5 K, so allow either rounding.
    assert _ct(settings, start + (end - start) / 4) == pytest.approx(
        _evening_ct(0.25),
        abs=5,
    )
    assert _ct(settings, start + (end - start) / 2) == 3650
    assert _ct(settings, start + (end - start) * 3 / 4) == pytest.approx(
        _evening_ct(0.75),
        abs=5,
    )
    assert _ct(settings, end) == 2700
    assert _ct(settings, end + dt.timedelta(hours=2)) == 2700


def test_color_temp_mode_sunset_keeps_evening_brightness_sleep_and_intensity():
    """The evening brightness keeps the virtual sunset; sleep is unchanged."""
    settings = _sunset_settings()
    default = dataclasses.replace(settings, color_temp_mode="default")
    day = _local(settings, 2026, 12, 23)
    for minutes in range(0, 48 * 60, 13):
        when = day + dt.timedelta(minutes=minutes)
        ours = settings.brightness_and_color(when, is_sleep=False)
        theirs = default.brightness_and_color(when, is_sleep=False)
        if settings.sun.closest_event(when)[0] == SunEvent.SUNSET:
            assert ours["brightness_pct"] == theirs["brightness_pct"]
        assert ours["sun_position"] == theirs["sun_position"]
        assert settings.brightness_and_color(
            when,
            is_sleep=True,
        ) == default.brightness_and_color(when, is_sleep=True)
    # After the real sunset but before the 17:00 virtual one: still full brightness.
    late_afternoon = _local(settings, 2026, 12, 23, 16, 50)
    assert settings.brightness_pct(late_afternoon, is_sleep=False) == 100

    evening = _local(settings, 2026, 12, 23, 19)
    full = settings.brightness_and_color(evening, is_sleep=False)
    half = dataclasses.replace(settings, intensity=50).brightness_and_color(
        evening,
        is_sleep=False,
    )
    sleep_ct = settings.sleep_color_temp
    assert 2700 < full["color_temp_kelvin"] < 6500
    assert half["color_temp_kelvin"] == round(
        sleep_ct + (full["color_temp_kelvin"] - sleep_ct) / 2,
    )


def test_color_temp_mode_sunset_late_sunset_ramps_past_midnight():
    """A sunset around 22:30 cools for 2 elapsed hours, until about 01:00."""
    settings = _sunset_settings("Europe/Oslo", 59.91, 10.75)
    sunset = astral.sun.sunset(settings.astral_observer, dt.date(2026, 7, 20))
    local_sunset = sunset.astimezone(settings.timezone)
    assert dt.time(22) <= local_sunset.time() < dt.time(23)
    start = sunset + dt.timedelta(minutes=30)
    end = start + dt.timedelta(hours=2)
    assert end.astimezone(settings.timezone).date() == dt.date(2026, 7, 21)
    assert _ct(settings, start) == 6500
    assert _ct(settings, start + dt.timedelta(minutes=30)) == pytest.approx(
        _evening_ct(0.25),
        abs=5,
    )
    assert _ct(settings, start + dt.timedelta(hours=1)) == 3650  # after midnight
    assert _ct(settings, start + dt.timedelta(minutes=90)) == pytest.approx(
        _evening_ct(0.75),
        abs=5,
    )
    assert _ct(settings, end) == 2700
    assert _ct(settings, end + dt.timedelta(hours=1)) == 2700  # before sunrise


def test_color_temp_mode_sunset_after_midnight_belongs_to_the_evening():
    """A sunset just after midnight gets 2 hours, not a ramp until 23:00."""
    settings = _sunset_settings("Atlantic/Reykjavik", 64.1466, -21.9426)
    sunsets = [
        astral.sun.sunset(settings.astral_observer, dt.date(2026, 6, day))
        for day in (20, 21, 22)
    ]
    sunset = next(s for s in sunsets if s.astimezone(settings.timezone).hour == 0)
    start = sunset + dt.timedelta(minutes=30)
    assert _ct(settings, start) == 6500
    assert _ct(settings, start + dt.timedelta(hours=1)) == 3650
    assert _ct(settings, start + dt.timedelta(hours=2)) == 2700


def _assert_continuous(settings, start, hours, max_step=100):
    """Sample every elapsed minute; return the color temperatures seen."""
    start = start.astimezone(dt.UTC)
    values = [
        _ct(settings, start + dt.timedelta(minutes=minute))
        for minute in range(hours * 60)
    ]
    steps = [abs(b - a) for a, b in zip(values, values[1:], strict=False)]
    assert max(steps) <= max_step
    return values


@pytest.mark.parametrize(
    ("date", "polar_night"),
    [(dt.date(2026, 12, 23), True), (dt.date(2026, 6, 21), False)],
)
def test_color_temp_mode_sunset_polar_fallback_has_no_jumps(date, polar_night):
    """Polar night and midnight sun use the synthetic sunset without jumps."""
    settings = _sunset_settings(
        "Europe/Oslo",
        69.6492,
        18.9553,
        color_temp_mode_time_dark=dt.timedelta(minutes=15),
        color_temp_mode_time_light=dt.timedelta(hours=2),
    )
    with pytest.raises(ValueError):
        astral.sun.sunset(settings.astral_observer, date)
    start = _local(settings, *date.timetuple()[:3])
    values = _assert_continuous(settings, start, 72, max_step=130)
    brightness = [
        _brightness(settings, start.astimezone(dt.UTC) + dt.timedelta(minutes=minute))
        for minute in range(72 * 60)
    ]
    assert max(abs(b - a) for a, b in zip(brightness, brightness[1:], strict=False)) <= 7
    if polar_night:
        assert min(values) == 2700
        assert max(values) > 4600
    else:
        assert max(values) == 6500
        assert min(values) > 2700


@pytest.mark.parametrize("date", [dt.date(2026, 3, 29), dt.date(2026, 10, 25)])
def test_color_temp_mode_sunset_ends_at_local_23_on_dst_days(date):
    """23:00 is wall-clock time on the days the clocks change."""
    settings = _sunset_settings()
    sunset = astral.sun.sunset(settings.astral_observer, date)
    start = sunset + dt.timedelta(minutes=30)
    end = _local(settings, date.year, date.month, date.day, 23)
    assert _ct(settings, start) == 6500
    assert _ct(settings, start + (end - start) / 2) == 3650
    # The ease-out flattens near the end, so check further out than 5 minutes.
    assert _ct(settings, end - dt.timedelta(minutes=15)) > 2700
    assert _ct(settings, end) == 2700
    _assert_continuous(
        settings,
        _local(settings, *date.timetuple()[:3]),
        36,
        max_step=130,
    )


def test_color_temp_mode_sunset_morning_ramps_15_minutes_around_sunrise():
    """The morning ramp spans 15 minutes either side of the adjusted sunrise.

    `min_sunrise_time` moves it, and the `color_temp_mode_time_*` durations
    are ignored.
    """
    settings = _sunset_settings(
        min_sunrise_time=dt.time(6, 30),
        color_temp_mode_time_dark=dt.timedelta(hours=6),
        color_temp_mode_time_light=dt.timedelta(hours=1),
    )
    real = astral.sun.sunrise(settings.astral_observer, dt.date(2026, 6, 22))
    assert real < _local(settings, 2026, 6, 22, 6)  # min_sunrise_time applies
    assert _ct(settings, _local(settings, 2026, 6, 22, 6, 14)) == 2700
    assert _ct(settings, _local(settings, 2026, 6, 22, 6, 15)) == 2700
    assert _ct(settings, _local(settings, 2026, 6, 22, 6, 30)) == 4600
    assert _ct(settings, _local(settings, 2026, 6, 22, 6, 45)) == 6500
    assert _ct(settings, _local(settings, 2026, 6, 22, 13)) == 6500
    _assert_continuous(settings, _local(settings, 2026, 6, 21), 48, max_step=130)

    # In winter the later astronomical sunrise wins over `min_sunrise_time`.
    sunrise = astral.sun.sunrise(settings.astral_observer, dt.date(2026, 12, 24))
    quarter = dt.timedelta(minutes=15)
    assert _ct(settings, sunrise - quarter) == 2700
    assert _ct(settings, sunrise) == 4600
    assert _ct(settings, sunrise + quarter) == 6500


def _user_sunset_settings(brightness_mode="tanh"):
    """Sunset mode with 6-hour dark brightness ramps and 06:30/21:00 limits."""
    settings = _sunset_settings(
        brightness_mode=brightness_mode,
        brightness_mode_time_dark=dt.timedelta(seconds=21600),
        brightness_mode_time_light=dt.timedelta(seconds=900),
        min_sunrise_time=dt.time(6, 30),
    )
    return dataclasses.replace(settings, min_sunset_time=dt.time(21))


def _brightness(settings, when):
    return settings.brightness_pct(when, is_sleep=False)


@pytest.mark.parametrize("brightness_mode", ["default", "linear", "tanh"])
def test_color_temp_mode_sunset_morning_brightness_ramps_around_sunrise(
    brightness_mode,
):
    """Brightness does not rise before 15 minutes ahead of the adjusted sunrise."""
    settings = _user_sunset_settings(brightness_mode)
    start = _local(settings, 2026, 6, 22, 0)
    night = [
        _brightness(settings, start + dt.timedelta(minutes=minute))
        for minute in range(6 * 60 + 15 + 1)
    ]
    assert all(b <= a for a, b in zip(night, night[1:], strict=False))
    assert night[-1] < 2  # 06:15, at most the dark tail of the evening ramp
    assert _brightness(settings, _local(settings, 2026, 6, 22, 6, 30)) == 50.5
    assert _brightness(settings, _local(settings, 2026, 6, 22, 6, 45)) == 100
    assert _brightness(settings, _local(settings, 2026, 6, 22, 12)) == 100
    # Sleep mode is untouched.
    assert settings.brightness_pct(start, is_sleep=True) == settings.sleep_brightness


@pytest.mark.parametrize("brightness_mode", ["default", "linear", "tanh"])
@pytest.mark.parametrize("date", [dt.date(2026, 6, 21), dt.date(2026, 12, 23)])
def test_color_temp_mode_sunset_keeps_evening_brightness_without_jumps(
    brightness_mode,
    date,
):
    """From solar noon to midnight brightness follows `brightness_mode` as before.

    It also continues past midnight, where the nearest event switches to the
    sunrise, until the morning ramp is brighter, so it never jumps.
    """
    settings = _user_sunset_settings(brightness_mode)
    other = dataclasses.replace(settings, color_temp_mode="default")
    start = _local(settings, *date.timetuple()[:3]).astimezone(dt.UTC)
    values = []
    for minute in range(48 * 60):
        when = start + dt.timedelta(minutes=minute)
        values.append(_brightness(settings, when))
        if settings.sun.closest_event(when)[0] == SunEvent.SUNSET:
            assert values[-1] == _brightness(other, when)
    steps = [abs(b - a) for a, b in zip(values, values[1:], strict=False)]
    assert max(steps) <= 3.5
    midnight = settings.sun.noon_and_midnight(date)[1]
    second = dt.timedelta(seconds=1)
    assert _brightness(settings, midnight - second) == pytest.approx(
        _brightness(settings, midnight + second),
        abs=0.01,
    )
    if date.month == 12:
        # min_sunset_time 21:00 delays the evening ramp.
        evening = _local(settings, 2026, 12, 23, 20, 30)
        if brightness_mode == "tanh":
            # tanh only approaches 100 asymptotically; the unclamped ramp is dimmer.
            unclamped = dataclasses.replace(settings, min_sunset_time=None)
            assert _brightness(unclamped, evening) < _brightness(settings, evening)
        else:
            assert _brightness(settings, evening) == 100


def test_color_temp_mode_sunset_is_selectable():
    """The option is offered by the options flow and the services."""
    from homeassistant.components.adaptive_lighting import const

    selectors = {key: value for key, _, value in const.VALIDATION_TUPLES}
    assert "sunset" in selectors[const.CONF_COLOR_TEMP_MODE].config["options"]
    services = (Path(const.__file__).parent / "services.yaml").read_text()
    assert "          - tanh\n          - sunset\n" in services
    assert "`sunset`" in const.DOCS[const.CONF_COLOR_TEMP_MODE]


def _fixed_day_settings(color_temp_mode, dark, light, *, rgb=False):
    """Fixed sunrise 06:00 / sunset 18:00, adapt_until_sleep on, sleep 1000 K."""
    location = Location(LocationInfo("n", "r", "UTC", 52.0, 4.9))
    return SunLightSettings(
        name="test",
        astral_observer=location.observer,
        adapt_until_sleep=True,
        max_brightness=100,
        max_color_temp=6500,
        min_brightness=1,
        min_color_temp=2700,
        sleep_brightness=1,
        sleep_rgb_or_color_temp="rgb_color" if rgb else "color_temp",
        sleep_color_temp=1000,
        sleep_rgb_color=(255, 56, 0),
        sunrise_time=dt.time(6),
        min_sunrise_time=None,
        max_sunrise_time=None,
        sunset_time=dt.time(18),
        min_sunset_time=None,
        max_sunset_time=None,
        brightness_mode_time_dark=dt.timedelta(minutes=30),
        brightness_mode_time_light=dt.timedelta(minutes=30),
        color_temp_mode=color_temp_mode,
        color_temp_mode_time_dark=dt.timedelta(seconds=dark),
        color_temp_mode_time_light=dt.timedelta(seconds=light),
        timezone=dt.UTC,
    )


_DAY = dt.datetime(2022, 3, 21, tzinfo=dt.UTC)


@pytest.mark.parametrize("mode", ["default", "linear", "tanh", "intensity"])
def test_planckian_white_before_rgb_sleep_blend(mode):
    """Switching from native XY to an HSV blend keeps the white point continuous."""
    dark = 900 if mode in ("linear", "tanh") else 0
    settings = dataclasses.replace(
        _fixed_day_settings(
            mode if mode != "intensity" else "default",
            dark,
            3600,
            rgb=True,
        ),
        min_color_temp=3500,
        use_xy_for_color_temp=True,
    )
    if mode == "intensity":
        start = after = _DAY + dt.timedelta(hours=12)
        blend = dataclasses.replace(settings, intensity=99)
    else:
        start = _DAY + dt.timedelta(hours=18, seconds=dark)
        after = start + dt.timedelta(seconds=1)
        blend = settings

    white = settings.brightness_and_color(start, is_sleep=False)
    assert not white["force_rgb_color"]
    result = blend.brightness_and_color(after, is_sleep=False)
    assert result["force_rgb_color"]
    assert result["xy_color"] == pytest.approx(
        color_temperature_to_planckian_xy(white["color_temp_kelvin"]),
        abs=0.007,
    )
    assert (
        blend.brightness_and_color(after, is_sleep=True)["rgb_color"]
        == settings.sleep_rgb_color
    )


@pytest.mark.parametrize(
    ("color_temp_mode", "dark", "rgb"),
    [
        ("linear", 3600, False),
        ("tanh", 900, False),
        ("linear", 3600, True),
        ("tanh", 900, True),
        ("linear", 0, False),
    ],
)
def test_color_temp_mode_evening_and_morning_have_no_jumps(color_temp_mode, dark, rgb):
    """Sampled every minute from 16:00 to 08:00: no step in color temperature or
    RGB, including where the dark ramp hands over to the night curve.
    """
    settings = _fixed_day_settings(color_temp_mode, dark, 3600, rgb=rgb)
    prev = None
    for minute in range(16 * 60, 32 * 60):
        cur = settings.brightness_and_color(
            _DAY + dt.timedelta(minutes=minute),
            is_sleep=False,
        )
        if prev is not None:
            assert abs(cur["color_temp_kelvin"] - prev["color_temp_kelvin"]) <= 100
            assert (
                max(
                    abs(a - b)
                    for a, b in zip(cur["rgb_color"], prev["rgb_color"], strict=True)
                )
                <= 10
            )
        prev = cur


def test_color_temp_mode_rgb_follows_ramp_after_sunset():
    """During the dark ramp the RGB sleep blend must not kick in yet."""
    settings = _fixed_day_settings("linear", 3600, 3600, rgb=True)
    during = settings.brightness_and_color(
        _DAY + dt.timedelta(hours=18, minutes=30),
        is_sleep=False,
    )
    assert not during["force_rgb_color"]
    after = settings.brightness_and_color(_DAY + dt.timedelta(hours=20), is_sleep=False)
    assert after["force_rgb_color"]


@pytest.mark.parametrize("mode", ["linear", "tanh"])
@pytest.mark.parametrize("adapt_until_sleep", [False, True])
@pytest.mark.parametrize("floor", ["minimum", "sleep"])
@pytest.mark.parametrize("rgb", [False, True])
def test_color_temp_ramps_blend_toward_the_intensity_floor(
    mode,
    adapt_until_sleep,
    floor,
    rgb,
):
    """Scale the ramp's output, and use sleep RGB only when applicable."""
    base = dataclasses.replace(
        _fixed_day_settings(mode, 3600, 3600, rgb=rgb),
        adapt_until_sleep=adapt_until_sleep,
        min_brightness=20,
        sleep_brightness=4,
        sleep_color_temp=1003,
    )
    sleep_floor = adapt_until_sleep or floor == "sleep"
    floor_kelvin = base.sleep_color_temp if sleep_floor else base.min_color_temp
    floor_brightness = base.sleep_brightness if sleep_floor else base.min_brightness
    for night, when in (
        (False, _DAY + dt.timedelta(hours=17, minutes=30)),
        (False, _DAY + dt.timedelta(hours=18, minutes=30)),
        (True, _DAY + dt.timedelta(hours=20)),
    ):
        adaptive = base.brightness_and_color(when, is_sleep=False)
        assert adaptive["force_rgb_color"] == (rgb and night and adapt_until_sleep)
        for intensity in (100, 50, 0):
            dialled = dataclasses.replace(
                base,
                intensity=intensity,
                intensity_floor=floor,
            )
            result = dialled.brightness_and_color(when, is_sleep=False)
            assert dialled.brightness_and_color(when, is_sleep=True) == (
                base.brightness_and_color(when, is_sleep=True)
            )
            if intensity == 100:
                assert result == adaptive
                continue
            factor = intensity / 100
            expected_kelvin = round(
                floor_kelvin + (adaptive["color_temp_kelvin"] - floor_kelvin) * factor,
            )
            assert result["color_temp_kelvin"] == expected_kelvin
            assert result["brightness_pct"] == pytest.approx(
                floor_brightness
                + (adaptive["brightness_pct"] - floor_brightness) * factor,
            )
            assert result["force_rgb_color"] == (rgb and sleep_floor)
            if rgb and sleep_floor:
                expected_rgb = lerp_color_hsv(
                    base.sleep_rgb_color,
                    adaptive["rgb_color"],
                    factor,
                )
            else:
                expected_rgb = tuple(
                    round(channel)
                    for channel in color_temperature_to_rgb(expected_kelvin)
                )
            assert result["rgb_color"] == expected_rgb


@pytest.mark.parametrize("mode", ["linear", "tanh"])
def test_zero_ramp_durations_switch_at_the_event(mode):
    """Both durations zero used to divide by zero; now it is a step at the event."""
    settings = _fixed_day_settings(mode, 0, 0)
    settings = dataclasses.replace(
        settings,
        adapt_until_sleep=False,
        brightness_mode=mode,
        brightness_mode_time_dark=dt.timedelta(0),
        brightness_mode_time_light=dt.timedelta(0),
    )
    for hour, before, at_event in (
        (6, (2700, 1), (6500, 100)),
        (18, (6500, 100), (2700, 1)),
    ):
        event = _DAY.replace(hour=hour)
        for when, expected in (
            (event - dt.timedelta(seconds=1), before),
            (event, at_event),
        ):
            result = settings.brightness_and_color(when, is_sleep=False)
            assert (result["color_temp_kelvin"], result["brightness_pct"]) == expected


@pytest.mark.parametrize("mode", ["default", "linear", "tanh"])
@pytest.mark.parametrize("sleep_temp", [1000, 3200])
def test_color_modes_reach_sleep_color_at_midnight(mode, sleep_temp):
    settings = dataclasses.replace(
        _fixed_day_settings(mode, 900, 3600, rgb=True),
        sleep_color_temp=sleep_temp,
        sleep_rgb_color=(51, 84, 203),
    )
    result = settings.brightness_and_color(_DAY + dt.timedelta(days=1), is_sleep=False)
    assert result["color_temp_kelvin"] == sleep_temp
    assert result["rgb_color"] == settings.sleep_rgb_color
    assert result["force_rgb_color"]


@pytest.mark.parametrize("mode", ["linear", "tanh"])
def test_color_temp_ramp_with_equal_min_and_max(mode):
    settings = dataclasses.replace(
        _fixed_day_settings(mode, 900, 3600),
        min_color_temp=2701,
        max_color_temp=2701,
        sleep_color_temp=3202,
    )
    assert _ct(settings, _DAY.replace(hour=6)) == 2701
    assert _ct(settings, _DAY + dt.timedelta(days=1)) == 3202


@pytest.mark.parametrize("mode", ["linear", "tanh"])
@pytest.mark.parametrize(("minimum", "maximum"), [(2701, 2704), (2704, 2701)])
def test_color_temp_rounding_respects_ramp_bounds(mode, minimum, maximum):
    settings = dataclasses.replace(
        _fixed_day_settings(mode, 900, 3600),
        adapt_until_sleep=False,
        min_color_temp=minimum,
        max_color_temp=maximum,
    )
    start = _DAY.replace(hour=5, minute=45)
    temperatures = [_ct(settings, start + dt.timedelta(minutes=m)) for m in range(76)]
    assert all(2701 <= value <= 2704 for value in temperatures)
    assert temperatures == sorted(temperatures, reverse=minimum > maximum)


def test_color_temp_rounding_respects_sleep_blend_bounds():
    settings = dataclasses.replace(
        _fixed_day_settings("tanh", 900, 3600),
        min_color_temp=2701,
        max_color_temp=2701,
        sleep_color_temp=2704,
    )
    start = _DAY.replace(hour=18, minute=15)
    temperatures = [_ct(settings, start + dt.timedelta(minutes=m)) for m in range(346)]
    assert temperatures == sorted(temperatures)
    assert temperatures[0] == 2701
    assert temperatures[-1] == 2704


def test_tanh_sleep_transition_moves_directly_toward_higher_sleep_temperature():
    settings = dataclasses.replace(
        _fixed_day_settings("tanh", 3600, 3600),
        sleep_color_temp=3000,
    )
    start = _DAY.replace(hour=19)
    temperatures = [_ct(settings, start + dt.timedelta(minutes=m)) for m in range(301)]
    assert temperatures[0] == 2890
    assert temperatures == sorted(temperatures)
    assert temperatures[-1] == 3000


def test_tanh_sleep_blend_matches_the_rounded_ramp_endpoint():
    settings = dataclasses.replace(
        _fixed_day_settings("tanh", 900, 3600, rgb=True),
        max_color_temp=6475,
    )
    dusk = _DAY.replace(hour=18, minute=15)
    dawn = _DAY.replace(hour=5, minute=45)
    second = dt.timedelta(seconds=1)
    for ramp, blend in ((dusk, dusk + second), (dawn, dawn - second)):
        at_ramp = settings.brightness_and_color(ramp, is_sleep=False)
        at_blend = settings.brightness_and_color(blend, is_sleep=False)
        assert at_ramp["color_temp_kelvin"] == at_blend["color_temp_kelvin"] == 2890
        assert at_ramp["rgb_color"] == at_blend["rgb_color"]
        assert not at_ramp["force_rgb_color"]
        assert at_blend["force_rgb_color"]


@pytest.mark.parametrize(
    ("mode", "expected"),
    [("default", 2000), ("linear", 5500), ("tanh", 5500)],
)
def test_color_mode_with_sunset_after_solar_midnight(mode, expected):
    settings = dataclasses.replace(
        _make_color_settings(
            zoneinfo.ZoneInfo(TROMSO.timezone),
            TROMSO,
            color_temp_mode=mode,
            time_dark=dt.timedelta(minutes=15),
            time_light=dt.timedelta(hours=1),
        ),
        min_color_temp=2000,
        max_color_temp=5500,
        sunset_offset=dt.timedelta(hours=1),
    )
    when = dt.datetime(2026, 5, 15, 12, tzinfo=dt.UTC)
    assert _ct(settings, when) == expected

    if mode != "default":
        # This sunset-to-sunrise interval contains no solar midnight to blend toward.
        night = when.replace(hour=23, minute=5)
        adapted = dataclasses.replace(settings, adapt_until_sleep=True)
        assert _ct(adapted, night) == _ct(settings, night)

        # The May 17 and 18 daylight intervals overlap. Neither the old
        # midpoint switches nor the inner rise/set should change the color.
        for day in range(16, 20):
            assert _ct(settings, when.replace(day=day)) == 5500
        for midpoint in (
            when.replace(day=17, hour=11, minute=8, second=59),
            when.replace(day=18, hour=11, minute=0, second=5),
        ):
            for seconds in (-1, 0, 1):
                assert _ct(settings, midpoint + dt.timedelta(seconds=seconds)) == 5500
        assert _ct(settings, settings.sun.sunrise(when.date().replace(day=18))) == 5500
        assert _ct(settings, settings.sun.sunset(when.date().replace(day=17))) == 5500
        assert _ct(settings, when.replace(day=18, hour=22, minute=55)) < 2200


@pytest.mark.parametrize("mode", ["default", "linear", "tanh"])
@pytest.mark.parametrize("zone", ["Pacific/Kiritimati", "Etc/GMT+12"])
def test_color_modes_with_fixed_times_at_extreme_utc_offsets(mode, zone):
    reference = dataclasses.replace(
        _fixed_day_settings(mode, 900, 3600),
        sunset_time=dt.time(13),
    )
    timezone = zoneinfo.ZoneInfo(zone)
    settings = dataclasses.replace(reference, timezone=timezone)
    for hour in (13, 5, 21):
        utc_wall_time = _DAY.replace(hour=hour, minute=30)
        local_time = utc_wall_time.replace(tzinfo=timezone)
        assert _ct(settings, local_time.astimezone(dt.UTC)) == _ct(
            reference,
            utc_wall_time,
        )


@pytest.mark.parametrize("mode", ["linear", "tanh"])
def test_color_mode_with_fixed_day_crossing_midnight(mode):
    settings = dataclasses.replace(
        _fixed_day_settings(mode, 900, 3600),
        sunrise_time=dt.time(23),
        sunset_time=dt.time(8),
        adapt_until_sleep=False,
    )
    assert _ct(settings, _DAY.replace(hour=3)) == settings.max_color_temp
    assert _ct(settings, _DAY.replace(hour=15)) == settings.min_color_temp


@pytest.mark.parametrize("mode", ["linear", "tanh"])
@pytest.mark.parametrize("date", [POLAR_NIGHT_DATE, MIDNIGHT_SUN_DATE])
def test_overlapping_color_ramps_join_on_asymmetric_polar_days(mode, date):
    winter = date == POLAR_NIGHT_DATE
    settings = dataclasses.replace(
        _fixed_day_settings(mode, 1500, 3600, rgb=True),
        astral_observer=TROMSO.observer,
        sunrise_time=None,
        sunset_time=None,
        sunrise_offset=dt.timedelta(minutes=10 if winter else -10),
    )
    noon, midnight = settings.sun.noon_and_midnight(
        dt.datetime.combine(date, dt.time(), dt.UTC),
    )
    anchor = noon if winter else midnight
    before = settings.brightness_and_color(
        anchor - dt.timedelta(seconds=1),
        is_sleep=False,
    )
    after = settings.brightness_and_color(anchor, is_sleep=False)
    assert abs(after["color_temp_kelvin"] - before["color_temp_kelvin"]) <= 5
    assert not before["force_rgb_color"]
    assert not after["force_rgb_color"]
