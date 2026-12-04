/* Photos collected automatically from open sources: map layer, filters, coverage.
   Opening the map reads only our database; the sources are asked by the server on a schedule. */
import { api, escapeHtml, getUser } from "./api.js";
import { photoBlock, bindPhotoActions } from "./photos.js";

const $ = (s, r = document) => r.querySelector(s);

const STATES = {
  confirmed: { color: "#15803d", label: "Проверено человеком" },
  ai_pending: { color: "#6d28d9", label: "AI что-то увидел, не проверено" },
  analysed: { color: "#4b5563", label: "AI-анализ выполнен, признаков не отмечено" },
  not_analysed: { color: "#ea580c", label: "Фото без AI-анализа" },
};
const COVER = {
  photos: { color: "#0f766e", fill: 0.28, label: "есть фото" },
  empty: { color: "#6b7280", fill: 0.18, label: "проверено — фото нет" },
  partial: { color: "#b45309", fill: 0.07, label: "проверены не все источники, фото не найдено" },
  unchecked: { color: "#9ca3af", fill: 0, label: "ещё не проверялось" },
};

let map, hooks, photoLayer, coverLayer, renderer, lastSignature = "";

export function initImagery(options) {
  hooks = options; // {map, config, toast, openCard}
  map = hooks.map;
  renderer = L.canvas({ padding: 0.3 });
  coverLayer = L.layerGroup();
  photoLayer = L.layerGroup().addTo(map);
  $("#img-feature").innerHTML = `<option value="">любые снимки</option>
    <option value="analysed">только с AI-анализом</option><option value="waiting">без AI-анализа</option>` +
    (hooks.config.features || []).map((f) => `<option value="f:${f.key}">видно: ${escapeHtml(f.label)}</option>`).join("");
  $("#img-toggle").addEventListener("change", (e) => (e.target.checked ? photoLayer.addTo(map) : photoLayer.remove()));
  $("#img-coverage").addEventListener("change", (e) => {
    if (e.target.checked) { coverLayer.addTo(map); loadCoverage(); } else coverLayer.remove();
  });
  $("#img-source").addEventListener("change", loadPhotos);
  $("#img-feature").addEventListener("change", loadPhotos);
  $("#img-scan").addEventListener("click", () => admin(() => api.imageryScan(), "Проверка источников запущена"));
  $("#img-analyze").addEventListener("click", () => admin(() => api.imageryAnalyze(5), "AI-анализ следующих фото запущен"));
  loadPhotos();
  refreshStatus();
  setInterval(refreshStatus, 20000);
}

async function admin(action, message) {
  try { await action(); hooks.toast(message); setTimeout(refreshStatus, 1500); } catch (e) { hooks.toast(e.message); }
}

async function loadPhotos() {
  const params = { source: $("#img-source").value, limit: 5000 };
  const f = $("#img-feature").value;
  if (f === "analysed") params.analysed = true;
  else if (f === "waiting") params.analysed = false;
  else if (f.startsWith("f:")) params.feature = f.slice(2);
  let data;
  try { data = await api.imageryPhotos(params); } catch (e) { $("#img-count").textContent = e.message; return; }
  photoLayer.clearLayers();
  for (const p of data.photos) {
    const style = STATES[p.state] || STATES.not_analysed;
    const when = p.captured_at ? new Date(p.captured_at).toLocaleDateString() : "дата неизвестна";
    L.circleMarker([p.latitude, p.longitude], { renderer, radius: 6, weight: 2, color: "#ffffff", fillColor: style.color, fillOpacity: 0.95 })
      .bindTooltip(`Фото · ${when} · ${style.label}`)
      .on("click", (e) => { L.DomEvent.stopPropagation(e); openPhoto(p.id); })
      .addTo(photoLayer);
  }
  $("#img-count").textContent = data.photos.length
    ? `Показано фото: ${data.photos.length}${data.truncated ? " (не все — сузьте фильтр)" : ""}`
    : "Нет фотографий по этому фильтру.";
  const list = $("#img-list");
  list.innerHTML = data.photos.slice(0, 8).map((p) => `<li><button class="btn btn-block" type="button" data-ext="${p.id}">
    ${escapeHtml(p.street || "вне улиц карты")} · ${p.captured_at ? new Date(p.captured_at).toLocaleDateString() : "—"}</button></li>`).join("");
  list.querySelectorAll("[data-ext]").forEach((b) => b.addEventListener("click", () => openPhoto(b.dataset.ext, true)));
}

export async function openPhoto(id, fly = false) {
  const panel = hooks.openCard();
  panel.innerHTML = `<p class="muted">Загрузка…</p>`;
  let p;
  try { p = await api.imageryPhoto(id); } catch (e) { panel.innerHTML = `<p class="notice bad">${escapeHtml(e.message)}</p>`; return; }
  if (fly) map.setView([p.latitude, p.longitude], Math.max(map.getZoom(), 17));
  const x = p.external;
  panel.innerHTML = `<div class="card">
    <div class="row" style="justify-content:space-between;align-items:flex-start">
      <h2>${p.element === "street" ? "Снимок улицы" : "Фото из открытого источника"}</h2>
      <button class="btn" id="img-close" aria-label="Закрыть">✕</button></div>
    <p>${escapeHtml(x.street_name || "Не привязано к улице из карты")}${x.street_distance_m != null ? ` · ${x.street_distance_m} м от линии улицы` : ""}</p>
    <p class="notice">Это снимок местности. Он не доказывает доступность какого-либо здания или входа.</p>
    ${photoBlock(p)}
    <button class="btn btn-block" id="img-route" type="button">Маршрут к этой точке</button>
  </div>`;
  $("#img-close").addEventListener("click", () => { panel.hidden = true; });
  $("#img-route").addEventListener("click", () => hooks.routeTo(p.latitude, p.longitude));
  bindPhotoActions(panel, { toast: hooks.toast, onChange: async () => { await loadPhotos(); openPhoto(id); } });
}

async function loadCoverage() {
  let data;
  try { data = await api.imageryCoverage(); } catch (e) { hooks.toast(e.message); return; }
  coverLayer.clearLayers();
  for (const c of data.cells) {
    const style = COVER[c.state];
    const found = Object.entries(c.photos).map(([k, v]) => `${k}: ${v}`).join(", ");
    L.rectangle(c.bounds, { renderer, color: style.color, weight: 1, opacity: 0.5, fillOpacity: style.fill, interactive: true })
      .bindTooltip(`${style.label}${found ? ` (${found})` : ""}<br>проверены: ${c.checked.join(", ") || "—"}`)
      .addTo(coverLayer);
  }
  const s = data.summary;
  $("#img-cover-summary").innerHTML = Object.entries(COVER).map(([k, v]) =>
    `<li><span class="swatch" style="background:${v.color}"></span> ${v.label}: ${s[k] || 0} кв.</li>`).join("");
}

async function refreshStatus() {
  if (document.hidden) return;
  let s;
  try { s = await api.imageryStatus(); } catch { return; }
  $("#img-status").innerHTML = s.sources.map((x) => {
    const checked = x.available
      ? `проверено ${x.tiles_checked}/${x.tiles_total} участков${x.tiles_failed ? `, ошибок ${x.tiles_failed}` : ""}`
      : escapeHtml(x.unavailable_reason || "недоступен");
    return `<li><strong>${escapeHtml(x.label)}</strong>: фото ${x.available || x.photos ? x.photos : "—"}${x.analysed ? `, с AI ${x.analysed}` : ""}
      <div class="muted footer-note">${checked}${x.ai_allowed ? "" : " · AI-анализ выключен"}${x.routing_allowed ? "" : " · в маршрутах не используется"}</div></li>`;
  }).join("");
  $("#img-scan-state").textContent = s.scan.running
    ? `Идёт проверка: ${s.scan.source || ""} ${s.scan.done}/${s.scan.total}`
    : `AI сегодня: ${s.ai_used_today} из ${s.ai_daily_limit}. Источники перепроверяются раз в ${s.refresh_days} дн.`;
  $("#img-admin").hidden = getUser()?.role !== "admin";
  const signature = s.sources.map((x) => `${x.source}:${x.photos}:${x.analysed}`).join("|");
  if (lastSignature && signature !== lastSignature) { loadPhotos(); if ($("#img-coverage").checked) loadCoverage(); }
  lastSignature = signature;
}
