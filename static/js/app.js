(() => {
    const PIE_COLORS = ["#2563eb", "#ef4444", "#10b981", "#f59e0b", "#8b5cf6", "#06b6d4", "#ec4899", "#6366f1", "#64748b"];
    const charts = { pie: null, bar: null, line: null, pm: null };

    function formatINR(value) {
        return new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 2 }).format(Number(value || 0));
    }

    function escapeHtml(text) {
        const div = document.createElement("div");
        div.textContent = String(text ?? "");
        return div.innerHTML;
    }

    function toggleEmpty(id, isEmpty) {
        const el = document.getElementById(id);
        if (el) el.classList.toggle("d-none", !isEmpty);
    }

    function renderPieChart(canvasId, emptyId, dist) {
        const canvas = document.getElementById(canvasId);
        if (!canvas || typeof Chart === "undefined") return;
        const labels = dist?.labels || [], amounts = dist?.amounts || [], percentages = dist?.percentages || [];
        const isEmpty = labels.length === 0 || amounts.every((v) => Number(v) === 0);
        toggleEmpty(emptyId, isEmpty);
        if (charts.pie) { charts.pie.destroy(); charts.pie = null; }
        if (isEmpty) return;

        charts.pie = new Chart(canvas.getContext("2d"), {
            type: "doughnut",
            data: {
                labels,
                datasets: [{ data: amounts, backgroundColor: labels.map((_, i) => PIE_COLORS[i % PIE_COLORS.length]), borderWidth: 2, borderColor: "#fff" }],
            },
            options: {
                responsive: true, maintainAspectRatio: false, cutout: "60%",
                plugins: {
                    legend: { position: "bottom", labels: { usePointStyle: true, padding: 12, font: { size: 12 } } },
                    tooltip: { callbacks: { label: (ctx) => ` ${ctx.label}: ${formatINR(amounts[ctx.dataIndex])} (${percentages[ctx.dataIndex] ?? 0}%)` } },
                },
            },
        });
    }

    function renderBarChart(canvasId, emptyId, monthly) {
        const canvas = document.getElementById(canvasId);
        if (!canvas || typeof Chart === "undefined") return;
        const labels = monthly?.labels || [], income = monthly?.income || [], expenses = monthly?.expenses || [];
        const isEmpty = labels.length === 0;
        toggleEmpty(emptyId, isEmpty);
        if (charts.bar) { charts.bar.destroy(); charts.bar = null; }
        if (isEmpty) return;

        charts.bar = new Chart(canvas.getContext("2d"), {
            type: "bar",
            data: {
                labels,
                datasets: [
                    { label: "Income", data: income, backgroundColor: "rgba(16,185,129,0.88)", borderRadius: 6, maxBarThickness: 36 },
                    { label: "Expenses", data: expenses, backgroundColor: "rgba(239,68,68,0.88)", borderRadius: 6, maxBarThickness: 36 },
                ],
            },
            options: {
                responsive: true, maintainAspectRatio: false,
                plugins: { tooltip: { callbacks: { label: (ctx) => ` ${ctx.dataset.label}: ${formatINR(ctx.parsed.y)}` } } },
                scales: { y: { beginAtZero: true, ticks: { callback: (v) => `₹${Number(v).toLocaleString("en-IN")}` } }, x: { grid: { display: false } } },
            },
        });
    }

    function renderLineChart(canvasId, emptyId, monthly) {
        const canvas = document.getElementById(canvasId);
        if (!canvas || typeof Chart === "undefined") return;
        const labels = monthly?.labels || [], expenses = monthly?.expenses || [];
        const isEmpty = labels.length === 0;
        toggleEmpty(emptyId, isEmpty);
        if (charts.line) { charts.line.destroy(); charts.line = null; }
        if (isEmpty) return;

        const ctx = canvas.getContext("2d");
        const grad = ctx.createLinearGradient(0, 0, 0, 260);
        grad.addColorStop(0, "rgba(239,68,68,0.25)");
        grad.addColorStop(1, "rgba(239,68,68,0.01)");

        charts.line = new Chart(ctx, {
            type: "line",
            data: {
                labels,
                datasets: [{ label: "Monthly Expenses", data: expenses, borderColor: "#ef4444", backgroundColor: grad, fill: true, tension: 0.35, borderWidth: 3, pointRadius: 4 }],
            },
            options: {
                responsive: true, maintainAspectRatio: false,
                plugins: { tooltip: { callbacks: { label: (c) => ` Expenses: ${formatINR(c.parsed.y)}` } } },
                scales: { y: { beginAtZero: true, ticks: { callback: (v) => `₹${Number(v).toLocaleString("en-IN")}` } }, x: { grid: { display: false } } },
            },
        });
    }

    function renderPaymentChart(canvasId, emptyId, pm) {
        const canvas = document.getElementById(canvasId);
        if (!canvas || typeof Chart === "undefined") return;
        const labels = pm?.labels || [], amounts = pm?.amounts || [];
        const isEmpty = labels.length === 0 || amounts.every((v) => Number(v) === 0);
        toggleEmpty(emptyId, isEmpty);
        if (charts.pm) { charts.pm.destroy(); charts.pm = null; }
        if (isEmpty) return;

        charts.pm = new Chart(canvas.getContext("2d"), {
            type: "bar",
            data: { labels, datasets: [{ label: "Spent", data: amounts, backgroundColor: labels.map((_, i) => PIE_COLORS[(i + 2) % PIE_COLORS.length]), borderRadius: 6, maxBarThickness: 28 }] },
            options: {
                indexAxis: "y", responsive: true, maintainAspectRatio: false,
                plugins: { legend: { display: false }, tooltip: { callbacks: { label: (c) => ` Spent: ${formatINR(c.parsed.x)}` } } },
                scales: { x: { beginAtZero: true, ticks: { callback: (v) => `₹${Number(v).toLocaleString("en-IN")}` } }, y: { grid: { display: false } } },
            },
        });
    }

    function updateMetrics(data) {
        const setText = (id, text) => { const el = document.getElementById(id); if (el) el.textContent = text; };
        const s = data.summary || {};
        setText("metricMonthlySavings", formatINR(s.monthly_savings));
        setText("metricTotalSavings", formatINR(s.total_savings));
        setText("metricSavingsPct", `${s.savings_percentage ?? 0}%`);
        setText("metricAvgMonthlyExpense", formatINR(s.average_monthly_expense));

        const topCat = data.highest_spending_category;
        setText("metricHighestCatName", topCat ? topCat.category : "—");
        setText("metricHighestCatDetail", topCat ? `${formatINR(topCat.amount)} (${topCat.percentage}% of expenses)` : "No expense data in range");

        const topTx = data.highest_expense_transaction;
        setText("metricHighestTxAmount", topTx ? formatINR(topTx.amount) : "—");
        setText("metricHighestTxDetail", topTx ? `${topTx.title} • ${topTx.category} (${topTx.date})` : "No expense transaction found");

        const cmp = data.income_vs_expense || {};
        setText("metricCmpIncome", formatINR(cmp.income));
        setText("metricCmpExpense", formatINR(cmp.expense));
        setText("metricCmpDiff", formatINR(cmp.difference));
        setText("metricCmpRatio", `${cmp.expense_ratio ?? 0}% spent`);
        const badge = document.getElementById("metricCmpStatusBadge");
        if (badge) {
            badge.textContent = cmp.status || "No Data";
            badge.className = "badge " + (cmp.status === "Surplus" ? "badge-income" : cmp.status === "Deficit" ? "badge-expense" : "bg-secondary-subtle text-secondary");
        }

        const catBody = document.getElementById("analyticsCategoryTableBody");
        if (catBody) {
            const items = data.category_distribution?.items || [];
            catBody.innerHTML = items.length === 0
                ? '<tr><td colspan="4" class="text-center text-muted py-4">No expense transactions in selected date range.</td></tr>'
                : items.map((item, idx) => `
                    <tr>
                        <td><span class="d-inline-block rounded-circle me-2" style="width:10px;height:10px;background:${PIE_COLORS[idx % PIE_COLORS.length]};"></span><strong>${escapeHtml(item.category)}</strong></td>
                        <td>${item.count}</td>
                        <td class="text-expense fw-semibold">${formatINR(item.amount)}</td>
                        <td><div class="d-flex align-items-center gap-2"><div class="progress flex-grow-1" style="height:7px;"><div class="progress-bar" style="width:${item.percentage}%;background:${PIE_COLORS[idx % PIE_COLORS.length]};"></div></div><span class="small fw-semibold">${item.percentage}%</span></div></td>
                    </tr>`).join("");
        }
    }

    function renderAllCharts(data) {
        renderPieChart("expensePieChart", "pieEmptyState", data.category_distribution);
        renderBarChart("incomeExpenseBarChart", "barEmptyState", data.monthly_comparison);
        renderLineChart("expenseTrendLineChart", "lineEmptyState", data.monthly_comparison);
        renderPaymentChart("paymentMethodChart", "pmEmptyState", data.payment_methods);
        updateMetrics(data);
    }

    async function fetchAnalytics(range, startDate = "", endDate = "") {
        const params = new URLSearchParams({ range });
        if (range === "custom") {
            if (startDate) params.set("start_date", startDate);
            if (endDate) params.set("end_date", endDate);
        }
        try {
            const resp = await fetch(`/api/analytics?${params.toString()}`, { headers: { Accept: "application/json" } });
            if (resp.ok) renderAllCharts(await resp.json());
        } catch (err) {
            console.error("Failed to fetch analytics:", err);
        }
    }

    document.addEventListener("DOMContentLoaded", () => {
        const sidebar = document.getElementById("appSidebar"), backdrop = document.getElementById("sidebarBackdrop");
        document.getElementById("sidebarToggleBtn")?.addEventListener("click", () => {
            sidebar?.classList.toggle("show");
            backdrop?.classList.toggle("show");
        });
        backdrop?.addEventListener("click", () => {
            sidebar?.classList.remove("show");
            backdrop?.classList.remove("show");
        });

        const quickCat = document.getElementById("quickTxCategory"), quickMethod = document.getElementById("quickTxPaymentMethod");
        const quickHidden = document.getElementById("quickTxType"), quickBtn = document.getElementById("quickTxSubmitBtn");
        function syncQuickModal(txType) {
            if (!quickCat || !quickMethod) return;
            const cats = JSON.parse(txType === "income" ? quickCat.dataset.incomeCats : quickCat.dataset.expenseCats);
            const methods = JSON.parse(txType === "income" ? quickMethod.dataset.incomeMethods : quickMethod.dataset.expenseMethods);
            quickCat.innerHTML = cats.map((c) => `<option value="${escapeHtml(c)}">${escapeHtml(c)}</option>`).join("");
            quickMethod.innerHTML = methods.map((m) => `<option value="${escapeHtml(m)}">${escapeHtml(m)}</option>`).join("");
            if (quickHidden) quickHidden.value = txType;
            if (quickBtn) {
                quickBtn.className = txType === "income" ? "btn btn-success px-4" : "btn btn-danger px-4";
                quickBtn.textContent = txType === "income" ? "Save Income" : "Save Expense";
            }
        }
        document.querySelectorAll('input[name="quick_type_selector"]').forEach((r) => r.addEventListener("change", (e) => syncQuickModal(e.target.value)));
        const checkedQuick = document.querySelector('input[name="quick_type_selector"]:checked');
        if (checkedQuick) syncQuickModal(checkedQuick.value);

        document.getElementById("editTransactionModal")?.addEventListener("show.bs.modal", (event) => {
            const btn = event.relatedTarget;
            if (!btn) return;
            const txType = btn.dataset.type || "expense";
            document.getElementById("editTransactionForm").action = btn.dataset.action || "";
            document.getElementById("editTxTitle").value = btn.dataset.title || "";
            document.getElementById("editTxAmount").value = btn.dataset.amount || "";
            document.getElementById("editTxDate").value = btn.dataset.date || "";
            document.getElementById("editTxDescription").value = btn.dataset.description || "";
            const badge = document.getElementById("editTxTypeBadge");
            if (badge) {
                badge.textContent = txType === "income" ? "Income" : "Expense";
                badge.className = txType === "income" ? "badge badge-income" : "badge badge-expense";
            }
            const catSel = document.getElementById("editTxCategory"), methodSel = document.getElementById("editTxPaymentMethod");
            if (catSel) {
                const cats = JSON.parse(txType === "income" ? catSel.dataset.incomeCats : catSel.dataset.expenseCats);
                catSel.innerHTML = cats.map((c) => `<option value="${escapeHtml(c)}" ${c === btn.dataset.category ? "selected" : ""}>${escapeHtml(c)}</option>`).join("");
            }
            if (methodSel) {
                const incM = JSON.parse(methodSel.dataset.incomeMethods), expM = JSON.parse(methodSel.dataset.expenseMethods);
                const methods = txType === "income" ? [...new Set([...incM, ...expM])] : expM;
                methodSel.innerHTML = methods.map((m) => `<option value="${escapeHtml(m)}" ${m === btn.dataset.method ? "selected" : ""}>${escapeHtml(m)}</option>`).join("");
            }
        });

        const bCat = document.getElementById("budgetCategorySelect"), bAmt = document.getElementById("budgetCategoryAmount");
        if (bCat && bAmt) {
            document.querySelectorAll(".edit-budget-btn").forEach((btn) => {
                btn.addEventListener("click", () => {
                    bCat.value = btn.dataset.category || "";
                    bAmt.value = btn.dataset.amount || "";
                    bAmt.focus();
                });
            });
        }

        document.querySelectorAll("form[data-confirm]").forEach((f) => {
            f.addEventListener("submit", (e) => {
                if (!window.confirm(f.dataset.confirm || "Are you sure?")) e.preventDefault();
            });
        });

        const initialEl = document.getElementById("initialAnalyticsData");
        if (initialEl) {
            try { renderAllCharts(JSON.parse(initialEl.textContent)); } catch (e) { console.error(e); }
        }
        const rangeBtns = document.querySelectorAll(".range-btn[data-range]");
        const customBox = document.getElementById("customRangeBox");
        rangeBtns.forEach((btn) => {
            btn.addEventListener("click", () => {
                const range = btn.dataset.range;
                rangeBtns.forEach((b) => b.classList.remove("active"));
                btn.classList.add("active");
                if (range === "custom") customBox?.classList.remove("d-none");
                else { customBox?.classList.add("d-none"); fetchAnalytics(range); }
            });
        });
        document.getElementById("applyCustomRangeBtn")?.addEventListener("click", () => {
            fetchAnalytics("custom", document.getElementById("analyticsStartDate")?.value || "", document.getElementById("analyticsEndDate")?.value || "");
        });

        // Currency Converter (Frankfurter API)
        const fxForm = document.getElementById("currencyConverterForm");
        if (fxForm) {
            const fxAmount = document.getElementById("fxAmount");
            const fxFrom = document.getElementById("fxFrom");
            const fxTo = document.getElementById("fxTo");
            const fxSwapBtn = document.getElementById("fxSwapBtn");
            const fxConvertBtn = document.getElementById("fxConvertBtn");
            const fxSpinner = document.getElementById("fxLoadingSpinner");
            const fxQuickRatesRow = document.getElementById("fxQuickRatesRow");
            const fxResultBox = document.getElementById("fxResultBox");
            const fxBaseLabel = document.getElementById("fxBaseLabel");
            const fxTargetLabel = document.getElementById("fxTargetLabel");
            const fxConvertedValue = document.getElementById("fxConvertedValue");
            const fxUnitRate = document.getElementById("fxUnitRate");
            const fxRateMeta = document.getElementById("fxRateMeta");
            const fxRateDateBadge = document.getElementById("fxRateDateBadge");
            const fxErrorBox = document.getElementById("fxErrorBox");

            function setFxLoading(loading) {
                if (fxSpinner) fxSpinner.classList.toggle("d-none", !loading);
                if (fxConvertBtn) fxConvertBtn.disabled = loading;
            }

            function showFxError(message) {
                if (fxErrorBox) {
                    fxErrorBox.textContent = message;
                    fxErrorBox.classList.remove("d-none");
                }
                if (fxResultBox) fxResultBox.classList.add("d-none");
            }

            async function loadQuickRates(baseCode = "INR") {
                if (!fxQuickRatesRow) return;
                try {
                    const resp = await fetch(`/api/currency/rates?base=${encodeURIComponent(baseCode)}`, { headers: { Accept: "application/json" } });
                    const data = await resp.json();
                    if (!resp.ok || !data.rates) {
                        fxQuickRatesRow.innerHTML = `<span class="text-muted">${escapeHtml(data.error || "Live exchange rate strip unavailable.")}</span>`;
                        return;
                    }
                    const items = ["USD", "EUR", "GBP", "JPY", "AUD", "SGD"]
                        .filter((code) => data.rates[code] !== undefined)
                        .map((code) => `<span class="badge bg-light text-dark border px-2 py-1">1 ${escapeHtml(data.base)} = <strong>${data.rates[code]} ${escapeHtml(code)}</strong></span>`);
                    fxQuickRatesRow.innerHTML = items.join("");
                } catch (_err) {
                    fxQuickRatesRow.innerHTML = '<span class="text-muted">Live exchange rates temporarily unavailable.</span>';
                }
            }

            async function loadCurrencies() {
                try {
                    const resp = await fetch("/api/currency/currencies", { headers: { Accept: "application/json" } });
                    if (!resp.ok) return;
                    const data = await resp.json();
                    const entries = Object.entries(data.currencies || {});
                    if (entries.length === 0) return;

                    const prevFrom = fxFrom.value || "INR";
                    const prevTo = fxTo.value || "USD";
                    const opts = entries.map(([code, name]) => `<option value="${escapeHtml(code)}">${escapeHtml(code)} - ${escapeHtml(name)}</option>`).join("");
                    fxFrom.innerHTML = opts;
                    fxTo.innerHTML = opts;
                    if (data.currencies[prevFrom]) fxFrom.value = prevFrom;
                    if (data.currencies[prevTo]) fxTo.value = prevTo;
                } catch (_err) {
                    // Fallback options already rendered in HTML remain available
                }
            }

            async function convertCurrency() {
                const amount = Number(fxAmount?.value || 0);
                const fromCurr = fxFrom?.value || "INR";
                const toCurr = fxTo?.value || "USD";
                if (!Number.isFinite(amount) || amount <= 0) {
                    showFxError("Please enter a valid positive amount.");
                    return;
                }

                if (fxErrorBox) fxErrorBox.classList.add("d-none");
                if (fxResultBox) fxResultBox.classList.remove("d-none");
                setFxLoading(true);

                try {
                    const params = new URLSearchParams({ amount: String(amount), from: fromCurr, to: toCurr });
                    const resp = await fetch(`/api/currency/convert?${params.toString()}`, { headers: { Accept: "application/json" } });
                    const data = await resp.json();
                    if (!resp.ok) {
                        showFxError(data.error || "Unable to convert currency right now.");
                        return;
                    }
                    const formattedSource = Number(data.amount).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
                    const formattedTarget = Number(data.converted_amount).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
                    if (fxBaseLabel) fxBaseLabel.textContent = data.from;
                    if (fxTargetLabel) fxTargetLabel.textContent = data.to;
                    if (fxConvertedValue) fxConvertedValue.textContent = `${formattedSource} ${data.from} = ${formattedTarget} ${data.to}`;
                    if (fxUnitRate) fxUnitRate.textContent = `Exchange Rate: 1 ${data.from} = ${data.rate} ${data.to}`;
                    if (fxRateMeta) fxRateMeta.textContent = `${data.source} • Rate date: ${data.date} • Last updated: ${data.last_updated || data.date}`;
                    if (fxRateDateBadge && (data.last_updated || data.date)) fxRateDateBadge.textContent = `Updated ${data.last_updated || data.date}`;
                } catch (_err) {
                    showFxError("Network error while contacting the currency conversion service.");
                } finally {
                    setFxLoading(false);
                }
            }

            fxForm.addEventListener("submit", (e) => {
                e.preventDefault();
                convertCurrency();
            });

            fxSwapBtn?.addEventListener("click", () => {
                const tmp = fxFrom.value;
                fxFrom.value = fxTo.value;
                fxTo.value = tmp;
                convertCurrency();
            });

            Promise.all([loadCurrencies(), loadQuickRates("INR")]).then(convertCurrency);
        }

        // External Financial Benchmarks & Currency Trends (Analytics Page)
        const insightsCard = document.getElementById("financialInsightsCard");
        if (insightsCard) {
            const spinner = document.getElementById("insightsLoadingSpinner");
            const updatedBadge = document.getElementById("insightsUpdatedBadge");
            const errorBox = document.getElementById("insightsErrorBox");

            (async () => {
                try {
                    const resp = await fetch("/api/financial-insights", { headers: { Accept: "application/json" } });
                    const data = await resp.json();
                    if (!resp.ok) {
                        if (errorBox) {
                            errorBox.textContent = data.error || "External financial insights are currently unavailable.";
                            errorBox.classList.remove("d-none");
                        }
                        if (updatedBadge) updatedBadge.textContent = "Unavailable";
                        return;
                    }

                    const macro = data.macro;
                    const infEl = document.getElementById("insightInflationValue");
                    const infMeta = document.getElementById("insightInflationMeta");
                    if (macro?.inflation && infEl && infMeta) {
                        infEl.textContent = `${macro.inflation.value}%`;
                        infMeta.textContent = `${macro.inflation.country} (${macro.inflation.year}) • ${macro.source}`;
                    } else if (infMeta) {
                        infMeta.textContent = data.macro_error || "Inflation data unavailable";
                    }

                    const gdpEl = document.getElementById("insightGdpValue");
                    const gdpMeta = document.getElementById("insightGdpMeta");
                    if (macro?.gdp_growth && gdpEl && gdpMeta) {
                        gdpEl.textContent = `${macro.gdp_growth.value}%`;
                        gdpMeta.textContent = `Annual GDP growth (${macro.gdp_growth.year}) • ${macro.source}`;
                    } else if (gdpMeta) {
                        gdpMeta.textContent = data.macro_error || "GDP data unavailable";
                    }

                    const marginEl = document.getElementById("insightRealMarginValue");
                    const marginMeta = document.getElementById("insightRealMarginMeta");
                    if (marginEl && marginMeta) {
                        if (data.real_savings_margin !== null && data.real_savings_margin !== undefined) {
                            const sign = data.real_savings_margin >= 0 ? "+" : "";
                            marginEl.textContent = `${sign}${data.real_savings_margin}%`;
                            marginEl.className = `fs-5 fw-bold mt-1 ${data.real_savings_margin >= 0 ? "text-income" : "text-expense"}`;
                            marginMeta.textContent = `Your savings rate (${data.user_savings_rate}%) minus CPI inflation`;
                        } else {
                            marginMeta.textContent = "Benchmark unavailable";
                        }
                    }

                    const trendList = document.getElementById("insightFxTrendList");
                    if (trendList) {
                        const trends = data.fx_trend?.trends || [];
                        if (trends.length > 0) {
                            trendList.innerHTML = trends.map((t) => {
                                const sign = t.change_pct >= 0 ? "+" : "";
                                const cls = t.change_pct >= 0 ? "badge-income" : "badge-expense";
                                return `<span class="badge ${cls} px-3 py-2">1 ${escapeHtml(data.base_currency)} = ${t.latest_rate} ${escapeHtml(t.currency)} (${sign}${t.change_pct}% / 30d)</span>`;
                            }).join("");
                        } else {
                            trendList.innerHTML = `<span class="small text-muted">${escapeHtml(data.fx_error || "30-day FX trend unavailable.")}</span>`;
                        }
                    }

                    if (updatedBadge && data.last_updated) updatedBadge.textContent = `Updated ${data.last_updated}`;
                } catch (_err) {
                    if (errorBox) {
                        errorBox.textContent = "Unable to connect to external financial benchmark APIs.";
                        errorBox.classList.remove("d-none");
                    }
                    if (updatedBadge) updatedBadge.textContent = "Offline";
                } finally {
                    if (spinner) spinner.classList.add("d-none");
                }
            })();
        }

        // FinPulse AI Side Drawer (Gemini API + Auto Project Search Suggestions)
        const aiDrawer = document.getElementById("geminiSideDrawer");
        const aiForm = document.getElementById("aiAssistantForm");
        if (aiDrawer && aiForm) {
            const aiInput = document.getElementById("aiPromptInput");
            const aiAskBtn = document.getElementById("aiAskBtn");
            const aiSpinner = document.getElementById("aiLoadingSpinner");
            const aiSendIcon = document.getElementById("aiSendIcon");
            const aiChatHistory = document.getElementById("aiChatHistory");
            const aiSuggestionsList = document.getElementById("aiSuggestionsList");
            const aiErrorBox = document.getElementById("aiErrorBox");
            const aiStatusBadge = document.getElementById("aiStatusBadge");
            const aiClearBtn = document.getElementById("aiClearChatBtn");
            const csrfToken = document.querySelector('meta[name="csrf-token"]')?.getAttribute("content") || "";
            let suggestTimer = null;

            async function loadAiSuggestions(query = "") {
                if (!aiSuggestionsList) return;
                try {
                    const params = new URLSearchParams();
                    if (query.trim()) params.set("q", query.trim());
                    const resp = await fetch(`/api/ai/suggestions?${params.toString()}`, { headers: { Accept: "application/json" } });
                    if (!resp.ok) return;
                    const data = await resp.json();
                    const items = data.suggestions || [];
                    if (items.length === 0) {
                        aiSuggestionsList.innerHTML = '<div class="list-group-item small text-muted py-2">Type any finance question and press Enter.</div>';
                        return;
                    }
                    aiSuggestionsList.innerHTML = items.map((item) => `
                        <button type="button" class="list-group-item list-group-item-action ai-suggestion-item py-2 px-3 text-start d-flex justify-content-between align-items-center gap-2" data-prompt="${escapeHtml(item.prompt)}">
                            <span class="small fw-medium text-truncate">${escapeHtml(item.title)}</span>
                            <span class="badge bg-light text-secondary border">${escapeHtml(item.category)}</span>
                        </button>`).join("");

                    aiSuggestionsList.querySelectorAll(".ai-suggestion-item").forEach((btn) => {
                        btn.addEventListener("click", () => {
                            const prompt = btn.getAttribute("data-prompt") || "";
                            if (aiInput) aiInput.value = prompt;
                            submitAiQuestion(prompt);
                        });
                    });
                } catch (_err) {
                    aiSuggestionsList.innerHTML = '<div class="list-group-item small text-muted py-2">Type a question to ask FinPulse AI.</div>';
                }
            }

            function appendChatBubble(role, text, meta = "") {
                if (!aiChatHistory) return;
                document.getElementById("aiWelcomePlaceholder")?.remove();
                const wrapper = document.createElement("div");
                if (role === "user") {
                    wrapper.className = "ai-msg-user";
                    wrapper.textContent = text;
                } else {
                    wrapper.className = "ai-msg-bot";
                    const body = document.createElement("div");
                    body.textContent = text;
                    wrapper.appendChild(body);
                    if (meta) {
                        const metaEl = document.createElement("div");
                        metaEl.className = "text-muted mt-1";
                        metaEl.style.fontSize = "0.72rem";
                        metaEl.textContent = meta;
                        wrapper.appendChild(metaEl);
                    }
                }
                aiChatHistory.appendChild(wrapper);
                aiChatHistory.scrollTop = aiChatHistory.scrollHeight;
            }

            async function submitAiQuestion(questionText) {
                const q = (questionText || "").trim();
                if (q.length < 3) {
                    if (aiErrorBox) {
                        aiErrorBox.textContent = "Please enter a question (at least 3 characters).";
                        aiErrorBox.classList.remove("d-none");
                    }
                    return;
                }

                if (aiErrorBox) aiErrorBox.classList.add("d-none");
                appendChatBubble("user", q);
                if (aiInput) aiInput.value = "";
                if (aiAskBtn) aiAskBtn.disabled = true;
                if (aiSpinner) aiSpinner.classList.remove("d-none");
                if (aiSendIcon) aiSendIcon.classList.add("d-none");
                if (aiStatusBadge) aiStatusBadge.textContent = "Thinking...";

                try {
                    const resp = await fetch("/api/ai/ask", {
                        method: "POST",
                        headers: {
                            "Content-Type": "application/json",
                            Accept: "application/json",
                            "X-CSRFToken": csrfToken,
                        },
                        body: JSON.stringify({ question: q }),
                    });
                    const data = await resp.json();
                    if (!resp.ok) {
                        if (aiErrorBox) {
                            aiErrorBox.textContent = data.error || "Unable to get an AI response right now.";
                            aiErrorBox.classList.remove("d-none");
                        }
                        if (aiStatusBadge) aiStatusBadge.textContent = "Setup / Offline";
                        return;
                    }
                    appendChatBubble("bot", data.answer || "", `${data.source} (${data.model}) • ${data.generated_at}`);
                    if (aiStatusBadge) {
                        aiStatusBadge.textContent = data.source === "Google Gemini API" ? "Gemini AI" : (aiStatusBadge.dataset.defaultLabel || "Smart Search");
                    }
                    loadAiSuggestions("");
                } catch (_err) {
                    if (aiErrorBox) {
                        aiErrorBox.textContent = "Network error while contacting Gemini AI assistant.";
                        aiErrorBox.classList.remove("d-none");
                    }
                    if (aiStatusBadge) aiStatusBadge.textContent = "Offline";
                } finally {
                    if (aiAskBtn) aiAskBtn.disabled = false;
                    if (aiSpinner) aiSpinner.classList.add("d-none");
                    if (aiSendIcon) aiSendIcon.classList.remove("d-none");
                }
            }

            aiDrawer.addEventListener("show.bs.offcanvas", () => {
                loadAiSuggestions(aiInput?.value || "");
            });

            aiInput?.addEventListener("input", () => {
                clearTimeout(suggestTimer);
                suggestTimer = setTimeout(() => loadAiSuggestions(aiInput.value), 180);
            });

            aiForm.addEventListener("submit", (e) => {
                e.preventDefault();
                submitAiQuestion(aiInput?.value || "");
            });

            aiClearBtn?.addEventListener("click", () => {
                if (aiErrorBox) aiErrorBox.classList.add("d-none");
                if (aiChatHistory) {
                    aiChatHistory.innerHTML = '<div class="p-3 rounded-3 bg-light border small text-muted" id="aiWelcomePlaceholder"><i class="bi bi-stars text-primary me-1"></i>Search a topic above or click any project suggestion to analyze your real income, expenses, budgets, and savings.</div>';
                }
                loadAiSuggestions("");
            });
        }
    });
})();
