/* Plain links to third-party panoramas. They open outside the app: their imagery is never embedded,
   copied or analysed here, and we do not claim that a panorama exists at the point. */
export function panoramaLinks(lat, lng, heading) {
  const google = new URLSearchParams({ api: "1", map_action: "pano", viewpoint: `${lat},${lng}` });
  const yandex = new URLSearchParams({ "panorama[point]": `${lng},${lat}` });
  if (heading != null) {
    google.set("heading", String(Math.round(heading)));
    yandex.set("panorama[direction]", `${Math.round(heading)},0`);
    yandex.set("panorama[span]", "130,71");
  }
  const link = (href, text) =>
    `<a class="btn" href="${href.replace(/&/g, "&amp;")}" target="_blank" rel="noopener noreferrer">${text} ↗</a>`;
  return `<div class="row">${link(`https://www.google.com/maps/@?${google}`, "Проверить в Google Maps")}
    ${link(`https://yandex.ru/maps/?${yandex}`, "Проверить в Яндекс Картах")}</div>
    <p class="muted footer-note">Открывается на сайте поставщика. Есть ли там панорама, мы не знаем.</p>`;
}
