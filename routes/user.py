import csv
import io
import json
from datetime import date, datetime

from flask import (
    Blueprint,
    Response,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from config import Config
from models import (
    Bill,
    DatasetClient,
    DatasetDailyUsage,
    DatasetMonthlyUsage,
    MeterReading,
    Notification,
    NotificationRead,
    db,
)
from utils.auth_helpers import get_current_user, login_required
from utils.billing import (
    calculate_bill,
    default_due_date,
    generate_bill_number,
    get_active_slabs,
    is_opening_reading,
    month_name,
)
from utils.forecasting import compute_historical_insights, forecast_next_months
from utils.insights import (
    analyze_user_abnormal_consumption,
    evaluate_and_create_alerts,
    generate_saving_suggestions,
    get_user_monthly_target,
    get_user_notifications,
    sync_user_target_alerts,
)

user_bp = Blueprint("user", __name__, url_prefix="/user")


def _get_user_readings(user_id: int):
    return (
        MeterReading.query.filter_by(user_id=user_id)
        .order_by(MeterReading.billing_year.desc(), MeterReading.billing_month.desc())
        .all()
    )


def _get_user_bills(user_id: int):
    return (
        Bill.query.filter_by(user_id=user_id)
        .order_by(Bill.billing_year.desc(), Bill.billing_month.desc())
        .all()
    )


@user_bp.route("/dashboard")
@login_required
def dashboard():
    user = get_current_user()
    readings = _get_user_readings(user.id)
    bills = _get_user_bills(user.id)
    slabs = get_active_slabs()
    notif_items, unread_count = get_user_notifications(user.id)
    suggestions = generate_saving_suggestions(user, readings, bills)

    # Exclude unbilled opening readings (0 kWh baseline) from consumption totals,
    # averages, comparisons, and budget calculations.
    billable_readings = [r for r in readings if not is_opening_reading(r)]

    total_units = round(sum(r.units_consumed for r in billable_readings), 2)
    total_billed = round(sum(b.total_amount for b in bills), 2)
    avg_units = round(total_units / len(billable_readings), 1) if billable_readings else 0.0
    avg_bill = round(total_billed / len(bills), 2) if bills else 0.0

    latest_reading = billable_readings[0] if billable_readings else None
    latest_bill = bills[0] if bills else None

    mom_change_pct = None
    if len(billable_readings) >= 2 and billable_readings[1].units_consumed > 0:
        mom_change_pct = round(
            (
                (billable_readings[0].units_consumed - billable_readings[1].units_consumed)
                / billable_readings[1].units_consumed
            )
            * 100.0,
            1,
        )

    latest_breakdown = []
    if latest_bill:
        try:
            latest_breakdown = json.loads(latest_bill.slab_breakdown_json)
        except (TypeError, ValueError):
            latest_breakdown = []

    monthly_target = get_user_monthly_target(user)
    budget_pct = 0.0
    if latest_reading and monthly_target > 0:
        budget_pct = round(
            (latest_reading.units_consumed / monthly_target) * 100.0, 1
        )

    unpaid_total = round(
        sum(b.total_amount for b in bills if b.status != "Paid"), 2
    )
    high_alerts = [
        item for item in notif_items if item["notification"].category in ("alert", "warning")
    ][:3]

    # Avg daily usage & estimated monthly savings for upgraded dashboard KPI cards
    avg_daily_usage = (
        round(latest_reading.units_consumed / 30.0, 2) if latest_reading else 0.0
    )
    monthly_savings_kwh = 0.0
    monthly_savings_inr = 0.0
    if latest_reading and latest_bill:
        if len(billable_readings) >= 2 and billable_readings[1].units_consumed > latest_reading.units_consumed:
            monthly_savings_kwh = round(
                billable_readings[1].units_consumed - latest_reading.units_consumed, 1
            )
            prev_bill_amt = billable_readings[1].bill.total_amount if billable_readings[1].bill else latest_bill.total_amount
            monthly_savings_inr = round(max(0.0, prev_bill_amt - latest_bill.total_amount), 2)
        else:
            # 10% realistic efficiency savings benchmark using configured Indian slabs
            target_units = max(0.0, latest_reading.units_consumed * 0.90)
            target_bill = calculate_bill(target_units, slabs=slabs)["total_amount"]
            monthly_savings_kwh = round(latest_reading.units_consumed - target_units, 1)
            monthly_savings_inr = round(max(0.0, latest_bill.total_amount - target_bill), 2)

    dataset_client_count = DatasetClient.query.count()
    default_client = DatasetClient.query.order_by(DatasetClient.client_code.asc()).first()
    anomaly = analyze_user_abnormal_consumption(user, readings=billable_readings)

    return render_template(
        "user/dashboard.html",
        user=user,
        readings=readings[:5],
        latest_reading=latest_reading,
        latest_bill=latest_bill,
        latest_breakdown=latest_breakdown,
        total_units=total_units,
        total_billed=total_billed,
        avg_units=avg_units,
        avg_daily_usage=avg_daily_usage,
        monthly_savings_kwh=monthly_savings_kwh,
        monthly_savings_inr=monthly_savings_inr,
        avg_bill=avg_bill,
        mom_change_pct=mom_change_pct,
        budget_pct=budget_pct,
        unpaid_total=unpaid_total,
        slabs=slabs,
        high_alerts=high_alerts,
        unread_count=unread_count,
        top_suggestions=suggestions[:3],
        total_months=len(billable_readings),
        dataset_client_count=dataset_client_count,
        default_client=default_client,
        anomaly=anomaly,
    )


@user_bp.route("/readings", methods=["GET", "POST"])
@login_required
def readings():
    user = get_current_user()
    slabs = get_active_slabs()
    all_readings = _get_user_readings(user.id)

    # Pre-fill previous reading with latest current reading
    suggested_prev = all_readings[0].current_reading if all_readings else 0.0
    today = date.today()

    if request.method == "POST":
        billing_year_raw = request.form.get("billing_year", "").strip()
        billing_month_raw = request.form.get("billing_month", "").strip()
        reading_date_raw = request.form.get("reading_date", "").strip()
        prev_raw = request.form.get("previous_reading", "").strip()
        curr_raw = request.form.get("current_reading", "").strip()
        notes = request.form.get("notes", "").strip()

        errors = []
        try:
            billing_year = int(billing_year_raw)
            if billing_year < 2000 or billing_year > 2100:
                errors.append("Billing year must be between 2000 and 2100.")
        except ValueError:
            errors.append("Please enter a valid billing year.")
            billing_year = today.year

        try:
            billing_month = int(billing_month_raw)
            if billing_month < 1 or billing_month > 12:
                errors.append("Billing month must be between 1 and 12.")
        except ValueError:
            errors.append("Please select a valid billing month.")
            billing_month = today.month

        try:
            reading_date = datetime.strptime(reading_date_raw, "%Y-%m-%d").date()
        except ValueError:
            errors.append("Please select a valid reading date.")
            reading_date = today

        try:
            previous_reading = float(prev_raw)
            if previous_reading < 0:
                errors.append("Previous reading cannot be negative.")
        except ValueError:
            errors.append("Previous reading must be a valid number.")
            previous_reading = 0.0

        try:
            current_reading = float(curr_raw)
            if current_reading < 0:
                errors.append("Current reading cannot be negative.")
        except ValueError:
            errors.append("Current reading must be a valid number.")
            current_reading = 0.0

        if not errors and current_reading < previous_reading:
            errors.append(
                "Current meter reading must be greater than or equal to the previous reading."
            )

        # Allow updating an existing unbilled opening reading in the same billing month;
        # reject duplicate billable readings.
        duplicate = None
        if not errors:
            duplicate = MeterReading.query.filter_by(
                user_id=user.id,
                billing_year=billing_year,
                billing_month=billing_month,
            ).first()
            if duplicate and not is_opening_reading(duplicate):
                errors.append(
                    f"A reading already exists for {month_name(billing_month)} {billing_year}. "
                    "Please edit the existing record instead of creating a duplicate billing period."
                )

        if errors:
            for err in errors:
                flash(err, "danger")
            return render_template(
                "user/readings.html",
                user=user,
                readings=all_readings,
                slabs=slabs,
                suggested_prev=suggested_prev,
                default_year=today.year,
                default_month=today.month,
                default_date=today.isoformat(),
                form=request.form,
            )

        if duplicate and is_opening_reading(duplicate):
            previous_reading = float(duplicate.previous_reading)
            if current_reading < previous_reading:
                flash("Current meter reading must be greater than or equal to the opening reading.", "danger")
                return redirect(url_for("user.readings"))
            units_consumed = round(current_reading - previous_reading, 2)
            duplicate.reading_date = reading_date
            duplicate.current_reading = current_reading
            duplicate.units_consumed = units_consumed
            duplicate.notes = notes or f"Updated from opening reading {previous_reading:.2f}"
            new_reading = duplicate
        else:
            units_consumed = round(current_reading - previous_reading, 2)
            new_reading = MeterReading(
                user_id=user.id,
                billing_year=billing_year,
                billing_month=billing_month,
                reading_date=reading_date,
                previous_reading=previous_reading,
                current_reading=current_reading,
                units_consumed=units_consumed,
                notes=notes or None,
            )
            db.session.add(new_reading)
        db.session.flush()

        calc = calculate_bill(units_consumed, slabs=slabs)
        new_bill = Bill(
            bill_number=generate_bill_number(billing_year, billing_month, user.id),
            user_id=user.id,
            reading_id=new_reading.id,
            billing_year=billing_year,
            billing_month=billing_month,
            units_consumed=calc["units_consumed"],
            energy_charge=calc["energy_charge"],
            fixed_charge=calc["fixed_charge"],
            tax_amount=calc["tax_amount"],
            total_amount=calc["total_amount"],
            slab_breakdown_json=calc["breakdown_json"],
            status="Unpaid",
            due_date=default_due_date(reading_date),
        )
        db.session.add(new_bill)
        db.session.commit()

        # Check and generate high consumption alerts
        alerts = evaluate_and_create_alerts(user, new_reading, new_bill)
        msg = (
            f"Reading saved for {new_reading.period_label}! "
            f"Calculated {units_consumed:.2f} kWh — Estimated Bill: ₹{new_bill.total_amount:.2f}."
        )
        flash(msg, "success")
        if alerts:
            flash(
                f"{len(alerts)} high-consumption alert(s) triggered. Check the Alerts page.",
                "warning",
            )
        return redirect(url_for("user.readings"))

    return render_template(
        "user/readings.html",
        user=user,
        readings=all_readings,
        slabs=slabs,
        suggested_prev=suggested_prev,
        default_year=today.year,
        default_month=today.month,
        default_date=today.isoformat(),
        form={},
    )


@user_bp.route("/readings/<int:reading_id>/edit", methods=["POST"])
@login_required
def edit_reading(reading_id: int):
    user = get_current_user()
    reading = MeterReading.query.filter_by(id=reading_id, user_id=user.id).first_or_404()

    try:
        previous_reading = float(request.form.get("previous_reading", ""))
        current_reading = float(request.form.get("current_reading", ""))
        reading_date = datetime.strptime(
            request.form.get("reading_date", "").strip(), "%Y-%m-%d"
        ).date()
        notes = request.form.get("notes", "").strip()
    except ValueError:
        flash("Invalid input values provided for meter reading update.", "danger")
        return redirect(url_for("user.readings"))

    if previous_reading < 0 or current_reading < 0:
        flash("Meter readings cannot be negative.", "danger")
        return redirect(url_for("user.readings"))
    if current_reading < previous_reading:
        flash("Current reading must be greater than or equal to previous reading.", "danger")
        return redirect(url_for("user.readings"))

    reading.previous_reading = previous_reading
    reading.current_reading = current_reading
    reading.units_consumed = round(current_reading - previous_reading, 2)
    reading.reading_date = reading_date
    reading.notes = notes or None

    # Recalculate and update the associated bill using current active slabs
    calc = calculate_bill(reading.units_consumed)
    bill = reading.bill
    if bill:
        bill.units_consumed = calc["units_consumed"]
        bill.energy_charge = calc["energy_charge"]
        bill.fixed_charge = calc["fixed_charge"]
        bill.tax_amount = calc["tax_amount"]
        bill.total_amount = calc["total_amount"]
        bill.slab_breakdown_json = calc["breakdown_json"]
        bill.due_date = default_due_date(reading_date)

    db.session.commit()
    if bill:
        evaluate_and_create_alerts(user, reading, bill)

    flash(
        f"Updated reading for {reading.period_label}. Recalculated bill: ₹{calc['total_amount']:.2f}.",
        "success",
    )
    return redirect(url_for("user.readings"))


@user_bp.route("/readings/<int:reading_id>/delete", methods=["POST"])
@login_required
def delete_reading(reading_id: int):
    user = get_current_user()
    reading = MeterReading.query.filter_by(id=reading_id, user_id=user.id).first_or_404()
    period = reading.period_label
    db.session.delete(reading)
    db.session.commit()
    flash(f"Deleted meter reading and bill for {period}.", "info")
    return redirect(url_for("user.readings"))


@user_bp.route("/history")
@login_required
def history():
    user = get_current_user()
    year_filter = request.args.get("year", type=int)
    status_filter = request.args.get("status", "").strip()

    query = MeterReading.query.filter_by(user_id=user.id)
    if year_filter:
        query = query.filter_by(billing_year=year_filter)
    readings = query.order_by(
        MeterReading.billing_year.desc(), MeterReading.billing_month.desc()
    ).all()

    if status_filter in ("Paid", "Unpaid"):
        readings = [r for r in readings if r.bill and r.bill.status == status_filter]

    years = sorted(
        {
            r.billing_year
            for r in MeterReading.query.filter_by(user_id=user.id).all()
        },
        reverse=True,
    )

    total_units = round(sum(r.units_consumed for r in readings), 2)
    total_amount = round(
        sum(r.bill.total_amount for r in readings if r.bill), 2
    )

    return render_template(
        "user/history.html",
        user=user,
        readings=readings,
        years=years,
        selected_year=year_filter,
        selected_status=status_filter,
        total_units=total_units,
        total_amount=total_amount,
    )


@user_bp.route("/history/export")
@login_required
def export_history():
    user = get_current_user()
    readings = _get_user_readings(user.id)

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(
        [
            "Billing Period",
            "Reading Date",
            "Previous Reading",
            "Current Reading",
            "Units Consumed (kWh)",
            "Bill Number",
            "Energy Charge (INR)",
            "Fixed Charge (INR)",
            "Tax (INR)",
            "Total Bill (INR)",
            "Status",
        ]
    )
    for r in readings:
        b = r.bill
        writer.writerow(
            [
                r.period_label,
                r.reading_date.isoformat(),
                f"{r.previous_reading:.2f}",
                f"{r.current_reading:.2f}",
                f"{r.units_consumed:.2f}",
                b.bill_number if b else "",
                f"{b.energy_charge:.2f}" if b else "",
                f"{b.fixed_charge:.2f}" if b else "",
                f"{b.tax_amount:.2f}" if b else "",
                f"{b.total_amount:.2f}" if b else "",
                b.status if b else "",
            ]
        )

    output.seek(0)
    return Response(
        output.getvalue(),
        mimetype="text/csv",
        headers={
            "Content-Disposition": f"attachment; filename=electricity_history_{user.meter_number}.csv"
        },
    )


@user_bp.route("/analytics")
@login_required
def analytics():
    user = get_current_user()
    readings = [r for r in _get_user_readings(user.id) if not is_opening_reading(r)]
    bills = _get_user_bills(user.id)

    peak_reading = max(readings, key=lambda r: r.units_consumed) if readings else None
    low_reading = min(readings, key=lambda r: r.units_consumed) if readings else None
    avg_units = (
        round(sum(r.units_consumed for r in readings) / len(readings), 1)
        if readings
        else 0.0
    )
    avg_bill = (
        round(sum(b.total_amount for b in bills) / len(bills), 2) if bills else 0.0
    )

    return render_template(
        "user/analytics.html",
        user=user,
        readings=readings,
        peak_reading=peak_reading,
        low_reading=low_reading,
        avg_units=avg_units,
        avg_bill=avg_bill,
    )


@user_bp.route("/api/chart-data")
@login_required
def chart_data():
    user = get_current_user()
    readings = [
        r for r in reversed(_get_user_readings(user.id)) if not is_opening_reading(r)
    ]  # Chronological order, excluding unbilled opening readings

    labels = [r.short_period_label for r in readings]
    units = [round(r.units_consumed, 2) for r in readings]
    bills = [round(r.bill.total_amount, 2) if r.bill else 0.0 for r in readings]
    avg_units = round(sum(units) / len(units), 2) if units else 0.0
    budget = [round(get_user_monthly_target(user), 2)] * len(labels)

    return jsonify(
        {
            "labels": labels,
            "units": units,
            "bills": bills,
            "budget": budget,
            "avg_units": avg_units,
        }
    )


@user_bp.route("/suggestions")
@login_required
def suggestions():
    user = get_current_user()
    readings = _get_user_readings(user.id)
    bills = _get_user_bills(user.id)
    tips = generate_saving_suggestions(user, readings, bills)
    avg_units = (
        round(sum(r.units_consumed for r in readings) / len(readings), 1)
        if readings
        else 0.0
    )
    return render_template(
        "user/suggestions.html",
        user=user,
        suggestions=tips,
        avg_units=avg_units,
        latest_reading=readings[0] if readings else None,
    )


@user_bp.route("/alerts")
@login_required
def alerts():
    user = get_current_user()
    items, unread_count = get_user_notifications(user.id)
    return render_template(
        "user/alerts.html",
        user=user,
        items=items,
        unread_count=unread_count,
    )


@user_bp.route("/alerts/<int:notification_id>/read", methods=["POST"])
@login_required
def mark_alert_read(notification_id: int):
    user = get_current_user()
    notification = Notification.query.filter(
        Notification.id == notification_id,
        (Notification.target_user_id.is_(None))
        | (Notification.target_user_id == user.id),
    ).first_or_404()

    existing = NotificationRead.query.filter_by(
        notification_id=notification.id, user_id=user.id
    ).first()
    if not existing:
        db.session.add(
            NotificationRead(notification_id=notification.id, user_id=user.id)
        )
        db.session.commit()
    return redirect(url_for("user.alerts"))


@user_bp.route("/alerts/read-all", methods=["POST"])
@login_required
def mark_all_alerts_read():
    user = get_current_user()
    items, _ = get_user_notifications(user.id)
    added = 0
    for item in items:
        if not item["is_read"]:
            db.session.add(
                NotificationRead(
                    notification_id=item["notification"].id, user_id=user.id
                )
            )
            added += 1
    if added:
        db.session.commit()
        flash(f"Marked {added} notification(s) as read.", "success")
    return redirect(url_for("user.alerts"))


@user_bp.route("/reports")
@login_required
def reports():
    user = get_current_user()
    year_filter = request.args.get("year", type=int)

    query = Bill.query.filter_by(user_id=user.id)
    if year_filter:
        query = query.filter_by(billing_year=year_filter)
    bills = query.order_by(
        Bill.billing_year.desc(), Bill.billing_month.desc()
    ).all()

    years = sorted(
        {b.billing_year for b in Bill.query.filter_by(user_id=user.id).all()},
        reverse=True,
    )
    return render_template(
        "user/reports.html",
        user=user,
        bills=bills,
        years=years,
        selected_year=year_filter,
    )


@user_bp.route("/reports/<int:bill_id>")
@login_required
def bill_detail(bill_id: int):
    user = get_current_user()
    bill = Bill.query.filter_by(id=bill_id, user_id=user.id).first_or_404()
    try:
        breakdown = json.loads(bill.slab_breakdown_json)
    except (TypeError, ValueError):
        breakdown = []
    return render_template(
        "user/bill_detail.html",
        user=user,
        bill=bill,
        reading=bill.reading,
        breakdown=breakdown,
    )


@user_bp.route("/reports/<int:bill_id>/pay", methods=["POST"])
@login_required
def mark_bill_paid(bill_id: int):
    user = get_current_user()
    bill = Bill.query.filter_by(id=bill_id, user_id=user.id).first_or_404()
    if bill.status != "Paid":
        bill.status = "Paid"
        bill.paid_at = datetime.utcnow()
        db.session.commit()
        flash(f"Bill {bill.bill_number} marked as Paid (Demo Payment Recorded).", "success")
    return redirect(url_for("user.bill_detail", bill_id=bill.id))


@user_bp.route("/profile/budget", methods=["POST"])
@login_required
def update_budget():
    user = get_current_user()
    try:
        budget = float(request.form.get("monthly_budget_units", "300"))
        if budget <= 0 or budget > 50000:
            raise ValueError()
    except ValueError:
        flash("Please enter a valid positive monthly unit target.", "danger")
        return redirect(url_for("user.dashboard"))

    user.monthly_budget_units = round(budget, 1)
    db.session.commit()
    sync_user_target_alerts(user)
    flash(f"Monthly electricity target updated to {user.monthly_budget_units:.0f} kWh.", "success")
    return redirect(request.referrer or url_for("user.dashboard"))


# ==========================================================================
# Real Historical Electricity Dataset Analytics (UCI 2011–2014 / CSV Import)
# ==========================================================================


def _resolve_selected_client():
    clients = DatasetClient.query.order_by(DatasetClient.client_code.asc()).all()
    if not clients:
        return [], None
    req_code = request.args.get("client", "").strip().upper()
    if req_code:
        for c in clients:
            if c.client_code == req_code:
                session["selected_client_code"] = c.client_code
                return clients, c
    saved_code = session.get("selected_client_code")
    if saved_code:
        for c in clients:
            if c.client_code == saved_code:
                return clients, c
    session["selected_client_code"] = clients[0].client_code
    return clients, clients[0]


@user_bp.route("/historical")
@login_required
def historical():
    user = get_current_user()
    clients, selected_client = _resolve_selected_client()
    year_filter = request.args.get("year", type=int)
    slabs = get_active_slabs()

    if not selected_client:
        return render_template(
            "user/historical.html",
            user=user,
            clients=[],
            selected_client=None,
            years=[],
            selected_year=None,
            monthly_rows=[],
            insights=compute_historical_insights([]),
            forecasts=[],
            slabs=slabs,
        )

    all_monthly = (
        DatasetMonthlyUsage.query.filter_by(client_id=selected_client.id)
        .order_by(DatasetMonthlyUsage.year.asc(), DatasetMonthlyUsage.month.asc())
        .all()
    )
    years = sorted({m.year for m in all_monthly})

    filtered_monthly = (
        [m for m in all_monthly if m.year == year_filter]
        if year_filter in years
        else all_monthly
    )
    if year_filter not in years:
        year_filter = None

    daily_query = DatasetDailyUsage.query.filter_by(client_id=selected_client.id)
    if year_filter:
        daily_query = daily_query.filter_by(year=year_filter)
    daily_records = daily_query.order_by(DatasetDailyUsage.usage_date.asc()).all()

    insights = compute_historical_insights(filtered_monthly, daily_records)
    forecasts = forecast_next_months(all_monthly, horizon=3)

    # Enrich monthly rows with Estimated Indian Tariff Bill (INR)
    monthly_rows = []
    for m in reversed(filtered_monthly):
        calc = calculate_bill(m.energy_kwh, slabs=slabs)
        monthly_rows.append(
            {
                "record": m,
                "estimated_inr": calc["total_amount"],
                "avg_rate": calc["avg_rate"],
                "highest_slab": calc["highest_slab"],
                "is_high": m.energy_kwh >= (insights["avg_monthly_kwh"] * 1.15),
            }
        )

    return render_template(
        "user/historical.html",
        user=user,
        clients=clients,
        selected_client=selected_client,
        years=years,
        selected_year=year_filter,
        monthly_rows=monthly_rows,
        insights=insights,
        forecasts=forecasts,
        slabs=slabs,
    )


@user_bp.route("/api/historical-data")
@login_required
def historical_chart_data():
    clients, selected_client = _resolve_selected_client()
    if not selected_client:
        return jsonify({"has_data": False})

    year_filter = request.args.get("year", type=int)
    slabs = get_active_slabs()

    all_monthly = (
        DatasetMonthlyUsage.query.filter_by(client_id=selected_client.id)
        .order_by(DatasetMonthlyUsage.year.asc(), DatasetMonthlyUsage.month.asc())
        .all()
    )
    years = sorted({m.year for m in all_monthly})
    filtered_monthly = (
        [m for m in all_monthly if m.year == year_filter]
        if year_filter in years
        else all_monthly
    )

    # Monthly labels & values + estimated Indian tariff bills
    m_labels = [m.short_period_label for m in filtered_monthly]
    m_kwh = [round(m.energy_kwh, 2) for m in filtered_monthly]
    m_bills_inr = [
        round(calculate_bill(m.energy_kwh, slabs=slabs)["total_amount"], 2)
        for m in filtered_monthly
    ]
    avg_kwh = round(sum(m_kwh) / len(m_kwh), 2) if m_kwh else 0.0
    m_avg_line = [avg_kwh] * len(m_labels)

    # Year-over-Year comparison matrix (Jan..Dec per year)
    yoy_series = {}
    for y in years:
        yoy_series[str(y)] = [None] * 12
    for m in all_monthly:
        yoy_series[str(m.year)][m.month - 1] = round(m.energy_kwh, 2)

    # Daily usage trend (latest 90 days of filtered range for clear visualization)
    daily_query = DatasetDailyUsage.query.filter_by(client_id=selected_client.id)
    if year_filter in years:
        daily_query = daily_query.filter_by(year=year_filter)
    daily_all = daily_query.order_by(DatasetDailyUsage.usage_date.desc()).limit(90).all()
    daily_all.reverse()
    d_labels = [d.usage_date.strftime("%d %b %y") for d in daily_all]
    d_kwh = [round(d.energy_kwh, 2) for d in daily_all]
    d_peak_kw = [round(d.peak_power_kw, 2) for d in daily_all]

    # Forecasts
    forecasts = forecast_next_months(all_monthly, horizon=3)

    return jsonify(
        {
            "has_data": True,
            "client_code": selected_client.client_code,
            "source": selected_client.source,
            "monthly": {
                "labels": m_labels,
                "kwh": m_kwh,
                "bills_inr": m_bills_inr,
                "avg_line": m_avg_line,
            },
            "yoy": {
                "months": ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"],
                "series": yoy_series,
            },
            "daily": {
                "labels": d_labels,
                "kwh": d_kwh,
                "peak_kw": d_peak_kw,
            },
            "forecast": {
                "labels": [f["label"] for f in forecasts],
                "kwh": [f["projected_kwh"] for f in forecasts],
                "bills_inr": [f["estimated_bill_inr"] for f in forecasts],
            },
        }
    )
