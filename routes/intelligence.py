"""
Multi-Source Electricity Intelligence Dashboards & Data Credits Blueprint.

Separate dashboards respecting original measurement levels:
- /intelligence/national   -> Source A (Mendeley) + Source C (Grid-Sentinel)
- /intelligence/karnataka  -> Source B (Zenodo) + Source C (Grid-Sentinel state/weather)
- /intelligence/bescom     -> Source D (BESCOM OpenCity Bengaluru)
- /intelligence/credits    -> Data Sources, Licensing (CC BY 4.0 / CC BY-SA 4.0) & Attribution
"""

import json

from flask import Blueprint, jsonify, render_template, request

from models import AnomalyResult, DataSource, ForecastResult, ProcessedMetric, db
from utils.analytics import get_series, monthly_rollup, pearson_correlation
from utils.data_standardization import ensure_data_sources_registered

intel_bp = Blueprint("intelligence", __name__, url_prefix="/intelligence")


def _safe_json(raw: str):
    try:
        return json.loads(raw or "[]")
    except (TypeError, ValueError):
        return []


@intel_bp.route("/national")
def national():
    ensure_data_sources_registered()
    year_filter = request.args.get("year", type=int)

    # Available years from Grid-Sentinel national data
    years = sorted(
        {
            r[0]
            for r in db.session.query(ProcessedMetric.year)
            .filter(ProcessedMetric.source_key.in_(["grid_sentinel", "mendeley"]))
            .filter(ProcessedMetric.region == "India")
            .distinct()
            .all()
        }
    )

    gs_source = DataSource.query.filter_by(source_key="grid_sentinel").first()
    md_source = DataSource.query.filter_by(source_key="mendeley").first()

    # Latest summary metrics (real values only)
    demand_rows = get_series("grid_sentinel", "national_demand_mw", "India", year=year_filter)
    energy_rows = get_series("grid_sentinel", "energy_met_mu", "India", year=year_filter)
    freq_rows = get_series("grid_sentinel", "scada_freq_avg_hz", "India", year=year_filter)
    if not freq_rows:
        freq_rows = get_series("grid_sentinel", "grid_frequency_hz", "India", year=year_filter)

    solar_rows = get_series("grid_sentinel", "solar_gen_mu", "India", year=year_filter)
    wind_rows = get_series("grid_sentinel", "wind_gen_mu", "India", year=year_filter)

    anomalies = (
        AnomalyResult.query.filter_by(source_key="grid_sentinel", region="India")
        .order_by(AnomalyResult.anomaly_date.desc())
        .limit(12)
        .all()
    )
    forecast = (
        ForecastResult.query.filter_by(region="India")
        .order_by(ForecastResult.trained_at.desc())
        .first()
    )

    latest_demand = demand_rows[-1].metric_value if demand_rows else None
    peak_demand = max((r.metric_value for r in demand_rows), default=None)
    avg_energy = round(sum(r.metric_value for r in energy_rows) / len(energy_rows), 2) if energy_rows else None
    avg_freq = round(sum(r.metric_value for r in freq_rows) / len(freq_rows), 4) if freq_rows else None

    return render_template(
        "intelligence/national.html",
        years=years,
        selected_year=year_filter,
        gs_source=gs_source,
        md_source=md_source,
        latest_demand=latest_demand,
        peak_demand=peak_demand,
        avg_energy=avg_energy,
        avg_freq=avg_freq,
        has_solar=bool(solar_rows),
        has_wind=bool(wind_rows),
        anomalies=anomalies,
        forecast=forecast,
        forecast_points=_safe_json(forecast.forecast_json) if forecast else [],
        eval_points=_safe_json(forecast.eval_json) if forecast else [],
    )


@intel_bp.route("/karnataka")
def karnataka():
    ensure_data_sources_registered()
    year_filter = request.args.get("year", type=int)

    # Prefer Zenodo for Karnataka if loaded, else Grid-Sentinel study3_states
    zen_ka = get_series("zenodo", "energy_met_mu", "Karnataka")
    primary_source = "zenodo" if zen_ka else "grid_sentinel"
    energy_metric = "energy_met_mu" if zen_ka else "state_energy_met_mu"
    peak_metric = "peak_met_mw" if zen_ka else "state_peak_met_mw"
    short_metric = "peak_unmet_mw" if zen_ka else "state_shortage_mu"

    ka_energy = get_series(primary_source, energy_metric, "Karnataka", year=year_filter)
    ka_peak = get_series(primary_source, peak_metric, "Karnataka", year=year_filter)
    ka_short = get_series(primary_source, short_metric, "Karnataka", year=year_filter)

    # Weather correlation (real Pearson r)
    ka_temp = get_series("zenodo", "temp_c", "Karnataka", year=year_filter) or get_series(
        "grid_sentinel", "avg_temp_c", "Karnataka", year=year_filter
    ) or get_series("grid_sentinel", "avg_temp_c", "India", year=year_filter)
    corr_r, corr_n, scatter = pearson_correlation(ka_temp, ka_energy)

    years = sorted(
        {
            r[0]
            for r in db.session.query(ProcessedMetric.year)
            .filter_by(region="Karnataka")
            .distinct()
            .all()
        }
    )

    # State-wise average energy comparison
    state_rows = (
        db.session.query(
            ProcessedMetric.region,
            db.func.avg(ProcessedMetric.metric_value).label("avg_val"),
            db.func.max(ProcessedMetric.metric_value).label("max_val"),
            db.func.count(ProcessedMetric.id).label("cnt"),
        )
        .filter(
            ProcessedMetric.source_key == primary_source,
            ProcessedMetric.metric_name == energy_metric,
            ProcessedMetric.region != "India",
        )
        .group_by(ProcessedMetric.region)
        .order_by(db.desc("avg_val"))
        .all()
    )

    forecast = (
        ForecastResult.query.filter_by(region="Karnataka")
        .order_by(ForecastResult.trained_at.desc())
        .first()
    )

    avg_energy = round(sum(r.metric_value for r in ka_energy) / len(ka_energy), 2) if ka_energy else None
    max_peak = round(max((r.metric_value for r in ka_peak), default=0), 1) if ka_peak else None

    return render_template(
        "intelligence/karnataka.html",
        primary_source=primary_source,
        years=years,
        selected_year=year_filter,
        avg_energy=avg_energy,
        max_peak=max_peak,
        record_days=len(ka_energy),
        corr_r=corr_r,
        corr_n=corr_n,
        state_rows=state_rows,
        forecast=forecast,
        forecast_points=_safe_json(forecast.forecast_json) if forecast else [],
        zen_source=DataSource.query.filter_by(source_key="zenodo").first(),
        gs_source=DataSource.query.filter_by(source_key="grid_sentinel").first(),
    )


@intel_bp.route("/bescom")
def bescom():
    ensure_data_sources_registered()
    source = DataSource.query.filter_by(source_key="bescom").first()
    metrics = (
        ProcessedMetric.query.filter_by(source_key="bescom")
        .order_by(ProcessedMetric.dataset_name.asc(), ProcessedMetric.period_date.asc())
        .all()
    )
    grouped = {}
    for m in metrics:
        grouped.setdefault(m.dataset_name, []).append(m)
    return render_template(
        "intelligence/bescom.html",
        source=source,
        grouped=grouped,
        has_data=bool(metrics),
    )


@intel_bp.route("/credits")
def credits():
    ensure_data_sources_registered()
    sources = DataSource.query.order_by(DataSource.id.asc()).all()
    return render_template("intelligence/credits.html", sources=sources)


@intel_bp.route("/api/national")
def api_national():
    year_filter = request.args.get("year", type=int)
    demand = get_series("grid_sentinel", "national_demand_mw", "India", year=year_filter, limit=180)
    energy = get_series("grid_sentinel", "energy_met_mu", "India", year=year_filter, limit=180)
    solar = get_series("grid_sentinel", "solar_gen_mu", "India", year=year_filter, limit=180)
    wind = get_series("grid_sentinel", "wind_gen_mu", "India", year=year_filter, limit=180)
    hydro = get_series("grid_sentinel", "hydro_gen_mu", "India", year=year_filter, limit=180)
    thermal = get_series("grid_sentinel", "thermal_gen_mu", "India", year=year_filter, limit=180)
    freq = get_series("grid_sentinel", "scada_freq_avg_hz", "India", year=year_filter, limit=180)
    if not freq:
        freq = get_series("grid_sentinel", "grid_frequency_hz", "India", year=year_filter, limit=180)

    forecast = ForecastResult.query.filter_by(region="India").order_by(ForecastResult.trained_at.desc()).first()

    return jsonify(
        {
            "demand": {"labels": [r.period_date.isoformat() for r in demand], "values": [r.metric_value for r in demand]},
            "energy": {"labels": [r.period_date.isoformat() for r in energy], "values": [r.metric_value for r in energy]},
            "mix": {
                "labels": [r.period_date.isoformat() for r in solar or hydro or thermal],
                "solar": [r.metric_value for r in solar],
                "wind": [r.metric_value for r in wind],
                "hydro": [r.metric_value for r in hydro],
                "thermal": [r.metric_value for r in thermal],
            },
            "frequency": {"labels": [r.period_date.isoformat() for r in freq], "values": [r.metric_value for r in freq]},
            "forecast": {
                "eval": _safe_json(forecast.eval_json) if forecast else [],
                "future": _safe_json(forecast.forecast_json) if forecast else [],
            },
        }
    )


@intel_bp.route("/api/karnataka")
def api_karnataka():
    year_filter = request.args.get("year", type=int)
    zen_ka = get_series("zenodo", "energy_met_mu", "Karnataka")
    primary_source = "zenodo" if zen_ka else "grid_sentinel"
    energy_metric = "energy_met_mu" if zen_ka else "state_energy_met_mu"
    peak_metric = "peak_met_mw" if zen_ka else "state_peak_met_mw"

    ka_energy = get_series(primary_source, energy_metric, "Karnataka", year=year_filter, limit=180)
    ka_peak = get_series(primary_source, peak_metric, "Karnataka", year=year_filter, limit=180)
    ka_temp = get_series("zenodo", "temp_c", "Karnataka", year=year_filter) or get_series(
        "grid_sentinel", "avg_temp_c", "Karnataka", year=year_filter
    ) or get_series("grid_sentinel", "avg_temp_c", "India", year=year_filter)
    corr_r, corr_n, scatter = pearson_correlation(ka_temp, ka_energy)

    state_rows = (
        db.session.query(
            ProcessedMetric.region,
            db.func.avg(ProcessedMetric.metric_value).label("avg_val"),
        )
        .filter(
            ProcessedMetric.source_key == primary_source,
            ProcessedMetric.metric_name == energy_metric,
            ProcessedMetric.region != "India",
        )
        .group_by(ProcessedMetric.region)
        .order_by(db.desc("avg_val"))
        .all()
    )

    return jsonify(
        {
            "energy": {"labels": [r.period_date.isoformat() for r in ka_energy], "values": [r.metric_value for r in ka_energy]},
            "peak": {"labels": [r.period_date.isoformat() for r in ka_peak], "values": [r.metric_value for r in ka_peak]},
            "weather_scatter": scatter,
            "corr_r": corr_r,
            "states": {
                "labels": [r[0] for r in state_rows],
                "values": [round(float(r[1]), 2) for r in state_rows],
            },
        }
    )
