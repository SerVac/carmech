const state = { vehicles: [], filtered: [], current: null, detail: null, latest: null, diagnosis: null, chatOpen: false };
const voice = { Recognition: null, recognition: null, supported: false, listening: false, output: false, finalTranscript: "", hadError: false, stopTimer: null };
const $ = (selector) => document.querySelector(selector);
const $$ = (selector) => [...document.querySelectorAll(selector)];
const escapeHtml = (value) => String(value ?? "").replace(/[&<>'"]/g, (char) => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", "'": "&#39;", '"': "&quot;",
})[char]);

async function api(path, options = {}) {
  const response = await fetch(path, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const detail = data.detail;
    const message = detail && typeof detail === "object" ? detail.message || detail.error : detail;
    const error = new Error(message || `Ошибка ${response.status}`);
    error.status = response.status;
    throw error;
  }
  return data;
}

function showToast(message) {
  const toast = $("#toast");
  toast.textContent = message;
  toast.classList.remove("hidden");
  clearTimeout(showToast.timer);
  showToast.timer = setTimeout(() => toast.classList.add("hidden"), 3000);
}

function setVoiceStatus(text, mode = "") {
  const element = $("#voice-status");
  element.className = `voice-status ${mode}`.trim();
  element.innerHTML = `<span></span>${escapeHtml(text)}`;
}

function initVoice() {
  const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  voice.Recognition = Recognition || null;
  if ("speechSynthesis" in window) window.speechSynthesis.getVoices();
  if (!Recognition) {
    voice.supported = false;
    $("#voice-input-button").disabled = true;
    setVoiceStatus(window.isSecureContext ? "Голосовой ввод не поддерживается этим браузером" : "Для микрофона откройте HTTPS-адрес", "unsupported");
    return;
  }
  voice.supported = true;
  setVoiceStatus("Нажмите микрофон и задайте вопрос");
}

function createRecognitionSession() {
  const recognition = new voice.Recognition();
  recognition.lang = "ru-RU";
  recognition.interimResults = true;
  recognition.continuous = false;
  recognition.maxAlternatives = 1;
  recognition.onstart = () => {
    voice.listening = true;
    voice.hadError = false;
    voice.finalTranscript = "";
    $("#voice-input-button").classList.add("listening");
    $("#voice-input-button").setAttribute("aria-label", "Остановить запись голоса");
    setVoiceStatus("Слушаю… Говорите", "listening");
    clearTimeout(voice.stopTimer);
    voice.stopTimer = setTimeout(() => {
      if (voice.listening && voice.recognition === recognition) recognition.stop();
    }, 15000);
  };
  recognition.onresult = (event) => {
    let interim = "";
    for (let index = event.resultIndex; index < event.results.length; index += 1) {
      const text = event.results[index][0].transcript.trim();
      if (event.results[index].isFinal) voice.finalTranscript = `${voice.finalTranscript} ${text}`.trim();
      else interim = `${interim} ${text}`.trim();
    }
    $("#chat-input").value = `${voice.finalTranscript} ${interim}`.trim();
    setVoiceStatus(interim || voice.finalTranscript || "Слушаю…", "listening");
  };
  recognition.onerror = (event) => {
    voice.hadError = true;
    const messages = {
      "not-allowed": "Разрешите браузеру доступ к микрофону",
      "service-not-allowed": "Голосовой ввод запрещён в настройках браузера",
      "audio-capture": "Микрофон не найден",
      "no-speech": "Речь не распознана. Попробуйте ещё раз",
      network: "Ошибка сервиса распознавания речи",
    };
    const message = messages[event.error] || "Не удалось распознать речь";
    setVoiceStatus(message, "unsupported");
    showToast(message);
  };
  recognition.onend = () => {
    clearTimeout(voice.stopTimer);
    voice.stopTimer = null;
    voice.listening = false;
    if (voice.recognition === recognition) voice.recognition = null;
    $("#voice-input-button").classList.remove("listening");
    $("#voice-input-button").setAttribute("aria-label", "Задать вопрос голосом");
    const transcript = voice.finalTranscript.trim() || $("#chat-input").value.trim();
    if (!voice.hadError && transcript && !$("#chat-input").disabled) {
      $("#chat-input").value = transcript;
      setVoiceStatus("Вопрос распознан и отправляется");
      setTimeout(() => $("#chat-form").requestSubmit(), 250);
    } else if (!voice.hadError) {
      setVoiceStatus("Нажмите микрофон и задайте вопрос");
    }
  };
  return recognition;
}

function toggleVoiceInput() {
  if (!voice.supported || !voice.Recognition || $("#voice-input-button").disabled) return;
  if (voice.listening && voice.recognition) {
    voice.recognition.stop();
    return;
  }
  if ("speechSynthesis" in window) window.speechSynthesis.cancel();
  $("#chat-input").value = "";
  voice.finalTranscript = "";
  voice.hadError = false;
  voice.recognition = createRecognitionSession();
  try {
    voice.recognition.start();
  } catch (error) {
    voice.recognition = null;
    voice.listening = false;
    setVoiceStatus("Не удалось включить микрофон. Нажмите ещё раз", "unsupported");
  }
}

function speak(text) {
  if (!voice.output || !("speechSynthesis" in window) || !text) return;
  window.speechSynthesis.cancel();
  const utterance = new SpeechSynthesisUtterance(text.replace(/\bF\d{2}\b/g, "код неисправности"));
  utterance.lang = "ru-RU";
  utterance.rate = .95;
  const russianVoice = window.speechSynthesis.getVoices().find((item) => item.lang.toLowerCase().startsWith("ru"));
  if (russianVoice) utterance.voice = russianVoice;
  window.speechSynthesis.resume();
  window.speechSynthesis.speak(utterance);
}

function toggleVoiceOutput() {
  voice.output = !voice.output;
  const button = $("#voice-output-button");
  button.classList.toggle("active", voice.output);
  button.setAttribute("aria-pressed", String(voice.output));
  button.setAttribute("aria-label", voice.output ? "Выключить озвучивание ответов" : "Включить озвучивание ответов");
  if (!voice.output && "speechSynthesis" in window) window.speechSynthesis.cancel();
  showToast(voice.output ? "Ответы будут озвучиваться" : "Озвучивание выключено");
  if (voice.output) speak("Озвучивание ответов включено");
}

function statusInfo(status) {
  return ({
    normal: { label: "Норма", css: "normal" },
    anomaly: { label: "Отклонение", css: "anomaly" },
    check_failed: { label: "Плохая запись", css: "failed" },
  })[status] || { label: "Нет данных", css: "failed" };
}

function qualityLabel(value) {
  return ({ good: "Хорошее", acceptable: "Допустимое", bad: "Плохое" })[value] || "Не определено";
}

function formatDate(value, withTime = false) {
  if (!value) return "—";
  const options = withTime
    ? { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" }
    : { day: "2-digit", month: "short", year: "numeric" };
  return new Intl.DateTimeFormat("ru-RU", options).format(new Date(value));
}

function percent(value) {
  return value == null ? "—" : `${Math.round(value * 100)}%`;
}

async function loadVehicles() {
  const data = await api("/api/vehicles");
  state.vehicles = data;
  state.filtered = data;
  $("#vehicle-count").textContent = `${data.length} машин`;
  renderVehicleList();
}

function renderVehicleList() {
  const list = $("#vehicle-list");
  if (!state.filtered.length) {
    list.innerHTML = '<div class="vehicle-list-empty">Машина не найдена</div>';
    return;
  }
  list.innerHTML = state.filtered.map((vehicle) => {
    const status = statusInfo(vehicle.latest_status);
    return `<button class="vehicle-option ${state.current === vehicle.vehicle_id ? "selected" : ""}" type="button" data-id="${escapeHtml(vehicle.vehicle_id)}">
      <span class="vehicle-option-icon">▰</span>
      <span class="vehicle-option-main"><strong>${escapeHtml(vehicle.vehicle_id)}</strong><small>${escapeHtml(vehicle.make)} ${escapeHtml(vehicle.model)} · ${escapeHtml(vehicle.engine_model)}</small></span>
      <span class="vehicle-status ${status.css}">${escapeHtml(status.label)}</span>
    </button>`;
  }).join("");
  $$(".vehicle-option").forEach((button) => button.addEventListener("click", () => selectVehicle(button.dataset.id)));
}

function openVehicleModal() {
  state.filtered = state.vehicles;
  $("#vehicle-search").value = "";
  $("#vehicle-count").textContent = `${state.vehicles.length} машин`;
  renderVehicleList();
  $("#vehicle-modal").classList.remove("hidden");
  document.body.classList.add("modal-open");
  setTimeout(() => $("#vehicle-search").focus(), 80);
}

function closeVehicleModal() {
  $("#vehicle-modal").classList.add("hidden");
  document.body.classList.remove("modal-open");
}

function openChat() {
  if (!state.diagnosis) return;
  state.chatOpen = true;
  $("#chat-section").classList.remove("hidden");
  document.body.classList.add("chat-open");
  const feed = $("#chat-feed");
  requestAnimationFrame(() => { feed.scrollTop = feed.scrollHeight; });
}

function closeChat() {
  state.chatOpen = false;
  $("#chat-section").classList.add("hidden");
  document.body.classList.remove("chat-open");
  if (voice.listening && voice.recognition) voice.recognition.stop();
  if ("speechSynthesis" in window) window.speechSynthesis.cancel();
}

async function selectVehicle(vehicleId) {
  try {
    closeChat();
    state.current = vehicleId;
    state.diagnosis = null;
    state.detail = state.vehicles.find((vehicle) => vehicle.vehicle_id === vehicleId) || null;
    if (!state.detail) throw new Error("Машина не найдена в списке");
    state.latest = state.detail.sessions[0] || null;
    fillVehicleCard();
    renderTrend();
    resetResult();
    closeVehicleModal();
    $("#empty-state").classList.add("hidden");
    $("#workspace").classList.remove("hidden");
    window.scrollTo({ top: 0, behavior: "smooth" });
  } catch (error) {
    showToast(error.message);
  }
}

function fillVehicleCard() {
  const vehicle = state.detail;
  const latest = state.latest;
  $("#vehicle-number").textContent = vehicle.vehicle_id;
  $("#vehicle-name").textContent = [vehicle.make, vehicle.model].filter(Boolean).join(" ");
  $("#vehicle-engine").textContent = vehicle.engine_model;
  $("#vehicle-date").textContent = latest ? formatDate(latest.checked_at, true) : "Нет записей";
  $("#session-title").textContent = latest ? `Сессия ${latest.session_id}` : "Нет записи";
  $("#recording-date").textContent = latest ? `${formatDate(latest.checked_at, true)} · ${latest.model_version}` : "—";
  const badge = $("#session-status");
  const status = statusInfo(latest?.status);
  badge.className = `ready-badge vehicle-status ${status.css}`;
  badge.textContent = status.label;
  $("#diagnose-button").disabled = !latest;
}

function renderTrend() {
  const sessions = state.detail.sessions.slice(0, 4).reverse();
  const SCORE_MEDIUM = .6; // SCORE_MEDIUM из app/config.py
  const valid = sessions.filter((item) => item.anomaly_score != null);
  const current = valid.at(-1);
  const previous = valid.at(-2);
  $("#trend-value").textContent = current ? percent(current.anomaly_score) : "—";
  const delta = $("#trend-delta");
  if (current && previous) {
    const difference = Math.round((current.anomaly_score - previous.anomaly_score) * 100);
    delta.textContent = `${difference > 0 ? "↑" : difference < 0 ? "↓" : "→"} ${Math.abs(difference)} п.п.`;
    delta.className = difference > 0 ? "up" : difference < 0 ? "down" : "";
  } else {
    delta.textContent = "Нет сравнения";
    delta.className = "";
  }

  const svg = $("#trend-chart");
  if (!sessions.length) {
    svg.innerHTML = '<text x="320" y="105" text-anchor="middle" class="axis-text">Нет измерений</text>';
    return;
  }
  const left = 46, right = 608, top = 25, bottom = 162;
  const x = (index) => sessions.length === 1 ? 320 : left + index * ((right - left) / (sessions.length - 1));
  const y = (value) => bottom - Math.max(0, Math.min(1, value)) * (bottom - top);
  const points = sessions.map((item, index) => item.anomaly_score == null ? null : ({ x: x(index), y: y(item.anomaly_score), item })).filter(Boolean);
  const polyline = points.map((point) => `${point.x},${point.y}`).join(" ");
  const area = points.length > 1 ? `${points[0].x},${bottom} ${polyline} ${points.at(-1).x},${bottom}` : "";
  let content = "";
  [0, .5, 1].forEach((tick) => {
    const ty = y(tick);
    content += `<line x1="${left}" y1="${ty}" x2="${right}" y2="${ty}" class="grid-line"/><text x="36" y="${ty + 4}" text-anchor="end" class="axis-text">${tick * 100}%</text>`;
  });
  content += `<line x1="${left}" y1="${y(SCORE_MEDIUM)}" x2="${right}" y2="${y(SCORE_MEDIUM)}" class="limit-line"/>`;
  if (area) content += `<polygon points="${area}" class="chart-area"/>`;
  if (polyline) content += `<polyline points="${polyline}" class="chart-line"/>`;
  sessions.forEach((item, index) => {
    const px = x(index);
    const date = new Intl.DateTimeFormat("ru-RU", { day: "2-digit", month: "short" }).format(new Date(item.checked_at));
    content += `<text x="${px}" y="198" text-anchor="middle" class="axis-text">${date}</text>`;
    if (item.anomaly_score == null) {
      content += `<circle cx="${px}" cy="${bottom}" r="8" class="chart-failed"/><text x="${px}" y="${bottom - 15}" text-anchor="middle" class="failed-text">сбой</text>`;
    } else {
      const py = y(item.anomaly_score);
      content += `<circle cx="${px}" cy="${py}" r="9" class="chart-point ${item.anomaly_score >= SCORE_MEDIUM ? "alert" : ""}"/><circle cx="${px}" cy="${py}" r="3" class="chart-core"/><text x="${px}" y="${py - 16}" text-anchor="middle" class="point-text">${Math.round(item.anomaly_score * 100)}%</text>`;
    }
  });
  svg.innerHTML = content;
}

function resetResult() {
  $("#result-section").classList.add("hidden");
  $("#result-caption").textContent = "Сначала проверьте запись";
  $("#result-state").className = "result-state waiting";
  $("#result-state").textContent = "Ожидание";
  $("#result-content").className = "locked-content";
  $("#result-content").innerHTML = '<span>⌁</span><strong>Результата пока нет</strong><p>Нажмите «Проверить запись» выше.</p>';
  lockChat();
}

function lockChat() {
  closeChat();
  $("#chat-entry").classList.add("hidden");
  $("#chat-context").textContent = "Станет доступно после проверки";
  $("#chat-entry-context").textContent = "Разобрать результат и план ремонта";
  $("#chat-vehicle").textContent = "—";
  $("#chat-diagnosis").textContent = "—";
  $("#quick-questions").classList.add("hidden");
  $("#chat-input").disabled = true;
  $("#chat-input").placeholder = "Сначала проверьте запись";
  $("#voice-input-button").disabled = true;
  $("#chat-send").disabled = true;
  if (voice.listening && voice.recognition) voice.recognition.stop();
  if (voice.supported) setVoiceStatus("Сначала проверьте запись");
  $("#chat-feed").innerHTML = '<div class="message assistant"><span class="message-icon">AI</span><div>После диагностики я подскажу, что проверить и как устранить неисправность.</div></div>';
}

function renderReferences(references = []) {
  return references.map((reference) => `<div class="reference"><strong>${escapeHtml(reference.manual)}</strong><small>Страница PDF: ${escapeHtml(reference.pdf_page)}</small></div>`).join("");
}

function renderQuotes(quotes = []) {
  return quotes.map((quote) => `<div class="quote"><blockquote>${escapeHtml(quote.text)}</blockquote><small>${escapeHtml(quote.title || quote.manual)}, с. ${escapeHtml(quote.pdf_page)}${quote.normative_confirmed === true ? "<br>Нормативное значение подтверждено" : ""}</small></div>`).join("");
}

function renderDiagnosis(body) {
  const result = body.result;
  state.diagnosis = result;
  const status = statusInfo(result.status);
  const operations = body.draft?.operations || [];
  const references = body.draft?.references || [];
  const quotes = body.confirmed_quotes || [];
  const icon = result.status === "normal" ? "✓" : result.status === "anomaly" ? "!" : "×";
  const title = result.anomaly_title || status.label;
  const confidence = result.confidence == null ? "—" : percent(result.confidence);

  $("#result-section").classList.remove("hidden", "locked");
  $("#result-caption").textContent = `Сессия ${result.session_id}`;
  $("#result-state").className = `result-state ${status.css}`;
  $("#result-state").textContent = status.label;
  $("#result-content").className = `diagnosis ${status.css}`;
  $("#result-content").innerHTML = `
    <div class="diagnosis-head"><span class="diagnosis-icon">${icon}</span><div><small>Заключение</small><h2>${escapeHtml(title)}</h2><p>${escapeHtml(result.description)}</p></div></div>
    <p class="answer">${escapeHtml(body.text)}</p>
    <div class="metrics">
      <div class="metric"><span>Проверка</span><strong>${result.status === "check_failed" ? "Не выполнена" : "Успешно"}</strong></div>
      <div class="metric"><span>Уверенность</span><strong>${confidence}</strong></div>
      <div class="metric full"><span>Качество записи</span><strong>${escapeHtml(qualityLabel(result.signal_quality))}</strong></div>
    </div>
    ${operations.length || references.length || quotes.length ? `<div class="steps"><strong>Что проверить</strong>${operations.length ? `<ol>${operations.map((operation) => `<li>${escapeHtml(operation)}</li>`).join("")}</ol>` : ""}${renderReferences(references)}${renderQuotes(quotes)}</div>` : ""}
    ${body.draft ? '<button id="ticket-button" class="ticket-button" type="button">Создать заявку на ремонт</button>' : ""}`;

  $("#ticket-button")?.addEventListener("click", createTicket);
  unlockChat(result);
  appendMessage("assistant", body.text, "Результат проверки");
  if (quotes.length) appendChatReferences(quotes);
}

function unlockChat(diagnosis) {
  const diagnosisName = diagnosis.anomaly_title || statusInfo(diagnosis.status).label;
  $("#chat-entry").classList.remove("hidden");
  $("#chat-context").textContent = `${state.current} · ${diagnosisName}`;
  $("#chat-entry-context").textContent = diagnosisName;
  $("#chat-vehicle").textContent = state.current;
  $("#chat-diagnosis").textContent = diagnosisName;
  $("#chat-input").disabled = false;
  $("#chat-input").placeholder = "Напишите вопрос…";
  $("#voice-input-button").disabled = !voice.supported;
  $("#chat-send").disabled = false;
  if (voice.supported) setVoiceStatus("Нажмите микрофон и задайте вопрос");
  $("#quick-questions").classList.toggle("hidden", diagnosis.status === "check_failed");
}

async function runDiagnosis() {
  if (!state.current || !state.latest) return;
  const button = $("#diagnose-button");
  button.disabled = true;
  button.classList.add("loading");
  button.querySelector(".button-text").textContent = "Проверяем…";
  try {
    const body = await api("/api/check", {
      method: "POST",
      body: JSON.stringify({ vehicle_id: state.current, session_id: state.latest.session_id }),
    });
    renderDiagnosis(body);
    $("#result-section").scrollIntoView({ behavior: "smooth", block: "start" });
  } catch (error) {
    showToast(error.message);
    if (error.status === 422 || error.status === 503) showResultError(error.message);
  } finally {
    button.disabled = false;
    button.classList.remove("loading");
    button.querySelector(".button-text").textContent = "Проверить ещё раз";
  }
}

function showResultError(message) {
  $("#result-section").classList.remove("hidden", "locked");
  $("#result-caption").textContent = "Ошибка проверки";
  $("#result-state").className = "result-state failed";
  $("#result-state").textContent = "Ошибка";
  $("#result-content").className = "locked-content";
  $("#result-content").innerHTML = `<span>×</span><strong>Проверка не выполнена</strong><p class="answer">${escapeHtml(message)}</p>`;
}

function appendMessage(role, text, label = "") {
  const feed = $("#chat-feed");
  const body = `<div>${label ? `<span class="tool-label">${escapeHtml(label)}</span>` : ""}${escapeHtml(text)}</div>`;
  const icon = role === "assistant" ? '<span class="message-icon">AI</span>' : "";
  feed.insertAdjacentHTML("beforeend", `<div class="message ${role}">${icon}${body}</div>`);
  feed.scrollTop = feed.scrollHeight;
  if (role === "assistant") speak(text);
}

function appendChatReferences(quotes) {
  const feed = $("#chat-feed");
  feed.insertAdjacentHTML("beforeend", `<div class="chat-references">${renderQuotes(quotes)}</div>`);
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
  $("#voice-input-button").disabled = true;
  $("#chat-send").disabled = true;
  try {
    const result = await api("/api/ask", {
      method: "POST",
      body: JSON.stringify({ vehicle_id: state.current, session_id: state.latest.session_id, text: message }),
    });
    appendMessage("assistant", result.text);
    if (result.confirmed_quotes?.length) appendChatReferences(result.confirmed_quotes);
  } catch (error) {
    appendMessage("assistant", error.message, "Ошибка");
  } finally {
    input.disabled = false;
    $("#voice-input-button").disabled = !voice.supported;
    $("#chat-send").disabled = false;
    input.focus();
  }
}

async function createTicket() {
  const button = $("#ticket-button");
  button.disabled = true;
  button.textContent = "Создаём заявку…";
  try {
    const result = await api("/api/tickets", {
      method: "POST",
      body: JSON.stringify({ vehicle_id: state.current, session_id: state.latest.session_id }),
    });
    button.textContent = `Заявка ${result.ticket_id} создана`;
    button.classList.add("created");
    showToast(`Заявка ${result.ticket_id} создана`);
    appendMessage("assistant", `Заявка ${result.ticket_id} передана в систему ремонта.`, "Заявка создана");
  } catch (error) {
    showToast(error.message);
    if (error.status === 422 || error.status === 503) {
      button.textContent = "Заявка не создана";
      $("#result-content").insertAdjacentHTML("beforeend", `<p class="answer">${escapeHtml(error.message)}</p>`);
      return;
    }
    button.disabled = false;
    button.textContent = "Повторить создание заявки";
  }
}

$("#vehicle-search").addEventListener("input", (event) => {
  const query = event.target.value.trim().toLowerCase();
  state.filtered = state.vehicles.filter((vehicle) => `${[vehicle.vehicle_id, vehicle.make, vehicle.model].filter(Boolean).join(" ")} ${vehicle.engine_model}`.toLowerCase().includes(query));
  $("#vehicle-count").textContent = `${state.filtered.length} из ${state.vehicles.length} машин`;
  renderVehicleList();
});

[$("#empty-select-button"), $("#change-vehicle-button")].forEach((button) => button.addEventListener("click", openVehicleModal));
$$('[data-close-modal]').forEach((button) => button.addEventListener("click", closeVehicleModal));
document.addEventListener("keydown", (event) => { if (event.key === "Escape") closeVehicleModal(); });
$("#trend-toggle").addEventListener("click", () => {
  $("#trend-toggle").classList.toggle("closed");
  $("#trend-content").classList.toggle("closed");
});
$("#diagnose-button").addEventListener("click", runDiagnosis);
$("#open-chat-button").addEventListener("click", openChat);
$("#close-chat-button").addEventListener("click", closeChat);
$("#chat-form").addEventListener("submit", sendChat);
$("#voice-input-button").addEventListener("click", toggleVoiceInput);
$("#voice-output-button").addEventListener("click", toggleVoiceOutput);
$("#quick-questions").addEventListener("click", (event) => {
  const button = event.target.closest("button");
  if (!button) return;
  $("#chat-input").value = button.textContent.trim();
  $("#chat-form").requestSubmit();
});

$("#chat-input").addEventListener("input", (event) => {
  const input = event.currentTarget;
  input.style.height = "auto";
  input.style.height = `${Math.min(input.scrollHeight, 112)}px`;
});

document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && state.chatOpen) closeChat();
});

initVoice();
loadVehicles().catch((error) => showToast(error.message));
