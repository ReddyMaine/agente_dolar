let currentBucket = "relevant";
let currentLeads = [];
let selectedLeadId = null;
let latestOverview = null;
let searchTimer = null;

function showToast(msg, isError = false) {
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.style.borderColor = isError ? "#ef4444" : "#10b981";
  el.style.display = "block";
  clearTimeout(el._t);
  el._t = setTimeout(() => {
    el.style.display = "none";
  }, 4200);
}

function formatPhoneBr(phone) {
  if (!phone) return "-";
  const d = String(phone).replace(/\D/g, "");
  if (d.startsWith("55") && d.length === 13) {
    return `(${d.slice(2, 4)}) ${d.slice(4, 9)}-${d.slice(9)}`;
  }
  if (d.startsWith("55") && d.length === 12) {
    return `(${d.slice(2, 4)}) ${d.slice(4, 8)}-${d.slice(8)}`;
  }
  return phone;
}

function formatDateTime(iso) {
  if (!iso) return "";
  try {
    const dt = new Date(iso);
    return dt.toLocaleString("pt-BR", {
      day: "2-digit",
      month: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
    });
  } catch (_) {
    return iso;
  }
}

function normalizeExternalUrl(url) {
  if (!url) return "";
  const trimmed = String(url).trim();
  if (/^javascript:/i.test(trimmed) || /^data:/i.test(trimmed)) return "";
  if (/^https?:\/\//i.test(trimmed)) return trimmed;
  return `https://${trimmed}`;
}

function getDiagnosisBadge(diag, website) {
  const map = {
    no_site: ['badge-diag-nosite', '🚫 Sem Site'],
    social_only: ['badge-diag-social', '📸 Só Rede Social'],
    aggregator_only: ['badge-diag-social', '🔗 Só Linktree/WA'],
    amateur_builder: ['badge-diag-amateur', '🛠️ Site Gratuito/Wix'],
    has_real_site: ['badge-diag-has', '🌐 Tem Site Próprio'],
  };
  const [cls, label] = map[diag] || ['badge-diag-nosite', diag || 'Sem Site'];
  const safeUrl = normalizeExternalUrl(website);
  const linkHtml = safeUrl
    ? `<div class="lead-sub"><a href="${escapeHtml(safeUrl)}" target="_blank" rel="noopener noreferrer" style="color:#93c5fd; text-decoration:none;">Abrir link ↗</a></div>`
    : "";
  return `<span class="badge ${cls}">${label}</span>${linkHtml}`;
}

function getStatusBadge(status, sentAt, errReason, repliedAt, lastReply) {
  if (status === "replied") {
    const replySnippet = lastReply ? `<div class="lead-sub" title="${escapeHtml(lastReply)}">“${escapeHtml(lastReply.slice(0, 38))}${lastReply.length > 38 ? '…' : ''}”</div>` : "";
    return `<span class="badge badge-replied">💬 Respondeu</span><div class="lead-sub">${formatDateTime(repliedAt || sentAt)}</div>${replySnippet}`;
  }
  if (status === "sent") {
    return `<span class="badge badge-sent">✅ Já Recebeu</span><div class="lead-sub">${formatDateTime(sentAt)}</div>`;
  }
  if (status === "queued" || status === "pending") {
    return `<span class="badge badge-queued">⏳ Vai Receber</span>`;
  }
  if (status === "opt_out") {
    return `<span class="badge badge-optout" title="${escapeHtml(errReason || '')}">🛑 Opt-out</span>`;
  }
  if (status === "failed") {
    return `<span class="badge badge-failed" title="${escapeHtml(errReason || '')}">⚠️ Sem WA / Erro</span>`;
  }
  return `<span class="badge badge-skipped">Ignorado</span>`;
}

function getScoreBadge(score) {
  const s = Number(score || 0);
  const cls = s >= 80 ? "badge-score-high" : s >= 50 ? "badge-score-mid" : "badge-score-low";
  return `<span class="badge ${cls}">${s} pts</span>`;
}

function escapeHtml(str) {
  return String(str || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

async function fetchOverview() {
  try {
    const resp = await fetch("/api/overview");
    const data = await resp.json();
    latestOverview = data;
    renderOverview(data);
  } catch (err) {
    console.error("Overview error:", err);
  }
}

function renderOverview(data) {
  const { stats, whatsapp, settings, runtime, logs, scraper_jobs } = data;

  // KPIs
  document.getElementById("kpiRelevant").textContent = stats.relevant_leads;
  document.getElementById("kpiWillReceive").textContent = stats.will_receive;
  document.getElementById("kpiSent").textContent = stats.sent_leads;
  document.getElementById("kpiSentToday").textContent = stats.sent_today;
  const kpiReplied = document.getElementById("kpiReplied");
  if (kpiReplied) kpiReplied.textContent = stats.replied_leads || 0;
  document.getElementById("kpiTotal").textContent = stats.total_leads;
  document.getElementById("kpiHasSite").textContent = stats.has_site_leads;
  document.getElementById("kpiAvgScore").textContent = stats.avg_relevant_score;

  // Tab counters
  document.getElementById("tabCountRelevant").textContent = stats.relevant_leads;
  document.getElementById("tabCountQueue").textContent = stats.will_receive;
  document.getElementById("tabCountSent").textContent = stats.sent_leads;
  const tabReplied = document.getElementById("tabCountReplied");
  if (tabReplied) tabReplied.textContent = stats.replied_leads || 0;
  document.getElementById("tabCountFailed").textContent = stats.failed_leads;
  document.getElementById("tabCountAll").textContent = stats.total_leads;

  // Next dispatch info & runtime status
  const nextEl = document.getElementById("kpiNextDispatch");
  const rtLabel = document.getElementById("runtimeStatusLabel");
  if (settings.autopilot_enabled && runtime.autopilot_pause_reason) {
    nextEl.textContent = runtime.autopilot_pause_reason;
  } else if (settings.autopilot_enabled && whatsapp.connected && runtime.next_dispatch_in_sec > 0) {
    nextEl.textContent = `Próximo disparo em ${runtime.next_dispatch_in_sec}s`;
  } else if (settings.autopilot_enabled && !whatsapp.connected) {
    nextEl.textContent = "Aguardando conectar WhatsApp Business";
  } else {
    nextEl.textContent = "Prontos com mensagem gatilho";
  }

  if (rtLabel) {
    const parts = [];
    parts.push(runtime.worker_running ? "Worker ativo" : "Worker parado");
    if (runtime.is_sending) parts.push("Enviando WhatsApp...");
    else if (runtime.is_scraping) parts.push("Coletando no Maps...");
    else if (runtime.autopilot_pause_reason) parts.push(runtime.autopilot_pause_reason);
    else if (!runtime.within_business_hours && settings.business_hours_enabled) parts.push("Fora do horário comercial");
    rtLabel.textContent = parts.join(" • ");
  }

  // Autopilot button
  const apBtn = document.getElementById("autopilotBtn");
  const apIcon = document.getElementById("autopilotIcon");
  const apLabel = document.getElementById("autopilotLabel");
  if (settings.autopilot_enabled) {
    apBtn.classList.add("active");
    apIcon.textContent = "🚀";
    apLabel.textContent = "Piloto Automático: ATIVO";
  } else {
    apBtn.classList.remove("active");
    apIcon.textContent = "⏸️";
    apLabel.textContent = "Piloto Automático: PAUSADO";
  }

  // Settings inputs (only update if not focused)
  const syncInput = (id, val) => {
    const el = document.getElementById(id);
    if (el && document.activeElement !== el) el.value = val;
  };
  syncInput("cfgMinDelay", settings.min_delay_sec);
  syncInput("cfgMaxDelay", settings.max_delay_sec);
  syncInput("cfgDailyLimit", settings.daily_limit);
  syncInput("cfgMinScore", settings.min_score);
  syncInput("cfgWorkStart", settings.work_start_hour ?? 8);
  syncInput("cfgWorkEnd", settings.work_end_hour ?? 20);

  const chkAuto = document.getElementById("chkAutoScrape");
  if (chkAuto && document.activeElement !== chkAuto) {
    chkAuto.checked = Boolean(settings.auto_scrape_enabled);
  }
  const chkBiz = document.getElementById("chkBusinessHours");
  if (chkBiz && document.activeElement !== chkBiz) {
    chkBiz.checked = settings.business_hours_enabled !== false;
  }

  // Scraper badge
  const sBadge = document.getElementById("scraperBadge");
  const btnScraper = document.getElementById("btnRunScraper");
  if (runtime.is_scraping) {
    sBadge.className = "badge badge-queued";
    sBadge.textContent = "Coletando no Maps...";
    btnScraper.disabled = true;
  } else {
    sBadge.className = "badge badge-score-high";
    sBadge.textContent = "Pronto";
    btnScraper.disabled = false;
  }

  // WhatsApp Status & QR Box
  renderWhatsAppBox(whatsapp);

  // Supabase Status Pill
  const supaDot = document.getElementById("supaDot");
  const supaText = document.getElementById("supaStatusText");
  if (stats.supabase?.connected) {
    supaDot.className = "dot online";
    supaText.textContent = "Supabase: Conectado";
  } else {
    supaDot.className = "dot warn";
    supaText.textContent = "Supabase: Espelho Local (Clique p/ Sync)";
  }

  // Scraper Jobs History Strip
  const jobsEl = document.getElementById("scraperJobsContainer");
  if (jobsEl) {
    if (scraper_jobs && scraper_jobs.length > 0) {
      jobsEl.innerHTML = scraper_jobs
        .slice(0, 5)
        .map((j) => {
          const icon = j.status === "completed" ? "✅" : j.status === "running" ? "⏳" : "❌";
          return `<span class="job-chip" title="${escapeHtml(j.error_message || '')}">${icon} ${escapeHtml(j.query)} (${j.found_count || 0} enc. / ${j.relevant_count || 0} rel.)</span>`;
        })
        .join("");
    } else {
      jobsEl.innerHTML = "";
    }
  }

  // Logs
  const logsEl = document.getElementById("logsContainer");
  if (logs && logs.length > 0) {
    logsEl.innerHTML = logs
      .map(
        (l) =>
          `<div class="log-item ${escapeHtml(l.level)}">[${escapeHtml(l.time)}] ${escapeHtml(l.message)}</div>`
      )
      .join("");
  } else {
    logsEl.innerHTML = `<div class="log-item info">Aguardando eventos de automação...</div>`;
  }
}

function renderWhatsAppBox(wa) {
  const waDot = document.getElementById("waDot");
  const waText = document.getElementById("waStatusText");
  const box = document.getElementById("waConnectBox");

  if (wa.connected) {
    waDot.className = "dot online";
    const numFmt = formatPhoneBr(wa.connectedPhone || getConfiguredOwnerPhone());
    waText.textContent = `WhatsApp Conectado: ${numFmt}`;
    box.innerHTML = `
      <div style="font-size:2rem;">✅</div>
      <div style="font-weight:700; color:#34d399;">WhatsApp Business Conectado!</div>
      <div style="font-size:0.82rem; color:var(--muted);">Sessão ativa: <strong>${escapeHtml(numFmt)}</strong> (${escapeHtml(wa.connectedName || "Business")})</div>
      <div style="font-size:0.75rem; color:var(--muted);">Pronto para disparos automáticos e manuais.</div>
    `;
    return;
  }

  waDot.className = wa.bridgeOnline ? "dot warn" : "dot offline";
  waText.textContent = wa.bridgeOnline ? "WhatsApp: Aguardando Pareamento" : "WhatsApp: Iniciando Ponte...";
  const targetLabel = getConfiguredOwnerPhone()
    ? `<strong>${escapeHtml(formatPhoneBr(getConfiguredOwnerPhone()))}</strong>`
    : "seu WhatsApp Business";

  if (wa.pairingCode) {
    box.innerHTML = `
      <div style="font-size:0.78rem; color:var(--muted);">No seu WhatsApp Business (${targetLabel}), vá em <em>Aparelhos Conectados ➔ Conectar com número</em> e digite:</div>
      <div class="pairing-code-display">${escapeHtml(wa.pairingCode)}</div>
      <div style="font-size:0.73rem; color:var(--muted);">Aguardando confirmação no celular...</div>
    `;
    return;
  }

  if (wa.qrDataUrl) {
    box.innerHTML = `
      <img src="${wa.qrDataUrl}" alt="QR Code WhatsApp Business" class="wa-qr-img" />
      <div style="font-size:0.76rem; color:var(--muted);">Escaneie com ${targetLabel} ou clique em <em>Código de Pareamento</em> abaixo</div>
    `;
    return;
  }

  box.innerHTML = `
    <div style="font-size:0.82rem; color:var(--muted);">Gerando QR Code de conexão para ${targetLabel}...</div>
    <div style="font-size:0.74rem; color:#9ca3af;">${escapeHtml(wa.lastError || "Aguarde alguns segundos ou clique em Novo QR.")}</div>
  `;
}

async function loadLeads() {
  const search = document.getElementById("searchInput").value.trim();
  const params = new URLSearchParams({ bucket: currentBucket, limit: "400" });
  if (search) params.set("search", search);

  try {
    const resp = await fetch(`/api/leads?${params.toString()}`);
    const data = await resp.json();
    currentLeads = data.leads || [];
    renderLeadsTable(currentLeads);
  } catch (err) {
    console.error("Failed loading leads:", err);
  }
}

function renderLeadsTable(leads) {
  const tbody = document.getElementById("leadsTableBody");
  if (!leads.length) {
    tbody.innerHTML = `
      <tr>
        <td colspan="7" style="text-align:center; padding:36px; color:var(--muted);">
          Nenhum lead encontrado nesta aba com os filtros atuais.
        </td>
      </tr>
    `;
    return;
  }

  tbody.innerHTML = leads
    .map((l) => {
      const displayName = l.clean_name || l.company_name;
      const msgPreview = l.trigger_message
        ? escapeHtml(l.trigger_message)
        : `<span style="color:var(--muted)">Sem mensagem (negócio já possui site ou sem telefone)</span>`;

      const mapsLink = l.maps_url
        ? `<a href="${escapeHtml(l.maps_url)}" target="_blank" style="color:#60a5fa; text-decoration:none; font-size:0.73rem;">📍 Ver no Maps</a>`
        : "";

      return `
        <tr>
          <td>
            <div class="lead-name">${escapeHtml(displayName)}</div>
            <div class="lead-sub">${escapeHtml(l.category || "Local")} • ${escapeHtml(l.city || "-")}</div>
            ${mapsLink}
          </td>
          <td>
            <div style="font-weight:600;">${escapeHtml(formatPhoneBr(l.phone))}</div>
            <div class="lead-sub">${escapeHtml(l.emails || "")}</div>
          </td>
          <td>${getDiagnosisBadge(l.site_diagnosis, l.website)}</td>
          <td>${getScoreBadge(l.score)}</td>
          <td>${getStatusBadge(l.message_status, l.sent_at, l.error_reason, l.replied_at, l.last_reply_text)}</td>
          <td>
            <div class="msg-preview" title="${escapeHtml(l.trigger_message || '')}">${msgPreview}</div>
          </td>
          <td>
            <div style="display:flex; gap:6px; flex-wrap:wrap;">
              <button class="btn btn-secondary btn-sm" onclick="openLeadModal(${l.id})">✏️ Mensagem</button>
              ${
                l.phone && !["sent", "replied", "opt_out"].includes(l.message_status)
                  ? `<button class="btn btn-primary btn-sm" onclick="quickSendLead(${l.id}, this)">🚀 Enviar</button>`
                  : ""
              }
            </div>
          </td>
        </tr>
      `;
    })
    .join("");
}

function switchBucket(bucket) {
  currentBucket = bucket;
  document.querySelectorAll(".tab-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.bucket === bucket);
  });
  loadLeads();
}

function debouncedLoadLeads() {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(loadLeads, 280);
}

async function toggleAutopilot() {
  if (!latestOverview) return;
  const nextState = !latestOverview.settings.autopilot_enabled;
  const resp = await fetch("/api/settings", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ autopilot_enabled: nextState }),
  });
  if (resp.ok) {
    showToast(nextState ? "🚀 Piloto Automático ATIVADO!" : "⏸️ Piloto Automático PAUSADO.");
    await fetchOverview();
  }
}

async function saveQuickSettings(notify = false) {
  const payload = {
    min_delay_sec: Number(document.getElementById("cfgMinDelay").value || 35),
    max_delay_sec: Number(document.getElementById("cfgMaxDelay").value || 75),
    daily_limit: Number(document.getElementById("cfgDailyLimit").value || 80),
    min_score: Number(document.getElementById("cfgMinScore").value || 50),
    auto_scrape_enabled: document.getElementById("chkAutoScrape").checked,
    business_hours_enabled: document.getElementById("chkBusinessHours").checked,
    work_start_hour: Number(document.getElementById("cfgWorkStart").value || 8),
    work_end_hour: Number(document.getElementById("cfgWorkEnd").value || 20),
  };
  try {
    const resp = await fetch("/api/settings", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (resp.ok && notify) {
      showToast("💾 Configurações de automação salvas!");
      await fetchOverview();
    }
  } catch (err) {
    showToast("Erro ao salvar configurações.", true);
  }
}

async function runScraperNow() {
  const query = document.getElementById("scrapeQuery").value.trim();
  const location = document.getElementById("scrapeLocation").value.trim();
  const max_results = Number(document.getElementById("scrapeMax").value || 40);

  if (!query) {
    showToast("Informe o nicho para buscar no Maps.", true);
    return;
  }

  const resp = await fetch("/api/scraper/run", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ query, location, max_results }),
  });
  const data = await resp.json();
  if (!resp.ok) {
    showToast(data.detail || "Erro ao iniciar scraper", true);
    return;
  }
  showToast(`🔍 Buscando "${query}" no Maps! Os leads aparecerão em segundos.`);
  await fetchOverview();
  setTimeout(loadAllData, 4000);
  setTimeout(loadAllData, 9000);
}

async function uploadExcelFile(event) {
  const file = event.target.files[0];
  if (!file) return;
  const formData = new FormData();
  formData.append("file", file);
  showToast(`📂 Processando planilha ${file.name}...`);
  const resp = await fetch("/api/uploads/file", { method: "POST", body: formData });
  const data = await resp.json();
  event.target.value = "";
  if (!resp.ok) {
    showToast(data.detail || "Falha ao importar planilha", true);
    return;
  }
  showToast(`✅ Importado: ${data.result.inserted} novos (${data.result.relevant} relevantes)!`);
  loadAllData();
}

/* WhatsApp Controls */
function getConfiguredOwnerPhone() {
  return latestOverview?.settings?.owner_whatsapp || latestOverview?.whatsapp?.connectedPhone || "";
}

async function refreshWhatsAppQR(reset = true) {
  showToast("🔄 Solicitando novo QR Code WhatsApp...");
  try {
    const resp = await fetch("/api/whatsapp/connect", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ reset }),
    });
    const data = await resp.json();
    if (!resp.ok || data.ok === false) {
      showToast(data.error || data.detail || "Falha ao solicitar QR Code.", true);
    }
  } catch (_) {
    showToast("Servidor indisponível ao solicitar QR Code.", true);
  }
  setTimeout(fetchOverview, 2000);
}

async function generatePairingCode() {
  const ownerPhone = getConfiguredOwnerPhone();
  showToast(`📱 Gerando código de pareamento para ${formatPhoneBr(ownerPhone)}...`);
  try {
    const resp = await fetch("/api/whatsapp/pair", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ phone: ownerPhone }),
    });
    const data = await resp.json();
    if (!resp.ok) {
      showToast(data.detail || "Erro ao gerar código", true);
      return;
    }
    showToast(`🔢 Código gerado: ${data.pairingCode}`);
    await fetchOverview();
  } catch (_) {
    showToast("Erro de rede ao gerar código de pareamento.", true);
  }
}

async function sendTestWhatsApp() {
  const ownerPhone = getConfiguredOwnerPhone();
  try {
    const resp = await fetch("/api/whatsapp/test", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ phone: ownerPhone }),
    });
    const data = await resp.json();
    if (!resp.ok) {
      showToast(data.detail || "Conecte o WhatsApp Business antes de testar.", true);
      return;
    }
    showToast(`📲 Mensagem de teste enviada para ${formatPhoneBr(ownerPhone)}!`);
  } catch (_) {
    showToast("Erro ao enviar mensagem de teste.", true);
  }
}

async function logoutWhatsApp() {
  if (!confirm("Deseja desconectar a sessão atual do WhatsApp Business?")) return;
  try {
    await fetch("/api/whatsapp/logout", { method: "POST" });
    showToast("Sessão desconectada.");
    setTimeout(fetchOverview, 1500);
  } catch (_) {
    showToast("Erro ao desconectar sessão.", true);
  }
}

/* Lead Modal & Direct Send */
function openLeadModal(leadId) {
  const lead = currentLeads.find((x) => x.id === leadId);
  if (!lead) return;
  selectedLeadId = leadId;
  document.getElementById("modalLeadTitle").textContent = `${lead.clean_name || lead.company_name}`;
  document.getElementById("modalLeadMeta").textContent =
    `WhatsApp: ${formatPhoneBr(lead.phone)} • ${lead.category || ""} • ${lead.analysis_summary || ""}`;
  document.getElementById("modalLeadMessage").value = lead.trigger_message || "";

  const replyEl = document.getElementById("modalLeadReply");
  if (replyEl) {
    if (lead.last_reply_text) {
      replyEl.style.display = "block";
      replyEl.innerHTML = `<strong>💬 Resposta do cliente (${formatDateTime(lead.replied_at)}):</strong><br/>${escapeHtml(lead.last_reply_text)}`;
    } else {
      replyEl.style.display = "none";
      replyEl.innerHTML = "";
    }
  }
  document.getElementById("leadModal").classList.add("open");
}

function closeLeadModal() {
  document.getElementById("leadModal").classList.remove("open");
  selectedLeadId = null;
}

async function skipCurrentLead() {
  if (!selectedLeadId) return;
  const trigger_message = document.getElementById("modalLeadMessage").value;
  const resp = await fetch(`/api/leads/${selectedLeadId}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ trigger_message, message_status: "skipped" }),
  });
  if (resp.ok) {
    showToast("🚫 Lead marcado como ignorado (não será enviado).");
    closeLeadModal();
    loadAllData();
  }
}

async function deleteCurrentLead() {
  if (!selectedLeadId) return;
  if (!confirm("Remover permanentemente este lead do painel?")) return;
  const resp = await fetch(`/api/leads/${selectedLeadId}`, { method: "DELETE" });
  if (resp.ok) {
    showToast("🗑️ Lead excluído!");
    closeLeadModal();
    loadAllData();
  }
}

/* Manual Lead Modal & Bulk Actions */
function openNewLeadModal() {
  document.getElementById("newLeadName").value = "";
  document.getElementById("newLeadPhone").value = "";
  document.getElementById("newLeadCategory").value = "";
  document.getElementById("newLeadCity").value = "";
  document.getElementById("newLeadWebsite").value = "";
  document.getElementById("newLeadInstagram").value = "";
  document.getElementById("newLeadModal").classList.add("open");
}

function closeNewLeadModal() {
  document.getElementById("newLeadModal").classList.remove("open");
}

async function createManualLead() {
  const payload = {
    company_name: document.getElementById("newLeadName").value.trim(),
    phone: document.getElementById("newLeadPhone").value.trim(),
    category: document.getElementById("newLeadCategory").value.trim(),
    city: document.getElementById("newLeadCity").value.trim(),
    website: document.getElementById("newLeadWebsite").value.trim(),
    instagram: document.getElementById("newLeadInstagram").value.trim(),
  };
  if (!payload.company_name || !payload.phone) {
    showToast("Preencha o nome da empresa e o WhatsApp.", true);
    return;
  }
  const resp = await fetch("/api/leads", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  const data = await resp.json();
  if (!resp.ok) {
    showToast(data.detail || "Erro ao cadastrar lead.", true);
    return;
  }
  showToast(
    data.relevant
      ? `✅ Lead adicionado e enfileirado com mensagem gatilho (Score ${data.lead.score})!`
      : `📋 Lead salvo na base (Score ${data.lead.score}).`
  );
  closeNewLeadModal();
  loadAllData();
}

async function requeueFailedLeads() {
  const resp = await fetch("/api/leads/requeue-failed", { method: "POST" });
  const data = await resp.json();
  if (resp.ok) {
    showToast(`🔁 ${data.requeued} lead(s) com erro recolocados na fila!`);
    loadAllData();
  }
}

function exportCurrentBucket() {
  const search = document.getElementById("searchInput").value.trim();
  const params = new URLSearchParams({ bucket: currentBucket });
  if (search) params.set("search", search);
  window.location.href = `/api/leads/export?${params.toString()}`;
}

async function saveLeadMessageOnly() {
  if (!selectedLeadId) return;
  const trigger_message = document.getElementById("modalLeadMessage").value;
  const resp = await fetch(`/api/leads/${selectedLeadId}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ trigger_message }),
  });
  if (resp.ok) {
    showToast("💾 Mensagem atualizada!");
    closeLeadModal();
    loadLeads();
  }
}

async function requeueCurrentLead() {
  if (!selectedLeadId) return;
  const trigger_message = document.getElementById("modalLeadMessage").value;
  const resp = await fetch(`/api/leads/${selectedLeadId}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ trigger_message, message_status: "queued" }),
  });
  if (resp.ok) {
    showToast("⏳ Lead colocado na fila 'Ainda Vão Receber'!");
    closeLeadModal();
    loadAllData();
  }
}

async function sendLeadNowFromModal() {
  if (!selectedLeadId) return;
  const btn = document.getElementById("btnModalSendNow");
  const custom_message = document.getElementById("modalLeadMessage").value;
  btn.disabled = true;
  btn.textContent = "Enviando...";
  try {
    const resp = await fetch(`/api/leads/${selectedLeadId}/send`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ custom_message }),
    });
    const data = await resp.json();
    if (!resp.ok) {
      showToast(data.detail || "Falha no envio", true);
    } else {
      showToast("✅ Mensagem gatilho enviada com sucesso!");
      closeLeadModal();
      loadAllData();
    }
  } finally {
    btn.disabled = false;
    btn.textContent = "🚀 Enviar Agora pelo WhatsApp";
  }
}

async function quickSendLead(leadId, btnEl) {
  btnEl.disabled = true;
  const orig = btnEl.textContent;
  btnEl.textContent = "Enviando...";
  try {
    const resp = await fetch(`/api/leads/${leadId}/send`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({}),
    });
    const data = await resp.json();
    if (!resp.ok) {
      showToast(data.detail || "Conecte o WhatsApp Business para disparar.", true);
    } else {
      showToast("✅ Mensagem enviada pelo WhatsApp Business!");
      loadAllData();
    }
  } finally {
    btnEl.disabled = false;
    btnEl.textContent = orig;
  }
}

/* Template Modal */
function openTemplateModal() {
  if (latestOverview?.settings) {
    document.getElementById("cfgOwnerWhatsapp").value = latestOverview.settings.owner_whatsapp || "";
    document.getElementById("cfgScrapeInterval").value = latestOverview.settings.auto_scrape_interval_min || 60;
    document.getElementById("cfgCustomTemplate").value = latestOverview.settings.custom_trigger_template || "";
    document.getElementById("cfgScrapeQueries").value = latestOverview.settings.auto_scrape_queries || "";
  }
  document.getElementById("templateModal").classList.add("open");
}

function closeTemplateModal() {
  document.getElementById("templateModal").classList.remove("open");
}

async function saveAdvancedSettings() {
  const payload = {
    owner_whatsapp: document.getElementById("cfgOwnerWhatsapp").value.trim(),
    auto_scrape_interval_min: Math.max(5, Number(document.getElementById("cfgScrapeInterval").value || 60)),
    custom_trigger_template: document.getElementById("cfgCustomTemplate").value,
    auto_scrape_queries: document.getElementById("cfgScrapeQueries").value,
  };
  await fetch("/api/settings", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  showToast("💾 Configurações de template e buscas salvas!");
  closeTemplateModal();
  fetchOverview();
}

async function regenerateAllMessages() {
  await saveAdvancedSettings();
  const resp = await fetch("/api/messages/regenerate", { method: "POST" });
  const data = await resp.json();
  showToast(`✨ ${data.regenerated} mensagens gatilho regeneradas na fila!`);
  loadLeads();
}

/* Supabase Modal & Sync */
function openSupabaseModal() {
  const s = latestOverview?.stats?.supabase || {};
  const infoEl = document.getElementById("supaModalInfo");
  if (s.connected) {
    infoEl.innerHTML = `✅ <strong>Conectado ao Supabase:</strong> ${escapeHtml(s.host)}`;
  } else {
    infoEl.innerHTML = `⚠️ <strong>Status atual:</strong> ${escapeHtml(s.last_error || "Inacessível")}<br/><br/>Se o projeto gratuito no Supabase estiver pausado, clique em <em>Restore project</em> no painel do Supabase (ou cole abaixo a URI do <em>Transaction/Session Pooler IPv4</em>) e clique em Sincronizar.`;
  }
  document.getElementById("supabaseModal").classList.add("open");
}

function closeSupabaseModal() {
  document.getElementById("supabaseModal").classList.remove("open");
}

async function syncSupabaseNow() {
  showToast("☁️ Sincronizando dados com Supabase...");
  const resp = await fetch("/api/supabase/sync", { method: "POST" });
  const data = await resp.json();
  if (data.ok) {
    showToast(`✅ Supabase sincronizado (${data.pushed} leads enviados, ${data.pulled} recebidos)!`);
  } else {
    showToast("⚠️ Projeto Supabase ainda offline/pausado. Dados salvos no espelho local.", true);
  }
  await fetchOverview();
}

async function saveSupabaseEnv() {
  const payload = {
    database_url: document.getElementById("envDatabaseUrl").value.trim() || null,
    postgres_host: document.getElementById("envPgHost").value.trim() || null,
    gemini_api_key: document.getElementById("envGeminiKey").value.trim() || null,
    google_places_api_key: document.getElementById("envGooglePlacesKey")?.value.trim() || null,
    serper_api_key: document.getElementById("envSerperKey")?.value.trim() || null,
  };
  const resp = await fetch("/api/supabase/config", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  const data = await resp.json();
  if (data.sync?.ok) {
    showToast("✅ Conectado e sincronizado com o Supabase!");
    closeSupabaseModal();
  } else {
    showToast("Credenciais salvas no .env (verifique se o projeto Supabase está ativo).", !data.sync?.ok);
  }
  fetchOverview();
}

function loadAllData() {
  fetchOverview();
  loadLeads();
}

// Initial load + live polling
loadAllData();
setInterval(fetchOverview, 4000);
setInterval(loadLeads, 12000);
