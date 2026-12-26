"""
Importer for Source C: Grid-Sentinel National Grid Dataset (CC BY-SA 4.0).

Source: https://github.com/Deducinnamoroll/Grid-Sentinel/tree/main/Dataset
Processes actual CSV files in `data/grid_sentinel/`:
- study1_daily.csv (National daily demand, peak, generation, frequency)
- study2_scada.csv (15-min SCADA frequency & load -> aggregated daily with min/max/avg Hz & % outside IEGC band)
- study3_states.csv (State-wise daily demand/met/unmet including Karnataka)
- weather_daily.csv (Daily temperature, humidity, weather variables)
- cea_outages_daily.csv / cea_hydro_daily.csv / cea_coal_daily.csv
- gridindia_forecast_error_daily.csv

Never treats grid frequency (Hz) as household electricity consumption (kWh).
"""

import os
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from models import DataSource, DatasetImportLog, ProcessedMetric, db
from utils.data_standardization import find_col, normalize_state_name
from utils.data_validation import validate_dataframe


def _upsert_metrics(records: list):
    """Efficiently upsert ProcessedMetric dicts in batches."""
    if not records:
        return 0
    keys = {(r["source_key"], r["dataset_name"], r["region"], r["period_date"], r["metric_name"]) for r in records}
    # Clear existing matching source/dataset rows before bulk insert to prevent duplicates
    datasets = {r["dataset_name"] for r in records}
    for ds in datasets:
        ProcessedMetric.query.filter_by(source_key="grid_sentinel", dataset_name=ds).delete()
    db.session.flush()
    objs = [ProcessedMetric(**r) for r in records]
    db.session.bulk_save_objects(objs)
    return len(objs)


def import_grid_sentinel_directory(raw_dir: str = "data/grid_sentinel", triggered_by: str = "system") -> dict:
    source = DataSource.query.filter_by(source_key="grid_sentinel").first()
    if not os.path.isdir(raw_dir):
        if source:
            source.processing_status = "needs_manual_download"
            source.validation_status = "manual_required"
            db.session.commit()
        return {"status": "error", "message": f"Directory not found: {raw_dir}", "imported": 0}

    csv_files = [f for f in os.listdir(raw_dir) if f.lower().endswith(".csv")]
    if not csv_files:
        if source:
            source.processing_status = "needs_manual_download"
            source.validation_status = "manual_required"
            db.session.commit()
        return {"status": "manual", "message": "No CSV files found in data/grid_sentinel/.", "imported": 0}

    total_imported = 0
    total_missing = 0
    total_dups = 0
    all_dates = []
    files_processed = 0

    def log_file(fname, status, imp, skip, miss, dup, msg):
        db.session.add(
            DatasetImportLog(
                source_key="grid_sentinel",
                filename=fname,
                status=status,
                records_imported=imp,
                records_skipped=skip,
                missing_values_count=miss,
                duplicates_removed=dup,
                message=msg,
                triggered_by=triggered_by,
            )
        )

    # 1. study1_daily.csv — National daily demand, peak, generation, frequency
    p = os.path.join(raw_dir, "study1_daily.csv")
    if os.path.exists(p):
        try:
            df = pd.read_csv(p, low_memory=False)
            date_col = find_col(df.columns, ["date", "timestamp", "day"])
            if date_col:
                metric_candidates = {
                    "national_demand_mw": (["max_demand_met_total_mw", "evening_peak_demand_total_mw", "demand_met_total"], "MW"),
                    "energy_met_mu": (["energy_met_total_mu", "energy_met_total"], "MU"),
                    "energy_shortage_mu": (["energy_shortage_total_mu", "energy_shortage_total"], "MU"),
                    "solar_gen_mu": (["solar_gen_total_mu", "solar_total"], "MU"),
                    "wind_gen_mu": (["wind_gen_total_mu", "wind_total"], "MU"),
                    "hydro_gen_mu": (["hydro_gen_total_mu", "hydro_total"], "MU"),
                    "thermal_gen_mu": (["thermal_gen_total_mu", "coal_gen_total_mu"], "MU"),
                    "nuclear_gen_mu": (["nuclear_gen_total_mu"], "MU"),
                    "grid_frequency_hz": (["avg_freq_hz", "freq_avg", "frequency_mean"], "Hz"),
                }
                found_cols = {}
                for mname, (cands, unit) in metric_candidates.items():
                    col = find_col(df.columns, cands)
                    if col and col != date_col:
                        found_cols[mname] = (col, unit)

                val = validate_dataframe(df, date_col, [v[0] for v in found_cols.values()])
                cdf = val["df"]
                recs = []
                for _, row in cdf.iterrows():
                    d = row[date_col].date()
                    all_dates.append(d)
                    for mname, (col, unit) in found_cols.items():
                        v = row.get(col)
                        if pd.notna(v):
                            recs.append({
                                "source_key": "grid_sentinel",
                                "dataset_name": "study1_daily",
                                "region": "India",
                                "period_date": d,
                                "year": d.year,
                                "month": d.month,
                                "metric_name": mname,
                                "metric_value": round(float(v), 4),
                                "unit": unit,
                            })
                n = _upsert_metrics(recs)
                total_imported += n
                total_missing += val["missing_values"]
                total_dups += val["duplicates_removed"]
                files_processed += 1
                log_file("study1_daily.csv", "success", n, 0, val["missing_values"], val["duplicates_removed"], f"Columns mapped: {', '.join(found_cols.keys())}")
        except Exception as exc:
            log_file("study1_daily.csv", "error", 0, 0, 0, 0, str(exc))

    # 2. study2_scada.csv — 15-min frequency & SCADA load (aggregated daily!)
    p = os.path.join(raw_dir, "study2_scada.csv")
    if os.path.exists(p):
        try:
            df = pd.read_csv(p, low_memory=False)
            date_col = find_col(df.columns, ["date", "timestamp", "datetime"])
            freq_col = find_col(df.columns, ["freq_hz", "frequency", "hz"])
            load_col = find_col(df.columns, ["demand_met_mw", "net_demand_met_mw", "demand", "load"])
            num_cols = [c for c in (freq_col, load_col) if c and c != date_col]
            dedup_cols = [c for c in (date_col, find_col(df.columns, ["time", "hhmm"])) if c]
            if date_col and num_cols:
                val = validate_dataframe(df, date_col, num_cols, dedup_subset=dedup_cols)
                cdf = val["df"]
                cdf["_date"] = cdf[date_col].dt.date
                recs = []
                for d, grp in cdf.groupby("_date"):
                    all_dates.append(d)
                    if freq_col:
                        fs = grp[freq_col].dropna()
                        if len(fs):
                            # Store avg, min, max Hz and % outside IEGC band (49.90 - 50.05 Hz)
                            out_pct = float(((fs < 49.90) | (fs > 50.05)).mean() * 100.0)
                            for mname, mval, unit in [
                                ("scada_freq_avg_hz", float(fs.mean()), "Hz"),
                                ("scada_freq_min_hz", float(fs.min()), "Hz"),
                                ("scada_freq_max_hz", float(fs.max()), "Hz"),
                                ("scada_freq_out_band_pct", out_pct, "%"),
                            ]:
                                recs.append({
                                    "source_key": "grid_sentinel",
                                    "dataset_name": "study2_scada",
                                    "region": "India",
                                    "period_date": d,
                                    "year": d.year,
                                    "month": d.month,
                                    "metric_name": mname,
                                    "metric_value": round(mval, 4),
                                    "unit": unit,
                                })
                    if load_col:
                        ls = grp[load_col].dropna()
                        if len(ls):
                            recs.append({
                                "source_key": "grid_sentinel",
                                "dataset_name": "study2_scada",
                                "region": "India",
                                "period_date": d,
                                "year": d.year,
                                "month": d.month,
                                "metric_name": "scada_demand_avg_mw",
                                "metric_value": round(float(ls.mean()), 2),
                                "unit": "MW",
                            })
                n = _upsert_metrics(recs)
                total_imported += n
                total_missing += val["missing_values"]
                total_dups += val["duplicates_removed"]
                files_processed += 1
                log_file("study2_scada.csv", "success", n, 0, val["missing_values"], val["duplicates_removed"], f"Aggregated 15-min SCADA ({len(cdf)} intervals) into daily frequency/load metrics.")
        except Exception as exc:
            log_file("study2_scada.csv", "error", 0, 0, 0, 0, str(exc))

    # 3. study3_states.csv — State-wise daily demand (with focus on Karnataka & top states)
    p = os.path.join(raw_dir, "study3_states.csv")
    if os.path.exists(p):
        try:
            df = pd.read_csv(p, low_memory=False)
            date_col = find_col(df.columns, ["date", "timestamp"])
            state_col = find_col(df.columns, ["state", "region"])
            energy_col = find_col(df.columns, ["energy_met_mu", "energy_met", "energy"])
            peak_col = find_col(df.columns, ["max_demand_met_mw", "peak_met", "max_demand"])
            short_col = find_col(df.columns, ["energy_shortage_mu", "shortage_max_demand_mw", "shortage"])
            if date_col and state_col and (energy_col or peak_col):
                num_cols = [c for c in (energy_col, peak_col, short_col) if c]
                val = validate_dataframe(df, date_col, num_cols, dedup_subset=[date_col, state_col])
                cdf = val["df"]
                cdf["_state"] = cdf[state_col].apply(normalize_state_name)
                focus_states = {"Karnataka", "Maharashtra", "Tamil Nadu", "Andhra Pradesh", "Telangana", "Kerala", "Gujarat", "Delhi", "Uttar Pradesh"}
                cdf = cdf[cdf["_state"].isin(focus_states)]
                recs = []
                for _, row in cdf.iterrows():
                    d = row[date_col].date()
                    all_dates.append(d)
                    st = row["_state"]
                    if energy_col and pd.notna(row.get(energy_col)):
                        recs.append({
                            "source_key": "grid_sentinel", "dataset_name": "study3_states",
                            "region": st, "period_date": d, "year": d.year, "month": d.month,
                            "metric_name": "state_energy_met_mu", "metric_value": round(float(row[energy_col]), 3), "unit": "MU",
                        })
                    if peak_col and pd.notna(row.get(peak_col)):
                        recs.append({
                            "source_key": "grid_sentinel", "dataset_name": "study3_states",
                            "region": st, "period_date": d, "year": d.year, "month": d.month,
                            "metric_name": "state_peak_met_mw", "metric_value": round(float(row[peak_col]), 2), "unit": "MW",
                        })
                    if short_col and pd.notna(row.get(short_col)):
                        recs.append({
                            "source_key": "grid_sentinel", "dataset_name": "study3_states",
                            "region": st, "period_date": d, "year": d.year, "month": d.month,
                            "metric_name": "state_shortage_mu", "metric_value": round(float(row[short_col]), 3), "unit": "MU",
                        })
                n = _upsert_metrics(recs)
                total_imported += n
                total_missing += val["missing_values"]
                total_dups += val["duplicates_removed"]
                files_processed += 1
                log_file("study3_states.csv", "success", n, 0, val["missing_values"], val["duplicates_removed"], f"Imported {len(focus_states)} major states including Karnataka.")
        except Exception as exc:
            log_file("study3_states.csv", "error", 0, 0, 0, 0, str(exc))

    # 4. weather_daily.csv — Daily temperature & weather (Bengaluru/Karnataka/India avg)
    p = os.path.join(raw_dir, "weather_daily.csv")
    if os.path.exists(p):
        try:
            df = pd.read_csv(p, low_memory=False)
            date_col = find_col(df.columns, ["date", "timestamp"])
            temp_col = find_col(df.columns, ["tmean_c", "tmax_c", "temp_mean", "temp", "temperature"])
            city_col = find_col(df.columns, ["state", "city", "station", "region", "location"])
            if date_col and temp_col:
                val = validate_dataframe(df, date_col, [temp_col], dedup_subset=[date_col, city_col] if city_col else [date_col])
                cdf = val["df"]
                cdf["_date"] = cdf[date_col].dt.date
                recs = []
                # National average temperature
                for d, grp in cdf.groupby("_date"):
                    vals = grp[temp_col].dropna()
                    if len(vals):
                        recs.append({
                            "source_key": "grid_sentinel", "dataset_name": "weather_daily",
                            "region": "India", "period_date": d, "year": d.year, "month": d.month,
                            "metric_name": "avg_temp_c", "metric_value": round(float(vals.mean()), 2), "unit": "°C",
                        })
                # Bengaluru / Karnataka temperature if city column exists
                if city_col:
                    ka_df = cdf[cdf[city_col].astype(str).str.lower().str.contains("bengaluru|bangalore|karnataka|mysur", na=False)]
                    for d, grp in ka_df.groupby("_date"):
                        vals = grp[temp_col].dropna()
                        if len(vals):
                            recs.append({
                                "source_key": "grid_sentinel", "dataset_name": "weather_daily",
                                "region": "Karnataka", "period_date": d, "year": d.year, "month": d.month,
                                "metric_name": "avg_temp_c", "metric_value": round(float(vals.mean()), 2), "unit": "°C",
                            })
                n = _upsert_metrics(recs)
                total_imported += n
                files_processed += 1
                log_file("weather_daily.csv", "success", n, 0, val["missing_values"], val["duplicates_removed"], "Aggregated daily temperatures for India & Karnataka.")
        except Exception as exc:
            log_file("weather_daily.csv", "error", 0, 0, 0, 0, str(exc))

    # 5. gridindia_forecast_error_daily.csv & cea_coal_daily.csv (compact summaries)
    for fname, ds_name, cands, mname, unit in [
        ("gridindia_forecast_error_daily.csv", "forecast_error", ["mape", "error", "deviation"], "gridindia_forecast_error", "%"),
        ("cea_coal_daily.csv", "cea_coal", ["stock", "days", "coal", "requirement"], "coal_stock_metric", "Days / MT"),
    ]:
        p = os.path.join(raw_dir, fname)
        if os.path.exists(p):
            try:
                df = pd.read_csv(p, low_memory=False)
                date_col = find_col(df.columns, ["date", "timestamp"])
                val_col = find_col(df.columns, cands)
                if date_col and val_col and val_col != date_col:
                    val = validate_dataframe(df, date_col, [val_col])
                    cdf = val["df"]
                    cdf["_date"] = cdf[date_col].dt.date
                    recs = []
                    for d, grp in cdf.groupby("_date"):
                        vs = grp[val_col].dropna()
                        if len(vs):
                            recs.append({
                                "source_key": "grid_sentinel", "dataset_name": ds_name,
                                "region": "India", "period_date": d, "year": d.year, "month": d.month,
                                "metric_name": mname, "metric_value": round(float(vs.mean()), 3), "unit": unit,
                            })
                    n = _upsert_metrics(recs)
                    total_imported += n
                    files_processed += 1
                    log_file(fname, "success", n, 0, val["missing_values"], val["duplicates_removed"], f"Imported {val_col} -> {mname}.")
            except Exception as exc:
                log_file(fname, "error", 0, 0, 0, 0, str(exc))

    # Update DataSource metadata
    if source:
        source.file_count = files_processed
        source.record_count = ProcessedMetric.query.filter_by(source_key="grid_sentinel").count()
        source.date_range_text = (
            f"{min(all_dates)} to {max(all_dates)}" if all_dates else "No valid dates"
        )
        source.last_import_at = datetime.now(timezone.utc).replace(tzinfo=None)
        source.validation_status = "valid" if total_imported > 0 else "error"
        source.processing_status = "ready" if total_imported > 0 else "error"

    db.session.commit()
    return {
        "status": "success" if total_imported > 0 else "warning",
        "files_processed": files_processed,
        "imported": total_imported,
        "missing_values": total_missing,
        "duplicates_removed": total_dups,
    }
