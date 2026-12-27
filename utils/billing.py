import json
from datetime import datetime, timedelta

from config import Config
from models import Bill, TariffSlab


def get_active_slabs():
    """Return active tariff slabs ordered by min_units ascending."""
    return (
        TariffSlab.query.filter_by(is_active=True)
        .order_by(TariffSlab.min_units.asc())
        .all()
    )


def calculate_bill(units_consumed: float, slabs=None, duty_percent: float = None) -> dict:
    """
    Calculate electricity bill using progressive/slab-based tariff rates.

    Each slab covers the half-open interval (min_units, max_units] (with 0 included
    in the first slab). Returns detailed breakdown suitable for UI display and
    persisting as a JSON snapshot in the bills table.
    """
    units = round(max(0.0, float(units_consumed)), 2)
    if slabs is None:
        slabs = get_active_slabs()
    if duty_percent is None:
        duty_percent = Config.ELECTRICITY_DUTY_PERCENT

    breakdown = []
    energy_charge = 0.0
    fixed_charge = 0.0
    remaining = units
    highest_slab_used = None

    for slab in slabs:
        if remaining <= 0 and units > 0:
            break

        low = float(slab.min_units)
        high = float(slab.max_units) if slab.max_units is not None else None

        if units <= low:
            if units == 0 and low == 0:
                fixed_charge = float(slab.fixed_charge or 0.0)
                highest_slab_used = slab.name
                breakdown.append(
                    {
                        "slab_id": slab.id,
                        "name": slab.name,
                        "range_label": slab.range_label,
                        "units": 0.0,
                        "rate": round(float(slab.rate_per_unit), 2),
                        "amount": 0.0,
                    }
                )
            break

        if high is None:
            slab_units = max(0.0, units - low)
        else:
            upper_bound = min(units, high)
            slab_units = max(0.0, upper_bound - low)

        if slab_units > 0:
            slab_units = round(slab_units, 2)
            rate = float(slab.rate_per_unit)
            amount = round(slab_units * rate, 2)
            energy_charge += amount
            remaining = max(0.0, remaining - slab_units)
            highest_slab_used = slab.name
            if float(slab.fixed_charge or 0.0) > fixed_charge:
                fixed_charge = float(slab.fixed_charge or 0.0)
            breakdown.append(
                {
                    "slab_id": slab.id,
                    "name": slab.name,
                    "range_label": slab.range_label,
                    "units": slab_units,
                    "rate": round(rate, 2),
                    "amount": amount,
                }
            )

    # Fallback if no active slabs are configured
    if not slabs:
        fallback_rate = 5.50
        energy_charge = round(units * fallback_rate, 2)
        fixed_charge = Config.DEFAULT_FIXED_CHARGE
        highest_slab_used = "Standard Fallback Rate"
        breakdown.append(
            {
                "slab_id": None,
                "name": highest_slab_used,
                "range_label": "All units",
                "units": units,
                "rate": fallback_rate,
                "amount": energy_charge,
            }
        )
    elif fixed_charge == 0.0:
        fixed_charge = Config.DEFAULT_FIXED_CHARGE

    energy_charge = round(energy_charge, 2)
    fixed_charge = round(fixed_charge, 2)
    subtotal = round(energy_charge + fixed_charge, 2)
    tax_amount = round(subtotal * (duty_percent / 100.0), 2)
    total_amount = round(subtotal + tax_amount, 2)
    avg_rate = round(total_amount / units, 2) if units > 0 else 0.0

    return {
        "units_consumed": units,
        "energy_charge": energy_charge,
        "fixed_charge": fixed_charge,
        "duty_percent": duty_percent,
        "tax_amount": tax_amount,
        "subtotal": subtotal,
        "total_amount": total_amount,
        "avg_rate": avg_rate,
        "highest_slab": highest_slab_used or "None",
        "breakdown": breakdown,
        "breakdown_json": json.dumps(breakdown),
    }


def generate_bill_number(billing_year: int, billing_month: int, user_id: int) -> str:
    """Generate a unique readable bill number like SEB-202612-0001."""
    prefix = f"SEB-{billing_year}{billing_month:02d}-{user_id:03d}"
    existing = Bill.query.filter(Bill.bill_number.like(f"{prefix}%")).count()
    if existing == 0:
        return prefix
    return f"{prefix}-{existing + 1}"


def default_due_date(reading_date):
    return reading_date + timedelta(days=Config.BILL_DUE_DAYS)


def validate_slab_range(min_units: float, max_units, exclude_id=None):
    """
    Validate slab unit bounds and ensure no overlap with other active slabs.
    Returns (is_valid: bool, error_message: str | None).
    """
    if min_units < 0:
        return False, "Minimum units cannot be negative."
    if max_units is not None and max_units <= min_units:
        return False, "Maximum units must be greater than minimum units."

    query = TariffSlab.query.filter_by(is_active=True)
    if exclude_id is not None:
        query = query.filter(TariffSlab.id != exclude_id)

    for existing in query.all():
        a_low, a_high = float(min_units), (
            float("inf") if max_units is None else float(max_units)
        )
        b_low, b_high = float(existing.min_units), (
            float("inf") if existing.max_units is None else float(existing.max_units)
        )
        # Overlap check on half-open intervals
        if max(a_low, b_low) < min(a_high, b_high):
            return (
                False,
                f"Slab range overlaps with existing slab '{existing.name}' ({existing.range_label}).",
            )
    return True, None


def month_name(month: int) -> str:
    return datetime(2026, month, 1).strftime("%B")


def is_opening_reading(reading) -> bool:
    """
    Return True when a MeterReading represents a zero-consumption, unbilled
    opening/initial cumulative meter reading (e.g., 507106 -> 507106, 0 kWh, no bill).
    Such readings must never be counted as monthly electricity consumption and
    may be updated in-place when the first subsequent reading arrives in the
    same billing month (preserving the unique (user_id, year, month) constraint).
    """
    if reading is None:
        return False
    return (
        reading.bill is None
        and float(reading.units_consumed) == 0.0
        and float(reading.previous_reading) == float(reading.current_reading)
    )
