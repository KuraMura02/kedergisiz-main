import { api, escapeHtml, isAuthed, setToken, setUser, getUser } from "./api.js";

const $ = (s, r = document) => r.querySelector(s);
const STATUSES = ["accessible","partially_accessible","inaccessible","uncertain"];
const ST_LABEL = { accessible:"Доступно", partially_accessible:"Частично доступно", inaccessible:"Недоступно", uncertain:"Не проверено" };
const REPORT_STATUS = ["new","in_review","forwarded_to_organization","in_progress","resolved","rejected"];
const RS_LABEL = { new:"Новое", in_review:"На проверке", forwarded_to_organization:"Передано организации", in_progress:"Решается", resolved:"Решено", rejected:"Отклонено с объяснением" };
let tab = "buildings";

init();

function init() {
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
    if (tab === "buildings") body.innerHTML = await renderBuildings();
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
      ${a.photo_id ? `<img src="/api/photos/${a.photo_id}/file" alt="Фото" style="max-width:200px;margin-top:6px;border-radius:8px">` : ""}
      <div class="muted" style="margin:6px 0">${renderBarriers(a.result)}</div>
      ${a.review_status === "pending" ? `<div class="row"><button class="btn btn-primary" data-approve="${a.id}">Подтвердить</button><button class="btn btn-danger" data-reject="${a.id}">Отклонить</button></div>` : `<div class="muted">${escapeHtml(a.review_note || "")}</div>`}
    </li>`).join("")}</ul>`;
}

function renderBarriers(r) {
  const bars = (r?.detected_barriers || []).map((x) => escapeHtml(x.type)).join(", ");
  return bars || "—";
}

async function renderReports() {
  const list = await api.adminReports();
  if (!list.length) return `<h2>Обращения</h2><p class="muted">Нет обращений.</p>`;
  return `<h2>Обращения</h2><ul class="clean">${list.map((r) => `
    <li data-report="${r.id}"><strong>${escapeHtml(r.number)}</strong> · ${escapeHtml(r.category_label)} · <span class="chip">${escapeHtml(r.status_label)}</span>
      <div class="muted">${escapeHtml(r.description || "")}</div>
      ${r.photo_id ? `<img src="/api/photos/${r.photo_id}/file" alt="Фото обращения" style="max-width:200px;margin-top:6px;border-radius:8px">` : ""}
      <div class="row" style="margin-top:8px;align-items:center">
        <select data-rs>${REPORT_STATUS.map((s) => `<option value="${s}" ${s === r.status ? "selected" : ""}>${RS_LABEL[s]}</option>`).join("")}</select>
        <input type="text" placeholder="Примечание / объяснение (обязательно при отклонении)" data-rnote>
        <button class="btn" data-set-status="${r.id}">Применить</button>
      </div>
      ${r.resolution_note ? `<div class="muted">${escapeHtml(r.resolution_note)}</div>` : ""}
    </li>`).join("")}</ul>`;
}

async function renderObstacles() {
  const list = await api.adminObstacles();
  if (!list.length) return `<h2>Препятствия</h2><p class="muted">Нет препятствий.</p>`;
  return `<h2>Препятствия</h2><ul class="clean">${list.map((o) => `
    <li><strong>${escapeHtml(o.type)}</strong> · ${escapeHtml(o.severity)} ${o.blocks_wheelchair ? "· блокирует коляску" : ""} ${o.verified ? "· подтверждено" : "· не проверено"} ${o.is_demo ? "· тест" : ""}
      <div class="muted">${escapeHtml(o.description || "")}</div>
      <div class="row" style="margin-top:8px"><button class="btn" data-resolve="${o.id}">Решено</button><button class="btn btn-danger" data-delob="${o.id}">Удалить ошибочное</button></div>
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
  body.querySelectorAll("[data-approve]").forEach((btn) => btn.addEventListener("click", async () => { await api.adminReviewAi(btn.dataset.approve, { decision: "approved", note: "Подтверждено администратором" }); render(); }));
  body.querySelectorAll("[data-reject]").forEach((btn) => btn.addEventListener("click", async () => { await api.adminReviewAi(btn.dataset.reject, { decision: "rejected", note: "Отклонено администратором" }); render(); }));
  body.querySelectorAll("[data-set-status]").forEach((btn) => btn.addEventListener("click", async () => {
    const li = btn.closest("li"); const status = li.querySelector("[data-rs]").value; const note = li.querySelector("[data-rnote]").value || null;
    try { await api.adminReportStatus(btn.dataset.setStatus, { status, note }); render(); } catch (e) { alert(e.message); }
  }));
  body.querySelectorAll("[data-resolve]").forEach((btn) => btn.addEventListener("click", async () => { await api.adminResolveObstacle(btn.dataset.resolve); render(); }));
  body.querySelectorAll("[data-delob]").forEach((btn) => btn.addEventListener("click", async () => { await api.adminDeleteObstacle(btn.dataset.delob); render(); }));
}
