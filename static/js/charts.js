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
