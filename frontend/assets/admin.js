import { api, escapeHtml, isAuthed, setToken, setUser, getUser } from "./api.js";
import { bindPanoramaButtons, viewMeta } from "./viewer.js";

const $ = (s, r = document) => r.querySelector(s);
const STATUSES = ["accessible","partially_accessible","inaccessible","uncertain"];
const ST_LABEL = { accessible:"Доступно", partially_accessible:"Частично доступно", inaccessible:"Недоступно", uncertain:"Не проверено" };
const REPORT_STATUS = ["new","in_review","forwarded_to_organization","in_progress","resolved","rejected"];
const RS_LABEL = { new:"Новое", in_review:"На проверке", forwarded_to_organization:"Передано организации", in_progress:"Решается", resolved:"Решено", rejected:"Отклонено с объяснением" };
let tab = "buildings";
let config = {};
let photoUrls = new Map(); // photo id -> signed URL for the administrator

init();

function init() {
  bindPanoramaButtons((message) => alert(message));
  $("#admin-login").addEventListener("submit", doLogin);
  document.querySelectorAll("[data-tab]").forEach((b) => b.addEventListener("click", () => { tab = b.dataset.tab; syncTabs(); render(); }));
  if (isAuthed() && getUser()?.role === "admin") showAdmin();
}

async function doLogin(ev) {
  ev.preventDefault();
  try {
    const r = await api.login({ email: $("#a-email").value, password: $("#a-pass").value });
    setToken(r.access_token); setUser(r.user);
    if (r.user.role !== "admin") { $("#a-msg").textContent = "Нужна роль admin."; setToken(null); setUser(null); return; }
    showAdmin();
  } catch (e) { $("#a-msg").textContent = e.message; }
}

function showAdmin() { $("#admin-auth").hidden = true; $("#admin-area").hidden = false; $("#auth-area").innerHTML = `<button class="btn" id="a-logout">Выйти</button>`; $("#a-logout").addEventListener("click", () => { setToken(null); setUser(null); location.reload(); }); render(); }
function syncTabs() { document.querySelectorAll("[data-tab]").forEach((b) => b.classList.toggle("active", b.dataset.tab === tab)); }

async function render() {
  const body = $("#tab-body"); body.innerHTML = `<p class="muted">Загрузка…</p>`;
  try {
    config = await api.config();
    photoUrls = new Map((await api.adminPhotos()).map((p) => [p.id, p.url]));
    if (tab === "buildings") body.innerHTML = await renderBuildings();
    else if (tab === "photos") body.innerHTML = await renderPhotos();
    else if (tab === "ai") body.innerHTML = await renderAI();
    else if (tab === "reports") body.innerHTML = await renderReports();
    else if (tab === "obstacles") body.innerHTML = await renderObstacles();
    else if (tab === "stats") body.innerHTML = await renderStats();
    else if (tab === "changes") body.innerHTML = await renderChanges();
    bindTabActions();
  } catch (e) { body.innerHTML = `<p class="notice bad">${escapeHtml(e.message)}</p>`; }
}

async function renderBuildings() {
  const list = await api.adminBuildings();
  return `<h2>Объекты</h2><div style="overflow-x:auto"><table>
    <thead><tr><th>Название</th><th>Статус</th><th>Проверено</th><th>Тест</th><th>Действия</th></tr></thead><tbody>
    ${list.map((b) => `<tr data-id="${b.id}">
      <td>${escapeHtml(b.name)}<div class="muted">${escapeHtml(b.address || "")}</div></td>
      <td><select data-field="accessibility_status">${STATUSES.map((s) => `<option value="${s}" ${s === b.accessibility_status ? "selected" : ""}>${ST_LABEL[s]}</option>`).join("")}</select></td>
      <td><input type="checkbox" data-field="verified" ${b.verified ? "checked" : ""} aria-label="Проверено"></td>
      <td>${b.is_demo ? "тест" : ""}</td>
      <td><button class="btn" data-save-building="${b.id}">Сохранить</button> <button class="btn btn-danger" data-del-building="${b.id}">Удалить</button></td>
    </tr>`).join("")}</tbody></table></div>`;
}

async function renderAI() {
  const list = await api.adminAiAnalyses();
  if (!list.length) return `<h2>AI-отчёты</h2><p class="muted">Нет AI-отчётов.</p>`;
  return `<h2>AI-отчёты (человеческая проверка)</h2><ul class="clean">${list.map((a) => `
    <li><strong>${ST_LABEL[a.accessibility_status] || a.accessibility_status}</strong> · уверенность ${(a.confidence ?? 0).toFixed(2)} · <span class="chip">${a.review_status}</span>
      ${a.applied_to_building ? " · применено к зданию" : ""}
      <div class="muted footer-note">${new Date(a.created_at).toLocaleString()} · AI не подтверждён автоматически</div>
      ${photoUrls.get(a.photo_id) ? `<img src="${escapeHtml(photoUrls.get(a.photo_id))}" alt="Фото" style="max-width:200px;margin-top:6px;border-radius:8px">` : ""}
      <div class="muted" style="margin:6px 0">${renderBarriers(a.result)}</div>
      ${a.review_status === "pending" ? `<div class="row"><button class="btn btn-primary" data-approve="${a.id}">Подтвердить</button><button class="btn btn-danger" data-reject="${a.id}">Отклонить</button></div>` : `<div class="muted">${escapeHtml(a.review_note || "")}</div>`}
    </li>`).join("")}</ul>`;
}

function renderBarriers(r) {
  const bars = (r?.detected_barriers || []).map((x) => escapeHtml(x.type)).join(", ");
  return bars || "—";
}

async function externalForReview() {
  // pictures from open sources that have AI findings waiting for a person
  const waiting = await api.adminFindings("pending");
  const ids = [...new Set(waiting.filter((f) => f.external && f.detection === "detected").map((f) => f.photo_id))].slice(0, 30);
  return Promise.all(ids.map(async (id) => ({ ...(await api.imageryPhoto(id)), building_name: null })));
}

async function renderPhotos() {
  const photos = [...await api.adminPhotos(), ...await externalForReview()];
  if (!photos.length) return `<h2>Фото и AI-выводы</h2><p class="muted">Фотографий пока нет.</p>`;
  const MOD = { pending: "ожидает модерации", approved: "одобрено", rejected: "отклонено" };
  const waiting = (p) => p.moderation_status === "pending" || (p.analysis?.findings || []).some((f) => f.review_status === "pending" && f.detection !== "unknown");
  photos.sort((a, b) => Number(waiting(b)) - Number(waiting(a)));
  return `<h2>Фото и AI-выводы</h2><p class="muted">Сравните каждый вывод с фото. Только подтверждённые выводы становятся проверенными данными и учитываются в маршрутах.</p>
  <ul class="clean">${photos.map((p) => `<li>
    <strong>${escapeHtml(p.external ? (p.external.street_name || "вне улиц карты") : (p.building_name || "без объекта"))}</strong> · ${escapeHtml(p.element_label)} · <span class="chip">${MOD[p.moderation_status] || "из открытого источника"}</span>
    ${p.external ? `<div class="footer-note"><a href="${escapeHtml(p.external.page_url)}" target="_blank" rel="noopener">${escapeHtml(p.external.label)}</a> · ${escapeHtml(p.external.author)} · ${escapeHtml(p.external.license)} · координаты — место камеры${p.external.routing_allowed ? "" : " · в маршрутах не используется"}</div>` : ""}
    <div>${p.url ? `<a href="${escapeHtml(p.url)}" target="_blank" rel="noopener"><img src="${escapeHtml(p.url)}" alt="Фото: ${escapeHtml(p.element_label)}" style="max-width:320px;margin-top:6px;border-radius:8px"></a>` : ""}</div>
    ${p.pano ? `<div class="notice info footer-note">${escapeHtml(viewMeta(p))}${p.latitude != null ? `<br>Точка съёмки: <a href="https://www.openstreetmap.org/?mlat=${Number(p.latitude)}&mlon=${Number(p.longitude)}#map=19/${Number(p.latitude)}/${Number(p.longitude)}" target="_blank" rel="noopener">${Number(p.latitude).toFixed(6)}, ${Number(p.longitude).toFixed(6)}</a>` : ""}
      ${p.external ? "" : "<br>Одобряя, вы подтверждаете, что панорама снята в этой точке и в кадре нет лиц и номеров крупным планом."}
      ${p.url ? `<br><button class="btn" type="button" data-open-pano="${p.id}">Открыть панораму</button>` : ""}</div>` : ""}
    <div class="row" style="margin:8px 0">
      ${!p.external && p.moderation_status !== "approved" ? `<button class="btn btn-primary" data-mod="approved" data-photo-id="${p.id}">Одобрить фото</button>` : ""}
      ${p.moderation_status !== "rejected" ? `<button class="btn" data-mod="rejected" data-photo-id="${p.id}">Отклонить фото</button>` : ""}
      <button class="btn btn-danger" data-photo-delete="${p.id}">${p.external ? "Скрыть" : "Удалить"}</button>
    </div>
    ${p.analysis ? `<div class="muted footer-note">Модель ${escapeHtml(p.analysis.model || "—")} · ${new Date(p.analysis.created_at).toLocaleString()}</div>
      ${p.analysis.findings.filter((f) => f.detection !== "unknown" || f.review_status !== "pending").map((f) => reviewRow(f, p)).join("") || `<p class="muted">Нет выводов для проверки.</p>`}`
      : `<p class="muted">AI-анализ не выполнялся.</p>`}
  </li>`).join("")}</ul>`;
}

function reviewRow(f, p) {
  const head = `<div><strong>${escapeHtml(f.label)}</strong>: AI — ${escapeHtml(f.detection_label)} (${Math.round(f.confidence * 100)}%)
    <div class="muted footer-note">${escapeHtml(f.description || "")}</div></div>`;
  if (f.review_status !== "pending") {
    return `<div class="review">${head}<div>${f.review_status === "confirmed" ? `Подтверждено: ${f.confirmed_value === "present" ? "есть" : "нет"}` : "Отклонено"}</div></div>`;
  }
  const onPath = !p.external && ["sidewalk", "crossing"].includes(p.element);
  const types = (config.obstacle_types || []).map((x) => `<option value="${x.type}">${escapeHtml(x.label)}</option>`).join("");
  const label = escapeHtml(f.label);
  const panoramic = Boolean(f.view || p.pano); // the camera point is not where the thing stands
  return `<form class="review" data-finding="${f.id}">${head}
    ${panoramic ? `<p class="muted footer-note">Панорама: ${f.view ? `известно только направление (поворот ${Math.round(f.view.yaw)}° от центра снимка)` : "направление и место не определены"}. Для метки на пути укажите координаты самого препятствия.</p>` : ""}
    <div class="row">
      <label>На фото на самом деле <select name="value"><option value="">— выберите —</option><option value="present">есть</option><option value="absent">нет</option></select></label>
      <label class="check"><input type="checkbox" name="on_path" ${onPath ? "checked" : ""}> это на пути (метка на карте)</label>
    </div>
    <div class="row">
      <select name="obstacle_type" aria-label="Тип метки: ${label}"><option value="">тип метки по признаку</option>${types}</select>
      <input name="latitude" type="number" step="any" placeholder="широта" aria-label="Широта: ${label}" value="${panoramic ? "" : p.latitude ?? ""}">
      <input name="longitude" type="number" step="any" placeholder="долгота" aria-label="Долгота: ${label}" value="${panoramic ? "" : p.longitude ?? ""}">
    </div>
    <div class="row">
      <select name="entrance_status" aria-label="Статус входа: ${label}"><option value="">статус входа не менять</option>${STATUSES.map((s) => `<option value="${s}">вход: ${ST_LABEL[s]}</option>`).join("")}</select>
      <button class="btn btn-primary" type="submit">Подтвердить</button>
      <button class="btn" type="button" data-finding-reject="${f.id}">AI ошибся</button>
    </div>
  </form>`;
}

async function reviewFinding(id, body) {
  try {
    const r = await api.adminReviewFinding(id, body);
    if (r.affects_routing === false) alert("Метка создана, но рядом (20 м) нет дороги или тропы из карты: на маршруты она не повлияет.");
    else if (r.affects_routing) alert("Метка создана и учитывается в маршрутах.");
    render();
  } catch (e) { alert(e.message); }
}

async function renderReports() {
  const list = await api.adminReports();
  if (!list.length) return `<h2>Обращения</h2><p class="muted">Нет обращений.</p>`;
  return `<h2>Обращения</h2><ul class="clean">${list.map((r) => `
    <li data-report="${r.id}"><strong>${escapeHtml(r.number)}</strong> · ${escapeHtml(r.category_label)} · <span class="chip">${escapeHtml(r.status_label)}</span>
      <div class="muted">${escapeHtml(r.description || "")}</div>
      ${photoUrls.get(r.photo_id) ? `<img src="${escapeHtml(photoUrls.get(r.photo_id))}" alt="Фото обращения" style="max-width:200px;margin-top:6px;border-radius:8px">` : ""}
      <div class="row" style="margin-top:8px;align-items:center">
        <select data-rs>${REPORT_STATUS.map((s) => `<option value="${s}" ${s === r.status ? "selected" : ""}>${RS_LABEL[s]}</option>`).join("")}</select>
        <input type="text" placeholder="Примечание / объяснение (обязательно при отклонении)" data-rnote>
        <button class="btn" data-set-status="${r.id}">Применить</button>
        <button class="btn" data-mkob="${r.id}">Подтвердить как препятствие на карте</button>
      </div>
      ${r.resolution_note ? `<div class="muted">${escapeHtml(r.resolution_note)}</div>` : ""}
    </li>`).join("")}</ul>`;
}

async function renderObstacles() {
  const list = await api.adminObstacles();
  if (!list.length) return `<h2>Препятствия</h2><p class="muted">Нет препятствий.</p>`;
  return `<h2>Препятствия</h2><ul class="clean">${list.map((o) => `
    <li><strong>${escapeHtml(o.label)}</strong> · ${escapeHtml(o.severity)} ${o.blocks_wheelchair ? "· блокирует коляску" : ""} ${o.verified ? "· подтверждено" : "· не проверено"} ${o.is_demo ? "· тест" : ""}
      <div class="muted">${escapeHtml(o.description || "")}</div>
      <div class="muted footer-note">${o.latitude.toFixed(5)}, ${o.longitude.toFixed(5)} · голоса: есть ${o.confirm_count}, нет ${o.gone_count}</div>
      <div class="row" style="margin-top:8px">${!o.verified && !o.is_demo ? `<button class="btn btn-primary" data-verify="${o.id}">Проверено</button>` : ""}<button class="btn" data-resolve="${o.id}">Решено</button><button class="btn btn-danger" data-delob="${o.id}">Удалить ошибочное</button></div>
    </li>`).join("")}</ul>`;
}

async function renderStats() {
  const s = await api.adminBarrierStats();
  const table = (title, obj) => `<h3>${title}</h3><table><tbody>${Object.entries(obj || {}).map(([k, v]) => `<tr><td>${escapeHtml(k)}</td><td>${v}</td></tr>`).join("") || "<tr><td colspan=2>—</td></tr>"}</tbody></table>`;
  return `<h2>Статистика барьеров</h2><p class="muted">${escapeHtml(s.note || "")}</p>
    ${table("Препятствия по типам", s.obstacles_by_type)}${table("Барьеры по AI", s.ai_barriers_by_type)}
    ${table("Обращения по категориям", s.reports_by_category)}${table("Здания по доступности", s.buildings_by_accessibility)}`;
}

async function renderChanges() {
  const list = await api.adminChanges();
  if (!list.length) return `<h2>Изменения доступности</h2><p class="muted">Нет изменений.</p>`;
  return `<h2>Изменения доступности</h2><table><thead><tr><th>Когда</th><th>Поле</th><th>Было</th><th>Стало</th><th>Источник</th></tr></thead><tbody>
    ${list.map((c) => `<tr><td>${new Date(c.created_at).toLocaleString()}</td><td>${escapeHtml(c.field)}</td><td>${escapeHtml(c.old_value ?? "—")}</td><td>${escapeHtml(c.new_value ?? "—")}</td><td>${escapeHtml(c.source)}</td></tr>`).join("")}</tbody></table>`;
}

function bindTabActions() {
  const body = $("#tab-body");
  body.querySelectorAll("[data-save-building]").forEach((btn) => btn.addEventListener("click", async () => {
    const row = btn.closest("tr"); const id = btn.dataset.saveBuilding;
    const status = row.querySelector('[data-field="accessibility_status"]').value;
    const verified = row.querySelector('[data-field="verified"]').checked;
    await api.adminUpdateBuilding(id, { accessibility_status: status, verified }); render();
  }));
  body.querySelectorAll("[data-del-building]").forEach((btn) => btn.addEventListener("click", async () => {
    if (confirm("Удалить объект со всеми связанными данными?")) { await api.adminDeleteBuilding(btn.dataset.delBuilding); render(); }
  }));
  body.querySelectorAll("form[data-finding]").forEach((form) => form.addEventListener("submit", (ev) => {
    ev.preventDefault();
    const v = (name) => form.elements[name].value;
    if (!v("value")) { alert("Укажите, что вы видите на фото: есть или нет."); return; }
    reviewFinding(form.dataset.finding, {
      decision: "confirm", value: v("value"), on_path: form.elements.on_path.checked,
      obstacle_type: v("obstacle_type") || null, entrance_status: v("entrance_status") || null,
      latitude: v("latitude") ? Number(v("latitude")) : null, longitude: v("longitude") ? Number(v("longitude")) : null,
    });
  }));
  body.querySelectorAll("[data-finding-reject]").forEach((btn) => btn.addEventListener("click", () => reviewFinding(btn.dataset.findingReject, { decision: "reject" })));
  body.querySelectorAll("[data-mod]").forEach((btn) => btn.addEventListener("click", async () => { try { await api.adminModeratePhoto(btn.dataset.photoId, { decision: btn.dataset.mod }); render(); } catch (e) { alert(e.message); } }));
  body.querySelectorAll("[data-photo-delete]").forEach((btn) => btn.addEventListener("click", async () => { if (confirm("Удалить фото (снимок из открытого источника будет скрыт)?")) { await api.deletePhoto(btn.dataset.photoDelete); render(); } }));
  body.querySelectorAll("[data-approve]").forEach((btn) => btn.addEventListener("click", async () => { await api.adminReviewAi(btn.dataset.approve, { decision: "approved", note: "Подтверждено администратором" }); render(); }));
  body.querySelectorAll("[data-reject]").forEach((btn) => btn.addEventListener("click", async () => { await api.adminReviewAi(btn.dataset.reject, { decision: "rejected", note: "Отклонено администратором" }); render(); }));
  body.querySelectorAll("[data-set-status]").forEach((btn) => btn.addEventListener("click", async () => {
    const li = btn.closest("li"); const status = li.querySelector("[data-rs]").value; const note = li.querySelector("[data-rnote]").value || null;
    try { await api.adminReportStatus(btn.dataset.setStatus, { status, note }); render(); } catch (e) { alert(e.message); }
  }));
  body.querySelectorAll("[data-verify]").forEach((btn) => btn.addEventListener("click", async () => { try { await api.adminVerifyObstacle(btn.dataset.verify); render(); } catch (e) { alert(e.message); } }));
  body.querySelectorAll("[data-mkob]").forEach((btn) => btn.addEventListener("click", async () => { try { await api.adminReportObstacle(btn.dataset.mkob); alert("Метка создана и учитывается в маршрутах."); } catch (e) { alert(e.message); } }));
  body.querySelectorAll("[data-resolve]").forEach((btn) => btn.addEventListener("click", async () => { await api.adminResolveObstacle(btn.dataset.resolve); render(); }));
  body.querySelectorAll("[data-delob]").forEach((btn) => btn.addEventListener("click", async () => { await api.adminDeleteObstacle(btn.dataset.delob); render(); }));
}
