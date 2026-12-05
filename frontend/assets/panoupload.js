/* Adding our own panorama: a ready 360° file, overlapping photos, or a turning video.
   The author places the camera point on the map; nothing is bound without that. */
import { api, escapeHtml, isAuthed } from "./api.js";
import { mountViewer, bearing, wrap, compassName, viewMeta } from "./viewer.js";

const $ = (s) => document.querySelector(s);
const HINTS = {
  equirect: "Один файл со 360°-камеры: равнопромежуточная картинка 2:1, шириной от 2000 пикселей.",
  photos: "От 3 до 30 фото с одного места: поворачивайтесь вокруг себя, соседние кадры перекрываются на треть–половину. Для полного круга обычно нужно 10–16 кадров.",
  video: "Короткое видео (MP4, MOV, WEBM), где вы стоите на месте и медленно поворачиваетесь. Видео, снятое на ходу, панорамой не станет.",
};
let hooks, map = null, markers = null, position = null, target = null, preview = null, done = null, changed = false;

export function initPanoUpload(options) {
  hooks = options; // {tileUrl, attribution, center: () => ({lat,lng}), toast}
  $("#pano-close").addEventListener("click", close);
  $("#pano-mode").addEventListener("change", syncMode);
  $("#pano-run").addEventListener("click", run);
  $("#pano-myloc").addEventListener("click", () => navigator.geolocation?.getCurrentPosition(
    (p) => { setPosition(p.coords.latitude, p.coords.longitude); map.setView(position, 18); },
    () => hooks.toast("Не удалось определить местоположение")));
  $("#pano-center").addEventListener("click", () => { const c = map.getCenter(); pick(c.lat, c.lng); });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !$("#pano-modal").hidden) { e.stopImmediatePropagation(); close(); } }, true);
}

export function openPanoUpload({ lat, lng, onDone } = {}) {
  if (!isAuthed()) { hooks.toast("Чтобы добавить панораму, войдите в аккаунт (раздел «Сохранённые»)"); return; }
  done = onDone || null; position = null; target = null; changed = false;
  $("#pano-modal").hidden = false;
  $("#pano-files").value = ""; $("#pano-result").innerHTML = "";
  ["#pano-pos-ok", "#pano-rights", "#pano-privacy", "#pano-pick-view"].forEach((s) => { $(s).checked = false; });
  if (!map) {
    map = L.map("pano-map");
    L.tileLayer(hooks.tileUrl, { maxZoom: 19, attribution: hooks.attribution }).addTo(map);
    markers = L.layerGroup().addTo(map);
    map.on("click", (e) => pick(e.latlng.lat, e.latlng.lng));
  }
  const c = lat != null ? { lat, lng } : hooks.center();
  map.setView([c.lat, c.lng], 18, { animate: false });
  setTimeout(() => map.invalidateSize(), 50);
  // a suggested point still has to be confirmed by the author
  if (lat != null) setPosition(lat, lng); else draw();
  syncMode();
  $("#pano-mode").focus();
}

function close() {
  preview?.destroy(); preview = null;
  $("#pano-modal").hidden = true;
  if (changed) done?.();
  done = null;
}

function pick(lat, lng) { if (position && $("#pano-pick-view").checked) { target = [lat, lng]; draw(); } else setPosition(lat, lng); }
function setPosition(lat, lng) { position = [lat, lng]; $("#pano-pos-ok").checked = false; draw(); }

function draw() {
  markers.clearLayers();
  if (position) L.circleMarker(position, { radius: 8, color: "#b91c1c", fillOpacity: 0.8 }).bindTooltip("Точка съёмки").addTo(markers);
  if (position && target) {
    L.polyline([position, target], { color: "#2563eb", dashArray: "6 6" }).addTo(markers);
    L.circleMarker(target, { radius: 5, color: "#2563eb" }).bindTooltip("Ориентир направления").addTo(markers);
  }
  $("#pano-where").textContent = position
    ? `Точка съёмки: ${position[0].toFixed(6)}, ${position[1].toFixed(6)}${target ? ` · ориентир: ${compassName(bearing(position, target))} ${Math.round(bearing(position, target))}°` : ""}`
    : "Нажмите на карту там, где стояла камера.";
}

function syncMode() {
  const mode = $("#pano-mode").value;
  $("#pano-hint").textContent = HINTS[mode];
  $("#pano-files").value = "";
  $("#pano-files").multiple = mode === "photos";
  $("#pano-files").accept = mode === "video" ? "video/mp4,video/quicktime,video/webm" : "image/jpeg,image/png,image/webp";
}

async function run() {
  const files = [...$("#pano-files").files];
  if (!files.length) return hooks.toast("Выберите файл");
  if (!position) return hooks.toast("Укажите точку съёмки на карте");
  if (!["#pano-pos-ok", "#pano-rights", "#pano-privacy"].every((s) => $(s).checked)) return hooks.toast("Отметьте все три подтверждения");
  const mode = $("#pano-mode").value;
  const form = new FormData();
  files.forEach((f) => form.append("files", f));
  const fields = { mode, latitude: position[0], longitude: position[1], position_confirmed: true, rights_confirmed: true,
    privacy_confirmed: true, license: $("#pano-license").value, captured_on: $("#pano-date").value };
  Object.entries(fields).forEach(([k, v]) => v !== "" && form.append(k, v));
  const out = $("#pano-result"), button = $("#pano-run");
  button.disabled = true;
  out.innerHTML = `<p class="muted">Загружаем${mode === "equirect" ? "" : " и склеиваем: это может занять минуту-другую"}…</p>`;
  try { showResult(await api.uploadPanorama(form)); changed = true; $("#pano-files").value = ""; }
  catch (e) { out.innerHTML = `<p class="notice bad">${escapeHtml(e.message)}</p>`; }
  finally { button.disabled = false; out.scrollIntoView({ block: "nearest" }); }
}

function showResult(photo) {
  const out = $("#pano-result");
  const used = photo.pano.frames > 1 ? ` Использовано кадров: ${photo.pano.frames}.` : "";
  out.innerHTML = `<p class="notice ok">Панорама сохранена и ждёт проверки администратора. До одобрения в чужих маршрутах её не будет.${used}<br>${escapeHtml(viewMeta(photo))}</p>
    <div class="pano-box small" id="pano-preview"></div>
    <p class="footer-note"><strong>Направление по компасу:</strong> отметьте галочку «следующий клик — ориентир», нажмите на карте на заметный объект, поверните панораму так, чтобы он был в центре, и нажмите кнопку. Без этого компас и метки по координатам не показываются.</p>
    <button class="btn" type="button" id="pano-set-heading">Ориентир сейчас в центре панорамы</button>
    <p class="footer-note" id="pano-heading-state" role="status"></p>`;
  preview?.destroy();
  preview = mountViewer($("#pano-preview"), { url: photo.url, view: photo.pano,
    onError: (m) => { $("#pano-preview").innerHTML = `<p class="notice bad">${escapeHtml(m)}</p>`; } });
  $("#pano-set-heading").addEventListener("click", async () => {
    if (!target) return hooks.toast("Сначала отметьте ориентир на карте");
    if (!preview) return;
    const heading = Math.round((bearing(position, target) - wrap(preview.viewer.getYaw()) + 360) % 360) % 360;
    try {
      await api.setPanoHeading(photo.id, heading);
      $("#pano-heading-state").textContent = `Сохранено: центр снимка смотрит на ${compassName(heading)} ${heading}°.`;
    } catch (e) { hooks.toast(e.message); }
  });
}
