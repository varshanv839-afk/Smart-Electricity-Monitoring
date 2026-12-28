"""
AI Smart Electricity Meter Photo Scanner Blueprint.

Provides:
- User scanner page: upload/camera capture, preprocessing, real OCR extraction
- User verification & confirmation step (never saves without explicit confirmation)
- Protected private image serving (strict ownership check: owner or admin only)
- Admin review, correction with audit log, and OCR error/confidence monitoring
"""

import json
import os
import uuid
from datetime import date, datetime, timezone

from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    send_from_directory,
    url_for,
)
from PIL import Image
from werkzeug.utils import secure_filename

from models import (
    AdminActivityLog,
    Bill,
    MeterReading,
    MeterScan,
    db,
)
from utils.auth_helpers import admin_required, get_current_user, login_required
from utils.billing import (
    calculate_bill,
    default_due_date,
    generate_bill_number,
    get_active_slabs,
    is_opening_reading,
    month_name,
)
from utils.insights import evaluate_and_create_alerts
from utils.meter_ocr import (
    extract_meter_reading,
    get_ocr_capabilities,
    validate_against_previous_reading,
    validate_meter_image,
)

scanner_bp = Blueprint("scanner", __name__)


def _allowed_extension(filename: str) -> str | None:
    if "." not in filename:
        return None
    ext = filename.rsplit(".", 1)[1].lower().strip()
    if ext in current_app.config["ALLOWED_IMAGE_EXTENSIONS"]:
        return ext
    return None


def _ensure_upload_dir() -> str:
    folder = current_app.config["METER_UPLOAD_FOLDER"]
    os.makedirs(folder, exist_ok=True)
    return folder


def _get_latest_confirmed_reading(user_id: int):
    return (
        MeterReading.query.filter_by(user_id=user_id)
        .order_by(MeterReading.billing_year.desc(), MeterReading.billing_month.desc())
        .first()
    )


# ==========================================================================
# Protected Image Serving (Strict Ownership Check)
# ==========================================================================


@scanner_bp.route("/scanner/image/<int:scan_id>")
def serve_scan_image(scan_id: int):
    user = get_current_user()
    if not user:
        abort(403)
    scan = MeterScan.query.get_or_404(scan_id)
    if scan.user_id != user.id and not user.is_admin:
        abort(403)
    variant = request.args.get("type", "original")
    filename = (
        scan.processed_filename
        if (variant == "processed" and scan.processed_filename)
        else scan.image_filename
    )
    if not filename or "/" in filename or "\\" in filename:
        abort(404)
    folder = _ensure_upload_dir()
    full_path = os.path.join(folder, filename)
    if not os.path.isfile(full_path):
        abort(404)
    return send_from_directory(folder, filename)


# ==========================================================================
# User Meter Photo Scanner Routes
# ==========================================================================


@scanner_bp.route("/user/scanner", methods=["GET"])
@login_required
def scanner():
    user = get_current_user()
    caps = get_ocr_capabilities()
    scans = (
        MeterScan.query.filter_by(user_id=user.id)
        .order_by(MeterScan.created_at.desc())
        .limit(20)
        .all()
    )
    active_scan = None
    active_id = request.args.get("scan_id", type=int)
    if active_id:
        active_scan = MeterScan.query.filter_by(id=active_id, user_id=user.id).first()

    prev_reading = _get_latest_confirmed_reading(user.id)
    prev_val = prev_reading.current_reading if prev_reading else None
    accuracy_check = (
        validate_against_previous_reading(active_scan.extracted_reading, prev_val)
        if active_scan
        else None
    )
    today = date.today()
    return render_template(
        "user/scanner.html",
        user=user,
        caps=caps,
        scans=scans,
        active_scan=active_scan,
        accuracy_check=accuracy_check,
        prev_reading=prev_reading,
        suggested_prev=prev_reading.current_reading if prev_reading else 0.0,
        default_year=today.year,
        default_month=today.month,
        default_date=today.isoformat(),
        slabs=get_active_slabs(),
    )


@scanner_bp.route("/user/scanner/upload", methods=["POST"])
@login_required
def upload_and_scan():
    user = get_current_user()
    file_obj = request.files.get("meter_photo")
    if not file_obj or not file_obj.filename:
        flash("Please select or capture a meter photo (JPG, JPEG, PNG, or WEBP).", "danger")
        return redirect(url_for("scanner.scanner"))

    orig_name = secure_filename(file_obj.filename)
    ext = _allowed_extension(orig_name)
    if not ext:
        # Allow mobile camera blobs that sometimes lack an extension by inspecting actual content later
        content_type = (file_obj.content_type or "").lower()
        ct_map = {
            "image/jpeg": "jpg",
            "image/jpg": "jpg",
            "image/png": "png",
            "image/webp": "webp",
        }
        ext = ct_map.get(content_type)
        if not ext:
            flash("Invalid file format. Supported formats: JPG, JPEG, PNG, and WEBP.", "danger")
            return redirect(url_for("scanner.scanner"))
        if not orig_name:
            orig_name = f"camera_capture.{ext}"

    # Measure size safely
    file_obj.seek(0, os.SEEK_END)
    size_bytes = file_obj.tell()
    file_obj.seek(0)
    max_bytes = current_app.config["MAX_CONTENT_LENGTH"]
    if size_bytes == 0:
        flash("Uploaded file is empty.", "danger")
        return redirect(url_for("scanner.scanner"))
    if size_bytes > max_bytes:
        flash(
            f"Image exceeds the maximum allowed size ({max_bytes // (1024 * 1024)} MB).",
            "danger",
        )
        return redirect(url_for("scanner.scanner"))

    folder = _ensure_upload_dir()
    token = uuid.uuid4().hex
    saved_name = f"scan_{user.id}_{token}.{ext}"
    processed_name = f"proc_{user.id}_{token}.png"
    saved_path = os.path.join(folder, saved_name)
    processed_path = os.path.join(folder, processed_name)

    file_obj.save(saved_path)

    # Verify the uploaded file is genuinely a valid image (security check)
    try:
        with Image.open(saved_path) as img:
            img.verify()
    except Exception:
        if os.path.exists(saved_path):
            os.remove(saved_path)
        flash("Security check failed: uploaded file is not a valid image.", "danger")
        return redirect(url_for("scanner.scanner"))

    # Validate that the photo actually depicts an electricity meter display
    # (rejects screenshots, documents, landscapes, portraits, blank/unrelated photos)
    validation = validate_meter_image(saved_path, original_filename=orig_name)
    if not validation["is_valid"]:
        if os.path.exists(saved_path):
            os.remove(saved_path)
        flash(
            f"Invalid meter photo rejected: {validation['reason']}",
            "danger",
        )
        return redirect(url_for("scanner.scanner"))

    # Run real OpenCV preprocessing + OCR (never fabricates readings!)
    ocr_res = extract_meter_reading(
        saved_path,
        processed_path,
        low_conf_threshold=current_app.config["OCR_LOW_CONFIDENCE_THRESHOLD"],
        blur_threshold=current_app.config["BLUR_VARIANCE_THRESHOLD"],
    )

    flag_reasons = []
    if ocr_res["is_blurry"]:
        flag_reasons.append(
            f"Image appears blurry (sharpness {ocr_res['sharpness_score']:.1f})"
        )
    if ocr_res["ocr_status"] == "low_confidence":
        flag_reasons.append(
            f"Low OCR confidence ({ocr_res['ocr_confidence']:.1f}%)"
        )
    elif ocr_res["ocr_status"] in ("unreadable", "error", "engine_unavailable"):
        flag_reasons.append(f"OCR status: {ocr_res['ocr_status']}")

    scan = MeterScan(
        user_id=user.id,
        image_filename=saved_name,
        processed_filename=processed_name if os.path.isfile(processed_path) else None,
        original_filename=orig_name[:200],
        file_size_bytes=size_bytes,
        ocr_engine=ocr_res["ocr_engine"],
        ocr_raw_text=ocr_res["ocr_raw_text"],
        extracted_reading=ocr_res["extracted_reading"],
        ocr_confidence=ocr_res["ocr_confidence"],
        sharpness_score=ocr_res["sharpness_score"],
        is_blurry=ocr_res["is_blurry"],
        ocr_status=ocr_res["ocr_status"],
        ocr_error=ocr_res["ocr_error"],
        status="pending_verification",
        flag_reason="; ".join(flag_reasons) if flag_reasons else None,
    )
    db.session.add(scan)
    db.session.commit()

    if ocr_res["ocr_status"] == "success":
        flash(
            f"OCR extracted reading {ocr_res['extracted_reading']:.2f} kWh "
            f"(confidence {ocr_res['ocr_confidence']:.1f}%). Please verify and confirm below before saving.",
            "success",
        )
    elif ocr_res["ocr_status"] == "low_confidence":
        flash(
            f"Low OCR confidence ({ocr_res['ocr_confidence']:.1f}%). "
            "Please carefully verify or manually correct the extracted reading before confirming.",
            "warning",
        )
    else:
        flash(
            ocr_res["ocr_error"]
            or "Could not automatically read the meter. Please enter the reading manually below.",
            "warning",
        )

    return redirect(url_for("scanner.scanner", scan_id=scan.id))


@scanner_bp.route("/user/scanner/<int:scan_id>/confirm", methods=["POST"])
@login_required
def confirm_scan(scan_id: int):
    user = get_current_user()
    scan = MeterScan.query.filter_by(id=scan_id, user_id=user.id).first_or_404()

    if scan.reading_id is not None and scan.status in ("confirmed", "corrected"):
        flash("This scanned meter photo has already been confirmed and saved.", "info")
        return redirect(url_for("scanner.scanner"))

    reading_val_raw = request.form.get("confirmed_reading", "").strip()
    prev_val_raw = request.form.get("previous_reading", "").strip()
    reading_date_raw = request.form.get("reading_date", "").strip()
    billing_year_raw = request.form.get("billing_year", "").strip()
    billing_month_raw = request.form.get("billing_month", "").strip()
    is_rollover = request.form.get("is_rollover") == "on"
    rollover_max_raw = request.form.get("rollover_max", "99999").strip()
    notes = request.form.get("notes", "").strip()

    prev_record = _get_latest_confirmed_reading(user.id)
    is_initial_reading = prev_record is None

    errors = []
    try:
        confirmed_val = float(reading_val_raw)
        if confirmed_val < 0 or confirmed_val != confirmed_val:  # reject negative & NaN
            errors.append("Confirmed meter reading cannot be negative.")
    except ValueError:
        errors.append("Please enter a valid numeric meter reading.")
        confirmed_val = 0.0

    if is_initial_reading:
        # For a brand-new user with no prior reading, the confirmed OCR value IS the opening reading.
        previous_val = confirmed_val
    else:
        try:
            previous_val = float(prev_val_raw)
            if previous_val < 0 or previous_val != previous_val:
                errors.append("Previous meter reading cannot be negative.")
        except ValueError:
            errors.append("Previous reading must be a valid number.")
            previous_val = 0.0

    try:
        reading_date = datetime.strptime(reading_date_raw, "%Y-%m-%d").date()
        if reading_date > date.today():
            errors.append("Reading date cannot be in the future.")
    except ValueError:
        errors.append("Please select a valid reading date.")
        reading_date = date.today()

    try:
        billing_year = int(billing_year_raw)
        billing_month = int(billing_month_raw)
        if not (2000 <= billing_year <= 2100) or not (1 <= billing_month <= 12):
            raise ValueError()
    except ValueError:
        errors.append("Invalid billing month or year.")
        billing_year, billing_month = reading_date.year, reading_date.month

    dup = None
    if not errors:
        dup = MeterReading.query.filter_by(
            user_id=user.id,
            billing_year=billing_year,
            billing_month=billing_month,
        ).first()

        if dup:
            if not is_opening_reading(dup):
                errors.append(
                    f"A billable reading already exists for {month_name(billing_month)} {billing_year}. "
                    "Duplicate bills are not allowed."
                )
            else:
                # Always anchor same-month subsequent reading to the stored opening reading
                previous_val = float(dup.previous_reading)

    if not errors and not is_initial_reading and confirmed_val < previous_val and not is_rollover:
        errors.append(
            "Current reading is lower than the previous reading (negative consumption). "
            "If your meter was replaced or rolled over, check 'Authorized Meter Reset / Rollover'."
        )

    if errors:
        for err in errors:
            flash(err, "danger")
        return redirect(url_for("scanner.scanner", scan_id=scan.id))

    was_corrected = (
        scan.extracted_reading is None
        or abs(confirmed_val - float(scan.extracted_reading)) > 0.001
    )

    # ---- CASE 1: Initial / Opening Meter Reading (no bill, no alert) ----
    if is_initial_reading:
        note_parts = ["Initial Opening Meter Reading (Meter Photo Scanner)"]
        if notes:
            note_parts.append(notes)

        new_reading = MeterReading(
            user_id=user.id,
            billing_year=billing_year,
            billing_month=billing_month,
            reading_date=reading_date,
            previous_reading=confirmed_val,
            current_reading=confirmed_val,
            units_consumed=0.0,
            notes=" | ".join(note_parts)[:250],
        )
        db.session.add(new_reading)
        db.session.flush()

        scan.reading_id = new_reading.id
        scan.confirmed_reading = confirmed_val
        scan.was_manually_corrected = was_corrected
        scan.is_rollover = False

        reasons = [scan.flag_reason] if scan.flag_reason else []
        if was_corrected and scan.extracted_reading is not None:
            reasons.append(
                f"User corrected OCR {scan.extracted_reading:.2f} -> {confirmed_val:.2f}"
            )
        scan.flag_reason = "; ".join(reasons)[:250] if reasons else None
        scan.status = (
            "flagged"
            if (scan.is_blurry or scan.ocr_status == "low_confidence")
            else "confirmed"
        )
        db.session.commit()

        flash(
            "Initial meter reading saved successfully. Upload your next meter reading to calculate electricity consumption.",
            "success",
        )
        return redirect(url_for("user.readings"))

    # ---- CASE 2: Subsequent Meter Reading (calculate units, bill & alerts) ----
    if confirmed_val < previous_val and is_rollover:
        try:
            rmax = float(rollover_max_raw)
            if rmax < previous_val:
                rmax = previous_val
        except ValueError:
            rmax = 99999.0
        units_consumed = round((rmax - previous_val) + confirmed_val, 2)
    else:
        units_consumed = round(confirmed_val - previous_val, 2)

    is_unusually_high = units_consumed > 5000.0

    note_parts = ["Verified via Meter Photo Scanner"]
    if is_rollover:
        note_parts.append("Authorized Meter Reset/Rollover")
    if notes:
        note_parts.append(notes)

    if dup is not None:
        # Update the existing opening reading instead of inserting a duplicate.
        new_reading = dup
        new_reading.reading_date = reading_date
        new_reading.previous_reading = previous_val
        new_reading.current_reading = confirmed_val
        new_reading.units_consumed = units_consumed
        new_reading.notes = " | ".join(note_parts)[:250]
    else:
        new_reading = MeterReading(
            user_id=user.id,
            billing_year=billing_year,
            billing_month=billing_month,
            reading_date=reading_date,
            previous_reading=previous_val,
            current_reading=confirmed_val,
            units_consumed=units_consumed,
            notes=" | ".join(note_parts)[:250],
        )
        db.session.add(new_reading)

    db.session.flush()

    slabs = get_active_slabs()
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

    # Update scan record & flag if rollover, unusually high, blurry or low-confidence
    scan.reading_id = new_reading.id
    scan.confirmed_reading = confirmed_val
    scan.was_manually_corrected = was_corrected
    scan.is_rollover = is_rollover

    reasons = [scan.flag_reason] if scan.flag_reason else []
    if is_rollover:
        reasons.append("Authorized meter reset/rollover — admin review recommended")
    if is_unusually_high:
        reasons.append(f"Unusually high consumption ({units_consumed:.2f} kWh) — admin review recommended")
    if was_corrected and scan.extracted_reading is not None:
        reasons.append(
            f"User corrected OCR {scan.extracted_reading:.2f} -> {confirmed_val:.2f}"
        )
    scan.flag_reason = "; ".join(reasons)[:250] if reasons else None
    scan.status = (
        "flagged"
        if (is_rollover or is_unusually_high or scan.is_blurry or scan.ocr_status == "low_confidence")
        else "confirmed"
    )

    db.session.commit()
    evaluate_and_create_alerts(user, new_reading, new_bill)

    if is_unusually_high:
        flash(
            f"Warning: unusually high consumption ({units_consumed:.2f} kWh) detected and flagged for admin review.",
            "warning",
        )
    flash(
        f"Reading confirmed for {new_reading.period_label}! "
        f"Consumed: {units_consumed:.2f} kWh — Estimated Indian Tariff Bill: ₹{new_bill.total_amount:.2f}.",
        "success",
    )
    return redirect(url_for("user.bill_detail", bill_id=new_bill.id))


@scanner_bp.route("/user/scanner/<int:scan_id>/delete", methods=["POST"])
@login_required
def delete_scan(scan_id: int):
    user = get_current_user()
    scan = MeterScan.query.filter_by(id=scan_id, user_id=user.id).first_or_404()
    folder = _ensure_upload_dir()
    for fname in (scan.image_filename, scan.processed_filename):
        if fname:
            p = os.path.join(folder, fname)
            if os.path.isfile(p):
                os.remove(p)
    db.session.delete(scan)
    db.session.commit()
    flash("Scanned photo record deleted.", "info")
    return redirect(url_for("scanner.scanner"))


# ==========================================================================
# Admin Review, Audit Log & OCR Monitoring
# ==========================================================================


@scanner_bp.route("/admin/scans")
@admin_required
def admin_scans():
    status_filter = request.args.get("status", "").strip()
    query = MeterScan.query
    if status_filter:
        query = query.filter_by(status=status_filter)
    scans = query.order_by(MeterScan.created_at.desc()).all()

    total_scans = MeterScan.query.count()
    flagged_count = MeterScan.query.filter_by(status="flagged").count()
    ocr_error_count = MeterScan.query.filter(
        MeterScan.ocr_status.in_(["error", "unreadable", "engine_unavailable"])
    ).count()
    conf_vals = [
        s.ocr_confidence for s in MeterScan.query.all() if s.ocr_confidence is not None
    ]
    avg_conf = round(sum(conf_vals) / len(conf_vals), 1) if conf_vals else None

    audit_logs = (
        AdminActivityLog.query.filter(AdminActivityLog.action.like("meter_scan%"))
        .order_by(AdminActivityLog.created_at.desc())
        .limit(20)
        .all()
    )

    return render_template(
        "admin/scans.html",
        scans=scans,
        status_filter=status_filter,
        total_scans=total_scans,
        flagged_count=flagged_count,
        ocr_error_count=ocr_error_count,
        avg_conf=avg_conf,
        caps=get_ocr_capabilities(),
        audit_logs=audit_logs,
    )


@scanner_bp.route("/admin/scans/<int:scan_id>/review", methods=["POST"])
@admin_required
def admin_review_scan(scan_id: int):
    admin = get_current_user()
    scan = MeterScan.query.get_or_404(scan_id)
    action = request.form.get("action", "approve").strip()
    admin_note = request.form.get("admin_note", "").strip()
    corrected_raw = request.form.get("corrected_reading", "").strip()

    old_val = scan.confirmed_reading
    if action == "correct":
        try:
            new_val = float(corrected_raw)
            if new_val < 0:
                raise ValueError()
        except ValueError:
            flash("Please enter a valid non-negative corrected reading.", "danger")
            return redirect(url_for("scanner.admin_scans"))

        scan.confirmed_reading = new_val
        scan.status = "corrected"
        scan.was_manually_corrected = True
        if scan.reading:
            r = scan.reading
            prev_units = float(r.units_consumed)
            prev_curr = float(old_val if old_val is not None else r.current_reading)
            r.current_reading = new_val
            if scan.is_rollover and new_val < r.previous_reading:
                # Preserve the original rollover register ceiling without altering DB schema
                if prev_curr < r.previous_reading and prev_units > 0:
                    rmax = prev_units + r.previous_reading - prev_curr
                else:
                    rmax = max(99999.0, float(r.previous_reading))
                r.units_consumed = round((rmax - r.previous_reading) + new_val, 2)
            else:
                r.units_consumed = round(max(0.0, new_val - r.previous_reading), 2)
            calc = calculate_bill(r.units_consumed)
            if r.bill:
                r.bill.units_consumed = calc["units_consumed"]
                r.bill.energy_charge = calc["energy_charge"]
                r.bill.fixed_charge = calc["fixed_charge"]
                r.bill.tax_amount = calc["tax_amount"]
                r.bill.total_amount = calc["total_amount"]
                r.bill.slab_breakdown_json = calc["breakdown_json"]
        details = f"Corrected confirmed reading from {old_val} to {new_val}. Note: {admin_note}"
        log_action = "meter_scan_corrected"
    elif action == "reject":
        scan.status = "rejected"
        details = f"Rejected scan #{scan.id}. Note: {admin_note}"
        log_action = "meter_scan_rejected"
    else:
        scan.status = "confirmed"
        details = f"Approved scan #{scan.id}. Note: {admin_note}"
        log_action = "meter_scan_approved"

    scan.admin_note = admin_note or None
    scan.reviewed_by = admin.id
    scan.reviewed_at = datetime.now(timezone.utc).replace(tzinfo=None)

    db.session.add(
        AdminActivityLog(
            admin_id=admin.id,
            admin_email=admin.email,
            action=log_action,
            target=f"MeterScan #{scan.id} (user {scan.user_id})",
            details=details,
        )
    )
    db.session.commit()
    flash(f"Scan #{scan.id} updated ({scan.status}) and recorded in audit log.", "success")
    return redirect(url_for("scanner.admin_scans"))
