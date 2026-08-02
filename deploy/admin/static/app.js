/* Admin console front-end logic */
(function () {
  "use strict";

  // ---- State ----
  let currentPage = 0;
  const pageSize = 25;
  let routines = [];

  // ---- Tab switching ----
  const tabBtns = document.querySelectorAll(".tab-btn");
  tabBtns.forEach((btn) => {
    btn.addEventListener("click", () => {
      tabBtns.forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      document.querySelectorAll(".tab-panel").forEach((p) => p.classList.remove("active"));
      document.getElementById("tab-" + btn.dataset.tab).classList.add("active");
      if (btn.dataset.tab === "dashboard") {
        loadRoutines().then(loadRuns);
      }
      if (btn.dataset.tab === "settings") loadSettings();
      if (btn.dataset.tab === "data") loadCollections();
    });
  });

  // ---- Helpers ----
  function esc(s) {
    const div = document.createElement("div");
    div.textContent = s == null ? "" : String(s);
    return div.innerHTML;
  }

  function fmtTime(ts) {
    if (!ts) return "-";
    return new Date(ts * 1000).toLocaleString();
  }

  function badge(cls, text) {
    return `<span class="badge ${esc(cls)}">${esc(text)}</span>`;
  }

  // Load routines into the target + filter dropdowns.
  async function loadRoutines() {
    const resp = await fetch("/admin/api/routines");
    const data = await resp.json();
    routines = data.routines || [];

    // Run Now target dropdown
    const target = document.getElementById("run-target");
    target.innerHTML = "";
    routines.forEach((r) => {
      const opt = document.createElement("option");
      opt.value = r.id;
      opt.textContent = r.name + (r.enabled ? "" : " (disabled)");
      target.appendChild(opt);
    });

    // Filter dropdown
    const filter = document.getElementById("filter-routine");
    const current = filter.value;
    filter.innerHTML = '<option value="">All</option>';
    routines.forEach((r) => {
      const opt = document.createElement("option");
      opt.value = r.id;
      opt.textContent = r.name;
      filter.appendChild(opt);
    });
    if (routines.some((r) => String(r.id) === current)) filter.value = current;

    return data;
  }

  // ---- Dashboard: run history ----
  const runsTable = document.getElementById("runs-table");
  const tbody = runsTable.querySelector("tbody");
  const pageInfo = document.getElementById("page-info");
  const filterTrigger = document.getElementById("filter-trigger");
  const filterStatus = document.getElementById("filter-status");
  const filterRoutine = document.getElementById("filter-routine");

  async function loadRuns() {
    const params = new URLSearchParams({
      page: String(currentPage),
      page_size: String(pageSize),
    });
    if (filterRoutine.value) params.set("routine_id", filterRoutine.value);
    if (filterTrigger.value) params.set("trigger_type", filterTrigger.value);
    if (filterStatus.value) params.set("status", filterStatus.value);

    const resp = await fetch("/admin/api/runs?" + params.toString());
    const data = await resp.json();

    tbody.innerHTML = "";
    if (!data.runs || data.runs.length === 0) {
      tbody.innerHTML = '<tr><td colspan="7" style="text-align:center;color:#888">No runs yet.</td></tr>';
    } else {
      data.runs.forEach((run) => {
        const tr = document.createElement("tr");
        const responseText = run.response_payload || run.error_message || "";
        const responseCell = responseText
          ? `<td class="response-cell" data-payload="${esc(responseText)}" title="Click to view">${esc(responseText.slice(0, 80))}</td>`
          : "<td>-</td>";
        tr.innerHTML = `
          <td>${esc(fmtTime(run.triggered_at))}</td>
          <td>${esc(run.routine_name || "?")}</td>
          <td>${badge(run.trigger_type, run.trigger_type)}</td>
          <td>${badge(run.status, run.status)}</td>
          <td>${run.http_status != null ? esc(run.http_status) : "-"}</td>
          <td>${esc(run.run_id || "-")}</td>
          ${responseCell}
        `;
        tbody.appendChild(tr);
      });
    }

    const totalPages = Math.max(1, Math.ceil(data.total / pageSize));
    pageInfo.textContent = `Page ${data.page + 1} of ${totalPages} (${data.total} runs)`;
    document.getElementById("btn-prev").disabled = data.page <= 0;
    document.getElementById("btn-next").disabled = data.page >= totalPages - 1;
  }

  // Click on a response cell -> show modal
  tbody.addEventListener("click", (e) => {
    const cell = e.target.closest(".response-cell");
    if (!cell) return;
    openModal(cell.dataset.payload || "");
  });

  document.getElementById("btn-prev").addEventListener("click", () => {
    if (currentPage > 0) { currentPage--; loadRuns(); }
  });
  document.getElementById("btn-next").addEventListener("click", () => {
    currentPage++; loadRuns();
  });
  document.getElementById("btn-refresh").addEventListener("click", loadRuns);
  filterRoutine.addEventListener("change", () => { currentPage = 0; loadRuns(); });
  filterTrigger.addEventListener("change", () => { currentPage = 0; loadRuns(); });
  filterStatus.addEventListener("change", () => { currentPage = 0; loadRuns(); });

  // ---- Manual run ----
  const runNowStatus = document.getElementById("run-now-status");
  document.getElementById("btn-run-now").addEventListener("click", async () => {
    const routineId = document.getElementById("run-target").value;
    if (!routineId) {
      runNowStatus.textContent = "No routines configured. Add one in Settings.";
      runNowStatus.className = "status err";
      return;
    }
    runNowStatus.textContent = "Firing...";
    runNowStatus.className = "status";
    try {
      const resp = await fetch(`/admin/api/routines/${routineId}/trigger`, { method: "POST" });
      const data = await resp.json();
      if (data.ok) {
        runNowStatus.textContent = `Fired (HTTP ${data.http_status})${data.run_id ? " run_id=" + data.run_id : ""}`;
        runNowStatus.className = "status ok";
      } else {
        runNowStatus.textContent = "Error: " + (data.error || "unknown");
        runNowStatus.className = "status err";
      }
    } catch (err) {
      runNowStatus.textContent = "Error: " + err.message;
      runNowStatus.className = "status err";
    }
    loadRuns();
  });

  // ---- Settings: routines ----
  const schedulerState = document.getElementById("scheduler-state");
  const routinesList = document.getElementById("routines-list");
  const routineForm = document.getElementById("routine-form");
  const routineStatus = document.getElementById("routine-status");

  async function loadSettings() {
    const data = await loadRoutines();

    if (data.scheduler_running) {
      schedulerState.textContent = "Scheduler is RUNNING";
      schedulerState.className = "state running";
    } else {
      schedulerState.textContent = "Scheduler is STOPPED";
      schedulerState.className = "state stopped";
    }

    renderRoutineCards();
  }

  function renderRoutineCards() {
    routinesList.innerHTML = "";
    if (routines.length === 0) {
      routinesList.innerHTML = '<p style="color:#888">No routines yet. Click "+ Add Routine" to create one.</p>';
      return;
    }
    routines.forEach((r) => {
      const card = document.createElement("div");
      card.className = "routine-card";
      card.innerHTML = `
        <div class="routine-card-header">
          <strong>${esc(r.name || "(unnamed)")}</strong>
          ${r.enabled ? badge("fired", "enabled") : badge("error", "disabled")}
        </div>
        <div class="routine-card-body">
          <div><span class="dim">URL:</span> ${esc(r.routine_url || "")}</div>
          <div><span class="dim">Cron:</span> ${esc(r.cron_expression || "")}</div>
          <div><span class="dim">Timezone:</span> ${esc(r.timezone || "Asia/Kolkata")}</div>
          <div><span class="dim">Token:</span> ${esc(r.routine_token || "")}</div>
          <div><span class="dim">Extra:</span> ${esc(r.extra_text || "")}</div>
        </div>
        <div class="routine-card-actions">
          <button class="btn edit-routine" data-id="${r.id}">Edit</button>
          <button class="btn delete-routine" data-id="${r.id}">Delete</button>
          <button class="btn trigger-routine" data-id="${r.id}">Run Now</button>
          <span class="status trigger-status-${r.id}"></span>
        </div>
      `;
      routinesList.appendChild(card);
    });

    // Wire card buttons
    routinesList.querySelectorAll(".edit-routine").forEach((btn) => {
      btn.addEventListener("click", () => openRoutineForm(Number(btn.dataset.id)));
    });
    routinesList.querySelectorAll(".delete-routine").forEach((btn) => {
      btn.addEventListener("click", () => deleteRoutine(Number(btn.dataset.id)));
    });
    routinesList.querySelectorAll(".trigger-routine").forEach((btn) => {
      btn.addEventListener("click", () => triggerRoutineFromCard(Number(btn.dataset.id), btn));
    });
  }

  // ---- Add / Edit form ----
  document.getElementById("btn-add-routine").addEventListener("click", () => {
    openRoutineForm(null);
  });
  document.getElementById("btn-cancel-routine").addEventListener("click", () => {
    routineForm.classList.add("hidden");
    routineStatus.textContent = "";
    routineStatus.className = "status";
  });

  function openRoutineForm(id) {
    const formTitle = document.getElementById("routine-form-title");
    const r = id != null ? routines.find((x) => x.id === id) : null;

    document.getElementById("r_id").value = r ? r.id : "";
    document.getElementById("r_name").value = r ? r.name : "";
    document.getElementById("r_url").value = r ? r.routine_url : "";
    document.getElementById("r_token").value = r && r.routine_token !== "***" ? r.routine_token : "";
    document.getElementById("r_cron").value = r ? r.cron_expression : "*/10 9-14 * * mon-fri;0,10,20,30 15 * * mon-fri";
    document.getElementById("r_timezone").value = r ? r.timezone : "Asia/Kolkata";
    document.getElementById("r_extra").value = r ? r.extra_text : "";
    document.getElementById("r_enabled").value = r && !r.enabled ? "false" : "true";
    formTitle.textContent = r ? "Edit Routine" : "Add Routine";
    routineStatus.textContent = "";
    routineStatus.className = "status";
    routineForm.classList.remove("hidden");
  }

  document.getElementById("btn-save-routine").addEventListener("click", async () => {
    const id = document.getElementById("r_id").value;
    const payload = {
      name: document.getElementById("r_name").value.trim(),
      routine_url: document.getElementById("r_url").value.trim(),
      routine_token: document.getElementById("r_token").value,
      cron_expression: document.getElementById("r_cron").value.trim(),
      timezone: document.getElementById("r_timezone").value.trim(),
      extra_text: document.getElementById("r_extra").value,
      enabled: document.getElementById("r_enabled").value,
    };
    routineStatus.textContent = "Saving...";
    routineStatus.className = "status";
    try {
      const url = id ? `/admin/api/routines/${id}` : "/admin/api/routines";
      const resp = await fetch(url, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const data = await resp.json();
      if (resp.ok) {
        routineStatus.textContent = id ? "Updated." : "Created.";
        routineStatus.className = "status ok";
        routineForm.classList.add("hidden");
        loadSettings();
      } else {
        routineStatus.textContent = "Error: " + (data.error || "unknown");
        routineStatus.className = "status err";
      }
    } catch (err) {
      routineStatus.textContent = "Error: " + err.message;
      routineStatus.className = "status err";
    }
  });

  // ---- Delete ----
  async function deleteRoutine(id) {
    if (!confirm("Delete this routine? Its run history will remain.")) return;
    const resp = await fetch(`/admin/api/routines/${id}`, { method: "DELETE" });
    if (resp.ok) {
      loadSettings();
    } else {
      const data = await resp.json().catch(() => ({}));
      alert("Delete failed: " + (data.error || "unknown"));
    }
  }

  // ---- Trigger from card ----
  async function triggerRoutineFromCard(id, btn) {
    const statusEl = document.querySelector(`.trigger-status-${id}`);
    if (statusEl) {
      statusEl.textContent = "Firing...";
      statusEl.className = "status";
    }
    const resp = await fetch(`/admin/api/routines/${id}/trigger`, { method: "POST" });
    const data = await resp.json();
    if (statusEl) {
      if (data.ok) {
        statusEl.textContent = `HTTP ${data.http_status}`;
        statusEl.className = "status ok";
      } else {
        statusEl.textContent = "Error";
        statusEl.className = "status err";
      }
    }
  }

  // ---- Data: MCP JSON document store ----
  let dataCollection = null;
  let dataPage = 0;
  const dataPageSize = 25;

  const dataTbody = document.querySelector("#data-table tbody");
  const dataPageInfo = document.getElementById("data-page-info");
  const dataStats = document.getElementById("data-stats");
  const collectionsList = document.getElementById("collections-list");
  const btnWipe = document.getElementById("btn-data-wipe");

  function fmtBytes(n) {
    if (n == null) return "-";
    if (n < 1024) return n + " B";
    if (n < 1024 * 1024) return (n / 1024).toFixed(1) + " KB";
    return (n / (1024 * 1024)).toFixed(1) + " MB";
  }

  async function loadCollections() {
    try {
      const resp = await fetch("/admin/api/data/collections");
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.error || "failed to load");

      const s = data.stats || {};
      dataStats.textContent =
        `${s.documents || 0} documents across ${s.collections || 0} collections · ` +
        `${fmtBytes(s.total_value_bytes)} of JSON · db ${fmtBytes(s.db_file_bytes)} · ${s.db_path || ""}`;

      const cols = data.collections || [];
      if (!cols.length) {
        collectionsList.innerHTML =
          '<p class="hint">No data stored yet. Ask Claude to save something with the store_data tool.</p>';
        dataTbody.innerHTML = "";
        dataPageInfo.textContent = "";
        btnWipe.classList.add("hidden");
        dataCollection = null;
        return;
      }

      collectionsList.innerHTML = cols
        .map(
          (c) => `
        <button class="collection-item${c.collection === dataCollection ? " active" : ""}"
                data-collection="${esc(c.collection)}">
          <span class="collection-name">${esc(c.collection)}</span>
          <span class="collection-meta">${c.document_count} docs · ${fmtBytes(c.total_bytes)}</span>
        </button>`
        )
        .join("");

      collectionsList.querySelectorAll(".collection-item").forEach((el) => {
        el.addEventListener("click", () => selectCollection(el.dataset.collection));
      });

      // Keep the current selection if it still exists, else pick the first.
      const stillThere = cols.some((c) => c.collection === dataCollection);
      selectCollection(stillThere ? dataCollection : cols[0].collection);
    } catch (err) {
      dataStats.textContent = "Error: " + err.message;
    }
  }

  function selectCollection(name) {
    dataCollection = name;
    dataPage = 0;
    collectionsList.querySelectorAll(".collection-item").forEach((el) => {
      el.classList.toggle("active", el.dataset.collection === name);
    });
    btnWipe.classList.remove("hidden");
    loadDocuments();
  }

  async function loadDocuments() {
    if (!dataCollection) return;
    const params = new URLSearchParams({
      collection: dataCollection,
      page: dataPage,
      page_size: dataPageSize,
    });
    const prefix = document.getElementById("data-filter-prefix").value.trim();
    const tag = document.getElementById("data-filter-tag").value.trim();
    if (prefix) params.set("key_prefix", prefix);
    if (tag) params.set("tag", tag);

    try {
      const resp = await fetch("/admin/api/data/documents?" + params.toString());
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.error || "failed to load");

      const docs = data.documents || [];
      dataTbody.innerHTML = docs.length
        ? docs
            .map(
              (d) => `
        <tr>
          <td><code>${esc(d.key)}</code></td>
          <td>${(d.tags || []).map((t) => badge("scheduled", t)).join(" ")}</td>
          <td>${d.version}</td>
          <td>${fmtBytes(d.size_bytes)}</td>
          <td>${fmtTime(d.updated_at)}</td>
          <td>${d.expires_at ? fmtTime(d.expires_at) : "-"}</td>
          <td class="row-actions">
            <button class="btn btn-sm" data-view="${esc(d.key)}">View</button>
            <button class="btn btn-sm btn-danger" data-del="${esc(d.key)}">Delete</button>
          </td>
        </tr>`
            )
            .join("")
        : '<tr><td colspan="7">No documents match these filters.</td></tr>';

      dataTbody.querySelectorAll("[data-view]").forEach((btn) => {
        btn.addEventListener("click", () => viewDocument(btn.dataset.view));
      });
      dataTbody.querySelectorAll("[data-del]").forEach((btn) => {
        btn.addEventListener("click", () => deleteDocument(btn.dataset.del));
      });

      const total = data.total || 0;
      const from = total ? dataPage * dataPageSize + 1 : 0;
      const to = Math.min((dataPage + 1) * dataPageSize, total);
      dataPageInfo.textContent = `${from}-${to} of ${total}`;
      document.getElementById("btn-data-prev").disabled = dataPage === 0;
      document.getElementById("btn-data-next").disabled = to >= total;
    } catch (err) {
      dataTbody.innerHTML = `<tr><td colspan="7">Error: ${esc(err.message)}</td></tr>`;
    }
  }

  async function viewDocument(key) {
    const params = new URLSearchParams({ collection: dataCollection, key });
    const resp = await fetch("/admin/api/data/document?" + params.toString());
    const data = await resp.json();
    if (!resp.ok) {
      openModal(data.error || "failed to load", "Error");
      return;
    }
    openModal(JSON.stringify(data.data, null, 2), `${dataCollection} / ${key}`);
  }

  async function deleteDocument(key) {
    if (!confirm(`Delete "${key}" from "${dataCollection}"?`)) return;
    const params = new URLSearchParams({ collection: dataCollection, key });
    const resp = await fetch("/admin/api/data/document?" + params.toString(), {
      method: "DELETE",
    });
    if (resp.ok) loadCollections();
  }

  document.getElementById("btn-data-refresh").addEventListener("click", loadCollections);
  document.getElementById("btn-data-apply").addEventListener("click", () => {
    dataPage = 0;
    loadDocuments();
  });
  document.getElementById("btn-data-prev").addEventListener("click", () => {
    if (dataPage > 0) {
      dataPage--;
      loadDocuments();
    }
  });
  document.getElementById("btn-data-next").addEventListener("click", () => {
    dataPage++;
    loadDocuments();
  });
  btnWipe.addEventListener("click", async () => {
    if (!dataCollection) return;
    if (
      !confirm(
        `Delete ALL documents in "${dataCollection}"? This cannot be undone.`
      )
    )
      return;
    const params = new URLSearchParams({ collection: dataCollection });
    const resp = await fetch("/admin/api/data/collection?" + params.toString(), {
      method: "DELETE",
    });
    if (resp.ok) {
      dataCollection = null;
      loadCollections();
    }
  });

  // ---- Modal ----
  const overlay = document.createElement("div");
  overlay.className = "modal-overlay";
  overlay.innerHTML = `
    <div class="modal">
      <div class="modal-header">
        <h3>Response payload</h3>
        <button class="modal-close">&times;</button>
      </div>
      <div class="modal-body"></div>
    </div>
  `;
  document.body.appendChild(overlay);

  function openModal(text, title) {
    overlay.querySelector(".modal-header h3").textContent =
      title || "Response payload";
    overlay.querySelector(".modal-body").textContent = text;
    overlay.classList.add("open");
  }
  function closeModal() {
    overlay.classList.remove("open");
  }
  overlay.querySelector(".modal-close").addEventListener("click", closeModal);
  overlay.addEventListener("click", (e) => {
    if (e.target === overlay) closeModal();
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") closeModal();
  });

  // ---- Initial load ----
  loadRoutines().then(() => {
    loadRuns();
  });
})();