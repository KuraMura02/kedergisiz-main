/* Panorama navigator: a route walked as consecutive points in a 360° viewer.
   A point is a real panorama bound to that place, or an honest gap with what else is known. */
import { api, escapeHtml } from "./api.js";
import { photoBlock, bindPhotoActions } from "./photos.js";
import { panoramaLinks } from "./links.js";
import { mountViewer, hotspot, bearing, wrap, compassName, viewMeta } from "./viewer.js";
import { openPanoUpload } from "./panoupload.js";

const $ = (sel) => document.querySelector(sel);
const STATUS = { pano: "панорама", photo: "только фото", none: "нет визуальных данных" };
const DIRECTION = { forward: "камера смотрит по ходу маршрута", backward: "камера смотрит навстречу ходу маршрута", 360: "круговой обзор" };
const MOBILITY = ["wheelchair", "reduced_mobility"];

let hooks, data, route, index = 0, picture = 0, opener = null;
let mini = null, miniLayer = null, cone = null, mounted = null, avoided = [];

export function initNavigator(options) {
  hooks = options; // {tileUrl, attribution, markAt(lat, lng), showRoute(route), toast}
  $("#nav-close").addEventListener("click", closeNavigator);
  $("#nav-prev").addEventListener("click", () => go(index - 1));
  $("#nav-next").addEventListener("click", () => go(index + 1));
  $("#nav-jump").addEventListener("click", () => go(nextPanorama(index)));
  $("#nav-range").addEventListener("input", (e) => go(Number(e.target.value) - 1));
  $("#nav-profile").addEventListener("change", (e) => changeProfile(e.target.value));
  $("#nav-mark").addEventListener("click", () => {
    const point = data.walk[index];
    closeNavigator();
    hooks.markAt(point.lat, point.lng);
  });
  document.addEventListener("keydown", (e) => {
    if ($("#nav-view").hidden || !$("#pano-modal").hidden || ($("#pano-solo") && !$("#pano-solo").hidden)) return;
    if (e.key === "Escape") closeNavigator();
    else if (/^(INPUT|SELECT|TEXTAREA)$/.test(e.target.tagName) || e.target.closest?.("#pano-box")) return; // arrows turn the view there
    else if (e.key === "ArrowRight") go(index + 1);
    else if (e.key === "ArrowLeft") go(index - 1);
  });
}

export async function openNavigator(next, { keepAvoided = false, at = null } = {}) {
  let result;
  try { result = await api.routePanoramas(next.id); } catch (e) { hooks.toast(e.message); return; }
  if (!result.available) { hooks.toast(result.reason || "Панорамный режим для этого маршрута недоступен."); return; }
  route = next;
  data = { ...result, line: next.geometry };
  if (!keepAvoided) avoided = [];
  if ($("#nav-view").hidden) opener = document.activeElement;
  $("#nav-view").hidden = false;
  document.body.classList.add("nav-open");
  $("#nav-profile").value = next.profile;
  $("#nav-view").classList.toggle("wheelchair", MOBILITY.includes(next.profile));
  $("#nav-detour").innerHTML = "";
  renderOverview();
  go(at != null && at < data.walk.length ? at : Math.max(0, data.walk.findIndex((p) => p.type === "pano")));
  $("#nav-title").focus();
}

function closeNavigator() {
  unmount();
  $("#nav-view").hidden = true;
  document.body.classList.remove("nav-open");
  opener?.focus?.();
}

function unmount() { mounted?.destroy(); mounted = null; }
const reload = () => openNavigator(route, { keepAvoided: true, at: index });

const metres = (v) => `${Math.round(v)} м`;
const station = () => data.stations[data.walk[index].station];
const confirmedBarrier = (s) => s.obstacles.some((o) => !o.positive && o.state === "verified");
const unconfirmedBarrier = (s) => !confirmedBarrier(s) && (s.barrier || s.obstacles.some((o) => !o.positive));
const barrierClass = (s) => (confirmedBarrier(s) ? " barrier" : unconfirmedBarrier(s) ? " maybe" : "");
const nextPanorama = (from) => data.walk.findIndex((p, i) => i > from && p.type === "pano");

function renderOverview() {
  const c = data.coverage;
  $("#nav-coverage").textContent = `Маршрут ${metres(c.total_m)}: точек ${data.walk.length}, из них с панорамой ${c.panorama_points}. `
    + `Участки с панорамами: ${c.pano_stations} из ${c.stations}; только с фото: ${c.photo_stations}; без изображений: ${c.none_stations}.`
    + (c.unmatched_photos ? ` Непривязанных снимков рядом: ${c.unmatched_photos}.` : "");
  const bar = $("#nav-bar");
  bar.innerHTML = data.stations.map((s, i) =>
    `<span class="${s.status}${barrierClass(s)}" style="flex:${s.length_m}" data-station="${i}" title="Участок ${i + 1}: ${STATUS[s.status]}"></span>`).join("");
  bar.querySelectorAll("span").forEach((el) => el.addEventListener("click", () =>
    go(data.walk.findIndex((p) => p.station === Number(el.dataset.station)))));
  $("#nav-range").max = String(data.walk.length);
  $("#nav-notes").innerHTML = data.notes.map((n) => `<li>${escapeHtml(n)}</li>`).join("");
}

function go(next) {
  if (!data || next < 0 || next >= data.walk.length) return;
  index = next; picture = 0;
  const point = data.walk[index], s = station(), total = data.walk.length;
  $("#nav-title").textContent = `Точка ${index + 1} из ${total} · ${metres(point.at_m)} от старта`;
  $("#nav-instruction").textContent = s.instruction;
  $("#nav-segment").textContent = `${s.kind}${s.street ? ` «${s.street}»` : ""}, участок ${point.station + 1}, ${metres(s.length_m)}`;
  $("#nav-range").value = String(index + 1);
  $("#nav-range").setAttribute("aria-valuetext", `Точка ${index + 1} из ${total}: ${point.type === "pano" ? "есть панорама" : "нет панорамы"}`);
  $("#nav-bar").querySelectorAll("span").forEach((el, i) => el.classList.toggle("current", i === point.station));
  $("#nav-prev").disabled = index === 0;
  $("#nav-next").disabled = index === total - 1;
  $("#nav-next").textContent = index === total - 1 ? "Конец маршрута" : "Вперёд ▶";
  $("#nav-jump").disabled = nextPanorama(index) < 0;
  unmount();
  renderMini(point, s); // before the viewer: it draws the view direction on this map
  if (point.type === "pano") renderPanorama(point); else renderGap(point, s);
  renderAccess(s);
  renderObstacles(s);
  $("#nav-links").innerHTML = panoramaLinks(point.lat, point.lng, point.travel_bearing);
  $(".nav-stage").scrollTop = 0;
}

/* ---------- a point with a panorama ---------- */
function viewerSpots(point) {
  const north = point.view.north;
  const spots = [];
  point.ai_marks.forEach((m, i) => {
    const confirmed = m.review_status === "confirmed";
    spots.push(hotspot({ yaw: m.yaw, pitch: m.pitch + 7 + (i % 3) * 7 /* above the arrows */, kind: confirmed ? "verified" : "ai",
      text: `${confirmed ? "AI, подтверждено человеком" : "AI, не проверено"}: ${m.label.toLowerCase()} — где-то в этой стороне (уверенность ${Math.round(m.confidence * 100)}%)` }));
  });
  if (north == null) return spots; // without a compass nothing can be placed by bearing
  for (const o of point.hotspots) {
    const trust = o.state === "verified" ? "проверено" : o.state === "demo" ? "тестовые данные" : "не подтверждено";
    spots.push(hotspot({ yaw: o.bearing - north, pitch: -Math.min(35, Math.atan(2 / Math.max(2, o.distance_m)) * 180 / Math.PI),
      kind: o.positive ? "good" : o.state === "verified" ? "verified" : "maybe",
      text: `${o.label} · ${metres(o.distance_m)} · ${trust} · направление по координатам, примерно` }));
  }
  [[index + 1, "дальше"], [index - 1, "назад"]].forEach(([i, word]) => {
    const other = data.walk[i];
    if (!other) return;
    spots.push(hotspot({ yaw: bearing([point.lat, point.lng], [other.lat, other.lng]) - north, pitch: -28, kind: "move",
      text: `${word}: ${metres(Math.abs(other.at_m - point.at_m))}${other.type === "pano" ? "" : " (без панорамы)"}`, onClick: () => go(i) }));
  });
  return spots;
}

function renderPanorama(point) {
  const p = point.photo, v = point.view, north = v.north;
  const confirmedBy = p.external ? "Координаты и направление взяты из источника; привязка рассчитана автоматически, человеком не проверена."
    : p.moderation_status === "approved" ? "Точку съёмки указал автор, снимок одобрен администратором."
      : "Ваш снимок, ещё не проверен администратором.";
  const ahead = north == null ? 0 : wrap(point.travel_bearing - north);
  $("#nav-stage").innerHTML = `
    <div class="pano-box" id="pano-box" aria-label="Панорама: поворачивайте мышью, пальцем или стрелками; плюс и минус меняют масштаб"></div>
    <div class="pano-turn" role="group" aria-label="Повернуть обзор">
      <button class="btn" type="button" data-turn="-90">⟲ Налево</button>
      <button class="btn" type="button" data-turn="0">▲ Вперёд</button>
      <button class="btn" type="button" data-turn="180">▼ Назад</button>
      <button class="btn" type="button" data-turn="90">Направо ⟳</button>
    </div>
    <p class="footer-note" id="pano-compass"></p>
    ${north == null ? `<p class="notice">Направление этой панорамы по компасу неизвестно: «вперёд» отсчитано от центра снимка, метки по координатам не ставятся.</p>` : ""}
    <p class="notice info footer-note"><strong>${escapeHtml(viewMeta(p))}</strong><br>
      Источник: ${p.external ? `<a href="${escapeHtml(p.external.page_url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(p.external.label)} ↗</a> · ${escapeHtml(p.external.license || "")}` : "участник KEDERGIZIS"}
      · ${metres(p.match.distance_m)} от участка · ${DIRECTION[p.match.direction]}.<br>${confirmedBy}</p>
    <details class="pano-details"><summary>Сведения о снимке и AI-находки (на панораме отмечено: ${point.ai_marks.length})</summary>
      <div class="pano-meta">${photoBlock(p)}</div></details>`;
  bindPhotoActions($("#nav-stage"), { toast: hooks.toast, onChange: reload });
  const box = $("#pano-box");
  const show = (yaw) => {
    if (north == null) { $("#pano-compass").textContent = `Поворот от центра снимка: ${Math.round(wrap(yaw))}°`; return; }
    const heading = (north + yaw + 360) % 360;
    $("#pano-compass").textContent = `Вы смотрите: ${compassName(heading)} ${Math.round(heading)}° · маршрут идёт: ${compassName(point.travel_bearing)} ${Math.round(point.travel_bearing)}°`;
    drawCone(point, heading);
  };
  mounted = mountViewer(box, {
    url: point.url, view: v, yaw: ahead, pitch: MOBILITY.includes(route.profile) ? -12 : 0,
    hotSpots: viewerSpots(point), onView: show,
    onError: (message) => { box.innerHTML = `<div class="nav-empty"><p class="nav-empty-title">Панорама не открылась</p><p>${escapeHtml(message)}</p></div>`; },
  });
  $("#nav-stage").querySelectorAll("[data-turn]").forEach((b) => b.addEventListener("click", () => {
    if (!mounted) return;
    let yaw = wrap(ahead + Number(b.dataset.turn));
    if (!v.full && Math.abs(yaw) > v.haov / 2) { hooks.toast("В эту сторону снимок не охватывает обзор."); yaw = Math.sign(yaw) * v.haov / 2; }
    const calm = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    mounted.viewer.lookAt(mounted.viewer.getPitch(), yaw, mounted.viewer.getHfov(), calm ? false : 600);
  }));
}

/* ---------- a point without a panorama ---------- */
function unmatchedList(s) {
  if (!s.unmatched.length) return "";
  return `<details class="nav-unmatched"><summary>Снимки рядом, которые нельзя привязать к участку (${s.unmatched.length})</summary>
    <p class="muted footer-note">Они не показаны: неизвестно, виден ли на них этот участок.</p>
    <ul class="clean">${s.unmatched.map((u) => `<li>
      ${u.panorama ? "360°-панорама" : "Обычное фото"} · источник: ${u.source_url
        ? `<a href="${escapeHtml(u.source_url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(u.source_label)} ↗</a>`
        : escapeHtml(u.source_label)} · ${metres(u.distance_m)} от участка${u.captured_at ? ` · снято ${escapeHtml(u.captured_at)}` : ""}
      <br><span class="muted footer-note">Почему не привязано: ${u.reasons.map(escapeHtml).join("; ")}.</span></li>`).join("")}</ul></details>`;
}

function flatPhotos(s) {
  if (!s.photos.length) return "";
  const p = s.photos[Math.min(picture, s.photos.length - 1)], m = p.match;
  const tabs = s.photos.length < 2 ? "" : `<div class="row" role="group" aria-label="Снимки участка">${s.photos.map((x, i) =>
    `<button type="button" class="btn ${i === picture ? "btn-primary" : ""}" data-pic="${i}" aria-pressed="${i === picture}">Снимок ${i + 1}</button>`).join("")}</div>`;
  return `<h3>Снимки этого участка</h3>${tabs}
    <p class="notice info footer-note">${p.panorama ? "Панорама снята в другом месте участка." : "Обычное фото, не панорама."}
      ${metres(m.distance_m)} от участка, ${metres(m.along_m)} от его начала · ${DIRECTION[m.direction]}.
      Привязка рассчитана автоматически, человеком не проверена.</p>${photoBlock(p)}`;
}

function renderGap(point, s) {
  const j = nextPanorama(index);
  $("#nav-stage").innerHTML = `
    <div class="nav-empty"><p class="nav-empty-title">Нет панорамы для этой точки</p>
      <p>Нет изображения, про которое можно сказать, что это 360°-вид именно здесь. По панорамам состояние этого места неизвестно.</p>
      <div class="row" style="justify-content:center">
        <button class="btn btn-primary" type="button" id="gap-add">Добавить панораму этого места</button>
        ${j >= 0 ? `<button class="btn" type="button" id="gap-jump">К следующей панораме (через ${metres(data.walk[j].at_m - point.at_m)}) ▶</button>` : ""}
      </div></div>
    ${flatPhotos(s)}${unmatchedList(s)}`;
  $("#gap-add").addEventListener("click", () => openPanoUpload({ lat: point.lat, lng: point.lng, onDone: reload }));
  $("#gap-jump")?.addEventListener("click", () => go(j));
  $("#nav-stage").querySelectorAll("[data-pic]").forEach((b) => b.addEventListener("click", () => { picture = Number(b.dataset.pic); renderGap(point, s); }));
  bindPhotoActions($("#nav-stage"), { toast: hooks.toast, onChange: reload });
}

/* ---------- side panel ---------- */
function renderAccess(s) {
  const mobility = MOBILITY.includes(route.profile);
  const unknown = s.access.filter((f) => !f.known).length;
  $("#nav-access").innerHTML = `<details ${mobility ? "open" : ""}><summary>Для коляски: данные об участке${unknown ? ` (неизвестно: ${unknown})` : ""}</summary>
    <dl class="access">${s.access.map((f) => `<dt>${escapeHtml(f.label)}</dt><dd class="${f.known ? "" : "muted"}">${escapeHtml(f.value)}</dd>`).join("")}</dl>
    <p class="muted footer-note">Из OpenStreetMap, нами не проверено. «Нет данных» не значит «удобно».</p></details>`;
}

function obstacleRow(o) {
  const sign = o.positive ? "＋" : o.state === "verified" ? "⚠" : "?";
  const trust = o.state === "demo" ? "тестовые данные, не настоящее препятствие"
    : o.state === "verified" ? "проверено администратором"
      : `сообщение, не подтверждено${o.confirm_count ? `; голосов «есть»: ${o.confirm_count}` : ""}${o.gone_count ? `; «уже нет»: ${o.gone_count}` : ""}`;
  const cls = o.positive ? "" : o.state === "verified" ? "step-barrier" : "step-maybe";
  const name = o.positive || o.state === "verified" ? o.label : `Возможно: ${o.label.toLowerCase()}`;
  return `<li class="${cls}">${sign} ${escapeHtml(name)} <span class="muted">(${trust}; ${metres(o.distance_m)} от участка)</span>
    ${o.description ? `<br><span class="muted">${escapeHtml(o.description)}</span>` : ""}
    ${o.positive ? "" : `<br><button class="btn" type="button" data-avoid="${Number(o.latitude)},${Number(o.longitude)}">Найти обход</button>`}</li>`;
}

function renderObstacles(s) {
  // A barrier known from the street data has no mark of ours; the list must not read as "nothing here".
  const fromData = s.barrier && !s.obstacles.some((o) => !o.positive)
    ? `<li class="step-maybe">? Барьер на этом шаге маршрута — см. инструкцию вверху <span class="muted">(по дорожным данным, нами не проверено)</span></li>` : "";
  $("#nav-obstacles").innerHTML = fromData + (s.obstacles.length ? s.obstacles.map(obstacleRow).join("")
    : fromData ? "" : `<li class="muted">Меток на этом участке нет. Это не значит, что препятствий нет.</li>`);
  $("#nav-around").onclick = () => detour(s.middle);
  $("#nav-obstacles").querySelectorAll("[data-avoid]").forEach((b) => b.addEventListener("click", () => detour(b.dataset.avoid.split(",").map(Number))));
}

/* ---------- other routes: detour and travel mode ---------- */
function routeRequest(profile, avoid) {
  return { origin: route.origin, destination: route.destination, destination_building_id: route.destination_building_id || null,
    profile, avoid: avoid.map(([lat, lng]) => ({ lat, lng })) };
}

async function detour(place) {
  const out = $("#nav-detour");
  out.innerHTML = `<p class="muted">Ищем обход…</p>`;
  const list = [...avoided, place].slice(-10);
  let other;
  try { other = await api.buildRoute(routeRequest(route.profile, list)); } catch (e) {
    out.innerHTML = `<p class="notice bad">${escapeHtml(e.status === 409 ? "Обход не найден: по данным OpenStreetMap другого пути в обход этого места нет." : e.message)}</p>`;
    return;
  }
  const extra = other.distance_m - route.distance_m;
  out.innerHTML = `<div class="notice info"><strong>Есть путь в обход этого места:</strong> ${metres(other.distance_m)} (${extra >= 0 ? "+" : "−"}${metres(Math.abs(extra))}).
    ${other.status === "has_barriers" ? "<br>На нём тоже есть препятствия." : ""}<br>Доступность обхода проверкой на месте не подтверждена.
    <div class="row" style="margin-top:6px"><button class="btn btn-primary" type="button" id="detour-take">Перейти на обход</button>
    <button class="btn" type="button" id="detour-drop">Остаться на маршруте</button></div></div>`;
  if (mini) {
    L.polyline(other.geometry, { color: "#7c3aed", weight: 5, dashArray: "10 6" }).addTo(miniLayer);
    mini.fitBounds(L.latLngBounds(other.geometry).pad(0.1), { animate: false });
  }
  $("#detour-take").addEventListener("click", async () => { avoided = list; await hooks.showRoute(other); openNavigator(other, { keepAvoided: true }); });
  $("#detour-drop").addEventListener("click", () => { out.innerHTML = ""; go(index); });
  out.scrollIntoView({ block: "nearest" });
}

async function changeProfile(profile) {
  let other, dropped = false;
  try {
    try { other = await api.buildRoute(routeRequest(profile, avoided)); } catch (e) {
      if (e.status !== 409 || !avoided.length) throw e;
      other = await api.buildRoute(routeRequest(profile, [])); dropped = true;
    }
  } catch (e) {
    hooks.toast(e.message); $("#nav-profile").value = route.profile; return;
  }
  if (other.status === "unavailable") {
    hooks.toast("Для этого режима маршрут построить не удалось."); $("#nav-profile").value = route.profile; return;
  }
  if (dropped) { avoided = []; hooks.toast("Для этого режима прежний обход невозможен: построен обычный маршрут."); }
  await hooks.showRoute(other);
  openNavigator(other, { keepAvoided: true });
}

/* ---------- mini map ---------- */
function drawCone(point, heading) {
  if (!mini) return;
  cone?.remove();
  const at = (deg, m) => [point.lat + (m * Math.cos(deg * Math.PI / 180)) / 111200,
    point.lng + (m * Math.sin(deg * Math.PI / 180)) / (111200 * Math.cos(point.lat * Math.PI / 180))];
  cone = L.polygon([[point.lat, point.lng], at(heading - 30, 28), at(heading, 32), at(heading + 30, 28)],
    { color: "#2563eb", weight: 1, fillOpacity: 0.3, interactive: false }).addTo(miniLayer);
}

function renderMini(point, s) {
  if (!mini) {
    mini = L.map("nav-mini", { keyboard: false });
    L.tileLayer(hooks.tileUrl, { maxZoom: 19, attribution: hooks.attribution }).addTo(mini);
    miniLayer = L.layerGroup().addTo(mini);
  }
  mini.invalidateSize();
  miniLayer.clearLayers(); cone = null;
  mini.setView([point.lat, point.lng], 18, { animate: false });
  L.polyline(data.line, { color: "#6b7280", weight: 4 }).addTo(miniLayer);
  const tone = confirmedBarrier(s) ? { color: "#b91c1c" } : unconfirmedBarrier(s) ? { color: "#d97706", dashArray: "6 8" } : { color: "#0f766e" };
  L.polyline(s.geometry, { ...tone, weight: 8 }).addTo(miniLayer);
  data.walk.forEach((p, i) => {
    if (p.type !== "pano") return;
    L.circleMarker([p.lat, p.lng], { radius: 5, color: "#0f766e", fillColor: "#fff", fillOpacity: 1 })
      .bindTooltip(`Панорама, точка ${i + 1}`).on("click", () => go(i)).addTo(miniLayer);
  });
  s.obstacles.forEach((o) => L.circleMarker([o.latitude, o.longitude],
    { radius: 5, color: o.positive ? "#15803d" : o.state === "verified" ? "#b91c1c" : "#d97706", dashArray: o.state === "verified" ? null : "3 3" })
    .bindTooltip(escapeHtml(o.state === "verified" ? o.label : `${o.label} (не подтверждено)`)).addTo(miniLayer));
  L.circleMarker([point.lat, point.lng], { radius: 8, color: "#111", weight: 3, fillColor: "#2563eb", fillOpacity: 1 })
    .bindTooltip("Вы здесь").addTo(miniLayer);
}
