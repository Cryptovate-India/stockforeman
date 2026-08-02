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

  function openModal(text) {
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