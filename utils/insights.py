from config import Config
from models import Bill, MeterReading, Notification, NotificationRead, db


def evaluate_and_create_alerts(user, reading: MeterReading, bill: Bill):
    """
    Analyze a newly added or updated meter reading and create high-consumption
    system alerts targeted to the user when thresholds are breached.
    """
    created_alerts = []
    units = float(reading.units_consumed)
    budget = float(user.monthly_budget_units or Config.HIGH_USAGE_THRESHOLD_UNITS)
    period = reading.period_label

    # 1. Very high usage alert
    if units >= Config.VERY_HIGH_USAGE_THRESHOLD_UNITS:
        title = f"Critical High Usage Alert – {period}"
        message = (
            f"Your electricity consumption reached {units:.1f} kWh in {period} "
            f"(estimated bill ₹{bill.total_amount:.2f}), significantly exceeding the "
            f"high-efficiency threshold of {Config.VERY_HIGH_USAGE_THRESHOLD_UNITS:.0f} kWh. "
            f"Review heavy appliances such as AC, geysers, and refrigerators."
        )
        if not _similar_alert_exists(user.id, title):
            alert = Notification(
                title=title,
                message=message,
                category="alert",
                target_user_id=user.id,
                is_system=True,
                is_active=True,
            )
            db.session.add(alert)
            created_alerts.append(alert)

    # 2. User monthly budget / high usage alert
    elif units >= budget:
        title = f"High Electricity Consumption Alert – {period}"
        message = (
            f"Your usage for {period} is {units:.1f} kWh, which crossed your monthly "
            f"target of {budget:.0f} kWh (estimated bill ₹{bill.total_amount:.2f}). "
            f"Check personalized saving tips to lower next month's slab charges."
        )
        if not _similar_alert_exists(user.id, title):
            alert = Notification(
                title=title,
                message=message,
                category="warning",
                target_user_id=user.id,
                is_system=True,
                is_active=True,
            )
            db.session.add(alert)
            created_alerts.append(alert)

    # 3. Spike compared to previous month
    prev_reading = (
        MeterReading.query.filter(
            MeterReading.user_id == user.id,
            MeterReading.id != reading.id,
            (
                (MeterReading.billing_year < reading.billing_year)
                | (
                    (MeterReading.billing_year == reading.billing_year)
                    & (MeterReading.billing_month < reading.billing_month)
                )
            ),
        )
        .order_by(
            MeterReading.billing_year.desc(), MeterReading.billing_month.desc()
        )
        .first()
    )

    if prev_reading and prev_reading.units_consumed > 0:
        pct_change = (
            (units - prev_reading.units_consumed) / prev_reading.units_consumed
        ) * 100.0
        if pct_change >= Config.SPIKE_PERCENT_THRESHOLD:
            title = f"Usage Spike Detected ({pct_change:.0f}% increase) – {period}"
            message = (
                f"Consumption jumped from {prev_reading.units_consumed:.1f} kWh "
                f"({prev_reading.short_period_label}) to {units:.1f} kWh ({reading.short_period_label}), "
                f"a {pct_change:.1f}% rise. Verify appliance runtimes and meter health."
            )
            if not _similar_alert_exists(user.id, title):
                alert = Notification(
                    title=title,
                    message=message,
                    category="warning",
                    target_user_id=user.id,
                    is_system=True,
                    is_active=True,
                )
                db.session.add(alert)
                created_alerts.append(alert)

    if created_alerts:
        db.session.commit()
    return created_alerts


def _similar_alert_exists(user_id: int, title: str) -> bool:
    return (
        Notification.query.filter_by(
            target_user_id=user_id, title=title, is_system=True
        ).first()
        is not None
    )


def get_user_notifications(user_id: int):
    """Return all active broadcast and targeted notifications with read state."""
    notifications = (
        Notification.query.filter(
            Notification.is_active.is_(True),
            (Notification.target_user_id.is_(None))
            | (Notification.target_user_id == user_id),
        )
        .order_by(Notification.created_at.desc())
        .all()
    )

    read_ids = {
        r.notification_id
        for r in NotificationRead.query.filter_by(user_id=user_id).all()
    }

    items = []
    unread_count = 0
    for n in notifications:
        is_read = n.id in read_ids
        if not is_read:
            unread_count += 1
        items.append({"notification": n, "is_read": is_read})

    return items, unread_count


def generate_saving_suggestions(user, readings: list, bills: list) -> list:
    """
    Generate personalized, actionable electricity-saving suggestions based on the
    user's real consumption trends, average usage, peak month, and tariff slab.
    """
    suggestions = []

    if not readings:
        return [
            {
                "icon": "bi-speedometer2",
                "title": "Start Logging Monthly Meter Readings",
                "priority": "Info",
                "badge_class": "bg-primary-subtle text-primary",
                "category": "Getting Started",
                "estimated_savings": "Track baseline",
                "description": (
                    "Add your first meter reading to unlock tailored energy-saving tips, "
                    "slab-optimization insights, and automatic consumption spike alerts."
                ),
            },
            {
                "icon": "bi-lightbulb",
                "title": "Switch to LED Lighting",
                "priority": "Easy Win",
                "badge_class": "bg-success-subtle text-success",
                "category": "Lighting",
                "estimated_savings": "Save 25–40 kWh/mo",
                "description": (
                    "Replacing old CFL or incandescent bulbs with BEE 5-star LED bulbs "
                    "cuts lighting energy consumption by up to 75%."
                ),
            },
        ]

    latest = readings[0]
    avg_units = sum(r.units_consumed for r in readings) / len(readings)
    peak = max(readings, key=lambda r: r.units_consumed)
    budget = float(user.monthly_budget_units or Config.HIGH_USAGE_THRESHOLD_UNITS)

    # Trend calculation
    trend_pct = 0.0
    if len(readings) >= 2 and readings[1].units_consumed > 0:
        trend_pct = (
            (latest.units_consumed - readings[1].units_consumed)
            / readings[1].units_consumed
        ) * 100.0

    # 1. Slab optimization
    if latest.units_consumed > 200:
        excess = latest.units_consumed - 200
        suggestions.append(
            {
                "icon": "bi-layers-half",
                "title": "Drop Below the High Tariff Slab",
                "priority": "High Impact",
                "badge_class": "bg-danger-subtle text-danger",
                "category": "Tariff Optimization",
                "estimated_savings": f"Save ₹{round(excess * 2.2, 0):.0f}/mo",
                "description": (
                    f"Your latest usage ({latest.units_consumed:.0f} kWh) is {excess:.0f} kWh "
                    f"above the 200-unit slab mark. Trimming daily load by just "
                    f"{max(0.5, excess / 30):.1f} kWh/day pushes you into a lower per-unit rate."
                ),
            }
        )

    # 2. Recent upward spike
    if trend_pct > 15:
        suggestions.append(
            {
                "icon": "bi-graph-up-arrow",
                "title": f"Investigate Your {trend_pct:.0f}% Monthly Jump",
                "priority": "Action Needed",
                "badge_class": "bg-warning-subtle text-warning-emphasis",
                "category": "Usage Anomaly",
                "estimated_savings": f"Save {round(latest.units_consumed - readings[1].units_consumed, 0):.0f} kWh/mo",
                "description": (
                    f"Consumption increased from {readings[1].units_consumed:.1f} kWh in "
                    f"{readings[1].short_period_label} to {latest.units_consumed:.1f} kWh in "
                    f"{latest.short_period_label}. Inspect AC filters, water heaters, and "
                    f"always-on standby appliances."
                ),
            }
        )
    elif trend_pct < -5:
        suggestions.append(
            {
                "icon": "bi-award",
                "title": "Great Progress! Consumption is Dropping",
                "priority": "Positive Trend",
                "badge_class": "bg-success-subtle text-success",
                "category": "Efficiency Milestone",
                "estimated_savings": f"Reduced {abs(trend_pct):.1f}% MoM",
                "description": (
                    f"You lowered consumption by {abs(trend_pct):.1f}% compared to "
                    f"{readings[1].short_period_label}. Maintain this routine to maximize "
                    f"annual electricity savings."
                ),
            }
        )

    # 3. Cooling & AC optimization for high consumers
    if avg_units >= 250 or peak.units_consumed >= 320:
        suggestions.append(
            {
                "icon": "bi-thermometer-snow",
                "title": "Set Air Conditioner to 24°C–25°C",
                "priority": "High Impact",
                "badge_class": "bg-danger-subtle text-danger",
                "category": "Cooling",
                "estimated_savings": "Save 18–24% on AC",
                "description": (
                    f"With a peak of {peak.units_consumed:.0f} kWh in {peak.short_period_label}, "
                    f"cooling is likely a top driver. Raising AC temperature by 1°C saves roughly "
                    f"6% energy, and pairing with a ceiling fan keeps rooms comfortable."
                ),
            }
        )

    # 4. Budget target guidance
    if latest.units_consumed > budget:
        suggestions.append(
            {
                "icon": "bi-bullseye",
                "title": "Re-align With Your Monthly Target",
                "priority": "Medium",
                "badge_class": "bg-primary-subtle text-primary",
                "category": "Budgeting",
                "estimated_savings": f"Target ≤ {budget:.0f} kWh",
                "description": (
                    f"You are currently {(latest.units_consumed - budget):.1f} kWh above your "
                    f"self-set monthly budget. Schedule heavy loads like washing machines and "
                    f"ironing once or twice a week at full capacity."
                ),
            }
        )

    # 5. Evergreen smart-home recommendations
    suggestions.extend(
        [
            {
                "icon": "bi-plug",
                "title": "Eliminate Vampire / Standby Power",
                "priority": "Easy Win",
                "badge_class": "bg-success-subtle text-success",
                "category": "Appliances",
                "estimated_savings": "Save 15–30 kWh/mo",
                "description": (
                    "TVs, Wi-Fi routers, microwave clocks, and phone chargers draw power even "
                    "when idle. Use smart power strips to cut standby load overnight."
                ),
            },
            {
                "icon": "bi-droplet-half",
                "title": "Optimize Water Heater (Geyser) Usage",
                "priority": "Medium",
                "badge_class": "bg-primary-subtle text-primary",
                "category": "Heating",
                "estimated_savings": "Save 20–45 kWh/mo",
                "description": (
                    "Switch on your electric geyser only 15–20 minutes before use and lower the "
                    "thermostat to 50–55°C. Adding a timer plug prevents accidental overnight heating."
                ),
            },
            {
                "icon": "bi-sun",
                "title": "Maximize Natural Daylight & Ventilation",
                "priority": "Easy Win",
                "badge_class": "bg-success-subtle text-success",
                "category": "Lifestyle",
                "estimated_savings": "Save 10–25 kWh/mo",
                "description": (
                    "Keep curtains open during daytime and clean dust from ceiling fan blades "
                    "and refrigerator coils every quarter to keep motors running efficiently."
                ),
            },
        ]
    )

    return suggestions
