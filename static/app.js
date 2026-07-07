const state = {
  dashboard: null,
  filter: "ALL",
  summaryCurrency: "MYR",
  allocationView: "market",
  sort: { key: "default", direction: "asc" },
};

const $ = (id) => document.getElementById(id);

function money(value, currency) {
  if (value === null || value === undefined || Number.isNaN(value)) return "--";
  return new Intl.NumberFormat("en-US", {
    style: "currency",
    currency,
    maximumFractionDigits: 2,
  }).format(value);
}

function moneyPrecise(value, currency) {
  if (value === null || value === undefined || Number.isNaN(value)) return "--";
  return new Intl.NumberFormat("en-US", {
    style: "currency",
    currency,
    maximumFractionDigits: 6,
  }).format(value);
}

function number(value, digits = 4) {
  if (value === null || value === undefined || Number.isNaN(value)) return "--";
  return new Intl.NumberFormat("en-US", {
    maximumFractionDigits: digits,
  }).format(value);
}

function pct(value) {
  if (value === null || value === undefined || Number.isNaN(value)) return "--";
  return `${value.toFixed(2)}%`;
}

function toneClass(value) {
  if (value > 0) return "gain";
  if (value < 0) return "loss";
  return "";
}

function formatDateTime(value) {
  if (!value) return "Not refreshed";
  return value.replace("T", " ");
}

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, (char) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    "\"": "&quot;",
    "'": "&#39;",
  }[char]));
}

async function api(path, options = {}) {
  const response = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  const text = await response.text();
  let payload = {};
  try {
    payload = text ? JSON.parse(text) : {};
  } catch {
    payload = { error: text || "Unexpected server response" };
  }
  if (!response.ok) {
    throw new Error(payload.error || "Request failed");
  }
  return payload;
}

function setFormError(message) {
  const error = $("form-error");
  error.textContent = message || "";
  error.classList.toggle("visible", Boolean(message));
}

async function loadDashboard() {
  state.dashboard = await api("/api/dashboard");
  render();
}

function renderSummary() {
  const { summary, fx, lastRefresh, providerNote } = state.dashboard;
  const primary = state.summaryCurrency;
  const secondary = primary === "MYR" ? "USD" : "MYR";
  $("provider-note").textContent = providerNote;
  $("summary-value-primary").textContent = money(summary[`value${primary}`], primary);
  $("summary-value-secondary").textContent = money(summary[`value${secondary}`], secondary);
  $("summary-cost-primary").textContent = money(summary[`marketValue${primary}`], primary);
  $("summary-cost-secondary").textContent = money(summary[`marketValue${secondary}`], secondary);
  $("summary-gain-primary").textContent = `${money(summary[`gain${primary}`], primary)} / ${pct(summary.gainLossPercent)}`;
  $("summary-gain-primary").className = toneClass(summary[`gain${primary}`]);
  $("summary-gain-secondary").textContent = money(summary[`gain${secondary}`], secondary);
  $("summary-fx").textContent = fx ? `USD/MYR ${number(fx.rate, 4)}` : "FX unavailable";
  $("summary-refresh").textContent = refreshStatusText(lastRefresh, state.dashboard.lastRefreshAttempt);
  document.querySelectorAll(".currency-button").forEach((button) => {
    const active = button.dataset.currency === primary;
    button.classList.toggle("active", active);
    button.setAttribute("aria-pressed", String(active));
  });
}

function renderAllocations() {
  const bars = $("allocation-bars");
  const allocations = state.dashboard.allocations || {};
  const items = (allocations[state.allocationView] || []).filter((item) => item.valueMYR || item.valueUSD);
  const currency = state.summaryCurrency;
  const visibleItems = state.allocationView === "holding" ? items.slice(0, 8) : items;
  document.querySelectorAll(".allocation-tab").forEach((button) => {
    const active = button.dataset.allocation === state.allocationView;
    button.classList.toggle("active", active);
    button.setAttribute("aria-pressed", String(active));
  });
  bars.innerHTML = visibleItems.length
    ? visibleItems.map((item) => {
        const width = Math.max(2, Math.min(100, item.percent || 0));
        return `
        <div class="allocation-row">
          <div class="allocation-label">
            <strong>${escapeHtml(item.label)}</strong>
            <span>${money(item[`value${currency}`], currency)} / ${pct(item.percent)}</span>
          </div>
          <div class="allocation-track" aria-hidden="true">
            <div class="allocation-fill" style="width: ${width}%"></div>
          </div>
        </div>
      `;
      }).join("")
    : `<div class="empty-state visible">No allocation data yet.</div>`;
}

function renderSortState() {
  document.querySelectorAll(".sort-button").forEach((button) => {
    const active = button.dataset.sort === state.sort.key;
    button.classList.toggle("active", active);
    button.textContent = button.dataset.label || button.textContent;
    if (!button.dataset.label) button.dataset.label = button.textContent;
    if (active) {
      button.textContent = `${button.dataset.label} ${state.sort.direction}`;
    }
  });
}

function refreshStatusText(lastRefresh, lastAttempt) {
  if (!lastAttempt) return formatDateTime(lastRefresh);
  const attempted = formatDateTime(lastAttempt.attempted_at);
  const counts = `${lastAttempt.refreshed_count} fresh / ${lastAttempt.stale_count} stale / ${lastAttempt.failed_count} failed`;
  return `Attempt ${attempted} / ${counts}`;
}

function renderQuality() {
  const quality = state.dashboard.quality;
  const strip = $("quality-strip");
  if (!quality) {
    strip.innerHTML = "";
    return;
  }
  strip.innerHTML = `
    <span class="quality-pill ${quality.prices.status}">${escapeHtml(quality.prices.label)}</span>
    <span class="quality-pill ${quality.fx.status}">${escapeHtml(quality.fx.label)}</span>
  `;
}

function sourceText(holding) {
  if (!holding.price) return "No price";
  const provider = escapeHtml(holding.price.providerLabel || holding.price.provider || "Unknown");
  const labels = [`<span class="source-pill provider">${provider}</span>`];
  const error = escapeHtml(holding.price.error || "Price error");
  if (holding.price.status === "stale") {
    labels.push(`<span class="source-pill stale" title="${error}" aria-label="${error}">!</span>`);
  } else if (holding.price.status !== "ok") {
    labels.push(`<span class="source-pill error" title="${error}" aria-label="${error}">!</span>`);
  }
  const detail = holding.price.as_of_date || "";
  const detailHtml = detail ? `<div class="source-detail">${escapeHtml(detail)}</div>` : "";
  return `
    <div class="source-labels">${labels.join("")}</div>
    ${detailHtml}
  `;
}

function filterHolding(holding) {
  if (state.filter === "ALL") return true;
  if (state.filter === "US" || state.filter === "MY") return holding.market === state.filter;
  if (state.filter === "ISSUES") return !holding.price || holding.price.status !== "ok";
  if (state.filter === "GAINERS") return holding.gainLossLocal > 0;
  if (state.filter === "LOSERS") return holding.gainLossLocal < 0;
  if (state.filter === "MANUAL") return holding.manualPrice !== null && holding.manualPrice !== undefined;
  return true;
}

function sortValue(holding, key) {
  if (key === "default") return `${holding.market}.${holding.symbol}`;
  if (key === "symbol") return holding.displayTicker || holding.symbol;
  if (key === "market") return holding.market;
  if (key === "source") {
    const status = holding.price ? holding.price.status : "none";
    const provider = holding.price ? holding.price.providerLabel || holding.price.provider || "" : "";
    return `${status}.${provider}`;
  }
  return holding[key];
}

function sortedHoldings(holdings) {
  const { key, direction } = state.sort;
  const multiplier = direction === "asc" ? 1 : -1;
  return [...holdings].sort((a, b) => {
    const left = sortValue(a, key);
    const right = sortValue(b, key);
    if (typeof left === "string" || typeof right === "string") {
      return String(left ?? "").localeCompare(String(right ?? "")) * multiplier;
    }
    const leftNumber = left ?? Number.NEGATIVE_INFINITY;
    const rightNumber = right ?? Number.NEGATIVE_INFINITY;
    if (leftNumber === rightNumber) {
      return `${a.market}.${a.symbol}`.localeCompare(`${b.market}.${b.symbol}`);
    }
    return (leftNumber - rightNumber) * multiplier;
  });
}

function renderRows() {
  const body = $("holdings-body");
  const holdings = sortedHoldings(state.dashboard.holdings.filter(filterHolding));
  $("row-count").textContent = `${holdings.length} holding${holdings.length === 1 ? "" : "s"}`;
  $("empty-state").classList.toggle("visible", holdings.length === 0);
  renderSortState();
  body.innerHTML = holdings
    .map((holding) => {
      const gainClass = toneClass(holding.gainLossLocal);
      const source = sourceText(holding);
      const sourceClass = holding.price && holding.price.status === "stale"
        ? "status-stale"
        : holding.price && holding.price.status !== "ok" ? "status-error" : "subtle";
      return `
        <tr>
          <td data-label="Symbol">
            <div class="symbol">${escapeHtml(holding.displayTicker || holding.symbol)}</div>
            <div class="subtle">${escapeHtml(holding.market)}</div>
          </td>
          <td class="num" data-label="Qty">${number(holding.quantity)}</td>
          <td class="num" data-label="Total cost">${money(holding.totalCostBasis, holding.currency)}</td>
          <td class="num" data-label="Avg cost">${moneyPrecise(holding.averageCost, holding.currency)}</td>
          <td class="num" data-label="Latest">${moneyPrecise(holding.latestPrice, holding.currency)}</td>
          <td class="num" data-label="Value">${money(holding.marketValueLocal, holding.currency)}</td>
          <td class="num ${gainClass}" data-label="P/L">
            ${money(holding.gainLossLocal, holding.currency)}
            <div class="subtle">${pct(holding.gainLossPercent)}</div>
          </td>
          <td class="num" data-label="MYR">${money(holding.valueMYR, "MYR")}</td>
          <td class="${sourceClass}" data-label="Source">${source}</td>
          <td data-label="Actions">
            <div class="row-actions">
              <button type="button" data-action="edit" data-id="${holding.id}">Edit</button>
              <button type="button" data-action="delete" data-id="${holding.id}">Delete</button>
            </div>
          </td>
        </tr>
      `;
    })
    .join("");
}

function render() {
  renderQuality();
  renderSummary();
  renderAllocations();
  renderRows();
}

function clearForm() {
  $("holding-form").reset();
  $("holding-id").value = "";
  $("market").value = "US";
  $("form-title").textContent = "Add holding";
  setFormError("");
}

function fillForm(holding) {
  $("holding-id").value = holding.id;
  $("market").value = holding.market;
  $("symbol").value = holding.symbol;
  $("quantity").value = holding.quantity;
  $("cost-value").value = holding.averageCost ?? "";
  $("manual-price").value = holding.manualPrice ?? "";
  $("notes").value = holding.notes || "";
  $("form-title").textContent = `Edit ${holding.displaySymbol}`;
}

function formPayload() {
  const quantity = Number($("quantity").value);
  const averageCost = Number($("cost-value").value);
  return {
    market: $("market").value,
    symbol: $("symbol").value,
    quantity,
    totalCostBasis: quantity * averageCost,
    manualPrice: $("manual-price").value === "" ? null : Number($("manual-price").value),
    notes: $("notes").value,
  };
}

async function saveHolding(event) {
  event.preventDefault();
  setFormError("");
  const id = $("holding-id").value;
  const method = id ? "PUT" : "POST";
  const path = id ? `/api/holdings/${id}` : "/api/holdings";
  try {
    state.dashboard = await api(path, {
      method,
      body: JSON.stringify(formPayload()),
    });
    clearForm();
    render();
  } catch (error) {
    setFormError(error.message);
  }
}

function exportHoldings(format) {
  window.location.href = `/api/export?format=${format}`;
}

async function importHoldings(file) {
  if (!file) return;
  const format = file.name.toLowerCase().endsWith(".csv") ? "csv" : "json";
  const payload = await api(`/api/import?format=${format}`, {
    method: "POST",
    body: await file.text(),
  });
  state.dashboard = payload.dashboard;
  render();
}

async function syncMoomoo(button) {
  button.disabled = true;
  const originalText = button.textContent;
  button.textContent = "Refreshing";
  try {
    const payload = await api("/api/moomoo/import", { method: "POST" });
    state.dashboard = payload.dashboard;
    render();
  } finally {
    button.disabled = false;
    button.textContent = originalText;
  }
}

document.addEventListener("click", async (event) => {
  const target = event.target;
  if (!(target instanceof HTMLElement)) return;

  if (target.matches(".tab")) {
    state.filter = target.dataset.filter;
    document.querySelectorAll(".tab").forEach((tab) => tab.classList.remove("active"));
    target.classList.add("active");
    renderRows();
  }

  if (target.matches(".allocation-tab")) {
    state.allocationView = target.dataset.allocation;
    renderAllocations();
  }

  if (target.matches(".sort-button")) {
    const key = target.dataset.sort;
    const sameKey = state.sort.key === key;
    state.sort = {
      key,
      direction: sameKey && state.sort.direction === "asc" ? "desc" : "asc",
    };
    renderRows();
  }

  if (target.matches(".currency-button")) {
    state.summaryCurrency = target.dataset.currency;
    renderSummary();
    renderAllocations();
  }

  if (target.dataset.action === "export-json") {
    exportHoldings("json");
  }

  if (target.dataset.action === "export-csv") {
    exportHoldings("csv");
  }

  if (target.dataset.action === "import") {
    $("import-file").click();
  }

  if (target.dataset.action === "edit") {
    const holding = state.dashboard.holdings.find((item) => String(item.id) === target.dataset.id);
    if (holding) fillForm(holding);
  }

  if (target.dataset.action === "delete") {
    const holding = state.dashboard.holdings.find((item) => String(item.id) === target.dataset.id);
    const label = holding ? `${holding.displayTicker || holding.displaySymbol} (${holding.market})` : "";
    if (!holding || !confirm(`Delete ${label}?`)) return;
    state.dashboard = await api(`/api/holdings/${holding.id}`, { method: "DELETE" });
    render();
  }
});

$("holding-form").addEventListener("submit", saveHolding);
$("clear-button").addEventListener("click", clearForm);
$("refresh-button").addEventListener("click", async (event) => {
  try {
    await syncMoomoo(event.currentTarget);
  } catch (error) {
    alert(error.message);
  }
});
$("import-file").addEventListener("change", async (event) => {
  try {
    await importHoldings(event.target.files[0]);
  } catch (error) {
    alert(error.message);
  } finally {
    event.target.value = "";
  }
});

loadDashboard().catch((error) => {
  $("provider-note").textContent = error.message;
});
