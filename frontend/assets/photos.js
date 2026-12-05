/* Photos of a place: upload, AI analysis, results in the card. Nothing here invents a result. */
import { api, escapeHtml, isAuthed, getUser } from "./api.js";

const $ = (s, r = document) => r.querySelector(s);

export const EVIDENCE = {
  confirmed: ["✓", "Подтверждено человеком"],
  ai_pending: ["AI", "Обнаружено AI, ожидает проверки"],
  user_pending: ["?", "От пользователя, ожидает проверки"],
  none: ["–", "Информации нет"],
};

export function evidenceChip(level) {
  const [sign, label] = EVIDENCE[level] || EVIDENCE.none;
  return `<span class="chip evidence ${level}"><b aria-hidden="true">${sign}</b> ${label}</span>`;
}

const MODERATION = { pending: "фото ожидает модерации", approved: "фото одобрено", rejected: "фото отклонено" };

export function findingState(f) {
  if (f.review_status === "confirmed") return ["confirmed", `Подтверждено человеком: ${f.confirmed_value === "present" ? "есть" : "нет"}`];
  if (f.review_status === "rejected") return ["rejected", "Отклонено при проверке"];
  return f.detection === "unknown" ? ["none", "Информации нет"] : ["ai_pending", "AI, ожидает проверки"];
}

function findingRow(f) {
  const [cls, state] = findingState(f);
  const sure = f.detection === "unknown" ? "—" : `${Math.round(f.confidence * 100)}%`;
  const details = [f.description, ...(f.limitations || [])].filter(Boolean);
  return `<li class="finding ${f.detection}">
    <div class="row" style="justify-content:space-between;gap:6px">
      <strong>${escapeHtml(f.label)}</strong><span>${escapeHtml(f.detection_label)} · уверенность ${sure}</span></div>
    <span class="chip evidence ${cls}">${escapeHtml(state)}</span>
    ${details.length ? `<details><summary>Описание и ограничения</summary>
      ${f.description ? `<p>${escapeHtml(f.description)}</p>` : ""}
      ${(f.limitations || []).length ? `<ul class="warnings">${f.limitations.map((x) => `<li>${escapeHtml(x)}</li>`).join("")}</ul>` : ""}
    </details>` : ""}
  </li>`;
}

function sourceLine(x) {
  const logo = x.source === "mapillary" ? "Mapillary" : x.label;
  return `<p class="footer-note"><strong><a href="${escapeHtml(x.page_url)}" target="_blank" rel="noopener">${escapeHtml(logo)}</a></strong>
    · автор: ${escapeHtml(x.author)} · <a href="${escapeHtml(x.license_url)}" target="_blank" rel="noopener">${escapeHtml(x.license)}</a>
    <br>снято: ${x.captured_at ? new Date(x.captured_at).toLocaleDateString() : "дата неизвестна"}
    · точность координат: ${x.position_accuracy_m != null ? `±${Math.round(x.position_accuracy_m)} м` : "неизвестна"}${x.is_pano ? " · 360°-панорама (по данным источника)" : " · обычное фото"}</p>
    ${x.provider_labels.length ? `<details><summary>Распознавание ${escapeHtml(x.label)} (не проверено)</summary><p class="footer-note">${x.provider_labels.map(escapeHtml).join(", ")}</p></details>` : ""}
    ${x.routing_allowed ? "" : `<p class="muted footer-note">По условиям источника снимок не используется в маршрутах.</p>`}
    ${x.ai_allowed ? "" : `<p class="muted footer-note">${escapeHtml(x.terms_note)}</p>`}
    ${x.ai_error ? `<p class="muted footer-note">Последняя попытка анализа не удалась: ${escapeHtml(x.ai_error)}</p>` : ""}`;
}

export function photoBlock(p) {
  const a = p.analysis;
  const known = a ? a.findings.filter((f) => f.detection !== "unknown") : [];
  const unknown = a ? a.findings.filter((f) => f.detection === "unknown") : [];
  const x = p.external;
  const canAnalyze = p.can_manage && (!x || x.ai_allowed);
  return `<article class="photo-block" data-photo="${p.id}">
    ${p.url ? `<a href="${escapeHtml(x ? x.page_url : p.url)}" target="_blank" rel="noopener"><img src="${escapeHtml(p.url)}" alt="Фото: ${escapeHtml(p.element_label)}, загружено ${new Date(p.created_at).toLocaleDateString()}" loading="lazy"></a>`
      : `<p class="notice">Фото на модерации: изображение пока видно только автору и администратору.</p>`}
    ${p.pano && p.url ? `<p><button class="btn btn-primary" type="button" data-open-pano="${p.id}">Открыть панораму</button>
      <span class="muted footer-note">${escapeHtml(p.pano.method_label)}${p.pano.full ? ", 360°" : `, обзор ${Math.round(p.pano.haov)}°`}</span></p>` : ""}
    ${x ? sourceLine(x) : `<p class="muted footer-note">${escapeHtml(p.element_label)} · ${new Date(p.created_at).toLocaleString()} · ${MODERATION[p.moderation_status] || ""}</p>`}
    ${a ? `<p class="muted footer-note">Модель: ${escapeHtml(a.model || "—")} · анализ ${new Date(a.created_at).toLocaleString()}</p>
      <ul class="clean findings">${known.map(findingRow).join("") || "<li class='muted'>Уверенно определить по фото ничего не удалось.</li>"}</ul>
      ${unknown.length ? `<details><summary>Неизвестно (${unknown.length})</summary><ul class="clean findings">${unknown.map(findingRow).join("")}</ul></details>` : ""}
      ${(a.limitations || []).length ? `<details><summary>Ограничения анализа</summary><ul class="warnings">${a.limitations.map((x) => `<li>${escapeHtml(x)}</li>`).join("")}</ul></details>` : ""}`
      : `<p class="muted">AI-анализ этого фото не выполнялся.</p>`}
    ${p.can_manage ? `<div class="row">
      ${canAnalyze ? `<button class="btn" type="button" data-analyze="${p.id}">${a ? "Повторить анализ" : "Запустить AI-анализ"}</button>` : ""}
      <button class="btn btn-danger" type="button" data-delete-photo="${p.id}">${x ? "Скрыть снимок" : "Удалить фото"}</button></div>` : ""}
  </article>`;
}

export function bindPhotoActions(root, { onChange, toast }) {
  root.querySelectorAll("[data-analyze]").forEach((btn) => btn.addEventListener("click", async () => {
    if (!confirm("Передать это фото внешнему AI-сервису (Google Gemini)?\n\nЛица и номера автоматически не размываются: снимок уйдёт как есть. Нажимая «ОК», вы подтверждаете, что проверили его и на нём нет узнаваемых лиц, читаемых номеров и документов.")) return;
    btn.disabled = true; btn.textContent = "Анализируем…";
    try { await api.analyzePhoto(btn.dataset.analyze); toast("Анализ сохранён, ожидает проверки"); }
    catch (e) { toast(analysisError(e)); }
    onChange();
  }));
  root.querySelectorAll("[data-delete-photo]").forEach((btn) => btn.addEventListener("click", async () => {
    if (!confirm(btn.textContent.startsWith("Скрыть") ? "Скрыть этот снимок с карты?" : "Удалить фото и его непроверенный анализ? Это нельзя отменить.")) return;
    try { const r = await api.deletePhoto(btn.dataset.deletePhoto); toast(r.hidden ? "Снимок скрыт" : "Фото удалено"); } catch (e) { toast(e.message); }
    onChange();
  }));
}

function analysisError(e) {
  const reason = e.data?.detail?.reason;
  return reason ? `${e.message} Причина: ${reason}` : e.message;
}

/* ---------------- upload dialog ---------------- */
let state = { building: null, point: null };
let hooks;

export function initUpload(options) {
  hooks = options; // {config, toast, onDone, pickPoint, getCenter}
  $("#photo-element").innerHTML = (hooks.config.photo_elements || [])
    .map((x) => `<option value="${x.key}">${escapeHtml(x.label)}</option>`).join("");
  $("#photo-element").addEventListener("change", syncPointHint);
  $("#photo-close").addEventListener("click", () => { $("#photo-modal").hidden = true; });
  $("#photo-run").addEventListener("click", run);
  $("#photo-pick").addEventListener("click", () => {
    $("#photo-modal").hidden = true;
    hooks.pickPoint((lat, lng) => { setPoint(lat, lng); $("#photo-modal").hidden = false; });
  });
  $("#photo-center").addEventListener("click", () => { const c = hooks.getCenter(); setPoint(c.lat, c.lng); });
  $("#photo-myloc").addEventListener("click", () => navigator.geolocation?.getCurrentPosition(
    (pos) => setPoint(pos.coords.latitude, pos.coords.longitude), () => hooks.toast("Не удалось определить местоположение")));
  $("#photo-building").addEventListener("change", () => { state.building = $("#photo-building").value || null; });
}

export async function openUpload(buildingId) {
  if (!isAuthed()) { hooks.toast("Чтобы загрузить фото, войдите в аккаунт"); window.location.href = "/cabinet"; return; }
  state = { building: buildingId || null, point: null };
  const list = await api.buildings();
  $("#photo-building").innerHTML = `<option value="">— выберите объект —</option>` + list.map((b) =>
    `<option value="${b.id}" ${b.id === buildingId ? "selected" : ""}>${escapeHtml(b.name)}</option>`).join("");
  $("#photo-files").value = ""; $("#photo-consent").checked = false; $("#photo-result").innerHTML = "";
  $("#photo-point").textContent = "Точка не указана.";
  syncPointHint();
  $("#photo-modal").hidden = false;
  showAiStatus();
}

async function showAiStatus() {
  const el = $("#photo-ai-status");
  el.className = "notice"; el.textContent = "Проверяем доступность AI…";
  try {
    const s = await api.aiStatus();
    if (s.ai_available && s.inclusive_hub_maps?.gemini_configured) { el.className = "notice info"; el.textContent = "AI-анализ доступен."; }
    else { el.className = "notice bad"; el.textContent = "AI-анализ недоступен (сервис не запущен или Gemini не настроен). Фото можно загрузить, анализ запустить позже."; }
  } catch { el.className = "notice bad"; el.textContent = "Не удалось проверить доступность AI."; }
}

function setPoint(lat, lng) {
  state.point = { lat, lng };
  $("#photo-point").textContent = `Точка: ${lat.toFixed(5)}, ${lng.toFixed(5)}`;
}

function syncPointHint() {
  const item = (hooks.config.photo_elements || []).find((x) => x.key === $("#photo-element").value);
  $("#photo-point-hint").textContent = item?.on_path
    ? "Укажите точку на тротуаре или переходе: без неё подтверждённое препятствие не попадёт в маршруты."
    : "Точка съёмки (необязательно).";
}

async function run() {
  const files = [...$("#photo-files").files];
  const out = $("#photo-result");
  if (!state.building) return hooks.toast("Выберите объект (или добавьте новое место)");
  if (!files.length) return hooks.toast("Выберите фотографии");
  if (files.length > 5) return hooks.toast("Не более 5 фотографий за раз");
  const limit = hooks.config.max_photo_bytes || 10485760;
  if (files.some((f) => f.size > limit)) return hooks.toast(`Каждый файл — не больше ${Math.round(limit / 1048576)} МБ`);
  const analyse = $("#photo-consent").checked;
  const button = $("#photo-run"); button.disabled = true;
  out.innerHTML = `<p class="muted">Загружаем фото…</p>`;
  try {
    const fields = { element: $("#photo-element").value };
    if (state.point) Object.assign(fields, { latitude: state.point.lat, longitude: state.point.lng });
    const photos = await api.uploadPhotos(state.building, files, fields);
    const lines = [`Сохранено фото: ${photos.length}.`];
    let failed = false;
    if (analyse) {
      for (const [i, p] of photos.entries()) {
        out.innerHTML = `<p class="muted">AI анализирует фото ${i + 1} из ${photos.length}…</p>`;
        try { await api.analyzePhoto(p.id); lines.push(`Фото ${i + 1}: анализ сохранён, ожидает проверки.`); }
        catch (e) { failed = true; lines.push(`Фото ${i + 1}: ${analysisError(e)}`); }
      }
    } else lines.push("AI-анализ не запускался (нет согласия на передачу). Его можно запустить из карточки объекта.");
    out.innerHTML = `<div class="notice ${failed ? "bad" : "ok"}">${lines.map(escapeHtml).join("<br>")}</div>`;
    $("#photo-files").value = "";
    hooks.onDone(state.building);
  } catch (e) { out.innerHTML = `<p class="notice bad">${escapeHtml(e.message)}</p>`; }
  finally { button.disabled = false; }
}

export function currentUserIsAdmin() { return getUser()?.role === "admin"; }
