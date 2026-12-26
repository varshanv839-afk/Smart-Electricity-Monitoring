"""
Importer for Source D: BESCOM OpenCity Bengaluru Electricity Data.

Source: https://data.opencity.in/dataset/?organization=bangalore-electricity-supply-company-limited
Note: OpenCity's API returned HTTP 403 to automated requests, so users may place
downloaded CSV files manually into `data/bescom/` (never bypassing bot checks):
- BESCOM Consumption Data CSV
- BESCOM EV Consumption Data CSV
- BESCOM Low-Tension (LT) Lines CSV
- BESCOM High-Tension (HT) Lines CSV
"""

import os
import re
from datetime import date, datetime, timezone

import pandas as pd

from models import DataSource, DatasetImportLog, ProcessedMetric, db
from utils.data_standardization import find_col


def _extract_fy_date(raw: str):
    """Parse Indian fiscal year strings like '2021-22' or '2021-2022' into a representative date."""
    s = str(raw or "").strip()
    m = re.search(r"(20\d{2})", s)
    if m:
        return date(int(m.group(1)), 4, 1)  # Start of Indian FY (April 1)
    return None


def import_bescom_directory(raw_dir: str = "data/bescom", triggered_by: str = "system") -> dict:
    source = DataSource.query.filter_by(source_key="bescom").first()
    os.makedirs(raw_dir, exist_ok=True)
    csv_files = [f for f in os.listdir(raw_dir) if f.lower().endswith((".csv", ".xlsx", ".xls"))]

    if not csv_files:
        if source:
            source.validation_status = "manual_required"
            source.processing_status = "needs_manual_download"
            source.notes = (
                "OpenCity.in API returned HTTP 403 to automated download. Please download the "
                "BESCOM Consumption, EV Consumption, LT Lines, and HT Lines CSVs manually from "
                "data.opencity.in into data/bescom/ and click Refresh on Admin Data Management."
            )
            db.session.add(DatasetImportLog(
                source_key="bescom", filename="data/bescom/", status="manual",
                records_imported=0, message="Awaiting manual CSV download from data.opencity.in (HTTP 403 on API).",
                triggered_by=triggered_by,
            ))
            db.session.commit()
        return {"status": "manual", "message": "No CSV files found in data/bescom/.", "imported": 0}

    total_imported = 0
    files_processed = 0
    all_dates = []
    ProcessedMetric.query.filter_by(source_key="bescom").delete()

    for fname in csv_files:
        fp = os.path.join(raw_dir, fname)
        low = fname.lower()
        if "ev" in low:
            ds_name = "bescom_ev"
        elif "lt" in low or "low" in low:
            ds_name = "bescom_lt_lines"
        elif "ht" in low or "high" in low:
            ds_name = "bescom_ht_lines"
        else:
            ds_name = "bescom_consumption"

        try:
            df = pd.read_excel(fp) if low.endswith((".xlsx", ".xls")) else pd.read_csv(fp, low_memory=False)
            yr_col = find_col(df.columns, ["year", "fy", "period", "date"])
            if not yr_col:
                db.session.add(DatasetImportLog(
                    source_key="bescom", filename=fname, status="warning",
                    records_imported=0, message=f"No year/period column found in {list(df.columns)[:8]}",
                    triggered_by=triggered_by,
                ))
                continue

            recs = []
            for _, row in df.iterrows():
                d = _extract_fy_date(row.get(yr_col))
                if not d:
                    continue
                all_dates.append(d)
                for col in df.columns:
                    if col == yr_col:
                        continue
                    v = pd.to_numeric(row.get(col), errors="coerce")
                    if pd.notna(v):
                        mname = re.sub(r"[^a-z0-9]+", "_", str(col).strip().lower()).strip("_")[:60]
                        unit = "kWh" if "kwh" in mname else ("MU" if "mu" in mname else ("INR" if any(k in mname for k in ("rev", "coll", "amt", "rs")) else ("km" if "km" in mname else "count")))
                        recs.append(ProcessedMetric(
                            source_key="bescom", dataset_name=ds_name,
                            region="Bengaluru (BESCOM)", period_date=d, year=d.year, month=d.month,
                            metric_name=mname, metric_value=round(float(v), 2), unit=unit,
                        ))
            db.session.bulk_save_objects(recs)
            total_imported += len(recs)
            files_processed += 1
            db.session.add(DatasetImportLog(
                source_key="bescom", filename=fname, status="success",
                records_imported=len(recs), message=f"Imported as {ds_name} preserving FY reporting periods.",
                triggered_by=triggered_by,
            ))
        except Exception as exc:
            db.session.add(DatasetImportLog(
                source_key="bescom", filename=fname, status="error",
                records_imported=0, message=str(exc), triggered_by=triggered_by,
            ))

    if source:
        source.file_count = files_processed
        source.record_count = total_imported
        source.date_range_text = f"FY {min(all_dates).year} to FY {max(all_dates).year}" if all_dates else "No valid FY"
        source.last_import_at = datetime.now(timezone.utc).replace(tzinfo=None)
        source.validation_status = "valid" if total_imported > 0 else "error"
        source.processing_status = "ready" if total_imported > 0 else "error"
    db.session.commit()
    return {"status": "success" if total_imported > 0 else "warning", "files_processed": files_processed, "imported": total_imported}
