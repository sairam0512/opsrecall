/* OpsRecall Frontend Controller */

const state = {
  alerts: [],
  selectedAlert: null,
  liveDemoPostmortem: null,
  status: null,
  lastComparison: null,
};

const $ = (id) => document.getElementById(id);

function showToast(msg, durationMs = 3200) {
  const el = $("toast");
  el.textContent = msg;
  el.style.display = "block";
  clearTimeout(showToast._timer);
  showToast._timer = setTimeout(() => {
    el.style.display = "none";
  }, durationMs);
}

async function api(path, options = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  if (!res.ok) {
    const errText = await res.text();
    throw new Error(errText || `HTTP ${res.status}`);
  }
  return res.json();
}

function escapeHtml(str) {
  return String(str ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function sevClass(sev) {
  if (sev === "P1-CRITICAL") return "sev-p1";
  if (sev === "P2-HIGH") return "sev-p2";
  return "sev-p3";
}

// ---------------------------------------------------------------------------
// Status & Sidebar Refresh
// ---------------------------------------------------------------------------
async function refreshStatus() {
  const st = await api("/api/status");
  state.status = st;

  const hsPill = $("hindsight-pill");
  const hsText = $("hindsight-pill-text");
  if (st.hindsight_mode === "hindsight_cloud") {
    hsPill.className = "status-pill pill-live";
    hsText.textContent = `Hindsight Cloud · Connected`;
  } else if (st.hindsight_mode === "hindsight_self_hosted") {
    hsPill.className = "status-pill pill-live";
    hsText.textContent = `Hindsight Local Server`;
  } else {
    hsPill.className = "status-pill pill-warn";
    hsText.textContent = `Hindsight: Local Mirror (Click Connect Keys)`;
  }

  const llmPill = $("llm-pill");
  const llmText = $("llm-pill-text");
  if (st.llm_mode === "groq_live") {
    llmPill.className = "status-pill pill-live";
    llmText.textContent = `Groq · ${st.groq_model}`;
  } else {
    llmPill.className = "status-pill pill-neutral";
    llmText.textContent = `LLM: Local Sim (${st.groq_model})`;
  }

  $("metric-bank-id").textContent = st.hindsight_bank_id;
  $("metric-memory-count").textContent = st.memory_count;

  // Highlight active maturity button
  document.querySelectorAll(".stage-btn").forEach((btn) => {
    const target = Number(btn.dataset.stage);
    const active =
      (target === 0 && st.memory_count === 0) ||
      (target === 5 && st.memory_count > 0 && st.memory_count <= 5) ||
      (target === 10 && st.memory_count > 5);
    btn.classList.toggle("active", active);
  });

  await Promise.all([refreshRunbooks(), refreshInspector()]);
}

async function loadSamples() {
  const data = await api("/api/alerts/samples");
  state.alerts = data.alerts || [];
  state.liveDemoPostmortem = data.live_demo_postmortem;
  renderAlertsList();
  if (state.alerts.length > 0 && !state.selectedAlert) {
    selectAlert(state.alerts[0]);
  }
}

function renderAlertsList() {
  const container = $("alerts-list");
  container.innerHTML = "";
  state.alerts.forEach((alert) => {
    const item = document.createElement("div");
    item.className =
      "alert-item" +
      (state.selectedAlert && state.selectedAlert.alert_id === alert.alert_id ? " selected" : "");
    item.innerHTML = `
      <div class="alert-item-top">
        <span class="sev-badge ${sevClass(alert.severity)}">${escapeHtml(alert.severity)}</span>
        <code>${escapeHtml(alert.alert_id)}</code>
      </div>
      <div class="alert-item-title">${escapeHtml(alert.title)}</div>
      <div class="alert-item-service">${escapeHtml(alert.service)} · ${escapeHtml(alert.environment)}</div>
    `;
    item.addEventListener("click", () => {
      selectAlert(alert);
      switchTab("triage");
    });
    container.appendChild(item);
  });
}

function selectAlert(alert) {
  state.selectedAlert = alert;
  renderAlertsList();

  const sevEl = $("hero-severity");
  sevEl.className = `sev-badge ${sevClass(alert.severity)}`;
  sevEl.textContent = alert.severity;
  $("hero-alert-id").textContent = alert.alert_id;
  $("hero-service").textContent = alert.service;
  $("hero-env").textContent = alert.environment;
  $("hero-title").textContent = alert.title;
  $("hero-deploy").textContent = alert.recent_deploy
    ? `Recent deploy: ${alert.recent_deploy}`
    : "Recent deploy: None reported";
  $("hero-logs").textContent = alert.error_logs;
  $("followup-answer").style.display = "none";
}

async function refreshRunbooks() {
  const data = await api("/api/runbooks/stats");
  const list = data.runbooks || [];
  $("runbook-count-badge").textContent = String(list.length);
  const container = $("runbooks-list");
  if (list.length === 0) {
    container.innerHTML = `<div class="empty-hint">Seed incidents or retain a post-mortem to track runbook reliability.</div>`;
    return;
  }
  container.innerHTML = list
    .map(
      (rb) => `
      <div class="runbook-row">
        <div class="runbook-top">
          <span class="runbook-name">${escapeHtml(rb.runbook_id)}</span>
          <span class="${rb.success_rate >= 50 ? "rate-good" : "rate-bad"}">${rb.success_rate}%</span>
        </div>
        <div class="runbook-sub">
          ${escapeHtml(rb.service)} · ${rb.worked_count} worked / ${rb.failed_count} failed
          ${rb.avg_mttr_minutes ? `· avg ${rb.avg_mttr_minutes}m` : ""}
        </div>
      </div>`
    )
    .join("");
}

async function refreshInspector() {
  const [memData, teleData] = await Promise.all([
    api("/api/memory/list"),
    api("/api/memory/telemetry"),
  ]);

  const bankList = $("bank-memories-list");
  const mems = memData.memories || [];
  if (mems.length === 0) {
    bankList.innerHTML = `<div class="empty-hint">Memory bank <code>${escapeHtml(memData.bank_id)}</code> is empty (Day 1). Click "Seed Full History" or retain a post-mortem.</div>`;
  } else {
    bankList.innerHTML = mems
      .map((m) => {
        const meta = m.metadata || {};
        const dateStr = (m.timestamp || "").slice(0, 10);
        return `
          <div class="bank-item">
            <div class="recalled-item-top">
              <strong>${escapeHtml(meta.incident_id || m.memory_id)} · ${escapeHtml(meta.service || m.context || "core")}</strong>
              <span class="muted-sm">${escapeHtml(dateStr)}</span>
            </div>
            <div class="recalled-body">${escapeHtml(m.content)}</div>
          </div>`;
      })
      .join("");
  }

  const teleList = $("telemetry-list");
  const events = teleData.events || [];
  if (events.length === 0) {
    teleList.innerHTML = `<div class="empty-hint">No Hindsight operations yet. Seed memories or run a triage comparison.</div>`;
  } else {
    teleList.innerHTML = events
      .map(
        (e) => `
        <div class="tele-item">
          <div class="recalled-item-top">
            <span class="tele-op op-${escapeHtml(e.operation)}">${escapeHtml(e.operation)}()</span>
            <span class="muted-sm">${escapeHtml(e.mode)} · ${e.latency_ms}ms</span>
          </div>
          <div style="color:#cbd5e1; margin-top:4px;">${escapeHtml(e.summary)}</div>
        </div>`
      )
      .join("");
  }
}

// ---------------------------------------------------------------------------
// Run Side-by-Side Triage Comparison
// ---------------------------------------------------------------------------
async function runTriageCompare() {
  if (!state.selectedAlert) return;
  const btn = $("btn-run-triage");
  btn.disabled = true;
  btn.textContent = "⏳ Querying Stateless + Hindsight...";

  try {
    const payload = {
      ...state.selectedAlert,
      budget: $("select-budget").value,
    };
    const res = await api("/api/triage/compare", {
      method: "POST",
      body: JSON.stringify(payload),
    });
    state.lastComparison = res;
    renderComparison(res);
    await refreshStatus();
  } catch (err) {
    showToast(`Triage error: ${err.message}`);
  } finally {
    btn.disabled = false;
    btn.textContent = "⚡ Run Stateless vs. Hindsight";
  }
}

function renderComparison(res) {
  $("comparison-empty").style.display = "none";
  $("comparison-results").style.display = "block";

  const st = res.stateless;
  const hm = res.with_memory;

  // MTTR Savings chip
  if (st.estimated_mttr_minutes > hm.estimated_mttr_minutes) {
    const pct = Math.round(
      ((st.estimated_mttr_minutes - hm.estimated_mttr_minutes) / st.estimated_mttr_minutes) * 100
    );
    $("metric-mttr-saved").textContent = `${st.estimated_mttr_minutes}m → ${hm.estimated_mttr_minutes}m (-${pct}%)`;
    $("metric-mttr-chip").style.display = "inline-flex";
  } else {
    $("metric-mttr-chip").style.display = "none";
  }

  // Stateless column
  $("st-confidence").textContent = `${st.confidence}%`;
  $("st-mttr").textContent = `${st.estimated_mttr_minutes}m`;
  $("st-root-cause").textContent = st.probable_root_cause;
  $("st-steps").innerHTML = st.action_steps.map((s) => `<li>${escapeHtml(s)}</li>`).join("");
  $("st-influence").textContent = st.memory_influence_summary;

  // Hindsight column
  $("hm-confidence").textContent = `${hm.confidence}%`;
  $("hm-mttr").textContent = `${hm.estimated_mttr_minutes}m`;
  $("hm-root-cause").textContent = hm.probable_root_cause;
  $("hm-steps").innerHTML = hm.action_steps.map((s) => `<li>${escapeHtml(s)}</li>`).join("");
  $("hm-influence").textContent = hm.memory_influence_summary;

  // Anti-pattern warnings
  const warnBox = $("hm-warnings-box");
  if (hm.do_not_do_warnings && hm.do_not_do_warnings.length > 0) {
    warnBox.style.display = "block";
    $("hm-warnings-list").innerHTML = hm.do_not_do_warnings
      .map((w) => `<li>${escapeHtml(w)}</li>`)
      .join("");
  } else {
    warnBox.style.display = "none";
  }

  // Runbook & owner pills
  const rbPill = $("hm-runbook-pill");
  if (hm.recommended_runbook) {
    rbPill.style.display = "inline-block";
    rbPill.textContent = `📘 Runbook: ${hm.recommended_runbook}`;
  } else {
    rbPill.style.display = "none";
  }

  const ownerPill = $("hm-owner-pill");
  if (hm.owner_to_page) {
    ownerPill.style.display = "inline-block";
    ownerPill.textContent = `👤 Page: ${hm.owner_to_page}`;
  } else {
    ownerPill.style.display = "none";
  }

  // Related incidents
  const relSec = $("hm-related-section");
  if (hm.related_incidents && hm.related_incidents.length > 0) {
    relSec.style.display = "block";
    $("hm-related-list").innerHTML = hm.related_incidents
      .map((id) => `<span class="inc-chip">${escapeHtml(id)}</span>`)
      .join("");
  } else {
    relSec.style.display = "none";
  }

  // Hindsight Memory Trace
  $("trace-mode-badge").textContent = `${res.hindsight_mode} · recall() + reflect()`;
  $("trace-count").textContent = `${res.recalled_memories.length} memories recalled`;
  $("trace-reflection").textContent = res.reflection_summary;

  const memGrid = $("trace-memories-list");
  if (res.recalled_memories.length === 0) {
    memGrid.innerHTML = `<div class="empty-hint">No matching memories in Hindsight yet. Seed historical incidents or retain a post-mortem in the "Teach Agent" tab!</div>`;
  } else {
    memGrid.innerHTML = res.recalled_memories
      .map(
        (m) => `
        <div class="recalled-item">
          <div class="recalled-item-top">
            <span class="inc-chip">${escapeHtml(m.incident_ref || m.memory_id)}</span>
            <span class="score-pill">score ${m.relevance_score}</span>
          </div>
          <div class="recalled-body">${escapeHtml(m.text)}</div>
        </div>`
      )
      .join("");
  }
}

// ---------------------------------------------------------------------------
// Follow-up Question
// ---------------------------------------------------------------------------
async function sendFollowup(questionText) {
  if (!state.selectedAlert) return;
  const q = (questionText ?? $("input-followup").value).trim();
  if (!q) return;
  $("input-followup").value = q;

  const ansBox = $("followup-answer");
  ansBox.style.display = "block";
  ansBox.textContent = "⏳ Consulting Hindsight memory...";

  try {
    const res = await api("/api/followup", {
      method: "POST",
      body: JSON.stringify({
        alert_id: state.selectedAlert.alert_id,
        service: state.selectedAlert.service,
        question: q,
        use_memory: $("chk-followup-memory").checked,
      }),
    });
    ansBox.textContent = res.answer;
    await refreshInspector();
  } catch (err) {
    ansBox.textContent = `Error: ${err.message}`;
  }
}

// ---------------------------------------------------------------------------
// Seed / Reset / Post-Mortem Retain
// ---------------------------------------------------------------------------
async function seedBank(phase) {
  showToast(`Retaining ${phase} incidents into Hindsight...`);
  try {
    const res = await api("/api/memory/seed", {
      method: "POST",
      body: JSON.stringify({ phase }),
    });
    showToast(`Retained ${res.ingested_count} incidents! Bank now holds ${res.memory_count} memories.`);
    await refreshStatus();
    if (state.lastComparison && state.selectedAlert) {
      await runTriageCompare();
    }
  } catch (err) {
    showToast(`Seed failed: ${err.message}`);
  }
}

async function resetBank() {
  try {
    const res = await api("/api/memory/reset", { method: "DELETE" });
    showToast(`Reset local bank (${res.removed_count} removed). Ready for Day-1 baseline demo!`);
    await refreshStatus();
    if (state.lastComparison && state.selectedAlert) {
      await runTriageCompare();
    }
  } catch (err) {
    showToast(`Reset failed: ${err.message}`);
  }
}

function autofillDemoPostmortem() {
  const pm = state.liveDemoPostmortem;
  if (!pm) return;
  $("pm-id").value = pm.incident_id;
  $("pm-service").value = pm.service;
  $("pm-severity").value = pm.severity;
  $("pm-title").value = pm.title;
  $("pm-root").value = pm.root_cause;
  $("pm-steps").value = pm.resolution_steps;
  $("pm-worse").value = pm.what_made_it_worse || "";
  $("pm-runbook").value = pm.runbook_id || "";
  $("pm-worked").value = String(pm.runbook_worked);
  $("pm-owner").value = pm.owner || "";
  $("pm-mttr").value = pm.mttr_minutes || 5;
  showToast("Loaded live demo post-mortem INC-1205 (RB-31). Click Retain!");
}

async function submitPostmortem(e) {
  e.preventDefault();
  const payload = {
    incident_id: $("pm-id").value.trim(),
    service: $("pm-service").value.trim(),
    severity: $("pm-severity").value,
    title: $("pm-title").value.trim(),
    root_cause: $("pm-root").value.trim(),
    resolution_steps: $("pm-steps").value.trim(),
    what_made_it_worse: $("pm-worse").value.trim() || null,
    runbook_id: $("pm-runbook").value.trim() || null,
    runbook_worked: $("pm-worked").value === "true",
    owner: $("pm-owner").value.trim() || null,
    mttr_minutes: Number($("pm-mttr").value) || null,
  };

  try {
    const res = await api("/api/memory/retain", {
      method: "POST",
      body: JSON.stringify(payload),
    });
    const banner = $("pm-status-banner");
    banner.style.display = "block";
    banner.textContent = `✓ Retained ${payload.incident_id} into Hindsight (${res.mode}) — Bank now has ${res.memory_count} memories!`;
    $("btn-retriage-alt905").style.display = "inline-flex";
    showToast(`Hindsight retained ${payload.incident_id}!`);
    await refreshStatus();
  } catch (err) {
    showToast(`Retain failed: ${err.message}`);
  }
}

// ---------------------------------------------------------------------------
// Tabs & Modals
// ---------------------------------------------------------------------------
function switchTab(tabName) {
  document.querySelectorAll(".tab").forEach((t) => {
    t.classList.toggle("active", t.dataset.tab === tabName);
  });
  document.querySelectorAll(".tab-panel").forEach((p) => {
    p.classList.toggle("active", p.id === `tab-${tabName}`);
  });
  if (tabName === "inspector") {
    refreshInspector();
  }
}

function openSettingsModal() {
  if (state.status) {
    $("cfg-hs-url").value = state.status.hindsight_base_url || "https://api.hindsight.vectorize.io";
    $("cfg-hs-bank").value = state.status.hindsight_bank_id || "opsrecall-prod-sre";
    $("cfg-groq-model").value = state.status.groq_model || "qwen/qwen3-32b";
  }
  $("modal-settings").style.display = "flex";
}

async function saveSettings(e) {
  e.preventDefault();
  const body = {
    hindsight_base_url: $("cfg-hs-url").value.trim(),
    hindsight_bank_id: $("cfg-hs-bank").value.trim(),
    groq_model: $("cfg-groq-model").value,
  };
  if ($("cfg-hs-key").value.trim()) {
    body.hindsight_api_key = $("cfg-hs-key").value.trim();
  }
  if ($("cfg-groq-key").value.trim()) {
    body.groq_api_key = $("cfg-groq-key").value.trim();
  }

  try {
    await api("/api/config", { method: "POST", body: JSON.stringify(body) });
    $("modal-settings").style.display = "none";
    showToast("Updated Hindsight & Groq configuration!");
    await refreshStatus();
  } catch (err) {
    showToast(`Config error: ${err.message}`);
  }
}

function submitCustomAlert(e) {
  e.preventDefault();
  const custom = {
    alert_id: $("ca-id").value.trim(),
    service: $("ca-service").value.trim(),
    severity: $("ca-severity").value,
    title: $("ca-title").value.trim(),
    environment: "prod-custom",
    recent_deploy: $("ca-deploy").value.trim() || null,
    error_logs: $("ca-logs").value.trim(),
  };
  state.alerts.unshift(custom);
  selectAlert(custom);
  $("modal-custom-alert").style.display = "none";
  switchTab("triage");
  runTriageCompare();
}

// ---------------------------------------------------------------------------
// Wire Events & Boot
// ---------------------------------------------------------------------------
function bindEvents() {
  document.querySelectorAll(".tab").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });

  $("btn-run-triage").addEventListener("click", runTriageCompare);
  $("btn-reset-bank").addEventListener("click", resetBank);
  $("btn-seed-p1").addEventListener("click", () => seedBank("phase1"));
  $("btn-seed-all").addEventListener("click", () => seedBank("all"));

  $("btn-jump-teach").addEventListener("click", () => {
    switchTab("learn");
    if (state.selectedAlert && state.selectedAlert.alert_id === "ALT-905") {
      autofillDemoPostmortem();
    }
  });

  $("btn-autofill-demo-pm").addEventListener("click", autofillDemoPostmortem);
  $("postmortem-form").addEventListener("submit", submitPostmortem);
  $("btn-retriage-alt905").addEventListener("click", () => {
    const target =
      state.alerts.find((a) => a.alert_id === "ALT-905") || state.selectedAlert;
    if (target) selectAlert(target);
    switchTab("triage");
    runTriageCompare();
  });

  $("btn-send-followup").addEventListener("click", () => sendFollowup());
  $("input-followup").addEventListener("keydown", (e) => {
    if (e.key === "Enter") sendFollowup();
  });
  document.querySelectorAll(".chip-btn").forEach((btn) => {
    btn.addEventListener("click", () => sendFollowup(btn.dataset.q));
  });

  $("btn-refresh-inspector").addEventListener("click", refreshInspector);

  // Modals
  $("btn-open-settings").addEventListener("click", openSettingsModal);
  $("hindsight-pill").addEventListener("click", openSettingsModal);
  $("btn-close-settings").addEventListener("click", () => ($("modal-settings").style.display = "none"));
  $("btn-cancel-settings").addEventListener("click", () => ($("modal-settings").style.display = "none"));
  $("settings-form").addEventListener("submit", saveSettings);

  $("btn-custom-alert").addEventListener("click", () => ($("modal-custom-alert").style.display = "flex"));
  $("btn-close-custom").addEventListener("click", () => ($("modal-custom-alert").style.display = "none"));
  $("custom-alert-form").addEventListener("submit", submitCustomAlert);
}

async function init() {
  bindEvents();
  await Promise.all([loadSamples(), refreshStatus()]);
}

init();
