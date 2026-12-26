"""
Data validation utilities for multi-source electricity datasets.

Validates required columns, numeric types, timestamps, missing values,
and duplicate records without fabricating missing readings.
"""

import pandas as pd


def validate_dataframe(
    df: pd.DataFrame,
    date_col: str,
    numeric_cols: list,
    dedup_subset: list = None,
) -> dict:
    """
    Validate and clean a raw DataFrame while preserving real missingness
    (never imputes fake electricity readings).

    Returns:
        dict with cleaned_df, rows_raw, rows_valid, missing_values, duplicates_removed,
        date_min, date_max, errors, warnings, status.
    """
    errors = []
    warnings = []
    rows_raw = len(df)

    if df.empty:
        return {
            "df": df,
            "rows_raw": 0,
            "rows_valid": 0,
            "missing_values": 0,
            "duplicates_removed": 0,
            "date_min": None,
            "date_max": None,
            "errors": ["Dataset contains zero rows."],
            "warnings": [],
            "status": "error",
        }

    if date_col not in df.columns:
        return {
            "df": df,
            "rows_raw": rows_raw,
            "rows_valid": 0,
            "missing_values": 0,
            "duplicates_removed": 0,
            "date_min": None,
            "date_max": None,
            "errors": [f"Required date column '{date_col}' is missing."],
            "warnings": [],
            "status": "error",
        }

    cleaned = df.copy()
    cleaned[date_col] = pd.to_datetime(cleaned[date_col], errors="coerce", dayfirst=False)
    invalid_dates = int(cleaned[date_col].isna().sum())
    if invalid_dates > 0:
        warnings.append(f"Dropped {invalid_dates} row(s) with unparseable timestamps.")
        cleaned = cleaned.dropna(subset=[date_col])

    # Coerce numeric columns without inventing values
    present_numeric = [c for c in numeric_cols if c in cleaned.columns]
    missing_cols = [c for c in numeric_cols if c not in cleaned.columns]
    if missing_cols:
        warnings.append(f"Optional/expected columns absent: {', '.join(missing_cols[:6])}")

    missing_values = 0
    for c in present_numeric:
        cleaned[c] = pd.to_numeric(cleaned[c], errors="coerce")
        missing_values += int(cleaned[c].isna().sum())

    # Remove duplicates
    subset = dedup_subset or [date_col]
    subset = [s for s in subset if s in cleaned.columns]
    before_dedup = len(cleaned)
    cleaned = cleaned.drop_duplicates(subset=subset, keep="last")
    duplicates_removed = before_dedup - len(cleaned)
    if duplicates_removed > 0:
        warnings.append(f"Removed {duplicates_removed} duplicate record(s).")

    cleaned = cleaned.sort_values(by=date_col).reset_index(drop=True)
    date_min = cleaned[date_col].min().date() if len(cleaned) else None
    date_max = cleaned[date_col].max().date() if len(cleaned) else None

    status = "valid" if not errors else "error"
    if warnings and status == "valid" and missing_values > 0:
        status = "partial"

    return {
        "df": cleaned,
        "rows_raw": rows_raw,
        "rows_valid": len(cleaned),
        "missing_values": missing_values,
        "duplicates_removed": duplicates_removed,
        "date_min": date_min,
        "date_max": date_max,
        "errors": errors,
        "warnings": warnings,
        "status": status,
    }
