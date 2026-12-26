"""
Historical Analytics, Forecasting & Pattern-Based Recommendations Engine.

Uses only actual historical consumption records (UCI dataset or CSV imports) —
never generates random numbers.
"""

from utils.billing import calculate_bill, get_active_slabs


def forecast_next_months(monthly_records: list, horizon: int = 3) -> list:
    """
    Generate transparent baseline forecasts for the next `horizon` months using:
    - Simple Moving Average (last 3 months) + damped linear trend slope
    - Seasonal adjustment when same-month prior-year data exists
    Clearly labeled as statistical estimates based on real historical records.
    """
    if len(monthly_records) < 3:
        return []

    ordered = sorted(monthly_records, key=lambda r: (r.year, r.month))
    values = [float(r.energy_kwh) for r in ordered]
    n = len(values)

    # Fit simple linear regression y = a + b*x over last up to 12 months
    window = values[-min(12, n) :]
    wn = len(window)
    x_mean = (wn - 1) / 2.0
    y_mean = sum(window) / wn
    denom = sum((i - x_mean) ** 2 for i in range(wn))
    slope = (
        sum((i - x_mean) * (window[i] - y_mean) for i in range(wn)) / denom
        if denom > 0
        else 0.0
    )

    # Recent 3-month moving average anchor
    ma3 = sum(values[-3:]) / 3.0
    lookup = {(r.year, r.month): float(r.energy_kwh) for r in ordered}
    last_y, last_m = ordered[-1].year, ordered[-1].month
    slabs = get_active_slabs()

    forecasts = []
    from datetime import datetime

    for step in range(1, horizon + 1):
        fy = last_y
        fm = last_m + step
        while fm > 12:
            fm -= 12
            fy += 1

        # Damped trend projection from 3-month moving average
        trend_proj = max(0.0, ma3 + (slope * 0.5 * step))

        # Blend with same month last year if available (40% seasonal weight)
        prior_same_month = lookup.get((fy - 1, fm))
        if prior_same_month and prior_same_month > 0:
            projected = round((0.6 * trend_proj) + (0.4 * prior_same_month), 2)
            method = "Trend + Seasonal (Prior Year)"
        else:
            projected = round(trend_proj, 2)
            method = "3-Month Moving Avg + Trend"

        est_bill = calculate_bill(projected, slabs=slabs)
        label = datetime(fy, fm, 1).strftime("%b %Y")
        forecasts.append(
            {
                "year": fy,
                "month": fm,
                "label": label,
                "projected_kwh": projected,
                "estimated_bill_inr": est_bill["total_amount"],
                "method": method,
            }
        )

    return forecasts


def compute_historical_insights(monthly_records: list, daily_records: list = None) -> dict:
    """Compute rich summary statistics, high-usage periods, and pattern-based tips."""
    if not monthly_records:
        return {
            "total_kwh": 0.0,
            "avg_monthly_kwh": 0.0,
            "avg_daily_kwh": 0.0,
            "peak_month": None,
            "lowest_month": None,
            "high_periods": [],
            "estimated_total_inr": 0.0,
            "potential_savings_inr": 0.0,
            "potential_savings_kwh": 0.0,
            "trend_direction": "neutral",
            "latest_mom_pct": None,
            "latest_yoy_pct": None,
            "recommendations": [],
        }

    ordered = sorted(monthly_records, key=lambda r: (r.year, r.month))
    slabs = get_active_slabs()

    total_kwh = sum(r.energy_kwh for r in ordered)
    avg_monthly_kwh = total_kwh / len(ordered)
    total_days = sum(r.days_recorded for r in ordered)
    avg_daily_kwh = total_kwh / total_days if total_days > 0 else 0.0

    peak_month = max(ordered, key=lambda r: r.energy_kwh)
    lowest_month = min(ordered, key=lambda r: r.energy_kwh)
    high_threshold = avg_monthly_kwh * 1.15
    high_periods = [r for r in ordered if r.energy_kwh >= high_threshold]

    latest = ordered[-1]
    latest_bill = calculate_bill(latest.energy_kwh, slabs=slabs)["total_amount"]
    estimated_total_inr = sum(
        calculate_bill(r.energy_kwh, slabs=slabs)["total_amount"] for r in ordered
    )

    # Calculate realistic monthly saving benchmark: reducing peak/above-avg consumption by 10%
    baseline_savings_kwh = round(max(0.0, latest.energy_kwh - (avg_monthly_kwh * 0.90)), 1)
    if baseline_savings_kwh == 0:
        baseline_savings_kwh = round(latest.energy_kwh * 0.10, 1)
    optimized_bill = calculate_bill(
        max(0.0, latest.energy_kwh - baseline_savings_kwh), slabs=slabs
    )["total_amount"]
    potential_savings_inr = round(max(0.0, latest_bill - optimized_bill), 2)

    latest_mom = latest.mom_change_pct
    latest_yoy = latest.yoy_change_pct
    if latest_mom is not None:
        trend_direction = "up" if latest_mom > 3 else ("down" if latest_mom < -3 else "flat")
    else:
        trend_direction = "flat"

    # Build data-driven recommendations
    recs = []
    if len(high_periods) > 0:
        top_names = ", ".join(p.short_period_label for p in sorted(high_periods, key=lambda x: -x.energy_kwh)[:3])
        recs.append(
            {
                "icon": "bi-exclamation-triangle-fill",
                "badge_class": "badge-soft-red",
                "priority": "High Impact",
                "title": "Target Seasonal Peak Months",
                "detail": (
                    f"{len(high_periods)} month(s) exceeded 15% above your historical average "
                    f"({avg_monthly_kwh:,.1f} kWh). Highest demand occurred in {top_names} "
                    f"(peak: {peak_month.energy_kwh:,.1f} kWh). Pre-cool rooms and shift heavy loads "
                    f"during these peak months."
                ),
            }
        )

    if peak_month.energy_kwh > 0 and lowest_month.energy_kwh > 0:
        ratio = peak_month.energy_kwh / lowest_month.energy_kwh
        recs.append(
            {
                "icon": "bi-activity",
                "badge_class": "badge-soft-amber",
                "priority": "Pattern Insight",
                "title": f"High Seasonal Variance ({ratio:.1f}× swing)",
                "detail": (
                    f"Usage swings from {lowest_month.energy_kwh:,.1f} kWh ({lowest_month.short_period_label}) "
                    f"up to {peak_month.energy_kwh:,.1f} kWh ({peak_month.short_period_label}). "
                    f"Auditing weather-dependent loads (HVAC, water heaters, refrigeration) yields the biggest savings."
                ),
            }
        )

    if latest_mom is not None and latest_mom > 10:
        recs.append(
            {
                "icon": "bi-graph-up-arrow",
                "badge_class": "badge-soft-red",
                "priority": "Action Needed",
                "title": f"Recent Month Jumped +{latest_mom:.1f}%",
                "detail": (
                    f"Latest month ({latest.short_period_label}) used {latest.energy_kwh:,.1f} kWh, "
                    f"up {latest_mom:.1f}% vs the prior month. Inspect equipment schedules and standby power draw."
                ),
            }
        )
    elif latest_mom is not None and latest_mom < -5:
        recs.append(
            {
                "icon": "bi-award-fill",
                "badge_class": "badge-soft-green",
                "priority": "Positive Trend",
                "title": f"Consumption Dropped {abs(latest_mom):.1f}% MoM",
                "detail": (
                    f"Latest month ({latest.short_period_label}) decreased to {latest.energy_kwh:,.1f} kWh. "
                    f"Maintaining this reduction cuts estimated Indian tariff charges significantly."
                ),
            }
        )

    # Check weekday vs weekend pattern if daily records are supplied
    if daily_records and len(daily_records) >= 14:
        wkday = [d.energy_kwh for d in daily_records if d.usage_date.weekday() < 5]
        wkend = [d.energy_kwh for d in daily_records if d.usage_date.weekday() >= 5]
        if wkday and wkend:
            avg_wd = sum(wkday) / len(wkday)
            avg_we = sum(wkend) / len(wkend)
            if avg_wd > avg_we * 1.12:
                recs.append(
                    {
                        "icon": "bi-calendar-week",
                        "badge_class": "badge-soft-blue",
                        "priority": "Load Profile",
                        "title": "Weekday-Heavy Demand Profile",
                        "detail": (
                            f"Weekday average ({avg_wd:,.1f} kWh/day) is {((avg_wd/avg_we)-1)*100:.0f}% higher "
                            f"than weekend average ({avg_we:,.1f} kWh/day). Stagger peak-hour startups to lower load spikes."
                        ),
                    }
                )
            elif avg_we > avg_wd * 1.12:
                recs.append(
                    {
                        "icon": "bi-calendar-event",
                        "badge_class": "badge-soft-blue",
                        "priority": "Load Profile",
                        "title": "Weekend-Heavy Demand Profile",
                        "detail": (
                            f"Weekend average ({avg_we:,.1f} kWh/day) exceeds weekday average "
                            f"({avg_wd:,.1f} kWh/day). Batch high-wattage appliances efficiently on weekends."
                        ),
                    }
                )

    recs.append(
        {
            "icon": "bi-piggy-bank-fill",
            "badge_class": "badge-soft-green",
            "priority": "Savings Goal",
            "title": "Estimated 10% Efficiency Opportunity",
            "detail": (
                f"Trimming {baseline_savings_kwh:,.1f} kWh in {latest.short_period_label} through LED upgrades, "
                f"timer-controlled loads, and thermostat optimization saves an estimated "
                f"₹{potential_savings_inr:,.2f}/month under current Indian tariff slabs."
            ),
        }
    )

    return {
        "total_kwh": round(total_kwh, 2),
        "avg_monthly_kwh": round(avg_monthly_kwh, 2),
        "avg_daily_kwh": round(avg_daily_kwh, 2),
        "peak_month": peak_month,
        "lowest_month": lowest_month,
        "high_periods": high_periods,
        "latest_month": latest,
        "latest_bill_inr": round(latest_bill, 2),
        "estimated_total_inr": round(estimated_total_inr, 2),
        "potential_savings_inr": potential_savings_inr,
        "potential_savings_kwh": baseline_savings_kwh,
        "trend_direction": trend_direction,
        "latest_mom_pct": latest_mom,
        "latest_yoy_pct": latest_yoy,
        "recommendations": recs,
    }
