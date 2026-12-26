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
    url_for,
)

from config import Config
from models import Bill, MeterReading, Notification, NotificationRead, db
from utils.auth_helpers import get_current_user, login_required
from utils.billing import (
    calculate_bill,
    default_due_date,
    generate_bill_number,
    get_active_slabs,
    month_name,
)
from utils.insights import (
    evaluate_and_create_alerts,
    generate_saving_suggestions,
    get_user_notifications,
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

    total_units = round(sum(r.units_consumed for r in readings), 2)
    total_billed = round(sum(b.total_amount for b in bills), 2)
    avg_units = round(total_units / len(readings), 1) if readings else 0.0
    avg_bill = round(total_billed / len(bills), 2) if bills else 0.0

    latest_reading = readings[0] if readings else None
    latest_bill = bills[0] if bills else None

    mom_change_pct = None
    if len(readings) >= 2 and readings[1].units_consumed > 0:
        mom_change_pct = round(
            (
                (readings[0].units_consumed - readings[1].units_consumed)
                / readings[1].units_consumed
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

    budget_pct = 0.0
    if latest_reading and user.monthly_budget_units > 0:
        budget_pct = round(
            (latest_reading.units_consumed / user.monthly_budget_units) * 100.0, 1
        )

    unpaid_total = round(
        sum(b.total_amount for b in bills if b.status != "Paid"), 2
    )
    high_alerts = [
        item for item in notif_items if item["notification"].category in ("alert", "warning")
    ][:3]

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
        avg_bill=avg_bill,
        mom_change_pct=mom_change_pct,
        budget_pct=budget_pct,
        unpaid_total=unpaid_total,
        slabs=slabs,
        high_alerts=high_alerts,
        unread_count=unread_count,
        top_suggestions=suggestions[:3],
        total_months=len(readings),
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

        # Prevent duplicate billing periods for this user
        if not errors:
            duplicate = MeterReading.query.filter_by(
                user_id=user.id,
                billing_year=billing_year,
                billing_month=billing_month,
            ).first()
            if duplicate:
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
    readings = _get_user_readings(user.id)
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
    readings = list(reversed(_get_user_readings(user.id)))  # Chronological order

    labels = [r.short_period_label for r in readings]
    units = [round(r.units_consumed, 2) for r in readings]
    bills = [round(r.bill.total_amount, 2) if r.bill else 0.0 for r in readings]
    avg_units = round(sum(units) / len(units), 2) if units else 0.0
    budget = [round(float(user.monthly_budget_units or Config.HIGH_USAGE_THRESHOLD_UNITS), 2)] * len(labels)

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
    flash(f"Monthly electricity target updated to {user.monthly_budget_units:.0f} kWh.", "success")
    return redirect(request.referrer or url_for("user.dashboard"))
