/**
 * Reusable Chart.js builders for Smart Electricity Bill Monitoring System
 */

const SEB_COLORS = {
    blue: "#0f4c81",
    blueLight: "#1d6fb8",
    blueFill: "rgba(29, 111, 184, 0.14)",
    green: "#10b981",
    greenDark: "#059669",
    greenFill: "rgba(16, 185, 129, 0.16)",
    amber: "#f59e0b",
    red: "#ef4444",
    slate: "#64748b",
    grid: "rgba(148, 163, 184, 0.22)",
};

function renderUnitsBarChart(canvasId, labels, units, budgetLine = null) {
    const ctx = document.getElementById(canvasId);
    if (!ctx || typeof Chart === "undefined") return null;

    const datasets = [
        {
            type: "bar",
            label: "Units Consumed (kWh)",
            data: units,
            backgroundColor: units.map((u, idx) =>
                budgetLine && u > budgetLine[idx]
                    ? "rgba(239, 68, 68, 0.80)"
                    : "rgba(29, 111, 184, 0.85)"
            ),
            borderRadius: 7,
            maxBarThickness: 42,
        },
    ];

    if (budgetLine && budgetLine.length) {
        datasets.push({
            type: "line",
            label: "Monthly Target (kWh)",
            data: budgetLine,
            borderColor: SEB_COLORS.green,
            borderWidth: 2,
            borderDash: [6, 5],
            pointRadius: 0,
            fill: false,
            tension: 0,
        });
    }

    return new Chart(ctx, {
        data: { labels, datasets },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            interaction: { mode: "index", intersect: false },
            plugins: {
                legend: { position: "top", labels: { usePointStyle: true, boxWidth: 8 } },
                tooltip: {
                    callbacks: {
                        label: (c) => `${c.dataset.label}: ${Number(c.raw).toFixed(1)} kWh`,
                    },
                },
            },
            scales: {
                x: { grid: { display: false } },
                y: {
                    beginAtZero: true,
                    grid: { color: SEB_COLORS.grid },
                    title: { display: true, text: "Units (kWh)" },
                },
            },
        },
    });
}

function renderBillLineChart(canvasId, labels, bills) {
    const ctx = document.getElementById(canvasId);
    if (!ctx || typeof Chart === "undefined") return null;

    return new Chart(ctx, {
        type: "line",
        data: {
            labels,
            datasets: [
                {
                    label: "Monthly Bill (₹)",
                    data: bills,
                    borderColor: SEB_COLORS.greenDark,
                    backgroundColor: SEB_COLORS.greenFill,
                    borderWidth: 2.5,
                    fill: true,
                    tension: 0.35,
                    pointRadius: 4,
                    pointHoverRadius: 6,
                    pointBackgroundColor: "#fff",
                    pointBorderColor: SEB_COLORS.greenDark,
                    pointBorderWidth: 2,
                },
            ],
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            plugins: {
                legend: { position: "top", labels: { usePointStyle: true, boxWidth: 8 } },
                tooltip: {
                    callbacks: {
                        label: (c) => `Bill: ₹${Number(c.raw).toFixed(2)}`,
                    },
                },
            },
            scales: {
                x: { grid: { display: false } },
                y: {
                    beginAtZero: true,
                    grid: { color: SEB_COLORS.grid },
                    ticks: { callback: (v) => `₹${v}` },
                },
            },
        },
    });
}

function renderDualComparisonChart(canvasId, labels, units, bills) {
    const ctx = document.getElementById(canvasId);
    if (!ctx || typeof Chart === "undefined") return null;

    return new Chart(ctx, {
        data: {
            labels,
            datasets: [
                {
                    type: "bar",
                    label: "Units Consumed (kWh)",
                    data: units,
                    backgroundColor: "rgba(15, 76, 129, 0.82)",
                    borderRadius: 6,
                    yAxisID: "yUnits",
                    maxBarThickness: 38,
                },
                {
                    type: "line",
                    label: "Bill Amount (₹)",
                    data: bills,
                    borderColor: SEB_COLORS.green,
                    backgroundColor: SEB_COLORS.green,
                    borderWidth: 2.5,
                    tension: 0.32,
                    yAxisID: "yBills",
                    pointRadius: 4,
                },
            ],
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            interaction: { mode: "index", intersect: false },
            plugins: {
                legend: { position: "top", labels: { usePointStyle: true, boxWidth: 8 } },
            },
            scales: {
                x: { grid: { display: false } },
                yUnits: {
                    type: "linear",
                    position: "left",
                    beginAtZero: true,
                    grid: { color: SEB_COLORS.grid },
                    title: { display: true, text: "Units (kWh)" },
                },
                yBills: {
                    type: "linear",
                    position: "right",
                    beginAtZero: true,
                    grid: { drawOnChartArea: false },
                    title: { display: true, text: "Amount (₹)" },
                    ticks: { callback: (v) => `₹${v}` },
                },
            },
        },
    });
}

function renderSlabDoughnutChart(canvasId, labels, amounts) {
    const ctx = document.getElementById(canvasId);
    if (!ctx || typeof Chart === "undefined") return null;

    return new Chart(ctx, {
        type: "doughnut",
        data: {
            labels,
            datasets: [
                {
                    data: amounts,
                    backgroundColor: [
                        "#10b981",
                        "#1d6fb8",
                        "#0f4c81",
                        "#f59e0b",
                        "#ef4444",
                    ],
                    borderWidth: 2,
                    borderColor: "#ffffff",
                },
            ],
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            cutout: "66%",
            plugins: {
                legend: { position: "bottom", labels: { usePointStyle: true, boxWidth: 9 } },
                tooltip: {
                    callbacks: {
                        label: (c) => `${c.label}: ₹${Number(c.raw).toFixed(2)}`,
                    },
                },
            },
        },
    });
}

function renderHistoricalMonthlyForecastChart(canvasId, monthly, forecast) {
    const ctx = document.getElementById(canvasId);
    if (!ctx || typeof Chart === "undefined") return null;

    const allLabels = [...monthly.labels, ...forecast.labels];
    const actualData = [...monthly.kwh, ...forecast.labels.map(() => null)];
    const avgLine = [...monthly.avg_line, ...forecast.labels.map(() => null)];
    const forecastData = [
        ...monthly.kwh.slice(0, -1).map(() => null),
        monthly.kwh.length ? monthly.kwh[monthly.kwh.length - 1] : null,
        ...forecast.kwh,
    ];

    return new Chart(ctx, {
        type: "line",
        data: {
            labels: allLabels,
            datasets: [
                {
                    label: "Actual Consumption (kWh)",
                    data: actualData,
                    borderColor: SEB_COLORS.blue,
                    backgroundColor: SEB_COLORS.blueFill,
                    borderWidth: 2.5,
                    fill: true,
                    tension: 0.28,
                    pointRadius: 3,
                    pointHoverRadius: 5,
                },
                {
                    label: "Period Average (kWh)",
                    data: avgLine,
                    borderColor: SEB_COLORS.slate,
                    borderWidth: 1.5,
                    borderDash: [5, 5],
                    pointRadius: 0,
                    fill: false,
                },
                {
                    label: "Forecasted Next 3 Mos (kWh)",
                    data: forecastData,
                    borderColor: SEB_COLORS.green,
                    backgroundColor: SEB_COLORS.greenFill,
                    borderWidth: 2.5,
                    borderDash: [6, 4],
                    fill: true,
                    tension: 0.25,
                    pointRadius: 4,
                    pointBackgroundColor: "#fff",
                    pointBorderColor: SEB_COLORS.green,
                    pointBorderWidth: 2,
                },
            ],
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            interaction: { mode: "index", intersect: false },
            plugins: {
                legend: { position: "top", labels: { usePointStyle: true, boxWidth: 8 } },
                tooltip: {
                    callbacks: {
                        label: (c) =>
                            c.raw !== null
                                ? `${c.dataset.label}: ${Number(c.raw).toLocaleString(undefined, { maximumFractionDigits: 1 })} kWh`
                                : null,
                    },
                },
            },
            scales: {
                x: { grid: { display: false }, ticks: { maxRotation: 45, autoSkip: true, maxTicksLimit: 18 } },
                y: {
                    beginAtZero: true,
                    grid: { color: SEB_COLORS.grid },
                    title: { display: true, text: "Energy (kWh)" },
                },
            },
        },
    });
}

function renderYoYComparisonChart(canvasId, months, seriesByYear) {
    const ctx = document.getElementById(canvasId);
    if (!ctx || typeof Chart === "undefined") return null;

    const palette = ["#94a3b8", "#3b82f6", "#0f4c81", "#10b981", "#f59e0b"];
    const years = Object.keys(seriesByYear).sort();
    const datasets = years.map((yr, idx) => ({
        label: yr,
        data: seriesByYear[yr],
        borderColor: palette[idx % palette.length],
        backgroundColor: palette[idx % palette.length],
        borderWidth: idx === years.length - 1 ? 3 : 2,
        tension: 0.3,
        spanGaps: true,
        pointRadius: idx === years.length - 1 ? 4 : 2.5,
    }));

    return new Chart(ctx, {
        type: "line",
        data: { labels: months, datasets },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            interaction: { mode: "index", intersect: false },
            plugins: {
                legend: { position: "top", labels: { usePointStyle: true, boxWidth: 8 } },
                tooltip: {
                    callbacks: {
                        label: (c) =>
                            c.raw !== null
                                ? `${c.dataset.label}: ${Number(c.raw).toLocaleString(undefined, { maximumFractionDigits: 1 })} kWh`
                                : null,
                    },
                },
            },
            scales: {
                x: { grid: { display: false } },
                y: {
                    beginAtZero: true,
                    grid: { color: SEB_COLORS.grid },
                    title: { display: true, text: "kWh" },
                },
            },
        },
    });
}

function renderDailyTrendChart(canvasId, labels, dailyKwh, peakKw = null) {
    const ctx = document.getElementById(canvasId);
    if (!ctx || typeof Chart === "undefined") return null;

    const datasets = [
        {
            label: "Daily Energy (kWh)",
            data: dailyKwh,
            borderColor: SEB_COLORS.blueLight,
            backgroundColor: SEB_COLORS.blueFill,
            borderWidth: 2,
            fill: true,
            tension: 0.25,
            pointRadius: 1.5,
            pointHoverRadius: 4,
            yAxisID: "y",
        },
    ];

    if (peakKw && peakKw.length) {
        datasets.push({
            label: "Peak Power (kW)",
            data: peakKw,
            borderColor: SEB_COLORS.amber,
            borderWidth: 1.5,
            borderDash: [4, 4],
            fill: false,
            tension: 0.25,
            pointRadius: 0,
            yAxisID: "y1",
        });
    }

    return new Chart(ctx, {
        type: "line",
        data: { labels, datasets },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            interaction: { mode: "index", intersect: false },
            plugins: {
                legend: { position: "top", labels: { usePointStyle: true, boxWidth: 8 } },
            },
            scales: {
                x: { grid: { display: false }, ticks: { maxTicksLimit: 12 } },
                y: {
                    type: "linear",
                    position: "left",
                    beginAtZero: true,
                    grid: { color: SEB_COLORS.grid },
                    title: { display: true, text: "Daily kWh" },
                },
                y1: {
                    type: "linear",
                    position: "right",
                    beginAtZero: true,
                    grid: { drawOnChartArea: false },
                    title: { display: true, text: "Peak kW" },
                },
            },
        },
    });
}
