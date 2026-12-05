import { api, escapeHtml, isAuthed, getUser, setToken, setUser } from "./api.js";

const $ = (s, r = document) => r.querySelector(s);
const CATS = ["no_ramp","broken_ramp","high_kerb","inaccessible_crossing","broken_elevator","blocked_entrance","missing_handrail","inaccessible_sidewalk","other"];
const LABELS = { no_ramp:"Нет пандуса", broken_ramp:"Сломан пандус", high_kerb:"Высокий бордюр", inaccessible_crossing:"Недоступный пешеходный переход", broken_elevator:"Сломанный лифт", blocked_entrance:"Заблокирован вход", missing_handrail:"Отсутствует поручень", inaccessible_sidewalk:"Недоступный тротуар", other:"Другое" };

init();

function init() {
  $("#login-form").addEventListener("submit", doLogin);
  $("#register-form").addEventListener("submit", doRegister);
  $("#logout").addEventListener("click", () => { setToken(null); setUser(null); location.reload(); });
  $("#profile-form").addEventListener("submit", saveProfile);
  $("#change-form").addEventListener("submit", submitChange);
  $("#ch-category").innerHTML = CATS.map((c) => `<option value="${c}">${LABELS[c]}</option>`).join("");
  updateAuthUI(); if (isAuthed()) loadProfile();
}

async function doLogin(ev) {
  ev.preventDefault();
  try {
    const r = await api.login({ email: $("#login-email").value, password: $("#login-pass").value });
    setToken(r.access_token); setUser(r.user); $("#login-msg").textContent = ""; location.reload();
  } catch (e) { $("#login-msg").textContent = e.message; }
}

async function doRegister(ev) {
  ev.preventDefault();
  try {
    const r = await api.register({ email: $("#reg-email").value, full_name: $("#reg-name").value, phone: $("#reg-phone").value || null, password: $("#reg-pass").value });
    setToken(r.access_token); setUser(r.user); $("#reg-msg").textContent = ""; location.reload();
  } catch (e) { $("#reg-msg").textContent = e.message; }
}

async function saveProfile(ev) {
  ev.preventDefault();
  try { const u = await api.updateMe({ full_name: $("#pf-name").value, phone: $("#pf-phone").value || null }); setUser(u); $("#pf-msg").textContent = "Сохранено"; }
  catch (e) { $("#pf-msg").textContent = e.message; }
}

async function submitChange(ev) {
  ev.preventDefault();
  try {
    await api.createReport({ building_id: $("#ch-building").value || null, category: $("#ch-category").value, description: $("#ch-desc").value || "Сообщение об изменении доступности" });
    $("#ch-msg").textContent = "Отправлено на проверку"; $("#ch-desc").value = ""; loadReports();
  } catch (e) { $("#ch-msg").textContent = e.message; }
}

function updateAuthUI() {
  const u = getUser();
  $("#auth-panel").hidden = isAuthed();
  $("#profile-area").hidden = !isAuthed();
  $("#auth-area").innerHTML = isAuthed() ? `<span class="muted">${escapeHtml(u?.email || "")}</span>` : "";
}

async function loadProfile() {
  try {
    const me = await api.me(); setUser(me);
    $("#pf-name").value = me.full_name || ""; $("#pf-phone").value = me.phone || ""; $("#pf-email").textContent = me.email;
  } catch { /* re-login */ }
  await populateBuildings();
  await Promise.all([loadSaved(), loadRoutes(), loadReports(), loadPhotos()]);
}

async function populateBuildings() {
  try { const list = await api.buildings(); $("#ch-building").innerHTML = `<option value="">—</option>` + list.map((b) => `<option value="${b.id}">${escapeHtml(b.name)}</option>`).join(""); } catch { /* */ }
}

async function loadSaved() {
  try {
    const items = await api.saved();
    $("#saved-list").innerHTML = items.length ? `<ul class="clean">${items.map((s) => `
      <li><div class="row" style="justify-content:space-between;align-items:center">
        <span>${escapeHtml(s.name || "Объект")}${s.building_id ? ` <a href="/#${s.building_id}">открыть</a>` : ""}</span>
        <button class="btn" data-unsave="${s.id}">Убрать</button></div></li>`).join("")}</ul>` : `<p class="muted">Пока пусто.</p>`;
    $("#saved-list").querySelectorAll("[data-unsave]").forEach((b) => b.addEventListener("click", async () => { await api.unsave(b.dataset.unsave); loadSaved(); }));
  } catch (e) { $("#saved-list").innerHTML = `<p class="muted">${escapeHtml(e.message)}</p>`; }
}

async function loadRoutes() {
  try {
    const items = await api.routeHistory();
    $("#routes-list").innerHTML = items.length ? `<ul class="clean">${items.map((r) => `
      <li><strong>${escapeHtml(r.destination_name || "Маршрут")}</strong>
        <div class="muted">${Math.round(r.distance_m)} м · ${{ ok: "известных препятствий нет", has_barriers: "есть препятствия", external: "без учёта коляски", unavailable: "не построен" }[r.status] || "—"} · ${r.fully_verified ? "проверен" : "не проверен полностью"}</div>
        <div class="muted footer-note">${new Date(r.created_at).toLocaleString()}</div></li>`).join("")}</ul>` : `<p class="muted">Пока пусто.</p>`;
  } catch (e) { $("#routes-list").innerHTML = `<p class="muted">${escapeHtml(e.message)}</p>`; }
}

async function loadReports() {
  try {
    const items = await api.myReports();
    $("#reports-list").innerHTML = items.length ? `<ul class="clean">${items.map((r) => `
      <li><strong>${escapeHtml(r.number)}</strong> · ${escapeHtml(r.category_label)}<br>
        <span class="chip">${escapeHtml(r.status_label)}</span>
        ${r.resolution_note ? `<div class="muted">${escapeHtml(r.resolution_note)}</div>` : ""}
        <div class="muted footer-note">${new Date(r.created_at).toLocaleString()}</div></li>`).join("")}</ul>` : `<p class="muted">Пока пусто.</p>`;
  } catch (e) { $("#reports-list").innerHTML = `<p class="muted">${escapeHtml(e.message)}</p>`; }
}

async function loadPhotos() {
  try {
    const items = await api.myPhotos();
    $("#photos-list").innerHTML = items.length ? `<div class="photos">${items.map((p) => `<a href="${escapeHtml(p.url)}" target="_blank" rel="noopener"><img src="${escapeHtml(p.url)}" alt="${escapeHtml(p.caption || "Фото")}" loading="lazy"></a>`).join("")}</div>` : `<p class="muted">Пока пусто.</p>`;
  } catch (e) { $("#photos-list").innerHTML = `<p class="muted">${escapeHtml(e.message)}</p>`; }
}
