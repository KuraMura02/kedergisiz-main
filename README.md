# kedergisiz-main

Main site + backend of **KEDERGІSІZ AI** — smart accessibility navigation for Kyzylorda / Kazakhstan.
Concept: *"2GIS for wheelchair users with AI accessibility analysis of buildings and city routes."*

- **Backend:** Python 3.11 + FastAPI + SQLAlchemy 2 + Alembic. **PostgreSQL** production design; SQLite local dev.
- **Auth:** JWT, roles `user` / `admin`, bcrypt.
- **Frontend:** no-build HTML/CSS/JS + **Leaflet + OpenStreetMap** (no key), optional Google Maps + Street View (user-facing only).
- **AI:** **all AI goes through Inclusive Hub Maps** (`INCLUSIVE_HUB_MAPS_URL`); no Gemini logic here (§13). Graceful degradation when AI is down.
- **i18n:** Russian primary; architecture for Kazakh + English (`frontend/assets/i18n.js`).
- **Accessible:** WCAG-minded (keyboard, ARIA, contrast, target size, reduced motion, skip link), responsive, large UI.

**Independent repository** `kedergisiz-main`, deployable on Railway (see below). No secrets committed.

---

## Honesty & safety rules (built in)

- Unknowns stay `unknown`; accessibility statuses: `accessible | partially_accessible | inaccessible | uncertain`; default `uncertain`.
- **Unverified data is never shown as accessible.** `verified` (human) is separate from status. AI is `review_status: pending` until admin approval (§10).
- No invented phones/contacts (`contact_phone=null` unless verifiable). No fabricated accessibility of roads/sidewalks/crossings.
- **AI ≠ auto-confirmed fact.** Admin confirms/rejects; only then is it applied. Audit log `accessibility_changes`.
- Photos: validated (JPEG/PNG/WEBP ≤10 MB), **EXIF stripped**, re-encoded, random names, private dir, safe serving. Originals not stored.
- Reports: unique number `KZ-YYYYMMDD-NNNNN`, status workflow, **not** claiming submission to akimat.
- **Google rules:** no bulk Street View download, no harvesting Google images for training/analysis; Street View optional embed for the user; AI uses user-uploaded/licensed photos. See `inclusive-hub-maps` README.
- **Demo data:** Kyzylorda seed buildings are synthetic, `is_demo=true`, `verified=false`, source "тестовые демонстрационные данные" (§15).

## Map

- Default **OSM + Leaflet** (license-compliant, no key). Markers: accessible / partially / inaccessible / uncertain / obstacle / kerb-lowered & blocked crossings / alternative entrances; unverified shown dashed.
- Object card: name, address, photos, status, barriers, last check, source, AI report, org contact (if known), call, **Сообщить о проблеме**, **Сохранить**, route, entrances, alternative entrance instructions, optional Street View.
- **Google Maps optional:** `MAPS_PROVIDER=google` + `GOOGLE_MAPS_API_KEY`. We document Google **Places/Routes/Street View** capabilities; OSRM is used for base foot routing today, Google Routes can be plugged in. Street View never feeds AI.

## Accessible routing (§4)

`POST /api/routes` `{origin, destination, destination_building_id?, profile}` `profile: wheelchair|reduced_mobility`.
Considers: ramps, steps, sidewalk state, accessible crossings, kerb lowering, wheelchair approach, **alternative accessible entrances**; prefers kerb-lowered crossings; if main entrance is inaccessible but an accessible alternative exists, picks it and explains.
Base path: **OSRM foot** (no key; timeout + straight-line fallback); overlay from our DB. Honest: `accessible`, `fully_verified=false` + warnings when data insufficient; `accessibility_score` is an **estimate**. Nothing invented. Stored `routes` + `route_segments`. OSRM/Street View rules respected.

## Personal cabinet (§9)

Registration/login, profile, saved places, route history, report history, uploaded photos, **report accessibility change**, admin role.

## Admin panel (§10) `/admin`

Objects, AI review queue (confirm/reject; AI not auto-confirmed), reports + statuses, obstacles (resolve/delete wrong info), barrier statistics, accessibility-change tracking, status management, delete erroneous data.

## API (main backend)

System: `GET /api/health`, `GET /api/ai/status`, `GET /api/config`.
Auth: `POST /api/auth/register`, `POST /api/auth/login`, `GET /api/auth/me`, `PATCH /api/auth/me`.
Buildings: `GET /api/buildings` (q/status/verified/category/geo), `GET /api/buildings/{id}`, `GET /api/buildings/{id}/entrances`, `POST /api/buildings/{id}/entrances`, `POST /api/buildings/{id}/photos`.
Obstacles: `GET /api/obstacles`. Photos: `GET /api/photos/{id}/file`.
**AI (§13):** `POST /api/ai/analyze`, `GET /api/ai/analyses/{id}`.
Routes: `POST /api/routes`, `GET /api/routes/history`, `GET /api/routes/{id}`.
Reports (§7): `POST /api/reports`, `POST /api/reports/with-photo`, `GET /api/reports/{number}`, `POST /api/reports/{id}/photo`, `GET /api/me/reports`.
Saved: `GET/POST /api/me/saved-places`, `DELETE /api/me/saved-places/{id}`. Photos: `GET /api/me/photos`.
Admin `/api/admin/*` (role admin): buildings, entrances, AI queue + review, reports + status, obstacles, `stats/barriers`, `accessibility-changes`.
Full OpenAPI: `/docs`.

## Database (§12) — PostgreSQL

Tables: `users, organizations, buildings, entrances, accessibility_features, inspections, photos, ai_analysis, routes, route_segments, obstacles, reports, saved_places` + `report_status_history, accessibility_changes`. Alembic migration `backend/migrations/versions/0001_init.py`. `alembic upgrade head`. Portable (PostgreSQL + SQLite).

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

Register via `/cabinet`, then in DB `UPDATE users SET role='admin' WHERE email='...';` (or manage in admin after first admin).

## Deploy on Railway (independent)

1. Separate repo `kedergisiz-main`. Builder **Dockerfile** (`railway.toml`). `PORT` injected.
2. Add **PostgreSQL** plugin → set `DATABASE_URL`. Variables: `JWT_SECRET`, `INCLUSIVE_HUB_MAPS_URL` (public URL of inclusive-hub-maps), `INCLUSIVE_HUB_MAPS_TOKEN`, `MAPS_PROVIDER`, `GOOGLE_MAPS_API_KEY`, `PHOTO_STORAGE_DIR`, `CORS_ORIGINS`. **No real keys in repo.**
3. `start.sh` runs `alembic upgrade head` + uvicorn. Persistent volume for `PHOTO_STORAGE_DIR`. Healthcheck `/api/health`.
4. Deploy `inclusive-hub-maps` **separately**; point `INCLUSIVE_HUB_MAPS_URL` to its public URL. Verify public URL `/api/health` before claiming live. **Not deployed here.**

## Structure

```
backend/app/        FastAPI app, models, schemas, security, routing, ai_client, photos, seed
backend/migrations/ Alembic (PostgreSQL) — 0001_init
frontend/           index.html, admin.html, cabinet.html + assets (styles.css, app.js, admin.js, cabinet.js, i18n.js, api.js)
Dockerfile  start.sh  railway.toml  .env.example  .gitignore  README.md
```
