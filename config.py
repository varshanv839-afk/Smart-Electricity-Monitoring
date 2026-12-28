import os
from datetime import timedelta

BASE_DIR = os.path.abspath(os.path.dirname(__file__))


class Config:
    """Application configuration for Smart Electricity Bill Monitoring System."""

    SECRET_KEY = os.environ.get(
        "SECRET_KEY", "smart-electricity-vtu-bcs501-secret-key-2026"
    )
    SQLALCHEMY_DATABASE_URI = os.environ.get(
        "DATABASE_URL",
        f"sqlite:///{os.path.join(BASE_DIR, 'instance', 'electricity_monitor.db')}",
    )
    SQLALCHEMY_TRACK_MODIFICATIONS = False

    # Session security settings
    PERMANENT_SESSION_LIFETIME = timedelta(hours=4)
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"

    # Billing defaults
    CURRENCY_SYMBOL = "₹"
    ELECTRICITY_DUTY_PERCENT = 5.0
    DEFAULT_FIXED_CHARGE = 65.0
    BILL_DUE_DAYS = 15

    # Default alert thresholds (units/kWh per month)
    HIGH_USAGE_THRESHOLD_UNITS = 300.0
    VERY_HIGH_USAGE_THRESHOLD_UNITS = 450.0
    SPIKE_PERCENT_THRESHOLD = 25.0  # Alert if usage jumps >25% vs previous month

    # AI Meter Photo Scanner upload security settings
    METER_UPLOAD_FOLDER = os.path.join(BASE_DIR, "instance", "meter_uploads")
    ALLOWED_IMAGE_EXTENSIONS = {"jpg", "jpeg", "png", "webp"}
    MAX_CONTENT_LENGTH = 10 * 1024 * 1024  # 10 MB max upload size (handles high-res mobile photos)
    OCR_LOW_CONFIDENCE_THRESHOLD = 70.0
    BLUR_VARIANCE_THRESHOLD = 50.0
