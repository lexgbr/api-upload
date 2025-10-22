const envStatusEl = document.querySelector("#env-status");
const summaryEls = document.querySelectorAll("[data-summary]");
const lastEntryEl = document.querySelector("#summary-last");

const jsonForm = document.querySelector("#json-form");
const jsonResult = document.querySelector("#json-result");
const csvForm = document.querySelector("#csv-form");
const csvResult = document.querySelector("#csv-result");

const logTableBody = document.querySelector("#log-table tbody");
const logLimitSelect = document.querySelector("#log-limit");
const refreshLogsBtn = document.querySelector("#refresh-logs");
const refreshSummaryBtn = document.querySelector("#refresh-summary");

const progressWrapper = document.querySelector("#progress-wrapper");
const progressBar = document.querySelector("#progress-bar");
const progressLabel = document.querySelector("#progress-label");
const jobSummaryEl = document.querySelector("#job-summary");
const summaryClearBtn = document.querySelector("#summary-clear");

const supplierForm = document.querySelector("#supplier-form");
const supplierNameInput = document.querySelector("#supplier-name");
const supplierCodeInput = document.querySelector("#supplier-code");
const supplierContactInput = document.querySelector("#supplier-contact");
const supplierListEl = document.querySelector("#supplier-list");

const dbImportForm = document.querySelector("#db-import-form");
const dbImportSupplierSelect = document.querySelector("#db-import-supplier");
const dbImportNewFields = document.querySelector("#db-import-new");
const dbImportResult = document.querySelector("#db-import-result");

const stockImportForm = document.querySelector("#stock-import-form");
const stockImportSupplierSelect = document.querySelector("#stock-import-supplier");
const stockImportResult = document.querySelector("#stock-import-result");

const stockChangesSupplierSelect = document.querySelector("#stock-changes-supplier");
const stockChangesRefreshBtn = document.querySelector("#stock-changes-refresh");
const stockApplyBtn = document.querySelector("#stock-apply-button");
const stockChangesSummaryEl = document.querySelector("#stock-changes-summary");
const stockChangesTableBody = document.querySelector("#stock-changes-table tbody");

const state = {
  activeJobId: null,
  jobPollTimer: null,
  suppliers: [],
  stockChanges: [],
};

function formatJSON(data) {
  try {
    return JSON.stringify(data, null, 2);
  } catch (err) {
    return String(data);
  }
}

function resetJobUI() {
  progressWrapper?.classList.add("hidden");
  if (progressBar) progressBar.style.width = "0%";
  if (progressLabel) progressLabel.textContent = "Idle";
  if (jobSummaryEl) jobSummaryEl.textContent = "";
}

function updateProgressUI(job) {
  if (!progressWrapper || !progressBar || !progressLabel) return;

  progressWrapper.classList.remove("hidden");
  const total = job.total_rows ?? 0;
  const processed = job.processed_rows ?? 0;
  let percent = total > 0 ? Math.round((processed / total) * 100) : 0;
  if (job.status === "completed") percent = 100;
  progressBar.style.width = `${Math.min(Math.max(percent, 0), 100)}%`;

  const parts = [];
  if (total > 0) parts.push(`${processed}/${total} rows`, `${percent}%`);
  else if (processed > 0) parts.push(`${processed} rows processed`);
  parts.push(job.status);
  if (job.status === "failed" && job.error) parts.push(job.error);

  const totals = job.details?.totals;
  if (totals) parts.push(`OK ${totals.ok || 0}`, `ERR ${totals.err || 0}`);
  else if (job.ok_rows || job.err_rows) parts.push(`OK ${job.ok_rows}`, `ERR ${job.err_rows}`);

  progressLabel.textContent = parts.join(" • ");

  if (!jobSummaryEl) return;
  if (job.status === "completed") {
    if (job.details?.summary) {
      jobSummaryEl.textContent =
        `Job ${job.id} completed.\nUpdated offers: ${job.details.updated_count || 0}\n` +
        `Totals: ${formatJSON(job.details.totals || {})}\n\n` +
        `Summary:\n${formatJSON(job.details.summary)}`;
    } else {
      jobSummaryEl.textContent = `Job ${job.id} completed.\nUpdated offers: ${job.ok_rows}`;
    }
  } else if (job.status === "failed") {
    jobSummaryEl.textContent = `Job ${job.id} failed.\n${job.error || "Unknown error."}`;
    if (job.details?.details) {
      jobSummaryEl.textContent += `\nDetails:\n${formatJSON(job.details.details)}`;
    }
  } else {
    jobSummaryEl.textContent = `Job ${job.id} in progress…`;
  }
}

function startJobPolling(jobId) {
  state.activeJobId = jobId;
  localStorage.setItem("emag_last_job", jobId);
  if (state.jobPollTimer) clearInterval(state.jobPollTimer);
  pollJobStatus();
  state.jobPollTimer = setInterval(pollJobStatus, 1500);
}

function stopJobPolling() {
  if (state.jobPollTimer) {
    clearInterval(state.jobPollTimer);
    state.jobPollTimer = null;
  }
}

async function pollJobStatus() {
  if (!state.activeJobId) return;
  try {
    const resp = await fetch(`/api/jobs/${encodeURIComponent(state.activeJobId)}`);
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    const data = await resp.json();
    if (!data.ok) throw new Error(data.error || "Job status error");
    const job = data.job;
    updateProgressUI(job);

    if (["completed", "failed"].includes(job.status)) {
      stopJobPolling();
      localStorage.removeItem("emag_last_job");
      fetchSummary();
      fetchLogs(logLimitSelect.value);
    }
  } catch (err) {
    progressLabel.textContent = `Job ${state.activeJobId} status unavailable: ${err}`;
    stopJobPolling();
  }
}

async function fetchEnvStatus() {
  try {
    const resp = await fetch("/api/env");
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    const data = await resp.json();
    envStatusEl.textContent = JSON.stringify(data, null, 2);
  } catch (err) {
    envStatusEl.textContent = `Failed to load environment info: ${err}`;
  }
}

async function fetchSummary() {
  try {
    const resp = await fetch("/api/summary");
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    const data = await resp.json();
    if (!data.ok) throw new Error(data.error || "Unknown error");
    const totals = data.totals || {};
    summaryEls.forEach((el) => {
      const key = el.dataset.summary;
      el.textContent = totals[key] ?? 0;
    });
    if (data.last_entry) {
      const entry = data.last_entry;
      lastEntryEl.textContent = `Last entry — row ${entry.row}, product ${entry.product_id}, status ${entry.status}`;
    } else {
      lastEntryEl.textContent = "No entries recorded yet.";
    }
  } catch (err) {
    lastEntryEl.textContent = `Failed to load summary: ${err}`;
  }
}

async function fetchLogs(limit = 50) {
  try {
    const resp = await fetch(`/api/logs?limit=${encodeURIComponent(limit)}`);
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    const data = await resp.json();
    if (!data.ok) throw new Error(data.error || "Unknown error");

    logTableBody.innerHTML = "";
    if (!data.entries || data.entries.length === 0) {
      const row = document.createElement("tr");
      const cell = document.createElement("td");
      cell.colSpan = 5;
      cell.textContent = "No log entries yet.";
      row.appendChild(cell);
      logTableBody.appendChild(row);
      return;
    }

    for (const entry of data.entries) {
      const row = document.createElement("tr");
      const cols = ["row", "product_id", "status", "messages", "http_status"];
      cols.forEach((key) => {
        const cell = document.createElement("td");
        cell.textContent = entry[key] ?? "";
        if (key === "status") {
          if (entry[key] === "OK") cell.classList.add("status-ok");
          else if (entry[key] === "ERR") cell.classList.add("status-err");
          else cell.classList.add("status-info");
        }
        row.appendChild(cell);
      });
      logTableBody.appendChild(row);
    }
  } catch (err) {
    logTableBody.innerHTML = "";
    const row = document.createElement("tr");
    const cell = document.createElement("td");
    cell.colSpan = 5;
    cell.textContent = `Failed to load logs: ${err}`;
    row.appendChild(cell);
    logTableBody.appendChild(row);
  }
}

async function loadSuppliers() {
  try {
    const resp = await fetch("/api/suppliers");
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    const data = await resp.json();
    if (!data.ok) throw new Error(data.error || "Failed to load suppliers");
    state.suppliers = data.suppliers || [];
    renderSuppliers();
  } catch (err) {
    supplierListEl.innerHTML = `<li>Error loading suppliers: ${err}</li>`;
  }
}

function renderSuppliers() {
  supplierListEl.innerHTML = "";
  if (!state.suppliers.length) {
    supplierListEl.innerHTML = "<li>No suppliers yet.</li>";
  } else {
    state.suppliers.forEach((supplier) => {
      const item = document.createElement("li");
      item.textContent = `${supplier.name} (${supplier.code})`;
      supplierListEl.appendChild(item);
    });
  }

  populateSupplierSelect(dbImportSupplierSelect, { includeNew: true });
  populateSupplierSelect(stockImportSupplierSelect, { includeNew: false });
  populateSupplierSelect(stockChangesSupplierSelect, { includeNew: false, includeAll: true });
  toggleNewSupplierFields();
}

function populateSupplierSelect(selectEl, { includeNew = false, includeAll = false } = {}) {
  if (!selectEl) return;
  const currentValue = selectEl.value;
  selectEl.innerHTML = "";
  if (includeAll) {
    const option = document.createElement("option");
    option.value = "";
    option.textContent = "All suppliers";
    selectEl.appendChild(option);
  } else {
    const placeholder = document.createElement("option");
    placeholder.value = "";
    placeholder.textContent = "-- choose supplier --";
    selectEl.appendChild(placeholder);
  }
  state.suppliers.forEach((supplier) => {
    const option = document.createElement("option");
    option.value = supplier.id;
    option.textContent = `${supplier.name} (${supplier.code})`;
    selectEl.appendChild(option);
  });
  if (includeNew) {
    const newOption = document.createElement("option");
    newOption.value = "__new__";
    newOption.textContent = "Add new supplier…";
    selectEl.appendChild(newOption);
  }
  if (currentValue) {
    selectEl.value = currentValue;
  }
}

function toggleNewSupplierFields() {
  if (!dbImportSupplierSelect || !dbImportNewFields) return;
  const value = dbImportSupplierSelect.value;
  if (value === "__new__") {
    dbImportNewFields.classList.remove("hidden");
  } else {
    dbImportNewFields.classList.add("hidden");
  }
}

async function loadStockChanges() {
  const supplierId = stockChangesSupplierSelect?.value;
  const query = supplierId ? `?supplier_id=${encodeURIComponent(supplierId)}` : "";
  try {
    const resp = await fetch(`/api/db/stock/changes${query}`);
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    const data = await resp.json();
    if (!data.ok) throw new Error(data.error || "Failed to load stock changes");
    state.stockChanges = data.products || [];
    renderStockChanges();
  } catch (err) {
    stockChangesSummaryEl.textContent = `Failed to load stock changes: ${err}`;
    stockChangesTableBody.innerHTML = "";
  }
}

function renderStock(stock) {
  if (!Array.isArray(stock) || stock.length === 0) return "-";
  return stock
    .map((entry) => {
      const warehouse = entry.warehouse_id ?? "?";
      const value = entry.value ?? 0;
      return `${warehouse}:${value}`;
    })
    .join(", ");
}

function renderStockChanges() {
  const changes = state.stockChanges;
  if (!changes.length) {
    stockChangesSummaryEl.textContent = "No pending stock changes.";
    stockChangesTableBody.innerHTML = "";
    return;
  }

  stockChangesSummaryEl.textContent = `${changes.length} product(s) have updated stock.`;
  stockChangesTableBody.innerHTML = "";

  changes.forEach((product) => {
    const row = document.createElement("tr");
    const cols = [
      product.id,
      product.name || "",
      product.supplier_name || "",
      renderStock(product.stock_available),
      renderStock(product.stock_synced),
    ];
    cols.forEach((value) => {
      const cell = document.createElement("td");
      cell.textContent = value;
      row.appendChild(cell);
    });
    stockChangesTableBody.appendChild(row);
  });
}

async function applyStockChanges() {
  if (!state.stockChanges.length) {
    stockChangesSummaryEl.textContent = "No products to update.";
    return;
  }
  stockApplyBtn.disabled = true;
  stockApplyBtn.textContent = "Updating…";
  try {
    const productIds = state.stockChanges.map((p) => p.id);
    const resp = await fetch("/api/db/stock/apply", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ product_ids: productIds }),
    });
    const data = await resp.json().catch(() => ({ ok: false, error: "Failed to parse response" }));
    if (!resp.ok || !data.ok) {
      const message = data.error || `HTTP ${resp.status}`;
      stockChangesSummaryEl.textContent = `Stock update failed: ${message}`;
      return;
    }
    stockChangesSummaryEl.textContent = `Updated ${data.updated} product(s).`;
    await loadStockChanges();
    await fetchSummary();
    await fetchLogs(logLimitSelect.value);
  } catch (err) {
    stockChangesSummaryEl.textContent = `Stock update failed: ${err}`;
  } finally {
    stockApplyBtn.disabled = false;
    stockApplyBtn.textContent = "Update Stock on eMAG";
  }
}

// Event handlers
jsonForm.addEventListener("submit", async (evt) => {
  evt.preventDefault();
  const raw = jsonForm.querySelector("#json-input").value.trim();
  if (!raw) {
    jsonResult.textContent = "Please paste a JSON payload first.";
    return;
  }

  let parsed;
  try {
    parsed = JSON.parse(raw);
  } catch (err) {
    jsonResult.textContent = `Invalid JSON: ${err}`;
    return;
  }

  jsonResult.textContent = "Sending request…";
  try {
    const resp = await fetch("/api/payload", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(parsed),
    });
    const data = await resp.json().catch(() => ({ ok: false, error: "Failed to parse server response" }));
    if (!resp.ok || !data.ok) {
      const errorMsg = data.error || `HTTP ${resp.status}`;
      jsonResult.textContent = `Error: ${errorMsg}${data.details ? "\n" + formatJSON(data.details) : ""}`;
      return;
    }
    jsonResult.textContent = `Updated: ${data.updated_count}\nSummary:\n${formatJSON(data.summary)}\n\nRaw response:\n${formatJSON(data.response)}`;
    fetchSummary();
    fetchLogs(logLimitSelect.value);
  } catch (err) {
    jsonResult.textContent = `Request failed: ${err}`;
  }
});

csvForm.addEventListener("submit", async (evt) => {
  evt.preventDefault();
  const fileInput = csvForm.querySelector("#csv-file");
  if (!fileInput.files || fileInput.files.length === 0) {
    csvResult.textContent = "Select a CSV file first.";
    return;
  }

  const file = fileInput.files[0];
  const dryRun = csvForm.querySelector("#csv-dry-run").checked;
  const formData = new FormData();
  formData.append("file", file);
  formData.append("dry_run", dryRun ? "true" : "false");

  csvResult.textContent = "Job queued…";
  resetJobUI();
  progressLabel.textContent = "Queuing job…";

  try {
    const resp = await fetch("/api/upload", {
      method: "POST",
      body: formData,
    });
    const data = await resp.json().catch(() => ({ ok: false, error: "Failed to parse server response" }));
    if (!resp.ok || !data.ok) {
      const errorMsg = data.error || `HTTP ${resp.status}`;
      csvResult.textContent = `Error: ${errorMsg}${data.details ? "\n" + formatJSON(data.details) : ""}`;
      return;
    }
    csvResult.textContent = `Job ${data.job_id} started (${dryRun ? "dry run" : "live"})`;
    progressLabel.textContent = "Starting…";
    startJobPolling(data.job_id);
  } catch (err) {
    csvResult.textContent = `Request failed: ${err}`;
  }
});

supplierForm.addEventListener("submit", async (evt) => {
  evt.preventDefault();
  const name = supplierNameInput.value.trim();
  const code = supplierCodeInput.value.trim();
  const contact = supplierContactInput.value.trim();
  if (!name) {
    supplierNameInput.focus();
    return;
  }
  try {
    const resp = await fetch("/api/suppliers", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name, code: code || undefined, contact_info: contact || undefined }),
    });
    const data = await resp.json().catch(() => ({ ok: false, error: "Failed to parse response" }));
    if (!resp.ok || !data.ok) {
      const message = data.error || `HTTP ${resp.status}`;
      alert(`Failed to add supplier: ${message}`);
      return;
    }
    supplierNameInput.value = "";
    supplierCodeInput.value = "";
    supplierContactInput.value = "";
    await loadSuppliers();
  } catch (err) {
    alert(`Failed to add supplier: ${err}`);
  }
});

dbImportSupplierSelect.addEventListener("change", toggleNewSupplierFields);

dbImportForm.addEventListener("submit", async (evt) => {
  evt.preventDefault();
  const fileInput = document.querySelector("#db-import-file");
  if (!fileInput.files || fileInput.files.length === 0) {
    dbImportResult.textContent = "Select a CSV file first.";
    return;
  }

  const formData = new FormData();
  const supplierValue = dbImportSupplierSelect.value;
  if (supplierValue && supplierValue !== "__new__") {
    formData.append("supplier_id", supplierValue);
  } else {
    const newName = document.querySelector("#db-new-name").value.trim();
    const newCode = document.querySelector("#db-new-code").value.trim();
    const newContact = document.querySelector("#db-new-contact").value.trim();
    if (!newName) {
      dbImportResult.textContent = "Provide a supplier name for the new supplier.";
      return;
    }
    formData.append("supplier_name", newName);
    if (newCode) formData.append("supplier_code", newCode);
    if (newContact) formData.append("supplier_contact", newContact);
  }
  formData.append("file", fileInput.files[0]);

  dbImportResult.textContent = "Importing products…";
  try {
    const resp = await fetch("/api/db/products/import", {
      method: "POST",
      body: formData,
    });
    const data = await resp.json().catch(() => ({ ok: false, error: "Failed to parse response" }));
    if (!resp.ok || !data.ok) {
      const message = data.error || `HTTP ${resp.status}`;
      dbImportResult.textContent = `Import failed: ${message}`;
      return;
    }
    dbImportResult.textContent =
      `Supplier: ${data.supplier.name} (${data.supplier.code})\n` +
      `Rows: ${data.rows}\nInserted: ${data.inserted}\nUpdated: ${data.updated}\n` +
      (data.messages?.length ? `Messages:\n${data.messages.join("\n")}` : "");
    await loadSuppliers();
    await loadStockChanges();
  } catch (err) {
    dbImportResult.textContent = `Import failed: ${err}`;
  }
});

stockImportForm.addEventListener("submit", async (evt) => {
  evt.preventDefault();
  if (!stockImportSupplierSelect.value) {
    stockImportResult.textContent = "Select a supplier first.";
    return;
  }
  const fileInput = document.querySelector("#stock-import-file");
  if (!fileInput.files || fileInput.files.length === 0) {
    stockImportResult.textContent = "Select a CSV file first.";
    return;
  }

  const formData = new FormData();
  formData.append("supplier_id", stockImportSupplierSelect.value);
  formData.append("file", fileInput.files[0]);

  stockImportResult.textContent = "Processing stock…";
  try {
    const resp = await fetch("/api/db/stock/import", {
      method: "POST",
      body: formData,
    });
    const data = await resp.json().catch(() => ({ ok: false, error: "Failed to parse response" }));
    if (!resp.ok || !data.ok) {
      const message = data.error || `HTTP ${resp.status}`;
      stockImportResult.textContent = `Stock import failed: ${message}`;
      return;
    }
    stockImportResult.textContent =
      `Supplier: ${data.supplier.name} (${data.supplier.code})\n` +
      `Rows: ${data.rows}\nUpdated: ${data.updated}\nUnchanged: ${data.unchanged}\n` +
      (data.missing?.length ? `Missing products: ${data.missing.join(", ")}` : "");
    await loadStockChanges();
  } catch (err) {
    stockImportResult.textContent = `Stock import failed: ${err}`;
  }
});

stockChangesRefreshBtn.addEventListener("click", loadStockChanges);
stockApplyBtn.addEventListener("click", applyStockChanges);

if (summaryClearBtn) {
  summaryClearBtn.addEventListener("click", () => {
    if (jobSummaryEl) jobSummaryEl.textContent = "";
  });
}

refreshLogsBtn.addEventListener("click", () => fetchLogs(logLimitSelect.value));
logLimitSelect.addEventListener("change", () => fetchLogs(logLimitSelect.value));
refreshSummaryBtn.addEventListener("click", () => {
  fetchSummary();
  fetchEnvStatus();
});

stockChangesSupplierSelect?.addEventListener("change", loadStockChanges);

function resumeJobFromStorage() {
  const storedId = localStorage.getItem("emag_last_job");
  if (storedId) {
    progressLabel.textContent = `Resuming job ${storedId}…`;
    startJobPolling(storedId);
  }
}

resetJobUI();
fetchEnvStatus();
fetchSummary();
fetchLogs(logLimitSelect.value);
loadSuppliers();
loadStockChanges();
resumeJobFromStorage();
