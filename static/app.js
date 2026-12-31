(() => {
  "use strict";

  const CATEGORIES = [
    "Food & Dining",
    "Groceries",
    "Shopping",
    "Transport & Travel",
    "Bills & Utilities",
    "Rent & EMI",
    "Health",
    "Education",
    "Entertainment",
    "Personal Care",
    "Investments",
    "Insurance",
    "Cash Withdrawal",
    "Miscellaneous",
    "Income",
    "Self Transfer",
  ];
  const CATEGORY_COLORS = {
    "Food & Dining": "#ef476f",
    Groceries: "#2a9d8f",
    Shopping: "#f77f00",
    "Transport & Travel": "#0077b6",
    "Bills & Utilities": "#e6b422",
    "Rent & EMI": "#8338ec",
    Health: "#00b4d8",
    Education: "#4361ee",
    Entertainment: "#f72585",
    "Personal Care": "#9c6644",
    Investments: "#3a0ca3",
    Insurance: "#577590",
    "Cash Withdrawal": "#495057",
    Miscellaneous: "#adb5bd",
    Income: "#00a896",
    "Self Transfer": "#bc6c25",
    "Needs review": "#ff006e",
  };
  const CHECK_LABELS = {
    debit_total: "Printed debit total",
    credit_total: "Printed credit total",
    balance_math: "Opening / closing balance",
    running_balance: "Running balance",
  };
  const state = {
    sessionId: null,
    transactions: [],
    metadata: null,
    analysis: null,
    analysisCategoryFilter: null,
    dark: false,
    charts: new Map(),
    toastTimer: null,
    categoryExpenseObserver: null,
  };
  const byId = (id) => document.getElementById(id);
  const currency = new Intl.NumberFormat("en-IN", {
    style: "currency",
    currency: "INR",
    maximumFractionDigits: 2,
  });
  const money = (value) => currency.format(Number(value) || 0);

  function text(value) {
    return value === null || value === undefined || value === ""
      ? "—"
      : String(value);
  }

  function make(tag, className, value) {
    const element = document.createElement(tag);
    if (className) element.className = className;
    if (value !== undefined) element.textContent = value;
    return element;
  }

  function showToast(message) {
    const toast = byId("toast");
    toast.textContent = message;
    toast.hidden = false;
    window.clearTimeout(state.toastTimer);
    state.toastTimer = window.setTimeout(() => {
      toast.hidden = true;
    }, 3600);
  }

  function setScanStatus(message, loading = false, isError = false) {
    const status = byId("scan-status");
    status.replaceChildren();
    if (loading) status.append(make("span", "scan-spinner"));
    const label = make("span", "", message);
    if (isError) label.style.color = "var(--danger)";
    status.append(label);
    status.hidden = false;
  }

  async function responseJson(response) {
    let body = {};
    try {
      body = await response.json();
    } catch {
      body = {};
    }
    if (!response.ok) {
      throw new Error(body.detail || `Request failed (${response.status}).`);
    }
    return body;
  }

  function setJourney(step, loading = false) {
    const journey = document.querySelector(".journey");
    const items = journey.querySelectorAll("li");
    const progress = [0, 34, 67, 100][step] || 0;
    journey.style.setProperty("--journey-progress", `${progress}%`);
    journey.classList.toggle("journey-loading", loading);
    items.forEach((item, index) => {
      const active = index === step;
      item.classList.toggle("journey-active", active);
      item.classList.toggle("journey-complete", index < step);
      item.classList.toggle("journey-loading", active && loading);
      if (active) item.setAttribute("aria-current", "step");
      else item.removeAttribute("aria-current");
      item.setAttribute("aria-busy", String(active && loading));
    });
  }

  function formatDay(value) {
    return value ? String(value).split("T")[0] : "—";
  }

  function amountValue(row) {
    return Number(row.debit || row.credit || row.amount || 0);
  }

  function addCategoryOptions(select, selectedValue, includeAll = false) {
    select.replaceChildren();
    if (includeAll) {
      select.append(new Option("All categories", ""));
      select.append(new Option("Needs review", "Needs review"));
    } else {
      const reviewOption = new Option("Needs review", "");
      reviewOption.disabled = true;
      select.append(reviewOption);
    }
    for (const category of CATEGORIES) {
      select.append(new Option(category, category));
    }
    if (includeAll) {
      select.value = selectedValue || "";
    } else if (selectedValue && CATEGORIES.includes(selectedValue)) {
      select.value = selectedValue;
    } else {
      select.value = "";
    }
  }

  function renderNotices() {
    const container = byId("statement-notice");
    container.replaceChildren();
    const meta = state.metadata;
    const checks = meta.statement_checks || {};
    const skipped = Number(meta.skipped_count || 0);
    const ignored = Number(meta.ignored_count || 0);
    const summary = make(
      "span",
      "notice-chip",
      `${meta.transaction_count} transactions · ${meta.source_format.toUpperCase()}`
    );
    container.append(summary);
    if (skipped || ignored) {
      container.append(
        make(
          "span",
          "notice-chip notice-warning",
          `${skipped} unreadable · ${ignored} non-transaction row(s) ignored`
        )
      );
    }
    for (const [key, label] of Object.entries(CHECK_LABELS)) {
      const value = checks[key];
      const message = value === null ? "not printed" : value ? "match" : "mismatch";
      const className =
        value === null
          ? "notice-chip"
          : value
            ? "notice-chip notice-ok"
            : "notice-chip notice-warning";
      container.append(make("span", className, `${label}: ${message}`));
    }
  }

  function renderSkippedRows() {
    const details = byId("skipped-details");
    const list = byId("skipped-list");
    const rows = state.metadata.skipped_rows || [];
    details.hidden = rows.length === 0;
    byId("skipped-count").textContent = rows.length ? `· ${rows.length}` : "";
    list.replaceChildren();
    for (const row of rows) {
      const item = make(
        "div",
        "skipped-item",
        `Row ${row.source_row}: ${row.reason.replaceAll("_", " ")} — ${(row.values || []).join(" | ")}`
      );
      list.append(item);
    }
  }

  function filteredTransactions() {
    const query = byId("transaction-search").value.trim().toLocaleLowerCase();
    const category = byId("category-filter").value;
    const sort = byId("transaction-sort").value;
    const selection =
      state.analysisCategoryFilter && state.analysis
        ? state.analysis.selection
        : null;
    const rows = state.transactions.filter((row) => {
      const matchesQuery =
        !query ||
        `${row.description || ""} ${row.category || ""} ${row.model_category || ""}`
          .toLocaleLowerCase()
          .includes(query);
      const matchesPeriod =
        !selection ||
        (row.date >= selection.start_date && row.date <= selection.end_date);
      const matchesSpending =
        !state.analysisCategoryFilter || Boolean(row.is_spending);
      return (
        matchesQuery &&
        matchesPeriod &&
        matchesSpending &&
        (!category || row.category === category)
      );
    });
    if (sort === "date-desc") {
      rows.sort(
        (left, right) =>
          `${right.date || ""} ${right.time || ""}`.localeCompare(
            `${left.date || ""} ${left.time || ""}`
          ) || Number(right.source_row) - Number(left.source_row)
      );
    } else if (sort === "amount-desc") {
      rows.sort((left, right) => amountValue(right) - amountValue(left));
    } else if (sort === "category") {
      rows.sort(
        (left, right) =>
          String(left.category).localeCompare(String(right.category)) ||
          String(left.date).localeCompare(String(right.date))
      );
    } else {
      rows.sort(
        (left, right) =>
          `${left.date || ""} ${left.time || ""}`.localeCompare(
            `${right.date || ""} ${right.time || ""}`
          ) || Number(left.source_row) - Number(right.source_row)
      );
    }
    return rows;
  }

  function renderTransactions() {
    const body = byId("transaction-rows");
    const rows = filteredTransactions();
    const fragment = document.createDocumentFragment();
    for (const row of rows) {
      const tr = make("tr", row.needs_review ? "review-row" : "");
      const dateCell = make("td", "transaction-date");
      dateCell.textContent = `${formatDay(row.date)}${row.time ? ` · ${row.time}` : ""}`;
      tr.append(dateCell);

      const descriptionCell = make("td", "transaction-description");
      descriptionCell.title = row.description || "";
      const description = make("span", "", text(row.description));
      descriptionCell.append(description);
      if (row.needs_review) {
        descriptionCell.append(make("span", "review-flag", "Review"));
      }
      tr.append(descriptionCell);

      const categoryCell = make("td");
      const categorySelect = make("select", "category-select");
      categorySelect.dataset.sourceRow = String(row.source_row);
      categorySelect.setAttribute(
        "aria-label",
        `Category for ${row.description || "transaction"}`
      );
      addCategoryOptions(categorySelect, row.category);
      if (row.needs_review && !CATEGORIES.includes(row.category)) {
        categorySelect.options[0].textContent = row.category;
      }
      categoryCell.append(categorySelect);
      tr.append(categoryCell);

      for (const field of ["debit", "credit", "balance"]) {
        const cell = make("td", "number-cell", row[field] ? money(row[field]) : "—");
        tr.append(cell);
      }
      fragment.append(tr);
    }
    body.replaceChildren(fragment);
    byId("empty-transactions").hidden = rows.length > 0;
    const reviewRows = state.analysisCategoryFilter ? rows : state.transactions;
    const reviews = reviewRows.filter((row) => row.needs_review).length;
    byId("review-count").textContent =
      `${reviews} need${reviews === 1 ? "s" : ""} a look` +
      (state.analysisCategoryFilter ? " here" : "");
    byId("review-summary").textContent = state.analysisCategoryFilter
      ? `${rows.length.toLocaleString("en-IN")} ${state.analysisCategoryFilter} transaction(s) in the selected ${state.analysis.selection.period.toLowerCase()}.`
      : `${state.transactions.length.toLocaleString("en-IN")} transactions · ` +
        `${reviews} marked for review. Change a label to update matching payees in this upload.`;
  }

  function applySession(payload, initial = false) {
    state.sessionId = payload.session_id;
    state.transactions = payload.transactions;
    state.metadata = payload.meta;
    byId("workspace").hidden = false;
    byId("clear-button").hidden = false;
    if (initial) {
      state.analysisCategoryFilter = null;
      addCategoryOptions(byId("category-filter"), "", true);
    }
    renderNotices();
    renderSkippedRows();
    renderTransactions();
    if (initial) {
      byId("anchor-date").value = state.metadata.end_date;
      byId("anchor-date").max = state.metadata.end_date;
      byId("anchor-date").min = state.metadata.start_date;
      byId("custom-start").value = state.metadata.start_date;
      byId("custom-end").value = state.metadata.end_date;
      byId("custom-start").min = state.metadata.start_date;
      byId("custom-start").max = state.metadata.end_date;
      byId("custom-end").min = state.metadata.start_date;
      byId("custom-end").max = state.metadata.end_date;
      byId("duration-select").value = "Month";
      byId("custom-dates").hidden = true;
      byId("anchor-date").hidden = false;
      setJourney(1);
      byId("workspace").scrollIntoView({ behavior: "smooth", block: "start" });
      loadAnalysis();
    }
  }

  async function scanFile(event) {
    event.preventDefault();
    const file = byId("statement-file").files[0];
    if (!file) {
      setScanStatus("Choose a CSV, XLS, XLSX, or text PDF statement first.", false, true);
      return;
    }
    const button = byId("scan-button");
    button.disabled = true;
    setJourney(0, true);
    setScanStatus("Scanning locally in memory. Larger statements can take a little longer.", true);
    const headers = { "X-Filename": encodeURIComponent(file.name) };
    const password = byId("pdf-password").value;
    if (password) headers["X-PDF-Password"] = encodeURIComponent(password);
    try {
      const response = await fetch("/api/scan", {
        method: "POST",
        headers,
        body: file,
        cache: "no-store",
        credentials: "omit",
      });
      const payload = await responseJson(response);
      byId("pdf-password").value = "";
      setScanStatus("Statement parsed and categorized. Building MasterAnalysis…", true);
      applySession(payload, true);
    } catch (error) {
      const message =
        error instanceof TypeError && error.message.toLowerCase().includes("fetch")
          ? "Can't reach MoneyTrail's local service. Start it in the project folder with `\\.venv\\Scripts\\python.exe app.py`, then refresh and choose your statement again. Your file wasn't scanned."
          : error.message || "The statement could not be scanned.";
      setScanStatus(message, false, true);
      setJourney(0);
    } finally {
      button.disabled = false;
    }
  }

  async function updateCategory(event) {
    const select = event.target.closest(".category-select");
    if (!select || !select.value || !state.sessionId) return;
    select.disabled = true;
    setJourney(1, true);
    try {
      const response = await fetch(`/api/session/${encodeURIComponent(state.sessionId)}/label`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        credentials: "omit",
        cache: "no-store",
        body: JSON.stringify({
          source_row: Number(select.dataset.sourceRow),
          category: select.value,
        }),
      });
      const payload = await responseJson(response);
      applySession(payload);
      setJourney(1);
      const correction = payload.correction;
      const updatedCount = Number(correction.matching_count) || 1;
      showToast(
        `${correction.category} applied to ${updatedCount} matching transaction` +
          `${updatedCount === 1 ? "" : "s"} in this upload.`
      );
      setScanStatus("Correction saved. Refreshing MasterAnalysis…", true);
      if (await loadAnalysis()) {
        setScanStatus("Correction saved. The analysis has been updated.");
      } else {
        setScanStatus("Correction saved, but MasterAnalysis could not be refreshed. Please retry.", false, true);
      }
    } catch (error) {
      setJourney(1);
      select.disabled = false;
      showToast(error.message || "Could not save that correction.");
    }
  }

  function analysisQuery() {
    const params = new URLSearchParams();
    const period = byId("duration-select").value;
    params.set("period", period);
    if (period === "Custom") {
      params.set("start", byId("custom-start").value);
      params.set("end", byId("custom-end").value);
    } else {
      params.set("anchor", byId("anchor-date").value);
    }
    return params;
  }

  async function loadAnalysis() {
    if (!state.sessionId) return false;
    const params = analysisQuery();
    if (
      params.get("period") === "Custom" &&
      (!params.get("start") || !params.get("end"))
    ) {
      return false;
    }
    const isInitialAnalysis = !state.analysis;
    setJourney(2, true);
    if (isInitialAnalysis) {
      setScanStatus("Transactions categorized. Building MasterAnalysis…", true);
    }
    try {
      const response = await fetch(
        `/api/session/${encodeURIComponent(state.sessionId)}/analysis?${params.toString()}`,
        { cache: "no-store", credentials: "omit" }
      );
      state.analysis = await responseJson(response);
      renderAnalysis();
      setJourney(2);
      if (isInitialAnalysis) {
        setScanStatus("Analysis ready. Review suggested categories and explore MasterAnalysis below.");
      }
      return true;
    } catch (error) {
      setJourney(isInitialAnalysis ? 1 : 2);
      if (isInitialAnalysis) {
        setScanStatus(`Could not build MasterAnalysis: ${error.message}`, false, true);
      }
      showToast(error.message || "Could not update this analysis period.");
      return false;
    }
  }

  function chartTextColor() {
    return state.dark ? "#aaa5c1" : "#77748e";
  }

  function chartInstance(id) {
    if (!window.echarts) return null;
    const element = byId(id);
    let instance = state.charts.get(id);
    if (!instance) {
      instance = window.echarts.init(element, null, { renderer: "canvas" });
      state.charts.set(id, instance);
    }
    return instance;
  }

  function setChart(id, options) {
    const instance = chartInstance(id);
    if (instance) instance.setOption(options, true);
  }

  function renderCharts(data) {
    const textColor = chartTextColor();
    const gridColor = state.dark ? "#35324e" : "#e8e5f1";
    const categoryData = data.categories || [];
    const categoryColors = categoryData.map(
      (item) => CATEGORY_COLORS[item.category] || CATEGORY_COLORS.Miscellaneous
    );
    setChart("category-donut", {
      animationDuration: 420,
      tooltip: { trigger: "item", formatter: "{b}<br/>{c} · {d}%", confine: true },
      legend: {
        type: "scroll",
        orient: "vertical",
        right: 0,
        top: "middle",
        textStyle: { color: textColor, fontSize: 10 },
        pageTextStyle: { color: textColor },
      },
      series: [
        {
          type: "pie",
          radius: ["52%", "76%"],
          center: ["35%", "52%"],
          avoidLabelOverlap: true,
          itemStyle: { borderColor: state.dark ? "#1c1b2b" : "#fff", borderWidth: 3, borderRadius: 5 },
          label: { show: false },
          emphasis: { scale: true, label: { show: true, fontSize: 11, fontWeight: 650 } },
          data: categoryData.map((item, index) => ({
            name: item.category,
            value: Number(item.spending_inr),
            itemStyle: { color: categoryColors[index] },
          })),
        },
      ],
    });

    const categoryRows = [...categoryData].reverse();
    setChart("category-bars", {
      animationDuration: 420,
      grid: { left: 8, right: 35, top: 9, bottom: 9, containLabel: true },
      tooltip: { trigger: "axis", axisPointer: { type: "shadow" }, valueFormatter: money, confine: true },
      xAxis: {
        type: "value",
        axisLabel: { color: textColor, fontSize: 9, formatter: (value) => `₹${value}` },
        splitLine: { lineStyle: { color: gridColor } },
      },
      yAxis: {
        type: "category",
        data: categoryRows.map((item) => item.category),
        axisLabel: { color: textColor, fontSize: 9, width: 120, overflow: "truncate" },
        axisLine: { show: false },
        axisTick: { show: false },
      },
      series: [
        {
          type: "bar",
          data: categoryRows.map((item) => ({
            value: Number(item.spending_inr),
            itemStyle: {
              color: CATEGORY_COLORS[item.category] || CATEGORY_COLORS.Miscellaneous,
              borderRadius: [0, 5, 5, 0],
            },
          })),
          barMaxWidth: 17,
        },
      ],
    });

    const trend = data.trend || [];
    setChart("spending-trend", {
      animationDuration: 420,
      grid: { left: 12, right: 18, top: 15, bottom: 28, containLabel: true },
      tooltip: { trigger: "axis", valueFormatter: money, confine: true },
      xAxis: {
        type: "category",
        boundaryGap: false,
        data: trend.map((item) => item.period),
        axisLabel: { color: textColor, fontSize: 9, hideOverlap: true },
        axisLine: { lineStyle: { color: gridColor } },
        axisTick: { show: false },
      },
      yAxis: {
        type: "value",
        axisLabel: { color: textColor, fontSize: 9, formatter: (value) => `₹${value}` },
        splitLine: { lineStyle: { color: gridColor } },
      },
      series: [
        {
          type: "line",
          name: "Spending",
          smooth: 0.36,
          showSymbol: trend.length < 35,
          symbolSize: 6,
          data: trend.map((item) => Number(item.spending_inr)),
          lineStyle: { width: 3, color: "#7969ef" },
          itemStyle: { color: "#7969ef" },
          areaStyle: { color: { type: "linear", x: 0, y: 0, x2: 0, y2: 1, colorStops: [{ offset: 0, color: "rgba(121,105,239,.22)" }, { offset: 1, color: "rgba(121,105,239,.015)" }] } },
        },
      ],
    });

    const flowRows = data.period_flows || [];
    setChart("cash-flow-chart", {
      animationDuration: 420,
      color: ["#579bd0", "#e0798d", "#8d79d4"],
      legend: { top: 0, textStyle: { color: textColor, fontSize: 10 } },
      grid: { left: 12, right: 18, top: 38, bottom: 28, containLabel: true },
      tooltip: { trigger: "axis", axisPointer: { type: "shadow" }, valueFormatter: money, confine: true },
      xAxis: {
        type: "category",
        data: flowRows.map((item) => item.period),
        axisLabel: { color: textColor, fontSize: 9, hideOverlap: true },
        axisLine: { lineStyle: { color: gridColor } },
        axisTick: { show: false },
      },
      yAxis: {
        type: "value",
        axisLabel: { color: textColor, fontSize: 9, formatter: (value) => `₹${value}` },
        splitLine: { lineStyle: { color: gridColor } },
      },
      series: [
        { name: "Credit", type: "bar", data: flowRows.map((item) => Number(item.credit)), barMaxWidth: 22 },
        { name: "Debit", type: "bar", data: flowRows.map((item) => Number(item.debit)), barMaxWidth: 22 },
        { name: "Investments", type: "bar", data: flowRows.map((item) => Number(item.investments)), barMaxWidth: 22 },
      ],
    });
  }

  function updateCategoryRowSelection() {
    byId("category-expenses")
      .querySelectorAll(".category-expense-row")
      .forEach((row) => {
        const selected = row.dataset.category === state.analysisCategoryFilter;
        row.classList.toggle("is-selected", selected);
        row.setAttribute("aria-pressed", String(selected));
      });
  }

  function animateCategoryShare(item, shareValue, share, restart = false) {
    if (restart) {
      item.classList.remove("is-visible");
      shareValue.textContent = "0.0%";
    }
    const generation = Number(item.dataset.animationGeneration || 0) + 1;
    item.dataset.animationGeneration = String(generation);
    const startAnimation = () => {
      if (Number(item.dataset.animationGeneration) !== generation) return;
      item.classList.add("is-visible");
      if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
        shareValue.textContent = `${share.toFixed(1)}%`;
        return;
      }

      const started = performance.now();
      const animate = (now) => {
        if (Number(item.dataset.animationGeneration) !== generation) return;
        const progress = Math.min((now - started) / 750, 1);
        const eased = 1 - (1 - progress) ** 3;
        shareValue.textContent = `${(share * eased).toFixed(1)}%`;
        if (progress < 1) window.requestAnimationFrame(animate);
      };
      window.requestAnimationFrame(animate);
    };
    if (restart) window.requestAnimationFrame(startAnimation);
    else startAnimation();
  }

  function renderCategoryExpenses(data) {
    const list = byId("category-expenses");
    if (state.categoryExpenseObserver) {
      state.categoryExpenseObserver.disconnect();
      state.categoryExpenseObserver = null;
    }

    const selection = data.selection;
    const periodDates =
      selection.start_date === selection.end_date
        ? selection.start_date
        : `${selection.start_date} – ${selection.end_date}`;
    byId("category-expense-period").textContent =
      `${selection.period} · ${periodDates}`;
    list.replaceChildren();

    const categories = [...(data.categories || [])]
      .filter((row) => Number(row.spending_inr) > 0)
      .sort((left, right) => Number(right.spending_inr) - Number(left.spending_inr));
    if (
      state.analysisCategoryFilter &&
      !categories.some((row) => row.category === state.analysisCategoryFilter)
    ) {
      state.analysisCategoryFilter = null;
      byId("category-filter").value = "";
    }
    const totalSpent = Number(data.cards.total_spent) || 0;
    if (!categories.length || totalSpent <= 0) {
      list.append(make("li", "category-expense-empty", "No expenses in this duration."));
      return;
    }

    const rowsToAnimate = [];
    for (const category of categories) {
      const amount = Number(category.spending_inr) || 0;
      const share = Math.max(0, Math.min(100, (amount / totalSpent) * 100));
      const color =
        CATEGORY_COLORS[category.category] || CATEGORY_COLORS.Miscellaneous;
      const listItem = make("li");
      const item = make("button", "category-expense-row");
      item.type = "button";
      item.dataset.category = category.category;
      item.dataset.share = share.toFixed(1);
      item.setAttribute(
        "aria-pressed",
        String(state.analysisCategoryFilter === category.category)
      );
      if (state.analysisCategoryFilter === category.category) {
        item.classList.add("is-selected");
      }
      const details = make("div", "category-expense-main");
      const heading = make("div", "category-expense-heading");
      const name = make("span", "category-expense-name");
      const dot = make("span", "category-expense-dot");
      dot.style.backgroundColor = color;
      name.append(dot, make("strong", "", category.category));
      const value = make("strong", "category-expense-amount", money(amount));
      heading.append(name, value);

      const transactionCount = Number(category.transaction_count) || 0;
      const count = make(
        "span",
        "category-expense-count",
        `${transactionCount.toLocaleString("en-IN")} transaction${transactionCount === 1 ? "" : "s"} in this period`
      );
      item.dataset.transactionCount = String(transactionCount);
      const track = make("div", "category-expense-track");
      track.setAttribute("role", "progressbar");
      track.setAttribute("aria-label", `${category.category} share of total spending`);
      track.setAttribute("aria-valuemin", "0");
      track.setAttribute("aria-valuemax", "100");
      track.setAttribute("aria-valuenow", share.toFixed(1));
      const fill = make("span", "category-expense-fill");
      fill.style.setProperty("--category-color", color);
      fill.style.setProperty("--category-share", `${share}%`);
      track.append(fill);
      details.append(heading, count, track);

      const shareColumn = make("div", "category-share-column");
      shareColumn.append(make("span", "category-share-label", "OF SPEND"));
      const shareValue = make("strong", "category-share-value", "0.0%");
      shareValue.setAttribute(
        "aria-label",
        `${share.toFixed(1)}% of total spending`
      );
      shareColumn.append(shareValue);
      item.append(details, shareColumn);
      listItem.append(item);
      list.append(listItem);
      rowsToAnimate.push({ item, shareValue, share });
    }

    const revealRow = ({ item, shareValue, share }) => {
      animateCategoryShare(item, shareValue, share);
    };

    if ("IntersectionObserver" in window) {
      let remaining = rowsToAnimate.length;
      state.categoryExpenseObserver = new IntersectionObserver((entries) => {
        for (const entry of entries) {
          if (!entry.isIntersecting) continue;
          const row = rowsToAnimate.find(({ item }) => item === entry.target);
          if (row) revealRow(row);
          state.categoryExpenseObserver.unobserve(entry.target);
          remaining -= 1;
        }
        if (!remaining) {
          state.categoryExpenseObserver.disconnect();
          state.categoryExpenseObserver = null;
        }
      }, { threshold: 0.15 });
      rowsToAnimate.forEach(({ item }) =>
        state.categoryExpenseObserver.observe(item)
      );
    } else {
      rowsToAnimate.forEach(revealRow);
    }
  }

  function selectCategoryExpense(event) {
    const button = event.target.closest(".category-expense-row");
    if (!button) return;
    const category = button.dataset.category;
    state.analysisCategoryFilter =
      state.analysisCategoryFilter === category ? null : category;
    byId("category-filter").value = state.analysisCategoryFilter || "";
    updateCategoryRowSelection();
    if (state.analysisCategoryFilter) {
      animateCategoryShare(
        button,
        button.querySelector(".category-share-value"),
        Number(button.dataset.share),
        true
      );
    }
    renderTransactions();
    if (state.analysisCategoryFilter) {
      showToast(
        `Showing ${button.dataset.transactionCount} ${category} transaction(s) for this period.`
      );
      byId("review").scrollIntoView({ behavior: "smooth", block: "start" });
    } else {
      showToast("Category filter cleared.");
    }
  }

  function changeTransactionCategoryFilter() {
    state.analysisCategoryFilter = null;
    updateCategoryRowSelection();
    renderTransactions();
  }

  function renderAnalysis() {
    const data = state.analysis;
    if (!data) return;
    const cards = data.cards;
    byId("metric-spent").textContent = money(cards.total_spent);
    byId("metric-received").textContent = money(cards.total_received);
    byId("metric-net").textContent = money(cards.net_flow);
    byId("metric-top-category").textContent = cards.top_category;
    byId("metric-review").textContent = Number(cards.needs_review).toLocaleString("en-IN");
    byId("analysis-subtitle").textContent =
      `${data.selection.start_date} to ${data.selection.end_date} · ` +
      `${Number(cards.transaction_count).toLocaleString("en-IN")} transaction(s)`;

    renderCharts(data);
    const hadCategoryFilter = Boolean(state.analysisCategoryFilter);
    renderCategoryExpenses(data);
    updatePeriodNavigation();
    if (hadCategoryFilter || state.analysisCategoryFilter) renderTransactions();
  }

  async function downloadFile(button) {
    if (!state.sessionId) return;
    const format = button.dataset.format;
    const params = analysisQuery();
    button.disabled = true;
    setJourney(3, true);
    try {
      const response = await fetch(
        `/api/session/${encodeURIComponent(state.sessionId)}/download.${format}?${params.toString()}`,
        { cache: "no-store", credentials: "omit" }
      );
      if (!response.ok) {
        await responseJson(response);
      }
      const blob = await response.blob();
      const link = document.createElement("a");
      const url = URL.createObjectURL(blob);
      link.href = url;
      link.download = `MoneyTrail_${dataDate("start")}_${dataDate("end")}.${format}`;
      link.click();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
      showToast(`${format.toUpperCase()} report is ready.`);
      setJourney(3);
    } catch (error) {
      setJourney(2);
      showToast(error.message || "Could not prepare this download.");
    } finally {
      button.disabled = false;
    }
  }

  function dataDate(side) {
    const selected = state.analysis && state.analysis.selection;
    return selected ? selected[`${side}_date`].replaceAll("-", "") : "statement";
  }

  function updateDurationControls() {
    const isCustom = byId("duration-select").value === "Custom";
    byId("custom-dates").hidden = !isCustom;
    byId("anchor-date").hidden = isCustom;
    updatePeriodNavigation();
    loadAnalysis();
  }

  function dateFromInput(value) {
    const [year, month, day] = value.split("-").map(Number);
    return new Date(year, month - 1, day);
  }

  function dateInputValue(value) {
    return [
      value.getFullYear(),
      String(value.getMonth() + 1).padStart(2, "0"),
      String(value.getDate()).padStart(2, "0"),
    ].join("-");
  }

  function periodBoundsForAnchor(period, anchorValue) {
    const anchor = dateFromInput(anchorValue);
    if (period === "Day") return { start: anchor, end: anchor };
    if (period === "Week") {
      const start = new Date(anchor);
      start.setDate(start.getDate() - ((start.getDay() + 6) % 7));
      const end = new Date(start);
      end.setDate(end.getDate() + 6);
      return { start, end };
    }
    if (period === "Month") {
      return {
        start: new Date(anchor.getFullYear(), anchor.getMonth(), 1),
        end: new Date(anchor.getFullYear(), anchor.getMonth() + 1, 0),
      };
    }
    if (period === "Year") {
      return {
        start: new Date(anchor.getFullYear(), 0, 1),
        end: new Date(anchor.getFullYear(), 11, 31),
      };
    }
    return null;
  }

  function adjacentPeriodAnchor(direction) {
    const period = byId("duration-select").value;
    const bounds = periodBoundsForAnchor(period, byId("anchor-date").value);
    if (!bounds || !state.metadata) return null;
    const adjacent = new Date(direction < 0 ? bounds.start : bounds.end);
    adjacent.setDate(adjacent.getDate() + direction);
    const value = dateInputValue(adjacent);
    if (value < state.metadata.start_date || value > state.metadata.end_date) {
      return null;
    }
    return value;
  }

  function updatePeriodNavigation() {
    const period = byId("duration-select").value;
    const isCustom = period === "Custom";
    for (const [id, direction, label] of [
      ["previous-period", -1, "Previous"],
      ["next-period", 1, "Next"],
    ]) {
      const button = byId(id);
      button.hidden = isCustom;
      button.title = `${label} ${period.toLowerCase()}`;
      button.setAttribute("aria-label", `${label} ${period.toLowerCase()}`);
      button.disabled = isCustom || adjacentPeriodAnchor(direction) === null;
    }
  }

  function stepPeriod(direction) {
    const nextAnchor = adjacentPeriodAnchor(direction);
    if (!nextAnchor) return;
    byId("anchor-date").value = nextAnchor;
    updatePeriodNavigation();
    loadAnalysis();
  }

  async function clearSession() {
    if (state.sessionId) {
      try {
        const response = await fetch(
          `/api/session/${encodeURIComponent(state.sessionId)}`,
          { method: "DELETE", cache: "no-store", credentials: "omit" }
        );
        await responseJson(response);
      } catch (error) {
        showToast(`Could not clear the server session: ${error.message}`);
        return;
      }
    }
    for (const chart of state.charts.values()) chart.dispose();
    state.charts.clear();
    state.sessionId = null;
    state.transactions = [];
    state.metadata = null;
    state.analysis = null;
    state.analysisCategoryFilter = null;
    if (state.categoryExpenseObserver) {
      state.categoryExpenseObserver.disconnect();
      state.categoryExpenseObserver = null;
    }
    byId("workspace").hidden = true;
    byId("clear-button").hidden = true;
    byId("upload-form").reset();
    byId("file-label").textContent = "Drop your statement here";
    byId("password-wrap").hidden = true;
    byId("scan-status").hidden = true;
    byId("statement-file").value = "";
    byId("transaction-rows").replaceChildren();
    byId("transaction-search").value = "";
    byId("category-filter").value = "";
    byId("duration-select").value = "Month";
    byId("custom-dates").hidden = true;
    byId("anchor-date").hidden = false;
    updatePeriodNavigation();
    setJourney(0);
    window.scrollTo({ top: 0, behavior: "smooth" });
    showToast("Session cleared. Your next statement starts fresh.");
  }

  function toggleTheme() {
    state.dark = !state.dark;
    document.body.classList.toggle("dark", state.dark);
    byId("theme-toggle").setAttribute(
      "aria-label",
      state.dark ? "Switch to light theme" : "Switch to dark theme"
    );
    if (state.analysis) renderCharts(state.analysis);
  }

  function setFileLabel(file) {
    byId("file-label").textContent = file ? file.name : "Drop your statement here";
    byId("password-wrap").hidden = !file || !file.name.toLowerCase().endsWith(".pdf");
  }

  function installEvents() {
    byId("upload-form").addEventListener("submit", scanFile);
    byId("statement-file").addEventListener("change", (event) => {
      setFileLabel(event.target.files[0]);
      byId("scan-status").hidden = true;
      setJourney(0);
    });
    byId("drop-zone").addEventListener("dragover", (event) => {
      event.preventDefault();
      byId("drop-zone").classList.add("dragging");
    });
    byId("drop-zone").addEventListener("dragleave", () => {
      byId("drop-zone").classList.remove("dragging");
    });
    byId("drop-zone").addEventListener("drop", (event) => {
      event.preventDefault();
      byId("drop-zone").classList.remove("dragging");
      const file = event.dataTransfer.files[0];
      if (!file) return;
      const transfer = new DataTransfer();
      transfer.items.add(file);
      byId("statement-file").files = transfer.files;
      setFileLabel(file);
      byId("scan-status").hidden = true;
    });
    byId("theme-toggle").addEventListener("click", toggleTheme);
    byId("clear-button").addEventListener("click", clearSession);
    byId("transaction-search").addEventListener("input", renderTransactions);
    byId("category-filter").addEventListener("change", changeTransactionCategoryFilter);
    byId("transaction-sort").addEventListener("change", renderTransactions);
    byId("transaction-rows").addEventListener("change", updateCategory);
    byId("category-expenses").addEventListener("click", selectCategoryExpense);
    byId("duration-select").addEventListener("change", updateDurationControls);
    byId("anchor-date").addEventListener("change", loadAnalysis);
    byId("previous-period").addEventListener("click", () => stepPeriod(-1));
    byId("next-period").addEventListener("click", () => stepPeriod(1));
    byId("custom-start").addEventListener("change", loadAnalysis);
    byId("custom-end").addEventListener("change", loadAnalysis);
    document.querySelectorAll(".download-button").forEach((button) => {
      button.addEventListener("click", () => downloadFile(button));
    });
    window.addEventListener("resize", () => {
      for (const chart of state.charts.values()) chart.resize();
    });
    window.addEventListener("pagehide", () => {
      if (state.sessionId && navigator.sendBeacon) {
        navigator.sendBeacon(
          `/api/session/${encodeURIComponent(state.sessionId)}/clear`,
          new Blob([], { type: "text/plain" })
        );
      }
    });
  }

  installEvents();
})();
