import csv
import io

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

from models import (
    AdminActivityLog,
    Bill,
    DataSource,
    DatasetClient,
    DatasetImportLog,
    MeterReading,
    Notification,
    TariffSlab,
    User,
    db,
)
from utils.auth_helpers import admin_required, get_current_user
from utils.billing import validate_slab_range
from utils.data_standardization import ensure_data_sources_registered
from utils.dataset_loader import import_custom_csv
from utils.insights import get_all_users_abnormal_consumption

admin_bp = Blueprint("admin", __name__, url_prefix="/admin")


@admin_bp.route("/dashboard")
@admin_required
def dashboard():
    total_users = User.query.filter_by(role="user").count()
    active_users = User.query.filter_by(role="user", is_active=True).count()
    total_readings = MeterReading.query.count()
    total_units = round(
        db.session.query(db.func.coalesce(db.func.sum(MeterReading.units_consumed), 0.0)).scalar(),
        1,
    )
    total_revenue = round(
        db.session.query(db.func.coalesce(db.func.sum(Bill.total_amount), 0.0)).scalar(),
        2,
    )
    unpaid_revenue = round(
        db.session.query(db.func.coalesce(db.func.sum(Bill.total_amount), 0.0))
        .filter(Bill.status != "Paid")
        .scalar(),
        2,
    )
    active_slabs = TariffSlab.query.filter_by(is_active=True).count()
    active_notifications = Notification.query.filter_by(is_active=True).count()

    recent_readings = (
        MeterReading.query.order_by(MeterReading.created_at.desc()).limit(6).all()
    )

    # Top consumers by total consumption
    top_consumers_rows = (
        db.session.query(
            User,
            db.func.coalesce(db.func.sum(MeterReading.units_consumed), 0.0).label("total_units"),
            db.func.coalesce(db.func.sum(Bill.total_amount), 0.0).label("total_billed"),
        )
        .outerjoin(MeterReading, User.id == MeterReading.user_id)
        .outerjoin(Bill, MeterReading.id == Bill.reading_id)
        .filter(User.role == "user")
        .group_by(User.id)
        .order_by(db.desc("total_units"))
        .limit(5)
        .all()
    )

    abnormal_users, abnormal_count = get_all_users_abnormal_consumption()

    return render_template(
        "admin/dashboard.html",
        total_users=total_users,
        active_users=active_users,
        total_readings=total_readings,
        total_units=total_units,
        total_revenue=total_revenue,
        unpaid_revenue=unpaid_revenue,
        active_slabs=active_slabs,
        active_notifications=active_notifications,
        recent_readings=recent_readings,
        top_consumers=top_consumers_rows,
        abnormal_users=abnormal_users,
        abnormal_count=abnormal_count,
    )


@admin_bp.route("/api/chart-data")
@admin_required
def chart_data():
    rows = (
        db.session.query(
            MeterReading.billing_year,
            MeterReading.billing_month,
            db.func.sum(MeterReading.units_consumed).label("units"),
            db.func.sum(Bill.total_amount).label("revenue"),
        )
        .join(Bill, MeterReading.id == Bill.reading_id)
        .group_by(MeterReading.billing_year, MeterReading.billing_month)
        .order_by(MeterReading.billing_year.asc(), MeterReading.billing_month.asc())
        .all()
    )

    from datetime import datetime

    labels = [
        datetime(r.billing_year, r.billing_month, 1).strftime("%b %Y")
        for r in rows
    ]
    units = [round(float(r.units or 0), 2) for r in rows]
    revenue = [round(float(r.revenue or 0), 2) for r in rows]
    return jsonify({"labels": labels, "units": units, "revenue": revenue})


@admin_bp.route("/users")
@admin_required
def users():
    q = request.args.get("q", "").strip().lower()
    query = User.query.filter_by(role="user")
    if q:
        like_term = f"%{q}%"
        query = query.filter(
            (db.func.lower(User.full_name).like(like_term))
            | (db.func.lower(User.email).like(like_term))
            | (db.func.lower(User.meter_number).like(like_term))
        )
    all_users = query.order_by(User.created_at.desc()).all()

    user_stats = {}
    for u in all_users:
        units = sum(r.units_consumed for r in u.readings)
        billed = sum(b.total_amount for b in u.bills)
        user_stats[u.id] = {
            "count": len(u.readings),
            "units": round(units, 1),
            "billed": round(billed, 2),
        }

    return render_template(
        "admin/users.html", users=all_users, user_stats=user_stats, q=q
    )


@admin_bp.route("/users/<int:user_id>/toggle", methods=["POST"])
@admin_required
def toggle_user_status(user_id: int):
    target = User.query.filter_by(id=user_id, role="user").first_or_404()
    target.is_active = not target.is_active
    db.session.commit()
    state = "activated" if target.is_active else "deactivated"
    flash(f"User '{target.full_name}' has been {state}.", "success")
    return redirect(url_for("admin.users"))


@admin_bp.route("/users/<int:user_id>/delete", methods=["POST"])
@admin_required
def delete_user(user_id: int):
    target = User.query.filter_by(id=user_id, role="user").first_or_404()
    name = target.full_name
    db.session.delete(target)
    db.session.commit()
    flash(f"User '{name}' and all associated records were deleted.", "info")
    return redirect(url_for("admin.users"))


@admin_bp.route("/tariffs", methods=["GET", "POST"])
@admin_required
def tariffs():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        min_raw = request.form.get("min_units", "").strip()
        max_raw = request.form.get("max_units", "").strip()
        rate_raw = request.form.get("rate_per_unit", "").strip()
        fixed_raw = request.form.get("fixed_charge", "0").strip()
        description = request.form.get("description", "").strip()
        is_active = request.form.get("is_active") == "on"

        try:
            min_units = float(min_raw)
            max_units = float(max_raw) if max_raw != "" else None
            rate_per_unit = float(rate_raw)
            fixed_charge = float(fixed_raw) if fixed_raw != "" else 0.0
        except ValueError:
            flash("Please provide valid numeric values for slab units and rates.", "danger")
            return redirect(url_for("admin.tariffs"))

        if not name:
            flash("Slab name is required.", "danger")
            return redirect(url_for("admin.tariffs"))
        if rate_per_unit < 0 or fixed_charge < 0:
            flash("Rates and fixed charges cannot be negative.", "danger")
            return redirect(url_for("admin.tariffs"))

        if is_active:
            valid, err = validate_slab_range(min_units, max_units)
            if not valid:
                flash(err, "danger")
                return redirect(url_for("admin.tariffs"))

        slab = TariffSlab(
            name=name,
            min_units=min_units,
            max_units=max_units,
            rate_per_unit=rate_per_unit,
            fixed_charge=fixed_charge,
            description=description or None,
            is_active=is_active,
        )
        db.session.add(slab)
        db.session.commit()
        flash(f"Added tariff slab '{slab.name}'.", "success")
        return redirect(url_for("admin.tariffs"))

    slabs = TariffSlab.query.order_by(TariffSlab.min_units.asc()).all()
    return render_template("admin/tariffs.html", slabs=slabs)


@admin_bp.route("/tariffs/<int:slab_id>/edit", methods=["POST"])
@admin_required
def edit_tariff(slab_id: int):
    slab = TariffSlab.query.get_or_404(slab_id)
    name = request.form.get("name", "").strip()
    min_raw = request.form.get("min_units", "").strip()
    max_raw = request.form.get("max_units", "").strip()
    rate_raw = request.form.get("rate_per_unit", "").strip()
    fixed_raw = request.form.get("fixed_charge", "0").strip()
    description = request.form.get("description", "").strip()
    is_active = request.form.get("is_active") == "on"

    try:
        min_units = float(min_raw)
        max_units = float(max_raw) if max_raw != "" else None
        rate_per_unit = float(rate_raw)
        fixed_charge = float(fixed_raw) if fixed_raw != "" else 0.0
    except ValueError:
        flash("Invalid numeric values provided.", "danger")
        return redirect(url_for("admin.tariffs"))

    if not name or rate_per_unit < 0 or fixed_charge < 0:
        flash("Please provide a valid slab name and non-negative rates.", "danger")
        return redirect(url_for("admin.tariffs"))

    if is_active:
        valid, err = validate_slab_range(min_units, max_units, exclude_id=slab.id)
        if not valid:
            flash(err, "danger")
            return redirect(url_for("admin.tariffs"))

    slab.name = name
    slab.min_units = min_units
    slab.max_units = max_units
    slab.rate_per_unit = rate_per_unit
    slab.fixed_charge = fixed_charge
    slab.description = description or None
    slab.is_active = is_active
    db.session.commit()
    flash(f"Updated tariff slab '{slab.name}'.", "success")
    return redirect(url_for("admin.tariffs"))


@admin_bp.route("/tariffs/<int:slab_id>/delete", methods=["POST"])
@admin_required
def delete_tariff(slab_id: int):
    slab = TariffSlab.query.get_or_404(slab_id)
    name = slab.name
    db.session.delete(slab)
    db.session.commit()
    flash(f"Deleted tariff slab '{name}'.", "info")
    return redirect(url_for("admin.tariffs"))


@admin_bp.route("/records")
@admin_required
def records():
    user_filter = request.args.get("user_id", type=int)
    year_filter = request.args.get("year", type=int)
    status_filter = request.args.get("status", "").strip()

    query = MeterReading.query.join(User).filter(User.role == "user")
    if user_filter:
        query = query.filter(MeterReading.user_id == user_filter)
    if year_filter:
        query = query.filter(MeterReading.billing_year == year_filter)

    all_records = query.order_by(
        MeterReading.billing_year.desc(),
        MeterReading.billing_month.desc(),
        MeterReading.created_at.desc(),
    ).all()

    if status_filter in ("Paid", "Unpaid"):
        all_records = [r for r in all_records if r.bill and r.bill.status == status_filter]

    users_list = User.query.filter_by(role="user").order_by(User.full_name.asc()).all()
    years = sorted(
        {r.billing_year for r in MeterReading.query.all()}, reverse=True
    )

    total_units = round(sum(r.units_consumed for r in all_records), 2)
    total_amount = round(
        sum(r.bill.total_amount for r in all_records if r.bill), 2
    )

    return render_template(
        "admin/records.html",
        records=all_records,
        users=users_list,
        years=years,
        selected_user=user_filter,
        selected_year=year_filter,
        selected_status=status_filter,
        total_units=total_units,
        total_amount=total_amount,
    )


@admin_bp.route("/records/export")
@admin_required
def export_records():
    all_records = (
        MeterReading.query.join(User)
        .filter(User.role == "user")
        .order_by(MeterReading.billing_year.desc(), MeterReading.billing_month.desc())
        .all()
    )
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(
        [
            "User Name",
            "Email",
            "Meter Number",
            "Billing Period",
            "Reading Date",
            "Previous Reading",
            "Current Reading",
            "Units (kWh)",
            "Bill Number",
            "Total Bill (INR)",
            "Status",
        ]
    )
    for r in all_records:
        b = r.bill
        writer.writerow(
            [
                r.user.full_name,
                r.user.email,
                r.user.meter_number,
                r.period_label,
                r.reading_date.isoformat(),
                f"{r.previous_reading:.2f}",
                f"{r.current_reading:.2f}",
                f"{r.units_consumed:.2f}",
                b.bill_number if b else "",
                f"{b.total_amount:.2f}" if b else "",
                b.status if b else "",
            ]
        )
    output.seek(0)
    return Response(
        output.getvalue(),
        mimetype="text/csv",
        headers={
            "Content-Disposition": "attachment; filename=all_electricity_records.csv"
        },
    )


@admin_bp.route("/records/<int:bill_id>/toggle-paid", methods=["POST"])
@admin_required
def toggle_bill_paid(bill_id: int):
    from datetime import datetime

    bill = Bill.query.get_or_404(bill_id)
    if bill.status == "Paid":
        bill.status = "Unpaid"
        bill.paid_at = None
    else:
        bill.status = "Paid"
        bill.paid_at = datetime.utcnow()
    db.session.commit()
    flash(f"Bill {bill.bill_number} updated to {bill.status}.", "success")
    return redirect(request.referrer or url_for("admin.records"))


@admin_bp.route("/notifications", methods=["GET", "POST"])
@admin_required
def notifications():
    admin = get_current_user()
    if request.method == "POST":
        title = request.form.get("title", "").strip()
        message = request.form.get("message", "").strip()
        category = request.form.get("category", "info").strip()
        target_raw = request.form.get("target_user_id", "").strip()

        if not title or not message:
            flash("Notification title and message are required.", "danger")
            return redirect(url_for("admin.notifications"))

        target_user_id = int(target_raw) if target_raw.isdigit() else None
        notif = Notification(
            title=title,
            message=message,
            category=category if category in ("info", "warning", "alert", "tip", "billing") else "info",
            target_user_id=target_user_id,
            created_by=admin.id,
            is_system=False,
            is_active=True,
        )
        db.session.add(notif)
        db.session.commit()
        flash("Notification published successfully.", "success")
        return redirect(url_for("admin.notifications"))

    all_notifications = (
        Notification.query.order_by(Notification.created_at.desc()).all()
    )
    users_list = User.query.filter_by(role="user").order_by(User.full_name.asc()).all()
    return render_template(
        "admin/notifications.html",
        notifications=all_notifications,
        users=users_list,
    )


@admin_bp.route("/notifications/<int:notification_id>/edit", methods=["POST"])
@admin_required
def edit_notification(notification_id: int):
    notif = Notification.query.get_or_404(notification_id)
    title = request.form.get("title", "").strip()
    message = request.form.get("message", "").strip()
    category = request.form.get("category", notif.category).strip()
    is_active = request.form.get("is_active") == "on"

    if not title or not message:
        flash("Title and message cannot be empty.", "danger")
        return redirect(url_for("admin.notifications"))

    notif.title = title
    notif.message = message
    notif.category = category
    notif.is_active = is_active
    db.session.commit()
    flash("Notification updated.", "success")
    return redirect(url_for("admin.notifications"))


@admin_bp.route("/notifications/<int:notification_id>/delete", methods=["POST"])
@admin_required
def delete_notification(notification_id: int):
    notif = Notification.query.get_or_404(notification_id)
    db.session.delete(notif)
    db.session.commit()
    flash("Notification deleted.", "info")
    return redirect(url_for("admin.notifications"))


# ==========================================================================
# Historical Dataset & CSV Import Manager
# ==========================================================================


@admin_bp.route("/datasets")
@admin_required
def datasets():
    ensure_data_sources_registered()
    clients = DatasetClient.query.order_by(
        DatasetClient.source.asc(), DatasetClient.client_code.asc()
    ).all()
    total_days = sum(c.record_days for c in clients)
    total_kwh = round(sum(c.total_kwh for c in clients), 1)
    sources = DataSource.query.order_by(DataSource.id.asc()).all()
    import_logs = DatasetImportLog.query.order_by(DatasetImportLog.created_at.desc()).limit(25).all()
    activity_logs = AdminActivityLog.query.order_by(AdminActivityLog.created_at.desc()).limit(15).all()
    return render_template(
        "admin/datasets.html",
        clients=clients,
        total_days=total_days,
        total_kwh=total_kwh,
        sources=sources,
        import_logs=import_logs,
        activity_logs=activity_logs,
    )


@admin_bp.route("/datasets/refresh/<source_key>", methods=["POST"])
@admin_required
def refresh_data_source(source_key: str):
    admin = get_current_user()
    from utils.anomaly_detection import detect_metric_anomalies
    from utils.data_importers import (
        import_bescom_directory,
        import_grid_sentinel_directory,
        import_mendeley_directory,
        import_zenodo_directory,
    )
    from utils.forecasting import train_demand_forecast_model

    dispatch = {
        "mendeley": lambda: import_mendeley_directory("data/mendeley", triggered_by=admin.email),
        "zenodo": lambda: import_zenodo_directory("data/zenodo", triggered_by=admin.email),
        "grid_sentinel": lambda: import_grid_sentinel_directory("data/grid_sentinel", triggered_by=admin.email),
        "bescom": lambda: import_bescom_directory("data/bescom", triggered_by=admin.email),
    }
    if source_key not in dispatch:
        flash("Unsupported data source key.", "danger")
        return redirect(url_for("admin.datasets"))

    res = dispatch[source_key]()
    if source_key == "grid_sentinel" and res.get("status") == "success":
        detect_metric_anomalies("grid_sentinel", "study2_scada", "India", "scada_freq_avg_hz", "Hz", expected_band=(49.90, 50.05))
        detect_metric_anomalies("grid_sentinel", "study1_daily", "India", "national_demand_mw", "MW")
        detect_metric_anomalies("grid_sentinel", "study3_states", "Karnataka", "state_energy_met_mu", "MU")
        train_demand_forecast_model("grid_sentinel", "national_demand_mw", "India", "national_demand_mw", "MW", weather_metric_name="avg_temp_c", weather_region="India")
        train_demand_forecast_model("grid_sentinel", "state_energy_met_mu", "Karnataka", "state_energy_met_mu", "MU", weather_metric_name="avg_temp_c", weather_region="Karnataka")

    db.session.add(AdminActivityLog(
        admin_id=admin.id,
        admin_email=admin.email,
        action="refresh_dataset",
        target=source_key,
        details=str(res),
    ))
    db.session.commit()

    if res.get("status") == "success":
        flash(f"Refreshed '{source_key}': {res.get('imported', 0):,} processed metrics imported.", "success")
    elif res.get("status") == "manual":
        flash(res.get("message", f"No raw files found yet for '{source_key}'."), "warning")
    else:
        flash(res.get("message", f"Refresh completed with warnings for '{source_key}'."), "warning")
    return redirect(url_for("admin.datasets"))


@admin_bp.route("/datasets/import-csv", methods=["POST"])
@admin_required
def import_csv_dataset():
    uploaded = request.files.get("csv_file")
    client_code = request.form.get("client_code", "").strip()
    display_name = request.form.get("display_name", "").strip()
    value_unit = request.form.get("value_unit", "kwh").strip().lower()
    interval_raw = request.form.get("interval_minutes", "15").strip()

    if not uploaded or not uploaded.filename:
        flash("Please choose a CSV file to upload.", "danger")
        return redirect(url_for("admin.datasets"))
    if not uploaded.filename.lower().endswith((".csv", ".txt")):
        flash("Only .csv or .txt files are supported.", "danger")
        return redirect(url_for("admin.datasets"))
    if not client_code:
        flash("Please enter a unique meter/client code (e.g. IND_HOME_01).", "danger")
        return redirect(url_for("admin.datasets"))

    try:
        interval_minutes = max(1, int(interval_raw))
    except ValueError:
        interval_minutes = 15

    if value_unit not in ("kwh", "kw"):
        value_unit = "kwh"

    try:
        result = import_custom_csv(
            uploaded.stream,
            client_code=client_code,
            display_name=display_name or f"Imported Meter {client_code}",
            value_unit=value_unit,
            interval_minutes=interval_minutes,
        )
        c = result["client"]
        flash(
            f"Imported '{c.display_name}' ({c.client_code}): "
            f"{result['rows_imported']:,} rows aggregated into {c.record_days} days "
            f"({c.total_kwh:,.1f} kWh total).",
            "success",
        )
    except Exception as exc:
        db.session.rollback()
        flash(f"CSV import failed: {exc}", "danger")

    return redirect(url_for("admin.datasets"))


@admin_bp.route("/datasets/<int:client_id>/delete", methods=["POST"])
@admin_required
def delete_dataset_client(client_id: int):
    client = DatasetClient.query.get_or_404(client_id)
    name = client.display_name
    db.session.delete(client)
    db.session.commit()
    flash(f"Removed dataset client '{name}' and its aggregated records.", "info")
    return redirect(url_for("admin.datasets"))
