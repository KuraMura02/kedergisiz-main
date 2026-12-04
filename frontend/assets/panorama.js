/* Panorama navigator, stage 1: walk a route station by station.
   Only pictures that really exist are shown; an empty station says so. The 360° viewer comes with
   our own capture (docs/PANORAMA_NAVIGATOR.md, stage 2). */
import { api, escapeHtml } from "./api.js";
import { photoBlock } from "./photos.js";
import { panoramaLinks } from "./links.js";

const $ = (sel) => document.querySelector(sel);
const STATUS = { pano: "панорама", photo: "только фото", none: "нет снимков" };

let hooks, data, index = 0, picture = 0, opener = null;
let mini = null, miniLayer = null;

export function initNavigator(options) {
  hooks = options; // {tileUrl, attribution, markAt(lat, lng), toast}
  $("#nav-close").addEventListener("click", closeNavigator);
  $("#nav-prev").addEventListener("click", () => go(index - 1));
  $("#nav-next").addEventListener("click", () => go(index + 1));
  $("#nav-range").addEventListener("input", (e) => go(Number(e.target.value) - 1));
  $("#nav-mark").addEventListener("click", () => {
    const [lat, lng] = data.stations[index].middle;
    closeNavigator();
    hooks.markAt(lat, lng);
  });
  document.addEventListener("keydown", (e) => {
    if ($("#nav-view").hidden) return;
    if (e.key === "Escape") closeNavigator();
    else if (/^(INPUT|SELECT|TEXTAREA)$/.test(e.target.tagName)) return;
    else if (e.key === "ArrowRight") go(index + 1);
    else if (e.key === "ArrowLeft") go(index - 1);
  });
}

export async function openNavigator(route) {
  let result;
  try { result = await api.routePanoramas(route.id); } catch (e) { hooks.toast(e.message); return; }
  if (!result.available) { hooks.toast(result.reason || "Навигатор для этого маршрута недоступен."); return; }
  data = { ...result, line: route.geometry };
  opener = document.activeElement;
  index = 0;
  $("#nav-view").hidden = false;
  document.body.classList.add("nav-open");
  renderOverview();
  go(0);
  $("#nav-title").focus();
}

function closeNavigator() {
  $("#nav-view").hidden = true;
  document.body.classList.remove("nav-open");
  opener?.focus?.();
}

const metres = (v) => `${Math.round(v)} м`;
const hasBarrier = (s) => s.barrier || s.obstacles.some((o) => !o.positive);

function renderOverview() {
  const c = data.coverage;
  $("#nav-coverage").textContent = `Снимки по маршруту ${metres(c.total_m)}: панорамы ${metres(c.pano_m)}, `
    + `только фото ${metres(c.photo_m)}, нет снимков ${metres(c.none_m)}.`;
  const bar = $("#nav-bar");
  bar.innerHTML = data.stations.map((s, i) =>
    `<span class="${s.status}${hasBarrier(s) ? " barrier" : ""}" style="flex:${s.length_m}" data-i="${i}"
       title="Участок ${i + 1}: ${STATUS[s.status]}${hasBarrier(s) ? ", есть препятствия" : ""}"></span>`).join("");
  bar.querySelectorAll("span").forEach((el) => el.addEventListener("click", () => go(Number(el.dataset.i))));
  $("#nav-range").max = String(data.stations.length);
  $("#nav-notes").innerHTML = data.notes.map((n) => `<li>${escapeHtml(n)}</li>`).join("");
}

function go(next) {
  if (!data || next < 0 || next >= data.stations.length) return;
  index = next; picture = 0;
  const s = data.stations[index], total = data.stations.length;
  $("#nav-title").textContent = `Участок ${index + 1} из ${total} · ${metres(s.from_m)}–${metres(s.to_m)}`;
  $("#nav-instruction").textContent = s.instruction;
  $("#nav-range").value = String(index + 1);
  $("#nav-range").setAttribute("aria-valuetext", `Участок ${index + 1} из ${total}: ${STATUS[s.status]}`);
  $("#nav-bar").querySelectorAll("span").forEach((el, i) => el.classList.toggle("current", i === index));
  $("#nav-prev").disabled = index === 0;
  $("#nav-next").disabled = index === total - 1;
  $("#nav-next").textContent = index === total - 1 ? "Конец маршрута" : "Следующий участок ▶";
  renderStage(s);
  renderObstacles(s);
  $("#nav-links").innerHTML = panoramaLinks(s.middle[0], s.middle[1], s.heading);
  renderMini(s);
}

function renderStage(s) {
  const stage = $("#nav-stage");
  if (!s.photos.length) {
    stage.innerHTML = `<div class="nav-empty"><p class="nav-empty-title">Здесь панорам и фото нет</p>
      <p>Мы не подставляем снимки соседних улиц. Состояние этого участка по снимкам неизвестно.</p></div>`;
    return;
  }
  const p = s.photos[picture];
  const kind = p.panorama ? "360°-снимок, пока показан развёрнутым" : "Обычное фото, не панорама";
  const tabs = s.photos.length < 2 ? "" : `<div class="row" role="group" aria-label="Снимки участка">${s.photos.map((_, i) =>
    `<button type="button" class="btn ${i === picture ? "btn-primary" : ""}" data-pic="${i}" aria-pressed="${i === picture}">Снимок ${i + 1}</button>`).join("")}</div>`;
  stage.innerHTML = `${tabs}<p class="notice info">${kind}. Снято в ${metres(p.distance_m)} от линии маршрута и может не показывать этот участок.</p>${photoBlock(p)}`;
  stage.querySelectorAll("[data-pic]").forEach((b) => b.addEventListener("click", () => { picture = Number(b.dataset.pic); renderStage(s); }));
}

function renderObstacles(s) {
  const trust = (o) => o.is_demo ? "тестовые данные" : o.verified ? "проверено" : "не проверено";
  // A barrier known from the street data has no mark of ours; the list must not read as "nothing here".
  const fromData = s.barrier && !s.obstacles.some((o) => !o.positive)
    ? `<li class="step-barrier">⚠ Барьер на этом шаге маршрута — см. инструкцию вверху <span class="muted">(данные маршрута, нами не проверено)</span></li>` : "";
  $("#nav-obstacles").innerHTML = fromData + (s.obstacles.length
    ? s.obstacles.map((o) => `<li class="${o.positive ? "" : "step-barrier"}">${o.positive ? "＋" : "⚠"} ${escapeHtml(o.label)}
        <span class="muted">(${trust(o)}, ${metres(o.distance_m)} от линии)</span>${o.description ? `<br><span class="muted">${escapeHtml(o.description)}</span>` : ""}</li>`).join("")
    : fromData ? "" : `<li class="muted">Меток на этом участке нет. Это не значит, что препятствий нет.</li>`);
}

function renderMini(s) {
  if (!mini) {
    mini = L.map("nav-mini", { zoomControl: false, keyboard: false });
    L.tileLayer(hooks.tileUrl, { maxZoom: 19, attribution: hooks.attribution }).addTo(mini);
    miniLayer = L.layerGroup().addTo(mini);
  }
  mini.invalidateSize();
  miniLayer.clearLayers();
  L.polyline(data.line, { color: "#6b7280", weight: 4 }).addTo(miniLayer);
  L.polyline(s.geometry, { color: hasBarrier(s) ? "#b91c1c" : "#0f766e", weight: 8 }).addTo(miniLayer);
  L.circleMarker(s.geometry[0], { radius: 6, color: "#111", fillColor: "#fff", fillOpacity: 1 }).addTo(miniLayer);
  s.obstacles.forEach((o) => L.circleMarker([o.latitude, o.longitude],
    { radius: 5, color: o.positive ? "#15803d" : "#b91c1c" }).bindTooltip(escapeHtml(o.label)).addTo(miniLayer));
  mini.setView(s.middle, 18, { animate: false });
}
