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
