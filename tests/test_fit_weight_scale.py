"""Weigh-in values are stored as the nearest value the FIT file can hold."""

from datetime import UTC, datetime
from struct import calcsize, unpack

import pytest

from garminconnect.fit import FitEncoderWeight  # type: ignore[attr-defined]

# Field name and scale, in the order write_weight_scale() writes them.
FIELDS = [
    ("timestamp", 1),
    ("weight", 100),
    ("percent_fat", 100),
    ("percent_hydration", 100),
    ("visceral_fat_mass", 100),
    ("bone_mass", 100),
    ("muscle_mass", 100),
    ("basal_met", 4),
    ("active_met", 4),
    ("physique_rating", 1),
    ("metabolic_age", 1),
    ("visceral_fat_rating", 1),
    ("bmi", 10),
]
RECORD = "<I8H3BH"
MORNING = datetime(2026, 7, 1, 8, tzinfo=UTC)


def stored(timestamp: datetime = MORNING, **values: float) -> dict[str, float]:
    """Write one weigh-in and read its values back from the bytes."""
    encoder = FitEncoderWeight()
    encoder.write_weight_scale(timestamp, **{"weight": 80, **values})
    raw = unpack(RECORD, encoder.getvalue()[-calcsize(RECORD) :])
    return {
        name: value / scale for (name, scale), value in zip(FIELDS, raw, strict=True)
    }


@pytest.mark.parametrize(
    ("field", "value", "expected"),
    [
        ("weight", 80.1, 80.1),
        ("percent_fat", 16.4, 16.4),
        ("percent_hydration", 64.6, 64.6),
        ("visceral_fat_mass", 2.3, 2.3),
        ("bone_mass", 4.1, 4.1),
        ("muscle_mass", 64.1, 64.1),
        ("basal_met", 1734.9, 1735),
        ("active_met", 2300.7, 2300.75),
        ("metabolic_age", 34.8, 35),
        ("visceral_fat_rating", 7.6, 8),
        ("bmi", 24.97, 25),
        ("bmi", 24.94, 24.9),
    ],
)
def test_values_are_rounded_to_the_nearest(field: str, value: float, expected: float):
    assert stored(**{field: value})[field] == expected


def test_every_weight_with_one_decimal_is_kept():
    weights = [tenths / 10 for tenths in range(300, 3001)]
    assert [stored(weight=weight)["weight"] for weight in weights] == weights


def test_missing_values_stay_marked_as_invalid():
    values = stored()
    assert values["bmi"] == 0xFFFF / 10
    assert values["metabolic_age"] == 0xFF


def test_timestamp_is_not_rounded_up_to_the_next_day():
    last = datetime(2026, 7, 1, 23, 59, 59, tzinfo=UTC)
    expected = (last - datetime(1989, 12, 31, tzinfo=UTC)).total_seconds()
    assert stored(last.replace(microsecond=900000))["timestamp"] == expected


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("active_met", 16383.7),  # rounds to 65535, which means "no value"
        ("weight", 655.35),
        ("weight", 700),
        ("metabolic_age", 254.6),
        ("bmi", -1),
    ],
)
def test_values_the_file_cannot_hold_are_refused(field: str, value: float):
    with pytest.raises(ValueError, match="does not fit in the FIT file"):
        stored(**{field: value})


def test_highest_and_lowest_values_are_kept():
    assert stored(weight=655.34, metabolic_age=254, bone_mass=0) == {
        **stored(),
        "weight": 655.34,
        "metabolic_age": 254,
        "bone_mass": 0,
    }
