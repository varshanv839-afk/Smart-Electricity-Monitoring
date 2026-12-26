from datetime import datetime, timezone

from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import check_password_hash, generate_password_hash

db = SQLAlchemy()


def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class User(db.Model):
    __tablename__ = "users"

    id = db.Column(db.Integer, primary_key=True)
    full_name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(150), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(256), nullable=False)
    role = db.Column(db.String(20), nullable=False, default="user")  # 'user' or 'admin'
    meter_number = db.Column(db.String(40), unique=True, nullable=True, index=True)
    phone = db.Column(db.String(20), nullable=True)
    address = db.Column(db.Text, nullable=True)
    monthly_budget_units = db.Column(db.Float, nullable=False, default=300.0)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)



# ==========================================================================
# AI Smart Electricity Meter Photo Scanner Model
# ==========================================================================


class MeterScan(db.Model):
    """Stores meter photo upload metadata, real OCR output, verification & audit state."""

    __tablename__ = "meter_scans"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer, db.ForeignKey("users.id"), nullable=False, index=True
    )
    reading_id = db.Column(
        db.Integer, db.ForeignKey("meter_readings.id"), nullable=True, index=True
    )
    # Safe UUID-based filenames stored inside instance/meter_uploads/ (non-public)
    image_filename = db.Column(db.String(120), nullable=False)
    processed_filename = db.Column(db.String(120), nullable=True)
    original_filename = db.Column(db.String(200), nullable=True)
    file_size_bytes = db.Column(db.Integer, nullable=False, default=0)

    # OCR extraction output (never fabricated)
    ocr_engine = db.Column(db.String(60), nullable=True)
    ocr_raw_text = db.Column(db.Text, nullable=True)
    extracted_reading = db.Column(db.Float, nullable=True)
    confirmed_reading = db.Column(db.Float, nullable=True)
    ocr_confidence = db.Column(db.Float, nullable=True)  # 0..100 when engine provides it
    sharpness_score = db.Column(db.Float, nullable=True)  # Laplacian variance
    is_blurry = db.Column(db.Boolean, nullable=False, default=False)
    ocr_status = db.Column(
        db.String(30), nullable=False, default="pending"
    )  # success, low_confidence, unreadable, engine_unavailable, error
    ocr_error = db.Column(db.Text, nullable=True)

    # Verification & Admin Review flags
    status = db.Column(
        db.String(30), nullable=False, default="pending_verification"
    )  # pending_verification, confirmed, flagged, corrected, rejected
    was_manually_corrected = db.Column(db.Boolean, nullable=False, default=False)
    is_rollover = db.Column(db.Boolean, nullable=False, default=False)
    flag_reason = db.Column(db.String(250), nullable=True)
    admin_note = db.Column(db.Text, nullable=True)
    reviewed_by = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    reviewed_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    user = db.relationship("User", foreign_keys=[user_id], backref="meter_scans")
    reviewer = db.relationship("User", foreign_keys=[reviewed_by])
    reading = db.relationship("MeterReading", backref="scans")

    def __repr__(self) -> str:
        return f"<MeterScan #{self.id} user={self.user_id} status={self.status} ocr={self.ocr_status}>"

    readings = db.relationship(
        "MeterReading",
        backref="user",
        lazy=True,
        cascade="all, delete-orphan",
        order_by="desc(MeterReading.billing_year), desc(MeterReading.billing_month)",
    )
    bills = db.relationship(
        "Bill",
        backref="user",
        lazy=True,
        cascade="all, delete-orphan",
        order_by="desc(Bill.billing_year), desc(Bill.billing_month)",
    )
    targeted_notifications = db.relationship(
        "Notification",
        foreign_keys="Notification.target_user_id",
        backref="target_user",
        lazy=True,
        cascade="all, delete-orphan",
    )
    notification_reads = db.relationship(
        "NotificationRead",
        backref="user",
        lazy=True,
        cascade="all, delete-orphan",
    )

    def set_password(self, password: str) -> None:
        self.password_hash = generate_password_hash(password)

    def check_password(self, password: str) -> bool:
        return check_password_hash(self.password_hash, password)

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"

    def __repr__(self) -> str:
        return f"<User {self.email} ({self.role})>"


class TariffSlab(db.Model):
    __tablename__ = "tariff_slabs"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(80), nullable=False)
    min_units = db.Column(db.Float, nullable=False)
    max_units = db.Column(db.Float, nullable=True)  # None means infinity (no upper cap)
    rate_per_unit = db.Column(db.Float, nullable=False)
    fixed_charge = db.Column(db.Float, nullable=False, default=0.0)
    description = db.Column(db.String(200), nullable=True)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)



# ==========================================================================
# AI Smart Electricity Meter Photo Scanner Model
# ==========================================================================


class MeterScan(db.Model):
    """Stores meter photo upload metadata, real OCR output, verification & audit state."""

    __tablename__ = "meter_scans"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer, db.ForeignKey("users.id"), nullable=False, index=True
    )
    reading_id = db.Column(
        db.Integer, db.ForeignKey("meter_readings.id"), nullable=True, index=True
    )
    # Safe UUID-based filenames stored inside instance/meter_uploads/ (non-public)
    image_filename = db.Column(db.String(120), nullable=False)
    processed_filename = db.Column(db.String(120), nullable=True)
    original_filename = db.Column(db.String(200), nullable=True)
    file_size_bytes = db.Column(db.Integer, nullable=False, default=0)

    # OCR extraction output (never fabricated)
    ocr_engine = db.Column(db.String(60), nullable=True)
    ocr_raw_text = db.Column(db.Text, nullable=True)
    extracted_reading = db.Column(db.Float, nullable=True)
    confirmed_reading = db.Column(db.Float, nullable=True)
    ocr_confidence = db.Column(db.Float, nullable=True)  # 0..100 when engine provides it
    sharpness_score = db.Column(db.Float, nullable=True)  # Laplacian variance
    is_blurry = db.Column(db.Boolean, nullable=False, default=False)
    ocr_status = db.Column(
        db.String(30), nullable=False, default="pending"
    )  # success, low_confidence, unreadable, engine_unavailable, error
    ocr_error = db.Column(db.Text, nullable=True)

    # Verification & Admin Review flags
    status = db.Column(
        db.String(30), nullable=False, default="pending_verification"
    )  # pending_verification, confirmed, flagged, corrected, rejected
    was_manually_corrected = db.Column(db.Boolean, nullable=False, default=False)
    is_rollover = db.Column(db.Boolean, nullable=False, default=False)
    flag_reason = db.Column(db.String(250), nullable=True)
    admin_note = db.Column(db.Text, nullable=True)
    reviewed_by = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    reviewed_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    user = db.relationship("User", foreign_keys=[user_id], backref="meter_scans")
    reviewer = db.relationship("User", foreign_keys=[reviewed_by])
    reading = db.relationship("MeterReading", backref="scans")

    def __repr__(self) -> str:
        return f"<MeterScan #{self.id} user={self.user_id} status={self.status} ocr={self.ocr_status}>"
    updated_at = db.Column(
        db.DateTime, nullable=False, default=utcnow, onupdate=utcnow
    )

    @property
    def range_label(self) -> str:
        low = int(self.min_units) if self.min_units.is_integer() else self.min_units
        if self.max_units is None:
            return f"Above {low} units"
        high = int(self.max_units) if self.max_units.is_integer() else self.max_units
        return f"{low} – {high} units"

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "min_units": self.min_units,
            "max_units": self.max_units,
            "rate_per_unit": self.rate_per_unit,
            "fixed_charge": self.fixed_charge,
            "description": self.description or "",
            "is_active": self.is_active,
            "range_label": self.range_label,
        }

    def __repr__(self) -> str:
        return f"<TariffSlab {self.name}: {self.range_label} @ {self.rate_per_unit}>"


class MeterReading(db.Model):
    __tablename__ = "meter_readings"
    __table_args__ = (
        db.UniqueConstraint(
            "user_id",
            "billing_year",
            "billing_month",
            name="uq_user_billing_period",
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    billing_year = db.Column(db.Integer, nullable=False)
    billing_month = db.Column(db.Integer, nullable=False)
    reading_date = db.Column(db.Date, nullable=False)
    previous_reading = db.Column(db.Float, nullable=False)
    current_reading = db.Column(db.Float, nullable=False)
    units_consumed = db.Column(db.Float, nullable=False)
    notes = db.Column(db.String(250), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)



# ==========================================================================
# AI Smart Electricity Meter Photo Scanner Model
# ==========================================================================


class MeterScan(db.Model):
    """Stores meter photo upload metadata, real OCR output, verification & audit state."""

    __tablename__ = "meter_scans"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer, db.ForeignKey("users.id"), nullable=False, index=True
    )
    reading_id = db.Column(
        db.Integer, db.ForeignKey("meter_readings.id"), nullable=True, index=True
    )
    # Safe UUID-based filenames stored inside instance/meter_uploads/ (non-public)
    image_filename = db.Column(db.String(120), nullable=False)
    processed_filename = db.Column(db.String(120), nullable=True)
    original_filename = db.Column(db.String(200), nullable=True)
    file_size_bytes = db.Column(db.Integer, nullable=False, default=0)

    # OCR extraction output (never fabricated)
    ocr_engine = db.Column(db.String(60), nullable=True)
    ocr_raw_text = db.Column(db.Text, nullable=True)
    extracted_reading = db.Column(db.Float, nullable=True)
    confirmed_reading = db.Column(db.Float, nullable=True)
    ocr_confidence = db.Column(db.Float, nullable=True)  # 0..100 when engine provides it
    sharpness_score = db.Column(db.Float, nullable=True)  # Laplacian variance
    is_blurry = db.Column(db.Boolean, nullable=False, default=False)
    ocr_status = db.Column(
        db.String(30), nullable=False, default="pending"
    )  # success, low_confidence, unreadable, engine_unavailable, error
    ocr_error = db.Column(db.Text, nullable=True)

    # Verification & Admin Review flags
    status = db.Column(
        db.String(30), nullable=False, default="pending_verification"
    )  # pending_verification, confirmed, flagged, corrected, rejected
    was_manually_corrected = db.Column(db.Boolean, nullable=False, default=False)
    is_rollover = db.Column(db.Boolean, nullable=False, default=False)
    flag_reason = db.Column(db.String(250), nullable=True)
    admin_note = db.Column(db.Text, nullable=True)
    reviewed_by = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    reviewed_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    user = db.relationship("User", foreign_keys=[user_id], backref="meter_scans")
    reviewer = db.relationship("User", foreign_keys=[reviewed_by])
    reading = db.relationship("MeterReading", backref="scans")

    def __repr__(self) -> str:
        return f"<MeterScan #{self.id} user={self.user_id} status={self.status} ocr={self.ocr_status}>"

    bill = db.relationship(
        "Bill",
        backref="reading",
        uselist=False,
        cascade="all, delete-orphan",
    )

    @property
    def period_label(self) -> str:
        return datetime(self.billing_year, self.billing_month, 1).strftime("%B %Y")

    @property
    def short_period_label(self) -> str:
        return datetime(self.billing_year, self.billing_month, 1).strftime("%b %Y")

    def __repr__(self) -> str:
        return f"<MeterReading user={self.user_id} {self.billing_year}-{self.billing_month:02d} {self.units_consumed}kWh>"


class Bill(db.Model):
    __tablename__ = "bills"

    id = db.Column(db.Integer, primary_key=True)
    bill_number = db.Column(db.String(40), unique=True, nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    reading_id = db.Column(
        db.Integer,
        db.ForeignKey("meter_readings.id"),
        unique=True,
        nullable=False,
    )
    billing_year = db.Column(db.Integer, nullable=False)
    billing_month = db.Column(db.Integer, nullable=False)
    units_consumed = db.Column(db.Float, nullable=False)
    energy_charge = db.Column(db.Float, nullable=False)
    fixed_charge = db.Column(db.Float, nullable=False, default=0.0)
    tax_amount = db.Column(db.Float, nullable=False, default=0.0)
    total_amount = db.Column(db.Float, nullable=False)
    slab_breakdown_json = db.Column(db.Text, nullable=False, default="[]")
    status = db.Column(db.String(20), nullable=False, default="Unpaid")  # 'Unpaid', 'Paid'
    due_date = db.Column(db.Date, nullable=False)
    generated_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    paid_at = db.Column(db.DateTime, nullable=True)

    @property
    def period_label(self) -> str:
        return datetime(self.billing_year, self.billing_month, 1).strftime("%B %Y")

    @property
    def short_period_label(self) -> str:
        return datetime(self.billing_year, self.billing_month, 1).strftime("%b %Y")

    def __repr__(self) -> str:
        return f"<Bill {self.bill_number} ₹{self.total_amount:.2f} ({self.status})>"


class Notification(db.Model):
    __tablename__ = "notifications"

    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(140), nullable=False)
    message = db.Column(db.Text, nullable=False)
    category = db.Column(
        db.String(20), nullable=False, default="info"
    )  # 'info', 'warning', 'alert', 'tip', 'billing'
    target_user_id = db.Column(
        db.Integer, db.ForeignKey("users.id"), nullable=True, index=True
    )  # NULL => broadcast to all users
    created_by = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    is_system = db.Column(db.Boolean, nullable=False, default=False)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)



# ==========================================================================
# AI Smart Electricity Meter Photo Scanner Model
# ==========================================================================


class MeterScan(db.Model):
    """Stores meter photo upload metadata, real OCR output, verification & audit state."""

    __tablename__ = "meter_scans"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer, db.ForeignKey("users.id"), nullable=False, index=True
    )
    reading_id = db.Column(
        db.Integer, db.ForeignKey("meter_readings.id"), nullable=True, index=True
    )
    # Safe UUID-based filenames stored inside instance/meter_uploads/ (non-public)
    image_filename = db.Column(db.String(120), nullable=False)
    processed_filename = db.Column(db.String(120), nullable=True)
    original_filename = db.Column(db.String(200), nullable=True)
    file_size_bytes = db.Column(db.Integer, nullable=False, default=0)

    # OCR extraction output (never fabricated)
    ocr_engine = db.Column(db.String(60), nullable=True)
    ocr_raw_text = db.Column(db.Text, nullable=True)
    extracted_reading = db.Column(db.Float, nullable=True)
    confirmed_reading = db.Column(db.Float, nullable=True)
    ocr_confidence = db.Column(db.Float, nullable=True)  # 0..100 when engine provides it
    sharpness_score = db.Column(db.Float, nullable=True)  # Laplacian variance
    is_blurry = db.Column(db.Boolean, nullable=False, default=False)
    ocr_status = db.Column(
        db.String(30), nullable=False, default="pending"
    )  # success, low_confidence, unreadable, engine_unavailable, error
    ocr_error = db.Column(db.Text, nullable=True)

    # Verification & Admin Review flags
    status = db.Column(
        db.String(30), nullable=False, default="pending_verification"
    )  # pending_verification, confirmed, flagged, corrected, rejected
    was_manually_corrected = db.Column(db.Boolean, nullable=False, default=False)
    is_rollover = db.Column(db.Boolean, nullable=False, default=False)
    flag_reason = db.Column(db.String(250), nullable=True)
    admin_note = db.Column(db.Text, nullable=True)
    reviewed_by = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    reviewed_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    user = db.relationship("User", foreign_keys=[user_id], backref="meter_scans")
    reviewer = db.relationship("User", foreign_keys=[reviewed_by])
    reading = db.relationship("MeterReading", backref="scans")

    def __repr__(self) -> str:
        return f"<MeterScan #{self.id} user={self.user_id} status={self.status} ocr={self.ocr_status}>"

    creator = db.relationship("User", foreign_keys=[created_by])
    reads = db.relationship(
        "NotificationRead",
        backref="notification",
        lazy=True,
        cascade="all, delete-orphan",
    )

    def __repr__(self) -> str:
        return f"<Notification {self.title} ({self.category})>"


class NotificationRead(db.Model):
    __tablename__ = "notification_reads"
    __table_args__ = (
        db.UniqueConstraint(
            "notification_id", "user_id", name="uq_notification_user_read"
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    notification_id = db.Column(
        db.Integer, db.ForeignKey("notifications.id"), nullable=False, index=True
    )
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    read_at = db.Column(db.DateTime, nullable=False, default=utcnow)


# ==========================================================================
# Real Historical Dataset Models (UCI ElectricityLoadDiagrams2011-2014 / CSV)
# ==========================================================================


class DatasetClient(db.Model):
    """Represents a real meter/client imported from UCI dataset or CSV upload."""

    __tablename__ = "dataset_clients"

    id = db.Column(db.Integer, primary_key=True)
    client_code = db.Column(db.String(60), unique=True, nullable=False, index=True)
    display_name = db.Column(db.String(120), nullable=False)
    source = db.Column(db.String(40), nullable=False, default="UCI_LD2011_2014")
    interval_minutes = db.Column(db.Integer, nullable=False, default=15)
    start_date = db.Column(db.Date, nullable=True)
    end_date = db.Column(db.Date, nullable=True)
    total_kwh = db.Column(db.Float, nullable=False, default=0.0)
    avg_daily_kwh = db.Column(db.Float, nullable=False, default=0.0)
    avg_monthly_kwh = db.Column(db.Float, nullable=False, default=0.0)
    peak_daily_kwh = db.Column(db.Float, nullable=False, default=0.0)
    peak_date = db.Column(db.Date, nullable=True)
    record_days = db.Column(db.Integer, nullable=False, default=0)
    imported_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    daily_records = db.relationship(
        "DatasetDailyUsage",
        backref="client",
        lazy=True,
        cascade="all, delete-orphan",
    )
    monthly_records = db.relationship(
        "DatasetMonthlyUsage",
        backref="client",
        lazy=True,
        cascade="all, delete-orphan",
    )

    def __repr__(self) -> str:
        return f"<DatasetClient {self.client_code} ({self.source})>"


class DatasetDailyUsage(db.Model):
    """Aggregated daily energy consumption (kWh) derived from 15-min kW readings."""

    __tablename__ = "dataset_daily_usage"
    __table_args__ = (
        db.UniqueConstraint("client_id", "usage_date", name="uq_dataset_client_date"),
    )

    id = db.Column(db.Integer, primary_key=True)
    client_id = db.Column(
        db.Integer, db.ForeignKey("dataset_clients.id"), nullable=False, index=True
    )
    usage_date = db.Column(db.Date, nullable=False, index=True)
    year = db.Column(db.Integer, nullable=False, index=True)
    month = db.Column(db.Integer, nullable=False)
    energy_kwh = db.Column(db.Float, nullable=False)  # sum(kW * interval_hours)
    avg_power_kw = db.Column(db.Float, nullable=False, default=0.0)
    peak_power_kw = db.Column(db.Float, nullable=False, default=0.0)
    sample_count = db.Column(db.Integer, nullable=False, default=0)

    def __repr__(self) -> str:
        return f"<DatasetDailyUsage {self.client_id} {self.usage_date}: {self.energy_kwh:.2f} kWh>"


class DatasetMonthlyUsage(db.Model):
    """Aggregated monthly energy consumption (kWh) with MoM and YoY comparison metrics."""

    __tablename__ = "dataset_monthly_usage"
    __table_args__ = (
        db.UniqueConstraint(
            "client_id", "year", "month", name="uq_dataset_client_year_month"
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    client_id = db.Column(
        db.Integer, db.ForeignKey("dataset_clients.id"), nullable=False, index=True
    )
    year = db.Column(db.Integer, nullable=False, index=True)
    month = db.Column(db.Integer, nullable=False)
    energy_kwh = db.Column(db.Float, nullable=False)
    avg_daily_kwh = db.Column(db.Float, nullable=False, default=0.0)
    peak_daily_kwh = db.Column(db.Float, nullable=False, default=0.0)
    days_recorded = db.Column(db.Integer, nullable=False, default=0)
    mom_change_pct = db.Column(db.Float, nullable=True)
    yoy_change_pct = db.Column(db.Float, nullable=True)

    @property
    def period_label(self) -> str:
        return datetime(self.year, self.month, 1).strftime("%B %Y")

    @property
    def short_period_label(self) -> str:
        return datetime(self.year, self.month, 1).strftime("%b %Y")

    def __repr__(self) -> str:
        return f"<DatasetMonthlyUsage {self.client_id} {self.year}-{self.month:02d}: {self.energy_kwh:.2f} kWh>"


# ==========================================================================
# Multi-Source Smart Electricity Intelligence Platform Models
# ==========================================================================


class DataSource(db.Model):
    """Metadata, licensing, validation & import status for each external dataset."""

    __tablename__ = "data_sources"

    id = db.Column(db.Integer, primary_key=True)
    source_key = db.Column(db.String(40), unique=True, nullable=False, index=True)
    name = db.Column(db.String(160), nullable=False)
    url = db.Column(db.String(300), nullable=False)
    license_name = db.Column(db.String(120), nullable=False, default="Verify at source")
    license_url = db.Column(db.String(300), nullable=True)
    attribution = db.Column(db.Text, nullable=True)
    geographic_coverage = db.Column(db.String(120), nullable=False, default="India")
    data_frequency = db.Column(db.String(80), nullable=False, default="Daily")
    measurement_unit = db.Column(db.String(80), nullable=False, default="MW / MU")
    date_range_text = db.Column(db.String(80), nullable=True)
    record_count = db.Column(db.Integer, nullable=False, default=0)
    file_count = db.Column(db.Integer, nullable=False, default=0)
    validation_status = db.Column(db.String(30), nullable=False, default="pending")
    processing_status = db.Column(db.String(30), nullable=False, default="idle")
    last_import_at = db.Column(db.DateTime, nullable=True)
    notes = db.Column(db.Text, nullable=True)
    raw_dir = db.Column(db.String(200), nullable=True)

    logs = db.relationship(
        "DatasetImportLog",
        backref="source",
        lazy=True,
        cascade="all, delete-orphan",
        order_by="desc(DatasetImportLog.created_at)",
    )


class DatasetImportLog(db.Model):
    """Audit log of every dataset import, validation, or refresh attempt."""

    __tablename__ = "dataset_import_logs"

    id = db.Column(db.Integer, primary_key=True)
    source_key = db.Column(
        db.String(40),
        db.ForeignKey("data_sources.source_key"),
        nullable=False,
        index=True,
    )
    filename = db.Column(db.String(200), nullable=True)
    status = db.Column(db.String(24), nullable=False)  # success, warning, error, manual
    records_imported = db.Column(db.Integer, nullable=False, default=0)
    records_skipped = db.Column(db.Integer, nullable=False, default=0)
    missing_values_count = db.Column(db.Integer, nullable=False, default=0)
    duplicates_removed = db.Column(db.Integer, nullable=False, default=0)
    message = db.Column(db.Text, nullable=True)
    triggered_by = db.Column(db.String(80), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)



# ==========================================================================
# AI Smart Electricity Meter Photo Scanner Model
# ==========================================================================


class MeterScan(db.Model):
    """Stores meter photo upload metadata, real OCR output, verification & audit state."""

    __tablename__ = "meter_scans"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer, db.ForeignKey("users.id"), nullable=False, index=True
    )
    reading_id = db.Column(
        db.Integer, db.ForeignKey("meter_readings.id"), nullable=True, index=True
    )
    # Safe UUID-based filenames stored inside instance/meter_uploads/ (non-public)
    image_filename = db.Column(db.String(120), nullable=False)
    processed_filename = db.Column(db.String(120), nullable=True)
    original_filename = db.Column(db.String(200), nullable=True)
    file_size_bytes = db.Column(db.Integer, nullable=False, default=0)

    # OCR extraction output (never fabricated)
    ocr_engine = db.Column(db.String(60), nullable=True)
    ocr_raw_text = db.Column(db.Text, nullable=True)
    extracted_reading = db.Column(db.Float, nullable=True)
    confirmed_reading = db.Column(db.Float, nullable=True)
    ocr_confidence = db.Column(db.Float, nullable=True)  # 0..100 when engine provides it
    sharpness_score = db.Column(db.Float, nullable=True)  # Laplacian variance
    is_blurry = db.Column(db.Boolean, nullable=False, default=False)
    ocr_status = db.Column(
        db.String(30), nullable=False, default="pending"
    )  # success, low_confidence, unreadable, engine_unavailable, error
    ocr_error = db.Column(db.Text, nullable=True)

    # Verification & Admin Review flags
    status = db.Column(
        db.String(30), nullable=False, default="pending_verification"
    )  # pending_verification, confirmed, flagged, corrected, rejected
    was_manually_corrected = db.Column(db.Boolean, nullable=False, default=False)
    is_rollover = db.Column(db.Boolean, nullable=False, default=False)
    flag_reason = db.Column(db.String(250), nullable=True)
    admin_note = db.Column(db.Text, nullable=True)
    reviewed_by = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    reviewed_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    user = db.relationship("User", foreign_keys=[user_id], backref="meter_scans")
    reviewer = db.relationship("User", foreign_keys=[reviewed_by])
    reading = db.relationship("MeterReading", backref="scans")

    def __repr__(self) -> str:
        return f"<MeterScan #{self.id} user={self.user_id} status={self.status} ocr={self.ocr_status}>"


class ProcessedMetric(db.Model):
    """Compact processed time-series aggregates kept separate by source & region."""

    __tablename__ = "processed_metrics"
    __table_args__ = (
        db.UniqueConstraint(
            "source_key",
            "dataset_name",
            "region",
            "period_date",
            "metric_name",
            name="uq_processed_metric",
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    source_key = db.Column(db.String(40), nullable=False, index=True)
    dataset_name = db.Column(db.String(80), nullable=False, index=True)
    region = db.Column(db.String(80), nullable=False, index=True, default="India")
    period_date = db.Column(db.Date, nullable=False, index=True)
    year = db.Column(db.Integer, nullable=False, index=True)
    month = db.Column(db.Integer, nullable=False)
    metric_name = db.Column(db.String(80), nullable=False, index=True)
    metric_value = db.Column(db.Float, nullable=False)
    unit = db.Column(db.String(40), nullable=False, default="")
    extra_json = db.Column(db.Text, nullable=True)


class ForecastResult(db.Model):
    """Trained ML model evaluation metrics (MAE, RMSE, R2) and future forecasts."""

    __tablename__ = "forecast_results"

    id = db.Column(db.Integer, primary_key=True)
    source_key = db.Column(db.String(40), nullable=False, index=True)
    target_name = db.Column(db.String(100), nullable=False, index=True)
    region = db.Column(db.String(80), nullable=False, default="India")
    model_name = db.Column(db.String(100), nullable=False)
    train_size = db.Column(db.Integer, nullable=False, default=0)
    test_size = db.Column(db.Integer, nullable=False, default=0)
    mae = db.Column(db.Float, nullable=False, default=0.0)
    rmse = db.Column(db.Float, nullable=False, default=0.0)
    r2_score = db.Column(db.Float, nullable=False, default=0.0)
    unit = db.Column(db.String(40), nullable=False, default="")
    features_used = db.Column(db.Text, nullable=True)
    forecast_json = db.Column(db.Text, nullable=False, default="[]")
    eval_json = db.Column(db.Text, nullable=False, default="[]")
    trained_at = db.Column(db.DateTime, nullable=False, default=utcnow)


class AnomalyResult(db.Model):
    """Detected real anomalies in grid frequency, demand, or state consumption."""

    __tablename__ = "anomaly_results"

    id = db.Column(db.Integer, primary_key=True)
    source_key = db.Column(db.String(40), nullable=False, index=True)
    dataset_name = db.Column(db.String(80), nullable=False)
    region = db.Column(db.String(80), nullable=False, default="India")
    anomaly_date = db.Column(db.Date, nullable=False, index=True)
    metric_name = db.Column(db.String(80), nullable=False)
    actual_value = db.Column(db.Float, nullable=False)
    expected_value = db.Column(db.Float, nullable=True)
    unit = db.Column(db.String(40), nullable=False, default="")
    severity = db.Column(db.String(20), nullable=False, default="warning")
    anomaly_type = db.Column(db.String(60), nullable=False, default="statistical")
    description = db.Column(db.Text, nullable=True)
    detected_at = db.Column(db.DateTime, nullable=False, default=utcnow)


class AdminActivityLog(db.Model):
    """Audit trail of administrator actions."""

    __tablename__ = "admin_activity_logs"

    id = db.Column(db.Integer, primary_key=True)
    admin_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    admin_email = db.Column(db.String(150), nullable=True)
    action = db.Column(db.String(80), nullable=False)
    target = db.Column(db.String(160), nullable=True)
    details = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)



# ==========================================================================
# AI Smart Electricity Meter Photo Scanner Model
# ==========================================================================


class MeterScan(db.Model):
    """Stores meter photo upload metadata, real OCR output, verification & audit state."""

    __tablename__ = "meter_scans"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer, db.ForeignKey("users.id"), nullable=False, index=True
    )
    reading_id = db.Column(
        db.Integer, db.ForeignKey("meter_readings.id"), nullable=True, index=True
    )
    # Safe UUID-based filenames stored inside instance/meter_uploads/ (non-public)
    image_filename = db.Column(db.String(120), nullable=False)
    processed_filename = db.Column(db.String(120), nullable=True)
    original_filename = db.Column(db.String(200), nullable=True)
    file_size_bytes = db.Column(db.Integer, nullable=False, default=0)

    # OCR extraction output (never fabricated)
    ocr_engine = db.Column(db.String(60), nullable=True)
    ocr_raw_text = db.Column(db.Text, nullable=True)
    extracted_reading = db.Column(db.Float, nullable=True)
    confirmed_reading = db.Column(db.Float, nullable=True)
    ocr_confidence = db.Column(db.Float, nullable=True)  # 0..100 when engine provides it
    sharpness_score = db.Column(db.Float, nullable=True)  # Laplacian variance
    is_blurry = db.Column(db.Boolean, nullable=False, default=False)
    ocr_status = db.Column(
        db.String(30), nullable=False, default="pending"
    )  # success, low_confidence, unreadable, engine_unavailable, error
    ocr_error = db.Column(db.Text, nullable=True)

    # Verification & Admin Review flags
    status = db.Column(
        db.String(30), nullable=False, default="pending_verification"
    )  # pending_verification, confirmed, flagged, corrected, rejected
    was_manually_corrected = db.Column(db.Boolean, nullable=False, default=False)
    is_rollover = db.Column(db.Boolean, nullable=False, default=False)
    flag_reason = db.Column(db.String(250), nullable=True)
    admin_note = db.Column(db.Text, nullable=True)
    reviewed_by = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    reviewed_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    user = db.relationship("User", foreign_keys=[user_id], backref="meter_scans")
    reviewer = db.relationship("User", foreign_keys=[reviewed_by])
    reading = db.relationship("MeterReading", backref="scans")

    def __repr__(self) -> str:
        return f"<MeterScan #{self.id} user={self.user_id} status={self.status} ocr={self.ocr_status}>"


# ==========================================================================
# AI Smart Electricity Meter Photo Scanner Model
# ==========================================================================


class MeterScan(db.Model):
    """Stores meter photo upload metadata, real OCR output, verification & audit state."""

    __tablename__ = "meter_scans"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer, db.ForeignKey("users.id"), nullable=False, index=True
    )
    reading_id = db.Column(
        db.Integer, db.ForeignKey("meter_readings.id"), nullable=True, index=True
    )
    # Safe UUID-based filenames stored inside instance/meter_uploads/ (non-public)
    image_filename = db.Column(db.String(120), nullable=False)
    processed_filename = db.Column(db.String(120), nullable=True)
    original_filename = db.Column(db.String(200), nullable=True)
    file_size_bytes = db.Column(db.Integer, nullable=False, default=0)

    # OCR extraction output (never fabricated)
    ocr_engine = db.Column(db.String(60), nullable=True)
    ocr_raw_text = db.Column(db.Text, nullable=True)
    extracted_reading = db.Column(db.Float, nullable=True)
    confirmed_reading = db.Column(db.Float, nullable=True)
    ocr_confidence = db.Column(db.Float, nullable=True)  # 0..100 when engine provides it
    sharpness_score = db.Column(db.Float, nullable=True)  # Laplacian variance
    is_blurry = db.Column(db.Boolean, nullable=False, default=False)
    ocr_status = db.Column(
        db.String(30), nullable=False, default="pending"
    )  # success, low_confidence, unreadable, engine_unavailable, error
    ocr_error = db.Column(db.Text, nullable=True)

    # Verification & Admin Review flags
    status = db.Column(
        db.String(30), nullable=False, default="pending_verification"
    )  # pending_verification, confirmed, flagged, corrected, rejected
    was_manually_corrected = db.Column(db.Boolean, nullable=False, default=False)
    is_rollover = db.Column(db.Boolean, nullable=False, default=False)
    flag_reason = db.Column(db.String(250), nullable=True)
    admin_note = db.Column(db.Text, nullable=True)
    reviewed_by = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    reviewed_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    user = db.relationship("User", foreign_keys=[user_id], backref="meter_scans")
    reviewer = db.relationship("User", foreign_keys=[reviewed_by])
    reading = db.relationship("MeterReading", backref="scans")

    def __repr__(self) -> str:
        return f"<MeterScan #{self.id} user={self.user_id} status={self.status} ocr={self.ocr_status}>"
