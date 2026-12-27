from config import Config
from models import Bill, MeterReading, Notification, NotificationRead, db


def analyze_user_abnormal_consumption(
    user,
    readings: list = None,
    lookback_max: int = 6,
    min_history: int = 3,
    target_reading: MeterReading = None,
) -> dict:
    """
    Statistical AI-based abnormal electricity consumption detector using a user's
    real saved SQLite MeterReading history.

    Compares the latest (or target) month against the previous 3–6 months of
    available history using:
    - Percentage deviation above historical mean
    - Z-score (standard deviations above historical mean)

    Never fabricates readings. Gracefully reports insufficient_data when fewer
    than `min_history` previous months exist.
    """
    import math

    from utils.billing import is_opening_reading

    if readings is None:
        readings = (
            MeterReading.query.filter_by(user_id=user.id)
            .order_by(MeterReading.billing_year.desc(), MeterReading.billing_month.desc())
            .all()
        )
    # Exclude unbilled opening readings (0 kWh baseline) from anomaly baseline & target
    readings = [r for r in readings if not is_opening_reading(r)]

    if not readings:
        return {
            "status": "insufficient_data",
            "is_abnormal": False,
            "severity": "info",
            "latest_reading": None,
            "latest_period": None,
            "latest_units": 0.0,
            "baseline_avg": None,
            "baseline_std": None,
            "threshold_kwh": None,
            "history_months_used": 0,
            "pct_increase": None,
            "z_score": None,
            "message": "No meter readings recorded yet. Add at least 4 months of readings to enable abnormal consumption detection.",
            "chart": {"labels": [], "values": [], "baseline": [], "colors": []},
        }

    # Determine target reading and strictly prior readings (no future leakage)
    if target_reading is not None:
        latest = target_reading
        prior = [
            r
            for r in readings
            if r.id != latest.id
            and (r.billing_year, r.billing_month) < (latest.billing_year, latest.billing_month)
        ]
    else:
        latest = readings[0]
        prior = readings[1:]

    history = prior[:lookback_max]
    hist_count = len(history)

    if hist_count < min_history:
        needed = min_history - hist_count
        return {
            "status": "insufficient_data",
            "is_abnormal": False,
            "severity": "info",
            "latest_reading": latest,
            "latest_period": latest.period_label,
            "latest_units": round(float(latest.units_consumed), 2),
            "baseline_avg": None,
            "baseline_std": None,
            "threshold_kwh": None,
            "history_months_used": hist_count,
            "pct_increase": None,
            "z_score": None,
            "message": (
                f"Insufficient historical data ({hist_count} previous month(s) found; "
                f"need {needed} more to establish a reliable 3–6 month baseline)."
            ),
            "chart": {"labels": [], "values": [], "baseline": [], "colors": []},
        }

    hist_vals = [float(r.units_consumed) for r in history]
    latest_val = float(latest.units_consumed)
    baseline_avg = sum(hist_vals) / hist_count

    if hist_count > 1:
        variance = sum((v - baseline_avg) ** 2 for v in hist_vals) / (hist_count - 1)
        baseline_std = math.sqrt(variance)
    else:
        baseline_std = 0.0

    pct_increase = (
        ((latest_val - baseline_avg) / baseline_avg) * 100.0
        if baseline_avg > 0
        else 0.0
    )
    z_score = (
        (latest_val - baseline_avg) / baseline_std
        if baseline_std > 0
        else (0.0 if latest_val <= baseline_avg else 9.99)
    )

    # Anomaly threshold: 25% above baseline average OR >= 1.8 sigma (with >= 15% rise)
    pct_threshold_kwh = baseline_avg * 1.25
    z_threshold_kwh = baseline_avg + (1.8 * baseline_std) if baseline_std > 0 else pct_threshold_kwh
    threshold_kwh = round(min(pct_threshold_kwh, z_threshold_kwh) if pct_increase >= 15 else pct_threshold_kwh, 2)

    if baseline_avg > 0 and (pct_increase >= 35.0 or (z_score >= 2.5 and pct_increase >= 20.0)):
        status = "critical"
        is_abnormal = True
        severity = "alert"
        message = (
            f"Critical abnormal consumption in {latest.period_label}: {latest_val:.1f} kWh is "
            f"{pct_increase:+.1f}% above your {hist_count}-month average ({baseline_avg:.1f} kWh, "
            f"Z-score: {z_score:.2f}σ). Inspect heavy appliances or meter health."
        )
    elif baseline_avg > 0 and (pct_increase >= 25.0 or (z_score >= 1.8 and pct_increase >= 15.0)):
        status = "abnormal"
        is_abnormal = True
        severity = "warning"
        message = (
            f"Abnormal consumption detected in {latest.period_label}: {latest_val:.1f} kWh is "
            f"{pct_increase:+.1f}% higher than your {hist_count}-month average ({baseline_avg:.1f} kWh, "
            f"Z-score: {z_score:.2f}σ)."
        )
    else:
        status = "normal"
        is_abnormal = False
        severity = "success"
        direction = "above" if pct_increase >= 0 else "below"
        message = (
            f"Normal consumption in {latest.period_label}: {latest_val:.1f} kWh is "
            f"{abs(pct_increase):.1f}% {direction} your {hist_count}-month average ({baseline_avg:.1f} kWh)."
        )

    # Chronological chart series: prior 3–6 months + latest month
    ordered = list(reversed(history)) + [latest]
    labels = [r.short_period_label for r in ordered]
    values = [round(float(r.units_consumed), 2) for r in ordered]
    baseline_line = [round(baseline_avg, 2)] * len(ordered)
    colors = [
        "rgba(29, 111, 184, 0.78)" for _ in history
    ] + [
        "#ef4444" if status == "critical" else ("#f59e0b" if status == "abnormal" else "#10b981")
    ]

    return {
        "status": status,
        "is_abnormal": is_abnormal,
        "severity": severity,
        "latest_reading": latest,
        "latest_period": latest.period_label,
        "latest_units": round(latest_val, 2),
        "baseline_avg": round(baseline_avg, 2),
        "baseline_std": round(baseline_std, 2),
        "threshold_kwh": threshold_kwh,
        "history_months_used": hist_count,
        "pct_increase": round(pct_increase, 1),
        "z_score": round(z_score, 2),
        "message": message,
        "chart": {
            "labels": labels,
            "values": values,
            "baseline": baseline_line,
            "colors": colors,
        },
    }


def get_all_users_abnormal_consumption():
    """Evaluate abnormal consumption status for all registered consumers (admin view)."""
    from models import User

    consumers = User.query.filter_by(role="user").order_by(User.full_name.asc()).all()
    results = []
    abnormal_count = 0
    for u in consumers:
        analysis = analyze_user_abnormal_consumption(u)
        if analysis["is_abnormal"]:
            abnormal_count += 1
        results.append({"user": u, "analysis": analysis})

    # Sort critical/abnormal first, then normal, then insufficient data
    rank = {"critical": 0, "abnormal": 1, "normal": 2, "insufficient_data": 3}
    results.sort(
        key=lambda item: (
            rank.get(item["analysis"]["status"], 4),
            -(item["analysis"]["pct_increase"] or -999),
        )
    )
    return results, abnormal_count


def _abnormal_period_alert_exists(user_id: int, period_label: str) -> bool:
    """Prevent duplicate abnormal-consumption alerts for the same user & billing period."""
    return (
        Notification.query.filter(
            Notification.target_user_id == user_id,
            Notification.is_system.is_(True),
            Notification.title.like(f"Abnormal Consumption Detected%{period_label}%"),
        ).first()
        is not None
    )


def get_user_monthly_target(user) -> float:
    """Single source of truth for a user's configured monthly electricity target (kWh)."""
    if user and getattr(user, "monthly_budget_units", None) and user.monthly_budget_units > 0:
        return float(user.monthly_budget_units)
    return float(Config.HIGH_USAGE_THRESHOLD_UNITS)


def sync_user_target_alerts(user):
    """
    Synchronize existing system 'High Electricity Consumption Alert' notifications
    whenever a user changes their monthly target (non-destructive: deactivates stale
    alerts instead of deleting records, and updates active messages to the new target).
    """
    target = get_user_monthly_target(user)
    prefix = "High Electricity Consumption Alert – "
    existing_alerts = Notification.query.filter(
        Notification.target_user_id == user.id,
        Notification.is_system.is_(True),
        Notification.title.like(f"{prefix}%"),
    ).all()

    user_readings = (
        MeterReading.query.filter_by(user_id=user.id)
        .order_by(MeterReading.billing_year.desc(), MeterReading.billing_month.desc())
        .all()
    )
    by_period = {r.period_label: r for r in user_readings}

    changed = False
    for alert in existing_alerts:
        period_str = alert.title.replace(prefix, "", 1).strip()
        reading = by_period.get(period_str)
        if not reading:
            continue
        units = float(reading.units_consumed)
        if units < target:
            if alert.is_active:
                alert.is_active = False
                changed = True
        else:
            bill_total = reading.bill.total_amount if reading.bill else 0.0
            new_msg = (
                f"Your usage for {reading.period_label} is {units:.1f} kWh, which crossed your monthly "
                f"target of {target:.0f} kWh (estimated bill ₹{bill_total:.2f}). "
                f"Check personalized saving tips to lower next month's slab charges."
            )
            if alert.message != new_msg or not alert.is_active:
                alert.message = new_msg
                alert.is_active = True
                changed = True

    if changed:
        db.session.commit()

    # If the user lowered their target below their latest reading, ensure an alert exists
    if user_readings and user_readings[0].bill:
        evaluate_and_create_alerts(user, user_readings[0], user_readings[0].bill)


def evaluate_and_create_alerts(user, reading: MeterReading, bill: Bill):
    """
    Analyze a newly added or updated meter reading and create high-consumption
    system alerts targeted to the user when thresholds are breached.
    """
    created_alerts = []
    units = float(reading.units_consumed)
    budget = get_user_monthly_target(user)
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

    # 4. Statistical AI abnormal consumption detection (vs previous 3–6 months)
    anomaly = analyze_user_abnormal_consumption(user, target_reading=reading)
    if anomaly["is_abnormal"]:
        title = (
            f"Abnormal Consumption Detected ({anomaly['pct_increase']:+.1f}% vs Avg) – {period}"
        )
        if not _abnormal_period_alert_exists(user.id, period):
            alert = Notification(
                title=title,
                message=anomaly["message"],
                category=anomaly["severity"],  # 'alert' or 'warning'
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
    budget = get_user_monthly_target(user)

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
