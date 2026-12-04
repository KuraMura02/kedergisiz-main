/* KEDERGІSІZ AI — main map application. No fake buttons: everything wired. */
import { api, escapeHtml, isAuthed, getUser, setToken, setUser, getToken } from "./api.js";
import { t, setLang, getLang } from "./i18n.js";

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

let map, layerBuildings, layerObstacles, layerRoute, layerEnt, config;
let allBuildings = [];
let pickMode = null; // 'origin' | 'dest' | null
let routeOrigin = null;
let routeDest = null;
let selectedBuilding = null;

const STATUS_COLOR = { accessible: "ok", partially_accessible: "warn", inaccessible: "bad", uncertain: "unknown" };

// ---------------- boot ----------------
init();

async function init() {
  renderChrome();
  await loadConfig();
  initMap();
  await refreshBuildings();
  bindUI();
  updateAuthUI();
}

function renderChrome() {
  $("#app-name").textContent = t("appName");
  $("#tagline").textContent = t("tagline");
  $("#search").placeholder = t("searchPlaceholder");
  $("#btn-search").textContent = t("search");
  $("#btn-route").textContent = t("buildRoute");
  $("#btn-ai").textContent = t("checkEntranceAI");
  $("#btn-reports").textContent = t("reports");
  $("#lang-ru").setAttribute("aria-pressed", getLang() === "ru");
  renderLegend();
}

async function loadConfig() {
  try { config = await api.config(); } catch { config = { center: [45.8801, 63.8717], zoom: 13 }; }
  const demoNote = $("#demo-note");
  if (demoNote && config.demo_data_note) demoNote.textContent = config.demo_data_note;
}

// ---------------- map ----------------
function initMap() {
  const center = config.center || [45.8801, 63.8717];
  const zoom = config.zoom || 13;
  // OSM by default (no key); Google optional via config — OSM tiles used regardless for robustness.
  const tileUrl = config.osm_tile_url || "https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png";
  map = L.map("map", { zoomControl: true, attributionControl: true }).setView(center, zoom);
  L.tileLayer(tileUrl, {
    maxZoom: 19,
    attribution: config.osm_attribution || "&copy; OpenStreetMap contributors",
  }).addTo(map);
  layerBuildings = L.layerGroup().addTo(map);
  layerObstacles = L.layerGroup().addTo(map);
  layerEnt = L.layerGroup().addTo(map);
  layerRoute = L.layerGroup().addTo(map);

  map.on("click", (e) => {
    if (pickMode === "origin") { setOrigin(e.latlng.lat, e.latlng.lng, "Точка на карте"); setPickMode(null); }
    else if (pickMode === "dest") { setDest(e.latlng.lat, e.latlng.lng, "Точка на карте"); setPickMode(null); }
  });
}

function renderLegend() {
  const el = $("#legend-body");
  if (!el) return;
  el.innerHTML = `
    <ul>
      <li><span class="swatch ok"></span> ${t("accessible")}</li>
      <li><span class="swatch warn"></span> ${t("partially_accessible")}</li>
      <li><span class="swatch bad"></span> ${t("inaccessible")}</li>
      <li><span class="swatch unknown"></span> ${t("uncertain")}</li>
      <li><span class="swatch obstacle"></span> ${t("obstacle")}</li>
      <li><span class="swatch crossing"></span> ${t("crossingBad")}</li>
      <li><span class="swatch crossing"></span> ${t("crossingGood")}</li>
      <li><span class="swatch entrance"></span> ${t("altEntrance")}</li>
    </ul>
    <p class="muted footer-note">${t("notVerifiedNote")} ${t("demoNote")}</p>`;
}

function markerHtml(status, extra = "", unverified = false) {
  const cls = STATUS_COLOR[status] === "ok" ? "accessible" : STATUS_COLOR[status] === "warn" ? "partially_accessible"
    : STATUS_COLOR[status] === "bad" ? "inaccessible" : "uncertain";
  return `<div class="marker ${cls} ${extra} ${unverified ? "unverified" : ""}" role="img" aria-label="${escapeHtml(t(status))}"></div>`;
}

async function refreshBuildings() {
  const status = $("#filter-status")?.value || "";
  const q = $("#search")?.value.trim() || "";
  try {
    allBuildings = await api.buildings({ status, q });
  } catch { allBuildings = []; }
  renderBuildingMarkers();
  renderResults();
}

function renderBuildingMarkers() {
  layerBuildings.clearLayers();
  for (const b of allBuildings) {
    const icon = L.divIcon({ className: "", html: markerHtml(b.accessibility_status, "", !b.verified), iconSize: [22, 22], iconAnchor: [11, 20] });
    const m = L.marker([b.latitude, b.longitude], { icon, title: b.name, alt: `${b.name} — ${t(b.accessibility_status)}` });
    m.on("click", () => openBuilding(b.id));
    m.bindPopup(`<strong>${escapeHtml(b.name)}</strong><br>${escapeHtml(t(b.accessibility_status))}${b.is_demo ? `<br><em>${t("demo")}</em>` : ""}`);
    layerBuildings.addLayer(m);
  }
  renderObstacles();
}

async function renderObstacles() {
  try {
    const obs = await api.obstacles();
    layerObstacles.clearLayers(); layerEnt.clearLayers();
    for (const o of obs) {
      const isCrossing = o.type.includes("crossing") || o.type.includes("kerb");
      const good = o.type === "kerb_lowered_crossing" || (!o.blocks_wheelchair && isCrossing);
      const cls = isCrossing ? `crossing ${good ? "good" : ""}` : "obstacle";
      const icon = L.divIcon({ className: "", html: `<div class="marker ${cls} ${o.verified ? "" : "unverified"}"></div>`, iconSize: [16, 16], iconAnchor: [8, 8] });
      const label = `${o.type}${o.description ? " — " + o.description : ""}`;
      L.marker([o.latitude, o.longitude], { icon, title: label }).bindPopup(escapeHtml(label)).addTo(layerObstacles);
    }
    // alternative entrances from loaded buildings
    for (const b of allBuildings) { /* entrances loaded per card */ }
  } catch { /* obstacles optional */ }
}

function renderResults() {
  const list = $("#results");
  if (!list) return;
  if (!allBuildings.length) { list.innerHTML = `<p class="muted">${t("noResults")}</p>`; return; }
  list.innerHTML = allBuildings.map((b) => `
    <button class="btn btn-block" style="justify-content:flex-start;text-align:left;margin-bottom:8px;height:auto;padding:12px" data-open="${b.id}">
      <span style="display:flex;flex-direction:column;gap:4px;align-items:flex-start">
        <strong>${escapeHtml(b.name)}</strong>
        <span class="muted" style="font-size:13px">${escapeHtml(b.address || "")}</span>
        <span class="chip ${b.accessibility_status}">${escapeHtml(t(b.accessibility_status))}</span>
        ${!b.verified ? `<span class="chip unverified">${t("unverified")}</span>` : ""}
        ${b.is_demo ? `<span class="chip demo">${t("demo")}</span>` : ""}
      </span>
    </button>`).join("");
  $$("[data-open]", list).forEach((btn) => btn.addEventListener("click", () => openBuilding(btn.dataset.open)));
}

// ---------------- building card ----------------
async function openBuilding(id) {
  selectedBuilding = id;
  const panel = $("#card");
  panel.hidden = false;
  panel.innerHTML = `<p class="muted">${t("loading")}</p>`;
  let b;
  try { b = await api.building(id); } catch (e) { panel.innerHTML = `<p class="notice bad">${escapeHtml(e.message)}</p>`; return; }

  const photos = (b.photos || []).map((p) => `<img src="${p.url}" alt="${escapeHtml(p.caption || "Фото входа")}" loading="lazy">`).join("");
  const barriers = (b.barriers || []).map((x) => `
    <li class="barrier ${escapeHtml(x.severity || "")}">
      <strong>${escapeHtml(x.type)}</strong>${x.description ? " — " + escapeHtml(x.description) : ""}
      <div class="muted">${x.kind === "ai" ? "AI" : escapeHtml(x.source || "")} · ${x.verified ? "подтверждено" : t("unverified")}${x.is_demo ? " · " + t("demo") : ""}</div>
    </li>`).join("");
  const entrances = (b.entrances || []).map((e) => `
    <div class="entrance">
      <div class="kind">${e.kind === "main" ? t("mainEntrance") : e.kind === "alternative" ? t("alternativeEntrance") : e.kind}</div>
      <strong>${escapeHtml(e.name)}</strong>
      <div><span class="chip ${e.accessibility_status}">${t(e.accessibility_status)}</span> ${!e.verified ? `<span class="chip unverified">${t("unverified")}</span>` : ""}</div>
      ${e.instructions ? `<p class="muted" style="margin:6px 0 0">${escapeHtml(e.instructions)}</p>` : ""}
      ${e.requires_call ? `<p class="muted" style="margin:4px 0 0">⚠ ${t("requiresCall")}</p>` : ""}
      ${e.requires_assistance ? `<p class="muted" style="margin:4px 0 0">⚠ ${t("requiresAssistance")}</p>` : ""}
      ${e.latitude != null ? `<button class="btn" data-ent-route="${e.latitude},${e.longitude}" style="margin-top:8px">${t("routeTo")}</button>` : ""}
    </div>`).join("");

  const features = collectFeatures(b);
  const ai = b.latest_ai;
  const orgPhone = b.contact_phone || (b.organization && b.organization.contact_phone) || null;

  panel.innerHTML = `
    <div class="card">
      <div class="row" style="justify-content:space-between;align-items:flex-start">
        <div><h2>${escapeHtml(b.name)}</h2>
          ${b.is_demo ? `<span class="chip demo">${t("demo")}</span>` : ""}
          ${!b.verified ? `<span class="chip unverified">${t("unverified")}</span>` : ""}</div>
        <button class="btn" id="card-close" aria-label="${t("close")}">✕</button>
      </div>
      <p class="muted">${escapeHtml(b.address || "")}</p>
      <p><span class="chip ${b.accessibility_status}">${t(b.accessibility_status)}</span></p>
      <p class="muted footer-note">${t("notVerifiedNote")}</p>

      ${photos ? `<h3>${t("photos")}</h3><div class="photos">${photos}</div>` : `<p class="muted">${t("photos")}: —</p>`}

      <h3>${t("barriers")}</h3>
      ${barriers ? `<ul class="clean">${barriers}</ul>` : `<p class="muted">—</p>`}

      <dl class="kv" style="margin-top:12px">
        <dt>${t("lastChecked")}</dt><dd>${b.last_checked_at ? new Date(b.last_checked_at).toLocaleString() : "—"}</dd>
        <dt>${t("source")}</dt><dd>${escapeHtml(b.verification_source || (b.is_demo ? t("demo") : "—"))}</dd>
        <dt>${t("org")}</dt><dd>${escapeHtml((b.organization && b.organization.name) || "—")}</dd>
        <dt>${t("contact")}</dt><dd>${orgPhone ? `<a href="tel:${escapeHtml(orgPhone)}">${escapeHtml(orgPhone)}</a>` : `<span class="muted">${t("noContact")}</span>`}</dd>
      </dl>

      <h3>${t("entrances")}</h3>
      ${entrances || `<p class="muted">—</p>`}
      ${features ? `<h3>${t("source")}</h3>${features}` : ""}

      ${ai ? `<h3>${t("aiReport")}</h3><div class="notice info">
          <strong>${t("aiResult")}:</strong> ${t(ai.accessibility_status)} · ${t("confidence")}: ${(ai.confidence ?? 0).toFixed(2)}<br>
          <span class="muted">${t("aiPendingNote")} (${ai.review_status})</span>
          ${renderAiBody(ai.result)}
        </div>` : `<p class="muted">${t("aiReport")}: —</p>`}

      <div class="row" style="margin-top:12px">
        <button class="btn btn-primary" id="card-route">${t("routeTo")}</button>
        <button class="btn" id="card-report">${t("reportProblem")}</button>
        <button class="btn" id="card-save">${t("savePlace")}</button>
        ${orgPhone ? `<a class="btn" href="tel:${escapeHtml(orgPhone)}">${t("call")}</a>` : ""}
      </div>
      <div class="row" style="margin-top:8px">
        <button class="btn" id="card-ai-upload">${t("checkEntranceAI")}</button>
        ${streetViewAvailable(b) ? `<button class="btn" id="card-sv">${t("streetView")}</button>` : ""}
      </div>
      <div id="card-sv-frame" style="margin-top:10px"></div>
    </div>`;

  $("#card-close").addEventListener("click", () => { panel.hidden = true; });
  $("#card-route").addEventListener("click", () => { setDest(b.latitude, b.longitude, b.name, b.id); showRoutePanel(); });
  $("#card-report").addEventListener("click", () => openReport(b.id, b.name));
  $("#card-save").addEventListener("click", () => savePlace(b));
  $("#card-ai-upload").addEventListener("click", () => openAIPanel(b.id));
  $$("[data-ent-route]", panel).forEach((btn) => btn.addEventListener("click", () => {
    const [lat, lng] = btn.dataset.entRoute.split(",").map(Number);
    setDest(lat, lng, "Альтернативный вход", b.id); showRoutePanel();
  }));
  const sv = $("#card-sv");
  if (sv) sv.addEventListener("click", () => showStreetView(b));
}

function collectFeatures(b) {
  const feats = [];
  for (const e of b.entrances || []) for (const f of e.features || []) {
    feats.push(`<span class="chip ${f.value === "true" ? "accessible" : f.value === "false" ? "inaccessible" : "uncertain"}">${escapeHtml(f.key)}: ${escapeHtml(f.value)}</span>`);
  }
  return feats.length ? `<div class="row">${feats.join("")}</div>` : "";
}

function renderAiBody(r) {
  if (!r) return "";
  const bars = (r.detected_barriers || []).map((x) => `<li>${escapeHtml(x.type)} — ${escapeHtml(x.description || "")}</li>`).join("");
  const recs = (r.recommendations || []).map((x) => `<li>${escapeHtml(x)}</li>`).join("");
  const lim = (r.limitations || []).map((x) => `<li>${escapeHtml(x)}</li>`).join("");
  const f = r.features || {};
  return `
    <div style="margin-top:8px;font-size:13px">
      <div>ramp=${f.ramp} · stairs=${f.stairs} · handrails=${f.handrails} · high_threshold=${f.high_threshold} · entrance_obstructed=${f.entrance_obstructed}</div>
      ${bars ? `<strong>${t("barriers")}:</strong><ul class="warnings">${bars}</ul>` : ""}
      ${recs ? `<strong>${t("recommendations")}:</strong><ul class="warnings">${recs}</ul>` : ""}
      ${lim ? `<strong>${t("limitations")}:</strong><ul class="warnings">${lim}</ul>` : ""}
      ${r.alternative_entrance_visible ? `<span class="chip accessible">${t("altEntrance")}</span>` : ""}
    </div>`;
}

function streetViewAvailable() {
  // Street View is an OPTIONAL viewer for the user only when Google is configured.
  // We never fetch/store/harvest Street View images for AI (Google ToS).
  return !!(config && config.street_view_enabled && config.google_maps_api_key);
}

function showStreetView(b) {
  const frame = $("#card-sv-frame");
  if (!frame) return;
  const key = encodeURIComponent(config.google_maps_api_key);
  const src = `https://www.google.com/maps/embed/v1/streetview?key=${key}&location=${b.latitude},${b.longitude}`;
  // Embed viewer for the user; NOT fed to our AI pipeline.
  frame.innerHTML = `<iframe title="Street View" width="100%" height="240" style="border:1px solid var(--line);border-radius:10px"
    loading="lazy" src="${src}" allowfullscreen></iframe>
    <p class="muted footer-note">Street View показывается пользователю; изображения не сохраняются и не используются для AI-анализа. Если просмотр недоступен — сделайте собственное фото.</p>`;
}

// ---------------- routing ----------------
function showRoutePanel() { $("#route-panel").hidden = false; $("#route-panel").scrollIntoView({ block: "nearest" }); syncRouteFields(); }
function syncRouteFields() {
  if (routeOrigin) { $("#origin-name").value = routeOrigin.name || ""; }
  if (routeDest) { $("#dest-name").value = routeDest.name || ""; }
}
function setOrigin(lat, lng, name) { routeOrigin = { lat, lng, name }; syncRouteFields(); }
function setDest(lat, lng, name, building_id) { routeDest = { lat, lng, name, building_id }; syncRouteFields(); }
function setPickMode(m) { pickMode = m; $$("[data-pick]").forEach((b) => b.classList.toggle("btn-primary", b.dataset.pick === m)); }

async function buildRoute() {
  if (!routeOrigin || !routeDest) { toast("Укажите откуда и куда"); return; }
  const out = $("#route-result"); out.innerHTML = `<p class="muted">${t("loading")}</p>`;
  try {
    const route = await api.buildRoute({
      origin: routeOrigin, destination: { lat: routeDest.lat, lng: routeDest.lng, name: routeDest.name },
      destination_building_id: routeDest.building_id || null,
      profile: $("#profile").value, language: getLang(),
    });
    renderRoute(route);
  } catch (e) { out.innerHTML = `<p class="notice bad">${escapeHtml(e.message)}</p>`; }
}

function renderRoute(r) {
  layerRoute.clearLayers();
  const pts = r.geometry || [];
  if (pts.length) L.polyline(pts, { color: "#0f766e", weight: 5, opacity: .85 }).addTo(layerRoute);
  L.marker([r.origin.lat, r.origin.lng], { title: "Старт" }).addTo(layerRoute);
  L.marker([r.destination.lat, r.destination.lng], { title: "Финиш" }).addTo(layerRoute);
  if (r.chosen_entrance && r.chosen_entrance.latitude != null) {
    const icon = L.divIcon({ className: "", html: `<div class="marker entrance"></div>`, iconSize: [14, 14] });
    L.marker([r.chosen_entrance.latitude, r.chosen_entrance.longitude], { icon, title: r.chosen_entrance.name }).addTo(layerRoute);
  }
  if (pts.length) map.fitBounds(L.latLngBounds(pts).pad(0.2));

  const acc = r.accessible === "true" ? t("accessible") : r.accessible === "false" ? t("inaccessible") : t("unknown");
  const verified = r.fully_verified ? t("fullyVerified") : t("notFullyVerified");
  const warns = (r.warnings || []).map((w) => `<li>${escapeHtml(w)}</li>`).join("");
  const chosen = r.chosen_entrance;
  $("#route-result").innerHTML = `
    <div class="notice ${r.fully_verified ? "ok" : ""}"><strong>${verified}</strong></div>
    <dl class="kv">
      <dt>${t("status")}</dt><dd>${acc}</dd>
      <dt>${t("distance")}</dt><dd>${Math.round(r.distance_m)} м${r.duration_s ? ` · ~${Math.round(r.duration_s / 60)} мин` : ""}</dd>
      <dt>${t("source")}</dt><dd>${escapeHtml(r.base_provider || "")}</dd>
      <dt>${t("estimated")}</dt><dd>${r.accessibility_score != null ? r.accessibility_score : "—"}</dd>
    </dl>
    ${r.summary ? `<p class="muted">${escapeHtml(r.summary)}</p>` : ""}
    ${chosen ? `<div class="notice info"><strong>${t("chosenEntrance")}:</strong> ${escapeHtml(chosen.name)}
        ${chosen.kind !== "main" ? `(${t("alternativeEntrance")})` : ""}
        ${chosen.instructions ? `<br>${escapeHtml(chosen.instructions)}` : ""}
        ${chosen.requires_call ? `<br>⚠ ${t("requiresCall")}` : ""}${chosen.requires_assistance ? `<br>⚠ ${t("requiresAssistance")}` : ""}</div>` : ""}
    ${warns ? `<h3>${t("warnings")}</h3><ul class="warnings">${warns}</ul>` : ""}
    <p class="muted footer-note">${t("notFullyVerified")}: ${t("notVerifiedNote")}</p>`;
}

// ---------------- AI panel ----------------
function openAIPanel(buildingId) {
  const m = $("#ai-modal"); m.hidden = false;
  $("#ai-building").value = buildingId || "";
  populateBuildingSelect($("#ai-building"), buildingId);
  $("#ai-result").innerHTML = "";
  $("#ai-file").value = "";
}

async function populateBuildingSelect(sel, selected) {
  try {
    const list = allBuildings.length ? allBuildings : await api.buildings();
    sel.innerHTML = `<option value="">—</option>` + list.map((b) => `<option value="${b.id}" ${b.id === selected ? "selected" : ""}>${escapeHtml(b.name)}</option>`).join("");
  } catch { /* optional */ }
}

async function runAI() {
  const file = $("#ai-file").files[0];
  if (!file) { toast("Выберите фотографию"); return; }
  const out = $("#ai-result"); out.innerHTML = `<p class="muted">${t("analyzing")}</p>`;
  const extra = {};
  const buildingId = $("#ai-building").value; if (buildingId) extra.building_id = buildingId;
  try {
    const a = await api.analyzeImage(file, extra);
    const r = a.result;
    out.innerHTML = `
      <div class="notice info"><strong>${t("aiResult")}:</strong> ${t(r.accessibility_status)} · ${t("confidence")}: ${(r.confidence ?? 0).toFixed(2)}<br>
        <span class="muted">${t("aiPendingNote")} (${a.review_status})</span></div>
      ${renderAiBody(r)}
      <p class="muted footer-note">Номер AI-отчёта: ${escapeHtml(a.id)}</p>`;
    refreshBuildings(); if (selectedBuilding) openBuilding(selectedBuilding);
  } catch (e) {
    out.innerHTML = `<div class="notice bad">${t("aiUnavailable")}<br><span class="muted">${escapeHtml(e.message)}</span></div>`;
  }
}

// ---------------- reports ----------------
function openReport(buildingId, name) {
  requireAuth(() => {
    const m = $("#report-modal"); m.hidden = false;
    populateBuildingSelect($("#report-building"), buildingId);
    const cats = (config?.report_categories || []).map((c) => `<option value="${c}">${escapeHtml((config.report_category_labels || {})[c] || c)}</option>`).join("");
    $("#report-category").innerHTML = cats;
    $("#report-result").innerHTML = "";
    $("#report-form").reset();
  });
}

async function submitReport(ev) {
  ev.preventDefault();
  const form = ev.target;
  const fields = {
    building_id: $("#report-building").value || null,
    category: $("#report-category").value,
    description: $("#report-desc").value || null,
    latitude: $("#report-lat").value ? Number($("#report-lat").value) : null,
    longitude: $("#report-lng").value ? Number($("#report-lng").value) : null,
    contact: $("#report-contact").value || null,
  };
  const file = $("#report-photo").files[0];
  try {
    let rep;
    if (file) { rep = await api.createReportWithPhoto(file, { ...fields, latitude: fields.latitude ?? "", longitude: fields.longitude ?? "" }); }
    else { rep = await api.createReport(fields); }
    $("#report-result").innerHTML = `
      <div class="notice ok"><strong>${t("reportSent")}</strong><br>
        ${t("number")}: <strong>${escapeHtml(rep.number)}</strong> · ${escapeHtml(rep.status_label)}
        <p class="muted footer-note">${t("reportStatusNote")}<br>${t("notSentToAkimat")}</p></div>`;
    form.reset();
  } catch (e) { $("#report-result").innerHTML = `<p class="notice bad">${escapeHtml(e.message)}</p>`; }
}

function useMyLocation(prefix) {
  if (!navigator.geolocation) { toast("Геолокация недоступна"); return; }
  navigator.geolocation.getCurrentPosition(
    (pos) => {
      const { latitude, longitude } = pos.coords;
      if (prefix === "report") { $("#report-lat").value = latitude; $("#report-lng").value = longitude; }
      else { setOrigin(latitude, longitude, "Моё местоположение"); }
    },
    () => toast("Не удалось определить местоположение"),
  );
}

// ---------------- saved ----------------
async function savePlace(b) {
  if (!requireAuth(() => {})) return;
  try { await api.savePlace({ building_id: b.id, name: b.name }); toast(t("saved_ok")); }
  catch (e) { toast(e.message); }
}

// ---------------- auth ----------------
function requireAuth(fn) {
  if (isAuthed()) { fn(); return true; }
  toast("Нужно войти в аккаунт"); window.location.href = "/cabinet"; return false;
}
function updateAuthUI() {
  const u = getUser();
  $("#auth-area").innerHTML = isAuthed()
    ? `<a class="btn" href="/cabinet">${escapeHtml(u?.full_name || t("profile"))}</a><button class="btn" id="logout">${t("logout")}</button>`
    : `<a class="btn btn-primary" href="/cabinet">${t("login")}</a>`;
  const lo = $("#logout"); if (lo) lo.addEventListener("click", () => { setToken(null); setUser(null); updateAuthUI(); });
}

// ---------------- misc ----------------
let toastTimer;
function toast(msg) {
  let el = $("#toast");
  if (!el) { el = document.createElement("div"); el.id = "toast"; el.className = "toast"; el.setAttribute("role", "status"); document.body.appendChild(el); }
  el.textContent = msg; el.hidden = false;
  clearTimeout(toastTimer); toastTimer = setTimeout(() => { el.hidden = true; }, 3000);
}

function bindUI() {
  $("#btn-search").addEventListener("click", refreshBuildings);
  $("#search").addEventListener("keydown", (e) => { if (e.key === "Enter") refreshBuildings(); });
  $("#filter-status").addEventListener("change", refreshBuildings);
  $("#btn-route").addEventListener("click", showRoutePanel);
  $("#btn-ai").addEventListener("click", () => openAIPanel(selectedBuilding));
  $("#btn-reports").addEventListener("click", () => openReport(selectedBuilding || null, null));
  $("#route-close").addEventListener("click", () => { $("#route-panel").hidden = true; });
  $("#route-build").addEventListener("click", buildRoute);
  $$("[data-pick]").forEach((b) => b.addEventListener("click", () => setPickMode(b.dataset.pick === pickMode ? null : b.dataset.pick)));
  $("#origin-myloc").addEventListener("click", () => useMyLocation("origin"));
  $("#ai-close").addEventListener("click", () => { $("#ai-modal").hidden = true; });
  $("#ai-run").addEventListener("click", runAI);
  $("#report-close").addEventListener("click", () => { $("#report-modal").hidden = true; });
  $("#report-close2").addEventListener("click", () => { $("#report-modal").hidden = true; });
  $("#report-geo").addEventListener("click", () => useMyLocation("report"));
  $("#report-form").addEventListener("submit", submitReport);
  $("#lang-ru").addEventListener("click", () => { setLang("ru"); location.reload(); });
  $("#lang-kk").addEventListener("click", () => { setLang("kk"); location.reload(); });
  $("#lang-en").addEventListener("click", () => { setLang("en"); location.reload(); });
  // ESC closes modals
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") { $$(".modal-backdrop").forEach((m) => { m.hidden = true; }); } });
}
