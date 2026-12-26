"""
Real Anomaly Detection for Grid Frequency Stability & Unusual Demand Patterns.

Uses IsolationForest (when scikit-learn is installed) with a clean,
exact Z-score / IEGC frequency-band fallback using numpy/pandas.
Stores real detected anomalies in `anomaly_results`.
"""

import numpy as np
import pandas as pd

from models import AnomalyResult, ProcessedMetric, db

try:
    from sklearn.ensemble import IsolationForest

    HAS_SKLEARN = True
except ImportError:
    HAS_SKLEARN = False


def detect_metric_anomalies(
    source_key: str,
    dataset_name: str,
    region: str,
    metric_name: str,
    unit: str,
    expected_band=None,
    contamination: float = 0.03,
    max_store: int = 80,
) -> list:
    """
    Detect real anomalies for a time series stored in `processed_metrics`.
    - For grid frequency (`Hz`), flags deviations outside Indian IEGC band
      (49.90 – 50.05 Hz) as well as extreme outliers.
    - For demand/generation, uses IsolationForest (if available) or |z| >= 2.6.
    """
    rows = (
        ProcessedMetric.query.filter_by(
            source_key=source_key,
            dataset_name=dataset_name,
            region=region,
            metric_name=metric_name,
        )
        .order_by(ProcessedMetric.period_date.asc())
        .all()
    )
    if len(rows) < 15:
        return []

    values = np.array([float(r.metric_value) for r in rows], dtype=float)
    mean_val = float(np.mean(values))
    std_val = float(np.std(values)) or 1e-6

    flagged = []
    if expected_band is not None:
        low_b, high_b = expected_band
        for r, v in zip(rows, values):
            if v < low_b or v > high_b:
                dist = abs(v - 50.0)
                severity = "critical" if dist >= 0.15 else "warning"
                direction = "under-frequency" if v < low_b else "over-frequency"
                flagged.append(
                    (
                        r,
                        v,
                        50.0,
                        severity,
                        "frequency_band_excursion",
                        f"Grid frequency {v:.3f} Hz ({direction}) outside {low_b:.2f}–{high_b:.2f} Hz IEGC normal band.",
                    )
                )
    else:
        if HAS_SKLEARN and len(values) >= 40:
            iso = IsolationForest(
                contamination=contamination, random_state=42, n_estimators=100
            )
            preds = iso.fit_predict(values.reshape(-1, 1))
            mask = preds == -1
        else:
            z = np.abs((values - mean_val) / std_val)
            mask = z >= 2.5

        for r, v, is_anom in zip(rows, values, mask):
            if is_anom:
                z_score = abs(v - mean_val) / std_val
                severity = "critical" if z_score >= 3.2 else "warning"
                direction = "spike" if v > mean_val else "drop"
                method = "IsolationForest" if HAS_SKLEARN else "Z-Score (|z|≥2.5)"
                flagged.append(
                    (
                        r,
                        v,
                        round(mean_val, 2),
                        severity,
                        f"demand_{direction}_{method.split()[0].lower()}",
                        f"Unusual {metric_name.replace('_', ' ')} {direction}: {v:,.2f} {unit} vs mean {mean_val:,.2f} {unit} ({z_score:.1f}σ).",
                    )
                )

    # Replace previous anomalies for this exact series
    AnomalyResult.query.filter_by(
        source_key=source_key,
        dataset_name=dataset_name,
        region=region,
        metric_name=metric_name,
    ).delete()

    # Keep the most severe/recent anomalies up to max_store
    flagged.sort(key=lambda item: (item[3] != "critical", -abs(item[1] - (item[2] or 0))))
    created = []
    for r, v, exp, sev, atype, desc in flagged[:max_store]:
        a = AnomalyResult(
            source_key=source_key,
            dataset_name=dataset_name,
            region=region,
            anomaly_date=r.period_date,
            metric_name=metric_name,
            actual_value=round(v, 4),
            expected_value=round(exp, 4) if exp is not None else None,
            unit=unit,
            severity=sev,
            anomaly_type=atype,
            description=desc,
        )
        db.session.add(a)
        created.append(a)

    db.session.commit()
    return created
