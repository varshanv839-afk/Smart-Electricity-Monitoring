
from types import SimpleNamespace

from utils.billing import calculate_bill, is_opening_reading


def test_progressive_bill_calculation():
    slabs = [
        SimpleNamespace(
            id=1, name="First Slab", min_units=0,
            max_units=100, rate_per_unit=4,
            fixed_charge=30, range_label="0-100"
        ),
        SimpleNamespace(
            id=2, name="Second Slab", min_units=100,
            max_units=200, rate_per_unit=6,
            fixed_charge=50, range_label="101-200"
        ),
    ]

    result = calculate_bill(120, slabs=slabs, duty_percent=5)

    assert result["units_consumed"] == 120
    assert result["energy_charge"] == 520
    assert result["fixed_charge"] == 50
    assert result["total_amount"] == 598.5


def test_zero_unit_consumption():
    result = calculate_bill(0, slabs=[], duty_percent=0)

    assert result["units_consumed"] == 0
    assert result["energy_charge"] == 0
    assert result["total_amount"] >= 0


def test_negative_units_become_zero():
    result = calculate_bill(-10, slabs=[], duty_percent=0)

    assert result["units_consumed"] == 0
    assert result["energy_charge"] == 0


def test_opening_reading_detection():
    reading = SimpleNamespace(
        bill=None,
        units_consumed=0,
        previous_reading=507106,
        current_reading=507106
    )

    assert is_opening_reading(reading) is True


def test_normal_reading_is_not_opening_reading():
    reading = SimpleNamespace(
        bill=None,
        units_consumed=14,
        previous_reading=507106,
        current_reading=507120
    )

    assert is_opening_reading(reading) is False
