/* KEDERGІSІZ AI — main map application. No fake buttons: everything wired. */
import { api, escapeHtml, isAuthed, getUser, setToken, setUser, getToken } from "./api.js";
import { t, setLang, getLang } from "./i18n.js";
import { EVIDENCE, evidenceChip, photoBlock, bindPhotoActions, initUpload, openUpload } from "./photos.js";
import { initImagery, openPhoto } from "./imagery.js";
import { panoramaLinks } from "./links.js";
import { initNavigator, openNavigator } from "./panorama.js";
import { initPanoUpload, openPanoUpload } from "./panoupload.js";
import { bindPanoramaButtons } from "./viewer.js";

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

let map, layerBuildings, layerObstacles, layerRoute, layerEnt, layerOsm, config;
let pointCallback = null;
let placePoint = null;
let shownRoute = null; // {route, obstacles: Map}
let currentRoute = null; // the route drawn on the map
let wantPanorama = false; // open the panorama navigator as soon as a route is built
let allBuildings = [];
let pickMode = null; // 'origin' | 'dest' | 'mark' | null
let markPoint = null;
let routeOrigin = null;
let routeDest = null;
let selectedBuilding = null;

// ---------------- boot ----------------
init();

async function init() {
  renderChrome();
  await loadConfig();
  initMap();
  await refreshBuildings();
  bindUI();
  initUpload({
    config, toast,
    getCenter: () => map.getCenter(),
    pickPoint: (done) => { pointCallback = done; setPickMode("photo"); },
    onDone: async (id) => { await refreshBuildings(); openBuilding(id); },
  });
  initImagery({
    map, config, toast,
    openCard: () => { const panel = $("#card"); panel.hidden = false; panel.scrollIntoView({ block: "nearest" }); return panel; },
    routeTo: (lat, lng) => { setDest(lat, lng, "Точка снимка"); showRoutePanel(); },
  });
  const tiles = {
    tileUrl: config.osm_tile_url || "https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png",
    attribution: config.osm_attribution || "&copy; OpenStreetMap contributors",
  };
  initPanoUpload({ ...tiles, center: () => map.getCenter(), toast });
  bindPanoramaButtons(toast);
  initNavigator({
    showRoute: async (route) => {
      $("#profile").value = route.profile;
      renderRoute(route);
      shownRoute = { distance: route.distance_m, obstacles: await verifiedObstacles() };
    },
    ...tiles,
    toast,
    markAt: (lat, lng) => {
      if (!requireAuth(() => {})) return;
      map.setView([lat, lng], 19); setPickMode("mark");
      $("#map").scrollIntoView({ block: "nearest" });
      toast("Нажмите на карту точно в месте препятствия");
    },
  });
  loadOsmLayer();
  setInterval(watchRoute, 15000);
  document.addEventListener("visibilitychange", watchRoute);
  updateAuthUI();
  showRoutingStatus();
  openFromHash();
  window.addEventListener("hashchange", openFromHash);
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
  try { config = await api.config(); } catch { config = { center: [44.8427, 65.5036], zoom: 13 }; }
  const demoNote = $("#demo-note");
  if (demoNote && config.demo_data_note) demoNote.textContent = config.demo_data_note;
}

function openFromHash() {
  const id = location.hash.slice(1);
  if (/^[0-9a-f-]{36}$/i.test(id)) openBuilding(id);
}

async function showRoutingStatus() {
  try {
    const s = await api.routingStatus();
    const note = s.regions.length
      ? `Маршруты: локальный граф OSM (${s.regions.map((r) => `${r.name}, ${String(r.osm_timestamp || "").slice(0, 10)}`).join("; ")}). ${s.attribution}.`
      : "Локальные дорожные данные не загружены: маршруты строятся без учёта особенностей коляски.";
    $("#demo-note").textContent = `${config.demo_data_note || ""} ${note}`.trim();
  } catch { /* informational only */ }
}

// ---------------- map ----------------
function initMap() {
  const center = config.center || [44.8427, 65.5036];
  const zoom = config.zoom || 13;
  // OSM by default (no key).
  const tileUrl = config.osm_tile_url || "https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png";
  map = L.map("map", { zoomControl: true, attributionControl: true }).setView(center, zoom);
  L.tileLayer(tileUrl, {
    maxZoom: 19,
    attribution: config.osm_attribution || "&copy; OpenStreetMap contributors",
  }).addTo(map);
  layerOsm = L.layerGroup().addTo(map);
  layerBuildings = L.layerGroup().addTo(map);
  layerObstacles = L.layerGroup().addTo(map);
  layerEnt = L.layerGroup().addTo(map);
  layerRoute = L.layerGroup().addTo(map);

  map.on("click", (e) => {
    if (pickMode === "origin") { setOrigin(e.latlng.lat, e.latlng.lng, "Точка на карте"); setPickMode(null); }
    else if (pickMode === "dest") { setDest(e.latlng.lat, e.latlng.lng, "Точка на карте"); setPickMode(null); }
    else if (pickMode === "mark") { openMark(e.latlng.lat, e.latlng.lng); }
    else if (pickMode === "place") { openPlace(e.latlng.lat, e.latlng.lng); }
    else if (pickMode === "photo") { const done = pointCallback; setPickMode(null); done?.(e.latlng.lat, e.latlng.lng); }
  });
}

function renderLegend() {
  const el = $("#legend-body");
  if (!el) return;
  const levels = Object.entries(EVIDENCE).map(([key, [sign, label]]) =>
    `<li><span class="marker evidence ${key} legend-mark" aria-hidden="true">${sign}</span> ${label}</li>`).join("");
  el.innerHTML = `
    <ul>
      ${levels}
      <li><span class="swatch osm"></span> Данные OpenStreetMap (нами не проверялись)</li>
      <li><span class="swatch obstacle"></span> Препятствие (пунктирная рамка — не проверено)</li>
      <li><span class="swatch crossing good"></span> Пандус или пониженный бордюр</li>
      <li><span class="line known"></span> ${t("lineKnown")}</li>
      <li><span class="line nodata"></span> ${t("lineUnknown")}</li>
      <li><span class="line barrier-line"></span> ${t("lineBarrier")}</li>
    </ul>
    <label class="check"><input type="checkbox" id="osm-toggle" checked> Показывать данные OpenStreetMap</label>
    <p class="muted footer-note">${t("notVerifiedNote")}</p>`;
  $("#osm-toggle").addEventListener("change", (e) => { if (!layerOsm) return; e.target.checked ? layerOsm.addTo(map) : layerOsm.remove(); });
}

async function loadOsmLayer() {
  try {
    const data = await api.osmFeatures();
    for (const x of data.features) {
      L.circleMarker([x.latitude, x.longitude], { radius: 4, color: "#1d4ed8", weight: 1, fillColor: "#60a5fa", fillOpacity: .9 })
        .bindPopup(`<strong>Данные OpenStreetMap</strong><br>${x.labels.map(escapeHtml).join("<br>")}<br><span class="muted">${escapeHtml(data.note)}</span>`)
        .addTo(layerOsm);
    }
  } catch { /* the layer is optional */ }
}

function buildingMarker(level) {
  const [sign, label] = EVIDENCE[level] || EVIDENCE.none;
  return `<div class="marker evidence ${level}" role="img" aria-label="${label}">${sign}</div>`;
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
    const icon = L.divIcon({ className: "", html: buildingMarker(b.evidence), iconSize: [26, 26], iconAnchor: [13, 13] });
    const m = L.marker([b.latitude, b.longitude], { icon, title: b.name, alt: `${b.name} — ${(EVIDENCE[b.evidence] || EVIDENCE.none)[1]}` });
    m.on("click", () => openBuilding(b.id));
    m.bindPopup(`<strong>${escapeHtml(b.name)}</strong><br>${escapeHtml((EVIDENCE[b.evidence] || EVIDENCE.none)[1])}${b.is_demo ? `<br><em>${t("demo")}</em>` : ""}`);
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
      const cls = o.positive ? "crossing good" : isCrossing ? "crossing" : "obstacle";
      const icon = L.divIcon({ className: "", html: `<div class="marker ${cls} ${o.verified ? "" : "unverified"}"></div>`, iconSize: [16, 16], iconAnchor: [8, 8] });
      const title = `${o.label}${o.verified ? "" : " (не проверено)"}`;
      L.marker([o.latitude, o.longitude], { icon, title, alt: title }).bindPopup(() => obstaclePopup(o)).addTo(layerObstacles);
    }
  } catch { /* obstacles optional */ }
}

function obstaclePopup(o) {
  const el = document.createElement("div");
  const meta = [o.verified ? "подтверждено человеком" : "от пользователя, ожидает проверки", o.source, o.is_demo ? t("demo") : null,
    `есть: ${o.confirm_count}, уже нет: ${o.gone_count}`,
    o.expires_at ? `временная до ${new Date(o.expires_at).toLocaleDateString()}` : null].filter(Boolean);
  el.innerHTML = `<strong>${escapeHtml(o.label)}</strong>${o.description ? `<br>${escapeHtml(o.description)}` : ""}
    <br><span class="muted">${escapeHtml(meta.join(" · "))}</span>
    <div class="row" style="margin-top:8px"><button class="btn" type="button" data-vote="1">Всё ещё есть</button>
    <button class="btn" type="button" data-vote="0">Уже нет</button></div>`;
  el.querySelectorAll("[data-vote]").forEach((b) => b.addEventListener("click", async () => {
    if (!requireAuth(() => {})) return;
    try { await api.voteObstacle(o.id, b.dataset.vote === "1"); map.closePopup(); toast("Спасибо, голос учтён"); renderObstacles(); }
    catch (e) { toast(e.message); }
  }));
  return el;
}

// ---------------- new mark ----------------
function toggleMarkMode() {
  if (!requireAuth(() => {})) return;
  setPickMode(pickMode === "mark" ? null : "mark");
}

function openMark(lat, lng) {
  markPoint = { latitude: lat, longitude: lng };
  setPickMode(null);
  $("#mark-type").innerHTML = (config.obstacle_types || []).map((x) =>
    `<option value="${x.type}">${escapeHtml(x.label)}${x.temporary_days ? ` (временное, ${x.temporary_days} дн.)` : ""}</option>`).join("");
  $("#mark-form").reset();
  $("#mark-msg").hidden = true;
  $("#mark-where").textContent = `Точка: ${lat.toFixed(5)}, ${lng.toFixed(5)}.`;
  $("#mark-modal").hidden = false;
  $("#mark-type").focus();
}

async function submitMark(ev) {
  ev.preventDefault();
  try {
    await api.createObstacle({ ...markPoint, type: $("#mark-type").value, description: $("#mark-desc").value || null });
    $("#mark-modal").hidden = true; toast("Метка добавлена (не проверена)"); renderObstacles();
  } catch (e) { const m = $("#mark-msg"); m.textContent = e.message; m.hidden = false; }
}

function renderResults() {
  const list = $("#results");
  if (!list) return;
  if (!allBuildings.length) { list.innerHTML = `<p class="muted">Мест пока нет. Нажмите «Добавить новое место» и загрузите свои фотографии.</p>`; return; }
  list.innerHTML = allBuildings.map((b) => `
    <button class="btn btn-block" style="justify-content:flex-start;text-align:left;margin-bottom:8px;height:auto;padding:12px" data-open="${b.id}">
      <span style="display:flex;flex-direction:column;gap:4px;align-items:flex-start">
        <strong>${escapeHtml(b.name)}</strong>
        <span class="muted" style="font-size:13px">${escapeHtml(b.address || "")}</span>
        ${b.accessibility_status !== "uncertain" ? `<span class="chip ${b.accessibility_status}">${escapeHtml(t(b.accessibility_status))}${b.verified ? "" : " (заявлено)"}</span>` : ""}
        ${evidenceChip(b.evidence)}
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

  const photos = (b.photos || []).map(photoBlock).join("");
  const barriers = (b.barriers || []).filter((x) => x.kind === "obstacle").map((x) => `
    <li class="barrier ${escapeHtml(x.severity || "")}">
      <strong>${escapeHtml(x.label || x.type)}</strong>${x.description ? " — " + escapeHtml(x.description) : ""}
      <div class="muted">${x.verified ? "Подтверждено человеком" : "От пользователя, ожидает проверки"} · ${escapeHtml(x.source || "")}${x.is_demo ? " · " + t("demo") : ""}</div>
    </li>`).join("");
  const entrances = (b.entrances || []).map((e) => `
    <div class="entrance">
      <div class="kind">${e.kind === "main" ? t("mainEntrance") : e.kind === "alternative" ? t("alternativeEntrance") : e.kind}</div>
      <strong>${escapeHtml(e.name)}</strong>
      <div><span class="chip ${e.accessibility_status}">${e.accessibility_status === "uncertain" ? "Неизвестно" : t(e.accessibility_status)}</span> ${e.accessibility_status !== "uncertain" ? evidenceChip(e.verified ? "confirmed" : "user_pending") : ""}</div>
      ${featureChips(e)}
      ${e.instructions ? `<p class="muted" style="margin:6px 0 0">${escapeHtml(e.instructions)}</p>` : ""}
      ${e.requires_call ? `<p class="muted" style="margin:4px 0 0">⚠ ${t("requiresCall")}</p>` : ""}
      ${e.requires_assistance ? `<p class="muted" style="margin:4px 0 0">⚠ ${t("requiresAssistance")}</p>` : ""}
      ${e.latitude != null ? `<button class="btn" data-ent-route="${e.latitude},${e.longitude}" style="margin-top:8px">${t("routeTo")}</button>` : ""}
    </div>`).join("");

  const orgPhone = b.contact_phone || (b.organization && b.organization.contact_phone) || null;

  panel.innerHTML = `
    <div class="card">
      <div class="row" style="justify-content:space-between;align-items:flex-start">
        <div><h2>${escapeHtml(b.name)}</h2>
          ${b.is_demo ? `<span class="chip demo">${t("demo")}</span>` : ""}
          ${evidenceChip(b.evidence)}</div>
        <button class="btn" id="card-close" aria-label="${t("close")}">✕</button>
      </div>
      <p class="muted">${escapeHtml(b.address || "")}</p>
      <p><span class="chip ${b.accessibility_status}">${b.accessibility_status === "uncertain" ? "Доступность неизвестна" : `${t(b.accessibility_status)}${b.verified ? "" : " (не проверено)"}`}</span></p>
      <p class="muted footer-note">${t("notVerifiedNote")}</p>

      <h3>${t("photos")}</h3>
      ${photos || `<p class="muted">Нет фотографий этого объекта.</p>`}
      <button class="btn btn-primary btn-block" id="card-ai-upload" type="button">${t("checkEntranceAI")}</button>

      <h3>Снимки улицы рядом</h3>
      <p class="muted footer-note">Из открытых источников, до 60 м. Это не доказательство доступности объекта или его входа.</p>
      ${(b.nearby_street_photos || []).length ? `<ul class="clean">${b.nearby_street_photos.map((p) => `<li>
        <button class="btn btn-block" type="button" data-near="${p.id}">${p.url ? `<img class="near-thumb" src="${escapeHtml(p.url)}" alt="" loading="lazy">` : ""}
        ${escapeHtml(p.external.label)} · ${p.distance_m} м${p.camera_faces_place === true ? " · камера в сторону объекта" : ""} · ${p.analysis ? "есть AI-анализ" : "без анализа"}</button></li>`).join("")}</ul>`
        : `<p class="muted">Нет фотографий.</p>`}

      <h3>Препятствия, отмеченные у объекта</h3>
      ${barriers ? `<ul class="clean">${barriers}</ul>` : `<p class="muted">Информации нет.</p>`}

      <dl class="kv" style="margin-top:12px">
        <dt>${t("lastChecked")}</dt><dd>${b.last_checked_at ? new Date(b.last_checked_at).toLocaleString() : "—"}</dd>
        <dt>${t("source")}</dt><dd>${escapeHtml(b.verification_source || (b.is_demo ? t("demo") : "—"))}</dd>
        <dt>${t("org")}</dt><dd>${escapeHtml((b.organization && b.organization.name) || "—")}</dd>
        <dt>${t("contact")}</dt><dd>${orgPhone ? `<a href="tel:${escapeHtml(orgPhone)}">${escapeHtml(orgPhone)}</a>` : `<span class="muted">${t("noContact")}</span>`}</dd>
      </dl>

      <h3>${t("entrances")}</h3>
      ${entrances || `<p class="muted">Информации нет.</p>`}
      <div class="row" style="margin-top:12px">
        <button class="btn btn-primary" id="card-route">${t("routeTo")}</button>
        <button class="btn" id="card-report">${t("reportProblem")}</button>
        <button class="btn" id="card-save">${t("savePlace")}</button>
        ${orgPhone ? `<a class="btn" href="tel:${escapeHtml(orgPhone)}">${t("call")}</a>` : ""}
      </div>
      <details style="margin-top:10px"><summary>Панорамы сторонних сервисов</summary>${panoramaLinks(b.latitude, b.longitude)}</details>
    </div>`;

  $("#card-close").addEventListener("click", () => { panel.hidden = true; });
  $("#card-route").addEventListener("click", () => { setDest(b.latitude, b.longitude, b.name, b.id); showRoutePanel(); });
  $("#card-report").addEventListener("click", () => openReport(b.id, b.name));
  $("#card-save").addEventListener("click", () => savePlace(b));
  $("#card-ai-upload").addEventListener("click", () => openUpload(b.id));
  $$("[data-near]", panel).forEach((btn) => btn.addEventListener("click", () => openPhoto(btn.dataset.near, true)));
  bindPhotoActions(panel, { toast, onChange: async () => { await refreshBuildings(); openBuilding(b.id); } });
  $$("[data-ent-route]", panel).forEach((btn) => btn.addEventListener("click", () => {
    const [lat, lng] = btn.dataset.entRoute.split(",").map(Number);
    setDest(lat, lng, "Альтернативный вход", b.id); showRoutePanel();
  }));
}

const FEATURE_NAMES = { stairs: "Ступени", ramp: "Пандус", handrails: "Поручни", high_threshold: "Высокий порог",
  kerb_lowered: "Понижение бордюра", high_kerb: "Высокий бордюр", entrance_obstructed: "Вход загорожен",
  narrow_passage: "Узкий проход", tactile_paving: "Тактильная плитка" };
const FEATURE_VALUES = { true: "есть", false: "нет", unknown: "неизвестно" };

function featureChips(e) {
  const chips = (e.features || []).map((f) => `<span class="chip evidence ${f.verified ? "confirmed" : f.value === "unknown" ? "none" : "user_pending"}">
    ${escapeHtml(FEATURE_NAMES[f.key] || f.key)}: ${FEATURE_VALUES[f.value] || "неизвестно"}${f.verified ? " (проверено)" : ""}</span>`).join("");
  return chips ? `<div class="row" style="margin-top:6px">${chips}</div>` : "";
}

// ---------------- routing ----------------
function showRoutePanel() { $("#route-panel").hidden = false; $("#route-panel").scrollIntoView({ block: "nearest" }); syncRouteFields(); }
function syncRouteFields() {
  if (routeOrigin) { $("#origin-name").value = routeOrigin.name || ""; }
  if (routeDest) { $("#dest-name").value = routeDest.name || ""; }
}
function setOrigin(lat, lng, name) { routeOrigin = { lat, lng, name }; syncRouteFields(); }
function setDest(lat, lng, name, building_id) { routeDest = { lat, lng, name, building_id }; syncRouteFields(); }
function setPickMode(m) {
  pickMode = m;
  $$("[data-pick]").forEach((b) => b.classList.toggle("btn-primary", b.dataset.pick === m));
  $("#btn-mark").setAttribute("aria-pressed", String(m === "mark"));
  $("#btn-mark").classList.toggle("btn-primary", m === "mark");
  $("#mark-hint").hidden = m !== "mark";
  $("#btn-place").setAttribute("aria-pressed", String(m === "place"));
  $("#btn-place").classList.toggle("btn-primary", m === "place");
  $("#place-hint").hidden = m !== "place";
  $("#pick-banner").hidden = m !== "photo";
  if (m !== "photo") pointCallback = null;
}

async function buildRoute() {
  if (!routeOrigin || !routeDest) { toast("Укажите откуда и куда"); return; }
  const out = $("#route-result"); out.innerHTML = `<p class="muted">${t("loading")}</p>`;
  try {
    const route = await api.buildRoute({
      origin: routeOrigin, destination: { lat: routeDest.lat, lng: routeDest.lng, name: routeDest.name },
      destination_building_id: routeDest.building_id || null,
      profile: $("#profile").value, strict: $("#strict").checked, language: getLang(),
    });
    renderRoute(route);
    shownRoute = { distance: route.distance_m, obstacles: await verifiedObstacles() };
    if (wantPanorama && route.status !== "unavailable") { wantPanorama = false; openNavigator(route); }
  } catch (e) { out.innerHTML = `<p class="notice bad">${escapeHtml(e.message)}</p>`; }
}

async function verifiedObstacles() {
  const list = await api.obstacles();
  return new Map(list.filter((o) => o.verified && !o.positive).map((o) => [o.id, o.label]));
}

/* While a route is on screen, rebuild it when a human confirms or closes an obstacle. */
let watching = false;
async function watchRoute() {
  if (watching || !shownRoute || document.hidden || $("#route-panel").hidden) return;
  watching = true;
  try {
    const now = await verifiedObstacles();
    const added = [...now].filter(([id]) => !shownRoute.obstacles.has(id)).map(([, label]) => label);
    const removed = [...shownRoute.obstacles].filter(([id]) => !now.has(id)).map(([, label]) => label);
    if (!added.length && !removed.length) return;
    const before = shownRoute.distance;
    await buildRoute();
    await renderObstacles(); await refreshBuildings();
    const changes = [added.length ? `подтверждены препятствия: ${added.join(", ")}` : "", removed.length ? `сняты: ${removed.join(", ")}` : ""].filter(Boolean).join("; ");
    const length = shownRoute ? `${Math.round(before)} м → ${Math.round(shownRoute.distance)} м` : "";
    $("#route-result").insertAdjacentHTML("afterbegin",
      `<div class="notice info" role="status"><strong>Маршрут пересчитан.</strong> Изменения: ${escapeHtml(changes)}. Длина: ${length}.</div>`);
  } catch { /* try again on the next tick */ }
  finally { watching = false; }
}

const ROUTE_STATUS = {
  ok: ["ok", "Путь построен. Известных непреодолимых препятствий нет."],
  has_barriers: ["bad", "Внимание: на пути есть препятствия."],
  external: ["", "Внешний сервис: ступени, бордюры и покрытие для коляски не учтены."],
  unavailable: ["bad", "Маршрут не построен. Прямая линия — это не путь."],
};

function renderRoute(r) {
  currentRoute = r;
  layerRoute.clearLayers();
  const pts = r.geometry || [];
  const drawn = (r.steps || []).filter((s) => s.geometry);
  if (drawn.length) {
    for (const s of drawn) {
      const style = s.barrier ? { color: "#b91c1c", weight: 7 }
        : s.known ? { color: "#0f766e", weight: 5 } : { color: "#2563eb", weight: 5, dashArray: "8 8" };
      L.polyline(s.geometry, { ...style, opacity: .9 }).addTo(layerRoute);
    }
  } else if (pts.length) {
    L.polyline(pts, { color: "#6b7280", weight: 4, dashArray: "4 10" }).addTo(layerRoute);
  }
  L.marker([r.origin.lat, r.origin.lng], { title: "Старт", alt: "Старт" }).addTo(layerRoute);
  L.marker([r.destination.lat, r.destination.lng], { title: "Финиш", alt: "Финиш" }).addTo(layerRoute);
  if (pts.length) map.fitBounds(L.latLngBounds(pts).pad(0.2));

  const mobility = r.profile === "wheelchair" || r.profile === "reduced_mobility";
  const [tone, headline] = ROUTE_STATUS[r.status] || ROUTE_STATUS.ok;
  const list = (items) => items.map((w) => `<li>${escapeHtml(w)}</li>`).join("");
  const minutes = r.duration_s ? ` · ~${Math.max(1, Math.round(r.duration_s / 60))} мин` : "";
  const coverage = r.data_coverage == null ? null : Math.round(r.data_coverage * 100);
  const steps = (r.steps || []).map((s, i) =>
    `<li class="${s.barrier ? "step-barrier" : ""}"><button type="button" class="step-btn" data-step="${i}">${escapeHtml(s.text)}</button></li>`).join("");
  const chosen = r.chosen_entrance;
  $("#route-result").innerHTML = `
    <div class="notice ${tone}"><strong>${escapeHtml(headline)}</strong><br>
      ${Math.round(r.distance_m)} м${minutes}${mobility ? `<br>${t("notFullyVerified")}.` : ""}</div>
    ${r.status === "unavailable" ? "" : `<button type="button" class="btn btn-primary btn-block" id="route-walk" style="margin-bottom:10px">Панорамный навигатор 360°</button>`}
    ${mobility && coverage != null ? `<label class="muted" for="coverage">Известны данные о покрытии: ${coverage}% пути</label>
      <progress id="coverage" max="100" value="${coverage}"></progress>` : ""}
    ${chosen && mobility ? `<div class="notice info"><strong>${t("chosenEntrance")}:</strong> ${escapeHtml(chosen.name)}
        ${chosen.kind !== "main" ? `(${t("alternativeEntrance")})` : ""} <span class="chip ${chosen.accessibility_status}">${escapeHtml(t(chosen.accessibility_status))}</span>
        ${chosen.instructions ? `<br>${escapeHtml(chosen.instructions)}` : ""}
        ${chosen.requires_call ? `<br>⚠ ${t("requiresCall")}` : ""}${chosen.requires_assistance ? `<br>⚠ ${t("requiresAssistance")}` : ""}</div>` : ""}
    ${(r.reasons || []).length ? `<h3>Почему такой маршрут</h3><ul class="warnings">${list(r.reasons)}</ul>` : ""}
    ${r.comparison ? `<p class="muted">Обычный пеший путь: ${Math.round(r.comparison.foot_distance_m)} м (разница ${r.comparison.extra_m >= 0 ? "+" : ""}${Math.round(r.comparison.extra_m)} м).</p>` : ""}
    ${(r.warnings || []).length ? `<h3>${t("warnings")}</h3><ul class="warnings">${list(r.warnings)}</ul>` : ""}
    ${steps ? `<h3>Шаги</h3><ol class="route-steps">${steps}</ol>` : ""}`;
  $("#route-walk")?.addEventListener("click", () => openNavigator(r));
  $$("[data-step]", $("#route-result")).forEach((b) => b.addEventListener("click", () => {
    const s = r.steps[Number(b.dataset.step)]; map.setView([s.lat, s.lng], 18);
  }));
}

// ---------------- new place ----------------
function togglePlaceMode() {
  if (!requireAuth(() => {})) return;
  setPickMode(pickMode === "place" ? null : "place");
}

function openPlace(lat, lng) {
  placePoint = { latitude: lat, longitude: lng };
  setPickMode(null);
  $("#place-form").reset(); $("#place-msg").hidden = true;
  $("#place-where").textContent = `Точка: ${lat.toFixed(5)}, ${lng.toFixed(5)}.`;
  $("#place-modal").hidden = false; $("#place-name").focus();
}

async function submitPlace(ev) {
  ev.preventDefault();
  try {
    const made = await api.addPlace({ ...placePoint, name: $("#place-name").value, address: $("#place-address").value || null });
    $("#place-modal").hidden = true; toast("Место добавлено. Теперь загрузите фотографии.");
    await refreshBuildings(); openBuilding(made.id);
  } catch (e) { const m = $("#place-msg"); m.textContent = e.message; m.hidden = false; }
}

// ---------------- reports ----------------
async function populateBuildingSelect(sel, selected) {
  try {
    const list = allBuildings.length ? allBuildings : await api.buildings();
    sel.innerHTML = `<option value="">—</option>` + list.map((b) => `<option value="${b.id}" ${b.id === selected ? "selected" : ""}>${escapeHtml(b.name)}</option>`).join("");
  } catch { /* optional */ }
}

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
    ? `<a class="btn" href="/cabinet">${escapeHtml(u?.full_name || t("cabinet"))}</a><button class="btn" id="logout">${t("logout")}</button>`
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
  $("#btn-pano").addEventListener("click", () => {
    if (currentRoute && currentRoute.status !== "unavailable") { openNavigator(currentRoute); return; }
    wantPanorama = true;
    showRoutePanel();
    toast("Укажите «откуда» и «куда» и постройте маршрут: панорамный режим откроется по нему");
  });
  $("#btn-pano-add").addEventListener("click", () => openPanoUpload({}));
  $("#btn-mark").addEventListener("click", toggleMarkMode);
  $("#mark-center").addEventListener("click", () => { const c = map.getCenter(); openMark(c.lat, c.lng); });
  $("#mark-form").addEventListener("submit", submitMark);
  $("#mark-cancel").addEventListener("click", () => { $("#mark-modal").hidden = true; });
  $$("[data-center]").forEach((b) => b.addEventListener("click", () => {
    const c = map.getCenter();
    (b.dataset.center === "origin" ? setOrigin : setDest)(c.lat, c.lng, "Центр карты");
  }));
  $("#profile").addEventListener("change", () => { $("#strict-row").hidden = ["car", "foot"].includes($("#profile").value); });
  $("#btn-ai").addEventListener("click", () => openUpload(selectedBuilding));
  $("#btn-place").addEventListener("click", togglePlaceMode);
  $("#place-center").addEventListener("click", () => { const c = map.getCenter(); openPlace(c.lat, c.lng); });
  $("#place-form").addEventListener("submit", submitPlace);
  $("#place-cancel").addEventListener("click", () => { $("#place-modal").hidden = true; });
  $("#btn-reports").addEventListener("click", () => openReport(selectedBuilding || null, null));
  $("#route-close").addEventListener("click", () => { $("#route-panel").hidden = true; });
  $("#route-build").addEventListener("click", buildRoute);
  $$("[data-pick]").forEach((b) => b.addEventListener("click", () => setPickMode(b.dataset.pick === pickMode ? null : b.dataset.pick)));
  $("#origin-myloc").addEventListener("click", () => useMyLocation("origin"));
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
