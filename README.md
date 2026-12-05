# kedergisiz-main

Main site + backend of **KEDERGІSІZ AI** — smart accessibility navigation for Kyzylorda / Kazakhstan.
Concept: *"2GIS for wheelchair users with AI accessibility analysis of buildings and city routes."*

- **Backend:** Python 3.11 + FastAPI + SQLAlchemy 2 + Alembic. **PostgreSQL** production design; SQLite local dev.
- **Auth:** JWT, roles `user` / `admin`, bcrypt.
- **Frontend:** no-build HTML/CSS/JS + **Leaflet + OpenStreetMap** (no key). Google and Yandex panoramas are plain external links only.
- **AI:** **all AI goes through Inclusive Hub Maps** (`INCLUSIVE_HUB_MAPS_URL`); no Gemini logic here (§13). Graceful degradation when AI is down.
- **i18n:** Russian primary; architecture for Kazakh + English (`frontend/assets/i18n.js`).
- **Accessible:** WCAG-minded (keyboard, ARIA, contrast, target size, reduced motion, skip link), responsive, large UI.

**Independent repository** `kedergisiz-main`, deployable on Railway (see below). No secrets committed.

---

## Quick start after cloning

```powershell
powershell -ExecutionPolicy Bypass -File .\setup.ps1
.\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --port 8080
```

Linux/macOS: `sh setup.sh`. The street graph is in the repository (`backend/data/osm/README.md`).
Photos and the database are local runtime data and are **not** in Git.

For AI analysis run the second service (`inclusive-hub-maps`) with `GEMINI_API_KEY` set:
`uvicorn app.main:app --port 8000`. Without it, photos are saved and the site says analysis is unavailable.

## Panorama navigator (360°)

Build a route, then press «Панорамный навигатор 360°»: the route is walked point by point in a 360° viewer
(Pannellum) with a compass, obstacle and AI marks, detours and a wheelchair view. Where no real panorama is bound
to a place the screen says so. «Добавить панораму» accepts a 360° camera file, overlapping photos or a turning
video (stitched with OpenCV); it appears for others after admin approval. No open panoramas of Kyzylorda are known.
Details, a test scenario on real open panoramas and limitations: `docs/PANORAMA_NAVIGATOR.md`, section 11.

After updating: `pip install -r backend/requirements.txt`, `alembic upgrade head` (PostgreSQL), restart the server.

## Automatic photo collection

While the server runs it scans the city (`OSM_REGION_BBOX`) on open sources, re-asking an area only after
`IMAGERY_REFRESH_DAYS`. It keeps metadata, a link to the original, author and licence; pictures are not mirrored.
Permitted photos are sent to the AI service automatically (`IMAGERY_AI_DAILY_LIMIT`, default 20 per day).

    cd backend
    ../.venv/Scripts/python -m app.imagery scan          # collect now (KartaView takes ~20 minutes the first time)
    ../.venv/Scripts/python -m app.imagery analyze --limit 5
    ../.venv/Scripts/python -m app.imagery status

Measured coverage of Kyzylorda on 2026-12-04: KartaView 0 (520 of 520 areas asked), Panoramax 0,
Wikimedia Commons 11 free-licensed photos, Mapillary **not measured** (needs a token).

**Mapillary token:** sign in at https://www.mapillary.com/dashboard/developers → "Register application" →
copy the *Client Token* (`MLY|…`) into the `MAPILLARY_ACCESS_TOKEN` environment variable (never into Git),
restart. Mapillary Terms §5.1 forbid use for navigation or route guidance, so its photos never affect routes.
AI on Mapillary photos stays off until you read the terms and set `MAPILLARY_AI_ENABLED=true`.
Its terms also require showing the Mapillary logo; add the official logo before a public launch.

A street photo is never treated as proof about a building. A confirmed finding creates a route obstacle only
when an administrator explicitly ticks «это на пути».

## Photos and AI analysis

1. Sign in, press «Добавить новое место» (or open an existing one).
2. «Загрузить фото для AI-анализа»: choose what is shown, up to 5 JPEG/PNG/WEBP of 10 MB, mark the point
   (required for sidewalk/crossing obstacles to reach routing) and consent to sending to Gemini.
3. Every feature is stored as `detected / not_detected / unknown` with confidence, description, limitations,
   photo, date and model; all are `pending`.
4. Admin panel → «Фото и AI-выводы»: moderate the photo, confirm or reject each finding. Only confirmed
   findings become verified entrance features or street obstacles; an open route is rebuilt within ~15 s.

API: `POST /api/places`, `POST /api/buildings/{id}/photos`, `POST /api/photos/{id}/analyze`,
`DELETE /api/photos/{id}`, `GET /api/osm/features`, admin `GET /api/admin/photos`,
`POST /api/admin/photos/{id}/moderate`, `GET /api/admin/findings`, `POST /api/admin/findings/{id}/review`.

An unmoderated image is shown only to its author and administrators. On Railway add a volume at
`/app/backend/storage/photos`, otherwise photos are lost on redeploy.

## Honesty & safety rules (built in)

- Unknowns stay `unknown`; accessibility statuses: `accessible | partially_accessible | inaccessible | uncertain`; default `uncertain`.
- **Unverified data is never shown as accessible.** `verified` (human) is separate from status. AI is `review_status: pending` until admin approval (§10).
- No invented phones/contacts (`contact_phone=null` unless verifiable). No fabricated accessibility of roads/sidewalks/crossings.
- **AI ≠ auto-confirmed fact.** Admin confirms/rejects; only then is it applied. Audit log `accessibility_changes`.
- Photos: validated (JPEG/PNG/WEBP ≤10 MB), **EXIF stripped**, re-encoded, random names, private dir, safe serving. Originals not stored.
- Reports: unique number `KZ-YYYYMMDD-NNNNN`, status workflow, **not** claiming submission to akimat.
- **Google rules:** no bulk Street View download, no harvesting Google images for training/analysis; Street View is not embedded (its terms forbid it next to a non-Google map), only linked; AI uses user-uploaded/licensed photos. See `inclusive-hub-maps` README.
- **Demo data:** Kyzylorda seed buildings are synthetic, `is_demo=true`, `verified=false`, source "тестовые демонстрационные данные" (§15).

## Map

- Default **OSM + Leaflet** (license-compliant, no key). Markers: accessible / partially / inaccessible / uncertain / obstacle / kerb-lowered & blocked crossings / alternative entrances; unverified shown dashed.
- Object card: name, address, photos, status, barriers, last check, source, AI report, org contact (if known), call, **Сообщить о проблеме**, **Сохранить**, route, entrances, alternative entrance instructions, links to third-party panoramas.
- **Panorama navigator (stage 1):** after building a route, «Пройти маршрут по снимкам» walks it in stations cut along the real route geometry (instruction step, way type, junction, turn; no fixed length) (`GET /api/routes/{id}/panoramas`). A picture is shown only if its position and camera direction fit the station; otherwise it is listed with the reason, without the image. Ordinary photos are never called panoramas. There is no 360° viewer yet: it needs our own capture (`docs/PANORAMA_NAVIGATOR.md`). Permission letters: `docs/PERMISSION_REQUESTS.md`.

## Accessible routing (§4)

Design: `docs/ARCHITECTURE.md` §3. `POST /api/routes` `{origin, destination, destination_building_id?, profile, strict?}`,
`profile: car | foot | wheelchair | reduced_mobility`.

- Own A* router over an OpenStreetMap extract. Obstacles from our database change the path immediately.
- Response: `status` (`ok | has_barriers | external | unavailable`), `steps`, `reasons`, `comparison` with the plain
  foot path, `data_coverage`, `barriers`. Street data is never reported as accessible or fully verified.
- Load data once (from `backend/`): `python -m app.routing.import_osm`. Check `GET /api/routing/status`.
- Without a local extract the FOSSGIS car/foot service is used and labelled as ignoring wheelchair needs;
  if that fails too, a straight line labelled as not a route.

## Personal cabinet (§9)

Registration/login, profile, saved places, route history, report history, uploaded photos, **report accessibility change**, admin role.

## Admin panel (§10) `/admin`

Objects, AI review queue (confirm/reject; AI not auto-confirmed), reports + statuses, obstacles (resolve/delete wrong info), barrier statistics, accessibility-change tracking, status management, delete erroneous data.

## API (main backend)

System: `GET /api/health`, `GET /api/ai/status`, `GET /api/config`.
Auth: `POST /api/auth/register`, `POST /api/auth/login`, `GET /api/auth/me`, `PATCH /api/auth/me`.
Buildings: `GET /api/buildings` (q/status/verified/category/geo), `GET /api/buildings/{id}`, `GET /api/buildings/{id}/entrances`, `POST /api/buildings/{id}/entrances`, `POST /api/buildings/{id}/photos`.
Obstacles: `GET /api/obstacles`, `POST /api/obstacles`, `POST /api/obstacles/{id}/confirm`; admin `…/verify`, `POST /api/admin/reports/{id}/obstacle`. Routing: `GET /api/routing/status`. Photos: `GET /api/photos/{id}/file`.
**AI (§13):** `POST /api/ai/analyze`, `GET /api/ai/analyses/{id}`.
Routes: `POST /api/routes` (optional `avoid`), `GET /api/routes/history`, `GET /api/routes/{id}`, `GET /api/routes/{id}/panoramas`.
Panoramas: `POST /api/panoramas`, `GET /api/panoramas/{id}`, `PATCH /api/panoramas/{id}`.
Reports (§7): `POST /api/reports`, `POST /api/reports/with-photo`, `GET /api/reports/{number}`, `POST /api/reports/{id}/photo`, `GET /api/me/reports`.
Saved: `GET/POST /api/me/saved-places`, `DELETE /api/me/saved-places/{id}`. Photos: `GET /api/me/photos`.
Admin `/api/admin/*` (role admin): buildings, entrances, AI queue + review, reports + status, obstacles, `stats/barriers`, `accessibility-changes`.
Full OpenAPI: `/docs`.

## Database (§12) — PostgreSQL

Tables: `users, organizations, buildings, entrances, accessibility_features, inspections, photos, ai_analysis, routes, route_segments, obstacles, reports, saved_places` + `report_status_history, accessibility_changes, obstacle_confirmations`. Alembic migrations `0001_init` … `0005_panoramas`. `alembic upgrade head`. Portable (PostgreSQL + SQLite).

## Local run

```bash
cd kedergisiz-main
python -m venv .venv
# .venv\Scripts\activate   (Windows)   source .venv/bin/activate  (Unix)
pip install -r backend/requirements.txt
cp .env.example .env                 # set JWT_SECRET, DATABASE_URL, INCLUSIVE_HUB_MAPS_URL
cd backend && alembic upgrade head && cd ..   # optional; app also create_all
uvicorn app.main:app --reload --app-dir backend --port 8000
```

Open `http://127.0.0.1:8000`. Frontend served at `/`. **AI requires inclusive-hub-maps running** at `INCLUSIVE_HUB_MAPS_URL` with its `GEMINI_API_KEY` (see `inclusive-hub-maps/README.md`); without it, `POST /api/ai/analyze` returns honest `503`, site keeps working.

### Create admin

From `backend/`: `python -m app.manage create-admin --email you@example.org` (password is prompted, or `ADMIN_PASSWORD`).

### Tests

From `backend/`: `../.venv/Scripts/python -m pip install pytest`, then `../.venv/Scripts/python -m pytest -q tests` (no network, AI mocked).

## Deploy on Railway (independent)

1. Separate repo `kedergisiz-main`. Builder **Dockerfile** (`railway.toml`). `PORT` injected.
2. Add **PostgreSQL** plugin → set `DATABASE_URL`. Variables: `JWT_SECRET`, `INCLUSIVE_HUB_MAPS_URL` (public URL of inclusive-hub-maps), `INCLUSIVE_HUB_MAPS_TOKEN`, `MAPS_PROVIDER`, `GOOGLE_MAPS_API_KEY`, `PHOTO_STORAGE_DIR`, `CORS_ORIGINS`. **No real keys in repo.**
   `ENVIRONMENT=production` and `SEED_DEMO_DATA=false` are already the defaults of the image. A Railway service takes one volume: mount it at `/app/backend/storage` (photos). The street extract `backend/data/osm/kyzylorda.json.gz` ships inside the image; do not mount a volume over `backend/data/osm`, it would hide it.
   `DATABASE_URL` must be PostgreSQL on Railway (SQLite is refused). With a volume set `RAILWAY_RUN_UID=0` (the image runs as a non-root user). `JWT_SECRET` is required (random, 32+ characters): the image runs as production and, like anything on Railway, refuses to start without it. A failed Alembic migration also stops the start.
   Before a public launch read `docs/DATA_SOURCES.md` §7 (personal data location in Kazakhstan).
3. `start.sh` runs `alembic upgrade head` and only then uvicorn. Keep `PHOTO_STORAGE_DIR` inside the volume. Healthcheck `/api/health`.
4. Deploy `inclusive-hub-maps` **separately**; point `INCLUSIVE_HUB_MAPS_URL` to its public URL. Verify public URL `/api/health` before claiming live. **Not deployed here.**
5. `.github/workflows/docker.yml` builds and starts the image on Linux; it publishes and deploys nothing. Photos are not blurred automatically: a user photo goes to the AI only after an explicit warning and consent.

## Frontend on Vercel (optional)

The backend already serves the frontend. To host the same files on Vercel instead:

1. Vercel project: Root Directory `frontend`, Framework Preset **Other**; `frontend/vercel.json` sets the build command (`node build-config.mjs`), output directory (`.`) and clean URLs (`/admin`, `/cabinet`).
2. Vercel variable `KEDERGIZIS_API_URL` = public `https://` address of the backend (the build fails without it). It is public, never a secret.
3. Backend variable `CORS_ORIGINS` = the Vercel address, then redeploy the backend.

## Structure

```
backend/app/        FastAPI app, models, schemas, security, routing/, ai_client, photos, seed
docs/               design documents
backend/migrations/ Alembic (PostgreSQL) — 0001_init
frontend/           index.html, admin.html, cabinet.html + assets (styles.css, app.js, admin.js, cabinet.js, i18n.js, api.js)
Dockerfile  start.sh  railway.toml  .env.example  .gitignore  README.md
```
