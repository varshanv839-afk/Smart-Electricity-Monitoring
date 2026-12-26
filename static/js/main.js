/**
 * Smart Electricity Bill Monitoring System - Common JS Helpers
 */

document.addEventListener("DOMContentLoaded", () => {
    // Mobile sidebar toggle
    const toggleBtn = document.getElementById("sidebarToggle");
    const sidebar = document.getElementById("appSidebar");
    const backdrop = document.getElementById("sidebarBackdrop");

    if (toggleBtn && sidebar && backdrop) {
        const closeSidebar = () => {
            sidebar.classList.remove("show");
            backdrop.classList.remove("show");
        };
        toggleBtn.addEventListener("click", () => {
            sidebar.classList.toggle("show");
            backdrop.classList.toggle("show");
        });
        backdrop.addEventListener("click", closeSidebar);
    }

    // Auto-dismiss non-danger flash messages after 5 seconds
    document.querySelectorAll(".alert-auto-dismiss").forEach((el) => {
        setTimeout(() => {
            try {
                const bsAlert = bootstrap.Alert.getOrCreateInstance(el);
                bsAlert.close();
            } catch (_) {
                el.remove();
            }
        }, 5000);
    });

    // Live meter reading unit & bill calculation preview
    const prevInput = document.getElementById("previous_reading");
    const currInput = document.getElementById("current_reading");
    const previewUnits = document.getElementById("previewUnits");
    const previewEnergy = document.getElementById("previewEnergy");
    const previewFixed = document.getElementById("previewFixed");
    const previewTax = document.getElementById("previewTax");
    const previewTotal = document.getElementById("previewTotal");
    const previewStatus = document.getElementById("previewStatus");
    const previewSlabsBody = document.getElementById("previewSlabsBody");

    if (prevInput && currInput && previewUnits) {
        let debounceTimer = null;

        const updatePreview = () => {
            const prev = parseFloat(prevInput.value);
            const curr = parseFloat(currInput.value);

            if (isNaN(prev) || isNaN(curr)) {
                previewUnits.textContent = "0.00 kWh";
                previewTotal.textContent = "₹0.00";
                if (previewStatus) {
                    previewStatus.textContent = "Enter both meter readings to preview bill.";
                    previewStatus.className = "small text-muted mt-2";
                }
                return;
            }

            if (curr < prev) {
                previewUnits.textContent = "Invalid";
                previewTotal.textContent = "—";
                if (previewEnergy) previewEnergy.textContent = "—";
                if (previewFixed) previewFixed.textContent = "—";
                if (previewTax) previewTax.textContent = "—";
                if (previewStatus) {
                    previewStatus.textContent = "Current reading must be ≥ previous reading.";
                    previewStatus.className = "small text-danger fw-semibold mt-2";
                }
                if (previewSlabsBody) previewSlabsBody.innerHTML = "";
                return;
            }

            const units = +(curr - prev).toFixed(2);
            previewUnits.textContent = `${units.toFixed(2)} kWh`;
            if (previewStatus) {
                previewStatus.textContent = "Calculating using active tariff slabs...";
                previewStatus.className = "small text-primary mt-2";
            }

            clearTimeout(debounceTimer);
            debounceTimer = setTimeout(() => {
                fetch(`/api/calculate-bill?units=${encodeURIComponent(units)}`)
                    .then((res) => res.json())
                    .then((data) => {
                        if (data.error) return;
                        if (previewEnergy) previewEnergy.textContent = `₹${data.energy_charge.toFixed(2)}`;
                        if (previewFixed) previewFixed.textContent = `₹${data.fixed_charge.toFixed(2)}`;
                        if (previewTax) previewTax.textContent = `₹${data.tax_amount.toFixed(2)}`;
                        previewTotal.textContent = `₹${data.total_amount.toFixed(2)}`;
                        if (previewStatus) {
                            previewStatus.textContent = `Avg Rate: ₹${data.avg_rate.toFixed(2)}/unit • Highest Slab: ${data.highest_slab}`;
                            previewStatus.className = "small text-success fw-semibold mt-2";
                        }
                        if (previewSlabsBody) {
                            previewSlabsBody.innerHTML = data.breakdown
                                .map(
                                    (s) => `
                                    <tr>
                                        <td>${s.name}</td>
                                        <td class="text-end">${s.units.toFixed(2)}</td>
                                        <td class="text-end">₹${s.rate.toFixed(2)}</td>
                                        <td class="text-end fw-semibold">₹${s.amount.toFixed(2)}</td>
                                    </tr>`
                                )
                                .join("");
                        }
                    })
                    .catch(() => {
                        if (previewStatus) {
                            previewStatus.textContent = "Unable to fetch preview right now.";
                            previewStatus.className = "small text-muted mt-2";
                        }
                    });
            }, 180);
        };

        prevInput.addEventListener("input", updatePreview);
        currInput.addEventListener("input", updatePreview);
        if (prevInput.value && currInput.value) updatePreview();
    }

    // Tariff Simulator (Admin Tariffs page)
    const simInput = document.getElementById("simulatorUnits");
    const simBtn = document.getElementById("runSimulatorBtn");
    const simResult = document.getElementById("simulatorResult");

    if (simInput && simBtn && simResult) {
        const runSim = () => {
            const units = parseFloat(simInput.value);
            if (isNaN(units) || units < 0) {
                simResult.innerHTML = `<div class="text-danger small fw-semibold">Enter a valid non-negative number of units.</div>`;
                return;
            }
            fetch(`/api/calculate-bill?units=${encodeURIComponent(units)}`)
                .then((res) => res.json())
                .then((data) => {
                    const rows = data.breakdown
                        .map(
                            (b) => `<tr>
                                <td>${b.name} <span class="text-muted small">(${b.range_label})</span></td>
                                <td class="text-end">${b.units.toFixed(2)}</td>
                                <td class="text-end">₹${b.rate.toFixed(2)}</td>
                                <td class="text-end fw-semibold">₹${b.amount.toFixed(2)}</td>
                            </tr>`
                        )
                        .join("");
                    simResult.innerHTML = `
                        <div class="table-responsive mt-3">
                            <table class="table table-sm table-modern mb-2">
                                <thead>
                                    <tr>
                                        <th>Tariff Slab</th>
                                        <th class="text-end">Units</th>
                                        <th class="text-end">Rate</th>
                                        <th class="text-end">Amount</th>
                                    </tr>
                                </thead>
                                <tbody>${rows}</tbody>
                            </table>
                        </div>
                        <div class="d-flex flex-wrap justify-content-between align-items-center pt-2 border-top small">
                            <div>Energy: <strong>₹${data.energy_charge.toFixed(2)}</strong> &bull; Fixed: <strong>₹${data.fixed_charge.toFixed(2)}</strong> &bull; Duty (${data.duty_percent}%): <strong>₹${data.tax_amount.toFixed(2)}</strong></div>
                            <div class="fs-5 fw-bold text-primary">Total: ₹${data.total_amount.toFixed(2)}</div>
                        </div>`;
                });
        };
        simBtn.addEventListener("click", runSim);
        simInput.addEventListener("keydown", (e) => {
            if (e.key === "Enter") {
                e.preventDefault();
                runSim();
            }
        });
        runSim();
    }

    // Confirm delete forms
    document.querySelectorAll("form[data-confirm]").forEach((form) => {
        form.addEventListener("submit", (e) => {
            if (!confirm(form.getAttribute("data-confirm"))) {
                e.preventDefault();
            }
        });
    });
});
