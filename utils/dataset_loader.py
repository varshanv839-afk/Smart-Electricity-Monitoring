"""
Efficient Streaming Preprocessor & CSV Importer for Real Electricity Datasets.

Supports:
1. Official UCI ElectricityLoadDiagrams2011-2014 dataset (`LD2011_2014.txt`):
   - Semicolon-delimited (`;`), European decimal comma (`,`)
   - 15-minute measurement intervals (kW average power)
   - Energy conversion: kWh = kW * (15 / 60) = kW * 0.25
   - Streams directly from ZIP without loading the entire ~260 MB file into RAM

2. Custom historical electricity CSV imports (via Admin panel):
   - Flexible format: Date/Timestamp column + Power (kW) or Energy (kWh) column
   - Validates rows, aggregates into Daily & Monthly kWh, persists in SQLite
"""

import csv
import io
import os
import urllib.request
import zipfile
from collections import defaultdict
from datetime import date, datetime

from models import DatasetClient, DatasetDailyUsage, DatasetMonthlyUsage, db

UCI_DATASET_URL = (
    "https://archive.ics.uci.edu/ml/machine-learning-databases/00321/LD2011_2014.txt.zip"
)
UCI_FALLBACK_URL = (
    "https://archive.ics.uci.edu/static/public/321/electricityloaddiagrams20112014.zip"
)

# Representative real meters spanning low, moderate, and high demand in LD2011_2014.txt
DEFAULT_UCI_CLIENTS = [
    "MT_001",
    "MT_002",
    "MT_003",
    "MT_004",
    "MT_005",
    "MT_006",
    "MT_008",
    "MT_010",
    "MT_012",
    "MT_015",
    "MT_020",
    "MT_100",
]


def _parse_eu_float(raw: str) -> float:
    """Parse European comma-decimal or standard dot-decimal float safely."""
    s = raw.strip().strip('"')
    if not s:
        return 0.0
    if "," in s and "." not in s:
        s = s.replace(",", ".")
    elif "," in s and "." in s:
        s = s.replace(".", "").replace(",", ".")
    try:
        val = float(s)
        return val if val >= 0.0 else 0.0
    except ValueError:
        return 0.0


def download_uci_dataset(dest_dir: str, progress_cb=None) -> str:
    """Download the official UCI ElectricityLoadDiagrams2011-2014 ZIP archive."""
    os.makedirs(dest_dir, exist_ok=True)
    zip_path = os.path.join(dest_dir, "electricityloaddiagrams20112014.zip")
    if os.path.exists(zip_path) and os.path.getsize(zip_path) > 10 * 1024 * 1024:
        if progress_cb:
            progress_cb(f"Using cached dataset archive: {zip_path}")
        return zip_path

    last_err = None
    for url in (UCI_DATASET_URL, UCI_FALLBACK_URL):
        try:
            if progress_cb:
                progress_cb(f"Downloading UCI dataset from {url} ...")
            req = urllib.request.Request(
                url,
                headers={"User-Agent": "Mozilla/5.0 (SmartElectricityMonitoring VTU Project)"},
            )
            with urllib.request.urlopen(req, timeout=180) as resp, open(zip_path, "wb") as out:
                total = int(resp.headers.get("Content-Length") or 0)
                downloaded = 0
                next_report = 5 * 1024 * 1024
                chunk_size = 1024 * 256
                while True:
                    chunk = resp.read(chunk_size)
                    if not chunk:
                        break
                    out.write(chunk)
                    downloaded += len(chunk)
                    if progress_cb and downloaded >= next_report:
                        out.flush()
                        if total > 0:
                            pct = downloaded / total * 100
                            progress_cb(
                                f"  Downloaded {downloaded / (1024*1024):.1f} / {total / (1024*1024):.1f} MB ({pct:.0f}%)"
                            )
                        else:
                            progress_cb(f"  Downloaded {downloaded / (1024*1024):.1f} MB...")
                        next_report += 5 * 1024 * 1024
            last_err = None
            break
        except Exception as exc:
            last_err = exc
            if os.path.exists(zip_path):
                os.remove(zip_path)
            if progress_cb:
                progress_cb(f"  Mirror failed ({exc}), trying fallback...")

    if last_err is not None:
        raise last_err

    if progress_cb:
        progress_cb(f"Download complete: {os.path.getsize(zip_path)/(1024*1024):.1f} MB")
    return zip_path


def _store_aggregated_client(
    client_code: str,
    display_name: str,
    source: str,
    interval_minutes: int,
    daily_stats: dict,
) -> DatasetClient:
    """
    Persist aggregated daily and monthly records for a single client.
    daily_stats maps `date -> [sum_kwh, sum_kw, peak_kw, sample_count]`.
    """
    valid_dates = sorted(d for d, vals in daily_stats.items() if vals[3] > 0)
    if not valid_dates:
        raise ValueError(f"No valid readings found for client {client_code}.")

    # Upsert DatasetClient
    client = DatasetClient.query.filter_by(client_code=client_code).first()
    if client:
        DatasetDailyUsage.query.filter_by(client_id=client.id).delete()
        DatasetMonthlyUsage.query.filter_by(client_id=client.id).delete()
        db.session.flush()
    else:
        client = DatasetClient(
            client_code=client_code,
            display_name=display_name,
            source=source,
            interval_minutes=interval_minutes,
        )
        db.session.add(client)
        db.session.flush()

    client.display_name = display_name
    client.source = source
    client.interval_minutes = interval_minutes

    monthly_buckets = defaultdict(lambda: [0.0, 0.0, 0])  # (y,m)->[sum_kwh, peak_daily, days]
    daily_objects = []
    total_kwh = 0.0
    peak_daily_kwh = 0.0
    peak_date = None

    for d in valid_dates:
        sum_kwh, sum_kw, peak_kw, count = daily_stats[d]
        energy_kwh = round(sum_kwh, 3)
        avg_kw = round(sum_kw / count, 3) if count > 0 else 0.0
        peak_kw_r = round(peak_kw, 3)

        daily_objects.append(
            DatasetDailyUsage(
                client_id=client.id,
                usage_date=d,
                year=d.year,
                month=d.month,
                energy_kwh=energy_kwh,
                avg_power_kw=avg_kw,
                peak_power_kw=peak_kw_r,
                sample_count=count,
            )
        )

        total_kwh += energy_kwh
        if energy_kwh > peak_daily_kwh:
            peak_daily_kwh = energy_kwh
            peak_date = d

        mk = (d.year, d.month)
        monthly_buckets[mk][0] += energy_kwh
        if energy_kwh > monthly_buckets[mk][1]:
            monthly_buckets[mk][1] = energy_kwh
        monthly_buckets[mk][2] += 1

    db.session.bulk_save_objects(daily_objects)

    # Build monthly rows with exact MoM and YoY % changes
    sorted_months = sorted(monthly_buckets.keys())
    month_kwh_map = {mk: round(monthly_buckets[mk][0], 3) for mk in sorted_months}
    monthly_objects = []

    for idx, (y, m) in enumerate(sorted_months):
        m_kwh = month_kwh_map[(y, m)]
        peak_d = round(monthly_buckets[(y, m)][1], 3)
        days_cnt = monthly_buckets[(y, m)][2]
        avg_d = round(m_kwh / days_cnt, 3) if days_cnt > 0 else 0.0

        # Month-over-Month %
        mom_pct = None
        if idx > 0:
            prev_mk = sorted_months[idx - 1]
            prev_val = month_kwh_map[prev_mk]
            if prev_val > 0:
                mom_pct = round(((m_kwh - prev_val) / prev_val) * 100.0, 2)

        # Year-over-Year %
        yoy_pct = None
        last_yr_mk = (y - 1, m)
        if last_yr_mk in month_kwh_map and month_kwh_map[last_yr_mk] > 0:
            yoy_pct = round(
                ((m_kwh - month_kwh_map[last_yr_mk]) / month_kwh_map[last_yr_mk]) * 100.0,
                2,
            )

        monthly_objects.append(
            DatasetMonthlyUsage(
                client_id=client.id,
                year=y,
                month=m,
                energy_kwh=m_kwh,
                avg_daily_kwh=avg_d,
                peak_daily_kwh=peak_d,
                days_recorded=days_cnt,
                mom_change_pct=mom_pct,
                yoy_change_pct=yoy_pct,
            )
        )

    db.session.bulk_save_objects(monthly_objects)

    # Summary stats on client
    client.start_date = valid_dates[0]
    client.end_date = valid_dates[-1]
    client.record_days = len(valid_dates)
    client.total_kwh = round(total_kwh, 2)
    client.avg_daily_kwh = round(total_kwh / len(valid_dates), 2)
    client.avg_monthly_kwh = (
        round(total_kwh / len(sorted_months), 2) if sorted_months else 0.0
    )
    client.peak_daily_kwh = round(peak_daily_kwh, 2)
    client.peak_date = peak_date

    return client


def ingest_uci_zip(
    zip_path: str,
    selected_clients=None,
    skip_zero_leading_days: bool = True,
    progress_cb=None,
) -> dict:
    """
    Stream `LD2011_2014.txt` directly from the UCI zip archive, convert 15-minute
    average power (kW) into energy (kWh = kW * 0.25), aggregate daily & monthly,
    and persist into SQLite with minimal memory usage.
    """
    if selected_clients is None:
        selected_clients = DEFAULT_UCI_CLIENTS

    interval_hours = 15.0 / 60.0  # 0.25 hours per 15-minute interval
    # Map: client_code -> date -> [sum_kwh, sum_kw, peak_kw, count]
    stats = {
        code: defaultdict(lambda: [0.0, 0.0, 0.0, 0]) for code in selected_clients
    }

    rows_processed = 0
    rows_skipped = 0

    with zipfile.ZipFile(zip_path, "r") as zf:
        txt_names = [n for n in zf.namelist() if n.endswith(".txt")]
        if not txt_names:
            raise FileNotFoundError("LD2011_2014.txt not found inside ZIP archive.")
        target_file = txt_names[0]
        if progress_cb:
            progress_cb(f"Streaming {target_file} for {len(selected_clients)} real meters...")

        with zf.open(target_file, "r") as raw_stream:
            text_stream = io.TextIOWrapper(raw_stream, encoding="utf-8", errors="replace")
            header_line = text_stream.readline()
            headers = [h.strip().strip('"') for h in header_line.split(";")]

            # Resolve column indices for requested clients
            col_map = {}
            for code in selected_clients:
                if code in headers:
                    col_map[code] = headers.index(code)

            if not col_map:
                raise ValueError("None of the requested client codes were found in the dataset.")

            for line in text_stream:
                if not line.strip():
                    continue
                parts = line.split(";")
                if len(parts) < 2:
                    rows_skipped += 1
                    continue

                ts_raw = parts[0].strip().strip('"')
                try:
                    # Fast date extraction from "YYYY-MM-DD HH:MM:SS"
                    d_str = ts_raw[:10]
                    d_obj = date(int(d_str[0:4]), int(d_str[5:7]), int(d_str[8:10]))
                except (ValueError, IndexError):
                    rows_skipped += 1
                    continue

                rows_processed += 1
                for code, col_idx in col_map.items():
                    if col_idx >= len(parts):
                        continue
                    kw = _parse_eu_float(parts[col_idx])
                    kwh = kw * interval_hours
                    entry = stats[code][d_obj]
                    entry[0] += kwh
                    entry[1] += kw
                    if kw > entry[2]:
                        entry[2] = kw
                    entry[3] += 1

                if progress_cb and rows_processed % 35000 == 0:
                    progress_cb(f"  Processed {rows_processed:,} 15-min intervals...")

    if progress_cb:
        progress_cb(f"Finished streaming {rows_processed:,} rows ({rows_skipped} skipped). Storing aggregates...")

    imported_clients = []
    for code, daily_map in stats.items():
        if skip_zero_leading_days:
            # Trim leading inactive days (all 0 kWh before meter was connected)
            sorted_d = sorted(daily_map.keys())
            first_active = None
            for d in sorted_d:
                if daily_map[d][0] > 0.0:
                    first_active = d
                    break
            if first_active is None:
                continue
            daily_map = {d: v for d, v in daily_map.items() if d >= first_active}

        display_name = f"UCI Meter {code}"
        client = _store_aggregated_client(
            client_code=code,
            display_name=display_name,
            source="UCI_LD2011_2014",
            interval_minutes=15,
            daily_stats=daily_map,
        )
        imported_clients.append(client.client_code)

    db.session.commit()
    return {
        "rows_processed": rows_processed,
        "rows_skipped": rows_skipped,
        "clients_imported": imported_clients,
    }


def import_custom_csv(file_stream, client_code: str, display_name: str, value_unit: str = "kwh", interval_minutes: int = 15):
    """
    Import a user/admin-uploaded historical electricity CSV file.

    Supported layouts:
    - Any CSV with a date/timestamp column (first column, or named date/timestamp/datetime)
      and a numeric consumption column (second column, or named value/kw/kwh/units/consumption).
    - Auto-handles comma or semicolon delimiters and dot or European comma decimals.
    - If `value_unit == 'kw'`, converts power to energy using `kW * (interval_minutes / 60)`.
    """
    raw_bytes = file_stream.read()
    try:
        text = raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw_bytes.decode("latin-1", errors="replace")

    lines = [ln for ln in text.splitlines() if ln.strip()]
    if len(lines) < 2:
        raise ValueError("CSV file must contain a header row and at least one data row.")

    delimiter = ";" if lines[0].count(";") > lines[0].count(",") else ","
    reader = csv.reader(io.StringIO("\n".join(lines)), delimiter=delimiter)
    headers = [h.strip().lower().strip('"') for h in next(reader)]

    # Identify date column & value column
    date_idx = 0
    for i, h in enumerate(headers):
        if any(k in h for k in ("date", "time", "timestamp", "period")):
            date_idx = i
            break

    val_idx = 1 if len(headers) > 1 else 0
    for i, h in enumerate(headers):
        if i == date_idx:
            continue
        if any(k in h for k in ("kwh", "kw", "unit", "consum", "energy", "load", "value", "usage")):
            val_idx = i
            break

    factor = (interval_minutes / 60.0) if value_unit.lower() == "kw" else 1.0
    daily_stats = defaultdict(lambda: [0.0, 0.0, 0.0, 0])
    rows_imported = 0
    rows_skipped = 0

    date_formats = [
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y-%m-%d",
        "%d-%m-%Y %H:%M:%S",
        "%d-%m-%Y %H:%M",
        "%d-%m-%Y",
        "%d/%m/%Y %H:%M:%S",
        "%d/%m/%Y",
        "%Y/%m/%d",
        "%m/%d/%Y",
    ]

    for row in reader:
        if len(row) <= max(date_idx, val_idx):
            rows_skipped += 1
            continue
        raw_dt = row[date_idx].strip().strip('"')
        parsed_date = None
        for fmt in date_formats:
            try:
                parsed_date = datetime.strptime(raw_dt[:19], fmt).date()
                break
            except ValueError:
                continue
        if parsed_date is None and len(raw_dt) >= 10:
            try:
                parsed_date = date.fromisoformat(raw_dt[:10])
            except ValueError:
                pass
        if parsed_date is None:
            rows_skipped += 1
            continue

        val = _parse_eu_float(row[val_idx])
        kwh = val * factor
        kw = val if value_unit.lower() == "kw" else (val / (interval_minutes / 60.0))

        entry = daily_stats[parsed_date]
        entry[0] += kwh
        entry[1] += kw
        if kw > entry[2]:
            entry[2] = kw
        entry[3] += 1
        rows_imported += 1

    if rows_imported == 0:
        raise ValueError("No valid date/consumption rows could be parsed from the CSV file.")

    client = _store_aggregated_client(
        client_code=client_code.strip().upper().replace(" ", "_"),
        display_name=display_name.strip() or client_code,
        source="CSV_IMPORT",
        interval_minutes=interval_minutes,
        daily_stats=daily_stats,
    )
    db.session.commit()
    return {
        "client": client,
        "rows_imported": rows_imported,
        "rows_skipped": rows_skipped,
    }
