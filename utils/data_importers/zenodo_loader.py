"""
Importer for Source B: Zenodo Indian State Electricity Data (CC BY 4.0).

Source: https://zenodo.org/records/14983362
Expects downloaded CSV files inside `data/zenodo/`:
- Karnataka.csv (daily demand + weather variables)
- corrected_daily_energy_met_MU.csv
- corrected_peak_met_MW.csv
- corrected_peak_unmet_MW.csv
"""

import os
from datetime import datetime, timezone

import pandas as pd

from models import DataSource, DatasetImportLog, ProcessedMetric, db
from utils.data_standardization import find_col, normalize_state_name
from utils.data_validation import validate_dataframe


def import_zenodo_directory(raw_dir: str = "data/zenodo", triggered_by: str = "system") -> dict:
    source = DataSource.query.filter_by(source_key="zenodo").first()
    os.makedirs(raw_dir, exist_ok=True)
    csv_files = [f for f in os.listdir(raw_dir) if f.lower().endswith(".csv")]

    if not csv_files:
        if source:
            source.validation_status = "manual_required"
            source.processing_status = "needs_manual_download"
            source.notes = (
                "Place Karnataka.csv, corrected_daily_energy_met_MU.csv, "
                "corrected_peak_met_MW.csv, and corrected_peak_unmet_MW.csv into data/zenodo/ "
                "and click Refresh on the Admin Data Management page."
            )
            db.session.add(
                DatasetImportLog(
                    source_key="zenodo",
                    filename="data/zenodo/",
                    status="manual",
                    records_imported=0,
                    message="Zenodo files not yet downloaded (manual placement or retry required).",
                    triggered_by=triggered_by,
                )
            )
            db.session.commit()
        return {"status": "manual", "message": "No CSV files found in data/zenodo/.", "imported": 0}

    total_imported = 0
    files_processed = 0
    all_dates = []

    def log_file(fname, status, imp, miss, dup, msg):
        db.session.add(
            DatasetImportLog(
                source_key="zenodo", filename=fname, status=status,
                records_imported=imp, missing_values_count=miss,
                duplicates_removed=dup, message=msg, triggered_by=triggered_by,
            )
        )

    # 1. Karnataka.csv (daily energy, peak, unmet, and weather variables)
    p = os.path.join(raw_dir, "Karnataka.csv")
    if os.path.exists(p):
        try:
            df = pd.read_csv(p, low_memory=False)
            date_col = find_col(df.columns, ["date", "time", "timestamp"])
            mapping = {
                "energy_met_mu": (["energy_met", "energy"], "MU"),
                "peak_met_mw": (["peak_met", "peak_demand"], "MW"),
                "peak_unmet_mw": (["peak_unmet", "unmet"], "MW"),
                "temp_c": (["t2m", "temp_mean", "temperature", "temp"], "°C"),
                "humidity_pct": (["rh", "humidity", "dew"], "%"),
                "solar_rad": (["ssrd", "solar", "radiation"], "W/m²"),
                "wind_speed": (["wind", "ws"], "m/s"),
            }
            found = {}
            for k, (cands, unit) in mapping.items():
                c = find_col(df.columns, cands)
                if c and c != date_col:
                    found[k] = (c, unit)
            if date_col and found:
                val = validate_dataframe(df, date_col, [v[0] for v in found.values()])
                cdf = val["df"]
                ProcessedMetric.query.filter_by(source_key="zenodo", dataset_name="karnataka_daily").delete()
                recs = []
                for _, row in cdf.iterrows():
                    d = row[date_col].date()
                    all_dates.append(d)
                    for k, (c, unit) in found.items():
                        v = row.get(c)
                        if pd.notna(v):
                            # Convert Kelvin to Celsius if temperature values are clearly in Kelvin (>150)
                            fv = float(v)
                            if k == "temp_c" and fv > 150:
                                fv -= 273.15
                            recs.append(ProcessedMetric(
                                source_key="zenodo", dataset_name="karnataka_daily",
                                region="Karnataka", period_date=d, year=d.year, month=d.month,
                                metric_name=k, metric_value=round(fv, 3), unit=unit,
                            ))
                db.session.bulk_save_objects(recs)
                total_imported += len(recs)
                files_processed += 1
                log_file("Karnataka.csv", "success", len(recs), val["missing_values"], val["duplicates_removed"], f"Mapped: {', '.join(found.keys())}")
        except Exception as exc:
            log_file("Karnataka.csv", "error", 0, 0, 0, str(exc))

    # 2. Wide state-comparison CSV files
    wide_specs = [
        ("corrected_daily_energy_met_MU.csv", "state_energy_mu", "energy_met_mu", "MU"),
        ("corrected_peak_met_MW.csv", "state_peak_mw", "peak_met_mw", "MW"),
        ("corrected_peak_unmet_MW.csv", "state_unmet_mw", "peak_unmet_mw", "MW"),
    ]
    focus_states = {"Karnataka", "Maharashtra", "Tamil Nadu", "Andhra Pradesh", "Telangana", "Kerala", "Gujarat"}
    for fname, ds_name, mname, unit in wide_specs:
        fp = os.path.join(raw_dir, fname)
        if not os.path.exists(fp):
            continue
        try:
            df = pd.read_csv(fp, low_memory=False)
            date_col = find_col(df.columns, ["date", "timestamp", "unnamed: 0"]) or df.columns[0]
            state_cols = [c for c in df.columns if c != date_col and normalize_state_name(c) in focus_states]
            val = validate_dataframe(df, date_col, state_cols)
            cdf = val["df"]
            ProcessedMetric.query.filter_by(source_key="zenodo", dataset_name=ds_name).delete()
            recs = []
            for _, row in cdf.iterrows():
                d = row[date_col].date()
                all_dates.append(d)
                for c in state_cols:
                    v = row.get(c)
                    if pd.notna(v):
                        recs.append(ProcessedMetric(
                            source_key="zenodo", dataset_name=ds_name,
                            region=normalize_state_name(c), period_date=d, year=d.year, month=d.month,
                            metric_name=mname, metric_value=round(float(v), 3), unit=unit,
                        ))
            db.session.bulk_save_objects(recs)
            total_imported += len(recs)
            files_processed += 1
            log_file(fname, "success", len(recs), val["missing_values"], val["duplicates_removed"], f"States loaded: {', '.join(normalize_state_name(c) for c in state_cols)}")
        except Exception as exc:
            log_file(fname, "error", 0, 0, 0, str(exc))

    if source:
        source.file_count = files_processed
        source.record_count = ProcessedMetric.query.filter_by(source_key="zenodo").count()
        source.date_range_text = f"{min(all_dates)} to {max(all_dates)}" if all_dates else "No valid dates"
        source.last_import_at = datetime.now(timezone.utc).replace(tzinfo=None)
        source.validation_status = "valid" if total_imported > 0 else "error"
        source.processing_status = "ready" if total_imported > 0 else "error"
    db.session.commit()
    return {"status": "success" if total_imported > 0 else "warning", "files_processed": files_processed, "imported": total_imported}
