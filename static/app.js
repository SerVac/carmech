const state = {
  vehicles: [],
  filtered: [],
  current: null,
  detail: null,
  latest: null,
  diagnosis: null,
};

const $ = (selector) => document.querySelector(selector);
const $$ = (selector) => [...document.querySelectorAll(selector)];
const escapeHtml = (value) => String(value ?? "").replace(/[&<>'"]/g, (ch) => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", "'": "&#39;", '"': "&quot;",
})[ch]);

async function api(path, options = {}) {
  const response = await fetch(path, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  const data = await response.json().catch(() => ({ detail: "Сервер вернул некорректный ответ" }));
  if (!response.ok) throw new Error(data.detail || `Ошибка ${response.status}`);
  return data;
}

function showToast(message) {
  const toast = $("#toast");
  toast.textContent = message;
  toast.classList.remove("hidden");
  window.clearTimeout(showToast.timer);
  showToast.timer = window.setTimeout(() => toast.classList.add("hidden"), 3200);
}

function statusMeta(status) {
  return ({
    normal: { label: "Норма", className: "normal" },
    anomaly: { label: "Есть отклонение", className: "anomaly" },
    check_failed: { label: "Нужна перезапись", className: "check-failed" },
  })[status] || { label: "Нет данных", className: "neutral" };
}

function qualityLabel(value) {
  return ({ good: "Хорошее", acceptable: "Допустимое", bad: "Низкое" })[value] || "Не определено";
}

function formatDate(value, withTime = false) {
  if (!value) return "—";
  const options = withTime
    ? { day: "2-digit", month: "long", year: "numeric", hour: "2-digit", minute: "2-digit" }
    : { day: "2-digit", month: "short", year: "numeric" };
  return new Intl.DateTimeFormat("ru-RU", options).format(new Date(value));
}

function percent(value) {
  return value == null ? "—" : `${Math.round(value * 100)}%`;
}

async function loadVehicles() {
  const data = await api("/api/vehicles");
  state.vehicles = data.items;
  state.filtered = data.items;
  $("#vehicle-count").textContent = `${data.items.length} автомобилей`;
  $("#welcome-vehicle-count").textContent = data.items.length;
  renderVehicleList();
}

function renderVehicleList() {
  const list = $("#vehicle-list");
  if (!state.filtered.length) {
    list.innerHTML = '<div class="vehicle-list-empty"><strong>Ничего не найдено</strong><span>Измените поисковый запрос</span></div>';
    return;
  }
  list.innerHTML = state.filtered.map((item) => {
    const status = statusMeta(item.latest_status);
    const selected = state.current === item.vehicle_id ? "selected" : "";
    return `<button class="vehicle-option ${selected}" type="button" data-id="${escapeHtml(item.vehicle_id)}">
      <span class="vehicle-option-icon">▰</span>
      <span class="vehicle-option-main"><strong>${escapeHtml(item.vehicle_id)}</strong><small>${escapeHtml(item.brand)} ${escapeHtml(item.model)} · ${escapeHtml(item.engine_model)}</small></span>
      <span class="vehicle-option-status ${status.className}"><i></i>${escapeHtml(status.label)}</span>
      <span class="option-arrow">→</span>
    </button>`;
  }).join("");
  $$(".vehicle-option").forEach((button) => button.addEventListener("click", () => selectVehicle(button.dataset.id)));
}

function openVehicleModal() {
  $("#vehicle-modal").classList.remove("hidden");
  document.body.classList.add("modal-open");
  state.filtered = state.vehicles;
  $("#vehicle-search").value = "";
  renderVehicleList();
  window.setTimeout(() => $("#vehicle-search").focus(), 50);
}

function closeVehicleModal() {
  $("#vehicle-modal").classList.add("hidden");
  document.body.classList.remove("modal-open");
}

async function selectVehicle(vehicleId) {
  state.current = vehicleId;
  state.diagnosis = null;
  try {
    state.detail = await api(`/api/vehicles/${encodeURIComponent(vehicleId)}`);
    state.latest = state.detail.sessions[0] || null;
    populateVehicleWorkspace();
    resetAnalysis();
    renderVehicleList();
    closeVehicleModal();
    $("#welcome-state").classList.add("hidden");
    $("#vehicle-workspace").classList.remove("hidden");
    window.scrollTo({ top: 0, behavior: "smooth" });
  } catch (error) {
    showToast(error.message);
  }
}

function populateVehicleWorkspace() {
  const vehicle = state.detail;
  const latest = state.latest;
  $("#header-vehicle-name").textContent = vehicle.vehicle_id;
  $("#vehicle-title").textContent = `${vehicle.brand} ${vehicle.model}`;
  $("#vehicle-subtitle").textContent = `Карточка автомобиля · двигатель ${vehicle.engine_model}`;
  $("#vehicle-number").textContent = vehicle.vehicle_id;
  $("#vehicle-model").textContent = `${vehicle.brand} ${vehicle.model}`;
  $("#vehicle-engine").textContent = vehicle.engine_model;
  $("#vehicle-last-date").textContent = latest ? formatDate(latest.created_at, true) : "Нет измерений";
  $("#latest-session-badge").textContent = latest?.session_id || "Нет сессии";
  $("#measurement-meta").textContent = latest
    ? `${formatDate(latest.created_at, true)} · ML ${latest.model_version}`
    : "Для автомобиля ещё нет записей";
  $("#raw-quality-badge").textContent = latest ? "Запись получена" : "Нет записи";
  $("#diagnose-button").disabled = !latest;
  renderTrend();
  renderHistory();
}

function renderTrend() {
  const sessions = [...state.detail.sessions].reverse().slice(-4);
  const valid = sessions.filter((item) => item.anomaly_score != null);
  const latestValid = valid.at(-1);
  const previousValid = valid.at(-2);
  $("#chart-current-value").textContent = latestValid ? percent(latestValid.anomaly_score) : "—";

  const deltaElement = $("#chart-delta");
  if (latestValid && previousValid) {
    const difference = Math.round((latestValid.anomaly_score - previousValid.anomaly_score) * 100);
    deltaElement.textContent = `${difference > 0 ? "↑" : difference < 0 ? "↓" : "→"} ${Math.abs(difference)} п.п. к прошлому`;
    deltaElement.className = `delta ${difference > 0 ? "up" : difference < 0 ? "down" : "neutral"}`;
  } else {
    deltaElement.textContent = "Недостаточно данных";
    deltaElement.className = "delta neutral";
  }

  const svg = $("#trend-chart");
  if (!sessions.length) {
    svg.innerHTML = '<text x="380" y="115" text-anchor="middle" class="chart-empty">Нет истории измерений</text>';
    return;
  }

  const left = 54;
  const right = 724;
  const top = 24;
  const bottom = 178;
  const xFor = (index) => sessions.length === 1 ? (left + right) / 2 : left + index * ((right - left) / (sessions.length - 1));
  const yFor = (value) => bottom - Math.max(0, Math.min(1, value)) * (bottom - top);
  const validPoints = sessions.map((item, index) => item.anomaly_score == null ? null : { x: xFor(index), y: yFor(item.anomaly_score), item }).filter(Boolean);
  const linePoints = validPoints.map((point) => `${point.x},${point.y}`).join(" ");
  const areaPoints = validPoints.length > 1 ? `${validPoints[0].x},${bottom} ${linePoints} ${validPoints.at(-1).x},${bottom}` : "";
  const thresholdY = yFor(.6);
  let markup = "";
  [0, .25, .5, .75, 1].forEach((tick) => {
    const y = yFor(tick);
    markup += `<line x1="${left}" y1="${y}" x2="${right}" y2="${y}" class="grid-line"/><text x="38" y="${y + 4}" text-anchor="end" class="axis-label">${Math.round(tick * 100)}%</text>`;
  });
  markup += `<line x1="${left}" y1="${thresholdY}" x2="${right}" y2="${thresholdY}" class="threshold-line"/>`;
  if (areaPoints) markup += `<polygon points="${areaPoints}" class="chart-area"/>`;
  if (linePoints) markup += `<polyline points="${linePoints}" class="chart-line"/>`;
  sessions.forEach((item, index) => {
    const x = xFor(index);
    const date = new Intl.DateTimeFormat("ru-RU", { day: "2-digit", month: "short" }).format(new Date(item.created_at));
    markup += `<text x="${x}" y="211" text-anchor="middle" class="axis-date">${date}</text>`;
    if (item.anomaly_score == null) {
      markup += `<circle cx="${x}" cy="${bottom}" r="6" class="chart-missing"/><text x="${x}" y="${bottom - 13}" text-anchor="middle" class="missing-label">сбой</text>`;
    } else {
      const y = yFor(item.anomaly_score);
      const hot = item.anomaly_score >= .6 ? " hot" : "";
      markup += `<circle cx="${x}" cy="${y}" r="7" class="chart-point${hot}"/><circle cx="${x}" cy="${y}" r="3" class="chart-point-core"/><text x="${x}" y="${y - 15}" text-anchor="middle" class="point-value">${Math.round(item.anomaly_score * 100)}%</text>`;
    }
  });
  svg.innerHTML = markup;
}

function renderHistory() {
  const sessions = state.detail.sessions;
  $("#history-count").textContent = `${sessions.length} измерения`;
  $("#history-list").innerHTML = sessions.map((item, index) => {
    const status = statusMeta(item.status);
    return `<div class="history-item ${index === 0 ? "latest" : ""}">
      <span class="history-status ${status.className}"></span>
      <span><strong>${escapeHtml(item.session_id)}${index === 0 ? " · последнее" : ""}</strong><small>${escapeHtml(formatDate(item.created_at, true))}</small></span>
      <span><strong>${item.anomaly_score == null ? "—" : percent(item.anomaly_score)}</strong><small>${escapeHtml(status.label)}</small></span>
    </div>`;
  }).join("");
}

function resetAnalysis() {
  const resultSection = $("#result-section");
  resultSection.classList.add("locked");
  $("#result-subtitle").textContent = "Сначала выполните анализ последнего измерения";
  $("#analysis-status-badge").className = "analysis-status waiting";
  $("#analysis-status-badge").textContent = "Ожидает анализа";
  $("#result-card").className = "result-placeholder";
  $("#result-card").innerHTML = '<div class="locked-result-icon">⌁</div><strong>Результат пока недоступен</strong><p>Нажмите «Анализировать запись» в блоке выше.</p>';
  $("#vehicle-health-pill").className = "health-pill neutral";
  $("#vehicle-health-pill").textContent = "Нет анализа";
  lockChat();
}

function lockChat() {
  $("#chat-context").classList.add("locked-context");
  $("#chat-context-title").textContent = "Ожидается анализ записи";
  $("#chat-suggestions").classList.add("hidden");
  $("#chat-input").disabled = true;
  $("#chat-input").placeholder = "Сначала запустите анализ…";
  $("#chat-submit").disabled = true;
  $("#chat-feed").innerHTML = '<div class="message agent"><div class="message-avatar">AI</div><div><span class="message-author">ИИ-механик</span><div class="bubble">После анализа я помогу разобраться с найденным дефектом и подберу действия по техническому руководству.</div></div></div>';
}

function unlockChat(diagnosis) {
  const status = statusMeta(diagnosis.status);
  $("#chat-context").classList.remove("locked-context");
  $("#chat-context-title").textContent = diagnosis.anomaly_title || status.label;
  $("#chat-input").disabled = false;
  $("#chat-input").placeholder = "Спросите, как устранить дефект…";
  $("#chat-submit").disabled = false;
  $("#chat-suggestions").classList.toggle("hidden", diagnosis.status === "check_failed");
}

function renderReferences(references = []) {
  return references.map((reference) => `<div class="reference-card"><span class="reference-icon">§</span><span><strong>${escapeHtml(reference.manual)}</strong><small>PDF · страница ${escapeHtml(reference.pdf_page)}</small></span></div>`).join("");
}

function renderDiagnosis(result) {
  state.diagnosis = result;
  const diagnosis = result.diagnosis;
  const status = statusMeta(diagnosis.status);
  const references = result.evidence?.references || [];
  const operations = result.evidence?.operations || [];
  const quality = qualityLabel(diagnosis.signal_quality);
  const confidenceValue = diagnosis.confidence == null ? 0 : Math.round(diagnosis.confidence * 100);

  $("#result-section").classList.remove("locked");
  $("#result-subtitle").textContent = `Сессия ${diagnosis.session_id} · модель ${diagnosis.model_version}`;
  $("#analysis-status-badge").className = `analysis-status ${status.className}`;
  $("#analysis-status-badge").textContent = "Анализ завершён";
  $("#vehicle-health-pill").className = `health-pill ${status.className}`;
  $("#vehicle-health-pill").textContent = status.label;

  const resultIcon = diagnosis.status === "normal" ? "✓" : diagnosis.status === "anomaly" ? "!" : "×";
  const title = diagnosis.anomaly_title || status.label;
  $("#result-card").className = `diagnosis-result ${status.className}`;
  $("#result-card").innerHTML = `
    <div class="diagnosis-summary">
      <span class="diagnosis-icon">${resultIcon}</span>
      <div><small>Заключение системы</small><h3>${escapeHtml(title)}</h3><p>${escapeHtml(result.message)}</p></div>
    </div>
    <div class="result-metrics">
      <div class="result-metric"><span class="ring" style="--value:100"><i>100%</i></span><div><small>Диагностика</small><strong>Выполнена успешно</strong></div></div>
      <div class="result-metric"><span class="ring" style="--value:${confidenceValue}"><i>${confidenceValue || "—"}%</i></span><div><small>Уверенность модели</small><strong>${confidenceValue >= 80 ? "Высокая" : confidenceValue >= 60 ? "Средняя" : "Низкая"}</strong></div></div>
      <div class="result-metric"><span class="quality-icon ${escapeHtml(diagnosis.signal_quality)}">≋</span><div><small>Качество записи</small><strong>${escapeHtml(quality)}</strong></div></div>
    </div>
    ${diagnosis.status === "anomaly" ? `<div class="defect-details"><div class="detail-row"><span>Тип дефекта</span><strong>${escapeHtml(diagnosis.anomaly_type)} · ${escapeHtml(diagnosis.anomaly_title)}</strong></div><div class="detail-row"><span>Оценка отклонения</span><strong>${percent(diagnosis.anomaly_score)}</strong></div></div>` : ""}
    ${operations.length ? `<div class="recommendation-block"><div class="recommendation-heading"><span>AI</span><div><strong>Рекомендуемые проверки</strong><small>Сформировано по руководству ${escapeHtml(state.detail.engine_model)}</small></div></div><ol>${operations.map((operation) => `<li>${escapeHtml(operation)}</li>`).join("")}</ol>${renderReferences(references)}</div>` : ""}
    ${result.can_create_ticket ? '<button id="ticket-button" class="button ticket-button" type="button">Создать заявку на дефектовку <span>→</span></button>' : ""}`;

  $("#ticket-button")?.addEventListener("click", createTicket);
  unlockChat(diagnosis);
  appendMessage("agent", result.message, "Результат диагностики");
  if (references.length) appendReferences(references);
}

async function runDiagnosis() {
  if (!state.current || !state.latest) return;
  const button = $("#diagnose-button");
  const label = button.querySelector(".button-label");
  button.disabled = true;
  button.classList.add("loading");
  label.textContent = "Анализируем запись";
  try {
    const result = await api("/api/diagnose", {
      method: "POST",
      body: JSON.stringify({ vehicle_id: state.current, session_id: state.latest.session_id }),
    });
    renderDiagnosis(result);
    $("#result-section").scrollIntoView({ behavior: "smooth", block: "center" });
  } catch (error) {
    showToast(error.message);
  } finally {
    button.disabled = false;
    button.classList.remove("loading");
    label.textContent = "Анализировать повторно";
  }
}

function appendMessage(role, text, label = "") {
  const feed = $("#chat-feed");
  const content = role === "agent"
    ? `<div class="message-avatar">AI</div><div><span class="message-author">ИИ-механик</span><div class="bubble">${label ? `<span class="tool-label">${escapeHtml(label)}</span>` : ""}${escapeHtml(text)}</div></div>`
    : `<div><div class="bubble">${escapeHtml(text)}</div></div>`;
  feed.insertAdjacentHTML("beforeend", `<div class="message ${role}">${content}</div>`);
  feed.scrollTop = feed.scrollHeight;
}

function appendReferences(references) {
  const feed = $("#chat-feed");
  feed.insertAdjacentHTML("beforeend", `<div class="chat-reference-list">${renderReferences(references)}</div>`);
  feed.scrollTop = feed.scrollHeight;
}

async function sendChat(event) {
  event.preventDefault();
  const input = $("#chat-input");
  const message = input.value.trim();
  if (!message || !state.current || !state.latest || !state.diagnosis) return;
  appendMessage("user", message);
  input.value = "";
  input.disabled = true;
  $("#chat-submit").disabled = true;
  try {
    const result = await api("/api/chat", {
      method: "POST",
      body: JSON.stringify({ vehicle_id: state.current, session_id: state.latest.session_id, message }),
    });
    appendMessage("agent", result.message, result.tool === "knowledge" ? "Поиск по руководству" : "Инструмент диагностики");
    if (result.evidence?.references?.length) appendReferences(result.evidence.references);
    if (result.ticket) showToast(`Создана заявка ${result.ticket.ticket_id}`);
  } catch (error) {
    appendMessage("agent", error.message, "Ошибка");
  } finally {
    input.disabled = false;
    $("#chat-submit").disabled = false;
    input.focus();
  }
}

async function createTicket() {
  const button = $("#ticket-button");
  if (button) { button.disabled = true; button.textContent = "Создаём заявку…"; }
  try {
    const result = await api("/api/tickets", {
      method: "POST",
      body: JSON.stringify({ vehicle_id: state.current, session_id: state.latest.session_id }),
    });
    showToast(`Заявка ${result.ticket_id} создана`);
    appendMessage("agent", `Заявка ${result.ticket_id} передана в ТОиР. Приоритет: ${result.payload.urgency}.`, "Заявка на дефектовку");
    if (button) { button.textContent = `Заявка ${result.ticket_id} создана`; button.classList.add("created"); }
  } catch (error) {
    showToast(error.message);
    if (button) { button.disabled = false; button.textContent = "Повторить создание заявки"; }
  }
}

async function loadDashboard() {
  const data = await api("/api/dashboard");
  const cards = [
    ["ready", "Готовы к работе", "Норма"],
    ["attention", "Требуют внимания", "Проверить"],
    ["quarantine", "Карантин", "Не выпускать"],
    ["check_failed", "Нужна перезапись", "Сбой сигнала"],
  ];
  $("#fleet-stats").innerHTML = cards.map(([key, title, hint]) => `<div class="fleet-stat ${key}"><small>${title}</small><strong>${data.counts[key]}</strong><span>${hint}</span></div>`).join("");
  $("#priority-list").innerHTML = data.priority.length
    ? data.priority.map((item) => `<button class="priority-row" type="button" data-id="${escapeHtml(item.vehicle_id)}"><span><strong>${escapeHtml(item.vehicle_id)}</strong><small>${escapeHtml(item.brand)} ${escapeHtml(item.model)}</small></span><span>${escapeHtml(item.engine_model)}</span><strong>${percent(item.latest_score)}</strong><span class="priority-pill ${escapeHtml(item.fleet_status)}">${item.fleet_status === "quarantine" ? "Карантин" : "Внимание"}</span><i>→</i></button>`).join("")
    : '<div class="priority-empty">Приоритетных машин нет</div>';
  $$(".priority-row").forEach((row) => row.addEventListener("click", async () => { switchView("mechanic"); await selectVehicle(row.dataset.id); }));
}

function switchView(view) {
  $$(".nav-item").forEach((button) => button.classList.toggle("active", button.dataset.view === view));
  $("#mechanic-view").classList.toggle("hidden", view !== "mechanic");
  $("#fleet-view").classList.toggle("hidden", view !== "fleet");
  if (view === "fleet") loadDashboard().catch((error) => showToast(error.message));
}

$("#vehicle-search").addEventListener("input", (event) => {
  const query = event.target.value.trim().toLowerCase();
  state.filtered = state.vehicles.filter((item) => `${item.vehicle_id} ${item.brand} ${item.model} ${item.engine_model}`.toLowerCase().includes(query));
  $("#vehicle-count").textContent = `${state.filtered.length} из ${state.vehicles.length} автомобилей`;
  renderVehicleList();
});

[$("#welcome-select-button"), $("#change-vehicle-button"), $("#header-vehicle-button")].forEach((button) => button.addEventListener("click", openVehicleModal));
$$('[data-close-modal]').forEach((button) => button.addEventListener("click", closeVehicleModal));
document.addEventListener("keydown", (event) => { if (event.key === "Escape") closeVehicleModal(); });
$("#diagnose-button").addEventListener("click", runDiagnosis);
$("#chat-form").addEventListener("submit", sendChat);
$("#chat-suggestions").addEventListener("click", (event) => {
  const button = event.target.closest("button");
  if (!button) return;
  $("#chat-input").value = button.textContent.trim();
  $("#chat-form").requestSubmit();
});
$("#history-toggle").addEventListener("click", () => {
  $("#history-list").classList.toggle("collapsed");
  $("#history-toggle").classList.toggle("open");
});
$("#refresh-dashboard").addEventListener("click", () => loadDashboard().catch((error) => showToast(error.message)));
$$(".nav-item").forEach((button) => button.addEventListener("click", () => switchView(button.dataset.view)));

loadVehicles().catch((error) => showToast(error.message));
