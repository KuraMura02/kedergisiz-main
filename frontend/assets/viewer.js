/* 360° viewer on top of Pannellum (MIT, loaded like Leaflet). Only real pictures are shown:
   nothing is generated, and a partial panorama keeps its real angular limits. */
import { api, escapeHtml } from "./api.js";

export const wrap = (deg) => ((deg % 360) + 540) % 360 - 180;
export const compassName = (deg) => ["С", "СВ", "В", "ЮВ", "Ю", "ЮЗ", "З", "СЗ"][Math.round((((deg % 360) + 360) % 360) / 45) % 8];

export function bearing(a, b) {
  const r = Math.PI / 180, dl = (b[1] - a[1]) * r;
  const y = Math.sin(dl) * Math.cos(b[0] * r);
  const x = Math.cos(a[0] * r) * Math.sin(b[0] * r) - Math.sin(a[0] * r) * Math.cos(b[0] * r) * Math.cos(dl);
  return (Math.atan2(y, x) / r + 360) % 360;
}

function label(el, text) { // text only: labels contain user and model strings
  const span = document.createElement("span");
  span.className = "pn-label";
  span.textContent = text;
  el.appendChild(span);
  el.setAttribute("title", text);
  el.setAttribute("aria-label", text);
}

export function hotspot({ yaw, pitch, text, kind, onClick }) {
  const spot = { yaw: wrap(yaw), pitch, cssClass: `pn-hot pn-${kind}`, createTooltipFunc: label, createTooltipArgs: text };
  if (onClick) spot.clickHandlerFunc = onClick;
  return spot;
}

/* Returns {viewer, destroy}; `onError` is called when the picture or the library cannot be loaded. */
export function mountViewer(box, { url, view, yaw = 0, pitch = 0, hotSpots = [], onView, onError }) {
  if (!window.pannellum) { onError("Не загрузилась библиотека 360°-просмотра (нет доступа к unpkg.com)."); return null; }
  const partial = !view.full;
  const north = view.north;
  const limit = partial ? view.haov / 2 : 180;
  const viewer = window.pannellum.viewer(box, {
    type: "equirectangular", panorama: url, autoLoad: true, crossOrigin: "anonymous",
    haov: view.haov, vaov: view.vaov, vOffset: view.voffset,
    ...(partial ? { minYaw: -limit, maxYaw: limit, avoidShowingBackground: true, backgroundColor: [0, 0, 0] } : {}),
    yaw: partial ? Math.max(-limit, Math.min(limit, wrap(yaw))) : wrap(yaw), pitch,
    hfov: partial ? Math.min(90, view.haov) : 100, minHfov: 40, maxHfov: 120,
    compass: north != null, northOffset: north ?? 0,
    showFullscreenCtrl: true, keyboardZoom: true, mouseZoom: true, autoRotate: 0,
    strings: {
      loadingLabel: "Загрузка…", loadButtonLabel: "Показать панораму", genericWebGLError: "Браузер не смог показать 360° (WebGL).",
      textureSizeError: "Панорама слишком велика для этого устройства.", fileAccessError: "Изображение не открылось.",
      noPanoramaError: "Изображение не задано.", unknownError: "Не удалось показать панораму.",
    },
    hotSpots,
  });
  let timer = null, last = "";
  // an unreachable picture raises no Pannellum error: do not leave "loading" on the screen for ever
  const slow = setTimeout(() => onError("Изображение не загрузилось за 30 секунд: сервер источника не отвечает."), 30000);
  viewer.on("load", () => clearTimeout(slow));
  viewer.on("error", (message) => { clearTimeout(slow); onError(String(message)); });
  if (onView) {
    timer = setInterval(() => {
      const now = `${Math.round(viewer.getYaw())}:${Math.round(viewer.getHfov())}`;
      if (now !== last) { last = now; onView(viewer.getYaw(), viewer.getHfov()); }
    }, 150);
  }
  return { viewer, destroy() { clearTimeout(slow); clearInterval(timer); try { viewer.destroy(); } catch { /* already gone */ } box.innerHTML = ""; } };
}

/* ---------- one panorama on its own (map card, admin) ---------- */
let solo = null;

function soloShell() {
  let root = document.querySelector("#pano-solo");
  if (root) return root;
  root = document.createElement("section");
  root.id = "pano-solo"; root.className = "navview"; root.hidden = true;
  root.setAttribute("role", "dialog"); root.setAttribute("aria-modal", "true"); root.setAttribute("aria-label", "Просмотр панорамы");
  root.innerHTML = `<header class="nav-head"><button class="btn" type="button" id="solo-close">← Закрыть</button>
    <div><h2>Панорама</h2><p class="muted footer-note" id="solo-meta"></p></div></header><div class="solo-box" id="solo-box"></div>`;
  document.body.appendChild(root);
  root.querySelector("#solo-close").addEventListener("click", closeSolo);
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !root.hidden) { e.stopImmediatePropagation(); closeSolo(); } }, true);
  return root;
}

function closeSolo() {
  solo?.destroy(); solo = null;
  document.querySelector("#pano-solo").hidden = true;
}

export function viewMeta(photo) {
  const p = photo.pano;
  const width = p.full ? "360°" : `обзор ${Math.round(p.haov)}° (не полная панорама)`;
  return `${p.method_label}; ${width}${p.north == null ? "; направление по компасу неизвестно" : ""}`;
}

export async function openPanorama(photoId, toast) {
  let photo;
  try { photo = await api.panorama(photoId); } catch (e) { toast(e.message); return; }
  const url = photo.external ? photo.external.image_url : photo.url;
  const root = soloShell();
  root.hidden = false;
  root.querySelector("#solo-meta").innerHTML = `${escapeHtml(viewMeta(photo))}${photo.external
    ? ` · <a href="${escapeHtml(photo.external.page_url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(photo.external.label)} ↗</a> · ${escapeHtml(photo.external.license || "")}`
    : ""}`;
  solo?.destroy();
  const box = root.querySelector("#solo-box");
  solo = mountViewer(box, { url, view: photo.pano, onError: (m) => { box.innerHTML = `<p class="notice bad">${escapeHtml(m)}</p>`; } });
  root.querySelector("#solo-close").focus();
}

export function bindPanoramaButtons(toast) {
  document.addEventListener("click", (e) => {
    const button = e.target.closest("[data-open-pano]");
    if (button) openPanorama(button.dataset.openPano, toast);
  });
}
