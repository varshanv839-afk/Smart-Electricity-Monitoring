from .auth_helpers import admin_required, get_current_user, login_required
from .billing import (
    calculate_bill,
    generate_bill_number,
    get_active_slabs,
    is_opening_reading,
    validate_slab_range,
)
from .dataset_loader import (
    DEFAULT_UCI_CLIENTS,
    download_uci_dataset,
    import_custom_csv,
    ingest_uci_zip,
)
from .forecasting import compute_historical_insights, forecast_next_months
from .insights import (
    analyze_user_abnormal_consumption,
    evaluate_and_create_alerts,
    generate_saving_suggestions,
    get_all_users_abnormal_consumption,
    get_user_monthly_target,
    get_user_notifications,
    sync_user_target_alerts,
)
from .seed import seed_database

__all__ = [
    "admin_required",
    "get_current_user",
    "login_required",
    "calculate_bill",
    "generate_bill_number",
    "get_active_slabs",
    "validate_slab_range",
    "evaluate_and_create_alerts",
    "generate_saving_suggestions",
    "get_user_notifications",
    "seed_database",
    "DEFAULT_UCI_CLIENTS",
    "download_uci_dataset",
    "ingest_uci_zip",
    "import_custom_csv",
    "forecast_next_months",
    "compute_historical_insights",
]
