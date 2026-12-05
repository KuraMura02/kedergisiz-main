/* Thin API client. Token in localStorage. No third-party keys client-side. */
import { API_BASE } from "./config.js";

// the backend returns its own file addresses relative to itself
const absolute = (key, value) =>
  (key === "url" || key === "photo_url") && typeof value === "string" && value.startsWith("/api/") ? API_BASE + value : value;

export function getToken() { return localStorage.getItem("token"); }
export function setToken(t) { if (t) localStorage.setItem("token", t); else localStorage.removeItem("token"); }
export function getUser() { try { return JSON.parse(localStorage.getItem("user") || "null"); } catch { return null; } }
export function setUser(u) { if (u) localStorage.setItem("user", JSON.stringify(u)); else localStorage.removeItem("user"); }
export function isAuthed() { return !!getToken(); }

async function request(path, { method = "GET", body, form, auth = true, raw = false } = {}) {
  const headers = {};
  if (auth && getToken()) headers["Authorization"] = `Bearer ${getToken()}`;
  let payload;
  if (form) { payload = form; }
  else if (body !== undefined) { headers["Content-Type"] = "application/json"; payload = JSON.stringify(body); }

  const resp = await fetch(API_BASE + path, { method, headers, body: payload });
  if (resp.status === 204) return null;
  const text = await resp.text();
  let data = null;
  try { data = text ? JSON.parse(text, absolute) : null; } catch { data = { detail: text }; }
  if (!resp.ok) {
    const msg = (data && (data.detail?.message || data.detail || data.message)) || `HTTP ${resp.status}`;
    const err = new Error(typeof msg === "string" ? msg : JSON.stringify(msg));
    err.status = resp.status; err.data = data;
    throw err;
  }
  return raw ? resp : data;
}

export const api = {
  config: () => request("/api/config", { auth: false }),
  health: () => request("/api/health", { auth: false }),
  aiStatus: () => request("/api/ai/status", { auth: false }),

  // auth
  register: (b) => request("/api/auth/register", { method: "POST", body: b, auth: false }),
  login: (b) => request("/api/auth/login", { method: "POST", body: b, auth: false }),
  me: () => request("/api/auth/me"),
  updateMe: (b) => request("/api/auth/me", { method: "PATCH", body: b }),

  // buildings
  buildings: (params = {}) => request("/api/buildings?" + new URLSearchParams(clean(params)).toString(), { auth: false }),
  building: (id) => request(`/api/buildings/${id}`),
  entrances: (id) => request(`/api/buildings/${id}/entrances`, { auth: false }),
  addEntrance: (id, b) => request(`/api/buildings/${id}/entrances`, { method: "POST", body: b }),
  obstacles: (params = {}) => request("/api/obstacles?" + new URLSearchParams(clean(params)).toString(), { auth: false }),
  addPlace: (b) => request("/api/places", { method: "POST", body: b }),
  uploadPhotos: (id, files, fields = {}) => { const f = new FormData(); files.forEach((x) => f.append("files", x)); for (const [k, v] of Object.entries(fields)) if (v != null && v !== "") f.append(k, v); return request(`/api/buildings/${id}/photos`, { method: "POST", form: f }); },
  // callers must first show the "nothing is blurred" warning and get a yes
  analyzePhoto: (id) => request(`/api/photos/${id}/analyze`, { method: "POST", body: { consent: true, unblurred_ack: true } }),
  deletePhoto: (id) => request(`/api/photos/${id}`, { method: "DELETE" }),
  osmFeatures: () => request("/api/osm/features", { auth: false }),
  imageryPhotos: (params = {}) => request("/api/imagery/photos?" + new URLSearchParams(clean(params)).toString(), { auth: false }),
  imageryPhoto: (id) => request(`/api/imagery/photos/${id}`),
  imageryCoverage: () => request("/api/imagery/coverage", { auth: false }),
  imageryStatus: () => request("/api/imagery/status", { auth: false }),
  imageryScan: () => request("/api/admin/imagery/scan", { method: "POST" }),
  imageryAnalyze: (limit) => request(`/api/admin/imagery/analyze?limit=${limit}`, { method: "POST" }),

  createObstacle: (b) => request("/api/obstacles", { method: "POST", body: b }),
  voteObstacle: (id, still_there) => request(`/api/obstacles/${id}/confirm`, { method: "POST", body: { still_there } }),
  routingStatus: () => request("/api/routing/status", { auth: false }),

  // AI
  aiAnalysis: (id) => request(`/api/ai/analyses/${id}`),

  // routing
  buildRoute: (b) => request("/api/routes", { method: "POST", body: b }),
  routeHistory: () => request("/api/routes/history"),
  route: (id) => request(`/api/routes/${id}`),
  routePanoramas: (id) => request(`/api/routes/${id}/panoramas`),
  panorama: (id) => request(`/api/panoramas/${id}`),
  uploadPanorama: (form) => request("/api/panoramas", { method: "POST", form }),
  setPanoHeading: (id, heading) => request(`/api/panoramas/${id}`, { method: "PATCH", body: { heading } }),

  // reports
  reportCategories: () => Promise.resolve(null), // from /api/config
  createReport: (b) => request("/api/reports", { method: "POST", body: b }),
  createReportWithPhoto: (f, fields) => { const fd = new FormData(); fd.append("file", f); for (const [k, v] of Object.entries(fields)) if (v != null && v !== "") fd.append(k, v); return request("/api/reports/with-photo", { method: "POST", form: fd }); },
  addReportPhoto: (id, file) => { const fd = new FormData(); fd.append("file", file); return request(`/api/reports/${id}/photo`, { method: "POST", form: fd }); },
  report: (number) => request(`/api/reports/${number}`),
  myReports: () => request("/api/me/reports"),
  myPhotos: () => request("/api/me/photos"),

  // saved
  saved: () => request("/api/me/saved-places"),
  savePlace: (b) => request("/api/me/saved-places", { method: "POST", body: b }),
  unsave: (id) => request(`/api/me/saved-places/${id}`, { method: "DELETE" }),

  // admin
  adminBuildings: () => request("/api/admin/buildings"),
  adminUpdateBuilding: (id, b) => request(`/api/admin/buildings/${id}`, { method: "PATCH", body: b }),
  adminDeleteBuilding: (id) => request(`/api/admin/buildings/${id}`, { method: "DELETE" }),
  adminUpdateEntrance: (id, b) => request(`/api/admin/entrances/${id}`, { method: "PATCH", body: b }),
  adminAiAnalyses: (status) => request("/api/admin/ai-analyses" + (status ? `?status=${status}` : "")),
  adminReviewAi: (id, b) => request(`/api/admin/ai-analyses/${id}/review`, { method: "POST", body: b }),
  adminReports: (status) => request("/api/admin/reports" + (status ? `?status=${status}` : "")),
  adminReportStatus: (id, b) => request(`/api/admin/reports/${id}/status`, { method: "POST", body: b }),
  adminObstacles: () => request("/api/admin/obstacles"),
  adminDeleteObstacle: (id) => request(`/api/admin/obstacles/${id}`, { method: "DELETE" }),
  adminVerifyObstacle: (id) => request(`/api/admin/obstacles/${id}/verify`, { method: "POST" }),
  adminReportObstacle: (id) => request(`/api/admin/reports/${id}/obstacle`, { method: "POST" }),
  adminResolveObstacle: (id) => request(`/api/admin/obstacles/${id}/resolve`, { method: "POST" }),
  adminPhotos: (status) => request("/api/admin/photos" + (status ? `?status=${status}` : "")),
  adminModeratePhoto: (id, b) => request(`/api/admin/photos/${id}/moderate`, { method: "POST", body: b }),
  adminFindings: (status = "pending") => request(`/api/admin/findings?status=${status}`),
  adminReviewFinding: (id, b) => request(`/api/admin/findings/${id}/review`, { method: "POST", body: b }),
  adminBarrierStats: () => request("/api/admin/stats/barriers"),
  adminChanges: () => request("/api/admin/accessibility-changes"),
};

function clean(o) { const r = {}; for (const [k, v] of Object.entries(o)) if (v !== undefined && v !== null && v !== "") r[k] = v; return r; }

export function escapeHtml(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
