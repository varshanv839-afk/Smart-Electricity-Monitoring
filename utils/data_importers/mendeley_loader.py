"""
Importer for Source A: Mendeley India Electricity Demand, Solar & Wind (CC BY 4.0).

Source: https://data.mendeley.com/datasets/y58jknpgs8/2
Processes CSV or Excel (.xlsx) files inside `data/mendeley/` at hourly resolution,
aggregating into daily national/regional demand, solar, and wind generation metrics.
"""

import os
from datetime import datetime, timezone

import pandas as pd

from models import DataSource, DatasetImportLog, ProcessedMetric, db
from utils.data_standardization import find_col
from utils.data_validation import validate_dataframe


def import_mendeley_directory(raw_dir: str = "data/mendeley", triggered_by: str = "system") -> dict:
    source = DataSource.query.filter_by(source_key="mendeley").first()
    os.makedirs(raw_dir, exist_ok=True)
    data_files = [f for f in os.listdir(raw_dir) if f.lower().endswith((".csv", ".xlsx", ".xls"))]

    if not data_files:
        if source:
            source.validation_status = "manual_required"
            source.processing_status = "needs_manual_download"
            source.notes = (
                "Download the hourly CSV/XLSX files from Mendeley DOI 10.17632/y58jknpgs8 (v2) "
                "into data/mendeley/ and click Refresh on the Admin Data Management page."
            )
            db.session.add(
                DatasetImportLog(
                    source_key="mendeley", filename="data/mendeley/", status="manual",
                    records_imported=0, message="No data files found in data/mendeley/ yet.",
                    triggered_by=triggered_by,
                )
            )
            db.session.commit()
        return {"status": "manual", "message": "No files found in data/mendeley/.", "imported": 0}

    total_imported = 0
    files_processed = 0
    all_dates = []
    ProcessedMetric.query.filter_by(source_key="mendeley").delete()

    for fname in data_files:
        fp = os.path.join(raw_dir, fname)
        try:
            df = pd.read_excel(fp) if fname.lower().endswith((".xlsx", ".xls")) else pd.read_csv(fp, low_memory=False)
            date_col = find_col(df.columns, ["datetime", "timestamp", "date", "time"])
            dem_col = find_col(df.columns, ["demand", "load", "consumption"])
            sol_col = find_col(df.columns, ["solar"])
            wnd_col = find_col(df.columns, ["wind"])
            num_cols = [c for c in (dem_col, sol_col, wnd_col) if c and c != date_col]
            if not date_col or not num_cols:
                db.session.add(DatasetImportLog(
                    source_key="mendeley", filename=fname, status="warning",
                    records_imported=0, message=f"Skipped: could not detect date/demand columns in {list(df.columns)[:8]}",
                    triggered_by=triggered_by,
                ))
                continue

            val = validate_dataframe(df, date_col, num_cols)
            cdf = val["df"]
            cdf["_date"] = cdf[date_col].dt.date
            recs = []
            for d, grp in cdf.groupby("_date"):
                all_dates.append(d)
                for col, mname in [(dem_col, "hourly_demand_avg_mw"), (sol_col, "solar_gen_avg_mw"), (wnd_col, "wind_gen_avg_mw")]:
                    if col and col in grp.columns:
                        s = grp[col].dropna()
                        if len(s):
                            recs.append(ProcessedMetric(
                                source_key="mendeley", dataset_name="india_hourly_re",
                                region="India", period_date=d, year=d.year, month=d.month,
                                metric_name=mname, metric_value=round(float(s.mean()), 2), unit="MW",
                            ))
            db.session.bulk_save_objects(recs)
            total_imported += len(recs)
            files_processed += 1
            db.session.add(DatasetImportLog(
                source_key="mendeley", filename=fname, status="success",
                records_imported=len(recs), missing_values_count=val["missing_values"],
                duplicates_removed=val["duplicates_removed"],
                message=f"Aggregated {len(cdf)} hourly rows into daily national demand/solar/wind averages.",
                triggered_by=triggered_by,
            ))
        except Exception as exc:
            db.session.add(DatasetImportLog(
                source_key="mendeley", filename=fname, status="error",
                records_imported=0, message=str(exc), triggered_by=triggered_by,
            ))

    if source:
        source.file_count = files_processed
        source.record_count = total_imported
        source.date_range_text = f"{min(all_dates)} to {max(all_dates)}" if all_dates else "No valid dates"
        source.last_import_at = datetime.now(timezone.utc).replace(tzinfo=None)
        source.validation_status = "valid" if total_imported > 0 else "error"
        source.processing_status = "ready" if total_imported > 0 else "error"
    db.session.commit()
    return {"status": "success" if total_imported > 0 else "warning", "files_processed": files_processed, "imported": total_imported}
