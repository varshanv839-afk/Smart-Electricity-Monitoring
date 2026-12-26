"""
Cross-source analytics helpers: Pearson correlation, monthly rollups,
calendar heatmaps, and state comparisons using real processed metrics.
"""

import numpy as np
from models import ProcessedMetric


def get_series(source_key: str, metric_name: str, region: str = None, dataset_name: str = None, year: int = None, limit: int = None):
    q = ProcessedMetric.query.filter_by(source_key=source_key, metric_name=metric_name)
    if region:
        q = q.filter_by(region=region)
    if dataset_name:
        q = q.filter_by(dataset_name=dataset_name)
    if year:
        q = q.filter_by(year=year)
    rows = q.order_by(ProcessedMetric.period_date.asc()).all()
    if limit and len(rows) > limit:
        rows = rows[-limit:]
    return rows


def pearson_correlation(rows_x: list, rows_y: list):
    """Compute real Pearson r between two date-aligned ProcessedMetric lists."""
    map_x = {r.period_date: float(r.metric_value) for r in rows_x}
    pairs = [(map_x[r.period_date], float(r.metric_value)) for r in rows_y if r.period_date in map_x]
    if len(pairs) < 5:
        return None, 0, []
    xs = np.array([p[0] for p in pairs])
    ys = np.array([p[1] for p in pairs])
    if np.std(xs) == 0 or np.std(ys) == 0:
        return None, len(pairs), []
    r_val = float(np.corrcoef(xs, ys)[0, 1])
    # Downsample scatter plot points cleanly to <= 200 for responsive Chart.js
    step = max(1, len(pairs) // 200)
    scatter = [{"x": round(pairs[i][0], 2), "y": round(pairs[i][1], 2)} for i in range(0, len(pairs), step)]
    return round(r_val, 3), len(pairs), scatter


def monthly_rollup(rows: list) -> dict:
    """Aggregate daily ProcessedMetric rows into YYYY-MM averages and sums."""
    buckets = {}
    for r in rows:
        key = f"{r.year}-{r.month:02d}"
        buckets.setdefault(key, []).append(float(r.metric_value))
    labels = sorted(buckets.keys())
    avgs = [round(sum(buckets[k]) / len(buckets[k]), 2) for k in labels]
    sums = [round(sum(buckets[k]), 2) for k in labels]
    return {"labels": labels, "avg": avgs, "sum": sums}
